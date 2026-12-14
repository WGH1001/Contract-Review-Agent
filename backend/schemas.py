# -*- coding: utf-8 -*-
"""T20 / T48 / T61 · Pydantic v2 强类型契约：SSE 进度帧 + 任务/发现基础模型 + 自定义红线规则契约。

定位（HANDOVER_V2.md §4.6 与第二节 ④ 层）：
    前后端之间的全部 JSON 契约在此定义。★ TaskProgressMessage 的八字段
    名称、类型、枚举值按 §4.6 协议写死——前端 FlowStepper.vue 据此渲染
    节点动画，严禁漂移。T21 路由层直接复用本文件模型做请求校验与响应
    序列化，不得另行定义重复模型。
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

# ── 枚举常量（§4.6 协议写死，供校验与前端对照）────────────────────────
TASK_STATUSES = ('pending', 'running', 'confirming', 'done', 'failed')
CURRENT_STEPS = ('PREPROCESS', 'PARSE', 'SPLIT', 'LLM_EXTRACT',
                 'RULE_CHECK', 'LLM_SEMANTIC', 'REPORT')
STEP_STATUSES = ('waiting', 'running', 'done', 'skipped', 'failed')
FINDING_STATUSES = ('active', 'suppressed', 'confirmed')
TASK_MODES = ('rules', 'llm')
BUSINESS_SCENES = ('general', 'software_service', 'hardware_purchase')
STANCE_CHOICES = ('', '甲方', '乙方', '居间')
REVIEW_DOMAINS = ('合规', '财务账', '技术条款', '销售+客户反馈')
PROJECT_BIZ_STATUSES = ('in_review', 'completed', 'voided')


class TaskProgressMessage(BaseModel):
    """SSE 实时进度帧（GET /api/tasks/{task_id}/stream 推送的标准 JSON，
    结构 = HANDOVER_V2.md §4.6，一字段不许改）。"""
    task_id: int
    status: str                 # 'pending'|'running'|'confirming'|'done'|'failed'
    current_step: str           # 'PREPROCESS'|'PARSE'|'SPLIT'|'LLM_EXTRACT'|'RULE_CHECK'|'LLM_SEMANTIC'|'REPORT'
    step_status: str            # 'waiting'|'running'|'done'|'skipped'|'failed'
    progress: int = Field(ge=0, le=100)   # 总进度百分比 0~100
    detail: str = ''
    elapsed_sec: float = 0.0
    error: Optional[str] = None


class TaskCreateRequest(BaseModel):
    """POST /api/tasks 请求体（T21 路由用；文件内容由路由层先落盘再入队）。"""
    file_name: str
    file_path: str                          # 路由层已保存的文件路径
    title: Optional[str] = None             # 缺省取 file_name
    mode: str = 'rules'                     # 'rules' | 'llm'
    tenant_id: int                          # 租户 id（tenants.id）
    creator_id: Optional[int] = None        # users.id，匿名演示可为空


class FindingOut(BaseModel):
    """风险发现明细（与 ReviewFinding 表字段一一对应）。"""
    id: int
    task_id: int
    rule_id: str
    rule_name: str
    severity: str                           # 'high'|'medium'|'low'
    category: Optional[str] = None
    domain: Optional[str] = None            # T70 四大业务筛选维度：'合规'|'财务账'|'技术条款'|'销售+客户反馈'
    legal_basis: Optional[str] = None
    clause_no: Optional[str] = None
    quote: Optional[str] = None
    message: str
    suggestion: Optional[str] = None
    pos: int = -1
    status: str = 'active'                  # 'active'|'suppressed'|'confirmed'


class TaskOut(BaseModel):
    """审查任务台账（列表页与详情页共用）。"""
    id: int
    title: str
    file_name: str
    file_path: str
    contract_type: Optional[str] = None
    our_side: Optional[str] = None
    business_scene: Optional[str] = 'general'
    stance_input: Optional[str] = None
    stance_parsed: Optional[dict] = None
    mode: str = 'rules'
    status: str = 'pending'
    current_step: Optional[str] = None
    pages: Optional[int] = None
    chars: Optional[int] = None
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    cost: float = 0.0
    elapsed_sec: Optional[float] = None
    error_msg: Optional[str] = None
    tenant_id: int
    creator_id: Optional[int] = None
    created_at: Optional[str] = None        # ISO 字符串（序列化时由 ORM 转换）
    # T80 合同主任务与多版本兼容可选字段（老调用方/无 project_id 历史记录均空安全）
    project_id: Optional[int] = None
    version_no: int = 1
    version_label: Optional[str] = None
    version_note: Optional[str] = None
    is_final: bool = False
    customer_name: Optional[str] = None
    sales_owner: Optional[str] = None
    signer_name: Optional[str] = None


class TaskListResponse(BaseModel):
    """GET /api/tasks 分页列表响应（T21 用）。"""
    total: int
    items: list[TaskOut]


class TaskDetailResponse(BaseModel):
    """GET /api/tasks/{id} 详情响应：台账 + 全部发现明细。"""
    task: TaskOut
    findings: list[FindingOut]


# ── T48 / T61 零代码自定义红线规则契约模型 ────────────────────────────
class CustomRuleItem(BaseModel):
    """T48 / T61 单条部门自定义红线规则（模式 A 确定性关键词/必备项 | 模式 B 自然语言语义红线 | 模式 C 数值阈值比对）。"""
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    mode: Literal['keyword', 'nl', 'numeric'] = 'keyword'
    severity: Literal['high', 'medium', 'low'] = 'medium'
    category: str = Field(default='部门自定义红线', max_length=64)
    enabled: bool = True
    # 模式 A（mode='keyword'）专属字段：contains_any（包含任一敏感词触发）| missing_all（全文缺失全部关键词触发）
    logic: Literal['contains_any', 'missing_all'] = 'contains_any'
    keywords: list[str] = Field(default_factory=list)
    # 模式 B（mode='nl'）专属字段：大白话自然语言审查指令（1~2 句）
    instruction: str = Field(default='', max_length=600)
    # T61 模式 C（mode='numeric'）专属字段：提取模板 + 提取正则 + 运算符 + 阈值 + 展示单位（keyword/nl 模式忽略）
    extract_template: Literal['percent', 'amount', 'days', 'custom'] = 'percent'
    extract_pattern: str = Field(default='', max_length=200)
    operator: Literal['gt', 'lt', 'gte', 'lte'] = 'gt'
    threshold: float = 0.0
    unit: str = Field(default='', max_length=16)
    # 通用风险提示与修改建议模板
    message: str = Field(default='', max_length=300)
    suggestion: str = Field(default='建议按本部门自定义红线标准修订该条款', max_length=300)
    legal_basis: str = Field(default='部门自定义风控红线', max_length=200)

    @model_validator(mode='after')
    def _validate_numeric_mode_fields(self) -> 'CustomRuleItem':
        """T61 契约校验：numeric 模式必须 threshold > 0 且（extract_pattern 非空或 extract_template != 'custom'）。"""
        if self.mode == 'numeric':
            if self.threshold is None or float(self.threshold) <= 0:
                raise ValueError("numeric 模式的阈值（threshold）必须大于 0")
            clean_pat = (self.extract_pattern or '').strip()
            if not clean_pat and self.extract_template == 'custom':
                raise ValueError(
                    "numeric 模式在自定义正则（extract_template='custom'）下必须提供非空 extract_pattern"
                )
        return self


# ── T22 契约模型（规则配置 / 法务问答 / 审计基础）────────────────────
class ResolveStanceResponse(BaseModel):
    """T70-A POST /api/tasks/resolve-stance 响应体（回显供用户确认/修改，绝不静默生效）。"""
    resolved: bool = False
    our_party_role: str = ''
    company_name: str = ''
    role_desc: str = ''
    stance_source: str = 'fallback'
    basis_note: str = ''
    parties: dict = Field(default_factory=dict)


class RuleConfigOut(BaseModel):
    """部门级红线配置（GET/PUT /api/rules 响应体核心）。"""
    tenant_id: int
    penalty_max_pct: float
    deposit_max_pct: float
    payment_max_days: int
    overdue_max_wanfen: float
    our_side: Optional[str] = None
    our_company: Optional[str] = None
    our_city: Optional[str] = None
    disabled_rule_ids: list[str] = []
    custom_rules: list[CustomRuleItem] = []
    updated_at: Optional[str] = None


class RuleConfigUpdateRequest(BaseModel):
    """PUT /api/rules 请求体（全量提交，Pydantic 强校验；custom_rules 可选以向后兼容旧前端/旧单测）。"""
    tenant_id: int
    penalty_max_pct: float = Field(gt=0)
    deposit_max_pct: float = Field(gt=0)
    payment_max_days: int = Field(gt=0)
    overdue_max_wanfen: float = Field(gt=0)
    our_side: Optional[str] = None
    our_company: Optional[str] = None
    our_city: Optional[str] = None
    disabled_rule_ids: list[str] = []
    custom_rules: Optional[list[CustomRuleItem]] = None


class RuleMetaItem(BaseModel):
    """单条规则元信息（前端 15 条独立 Toggle 渲染数据源）。"""
    id: str
    name: str
    severity: str
    category: Optional[str] = None


class RulesResponse(BaseModel):
    """GET/PUT /api/rules 响应：当前配置 + 可用规则清单。"""
    config: RuleConfigOut
    available_rules: list[RuleMetaItem]


class QAHistoryMessage(BaseModel):
    """T82 法务问答多轮历史单条消息（content 放宽至 20000 字避免高思考档长回答触发下轮 422）。"""
    role: Literal['user', 'assistant']
    content: str = Field(min_length=1, max_length=20000)


class QAAttachmentItem(BaseModel):
    """T85 法务问答补充附件上下文项（内核二次执行 <=2 件、单件 4000 字、总计 6000 字裁剪）。"""
    file_name: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=20000)
    char_count: int = Field(default=0, ge=0)
    original_char_count: int = Field(default=0, ge=0)
    truncated: bool = False


class QAAttachmentExtractOut(BaseModel):
    """POST /api/qa/attachments/extract 响应契约（临时解析即用即毁，不落盘 data/uploads）。"""
    file_name: str
    text: str
    char_count: int
    original_char_count: int
    truncated: bool = False


class QARequest(BaseModel):
    """POST /api/qa/ask 请求体。"""
    question: str = Field(min_length=1)
    task_id: int
    # T58：None 时按推理档位取工具轮次（low 2 / high 3 / max 4）
    max_steps: Optional[int] = Field(default=None, ge=1, le=5)
    # v2.0.6 思考档位：联动输出预算（low 4000 / high 6000 / max 12000）与提示词字数口径
    # （上游合法值实测仅 low/high/max，无 medium）
    reasoning_effort: Literal['low', 'high', 'max'] = 'low'
    # T82：可选多轮对话历史（内核按最近 6 轮 / 单条 1500 字 / 总计 6000 字裁剪并净化）
    history: Optional[list[QAHistoryMessage]] = Field(default=None, max_length=20)
    # T85：可选补充参考附件（最多 2 件，内核按单件 4000 字 / 总计 6000 字裁剪）
    attachments: Optional[list[QAAttachmentItem]] = Field(default=None, max_length=2)


class QAResponseOut(BaseModel):
    """法务问答响应（QAResponse 的 JSON 化；steps 为 ReActStep.__dict__ 列表）。"""
    answer: str
    citations: list[str] = []
    steps: list[dict] = []
    suggestions: list[str] = []   # T45 AI 追问推荐
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_estimate: float = 0.0


class AuditLogOut(BaseModel):
    """审计日志行（GET /api/audit/logs，T23 用）。"""
    id: int
    user_name: str
    role: str
    tenant_id: Optional[int] = None
    action: str
    target: Optional[str] = None
    detail: Optional[str] = None
    created_at: Optional[str] = None


class QaSessionCreate(BaseModel):
    """POST /api/qa/sessions 请求体（tenant_id/username 由 token 解析，不信任前端）。"""
    task_id: int
    title: str = Field(default='', max_length=200)
    messages: list = Field(default_factory=list)


class QaSessionUpdate(BaseModel):
    """PUT /api/qa/sessions/{id} 请求体（title/messages 均可选，None 不更新）。"""
    title: Optional[str] = Field(default=None, max_length=200)
    messages: Optional[list] = None


class QaSessionMetaOut(BaseModel):
    """历史会话列表项（轻量化，不含 messages）。"""
    id: int
    task_id: int
    tenant_id: int
    username: str
    title: str
    message_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class QaSessionDetailOut(QaSessionMetaOut):
    """会话详情（含完整 messages）。"""
    messages: list = Field(default_factory=list)


# ---------------------------------------------------------------------------
# T57 双版本合同比对审查与谈判轮次防暗改引擎契约
# ---------------------------------------------------------------------------

class DiffOpItem(BaseModel):
    """字符级 diff 单片段（equal | delete | insert）。"""
    op: str
    text: str


class ClauseDiffItem(BaseModel):
    """单条对齐后的条款比对项。"""
    item_id: int
    diff_type: str  # unchanged | renumbered | modified | split | merged | added | deleted
    v1_clause_no: Optional[str] = None
    v2_clause_no: Optional[str] = None
    v1_title: str = ''
    v2_title: str = ''
    v1_text: str = ''
    v2_text: str = ''
    v1_indices: list[str] = Field(default_factory=list)
    v2_indices: list[str] = Field(default_factory=list)
    similarity: float = 0.0
    diff_ops: list[DiffOpItem] = Field(default_factory=list)
    is_critical_change: bool = False
    critical_tags: list[str] = Field(default_factory=list)


class DiffSummaryOut(BaseModel):
    """双版本比对汇总统计指标。"""
    total_v1_clauses: int = 0
    total_v2_clauses: int = 0
    total_items: int = 0
    overall_similarity: float = 0.0
    unchanged_count: int = 0
    renumbered_count: int = 0
    modified_count: int = 0
    split_count: int = 0
    merged_count: int = 0
    added_count: int = 0
    deleted_count: int = 0
    critical_change_count: int = 0


class RiskDeltaItemOut(BaseModel):
    """增量规则复审单条风险消长项（resolved | persisted | new）。"""
    status: str
    rule_id: str
    rule_name: str
    risk_level: str
    v1_clause_no: Optional[str] = None
    v2_clause_no: Optional[str] = None
    quote: str = ''
    reason: str = ''
    suggestion: str = ''


class RiskDeltaOut(BaseModel):
    """V1 -> V2 规则红线风险消长三态汇总。"""
    resolved_count: int = 0
    persisted_count: int = 0
    new_count: int = 0
    resolved: list[RiskDeltaItemOut] = Field(default_factory=list)
    persisted: list[RiskDeltaItemOut] = Field(default_factory=list)
    new: list[RiskDeltaItemOut] = Field(default_factory=list)


class ContractDiffResponse(BaseModel):
    """POST /api/diff/compare 响应契约。"""
    base_label: str = 'V1 基准稿'
    target_label: str = 'V2 修订稿'
    summary: DiffSummaryOut
    items: list[ClauseDiffItem] = Field(default_factory=list)
    risk_delta: Optional[RiskDeltaOut] = None
    # T83：自动落库的比对历史记录 ID（旧调用方可忽略）
    record_id: Optional[int] = None


class DiffAssessItemInput(BaseModel):
    """POST /api/diff/assess 单条待评估变更条款输入。"""
    item_id: int = 0
    diff_type: str = 'modified'
    v1_clause_no: Optional[str] = None
    v2_clause_no: Optional[str] = None
    v1_text: str = Field(default='', max_length=8000)
    v2_text: str = Field(default='', max_length=8000)
    critical_tags: list[str] = Field(default_factory=list)


class DiffAssessRequest(BaseModel):
    """POST /api/diff/assess 请求体（限制最多 15 条，总字符在路由层进一步截断 <=6000）。"""
    changed_items: list[DiffAssessItemInput] = Field(..., min_length=1, max_length=15)
    contract_type: Optional[str] = Field(default='', max_length=64)
    our_side: Optional[str] = Field(default='', max_length=100)
    # T83：可选关联比对历史记录 ID，传入后按 item_id 合并回写 AI 评估结果与费用
    record_id: Optional[int] = None


class DiffAssessResultItem(BaseModel):
    """单条变更条款的 AI 利弊评估结果。"""
    item_id: int
    clause_label: str = ''
    rating: str = 'neutral'  # favorable | neutral | trap
    analysis: str = ''
    counter_proposal: str = ''


class DiffAssessResponse(BaseModel):
    """POST /api/diff/assess 响应契约。"""
    assessments: list[DiffAssessResultItem] = Field(default_factory=list)


class DiffRecordSummaryOut(BaseModel):
    """T83 双版本比对历史列表项。"""
    id: int
    title: str
    base_label: str
    target_label: str
    base_task_id: Optional[int] = None
    target_task_id: Optional[int] = None
    tenant_id: Optional[int] = None
    creator_name: Optional[str] = None
    overall_similarity: float = 0.0
    modified_count: int = 0
    critical_change_count: int = 0
    renumbered_count: int = 0
    run_rule_check: bool = True
    assessed_count: int = 0
    assess_model_tier: Optional[str] = None
    assess_cost: Optional[float] = None
    assessed_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class DiffRecordListResponse(BaseModel):
    """GET /api/diff/records 分页响应。"""
    total: int
    page: int
    page_size: int
    items: list[DiffRecordSummaryOut] = Field(default_factory=list)


class DiffRecordDetailOut(DiffRecordSummaryOut):
    """GET /api/diff/records/{record_id} 详情响应（含完整比对快照与已回写 AI 评估）。"""
    result: ContractDiffResponse
    assessments: list[DiffAssessResultItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# T79 部门管理与账号治理契约
# ---------------------------------------------------------------------------

class TenantOptionOut(BaseModel):
    """登录后全站下拉选项使用的精简部门视图。"""
    id: int
    code: str
    name: str
    label: str


class TenantOut(BaseModel):
    """管理员部门管理台账项。"""
    id: int
    code: str
    name: str
    is_active: bool = True
    user_count: int = 0
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class TenantCreateRequest(BaseModel):
    """POST /api/auth/tenants 新建部门请求体。"""
    name: str = Field(min_length=1, max_length=128)
    code: Optional[str] = Field(default=None, max_length=64)


class TenantUpdateRequest(BaseModel):
    """PATCH /api/auth/tenants/{tenant_id} 编辑/启停部门请求体。"""
    name: Optional[str] = Field(default=None, max_length=128)
    is_active: Optional[bool] = None


class AdminUserOut(BaseModel):
    """管理员账号台账项（绝不返回 password_hash）。"""
    id: int
    username: str
    display_name: str
    role: str
    tenant_id: int
    tenant_name: str = ''
    is_active: bool = True
    last_login_at: Optional[str] = None
    created_at: Optional[str] = None


class AdminUserCreateRequest(BaseModel):
    """POST /api/auth/users 新建账号请求体。"""
    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(default='', max_length=128)
    password: str = Field(min_length=1, max_length=128)
    role: str = 'specialist'
    tenant_id: int


class AdminUserUpdateRequest(BaseModel):
    """PATCH /api/auth/users/{user_id} 编辑账号请求体。"""
    display_name: Optional[str] = Field(default=None, max_length=128)
    role: Optional[str] = None
    tenant_id: Optional[int] = None
    is_active: Optional[bool] = None


class AdminUserResetPasswordRequest(BaseModel):
    """POST /api/auth/users/{user_id}/reset-password 管理员重置密码请求体。"""
    new_password: str = Field(min_length=1, max_length=128)


# ── T78 Web 风险清单一键分享给销售/售前契约 ─────────────────────────────
class ShareCreateRequest(BaseModel):
    """POST /api/tasks/{task_id}/shares 创建只读分享短链请求体。"""
    finding_ids: Optional[list[int]] = None
    domain_filter: Optional[str] = Field(default=None, max_length=128)
    title: Optional[str] = Field(default=None, max_length=256)
    expires_hours: int = Field(default=168, ge=1, le=2160)
    access_code: Optional[str] = Field(default=None, max_length=64)


class ShareCreateOut(BaseModel):
    """POST /api/tasks/{task_id}/shares 创建成功响应。"""
    id: int
    token: str
    share_path: str
    expires_at: str
    has_access_code: bool
    finding_count: int
    view_count: int = 0
    created_at: str


class ShareListItemOut(BaseModel):
    """GET /api/tasks/{task_id}/shares 当前任务分享记录项（绝不返回提取码明文或哈希）。"""
    id: int
    token: str
    share_path: str
    title: str
    domain_filter: Optional[str] = None
    has_access_code: bool
    is_expired: bool
    finding_count: int
    view_count: int = 0
    expires_at: str
    created_at: str


class SharePublicFindingOut(BaseModel):
    """T78 免登录公开只读视图单条风险 DTO。"""
    id: int
    severity: str
    category: str = ''
    domain: str = ''
    status: str = 'active'
    clause_no: str = ''
    rule_name: str = ''
    quote: str = ''
    message: str = ''
    suggestion: str = ''
    legal_basis: str = ''


class SharePublicDetailOut(BaseModel):
    """GET /api/shares/{token} 免登录公开只读风险清单响应。"""
    title: str
    our_side: Optional[str] = None
    created_at: str
    expires_at: str
    domain_filter: Optional[str] = None
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    findings: list[SharePublicFindingOut]


# ── T80 合同主任务多版本迭代与最终版标记契约 ───────────────────────────
class TaskSummaryOut(BaseModel):
    """主任务列表/时间轴内嵌的单版本摘要节点。"""
    id: int
    project_id: Optional[int] = None
    version_no: int = 1
    version_label: Optional[str] = None
    version_note: Optional[str] = None
    is_final: bool = False
    title: str
    file_name: str
    contract_type: Optional[str] = None
    our_side: Optional[str] = None
    business_scene: Optional[str] = 'general'
    mode: str = 'rules'
    status: str = 'pending'
    current_step: Optional[str] = None
    pages: Optional[int] = None
    chars: Optional[int] = None
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    cost: float = 0.0
    elapsed_sec: Optional[float] = None
    error_msg: Optional[str] = None
    tenant_id: int
    created_at: Optional[str] = None


class ProjectCreateRequest(BaseModel):
    """POST /api/projects 新建合同主任务请求体（业务归属严格选填）。"""
    title: str = Field(min_length=1, max_length=256)
    tenant_id: Optional[int] = None
    project_code: Optional[str] = Field(default=None, max_length=64)
    customer_name: Optional[str] = Field(default=None, max_length=128)
    sales_owner: Optional[str] = Field(default=None, max_length=64)
    signer_name: Optional[str] = Field(default=None, max_length=128)
    our_side: Optional[str] = Field(default=None, max_length=16)
    business_scene: Optional[str] = Field(default='general', max_length=32)
    remark: Optional[str] = Field(default=None, max_length=2000)


class ProjectUpdateRequest(BaseModel):
    """PATCH /api/projects/{project_id} 更新业务归属与闭环状态请求体。"""
    title: Optional[str] = Field(default=None, max_length=256)
    project_code: Optional[str] = Field(default=None, max_length=64)
    customer_name: Optional[str] = Field(default=None, max_length=128)
    sales_owner: Optional[str] = Field(default=None, max_length=64)
    signer_name: Optional[str] = Field(default=None, max_length=128)
    biz_status: Optional[str] = None
    our_side: Optional[str] = Field(default=None, max_length=16)
    business_scene: Optional[str] = Field(default=None, max_length=32)
    remark: Optional[str] = Field(default=None, max_length=2000)


class ProjectFinalVersionRequest(BaseModel):
    """POST /api/projects/{project_id}/final-version 标定或取消最终生效版请求体。"""
    task_id: Optional[int] = None


class ProjectOut(BaseModel):
    """合同主任务响应体（聚合全部版本节点、最新版本与最终生效版）。"""
    id: int
    project_code: Optional[str] = None
    title: str
    customer_name: Optional[str] = None
    sales_owner: Optional[str] = None
    signer_name: Optional[str] = None
    biz_status: str = 'in_review'
    final_task_id: Optional[int] = None
    tenant_id: int
    creator_id: Optional[int] = None
    our_side: Optional[str] = None
    business_scene: Optional[str] = 'general'
    remark: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    version_count: int = 0
    latest_task: Optional[TaskSummaryOut] = None
    final_task: Optional[TaskSummaryOut] = None
    versions: list[TaskSummaryOut] = Field(default_factory=list)


class ProjectListResponse(BaseModel):
    """GET /api/projects 分页列表响应。"""
    total: int
    items: list[ProjectOut]