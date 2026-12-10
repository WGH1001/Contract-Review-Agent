# -*- coding: utf-8 -*-
"""T20 · 异步任务队列 + SSE 实时进度广播器（彻底替代 Streamlit Monkey-Patch）。

定位（HANDOVER_V2.md 第二节 ④ 层与 W6 Day 7）：
    1. 后台线程池任务队列：上传秒回 task_id，审查在后台线程执行
       （本地默认 ThreadPoolExecutor，生产可经配置切换 Celery/ARQ——
       本卡只交付线程池实现，接口预留切换点）；
    2. 批量审查并发调度（15 份语料一键入队）；
    3. SSE 状态机实时广播：orchestrator 的 on_step 回调 → §4.6 标准
       TaskProgressMessage 帧 → 线程安全事件总线 → 前端 EventSource；
       同时把任务状态与 findings 持久化到数据库（T19 表）。

线程模型：
    - worker 线程：执行 run_review（同步阻塞），on_step 回调发生在
      worker 线程 → 通过加锁的 dict[task_id, list[Queue]] 广播；
    - SSE 端点（T21）：每订阅者一个 queue.Queue，worker publish 时 put_nowait；
    - DB 写入：worker 线程内开独立 Session（SessionLocal，WAL 已允许并发）。

设计红线：
    ★ SSE 帧结构 100% 走 backend.schemas.TaskProgressMessage（§4.6 协议）；
    ★ progress 单调不回退（按 CURRENT_STEPS 步数线性映射，REPORT done = 100）；
    ★ 执行器失败绝不静默：DB status='failed' + error_msg + SSE failed 帧；
    ★ 评测口径零污染延续：run_review 的原始结果不经记忆抑制，分级
      （active/suppressed）只在 findings 入库时做（core.feedback.
      apply_feedback 按 tenant_id），stats 原始口径不受影响；
    ★ 模块级单例 get_worker()：FastAPI 多路由共享同一 worker 与总线。
"""
from concurrent.futures import ThreadPoolExecutor
import json
import queue
import threading
import time
from typing import Optional

from backend.database import get_session_factory
from backend import cache as cache_mod
from backend.models import ReviewFinding, ReviewTask, Tenant
from backend.schemas import (
    CURRENT_STEPS,
    STEP_STATUSES,
    TASK_STATUSES,
    TaskProgressMessage,
)
from backend.utils.user_llm import resolve_user_llm_client_by_user_id
from core.feedback import apply_feedback
from core.orchestrator import ReviewCancelled, run_review

# progress 线性映射基准：共 len(CURRENT_STEPS) 步，REPORT done 时=100
_PROGRESS_DENOM = len(CURRENT_STEPS)


def _step_to_progress(step_name: str, step_status: str) -> int:
    """按 §4.6 把 (current_step, step_status) 线性映射为 0~100 总进度（写死口径）：
    完成 i 步 + 当前步状态折算（running=半步，done=整步，waiting/skipped 不计），
    上限 100、单调不回退由调用方 TaskWorker 保证。"""
    if step_name not in CURRENT_STEPS:
        return 0
    idx = CURRENT_STEPS.index(step_name)
    if step_status == 'done':
        if step_name == 'REPORT':
            return 100
        completed = idx + 1.0
    elif step_status == 'running':
        completed = idx + 0.5
    else:
        # waiting / skipped / failed 不计当前步增量
        completed = float(idx)
    pct = int(round(completed / _PROGRESS_DENOM * 100))
    return max(0, min(100, pct))


class ProgressBroadcaster:
    """线程安全 SSE 事件总线：task_id → 订阅者队列集合。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers: dict[int, set] = {}
        self._latest: dict[int, TaskProgressMessage] = {}   # 各任务最新帧（断线重放/轮询兜底）

    def subscribe(self, task_id: int) -> queue.Queue:
        """注册一个订阅者队列并立即返回；调用方负责 finally unsubscribe。"""
        q: queue.Queue = queue.Queue(maxsize=256)
        tid = int(task_id)
        with self._lock:
            if tid not in self._subscribers:
                self._subscribers[tid] = set()
            self._subscribers[tid].add(q)
        return q

    def unsubscribe(self, task_id: int, q: queue.Queue) -> None:
        """注销订阅者（不存在时静默）。"""
        tid = int(task_id)
        with self._lock:
            subs = self._subscribers.get(tid)
            if subs is not None:
                subs.discard(q)
                if not subs:
                    self._subscribers.pop(tid, None)

    def publish(self, task_id: int, message: TaskProgressMessage) -> None:
        """向该 task_id 的全部订阅者 put_nowait 广播，并更新 _latest；
        无订阅者时仅更新 _latest（审查先于前端连接启动是常态）。"""
        if not isinstance(message, TaskProgressMessage):
            message = TaskProgressMessage.model_validate(message)
        tid = int(task_id)
        with self._lock:
            self._latest[tid] = message
            subs_snapshot = list(self._subscribers.get(tid, ()))
        for q in subs_snapshot:
            try:
                q.put_nowait(message)
            except queue.Full:
                pass

    def latest(self, task_id: int) -> Optional[TaskProgressMessage]:
        """返回该任务最新一帧（无则 None），供 SSE 连接建立时立即补发。"""
        with self._lock:
            return self._latest.get(int(task_id))

    def clear(self, task_id: int) -> None:
        """清理该任务缓存的最近一帧（原地重审/重试/删行前清空旧终态帧）。"""
        with self._lock:
            self._latest.pop(int(task_id), None)


class TaskWorker:
    """后台任务队列 + 并发调度器 + 状态持久化 + SSE 广播。"""

    def __init__(self, session_factory=None, max_workers: int = 4,
                 broadcaster: ProgressBroadcaster = None):
        """session_factory=None 时用 backend.database.get_session_factory()；
        broadcaster=None 时自建。max_workers 为线程池大小（本地默认 4）。"""
        # 生产环境可经配置切换 Celery / ARQ 分布式队列；本地默认使用内置线程池执行器
        self.session_factory = session_factory or get_session_factory()
        self.max_workers = max(1, int(max_workers or 4))
        self.broadcaster = broadcaster if broadcaster is not None else ProgressBroadcaster()

        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix='contract_worker',
        )
        self._lock = threading.Condition(threading.Lock())
        self._in_flight: set[int] = set()          # 当前排队或执行中的 task_id 去重集
        self._cancel_flags: dict[int, threading.Event] = {}  # T75：task_id → 协作式中断令牌
        self._completed_ids: set[int] = set()      # 已完成（done）的 task_id 幂等保护集
        self._max_progress: dict[int, int] = {}    # task_id -> 已发出的最大 progress（单调不回退）
        self._shutdown = False

        # T41：Redis 队列后端（REDIS_URL 配置且连通时启用；缺省回退进程内
        # 线程池直派，行为与 T41 之前完全一致——硬约束 1 零依赖回退）
        self._redis = cache_mod.get_redis()
        self._redis_qkey = 'worker:task_queue'
        self._redis_queued = 'worker:queued_ids'
        self._redis_completed = 'worker:completed_ids'
        if self._redis is not None:
            self._redis_consumer = threading.Thread(
                target=self._redis_consume_loop, daemon=True,
                name='redis_queue_consumer')
            self._redis_consumer.start()

    def submit_task(self, task_id: int, file_path: str, mode: str = 'rules',
                    tenant_db_id: int = None, tenant_code: str = 'default',
                    disabled_rule_ids: list = None, custom_rules: list = None,
                    preprocess: bool = False, our_side: str = None,
                    business_scene: str = 'general', meta_overrides: dict = None,
                    stance_context: dict = None) -> None:
        """把一个已建档（DB 行已存在，status='pending'）的任务入队执行。"""
        tid = int(task_id)
        with self._lock:
            if self._shutdown:
                return
            if tid in self._in_flight:
                return
            if tid in self._completed_ids:
                # T35 边界修复（SQLite rowid 复用场景）：任务行被删除后，
                # 新行可能复用同一 id 重新建档（status='pending'）。此时
                # 旧的"已完成"记忆必须放行，否则新任务被幂等静默跳过、
                # 永远 pending（实测：压测 DELETE 回收后复跑即复现）。
                # 回查 DB：行存在且仍为 pending → 视为复用的新任务放行；
                # 行不存在（重复提交已删任务）或已非 pending → 维持跳过。
                if not self._reused_pending_row(tid):
                    return
                self._completed_ids.discard(tid)
            self._in_flight.add(tid)
            self._max_progress.setdefault(tid, 0)
            # T75：每次入队生成新的中断令牌（排队/运行中均可被取消接口置位）
            self._cancel_flags[tid] = threading.Event()

        eff_mode = mode if mode in ('rules', 'llm') else 'rules'
        eff_tenant_code = (
            tenant_code.strip()
            if (isinstance(tenant_code, str) and tenant_code.strip())
            else 'default'
        )
        eff_disabled = list(disabled_rule_ids) if disabled_rule_ids else None
        eff_custom = list(custom_rules) if custom_rules else None
        eff_side = our_side.strip() if isinstance(our_side, str) and our_side.strip() else None
        eff_scene = business_scene.strip() if isinstance(business_scene, str) and business_scene.strip() else 'general'
        eff_meta = dict(meta_overrides) if isinstance(meta_overrides, dict) and meta_overrides else None
        eff_stance_ctx = dict(stance_context) if isinstance(stance_context, dict) and stance_context else None

        # T41：Redis 模式 → 任务负载 RPUSH 进 Redis 队列，由消费者线程认领
        if self._redis is not None:
            if not self._redis_submit(tid, file_path, eff_mode, eff_tenant_code,
                                      eff_disabled, bool(preprocess), eff_custom,
                                      eff_side, eff_scene, eff_meta, eff_stance_ctx):
                # T75：幂等去重跳过时同步回收在途占位与中断令牌，防内存泄漏
                with self._lock:
                    self._in_flight.discard(tid)
                    self._cancel_flags.pop(tid, None)
                    self._lock.notify_all()
            return

        try:
            self._executor.submit(
                self._execute_task,
                tid,
                file_path,
                eff_mode,
                eff_tenant_code,
                eff_disabled,
                bool(preprocess),
                eff_custom,
                eff_side,
                eff_scene,
                eff_meta,
                eff_stance_ctx,
            )
        except Exception:
            with self._lock:
                self._in_flight.discard(tid)
                self._lock.notify_all()
            raise

    def _reused_pending_row(self, task_id: int) -> bool:
        """T35：检查 _completed_ids 命中的 id 是否为"删除后复用"的新 pending 行。"""
        try:
            session = self.session_factory()
            try:
                row = session.query(ReviewTask).filter_by(id=int(task_id)).first()
                return row is not None and row.status == 'pending'
            finally:
                session.close()
        except Exception:
            return False

    def discard_task_records(self, task_id: int) -> None:
        """T35 / v2.0.39：删行或原地重审/重试时清理去重集合、进度缓存与旧终态广播帧。

        背景：SQLite rowid 复用以及原地 recheck/retry 时，必须同时清掉
        _completed_ids / Redis 去重集 / _max_progress 与 broadcaster._latest 旧终态帧，
        防止 submit_task 幂等跳过或详情页重连 SSE 立即收到旧 done/failed 帧而秒断。
        """
        tid = int(task_id)
        self.broadcaster.clear(tid)
        with self._lock:
            self._completed_ids.discard(tid)
            if self._redis is not None:
                self._redis.srem(self._redis_completed, tid)
                self._redis.srem(self._redis_queued, tid)
            self._in_flight.discard(tid)
            self._max_progress.pop(tid, None)
            # T75：删除前后若仍有在途线程，先置中断令其即刻失效；
            # 令牌本身由 worker 的 finally 按实例比对清理（不在此 pop，防止丢信号）。
            ev = self._cancel_flags.get(tid)
            if ev is not None:
                ev.set()
            self._lock.notify_all()

    # ── T75 协作式中断：排队/运行中任务可被用户取消 ──────────────────

    def request_cancel(self, task_id: int) -> bool:
        """向在途/排队任务发送协作式中断信号（幂等）。

        返回 True 表示命中本进程登记的任务；False 表示该任务不在本进程队列
        （例如服务重启后遗留的 pending 行，由取消接口直接落库 failed 即可）。
        """
        tid = int(task_id)
        with self._lock:
            ev = self._cancel_flags.get(tid)
            if ev is None:
                return False
            ev.set()
            return True

    def is_cancel_requested(self, task_id: int) -> bool:
        """查询任务是否已收到中断指令。"""
        tid = int(task_id)
        with self._lock:
            ev = self._cancel_flags.get(tid)
            return bool(ev is not None and ev.is_set())

    def check_cancelled(self, task_id: int) -> None:
        """中断检查点：命中即抛 ReviewCancelled，由调用方按取消收尾（不写半程结果）。"""
        if self.is_cancel_requested(task_id):
            raise ReviewCancelled('用户中断')

    def _redis_submit(self, task_id: int, file_path: str, mode: str,
                      tenant_code: str, disabled_rule_ids: list,
                      preprocess: bool, custom_rules: list = None,
                      our_side: str = None, business_scene: str = 'general',
                      meta_overrides: dict = None, stance_context: dict = None) -> bool:
        """T41：Redis 队列入队（幂等：queued/completed 双 SET 去重）。

        返回 True=已入队；False=幂等去重跳过（T75 起供调用方回收在途占位）。"""
        if self._redis.sismember(self._redis_completed, task_id):
            if not self._reused_pending_row(task_id):
                return False
            self._redis.srem(self._redis_completed, task_id)
        if self._redis.sismember(self._redis_queued, task_id):
            return False
        payload = json.dumps({
            'task_id': task_id,
            'file_path': file_path,
            'mode': mode,
            'tenant_code': tenant_code,
            'disabled_rule_ids': disabled_rule_ids,
            'custom_rules': custom_rules,
            'preprocess': preprocess,
            'our_side': our_side,
            'business_scene': business_scene,
            'meta_overrides': meta_overrides,
            'stance_context': stance_context,
        })
        pipe = self._redis.pipeline()
        pipe.sadd(self._redis_queued, task_id)
        pipe.rpush(self._redis_qkey, payload)
        pipe.execute()
        return True

    def _redis_consume_loop(self) -> None:
        """T41：消费者线程——BLPOP 认领任务负载后交本实例线程池执行。

        Redis 异常时退避 1 秒重试（连接恢复后自动续跑）；shutdown 置位
        后退出。SSE 进度广播仍为进程内（跨实例广播列入后续候选）。"""
        while not self._shutdown:
            try:
                item = self._redis.blpop(self._redis_qkey, timeout=1)
            except Exception:
                time.sleep(1)
                continue
            if not item:
                continue
            try:
                payload = json.loads(item[1])
                tid = int(payload['task_id'])
            except Exception:
                continue
            self._redis.srem(self._redis_queued, tid)
            with self._lock:
                if self._shutdown:
                    break
                self._in_flight.add(tid)
                self._max_progress.setdefault(tid, 0)
                # T75：保留生产者入队时创建的令牌（排队期间取消可立即置位）
                self._cancel_flags.setdefault(tid, threading.Event())
            self._executor.submit(
                self._execute_task, tid, payload['file_path'],
                payload['mode'], payload['tenant_code'],
                payload['disabled_rule_ids'], bool(payload['preprocess']),
                payload.get('custom_rules'),
                payload.get('our_side'),
                payload.get('business_scene') or 'general',
                payload.get('meta_overrides'),
                payload.get('stance_context'))

    def submit_batch(self, specs: list[dict]) -> list[int]:
        """批量入队（T21 批量审查用）：specs 每项为 submit_task 的关键字参数
        （task_id/file_path/mode/...），返回实际入队的 task_id 列表。"""
        if not specs:
            return []
        submitted_ids: list[int] = []
        for spec in specs:
            if not isinstance(spec, dict) or 'task_id' not in spec or 'file_path' not in spec:
                continue
            tid = int(spec['task_id'])
            with self._lock:
                already_active = (
                    self._shutdown
                    or tid in self._in_flight
                    or tid in self._completed_ids
                )
            if already_active:
                continue
            self.submit_task(
                task_id=tid,
                file_path=spec['file_path'],
                mode=spec.get('mode', 'rules'),
                tenant_db_id=spec.get('tenant_db_id'),
                tenant_code=spec.get('tenant_code', 'default'),
                disabled_rule_ids=spec.get('disabled_rule_ids'),
                custom_rules=spec.get('custom_rules'),
                preprocess=bool(spec.get('preprocess', False)),
                our_side=spec.get('our_side'),
                business_scene=spec.get('business_scene', 'general'),
                meta_overrides=spec.get('meta_overrides'),
                stance_context=spec.get('stance_context'),
            )
            submitted_ids.append(tid)
        return submitted_ids

    def _next_monotonic_progress(self, task_id: int, raw_progress: int) -> int:
        """确保同一 task_id 的 progress 严格单调不回退（0~100）。"""
        clamped = max(0, min(100, int(raw_progress)))
        with self._lock:
            prev = self._max_progress.get(task_id, 0)
            curr = max(prev, clamped)
            self._max_progress[task_id] = curr
            return curr

    def _update_task_step_in_db(self, task_id: int, status: str, current_step: Optional[str]) -> None:
        """使用独立短 Session 更新 ReviewTask 的 status 与 current_step。"""
        session = self.session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is not None:
                task.status = status
                if current_step is not None:
                    task.current_step = current_step
                session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()

    def _is_current_run(self, task_id: int, cancel_ev: Optional[threading.Event]) -> bool:
        """T75：当前线程持有的中断令牌是否仍是该任务的最新一轮（防旧线程误伤新任务）。

        SQLite rowid 删除后可复用：取消后立即删除并重新上传，新任务可能复用小
        id 并创建新令牌；旧线程收尾时不得把新行标成 failed。
        """
        if cancel_ev is None:
            return True
        with self._lock:
            return self._cancel_flags.get(int(task_id)) is cancel_ev

    def _mark_task_failed(self, task_id: int, last_step_holder: dict, err_text: str,
                          cancel_ev: Optional[threading.Event] = None) -> None:
        """T75：把任务落为 failed 并广播终态帧（执行失败与用户中断共用，幂等）。

        任务行已被删除时静默跳过；DB 写失败也不影响 SSE 终态广播。
        若本轮令牌已被新一轮运行替换（id 复用），直接放弃，不写新任务。
        """
        if not self._is_current_run(task_id, cancel_ev):
            return
        failed_step = (
            last_step_holder['step']
            if last_step_holder.get('step') in CURRENT_STEPS
            else 'PARSE'
        )
        curr_prog = self._next_monotonic_progress(
            task_id, _step_to_progress(failed_step, 'failed')
        )

        session = self.session_factory()
        try:
            task_row = session.query(ReviewTask).filter_by(id=task_id).first()
            if task_row is not None:
                task_row.status = 'failed'
                task_row.current_step = failed_step
                task_row.error_msg = err_text
                task_row.elapsed_sec = last_step_holder.get('elapsed', 0.0)
                session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()

        failed_frame = TaskProgressMessage(
            task_id=task_id,
            status='failed',
            current_step=failed_step,
            step_status='failed',
            progress=curr_prog,
            detail=f'审查中断：{err_text}',
            elapsed_sec=last_step_holder.get('elapsed', 0.0),
            error=err_text,
        )
        self.broadcaster.publish(task_id, failed_frame)

    def _execute_task(self, task_id: int, file_path: str, mode: str,
                      tenant_code: str, disabled_rule_ids: list,
                      preprocess: bool, custom_rules: list = None,
                      our_side: str = None, business_scene: str = 'general',
                      meta_overrides: dict = None, stance_context: dict = None) -> None:
        """线程体（在 worker 线程执行，绝不向调用方抛异常）。"""
        last_step_holder = {'step': 'PARSE', 'elapsed': 0.0}

        # T75：取本次运行的中断令牌（正常路径由 submit_task 创建；直接调用兜底新建）
        with self._lock:
            cancel_ev = self._cancel_flags.get(int(task_id))
            if cancel_ev is None:
                cancel_ev = threading.Event()
                self._cancel_flags[int(task_id)] = cancel_ev

        def _on_step(step_name: str, step_status: str, detail: str, elapsed: float):
            # T75：取消后不再写 running、不再发帧——防止把取消接口已置的
            # failed('用户中断') 状态翻回 running
            if cancel_ev.is_set():
                return
            valid_step = step_name if step_name in CURRENT_STEPS else last_step_holder['step']
            valid_step_status = step_status if step_status in STEP_STATUSES else 'running'
            last_step_holder['step'] = valid_step
            last_step_holder['elapsed'] = round(float(elapsed or 0.0), 2)

            raw_prog = _step_to_progress(valid_step, valid_step_status)
            mono_prog = self._next_monotonic_progress(task_id, raw_prog)

            # 更新 DB current_step（每步一次短事务写）
            self._update_task_step_in_db(task_id, status='running', current_step=valid_step)

            # 注意：on_step 出现 step_status=='failed' 时，最终 task 级 failed 帧由外层 except 统一发送，
            # 或者在此发送 running/failed 过渡帧；为保证收帧序列干净且与规格 ②/⑤ 完全对齐：
            if valid_step_status == 'failed':
                return

            frame = TaskProgressMessage(
                task_id=task_id,
                status='running',
                current_step=valid_step,
                step_status=valid_step_status,
                progress=mono_prog,
                detail=str(detail or ''),
                elapsed_sec=last_step_holder['elapsed'],
                error=None,
            )
            self.broadcaster.publish(task_id, frame)

        try:
            # a. 标记 DB status='running'；若任务在 DB 中已是 done 则幂等跳过
            task_creator_id: Optional[int] = None
            session = self.session_factory()
            try:
                task_row = session.query(ReviewTask).filter_by(id=task_id).first()
                if task_row is None:
                    # T75：任务行已被删除（取消后立即删除）——直接退出，不写任何结果
                    return
                if task_row.status in ('done', 'failed'):
                    # T75：failed 也视为终态——排队期间被取消的任务不启动；
                    # done 保持既有幂等保护（含 Redis 完成集补齐）
                    if task_row.status == 'done':
                        with self._lock:
                            self._completed_ids.add(task_id)
                            if self._redis is not None:
                                self._redis.sadd(self._redis_completed, task_id)
                    return
                if cancel_ev.is_set():
                    # T75：已收到中断指令——不启动（终态由取消接口落库）
                    return
                if task_row is not None:
                    task_creator_id = task_row.creator_id
                    task_row.status = 'running'
                    if not task_row.tenant_id:
                        pass
                    # 若调用方未传具体 tenant_code（仍为 'default'），尝试从关联 Tenant 读取 code
                    if tenant_code == 'default' and task_row.tenant is not None and task_row.tenant.code:
                        tenant_code = task_row.tenant.code
                    session.commit()
            except Exception:
                session.rollback()
            finally:
                session.close()

            # b. 调用 core.orchestrator.run_review
            run_kwargs = {
                'file_path': file_path,
                'use_llm': (mode == 'llm'),
                'on_step': _on_step,
                'preprocess': preprocess,
                'tenant_id': tenant_code,
                'disabled_rule_ids': disabled_rule_ids,
                'custom_rules': custom_rules,
                # T75：节点边界检查中断；默认不传时 orchestrator 行为完全不变
                'should_cancel': cancel_ev.is_set,
            }
            if mode == 'llm' and task_creator_id is not None:
                user_client = resolve_user_llm_client_by_user_id(self.session_factory, task_creator_id)
                if user_client is not None:
                    run_kwargs['client'] = user_client
            if our_side or (business_scene and business_scene != 'general') or meta_overrides or stance_context:
                run_kwargs['our_side'] = our_side
                run_kwargs['business_scene'] = business_scene
                run_kwargs['meta_overrides'] = meta_overrides
                if stance_context:
                    run_kwargs['stance_context'] = stance_context
            result = run_review(**run_kwargs)

            # T75：LLM 长调用返回后、落库前再次检查中断——绝不写入半程 findings
            self.check_cancelled(task_id)

            # c. 成功：按 tenant_code 调用 apply_feedback 分级后写入 ReviewFinding
            active_list, suppressed_list = apply_feedback(
                list(result.findings or []),
                tenant_id=tenant_code,
            )

            finding_rows_data = []
            for f in active_list:
                finding_rows_data.append((f, 'active'))
            for f in suppressed_list:
                finding_rows_data.append((f, 'suppressed'))

            # 保持原 severity/pos 排序顺序
            sev_rank = {'high': 0, 'medium': 1, 'low': 2}
            finding_rows_data.sort(
                key=lambda pair: (sev_rank.get(getattr(pair[0], 'severity', 'low'), 3), getattr(pair[0], 'pos', -1))
            )

            h_cnt = sum(1 for f, _ in finding_rows_data if getattr(f, 'severity', '') == 'high')
            m_cnt = sum(1 for f, _ in finding_rows_data if getattr(f, 'severity', '') == 'medium')
            l_cnt = sum(1 for f, _ in finding_rows_data if getattr(f, 'severity', '') == 'low')

            stats = result.stats or {}
            total_elapsed = float(stats.get('elapsed_sec', last_step_holder['elapsed']) or 0.0)

            session = self.session_factory()
            try:
                task_row = session.query(ReviewTask).filter_by(id=task_id).first()
                if task_row is not None:
                    # T75：取消接口可能已把本任务置为 failed('用户中断')——
                    # 此时绝不覆盖为 done / 写入半程 findings
                    if cancel_ev.is_set() or (
                        task_row.status == 'failed'
                        and (task_row.error_msg or '') == '用户中断'
                    ):
                        raise ReviewCancelled('用户中断')
                    # 清理可能残留的旧 findings（确保幂等不翻倍）
                    session.query(ReviewFinding).filter_by(task_id=task_id).delete()
                    for f, f_status in finding_rows_data:
                        rf = ReviewFinding(
                            task_id=task_id,
                            rule_id=str(getattr(f, 'rule_id', '') or ''),
                            rule_name=str(getattr(f, 'rule_name', '') or ''),
                            severity=str(getattr(f, 'severity', 'low') or 'low'),
                            category=getattr(f, 'category', None),
                            legal_basis=getattr(f, 'legal_basis', None),
                            clause_no=getattr(f, 'clause_no', None),
                            quote=getattr(f, 'quote', None),
                            message=str(getattr(f, 'message', '') or ''),
                            suggestion=getattr(f, 'suggestion', None),
                            pos=int(getattr(f, 'pos', -1) if getattr(f, 'pos', None) is not None else -1),
                            status=f_status,
                        )
                        session.add(rf)

                    task_row.status = 'done'
                    task_row.current_step = 'REPORT'
                    task_row.pages = int(stats.get('pages', 1) or 1)
                    task_row.chars = int(stats.get('chars', 0) or 0)
                    task_row.high_count = h_cnt
                    task_row.medium_count = m_cnt
                    task_row.low_count = l_cnt
                    task_row.cost = float(stats.get('cost', 0.0) or 0.0)
                    task_row.elapsed_sec = total_elapsed
                    task_row.error_msg = None
                    # T75：提交前最后一次检查（取消请求落在写入窗口内则不落 done）
                    if cancel_ev.is_set():
                        raise ReviewCancelled('用户中断')
                    session.commit()
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

            with self._lock:
                self._completed_ids.add(task_id)
                if self._redis is not None:
                    self._redis.sadd(self._redis_completed, task_id)
                self._max_progress[task_id] = 100

            done_frame = TaskProgressMessage(
                task_id=task_id,
                status='done',
                current_step='REPORT',
                step_status='done',
                progress=100,
                detail=f'审查完成：共发现 {len(finding_rows_data)} 处风险（高危 {h_cnt} / 中危 {m_cnt} / 低危 {l_cnt}）',
                elapsed_sec=round(total_elapsed, 2),
                error=None,
            )
            self.broadcaster.publish(task_id, done_frame)

        except ReviewCancelled:
            # T75：用户主动中断（orchestrator 检查点或落库前守卫抛出）
            self._mark_task_failed(task_id, last_step_holder, '用户中断', cancel_ev)

        except Exception as e:
            err_text = '用户中断' if cancel_ev.is_set() else (
                str(e) or '审查执行过程中发生未知错误'
            )
            self._mark_task_failed(task_id, last_step_holder, err_text, cancel_ev)

        finally:
            with self._lock:
                self._in_flight.discard(task_id)
                # T75：按 Event 实例比对清理，防旧线程误删新一轮重跑令牌
                if self._cancel_flags.get(int(task_id)) is cancel_ev:
                    self._cancel_flags.pop(int(task_id), None)
                self._lock.notify_all()
            cache_mod.invalidate_dashboard()

    def wait_all(self, timeout: float = 60.0) -> bool:
        """测试辅助：阻塞等待队列清空且全部在途任务结束，超时返回 False。"""
        deadline = time.monotonic() + float(timeout)
        with self._lock:
            while self._in_flight:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._lock.wait(timeout=min(0.1, remaining))
            return True

    def shutdown(self, wait: bool = True) -> None:
        """优雅停机：不再接受新任务，等待在途任务完成（wait=True）后关线程池。"""
        with self._lock:
            self._shutdown = True
        if wait:
            self.wait_all(timeout=30.0)
        self._executor.shutdown(wait=wait)


# 模块级单例（FastAPI 多路由共享同一 worker 与广播总线；测试可重置）
_worker_singleton: Optional[TaskWorker] = None
_worker_lock = threading.Lock()


def get_worker(session_factory=None, max_workers: int = 4) -> TaskWorker:
    """返回模块级 TaskWorker 单例（首次调用时创建并启动）；测试如需隔离，
    可直接构造新 TaskWorker 实例并用 reset_worker 清理单例。"""
    global _worker_singleton
    with _worker_lock:
        if _worker_singleton is None:
            _worker_singleton = TaskWorker(
                session_factory=session_factory,
                max_workers=max_workers,
            )
        return _worker_singleton


def reset_worker() -> None:
    """关闭并清空单例（测试 teardown 用；生产不调用）。"""
    global _worker_singleton
    with _worker_lock:
        old = _worker_singleton
        _worker_singleton = None
    if old is not None:
        old.shutdown(wait=True)