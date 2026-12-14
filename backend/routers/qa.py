# -*- coding: utf-8 -*-
"""T22 / T32 / T55 / T60 · ReAct 法务问答与条款重写路由：
- POST /api/qa/ask            （同步端点，兼容既有单测与降级兜底）
- POST /api/qa/ask/stream     （SSE 流式端点：step -> answer_delta -> done）
- POST /api/qa/rewrite-clause （T55 风险卡片 AI 一键重写示范条款）

T60 增量：
- 自动读取当前登录用户（由 Bearer token sub 反查 users.id）enabled=True 的
  user_model_configs，通过 LLMClient(env_config, api_key) 构造专属客户端注入问答与重写；
- 未配置 / enabled=False / Key 解密失败 / 客户端构造异常 四种情况全部静默回退系统默认
  get_llm_client() 链路，绝不阻断主流程；
- 当用户配置 supports_reasoning_effort=False 时，后端忽略请求中的 reasoning_effort，
  且构造的客户端不向模型附加 reasoning_effort 参数。
"""
import json
from pathlib import Path
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.auth import get_optional_user, record_audit
from backend.database import get_session_factory
from backend.models import ReviewFinding, ReviewTask, User, UserModelConfig
from backend.pathing import resolve_task_file_path
from backend.schemas import QARequest, QAResponseOut
from backend.utils.crypto import decrypt_api_key
from core import parser
from core.interfaces import Finding, ReviewResult
import core.llm_gateway as _llm_gateway_mod
from core.llm_gateway import LLMClient, get_llm_client
import core.react_agent as _react_agent_mod
from core.react_agent import run_legal_qa, run_legal_qa_stream

_ROUTER_ROOT = Path(__file__).resolve().parent.parent.parent
_SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}
_ORIG_GET_LLM_CLIENT = get_llm_client

_REWRITE_CLAUSE_SYSTEM_PROMPT = (
    "你是资深合同法务起草人。请根据用户提供的「原条款」、「所属规则名」、「修改建议」"
    "以及「我方主体」（可为空），生成一段严谨规范、可直接复制替换进原合同的示范修订条文。\n\n"
    "【起草铁律】\n"
    "1. 保持原条款的编号与体例不变；\n"
    "2. 只改动与「修改建议」及对应风险相关的部分，其余无关约定保持原样；\n"
    "3. 修订后条款长度不得超过原条款长度的 2 倍；\n"
    "4. 必须输出严格 JSON 且仅输出 JSON（不要输出任何额外解释文字）：\n"
    '{"rewritten_clause": "完整可替换的修订后条款全文", "explanation": "一句话说明改了什么"}'
)


class RewriteClauseRequest(BaseModel):
    """T55 风险卡片 AI 一键重写示范条款请求体。"""
    clause_no: str = ''
    rule_name: str = ''
    suggestion: str = ''
    clause_text: str = ''
    our_side: Optional[str] = None
    task_id: Optional[int] = None


def _resolve_llm_client():
    """获取默认 LLM 客户端（兼容测试对本模块、core.llm_gateway 或 core.react_agent 的 monkeypatch）。"""
    if get_llm_client is not _ORIG_GET_LLM_CLIENT:
        return get_llm_client()
    if _llm_gateway_mod.get_llm_client is not _ORIG_GET_LLM_CLIENT:
        return _llm_gateway_mod.get_llm_client()
    if _react_agent_mod.get_llm_client is not _ORIG_GET_LLM_CLIENT:
        return _react_agent_mod.get_llm_client()
    return _llm_gateway_mod.get_llm_client()


def _resolve_default_qa_client():
    """为 /ask 与 /ask/stream 解析回退默认客户端：
    - 若测试 monkeypatch 了 qa.get_llm_client 或 llm_gateway.get_llm_client，直接调用并返回；
    - 否则返回 None，交由 run_legal_qa / run_legal_qa_stream 内部调用 react_agent.get_llm_client()。
    """
    if get_llm_client is not _ORIG_GET_LLM_CLIENT:
        return get_llm_client()
    if _llm_gateway_mod.get_llm_client is not _ORIG_GET_LLM_CLIENT:
        return _llm_gateway_mod.get_llm_client()
    return None


def _build_user_llm_client(
    base_url: str,
    api_key: str,
    model_flash: str,
    model_flagship: Optional[str] = None,
    supports_reasoning_effort: bool = False,
) -> LLMClient:
    """用 LLMClient(env_config, api_key) 构造用户专属客户端；
    当 supports_reasoning_effort=False 时屏蔽 extra_body 中的 reasoning_effort。
    """
    builder = getattr(_llm_gateway_mod, 'build_client_from_user_config', None)
    if callable(builder):
        client = builder(
            base_url=base_url,
            api_key=api_key,
            model_flash=model_flash,
            model_flagship=model_flagship,
            supports_reasoning_effort=supports_reasoning_effort,
        )
    else:
        flash_clean = str(model_flash).strip()
        flagship_clean = str(model_flagship or flash_clean).strip() or flash_clean
        chat_options = {'reasoning_effort': 'low'} if supports_reasoning_effort else {}
        env_config = {
            'provider': 'user_custom',
            'base_url': str(base_url).strip().rstrip('/'),
            'models': {
                'flash': flash_clean,
                'flagship': flagship_clean,
            },
            'chat_options': chat_options,
            'pricing': {},
        }
        client = _llm_gateway_mod.LLMClient(env_config, str(api_key).strip())

    client.supports_reasoning_effort = bool(supports_reasoning_effort)
    if not supports_reasoning_effort:
        orig_chat = client.chat
        orig_chat_stream = client.chat_stream

        def _chat_no_effort(messages, model_tier='flagship', max_tokens=None, reasoning_effort=None):
            return orig_chat(messages, model_tier=model_tier, max_tokens=max_tokens, reasoning_effort=None)

        def _chat_stream_no_effort(messages, model_tier='flagship', max_tokens=None, reasoning_effort=None):
            return orig_chat_stream(messages, model_tier=model_tier, max_tokens=max_tokens, reasoning_effort=None)

        client.chat = _chat_no_effort
        client.chat_stream = _chat_stream_no_effort

    return client


def _resolve_user_custom_client(
    session_factory,
    user_payload: Optional[dict],
) -> tuple[Optional[LLMClient], bool]:
    """根据当前 Bearer token 用户解析 enabled 的个人模型配置：
    返回 (user_client, supports_reasoning_effort)。
    未登录 / 未配置 / enabled=False / Key 解密失败 / 构造异常 一律静默返回 (None, True)。
    """
    if not user_payload or not isinstance(user_payload, dict):
        return None, True
    username = str(user_payload.get('sub') or user_payload.get('username') or '').strip()
    if not username:
        return None, True

    session = session_factory()
    try:
        db_user = session.query(User).filter_by(username=username).first()
        if db_user is None:
            return None, True
        cfg = (
            session.query(UserModelConfig)
            .filter_by(user_id=db_user.id)
            .first()
        )
        if cfg is None or not bool(cfg.enabled):
            return None, True
        base_url = str(cfg.base_url or '').strip()
        cipher_text = str(cfg.api_key_cipher or '').strip()
        model_flash = str(cfg.model_flash or '').strip()
        model_flagship = str(cfg.model_flagship or model_flash).strip() or model_flash
        supports_effort = bool(cfg.supports_reasoning_effort)
    except Exception:
        return None, True
    finally:
        session.close()

    if not base_url or not cipher_text or not model_flash:
        return None, True

    try:
        plain_key = decrypt_api_key(cipher_text)
        client = _build_user_llm_client(
            base_url=base_url,
            api_key=plain_key,
            model_flash=model_flash,
            model_flagship=model_flagship,
            supports_reasoning_effort=supports_effort,
        )
        return client, supports_effort
    except Exception:
        return None, True


def _parse_rewrite_json(raw_text: str) -> dict:
    """容错解析 LLM 输出的 JSON 对象（剥离 ```json 围栏或前后杂文，支持 raw_decode 兜底）。"""
    if not raw_text or not isinstance(raw_text, str):
        raise ValueError("LLM 返回内容为空")

    cleaned = raw_text.strip()
    fence_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start = cleaned.find('{')
        end = cleaned.rfind('}')
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start:end + 1]

    try:
        obj = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find('{')
        if start == -1:
            raise
        obj, _ = json.JSONDecoder().raw_decode(cleaned[start:])
    if not isinstance(obj, dict):
        raise ValueError("解析结果不是 JSON 对象")
    return obj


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
        # T58：max_steps=None 时由引擎按推理档位取工具轮次（low 2 / high 3 / max 4）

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
    def ask_legal_question(
        req: QARequest,
        user: Optional[dict] = Depends(get_optional_user),
    ):
        """基于合同上下文的 ReAct 法务问答（同步端点；优先采用用户级启用模型，否则回退默认链路）。"""
        question_clean, review_result, contract_text, tenant_code = _preflight_validate_and_load(req)
        user_client, supports_effort = _resolve_user_custom_client(session_factory, user)
        effective_effort = req.reasoning_effort if supports_effort else 'low'

        raw_history = getattr(req, 'history', None)
        history_payload = (
            [{'role': m.role, 'content': m.content} for m in raw_history]
            if raw_history
            else None
        )
        try:
            active_client = user_client if user_client is not None else _resolve_default_qa_client()
            qa_resp = run_legal_qa(
                question=question_clean,
                review_result=review_result,
                contract_text=contract_text,
                client=active_client,
                max_steps=req.max_steps,
                tenant_id=tenant_code,
                reasoning_effort=effective_effort,
                history=history_payload,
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
            suggestions=list(getattr(qa_resp, 'suggestions', None) or []),
            prompt_tokens=int(qa_resp.prompt_tokens or 0),
            completion_tokens=int(qa_resp.completion_tokens or 0),
            cost_estimate=round(float(qa_resp.cost_estimate or 0.0), 6),
        )

    @router.post('/ask/stream')
    def ask_legal_question_stream(body: QARequest, user=Depends(get_optional_user)):
        """基于合同上下文的 ReAct 法务问答 SSE 流式端点（step -> answer_delta -> done）。"""
        question_clean, review_result, contract_text, tenant_code = _preflight_validate_and_load(body)
        user_client, supports_effort = _resolve_user_custom_client(session_factory, user)
        effective_effort = body.reasoning_effort if supports_effort else 'low'

        raw_history = getattr(body, 'history', None)
        history_payload = (
            [{'role': m.role, 'content': m.content} for m in raw_history]
            if raw_history
            else None
        )

        def _event_generator():
            try:
                active_client = user_client if user_client is not None else _resolve_default_qa_client()
                for frame in run_legal_qa_stream(
                    question=question_clean,
                    review_result=review_result,
                    contract_text=contract_text,
                    client=active_client,
                    max_steps=body.max_steps,
                    tenant_id=tenant_code,
                    reasoning_effort=effective_effort,
                    history=history_payload,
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

    @router.post('/rewrite-clause')
    def rewrite_clause(
        body: RewriteClauseRequest,
        user: Optional[dict] = Depends(get_optional_user),
    ):
        """T55 风险卡片 AI 一键重写示范条款端点（T60 同步支持用户级模型优先路由）。"""
        if user is None:
            raise HTTPException(
                status_code=401,
                detail="需要登录后访问（Authorization: Bearer <token>）",
            )
        username = str(user.get('username') or user.get('sub') or 'anonymous')
        role = str(user.get('role') or 'specialist')
        tenant_id = user.get('tenant_id')

        clause_text_raw = body.clause_text or ''
        suggestion_raw = body.suggestion or ''
        if not clause_text_raw.strip():
            raise HTTPException(status_code=422, detail="原条款内容（clause_text）不能为空")
        if len(clause_text_raw) > 8000:
            raise HTTPException(status_code=422, detail="原条款内容（clause_text）不能超过 8000 字符")
        if not suggestion_raw.strip():
            raise HTTPException(status_code=422, detail="修改建议（suggestion）不能为空")
        if len(suggestion_raw) > 1000:
            raise HTTPException(status_code=422, detail="修改建议（suggestion）不能超过 1000 字符")

        clause_no_clean = (body.clause_no or '').strip() or '目标条款'
        rule_name_clean = (body.rule_name or '').strip() or '合同风险'
        suggestion_clean = suggestion_raw.strip()
        clause_text_clean = clause_text_raw.strip()
        our_side_clean = (body.our_side or '').strip()

        if body.task_id is not None:
            session = session_factory()
            try:
                task = session.query(ReviewTask).filter_by(id=body.task_id).first()
                if task is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"未找到对应的审查任务（task_id={body.task_id}）",
                    )
                if (
                    tenant_id is not None
                    and task.tenant_id is not None
                    and int(task.tenant_id) != int(tenant_id)
                ):
                    raise HTTPException(
                        status_code=404,
                        detail=f"未找到对应的审查任务或无权访问（task_id={body.task_id}）",
                    )
            finally:
                session.close()

        user_prompt = (
            f"【原条款编号】{clause_no_clean}\n"
            f"【所属规则名】{rule_name_clean}\n"
            f"【修改建议】{suggestion_clean}\n"
            f"【我方主体】{our_side_clean or '未指定'}\n"
            f"【原条款】\n{clause_text_clean}\n\n"
            '请严格按要求仅输出 JSON 对象：{"rewritten_clause": "完整可替换的修订后条款全文", "explanation": "一句话说明改了什么"}'
        )
        messages = [
            {'role': 'system', 'content': _REWRITE_CLAUSE_SYSTEM_PROMPT},
            {'role': 'user', 'content': user_prompt},
        ]

        user_client, _ = _resolve_user_custom_client(session_factory, user)

        try:
            llm_client = user_client if user_client is not None else _resolve_llm_client()
            rsp = llm_client.chat(messages, model_tier='flash')
            raw_content = (getattr(rsp, 'content', None) or '').strip()
            if not raw_content:
                # content 为空自动重试一次
                rsp = llm_client.chat(messages, model_tier='flash')
                raw_content = (getattr(rsp, 'content', None) or '').strip()
            if not raw_content:
                raise ValueError("大模型返回内容为空")

            parsed = _parse_rewrite_json(raw_content)
            rewritten_clause = str(parsed.get('rewritten_clause') or '').strip()
            explanation = str(parsed.get('explanation') or '').strip()
            if not rewritten_clause:
                raise ValueError("大模型未返回有效的修订条文")
            if not explanation:
                explanation = f"已根据「{rule_name_clean}」修改建议完成示范条文修订。"
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail="AI 修订条文生成服务暂不可用，请稍后重试",
            ) from exc

        record_audit(
            session_factory,
            user_name=username,
            role=role,
            tenant_id=tenant_id,
            action='rewrite_clause',
            target=f'rule:{rule_name_clean}',
            detail=json.dumps(
                {
                    'clause_no': clause_no_clean,
                    'task_id': body.task_id,
                },
                ensure_ascii=False,
            ),
        )

        return {
            'rewritten_clause': rewritten_clause,
            'explanation': explanation,
        }

    return router