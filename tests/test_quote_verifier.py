# -*- coding: utf-8 -*-
"""T6 溯源校验验收——真实引用必通过、变形引用必通过、编造引用必拦截。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.quote_verifier import normalize_zh, verify_quote

SOURCE = (
    '第五条 违约责任\n'
    '任何一方违约的，应向守约方支付本合同总价的50%的违约金；'
    '甲方逾期付款的，每逾期一日按万分之八向乙方支付滞纳金。'
)


# ---------- normalize_zh ----------
def test_strip_whitespace():
    assert normalize_zh('违 约\n责\t任　限') == '违约责任限'


def test_fullwidth_to_halfwidth():
    assert normalize_zh('违约金：50％（上限）') == '违约金:50%(上限)'


def test_punct_mapping():
    assert normalize_zh('第一。第二；第三！') == '第一.第二;第三!'
    assert normalize_zh('“引用”与‘单引’') == '"引用"与\'单引\''


def test_idempotent():
    once = normalize_zh('伍拾万元整（¥480,000.00）')
    assert normalize_zh(once) == once


# ---------- verify_quote ----------
def test_exact_quote_passes():
    assert verify_quote('应向守约方支付本合同总价的50%的违约金', SOURCE)


def test_punctuation_mutated_quote_passes():
    """LLM 常见行为：把全角标点改成半角——必须通过。"""
    assert verify_quote('任何一方违约的,应向守约方支付本合同总价的50%的违约金;', SOURCE)


def test_whitespace_mutated_quote_passes():
    assert verify_quote('应向守约方支付 本合同总价的50%的 违约金', SOURCE)


def test_quote_with_book_quotes_passes():
    assert verify_quote('“甲方逾期付款的，每逾期一日按万分之八向乙方支付滞纳金。”', SOURCE)


def test_fabricated_quote_rejected():
    """编造内容（原文没有的条款）必须拦截。"""
    assert not verify_quote('乙方应当无条件退还全部合同价款并支付三倍赔偿', SOURCE)


def test_hallucinated_number_rejected():
    """数字编造（50%说成80%）必须拦截——模糊级也不应救回。"""
    assert not verify_quote('应向守约方支付本合同总价的80%的违约金', SOURCE)


def test_empty_inputs():
    assert not verify_quote('', SOURCE)
    assert not verify_quote('违约金', '')


def test_short_real_quote_passes():
    assert verify_quote('按万分之八向乙方支付滞纳金', SOURCE)


def test_long_source_fuzzy_guard():
    """超长 source 跳过模糊级：编造内容即使相似也拦（性能+安全双保护）。"""
    huge = ('正常条款内容。' * 20000)  # >100000 字符
    assert not verify_quote('完全不存在于原文的编造条款内容xyz', huge)


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
