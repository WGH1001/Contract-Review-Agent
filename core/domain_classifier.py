# -*- coding: utf-8 -*-
"""T70 四维业务分类映射器 —— 将规则发现与 AI 语义风险统一归口到四大业务视角。

四大维度（枚举固定，供后端筛选导出与前端 RiskCard 四维过滤共用）：
    1. 合规          （法律合规、数据安全/个保、保密、管辖/争议、不可抗力、完备性）
    2. 财务账        （付款条件与前后方向、违约金/定金/逾期利率、发票结算、金额/价格算术核对、调价计费）
    3. 技术条款      （SLA/服务水平、AI 模型核对与敏感模型、软硬件交付验收不符、网络/安全保障、IP 归属）
    4. 销售+客户反馈 （单方解除/退订、单方免责/责任上限、自动续约、商业宣传/品牌提及、代理/渠道/客户反馈条款）
"""
from __future__ import annotations

REVIEW_DOMAINS: tuple[str, ...] = ('合规', '财务账', '技术条款', '销售+客户反馈')

# 23 条内置规则到四大业务维度的精确归口表（单一事实源）
RULE_DOMAIN_MAP: dict[str, str] = {
    # 合规
    'missing_data_compliance': '合规',
    'missing_confidentiality': '合规',
    'missing_dispute': '合规',
    'missing_force_majeure': '合规',
    'jurisdiction_external': '合规',
    'blank_unfilled': '合规',
    # 财务账
    'penalty_over_limit': '财务账',
    'deposit_over_limit': '财务账',
    'overdue_rate_high': '财务账',
    'payment_days_over': '财务账',
    'payment_direction_risk': '财务账',
    'amount_mismatch': '财务账',
    'price_arithmetic_mismatch': '财务账',
    'missing_invoice': '财务账',
    # 技术条款
    'missing_sla': '技术条款',
    'ai_model_check': '技术条款',
    'hardware_clause_in_software': '技术条款',
    'missing_acceptance': '技术条款',
    'ip_ownership': '技术条款',
    # 销售+客户反馈
    'unilateral_termination': '销售+客户反馈',
    'one_side_exemption': '销售+客户反馈',
    'auto_renewal': '销售+客户反馈',
    'liability_cap_limitation': '销售+客户反馈',
}

# rules.yaml / 自定义规则常用 category 中文名 → 四大维度映射
CATEGORY_DOMAIN_MAP: dict[str, str] = {
    '合规': '合规',
    '数据合规': '合规',
    '保密义务': '合规',
    '争议解决': '合规',
    '风险分配': '合规',
    '合同完备性': '合规',
    '财务账': '财务账',
    '财务结算': '财务账',
    '付款条件': '财务账',
    '付款与担保': '财务账',
    '违约责任': '财务账',
    '技术条款': '技术条款',
    '服务水平': '技术条款',
    '履约验收': '技术条款',
    '知识产权': '技术条款',
    '内容规范': '技术条款',
    '销售+客户反馈': '销售+客户反馈',
    '合同解除': '销售+客户反馈',
    '免责条款': '销售+客户反馈',
    '合同期限': '销售+客户反馈',
    '客户反馈': '销售+客户反馈',
    '商务条款': '销售+客户反馈',
}

_DOMAIN_ALIASES: dict[str, str] = {
    '合规': '合规',
    '法务合规': '合规',
    '财务': '财务账',
    '财务账': '财务账',
    '财务结算': '财务账',
    '技术': '技术条款',
    '技术条款': '技术条款',
    '销售': '销售+客户反馈',
    '客户反馈': '销售+客户反馈',
    '销售反馈': '销售+客户反馈',
    '销售+客户反馈': '销售+客户反馈',
}

_DOMAIN_KEYWORD_WEIGHTS: dict[str, tuple[tuple[str, int], ...]] = {
    '财务账': (
        ('付款', 3), ('回款', 3), ('预付', 3), ('账期', 3), ('结算', 3),
        ('对账', 3), ('发票', 3), ('税率', 3), ('增值税', 3), ('单价', 3),
        ('总价', 3), ('算术', 3), ('金额', 2), ('定金', 3), ('违约金', 3),
        ('滞纳金', 3), ('罚息', 3), ('利息', 2), ('计息', 3), ('退款', 3),
        ('充值', 3), ('余额', 3), ('调价', 3), ('涨价', 3), ('计费', 3),
        ('计量', 3), ('费用', 2), ('代理费', 3), ('加盟费', 2), ('折扣', 2),
        ('手续费', 2), ('价款', 2), ('货款', 2), ('尾款', 2), ('报酬', 2),
    ),
    '技术条款': (
        ('sla', 4), ('服务水平', 4), ('可用性', 3), ('响应时间', 3), ('故障恢复', 3),
        ('gpt', 4), ('openai', 4), ('claude', 4), ('gemini', 4), ('deepseek', 3),
        ('glm', 3), ('大模型', 3), ('模型', 3), ('token', 3), ('api', 3),
        ('硬件', 4), ('开箱', 4), ('安装调试', 4), ('货物抵达', 4), ('装箱', 4),
        ('软硬件', 4), ('交付', 2), ('验收', 2), ('网络安全', 3), ('黑客', 3),
        ('病毒', 3), ('木马', 3), ('安全保障', 2), ('系统记录', 2), ('知识产权', 3),
        ('商标', 2), ('专利', 2), ('著作权', 2), ('源码', 3), ('算法', 3),
        ('下线', 2), ('限流', 3), ('算力', 3), ('平台服务', 2),
    ),
    '销售+客户反馈': (
        ('解除', 3), ('退订', 3), ('终止', 2), ('续约', 3), ('顺延', 3),
        ('免责', 3), ('赔偿上限', 3), ('责任上限', 3), ('间接损失', 3), ('赔偿', 2),
        ('商业宣传', 4), ('客户名称', 4), ('品牌', 3), ('案例', 3), ('代理', 2),
        ('渠道', 3), ('排他', 3), ('低价倾销', 3), ('暂停服务', 3), ('冻结', 3),
        ('关停', 3), ('抗辩权', 3), ('单方裁量', 3), ('单方解释', 3), ('申辩', 3),
        ('销售', 3), ('客户', 2), ('过渡期', 2), ('退还', 2),
    ),
    '合规': (
        ('数据安全', 4), ('个人信息', 4), ('隐私', 3), ('出境', 4), ('数据合规', 4),
        ('保密', 3), ('商业秘密', 3), ('特许经营', 4), ('管辖', 3), ('法院', 3),
        ('仲裁', 3), ('诉讼', 3), ('争议解决', 3), ('不可抗力', 3), ('空白', 3),
        ('签章', 3), ('签字', 3), ('合规', 3), ('资质', 3), ('许可', 2),
        ('违法', 3), ('行政处罚', 3), ('法定', 2), ('法律适用', 3),
    ),
}


def normalize_domain(raw: str | None) -> str | None:
    """将用户输入/LLM 输出的分类名规范化到四大标准维度之一；无法精确匹配返 None。"""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned in REVIEW_DOMAINS:
        return cleaned
    if cleaned in _DOMAIN_ALIASES:
        return _DOMAIN_ALIASES[cleaned]
    for d in REVIEW_DOMAINS:
        if d in cleaned:
            return d
    return None


def classify_finding_domain(
    rule_id: str | None = '',
    category: str | None = '',
    rule_name: str | None = '',
    message: str | None = '',
) -> str:
    """将任意 Finding 确定性地归口到 '合规' | '财务账' | '技术条款' | '销售+客户反馈'。"""
    rid = (rule_id or '').strip()
    if rid in RULE_DOMAIN_MAP:
        return RULE_DOMAIN_MAP[rid]

    cat = (category or '').strip()
    # 1. category 已经是标准维度或含标准维度别名
    explicit = normalize_domain(cat)
    if explicit:
        return explicit

    # 2. 若 rule_id/category 是内置细分分类
    if cat in CATEGORY_DOMAIN_MAP and cat != '违约责任':
        return CATEGORY_DOMAIN_MAP[cat]

    # 3. 文本关键词加权打分（兼顾 llm_semantic、custom_ 规则及违约责任细分）
    haystack = f"{cat} {rule_name or ''} {message or ''}".lower()
    scores = {d: 0 for d in REVIEW_DOMAINS}
    for domain, pairs in _DOMAIN_KEYWORD_WEIGHTS.items():
        for kw, w in pairs:
            if kw in haystack:
                scores[domain] += w

    # 若 category 为 '违约责任' 但正文更偏向金额/违约金比例/利率则入财务账，否则偏向销售+客户反馈（赔偿上限等）
    best_domain = max(REVIEW_DOMAINS, key=lambda d: scores[d])
    if scores[best_domain] > 0:
        return best_domain

    if cat in CATEGORY_DOMAIN_MAP:
        return CATEGORY_DOMAIN_MAP[cat]

    return '合规'
