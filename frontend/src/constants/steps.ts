import type { CurrentStep, TaskMode } from '@/api/types'

export interface StepDefinition {
  code: CurrentStep
  icon: string
  label: string
  shortLabel: string
  defaultPct: number
}

/**
 * 7 节点完整定义表（对齐 backend/schemas.py CURRENT_STEPS 与 TasksView STEP_LABELS）
 */
export const STEP_DEFINITIONS: Record<CurrentStep, StepDefinition> = {
  PREPROCESS: {
    code: 'PREPROCESS',
    icon: '1',
    label: '1. 公告噪音清洗',
    shortLabel: '公告清洗',
    defaultPct: 14,
  },
  PARSE: {
    code: 'PARSE',
    icon: '2',
    label: '2. 文档解析提取',
    shortLabel: '文档解析',
    defaultPct: 28,
  },
  SPLIT: {
    code: 'SPLIT',
    icon: '3',
    label: '3. 条款结构切分',
    shortLabel: '条款切分',
    defaultPct: 42,
  },
  LLM_EXTRACT: {
    code: 'LLM_EXTRACT',
    icon: '4',
    label: '4. 全局背景提取',
    shortLabel: '全局提取',
    defaultPct: 57,
  },
  RULE_CHECK: {
    code: 'RULE_CHECK',
    icon: '5',
    label: '5. 红线规则审查',
    shortLabel: '红线规则',
    defaultPct: 71,
  },
  LLM_SEMANTIC: {
    code: 'LLM_SEMANTIC',
    icon: '6',
    label: '6. AI 语义深审',
    shortLabel: '语义深审',
    defaultPct: 85,
  },
  REPORT: {
    code: 'REPORT',
    icon: '7',
    label: '7. 生成报告汇总',
    shortLabel: '报告汇总',
    defaultPct: 100,
  },
}

/**
 * LLM 深度模式：7 节点序列
 */
export const LLM_MODE_STEPS: CurrentStep[] = [
  'PREPROCESS',
  'PARSE',
  'SPLIT',
  'LLM_EXTRACT',
  'RULE_CHECK',
  'LLM_SEMANTIC',
  'REPORT',
]

/**
 * 纯规则模式：4 节点序列
 */
export const RULES_MODE_STEPS: CurrentStep[] = ['PARSE', 'SPLIT', 'RULE_CHECK', 'REPORT']

/**
 * 根据任务 mode 返回对应的有序节点元数据列表（自动重排步骤序号 1~4 或 1~7）
 */
export function getStepsForMode(mode: TaskMode): StepDefinition[] {
  const codes = mode === 'llm' ? LLM_MODE_STEPS : RULES_MODE_STEPS
  return codes.map((code, idx) => {
    const base = STEP_DEFINITIONS[code]
    return {
      ...base,
      icon: String(idx + 1),
      label: `${idx + 1}. ${base.shortLabel}`,
      defaultPct: Math.round(((idx + 1) / codes.length) * 100),
    }
  })
}
