# -*- coding: utf-8 -*-
"""T19 单元测试：SQLAlchemy 企业级数据库 6 张 ORM 表与幂等种子数据（共 10 个纯离线用例）。

所有测试均使用内存库或 tmp_path 临时文件库，绝不污染项目 data/enterprise.db。
"""
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
import yaml

from backend.database import (
    AuditLog,
    Base,
    ReviewFinding,
    ReviewTask,
    RuleConfig,
    Tenant,
    User,
    get_engine,
    get_session_factory,
    init_db,
    seed_demo_data,
)
from backend.models import apply_sqlite_pragmas, get_default_database_url

ROOT = Path(__file__).resolve().parent.parent
RULES_YAML = ROOT / 'config' / 'rules.yaml'


def test_create_all_six_tables_exist():
    """① 建表验证：init_db('sqlite:///:memory:') 后 6 张核心表全部存在。"""
    engine = init_db('sqlite:///:memory:', seed=False)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    expected_tables = {
        'tenants',
        'users',
        'review_tasks',
        'review_findings',
        'rule_configs',
        'audit_logs',
    }
    assert expected_tables.issubset(tables)


def test_sqlite_wal_and_foreign_keys_pragmas(tmp_path):
    """② SQLite PRAGMA 验证：文件库连接默认开启 journal_mode=wal 与 foreign_keys=1。"""
    db_file = tmp_path / 'wal_test.db'
    url = f"sqlite:///{db_file.as_posix()}"
    engine = get_engine(url)
    with engine.connect() as conn:
        journal_mode = conn.execute(text("PRAGMA journal_mode")).scalar()
        fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar()
        assert str(journal_mode).lower() == 'wal'
        assert int(fk_enabled) == 1
    engine.dispose()


def test_database_url_env_override(tmp_path, monkeypatch):
    """③ DATABASE_URL 环境变量覆盖：monkeypatch 设置 DATABASE_URL 后 get_engine 与 get_default_database_url 生效。"""
    env_db = tmp_path / 'from_env.db'
    env_url = f"sqlite:///{env_db.as_posix()}"
    monkeypatch.setenv('DATABASE_URL', env_url)

    assert get_default_database_url() == env_url
    engine = init_db(seed=False)
    assert env_db.exists()
    engine.dispose()


def test_get_default_database_url_fallback_when_no_env(monkeypatch):
    """⑨ 默认 URL 回退：无 DATABASE_URL 环境变量时返回指向项目 data/enterprise.db 的 sqlite:/// 路径。"""
    monkeypatch.delenv('DATABASE_URL', raising=False)
    default_url = get_default_database_url()
    assert default_url.startswith('sqlite:///')
    assert default_url.endswith('data/enterprise.db')


def test_seed_demo_data_idempotency(tmp_path):
    """④ 种子数据全程幂等：同一数据库连续两次调用 init_db / seed_demo_data，行数绝不翻倍。"""
    db_url = f"sqlite:///{(tmp_path / 'idempotent.db').as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as s1:
        c1 = (
            s1.query(Tenant).count(),
            s1.query(User).count(),
            s1.query(RuleConfig).count(),
            s1.query(ReviewTask).count(),
            s1.query(ReviewFinding).count(),
        )
        # 第二次直接调用 seed_demo_data，所有新建计数应全为 0
        repeat_stats = seed_demo_data(s1)
        s1.commit()
        assert repeat_stats == {
            'tenants': 0,
            'users': 0,
            'rule_configs': 0,
            'tasks': 0,
            'findings': 0,
        }

    # 再次完整调用 init_db
    init_db(db_url, seed=True)
    with SessionLocal() as s2:
        c2 = (
            s2.query(Tenant).count(),
            s2.query(User).count(),
            s2.query(RuleConfig).count(),
            s2.query(ReviewTask).count(),
            s2.query(ReviewFinding).count(),
        )
    assert c1 == c2
    engine.dispose()


def test_seed_demo_data_completeness_and_roles(tmp_path):
    """⑤ 种子内容完整性：3 租户、2 用户（specialist/admin 双角色）、3 配置、tasks>=4（纯成功台账）、findings>0。

    T47 起 seed_demo_data 移除机房协议/智能客服两个演示任务（用户裁定）——
    失败/排队场景改由演示时人工布防（#18 彩蛋），种子台账只保留成功案例。"""
    db_url = f"sqlite:///{(tmp_path / 'seed_content.db').as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as session:
        tenants = session.query(Tenant).all()
        users = session.query(User).all()
        configs = session.query(RuleConfig).all()
        tasks = session.query(ReviewTask).all()
        findings = session.query(ReviewFinding).all()

        assert len(tenants) == 3
        assert {t.code for t in tenants} == {'dept_procurement', 'dept_sales', 'dept_legal'}
        assert len(users) == 2
        assert {u.role for u in users} == {'specialist', 'admin'}
        assert len(configs) == 3
        assert len(tasks) >= 4
        assert len(findings) > 0

        # T47：种子台账为纯成功态（done）；失败/排队场景由演示操作人工布防
        assert {'done'}.issubset({t.status for t in tasks})
        assert {'rules', 'llm'}.issubset({t.mode for t in tasks})
        # 验证发现覆盖三级严重度与 active/suppressed 状态
        assert {'high', 'medium', 'low'}.issubset({f.severity for f in findings})
        assert {'active', 'suppressed'}.issubset({f.status for f in findings})
    engine.dispose()


def test_rule_config_matches_rules_yaml_meta(tmp_path):
    """⑥ RuleConfig 阈值与 config/rules.yaml 的 meta 段完全一致，disabled_rule_ids JSON 往返为 []。"""
    yaml_meta = yaml.safe_load(RULES_YAML.read_text(encoding='utf-8'))['meta']
    db_url = f"sqlite:///{(tmp_path / 'rule_cfg.db').as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as session:
        for rc in session.query(RuleConfig).all():
            assert rc.penalty_max_pct == pytest.approx(float(yaml_meta['penalty_max_pct']))
            assert rc.deposit_max_pct == pytest.approx(float(yaml_meta['deposit_max_pct']))
            assert rc.payment_max_days == int(yaml_meta['payment_max_days'])
            assert rc.overdue_max_wanfen == pytest.approx(float(yaml_meta['overdue_max_wanfen']))
            assert rc.our_side == yaml_meta['our_side']
            assert rc.our_city == yaml_meta['our_city']
            assert rc.disabled_rule_ids == []
    engine.dispose()


def test_review_finding_relationship_and_cascade_delete(tmp_path):
    """⑦ ReviewFinding 关联与级联删除：task.findings 关系正常，删除父 ReviewTask 后子 findings 自动级联删除。"""
    db_url = f"sqlite:///{(tmp_path / 'cascade.db').as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as session:
        done_task = session.query(ReviewTask).filter_by(status='done').first()
        assert done_task is not None
        task_id = done_task.id
        child_count = len(done_task.findings)
        assert child_count >= 2

        session.delete(done_task)
        session.commit()

        remaining = session.query(ReviewFinding).filter_by(task_id=task_id).count()
        assert remaining == 0
    engine.dispose()


def test_done_tasks_counts_consistent_with_findings(tmp_path):
    """⑧ 大盘统计口径自洽：所有 done 任务的 high/medium/low_count 与其关联 findings 的实际分布严格相等。"""
    db_url = f"sqlite:///{(tmp_path / 'stats_check.db').as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as session:
        done_tasks = session.query(ReviewTask).filter_by(status='done').all()
        assert len(done_tasks) >= 4
        for task in done_tasks:
            actual_high = sum(1 for f in task.findings if f.severity == 'high')
            actual_med = sum(1 for f in task.findings if f.severity == 'medium')
            actual_low = sum(1 for f in task.findings if f.severity == 'low')
            assert task.high_count == actual_high
            assert task.medium_count == actual_med
            assert task.low_count == actual_low
    engine.dispose()


def test_apply_sqlite_pragmas_noop_on_non_sqlite():
    """②-b 非 sqlite 方言保护：传入模拟 postgresql 方言对象时 apply_sqlite_pragmas 安全跳过不报错。"""
    class DummyDialect:
        name = 'postgresql'

    class DummyEngine:
        dialect = DummyDialect()

    # 若未跳过而调用 event.listens_for(DummyEngine()) 会抛异常；安全跳过则正常返回 None
    assert apply_sqlite_pragmas(DummyEngine()) is None