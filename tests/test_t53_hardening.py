# -*- coding: utf-8 -*-
"""T53 生产加固专项测试：版本统一 / 就绪探针 / 请求追踪与安全头 / 文档开关 /
登录防爆破限流 / AUTH_SECRET 强化。全部离线（tmp 库 + 进程内限流兜底）。"""
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import throttle as throttle_mod
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import RuleConfig, Tenant
from backend.version import APP_VERSION
from backend.worker import TaskWorker, reset_worker


@pytest.fixture()
def t53_env(tmp_path, monkeypatch):
    """T53 隔离环境：tmp 库 + 无 Redis + 清空限流状态 + 默认文档开。"""
    monkeypatch.delenv('REDIS_URL', raising=False)
    monkeypatch.delenv('ENABLE_API_DOCS', raising=False)
    monkeypatch.delenv('DEBUG', raising=False)
    monkeypatch.delenv('FRAME_ANCESTORS', raising=False)
    throttle_mod.reset_login_throttle()
    engine = init_db(f'sqlite:///{(tmp_path / "t53.db").as_posix()}', seed=True)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker,
                     auto_init_db=False)
    client = TestClient(app)
    yield {'client': client, 'SessionLocal': SessionLocal}
    worker.shutdown(wait=True)
    reset_worker()
    throttle_mod.reset_login_throttle()
    engine.dispose()


def test_01_version_unified_and_health_schema_unchanged(t53_env):
    """① 三处版本号统一为单一常量；/api/health 既有键零改动（只增不改）。"""
    client = t53_env['client']
    h = client.get('/api/health').json()
    assert h['version'] == APP_VERSION   # 统一性断言（版本字面量不钉死，随发版演进）
    assert set(h.keys()) >= {'status', 'service', 'version'}
    assert h['status'] == 'ok'
    m = client.get('/api/agent/manifest').json()
    assert m['version'] == APP_VERSION
    assert m['endpoints']['docs'] == '/docs'      # 默认文档开


def test_02_ready_probe_ok_and_503_on_db_failure(t53_env, monkeypatch):
    """② /api/health/ready：正常全绿（无 Redis 时如实报 in_memory）；
    DB 异常时 503 且 detail 只含组件级状态（不泄露堆栈）。"""
    client = t53_env['client']
    r = client.get('/api/health/ready')
    assert r.status_code == 200
    body = r.json()
    assert body['status'] == 'ready'
    assert body['checks']['database'] == 'ok'
    assert body['checks']['redis'] == 'in_memory'
    assert body['checks']['knowledge'] == 'ok'

    # 模拟 DB 故障：monkeypatch session_factory 为坏工厂
    def broken_factory():
        raise RuntimeError('db down')

    from backend import main as main_mod
    # 直接构造一个坏工厂 app（探针内部捕获后 503）
    worker = TaskWorker(session_factory=broken_factory, max_workers=1)
    bad_app = create_app(session_factory=broken_factory, worker=worker,
                         auto_init_db=False)
    bad_client = TestClient(bad_app, raise_server_exceptions=False)
    r2 = bad_client.get('/api/health/ready')
    assert r2.status_code == 503
    assert r2.json()['detail']['status'] == 'not_ready'
    assert 'db down' not in r2.text and 'RuntimeError: db down' not in r2.text
    worker.shutdown(wait=True)
    reset_worker()


def test_03_request_id_and_security_headers(t53_env):
    """③ X-Request-ID：合法透传 / 缺失生成 / 非法替换；安全头四件套在位；
    FRAME_ANCESTORS 驱动 CSP。"""
    client = t53_env['client']
    # 合法 ID 透传
    r = client.get('/api/health', headers={'X-Request-ID': 'abc-123_DEF456'})
    assert r.headers['X-Request-ID'] == 'abc-123_DEF456'
    # 缺失 → 生成 32 位 hex
    r2 = client.get('/api/health')
    rid = r2.headers['X-Request-ID']
    assert len(rid) == 32 and all(c in '0123456789abcdef' for c in rid)
    # 非法（含路径穿越企图）→ 替换
    r3 = client.get('/api/health', headers={'X-Request-ID': 'bad id\r\nEvil: 1'})
    assert '\r' not in r3.headers.get('X-Request-ID', '') and \
        '\n' not in r3.headers.get('X-Request-ID', '')
    # 安全头
    assert r.headers['X-Content-Type-Options'] == 'nosniff'
    assert r.headers['Referrer-Policy'] == 'no-referrer'
    assert 'camera=()' in r.headers['Permissions-Policy']
    assert 'Content-Security-Policy' not in r.headers   # 未配置不注入


def test_04_docs_toggle(t53_env, tmp_path, monkeypatch):
    """④ ENABLE_API_DOCS=0 → /docs /redoc /openapi.json 404 + manifest docs=None；
    显式 =1 优先于 DEBUG=0。"""
    monkeypatch.setenv('ENABLE_API_DOCS', '0')
    engine = init_db(f'sqlite:///{(tmp_path / "t53b.db").as_posix()}', seed=True)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker,
                     auto_init_db=False)
    client = TestClient(app)
    assert client.get('/docs').status_code == 404
    assert client.get('/redoc').status_code == 404
    assert client.get('/openapi.json').status_code == 404
    assert client.get('/api/agent/manifest').json()['endpoints']['docs'] is None
    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()

    # 显式 =1 强制开（即使 DEBUG=0）
    monkeypatch.setenv('ENABLE_API_DOCS', '1')
    monkeypatch.setenv('DEBUG', '0')
    engine2 = init_db(f'sqlite:///{(tmp_path / "t53c.db").as_posix()}', seed=True)
    SessionLocal2 = get_session_factory(engine2)
    worker2 = TaskWorker(session_factory=SessionLocal2, max_workers=1)
    app2 = create_app(session_factory=SessionLocal2, worker=worker2,
                      auto_init_db=False)
    client2 = TestClient(app2)
    assert client2.get('/docs').status_code == 200
    worker2.shutdown(wait=True)
    reset_worker()
    engine2.dispose()


def test_05_login_brute_force_throttle(t53_env):
    """⑤ 登录限流：连续 5 次错密码 → 429；成功登录立即清零；用户不存在不计入。"""
    client = t53_env['client']
    # 用户不存在不计入
    for _ in range(6):
        assert client.post('/api/auth/login',
                           json={'username': 'ghost',
                                 'password': 'x'}).status_code == 404
    # specialist 为免密演示账号（空哈希）——带错密码连续失败 5 次
    for i in range(5):
        r = client.post('/api/auth/login',
                        json={'username': 'specialist', 'password': 'wrong'})
        assert r.status_code == 401, f'第 {i + 1} 次应 401'
    # 第 6 次（即便密码正确/免密）→ 429 锁定
    r_lock = client.post('/api/auth/login', json={'username': 'specialist'})
    assert r_lock.status_code == 429
    assert '锁定' in r_lock.json()['detail']
    # reset 隔离后恢复
    throttle_mod.reset_login_throttle('specialist')
    assert client.post('/api/auth/login',
                       json={'username': 'specialist'}).status_code == 200
    # 成功登录清零：错 4 次 + 成功 1 次 + 再错 4 次 → 仍未达锁定
    for _ in range(4):
        client.post('/api/auth/login',
                    json={'username': 'specialist', 'password': 'wrong'})
    client.post('/api/auth/login', json={'username': 'specialist'})
    for i in range(4):
        assert client.post('/api/auth/login',
                           json={'username': 'specialist',
                                 'password': 'wrong'}).status_code == 401
    assert client.post('/api/auth/login',
                       json={'username': 'specialist'}).status_code == 200


def test_06_auth_secret_default_value_blocked_in_prod(monkeypatch):
    """⑥ AUTH_SECRET 显式设为开发默认值 + DEBUG=0 → RuntimeError 阻断。"""
    from backend import auth as auth_mod
    monkeypatch.setenv('AUTH_SECRET', 'dev-secret-contract-review-agent')
    monkeypatch.setenv('DEBUG', '0')
    with pytest.raises(RuntimeError):
        auth_mod.get_auth_secret()
    # 正确配置不受影响
    monkeypatch.setenv('AUTH_SECRET', 'real-secret-123')
    assert auth_mod.get_auth_secret() == 'real-secret-123'
