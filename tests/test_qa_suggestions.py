# -*- coding: utf-8 -*-
"""T45 · AI 追问推荐（每轮答完生成 3 个「猜你想问」chips）离线单元测试。

覆盖 T45 验收清单：
    1. 同次模型调用返回 suggestions 时的清洗、去重、数量上限（<=3）与字数上限（<=20字）截断；
    2. 模型未返回 suggestions（或流式纯文本收敛）时，基于合同高危发现与工具轨迹自动生成贴身追问；
    3. 追问生成异常/超时时静默跳过（返回空列表 []），绝不阻塞 done 终帧下发；
    4. POST /api/qa/ask/stream 端到端 SSE 响应中 done 帧包含合法 suggestions 数组。
"""
import json
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import ReviewFinding, ReviewTask
from backend.worker import TaskWorker
from core.interfaces import Clause, Finding, LLMResponse, ReviewResult
from core.react_agent import run_legal_qa_stream
import core.react_agent as react_agent_mod


def _make_review_result() -> ReviewResult:
    """构造含高危发现的测试 ReviewResult。"""
    return ReviewResult(
        findings=[
            Finding(
                rule_id="rule_penalty_high",
                rule_name="违约金比例过高",
                severity="high",
                category="违约责任",
                legal_basis="《民法典》第五百八十五条",
                clause_no="第五条",
                quote="违约方应支付合同总额45%的违约金",
                message="违约金比例高达45%，超过20%上限",
                suggestion="建议下调至20%以内",
                pos=50,
                verified=True,
            ),
        ],
        clauses=[Clause(no="第五条", title="违约责任", start=0, end=30)],
        stats={"document_name": "采购合同.docx", "contract_type": "采购合同"},
        trace=[],
    )


class _FakeSuggestClient:
    """在 finish JSON 中显式返回 suggestions 的离线测试客户端。"""

    def __init__(self, raw_suggestions):
        self.raw_suggestions = raw_suggestions

    def chat(self, messages, model_tier='flash', max_tokens=None, reasoning_effort=None):
        payload = {
            "thought": "直接给出解答并附带追问建议",
            "action": "finish",
            "action_input": {},
            "answer": "第五条约定的45%违约金过高，建议调减至20%以内。",
            "citations": ["第五条"],
            "suggestions": self.raw_suggestions,
        }
        return LLMResponse(
            content=json.dumps(payload, ensure_ascii=False),
            model="fake-glm-flash",
            prompt_tokens=100,
            completion_tokens=40,
            cost_estimate=0.0002,
        )


def test_01_model_suggestions_sanitized_capped_at_3_and_20_chars():
    """① 验证模型同次调用返回 suggestions 时：剔除原问题、截断超长项（<=20字）、限制最多 3 条。"""
    review_res = _make_review_result()
    question = "第五条违约金过高怎么调减？"
    raw_sugs = [
        question,  # 与当前问题重复，应被剔除
        "1. 违约金调减如何举证？",
        "2. 如果对方拒绝调减违约金我方应当如何收集实际损失证据并起诉？",  # >20 字，应被截断至 <=20 字
        "3. 定金上限是多少？",
        "4. 多余的第四个追问建议？",
    ]

    frames = list(
        run_legal_qa_stream(
            question=question,
            review_result=review_res,
            contract_text="第一条 标的... 第五条 违约责任：违约方应支付合同总额45%的违约金。",
            client=_FakeSuggestClient(raw_sugs),
            max_steps=1,
        )
    )
    done_frame = frames[-1]
    assert done_frame["type"] == "done"

    sugs = done_frame["data"].get("suggestions")
    assert isinstance(sugs, list)
    assert len(sugs) == 3
    assert question not in sugs
    assert sugs[0] == "违约金调减如何举证？"
    assert all(1 <= len(s) <= 20 for s in sugs)


def test_02_fallback_contextual_suggestions_when_model_omits_field():
    """② 验证模型未输出 suggestions（为空列表）时，基于合同高危发现自动回退生成 <=3 条贴身追问。"""
    review_res = _make_review_result()
    frames = list(
        run_legal_qa_stream(
            question="定金上限是多少？",
            review_result=review_res,
            contract_text="第一条 标的... 第五条 违约责任：违约方应支付合同总额45%的违约金。",
            client=_FakeSuggestClient([]),
            max_steps=1,
        )
    )
    done_data = frames[-1]["data"]
    sugs = done_data.get("suggestions")
    assert isinstance(sugs, list)
    assert 1 <= len(sugs) <= 3
    assert all(1 <= len(s) <= 20 for s in sugs)
    # 首条应结合合同第五条的真实高危发现生成
    assert any("第五条" in s for s in sugs)


def test_03_suggestion_exception_silently_skipped_without_blocking_done(monkeypatch):
    """③ 验证生成推荐内部抛异常时静默跳过（suggestions=[]），绝不阻塞 done 终帧下发。"""
    review_res = _make_review_result()

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟追问生成超时异常")

    monkeypatch.setattr(react_agent_mod, "_generate_suggestions", _boom)

    frames = list(
        run_legal_qa_stream(
            question="违约金怎么算？",
            review_result=review_res,
            contract_text="第一条 标的... 第五条 违约责任：违约方应支付合同总额45%的违约金。",
            client=_FakeSuggestClient(["违约金调减如何举证？"]),
            max_steps=1,
        )
    )
    done_frame = frames[-1]
    assert done_frame["type"] == "done"
    assert "45%违约金过高" in done_frame["data"]["answer"]
    assert done_frame["data"]["suggestions"] == []


def test_04_stream_endpoint_done_frame_carries_suggestions_e2e(tmp_path, monkeypatch):
    """④ 验证 POST /api/qa/ask/stream 端到端 SSE 响应的 done 帧携带合法 suggestions 字段。"""
    db_file = tmp_path / "test_t45_suggestions.db"
    docx_file = tmp_path / "contract_t45.docx"

    doc = Document()
    doc.add_heading("设备采购合同", level=1)
    doc.add_paragraph(
        "第一条 标的物与交付：乙方应按期交付设备并配合甲方完成安装验收工作，"
        "确保各项技术参数符合国家行业标准要求。"
    )
    doc.add_paragraph(
        "第五条 违约责任：任何一方违约应向对方支付合同总额45%的违约金，"
        "并赔偿由此造成的全部直接与间接经济损失。"
    )
    doc.save(str(docx_file))

    engine = init_db(f"sqlite:///{db_file}", seed=True)
    session_factory = get_session_factory(engine)
    session = session_factory()
    try:
        task = ReviewTask(
            title="T45追问测试合同",
            file_name="contract_t45.docx",
            file_path=str(docx_file),
            contract_type="采购合同",
            mode="rules",
            status="done",
            current_step="REPORT",
            pages=1,
            chars=180,
            high_count=1,
            medium_count=0,
            low_count=0,
            cost=0.0,
            elapsed_sec=0.3,
            tenant_id=1,
        )
        session.add(task)
        session.flush()
        session.add(
            ReviewFinding(
                task_id=task.id,
                rule_id="rule_penalty_high",
                rule_name="违约金比例过高",
                severity="high",
                category="违约责任",
                legal_basis="《民法典》第五百八十五条",
                clause_no="第五条",
                quote="支付合同总额45%的违约金",
                message="违约金比例过高",
                suggestion="下调至20%",
                pos=20,
                status="active",
            )
        )
        session.commit()
        task_id = task.id
    finally:
        session.close()

    worker = TaskWorker(session_factory=session_factory, max_workers=1)
    app = create_app(session_factory=session_factory, worker=worker, auto_init_db=False)
    client = TestClient(app)

    fake_client = _FakeSuggestClient(["违约金调减如何举证？", "需要签补充协议吗？", "定金条款能并用吗？"])
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_client)

    resp = client.post(
        "/api/qa/ask/stream",
        json={"task_id": task_id, "question": "第五条违约金怎么处理？"},
    )
    assert resp.status_code == 200

    frames = []
    for block in resp.text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                payload = line[len("data:"):].strip()
                if payload:
                    frames.append(json.loads(payload))

    done_data = frames[-1]["data"]
    assert frames[-1]["type"] == "done"
    assert done_data["suggestions"] == ["违约金调减如何举证？", "需要签补充协议吗？", "定金条款能并用吗？"]