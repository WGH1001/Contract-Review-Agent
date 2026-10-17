# -*- coding: utf-8 -*-
"""T33 · FastAPI 单端口前端静态托管与 SPA 路由兜底离线单元测试。

覆盖验收清单：
    1. dist 存在时：GET / 返回 index.html；
    2. dist 存在时：GET /assets/app.js 200 返回静态 JS；
    3. dist 存在时：GET /tasks/5 等 SPA History 深链返回 index.html（刷新不 404）；
    4. dist 存在时：GET /api/health 优先命中 API 路由，不受静态兜底影响；
    5. dist 存在时：GET /api/nonexistent 仍返回 404 JSON，绝不被静态兜底吞掉；
    6. dist 不存在时：GET / 保持 FastAPI 默认 404 JSON（零侵入回归，不影响既有 234 项测试）。
"""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.database import get_session_factory, init_db
import backend.main as main_mod
from backend.main import create_app
from backend.worker import TaskWorker


def _build_isolated_client(tmp_path: Path, monkeypatch, dist_dir: Path) -> TestClient:
    """使用 monkeypatch 指定 DIST_DIR 并构造隔离的 TestClient。"""
    db_file = tmp_path / "test_static.db"
    engine = init_db(f"sqlite:///{db_file}", seed=False)
    session_factory = get_session_factory(engine)
    worker = TaskWorker(session_factory=session_factory, max_workers=1)

    monkeypatch.setattr(main_mod, "DIST_DIR", dist_dir)
    app = create_app(session_factory=session_factory, worker=worker, auto_init_db=False)
    return TestClient(app)


@pytest.fixture
def fake_dist_dir(tmp_path: Path) -> Path:
    """在 tmp_path 下构造模拟的前端构建产物目录 dist/（含 index.html 与 assets/app.js）。"""
    dist = tmp_path / "fake_dist"
    assets = dist / "assets"
    assets.mkdir(parents=True, exist_ok=True)

    (dist / "index.html").write_text(
        "<!DOCTYPE html><html><head><title>CRA-SPA</title></head>"
        "<body><div id='app'>Contract Review Agent SPA</div></body></html>",
        encoding="utf-8",
    )
    (assets / "app.js").write_text(
        "console.info('cra-bundle-loaded');",
        encoding="utf-8",
    )
    (dist / "favicon.ico").write_bytes(b"fake-icon-bytes")
    return dist


def test_01_get_root_returns_index_html_when_dist_exists(tmp_path, monkeypatch, fake_dist_dir):
    """① dist 存在时，GET / 直接返回 index.html。"""
    client = _build_isolated_client(tmp_path, monkeypatch, fake_dist_dir)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    assert "Contract Review Agent SPA" in resp.text


def test_02_get_assets_serves_static_bundle(tmp_path, monkeypatch, fake_dist_dir):
    """② dist 存在时，GET /assets/app.js 返回 200 及对应静态资源内容。"""
    client = _build_isolated_client(tmp_path, monkeypatch, fake_dist_dir)
    resp = client.get("/assets/app.js")
    assert resp.status_code == 200
    assert "cra-bundle-loaded" in resp.text

    # 根静态文件（如 favicon.ico）也可正常读取
    ico_resp = client.get("/favicon.ico")
    assert ico_resp.status_code == 200
    assert ico_resp.content == b"fake-icon-bytes"


def test_03_spa_deep_links_fallback_to_index_html(tmp_path, monkeypatch, fake_dist_dir):
    """③ dist 存在时，访问 Vue History 深链（如 /tasks/5、/dashboard、/qa）均兜底返回 index.html。"""
    client = _build_isolated_client(tmp_path, monkeypatch, fake_dist_dir)
    for deep_path in ("/tasks/5", "/dashboard", "/qa?taskId=2", "/rules", "/reports"):
        resp = client.get(deep_path)
        assert resp.status_code == 200, f"深链 {deep_path} 应返回 200 index.html"
        assert "Contract Review Agent SPA" in resp.text


def test_04_api_routes_not_affected_by_static_mount(tmp_path, monkeypatch, fake_dist_dir):
    """④ dist 存在时，GET /api/health 等后端路由优先匹配，不受静态兜底影响。"""
    client = _build_isolated_client(tmp_path, monkeypatch, fake_dist_dir)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert "application/json" in resp.headers.get("content-type", "")
    assert resp.json()["status"] == "ok"


def test_05_nonexistent_api_returns_404_json_not_swallowed(tmp_path, monkeypatch, fake_dist_dir):
    """⑤ dist 存在时，GET /api/nonexistent 仍返回 404 JSON，绝不被 SPA 兜底吞成 index.html。"""
    client = _build_isolated_client(tmp_path, monkeypatch, fake_dist_dir)
    resp = client.get("/api/nonexistent")
    assert resp.status_code == 404
    assert "application/json" in resp.headers.get("content-type", "")
    assert "detail" in resp.json()
    assert "Contract Review Agent SPA" not in resp.text


def test_06_zero_intrusion_when_dist_missing(tmp_path, monkeypatch):
    """⑥ dist 不存在时，GET / 保持 FastAPI 默认 404 JSON，零侵入既有纯后端模式。"""
    missing_dist = tmp_path / "nonexistent_dist_dir"
    client = _build_isolated_client(tmp_path, monkeypatch, missing_dist)

    root_resp = client.get("/")
    assert root_resp.status_code == 404
    assert "application/json" in root_resp.headers.get("content-type", "")

    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"