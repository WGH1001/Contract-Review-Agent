# -*- coding: utf-8 -*-
"""T20 · Pydantic v2 强类型契约：SSE 进度帧 + 任务/发现基础模型。

定位（HANDOVER_V2.md §4.6 与第二节 ④ 层）：
    前后端之间的全部 JSON 契约在此定义。★ TaskProgressMessage 的八字段
    名称、类型、枚举值按 §4.6 协议写死——前端 FlowStepper.vue 据此渲染
    节点动画，严禁漂移。T21 路由层直接复用本文件模型做请求校验与响应
    序列化，不得另行定义重复模型。
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field

# ── 枚举常量（§4.6 协议写死，供校验与前端对照）────────────────────────
TASK_STATUSES = ('pending', 'running', 'confirming', 'done', 'failed')
CURRENT_STEPS = ('PREPROCESS', 'PARSE', 'SPLIT', 'LLM_EXTRACT',
                 'RULE_CHECK', 'LLM_SEMANTIC', 'REPORT')
STEP_STATUSES = ('waiting', 'running', 'done', 'skipped', 'failed')
FINDING_STATUSES = ('active', 'suppressed', 'confirmed')
TASK_MODES = ('rules', 'llm')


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


class TaskListResponse(BaseModel):
    """GET /api/tasks 分页列表响应（T21 用）。"""
    total: int
    items: list[TaskOut]


class TaskDetailResponse(BaseModel):
    """GET /api/tasks/{id} 详情响应：台账 + 全部发现明细。"""
    task: TaskOut
    findings: list[FindingOut]


# ── T22 契约模型（规则配置 / 法务问答 / 审计基础）────────────────────
class RuleConfigOut(BaseModel):
    """部门级红线配置（GET/PUT /api/rules 响应体核心）。"""
    tenant_id: int
    penalty_max_pct: float
    deposit_max_pct: float
    payment_max_days: int
    overdue_max_wanfen: float
    our_side: Optional[str] = None
    our_city: Optional[str] = None
    disabled_rule_ids: list[str] = []
    updated_at: Optional[str] = None


class RuleConfigUpdateRequest(BaseModel):
    """PUT /api/rules 请求体（全量提交，Pydantic 强校验）。"""
    tenant_id: int
    penalty_max_pct: float = Field(gt=0)
    deposit_max_pct: float = Field(gt=0)
    payment_max_days: int = Field(gt=0)
    overdue_max_wanfen: float = Field(gt=0)
    our_side: Optional[str] = None
    our_city: Optional[str] = None
    disabled_rule_ids: list[str] = []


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


class QARequest(BaseModel):
    """POST /api/qa/ask 请求体。"""
    question: str = Field(min_length=1)
    task_id: int
    # v2.0.6：None 时按推理档位取工具轮次（low 2 / high 3 / max 3）
    max_steps: Optional[int] = Field(default=None, ge=1, le=5)
    # v2.0.6 思考档位：联动输出预算（low 4000 / high 6000 / max 12000）与提示词字数口径
    # （上游合法值实测仅 low/high/max，无 medium）
    reasoning_effort: Literal['low', 'high', 'max'] = 'low'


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
