# -*- coding: utf-8 -*-
"""T16 · Agent 四大标准工具封装（供 core/react_agent.py 受控 ReAct 循环调用）。

模块定位（V2.0 混合智能体编排层 ③，HANDOVER_V2.md 第二节）：
    ReAct 引擎的 Tool 层。每个工具 = 一个"名称 + 说明书 + 参数 schema +
    可执行函数"，统一经 run_tool 分发。全部工具 100% 确定性、离线、零 LLM
    依赖——LLM 只负责"决定何时用哪个工具、怎么解读 Observation"。

    Tool 1 [search_statutes]  法规检索   → 委托 core/rag.py（T15 已交付）
    Tool 2 [diff_template]    模板比对   → 委托 core/rag.py（T15 已交付）
    Tool 3 [calc_exposure]    敞口计算器 → 本模块自实现（纯算术沙盒）
    Tool 4 [query_memory]     记忆检索   → 委托 core/feedback.py（V1.0 能力，
                                            tenant_id 参数先行占位，T18 为
                                            feedback 扩展 tenant_id 后透传，
                                            T19 台账库就绪后再扩展历史判例）

设计红线：
    ★ 所有工具返回 str（Observation 文本：结构化 + 人话，供 LLM 直接消费），
      绝不返回裸 dict/list。
    ★ 工具内部异常一律捕获并转为"工具调用失败：{原因}"Observation 文本返回
      （ReAct 循环不中断，LLM 可换工具或直接回答）——仅参数类型非法这类
      编程性错误向上抛。
    ★ 确定性：同输入同输出；不 print、不落盘、不联网。
    ★ 依赖白名单 = 标准库 + requirements.txt；复用 T15/V1.0 既有模块，
      禁止重复实现检索与比对逻辑。
"""
import os

from core.feedback import load_feedback
from core.rag import diff_with_template, search_statutes

_MAX_OBS_LEN = 800

# 工具注册表：名称 -> 说明书（供 react_agent 渲染进系统提示词）。
# 每项含 'description'（一句话能力描述）与 'params'（参数名->参数说明 dict）。
TOOL_SPECS = {
    'search_statutes': {
        'description': '检索《民法典》合同编及最高法司法解释原文条文，获取权威法律依据。',
        'params': {
            'query': 'str（必填）：自然语言检索词，如"违约金过高调减"、"定金上限"',
            'top_k': 'int（可选，默认3）：返回最相关条文数量上限',
        },
    },
    'diff_template': {
        'description': '将待审合同条款与我方标准合同模板（采购/销售/NDA）进行比对，识别缺失或偏离的保护点。',
        'params': {
            'contract_type': 'str（必填）：合同类型，如 "采购" | "销售" | "NDA" | "租赁" 等——知识库管理员上传的自定义类型模板同样支持比对',
            'clause_text': 'str（必填）：待比对的合同条款原文文本',
        },
    },
    'calc_exposure': {
        'description': '确定性财务敞口计算器：精确计算违约金敞口、逾期利息、账期资金占用成本与年化逾期成本率。',
        'params': {
            'contract_amount': 'float（必填）：合同总金额（元，>0）',
            'penalty_pct': 'float（可选）：违约金比例（百分数，如 20 表示 20%）',
            'overdue_rate_wanfen': 'float（可选）：逾期日利率（万分之几，如 5 表示万分之五）',
            'overdue_days': 'int（可选）：逾期天数',
            'payment_days': 'int（可选）：付款账期天数（用于计算资金占用成本）',
            'annual_capital_cost_pct': 'float（可选，默认8.0）：年化资金成本率（百分数）',
        },
    },
    'query_memory': {
        'description': '检索本部门/租户的历史误报反馈记忆库，查看特定规则或条款是否曾被标记为误报或确认。',
        'params': {
            'rule_id': 'str（可选）：按规则 ID 精确过滤，如 "penalty_over_limit"',
            'keyword': 'str（可选）：按关键词模糊匹配历史条款摘录文本',
        },
    },
}


def _truncate_obs(text: str, max_len: int = _MAX_OBS_LEN) -> str:
    """将 Observation 文本控制在 ~800 字内，超长截断并注明。"""
    if len(text) <= max_len:
        return text
    suffix = '…（内容超长已截断）'
    return text[: max_len - len(suffix)] + suffix


def run_tool(tool_name: str, tool_input: dict, tenant_id: str = 'default') -> str:
    """ReAct 工具统一分发入口。

    参数:
        tool_name: 工具名，必须为 'search_statutes' | 'diff_template' |
                   'calc_exposure' | 'query_memory' 之一。
        tool_input: 工具参数字典（键见各工具函数签名；多余键忽略，
                    必需键缺失时返回失败 Observation）。
        tenant_id: 租户标识，透传给 query_memory（默认 'default'）。

    返回:
        Observation 文本 str：
        - 成功：工具结果的结构化人话描述（含关键数据/条文号/偏差清单/
          计算式明细等，长度控制在 ~800 字内，超长截断并注明）；
        - 工具内部失败：'工具调用失败：{人话原因}'（不抛异常，ReAct 继续）。

    异常:
        tool_name 未知 → ValueError（编程性错误，向上抛）；
        tool_input 非 dict → TypeError。
    """
    if not isinstance(tool_name, str) or tool_name not in TOOL_SPECS:
        raise ValueError(f"未知工具名称: {tool_name!r}，可选工具为 {list(TOOL_SPECS.keys())}")
    if not isinstance(tool_input, dict):
        raise TypeError("tool_input 必须为 dict 类型")

    try:
        if tool_name == 'search_statutes':
            if 'query' not in tool_input or tool_input.get('query') is None:
                return '工具调用失败：search_statutes 缺少必填参数 query'
            top_k = tool_input.get('top_k', 3)
            if top_k is None:
                top_k = 3
            return tool_search_statutes(query=tool_input['query'], top_k=int(top_k))

        if tool_name == 'diff_template':
            if 'contract_type' not in tool_input or tool_input.get('contract_type') is None:
                return '工具调用失败：diff_template 缺少必填参数 contract_type'
            if 'clause_text' not in tool_input or tool_input.get('clause_text') is None:
                return '工具调用失败：diff_template 缺少必填参数 clause_text'
            return tool_diff_template(
                contract_type=tool_input['contract_type'],
                clause_text=tool_input['clause_text'],
            )

        if tool_name == 'calc_exposure':
            if 'contract_amount' not in tool_input or tool_input.get('contract_amount') is None:
                return '工具调用失败：calc_exposure 缺少必填参数 contract_amount'
            return tool_calc_exposure(
                contract_amount=tool_input['contract_amount'],
                penalty_pct=tool_input.get('penalty_pct'),
                overdue_rate_wanfen=tool_input.get('overdue_rate_wanfen'),
                overdue_days=tool_input.get('overdue_days'),
                payment_days=tool_input.get('payment_days'),
                annual_capital_cost_pct=tool_input.get('annual_capital_cost_pct', 8.0),
            )

        if tool_name == 'query_memory':
            eff_tenant = tool_input.get('tenant_id') or tenant_id or 'default'
            return tool_query_memory(
                rule_id=tool_input.get('rule_id'),
                keyword=tool_input.get('keyword'),
                tenant_id=eff_tenant,
                db_path=tool_input.get('db_path'),
            )
    except Exception as e:
        return f"工具调用失败：{e}"

    return f"工具调用失败：未能执行 {tool_name}"


def tool_search_statutes(query: str, top_k: int = 3) -> str:
    """Tool 1 · 法规检索：包装 core.rag.search_statutes。

    Observation 格式：逐条列出 [法规名 第X条·主旨] + 条文全文，
    并注明检索式与命中条数；无命中时明确说明'未检索到相关法条'。
    """
    try:
        hits = search_statutes(query=query, top_k=top_k)
    except Exception as e:
        return f"工具调用失败：{e}"

    if not hits:
        return f"法规检索（检索词：{query!r}）：未检索到相关法条。"

    lines = [f"法规检索结果（检索词：{query!r}，共命中 {len(hits)} 条）："]
    for idx, h in enumerate(hits, 1):
        lines.append(
            f"{idx}. [{h['law']} {h['article']}·{h['title']}]（相关度 {h['score']}）：{h['content']}"
        )
    return _truncate_obs("\n".join(lines))


def tool_diff_template(contract_type: str, clause_text: str) -> str:
    """Tool 2 · 模板比对：包装 core.rag.diff_with_template。

    Observation 格式：命中模板条款标题 + 相似度 + 逐条偏差清单 +
    risk_hint；无模板/未知类型时原样传达降级提示。
    """
    try:
        res = diff_with_template(contract_type=contract_type, clause_text=clause_text)
    except Exception as e:
        return f"工具调用失败：{e}"

    matched = res.get('matched_template_clause', '')
    sim = res.get('similarity', 0.0)
    devs = res.get('deviations', [])
    hint = res.get('risk_hint', '')

    if not matched:
        return f"标准模板比对（类型：{contract_type}）：{hint}"

    title_line = matched.splitlines()[0] if matched.splitlines() else matched[:40]
    dev_str = "；".join(f"({i}) {d}" for i, d in enumerate(devs, 1)) if devs else "无显著保护点偏差"
    obs = (
        f"标准模板比对结果（合同类型：{contract_type}）：\n"
        f"- 命中模板条款：{title_line}\n"
        f"- 条款文本相似度：{sim:.2f}\n"
        f"- 检出偏差清单：{dev_str}\n"
        f"- 风险提示：{hint}\n"
        f"- 模板标准原文参考：{matched}"
    )
    return _truncate_obs(obs)


def tool_calc_exposure(contract_amount: float, penalty_pct: float = None,
                       overdue_rate_wanfen: float = None, overdue_days: int = None,
                       payment_days: int = None,
                       annual_capital_cost_pct: float = 8.0) -> str:
    """Tool 3 · 违约敞口确定性沙盒计算器（纯算术，零 LLM）。

    计算口径（写死，不得漂移）:
        违约金敞口     = contract_amount × penalty_pct / 100
        逾期利息       = contract_amount × overdue_rate_wanfen / 10000 × overdue_days
        账期资金占用成本 = contract_amount × annual_capital_cost_pct / 100
                         × payment_days / 365
        年化逾期成本率 = overdue_rate_wanfen / 10000 × 365（换算为年化百分比）
    """
    try:
        amt = float(contract_amount)
    except (TypeError, ValueError):
        return "工具调用失败：contract_amount 必须为有效数值"

    if amt <= 0:
        return "工具调用失败：contract_amount（合同总金额）必须大于 0"

    has_penalty = penalty_pct is not None
    has_overdue_rate = overdue_rate_wanfen is not None
    has_overdue_days = overdue_days is not None
    has_payment = payment_days is not None

    if not any([has_penalty, has_overdue_rate, has_payment]):
        return (
            "敞口计算提示：除合同总金额（contract_amount）外，请至少提供 "
            "penalty_pct（违约金比例）、overdue_rate_wanfen（逾期日利率万分比）或 "
            "payment_days（账期天数）中的一项以执行测算。"
        )

    details = [f"财务敞口测算明细（基准合同总金额：{amt:,.2f} 元）："]
    summary_parts = []
    total_direct_exposure = 0.0

    if has_penalty:
        p_pct = float(penalty_pct)
        penalty_val = amt * p_pct / 100.0
        total_direct_exposure += penalty_val
        details.append(
            f"- 违约金敞口：{amt:g} × {p_pct:g}% = {penalty_val:,.2f} 元（即 {penalty_val / 10000.0:g} 万元）"
        )
        summary_parts.append(f"违约金 {penalty_val:,.2f} 元")

    if has_overdue_rate:
        wan = float(overdue_rate_wanfen)
        annual_overdue_rate = wan / 10000.0 * 365.0
        annual_overdue_pct = annual_overdue_rate * 100.0
        details.append(
            f"- 年化逾期成本率：{wan:g} / 10000 × 365 = {annual_overdue_rate:.4f}（折合年化 {annual_overdue_pct:.2f}%）"
        )
        if has_overdue_days:
            o_days = int(overdue_days)
            overdue_interest = amt * wan / 10000.0 * o_days
            total_direct_exposure += overdue_interest
            details.append(
                f"- 逾期利息（{o_days}日）：{amt:g} × {wan:g}/10000 × {o_days} = {overdue_interest:,.2f} 元"
            )
            summary_parts.append(f"逾期 {o_days} 日利息 {overdue_interest:,.2f} 元")

    if has_payment:
        p_days = int(payment_days)
        cap_pct = 8.0 if annual_capital_cost_pct is None else float(annual_capital_cost_pct)
        capital_cost = amt * cap_pct / 100.0 * p_days / 365.0
        details.append(
            f"- 账期资金占用成本（{p_days}日，按年化 {cap_pct:g}%）："
            f"{amt:g} × {cap_pct:g}% × {p_days} / 365 = {capital_cost:,.2f} 元"
        )
        summary_parts.append(f"账期 {p_days} 日资金占用成本 {capital_cost:,.2f} 元")

    if total_direct_exposure > 0:
        details.append(
            f"汇总结论：综合测算（{' + '.join(summary_parts)}），直接违约/逾期赔付合计敞口约 {total_direct_exposure:,.2f} 元。"
        )
    else:
        details.append(f"汇总结论：{'；'.join(summary_parts)}。")

    return _truncate_obs("\n".join(details))


def tool_query_memory(rule_id: str = None, keyword: str = None,
                      tenant_id: str = 'default', db_path: str = None) -> str:
    """Tool 4 · 部门误报记忆检索：包装 core/feedback.py（V1.0 能力）。"""
    eff_tenant = tenant_id or 'default'
    try:
        if db_path is not None and not os.path.exists(db_path):
            return f"部门误报记忆检索（租户/部门：{eff_tenant}）：当前无历史误报记忆。"
        records = load_feedback(db_path=db_path) if db_path else load_feedback()
    except Exception:
        return f"部门误报记忆检索（租户/部门：{eff_tenant}）：当前无历史误报记忆。"

    if not records:
        return f"部门误报记忆检索（租户/部门：{eff_tenant}）：当前无历史误报记忆。"

    filtered = []
    for r in records:
        if rule_id and r.get('rule_id') != rule_id:
            continue
        if keyword and keyword not in (r.get('clause_text') or ''):
            continue
        filtered.append(r)

    if not filtered:
        return (
            f"部门误报记忆检索（租户/部门：{eff_tenant}）：该部门共 {len(records)} 条记忆，"
            f"但当前无匹配条件（rule_id={rule_id!r}, keyword={keyword!r}）的历史误报记忆。"
        )

    fp_count = sum(1 for r in filtered if r.get('action') == 'false_positive')
    lines = [
        f"部门误报记忆检索结果（租户/部门：{eff_tenant}，该部门共 {len(filtered)} 条匹配记录，其中误报记忆 {fp_count} 条）："
    ]
    for idx, r in enumerate(filtered[:10], 1):
        snippet = (r.get('clause_text') or '').strip().replace('\n', ' ')
        if len(snippet) > 60:
            snippet = snippet[:60] + '…'
        lines.append(
            f"{idx}. 规则ID={r.get('rule_id')} | 动作={r.get('action')} | "
            f"时间={r.get('created_at', '未知')} | 条款摘录：「{snippet}」"
        )
    return _truncate_obs("\n".join(lines))