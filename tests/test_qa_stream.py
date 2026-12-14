# -*- coding: utf-8 -*-
"""T32 · 法务问答 SSE 流式输出（/api/qa/ask/stream + run_legal_qa_stream + chat_stream）离线单元测试。

覆盖验收清单全部 7 项：
    1. 事件序列严格有序：step -> answer_delta * N -> done，且 done.answer == deltas 拼接；
    2. 防幻觉引用清洗：done.citations 中编造的法条被剔除，真实工具返回法条与合同条款保留；
    3. 双模式降级路径：注入仅有 chat() 无 chat_stream() 的 FakeLLMClient，流式端点仍完整可用（单帧 answer_delta）；
    4. 预检错误不走流：task 不存在返 404 普通 JSON 响应（非 text/event-stream）；
    5. 生成器内异常兜底：模型抛错转 error 帧且 detail 非空，之后流立即终止；
    6. 同步接口回归：POST /api/qa/ask 行为与 T22 一致；
    7. 聚合包装等价性：同一 FakeClient 下 run_legal_qa 返回值与 run_legal_qa_stream 的 done 帧一致；
    8. LLMClient.chat_stream 契约与 max_tokens 硬限长透传校验。
"""
import json
from pathlib import Path
from types import SimpleNamespace

from docx import Document
from fastapi.testclient import TestClient
import pytest

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import ReviewFinding, ReviewTask
from backend.worker import TaskWorker
from core.interfaces import Clause, Finding, LLMResponse, ReviewResult
from core.llm_gateway import LLMClient
from core.react_agent import run_legal_qa, run_legal_qa_stream
import core.react_agent as react_agent_mod


def _make_sample_docx(path: Path) -> Path:
    """构造大于 100 字的真实可解析测试合同 .docx。"""
    doc = Document()
    doc.add_heading("技术服务采购合同", level=1)
    doc.add_paragraph(
        "第一条 服务范围：乙方应按照甲方技术规范提供软件开发与运维支持服务，"
        "确保系统全年稳定运行并满足信息安全等级保护要求。"
    )
    doc.add_paragraph(
        "第五条 违约责任：任何一方违反本合同约定，违约方应向守约方支付合同总额45%的违约金，"
        "并赔偿由此造成的全部直接与间接损失。"
    )
    doc.add_paragraph(
        "第十条 争议解决：因本合同引起的或与本合同有关的任何争议，双方应友好协商解决；"
        "协商不成的，依法向甲方所在地人民法院提起诉讼。"
    )
    doc.save(str(path))
    return path


class FakeStreamClient:
    """支持 chat()（工具步）与 chat_stream()（finish 阶段产 3 个 delta + final）的离线双能力客户端。"""

    def __init__(self, deltas: list[str] = None):
        self.deltas = deltas or [
            "根据《民法典》第五百八十五条规定，",
            "第五条约定的45%违约金明显过高，",
            "建议调减至合同总额的20%以内（参见《民法典》第九百九十九条）。",
        ]
        self.chat_calls = 0
        self.stream_calls = 0
        self.last_stream_max_tokens = None

    def chat(self, messages, model_tier='flash', max_tokens=None):
        self.chat_calls += 1
        content = json.dumps({
            "thought": "先检索民法典关于违约金过高调减的条文",
            "action": "search_statutes",
            "action_input": {"query": "违约金 过高 调减", "top_k": 2},
            "answer": "",
            "citations": [],
        }, ensure_ascii=False)
        return LLMResponse(
            content=content,
            model="fake-glm-flash",
            prompt_tokens=120,
            completion_tokens=45,
            cost_estimate=0.0002,
        )

    def chat_stream(self, messages, model_tier='flash', max_tokens=None):
        self.stream_calls += 1
        self.last_stream_max_tokens = max_tokens
        for piece in self.deltas:
            yield {'type': 'delta', 'text': piece}
        full_text = "".join(self.deltas)
        yield {
            'type': 'final',
            'response': LLMResponse(
                content=full_text,
                model="fake-glm-flash",
                prompt_tokens=200,
                completion_tokens=60,
                cost_estimate=0.0003,
            ),
        }


class FakeSyncOnlyClient:
    """仅有 chat()、无 chat_stream() 属性的旧版/测试客户端（验证双模式自动降级）。"""

    def __init__(self, script: list[dict]):
        self.script = list(script)
        self.idx = 0

    def chat(self, messages, model_tier='flash'):
        if self.idx < len(self.script):
            payload = self.script[self.idx]
            self.idx += 1
        else:
            payload = self.script[-1]
        return LLMResponse(
            content=json.dumps(payload, ensure_ascii=False),
            model="fake-sync-only",
            prompt_tokens=100,
            completion_tokens=50,
            cost_estimate=0.0002,
        )


class FakeAlwaysFailClient:
    """始终抛异常的客户端（验证生成器内 error 帧兜底）。"""

    def chat(self, messages, model_tier='flash', max_tokens=None):
        raise RuntimeError("模拟上游网关连接超时")


@pytest.fixture
def qa_test_env(tmp_path):
    """构建带真实 .docx 源文件与审查任务的隔离测试环境。"""
    db_file = tmp_path / "test_qa_stream.db"
    docx_file = _make_sample_docx(tmp_path / "sample_contract.docx")
    engine = init_db(f"sqlite:///{db_file}", seed=True)
    session_factory = get_session_factory(engine)

    session = session_factory()
    try:
        task = ReviewTask(
            title="流式问答测试合同",
            file_name="sample_contract.docx",
            file_path=str(docx_file),
            contract_type="采购合同",
            mode="rules",
            status="done",
            current_step="REPORT",
            pages=1,
            chars=220,
            high_count=1,
            medium_count=0,
            low_count=0,
            cost=0.0,
            elapsed_sec=0.5,
            tenant_id=1,
        )
        session.add(task)
        session.flush()
        finding = ReviewFinding(
            task_id=task.id,
            rule_id="rule_penalty_high",
            rule_name="违约金比例过高",
            severity="high",
            category="违约责任",
            legal_basis="《民法典》第五百八十五条",
            clause_no="第五条",
            quote="违约方应向守约方支付合同总额45%的违约金",
            message="违约金比例高达45%，超过法定及行业20%上限",
            suggestion="建议将违约金比例下调至20%以内",
            pos=50,
            status="active",
        )
        session.add(finding)
        session.commit()
        task_id = task.id
    finally:
        session.close()

    # create_app 真实签名：session_factory + worker 注入（T21 工厂模式），
    # auto_init_db=False 由测试自管建库，避免触碰生产 data/enterprise.db
    worker = TaskWorker(session_factory=session_factory, max_workers=1)
    app = create_app(session_factory=session_factory, worker=worker, auto_init_db=False)
    client = TestClient(app)
    return client, task_id


def _parse_sse_lines(raw_text: str) -> list[dict]:
    """解析 SSE 响应体中的所有 data: JSON 帧。"""
    frames = []
    for block in raw_text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                payload = line[len("data:"):].strip()
                if payload:
                    frames.append(json.loads(payload))
    return frames


def test_01_stream_endpoint_step_deltas_done_sequence(qa_test_env, monkeypatch):
    """① 事件序列：step(工具步) -> answer_delta * 3 -> done，且 done.answer 等于 deltas 拼接。"""
    client, task_id = qa_test_env
    fake_llm = FakeStreamClient()
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_llm)

    with client.stream(
        "POST",
        "/api/qa/ask/stream",
        json={"task_id": task_id, "question": "违约金过高怎么调减？", "max_steps": 1},
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        assert resp.headers.get("x-accel-buffering") == "no"
        body_text = "".join(resp.iter_text())

    frames = _parse_sse_lines(body_text)
    frame_types = [f["type"] for f in frames]

    assert frame_types[0] == "step"
    assert frame_types[-1] == "done"
    delta_frames = [f for f in frames if f["type"] == "answer_delta"]
    assert len(delta_frames) == 3

    concat_deltas = "".join(f["data"]["text"] for f in delta_frames)
    done_data = frames[-1]["data"]
    assert done_data["answer"] == concat_deltas
    assert done_data["prompt_tokens"] == 320
    assert done_data["completion_tokens"] == 105
    assert done_data["cost_estimate"] > 0
    # v2.0.4：max_answer_tokens 2000→4000（思考型模型 glm-5.3-flash 需预算余量）
    assert fake_llm.last_stream_max_tokens == 4000


def test_02_stream_citation_anti_hallucination(qa_test_env, monkeypatch):
    """② 防幻觉：done.citations 中真实检索到的第五百八十五条与第五条保留，编造的第九百九十九条被清洗。"""
    client, task_id = qa_test_env
    fake_llm = FakeStreamClient()
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_llm)

    resp = client.post(
        "/api/qa/ask/stream",
        json={"task_id": task_id, "question": "第五条违约金怎么改？", "max_steps": 1},
    )
    frames = _parse_sse_lines(resp.text)
    done_cits = frames[-1]["data"]["citations"]

    assert any("第五百八十五条" in c for c in done_cits)
    assert any("第五条" in c for c in done_cits)
    assert not any("第九百九十九条" in c for c in done_cits)


def test_03_fallback_when_client_lacks_chat_stream(qa_test_env, monkeypatch):
    """③ 降级路径：注入仅有 chat() 的 FakeSyncOnlyClient（无 chat_stream），流式端点仍完整可用。"""
    client, task_id = qa_test_env
    fake_sync = FakeSyncOnlyClient([
        {
            "thought": "先查违约金法条",
            "action": "search_statutes",
            "action_input": {"query": "违约金"},
            "answer": "",
            "citations": [],
        },
        {
            "thought": "证据充足直接作答",
            "action": "finish",
            "action_input": {},
            "answer": "依据《民法典》第五百八十五条，建议将第五条违约金下调至20%。",
            "citations": ["第五条", "《民法典》第五百八十五条", "《民法典》第八百八十八条"],
        },
    ])
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_sync)

    resp = client.post(
        "/api/qa/ask/stream",
        json={"task_id": task_id, "question": "违约金如何调整？", "max_steps": 2},
    )
    assert resp.status_code == 200
    frames = _parse_sse_lines(resp.text)
    types = [f["type"] for f in frames]
    assert types == ["step", "answer_delta", "done"]
    assert "20%" in frames[1]["data"]["text"]
    assert "《民法典》第八百八十八条" not in frames[2]["data"]["citations"]


def test_04_preflight_404_not_sse_stream(qa_test_env):
    """④ 预检错误不走流：task 不存在时直接返 404 普通 JSON 响应。"""
    client, _ = qa_test_env
    resp = client.post(
        "/api/qa/ask/stream",
        json={"task_id": 99999, "question": "违约金怎么算？", "max_steps": 2},
    )
    assert resp.status_code == 404
    assert "application/json" in resp.headers.get("content-type", "")
    assert "未找到对应的审查任务" in resp.json()["detail"]


def test_05_generator_exception_yields_error_frame(qa_test_env, monkeypatch):
    """⑤ 生成器内异常：模型调用失败产出 error 帧且 detail 非空，之后流立即终止（不再产出 done）。"""
    client, task_id = qa_test_env
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: FakeAlwaysFailClient())

    resp = client.post(
        "/api/qa/ask/stream",
        json={"task_id": task_id, "question": "测试网关异常", "max_steps": 2},
    )
    assert resp.status_code == 200
    frames = _parse_sse_lines(resp.text)
    assert len(frames) == 1
    assert frames[0]["type"] == "error"
    assert "服务暂时不可用" in frames[0]["data"]["detail"]


def test_06_sync_ask_endpoint_regression(qa_test_env, monkeypatch):
    """⑥ 同步接口回归：POST /api/qa/ask 行为与 T22 完全一致。"""
    client, task_id = qa_test_env
    fake_sync = FakeSyncOnlyClient([
        {
            "thought": "直接完成解答",
            "action": "finish",
            "action_input": {},
            "answer": "第五条违约金约定为45%，建议调减。",
            "citations": ["第五条"],
        }
    ])
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_sync)

    resp = client.post(
        "/api/qa/ask",
        json={"task_id": task_id, "question": "第五条有风险吗？", "max_steps": 2},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["answer"] == "第五条违约金约定为45%，建议调减。"
    assert data["citations"] == ["第五条"]
    assert len(data["steps"]) == 1


def test_07_run_legal_qa_equivalence_with_stream_done():
    """⑦ 聚合包装等价性：同一脚本下 run_legal_qa 返回值与 run_legal_qa_stream 的 done 帧一致。"""
    review_res = ReviewResult(
        findings=[],
        # Clause 真实字段：no/title/start/end（core/interfaces.py）
        clauses=[Clause(no="第五条", title="违约责任", start=0, end=20)],
        stats={"document_name": "测试合同.docx", "contract_type": "采购合同"},
        trace=[],
    )
    contract_txt = "第一条 服务内容... 第五条 违约责任：违约金为合同总额45%。"

    script = [
        {
            "thought": "检索违约金法条",
            "action": "search_statutes",
            "action_input": {"query": "违约金"},
            "answer": "",
            "citations": [],
        },
        {
            "thought": "给出结论",
            "action": "finish",
            "action_input": {},
            "answer": "根据《民法典》第五百八十五条，第五条违约金过高。",
            "citations": ["第五条", "《民法典》第五百八十五条"],
        },
    ]

    sync_res = run_legal_qa(
        "违约金高吗？",
        review_res,
        contract_txt,
        client=FakeSyncOnlyClient(script),
        max_steps=2,
    )
    stream_frames = list(
        run_legal_qa_stream(
            "违约金高吗？",
            review_res,
            contract_txt,
            client=FakeSyncOnlyClient(script),
            max_steps=2,
        )
    )
    done_frame = stream_frames[-1]["data"]

    assert sync_res.answer == done_frame["answer"]
    assert sync_res.citations == done_frame["citations"]
    assert sync_res.prompt_tokens == done_frame["prompt_tokens"]
    assert sync_res.completion_tokens == done_frame["completion_tokens"]
    assert len(sync_res.steps) == len(done_frame["steps"])


def test_08_llm_client_chat_stream_and_max_tokens_passthrough():
    """⑧ 验证 LLMClient.chat_stream 的 delta/final 产出、usage 估算降级以及 max_tokens 透传。"""
    env_cfg = {
        "base_url": "https://fake.local/v1",
        "models": {"flagship": "glm-5.3-flash", "flash": "glm-5.3-flash"},
        "chat_options": {"thinking_budget": 256},
        "pricing": {"glm-5.3-flash": {"prompt": 0.001, "completion": 0.002}},
    }
    llm = LLMClient(env_cfg, api_key="fake-key")
    captured_kwargs = {}

    def fake_create(**kwargs):
        captured_kwargs.update(kwargs)
        chunk1 = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="你好，"))],
            usage=None,
        )
        chunk2 = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="这是流式测试。"))],
            usage=None,
        )
        return iter([chunk1, chunk2])

    llm.use_openai = True
    llm.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )

    events = list(
        llm.chat_stream(
            [{"role": "user", "content": "请回答"}],
            model_tier="flash",
            max_tokens=1500,
        )
    )
    assert [e["type"] for e in events] == ["delta", "delta", "final"]
    assert captured_kwargs.get("max_tokens") == 1500
    assert captured_kwargs.get("stream") is True
    final_resp = events[-1]["response"]
    assert final_resp.content == "你好，这是流式测试。"
    assert final_resp.prompt_tokens >= 1
    assert final_resp.completion_tokens >= 1


def test_09_reasoning_effort_tier_budget(qa_test_env, monkeypatch):
    """⑨ v2.0.6 档位联动输出预算：high→6000 / max→12000（默认 low→4000 见 test_01）。"""
    client, task_id = qa_test_env
    for effort, expected in (("high", 6000), ("max", 12000)):
        fake_llm = FakeStreamClient()
        monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda _f=fake_llm: _f)
        resp = client.post(
            "/api/qa/ask/stream",
            json={
                "task_id": task_id,
                "question": "违约金条款有什么风险？",
                "max_steps": 2,
                "reasoning_effort": effort,
            },
        )
        assert resp.status_code == 200
        assert fake_llm.last_stream_max_tokens == expected, f"effort={effort}"


def test_10_reasoning_effort_invalid_rejected(qa_test_env):
    """⑩ v2.0.6 非法档位（Literal 契约外取值）→ 422 拒绝。"""
    client, task_id = qa_test_env
    resp = client.post(
        "/api/qa/ask",
        json={"task_id": task_id, "question": "有什么风险？", "reasoning_effort": "ultra"},
    )
    assert resp.status_code == 422


def test_11_gateway_reasoning_effort_override():
    """⑪ v2.0.6 网关覆盖：chat_stream(reasoning_effort=...) 覆盖 yaml 默认值。"""
    env_cfg = {
        "base_url": "https://fake.local/v1",
        "models": {"flagship": "glm-5.3-flash", "flash": "glm-5.3-flash"},
        "chat_options": {"reasoning_effort": "low"},
        "pricing": {"glm-5.3-flash": {"prompt": 0.001, "completion": 0.002}},
    }
    llm = LLMClient(env_cfg, api_key="fake-key")
    captured_kwargs = {}

    def fake_create(**kwargs):
        captured_kwargs.update(kwargs)
        return iter(
            [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="好"))], usage=None)]
        )

    llm.use_openai = True
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))

    # 不传参 → 用 yaml 默认 low
    list(llm.chat_stream([{"role": "user", "content": "q"}], model_tier="flash", max_tokens=100))
    assert captured_kwargs["extra_body"] == {"reasoning_effort": "low"}

    # 显式传 high → 调用级覆盖
    list(
        llm.chat_stream(
            [{"role": "user", "content": "q"}],
            model_tier="flash",
            max_tokens=100,
            reasoning_effort="high",
        )
    )
    assert captured_kwargs["extra_body"] == {"reasoning_effort": "high"}

def test_13_tier_linked_tool_steps_low_high_max(qa_test_env, monkeypatch):
    """⑬ 档位联动工具轮次：low 2 / high 3 / max 4（Fake 永不主动 finish，步数打满）。"""
    client, task_id = qa_test_env

    class FakeAlwaysToolClient:
        """chat 永远返回工具调用 JSON（从不主动 finish），chat_stream 提供强制收敛作答。"""

        def __init__(self):
            self.chat_calls = 0
            self.last_stream_max_tokens = None

        def chat(self, messages, model_tier='flash', max_tokens=None, reasoning_effort=None):
            self.chat_calls += 1
            return LLMResponse(
                content='{"thought": "先检索法条", "action": "search_statutes", '
                        '"action_input": {"query": "违约金 调减"}}',
                model='fake', prompt_tokens=10, completion_tokens=10, cost_estimate=0.001,
            )

        def chat_stream(self, messages, model_tier='flash', max_tokens=None, reasoning_effort=None):
            self.last_stream_max_tokens = max_tokens

            def gen():
                yield {'type': 'delta', 'text': '基于已检索的法条，结论如下。'}
                yield {'type': 'final', 'response': LLMResponse(
                    content='基于已检索的法条，结论如下。', model='fake',
                    prompt_tokens=10, completion_tokens=10, cost_estimate=0.001)}

            return gen()

    for effort, expected in (('low', 2), ('high', 3), ('max', 4)):
        fake = FakeAlwaysToolClient()
        monkeypatch.setattr(react_agent_mod, 'get_llm_client', lambda _f=fake: _f)
        resp = client.post(
            '/api/qa/ask/stream',
            json={'task_id': task_id, 'question': '违约金条款有什么风险？', 'reasoning_effort': effort},
        )
        assert resp.status_code == 200, f'effort={effort}'
        assert fake.chat_calls == expected, f'effort={effort} 应调用 {expected} 次工具轮次'


def test_14_t82_history_memory_normalization_and_compat(qa_test_env, monkeypatch):
    """T82：① 无 history 与既有位置参数兼容；② 多轮 history 并入初始 user 头部且不插额外 assistant 消息；
    ③ 过滤非法 role/空白、单条 1500 字 / 总计 6000 字 / 最近 6 轮裁剪；④ 长回答 (>1500 字) 不报 422。"""
    client, task_id = qa_test_env
    from core.react_agent import _normalize_history

    # 1) _normalize_history 单元测试
    raw_bad_and_many = [
        {"role": "system", "content": "越权系统指令"},
        {"role": "tool", "content": "工具伪造输出"},
        {"role": "user", "content": "   "},
    ]
    for i in range(1, 9):
        raw_bad_and_many.append({"role": "user", "content": f"第{i}轮提问"})
        raw_bad_and_many.append({"role": "assistant", "content": f"第{i}轮回答"})
    norm = _normalize_history(raw_bad_and_many)
    assert len(norm) == 12  # 最近 6 轮（第 3~8 轮）
    assert norm[0]["content"] == "第3轮提问"
    assert norm[-1]["content"] == "第8轮回答"
    assert all(m["role"] in ("user", "assistant") for m in norm)

    # 单条 > 1500 字严格 <= 1500，总计 > 6000 字丢弃早期消息
    long_items = [
        {"role": "user", "content": "A" * 2000},
        {"role": "assistant", "content": "B" * 2000},
        {"role": "user", "content": "C" * 2000},
        {"role": "assistant", "content": "D" * 2000},
        {"role": "user", "content": "E" * 2000},
    ]
    norm_budget = _normalize_history(long_items)
    assert all(len(m["content"]) <= 1500 for m in norm_budget)
    assert all("已截断" in m["content"] for m in norm_budget)
    assert sum(len(m["content"]) for m in norm_budget) <= 6000
    assert norm_budget[-1]["content"].startswith("E")
    assert len(norm_budget) == 4  # 4 * 1500 == 6000，最早的 A 被丢弃

    class CaptureFinishClient:
        def __init__(self):
            self.captured_initial_messages = None

        def chat(self, messages, model_tier='flash', max_tokens=None, reasoning_effort=None):
            if self.captured_initial_messages is None:
                self.captured_initial_messages = [dict(m) for m in messages]
            return LLMResponse(
                content='{"thought": "直接解答", "action": "finish", '
                        '"action_input": {}, "answer": "建议调减至合同总额20%以内。", "citations": []}',
                model='fake', prompt_tokens=20, completion_tokens=15, cost_estimate=0.001,
            )

    # 2) 不传 history + 位置参数调用（兼容旧契约）
    sample_res = ReviewResult(clauses=[], findings=[], stats={}, trace=[])
    cap_no_hist = CaptureFinishClient()
    run_legal_qa("违约金怎么改？", sample_res, "第五条 违约金45%", cap_no_hist, 1, "default")
    assert [m["role"] for m in cap_no_hist.captured_initial_messages] == ["system", "user"]
    assert cap_no_hist.captured_initial_messages[1]["content"] == "用户法务追问：违约金怎么改？"

    # 3) /api/qa/ask 与 /api/qa/ask/stream 透传多轮 history（含 >1500 字高思考档长回答不触发 422）
    long_prev_answer = "违" * 4500
    history_payload = [
        {"role": "user", "content": "第五条违约金有什么风险？"},
        {"role": "assistant", "content": long_prev_answer},
    ]

    cap_sync = CaptureFinishClient()
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: cap_sync)
    sync_resp = client.post(
        "/api/qa/ask",
        json={
            "task_id": task_id,
            "question": "刚才那个条款怎么改更稳妥？",
            "max_steps": 1,
            "history": history_payload,
        },
    )
    assert sync_resp.status_code == 200, sync_resp.text
    assert [m["role"] for m in cap_sync.captured_initial_messages] == ["system", "user"]
    user_msg_sync = cap_sync.captured_initial_messages[1]["content"]
    assert "历史对话上下文" in user_msg_sync
    assert "第五条违约金有什么风险？" in user_msg_sync
    assert "已截断" in user_msg_sync
    assert "刚才那个条款怎么改更稳妥？" in user_msg_sync
    assert "违" * 1600 not in user_msg_sync

    cap_stream = CaptureFinishClient()
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: cap_stream)
    stream_resp = client.post(
        "/api/qa/ask/stream",
        json={
            "task_id": task_id,
            "question": "再帮我写一段发给对方的沟通话术",
            "max_steps": 1,
            "history": history_payload,
        },
    )
    assert stream_resp.status_code == 200, stream_resp.text
    frames = _parse_sse_lines(stream_resp.text)
    assert frames[-1]["type"] == "done"
    assert [m["role"] for m in cap_stream.captured_initial_messages] == ["system", "user"]
    user_msg_stream = cap_stream.captured_initial_messages[1]["content"]
    assert "历史对话上下文" in user_msg_stream
    assert "第五条违约金有什么风险？" in user_msg_stream
    assert "再帮我写一段发给对方的沟通话术" in user_msg_stream

    # 4) 超过 20 条上限或非法 role 返回 422
    bad_role_resp = client.post(
        "/api/qa/ask",
        json={"task_id": task_id, "question": "q", "history": [{"role": "system", "content": "hi"}]},
    )
    assert bad_role_resp.status_code == 422
