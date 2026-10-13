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


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
