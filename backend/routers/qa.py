# -*- coding: utf-8 -*-
"""T22 / T32 · ReAct 法务问答路由：
- POST /api/qa/ask        （同步端点，兼容既有单测与降级兜底）
- POST /api/qa/ask/stream （SSE 流式端点：step -> answer_delta -> done）
"""
import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from backend.auth import get_optional_user
from backend.database import get_session_factory
from backend.models import ReviewFinding, ReviewTask
from backend.pathing import resolve_task_file_path
from backend.schemas import QARequest, QAResponseOut
from core import parser
from core.interfaces import Finding, ReviewResult
from core.llm_gateway import get_llm_client
from core.react_agent import run_legal_qa, run_legal_qa_stream

_ROUTER_ROOT = Path(__file__).resolve().parent.parent.parent
_SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}


def _resolve_task_file_path(raw_path: str) -> Path:
    """将数据库中的 file_path 解析为本地 Path（跨运行时可移植）。

    v2.0.2：委托 backend/pathing.py 共享实现——绝对路径在本运行时不可达时
    按文件名到 data/uploads/ 兜底（容器/宿主机共用 enterprise.db 与上传卷，
    仅存的路径串不同），修复跨环境问答 400"源文件不可读或已被清理"。
    """
    return resolve_task_file_path(raw_path)


def create_qa_router(session_factory) -> APIRouter:
    """构建法务问答路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/qa', tags=['qa'])

    def _rebuild_review_result(task: ReviewTask, finding_rows: list) -> ReviewResult:
        """与 reports.py 同口径重建（active/confirmed 才进上下文）。"""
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

    def _preflight_validate_and_load(req: QARequest) -> tuple[str, ReviewResult, str, str]:
        """进入问答/流式生成前的统一预检（422 / 404 / 400 均在此以 HTTPException 抛出）。"""
        question_clean = (req.question or '').strip()
        if not question_clean:
            raise HTTPException(status_code=422, detail="追问问题不能为空白字符串")

        max_steps = int(req.max_steps if req.max_steps is not None else 2)
        if max_steps < 1:
            raise HTTPException(status_code=422, detail="max_steps 必须为大于等于 1 的整数")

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

        return question_clean, review_result, contract_text, tenant_code

    @router.post('/ask', response_model=QAResponseOut)
    def ask_legal_question(req: QARequest):
        """基于合同上下文的 ReAct 法务问答（同步端点，零改动保留）。"""
        question_clean, review_result, contract_text, tenant_code = _preflight_validate_and_load(req)

        try:
            qa_resp = run_legal_qa(
                question=question_clean,
                review_result=review_result,
                contract_text=contract_text,
                client=None,
                max_steps=int(req.max_steps or 3),
                tenant_id=tenant_code,
                reasoning_effort=req.reasoning_effort,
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

    @router.post('/ask/stream')
    def ask_legal_question_stream(body: QARequest, user=Depends(get_optional_user)):
        """基于合同上下文的 ReAct 法务问答 SSE 流式端点（step -> answer_delta -> done）。"""
        question_clean, review_result, contract_text, tenant_code = _preflight_validate_and_load(body)
        max_steps = int(body.max_steps or 2)

        def _event_generator():
            try:
                for frame in run_legal_qa_stream(
                    question=question_clean,
                    review_result=review_result,
                    contract_text=contract_text,
                    client=None,
                    max_steps=max_steps,
                    tenant_id=tenant_code,
                    reasoning_effort=body.reasoning_effort,
                ):
                    payload_str = json.dumps(frame, ensure_ascii=False)
                    yield f"data: {payload_str}\n\n"
                    if frame.get('type') in ('done', 'error'):
                        return
            except Exception as exc:
                err_frame = {
                    'type': 'error',
                    'data': {'detail': f"问答服务流式生成异常：{exc}"},
                }
                yield f"data: {json.dumps(err_frame, ensure_ascii=False)}\n\n"
                return

        headers = {
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        }
        return StreamingResponse(
            _event_generator(),
            media_type='text/event-stream',
            headers=headers,
        )

    return router