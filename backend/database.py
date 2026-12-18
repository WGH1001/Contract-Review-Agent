# -*- coding: utf-8 -*-
"""T19 / T61 · SQLAlchemy 数据库基础设施：Engine / SessionLocal / 初始化与种子数据。

职责（HANDOVER_V2.md W6 Day 6）：
    1. 双驱动引擎构建：本地默认 sqlite:///data/enterprise.db（WAL 并发模式），
       生产经环境变量 DATABASE_URL 一键切换 PostgreSQL 16；
    2. SessionLocal 会话工厂（FastAPI 依赖注入友好：check_same_thread=False）；
    3. 建表 + 幂等种子数据：3 租户（采购部/销售部/法务部）+ 双角色用户
       + 租户 RuleConfig（阈值读自 config/rules.yaml meta，与 V1.0 红线立场一致）
       + 演示审查台账（按合同类型分挂对应部门）。

设计红线：
    ★ 全部操作幂等：init_db 重复调用不报错、种子不翻倍；
    ★ 纯后端基础设施：不 import streamlit/orchestrator 业务流程，
      不 print（日志用 logging 亦可但默认静默）；
    ★ 模型只从 backend.models 导入，禁止在此重复定义表。
"""
import json
import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import yaml

from backend.models import (AuditLog, Base, ContractProject, DiffRecord, ReportShare,
                            RuleConfig, ReviewFinding, ReviewTask, Tenant, User,
                            UserModelConfig, apply_sqlite_pragmas,
                            get_default_database_url)

# 供 routers/worker 等模块 import 的公共符号（保持此导出面稳定）
__all__ = [
    'get_engine', 'get_session_factory', 'init_db', 'seed_demo_data',
    'Base', 'Tenant', 'User', 'ContractProject', 'ReviewTask', 'ReviewFinding',
    'RuleConfig', 'AuditLog', 'UserModelConfig', 'ReportShare', 'DiffRecord',
]

SEED_TENANTS = [
    {'code': 'dept_procurement', 'name': '采购部'},
    {'code': 'dept_sales', 'name': '销售部'},
    {'code': 'dept_legal', 'name': '法务部'},
]
SEED_USERS = [
    {'username': 'specialist', 'display_name': '法务专员', 'role': 'specialist', 'tenant_code': 'dept_legal'},
    {'username': 'admin', 'display_name': '管理员', 'role': 'admin', 'tenant_code': 'dept_legal'},
]

_ROOT_DIR = Path(__file__).resolve().parent.parent
_RULES_YAML_PATH = _ROOT_DIR / 'config' / 'rules.yaml'
_GROUND_TRUTH_PATH = _ROOT_DIR / 'data' / 'ground_truth' / '测试服务合同-标注.json'


def get_engine(database_url: str = None):
    """构建 SQLAlchemy Engine（双驱动）。

    参数:
        database_url: 显式 URL；None 时依次回退环境变量 DATABASE_URL →
                      get_default_database_url()（本地 sqlite）。

    规格细则:
        1. sqlite 方言：connect_args={'check_same_thread': False}
           （FastAPI 多线程/TestClient 必需）+ 调 apply_sqlite_pragmas
           注册 WAL 与外键 PRAGMA；
        2. 其余方言（postgresql 等）：原样 create_engine，不做 sqlite 特化；
        3. echo=False；同一 URL 重复调用允许重建（无全局单例要求，
           SessionFactory 层面持有即可）。
    """
    resolved_url = (
        database_url.strip()
        if (isinstance(database_url, str) and database_url.strip())
        else get_default_database_url()
    )
    if resolved_url.startswith('sqlite'):
        # 若为本地文件 sqlite，确保父目录存在
        if resolved_url.startswith('sqlite:///') and ':memory:' not in resolved_url:
            file_part = resolved_url[len('sqlite:///'):].split('?')[0]
            if file_part:
                Path(file_part).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            resolved_url,
            connect_args={'check_same_thread': False},
            echo=False,
        )
        apply_sqlite_pragmas(engine)
        return engine

    if resolved_url.startswith('postgresql'):
        # T40：PG 生产级连接池（Gemini 硬约束 3——仅非 sqlite 方言启用，
        # 本地 SQLite 单测零回归）：pre_ping 防连接失效 + 长连接回收
        return create_engine(
            resolved_url,
            echo=False,
            pool_pre_ping=True,
            pool_recycle=3600,
        )

    return create_engine(resolved_url, echo=False)


def get_session_factory(engine=None):
    """返回 sessionmaker（SessionLocal）。engine=None 时用 get_engine() 默认引擎。

    约束: expire_on_commit=False（SSE/后台线程在 commit 后仍需读属性）；
    返回的工厂调用即得 Session，供 FastAPI Depends 与 worker 线程使用。
    """
    if engine is None:
        engine = get_engine()
    return sessionmaker(bind=engine, expire_on_commit=False)


def _load_rules_yaml_bundle() -> tuple[dict, dict]:
    """从 config/rules.yaml 加载 meta 阈值与 rule_id -> 规则定义映射。"""
    default_meta = {
        'penalty_max_pct': 20.0,
        'deposit_max_pct': 20.0,
        'payment_max_days': 60,
        'overdue_max_wanfen': 5.0,
        'our_side': '乙方',
        'our_city': '北京市',
    }
    rule_map = {}
    if _RULES_YAML_PATH.exists():
        with open(_RULES_YAML_PATH, 'r', encoding='utf-8') as f:
            raw = yaml.safe_load(f) or {}
        yaml_meta = raw.get('meta') or {}
        for k in default_meta:
            if k in yaml_meta and yaml_meta[k] is not None:
                default_meta[k] = yaml_meta[k]
        for r in (raw.get('rules') or []):
            if isinstance(r, dict) and r.get('id'):
                rule_map[r['id']] = r
    return default_meta, rule_map


def _load_ground_truth_expected() -> list[dict]:
    """从 data/ground_truth/测试服务合同-标注.json 读取 13 处真实风险埋点。"""
    if _GROUND_TRUTH_PATH.exists():
        with open(_GROUND_TRUTH_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f) or {}
        expected = data.get('expected') or []
        if isinstance(expected, list) and expected:
            return expected
    return [
        {'rule_id': 'penalty_over_limit', 'where': '第五条', 'note': '违约金50%>20%'},
        {'rule_id': 'deposit_over_limit', 'where': '第三条', 'note': '定金30%>20%'},
        {'rule_id': 'overdue_rate_high', 'where': '第五条', 'note': '日万分之八>万分之五'},
        {'rule_id': 'payment_days_over', 'where': '第三条', 'note': '180日>60日'},
        {'rule_id': 'jurisdiction_external', 'where': '第十条', 'note': '上海法院,我方北京'},
        {'rule_id': 'unilateral_termination', 'where': '第六条', 'note': '随时解除'},
        {'rule_id': 'one_side_exemption', 'where': '第七条', 'note': '概不负责'},
        {'rule_id': 'auto_renewal', 'where': '第八条', 'note': '自动顺延'},
        {'rule_id': 'ip_ownership', 'where': '第四条', 'note': '知识产权归甲方,我方乙方'},
        {'rule_id': 'blank_unfilled', 'where': '签署栏', 'note': '空白栏3处'},
        {'rule_id': 'amount_mismatch', 'where': '第二条', 'note': '伍拾万 vs 480000'},
        {'rule_id': 'missing_force_majeure', 'where': '全篇', 'note': '无不可抗力条款'},
        {'rule_id': 'missing_acceptance', 'where': '全篇', 'note': '无验收条款'},
    ]


def _build_finding_dict(gt_item: dict, rule_map: dict, pos_idx: int, status: str = 'active') -> dict:
    """结合 ground_truth 埋点项与 rules.yaml 元信息组装单条 ReviewFinding 字典。"""
    rid = gt_item['rule_id']
    where = gt_item.get('where', '第一条')
    note = gt_item.get('note', '')
    r_info = rule_map.get(rid, {})

    r_name = r_info.get('name', rid)
    severity = r_info.get('severity', 'medium')
    category = r_info.get('category', '合规审查')
    legal_basis = r_info.get('legal_basis', '《中华人民共和国民法典》合同编')
    suggestion = r_info.get('suggestion', '建议按公司红线标准修订该条款')

    quote_text = '' if where == '全篇' else f"{where}原文摘录（{note}）"
    msg_text = f"检出【{r_name}】风险（{note}）"

    return {
        'rule_id': rid,
        'rule_name': r_name,
        'severity': severity,
        'category': category,
        'legal_basis': legal_basis,
        'clause_no': where,
        'quote': quote_text,
        'message': msg_text,
        'suggestion': suggestion,
        'pos': -1 if where == '全篇' else pos_idx * 120,
        'status': status,
    }


def seed_demo_data(session) -> dict:
    """幂等写入演示种子数据，返回统计 dict：
    {'tenants': int, 'users': int, 'rule_configs': int, 'tasks': int, 'findings': int}
    （计数为本次调用实际新建的行数；已存在时对应项为 0。）
    """
    counts = {
        'tenants': 0,
        'users': 0,
        'rule_configs': 0,
        'tasks': 0,
        'findings': 0,
    }

    # 1. 幂等写入 3 个租户
    tenant_by_code = {}
    for t_spec in SEED_TENANTS:
        existing_t = session.query(Tenant).filter_by(code=t_spec['code']).first()
        if existing_t is None:
            existing_t = Tenant(code=t_spec['code'], name=t_spec['name'])
            session.add(existing_t)
            session.flush()
            counts['tenants'] += 1
        tenant_by_code[t_spec['code']] = existing_t

    # 2. 幂等写入 2 个双角色用户
    user_by_name = {}
    for u_spec in SEED_USERS:
        existing_u = session.query(User).filter_by(username=u_spec['username']).first()
        if existing_u is None:
            target_tenant = tenant_by_code[u_spec['tenant_code']]
            existing_u = User(
                username=u_spec['username'],
                display_name=u_spec['display_name'],
                role=u_spec['role'],
                tenant_id=target_tenant.id,
            )
            session.add(existing_u)
            session.flush()
            counts['users'] += 1
        user_by_name[u_spec['username']] = existing_u

    # 3. 幂等写入每租户 1 条 RuleConfig（阈值读自 config/rules.yaml 的 meta 段）
    meta_vals, rule_map = _load_rules_yaml_bundle()
    for t_code, tenant_obj in tenant_by_code.items():
        existing_rc = session.query(RuleConfig).filter_by(tenant_id=tenant_obj.id).first()
        if existing_rc is None:
            rc = RuleConfig(
                tenant_id=tenant_obj.id,
                penalty_max_pct=float(meta_vals['penalty_max_pct']),
                deposit_max_pct=float(meta_vals['deposit_max_pct']),
                payment_max_days=int(meta_vals['payment_max_days']),
                overdue_max_wanfen=float(meta_vals['overdue_max_wanfen']),
                our_side=str(meta_vals['our_side']),
                our_city=str(meta_vals['our_city']),
                disabled_rule_ids=[],
                custom_rules=[],
            )
            session.add(rc)
            session.flush()
            counts['rule_configs'] += 1

    # T59 生产零演示台账开关：SEED_DEMO_DATA=0 时仅保留基础租户/账号/规则配置，跳过预设演示任务与发现
    raw_seed_demo = os.environ.get('SEED_DEMO_DATA', '').strip().lower()
    if raw_seed_demo in ('0', 'false', 'no', 'off'):
        return counts

    # 4. 幂等写入演示台账及对应 ReviewFinding（按合同类型分挂对应部门）
    gt_items = _load_ground_truth_expected()

    demo_tasks_spec = [
        {
            'title': '测试服务合同-含风险样本（V1.0基准验证）',
            'file_name': '测试服务合同-含风险样本.docx',
            'file_path': 'data/sample_contracts/测试服务合同-含风险样本.docx',
            'contract_type': '服务合同',
            'mode': 'llm',
            'status': 'done',
            'current_step': 'REPORT',
            'pages': 4,
            'chars': 2680,
            'cost': 0.0093,
            'elapsed_sec': 14.6,
            'error_msg': None,
            'tenant_code': 'dept_legal',
            'creator_name': 'specialist',
            'finding_specs': [
                (gt_items[0], 'confirmed'),
                (gt_items[2], 'active'),
                (gt_items[8], 'active'),
                (gt_items[9], 'active'),
            ],
        },
        {
            'title': '星辰科技服务器设备采购合同（采购-01）',
            'file_name': '采购-01.docx',
            'file_path': 'data/corpus/采购-01.docx',
            'contract_type': '采购合同',
            'mode': 'rules',
            'status': 'done',
            'current_step': 'REPORT',
            'pages': 6,
            'chars': 4120,
            'cost': 0.0,
            'elapsed_sec': 0.42,
            'error_msg': None,
            'tenant_code': 'dept_procurement',
            'creator_name': 'specialist',
            'finding_specs': [
                (gt_items[10], 'active'),
                (gt_items[3], 'active'),
                (gt_items[12], 'suppressed'),
            ],
        },
        {
            'title': '云智软件企业版年度销售合同（销售-01）',
            'file_name': '销售-01.docx',
            'file_path': 'data/corpus/销售-01.docx',
            'contract_type': '销售合同',
            'mode': 'llm',
            'status': 'done',
            'current_step': 'REPORT',
            'pages': 8,
            'chars': 5890,
            'cost': 0.0112,
            'elapsed_sec': 19.8,
            'error_msg': None,
            'tenant_code': 'dept_sales',
            'creator_name': 'specialist',
            'finding_specs': [
                (gt_items[4], 'active'),
                (gt_items[6], 'active'),
                (gt_items[7], 'suppressed'),
            ],
        },
        {
            'title': '大模型算法联合研发保密协议（NDA-01）',
            'file_name': 'NDA-01.docx',
            'file_path': 'data/corpus/NDA-01.docx',
            'contract_type': 'NDA',
            'mode': 'rules',
            'status': 'done',
            'current_step': 'REPORT',
            'pages': 3,
            'chars': 1950,
            'cost': 0.0,
            'elapsed_sec': 0.28,
            'error_msg': None,
            'tenant_code': 'dept_legal',
            'creator_name': 'admin',
            'finding_specs': [
                (gt_items[5], 'active'),
                (gt_items[11], 'active'),
                (gt_items[9], 'active'),
            ],
        },
    ]

    for t_spec in demo_tasks_spec:
        existing_task = session.query(ReviewTask).filter_by(title=t_spec['title']).first()
        if existing_task is not None:
            continue

        f_dicts = [
            _build_finding_dict(gt_item, rule_map, idx + 1, status=f_status)
            for idx, (gt_item, f_status) in enumerate(t_spec['finding_specs'])
        ]
        h_cnt = sum(1 for fd in f_dicts if fd['severity'] == 'high')
        m_cnt = sum(1 for fd in f_dicts if fd['severity'] == 'medium')
        l_cnt = sum(1 for fd in f_dicts if fd['severity'] == 'low')

        tenant_obj = tenant_by_code[t_spec['tenant_code']]
        creator_obj = user_by_name[t_spec['creator_name']]

        new_task = ReviewTask(
            title=t_spec['title'],
            file_name=t_spec['file_name'],
            file_path=t_spec['file_path'],
            contract_type=t_spec['contract_type'],
            mode=t_spec['mode'],
            status=t_spec['status'],
            current_step=t_spec['current_step'],
            pages=t_spec['pages'],
            chars=t_spec['chars'],
            high_count=h_cnt,
            medium_count=m_cnt,
            low_count=l_cnt,
            cost=t_spec['cost'],
            elapsed_sec=t_spec['elapsed_sec'],
            error_msg=t_spec['error_msg'],
            tenant_id=tenant_obj.id,
            creator_id=creator_obj.id,
        )
        session.add(new_task)
        session.flush()
        counts['tasks'] += 1

        for fd in f_dicts:
            rf = ReviewFinding(
                task_id=new_task.id,
                rule_id=fd['rule_id'],
                rule_name=fd['rule_name'],
                severity=fd['severity'],
                category=fd['category'],
                legal_basis=fd['legal_basis'],
                clause_no=fd['clause_no'],
                quote=fd['quote'],
                message=fd['message'],
                suggestion=fd['suggestion'],
                pos=fd['pos'],
                status=fd['status'],
            )
            session.add(rf)
            counts['findings'] += 1
        session.flush()

    return counts


def _run_lightweight_migrations(engine) -> None:
    """轻量迁移：为已存在的旧表补新增列（create_all 只建新表不改旧表）。

    每条迁移幂等——列已存在时 ALTER 报错被静默吞掉。新库由 create_all
    直接带全列，此处等于空操作。"""
    from sqlalchemy import text
    is_pg = getattr(engine.dialect, 'name', '') == 'postgresql'
    bool_true = 'TRUE' if is_pg else '1'
    dt_type = 'TIMESTAMP' if is_pg else 'DATETIME'

    statements = [
        # v2.0.8：qa_sessions 会话标题自定义标记（重命名保护）
        "ALTER TABLE qa_sessions ADD COLUMN title_custom BOOLEAN DEFAULT 0",
        # T42：users 表生产级密码哈希列（可空，空值兼容演示模式）
        "ALTER TABLE users ADD COLUMN password_hash VARCHAR(128)",
        # T48：rule_configs 表部门自定义双模红线规则列表（JSON 数组）
        "ALTER TABLE rule_configs ADD COLUMN custom_rules JSON",
        # T70：review_tasks 表我方立场与业务场景列
        "ALTER TABLE review_tasks ADD COLUMN our_side VARCHAR(16)",
        "ALTER TABLE review_tasks ADD COLUMN business_scene VARCHAR(32) DEFAULT 'general'",
        # T70-A：租户级我方公司名称 + 任务原始立场描述及结构化解析结果
        "ALTER TABLE rule_configs ADD COLUMN our_company VARCHAR(128)",
        "ALTER TABLE review_tasks ADD COLUMN stance_input TEXT",
        "ALTER TABLE review_tasks ADD COLUMN stance_parsed JSON",
        # T79：部门启停与账号治理列（兼容 SQLite 与 PostgreSQL）
        f"ALTER TABLE tenants ADD COLUMN is_active BOOLEAN DEFAULT {bool_true}",
        f"ALTER TABLE tenants ADD COLUMN updated_at {dt_type}",
        f"ALTER TABLE users ADD COLUMN is_active BOOLEAN DEFAULT {bool_true}",
        "ALTER TABLE users ADD COLUMN token_version INTEGER DEFAULT 1",
        f"ALTER TABLE users ADD COLUMN last_login_at {dt_type}",
        f"ALTER TABLE users ADD COLUMN created_at {dt_type}",
        f"ALTER TABLE users ADD COLUMN updated_at {dt_type}",
        # T80：review_tasks 绑定合同主任务与多版本元数据（兼容 SQLite 与 PostgreSQL）
        "ALTER TABLE review_tasks ADD COLUMN project_id INTEGER",
        "ALTER TABLE review_tasks ADD COLUMN version_no INTEGER DEFAULT 1",
        "ALTER TABLE review_tasks ADD COLUMN version_label VARCHAR(64)",
        "ALTER TABLE review_tasks ADD COLUMN version_note VARCHAR(256)",
        # T84：user_model_configs 自定义模型计价列（元 / 百万 Tokens，兼容 SQLite 与 PostgreSQL）
        "ALTER TABLE user_model_configs ADD COLUMN flash_prompt_price FLOAT DEFAULT 0.0",
        "ALTER TABLE user_model_configs ADD COLUMN flash_completion_price FLOAT DEFAULT 0.0",
        "ALTER TABLE user_model_configs ADD COLUMN flagship_prompt_price FLOAT DEFAULT 0.0",
        "ALTER TABLE user_model_configs ADD COLUMN flagship_completion_price FLOAT DEFAULT 0.0",
    ]
    for stmt in statements:
        try:
            with engine.connect() as conn:
                conn.execute(text(stmt))
                conn.commit()
        except Exception:
            # 列已存在（或方言差异）→ 静默跳过，迁移幂等
            continue

    backfill_statements = [
        f"UPDATE tenants SET is_active = {bool_true} WHERE is_active IS NULL",
        "UPDATE tenants SET updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL",
        f"UPDATE users SET is_active = {bool_true} WHERE is_active IS NULL",
        "UPDATE users SET token_version = 1 WHERE token_version IS NULL",
        "UPDATE users SET created_at = COALESCE(created_at, CURRENT_TIMESTAMP) WHERE created_at IS NULL",
        "UPDATE users SET updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL",
        "UPDATE review_tasks SET version_no = 1 WHERE version_no IS NULL",
        "UPDATE user_model_configs SET flash_prompt_price = 0.0 WHERE flash_prompt_price IS NULL",
        "UPDATE user_model_configs SET flash_completion_price = 0.0 WHERE flash_completion_price IS NULL",
        "UPDATE user_model_configs SET flagship_prompt_price = 0.0 WHERE flagship_prompt_price IS NULL",
        "UPDATE user_model_configs SET flagship_completion_price = 0.0 WHERE flagship_completion_price IS NULL",
    ]
    for stmt in backfill_statements:
        try:
            with engine.connect() as conn:
                conn.execute(text(stmt))
                conn.commit()
        except Exception:
            continue


def _backfill_legacy_projects(engine) -> int:
    """T80 存量任务幂等回填：对 project_id IS NULL 的历史 ReviewTask 逐条补建 1:1 ContractProject。

    说明：放于 init_db() 末尾，不改动 seed_demo_data() 返回的 5 键统计字典，保障既有幂等测试零回归。
    """
    from datetime import datetime

    SessionLocal = get_session_factory(engine)
    session = SessionLocal()
    created = 0
    try:
        orphans = (
            session.query(ReviewTask)
            .filter(ReviewTask.project_id.is_(None))
            .order_by(ReviewTask.id.asc())
            .all()
        )
        if not orphans:
            return 0
        for task in orphans:
            now_ts = task.created_at or datetime.now()
            proj = ContractProject(
                title=(task.title or task.file_name or f"合同任务 #{task.id}")[:256],
                biz_status='in_review',
                final_task_id=None,
                tenant_id=task.tenant_id,
                creator_id=task.creator_id,
                our_side=getattr(task, 'our_side', None),
                business_scene=getattr(task, 'business_scene', None) or 'general',
                created_at=now_ts,
                updated_at=now_ts,
            )
            session.add(proj)
            session.flush()
            task.project_id = proj.id
            ver_no = int(getattr(task, 'version_no', None) or 1)
            task.version_no = ver_no if ver_no >= 1 else 1
            if not getattr(task, 'version_label', None):
                task.version_label = f"V{task.version_no}"
            created += 1
        session.commit()
        return created
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db(database_url: str = None, seed: bool = True):
    """初始化数据库：建全部表 + 轻量迁移 +（seed=True 时）写种子数据 + 存量主任务回填，返回 Engine。"""
    engine = get_engine(database_url)
    Base.metadata.create_all(engine)
    _run_lightweight_migrations(engine)

    if seed:
        SessionLocal = get_session_factory(engine)
        session = SessionLocal()
        try:
            seed_demo_data(session)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    _backfill_legacy_projects(engine)
    return engine