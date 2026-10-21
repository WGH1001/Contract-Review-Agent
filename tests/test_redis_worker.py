# -*- coding: utf-8 -*-
"""T41 · Redis 队列/缓存回退与失效单测（FakeRedis 桩，无需真实 Redis 服务）。

覆盖 Gemini 硬约束 1/2 的可测部分：
    1. 无 REDIS_URL 环境：cache 层禁用、worker 回退进程内（零依赖回退）；
    2. FakeRedis 下：缓存读写/前缀删除/大盘缓存命中与主动失效；
    3. worker Redis 模式：_redis_submit 幂等入队 + discard 同步 SREM。
（Redis 真实消费与 15 份语料压测在容器联调阶段验证。）
"""
import pytest
from fastapi.testclient import TestClient

from backend import cache as cache_mod
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.worker import TaskWorker


class FakeRedis:
    """内存版 redis 客户端桩（实现 cache/worker 用到的最小接口）。"""

    def __init__(self):
        self.kv = {}
        self.sets = {}

    def ping(self):
        return True

    def get(self, k):
        return self.kv.get(k)

    def setex(self, k, ttl, v):
        self.kv[k] = v

    def delete(self, *ks):
        n = 0
        for k in ks:
            if k in self.kv:
                self.kv.pop(k)
                n += 1
            if k in self.sets:
                self.sets.pop(k)
                n += 1
        return n

    def sadd(self, k, v):
        s = self.sets.setdefault(k, set())
        if v in s:
            return 0
        s.add(v)
        return 1

    def srem(self, k, v):
        s = self.sets.get(k)
        if s and v in s:
            s.discard(v)
            return 1
        return 0

    def sismember(self, k, v):
        return v in self.sets.get(k, set())

    def scan_iter(self, match=None):
        prefix = (match or '*').rstrip('*')
        for k in list(self.kv):
            if k.startswith(prefix):
                yield k

    def rpush(self, k, v):
        self.kv.setdefault(k, []).append(v)

    def blpop(self, k, timeout=1):
        lst = self.kv.get(k)
        if lst:
            return (k, lst.pop(0))
        return None

    def pipeline(self):
        return _FakePipeline(self)


class _FakePipeline:
    """缓冲命令直到 execute() 一起应用（对齐 redis-py 语义）。"""

    def __init__(self, client):
        self._client = client
        self._ops = []

    def sadd(self, k, v):
        self._ops.append(('sadd', k, v))

    def rpush(self, k, v):
        self._ops.append(('rpush', k, v))

    def execute(self):
        for op, k, v in self._ops:
            if op == 'sadd':
                self._client.sadd(k, v)
            else:
                self._client.rpush(k, v)
        return True


@pytest.fixture()
def fake_redis():
    """注入 FakeRedis 并在用例结束后恢复零依赖回退态。"""
    fr = FakeRedis()
    cache_mod.reset_probe('redis://fake')
    cache_mod._CLIENT = fr
    cache_mod._ENABLED = True
    cache_mod._PROBED = True
    yield fr
    cache_mod.reset_probe('')
    cache_mod._CLIENT = None
    cache_mod._ENABLED = False
    cache_mod._PROBED = False


@pytest.fixture()
def api_env(tmp_path):
    """tmp 库 + 独立 worker + TestClient（同 test_backend_api 夹具模式）。"""
    db_file = tmp_path / "t41_enterprise.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker,
                     auto_init_db=False)
    client = TestClient(app)
    yield {"client": client, "worker": worker, "SessionLocal": SessionLocal}
    worker.shutdown(wait=False)


def test_01_cache_disabled_without_redis_url():
    """① 硬约束 1：未配置 REDIS_URL → cache 层禁用（零依赖回退）。"""
    cache_mod.reset_probe('')
    assert cache_mod.is_enabled() is False
    assert cache_mod.get_redis() is None
    assert cache_mod.cache_get('any:key') is None
    assert cache_mod.cache_set('any:key', {'a': 1}) is False
    assert cache_mod.cache_delete('any:key') == 0


def test_02_cache_roundtrip_and_prefix_delete(fake_redis):
    """② FakeRedis 下缓存读写 + 按前缀删除。"""
    assert cache_mod.is_enabled() is True
    assert cache_mod.cache_set('dashboard:stats:3', {'total_tasks': 7}) is True
    assert cache_mod.cache_get('dashboard:stats:3') == {'total_tasks': 7}
    assert cache_mod.cache_set('dashboard:stats:all', {'total_tasks': 9}) is True
    n = cache_mod.cache_delete_prefix('dashboard:stats')
    assert n == 2
    assert cache_mod.cache_get('dashboard:stats:3') is None


def test_03_dashboard_cache_hit_and_invalidation(fake_redis, api_env):
    """③ 硬约束 2：大盘 stats 走缓存 + invalidate 后重新计算。"""
    client = api_env['client']
    r1 = client.get('/api/dashboard/stats')
    assert r1.status_code == 200
    assert 'dashboard:stats:all' in fake_redis.kv, '首次请求应写入缓存'

    # 篡改缓存值 → 再次请求应命中缓存返回被篡改值（证明走了缓存）
    fake_redis.kv['dashboard:stats:all'] = '{"total_tasks": 999}'
    r2 = client.get('/api/dashboard/stats').json()
    assert r2['total_tasks'] == 999

    # 主动失效 → 重新计算，999 消失
    cache_mod.invalidate_dashboard()
    assert 'dashboard:stats:all' not in fake_redis.kv
    r3 = client.get('/api/dashboard/stats').json()
    assert r3['total_tasks'] != 999


def test_04_worker_redis_mode_submit_and_discard(fake_redis, api_env):
    """④ worker Redis 模式：_redis_submit 幂等入队 + discard 同步 SREM。"""
    worker = api_env['worker']
    assert worker._redis is fake_redis

    worker._redis_submit(101, 'data/uploads/a.docx', 'rules', 'default', None, False)
    payloads = fake_redis.kv.get('worker:task_queue', [])
    assert len(payloads) == 1
    assert fake_redis.sismember('worker:queued_ids', 101)

    # 重复提交被 queued SET 幂等拦截
    worker._redis_submit(101, 'data/uploads/a.docx', 'rules', 'default', None, False)
    assert len(fake_redis.kv.get('worker:task_queue', [])) == 1

    # 删除任务 → discard 同步清理两个 SET
    worker.discard_task_records(101)
    assert not fake_redis.sismember('worker:queued_ids', 101)
    assert not fake_redis.sismember('worker:completed_ids', 101)
