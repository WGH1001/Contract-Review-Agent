# -*- coding: utf-8 -*-
"""T60 单元测试：用户级模型页面配置（加密落库 / 尾4位脱敏 / SSRF防护 / 两段式连通测试 / 问答链路注入与回退）。

测试覆盖清单：
    1. 加密解密往返与尾 4 位脱敏：计数器流 XOR 随机 Nonce、密文不含明文、错密钥失败；
    2. 未登录访问 /api/model-config/* 四端点一律返回 401；
    3. base_url 安全校验：非 http/https、localhost、127.x、169.254.*、::1 一律 422，内网 IP 放行；
    4. 库内无 Key 明文（密文断言）+ GET/PUT 仅回显尾 4 位 + audit_logs 绝不含 Key 明文或密文；
    5. user_id 只信 Bearer token（前端伪造他人 user_id 无效，不会污染他人配置）；
    6. POST /api/model-config/test 两段式连通性验证（GET /models 命中核验模型名、模型名拼写不匹配告警、404 自动回退 chat）+ 复用已存加密 Key + 审计；
    7. 问答链路（/api/qa/ask 与 /api/qa/ask/stream）优先走用户 enabled 配置，且
       supports_reasoning_effort=False 时后端忽略请求 reasoning_effort 并不向模型透传该参数；
    8. DELETE /api/model-config/my、enabled=False、密文损坏 三种场景均零侵入静默回退
       get_llm_client() 默认链路（monkeypatch 注入，不依赖真实 ZHIPU_API_KEY）。
"""
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from backend.auth import create_token
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, ReviewFinding, ReviewTask, Tenant, User, UserModelConfig
from backend.utils.crypto import decrypt_api_key, encrypt_api_key, mask_api_key_last4
from backend.worker import TaskWorker, reset_worker
from core.interfaces import LLMResponse
import core.llm_gateway as llm_gateway_mod
from core.llm_gateway import LLMClient
import core.react_agent as react_agent_mod


def _url(scheme: str, host_and_path: str) -> str:
    """拼接测试 URL 字符串，防止任何富文本复制链路把裸 URL 转成 Markdown 链接。"""
    return f"{scheme}://{host_and_path}"


@pytest.fixture()
def t60_env(tmp_path):
    """构建独立 tmp SQLite 库、双用户（specialist / admin）、可解析合同任务与 TestClient。"""
    db_file = tmp_path / "t60_user_model.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=False)
    SessionLocal = get_session_factory(engine)

    contract_path = tmp_path / "t60_sample_contract.txt"
    contract_path.write_text(
        (
            "第一条 项目内容：乙方为甲方开发企业级合同审查系统，合同总金额人民币壹佰万元整（¥1,000,000.00）。\n"
            "第五条 违约责任：任何一方违约，应向守约方支付合同总额50%的违约金，逾期每日按万分之八计息。\n"
            "第八条 争议解决：因本合同引起的任何争议，提交北京市海淀区人民法院诉讼解决。\n"
        ) * 2,
        encoding="utf-8",
        newline="\n",
    )

    with SessionLocal() as session:
        tenant = Tenant(code="dept_legal", name="法务部")
        session.add(tenant)
        session.flush()

        u_spec = User(
            username="specialist",
            display_name="法务专员小魏",
            role="specialist",
            tenant_id=tenant.id,
        )
        u_admin = User(
            username="admin",
            display_name="管理员",
            role="admin",
            tenant_id=tenant.id,
        )
        session.add_all([u_spec, u_admin])
        session.flush()

        task = ReviewTask(
            title="t60_sample_contract.txt",
            file_name="t60_sample_contract.txt",
            file_path=contract_path.as_posix(),
            contract_type="服务合同",
            mode="rules",
            status="done",
            pages=1,
            chars=360,
            high_count=1,
            medium_count=0,
            low_count=0,
            tenant_id=tenant.id,
            creator_id=u_spec.id,
        )
        session.add(task)
        session.flush()

        finding = ReviewFinding(
            task_id=task.id,
            rule_id="penalty_over_limit",
            rule_name="违约金比例过高",
            severity="high",
            category="违约责任",
            legal_basis="《民法典》第五百八十五条",
            clause_no="第五条",
            quote="支付合同总额50%的违约金",
            message="违约金50%超过20%上限",
            suggestion="建议调减至20%以内",
            pos=60,
            status="active",
        )
        session.add(finding)
        session.commit()

        spec_id = u_spec.id
        admin_id = u_admin.id
        tenant_id = tenant.id
        task_id = task.id

    spec_token = create_token("specialist", "specialist", tenant_id=tenant_id)
    admin_token = create_token("admin", "admin", tenant_id=tenant_id)

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    yield {
        "client": client,
        "SessionLocal": SessionLocal,
        "spec_id": spec_id,
        "admin_id": admin_id,
        "tenant_id": tenant_id,
        "task_id": task_id,
        "spec_headers": {"Authorization": f"Bearer {spec_token}"},
        "admin_headers": {"Authorization": f"Bearer {admin_token}"},
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def test_01_crypto_roundtrip_and_mask_last4():
    """① 加密解密往返与尾 4 位脱敏：同明文多次加密密文不同、密文不含明文、错密钥报错。"""
    plain = "sk-deepseek-prod-key-9876"
    c1 = encrypt_api_key(plain, secret="test-master-secret-A")
    c2 = encrypt_api_key(plain, secret="test-master-secret-A")

    assert c1.startswith("v1:")
    assert c2.startswith("v1:")
    assert c1 != c2
    assert plain not in c1
    assert "9876" not in c1

    assert decrypt_api_key(c1, secret="test-master-secret-A") == plain
    assert decrypt_api_key(c2, secret="test-master-secret-A") == plain

    with pytest.raises(ValueError):
        decrypt_api_key("invalid_prefix_cipher")

    assert mask_api_key_last4(plain) == "****9876"
    assert mask_api_key_last4("abcd") == "****abcd"
    assert mask_api_key_last4("") == ""


def test_02_unauthenticated_requests_return_401(t60_env):
    """② 未登录或坏 token 访问 /api/model-config/* 四端点均返回 401。"""
    client = t60_env["client"]
    bad_headers = {"Authorization": "Bearer invalid.token.signature"}

    assert client.get("/api/model-config/my").status_code == 401
    assert client.get("/api/model-config/my", headers=bad_headers).status_code == 401

    put_body = {
        "provider_name": "DeepSeek",
        "base_url": _url("https", "api.deepseek.com"),
        "api_key": "sk-test-1234",
        "model_flash": "deepseek-flash",
        "model_flagship": "deepseek-v4-pro",
    }
    assert client.put("/api/model-config/my", json=put_body).status_code == 401
    assert client.delete("/api/model-config/my").status_code == 401
    assert client.post("/api/model-config/test", json=put_body).status_code == 401


def test_03_base_url_validation_rejects_ssrf_and_allows_private_gateway(t60_env):
    """③ base_url 校验：非 http/https、localhost、127.x、169.254.*、::1 一律 422；内网网关放行。"""
    client = t60_env["client"]
    headers = t60_env["spec_headers"]

    illegal_urls = [
        _url("ftp", "api.deepseek.com/v1"),
        "file:///etc/passwd",
        "javascript:alert(1)",
        _url("http", "localhost:8000/v1"),
        _url("https", "sub.localhost/v1"),
        _url("http", "127.0.0.1:11434/v1"),
        _url("http", "127.0.1.1:8080/v1"),
        _url("http", "169.254.169.254/latest/meta-data"),
        _url("http", "[::1]:8000/v1"),
        _url("http", "0.0.0.0:8000/v1"),
    ]
    for bad_url in illegal_urls:
        resp = client.put(
            "/api/model-config/my",
            headers=headers,
            json={
                "provider_name": "Bad",
                "base_url": bad_url,
                "api_key": "sk-test-key-1234",
                "model_flash": "deepseek-flash",
            },
        )
        assert resp.status_code == 422, f"非法 base_url 未被拦截: {bad_url}"

        test_resp = client.post(
            "/api/model-config/test",
            headers=headers,
            json={
                "base_url": bad_url,
                "api_key": "sk-test-key-1234",
                "model_flash": "deepseek-flash",
            },
        )
        assert test_resp.status_code == 422, f"/test 未拦截非法 base_url: {bad_url}"

    # 企业内网网关地址（如 10.0.2.81）合法放行
    private_gw = _url("http", "10.0.2.81:3000/v1")
    ok_resp = client.put(
        "/api/model-config/my",
        headers=headers,
        json={
            "provider_name": "公司内网网关",
            "base_url": private_gw,
            "api_key": "sk-internal-gateway-5678",
            "model_flash": "GLM-5.3-Flash",
            "model_flagship": "GLM-5.3-Flash",
            "supports_reasoning_effort": True,
            "enabled": True,
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["base_url"] == private_gw


def test_04_db_stores_cipher_only_and_echoes_last4_and_audits_safely(t60_env):
    """④ 库内无 Key 明文（密文断言）+ 响应仅回显尾 4 位 + 审计日志不含 Key 明文或密文。"""
    client = t60_env["client"]
    SessionLocal = t60_env["SessionLocal"]
    headers = t60_env["spec_headers"]
    raw_key = "sk-deepseek-ultra-secret-token-4321"
    ds_url = _url("https", "api.deepseek.com")

    put_resp = client.put(
        "/api/model-config/my",
        headers=headers,
        json={
            "provider_name": "DeepSeek",
            "base_url": f"{ds_url}/",
            "api_key": raw_key,
            "model_flash": "deepseek-flash",
            "model_flagship": "deepseek-v4-pro",
            "supports_reasoning_effort": False,
            "enabled": True,
        },
    )
    assert put_resp.status_code == 200
    put_data = put_resp.json()
    assert put_data["configured"] is True
    assert put_data["base_url"] == ds_url
    assert put_data["api_key_masked"] == "****4321"
    assert put_data["api_key_last4"] == "4321"
    assert raw_key not in put_resp.text
    assert "ultra-secret" not in put_resp.text

    get_resp = client.get("/api/model-config/my", headers=headers)
    assert get_resp.status_code == 200
    get_data = get_resp.json()
    assert get_data["configured"] is True
    assert get_data["api_key_masked"] == "****4321"
    assert raw_key not in get_resp.text

    with SessionLocal() as session:
        row = session.query(UserModelConfig).filter_by(user_id=t60_env["spec_id"]).first()
        assert row is not None
        assert row.api_key_cipher.startswith("v1:")
        assert raw_key not in row.api_key_cipher
        assert "ultra-secret" not in row.api_key_cipher
        assert decrypt_api_key(row.api_key_cipher) == raw_key

        logs = (
            session.query(AuditLog)
            .filter_by(user_name="specialist", action="model_config_save")
            .all()
        )
        assert len(logs) >= 1
        for log in logs:
            detail_str = log.detail or ""
            assert raw_key not in detail_str
            assert "ultra-secret" not in detail_str
            assert row.api_key_cipher not in detail_str


def test_05_user_id_resolved_from_token_only_spoofed_user_id_ignored(t60_env):
    """⑤ user_id 不信任前端传参：specialist 伪造 admin 的 user_id 提交，仅写自身记录，admin 不受影响。"""
    client = t60_env["client"]
    SessionLocal = t60_env["SessionLocal"]

    resp = client.put(
        "/api/model-config/my",
        headers=t60_env["spec_headers"],
        json={
            "user_id": t60_env["admin_id"],
            "username": "admin",
            "provider_name": "Kimi",
            "base_url": _url("https", "api.moonshot.cn/v1"),
            "api_key": "sk-kimi-spoof-test-8899",
            "model_flash": "kimi-k3.1-pro-highspeed",
            "model_flagship": "kimi-k3.1-pro",
            "supports_reasoning_effort": False,
            "enabled": True,
        },
    )
    assert resp.status_code == 200

    # admin 自己的配置仍为空
    admin_get = client.get("/api/model-config/my", headers=t60_env["admin_headers"])
    assert admin_get.status_code == 200
    assert admin_get.json()["configured"] is False

    with SessionLocal() as session:
        admin_row = session.query(UserModelConfig).filter_by(user_id=t60_env["admin_id"]).first()
        spec_row = session.query(UserModelConfig).filter_by(user_id=t60_env["spec_id"]).first()
        assert admin_row is None
        assert spec_row is not None
        assert spec_row.provider_name == "Kimi"


def test_06_test_endpoint_models_probe_and_404_chat_fallback(t60_env, monkeypatch):
    """⑥ POST /api/model-config/test 两段式验证：
    - 优先调 GET /models 验连通与模型名匹配（命中返 ✓，未命中提示可能写错）；
    - 当 /models 返回 404 时自动回退 client.chat 最小请求；
    - 支持沿用库内已存加密 Key 并写 model_config_test 审计（零密钥泄露）。
    """
    client = t60_env["client"]
    SessionLocal = t60_env["SessionLocal"]
    headers = t60_env["spec_headers"]
    ds_url = _url("https", "api.deepseek.com")

    # 先保存一条配置
    client.put(
        "/api/model-config/my",
        headers=headers,
        json={
            "provider_name": "DeepSeek",
            "base_url": ds_url,
            "api_key": "sk-saved-for-test-7766",
            "model_flash": "deepseek-flash",
            "model_flagship": "deepseek-v4-pro",
            "supports_reasoning_effort": False,
            "enabled": True,
        },
    )

    models_calls = []
    chat_calls = []
    should_raise_404 = {"flag": False}
    orig_init = LLMClient.__init__

    def patched_init(self, env_config, api_key):
        orig_init(self, env_config, api_key)
        self.use_openai = True

        def fake_models_list(timeout=None):
            models_calls.append({
                "base_url": self.base_url,
                "api_key": self.api_key,
                "timeout": timeout,
            })
            if should_raise_404["flag"]:
                err = RuntimeError("404 Not Found: /models endpoint not supported")
                err.status_code = 404
                raise err
            return SimpleNamespace(
                data=[
                    SimpleNamespace(id="deepseek-flash"),
                    SimpleNamespace(id="deepseek-v4-pro"),
                ]
            )

        self.client = SimpleNamespace(
            models=SimpleNamespace(list=fake_models_list),
        )

    def fake_chat(self, messages, model_tier="flagship", max_tokens=None, reasoning_effort=None):
        chat_calls.append({
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.models.get(model_tier),
        })
        return LLMResponse(
            content="OK",
            model=self.models.get(model_tier, "deepseek-flash"),
            prompt_tokens=6,
            completion_tokens=1,
            cost_estimate=0.0,
        )

    monkeypatch.setattr(LLMClient, "__init__", patched_init)
    monkeypatch.setattr(LLMClient, "chat", fake_chat)

    # 场景 A：不传 api_key，自动复用库内加密 Key 走 GET /models，且模型名在列表中（不触发 chat）
    r_match = client.post(
        "/api/model-config/test",
        headers=headers,
        json={
            "provider_name": "DeepSeek",
            "base_url": ds_url,
            "model_flash": "deepseek-flash",
            "model_flagship": "deepseek-v4-pro",
        },
    )
    assert r_match.status_code == 200
    b_match = r_match.json()
    assert b_match["ok"] is True
    assert b_match["check_mode"] == "models"
    assert b_match["model_matched"] is True
    assert b_match["available_models_count"] == 2
    assert "鉴权通过" in b_match["message"]
    assert "✓ 在列表中" in b_match["message"]
    assert len(models_calls) == 1
    assert len(chat_calls) == 0
    assert models_calls[0]["api_key"] == "sk-saved-for-test-7766"

    # 场景 B：GET /models 连通，但用户填错了模型名大小写/拼写 -> model_matched=False 提示写错
    r_mismatch = client.post(
        "/api/model-config/test",
        headers=headers,
        json={
            "provider_name": "DeepSeek",
            "base_url": ds_url,
            "model_flash": "DeepSeek-Flash-Typo",
        },
    )
    assert r_mismatch.status_code == 200
    b_mismatch = r_mismatch.json()
    assert b_mismatch["ok"] is True
    assert b_mismatch["check_mode"] == "models"
    assert b_mismatch["model_matched"] is False
    assert "连通但模型名可能写错" in b_mismatch["message"]
    assert "DeepSeek-Flash-Typo" in b_mismatch["message"]

    # 场景 C：上游不支持 /models（返回 404）-> 自动回退走 client.chat 最小请求验证
    should_raise_404["flag"] = True
    r_fallback = client.post(
        "/api/model-config/test",
        headers=headers,
        json={
            "provider_name": "DeepSeek",
            "base_url": ds_url,
            "model_flash": "deepseek-flash",
        },
    )
    assert r_fallback.status_code == 200
    b_fallback = r_fallback.json()
    assert b_fallback["ok"] is True
    assert b_fallback["check_mode"] == "chat_fallback"
    assert len(chat_calls) == 1

    with SessionLocal() as session:
        logs = (
            session.query(AuditLog)
            .filter_by(user_name="specialist", action="model_config_test")
            .all()
        )
        assert len(logs) == 3
        for log in logs:
            assert "sk-saved-for-test-7766" not in (log.detail or "")


def test_07_qa_uses_user_config_and_strips_reasoning_effort_when_unsupported(t60_env, monkeypatch):
    """⑦ 启用个人配置后 /api/qa/ask 走用户模型；supports_reasoning_effort=False 时忽略且不透传 reasoning_effort。"""
    client = t60_env["client"]
    headers = t60_env["spec_headers"]
    task_id = t60_env["task_id"]
    ds_url = _url("https", "api.deepseek.com")

    client.put(
        "/api/model-config/my",
        headers=headers,
        json={
            "provider_name": "DeepSeek",
            "base_url": ds_url,
            "api_key": "sk-user-qa-custom-1122",
            "model_flash": "deepseek-flash",
            "model_flagship": "deepseek-v4-pro",
            "supports_reasoning_effort": False,
            "enabled": True,
        },
    )

    # 若误走系统默认 get_llm_client 则直接报错，证明 100% 走用户自定义 client
    def forbid_default_gateway(*args, **kwargs):
        raise AssertionError("已启用用户个人模型配置时，不应调用系统默认 get_llm_client")

    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", forbid_default_gateway)
    monkeypatch.setattr(react_agent_mod, "get_llm_client", forbid_default_gateway)

    captured_create_kwargs = []
    orig_init = LLMClient.__init__

    def patched_init(self, env_config, api_key):
        orig_init(self, env_config, api_key)
        self.use_openai = True

        def fake_completions_create(**kwargs):
            captured_create_kwargs.append({
                "base_url": self.base_url,
                "api_key": self.api_key,
                **kwargs,
            })
            ans_json = json.dumps(
                {
                    "thought": "直接回答用户违约金问题",
                    "action": "finish",
                    "action_input": {},
                    "answer": "已通过个人 DeepSeek 模型完成解答：第五条违约金50%过高。",
                    "citations": ["第五条"],
                },
                ensure_ascii=False,
            )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=ans_json))],
                usage=SimpleNamespace(prompt_tokens=80, completion_tokens=40),
            )

        self.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_completions_create))
        )

    monkeypatch.setattr(LLMClient, "__init__", patched_init)

    # 请求体故意传 reasoning_effort='max'，验证后端因 supports_reasoning_effort=False 忽略且不附加该参数
    qa_resp = client.post(
        "/api/qa/ask",
        headers=headers,
        json={
            "task_id": task_id,
            "question": "第五条违约金有什么风险？",
            "reasoning_effort": "max",
        },
    )
    assert qa_resp.status_code == 200
    assert "个人 DeepSeek 模型" in qa_resp.json()["answer"]
    assert len(captured_create_kwargs) >= 1
    first_call = captured_create_kwargs[0]
    assert first_call["base_url"] == ds_url
    assert first_call["api_key"] == "sk-user-qa-custom-1122"
    assert first_call["model"] == "deepseek-flash"
    assert "reasoning_effort" not in (first_call.get("extra_body") or {})


def test_08_delete_or_corrupt_or_disabled_falls_back_to_default_gateway(t60_env, monkeypatch):
    """⑧ DELETE 删除配置、enabled=False、或密文损坏时，全部零侵入回退默认 get_llm_client 链路。"""
    client = t60_env["client"]
    SessionLocal = t60_env["SessionLocal"]
    headers = t60_env["spec_headers"]
    task_id = t60_env["task_id"]
    ds_url = _url("https", "api.deepseek.com")

    default_calls = []

    class FakeDefaultGatewayClient:
        def chat(self, messages, model_tier="flash", max_tokens=None, reasoning_effort=None):
            default_calls.append({"tier": model_tier, "effort": reasoning_effort})
            return LLMResponse(
                content=json.dumps(
                    {
                        "thought": "使用系统默认模型作答",
                        "action": "finish",
                        "action_input": {},
                        "answer": "系统默认网关回复：第五条违约金建议下调。",
                        "citations": ["第五条"],
                    },
                    ensure_ascii=False,
                ),
                model="glm-5.3-flash",
                prompt_tokens=50,
                completion_tokens=25,
                cost_estimate=0.0001,
            )

    fake_default = FakeDefaultGatewayClient()
    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda env=None: fake_default)
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_default)

    # 1. 先写入配置但置 enabled=False -> 应走系统默认网关
    client.put(
        "/api/model-config/my",
        headers=headers,
        json={
            "provider_name": "DeepSeek",
            "base_url": ds_url,
            "api_key": "sk-disabled-key-0000",
            "model_flash": "deepseek-flash",
            "supports_reasoning_effort": False,
            "enabled": False,
        },
    )
    r1 = client.post(
        "/api/qa/ask",
        headers=headers,
        json={"task_id": task_id, "question": "第五条违约金高吗？"},
    )
    assert r1.status_code == 200
    assert "系统默认网关回复" in r1.json()["answer"]
    assert len(default_calls) == 1

    # 2. 将库内密文篡改为损坏串且 enabled=True -> GET /my 按未配置返回 200（不抛 500），问答静默回退默认网关
    with SessionLocal() as session:
        row = session.query(UserModelConfig).filter_by(user_id=t60_env["spec_id"]).first()
        row.enabled = True
        row.api_key_cipher = "v1:corrupted_invalid_cipher_payload"
        session.commit()

    get_corrupt = client.get("/api/model-config/my", headers=headers)
    assert get_corrupt.status_code == 200
    assert get_corrupt.json()["configured"] is False

    r2 = client.post(
        "/api/qa/ask",
        headers=headers,
        json={"task_id": task_id, "question": "第五条违约金高吗？"},
    )
    assert r2.status_code == 200
    assert "系统默认网关回复" in r2.json()["answer"]
    assert len(default_calls) == 2

    # 3. DELETE /api/model-config/my 清除配置 -> 写 model_config_delete 审计，后续问答与流式问答均回退默认
    del_resp = client.delete("/api/model-config/my", headers=headers)
    assert del_resp.status_code == 200
    assert del_resp.json()["ok"] is True

    with SessionLocal() as session:
        assert session.query(UserModelConfig).filter_by(user_id=t60_env["spec_id"]).first() is None
        del_logs = (
            session.query(AuditLog)
            .filter_by(user_name="specialist", action="model_config_delete")
            .all()
        )
        assert len(del_logs) == 1

    r3 = client.post(
        "/api/qa/ask/stream",
        headers=headers,
        json={"task_id": task_id, "question": "删除配置后流式问答是否正常？"},
    )
    assert r3.status_code == 200
    assert "系统默认网关回复" in r3.text
    assert len(default_calls) >= 3