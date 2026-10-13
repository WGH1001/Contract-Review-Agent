# -*- coding: utf-8 -*-
"""T8 报告生成验收——用样本合同的真实审查结果（非假数据）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.report import build_report, save_report, report_bytes
from core.orchestrator import run_review

SAMPLE = Path(__file__).resolve().parents[1] / 'data' / 'sample_contracts' / '测试服务合同-含风险样本.docx'


@pytest.fixture(scope='module')
def result():
    return run_review(str(SAMPLE))


def test_build_returns_document(result):
    d = build_report(result)
    texts = [p.text for p in d.paragraphs]
    assert any('合同风险审查报告' in t for t in texts)
    assert any('仅作签约前初审参考' in t for t in texts)  # 免责正文关键句


def test_report_contains_all_findings(result):
    d = build_report(result)
    all_text = '\n'.join(p.text for p in d.paragraphs) + '\n'.join(
        c.text for t in d.tables for row in t.rows for c in row.cells)
    for f in result.findings:
        assert f.rule_name in all_text, f'{f.rule_name} 未出现在报告中'


def test_report_tables(result):
    d = build_report(result)
    assert len(d.tables) >= 2  # 信息表 + 明细表
    detail = d.tables[-1]
    assert len(detail.rows) == len(result.findings) + 1  # 明细行+表头
    assert '修改建议' in detail.rows[0].cells[-1].text or '建议' in detail.rows[0].cells[-1].text


def test_stats_in_report(result):
    d = build_report(result)
    all_text = '\n'.join(p.text for p in d.paragraphs)
    s = result.stats
    assert f"高风险 {s['high']} 项" in all_text or str(s['high']) in all_text


def test_save_and_bytes(result, tmp_path):
    out = tmp_path / 'r.docx'
    path = save_report(result, str(out))
    assert Path(path).exists() and Path(path).stat().st_size > 5000
    bs = report_bytes(result)
    assert isinstance(bs, bytes) and len(bs) > 5000


def test_empty_findings_report(tmp_path):
    """干净合同（0 风险）也要能出报告。"""
    from core.interfaces import ReviewResult, Clause
    empty = ReviewResult(findings=[], clauses=[Clause('全文', '', 0, 10)],
                         stats={'pages': 1, 'clause_count': 1, 'chars': 10, 'high': 0,
                                'medium': 0, 'low': 0, 'prompt_tokens': 0,
                                'completion_tokens': 0, 'cost': 0.0, 'elapsed_sec': 0.1},
                         trace=[])
    out = tmp_path / 'empty.docx'
    assert Path(save_report(empty, str(out))).exists()
    d = build_report(empty)
    detail = d.tables[-1]
    assert len(detail.rows) == 1  # 只有表头


# ---------------------------------------------------------------- T12 人工确认清单
def _mk_finding(rule_id, severity='high', legal_basis='《民法典》第585条'):
    from core.interfaces import Finding
    return Finding(rule_id, '风险名-' + rule_id, severity, '类别', legal_basis,
                   '第五条', 'quote 原文', '说明-' + rule_id, '建议')


def _mk_result(fs):
    from core.interfaces import ReviewResult, Clause
    return ReviewResult(findings=fs, clauses=[Clause('第五条', '', 0, 10)],
                        stats={'pages': 1, 'clause_count': 1, 'chars': 10,
                               'high': len(fs), 'medium': 0, 'low': 0,
                               'prompt_tokens': 0, 'completion_tokens': 0,
                               'cost': 0.0, 'elapsed_sec': 0.1}, trace=[])


def test_confirm_list_includes_llm_high():
    """llm_ 前缀 + high → 进清单，含条款/风险点/说明/依据。"""
    d = build_report(_mk_result([_mk_finding('llm_cross_clause')]))
    joined = '\n'.join(p.text for p in d.paragraphs)
    assert '需人工确认清单' in joined
    assert '【第五条】风险名-llm_cross_clause' in joined
    assert '说明-llm_cross_clause' in joined
    assert '依据：' in joined


def test_confirm_list_includes_experienced_judgment_rule():
    """规则发现 legal_basis 含"经验判断"且 high → 同样进清单。"""
    fs = [_mk_finding('rule_x', legal_basis='公司经验判断：此类条款历次谈判必踩坑')]
    d = build_report(_mk_result(fs))
    assert any('需人工确认清单' in p.text for p in d.paragraphs)


def test_confirm_list_excludes_normal_rule_and_low_severity():
    """普通依据的高风险规则 / 非 high 的 llm 发现 → 不进清单（仍在明细表）。"""
    fs = [_mk_finding('normal_rule'),
          _mk_finding('llm_low', severity='medium')]
    d = build_report(_mk_result(fs))
    assert not any('需人工确认清单' in p.text for p in d.paragraphs)


def test_confirm_list_order_and_numbering():
    """清单保持 findings 原顺序并编号。"""
    d = build_report(_mk_result([_mk_finding('llm_a'), _mk_finding('llm_b')]))
    texts = [p.text for p in d.paragraphs]
    ia = next(i for i, t in enumerate(texts) if 'llm_a' in t)
    ib = next(i for i, t in enumerate(texts) if 'llm_b' in t)
    assert ia < ib
    assert texts[ia].startswith('1. ') and texts[ib].startswith('2. ')


def test_empty_result_has_no_confirm_section():
    """无命中时整段跳过（干净合同不出现空清单）。"""
    d = build_report(_mk_result([]))
    assert not any('需人工确认清单' in p.text for p in d.paragraphs)


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
