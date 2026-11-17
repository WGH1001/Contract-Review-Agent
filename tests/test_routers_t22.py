# -*- coding: utf-8 -*-
"""T22 单元测试：报告导出三格式（reports.py）+ ReAct 法务问答（qa.py）+ 部门规则配置（rules.py）。

共 13 个纯离线 TestClient 测试用例，零真实 LLM Token 消耗。
"""
import csv
import io
import json
from pathlib import Path
import zipfile

import docx
from fastapi.testclient import TestClient
import pymupdf
import pytest
import yaml

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, ReviewFinding, ReviewTask, RuleConfig, Tenant
import backend.routers.reports as reports_router_mod
from backend.worker import TaskWorker, reset_worker
from core.interfaces import LLMResponse
import core.llm_gateway as llm_gateway_mod
import core.react_agent as react_agent_mod
from core.report import report_bytes as real_report_bytes

ROOT = Path(__file__).resolve().parent.parent
RULES_YAML = ROOT / 'config' / 'rules.yaml'


class FakeLLMClient:
    """零 Token 离线 FakeClient：供 POST /api/qa/ask 注入测试。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def chat(self, messages, model_tier='flash'):
        self.calls.append({'messages': list(messages), 'model_tier': model_tier})
        if not self._responses:
            raise RuntimeError("FakeLLMClient 预设响应已耗尽")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        content = json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else str(item)
        return LLMResponse(
            content=content,
            model='fake-glm-flash',
            prompt_tokens=120,
            completion_tokens=60,
            cost_estimate=0.00025,
        )


def _create_sample_docx(path: Path):
    """在 tmp_path 生成长度 >= 100 字的真实可解析 .docx 合同文档。"""
    doc = docx.Document()
    doc.add_paragraph("技术开发与服务合同（2026企业版）")
    doc.add_paragraph(
        "第一条 项目内容与价款：乙方受甲方委托开发智能合同审查系统，"
        "本合同总金额为人民币壹佰万元整（¥1,000,000.00），分两期结算。"
    )
    doc.add_paragraph(
        "第五条 违约责任：任何一方违反本合同约定，应向守约方支付合同总额50%的违约金，"
        "逾期付款每日按万分之八计收滞纳金。"
    )
    doc.add_paragraph(
        "第八条 争议解决：因履行本合同发生的一切争议，双方协商不成的，"
        "提交上海市浦东新区人民法院诉讼解决。"
    )
    doc.save(str(path))


def _create_sample_pdf(path: Path):
    """在 tmp_path 生成真实可解析的 .pdf 合同文档。"""
    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=842)
    page.insert_text(pymupdf.Point(50, 80), "Service Contract 2026 - Enterprise Edition", fontsize=12)
    page.insert_text(
        pymupdf.Point(50, 130),
        "Clause 5: Penalty shall be 50% of total contract price if any party breaches.",
        fontsize=11,
    )
    page.insert_text(
        pymupdf.Point(50, 180),
        "Clause 8: Any dispute shall be submitted to Shanghai Pudong Court for litigation.",
        fontsize=11,
    )
    pdf.save(str(path))
    pdf.close()


@pytest.fixture()
def t22_env(tmp_path):
    """构建隔离数据库、真实 docx/pdf 样例文件、预置审查台账与 FastAPI TestClient。"""
    db_file = tmp_path / "t22_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=False)
    SessionLocal = get_session_factory(engine)

    docx_path = tmp_path / "真实采购合同.docx"
    pdf_path = tmp_path / "真实英文合同.pdf"
    txt_path = tmp_path / "纯文本合同.txt"
    _create_sample_docx(docx_path)
    _create_sample_pdf(pdf_path)
    txt_path.write_text("这是一份纯文本合同，长度超过一百字。" * 10, encoding="utf-8", newline="\n")

    with SessionLocal() as session:
        t1 = Tenant(code="dept_legal", name="法务部")
        t2 = Tenant(code="dept_procurement", name="采购部")
        session.add_all([t1, t2])
        session.flush()

        # 任务 1：指向真实 .docx，挂载 3 条 findings（含 high active、medium confirmed、low suppressed）
        task_docx = ReviewTask(
            title="真实采购合同.docx",
            file_name="真实采购合同.docx",
            file_path=docx_path.as_posix(),
            contract_type="采购合同",
            mode="rules",
            status="done",
            pages=2,
            chars=320,
            high_count=1,
            medium_count=1,
            low_count=0,
            cost=0.005,
            elapsed_sec=1.2,
            tenant_id=t1.id,
        )
        # 任务 2：指向真实 .pdf
        task_pdf = ReviewTask(
            title="真实英文合同.pdf",
            file_name="真实英文合同.pdf",
            file_path=pdf_path.as_posix(),
            contract_type="服务合同",
            mode="rules",
            status="done",
            pages=1,
            chars=200,
            high_count=1,
            medium_count=0,
            low_count=0,
            cost=0.0,
            elapsed_sec=0.5,
            tenant_id=t1.id,
        )
        # 任务 3：指向不存在的虚构路径（模拟种子数据或已清理文件）
        task_missing_file = ReviewTask(
            title="虚构路径合同.docx",
            file_name="虚构路径合同.docx",
            file_path=(tmp_path / "non_existent_seed.docx").as_posix(),
            mode="rules",
            status="done",
            pages=3,
            chars=1500,
            high_count=1,
            medium_count=0,
            low_count=0,
            cost=0.0,
            elapsed_sec=0.3,
            tenant_id=t1.id,
        )
        # 任务 4：指向 .txt（用于测试 redline 非法扩展名 422）
        task_txt = ReviewTask(
            title="纯文本合同.txt",
            file_name="纯文本合同.txt",
            file_path=txt_path.as_posix(),
            mode="rules",
            status="done",
            pages=1,
            chars=200,
            tenant_id=t1.id,
        )
        session.add_all([task_docx, task_pdf, task_missing_file, task_txt])
        session.flush()

        session.add_all([
            ReviewFinding(
                task_id=task_docx.id,
                rule_id="penalty_over_limit",
                rule_name="违约金比例过高",
                severity="high",
                category="违约责任",
                legal_basis="《民法典》第五百八十五条",
                clause_no="第五条",
                quote="支付合同总额50%的违约金",
                message="约定违约金50%超过20%上限",
                suggestion="建议下调至20%以内",
                pos=50,
                status="active",
            ),
            ReviewFinding(
                task_id=task_docx.id,
                rule_id="overdue_rate_high",
                rule_name="逾期付款日利率过高",
                severity="medium",
                category="违约责任",
                legal_basis="《民法典》第五百八十五条",
                clause_no="第五条",
                quote="逾期付款每日按万分之八计收滞纳金",
                message="日万分之八超过日万分之五红线",
                suggestion="下调至万分之五以内",
                pos=75,
                status="confirmed",
            ),
            ReviewFinding(
                task_id=task_docx.id,
                rule_id="blank_unfilled",
                rule_name="存在未填写空白处",
                severity="low",
                category="合同完备性",
                legal_basis="合同完备性检查",
                clause_no="签署栏",
                quote="___",
                message="存在空白栏",
                suggestion="补全空白处",
                pos=150,
                status="suppressed",
            ),
            ReviewFinding(
                task_id=task_pdf.id,
                rule_id="penalty_over_limit",
                rule_name="违约金比例过高",
                severity="high",
                category="违约责任",
                legal_basis="《民法典》第五百八十五条",
                clause_no="Clause 5",
                quote="Penalty shall be 50% of total contract price",
                message="违约金50%过高",
                suggestion="下调至20%",
                pos=20,
                status="active",
            ),
        ])
        session.commit()
        ids = {
            "t1_id": t1.id,
            "t2_id": t2.id,
            "task_docx_id": task_docx.id,
            "task_pdf_id": task_pdf.id,
            "task_missing_id": task_missing_file.id,
            "task_txt_id": task_txt.id,
        }

    worker = TaskWorker(session_factory=SessionLocal, max_workers=2)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    yield {
        "client": client,
        "SessionLocal": SessionLocal,
        "tmp_path": tmp_path,
        **ids,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


# ---------------------------------------------------------------- 报告导出三格式测试
def test_export_report_docx_success(t22_env):
    """① docx 独立报告导出：200、Content-Disposition 含 filename*=UTF-8''、响应 bytes 可被 python-docx 打开。"""
    client = t22_env["client"]
    tid = t22_env["task_docx_id"]

    resp = client.get(f"/api/reports/{tid}/docx")
    assert resp.status_code == 200
    assert "application/vnd.openxmlformats-officedocument.wordprocessingml.document" in resp.headers["content-type"]
    cd = resp.headers.get("content-disposition", "")
    assert "filename*=UTF-8''" in cd
    assert resp.content[:2] == b"PK"

    doc = docx.Document(io.BytesIO(resp.content))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "真实采购合同.docx" in full_text or "审查" in full_text


def test_export_redline_docx_injects_ooxml_comments(t22_env):
    """② redline docx：真实 .docx 源 -> 200、可被 python-docx 重开且含 word/comments.xml（仅含非 suppressed 的 2 条）。"""
    client = t22_env["client"]
    tid = t22_env["task_docx_id"]

    resp = client.get(f"/api/reports/{tid}/redline")
    assert resp.status_code == 200
    assert "filename*=UTF-8''" in resp.headers.get("content-disposition", "")

    reopened = docx.Document(io.BytesIO(resp.content))
    assert len(reopened.paragraphs) == 4

    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        assert "word/comments.xml" in zf.namelist()
        comments_xml = zf.read("word/comments.xml").decode("utf-8")
        # active + confirmed 共 2 条进批注，suppressed 的 blank_unfilled 不进批注
        assert "违约金比例过高" in comments_xml
        assert "逾期付款日利率过高" in comments_xml
        assert "存在未填写空白处" not in comments_xml


def test_export_redline_pdf_injects_highlights(t22_env):
    """③ redline pdf：真实 .pdf 源 -> 200、响应 bytes 可被 fitz 重开且首页 annots 非空。"""
    client = t22_env["client"]
    tid = t22_env["task_pdf_id"]

    resp = client.get(f"/api/reports/{tid}/redline")
    assert resp.status_code == 200
    assert "application/pdf" in resp.headers["content-type"]

    pdf_doc = pymupdf.open(stream=resp.content, filetype="pdf")
    page0 = pdf_doc[0]
    annots = list(page0.annots())
    assert len(annots) >= 1
    assert "违约金比例过高" in annots[0].info.get("content", "")
    pdf_doc.close()


def test_export_redline_missing_source_404_and_bad_ext_422(t22_env):
    """④ redline 源文件不存在返回 404（含'源文件'人话提示）；不支持的扩展名（.txt）返回 422。"""
    client = t22_env["client"]

    r_missing = client.get(f"/api/reports/{t22_env['task_missing_id']}/redline")
    assert r_missing.status_code == 404
    assert "源文件" in r_missing.json()["detail"]

    r_txt = client.get(f"/api/reports/{t22_env['task_txt_id']}/redline")
    assert r_txt.status_code == 422


def test_export_csv_bom_and_nine_columns_with_suppressed(t22_env):
    """⑤ CSV 导出：200、含 UTF-8-SIG BOM 头（b'\\xef\\xbb\\xbf'）、9 列写死、行数=全部 findings(3)+表头(1)=4，suppressed 状态有标注。"""
    client = t22_env["client"]
    tid = t22_env["task_docx_id"]

    resp = client.get(f"/api/reports/{tid}/csv")
    assert resp.status_code == 200
    raw_bytes = resp.content
    assert raw_bytes.startswith(b"\xef\xbb\xbf")

    decoded = raw_bytes.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(decoded)))
    assert len(rows) == 4  # 1 表头 + 3 findings（含 suppressed）
    assert rows[0] == [
        "序号", "等级", "条款", "规则ID", "规则名称",
        "风险点", "修改建议", "法律依据", "状态",
    ]
    assert all(len(r) == 9 for r in rows)
    statuses = [r[8] for r in rows[1:]]
    assert statuses == ["active", "confirmed", "suppressed"]


def test_export_all_three_formats_nonexistent_task_404(t22_env):
    """⑥ 不存在的 task_id 请求 docx / redline / csv 三端点均返回 404。"""
    client = t22_env["client"]
    for sub in ("docx", "redline", "csv"):
        r = client.get(f"/api/reports/999999/{sub}")
        assert r.status_code == 404


def test_rebuild_review_result_excludes_suppressed_in_docx(t22_env, monkeypatch):
    """⑦ suppressed 剔除口径验证：拦截 report_bytes 断言传入的 ReviewResult.findings 仅含 active/confirmed（2条）。"""
    client = t22_env["client"]
    tid = t22_env["task_docx_id"]
    captured = []

    def spy_report_bytes(review_result):
        captured.append(review_result)
        return real_report_bytes(review_result)

    monkeypatch.setattr(reports_router_mod, "report_bytes", spy_report_bytes)
    resp = client.get(f"/api/reports/{tid}/docx")
    assert resp.status_code == 200
    assert len(captured) == 1
    rebuilt = captured[0]
    assert len(rebuilt.findings) == 2
    assert {f.rule_id for f in rebuilt.findings} == {"penalty_over_limit", "overdue_rate_high"}
    assert rebuilt.clauses == []


# ---------------------------------------------------------------- ReAct 法务问答路由测试
def test_qa_ask_success_with_fake_llm_client(t22_env, monkeypatch):
    """⑧ POST /api/qa/ask 正常问答：注入 FakeLLMClient 零真实 token，验证 answer / citations / steps / token 计量。"""
    client = t22_env["client"]
    tid = t22_env["task_docx_id"]

    fake_llm = FakeLLMClient([
        {
            "thought": "先检索民法典关于违约金过高调减的条文。",
            "action": "search_statutes",
            "action_input": {"query": "违约金过高调减", "top_k": 1},
            "answer": "",
        },
        {
            "thought": "已获得第五百八十五条条文，结合合同第五条给出解答。",
            "action": "finish",
            "action_input": {},
            "answer": "根据《中华人民共和国民法典》第五百八十五条，合同第五条约定的50%违约金过高，可请求法院适当减少。",
            "citations": ["第五条", "《中华人民共和国民法典》第五百八十五条", "第九十九条不存在"],
        },
    ])
    monkeypatch.setattr(react_agent_mod, "get_llm_client", lambda: fake_llm)
    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda env=None: fake_llm)

    resp = client.post(
        "/api/qa/ask",
        json={"task_id": tid, "question": "第五条违约金50%能否请求调减？", "max_steps": 3},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "第五百八十五条" in data["answer"]
    assert "第五条" in data["citations"]
    assert "《中华人民共和国民法典》第五百八十五条" in data["citations"]
    # 防幻觉生效：编造的'第九十九条不存在'被过滤剔除
    assert "第九十九条不存在" not in data["citations"]
    assert len(data["steps"]) == 2
    assert data["steps"][0]["action"] == "search_statutes"
    assert data["steps"][1]["action"] == "finish"
    assert data["prompt_tokens"] == 240
    assert data["completion_tokens"] == 120
    assert data["cost_estimate"] == pytest.approx(0.0005)


def test_qa_ask_error_matrix_404_422_400_503(t22_env, monkeypatch):
    """⑧-b QA 异常状态码矩阵：task 不存在 404；空问题 422；源文件缺失 400；网关缺 Key 抛 RuntimeError -> 503。"""
    client = t22_env["client"]

    # 1. task 不存在 -> 404
    r_404 = client.post("/api/qa/ask", json={"task_id": 999999, "question": "违约金是多少？"})
    assert r_404.status_code == 404

    # 2. 空问题或越界 max_steps -> 422
    r_422_empty = client.post("/api/qa/ask", json={"task_id": t22_env["task_docx_id"], "question": ""})
    assert r_422_empty.status_code == 422
    r_422_space = client.post("/api/qa/ask", json={"task_id": t22_env["task_docx_id"], "question": "   "})
    assert r_422_space.status_code == 422

    # 3. 源文件不存在 -> 400
    r_400 = client.post(
        "/api/qa/ask",
        json={"task_id": t22_env["task_missing_id"], "question": "这份合同有什么风险？"},
    )
    assert r_400.status_code == 400
    assert "源文件" in r_400.json()["detail"]

    # 4. 网关 Key 缺失抛 RuntimeError -> 503
    def raise_no_key():
        raise RuntimeError("未配置 ZHIPU_API_KEY")

    monkeypatch.setattr(react_agent_mod, "get_llm_client", raise_no_key)
    r_503 = client.post(
        "/api/qa/ask",
        json={"task_id": t22_env["task_docx_id"], "question": "违约金如何约定？"},
    )
    assert r_503.status_code == 503
    assert "暂不可用" in r_503.json()["detail"]


# ---------------------------------------------------------------- 部门级红线配置路由测试
def test_rules_get_self_healing_and_23_available_rules(t22_env):
    """⑨ GET /api/rules：首次访问无 RuleConfig 行时自动按 rules.yaml meta 建行自愈；available_rules 恰 23 条；不存在租户 404。"""
    client = t22_env["client"]
    t1_id = t22_env["t1_id"]
    yaml_meta = yaml.safe_load(RULES_YAML.read_text(encoding="utf-8"))["meta"]

    resp = client.get("/api/rules", params={"tenant_id": t1_id})
    assert resp.status_code == 200
    body = resp.json()

    cfg = body["config"]
    assert cfg["tenant_id"] == t1_id
    assert cfg["penalty_max_pct"] == pytest.approx(float(yaml_meta["penalty_max_pct"]))
    assert cfg["deposit_max_pct"] == pytest.approx(float(yaml_meta["deposit_max_pct"]))
    assert cfg["payment_max_days"] == int(yaml_meta["payment_max_days"])
    assert cfg["overdue_max_wanfen"] == pytest.approx(float(yaml_meta["overdue_max_wanfen"]))
    assert cfg["our_side"] == yaml_meta["our_side"]
    assert cfg["our_city"] == yaml_meta["our_city"]
    assert cfg["disabled_rule_ids"] == []

    rules_list = body["available_rules"]
    assert len(rules_list) == 23
    for item in rules_list:
        assert item["id"] and item["name"]
        assert item["severity"] in ("high", "medium", "low")

    # 租户不存在 -> 404
    assert client.get("/api/rules", params={"tenant_id": 999999}).status_code == 404


def test_rules_put_upsert_audit_log_and_validation(t22_env):
    """⑩ PUT /api/rules：更新四阈值与 disabled_rule_ids -> 200 且回读一致、AuditLog 新增 update_rules 记录；非法规则 id -> 422。"""
    client = t22_env["client"]
    SessionLocal = t22_env["SessionLocal"]
    t2_id = t22_env["t2_id"]

    payload = {
        "tenant_id": t2_id,
        "penalty_max_pct": 15.0,
        "deposit_max_pct": 10.0,
        "payment_max_days": 45,
        "overdue_max_wanfen": 3.0,
        "our_side": "甲方",
        "our_city": "上海市",
        "disabled_rule_ids": ["auto_renewal", "blank_unfilled"],
    }
    put_resp = client.put("/api/rules", json=payload)
    assert put_resp.status_code == 200
    updated_cfg = put_resp.json()["config"]
    assert updated_cfg["penalty_max_pct"] == pytest.approx(15.0)
    assert updated_cfg["payment_max_days"] == 45
    assert updated_cfg["our_city"] == "上海市"
    assert updated_cfg["disabled_rule_ids"] == ["auto_renewal", "blank_unfilled"]

    # GET 回读验证持久化一致
    get_resp = client.get("/api/rules", params={"tenant_id": t2_id})
    assert get_resp.json()["config"]["disabled_rule_ids"] == ["auto_renewal", "blank_unfilled"]

    # 校验 AuditLog 审计留痕
    with SessionLocal() as session:
        logs = (
            session.query(AuditLog)
            .filter_by(tenant_id=t2_id, action="update_rules")
            .all()
        )
        assert len(logs) == 1
        assert logs[0].target == f"tenant:{t2_id}"
        detail_obj = json.loads(logs[0].detail)
        assert detail_obj["penalty_max_pct"] == 15.0
        assert detail_obj["disabled_rule_ids"] == ["auto_renewal", "blank_unfilled"]

    # 包含不存在于 rules.yaml 的脏规则 ID -> 422
    bad_payload = dict(payload, disabled_rule_ids=["non_existent_rule_xyz"])
    r_bad = client.put("/api/rules", json=bad_payload)
    assert r_bad.status_code == 422

    # 租户不存在 -> 404
    missing_tenant_payload = dict(payload, tenant_id=888888)
    r_404 = client.put("/api/rules", json=missing_tenant_payload)
    assert r_404.status_code == 404