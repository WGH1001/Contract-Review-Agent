# -*- coding: utf-8 -*-
"""T16 · 受控 ReAct 循环引擎（多轮法务问答 + 疑难条款复核）。

模块定位（V2.0 混合智能体编排层 ③，HANDOVER_V2.md 第二节）：
    V1.0 锁定的"Workflow 优先、禁用自由 ReAct"架构决策在 V2.0 的演进形态——
    主干状态机不变，仅在【法务问答】与【疑难条款复核】两个局部场景引入
    **有界（Bounded）ReAct**：最多 max_steps 步（默认 3，硬上限）、工具集
    固定为 core/tools.py 四工具、每步结构化可审计（ReActStep 轨迹完整落
    QAResponse.steps，供前端展示思维链）。

与 V1.0 纪律的衔接：
    ★ LLM 输出一律过验证（防幻觉）：citations 中的法条必须来自工具
      Observation 中实际返回的条文；条款号必须存在于 review_result.clauses
      或合同原文；校验失败的引用直接丢弃，绝不外带编造引用。
    ★ token 计量：逐次累计 client.chat 返回的 LLMResponse 用量
      （不读 total_usage 全局口径，避免污染网关累计账本）。
    ★ 失败重试与异常隔离口径与 core/llm_review.py 对齐：LLM 调用失败重试
      1 次；工具失败经 run_tool 转为失败 Observation 继续循环，不中断。
"""
from dataclasses import dataclass, field
import json
import re

from core.interfaces import ReviewResult
from core.llm_gateway import get_llm_client
from core.tools import TOOL_SPECS, run_tool


@dataclass
class ReActStep:
    """ReAct 单步轨迹（思维链审计单元，供前端折叠面板展示）。"""
    step_no: int
    thought: str
    action: str          # 'search_statutes' | 'diff_template' | 'calc_exposure' | 'query_memory' | 'finish'
    action_input: dict
    observation: str


@dataclass
class QAResponse:
    """法务问答最终应答（answer + 引用证据 + 完整 ReAct 轨迹 + 计量）。"""
    answer: str
    citations: list[str]         # 引用的合同条款号与法条名（已过防幻觉校验）
    steps: list[ReActStep]       # 完整的 ReAct 思考与工具调用轨迹
    prompt_tokens: int
    completion_tokens: int
    cost_estimate: float


def _render_tool_specs() -> str:
    """将 TOOL_SPECS 渲染为可读的工具说明书文本。"""
    lines = []
    for name, spec in TOOL_SPECS.items():
        params_desc = "；".join(f"{k}: {v}" for k, v in spec.get('params', {}).items())
        lines.append(f"- {name}: {spec.get('description', '')}\n  参数: {{{params_desc}}}")
    return "\n".join(lines)


def _build_system_prompt(review_result: ReviewResult, contract_text: str, max_steps: int) -> str:
    """构建包含角色设定、合同摘要、条款清单、工具说明书与严格 JSON 协议的系统提示词。"""
    stats = review_result.stats or {}
    doc_name = stats.get('document_name', '当前合同')
    contract_type = stats.get('contract_type', '通用合同')
    clause_nos = [c.no for c in (review_result.clauses or []) if getattr(c, 'no', None)]
    clause_summary = "、".join(clause_nos[:30]) if clause_nos else "无显式条款编号"

    finding_lines = []
    for idx, f in enumerate((review_result.findings or [])[:15], 1):
        finding_lines.append(
            f"  {idx}. [{f.severity}] {f.clause_no} · {f.rule_name}：{f.message}（原文：{f.quote[:60]}）"
        )
    findings_text = "\n".join(finding_lines) if finding_lines else "  未检出显著风险项"
    excerpt = (contract_text or "")[:1500]

    return (
        "你是企业级合同风险审查 Agent 的首席法务顾问，正在通过受控 ReAct（Thought-Action-Observation）循环"
        "回答用户的法务追问或复核疑难条款。\n\n"
        f"【当前合同摘要】\n"
        f"- 合同名称：{doc_name}（识别类型：{contract_type}）\n"
        f"- 条款号清单：{clause_summary}\n"
        f"- 已检出风险概览：\n{findings_text}\n"
        f"- 合同原文节选：\n{excerpt}\n\n"
        f"【可用工具清单（最多可调用 {max_steps} 步）】\n"
        f"{_render_tool_specs()}\n\n"
        "【输出格式铁律】\n"
        "每一步你必须且只能输出一个合法的 JSON 对象（不要输出额外散文），固定包含以下键：\n"
        "{\n"
        '  "thought": "你的法务分析与下一步决策思考",\n'
        '  "action": "工具名（search_statutes / diff_template / calc_exposure / query_memory）或 finish",\n'
        '  "action_input": {"参数名": "参数值"},\n'
        '  "answer": "当 action 为 finish 时填写最终法务解答；否则填空字符串。默认精炼作答：全文控制在 800 字以内（结论先行、分点陈述、保留关键条款号与法条引用）；仅当用户问题中明确要求详尽/深度/全面分析时才允许放宽至 1500 字",\n'
        '  "citations": ["当 action 为 finish 时列出引用的合同条款号（如 第五条）或工具返回的法条（如 《民法典》第五百八十五条）"]\n'
        "}"
    )


def _parse_json_object(raw_text: str) -> dict:
    """容错解析 LLM 输出的 JSON 对象（剥离 ```json 围栏或前后杂文）。"""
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

    obj = json.loads(cleaned)
    if not isinstance(obj, dict):
        raise ValueError("解析结果不是 JSON 对象")
    return obj


def _chat_with_retry(client, messages: list[dict]) -> tuple[object, Exception]:
    """调用 client.chat，失败自动重试 1 次（对齐 llm_review 口径）。"""
    last_err = None
    for _ in range(2):
        try:
            resp = client.chat(messages, model_tier='flash')
            return resp, None
        except Exception as e:
            last_err = e
    return None, last_err


_ARTICLE_TOKEN_RE = re.compile(r'第[零一二三四五六七八九十百千万0-9]+条')
_CLAUSE_TOKEN_RE = re.compile(r'^(?:第[零一二三四五六七八九十百千万0-9]+[条章节]|段落\d+|首部|签署栏)$')


def _verify_citations(raw_citations: list, answer_text: str,
                      observations: list[str], review_result: ReviewResult,
                      contract_text: str) -> list[str]:
    """防幻觉引用清洗器：
    1. 若引用为合同条款号，必须存在于 review_result.clauses 的 no 集合或 contract_text 中；
    2. 若引用为法律法规/条文号，其条文号或核心法条名称必须在本轮某个 Observation 文本中真实出现过；
    3. 任何编造的、未在 Observation 或合同中出现的引用一律丢弃。
    """
    candidates = []
    if isinstance(raw_citations, list):
        for item in raw_citations:
            if isinstance(item, str) and item.strip():
                candidates.append(item.strip())

    # 若模型未显式填 citations 列表，从 answer 中提取候选条款号与法条引用进行同等严格校验
    if not candidates and answer_text:
        for m in re.findall(r'《[^》]+》第[零一二三四五六七八九十百千万0-9]+条', answer_text):
            candidates.append(m)
        for m in re.findall(r'第[零一二三四五六七八九十百千万0-9]+条', answer_text):
            if m not in candidates:
                candidates.append(m)

    valid_clause_nos = {c.no for c in (review_result.clauses or []) if getattr(c, 'no', None)}
    obs_joined = "\n".join(observations)
    contract_str = contract_text or ""

    verified = []
    for cit in candidates:
        if cit in verified:
            continue

        # 情况 A：纯粹是合同条款编号（如"第三条"、"第十条"、"签署栏"）且不含书名号法规名
        if '《' not in cit and '法' not in cit and '解释' not in cit:
            if cit in valid_clause_nos or (cit and cit in contract_str):
                verified.append(cit)
                continue
            # 检查是否带了标题后缀如"第三条 违约责任"
            m_clause = re.match(r'^(第[零一二三四五六七八九十百千万0-9]+[条章节]|段落\d+|首部|签署栏)', cit)
            if m_clause:
                c_no = m_clause.group(1)
                if c_no in valid_clause_nos or c_no in contract_str:
                    verified.append(cit)
                    continue

        # 情况 B：法规条文引用（如"《民法典》第五百八十五条"）——必须在 Observation 中出现过对应条文号
        if not obs_joined:
            continue

        art_matches = _ARTICLE_TOKEN_RE.findall(cit)
        if art_matches:
            # 要求所有提及的"第X条"都在工具 Observation 中实际出现过
            if all(art in obs_joined for art in art_matches):
                verified.append(cit)
        elif cit in obs_joined:
            verified.append(cit)

    return verified


def run_legal_qa(question: str, review_result: ReviewResult, contract_text: str,
                 client=None, max_steps: int = 3, tenant_id: str = 'default') -> QAResponse:
    """基于当前合同审查结果与原文上下文，执行受控 ReAct 循环回答用户法务追问。"""
    if question is None or not isinstance(question, str):
        raise TypeError("question 必须为 str 类型")
    if not question.strip():
        raise ValueError("question 不能为空字符串")
    if not isinstance(review_result, ReviewResult):
        raise TypeError("review_result 必须为 ReviewResult 实例")
    if contract_text is None or not isinstance(contract_text, str):
        raise TypeError("contract_text 必须为 str 类型")
    if not isinstance(max_steps, int) or isinstance(max_steps, bool) or max_steps < 1:
        raise ValueError("max_steps 必须为大于等于 1 的整数")

    if client is None:
        client = get_llm_client()

    sys_prompt = _build_system_prompt(review_result, contract_text, max_steps)
    messages = [
        {'role': 'system', 'content': sys_prompt},
        {'role': 'user', 'content': f"用户法务追问：{question}"},
    ]

    steps: list[ReActStep] = []
    observations: list[str] = []
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_cost = 0.0

    def _accumulate_usage(resp):
        nonlocal total_prompt_tokens, total_completion_tokens, total_cost
        if resp is not None:
            total_prompt_tokens += int(getattr(resp, 'prompt_tokens', 0) or 0)
            total_completion_tokens += int(getattr(resp, 'completion_tokens', 0) or 0)
            total_cost += float(getattr(resp, 'cost_estimate', 0.0) or 0.0)

    # ---------------------------------------------------------------- 受控 ReAct 主循环
    for step_no in range(1, max_steps + 1):
        resp, err = _chat_with_retry(client, messages)
        if err is not None or resp is None:
            fallback_ans = f"服务暂时不可用（模型调用异常：{err}），请稍后重试。"
            return QAResponse(
                answer=fallback_ans,
                citations=_verify_citations([], fallback_ans, observations, review_result, contract_text),
                steps=steps,
                prompt_tokens=total_prompt_tokens,
                completion_tokens=total_completion_tokens,
                cost_estimate=round(total_cost, 6),
            )

        _accumulate_usage(resp)

        try:
            parsed = _parse_json_object(resp.content)
        except Exception:
            # 若模型未按 JSON 格式输出，将其原始文本视为直接 finish 回答
            ans_text = (resp.content or '').strip()
            steps.append(ReActStep(
                step_no=step_no,
                thought='直接给出法务分析结论',
                action='finish',
                action_input={},
                observation='',
            ))
            return QAResponse(
                answer=ans_text,
                citations=_verify_citations([], ans_text, observations, review_result, contract_text),
                steps=steps,
                prompt_tokens=total_prompt_tokens,
                completion_tokens=total_completion_tokens,
                cost_estimate=round(total_cost, 6),
            )

        thought = str(parsed.get('thought') or '').strip()
        action = str(parsed.get('action') or 'finish').strip()
        action_input = parsed.get('action_input')
        if not isinstance(action_input, dict):
            action_input = {}
        answer = str(parsed.get('answer') or '').strip()
        raw_citations = parsed.get('citations') if isinstance(parsed.get('citations'), list) else []

        # 分支 1：模型主动选择 finish 收敛
        if action == 'finish':
            if not answer:
                answer = thought or "已完成分析。"
            steps.append(ReActStep(
                step_no=step_no,
                thought=thought,
                action='finish',
                action_input=action_input,
                observation='',
            ))
            clean_cits = _verify_citations(raw_citations, answer, observations, review_result, contract_text)
            return QAResponse(
                answer=answer,
                citations=clean_cits,
                steps=steps,
                prompt_tokens=total_prompt_tokens,
                completion_tokens=total_completion_tokens,
                cost_estimate=round(total_cost, 6),
            )

        # 分支 2：执行工具调用
        if action in TOOL_SPECS:
            obs = run_tool(action, action_input, tenant_id=tenant_id)
        else:
            obs = f"工具调用失败：未知工具 {action!r}，可用工具为 {list(TOOL_SPECS.keys())}"

        observations.append(obs)
        steps.append(ReActStep(
            step_no=step_no,
            thought=thought,
            action=action,
            action_input=action_input,
            observation=obs,
        ))

        messages.append({'role': 'assistant', 'content': resp.content})
        messages.append({
            'role': 'user',
            'content': (
                f"Observation (步骤 {step_no} 工具 {action} 返回结果)：\n{obs}\n\n"
                "请继续下一步推理，若证据已充分请将 action 设为 \"finish\" 并在 answer 中给出最终解答。"
            ),
        })

    # ---------------------------------------------------------------- 达 max_steps 未 finish：强制收敛调用
    messages.append({
        'role': 'user',
        'content': (
            f"已达到最大工具调用步数上限（max_steps={max_steps}）。"
            "请勿再调用任何工具，立即基于以上全部 Observation 直接输出 action=\"finish\" 的最终 JSON 答案！"
        ),
    })
    final_resp, final_err = _chat_with_retry(client, messages)
    if final_err is None and final_resp is not None:
        _accumulate_usage(final_resp)
        try:
            final_parsed = _parse_json_object(final_resp.content)
            final_ans = str(final_parsed.get('answer') or final_parsed.get('thought') or '').strip()
            final_cits = final_parsed.get('citations') if isinstance(final_parsed.get('citations'), list) else []
            if final_ans:
                return QAResponse(
                    answer=final_ans,
                    citations=_verify_citations(final_cits, final_ans, observations, review_result, contract_text),
                    steps=steps,
                    prompt_tokens=total_prompt_tokens,
                    completion_tokens=total_completion_tokens,
                    cost_estimate=round(total_cost, 6),
                )
        except Exception:
            raw_content = (final_resp.content or '').strip()
            if raw_content:
                return QAResponse(
                    answer=raw_content,
                    citations=_verify_citations([], raw_content, observations, review_result, contract_text),
                    steps=steps,
                    prompt_tokens=total_prompt_tokens,
                    completion_tokens=total_completion_tokens,
                    cost_estimate=round(total_cost, 6),
                )

    # 终极兜底：若强制收敛调用仍未返回有效 answer 或抛错，拼接现有观察摘要返回
    obs_summary = "；".join(o[:120] for o in observations) if observations else "无工具观察记录"
    fallback_answer = f"已达步数上限（{max_steps}步），基于现有观察的有限结论：{obs_summary}"
    return QAResponse(
        answer=fallback_answer,
        citations=_verify_citations([], fallback_answer, observations, review_result, contract_text),
        steps=steps,
        prompt_tokens=total_prompt_tokens,
        completion_tokens=total_completion_tokens,
        cost_estimate=round(total_cost, 6),
    )