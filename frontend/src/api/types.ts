/**
 * 后端 Pydantic 契约与路由返回结构对应的 TypeScript 接口定义
 * 对齐 backend/schemas.py 与 backend/routers/dashboard.py
 */

export type UserRole = 'specialist' | 'dept_admin' | 'admin'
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
export type BusinessScene = 'general' | 'software_service' | 'hardware_purchase'
export type OurSideRole = '' | '甲方' | '乙方' | '居间'
export type ReviewDomain = '合规' | '财务账' | '技术条款' | '销售+客户反馈'
export type FeedbackAction = 'false_positive' | 'confirmed' | 'reset'

export interface StanceParsedInfo {
  resolved?: boolean
  our_party_role?: string
  company_name?: string
  role_desc?: string
  stance_source?: string
  basis_note?: string
  confirmed?: boolean
}

export interface ResolveStanceResponse {
  resolved: boolean
  our_party_role: string
  company_name: string
  role_desc: string
  stance_source: string
  basis_note: string
  parties: Record<string, string>
}

export interface UserInfo {
  id?: number
  username: string
  display_name: string
  role: UserRole
  tenant_id: number
  tenant_name?: string
  /** T42 / T47 首次登录未设置密码标记（true 表示数据库 password_hash 为空） */
  must_change_password?: boolean
}

export interface LoginResponse {
  token: string
  user: UserInfo
  /** T42 / T47 首次登录未设置密码标记 */
  must_change_password?: boolean
}

export interface MeResponse {
  id?: number | null
  username: string
  display_name?: string
  role: UserRole
  tenant_id: number | null
  tenant_name?: string
}

/** T42 / T47 POST /api/auth/password 请求体 */
export interface ChangePasswordRequest {
  new_password: string
  old_password?: string
}

/** T42 / T47 POST /api/auth/password 响应体 */
export interface ChangePasswordResponse {
  status: string
  username: string
  must_change_password: boolean
  token?: string
}

export interface TenantOption {
  id: number
  code: string
  name: string
  label: string
}

export interface TenantOut {
  id: number
  code: string
  name: string
  is_active: boolean
  user_count: number
  created_at?: string | null
  updated_at?: string | null
}

export interface TenantCreatePayload {
  name: string
  code?: string
}

export interface TenantUpdatePayload {
  name?: string
  is_active?: boolean
}

export interface AdminUserOut {
  id: number
  username: string
  display_name: string
  role: UserRole
  tenant_id: number
  tenant_name: string
  is_active: boolean
  last_login_at?: string | null
  created_at?: string | null
}

export interface AdminUserCreatePayload {
  username: string
  display_name: string
  password: string
  role: UserRole
  tenant_id: number
}

export interface AdminUserUpdatePayload {
  display_name?: string
  role?: UserRole
  tenant_id?: number
  is_active?: boolean
}

export interface AdminUserResetPasswordPayload {
  new_password: string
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
  domain?: ReviewDomain | string | null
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
  our_side?: string | null
  business_scene?: BusinessScene | string | null
  stance_input?: string | null
  stance_parsed?: StanceParsedInfo | null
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
  /** T80 合同主任务与多版本兼容可选字段 */
  project_id?: number | null
  version_no?: number
  version_label?: string | null
  version_note?: string | null
  is_final?: boolean
  customer_name?: string | null
  sales_owner?: string | null
  signer_name?: string | null
}

export interface TaskListResponse {
  total: number
  items: TaskOut[]
}

export interface TaskDetailResponse {
  task: TaskOut
  findings: FindingOut[]
}

export interface TenantBreakdownItem {
  tenant_id: number
  name: string
  tasks: number
  cost: number
}

export interface DashboardEfficiency {
  agent_avg_sec_per_page: number
  manual_review_min_per_page: number
  saved_minutes: number
}

export interface DashboardStats {
  total_tasks: number
  done_tasks: number
  failed_tasks: number
  running_tasks: number
  pending_tasks: number
  total_cost: number
  avg_elapsed_sec: number
  total_pages: number
  high_count: number
  medium_count: number
  low_count: number
  active_findings: number
  suppressed_findings: number
  confirmed_findings: number
  tenant_breakdown: TenantBreakdownItem[]
  efficiency: DashboardEfficiency
}

export interface ReActStepItem {
  step_no: number
  thought: string
  action: string
  action_input: Record<string, unknown>
  observation: string
}

export interface QAHistoryMessage {
  role: 'user' | 'assistant'
  content: string
}

/** T85 存入会话历史（qa_sessions）的附件轻量元信息（不含原文 text，防会话 JSON 膨胀） */
export interface QaAttachmentMeta {
  file_name: string
  char_count: number
  original_char_count?: number
  truncated?: boolean
}

/** T85 POST /api/qa/attachments/extract 返回结果及 QARequest 携带项 */
export interface QaAttachmentExtractOut extends QaAttachmentMeta {
  text: string
  truncated: boolean
}

export interface QARequest {
  task_id: number
  question: string
  max_steps?: number
  /** v2.0.6 思考档位：联动输出预算（low 4000 / high 6000 / max 12000）与答案字数口径
   * （上游 glm-5.3-flash 合法值实测仅 low/high/max，无 medium） */
  reasoning_effort?: 'low' | 'high' | 'max'
  /** T82 可选多轮对话历史（最近 6 轮 / 12 条，由后端与内核二次裁剪净化） */
  history?: QAHistoryMessage[]
  /** T85 可选补充参考附件（最多 2 件，单件 <=4000 字，总计 <=6000 字） */
  attachments?: QaAttachmentExtractOut[]
}

export interface QAResponseOut {
  answer: string
  citations: string[]
  steps: ReActStepItem[]
  suggestions?: string[]
  prompt_tokens: number
  completion_tokens: number
  cost_estimate: number
}

/**
 * 前端多轮问答消息对象（T26 QaDrawer 与 T27 QaChatView 共用，T44 持久化，T45 含 suggestions）
 */
export interface QaMessage {
  id?: string | number
  role: 'user' | 'assistant'
  text: string
  citations?: string[]
  steps?: ReActStepItem[]
  /** T45 AI 追问推荐（最多 3 条、每条 <= 20 字，随会话一并存档） */
  suggestions?: string[]
  /** T85 随该轮提问附带的补充附件元信息（仅元信息，不存原文） */
  attachments?: QaAttachmentMeta[]
  cost?: number
  elapsedSec?: number
  promptTokens?: number
  completionTokens?: number
  loading?: boolean
  streaming?: boolean
  isError?: boolean
}

/**
 * 左侧原文窗格条款分块结构（供 ClauseViewer 渲染）
 */
export interface ClauseBlock {
  clause_no: string
  title: string
  text: string
}

/** T48 / T61 自定义规则模式：keyword（确定性关键词/必备项）| nl（AI 自然语言语义红线）| numeric（数值阈值比对） */
export type CustomRuleMode = 'keyword' | 'nl' | 'numeric'
export type CustomKeywordLogic = 'contains_any' | 'missing_all'
export type CustomExtractTemplate = 'percent' | 'amount' | 'days' | 'custom'
export type CustomNumericOperator = 'gt' | 'lt' | 'gte' | 'lte'

/** T48 / T61 单条部门自定义红线规则 */
export interface CustomRuleItem {
  id: string
  name: string
  mode: CustomRuleMode
  severity: SeverityLevel
  category?: string
  enabled: boolean
  logic?: CustomKeywordLogic
  keywords?: string[]
  instruction?: string
  extract_template?: CustomExtractTemplate
  extract_pattern?: string
  operator?: CustomNumericOperator
  threshold?: number
  unit?: string
  message?: string
  suggestion?: string
  legal_basis?: string
}

export interface RuleConfigOut {
  tenant_id: number
  penalty_max_pct: number
  deposit_max_pct: number
  payment_max_days: number
  overdue_max_wanfen: number
  our_side?: string | null
  our_company?: string | null
  our_city?: string | null
  disabled_rule_ids: string[]
  /** T48 / T61 部门自定义红线规则列表（关键词 / 数值 / AI 语义均不限条数） */
  custom_rules?: CustomRuleItem[]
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

export interface QaSessionMeta {
  id: number
  task_id: number
  tenant_id: number
  username: string
  title: string
  message_count: number
  created_at: string | null
  updated_at: string | null
}

export interface QaSessionDetail extends QaSessionMeta {
  messages: QaMessage[]
}

/** T49/T51/T52/T63/T64 法规条文与标准模板知识库热管理类型定义 */
export type StatuteSortBy = 'created_at' | 'updated_at' | 'law' | 'title'
export type StatuteSortOrder = 'asc' | 'desc'

export interface StatuteItem {
  law: string
  article: string
  title: string
  keywords: string[]
  content: string
  created_at?: string | null
  updated_at?: string | null
}

export interface StatuteUpdateRequest extends StatuteItem {
  target_law?: string
  target_article?: string
}

export interface StatutesListResponse {
  meta: {
    version?: string
    source?: string
    count?: number
    description?: string
    updated_at?: string
  }
  total: number
  items: StatuteItem[]
  available_laws: string[]
}

export interface StatuteMutationResponse {
  status: string
  message: string
  entry?: StatuteItem
  verify_status?: StatuteVerifyStatus
  verify_message?: string
}

export interface StatuteBatchImportRequest {
  mode: 'append' | 'replace'
  articles: StatuteItem[]
}

export interface StatuteBatchImportResponse {
  status: string
  imported_count: number
  total_count: number
}

/** T63 法条真伪核验状态枚举 */
export type StatuteVerifyStatus =
  | 'verified'
  | 'tampered'
  | 'mismatched_article'
  | 'not_found'
  | 'unverifiable'

/** T63 官方原文与输入文本的逐处差异片段 */
export interface StatuteContentDiffItem {
  op: string
  official: string
  input: string
  expected?: string
  actual?: string
  context_official?: string
  context_input?: string
  detail: string
}

/** T63 单条法条真伪与格式核验结果 */
export interface StatuteVerifyResult {
  verify_status: StatuteVerifyStatus
  conflict: boolean
  format_valid: boolean
  format_errors: string[]
  similarity: number
  matched_article: string | null
  official_content: string | null
  diffs: StatuteContentDiffItem[]
  verify_message: string
}

/** T63 AI 智能拆解候选法条项（含真伪核验与查重结果） */
export interface StatuteParseCandidateItem extends StatuteItem {
  verify_status: StatuteVerifyStatus
  conflict: boolean
  format_valid: boolean
  format_errors: string[]
  similarity: number
  matched_article: string | null
  official_content: string | null
  diffs: StatuteContentDiffItem[]
  verify_message: string
}

/** T63 POST /api/knowledge/statutes/parse 请求体 */
export interface StatuteParseRequest {
  raw_text: string
  law_hint?: string
}

/** T63 POST /api/knowledge/statutes/parse 响应体 */
export interface StatuteParseResponse {
  status: string
  total: number
  items: StatuteParseCandidateItem[]
  candidates?: StatuteParseCandidateItem[]
}

/** T63 POST /api/knowledge/statutes/verify 请求体 */
export interface StatuteVerifyRequest {
  law: string
  article: string
  content: string
}

/** T64 权威法条同步新增条目 */
export interface LawSyncAddedItem {
  law: string
  article: string
  title: string
  content: string
}

/** T64 权威法条同步修订条目（保留修订前后原文痕迹） */
export interface LawSyncUpdatedItem {
  law: string
  article: string
  title: string
  old_content: string
  new_content: string
}

/** T64 权威法条同步失败条目 */
export interface LawSyncFailedItem {
  law: string
  query?: string
  error: string
}

/** T64 POST /api/knowledge/sync 与 GET /api/knowledge/sync/last 响应契约 */
export interface LawSyncResult {
  has_record?: boolean
  status: 'ok' | 'partial' | 'failed' | 'never' | string
  mode: 'online' | 'offline_package' | string | null
  synced_at: string | null
  synced_laws: string[]
  official_files_updated: string[]
  added_count: number
  updated_count: number
  unchanged_count: number
  total_count: number
  added_items: LawSyncAddedItem[]
  updated_items: LawSyncUpdatedItem[]
  failed_laws: LawSyncFailedItem[]
  message: string
}

/** T64 官方底表离线包单部法规结构 */
export interface LawSyncPackageLawItem {
  law: string
  slug?: string
  official_file?: string
  articles: Array<{
    article: string
    content: string
    title?: string
    keywords?: string[]
  }>
}

/** T64 GET /api/knowledge/sync/export-package 响应契约 */
export interface LawSyncExportPackage {
  package_version: string
  exported_at: string
  total_laws: number
  total_articles: number
  laws: LawSyncPackageLawItem[]
}

export interface TemplateMetaItem {
  type: string
  name: string
  filename: string
  exists: boolean
  size_bytes: number
  updated_at: string | null
  /** T52 是否为系统内置标准模板（内置 3 套：采购/销售/NDA 不可删除） */
  is_builtin: boolean
}

export interface TemplatesListResponse {
  items: TemplateMetaItem[]
}

export interface TemplateDetailResponse {
  type: string
  filename: string
  content: string
  updated_at: string | null
  is_builtin?: boolean
}

/** T52 POST /api/knowledge/templates/upload 响应体 */
export interface TemplateUploadResponse {
  status: string
  message: string
  type: string
  name: string
  filename: string
  is_builtin: boolean
  clause_count: number
  char_count: number
  total_chars: number
  preview_clauses: string[]
}

// ---------------------------------------------------------------------------
// T57 双版本合同比对审查与谈判轮次防暗改引擎类型定义
// ---------------------------------------------------------------------------

export type ClauseDiffType =
  | 'unchanged'
  | 'renumbered'
  | 'modified'
  | 'split'
  | 'merged'
  | 'added'
  | 'deleted'

export interface DiffOpItem {
  op: 'equal' | 'delete' | 'insert' | string
  text: string
}

export interface ClauseDiffItem {
  item_id: number
  diff_type: ClauseDiffType
  v1_clause_no: string | null
  v2_clause_no: string | null
  v1_title: string
  v2_title: string
  v1_text: string
  v2_text: string
  v1_indices: string[]
  v2_indices: string[]
  similarity: number
  diff_ops: DiffOpItem[]
  is_critical_change: boolean
  critical_tags: string[]
}

export interface DiffSummaryOut {
  total_v1_clauses: number
  total_v2_clauses: number
  total_items: number
  overall_similarity: number
  unchanged_count: number
  renumbered_count: number
  modified_count: number
  split_count: number
  merged_count: number
  added_count: number
  deleted_count: number
  critical_change_count: number
}

export interface RiskDeltaItemOut {
  status: 'resolved' | 'persisted' | 'new' | string
  rule_id: string
  rule_name: string
  risk_level: string
  v1_clause_no: string | null
  v2_clause_no: string | null
  quote: string
  reason: string
  suggestion: string
}

export interface RiskDeltaOut {
  resolved_count: number
  persisted_count: number
  new_count: number
  resolved: RiskDeltaItemOut[]
  persisted: RiskDeltaItemOut[]
  new: RiskDeltaItemOut[]
}

export interface ContractDiffResponse {
  base_label: string
  target_label: string
  summary: DiffSummaryOut
  items: ClauseDiffItem[]
  risk_delta: RiskDeltaOut | null
  /** T83：自动落库的比对历史记录 ID */
  record_id?: number | null
}

export interface DiffAssessItemInput {
  item_id: number
  diff_type: string
  v1_clause_no?: string | null
  v2_clause_no?: string | null
  v1_text: string
  v2_text: string
  critical_tags: string[]
}

export interface DiffAssessRequest {
  changed_items: DiffAssessItemInput[]
  contract_type?: string
  our_side?: string
  /** T83：可选关联比对历史记录 ID，传入后按 item_id 合并回写 AI 评估结论 */
  record_id?: number
}

export interface DiffAssessResultItem {
  item_id: number
  clause_label: string
  rating: 'favorable' | 'neutral' | 'trap' | string
  analysis: string
  counter_proposal: string
}

export interface DiffAssessResponse {
  assessments: DiffAssessResultItem[]
}

export interface DiffRecordSummaryOut {
  id: number
  title: string
  base_label: string
  target_label: string
  base_task_id?: number | null
  target_task_id?: number | null
  tenant_id?: number | null
  creator_name?: string | null
  overall_similarity: number
  modified_count: number
  critical_change_count: number
  renumbered_count: number
  run_rule_check: boolean
  assessed_count: number
  assess_model_tier?: string | null
  assess_cost?: number | null
  assessed_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface DiffRecordListResponse {
  total: number
  page: number
  page_size: number
  items: DiffRecordSummaryOut[]
}

export interface DiffRecordDetailOut extends DiffRecordSummaryOut {
  result: ContractDiffResponse
  assessments: DiffAssessResultItem[]
}

// ── T60 用户级模型页面配置契约 ──────────────────────────────────────
export interface UserModelConfigOut {
  configured: boolean
  provider_name: string
  base_url: string
  api_key_masked: string
  api_key_last4?: string
  has_api_key: boolean
  model_flash: string
  model_flagship: string
  supports_reasoning_effort: boolean
  /** T84 自定义模型单价（元 / 百万 Tokens，0 表示不计费） */
  flash_prompt_price?: number
  flash_completion_price?: number
  flagship_prompt_price?: number
  flagship_completion_price?: number
  enabled: boolean
  updated_at?: string | null
}

export interface UserModelConfigSavePayload {
  provider_name: string
  base_url: string
  api_key?: string
  model_flash: string
  model_flagship: string
  supports_reasoning_effort: boolean
  flash_prompt_price?: number
  flash_completion_price?: number
  flagship_prompt_price?: number
  flagship_completion_price?: number
  enabled: boolean
}

export interface UserModelConfigTestPayload {
  provider_name?: string
  base_url: string
  api_key?: string
  model_flash: string
  model_flagship?: string
  supports_reasoning_effort?: boolean
  flash_prompt_price?: number
  flash_completion_price?: number
  flagship_prompt_price?: number
  flagship_completion_price?: number
}

export interface UserModelConfigTestResult {
  ok: boolean
  latency_ms: number
  model: string
  reply_preview: string
  message: string
}

// ── T78 风险清单一键分享给销售/售前契约 ──────────────────────────────
export interface ShareCreatePayload {
  finding_ids?: number[] | null
  domain_filter?: string | null
  title?: string | null
  expires_hours?: number
  access_code?: string | null
}

export interface ShareCreateOut {
  id: number
  token: string
  share_path: string
  expires_at: string
  has_access_code: boolean
  finding_count: number
  view_count: number
  created_at: string
}

export interface ShareListItemOut {
  id: number
  token: string
  share_path: string
  title: string
  domain_filter?: string | null
  has_access_code: boolean
  is_expired: boolean
  finding_count: number
  view_count: number
  expires_at: string
  created_at: string
}

export interface SharePublicFindingOut {
  id: number
  severity: SeverityLevel
  category: string
  domain: ReviewDomain | string
  status: string
  clause_no: string
  rule_name: string
  quote: string
  message: string
  suggestion: string
  legal_basis: string
}

export interface SharePublicDetailOut {
  title: string
  our_side?: string | null
  created_at: string
  expires_at: string
  domain_filter?: string | null
  high_count: number
  medium_count: number
  low_count: number
  findings: SharePublicFindingOut[]
}

// ── T80 合同主任务多版本迭代与最终版标记契约 ───────────────────────────
export type ProjectBizStatus = 'in_review' | 'completed' | 'voided'

export interface TaskSummaryOut {
  id: number
  project_id?: number | null
  version_no: number
  version_label?: string | null
  version_note?: string | null
  is_final: boolean
  title: string
  file_name: string
  contract_type?: string | null
  our_side?: string | null
  business_scene?: BusinessScene | string | null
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
  created_at?: string | null
}

export interface ProjectOut {
  id: number
  project_code?: string | null
  title: string
  customer_name?: string | null
  sales_owner?: string | null
  signer_name?: string | null
  biz_status: ProjectBizStatus
  final_task_id?: number | null
  tenant_id: number
  creator_id?: number | null
  our_side?: string | null
  business_scene?: BusinessScene | string | null
  remark?: string | null
  created_at?: string | null
  updated_at?: string | null
  version_count: number
  latest_task?: TaskSummaryOut | null
  final_task?: TaskSummaryOut | null
  versions: TaskSummaryOut[]
}

export interface ProjectListResponse {
  total: number
  items: ProjectOut[]
}

export interface ProjectCreatePayload {
  title: string
  tenant_id?: number | null
  project_code?: string | null
  customer_name?: string | null
  sales_owner?: string | null
  signer_name?: string | null
  our_side?: string | null
  business_scene?: string | null
  remark?: string | null
}

export interface ProjectUpdatePayload {
  title?: string
  project_code?: string | null
  customer_name?: string | null
  sales_owner?: string | null
  signer_name?: string | null
  biz_status?: ProjectBizStatus
  our_side?: string | null
  business_scene?: string | null
  remark?: string | null
}