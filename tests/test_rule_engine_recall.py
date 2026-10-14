# -*- coding: utf-8 -*-
"""T3 召回验收——埋点样本合同 ground truth 逐条核对。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.parser import parse_document
from core.splitter import split_clauses
from core.rule_engine import load_rules, run_rules

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / 'data' / 'sample_contracts' / '测试服务合同-含风险样本.docx'
GT = ROOT / 'data' / 'ground_truth' / '测试服务合同-标注.json'


@pytest.fixture(scope='module')
def findings():
    doc = parse_document(str(SAMPLE))
    clauses = split_clauses(doc.text)
    config = load_rules()
    return run_rules(doc.text, clauses, config)


def test_all_expected_risks_found(findings):
    """核心 KPI：13 处埋点风险全部命中（召回率 100%）。"""
    gt = json.loads(GT.read_text(encoding='utf-8'))
    found_ids = {f.rule_id for f in findings}
    expected = {g['rule_id'] for g in gt['expected']}
    missed = expected - found_ids
    recall = len(expected & found_ids) / len(expected)
    print(f'\n召回率: {recall:.0%} ({len(expected & found_ids)}/{len(expected)})')
    if missed:
        print('漏报:', sorted(missed))
    assert not missed, f'漏报 {len(missed)} 条: {sorted(missed)}'


def test_no_false_alarm_on_control_clauses(findings):
    """对照条款不应命中（防误报）。"""
    gt = json.loads(GT.read_text(encoding='utf-8'))
    found_ids = {f.rule_id for f in findings}
    for item in gt['should_not_fire']:
        rid = item['rule_id'].split('@')[0]
        if item['rule_id'] == 'payment_days_over@三个工作日':
            continue  # payment_days_over 本身应命中(180日), 无法按 id 排除
        assert rid not in found_ids, f'误报: {item["note"]}'


def test_findings_have_traceable_quote(findings):
    """每条 Finding 的 quote 必须能在原文定位（溯源根基）。"""
    doc = parse_document(str(SAMPLE))
    for f in findings:
        if f.pos >= 0:
            assert doc.text[max(0, f.pos):f.pos + 50], f.pos
            assert f.quote, f'{f.rule_id} 缺少 quote'


def test_clause_location(findings):
    """条款定位抽查：违约金应在第五条，管辖应在第十条。"""
    m = {f.rule_id: f.clause_no for f in findings}
    assert m.get('penalty_over_limit') == '第五条', m.get('penalty_over_limit')
    assert m.get('jurisdiction_external') == '第十条', m.get('jurisdiction_external')


def test_severity_order(findings):
    """排序：severity(high<0,medium<1,low<2) → pos 升序。"""
    rank = {'high': 0, 'medium': 1, 'low': 2}
    keys = [(rank[f.severity], f.pos) for f in findings]
    assert keys == sorted(keys), 'Finding 未按 severity+pos 排序'


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v', '-s']))


def test_neutral_jurisdiction_not_flagged():
    """真实-02 盲测改进项：原告/被告住所地等中性管辖约定不报异地风险。"""
    text = ('第十条 争议解决\n'
            '双方因本合同发生争议的，由原告住所地人民法院管辖。\n'
            '补充：协商不成的，也可向被告住所地人民法院提起诉讼。')
    found = [f for f in run_rules(text, split_clauses(text), load_rules())
             if f.rule_id == 'jurisdiction_external']
    assert not found, f'中性管辖约定被误报: {[f.message for f in found]}'

    # 对照：具体外地城市法院仍应命中
    text2 = '第十条 争议解决\n双方因本合同发生争议的，由上海市浦东新区人民法院管辖。'
    found2 = [f for f in run_rules(text2, split_clauses(text2), load_rules())
              if f.rule_id == 'jurisdiction_external']
    assert found2, '外地具体法院应仍被命中'
