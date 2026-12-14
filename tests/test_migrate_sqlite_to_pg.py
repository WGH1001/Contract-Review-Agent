# -*- coding: utf-8 -*-
"""T40 · 迁移核心函数单元测试（方言无关：sqlite→sqlite 内存库，无需 PG）。

验证 run_migration 的拷贝完整性、对账一致性、幂等（truncate 重跑）与
外键依赖序——PG 专属的序列校正在双容器联调阶段验证。
"""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base
from backend.models import (AuditLog, ContractProject, DiffRecord, QaSession, ReportShare,
                            ReviewFinding, ReviewTask, RuleConfig, Tenant, User, UserModelConfig)
from scripts.migrate_sqlite_to_pg import run_migration, verify


@pytest.fixture()
def two_engines():
    src = create_engine('sqlite://')
    dst = create_engine('sqlite://')
    Base.metadata.create_all(src)
    Base.metadata.create_all(dst)
    yield src, dst


def _seed_src(src_engine):
    """在源库种入覆盖全部 11 张表的最小数据集（外键链完整，含 final_task_id 回填、diff_records 与 user_model_configs）。"""
    s = sessionmaker(bind=src_engine)()
    tenant = Tenant(id=1, name='法务部', code='dept_legal')
    user = User(id=1, username='specialist', display_name='法务专员',
                role='specialist', tenant_id=1)
    user_cfg = UserModelConfig(
        id=1, user_id=1, provider_name='DeepSeek',
        base_url='https://api.deepseek.com/v1', api_key_cipher='enc-cipher-1',
        model_flash='deepseek-flash', model_flagship='deepseek-v4-pro',
        supports_reasoning_effort=False,
        flash_prompt_price=0.002, flash_completion_price=0.008,
        flagship_prompt_price=0.01, flagship_completion_price=0.03,
        enabled=True,
    )
    rule = RuleConfig(id=1, tenant_id=1)
    project = ContractProject(
        id=1,
        title='迁移测试合同主任务',
        customer_name='星海科技股份有限公司',
        sales_owner='张三',
        signer_name='李四',
        biz_status='completed',
        final_task_id=1,
        tenant_id=1,
        creator_id=1,
        our_side='乙方',
        business_scene='software_service',
    )
    task = ReviewTask(id=1, project_id=1, version_no=1, version_label='V1',
                      title='迁移测试任务', file_name='a.docx',
                      file_path='data/uploads/a.docx', status='done',
                      mode='llm', tenant_id=1, creator_id=1,
                      high_count=1, medium_count=0, low_count=0)
    finding = ReviewFinding(id=1, task_id=1, rule_id='penalty_over_limit',
                            rule_name='违约金过高', severity='high',
                            quote='违约金为合同总额的 45%',
                            message='违约金比例超过法定上限，建议调减',
                            status='active')
    audit = AuditLog(id=1, user_name='specialist', role='specialist',
                     tenant_id=1, action='login', target='user:specialist')
    qa = QaSession(id=1, task_id=1, tenant_id=1, username='specialist',
                   title='迁移测试会话', messages=[{'role': 'user', 'text': 'q'}],
                   title_custom=True)
    share = ReportShare(id=1, token='mig_tok_001', task_id=1, tenant_id=1,
                        creator_id=1, title='迁移分享',
                        selected_finding_ids=[1], domain_filter='财务账',
                        expires_at=datetime.now() + timedelta(days=7),
                        revoked=False, view_count=2)
    diff_rec = DiffRecord(
        id=1, title='V1 vs V2', base_label='V1', target_label='V2',
        base_task_id=1, target_task_id=None, tenant_id=1, creator_id=1,
        creator_name='specialist', overall_similarity=0.82,
        modified_count=2, critical_change_count=1, renumbered_count=0,
        run_rule_check=True,
        summary_json={'overall_similarity': 0.82, 'modified_count': 2},
        result_json={'base_label': 'V1', 'target_label': 'V2', 'items': []},
        assessments_json=[{'item_id': 1, 'clause_label': '违约金', 'rating': 'trap', 'analysis': '偏高', 'counter_proposal': '调减'}],
        assess_model_tier='flash', assess_cost=0.0025,
    )
    for obj in (tenant, user, user_cfg, rule, project, task, diff_rec, finding, audit, qa, share):
        s.add(obj)
    s.commit()
    s.close()


def test_01_run_migration_copies_all_seven_tables(two_engines):
    """① 全量拷贝：全部 11 张表行数一致 + 对账 True + final_task_id 两段回填保真。"""
    src, dst = two_engines
    _seed_src(src)
    counts = run_migration(src, dst)
    assert counts == {'tenants': 1, 'users': 1, 'user_model_configs': 1,
                      'rule_configs': 1, 'contract_projects': 1, 'review_tasks': 1,
                      'diff_records': 1, 'report_shares': 1,
                      'review_findings': 1, 'qa_sessions': 1, 'audit_logs': 1}
    assert verify(src, dst) is True
    d = sessionmaker(bind=dst)()
    proj = d.query(ContractProject).filter_by(id=1).first()
    assert proj is not None
    assert proj.final_task_id == 1
    assert proj.customer_name == '星海科技股份有限公司'
    assert proj.biz_status == 'completed'
    task = d.query(ReviewTask).filter_by(id=1).first()
    assert task is not None and task.project_id == 1 and task.version_no == 1
    d.close()


def test_02_verify_detects_missing_rows(two_engines):
    """② 对账能发现目标缺行（未迁移时 verify 必须为 False）。"""
    src, dst = two_engines
    _seed_src(src)
    assert verify(src, dst) is False


def test_03_truncate_rerun_idempotent(two_engines):
    """③ 幂等：truncate 重跑后行数不翻倍、对账仍 True。"""
    src, dst = two_engines
    _seed_src(src)
    run_migration(src, dst)
    run_migration(src, dst, truncate=True)          # 幂等重跑
    d = sessionmaker(bind=dst)()
    assert d.query(Tenant).count() == 1
    assert d.query(ContractProject).count() == 1
    assert d.query(ContractProject).first().final_task_id == 1
    assert d.query(ReviewFinding).count() == 1
    assert d.query(QaSession).count() == 1
    assert d.query(DiffRecord).count() == 1
    assert d.query(UserModelConfig).count() == 1
    d.close()
    assert verify(src, dst) is True


def test_04_json_and_boolean_fields_survive(two_engines):
    """④ JSON/Boolean/Float 字段经 ORM 直传后内容保真（qa_sessions / report_shares / diff_records / user_model_configs）。"""
    src, dst = two_engines
    _seed_src(src)
    run_migration(src, dst)
    d = sessionmaker(bind=dst)()
    qa = d.query(QaSession).filter_by(id=1).first()
    assert qa.title_custom is True
    assert qa.messages == [{'role': 'user', 'text': 'q'}]
    sh = d.query(ReportShare).filter_by(id=1).first()
    assert sh is not None
    assert sh.token == 'mig_tok_001'
    assert sh.selected_finding_ids == [1]
    assert sh.revoked is False
    assert sh.view_count == 2
    dr = d.query(DiffRecord).filter_by(id=1).first()
    assert dr is not None
    assert dr.title == 'V1 vs V2'
    assert dr.overall_similarity == pytest.approx(0.82)
    assert dr.assess_cost == pytest.approx(0.0025)
    assert dr.assessments_json[0]['rating'] == 'trap'
    uc = d.query(UserModelConfig).filter_by(user_id=1).first()
    assert uc is not None
    assert uc.flash_prompt_price == pytest.approx(0.002)
    assert uc.flagship_completion_price == pytest.approx(0.03)
    d.close()
