# -*- coding: utf-8 -*-
"""T54 单元测试：上线交付清理与演示/生产双模开关（共 6 个纯离线用例）。

覆盖 T54 验收线与架构侧 5 条硬约束：
    1. 默认值兼容性：未配置 SHOW_DEMO_LOGIN / SHOW_ROADMAP 时，GET /api/config/ui 返回
       show_demo_login=True、show_roadmap=True，且 demo_accounts 包含 specialist 与 admin 两项预设演示账号；
    2. 生产关闭演示登录：SHOW_DEMO_LOGIN=0（或 false）时，show_demo_login=False 且 demo_accounts=[]（不返回任何密码）；
    3. 生产关闭能力路线图：SHOW_ROADMAP=0（或 false）时，show_roadmap=False；
    4. 公开免鉴权访问：即使开启 REQUIRE_AUTH=1 且不带 Authorization 头，GET /api/config/ui 仍返回 200；
    5. 既有探针零改动（硬约束 1）：/api/health 与 /api/agent/manifest 的既有响应键保持原样，不混入 UI 开关字段；
    6. 前端源码零明文密码（硬约束 3）：扫描 LoginView.vue、app.ts、App.vue、router/index.ts 确认不含 123456 与 admin123。
"""
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.worker import TaskWorker, reset_worker

ROOT_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture()
def t54_env(tmp_path):
    """构建隔离测试库与 FastAPI TestClient（严禁污染生产库）。"""
    db_file = tmp_path / "t54_ui_config.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=False)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    yield {
        "client": client,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def test_01_ui_config_defaults_true_and_returns_demo_accounts(t54_env, monkeypatch):
    """① 默认状态下 show_demo_login=True、show_roadmap=True，且 demo_accounts 非空对齐既有演示账号。"""
    client = t54_env["client"]
    monkeypatch.delenv("SHOW_DEMO_LOGIN", raising=False)
    monkeypatch.delenv("SHOW_ROADMAP", raising=False)

    resp = client.get("/api/config/ui")
    assert resp.status_code == 200
    data = resp.json()
    assert data["show_demo_login"] is True
    assert data["show_roadmap"] is True
    assert isinstance(data["demo_accounts"], list)
    assert len(data["demo_accounts"]) == 2

    by_user = {item["username"]: item for item in data["demo_accounts"]}
    assert "specialist" in by_user
    assert "admin" in by_user
    for acc in data["demo_accounts"]:
        for req_key in ("key", "icon", "title", "username", "password", "desc"):
            assert req_key in acc and acc[req_key]


def test_02_show_demo_login_disabled_clears_demo_accounts(t54_env, monkeypatch):
    """② SHOW_DEMO_LOGIN=0 时 show_demo_login=False 且 demo_accounts=[]（不泄露任何密码）。"""
    client = t54_env["client"]
    for val in ("0", "false", "False", "no", "off"):
        monkeypatch.setenv("SHOW_DEMO_LOGIN", val)
        resp = client.get("/api/config/ui")
        assert resp.status_code == 200
        data = resp.json()
        assert data["show_demo_login"] is False
        assert data["demo_accounts"] == []
        raw_text = json.dumps(data, ensure_ascii=False)
        assert "123456" not in raw_text
        assert "admin123" not in raw_text


def test_03_show_roadmap_disabled(t54_env, monkeypatch):
    """③ SHOW_ROADMAP=0 时 show_roadmap=False，且不影响 show_demo_login。"""
    client = t54_env["client"]
    monkeypatch.delenv("SHOW_DEMO_LOGIN", raising=False)
    monkeypatch.setenv("SHOW_ROADMAP", "0")

    resp = client.get("/api/config/ui")
    assert resp.status_code == 200
    data = resp.json()
    assert data["show_roadmap"] is False
    assert data["show_demo_login"] is True
    assert len(data["demo_accounts"]) == 2


def test_04_ui_config_accessible_without_auth_even_under_require_auth(t54_env, monkeypatch):
    """④ 未登录（且开启 REQUIRE_AUTH=1）也可正常访问 GET /api/config/ui，不阻塞登录页初始化。"""
    client = t54_env["client"]
    monkeypatch.setenv("REQUIRE_AUTH", "1")

    resp = client.get("/api/config/ui")
    assert resp.status_code == 200
    assert "show_demo_login" in resp.json()
    assert "show_roadmap" in resp.json()


def test_05_health_and_manifest_keys_untouched(t54_env):
    """⑤ 硬约束 1：/api/health 与 /api/agent/manifest 既有响应键零改动，与 UI 配置语义分离。"""
    client = t54_env["client"]
    h_resp = client.get("/api/health")
    assert h_resp.status_code == 200
    assert set(h_resp.json().keys()) == {"status", "service", "version"}

    m_resp = client.get("/api/agent/manifest")
    assert m_resp.status_code == 200
    assert "show_demo_login" not in m_resp.json()
    assert "demo_accounts" not in m_resp.json()


def test_06_frontend_source_files_contain_no_plaintext_demo_passwords():
    """⑥ 硬约束 3：前端源码（LoginView.vue / app.ts / App.vue / router/index.ts）不再包含明文密码 123456 与 admin123。"""
    target_files = [
        ROOT_DIR / "frontend" / "src" / "views" / "LoginView.vue",
        ROOT_DIR / "frontend" / "src" / "stores" / "app.ts",
        ROOT_DIR / "frontend" / "src" / "App.vue",
        ROOT_DIR / "frontend" / "src" / "router" / "index.ts",
    ]
    for fpath in target_files:
        if fpath.is_file():
            content = fpath.read_text(encoding="utf-8")
            assert "123456" not in content, f"{fpath.name} 仍残留明文密码 123456"
            assert "admin123" not in content, f"{fpath.name} 仍残留明文密码 admin123"