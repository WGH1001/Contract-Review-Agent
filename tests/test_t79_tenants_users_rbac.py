# -*- coding: utf-8 -*-
"""T79 单元测试：部门管理、账号治理、token_version 失效、三角色规则分权与反馈协同去重。"""
import io
from pathlib import Path
import sys

import docx
from fastapi.testclient import TestClient
import pytest

from backend import auth as auth_mod
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, RuleConfig, Tenant, User
from backend.routers.auth import compute_sso_signature
import backend.routers.tasks as tasks_router_mod
from backend.worker import TaskWorker, reset_worker
import core.feedback as feedback_mod
from core.feedback import init_db as init_fb_db
from core.interfaces import Finding

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = str(ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import provision_trial_accounts as provision_mod  # noqa: E402


@pytest.fixture()
def t79_env(tmp_path, monkeypatch):
    db_file = tmp_path / "t79_test.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=True)
    SessionLocal = get_session_factory(engine)

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", upload_dir)

    fb_file = tmp_path / "t79_feedback.db"
    init_fb_db(str(fb_file))
    monkeypatch.setattr(feedback_mod, "DB_PATH", fb_file)

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    with SessionLocal() as session:
        legal_t = session.query(Tenant).filter_by(code="dept_legal").first()
        sales_t = session.query(Tenant).filter_by(code="dept_sales").first()
        legal_id = legal_t.id
        sales_id = sales_t.id

    yield {
        "client": client,
        "worker": worker,
        "SessionLocal": SessionLocal,
        "legal_id": legal_id,
        "sales_id": sales_id,
        "fb_file": str(fb_file),
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def _login(client: TestClient, username: str, password: str | None = None) -> dict:
    body = {"username": username}
    if password is not None:
        body["password"] = password
    resp = client.post("/api/auth/login", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_01_tenant_crud_and_disable_guards(t79_env):
    """① 部门 CRUD、重名 409、新建自动初始化 RuleConfig、防自锁与最后超管部门保护。"""
    client = t79_env["client"]
    SessionLocal = t79_env["SessionLocal"]
    admin_tok = _login(client, "admin")["token"]
    headers = {"Authorization": f"Bearer {admin_tok}"}

    # 非 admin 访问部门列表被拒 403
    spec_tok = _login(client, "specialist")["token"]
    assert client.get("/api/auth/tenants", headers={"Authorization": f"Bearer {spec_tok}"}).status_code == 403

    # 新建「商务部」成功并初始化 RuleConfig
    r_create = client.post("/api/auth/tenants", json={"name": "商务部"}, headers=headers)
    assert r_create.status_code == 200, r_create.text
    biz = r_create.json()
    assert biz["name"] == "商务部"
    assert biz["is_active"] is True
    with SessionLocal() as session:
        rc = session.query(RuleConfig).filter_by(tenant_id=biz["id"]).first()
        assert rc is not None

    # 重名 409
    assert client.post("/api/auth/tenants", json={"name": "商务部"}, headers=headers).status_code == 409

    # 重命名成功（并验证 PATCH 进入 AuditLog）
    r_rename = client.patch(f"/api/auth/tenants/{biz['id']}", json={"name": "政企商务部"}, headers=headers)
    assert r_rename.status_code == 200
    assert r_rename.json()["name"] == "政企商务部"
    with SessionLocal() as session:
        patch_logs = session.query(AuditLog).filter(AuditLog.action.contains("PATCH /api/auth/tenants")).all()
        assert len(patch_logs) >= 1

    # 护栏：禁止停用当前管理员自己所在部门（法务部）
    r_self_dis = client.patch(
        f"/api/auth/tenants/{t79_env['legal_id']}",
        json={"is_active": False},
        headers=headers,
    )
    assert r_self_dis.status_code == 409

    # 护栏：若在其他部门新建第 2 名活跃超管，再用原超管停用该部门若无其他超管则拦截；有其他超管则允许停用非自身部门
    r_dis_biz = client.patch(f"/api/auth/tenants/{biz['id']}", json={"is_active": False}, headers=headers)
    assert r_dis_biz.status_code == 200
    assert r_dis_biz.json()["is_active"] is False

    # 停用后 /tenants/options 不再返回该部门
    opts = client.get("/api/auth/tenants/options", headers=headers).json()
    assert all(item["id"] != biz["id"] for item in opts)

    # 若在政企商务部启停前放入第 2 名超管，然后停用自身部门外仅剩最后一个超管部门时触发保护
    client.patch(f"/api/auth/tenants/{biz['id']}", json={"is_active": True}, headers=headers)
    r_admin2 = client.post(
        "/api/auth/users",
        json={
            "username": "admin_biz",
            "display_name": "商务超管",
            "password": "PassWord#123",
            "role": "admin",
            "tenant_id": biz["id"],
        },
        headers=headers,
    )
    assert r_admin2.status_code == 200
    admin2_tok = _login(client, "admin_biz", "PassWord#123")["token"]
    # 先停用原 admin 账号，使全系统仅剩政企商务部 admin_biz 1 名活跃超管
    with SessionLocal() as session:
        u_orig = session.query(User).filter_by(username="admin").first()
        u_orig.is_active = False
        session.commit()
    # admin_biz 不能停用自己部门（409），此时法务部无超管但假设有普通人可停
    assert client.patch(
        f"/api/auth/tenants/{biz['id']}",
        json={"is_active": False},
        headers={"Authorization": f"Bearer {admin2_tok}"},
    ).status_code == 409


def test_02_user_crud_guards_and_token_version_revocation(t79_env):
    """② 账号建/改/停/重置密码、双护栏及 token_version 实时失效。"""
    client = t79_env["client"]
    SessionLocal = t79_env["SessionLocal"]
    admin_tok = _login(client, "admin")["token"]
    headers = {"Authorization": f"Bearer {admin_tok}"}

    # 新建部门并开两个账号
    biz_id = client.post("/api/auth/tenants", json={"name": "商务部"}, headers=headers).json()["id"]
    r_u1 = client.post(
        "/api/auth/users",
        json={
            "username": "biz_mgr",
            "display_name": "商务规则负责人",
            "password": "InitPass#123",
            "role": "dept_admin",
            "tenant_id": biz_id,
        },
        headers=headers,
    )
    assert r_u1.status_code == 200
    u1 = r_u1.json()
    assert u1["tenant_name"] == "商务部"
    assert "password_hash" not in u1

    # 重名 409
    assert client.post(
        "/api/auth/users",
        json={
            "username": "biz_mgr",
            "display_name": "dup",
            "password": "InitPass#123",
            "role": "specialist",
            "tenant_id": biz_id,
        },
        headers=headers,
    ).status_code == 409

    # biz_mgr 登录并验证 /me 携带 tenant_name
    mgr_login = _login(client, "biz_mgr", "InitPass#123")
    mgr_tok = mgr_login["token"]
    assert mgr_login["user"]["tenant_name"] == "商务部"
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {mgr_tok}"}).json()["tenant_name"] == "商务部"

    # 管理员调换 biz_mgr 部门（或改角色）-> 旧 token 立即 401
    r_move = client.patch(
        f"/api/auth/users/{u1['id']}",
        json={"tenant_id": t79_env["sales_id"]},
        headers=headers,
    )
    assert r_move.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {mgr_tok}"}).status_code == 401

    # 重新登录后管理员重置密码 -> 旧 token 立即 401 且新密码可登
    mgr_tok2 = _login(client, "biz_mgr", "InitPass#123")["token"]
    r_reset = client.post(
        f"/api/auth/users/{u1['id']}/reset-password",
        json={"new_password": "ResetPass#999"},
        headers=headers,
    )
    assert r_reset.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {mgr_tok2}"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "biz_mgr", "password": "InitPass#123"}).status_code == 401
    mgr_tok3 = _login(client, "biz_mgr", "ResetPass#999")["token"]

    # 停用账号 -> 旧 token 401 + 无法登录
    r_dis = client.patch(f"/api/auth/users/{u1['id']}", json={"is_active": False}, headers=headers)
    assert r_dis.status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {mgr_tok3}"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "biz_mgr", "password": "ResetPass#999"}).status_code == 401

    # 护栏：不能禁用/降级最后一名活跃管理员
    with SessionLocal() as session:
        admin_id = session.query(User).filter_by(username="admin").first().id
    assert client.patch(f"/api/auth/users/{admin_id}", json={"is_active": False}, headers=headers).status_code == 409
    assert client.patch(f"/api/auth/users/{admin_id}", json={"role": "specialist"}, headers=headers).status_code == 409

    # 创建第 2 名管理员后，原管理员仍不能禁用/降级自己（CANNOT_MODIFY_SELF）
    r_a2 = client.post(
        "/api/auth/users",
        json={
            "username": "admin_2",
            "display_name": "二号管理员",
            "password": "Admin2Pass#123",
            "role": "admin",
            "tenant_id": t79_env["legal_id"],
        },
        headers=headers,
    )
    assert r_a2.status_code == 200
    assert client.patch(f"/api/auth/users/{admin_id}", json={"is_active": False}, headers=headers).status_code == 409
    assert client.patch(f"/api/auth/users/{admin_id}", json={"role": "dept_admin"}, headers=headers).status_code == 409

    # 护栏 1 联动部门启停：已停用部门内的 admin 不计入可登录活跃管理员
    a2_id = r_a2.json()["id"]
    a2_headers = {"Authorization": f"Bearer {_login(client, 'admin_2', 'Admin2Pass#123')['token']}"}
    r_abiz = client.post(
        "/api/auth/users",
        json={
            "username": "admin_biz_inactive",
            "display_name": "停用部门超管",
            "password": "AdminBiz#123",
            "role": "admin",
            "tenant_id": biz_id,
        },
        headers=headers,
    )
    assert r_abiz.status_code == 200
    assert client.patch(f"/api/auth/tenants/{biz_id}", json={"is_active": False}, headers=headers).status_code == 200
    # 先由 admin_2 停用原 admin，使启用部门内仅剩 admin_2 一名活跃超管
    assert client.patch(f"/api/auth/users/{admin_id}", json={"is_active": False}, headers=a2_headers).status_code == 200
    # 停用部门的 admin_biz_inactive 可正常停用，但禁用启用部门最后一名 admin_2 必须触发最后超管护栏
    assert client.patch(f"/api/auth/users/{r_abiz.json()['id']}", json={"is_active": False}, headers=a2_headers).status_code == 200
    r_last_guard = client.patch(f"/api/auth/users/{a2_id}", json={"is_active": False}, headers=a2_headers)
    assert r_last_guard.status_code == 409
    assert "最后一名管理员" in r_last_guard.json()["detail"]


def test_03_three_role_rules_rbac_and_violation_audit(t79_env):
    """③ 三角色访问 /api/rules 权限矩阵 + 跨部门 403 早于 404 + 越权审计落库不回滚。"""
    client = t79_env["client"]
    SessionLocal = t79_env["SessionLocal"]
    admin_tok = _login(client, "admin")["token"]
    admin_h = {"Authorization": f"Bearer {admin_tok}"}

    sales_id = t79_env["sales_id"]
    legal_id = t79_env["legal_id"]

    # 创建销售部规则管理员（dept_admin）与销售专员（specialist）
    client.post(
        "/api/auth/users",
        json={
            "username": "sales_rule_admin",
            "display_name": "销售规则管理员",
            "password": "SalesPass#123",
            "role": "dept_admin",
            "tenant_id": sales_id,
        },
        headers=admin_h,
    )
    client.post(
        "/api/auth/users",
        json={
            "username": "sales_spec",
            "display_name": "销售专员",
            "password": "SalesPass#123",
            "role": "specialist",
            "tenant_id": sales_id,
        },
        headers=admin_h,
    )

    mgr_h = {"Authorization": f"Bearer {_login(client, 'sales_rule_admin', 'SalesPass#123')['token']}"}
    spec_h = {"Authorization": f"Bearer {_login(client, 'sales_spec', 'SalesPass#123')['token']}"}

    base_payload = {
        "tenant_id": sales_id,
        "penalty_max_pct": 15.0,
        "deposit_max_pct": 20.0,
        "payment_max_days": 45,
        "overdue_max_wanfen": 5.0,
        "our_side": "乙方",
        "our_city": "北京市",
        "disabled_rule_ids": [],
        "custom_rules": [
            {
                "id": "sales_custom_1",
                "name": "销售部自定义条款",
                "mode": "keyword",
                "severity": "high",
                "logic": "contains_any",
                "keywords": ["垫资"],
                "enabled": True,
            }
        ],
    }

    # specialist：读本部门 200 / 读他部门 403 / 写本部门 403
    assert client.get("/api/rules", params={"tenant_id": sales_id}, headers=spec_h).status_code == 200
    assert client.get("/api/rules", params={"tenant_id": legal_id}, headers=spec_h).status_code == 403
    assert client.put("/api/rules", json=base_payload, headers=spec_h).status_code == 403

    # dept_admin：读写本部门 200，且审计日志真实记录操作人 sales_rule_admin
    r_ok = client.put("/api/rules", json=base_payload, headers=mgr_h)
    assert r_ok.status_code == 200
    assert r_ok.json()["config"]["payment_max_days"] == 45

    with SessionLocal() as session:
        ok_log = (
            session.query(AuditLog)
            .filter_by(action="update_rules", tenant_id=sales_id, user_name="sales_rule_admin")
            .first()
        )
        assert ok_log is not None and ok_log.role == "dept_admin"

    # dept_admin 跨部门读/写（含不存在部门 999999）必须先拦 403，且越权审计落库
    assert client.get("/api/rules", params={"tenant_id": legal_id}, headers=mgr_h).status_code == 403
    assert client.get("/api/rules", params={"tenant_id": 999999}, headers=mgr_h).status_code == 403
    cross_payload = dict(base_payload, tenant_id=legal_id)
    assert client.put("/api/rules", json=cross_payload, headers=mgr_h).status_code == 403
    assert client.put("/api/rules", json=dict(base_payload, tenant_id=999999), headers=mgr_h).status_code == 403

    with SessionLocal() as session:
        viol_logs = session.query(AuditLog).filter_by(action="rule_scope_violation").all()
        assert len(viol_logs) >= 4

    # admin：全部门读写 200
    assert client.get("/api/rules", params={"tenant_id": sales_id}, headers=admin_h).status_code == 200
    assert client.put("/api/rules", json=cross_payload, headers=admin_h).status_code == 200


def test_04_sso_supports_dept_admin_and_blocks_disabled_user(t79_env, monkeypatch):
    """④ SSO 支持 dept_admin，并拦截已停用账号/部门绕过登录。"""
    import time

    client = t79_env["client"]
    SessionLocal = t79_env["SessionLocal"]
    sso_secret = "t79-sso-secret-2026"
    monkeypatch.setenv("SSO_SECRET", sso_secret)

    exp = int(time.time()) + 3600
    sig = compute_sso_signature(sso_secret, "sso_dept_mgr", "dept_admin", t79_env["sales_id"], exp)
    r_sso = client.post(
        "/api/auth/sso",
        json={
            "username": "sso_dept_mgr",
            "role": "dept_admin",
            "tenant_id": t79_env["sales_id"],
            "exp": exp,
            "sig": sig,
        },
    )
    assert r_sso.status_code == 200
    assert r_sso.json()["user"]["role"] == "dept_admin"
    assert r_sso.json()["user"]["tenant_name"] == "销售部"

    # 停用该账号后再走 SSO 必须被拒 401
    with SessionLocal() as session:
        u = session.query(User).filter_by(username="sso_dept_mgr").first()
        u.is_active = False
        session.commit()

    r_blocked = client.post(
        "/api/auth/sso",
        json={
            "username": "sso_dept_mgr",
            "role": "dept_admin",
            "tenant_id": t79_env["sales_id"],
            "exp": exp,
            "sig": sig,
        },
    )
    assert r_blocked.status_code == 401


def test_05_feedback_dedup_override_and_reset_cleanup(t79_env):
    """⑤ 部门反馈库幂等去重 + confirmed 解除 false_positive + 任务 reset 同步清除抑制记录。"""
    fb_path = t79_env["fb_file"]
    clause = "任何一方违约应支付合同总额50%的违约金"

    # 1. 同部门同条款连续两次标 false_positive -> 幂等返回同一 id，仅保留 1 行
    id1 = feedback_mod.add_feedback("penalty_over_limit", clause, "false_positive", db_path=fb_path, tenant_id="dept_sales")
    id2 = feedback_mod.add_feedback("penalty_over_limit", clause, "false_positive", db_path=fb_path, tenant_id="dept_sales")
    assert id1 == id2
    rows = feedback_mod.load_feedback(db_path=fb_path, tenant_id="dept_sales")
    assert len(rows) == 1

    f_probe = Finding("penalty_over_limit", "违约金过高", "high", "违约", "", "第五条", clause, "msg", "sug")
    assert feedback_mod.is_suppressed(f_probe, rows) is True

    # 2. 同部门他人点 confirmed -> 覆盖同记录 action，立即解除抑制
    id3 = feedback_mod.add_feedback("penalty_over_limit", clause, "confirmed", db_path=fb_path, tenant_id="dept_sales")
    assert id3 == id1
    rows_after = feedback_mod.load_feedback(db_path=fb_path, tenant_id="dept_sales")
    assert len(rows_after) == 1
    assert rows_after[0]["action"] == "confirmed"
    assert feedback_mod.is_suppressed(f_probe, rows_after) is False

    # 3. 端到端路由验证：标记误报 -> reset 恢复 -> 清除 feedback.db 中该条抑制记录
    client = t79_env["client"]
    worker = t79_env["worker"]
    doc = docx.Document()
    doc.add_paragraph("技术开发与服务合同（2026测试版）")
    doc.add_paragraph("第一条 项目内容与价款：乙方受甲方委托开发企业级软件系统，本合同总金额为人民币伍拾万元整（¥500,000.00），分两期结算。")
    doc.add_paragraph("第五条 违约责任：任何一方违约应向守约方支付合同总额50%的违约金，逾期付款每日按万分之八计息。")
    doc.add_paragraph("第八条 争议解决：因本合同引起的一切争议提交上海市浦东新区人民法院诉讼解决。")
    buf = io.BytesIO()
    doc.save(buf)

    up = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t79_env["legal_id"])},
        files=[("files", ("fb_reset.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
    )
    assert up.status_code == 200
    tid = up.json()[0]["id"]
    assert worker.wait_all(timeout=15.0) is True

    detail = client.get(f"/api/tasks/{tid}").json()
    assert detail["task"]["status"] == "done", detail
    findings = detail["findings"]
    target = next(f for f in findings if f["rule_id"] == "penalty_over_limit")

    assert client.post(f"/api/tasks/{tid}/findings/{target['id']}/feedback", data={"action": "false_positive"}).status_code == 200
    legal_rows = feedback_mod.load_feedback(db_path=fb_path, tenant_id="dept_legal")
    assert any(r["rule_id"] == "penalty_over_limit" and r["action"] == "false_positive" for r in legal_rows)

    r_reset = client.post(f"/api/tasks/{tid}/findings/{target['id']}/feedback", data={"action": "reset"})
    assert r_reset.status_code == 200
    assert r_reset.json()["status"] == "active"
    legal_rows_after = feedback_mod.load_feedback(db_path=fb_path, tenant_id="dept_legal")
    assert not any(r["rule_id"] == "penalty_over_limit" and r["action"] == "false_positive" for r in legal_rows_after)


def test_06_provision_trial_accounts_script_idempotent(t79_env):
    """⑥ 试用账号开通脚本幂等创建商务部与 2 名商务试用账号且可正常登录。"""
    SessionLocal = t79_env["SessionLocal"]
    client = t79_env["client"]

    res1 = provision_mod.provision_trial_accounts(session_factory=SessionLocal)
    assert len(res1["created"]) == 2
    assert res1["existing"] == []

    # 二次运行幂等跳过
    res2 = provision_mod.provision_trial_accounts(session_factory=SessionLocal)
    assert res2["created"] == []
    assert set(res2["existing"]) == {"biz_trial_1", "biz_trial_2"}

    # 生成的强密码可直接登录并归属商务部
    for uname, pwd in res1["created"]:
        login_res = _login(client, uname, pwd)
        assert login_res["user"]["tenant_id"] == res1["tenant_id"]
        assert login_res["user"]["tenant_name"] == res1["tenant_name"]
