/**
 * 后端 Pydantic 契约对应 TypeScript 接口定义（对齐 backend/schemas.py 与 backend/routers/auth.py）
 */

export type UserRole = 'specialist' | 'admin'
export type TaskStatus = 'pending' | 'running' | 'confirming' | 'done' | 'failed'
export type CurrentStep =
  | 'PREPROCESS'
  | 'PARSE'
  | 'SPLIT'
  | 'LLM_EXTRACT'
  | 'RULE_CHECK'
  | 'LLM_SEMANTIC'
  | 'REPORT'
export type StepStatus = 'waiting' | 'running' | 'done' | 'skipped' | 'failed'
export type FindingStatus = 'active' | 'suppressed' | 'confirmed'
export type SeverityLevel = 'high' | 'medium' | 'low'
export type TaskMode = 'rules' | 'llm'

export interface UserInfo {
  username: string
  display_name: string
  role: UserRole
  tenant_id: number
}

export interface LoginResponse {
  token: string
  user: UserInfo
}

export interface MeResponse {
  username: string
  role: UserRole
  tenant_id: number | null
}

export interface TaskProgressMessage {
  task_id: number
  status: TaskStatus
  current_step: CurrentStep
  step_status: StepStatus
  progress: number
  detail: string
  elapsed_sec: number
  error: string | null
}

export interface FindingOut {
  id: number
  task_id: number
  rule_id: string
  rule_name: string
  severity: SeverityLevel
  category?: string | null
  legal_basis?: string | null
  clause_no?: string | null
  quote?: string | null
  message: string
  suggestion?: string | null
  pos: number
  status: FindingStatus
}

export interface TaskOut {
  id: number
  title: string
  file_name: string
  file_path: string
  contract_type?: string | null
  mode: TaskMode
  status: TaskStatus
  current_step?: string | null
  pages?: number | null
  chars?: number | null
  high_count: number
  medium_count: number
  low_count: number
  cost: number
  elapsed_sec?: number | null
  error_msg?: string | null
  tenant_id: number
  creator_id?: number | null
  created_at?: string | null
}

export interface TaskListResponse {
  total: number
  items: TaskOut[]
}

export interface TaskDetailResponse {
  task: TaskOut
  findings: FindingOut[]
}

export interface ReActStepItem {
  step_no: number
  thought: string
  action: string
  action_input: Record<string, unknown>
  observation: string
}

export interface QARequest {
  task_id: number
  question: string
  max_steps?: number
}

export interface QAResponseOut {
  answer: string
  citations: string[]
  steps: ReActStepItem[]
  prompt_tokens: number
  completion_tokens: number
  cost_estimate: number
}

export interface RuleConfigOut {
  tenant_id: number
  penalty_max_pct: number
  deposit_max_pct: number
  payment_max_days: number
  overdue_max_wanfen: number
  our_side?: string | null
  our_city?: string | null
  disabled_rule_ids: string[]
  updated_at?: string | null
}

export interface RuleMetaItem {
  id: string
  name: string
  severity: SeverityLevel
  category: string
}

export interface RulesResponse {
  config: RuleConfigOut
  available_rules: RuleMetaItem[]
}

export interface AuditLogOut {
  id: number
  user_name: string
  role: string
  tenant_id?: number | null
  action: string
  target?: string | null
  detail?: string | null
  created_at?: string | null
}

export interface AuditLogListResponse {
  total: number
  items: AuditLogOut[]
}