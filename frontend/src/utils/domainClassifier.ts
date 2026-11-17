/**
 * T70 四维业务视角归口工具与审查立场/场景标签常量（单一事实源）。
 * 与后端 core/domain_classifier.py 保持一致，兼容历史任务未落库 domain 字段的兜底计算。
 */
import type { BusinessScene, FindingOut, ReviewDomain } from '@/api/types'

export const REVIEW_DOMAINS: readonly ReviewDomain[] = [
  '合规',
  '财务账',
  '技术条款',
  '销售+客户反馈',
]

export const DOMAIN_BADGE_CLASS: Record<ReviewDomain, string> = {
  合规: 'dom-compliance',
  财务账: 'dom-finance',
  技术条款: 'dom-tech',
  '销售+客户反馈': 'dom-sales',
}

export const BUSINESS_SCENE_OPTIONS: ReadonlyArray<{
  value: BusinessScene
  label: string
  hint: string
}> = [
  {
    value: 'general',
    label: '通用合同',
    hint: '自动识别合同特征，兼容标准采购/销售/定制开发合同',
  },
  {
    value: 'software_service',
    label: '软件 / SaaS / MaaS 服务',
    hint: '跳过实体硬件开箱验收误报，并反查误混入的硬件交付条款',
  },
  {
    value: 'hardware_purchase',
    label: '硬件采购 / 设备集成',
    hint: '按硬件设备交付、安装调试与开箱终检口径核验',
  },
]

export function formatBusinessSceneLabel(scene?: string | null): string {
  switch (scene) {
    case 'software_service':
      return '软件 / SaaS·MaaS'
    case 'hardware_purchase':
      return '硬件采购 / 集成'
    case 'general':
    default:
      return '通用场景'
  }
}

const RULE_DOMAIN_MAP: Record<string, ReviewDomain> = {
  missing_data_compliance: '合规',
  missing_confidentiality: '合规',
  missing_dispute: '合规',
  missing_force_majeure: '合规',
  jurisdiction_external: '合规',
  blank_unfilled: '合规',
  penalty_over_limit: '财务账',
  deposit_over_limit: '财务账',
  overdue_rate_high: '财务账',
  payment_days_over: '财务账',
  payment_direction_risk: '财务账',
  amount_mismatch: '财务账',
  price_arithmetic_mismatch: '财务账',
  missing_invoice: '财务账',
  missing_sla: '技术条款',
  ai_model_check: '技术条款',
  hardware_clause_in_software: '技术条款',
  missing_acceptance: '技术条款',
  ip_ownership: '技术条款',
  unilateral_termination: '销售+客户反馈',
  one_side_exemption: '销售+客户反馈',
  auto_renewal: '销售+客户反馈',
  liability_cap_limitation: '销售+客户反馈',
}

const CATEGORY_DOMAIN_MAP: Record<string, ReviewDomain> = {
  合规: '合规',
  数据合规: '合规',
  保密义务: '合规',
  争议解决: '合规',
  风险分配: '合规',
  合同完备性: '合规',
  财务账: '财务账',
  财务结算: '财务账',
  付款条件: '财务账',
  付款与担保: '财务账',
  技术条款: '技术条款',
  服务水平: '技术条款',
  履约验收: '技术条款',
  知识产权: '技术条款',
  内容规范: '技术条款',
  '销售+客户反馈': '销售+客户反馈',
  合同解除: '销售+客户反馈',
  免责条款: '销售+客户反馈',
  合同期限: '销售+客户反馈',
  客户反馈: '销售+客户反馈',
  商务条款: '销售+客户反馈',
}

const DOMAIN_KEYWORDS: Record<ReviewDomain, ReadonlyArray<readonly [string, number]>> = {
  财务账: [
    ['付款', 3], ['回款', 3], ['预付', 3], ['账期', 3], ['结算', 3],
    ['对账', 3], ['发票', 3], ['税率', 3], ['增值税', 3], ['单价', 3],
    ['总价', 3], ['算术', 3], ['金额', 2], ['定金', 3], ['违约金', 3],
    ['滞纳金', 3], ['罚息', 3], ['计息', 3], ['退款', 3], ['充值', 3],
    ['余额', 3], ['调价', 3], ['涨价', 3], ['计费', 3], ['计量', 3],
    ['代理费', 3], ['加盟费', 2], ['价款', 2], ['货款', 2], ['尾款', 2],
  ],
  技术条款: [
    ['sla', 4], ['服务水平', 4], ['可用性', 3], ['响应时间', 3], ['故障恢复', 3],
    ['gpt', 4], ['openai', 4], ['claude', 4], ['gemini', 4], ['deepseek', 3],
    ['glm', 3], ['大模型', 3], ['模型', 3], ['token', 3], ['api', 3],
    ['硬件', 4], ['开箱', 4], ['安装调试', 4], ['货物抵达', 4], ['装箱', 4],
    ['网络安全', 3], ['黑客', 3], ['病毒', 3], ['木马', 3], ['系统记录', 2],
    ['知识产权', 3], ['下线', 2], ['限流', 3], ['算力', 3],
  ],
  '销售+客户反馈': [
    ['解除', 3], ['退订', 3], ['续约', 3], ['顺延', 3], ['免责', 3],
    ['赔偿上限', 3], ['责任上限', 3], ['间接损失', 3], ['商业宣传', 4],
    ['客户名称', 4], ['品牌', 3], ['渠道', 3], ['低价倾销', 3],
    ['暂停服务', 3], ['冻结', 3], ['关停', 3], ['抗辩权', 3],
    ['单方裁量', 3], ['单方解释', 3], ['销售', 3], ['客户', 2],
  ],
  合规: [
    ['数据安全', 4], ['个人信息', 4], ['隐私', 3], ['出境', 4], ['数据合规', 4],
    ['保密', 3], ['商业秘密', 3], ['特许经营', 4], ['管辖', 3], ['法院', 3],
    ['仲裁', 3], ['诉讼', 3], ['争议解决', 3], ['不可抗力', 3], ['空白', 3],
    ['合规', 3], ['资质', 3], ['法律适用', 3],
  ],
}

export function resolveFindingDomain(
  finding: Pick<FindingOut, 'domain' | 'rule_id' | 'category' | 'rule_name' | 'message'>,
): ReviewDomain {
  const explicitDom = (finding.domain || '').trim()
  if ((REVIEW_DOMAINS as readonly string[]).includes(explicitDom)) {
    return explicitDom as ReviewDomain
  }

  const rid = (finding.rule_id || '').trim()
  if (rid in RULE_DOMAIN_MAP) {
    return RULE_DOMAIN_MAP[rid]
  }

  const cat = (finding.category || '').trim()
  if ((REVIEW_DOMAINS as readonly string[]).includes(cat)) {
    return cat as ReviewDomain
  }
  if (cat in CATEGORY_DOMAIN_MAP) {
    return CATEGORY_DOMAIN_MAP[cat]
  }

  const text = `${cat} ${finding.rule_name || ''} ${finding.message || ''}`.toLowerCase()
  let bestDomain: ReviewDomain = '合规'
  let bestScore = 0
  for (const dom of REVIEW_DOMAINS) {
    let score = 0
    for (const [kw, w] of DOMAIN_KEYWORDS[dom]) {
      if (text.includes(kw)) score += w
    }
    if (score > bestScore) {
      bestScore = score
      bestDomain = dom
    }
  }
  return bestDomain
}
