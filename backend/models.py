# -*- coding: utf-8 -*-
"""T19 / T42 / T48 / T60 / T78 / T80 / T83 · 企业级关系型数据库 11 张核心 ORM 表（SQLAlchemy 2.0）。

表结构 = HANDOVER_V2.md §4.7 接口契约（字段、枚举值、命名全部写死，
Gemini 只补齐本文件中标注 NotImplemented 的辅助逻辑，不得改既有字段）。

双驱动：SQLite（本地默认，开 WAL）/ PostgreSQL（生产，DATABASE_URL 切换），
模型层必须只用两者都支持的类型（String/Integer/Float/Text/DateTime/JSON/Boolean）。
"""
import os
from datetime import datetime
from pathlib import Path

from sqlalchemy import (JSON, Boolean, CheckConstraint, Column, DateTime, Float,
                        ForeignKey, Integer, String, Text, create_engine, event)
from sqlalchemy.orm import DeclarativeBase, relationship, sessionmaker

# ORM 基类（表名/字段定义见各模型；Gemini 不得增删既有字段）
class Base(DeclarativeBase):
    pass


class Tenant(Base):
    """租户/部门表：部门级隔离的根（采购部/销售部/法务部…）。"""
    __tablename__ = 'tenants'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(64), nullable=False, unique=True)   # 'dept_procurement'/'dept_sales'/'dept_legal'
    name = Column(String(128), nullable=False)               # 显示名，如 '采购部'
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now,
                        onupdate=datetime.now)

    users = relationship('User', back_populates='tenant')
    tasks = relationship('ReviewTask', back_populates='tenant')
    rule_config = relationship('RuleConfig', back_populates='tenant', uselist=False)


class User(Base):
    """用户表：三角色（specialist/dept_admin/admin），归属一个租户。"""
    __tablename__ = 'users'

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(64), nullable=False, unique=True)
    display_name = Column(String(128), nullable=False)
    role = Column(String(16), nullable=False)                # 'specialist' | 'dept_admin' | 'admin'
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=False)
    # T42 生产级密码哈希列（可空：空值代表演示兼容模式，非空时走 bcrypt 校验）
    password_hash = Column(String(128), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    token_version = Column(Integer, nullable=False, default=1)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now,
                        onupdate=datetime.now)

    tenant = relationship('Tenant', back_populates='users')
    tasks = relationship('ReviewTask', back_populates='creator')


class ContractProject(Base):
    """T80 合同主任务/签约项目表：聚合同一份合同的多轮迭代审查节点、业务归属与最终生效版。"""
    __tablename__ = 'contract_projects'

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_code = Column(String(64), nullable=True)
    title = Column(String(256), nullable=False)
    customer_name = Column(String(128), nullable=True, index=True)
    sales_owner = Column(String(64), nullable=True, index=True)
    signer_name = Column(String(128), nullable=True)
    biz_status = Column(String(24), nullable=False, default='in_review')  # 'in_review'|'completed'|'voided'
    # 逻辑引用最终生效 review_tasks.id，严禁加数据库循环外键以防建删死锁
    final_task_id = Column(Integer, nullable=True)
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=False, index=True)
    creator_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    our_side = Column(String(16), nullable=True)
    business_scene = Column(String(32), nullable=True, default='general')
    remark = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now,
                        onupdate=datetime.now)

    tenant = relationship('Tenant')
    creator = relationship('User')
    tasks = relationship('ReviewTask', back_populates='project',
                         order_by='ReviewTask.version_no.asc()')


class ReviewTask(Base):
    """审查任务台账表：一次审查的全生命周期记录（大盘统计的数据源；T80 定位为主任务下的版本节点）。"""
    __tablename__ = 'review_tasks'

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey('contract_projects.id'), nullable=True, index=True)
    version_no = Column(Integer, nullable=False, default=1)
    version_label = Column(String(64), nullable=True)
    version_note = Column(String(256), nullable=True)
    title = Column(String(256), nullable=False)
    file_name = Column(String(256), nullable=False)
    file_path = Column(String(512), nullable=False)
    contract_type = Column(String(64), nullable=True)        # LLM_EXTRACT 识别结果，纯规则模式可空
    our_side = Column(String(16), nullable=True)             # T70 我方审查立场（'甲方'|'乙方'|'居间'，空沿用部门默认）
    business_scene = Column(String(32), nullable=True, default='general')  # T70 业务场景（'general'|'software_service'|'hardware_purchase'）
    stance_input = Column(Text, nullable=True)               # T70-A 用户原始立场描述文本
    stance_parsed = Column(JSON, nullable=True)              # T70-A 立场解析结构化结果（our_party_role/company_name/role_desc/stance_source/basis_note）
    mode = Column(String(8), nullable=False, default='rules')            # 'rules' | 'llm'
    status = Column(String(16), nullable=False, default='pending')       # 'pending'|'running'|'confirming'|'done'|'failed'
    current_step = Column(String(32), nullable=True)         # 'PREPROCESS'|'PARSE'|...|'REPORT'（SSE 协议 §4.6）
    pages = Column(Integer, nullable=True)
    chars = Column(Integer, nullable=True)
    high_count = Column(Integer, nullable=False, default=0)
    medium_count = Column(Integer, nullable=False, default=0)
    low_count = Column(Integer, nullable=False, default=0)
    cost = Column(Float, nullable=False, default=0.0)        # 元（与 stats['cost'] 同口径）
    elapsed_sec = Column(Float, nullable=True)
    error_msg = Column(Text, nullable=True)                  # status='failed' 时的人话原因
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=False)
    creator_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    project = relationship('ContractProject', back_populates='tasks')
    tenant = relationship('Tenant', back_populates='tasks')
    creator = relationship('User', back_populates='tasks')
    findings = relationship('ReviewFinding', back_populates='task',
                            cascade='all, delete-orphan')


class ReviewFinding(Base):
    """风险发现明细表：ReviewTask 的逐条风险落库（status 支持误报工作流）。"""
    __tablename__ = 'review_findings'

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey('review_tasks.id'), nullable=False)
    rule_id = Column(String(64), nullable=False)             # 规则 id 或 'llm_' 前缀
    rule_name = Column(String(128), nullable=False)
    severity = Column(String(8), nullable=False)             # 'high' | 'medium' | 'low'
    category = Column(String(64), nullable=True)
    legal_basis = Column(Text, nullable=True)
    clause_no = Column(String(64), nullable=True)
    quote = Column(Text, nullable=True)
    message = Column(Text, nullable=False)
    suggestion = Column(Text, nullable=True)
    pos = Column(Integer, nullable=False, default=-1)
    status = Column(String(16), nullable=False, default='active')        # 'active'|'suppressed'|'confirmed'

    task = relationship('ReviewTask', back_populates='findings')


class RuleConfig(Base):
    """部门级红线配置表：每租户一条（与 config/rules.yaml meta 同构 +
    15 条规则独立开关 + T48 部门自定义双模红线规则；T22 的 PUT /api/rules 写这里）。"""
    __tablename__ = 'rule_configs'
    __table_args__ = (
        CheckConstraint("penalty_max_pct > 0", name='ck_penalty_positive'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=False, unique=True)
    penalty_max_pct = Column(Float, nullable=False, default=20.0)        # 违约金上限 %
    deposit_max_pct = Column(Float, nullable=False, default=20.0)        # 定金上限 %
    payment_max_days = Column(Integer, nullable=False, default=60)       # 账期上限 天
    overdue_max_wanfen = Column(Float, nullable=False, default=5.0)      # 逾期日利率上限 万分之
    our_side = Column(String(128), nullable=True)                        # 我方主体（rules.yaml meta）
    our_company = Column(String(128), nullable=True)                     # T70-A 租户级我方公司名称（0-Token 精确匹配首部）
    our_city = Column(String(64), nullable=True)                         # 我方城市
    disabled_rule_ids = Column(JSON, nullable=False, default=list)       # 15 条规则独立开关（禁用清单）
    # T48 零代码双模自定义红线规则列表（JSON 数组，每租户 <=20 条，其中 NL 规则 <=10 条）
    custom_rules = Column(JSON, nullable=False, default=list)
    updated_at = Column(DateTime, nullable=False, default=datetime.now,
                        onupdate=datetime.now)

    tenant = relationship('Tenant', back_populates='rule_config')


class AuditLog(Base):
    """安全审计日志表：敏感操作自动留痕（登录/改配置/删任务/导出报告…）。"""
    __tablename__ = 'audit_logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_name = Column(String(64), nullable=False)
    role = Column(String(16), nullable=False)                # 'specialist' | 'admin'
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=True)  # 系统级操作可空
    action = Column(String(64), nullable=False)              # 如 'create_task'/'update_rules'/'login'
    target = Column(String(256), nullable=True)              # 操作对象（任务 id/规则名…）
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class QaSession(Base):
    """T44 问答历史会话表：多轮对话持久化（切菜单/刷新/重登均保留）。

    messages 为 QaMessage 结构数组（id/role/text/steps/citations/cost…），
    沿用前端会话桶结构原样序列化；title 自动取首条 user 消息前 30 字。"""
    __tablename__ = 'qa_sessions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey('review_tasks.id'), nullable=False, index=True)
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=False, index=True)
    username = Column(String(64), nullable=False, default='')
    title = Column(String(200), nullable=False, default='新对话')
    messages = Column(JSON, nullable=False, default=list)
    # v2.0.8：用户手动重命名过的会话不再被「自动取首问」覆盖
    title_custom = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now,
                        onupdate=datetime.now)


class UserModelConfig(Base):
    """T60 用户级自定义大模型配置表：每用户至多一条（user_id 唯一约束），API Key 密文落库。"""
    __tablename__ = 'user_model_configs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False, unique=True, index=True)
    provider_name = Column(String(64), nullable=False, default='自定义服务商')
    base_url = Column(String(256), nullable=False)
    api_key_cipher = Column(Text, nullable=False)
    model_flash = Column(String(128), nullable=False)
    model_flagship = Column(String(128), nullable=False)
    supports_reasoning_effort = Column(Boolean, nullable=False, default=False)
    # T84 自定义模型计价（单位：元 / 百万 Tokens，0.0 表示不计费）
    flash_prompt_price = Column(Float, nullable=False, default=0.0)
    flash_completion_price = Column(Float, nullable=False, default=0.0)
    flagship_prompt_price = Column(Float, nullable=False, default=0.0)
    flagship_completion_price = Column(Float, nullable=False, default=0.0)
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now,
                        onupdate=datetime.now)

    user = relationship('User')


class ReportShare(Base):
    """T78 风险清单免登录受控只读分享记录表（仅暴露脱敏风险摘要，绝不暴露原合同）。"""
    __tablename__ = 'report_shares'

    id = Column(Integer, primary_key=True, autoincrement=True)
    token = Column(String(64), nullable=False, unique=True, index=True)
    task_id = Column(Integer, ForeignKey('review_tasks.id', ondelete='CASCADE'),
                     nullable=False, index=True)
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=False, index=True)
    creator_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    title = Column(String(256), nullable=False)
    selected_finding_ids = Column(JSON, nullable=True)
    domain_filter = Column(String(128), nullable=True)
    access_code_hash = Column(String(128), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, nullable=False, default=False)
    view_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    task = relationship('ReviewTask')


class DiffRecord(Base):
    """T83 双版本合同比对历史记录表（逻辑引用任务 ID，不存原始上传文件）。"""
    __tablename__ = 'diff_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(256), nullable=False)
    base_label = Column(String(256), nullable=False)
    target_label = Column(String(256), nullable=False)
    # 逻辑引用 review_tasks.id，不建强外键确保删旧任务后仍可回看历史
    base_task_id = Column(Integer, nullable=True, index=True)
    target_task_id = Column(Integer, nullable=True, index=True)
    tenant_id = Column(Integer, ForeignKey('tenants.id'), nullable=True, index=True)
    creator_id = Column(Integer, ForeignKey('users.id'), nullable=True)
    creator_name = Column(String(64), nullable=True)
    overall_similarity = Column(Float, nullable=False, default=0.0)
    modified_count = Column(Integer, nullable=False, default=0)
    critical_change_count = Column(Integer, nullable=False, default=0)
    renumbered_count = Column(Integer, nullable=False, default=0)
    run_rule_check = Column(Boolean, nullable=False, default=True)
    summary_json = Column(JSON, nullable=False, default=dict)
    result_json = Column(JSON, nullable=False, default=dict)
    assessments_json = Column(JSON, nullable=True)
    assess_model_tier = Column(String(32), nullable=True)
    assess_cost = Column(Float, nullable=True)
    assessed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now,
                        onupdate=datetime.now)


# ── 以下两个辅助函数由 Gemini 实现（T19 验收对象）─────────────────────
def get_default_database_url() -> str:
    """解析默认数据库 URL：优先环境变量 DATABASE_URL；否则回退
    sqlite:///data/enterprise.db（路径用 Path(__file__) 从项目根推导，
    禁用 cwd——与 core/feedback.py 的 DB_PATH 同风格）。"""
    env_url = os.environ.get('DATABASE_URL')
    if env_url and env_url.strip():
        return env_url.strip()
    db_file = Path(__file__).resolve().parent.parent / 'data' / 'enterprise.db'
    db_file.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_file.as_posix()}"


def apply_sqlite_pragmas(engine) -> None:
    """为 SQLite 引擎注册连接级 PRAGMA（WAL 并发模式 + 外键开启）。
    仅对 sqlite 方言生效（生产 PostgreSQL 直接跳过）；用 event.listens_for
    ('connect') 或等价机制保证连接池中每个新连接都生效。"""
    if engine is None or getattr(engine.dialect, 'name', '') != 'sqlite':
        return

    @event.listens_for(engine, 'connect')
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.close()