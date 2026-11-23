# -*- coding: utf-8 -*-
"""T74 测试：AI 语义审查（orchestrator + TaskWorker）与双版本比对 AI 评估（/api/diff/assess）全链路接入个人模型配置。

覆盖场景：
    1. resolve_user_llm_client_by_user_id：支持按 user_id 解析启用配置，缺失/停用/损坏密文均静默回退 None；
    2. core.orchestrator.run_review(..., use_llm=True, client=custom_client)：优先复用注入客户端执行抽取与语义审查并汇总用量，不回退全局网关；
    3. POST /api/tasks（mode='llm'）+ TaskWorker 端到端异步链路：
       - 用户 A 已启用个人 Key -> 语义审查全程走用户 A 自定义 base_url/api_key/model，全局网关调用次数=0；
       - 用户 B 无个人 Key -> 绝不越权使用用户 A 配置，自动回退全局网关；
       - 全局 Key 缺失导致任务 failed 后，用户 A 启用个人 Key 再调 /retry -> 自动改走个人 Key 跑通；
    4. POST /api/diff/assess：
       - 用户 A 已启用个人 Key -> 走用户 A 个人客户端；
       - 用户 B 无个人 Key -> 自动回退全局网关。
"""
import json
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from backend.auth import create_token
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, ReviewFinding, ReviewTask, Tenant, User, UserModelConfig
import backend.routers.diff as diff_router_mod
import backend.routers.tasks as tasks_router_mod
from backend.utils.user_llm import resolve_user_llm_client_by_user_id
from backend.worker import TaskWorker, reset_worker
import core.feedback as feedback_mod
from core.feedback import init_db as init_fb_db
from core.interfaces import LLMResponse
import core.llm_gateway as llm_gateway_mod
from core.llm_gateway import LLMClient
from core.orchestrator import run_review


def _url(scheme: str, host_and_path: str) -> str:
    return f"{scheme}://{host_and_path}"


_SAMPLE_CONTRACT = (
    "云计算服务协议\n"
    "甲方：甲公司\n"
    "乙方：乙公司\n\n"
    "第一条 服务内容\n"
    "乙方为甲方提供云算力与模型服务。\n\n"
    "第二条 违约责任\n"
    "任何一方违约应承担全部不可预见损失及违约金，乙方对一切服务中断均不承担任何责任。\n"
)


@pytest.fixture()
def t74_env(tmp_path, monkeypatch):
    """隔离构建 tmp 数据库、tmp uploads 目录、双用户（user_a 有个人配置 / user_b 无配置）与 TaskWorker。"""
    db_file = tmp_path / "t74_enterprise.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=False)
    SessionLocal = get_session_factory(engine)

    fb_file = tmp_path / "t74_feedback.db"
    init_fb_db(str(fb_file))
    monkeypatch.setattr(feedback_mod, "DB_PATH", fb_file)

    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", uploads_dir)

    sample_path = tmp_path / "t74_contract.txt"
    sample_path.write_text(_SAMPLE_CONTRACT, encoding="utf-8", newline="\n")

    with SessionLocal() as session:
        tenant = Tenant(code="dept_legal", name="法务部")
        session.add(tenant)
        session.flush()

        user_a = User(
            username="user_a",
            display_name="配好Key的专员",
            role="specialist",
            tenant_id=tenant.id,
        )
        user_b = User(
            username="user_b",
            display_name="未配Key的访客",
            role="specialist",
            tenant_id=tenant.id,
        )
        session.add_all([user_a, user_b])
        session.commit()

        user_a_id = user_a.id
        user_b_id = user_b.id
        tenant_id = tenant.id

    token_a = create_token("user_a", "specialist", tenant_id=tenant_id)
    token_b = create_token("user_b", "specialist", tenant_id=tenant_id)

    worker = TaskWorker(session_factory=SessionLocal, max_workers=2)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    yield {
        "client": client,
        "SessionLocal": SessionLocal,
        "user_a_id": user_a_id,
        "user_b_id": user_b_id,
        "tenant_id": tenant_id,
        "headers_a": {"Authorization": f"Bearer {token_a}"},
        "headers_b": {"Authorization": f"Bearer {token_b}"},
        "sample_path": sample_path,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def _wait_task_terminal(client: TestClient, headers: dict, task_id: int, timeout_sec: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout_sec
    last_data = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/tasks/{task_id}", headers=headers)
        assert resp.status_code == 200
        last_data = resp.json()
        task_obj = last_data.get("task") if isinstance(last_data, dict) and isinstance(last_data.get("task"), dict) else last_data
        if task_obj.get("status") in ("done", "failed"):
            return task_obj
        time.sleep(0.05)
    raise AssertionError(f"任务 {task_id} 超时未结束，最后状态: {last_data}")


def _install_fake_user_llm_transport(monkeypatch, captured_calls: list[dict], semantic_quote: str):
    """拦截 LLMClient.__init__，将个人配置发起的 OpenAI chat completions 请求导向本地桩。"""
    orig_init = LLMClient.__init__

    def patched_init(self, env_config, api_key):
        orig_init(self, env_config, api_key)
        self.use_openai = True

        def fake_completions_create(**kwargs):
            captured_calls.append({
                "base_url": self.base_url,
                "api_key": self.api_key,
                "model": kwargs.get("model"),
                "extra_body": kwargs.get("extra_body"),
                "messages": kwargs.get("messages"),
            })
            messages = kwargs.get("messages") or []
            sys_prompt = str(messages[0].get("content", "")) if messages else ""
            user_prompt = str(messages[1].get("content", "")) if len(messages) > 1 else ""

            if "合同信息抽取助手" in sys_prompt:
                payload = [{"甲方": "甲公司", "乙方": "乙公司", "标的": "云算力服务", "合同类型": "服务合同"}]
                content = json.dumps(payload, ensure_ascii=False)
            elif "clause_diff_sandbox" in user_prompt:
                payload = {
                    "assessments": [
                        {
                            "item_id": 1,
                            "clause_label": "第二条",
                            "rating": "trap",
                            "analysis": "个人Key评估：免责范围过宽。",
                            "counter_proposal": "建议限定乙方过失责任上限。",
                        }
                    ]
                }
                content = json.dumps(payload, ensure_ascii=False)
            else:
                payload = [
                    {
                        "clause_no": "第二条",
                        "severity": "high",
                        "domain": "合规",
                        "quote": semantic_quote,
                        "message": "个人Key语义发现：全免责条款存在合规隐患。",
                        "suggestion": "删除一切均不承担任何责任的表述，改为按法定范围承担。",
                        "legal_basis": "《民法典》第五百零六条",
                    }
                ]
                content = json.dumps(payload, ensure_ascii=False)

            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                usage=SimpleNamespace(prompt_tokens=60, completion_tokens=30),
            )

        self.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_completions_create))
        )

    monkeypatch.setattr(LLMClient, "__init__", patched_init)


def test_01_resolve_user_llm_client_by_user_id_and_fallback(t74_env):
    """① resolve_user_llm_client_by_user_id：启用时返回配置客户端，缺失/停用/密文损坏均返 None。"""
    client = t74_env["client"]
    SessionLocal = t74_env["SessionLocal"]
    headers_a = t74_env["headers_a"]
    user_a_id = t74_env["user_a_id"]
    user_b_id = t74_env["user_b_id"]
    custom_url = _url("https", "api.custom-llm.example/v1")

    assert resolve_user_llm_client_by_user_id(SessionLocal, None) is None
    assert resolve_user_llm_client_by_user_id(SessionLocal, "not-an-int") is None
    assert resolve_user_llm_client_by_user_id(SessionLocal, user_b_id) is None

    put_resp = client.put(
        "/api/model-config/my",
        headers=headers_a,
        json={
            "provider_name": "Custom",
            "base_url": custom_url,
            "api_key": "sk-t74-personal-key-9999",
            "model_flash": "custom-flash",
            "model_flagship": "custom-pro",
            "supports_reasoning_effort": False,
            "enabled": True,
        },
    )
    assert put_resp.status_code == 200

    resolved = resolve_user_llm_client_by_user_id(SessionLocal, user_a_id)
    assert resolved is not None
    assert resolved.base_url == custom_url
    assert resolved.api_key == "sk-t74-personal-key-9999"
    assert resolved.models["flash"] == "custom-flash"
    assert resolved.models["flagship"] == "custom-pro"
    assert resolved.supports_reasoning_effort is False

    # 停用或损坏密文时应静默回退 None
    with SessionLocal() as session:
        cfg = session.query(UserModelConfig).filter_by(user_id=user_a_id).first()
        cfg.enabled = False
        session.commit()
    assert resolve_user_llm_client_by_user_id(SessionLocal, user_a_id) is None

    with SessionLocal() as session:
        cfg = session.query(UserModelConfig).filter_by(user_id=user_a_id).first()
        cfg.enabled = True
        cfg.api_key_cipher = "v1:broken_payload"
        session.commit()
    assert resolve_user_llm_client_by_user_id(SessionLocal, user_a_id) is None


def test_02_orchestrator_uses_injected_client_without_calling_global_gateway(t74_env, monkeypatch):
    """② run_review(..., use_llm=True, client=injected) 不得调用 llm_gateway.get_llm_client()。"""
    def forbid_global(*args, **kwargs):
        raise AssertionError("传入自定义 client 时不应再调用全局 llm_gateway.get_llm_client()")

    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", forbid_global)

    calls = []

    class FakeInjectedClient:
        def chat(self, messages, model_tier="flash", max_tokens=None, reasoning_effort=None):
            calls.append(model_tier)
            sys_msg = str(messages[0].get("content", ""))
            if "合同信息抽取助手" in sys_msg:
                txt = json.dumps([{"甲方": "甲公司", "乙方": "乙公司", "标的": "云算力", "合同类型": "服务合同"}], ensure_ascii=False)
            else:
                txt = json.dumps([
                    {
                        "clause_no": "第二条",
                        "severity": "high",
                        "domain": "合规",
                        "quote": "乙方对一切服务中断均不承担任何责任。",
                        "message": "注入客户端语义告警：全免责存在无效风险。",
                        "suggestion": "明确合理赔偿责任。",
                        "legal_basis": "《民法典》第五百零六条",
                    }
                ], ensure_ascii=False)
            return LLMResponse(txt, "custom-flash", 40, 20, 0.001)

        def total_usage(self):
            return {"prompt_tokens": 80, "completion_tokens": 40, "cost": 0.002}

    res = run_review(str(t74_env["sample_path"]), use_llm=True, client=FakeInjectedClient())
    assert len(calls) >= 2
    assert res.stats["prompt_tokens"] == 80
    assert res.stats["completion_tokens"] == 40
    assert any("注入客户端语义告警" in f.message for f in res.findings)


def test_03_worker_routes_user_key_and_isolates_other_users_and_supports_retry(t74_env, monkeypatch):
    """③ 上传审查（POST /api/tasks + Worker + retry）：
    - user_a 配置个人 Key 后全程走个人 Key，不碰全局网关；
    - user_b 无个人 Key 时回退全局网关，绝不串用 user_a 的 Key；
    - 无全局 Key 失败后启用个人 Key 再 /retry，可自动改用个人 Key 跑通。
    """
    client = t74_env["client"]
    SessionLocal = t74_env["SessionLocal"]
    tenant_id = t74_env["tenant_id"]
    headers_a = t74_env["headers_a"]
    headers_b = t74_env["headers_b"]

    personal_calls: list[dict] = []
    _install_fake_user_llm_transport(
        monkeypatch,
        personal_calls,
        semantic_quote="乙方对一切服务中断均不承担任何责任。",
    )

    global_calls: list[dict] = []
    global_enabled_flag = {"ready": True}

    class FakeGlobalClient:
        def chat(self, messages, model_tier="flash", max_tokens=None, reasoning_effort=None):
            global_calls.append({"tier": model_tier})
            sys_msg = str(messages[0].get("content", ""))
            if "合同信息抽取助手" in sys_msg:
                txt = json.dumps([{"甲方": "甲公司", "乙方": "乙公司", "标的": "云算力", "合同类型": "服务合同"}], ensure_ascii=False)
            else:
                txt = json.dumps([
                    {
                        "clause_no": "第二条",
                        "severity": "medium",
                        "domain": "合规",
                        "quote": "任何一方违约应承担全部不可预见损失及违约金",
                        "message": "全局默认网关语义告警：违约赔偿范围包含不可预见损失。",
                        "suggestion": "限定为直接经济损失。",
                        "legal_basis": "《民法典》第五百八十四条",
                    }
                ], ensure_ascii=False)
            return LLMResponse(txt, "glm-5.3-flash", 30, 15, 0.0005)

        def total_usage(self):
            return {"prompt_tokens": 60, "completion_tokens": 30, "cost": 0.001}

    def fake_global_gateway(env=None):
        if not global_enabled_flag["ready"]:
            raise RuntimeError("未配置环境变量 ZHIPU_API_KEY")
        return FakeGlobalClient()

    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", fake_global_gateway)

    # 先模拟全局 Key 也未配置：user_a 在未启用个人 Key 时提交 llm 任务 -> failed
    global_enabled_flag["ready"] = False
    fail_resp = client.post(
        "/api/tasks",
        headers=headers_a,
        data={"mode": "llm", "tenant_id": str(tenant_id), "our_side": "乙方"},
        files={"files": ("retry_case.txt", _SAMPLE_CONTRACT.encode("utf-8"), "text/plain")},
    )
    assert fail_resp.status_code == 200
    fail_tid = fail_resp.json()[0]["id"]
    failed_detail = _wait_task_terminal(client, headers_a, fail_tid)
    assert failed_detail["status"] == "failed"

    # 现在 user_a 保存并启用个人 Key，全局依然保持无 Key
    custom_url = _url("https", "dashscope.aliyuncs.com/compatible-mode/v1")
    put_resp = client.put(
        "/api/model-config/my",
        headers=headers_a,
        json={
            "provider_name": "百炼演示",
            "base_url": custom_url,
            "api_key": "sk-user-a-secret-7788",
            "model_flash": "qwen-plus",
            "model_flagship": "qwen-max",
            "supports_reasoning_effort": False,
            "enabled": True,
        },
    )
    assert put_resp.status_code == 200

    # 1) user_a 新建任务 -> 全程走 user_a 个人 Key，global_calls 保持 0
    ok_resp_a = client.post(
        "/api/tasks",
        headers=headers_a,
        data={"mode": "llm", "tenant_id": str(tenant_id), "our_side": "乙方"},
        files={"files": ("user_a_case.txt", _SAMPLE_CONTRACT.encode("utf-8"), "text/plain")},
    )
    assert ok_resp_a.status_code == 200
    tid_a = ok_resp_a.json()[0]["id"]
    detail_a = _wait_task_terminal(client, headers_a, tid_a)
    assert detail_a["status"] == "done"
    assert len(global_calls) == 0
    assert len(personal_calls) >= 2
    assert all(c["base_url"] == custom_url and c["api_key"] == "sk-user-a-secret-7788" for c in personal_calls)

    with SessionLocal() as session:
        msgs = [f.message for f in session.query(ReviewFinding).filter_by(task_id=tid_a).all()]
        assert any("个人Key语义发现" in m for m in msgs)

    # 2) user_a 重试刚才失败的任务 -> 也应走 user_a 个人 Key 成功
    personal_count_before_retry = len(personal_calls)
    retry_resp = client.post(f"/api/tasks/{fail_tid}/retry", headers=headers_a)
    assert retry_resp.status_code == 200
    retried_detail = _wait_task_terminal(client, headers_a, fail_tid)
    assert retried_detail["status"] == "done"
    assert len(personal_calls) > personal_count_before_retry
    assert len(global_calls) == 0

    # 3) 打开全局 Key，user_b（未配个人 Key）上传 -> 必须走全局网关，绝不消耗 user_a 个人 Key
    global_enabled_flag["ready"] = True
    personal_count_before_b = len(personal_calls)
    ok_resp_b = client.post(
        "/api/tasks",
        headers=headers_b,
        data={"mode": "llm", "tenant_id": str(tenant_id), "our_side": "乙方"},
        files={"files": ("user_b_case.txt", _SAMPLE_CONTRACT.encode("utf-8"), "text/plain")},
    )
    assert ok_resp_b.status_code == 200
    tid_b = ok_resp_b.json()[0]["id"]
    detail_b = _wait_task_terminal(client, headers_b, tid_b)
    assert detail_b["status"] == "done"
    assert len(personal_calls) == personal_count_before_b
    assert len(global_calls) >= 2

    with SessionLocal() as session:
        msgs_b = [f.message for f in session.query(ReviewFinding).filter_by(task_id=tid_b).all()]
        assert any("全局默认网关语义告警" in m for m in msgs_b)


def test_04_diff_assess_prefers_user_model_config_and_falls_back(t74_env, monkeypatch):
    """④ 双版本对比 AI 评估（/api/diff/assess）：优先走当前用户个人 Key，未配置则回退全局网关。"""
    client = t74_env["client"]
    SessionLocal = t74_env["SessionLocal"]
    headers_a = t74_env["headers_a"]
    headers_b = t74_env["headers_b"]

    personal_calls: list[dict] = []
    _install_fake_user_llm_transport(
        monkeypatch,
        personal_calls,
        semantic_quote="乙方对一切服务中断均不承担任何责任。",
    )

    custom_url = _url("https", "api.deepseek.com")
    client.put(
        "/api/model-config/my",
        headers=headers_a,
        json={
            "provider_name": "DeepSeek",
            "base_url": custom_url,
            "api_key": "sk-diff-user-a-5566",
            "model_flash": "deepseek-chat",
            "supports_reasoning_effort": False,
            "enabled": True,
        },
    )

    global_calls: list[str] = []

    class FakeGlobalDiffClient:
        def chat(self, messages, model_tier="flash", max_tokens=None, reasoning_effort=None):
            global_calls.append(model_tier)
            return LLMResponse(
                json.dumps(
                    {
                        "assessments": [
                            {
                                "item_id": 1,
                                "clause_label": "第二条",
                                "rating": "neutral",
                                "analysis": "全局默认网关评估结果。",
                                "counter_proposal": "保持现状即可。",
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                "glm-5.3-flash",
                30,
                15,
                0.0005,
            )

    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda env=None: FakeGlobalDiffClient())
    monkeypatch.setattr(diff_router_mod, "get_llm_client", lambda env=None: FakeGlobalDiffClient())

    req_body = {
        "contract_type": "服务合同",
        "our_side": "乙方",
        "changed_items": [
            {
                "item_id": 1,
                "diff_type": "modified",
                "v1_clause_no": "第二条",
                "v2_clause_no": "第二条",
                "v1_text": "双方按过错承担赔偿责任。",
                "v2_text": "乙方对一切服务中断均不承担任何责任。",
                "critical_tags": ["免责条款"],
            }
        ],
    }

    # user_a 走个人 Key
    resp_a = client.post("/api/diff/assess", headers=headers_a, json=req_body)
    assert resp_a.status_code == 200
    assert resp_a.json()["assessments"][0]["analysis"] == "个人Key评估：免责范围过宽。"
    assert len(personal_calls) == 1
    assert personal_calls[0]["api_key"] == "sk-diff-user-a-5566"
    assert len(global_calls) == 0

    # user_b（无个人 Key）回退全局网关，不消耗 user_a 的 Key
    resp_b = client.post("/api/diff/assess", headers=headers_b, json=req_body)
    assert resp_b.status_code == 200
    assert resp_b.json()["assessments"][0]["analysis"] == "全局默认网关评估结果。"
    assert len(global_calls) == 1
    assert len(personal_calls) == 1

    with SessionLocal() as session:
        logs = session.query(AuditLog).filter_by(action="diff_assess").all()
        assert len(logs) == 2
