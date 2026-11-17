# -*- coding: utf-8 -*-
"""T61 单元测试：自定义红线数值阈值模式（mode='numeric'）+ 演示部门精简（SEED_TENANTS=1）。

覆盖清单：
    1. numeric 规则命中：条款含“违约金比例为合同总金额的25%”、阈值 20、gt → 触发且 message 含实际值与阈值；
    2. 未超阈值不触发：条款为 15%（<=20%）时不产出该 Finding；
    3. 条款无数值静默跳过：锚点命中但条款无数字时不报错、不误报；
    4. numeric 与 keyword 规则共存执行：同次 run_rules 同时检出两类自定义规则；
    5. 非法 numeric（threshold=0 或 custom 模板空正则）被 schemas.CustomRuleItem 与 PUT /api/rules 422 拒绝；
    6. 三租户精简验证：init_db / seed_demo_data 仅创建 1 个租户（dept_legal）與 2 个用户；
    7. 自定义模式 C 取消 20 条上限：25 条 numeric 规则在引擎层全量执行、路由层正常持久化保存。
"""
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from backend.database import SEED_TENANTS, get_session_factory, init_db, seed_demo_data
from backend.main import create_app
from backend.models import RuleConfig, Tenant, User
from backend.schemas import CustomRuleItem
from backend.worker import TaskWorker, reset_worker
from core import rule_engine
from core.splitter import split_clauses


def _prepare_clauses(contract_text: str):
    return split_clauses(contract_text)


def test_01_numeric_rule_triggers_when_exceeding_threshold(tmp_path):
    """① numeric 规则命中：条款含“违约金比例为合同总金额的25%”、阈值 20、gt → 触发且 message 含实际值。"""
    sample_file = tmp_path / "contract_hit.txt"
    sample_file.write_text(
        "第一条 服务标的：乙方为甲方提供系统开发服务。\n"
        "第五条 违约责任：任何一方违约，违约金比例为合同总金额的25%，守约方有权直接扣除。\n",
        encoding="utf-8",
        newline="\n",
    )
    text = sample_file.read_text(encoding="utf-8")
    clauses = _prepare_clauses(text)

    custom_rules = [
        {
            "id": "custom_num_penalty_20",
            "name": "违约金比例超过 20% 预警",
            "mode": "numeric",
            "severity": "high",
            "enabled": True,
            "keywords": ["违约金"],
            "extract_template": "percent",
            "extract_pattern": "",
            "operator": "gt",
            "threshold": 20.0,
            "unit": "%",
            "message": "违约金比例超出部门红线",
            "suggestion": "建议将违约金比例调减至 20% 以内",
            "legal_basis": "部门采购风控红线第3条",
        }
    ]

    findings = rule_engine.run_rules(
        text,
        clauses,
        config={"meta": {}, "rules": []},
        custom_rules=custom_rules,
    )
    assert len(findings) == 1
    hit = findings[0]
    assert hit.rule_id == "custom_num_penalty_20"
    assert hit.severity == "high"
    assert hit.clause_no == "第五条"
    assert "25%" in hit.message
    assert "20%" in hit.message
    assert "实际 25% > 阈值 20%" in hit.message


def test_02_numeric_rule_does_not_trigger_when_within_threshold():
    """② 未超阈值不触发：条款违约金为 15%，阈值 20（operator='gt'）→ 不触发。"""
    text = (
        "第一条 服务内容：乙方按期交付软件成果。\n"
        "第五条 违约责任：违约金比例为合同总金额的15%。\n"
    )
    clauses = _prepare_clauses(text)
    custom_rules = [
        {
            "id": "custom_num_penalty_20",
            "name": "违约金比例超过 20% 预警",
            "mode": "numeric",
            "severity": "high",
            "enabled": True,
            "keywords": ["违约金"],
            "extract_template": "percent",
            "operator": "gt",
            "threshold": 20.0,
            "unit": "%",
        }
    ]
    findings = rule_engine.run_rules(
        text,
        clauses,
        config={"meta": {}, "rules": []},
        custom_rules=custom_rules,
    )
    assert findings == []


def test_03_numeric_rule_silently_skips_clause_without_numbers():
    """③ 条款无数值静默跳过：锚点词命中但无任何可提取数字时静默跳过，不抛异常。"""
    text = (
        "第一条 服务内容：双方严格履行合同。\n"
        "第五条 违约责任：违约方应当向守约方支付合理违约金，具体金额双方另行协商。\n"
    )
    clauses = _prepare_clauses(text)
    custom_rules = [
        {
            "id": "custom_num_no_val",
            "name": "违约金比例预警",
            "mode": "numeric",
            "severity": "medium",
            "enabled": True,
            "keywords": ["违约金"],
            "extract_template": "percent",
            "operator": "gt",
            "threshold": 20.0,
            "unit": "%",
        }
    ]
    findings = rule_engine.run_rules(
        text,
        clauses,
        config={"meta": {}, "rules": []},
        custom_rules=custom_rules,
    )
    assert findings == []


def test_04_numeric_and_keyword_custom_rules_coexist():
    """④ numeric 与 keyword 规则共存执行：同一轮审查同时返回关键词命中与数值阈值命中。"""
    text = (
        "第一条 结算条款：甲方付款账期为验收后 90 天内支付。\n"
        "第二条 免责条款：乙方对第三方索赔概不负责，且最终解释权归乙方所有。\n"
    )
    clauses = _prepare_clauses(text)
    custom_rules = [
        {
            "id": "custom_num_days_60",
            "name": "账期超过 60 天预警",
            "mode": "numeric",
            "severity": "medium",
            "enabled": True,
            "keywords": ["账期", "付款"],
            "extract_template": "days",
            "operator": "gt",
            "threshold": 60.0,
            "unit": "天",
        },
        {
            "id": "custom_kw_final_interp",
            "name": "严禁单方最终解释权",
            "mode": "keyword",
            "severity": "high",
            "enabled": True,
            "logic": "contains_any",
            "keywords": ["最终解释权"],
        },
    ]

    findings = rule_engine.run_rules(
        text,
        clauses,
        config={"meta": {}, "rules": []},
        custom_rules=custom_rules,
    )
    rule_ids = {f.rule_id for f in findings}
    assert rule_ids == {"custom_num_days_60", "custom_kw_final_interp"}
    num_finding = next(f for f in findings if f.rule_id == "custom_num_days_60")
    assert "90天" in num_finding.message
    assert "60天" in num_finding.message


def test_05_invalid_numeric_rule_rejected_by_schema_and_router(tmp_path):
    """⑤ 非法 numeric（threshold<=0 或 custom 模板下 extract_pattern 为空）被 schemas 与路由校验拒绝。"""
    with pytest.raises(ValidationError):
        CustomRuleItem(
            id="bad_num_zero_threshold",
            name="非法零阈值规则",
            mode="numeric",
            severity="high",
            keywords=["违约金"],
            extract_template="percent",
            operator="gt",
            threshold=0.0,
        )

    with pytest.raises(ValidationError):
        CustomRuleItem(
            id="bad_num_empty_custom_pat",
            name="非法空自定义正则规则",
            mode="numeric",
            severity="high",
            keywords=["违约金"],
            extract_template="custom",
            extract_pattern="   ",
            operator="gt",
            threshold=20.0,
        )

    # keyword / nl 模式下 threshold=0 正常放行（向后兼容）
    kw_item = CustomRuleItem(
        id="ok_kw_rule",
        name="正常关键词规则",
        mode="keyword",
        keywords=["霸王条款"],
        threshold=0.0,
    )
    assert kw_item.mode == "keyword"

    # 验证 PUT /api/rules 路由层同样返回 422
    db_file = tmp_path / "t61_router.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=True)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)
    try:
        resp = client.put(
            "/api/rules",
            json={
                "tenant_id": 1,
                "penalty_max_pct": 20.0,
                "deposit_max_pct": 20.0,
                "payment_max_days": 60,
                "overdue_max_wanfen": 5.0,
                "our_side": "乙方",
                "our_city": "北京市",
                "disabled_rule_ids": [],
                "custom_rules": [
                    {
                        "id": "bad_num_0",
                        "name": "零阈值规则",
                        "mode": "numeric",
                        "severity": "high",
                        "keywords": ["违约金"],
                        "extract_template": "percent",
                        "operator": "gt",
                        "threshold": 0,
                    }
                ],
            },
        )
        assert resp.status_code == 422
    finally:
        worker.shutdown(wait=True)
        reset_worker()
        engine.dispose()


def test_06_seed_tenants_restored_three_departments(tmp_path):
    """⑥ 种子建 3 租户（采购/销售/法务）+ 2 用户 + 3 条 RuleConfig，且幂等不翻倍。"""
    assert len(SEED_TENANTS) == 3
    assert {t["code"] for t in SEED_TENANTS} == {"dept_procurement", "dept_sales", "dept_legal"}

    db_file = tmp_path / "t61_seed.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=False)
    SessionLocal = get_session_factory(engine)
    try:
        with SessionLocal() as session:
            c1 = seed_demo_data(session)
            session.commit()
            assert c1["tenants"] == 3
            assert c1["users"] == 2
            assert c1["rule_configs"] == 3

            tenants = session.query(Tenant).all()
            users = session.query(User).all()
            rule_cfgs = session.query(RuleConfig).all()
            assert len(tenants) == 3
            assert {t.code for t in tenants} == {"dept_procurement", "dept_sales", "dept_legal"}
            assert len(users) == 2
            assert len(rule_cfgs) == 3

            # 再次调用幂等为 0
            c2 = seed_demo_data(session)
            session.commit()
            assert c2["tenants"] == 0
            assert c2["users"] == 0
            assert c2["rule_configs"] == 0
    finally:
        engine.dispose()


def test_07_max_20_custom_rules_limit_applies_to_numeric(tmp_path):
    """⑦ 取消确定性自定义规则 20 条上限：25 条 numeric 规则引擎全量执行，路由层 21+ 条正常保存返回 200。"""
    text = "第五条 违约责任：违约金比例为合同总额的50%。"
    clauses = _prepare_clauses(text)

    twenty_five_numeric_rules = [
        {
            "id": f"num_rule_{i}",
            "name": f"数值规则_{i}",
            "mode": "numeric",
            "severity": "medium",
            "enabled": True,
            "keywords": ["违约金"],
            "extract_template": "percent",
            "operator": "gt",
            "threshold": float(i),
            "unit": "%",
        }
        for i in range(1, 26)
    ]

    findings = rule_engine.run_rules(
        text,
        clauses,
        config={"meta": {}, "rules": []},
        custom_rules=twenty_five_numeric_rules,
    )
    assert len(findings) == 25
    assert "num_rule_25" in {f.rule_id for f in findings}

    # 路由层提交 21 条 numeric 规则 -> 正常保存 200
    db_file = tmp_path / "t61_limit.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=True)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)
    try:
        resp = client.put(
            "/api/rules",
            json={
                "tenant_id": 1,
                "penalty_max_pct": 20.0,
                "deposit_max_pct": 20.0,
                "payment_max_days": 60,
                "overdue_max_wanfen": 5.0,
                "our_side": "乙方",
                "our_city": "北京市",
                "disabled_rule_ids": [],
                "custom_rules": twenty_five_numeric_rules[:21],
            },
        )
        assert resp.status_code == 200
        assert len(resp.json()["config"]["custom_rules"]) == 21
    finally:
        worker.shutdown(wait=True)
        reset_worker()
        engine.dispose()