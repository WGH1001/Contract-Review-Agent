# -*- coding: utf-8 -*-
"""T22 · ReAct 法务问答路由：POST /api/qa/ask（复用 core/react_agent.py）。

链路：请求校验 → 加载任务与源合同 → 重建 ReviewResult → run_legal_qa
（client=None 时内部 get_llm_client()，测试用 monkeypatch 注入 FakeClient）
→ QAResponse 序列化为 QAResponseOut（steps 为 ReActStep.__dict__ 列表，
前端折叠面板展示思维链）。
"""
from pathlib import Path

from fastapi import APIRouter, HTTPException

from backend.database import get_session_factory
from backend.models import ReviewFinding, ReviewTask
from backend.schemas import QARequest, QAResponseOut
from core import parser
from core.interfaces import Finding, ReviewResult
from core.react_agent import run_legal_qa

_ROUTER_ROOT = Path(__file__).resolve().parent.parent.parent
_SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}


def _resolve_task_file_path(raw_path: str) -> Path:
    """将数据库中的 file_path 解析为本地 Path（兼容绝对路径与相对项目根路径）。"""
    p = Path(raw_path or '')
    if p.is_absolute():
        return p
    return _ROUTER_ROOT / p


def create_qa_router(session_factory) -> APIRouter:
    """构建法务问答路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/qa', tags=['qa'])

    def _rebuild_review_result(task: ReviewTask, finding_rows: list) -> ReviewResult:
        """与 reports.py 同口径重建（active/confirmed 才进上下文；
        stats 组装同 reports——QA 的防幻觉校验依赖 clauses.no，此处
        clauses=[] 时条款号校验回退到 contract_text 包含判断，符合
        react_agent 规格第 4 条）。"""
        valid_rows = [
            r for r in (finding_rows or [])
            if (r.status or 'active') in ('active', 'confirmed')
        ]
        valid_rows.sort(
            key=lambda r: (
                _SEVERITY_RANK.get(r.severity or 'low', 3),
                int(r.pos if r.pos is not None else -1),
                r.id or 0,
            )
        )

        rebuilt_findings = [
            Finding(
                rule_id=str(r.rule_id or ''),
                rule_name=str(r.rule_name or ''),
                severity=str(r.severity or 'low'),
                category=str(r.category or ''),
                legal_basis=str(r.legal_basis or ''),
                clause_no=str(r.clause_no or ''),
                quote=str(r.quote or ''),
                message=str(r.message or ''),
                suggestion=str(r.suggestion or ''),
                pos=int(r.pos if r.pos is not None else -1),
                verified=True,
            )
            for r in valid_rows
        ]

        stats = {
            'document_name': task.file_name or task.title or '合同文档',
            'contract_type': task.contract_type or '通用合同',
            'pages': int(task.pages or 1),
            'chars': int(task.chars or 0),
            'clause_count': 0,
            'high': int(task.high_count or 0),
            'medium': int(task.medium_count or 0),
            'low': int(task.low_count or 0),
            'prompt_tokens': 0,
            'completion_tokens': 0,
            'cost': float(task.cost or 0.0),
            'elapsed_sec': float(task.elapsed_sec or 0.0),
        }
        return ReviewResult(
            findings=rebuilt_findings,
            clauses=[],
            stats=stats,
            trace=[],
        )

    @router.post('/ask', response_model=QAResponseOut)
    def ask_legal_question(req: QARequest):
        """基于合同上下文的 ReAct 法务问答。"""
        question_clean = (req.question or '').strip()
        if not question_clean:
            raise HTTPException(status_code=422, detail="追问问题不能为空白字符串")

        session = session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=req.task_id).first()
            if task is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"未找到对应的审查任务（task_id={req.task_id}）",
                )
            finding_rows = list(task.findings or [])
            review_result = _rebuild_review_result(task, finding_rows)
            raw_file_path = task.file_path or ''
            tenant_code = (
                task.tenant.code
                if (task.tenant is not None and task.tenant.code)
                else 'default'
            )
        finally:
            session.close()

        src_path = _resolve_task_file_path(raw_file_path)
        if not raw_file_path or not src_path.is_file():
            raise HTTPException(
                status_code=400,
                detail="源文件不可读或已被清理，无法回答上下文问题",
            )

        try:
            parsed_doc = parser.parse_document(str(src_path))
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail=f"源文件不可读，无法回答上下文问题：{e}",
            ) from e

        contract_text = parsed_doc.text if parsed_doc else ''
        if len(contract_text) < 100:
            raise HTTPException(
                status_code=400,
                detail=f"源文件解析文本过短（仅 {len(contract_text)} 字，疑似扫描件），无法回答上下文问题",
            )

        try:
            qa_resp = run_legal_qa(
                question=question_clean,
                review_result=review_result,
                contract_text=contract_text,
                client=None,
                max_steps=int(req.max_steps or 3),
                tenant_id=tenant_code,
            )
        except (ValueError, TypeError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        except RuntimeError as e:
            raise HTTPException(
                status_code=503,
                detail=f"问答服务暂不可用：{e}",
            ) from e
        except Exception as e:
            raise HTTPException(
                status_code=503,
                detail=f"问答服务暂不可用：{e}",
            ) from e

        return QAResponseOut(
            answer=qa_resp.answer,
            citations=list(qa_resp.citations or []),
            steps=[dict(s.__dict__) for s in (qa_resp.steps or [])],
            prompt_tokens=int(qa_resp.prompt_tokens or 0),
            completion_tokens=int(qa_resp.completion_tokens or 0),
            cost_estimate=round(float(qa_resp.cost_estimate or 0.0), 6),
        )

    return router