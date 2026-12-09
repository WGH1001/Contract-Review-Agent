# -*- coding: utf-8 -*-
"""T78 单元测试：Web 风险批注清单免登录受控只读分享、权限隔离、提取码限流与级联清理。"""
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
import pytest

from backend import auth as auth_mod
from backend import throttle as throttle_mod
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, ReportShare, ReviewFinding, ReviewTask, Tenant, User
import backend.routers.tasks as tasks_router_mod
from backend.worker import TaskWorker, reset_worker


@pytest.fixture()
def t78_env(tmp_path, monkeypatch):
    throttle_mod.reset_share_throttle()
    db_file = tmp_path / "t78_test.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", upload_dir)
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=True)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    with SessionLocal() as session:
        legal_t = session.query(Tenant).filter_by(code="dept_legal").first()
        sales_t = session.query(Tenant).filter_by(code="dept_sales").first()
        legal_id = legal_t.id
        sales_id = sales_t.id

        # 创建销售部账号
        sales_user = User(
            username="sales_biz",
            display_name="销售商务",
            role="specialist",
            tenant_id=sales_id,
            password_hash=auth_mod.hash_password("Sales#123"),
            is_active=True,
            token_version=1,
        )
        session.add(sales_user)

        # 法务部已完成任务（含高/中/低 + 已抑制误报共 4 条）
        done_task = ReviewTask(
            title="企业软件采购合同",
            file_name="soft_buy.docx",
            file_path=str(upload_dir / "soft_buy.docx"),
            our_side="甲方",
            mode="rules",
            status="done",
            high_count=1,
            medium_count=1,
            low_count=1,
            tenant_id=legal_id,
        )
        pending_task = ReviewTask(
            title="待审中合同",
            file_name="pending.docx",
            file_path=str(upload_dir / "pending.docx"),
            mode="rules",
            status="pending",
            tenant_id=legal_id,
        )
        session.add_all([done_task, pending_task])
        session.flush()

        f_high = ReviewFinding(
            task_id=done_task.id,
            rule_id="penalty_over_limit",
            rule_name="违约金过高",
            severity="high",
            category="违约责任",
            legal_basis="《民法典》第五百八十五条",
            clause_no="第五条",
            quote="违约金按合同总额50%支付",
            message="违约金超过20%红线",
            suggestion="建议下调至20%以内",
            pos=10,
            status="active",
        )
        f_med = ReviewFinding(
            task_id=done_task.id,
            rule_id="jurisdiction_external",
            rule_name="管辖地偏离",
            severity="medium",
            category="争议解决",
            legal_basis="《民事诉讼法》第三十五条",
            clause_no="第十条",
            quote="提交对方所在地法院诉讼",
            message="管辖地非我方所在城市",
            suggestion="改为甲方所在地法院",
            pos=20,
            status="confirmed",
        )
        f_low = ReviewFinding(
            task_id=done_task.id,
            rule_id="missing_force_majeure",
            rule_name="缺失不可抗力",
            severity="low",
            category="合同完备性",
            legal_basis="《民法典》第五百九十条",
            clause_no="全篇",
            quote="",
            message="未约定不可抗力条款",
            suggestion="补充不可抗力免责条文",
            pos=-1,
            status="active",
        )
        f_supp = ReviewFinding(
            task_id=done_task.id,
            rule_id="auto_renewal",
            rule_name="自动续期",
            severity="medium",
            category="合同期限",
            legal_basis="",
            clause_no="第八条",
            quote="到期自动续期一年",
            message="已标为误报",
            suggestion="无",
            pos=30,
            status="suppressed",
        )
        session.add_all([f_high, f_med, f_low, f_supp])
        session.commit()

        done_task_id = done_task.id
        pending_task_id = pending_task.id
        f_ids = {
            "high": f_high.id,
            "med": f_med.id,
            "low": f_low.id,
            "supp": f_supp.id,
        }

    yield {
        "client": client,
        "SessionLocal": SessionLocal,
        "legal_id": legal_id,
        "sales_id": sales_id,
        "done_task_id": done_task_id,
        "pending_task_id": pending_task_id,
        "f_ids": f_ids,
    }

    throttle_mod.reset_share_throttle()
    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def _login_tok(client: TestClient, username: str, password: str | None = None) -> str:
    payload = {"username": username}
    if password is not None:
        payload["password"] = password
    r = client.post("/api/auth/login", json=payload)
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_01_create_full_and_subset_shares_plus_validation(t78_env):
    """① 全量与子集创建、suppressed 过滤、实时子集统计及空数组/非done/跨任务校验 422。"""
    client = t78_env["client"]
    SessionLocal = t78_env["SessionLocal"]
    tid = t78_env["done_task_id"]
    f_ids = t78_env["f_ids"]
    tok = _login_tok(client, "specialist")
    headers = {"Authorization": f"Bearer {tok}"}

    # 非 done 任务 422
    assert (
        client.post(f"/api/tasks/{t78_env['pending_task_id']}/shares", json={}, headers=headers).status_code
        == 422
    )
    # 显式传空列表 [] 422
    assert (
        client.post(f"/api/tasks/{tid}/shares", json={"finding_ids": []}, headers=headers).status_code
        == 422
    )
    # 仅传 suppressed 条目 422
    assert (
        client.post(
            f"/api/tasks/{tid}/shares",
            json={"finding_ids": [f_ids["supp"]]},
            headers=headers,
        ).status_code
        == 422
    )
    # 传不存在/跨任务 finding_id 422
    assert (
        client.post(f"/api/tasks/{tid}/shares", json={"finding_ids": [999999]}, headers=headers).status_code
        == 422
    )

    # 全量分享（finding_ids=None -> 仅含 3 条非 suppressed）
    r_full = client.post(f"/api/tasks/{tid}/shares", json={"expires_hours": 24}, headers=headers)
    assert r_full.status_code == 200, r_full.text
    full_data = r_full.json()
    assert full_data["finding_count"] == 3
    assert full_data["has_access_code"] is False
    assert full_data["share_path"] == f"/share/{full_data['token']}"

    pub_full = client.get(f"/api/shares/{full_data['token']}").json()
    assert pub_full["high_count"] == 1
    assert pub_full["medium_count"] == 1
    assert pub_full["low_count"] == 1
    assert pub_full["our_side"] == "甲方"
    assert len(pub_full["findings"]) == 3
    assert all(f["status"] != "suppressed" for f in pub_full["findings"])
    assert all(f["domain"] for f in pub_full["findings"])

    # 勾选子集（高危 + suppressed，自动剔除 suppressed 仅留高危 1 条且按子集统计）
    r_sub = client.post(
        f"/api/tasks/{tid}/shares",
        json={"finding_ids": [f_ids["high"], f_ids["supp"]], "domain_filter": "财务账"},
        headers=headers,
    )
    assert r_sub.status_code == 200, r_sub.text
    sub_data = r_sub.json()
    assert sub_data["finding_count"] == 1

    pub_sub = client.get(f"/api/shares/{sub_data['token']}").json()
    assert pub_sub["high_count"] == 1
    assert pub_sub["medium_count"] == 0
    assert pub_sub["low_count"] == 0
    assert pub_sub["domain_filter"] == "财务账"
    assert len(pub_sub["findings"]) == 1
    assert pub_sub["findings"][0]["id"] == f_ids["high"]
    assert pub_sub["findings"][0]["domain"] == "财务账"

    # 列表接口不泄露密码哈希，且包含 view_count 更新
    shares_list = client.get(f"/api/tasks/{tid}/shares", headers=headers).json()
    assert len(shares_list) == 2
    assert all("access_code_hash" not in item for item in shares_list)
    assert any(item["view_count"] >= 1 for item in shares_list)

    # AuditLog 不得包含原始 token
    with SessionLocal() as session:
        logs = session.query(AuditLog).filter_by(action="create_share").all()
        assert len(logs) == 2
        for lg in logs:
            assert full_data["token"] not in (lg.detail or "") + (lg.target or "")
            assert sub_data["token"] not in (lg.detail or "") + (lg.target or "")


def test_02_tenant_isolation_and_virtual_token_creator_compat(t78_env):
    """② 跨部门创建/查看/撤销 403；虚拟测试 Token（无库用户）creator_id 安全兼容 None。"""
    client = t78_env["client"]
    SessionLocal = t78_env["SessionLocal"]
    tid = t78_env["done_task_id"]

    legal_h = {"Authorization": f"Bearer {_login_tok(client, 'specialist')}"}
    sales_h = {"Authorization": f"Bearer {_login_tok(client, 'sales_biz', 'Sales#123')}"}
    admin_h = {"Authorization": f"Bearer {_login_tok(client, 'admin')}"}

    # 销售部用户无权创建/查看法务部任务的分享
    assert client.post(f"/api/tasks/{tid}/shares", json={}, headers=sales_h).status_code == 403
    assert client.get(f"/api/tasks/{tid}/shares", headers=sales_h).status_code == 403

    # 虚拟测试 Token（库中无该用户）创建分享不触发 FK 500
    virtual_tok = auth_mod.create_token(
        username="virtual_ci_bot",
        role="specialist",
        tenant_id=t78_env["legal_id"],
        user_id=888888,
    )
    r_v = client.post(
        f"/api/tasks/{tid}/shares",
        json={},
        headers={"Authorization": f"Bearer {virtual_tok}"},
    )
    assert r_v.status_code == 200, r_v.text
    share_id = r_v.json()["id"]
    with SessionLocal() as session:
        row = session.query(ReportShare).filter_by(id=share_id).first()
        assert row is not None and row.creator_id is None

    # 跨部门撤销 403，同部门或 admin 可撤销
    assert client.post(f"/api/shares/{share_id}/revoke", headers=sales_h).status_code == 403
    assert client.post(f"/api/shares/{share_id}/revoke", headers=legal_h).status_code == 200
    # 管理员创建与撤销全部门放行
    r_adm = client.post(f"/api/tasks/{tid}/shares", json={}, headers=admin_h)
    assert r_adm.status_code == 200
    assert client.delete(f"/api/shares/{r_adm.json()['id']}", headers=admin_h).status_code == 200


def test_03_access_code_require_auth_410_priority_and_throttle_429(t78_env, monkeypatch):
    """③ REQUIRE_AUTH=1 免登录读取、提取码顶层 JSONResponse、404/410 优先于提取码、连错 5 次 429 与审计脱敏。"""
    client = t78_env["client"]
    SessionLocal = t78_env["SessionLocal"]
    tid = t78_env["done_task_id"]
    tok = _login_tok(client, "specialist")
    headers = {"Authorization": f"Bearer {tok}"}

    # 开启强制鉴权，模拟生产环境
    monkeypatch.setenv("REQUIRE_AUTH", "1")

    # 创建带提取码的分享
    r_create = client.post(
        f"/api/tasks/{tid}/shares",
        json={"access_code": "Sale88", "expires_hours": 168},
        headers=headers,
    )
    assert r_create.status_code == 200, r_create.text
    share_id = r_create.json()["id"]
    share_tok = r_create.json()["token"]
    assert r_create.json()["has_access_code"] is True

    # AuditLog 中绝不含明文提取码与 token
    with SessionLocal() as session:
        logs = session.query(AuditLog).filter_by(action="create_share", target=f"share:{share_id}").all()
        assert len(logs) == 1
        assert "Sale88" not in (logs[0].detail or "")
        assert share_tok not in (logs[0].detail or "")

    # 不存在 token -> 404
    assert client.get("/api/shares/nonexistent_token_xyz").status_code == 404

    # 未传提取码 -> 403 顶层 need_access_code=True, code_error=False
    r_no_code = client.get(f"/api/shares/{share_tok}")
    assert r_no_code.status_code == 403
    assert r_no_code.json()["need_access_code"] is True
    assert r_no_code.json()["code_error"] is False

    # 连错 5 次提取码 -> 第 1~5 次返回 403 code_error=True，第 6 次触发 429 锁定
    for _ in range(5):
        r_bad = client.get(f"/api/shares/{share_tok}", headers={"X-Share-Code": "wrong9"})
        assert r_bad.status_code == 403
        assert r_bad.json()["need_access_code"] is True
        assert r_bad.json()["code_error"] is True

    r_locked = client.get(f"/api/shares/{share_tok}", headers={"X-Share-Code": "Sale88"})
    assert r_locked.status_code == 429

    # 清除限流后，REQUIRE_AUTH=1 下不带 Authorization（及残留过期坏 Token）携带正确 X-Share-Code 仍正常返 200
    throttle_mod.reset_share_throttle()
    r_ok = client.get(f"/api/shares/{share_tok}", headers={"X-Share-Code": "Sale88"})
    assert r_ok.status_code == 200
    assert len(r_ok.json()["findings"]) == 3
    r_stale = client.get(
        f"/api/shares/{share_tok}",
        headers={"X-Share-Code": "Sale88", "Authorization": "Bearer stale.expired.token"},
    )
    assert r_stale.status_code == 200

    # 撤销后（即使传错或不传提取码）必须优先返回 410 而非 403
    assert client.post(f"/api/shares/{share_id}/revoke", headers=headers).status_code == 200
    assert client.get(f"/api/shares/{share_tok}").status_code == 410

    # 过期分享优先返回 410
    r_exp_create = client.post(
        f"/api/tasks/{tid}/shares",
        json={"access_code": "Exp123", "expires_hours": 1},
        headers=headers,
    )
    exp_id = r_exp_create.json()["id"]
    exp_tok = r_exp_create.json()["token"]
    with SessionLocal() as session:
        sh = session.query(ReportShare).filter_by(id=exp_id).first()
        sh.expires_at = datetime.now() - timedelta(minutes=5)
        session.commit()
    assert client.get(f"/api/shares/{exp_tok}").status_code == 410


def test_04_delete_task_cascades_report_shares(t78_env):
    """④ 删除关联任务时级联清理 report_shares，无外键报错且分享链接同步失效。"""
    client = t78_env["client"]
    SessionLocal = t78_env["SessionLocal"]
    tid = t78_env["done_task_id"]
    headers = {"Authorization": f"Bearer {_login_tok(client, 'specialist')}"}

    r_share = client.post(f"/api/tasks/{tid}/shares", json={}, headers=headers)
    assert r_share.status_code == 200
    share_tok = r_share.json()["token"]

    r_del = client.delete(f"/api/tasks/{tid}", headers=headers)
    assert r_del.status_code == 200, r_del.text
    assert r_del.json()["ok"] is True

    with SessionLocal() as session:
        assert session.query(ReportShare).filter_by(task_id=tid).count() == 0
    assert client.get(f"/api/shares/{share_tok}").status_code == 404
