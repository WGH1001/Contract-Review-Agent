# -*- coding: utf-8 -*-
"""T49 单元测试：法规与标准模板知识库热管理（共 6 个纯离线用例）。

覆盖 HANDOVER_V2.md T49 验收线与架构侧评审约束：
    1. GET /api/knowledge/statutes 登录用户即可检索，支持关键词与法典筛选；
    2. POST 新增法条：管理员守卫 + 原子写 + 备份生成 + BM25 实时热刷新（新增后 search_statutes 立即命中）；
    3. PUT / DELETE 法条更新与删除流程闭环；
    4. 非管理员用户调用增删改强拦截返回 HTTP 403；
    5. 标准模板查看与更新：管理员可在线更新 templates/ 目录下的 Markdown，自动生成备份文件；
    6. 全程写操作记录 action='knowledge_update' 审计日志。
"""
import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient
import pytest

from backend.auth import create_token
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, Tenant, User
import backend.routers.knowledge as knowledge_router_mod
from backend.worker import TaskWorker, reset_worker
from core.rag import search_statutes


@pytest.fixture()
def t49_env(tmp_path, monkeypatch):
    """构建隔离环境：独立 SQLite 库、临时 data/knowledge/ 目录（复制原始法条与模板）。"""
    db_file = tmp_path / "t49_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    # 隔离 knowledge 目录
    fake_knowledge = tmp_path / "knowledge"
    fake_templates = fake_knowledge / "templates"
    fake_backup = fake_knowledge / "backup"
    fake_knowledge.mkdir(parents=True, exist_ok=True)
    fake_templates.mkdir(parents=True, exist_ok=True)
    fake_backup.mkdir(parents=True, exist_ok=True)

    fake_statutes = fake_knowledge / "statutes.json"
    fake_statutes.write_text(
        json.dumps({
            "meta": {"version": "2.0", "count": 2, "updated_at": "2026-10-22"},
            "articles": [
                {
                    "law": "《中华人民共和国民法典》",
                    "article": "第五百八十五条",
                    "title": "违约金调减",
                    "keywords": ["违约金", "调减", "过高"],
                    "content": "当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金。",
                },
                {
                    "law": "《中华人民共和国民法典》",
                    "article": "第五百八十六条",
                    "title": "定金上限",
                    "keywords": ["定金", "上限", "百分之二十"],
                    "content": "定金的数额由当事人约定；但是，不得超过主合同标的额的百分之二十。",
                },
            ],
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    sample_tpl = fake_templates / "标准采购合同.md"
    sample_tpl.write_text("# 标准采购合同\n第一条 标的与价款\n第二条 违约金上限不超过20%。", encoding="utf-8")

    # monkeypatch 路由内部路径
    monkeypatch.setattr(knowledge_router_mod, "_KNOWLEDGE_DIR", fake_knowledge)
    monkeypatch.setattr(knowledge_router_mod, "_STATUTES_PATH", fake_statutes)
    monkeypatch.setattr(knowledge_router_mod, "_TEMPLATES_DIR", fake_templates)
    monkeypatch.setattr(knowledge_router_mod, "_BACKUP_DIR", fake_backup)

    import core.rag as rag_mod
    monkeypatch.setattr(rag_mod, "_STATUTES_PATH", str(fake_statutes))
    monkeypatch.setattr(rag_mod, "_TEMPLATES_DIR", str(fake_templates))
    rag_mod.reload_statutes_cache()

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    admin_token = create_token("admin", "admin", tenant_id=1)
    spec_token = create_token("specialist", "specialist", tenant_id=1)

    yield {
        "client": client,
        "SessionLocal": SessionLocal,
        "admin_headers": {"Authorization": f"Bearer {admin_token}"},
        "spec_headers": {"Authorization": f"Bearer {spec_token}"},
        "backup_dir": fake_backup,
        "templates_dir": fake_templates,
        "statutes_path": fake_statutes,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()
    rag_mod.reload_statutes_cache()


def test_01_list_statutes_accessible_by_login_user(t49_env):
    """① 普通法务专员即可 GET 查询法条，支持 keyword 模糊搜索与法典筛选。"""
    client = t49_env["client"]
    resp = client.get("/api/knowledge/statutes", headers=t49_env["spec_headers"])
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    assert len(data["items"]) == 2

    r_kw = client.get("/api/knowledge/statutes", params={"keyword": "违约金"}, headers=t49_env["spec_headers"])
    assert r_kw.status_code == 200
    assert r_kw.json()["total"] == 1
    assert r_kw.json()["items"][0]["article"] == "第五百八十五条"


def test_02_add_statute_admin_atomic_backup_and_bm25_hot_reload(t49_env):
    """② 管理员 POST 新增独特条文，验证备份文件生成，且热刷新后 search_statutes 能立即搜索召回。"""
    client = t49_env["client"]
    new_law = {
        "law": "《中华人民共和国数据安全法》",
        "article": "第二十七条",
        "title": "重要数据保护",
        "keywords": ["数据安全", "重要数据", "风险评估"],
        "content": "开展数据处理活动应当依照法律法规的规定，建立健全全流程数据安全管理制度。",
    }
    resp = client.post("/api/knowledge/statutes", json=new_law, headers=t49_env["admin_headers"])
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # 验证自动备份已生成
    backups = list(t49_env["backup_dir"].glob("statutes_add_*.json"))
    assert len(backups) >= 1

    # 验证 core.rag.search_statutes 热刷新后立即能检索到该新条文
    hits = search_statutes("全流程数据安全管理制度", top_k=3)
    assert len(hits) >= 1
    assert hits[0]["article"] == "第二十七条"
    assert "数据安全法" in hits[0]["law"]


def test_03_update_and_delete_statute_admin_flow(t49_env):
    """③ 管理员更新与删除法条流程：更新后生效，删除后再次检索返回空。"""
    client = t49_env["client"]

    # 更新条文
    update_req = {
        "law": "《中华人民共和国民法典》",
        "article": "第五百八十五条",
        "title": "违约金调减与增加",
        "keywords": ["违约金", "调减", "增加", "过高"],
        "content": "当事人可以约定违约金，约定的违约金低于造成的损失的可以请求增加。",
    }
    r_up = client.put("/api/knowledge/statutes", json=update_req, headers=t49_env["admin_headers"])
    assert r_up.status_code == 200

    # 查询验证更新成功
    r_check = client.get("/api/knowledge/statutes", params={"keyword": "增加"}, headers=t49_env["spec_headers"])
    assert r_check.json()["total"] == 1
    assert r_check.json()["items"][0]["title"] == "违约金调减与增加"

    # 删除该条文
    r_del = client.delete(
        "/api/knowledge/statutes",
        params={"law": "《中华人民共和国民法典》", "article": "第五百八十五条"},
        headers=t49_env["admin_headers"],
    )
    assert r_del.status_code == 200

    # 再次查询已被移除
    r_after = client.get("/api/knowledge/statutes", params={"keyword": "违约金"}, headers=t49_env["spec_headers"])
    assert r_after.json()["total"] == 0


def test_04_non_admin_forbidden_403(t49_env):
    """④ 非管理员调用新增/修改/删除接口一律返回 HTTP 403 权限拒绝。"""
    client = t49_env["client"]
    item = {
        "law": "《测试法》",
        "article": "第一条",
        "title": "测试",
        "keywords": ["测试"],
        "content": "测试内容",
    }
    assert client.post("/api/knowledge/statutes", json=item, headers=t49_env["spec_headers"]).status_code == 403
    assert client.put("/api/knowledge/statutes", json=item, headers=t49_env["spec_headers"]).status_code == 403
    assert client.delete(
        "/api/knowledge/statutes",
        params={"law": "《测试法》", "article": "第一条"},
        headers=t49_env["spec_headers"],
    ).status_code == 403


def test_05_template_detail_and_update_with_backup(t49_env):
    """⑤ 标准合同模板查询与在线更新：更新 Markdown 源码并自动生成备份。"""
    client = t49_env["client"]

    # 查看详情
    r_get = client.get("/api/knowledge/templates/采购", headers=t49_env["spec_headers"])
    assert r_get.status_code == 200
    assert "标准采购合同" in r_get.json()["content"]

    # 更新模板
    new_md = "# 标准采购合同（2026修订版）\n第一条 标的物交付与验收规范。"
    r_put = client.put(
        "/api/knowledge/templates/采购",
        json={"content": new_md},
        headers=t49_env["admin_headers"],
    )
    assert r_put.status_code == 200

    # 验证模板文件已被原子更新
    updated_file = t49_env["templates_dir"] / "标准采购合同.md"
    assert updated_file.read_text(encoding="utf-8") == new_md

    # 验证备份已产生
    tpl_backups = list(t49_env["backup_dir"].glob("template_标准采购合同_*.md"))
    assert len(tpl_backups) >= 1


def test_06_knowledge_audit_logs_recorded(t49_env):
    """⑥ 知识库全部写操作均记录 action='knowledge_update' 的审计日志。"""
    client = t49_env["client"]
    SessionLocal = t49_env["SessionLocal"]

    item = {
        "law": "《消费者权益保护法》",
        "article": "第二十四条",
        "title": "退货规则",
        "keywords": ["退货", "七日无理由"],
        "content": "经营者提供的商品或者服务不符合质量要求的，消费者可以依照国家规定、当事人约定退货。",
    }
    client.post("/api/knowledge/statutes", json=item, headers=t49_env["admin_headers"])

    with SessionLocal() as session:
        logs = (
            session.query(AuditLog)
            .filter_by(action="knowledge_update")
            .all()
        )
        assert len(logs) >= 1
        targets = [log.target for log in logs]
        assert any("statutes:" in t for t in targets)