# -*- coding: utf-8 -*-
"""T18 单元测试：orchestrator / rule_engine / feedback 向后兼容扩展（共 11 个纯离线用例）。"""
import json
from pathlib import Path
import sqlite3

import pytest

from core.feedback import add_feedback, apply_feedback, init_db, load_feedback
from core.interfaces import Finding
from core.orchestrator import run_review
from core.parser import parse_document
from core.rule_engine import load_rules, run_rules
from core.splitter import split_clauses

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DOCX = ROOT / 'data' / 'sample_contracts' / '测试服务合同-含风险样本.docx'
SAMPLE_GT = ROOT / 'data' / 'ground_truth' / '测试服务合同-标注.json'


def test_run_review_v1_default_args_backward_compatible():
    """① run_review 纯规则模式不传任何新参数：行为与 V1.0 完全一致，13 处埋点全命中。"""
    result = run_review(str(SAMPLE_DOCX))
    assert len(result.findings) == 16
    assert result.stats['tenant_id'] == 'default'
    assert 'stripped_head_chars' not in result.stats
    assert 'stripped_tail_chars' not in result.stats

    if SAMPLE_GT.exists():
        gt = json.loads(SAMPLE_GT.read_text(encoding='utf-8'))
        expected_ids = {item['rule_id'] for item in gt.get('expected_findings', [])}
        actual_ids = {f.rule_id for f in result.findings}
        assert expected_ids.issubset(actual_ids)


def test_on_step_callback_event_sequence_rules_mode():
    """② on_step 事件序列：纯规则模式恰为 PARSE -> SPLIT -> RULE_CHECK -> REPORT 各(running, done)。"""
    events = []

    def recorder(step_name, status, detail, elapsed):
        events.append((step_name, status, detail, elapsed))

    res = run_review(str(SAMPLE_DOCX), on_step=recorder)
    assert len(res.findings) == 16

    step_status_pairs = [(e[0], e[1]) for e in events]
    expected_pairs = [
        ('PARSE', 'running'), ('PARSE', 'done'),
        ('SPLIT', 'running'), ('SPLIT', 'done'),
        ('RULE_CHECK', 'running'), ('RULE_CHECK', 'done'),
        ('REPORT', 'running'), ('REPORT', 'done'),
    ]
    assert step_status_pairs == expected_pairs
    for _, status, detail, elapsed in events:
        assert status in ('running', 'done', 'skipped', 'failed')
        assert isinstance(detail, str) and len(detail) > 0
        assert isinstance(elapsed, float) and elapsed >= 0.0


def test_on_step_callback_exception_never_breaks_review():
    """③ 回调健壮性：注入必然抛异常的 on_step 回调，主流程绝不中断且结果完全一致。"""
    def crashing_callback(step_name, status, detail, elapsed):
        raise RuntimeError(f"故意在回调 {step_name}/{status} 中抛出的异常")

    res = run_review(str(SAMPLE_DOCX), on_step=crashing_callback)
    assert len(res.findings) == 16
    assert res.stats['high'] > 0


def test_on_step_emits_failed_when_step_raises(tmp_path):
    """③-b 当某个步骤自身失败（如文件过短触发扫描件拦截）时，先上报 failed 再抛 RuntimeError。"""
    short_txt = tmp_path / "short.txt"
    short_txt.write_text("太短的合同", encoding="utf-8")
    events = []

    with pytest.raises(RuntimeError) as exc_info:
        run_review(str(short_txt), on_step=lambda s, st, d, el: events.append((s, st)))
    assert "PARSE" in str(exc_info.value)
    assert ('PARSE', 'running') in events
    assert ('PARSE', 'failed') in events


def test_preprocess_true_strips_announcement_noise_and_updates_trace_stats(tmp_path):
    """④ preprocess=True + 公告包装样本：事件流含 PREPROCESS，trace 含 meta，stats 含 stripped 键。"""
    ann_head = (
        "证券代码：300888 证券简称：星海科技 公告编号：2026-099\n"
        "本公司及董事会全体成员保证信息披露的内容真实、准确、完整。\n"
        "关于签署重大技术服务合同的公告\n"
    )
    contract_body = (
        "技术服务合同\n"
        "合同编号：HT-2026-100\n"
        "甲方：北京市星海科技有限公司\n"
        "乙方：上海市云端软件有限公司\n\n"
        "第一条 服务内容\n乙方为甲方提供软件开发服务，交付全部源代码。\n\n"
        "第二条 违约责任\n任何一方违约，应向守约方支付合同总额50%的违约金。\n\n"
        "第三条 保密义务\n双方对商业秘密负有保密义务，期限三年。\n\n"
        "第四条 争议解决\n协商不成的，提交上海市浦东新区人民法院诉讼解决。\n"
    )
    ann_tail = (
        "特此公告。\n"
        "备查文件：\n1、董事会决议；\n2、保荐机构关于重大合同的核查意见。\n"
        "北京市星海科技有限公司 董事会\n"
    )
    doc_file = tmp_path / "ann_contract.txt"
    # newline='\n'：禁用 Windows 下 write_text 默认的 \n→\r\n 转换，
    # 保证文件字节数与内存字符串长度一致（否则计数断言差 \r 个数）
    doc_file.write_text(ann_head + contract_body + ann_tail,
                        encoding="utf-8", newline="\n")

    events = []
    res = run_review(
        str(doc_file),
        preprocess=True,
        tenant_id='dept_procurement',
        on_step=lambda s, st, d, el: events.append((s, st)),
    )

    assert ('PREPROCESS', 'running') in events
    assert ('PREPROCESS', 'done') in events
    assert res.stats['tenant_id'] == 'dept_procurement'
    assert res.stats['stripped_head_chars'] == len(ann_head)
    assert res.stats['stripped_tail_chars'] == len(ann_tail)
    assert res.stats['chars'] == len(contract_body)

    prep_traces = [t for t in res.trace if t['step'] == 'PREPROCESS']
    assert len(prep_traces) == 1
    assert prep_traces[0]['meta']['is_announcement'] is True


def test_preprocess_default_false_no_preprocess_event(tmp_path):
    """⑤ preprocess 默认 False：事件流无 PREPROCESS，stats 无 stripped_*_chars 键。"""
    events = []
    res = run_review(str(SAMPLE_DOCX), on_step=lambda s, st, d, el: events.append((s, st)))
    step_names = [s for s, _ in events]
    assert 'PREPROCESS' not in step_names
    assert 'stripped_head_chars' not in res.stats
    assert 'stripped_tail_chars' not in res.stats


def test_run_rules_disabled_rule_ids_filtering():
    """⑥ run_rules disabled_rule_ids：禁用特定规则后对应发现消失、其余保留；禁用全部返回空列表。"""
    doc = parse_document(str(SAMPLE_DOCX))
    clauses = split_clauses(doc.text)
    cfg = load_rules()

    all_findings = run_rules(doc.text, clauses, cfg)
    all_rule_ids = {f.rule_id for f in all_findings}
    assert 'penalty_over_limit' in all_rule_ids

    # 禁用 penalty_over_limit
    filtered = run_rules(doc.text, clauses, cfg, disabled_rule_ids=['penalty_over_limit'])
    filtered_ids = {f.rule_id for f in filtered}
    assert 'penalty_over_limit' not in filtered_ids
    assert len(filtered) == len(all_findings) - sum(
        1 for f in all_findings if f.rule_id == 'penalty_over_limit'
    )

    # 通过 orchestrator.run_review 透传 disabled_rule_ids
    res_via_orch = run_review(str(SAMPLE_DOCX), disabled_rule_ids=list(all_rule_ids))
    assert res_via_orch.findings == []


def test_run_rules_config_none_fallback():
    """⑦ run_rules config=None 兜底：不传 config 与显式传 load_rules() 结果完全等价。
    （Finding 为普通类无 __eq__，逐字段结构化比较，与 V1.0 测试口径一致。）"""
    doc = parse_document(str(SAMPLE_DOCX))
    clauses = split_clauses(doc.text)
    f_explicit = run_rules(doc.text, clauses, load_rules())
    f_default = run_rules(doc.text, clauses)
    assert len(f_explicit) == len(f_default) > 0
    assert [f.__dict__ for f in f_explicit] == [f.__dict__ for f in f_default]


def test_feedback_multi_tenant_isolation(tmp_path):
    """⑧ feedback 双租户隔离：t1 与 t2 各自读写互不可见，t1 的误报记忆绝不抑制 t2 的同类发现。"""
    db_path = str(tmp_path / "tenant_fb.db")
    init_db(db_path)

    quote_shared = "任何一方违约，应向守约方支付合同总额50%的违约金。"
    add_feedback('penalty_over_limit', quote_shared, 'false_positive', db_path=db_path, tenant_id='tenant_a')
    add_feedback('deposit_over_limit', '定金比例为40%', 'confirmed', db_path=db_path, tenant_id='tenant_a')
    add_feedback('penalty_over_limit', '另一条无关条款', 'confirmed', db_path=db_path, tenant_id='tenant_b')

    rows_a = load_feedback(db_path=db_path, tenant_id='tenant_a')
    rows_b = load_feedback(db_path=db_path, tenant_id='tenant_b')
    assert len(rows_a) == 2
    assert len(rows_b) == 1
    assert all(r['tenant_id'] == 'tenant_a' for r in rows_a)
    assert all(r['tenant_id'] == 'tenant_b' for r in rows_b)

    # 构造同 rule_id 同 quote 的 Finding：在 tenant_a 下被抑制，在 tenant_b 下保持 active
    f_for_a = Finding(
        rule_id='penalty_over_limit', rule_name='违约金过高', severity='high',
        category='违约', legal_basis='民法典585', clause_no='第五条',
        quote=quote_shared, message='过高', suggestion='调低', pos=10,
    )
    f_for_b = Finding(
        rule_id='penalty_over_limit', rule_name='违约金过高', severity='high',
        category='违约', legal_basis='民法典585', clause_no='第五条',
        quote=quote_shared, message='过高', suggestion='调低', pos=10,
    )

    active_a, supp_a = apply_feedback([f_for_a], db_path=db_path, tenant_id='tenant_a')
    active_b, supp_b = apply_feedback([f_for_b], db_path=db_path, tenant_id='tenant_b')
    assert len(active_a) == 0 and len(supp_a) == 1
    assert len(active_b) == 1 and len(supp_b) == 0


def test_feedback_legacy_db_idempotent_migration(tmp_path):
    """⑨ 旧库幂等迁移：手工创建无 tenant_id 列的 V1.0 旧表并插入记录，init_db 自动加列并设为 'default'。"""
    db_path = str(tmp_path / "legacy_v1.db")
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE feedback(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id TEXT NOT NULL,
                clause_text TEXT NOT NULL,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute(
            "INSERT INTO feedback (rule_id, clause_text, action, created_at) "
            "VALUES ('penalty_over_limit', '违约金50%', 'false_positive', '2026-10-13 12:00:00')"
        )
        conn.commit()

    # 连续两次调用 init_db 验证幂等性
    init_db(db_path)
    init_db(db_path)

    rows_default = load_feedback(db_path=db_path)
    assert len(rows_default) == 1
    assert rows_default[0]['rule_id'] == 'penalty_over_limit'
    assert rows_default[0]['tenant_id'] == 'default'


def test_run_review_does_not_call_apply_feedback_internally(tmp_path, monkeypatch):
    """⑩ 评测口径零污染：即便默认 feedback 库中存在误报记忆，run_review 也不在内部抑制 findings。"""
    temp_db = tmp_path / "polluted.db"
    init_db(str(temp_db))
    doc = parse_document(str(SAMPLE_DOCX))
    clauses = split_clauses(doc.text)
    base_findings = run_rules(doc.text, clauses, load_rules())
    for f in base_findings:
        add_feedback(f.rule_id, f.quote or '全文', 'false_positive', db_path=str(temp_db))

    import core.feedback as fb_mod
    monkeypatch.setattr(fb_mod, "DB_PATH", temp_db)

    res = run_review(str(SAMPLE_DOCX))
    assert len(res.findings) == 16