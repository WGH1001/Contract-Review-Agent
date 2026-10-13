# -*- coding: utf-8 -*-
"""T7 LLM 审查模块验收——FakeClient 模拟 LLM，零 token 测闭环逻辑。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.llm_review import (extract_global_context, review_clauses,
                             _parse_json_array, _to_finding)
from core.splitter import split_clauses
from core.interfaces import LLMResponse

TEXT = ('甲方：甲公司 乙方：乙公司\n'
        '第五条 违约责任\n任何一方违约的，应向守约方支付本合同总价的50%的违约金。\n'
        '第六条 保密\n双方对知悉的对方商业秘密负有保密义务。\n')
CLAUSES = split_clauses(TEXT)

GOOD_JSON = ('[{"clause_no":"第五条","severity":"high",'
             '"quote":"应向守约方支付本合同总价的50%的违约金",'
             '"message":"违约金比例畸高","suggestion":"下调至20%以内","legal_basis":"《民法典》第585条"}]')
FENCED_JSON = '```json\n' + GOOD_JSON + '\n```'
FABRICATED = ('[{"clause_no":"第五条","severity":"high",'
              '"quote":"乙方应赔偿合同价款的三倍并承担一切税费",'
              '"message":"编造的风险","suggestion":"x","legal_basis":"x"}]')


class FakeClient:
    """按序返回预设响应的假网关。"""
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, model_tier='flagship'):
        self.calls.append({'tier': model_tier, 'messages': messages})
        if not self.responses:
            raise RuntimeError('预设响应已耗尽')
        content = self.responses.pop(0)
        if isinstance(content, Exception):
            raise content
        return LLMResponse(content=content, model='fake', prompt_tokens=10,
                           completion_tokens=20, cost_estimate=0.001)


def test_parse_json_array_plain():
    assert _parse_json_array(GOOD_JSON)[0]['clause_no'] == '第五条'


def test_parse_json_array_fenced():
    assert len(_parse_json_array(FENCED_JSON)) == 1


def test_parse_json_array_garbage():
    assert _parse_json_array('抱歉，我无法完成该任务。') == []
    assert _parse_json_array('') == []


def test_to_finding_rejects_fabricated_quote():
    item = {'clause_no': '第五条', 'severity': 'high', 'quote': '完全不存在的编造内容xyz',
            'message': 'm', 'suggestion': 's'}
    assert _to_finding(item, TEXT) is None


def test_to_finding_validates_severity():
    item = {'clause_no': '第五条', 'severity': '超高', 'quote': '按万分之八',
            'message': 'm', 'suggestion': 's'}
    f = _to_finding(item, '按万分之八支付滞纳金')
    if f is not None:
        assert f.severity == 'medium'


def test_to_finding_requires_quote_and_message():
    assert _to_finding({'quote': '', 'message': 'm'}, TEXT) is None
    assert _to_finding({'quote': '违约金', 'message': ''}, TEXT) is None


def test_review_clauses_happy_path():
    fc = FakeClient([GOOD_JSON])
    findings = review_clauses(TEXT, CLAUSES, {'甲方': '甲公司'}, fc)
    assert len(findings) == 1
    f = findings[0]
    assert f.rule_id.startswith('llm_')
    assert f.severity == 'high' and f.pos >= 0
    assert '违约金' in f.quote
    # 调用必须走 flash 分档（成本优化 A/B 实测后默认档）+ system 注入了全局信息
    assert fc.calls[0]['tier'] == 'flash'
    assert '全局信息' in fc.calls[0]['messages'][0]['content']


def test_review_clauses_retry_on_zero_yield():
    """第一批产出 0 条时必须重试一次（user 消息带提醒）。"""
    fc = FakeClient(['完全不是JSON的回答', GOOD_JSON])
    findings = review_clauses(TEXT, CLAUSES, {}, fc)
    assert len(findings) == 1
    assert len(fc.calls) == 2
    assert '未通过校验' in fc.calls[1]['messages'][1]['content']


def test_review_clauses_network_error_skipped():
    """整批网络异常：跳过该批，不抛异常。"""
    fc = FakeClient([RuntimeError('连接超时')])
    findings = review_clauses(TEXT, CLAUSES, {}, fc)
    assert findings == []


def test_extract_global_context():
    fc = FakeClient(['[{"甲方":"甲公司","乙方":"乙公司","标的":"软件系统","合同类型":"服务合同"}]'])
    ctx = extract_global_context(TEXT[:6000], fc)
    assert ctx.get('甲方') == '甲公司' and ctx.get('合同类型') == '服务合同'
    assert fc.calls[0]['tier'] == 'flash'


def test_extract_global_context_never_raises():
    fc = FakeClient([RuntimeError('网络错误')])
    ctx = extract_global_context('任何文本', fc)
    assert isinstance(ctx, dict) and ctx.get('甲方') == ''


def test_batching_by_chars():
    """多条款超长文本应拆成多批（calls 数 > 1）。"""
    long_text = TEXT + ('第十条 其他约定\n' + '正常条款内容，并无异常之处。' * 100 + '\n') * 3
    cl = split_clauses(long_text)
    fc = FakeClient([GOOD_JSON, GOOD_JSON, GOOD_JSON])
    review_clauses(long_text, cl, {}, fc)
    assert len(fc.calls) >= 2, f'应拆为多批，实际 {len(fc.calls)} 批'


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
