# -*- coding: utf-8 -*-
"""T20 单元测试：异步任务队列 TaskWorker + SSE 实时进度广播器 ProgressBroadcaster（共 12 个纯离线用例）。"""
import json
from pathlib import Path
import queue

from pydantic import ValidationError
import pytest

from backend.database import get_session_factory, init_db
from backend.models import ReviewFinding, ReviewTask, Tenant
from backend.schemas import (
    CURRENT_STEPS,
    STEP_STATUSES,
    TASK_STATUSES,
    TaskProgressMessage,
)
from backend.worker import (
    ProgressBroadcaster,
    TaskWorker,
    _step_to_progress,
    get_worker,
    reset_worker,
)
import core.feedback as feedback_mod
from core.feedback import add_feedback
from core.feedback import init_db as init_fb_db

SAMPLE_CONTRACT_TEXT = (
    "技术开发与服务合同\n"
    "合同编号：HT-2026-200\n"
    "甲方：北京市星辰数字科技有限公司\n"
    "乙方：上海市云帆智能软件有限公司\n\n"
    "第一条 项目内容\n"
    "乙方为甲方开发智能合同审查系统，合同总价人民币伍拾万元整（¥480,000.00）。\n\n"
    "第二条 付款与定金\n"
    "甲方于合同签订后支付合同总额30%的定金，尾款于验收后180日内付清。\n\n"
    "第三条 知识产权与解除\n"
    "本合同研发成果的知识产权归甲方所有。甲方有权随时解除本合同，且对间接损失概不负责。\n\n"
    "第四条 违约责任与争议解决\n"
    "任何一方违约应支付合同总额50%的违约金，逾期付款每日按万分之八计息。"
    "争议提交上海市浦东新区人民法院诉讼解决。\n"
)


@pytest.fixture()
def worker_env(tmp_path, monkeypatch):
    """在 tmp_path 下隔离创建 enterprise 数据库、feedback 记忆库、样例合同文件与 TaskWorker 实例。"""
    db_file = tmp_path / "test_enterprise.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    # 隔离 feedback.db 避免污染仓库真实 data/feedback.db
    fb_file = tmp_path / "test_feedback.db"
    init_fb_db(str(fb_file))
    monkeypatch.setattr(feedback_mod, "DB_PATH", fb_file)

    contract_file = tmp_path / "sample_contract.txt"
    # newline='\n'：禁用 Windows 下 write_text 默认的 \n→\r\n 转换，
    # 否则文件多出与行数等量的 \r，chars 计数断言（len(内存串)）失配
    contract_file.write_text(SAMPLE_CONTRACT_TEXT, encoding="utf-8", newline="\n")

    worker = TaskWorker(session_factory=SessionLocal, max_workers=2)
    yield {
        "engine": engine,
        "SessionLocal": SessionLocal,
        "contract_file": str(contract_file),
        "fb_file": str(fb_file),
        "worker": worker,
        "tmp_path": tmp_path,
    }
    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def _create_pending_task(SessionLocal, file_path: str, title: str = "测试任务",
                         tenant_code: str = "dept_legal") -> tuple[int, int]:
    """在 DB 中创建一条 status='pending' 的 ReviewTask，返回 (task_id, tenant_id)。"""
    with SessionLocal() as session:
        tenant = session.query(Tenant).filter_by(code=tenant_code).first()
        if tenant is None:
            tenant = Tenant(code=tenant_code, name=tenant_code)
            session.add(tenant)
            session.flush()
        task = ReviewTask(
            title=title,
            file_name=Path(file_path).name,
            file_path=file_path,
            mode='rules',
            status='pending',
            tenant_id=tenant.id,
        )
        session.add(task)
        session.commit()
        return task.id, tenant.id


def _drain_queue(q: queue.Queue) -> list[TaskProgressMessage]:
    frames = []
    while True:
        try:
            frames.append(q.get_nowait())
        except queue.Empty:
            break
    return frames


def test_submit_task_persists_done_and_findings(worker_env):
    """① 提交任务 -> wait_all -> DB status='done'，findings 落库且关键字段齐全非空。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    task_id, _ = _create_pending_task(SessionLocal, c_file, title="单任务全流程")
    worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
    assert worker.wait_all(timeout=15.0) is True

    with SessionLocal() as session:
        task = session.query(ReviewTask).filter_by(id=task_id).first()
        assert task is not None
        assert task.status == 'done'
        assert task.current_step == 'REPORT'
        assert task.pages >= 1
        assert task.chars == len(SAMPLE_CONTRACT_TEXT)
        assert task.elapsed_sec is not None and task.elapsed_sec >= 0.0

        findings = session.query(ReviewFinding).filter_by(task_id=task_id).all()
        assert len(findings) >= 5
        for f in findings:
            assert f.rule_id and f.rule_name
            assert f.severity in ('high', 'medium', 'low')
            assert f.message
            assert f.status in ('active', 'suppressed', 'confirmed')


def test_sse_frame_sequence_and_json_contract(worker_env):
    """② SSE 帧序列：subscribe 后提交，收帧恰为 PARSE->SPLIT->RULE_CHECK->REPORT 各(running,done) + 末帧 done(100)。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    task_id, _ = _create_pending_task(SessionLocal, c_file, title="SSE序列测试")
    sub_q = worker.broadcaster.subscribe(task_id)
    try:
        worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
        assert worker.wait_all(timeout=15.0) is True
        frames = _drain_queue(sub_q)
    finally:
        worker.broadcaster.unsubscribe(task_id, sub_q)

    # 校验序列：4 个步骤各 (running, done) = 8 帧，外加最终 task status='done' 收尾帧 = 9 帧
    expected_triplets = [
        ('running', 'PARSE', 'running'),
        ('running', 'PARSE', 'done'),
        ('running', 'SPLIT', 'running'),
        ('running', 'SPLIT', 'done'),
        ('running', 'RULE_CHECK', 'running'),
        ('running', 'RULE_CHECK', 'done'),
        ('running', 'REPORT', 'running'),
        ('running', 'REPORT', 'done'),
        ('done', 'REPORT', 'done'),
    ]
    actual_triplets = [(f.status, f.current_step, f.step_status) for f in frames]
    assert actual_triplets == expected_triplets

    # 校验每帧序列化为 JSON 后八字段齐全且枚举值合法
    required_keys = {
        'task_id', 'status', 'current_step', 'step_status',
        'progress', 'detail', 'elapsed_sec', 'error',
    }
    for f in frames:
        payload = json.loads(f.model_dump_json())
        assert set(payload.keys()) == required_keys
        assert payload['task_id'] == task_id
        assert payload['status'] in TASK_STATUSES
        assert payload['current_step'] in CURRENT_STEPS
        assert payload['step_status'] in STEP_STATUSES


def test_progress_monotonic_and_ends_at_100(worker_env):
    """③ progress 单调不回退且末帧恰为 100；同时校验 _step_to_progress 线性映射。"""
    assert _step_to_progress('REPORT', 'done') == 100
    assert _step_to_progress('PREPROCESS', 'waiting') == 0
    assert _step_to_progress('PARSE', 'running') < _step_to_progress('PARSE', 'done')

    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    task_id, _ = _create_pending_task(SessionLocal, c_file, title="进度单调测试")
    sub_q = worker.broadcaster.subscribe(task_id)
    worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
    assert worker.wait_all(timeout=15.0) is True
    frames = _drain_queue(sub_q)
    worker.broadcaster.unsubscribe(task_id, sub_q)

    progress_list = [f.progress for f in frames]
    assert progress_list == sorted(progress_list)
    assert progress_list[-1] == 100


def test_latest_frame_replay_without_subscriber(worker_env):
    """④ 断线补发：无任何前端订阅者时执行完毕，latest(task_id) 仍能拿到最终 done(100) 帧。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    task_id, _ = _create_pending_task(SessionLocal, c_file, title="无订阅者补发")
    worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
    assert worker.wait_all(timeout=15.0) is True

    last_frame = worker.broadcaster.latest(task_id)
    assert last_frame is not None
    assert last_frame.status == 'done'
    assert last_frame.progress == 100


def test_failed_task_updates_db_and_broadcasts_error(worker_env):
    """⑤ 失败路径：提交不存在的文件路径 -> DB status='failed' + error_msg 非空 + SSE failed 帧含 error。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    missing_path = str(worker_env["tmp_path"] / "non_existent_contract.docx")

    task_id, _ = _create_pending_task(SessionLocal, missing_path, title="失败任务测试")
    sub_q = worker.broadcaster.subscribe(task_id)
    worker.submit_task(task_id=task_id, file_path=missing_path, mode='rules')
    assert worker.wait_all(timeout=15.0) is True
    frames = _drain_queue(sub_q)
    worker.broadcaster.unsubscribe(task_id, sub_q)

    with SessionLocal() as session:
        task = session.query(ReviewTask).filter_by(id=task_id).first()
        assert task.status == 'failed'
        assert task.error_msg and len(task.error_msg) > 0

    assert frames[-1].status == 'failed'
    assert frames[-1].step_status == 'failed'
    assert frames[-1].error and len(frames[-1].error) > 0


def test_submit_batch_concurrent_execution(worker_env):
    """⑥ 批量并发调度：submit_batch 一次提交 3 个任务 -> wait_all -> 3 个任务全部 done。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    specs = []
    task_ids = []
    for i in range(3):
        tid, _ = _create_pending_task(SessionLocal, c_file, title=f"批量任务-{i + 1}")
        task_ids.append(tid)
        specs.append({
            'task_id': tid,
            'file_path': c_file,
            'mode': 'rules',
            'tenant_code': 'dept_legal',
        })

    enqueued = worker.submit_batch(specs)
    assert enqueued == task_ids
    assert worker.wait_all(timeout=20.0) is True

    with SessionLocal() as session:
        for tid in task_ids:
            t = session.query(ReviewTask).filter_by(id=tid).first()
            assert t.status == 'done'
            assert len(t.findings) >= 5


def test_feedback_suppression_tenant_isolation_in_worker(worker_env):
    """⑦ 记忆分级联动与多租户隔离：t1 标记某 quote 为误报 -> t1 任务入库为 suppressed，t2 任务仍为 active。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    # 先跑一次获取 penalty_over_limit 的精确 quote
    t0_id, _ = _create_pending_task(SessionLocal, c_file, title="探针任务", tenant_code="dept_legal")
    worker.submit_task(task_id=t0_id, file_path=c_file, mode='rules', tenant_code="dept_legal")
    assert worker.wait_all(timeout=15.0) is True

    with SessionLocal() as session:
        sample_finding = (
            session.query(ReviewFinding)
            .filter_by(task_id=t0_id, rule_id='penalty_over_limit')
            .first()
        )
        assert sample_finding is not None
        target_quote = sample_finding.quote

    # 在租户 t1 下将该条款标记为 false_positive
    add_feedback('penalty_over_limit', target_quote, 'false_positive', tenant_id='dept_procurement')

    t1_id, _ = _create_pending_task(SessionLocal, c_file, title="采购部任务", tenant_code="dept_procurement")
    t2_id, _ = _create_pending_task(SessionLocal, c_file, title="销售部任务", tenant_code="dept_sales")

    worker.submit_task(task_id=t1_id, file_path=c_file, mode='rules', tenant_code='dept_procurement')
    worker.submit_task(task_id=t2_id, file_path=c_file, mode='rules', tenant_code='dept_sales')
    assert worker.wait_all(timeout=15.0) is True

    with SessionLocal() as session:
        f_t1 = (
            session.query(ReviewFinding)
            .filter_by(task_id=t1_id, rule_id='penalty_over_limit')
            .first()
        )
        f_t2 = (
            session.query(ReviewFinding)
            .filter_by(task_id=t2_id, rule_id='penalty_over_limit')
            .first()
        )
        assert f_t1.status == 'suppressed'
        assert f_t2.status == 'active'


def test_task_severity_counts_match_persisted_findings(worker_env):
    """⑧ high/medium/low_count 与入库 findings 实际严重度分布严格一致。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    task_id, _ = _create_pending_task(SessionLocal, c_file, title="计数分布测试")
    worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
    assert worker.wait_all(timeout=15.0) is True

    with SessionLocal() as session:
        task = session.query(ReviewTask).filter_by(id=task_id).first()
        findings = task.findings
        assert task.high_count == sum(1 for f in findings if f.severity == 'high')
        assert task.medium_count == sum(1 for f in findings if f.severity == 'medium')
        assert task.low_count == sum(1 for f in findings if f.severity == 'low')


def test_duplicate_submit_task_idempotent(worker_env):
    """⑨ 幂等提交：同一 task_id 连续 submit 两次（以及完成后再 submit），findings 绝不翻倍。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    c_file = worker_env["contract_file"]

    task_id, _ = _create_pending_task(SessionLocal, c_file, title="重复提交幂等")
    worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
    worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
    assert worker.wait_all(timeout=15.0) is True

    with SessionLocal() as session:
        count_after_first = session.query(ReviewFinding).filter_by(task_id=task_id).count()

    # 完成后再次重复提交，同样应被幂等忽略
    worker.submit_task(task_id=task_id, file_path=c_file, mode='rules')
    assert worker.wait_all(timeout=10.0) is True

    with SessionLocal() as session:
        count_after_second = session.query(ReviewFinding).filter_by(task_id=task_id).count()

    assert count_after_first > 0
    assert count_after_first == count_after_second


def test_unsubscribe_stops_receiving_and_is_idempotent():
    """⑩ unsubscribe 后 publish 不再收到帧，且重复 unsubscribe 静默不抛异常。"""
    broadcaster = ProgressBroadcaster()
    q = broadcaster.subscribe(999)
    broadcaster.unsubscribe(999, q)
    broadcaster.unsubscribe(999, q)  # 重复注销不报错

    msg = TaskProgressMessage(
        task_id=999,
        status='running',
        current_step='PARSE',
        step_status='running',
        progress=20,
        detail='解析中',
    )
    broadcaster.publish(999, msg)
    assert q.empty()
    assert broadcaster.latest(999) == msg


def test_multiple_subscribers_and_schema_validation():
    """⑪ 多订阅者同时收到同一帧；TaskProgressMessage 对 progress>100 校验拒绝。"""
    broadcaster = ProgressBroadcaster()
    q1 = broadcaster.subscribe(888)
    q2 = broadcaster.subscribe(888)

    msg = TaskProgressMessage(
        task_id=888,
        status='done',
        current_step='REPORT',
        step_status='done',
        progress=100,
        detail='完成',
    )
    broadcaster.publish(888, msg)
    assert q1.get_nowait() == msg
    assert q2.get_nowait() == msg

    with pytest.raises(ValidationError):
        TaskProgressMessage(
            task_id=888,
            status='running',
            current_step='PARSE',
            step_status='running',
            progress=120,
        )


def test_worker_singleton_get_and_reset(worker_env):
    """⑫ 模块级单例 get_worker / reset_worker 生命周期测试。"""
    reset_worker()
    w1 = get_worker(session_factory=worker_env["SessionLocal"], max_workers=2)
    w2 = get_worker()
    assert w1 is w2
    reset_worker()
    w3 = get_worker(session_factory=worker_env["SessionLocal"], max_workers=2)
    assert w3 is not w1
    reset_worker()

# ── T35 边界修复：worker 去重集合 × SQLite rowid 复用 ────────────────

def test_13_id_reuse_after_delete_allows_resubmission(worker_env):
    """⑬ T35 复现用例：任务 done → 行被删除 → 新行复用同一 id 重新建档 →
    submit_task 必须放行执行（修复前被内存 _completed_ids 静默跳过、永远 pending）。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    contract_path = worker_env["contract_file"]

    tid, tenant_id = _create_pending_task(SessionLocal, contract_path, title="第一轮任务")
    worker.submit_task(task_id=tid, file_path=contract_path, tenant_db_id=tenant_id)
    worker.wait_all(timeout=60)
    with SessionLocal() as session:
        assert session.query(ReviewTask).filter_by(id=tid).one().status == "done"

    # 模拟 T30 删除任务行（ORM delete 触发级联删 findings，此时 SQLite rowid 空出）
    with SessionLocal() as session:
        row = session.get(ReviewTask, tid)
        session.delete(row)
        session.commit()

    # 模拟 rowid 复用：新行显式插入同一 id（status='pending'）
    with SessionLocal() as session:
        reused = ReviewTask(
            id=tid, title="复用 id 的第二轮任务", file_name="sample_contract.txt",
            file_path=contract_path, mode="rules", status="pending",
            tenant_id=tenant_id,
        )
        session.add(reused)
        session.commit()

    # 修复前：submit_task 命中 _completed_ids 直接 return → 永远 pending
    worker.submit_task(task_id=tid, file_path=contract_path, tenant_db_id=tenant_id)
    worker.wait_all(timeout=60)
    with SessionLocal() as session:
        assert session.query(ReviewTask).filter_by(id=tid).one().status == "done"


def test_14_discard_task_records_clears_dedupe_set(worker_env):
    """⑭ T35：discard_task_records 清理内存去重/进度集合（路由删除任务的挂钩）。"""
    SessionLocal = worker_env["SessionLocal"]
    worker = worker_env["worker"]
    contract_path = worker_env["contract_file"]

    tid, tenant_id = _create_pending_task(SessionLocal, contract_path, title="待清理任务")
    worker.submit_task(task_id=tid, file_path=contract_path, tenant_db_id=tenant_id)
    worker.wait_all(timeout=60)
    assert tid in worker._completed_ids  # 前置：done 后进入"已完成"记忆集

    worker.discard_task_records(tid)
    assert tid not in worker._completed_ids
    assert tid not in worker._in_flight
    assert tid not in worker._max_progress

