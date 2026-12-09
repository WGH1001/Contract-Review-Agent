# -*- coding: utf-8 -*-
"""T23 / T29 / T42 单元测试：全后端 TestClient 端到端测试套件（共 24 个纯离线用例）。

覆盖：登录与身份探测、RBAC 管理员守卫、审计日志查询与自动埋点中间件、
端到端审查全链路（登录→上传→执行→详情→Redline/Word/CSV 导出→误报反馈→大盘→规则→QA）、
T29 演示密码校验、以及 T42 生产安全三件套（bcrypt 哈希校验 / 首次改密标记 / 改密接口 / 运维脚本 / AUTH_SECRET 守卫）。
"""
import io
import json
from pathlib import Path
import zipfile

import docx
from fastapi.testclient import TestClient
import pytest

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, Tenant
import backend.routers.tasks as tasks_router_mod
from backend.worker import TaskWorker, reset_worker
import core.feedback as feedback_mod
from core.feedback import init_db as init_fb_db
from core.interfaces import LLMResponse
import core.llm_gateway as llm_gateway_mod
import core.react_agent as react_agent_mod


class FakeLLMClient:
    """零 Token 离线 FakeClient：供端到端 QA 问答测试注入。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def chat(self, messages, model_tier='flash'):
        self.calls.append({'messages': list(messages), 'model_tier': model_tier})
        item = self._responses.pop(0)
        content = json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else str(item)
        return LLMResponse(
            content=content,
            model='fake-glm-flash',
            prompt_tokens=100,
            completion_tokens=50,
            cost_estimate=0.0002,
        )


def _build_contract_docx_bytes() -> bytes:
    """动态生成一份包含多项确定性风险埋点的 .docx 合同字节流。"""
    doc = docx.Document()
    doc.add_paragraph("技术开发与服务合同（2026端到端测试版）")
    doc.add_paragraph(
        "第一条 项目内容与价款：乙方为甲方开发企业级合同审查智能体，"
        "本合同总价为人民币伍拾万元整（¥480,000.00）。"
    )
    doc.add_paragraph(
        "第二条 付款与定金：甲方于签订后支付合同总额30%的定金，尾款于验收后180日内支付。"
    )
    doc.add_paragraph(
        "第三条 知识产权与解除：研发成果知识产权归甲方所有。甲方有权随时解除合同，且对间接损失概不负责。"
    )
    doc.add_paragraph(
        "第五条 违约责任与争议解决：任何一方违约应支付合同总额50%的违约金，"
        "逾期付款按每日万分之八计息。争议提交上海市浦东新区人民法院诉讼解决。"
    )
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture()
def e2e_env(tmp_path, monkeypatch):
    """在 tmp_path 下初始化带种子数据的完整企业库、独立 TaskWorker 与 FastAPI TestClient。"""
    db_file = tmp_path / "e2e_enterprise.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", upload_dir)

    fb_file = tmp_path / "e2e_feedback.db"
    init_fb_db(str(fb_file))
    monkeypatch.setattr(feedback_mod, "DB_PATH", fb_file)

    with SessionLocal() as session:
        legal_tenant = session.query(Tenant).filter_by(code="dept_legal").first()
        legal_tenant_id = legal_tenant.id

    worker = TaskWorker(session_factory=SessionLocal, max_workers=2)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    yield {
        "client": client,
        "worker": worker,
        "SessionLocal": SessionLocal,
        "legal_tenant_id": legal_tenant_id,
        "tmp_path": tmp_path,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def _login_and_get_token(client: TestClient, username: str) -> str:
    resp = client.post("/api/auth/login", json={"username": username})
    assert resp.status_code == 200
    return resp.json()["token"]


# ---------------------------------------------------------------- 1~5. 鉴权与身份探测测试
def test_01_health_check(e2e_env):
    """① 健康检查：GET /api/health -> 200 ok。"""
    resp = e2e_env["client"].get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_02_login_specialist_success(e2e_env):
    """② 法务专员登录：POST /api/auth/login -> 200 返回 token 且 role=='specialist'。"""
    client = e2e_env["client"]
    resp = client.post("/api/auth/login", json={"username": "specialist"})
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data.get("token"), str) and "." in data["token"]
    assert data["user"]["username"] == "specialist"
    assert data["user"]["role"] == "specialist"
    assert data["user"]["tenant_id"] == e2e_env["legal_tenant_id"]


def test_03_login_admin_success_and_records_audit(e2e_env):
    """③ 管理员登录：POST /api/auth/login -> role=='admin'，且在 audit_logs 写入 action='login'。"""
    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]

    resp = client.post("/api/auth/login", json={"username": "admin"})
    assert resp.status_code == 200
    assert resp.json()["user"]["role"] == "admin"

    with SessionLocal() as session:
        login_logs = (
            session.query(AuditLog)
            .filter_by(user_name="admin", action="login")
            .all()
        )
        assert len(login_logs) >= 1
        assert login_logs[-1].target == "user:admin"


def test_04_login_unknown_user_404_and_empty_username_422(e2e_env):
    """④ 登录异常矩阵：未知用户名返回 404（含人话提示）；空或缺失 username 返回 422。"""
    client = e2e_env["client"]

    r_404 = client.post("/api/auth/login", json={"username": "ghost_user"})
    assert r_404.status_code == 404
    assert "specialist" in r_404.json()["detail"]

    r_empty = client.post("/api/auth/login", json={"username": "   "})
    assert r_empty.status_code == 422

    r_missing = client.post("/api/auth/login", json={})
    assert r_missing.status_code == 422


def test_05_auth_me_with_valid_missing_and_invalid_tokens(e2e_env):
    """⑤ GET /api/auth/me：有效 token 返回身份；无 token 返回 401；伪造/篡改 token 返回 401。"""
    client = e2e_env["client"]
    token = _login_and_get_token(client, "specialist")

    r_ok = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r_ok.status_code == 200
    me_data = r_ok.json()
    assert me_data["username"] == "specialist"
    assert me_data["role"] == "specialist"
    assert me_data["tenant_id"] == e2e_env["legal_tenant_id"]

    r_no_auth = client.get("/api/auth/me")
    assert r_no_auth.status_code == 401

    r_bad_auth = client.get("/api/auth/me", headers={"Authorization": "Bearer invalid.token.sig"})
    assert r_bad_auth.status_code == 401


# ---------------------------------------------------------------- 6~7. 端到端全链路与反馈联动测试
def test_06_e2e_full_lifecycle_upload_review_detail_and_exports(e2e_env):
    """⑥ 端到端主链路：admin 登录 -> 上传 .docx 合同 -> wait_all 完成 -> 查详情 -> Redline/Word/CSV 三格式导出。"""
    client = e2e_env["client"]
    worker = e2e_env["worker"]
    tenant_id = e2e_env["legal_tenant_id"]

    admin_token = _login_and_get_token(client, "admin")
    headers = {"Authorization": f"Bearer {admin_token}"}

    docx_bytes = _build_contract_docx_bytes()
    up_resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(tenant_id)},
        files=[("files", ("端到端采购合同.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
        headers=headers,
    )
    assert up_resp.status_code == 200
    task_id = up_resp.json()[0]["id"]

    assert worker.wait_all(timeout=15.0) is True

    # 1. 查询详情
    detail_resp = client.get(f"/api/tasks/{task_id}", headers=headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["task"]["status"] == "done"
    assert len(detail["findings"]) >= 5

    # 2. 导出 Redline 批注原合同 (.docx)
    redline_resp = client.get(f"/api/reports/{task_id}/redline", headers=headers)
    assert redline_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(redline_resp.content), "r") as zf:
        assert "word/comments.xml" in zf.namelist()

    # 3. 导出独立审查报告 (.docx)
    report_resp = client.get(f"/api/reports/{task_id}/docx", headers=headers)
    assert report_resp.status_code == 200
    assert report_resp.content[:2] == b"PK"

    # 4. 导出风险明细 (.csv)
    csv_resp = client.get(f"/api/reports/{task_id}/csv", headers=headers)
    assert csv_resp.status_code == 200
    assert csv_resp.content.startswith(b"\xef\xbb\xbf")


def test_07_e2e_finding_feedback_false_positive(e2e_env):
    """⑦ 端到端反馈联动：上传执行后对某条 finding 标记 false_positive -> status 变为 suppressed。"""
    client = e2e_env["client"]
    worker = e2e_env["worker"]
    tenant_id = e2e_env["legal_tenant_id"]

    docx_bytes = _build_contract_docx_bytes()
    up_resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(tenant_id)},
        files=[("files", ("反馈合同.docx", docx_bytes, "application/octet-stream"))],
    )
    task_id = up_resp.json()[0]["id"]
    assert worker.wait_all(timeout=15.0) is True

    findings = client.get(f"/api/tasks/{task_id}").json()["findings"]
    target_fid = findings[0]["id"]

    fb_resp = client.post(
        f"/api/tasks/{task_id}/findings/{target_fid}/feedback",
        data={"action": "false_positive"},
    )
    assert fb_resp.status_code == 200
    assert fb_resp.json()["status"] == "suppressed"


# ---------------------------------------------------------------- 8~9. 审计中间件与审计查询测试
def test_08_audit_middleware_records_authenticated_and_anonymous_writes(e2e_env):
    """⑧ 审计中间件：带 token 写操作记录真实用户名；不带 token 写操作记录 user_name=='anonymous'。"""
    client = e2e_env["client"]
    worker = e2e_env["worker"]
    SessionLocal = e2e_env["SessionLocal"]
    tenant_id = e2e_env["legal_tenant_id"]

    spec_token = _login_and_get_token(client, "specialist")
    sample_txt = ("技术服务合同正文内容，长度超过一百个字符。" * 6).encode("utf-8")

    # 1. 带 specialist token 发起 POST /api/tasks
    client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(tenant_id)},
        files=[("files", ("有身份上传.txt", sample_txt, "text/plain"))],
        headers={"Authorization": f"Bearer {spec_token}"},
    )
    # 2. 匿名（不带 token）发起 POST /api/tasks
    client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(tenant_id)},
        files=[("files", ("匿名上传.txt", sample_txt, "text/plain"))],
    )
    worker.wait_all(timeout=15.0)

    with SessionLocal() as session:
        logs = (
            session.query(AuditLog)
            .filter(AuditLog.action.contains("POST /api/tasks"))
            .all()
        )
        recorded_users = {log.user_name for log in logs}
        assert "specialist" in recorded_users
        assert "anonymous" in recorded_users


def test_09_audit_logs_rbac_admin_200_specialist_403_anonymous_401(e2e_env):
    """⑨ 审计查询 RBAC 守卫：admin 访问 200；specialist 访问 403；无 token 访问 401。"""
    client = e2e_env["client"]
    admin_token = _login_and_get_token(client, "admin")
    spec_token = _login_and_get_token(client, "specialist")

    # 无 token -> 401
    r_401 = client.get("/api/audit/logs")
    assert r_401.status_code == 401

    # specialist -> 403
    r_403 = client.get(
        "/api/audit/logs",
        headers={"Authorization": f"Bearer {spec_token}"},
    )
    assert r_403.status_code == 403

    # admin -> 200
    r_200 = client.get(
        "/api/audit/logs",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_200.status_code == 200
    body = r_200.json()
    assert body["total"] >= 2
    assert isinstance(body["items"], list) and len(body["items"]) >= 2
    assert "created_at" in body["items"][0]


def test_10_audit_logs_filtering_and_pagination(e2e_env):
    """⑨-b 审计查询过滤与分页：按 user_name/action 精确过滤生效，越界 page_size 返回 422。"""
    client = e2e_env["client"]
    admin_token = _login_and_get_token(client, "admin")
    _login_and_get_token(client, "specialist")
    headers = {"Authorization": f"Bearer {admin_token}"}

    r_user = client.get("/api/audit/logs", params={"user_name": "specialist"}, headers=headers)
    assert r_user.status_code == 200
    assert r_user.json()["total"] >= 1
    assert all(item["user_name"] == "specialist" for item in r_user.json()["items"])

    r_act = client.get("/api/audit/logs", params={"action": "login"}, headers=headers)
    assert r_act.status_code == 200
    assert r_act.json()["total"] >= 2
    assert all(item["action"] == "login" for item in r_act.json()["items"])

    r_bad_page = client.get("/api/audit/logs", params={"page_size": 500}, headers=headers)
    assert r_bad_page.status_code == 422


# ---------------------------------------------------------------- 10~12. 大盘、规则与 QA 集成验证
def test_11_dashboard_stats_with_seeded_data(e2e_env):
    """⑩ 大盘统计（开箱种子数据）：done_tasks>=4，tenant_breakdown 长度为 3，各核心指标非零。"""
    client = e2e_env["client"]
    resp = client.get("/api/dashboard/stats")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_tasks"] >= 4
    assert data["done_tasks"] >= 3
    assert len(data["tenant_breakdown"]) == 3
    assert data["high_count"] > 0
    assert data["efficiency"]["manual_review_min_per_page"] == 8.0


def test_12_rules_get_and_put_with_specialist_token(e2e_env):
    """⑪ 规则路由（T79 权限收紧）：specialist 读本部门 200 / 写 403；admin 写本部门 200 并更新阈值。"""
    client = e2e_env["client"]
    spec_token = _login_and_get_token(client, "specialist")
    admin_token = _login_and_get_token(client, "admin")
    tenant_id = e2e_env["legal_tenant_id"]
    spec_headers = {"Authorization": f"Bearer {spec_token}"}
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    r_get = client.get("/api/rules", params={"tenant_id": tenant_id}, headers=spec_headers)
    assert r_get.status_code == 200
    assert len(r_get.json()["available_rules"]) == 23

    payload = {
        "tenant_id": tenant_id,
        "penalty_max_pct": 18.0,
        "deposit_max_pct": 20.0,
        "payment_max_days": 60,
        "overdue_max_wanfen": 5.0,
        "our_side": "乙方",
        "our_city": "北京市",
        "disabled_rule_ids": ["blank_unfilled"],
    }
    r_spec_put = client.put("/api/rules", json=payload, headers=spec_headers)
    assert r_spec_put.status_code == 403

    r_put = client.put("/api/rules", json=payload, headers=admin_headers)
    assert r_put.status_code == 200
    assert r_put.json()["config"]["penalty_max_pct"] == pytest.approx(18.0)


def test_13_qa_ask_end_to_end_with_fake_client(e2e_env, monkeypatch):
    """⑫ 法务问答端到端：对已上传任务发起追问，FakeLLMClient 零真实 token 返回完整解答与思维链。"""
    client = e2e_env["client"]
    worker = e2e_env["worker"]
    tenant_id = e2e_env["legal_tenant_id"]

    docx_bytes = _build_contract_docx_bytes()
    up_resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(tenant_id)},
        files=[("files", ("QA测试合同.docx", docx_bytes, "application/octet-stream"))],
    )
    task_id = up_resp.json()[0]["id"]
    assert worker.wait_all(timeout=15.0) is True

    fake_llm = FakeLLMClient([
        {
            "thought": "直接基于第五条回答违约金比例。",
            "action": "finish",
            "action_input": {},
            "answer": "本合同第五条约定了50%的违约金。",
            "citations": ["第五条"],
        }
    ])
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_llm)
    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda env=None: fake_llm)

    qa_resp = client.post(
        "/api/qa/ask",
        json={"task_id": task_id, "question": "违约金比例是多少？", "max_steps": 2},
    )
    assert qa_resp.status_code == 200
    qa_data = qa_resp.json()
    assert "50%" in qa_data["answer"]
    assert qa_data["citations"] == ["第五条"]
    assert len(qa_data["steps"]) == 1


def test_14_require_auth_strict_mode_blocks_unauthenticated(e2e_env, monkeypatch):
    """⑬ REQUIRE_AUTH=1 严格生产模式下，未携带 Bearer token 访问受 get_optional_user 保护的接口返回 401。"""
    client = e2e_env["client"]
    monkeypatch.setenv("REQUIRE_AUTH", "1")
    r = client.get("/api/auth/me")
    assert r.status_code == 401


def test_15_expired_token_rejected_with_401(e2e_env):
    """⑭ 过期 token 校验拒绝：expires_hours=-1 生成的已过期 token 访问 /api/auth/me 返回 401。"""
    from backend.auth import create_token
    client = e2e_env["client"]
    expired_tok = create_token("admin", "admin", tenant_id=1, expires_hours=-1)
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_tok}"})
    assert r.status_code == 401


def test_16_seeded_tasks_list_and_detail_accessible(e2e_env):
    """⑮ 种子台账列表与详情可直接查询，且 done 任务下包含真实 ground_truth 风险发现。"""
    client = e2e_env["client"]
    list_resp = client.get("/api/tasks", params={"status": "done"})
    assert list_resp.status_code == 200
    done_items = list_resp.json()["items"]
    assert len(done_items) >= 4

    first_done_id = done_items[0]["id"]
    det_resp = client.get(f"/api/tasks/{first_done_id}")
    assert det_resp.status_code == 200
    assert len(det_resp.json()["findings"]) >= 2

# ── T29 生产级账号密码登录（不带 password 字段保持免密兼容，见上方既有用例）──


def test_17_login_with_wrong_password_401(e2e_env):
    """⑰ T29：携带错误密码 → 401「用户名或密码错误」。"""
    client = e2e_env["client"]
    resp = client.post(
        "/api/auth/login", json={"username": "specialist", "password": "wrong-pass"}
    )
    assert resp.status_code == 401
    assert "用户名或密码错误" in resp.json()["detail"]


def test_18_login_with_correct_password_200(e2e_env):
    """⑱ T29：携带正确密码（specialist/123456）→ 200 签发 token。"""
    client = e2e_env["client"]
    resp = client.post(
        "/api/auth/login", json={"username": "specialist", "password": "123456"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["user"]["role"] == "specialist"
    assert isinstance(data["token"], str) and "." in data["token"]


def test_19_login_password_field_null_keeps_free_pass(e2e_env):
    """⑲ T29：password 字段为 null（显式 None）时保持免密通过——与
    「未携带 password 字段」语义一致，兼容旧客户端。"""
    client = e2e_env["client"]
    resp = client.post("/api/auth/login", json={"username": "specialist", "password": None})
    assert resp.status_code == 200
    assert resp.json()["user"]["username"] == "specialist"


# ── T42 生产安全三件套（bcrypt 哈希校验 / 首次改密标记 / 改密接口 / 运维脚本 / AUTH_SECRET 守卫）──


def test_20_t42_empty_password_hash_compatible_and_must_change_flag(e2e_env):
    """⑳ T42：password_hash 为空的存量演示账号保持免密/演示密码兼容，且登录响应附 must_change_password=True。"""
    client = e2e_env["client"]
    resp = client.post("/api/auth/login", json={"username": "specialist"})
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("must_change_password") is True
    assert data["user"].get("must_change_password") is True


def test_21_t42_set_password_endpoint_and_bcrypt_verification(e2e_env):
    """㉑ T42：首次通过 POST /api/auth/password 设置 bcrypt 密码（无需 old_password）后，
    新密码登录 200 且 must_change_password=False；空密码或原演示密码（123456）登录均返 401。"""
    from backend.models import User

    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]

    token = _login_and_get_token(client, "specialist")
    headers = {"Authorization": f"Bearer {token}"}

    # 1. 首次置密（password_hash 为空，无需传 old_password）
    r_set = client.post(
        "/api/auth/password",
        json={"new_password": "NewSecPass#2026"},
        headers=headers,
    )
    assert r_set.status_code == 200
    assert r_set.json()["must_change_password"] is False

    with SessionLocal() as session:
        u = session.query(User).filter_by(username="specialist").first()
        assert u.password_hash is not None
        assert u.password_hash.startswith("$2")

    # 2. 置密后：不传密码或传旧演示密码 123456 一律 401
    r_no_pwd = client.post("/api/auth/login", json={"username": "specialist"})
    assert r_no_pwd.status_code == 401

    r_old_demo = client.post("/api/auth/login", json={"username": "specialist", "password": "123456"})
    assert r_old_demo.status_code == 401

    # 3. 传正确新密码 -> 200 且 must_change_password=False
    r_ok = client.post("/api/auth/login", json={"username": "specialist", "password": "NewSecPass#2026"})
    assert r_ok.status_code == 200
    assert r_ok.json()["must_change_password"] is False


def test_22_t42_change_password_requires_old_password_when_hash_exists(e2e_env):
    """㉒ T42 / T79（方案一升级）：已有 password_hash 后改密必须校验 old_password；
    改密后返回新 token 供后续操作，旧 token 因 token_version 递增立即返回 401。"""
    client = e2e_env["client"]
    old_token = _login_and_get_token(client, "specialist")
    old_headers = {"Authorization": f"Bearer {old_token}"}

    # 未登录访问改密接口 -> 401
    assert client.post("/api/auth/password", json={"new_password": "ValidPass123"}).status_code == 401
    # 密码过短 -> 422
    assert client.post("/api/auth/password", json={"new_password": "123"}, headers=old_headers).status_code == 422

    # 首次设置密码 -> 成功并返回新 token，旧 token 立即失效
    r_first = client.post("/api/auth/password", json={"new_password": "FirstPass#1"}, headers=old_headers)
    assert r_first.status_code == 200
    new_token = r_first.json().get("token")
    assert isinstance(new_token, str) and new_token and new_token != old_token
    assert client.get("/api/auth/me", headers=old_headers).status_code == 401

    headers = {"Authorization": f"Bearer {new_token}"}
    assert client.get("/api/auth/me", headers=headers).status_code == 200

    # 已有哈希时：不传 old_password 或传错 old_password -> 401
    r_missing_old = client.post("/api/auth/password", json={"new_password": "SecondPass#2"}, headers=headers)
    assert r_missing_old.status_code == 401

    r_wrong_old = client.post(
        "/api/auth/password",
        json={"old_password": "WrongOldPass", "new_password": "SecondPass#2"},
        headers=headers,
    )
    assert r_wrong_old.status_code == 401

    # 传正确 old_password -> 200 更新成功并再签发新 token
    r_change_ok = client.post(
        "/api/auth/password",
        json={"old_password": "FirstPass#1", "new_password": "SecondPass#2"},
        headers=headers,
    )
    assert r_change_ok.status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401

    assert client.post("/api/auth/login", json={"username": "specialist", "password": "FirstPass#1"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "specialist", "password": "SecondPass#2"}).status_code == 200


def test_23_t42_reset_password_cli_tool_and_clear_fallback(e2e_env):
    """㉓ T42：验证 scripts/reset_password.py 运维工具可重置 bcrypt 密码及清空恢复演示模式。"""
    import sys
    scripts_dir = str(Path(__file__).resolve().parent.parent / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import reset_password as rp_mod

    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]

    # 1. 使用运维工具为 admin 置密
    rp_mod.reset_user_password("admin", "AdminProd#999", session_factory=SessionLocal)

    assert client.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).status_code == 401
    r_ok = client.post("/api/auth/login", json={"username": "admin", "password": "AdminProd#999"})
    assert r_ok.status_code == 200
    assert r_ok.json()["must_change_password"] is False

    # 2. 使用 clear=True 清空哈希，恢复免密/演示兼容
    rp_mod.reset_user_password("admin", None, session_factory=SessionLocal, clear=True)
    r_demo = client.post("/api/auth/login", json={"username": "admin"})
    assert r_demo.status_code == 200
    assert r_demo.json()["must_change_password"] is True


def test_24_t42_auth_secret_guard_rejects_dev_default_when_debug_off(monkeypatch):
    """㉔ T42：未配置 AUTH_SECRET 且 DEBUG=0（非 DEBUG=1 模式）时拒绝使用开发默认密钥。"""
    import backend.auth as auth_mod

    monkeypatch.delenv("AUTH_SECRET", raising=False)
    monkeypatch.setattr(auth_mod, "_SECRET", auth_mod._DEV_DEFAULT_SECRET)
    monkeypatch.setenv("DEBUG", "0")

    with pytest.raises(RuntimeError, match="AUTH_SECRET"):
        auth_mod.create_token("admin", "admin", tenant_id=1)

    # 开启 DEBUG=1 时允许使用默认密钥
    monkeypatch.setenv("DEBUG", "1")
    tok_dev = auth_mod.create_token("admin", "admin", tenant_id=1)
    assert auth_mod.verify_token(tok_dev)["sub"] == "admin"

    # DEBUG=0 但显式配置了独立 AUTH_SECRET 时正常工作
    monkeypatch.setenv("DEBUG", "0")
    monkeypatch.setenv("AUTH_SECRET", "prod-custom-hmac-secret-2026")
    tok_prod = auth_mod.create_token("admin", "admin", tenant_id=1)
    assert auth_mod.verify_token(tok_prod)["sub"] == "admin"
# ── T50 公司智能体平台接入适配层（SSO 签名登录 / 503 防裸奔 / 403 篡改拦截 / 401 过期拦截 / 幂等建号 / manifest 探针）──


def test_25_t50_sso_unconfigured_secret_returns_503(e2e_env, monkeypatch):
    """㉕ T50 硬约束 1：未配置环境变量 SSO_SECRET 时，POST /api/auth/sso 直接返回 503（防裸奔）。"""
    client = e2e_env["client"]
    monkeypatch.delenv("SSO_SECRET", raising=False)

    resp = client.post(
        "/api/auth/sso",
        json={
            "username": "platform_user",
            "role": "specialist",
            "tenant_id": e2e_env["legal_tenant_id"],
            "exp": 9999999999,
            "sig": "0" * 64,
        },
    )
    assert resp.status_code == 503
    assert "SSO_SECRET" in resp.json()["detail"]


def test_26_t50_sso_valid_signature_and_idempotent_user_creation(e2e_env, monkeypatch):
    """㉖ T50 硬约束 2：合法 HMAC-SHA256 签名通过 SSO 免密登录并自动建号；重复调用幂等不重复建号，且记录 sso_login 审计日志。"""
    import time
    from backend.models import User
    from backend.routers.auth import compute_sso_signature

    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]
    tenant_id = e2e_env["legal_tenant_id"]

    sso_secret = "company-agent-hub-sso-secret-2026"
    monkeypatch.setenv("SSO_SECRET", sso_secret)

    exp = int(time.time()) + 3600
    username = "hub_lawyer_01"
    role = "specialist"
    sig = compute_sso_signature(sso_secret, username, role, tenant_id, exp)

    # 1. 首次 SSO 登录 -> 自动创建新用户并返回有效 token
    r1 = client.post(
        "/api/auth/sso",
        json={
            "username": username,
            "role": role,
            "tenant_id": tenant_id,
            "exp": exp,
            "sig": sig,
        },
    )
    assert r1.status_code == 200
    data1 = r1.json()
    assert isinstance(data1.get("token"), str) and "." in data1["token"]
    assert data1["user"]["username"] == username
    assert data1["user"]["role"] == role
    assert data1["user"]["tenant_id"] == tenant_id

    # 用签发的 token 访问 /api/auth/me 正常通过
    me_resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {data1['token']}"})
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == username

    # 2. 第二次重复调用（幂等校验：不报错、不产生重复用户行）
    r2 = client.post(
        "/api/auth/sso",
        json={
            "username": username,
            "role": role,
            "tenant_id": tenant_id,
            "exp": exp,
            "sig": sig,
        },
    )
    assert r2.status_code == 200
    assert r2.json()["user"]["username"] == username

    with SessionLocal() as session:
        users = session.query(User).filter_by(username=username).all()
        assert len(users) == 1
        sso_logs = (
            session.query(AuditLog)
            .filter_by(user_name=username, action="sso_login")
            .all()
        )
        assert len(sso_logs) == 2


def test_27_t50_sso_tampered_signature_403_and_expired_401(e2e_env, monkeypatch):
    """㉗ T50：签名篡改或参数篡改返回 403；exp 时间戳过期返回 401。"""
    import time
    from backend.routers.auth import compute_sso_signature

    client = e2e_env["client"]
    tenant_id = e2e_env["legal_tenant_id"]
    sso_secret = "company-agent-hub-sso-secret-2026"
    monkeypatch.setenv("SSO_SECRET", sso_secret)

    valid_exp = int(time.time()) + 3600
    sig = compute_sso_signature(sso_secret, "sso_user_x", "specialist", tenant_id, valid_exp)

    # 1. 篡改 role 参数（specialist -> admin）但沿用原签名 -> 403
    r_tampered = client.post(
        "/api/auth/sso",
        json={
            "username": "sso_user_x",
            "role": "admin",
            "tenant_id": tenant_id,
            "exp": valid_exp,
            "sig": sig,
        },
    )
    assert r_tampered.status_code == 403

    # 2. 过期时间戳（exp 在过去）-> 401
    expired_exp = int(time.time()) - 60
    expired_sig = compute_sso_signature(sso_secret, "sso_user_x", "specialist", tenant_id, expired_exp)
    r_expired = client.post(
        "/api/auth/sso",
        json={
            "username": "sso_user_x",
            "role": "specialist",
            "tenant_id": tenant_id,
            "exp": expired_exp,
            "sig": expired_sig,
        },
    )
    assert r_expired.status_code == 401


def test_28_t50_agent_manifest_probe_and_no_sensitive_leak(e2e_env):
    """㉘ T50 硬约束 4：GET /api/agent/manifest 返回能力名片与健康状态，且绝不泄露内部路径、账号或密钥。"""
    client = e2e_env["client"]
    resp = client.get("/api/agent/manifest")
    assert resp.status_code == 200
    data = resp.json()

    assert data["status"] == "ok"
    assert data["service"] == "contract-review-agent"
    assert isinstance(data.get("capabilities"), list)
    for cap in ("contract_review", "legal_qa", "redline_export"):
        assert cap in data["capabilities"]

    raw_json = json.dumps(data, ensure_ascii=False)
    for forbidden in ("enterprise.db", "dev-secret", "admin123", "123456", "C:\\", "/app/data"):
        assert forbidden not in raw_json


# ── T55 风险卡片 AI 一键重写示范条款（POST /api/qa/rewrite-clause）──


def test_29_t55_rewrite_clause_unauthenticated_returns_401(e2e_env):
    """㉙ T55(a)：未携带登录凭据调用 POST /api/qa/rewrite-clause 返回 401。"""
    client = e2e_env["client"]
    resp = client.post(
        "/api/qa/rewrite-clause",
        json={
            "clause_no": "第五条",
            "rule_name": "违约金比例过高",
            "suggestion": "建议将违约金调至20%以内",
            "clause_text": "第五条 违约责任：任何一方违约应支付合同总额50%的违约金。",
        },
    )
    assert resp.status_code == 401


def test_30_t55_rewrite_clause_success_with_fake_llm(e2e_env, monkeypatch):
    """㉚ T55(b)：登录状态下 mock LLM 返回合法 JSON -> 200 且 rewritten_clause/explanation 字段正确，并记录审计日志。"""
    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]
    token = _login_and_get_token(client, "specialist")
    headers = {"Authorization": f"Bearer {token}"}

    fake_llm = FakeLLMClient([
        {
            "rewritten_clause": "第五条 违约责任：任何一方违约，应向守约方支付合同总额20%的违约金。",
            "explanation": "将违约金比例由50%下调至20%法定合理范围内。",
        }
    ])
    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda env=None: fake_llm)

    resp = client.post(
        "/api/qa/rewrite-clause",
        json={
            "clause_no": "第五条",
            "rule_name": "违约金比例过高",
            "suggestion": "建议将违约金调至20%以内",
            "clause_text": "第五条 违约责任：任何一方违约应支付合同总额50%的违约金。",
            "our_side": "乙方",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["rewritten_clause"] == "第五条 违约责任：任何一方违约，应向守约方支付合同总额20%的违约金。"
    assert "20%" in data["explanation"]
    assert len(fake_llm.calls) == 1

    with SessionLocal() as session:
        logs = (
            session.query(AuditLog)
            .filter_by(user_name="specialist", action="rewrite_clause")
            .all()
        )
        assert len(logs) >= 1
        assert logs[-1].target == "rule:违约金比例过高"


def test_31_t55_rewrite_clause_exceeds_length_limit_returns_422(e2e_env):
    """㉛ T55(c)：clause_text 超过 8000 字符或 suggestion 超过 1000 字符时返回 422。"""
    client = e2e_env["client"]
    token = _login_and_get_token(client, "specialist")
    headers = {"Authorization": f"Bearer {token}"}

    r_long_clause = client.post(
        "/api/qa/rewrite-clause",
        json={
            "clause_no": "第一条",
            "rule_name": "违约金比例过高",
            "suggestion": "建议调低违约金",
            "clause_text": "甲" * 8001,
        },
        headers=headers,
    )
    assert r_long_clause.status_code == 422

    r_long_sugg = client.post(
        "/api/qa/rewrite-clause",
        json={
            "clause_no": "第一条",
            "rule_name": "违约金比例过高",
            "suggestion": "改" * 1001,
            "clause_text": "第一条 违约金为50%。",
        },
        headers=headers,
    )
    assert r_long_sugg.status_code == 422


def test_32_t55_rewrite_clause_empty_content_retries_and_succeeds(e2e_env, monkeypatch):
    """㉜ T55(d)：首次 LLM 返回空 content 时自动重试一次并成功返回 200。"""
    client = e2e_env["client"]
    token = _login_and_get_token(client, "specialist")
    headers = {"Authorization": f"Bearer {token}"}

    fake_llm = FakeLLMClient([
        "",
        {
            "rewritten_clause": "第二条 付款账期：甲方应于验收合格后60日内支付尾款。",
            "explanation": "将原180日超长账期缩短至60日。",
        },
    ])
    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda env=None: fake_llm)

    resp = client.post(
        "/api/qa/rewrite-clause",
        json={
            "clause_no": "第二条",
            "rule_name": "付款周期过长",
            "suggestion": "建议将付款账期缩短至60日以内",
            "clause_text": "第二条 付款账期：尾款于验收后180日内支付。",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    assert len(fake_llm.calls) == 2
    assert "60日" in resp.json()["rewritten_clause"]


# ---------------------------------------------------------------- 33~36. T56 审计日志 CSV 导出与报告中心批量打包 ZIP 测试
def test_33_t56_audit_export_csv_rbac_non_admin_403_and_unauth_401(e2e_env):
    """㉝ T56(a)：非管理员或未登录调用 GET /api/audit/export.csv 分别返回 403 / 401。"""
    client = e2e_env["client"]
    spec_token = _login_and_get_token(client, "specialist")

    r_unauth = client.get("/api/audit/export.csv")
    assert r_unauth.status_code == 401

    r_forbidden = client.get(
        "/api/audit/export.csv",
        headers={"Authorization": f"Bearer {spec_token}"},
    )
    assert r_forbidden.status_code == 403


def test_34_t56_audit_export_csv_filtered_bom_and_formula_injection_defense(e2e_env):
    """㉞ T56(b)：带筛选条件导出审计 CSV -> 含 UTF-8 BOM 头、行数与造数一致、公式注入前置制表符。"""
    import csv as std_csv

    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]
    legal_tid = e2e_env["legal_tenant_id"]
    admin_token = _login_and_get_token(client, "admin")

    with SessionLocal() as session:
        session.add(
            AuditLog(
                user_name="admin",
                role="admin",
                tenant_id=legal_tid,
                action="t56_custom_export",
                target="task:101",
                detail="正常审计详情记录",
            )
        )
        session.add(
            AuditLog(
                user_name="admin",
                role="admin",
                tenant_id=legal_tid,
                action="t56_custom_export",
                target="=SUM(1,2)",
                detail="@cmd|'/c calc'!A0",
            )
        )
        session.add(
            AuditLog(
                user_name="specialist",
                role="specialist",
                tenant_id=legal_tid,
                action="t56_other_action",
                target="task:102",
                detail="不应被过滤命中",
            )
        )
        session.commit()

    resp = client.get(
        "/api/audit/export.csv",
        params={"action": "t56_custom_export", "user_name": "admin"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200
    assert resp.content.startswith(b"\xef\xbb\xbf")
    assert "attachment" in resp.headers.get("content-disposition", "")

    text_content = resp.content.decode("utf-8-sig")
    rows = list(std_csv.reader(io.StringIO(text_content)))
    assert rows[0] == ["ID", "时间", "用户", "角色", "租户", "动作", "目标", "详情"]
    assert len(rows) == 3
    # id 倒序：最新插入的公式注入测试行在 rows[1]
    assert rows[1][6].startswith("\t=SUM(1,2)")
    assert rows[1][7].startswith("\t@cmd")
    assert rows[2][7] == "正常审计详情记录"


def test_35_t56_reports_export_zip_packs_multiple_files_with_utf8_names(e2e_env):
    """㉟ T56(c)：POST /api/reports/export-zip 正常打包多份审查报告并校验 zip 内中文文件名。"""
    from backend.models import ReviewTask

    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]
    legal_tid = e2e_env["legal_tenant_id"]
    spec_token = _login_and_get_token(client, "specialist")

    with SessionLocal() as session:
        legal_tasks = (
            session.query(ReviewTask)
            .filter_by(tenant_id=legal_tid, status="done")
            .order_by(ReviewTask.id.asc())
            .all()
        )
        # T61 部门精简后全部演示任务同挂法务部，按文件名精准取两份目标
        target_ids = [
            t.id for t in legal_tasks
            if t.file_name in ("测试服务合同-含风险样本.docx", "NDA-01.docx")
        ]
        assert len(target_ids) == 2

    resp = client.post(
        "/api/reports/export-zip",
        json={"task_ids": target_ids},
        headers={"Authorization": f"Bearer {spec_token}"},
    )
    assert resp.status_code == 200
    assert resp.headers.get("content-type") == "application/zip"

    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        names = zf.namelist()
        assert len(names) == 2
        assert "审查报告_测试服务合同-含风险样本.docx" in names
        assert "审查报告_NDA-01.docx" in names


def test_36_t56_reports_export_zip_skips_unauthorized_or_missing_and_422_over_limit(e2e_env):
    """㊱ T56(d)：越权/不存在的 task_id 自动跳过不中断；全无效返 404；数量超 50 返 422。"""
    from backend.models import ReviewTask

    client = e2e_env["client"]
    SessionLocal = e2e_env["SessionLocal"]
    legal_tid = e2e_env["legal_tenant_id"]
    spec_token = _login_and_get_token(client, "specialist")
    headers = {"Authorization": f"Bearer {spec_token}"}

    with SessionLocal() as session:
        # T61 部门精简后种子无他租户任务，显式补建越权样本
        from backend.models import Tenant as _Tenant
        other_tenant = session.query(_Tenant).filter(_Tenant.code != "dept_legal").first()
        if other_tenant is None:
            other_tenant = _Tenant(code="dept_sales", name="销售部")
            session.add(other_tenant)
            session.commit()
            session.refresh(other_tenant)
        other_tenant_task = ReviewTask(
            title="越权样本任务", file_name="other.docx", file_path="x",
            mode="rules", status="done", tenant_id=other_tenant.id,
        )
        session.add(other_tenant_task)
        session.commit()
        own_task = (
            session.query(ReviewTask)
            .filter_by(tenant_id=legal_tid, status="done")
            .first()
        )
        assert own_task is not None
        own_tid = own_task.id
        other_tid = other_tenant_task.id

    # 1. 混合有效 + 越权 + 不存在 task_id -> 仅打包有权限的有效报告
    r_mixed = client.post(
        "/api/reports/export-zip",
        json={"task_ids": [own_tid, other_tid, 999999]},
        headers=headers,
    )
    assert r_mixed.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_mixed.content), "r") as zf:
        assert len(zf.namelist()) == 1

    # 2. 全部越权或不存在 -> 404 人话报错
    r_all_invalid = client.post(
        "/api/reports/export-zip",
        json={"task_ids": [other_tid, 999999]},
        headers=headers,
    )
    assert r_all_invalid.status_code == 404

    # 3. 数量超过 50 上限 -> 422
    r_over_limit = client.post(
        "/api/reports/export-zip",
        json={"task_ids": list(range(1, 52))},
        headers=headers,
    )
    assert r_over_limit.status_code == 422

