# -*- coding: utf-8 -*-
"""T2 条款切分器验收测试——重点是偏移量完整性（quote 溯源的根基）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.splitter import split_clauses

CONTRACT = (
    "合同标题：服务合同\n"
    "甲方：某某公司 乙方：某某科技\n"
    "第一条 服务内容\n"
    "乙方为甲方开发系统。\n"
    "第二条 合同价款\n"
    "本合同总价为人民币伍拾万元整。\n"
    "第五条 违约责任\n"
    "任何一方违约的应支付赔偿。\n"
)


def test_main_strategy():
    clauses = split_clauses(CONTRACT)
    nos = [c.no for c in clauses]
    assert nos[0] == '首部'
    assert '第一条' in nos and '第二条' in nos and '第五条' in nos
    assert len(clauses) == 4  # 首部 + 3 条


def test_offset_integrity():
    """核心验收：所有 Clause 的区间必须无缝覆盖全文，切片可还原原文。"""
    clauses = split_clauses(CONTRACT)
    stitched = ''.join(CONTRACT[c.start:c.end] for c in clauses)
    assert stitched == CONTRACT, '切分区间必须无缝连续覆盖全文'
    for c in clauses:
        assert c.start < c.end
        if c.no not in ('首部',):
            assert CONTRACT[c.start:c.end].lstrip().startswith('第'), f'{c.no} 切片未对齐条款头'


def test_titles():
    m = {c.no: c.title for c in split_clauses(CONTRACT)}
    assert m['第一条'] == '服务内容'
    assert m['第二条'] == '合同价款'
    assert m['第五条'] == '违约责任'


def test_fallback_no_articles():
    text = '这是一份没有条款号的合同，内容杂乱无章。' * 40
    clauses = split_clauses(text)
    assert len(clauses) >= 2
    assert all(c.no.startswith('段落') for c in clauses)
    assert ''.join(text[c.start:c.end] for c in clauses) == text


def test_single_article_goes_fallback():
    text = '开头内容\n第一条 只有这么一个条款号\n后续没有更多条款'
    clauses = split_clauses(text)
    assert all(c.no.startswith('段落') for c in clauses)


def test_empty_text():
    clauses = split_clauses('')
    assert clauses[0].no == '全文' and clauses[0].start == 0 and clauses[0].end == 0


def test_arabic_and_chinese_numbers():
    text = '第一条 一般规定\n内容A\n第2条 付款方式\n内容B\n第十条 其他约定\n内容C\n'
    nos = [c.no for c in split_clauses(text)]
    assert '第一条' in nos and '第2条' in nos and '第十条' in nos


def test_indent_and_fullwidth_space():
    text = '　第一条 缩进条款\n全角空格开头的条款也能命中。\n第二条 正常条款\n内容\n'
    clauses = split_clauses(text)
    nos = [c.no for c in clauses]
    assert '第一条' in nos and '第二条' in nos


if __name__ == '__main__':
    import pytest
    sys.exit(pytest.main([__file__, '-v']))


def test_signature_block_split():
    """T13：尾部签署栏独立成块，不再挂靠最后一个条款（偏移量仍无缝覆盖）。"""
    text = CONTRACT + "甲方（签字盖章）：\n乙方（签字盖章）：\n签订日期：    年  月  日\n"
    clauses = split_clauses(text)
    nos = [c.no for c in clauses]
    assert nos[-1] == '签署栏', nos
    assert ''.join(text[c.start:c.end] for c in clauses) == text  # 无缝覆盖
    sig = clauses[-1]
    assert '签订日期' in text[sig.start:sig.end]
    fifth = next(c for c in clauses if c.no == '第五条')
    assert '签字盖章' not in text[fifth.start:fifth.end]
