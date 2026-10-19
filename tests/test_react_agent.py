# -*- coding: utf-8 -*-
"""T16 单元测试：Agent 四大工具封装与受控 ReAct 循环引擎（共 13 个纯离线 FakeLLM 零 token 用例）。"""
import json

import pytest

from core.feedback import add_feedback, init_db
from core.interfaces import Clause, Finding, LLMResponse, ReviewResult
from core.react_agent import QAResponse, ReActStep, run_legal_qa
import core.tools as tools_mod
from core.tools import (
    TOOL_SPECS,
    run_tool,
    tool_calc_exposure,
    tool_diff_template,
    tool_query_memory,
    tool_search_statutes,
)


# ---------------------------------------------------------------- 辅助固件与 FakeClient
class FakeLLMClient:
    """零 token 离线 FakeLLM：按预设脚本或动态回调依序返回 LLMResponse。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def chat(self, messages, model_tier='flash'):
        self.calls.append({'messages': list(messages), 'model_tier': model_tier})
        if not self._responses:
            raise RuntimeError("FakeLLMClient 预设响应已耗尽")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            content = item(messages)
        elif isinstance(item, dict):
            content = json.dumps(item, ensure_ascii=False)
        else:
            content = str(item)
        return LLMResponse(
            content=content,
            model='fake-glm-flash',
            prompt_tokens=100,
            completion_tokens=50,
            cost_estimate=0.0002,
        )


def _make_sample_review_result() -> tuple[ReviewResult, str]:
    contract_text = (
        "技术采购合同\n"
        "第一条 标的与价款\n本合同总金额为人民币100万元整。\n"
        "第五条 违约责任\n任何一方违约，应向守约方支付合同总额50%的违约金，逾期每日按万分之五计息。\n"
        "第八条 争议解决\n提交甲方所在地人民法院诉讼解决。\n"
    )
    clauses = [
        Clause(no='第一条', title='标的与价款', start=7, end=31),
        Clause(no='第五条', title='违约责任', start=32, end=84),
        Clause(no='第八条', title='争议解决', start=85, end=110),
    ]
    findings = [
        Finding(
            rule_id='penalty_over_limit',
            rule_name='违约金比例过高',
            severity='high',
            category='违约责任',
            legal_basis='《民法典》第五百八十五条',
            clause_no='第五条',
            quote='支付合同总额50%的违约金',
            message='违约金比例50%超过20%上限红线',
            suggestion='建议将违约金比例下调至不超过合同总额的20%。',
            pos=45,
        )
    ]
    res = ReviewResult(
        findings=findings,
        clauses=clauses,
        stats={'document_name': '测试采购合同.docx', 'contract_type': '采购', 'high': 1},
        trace=[],
    )
    return res, contract_text


# ---------------------------------------------------------------- 工具层测试
def test_run_tool_dispatches_all_four_tools(tmp_path):
    """① run_tool 正常分发四大工具，返回结构化 Observation 字符串。"""
    assert set(TOOL_SPECS.keys()) == {
        'search_statutes',
        'diff_template',
        'calc_exposure',
        'query_memory',
    }
    obs1 = run_tool('search_statutes', {'query': '违约金过高调减', 'top_k': 2})
    assert isinstance(obs1, str) and '第五百八十五条' in obs1

    obs2 = run_tool('diff_template', {
        'contract_type': '采购',
        'clause_text': '第十条 违约责任 违约方应支付合同总额50%的违约金。',
    })
    assert isinstance(obs2, str) and '相似度' in obs2

    obs3 = run_tool('calc_exposure', {'contract_amount': 1000000, 'penalty_pct': 20})
    assert isinstance(obs3, str) and '200,000.00' in obs3

    db_file = str(tmp_path / 'empty_fb.db')
    obs4 = run_tool('query_memory', {'db_path': db_file}, tenant_id='dept_procurement')
    assert isinstance(obs4, str) and '当前无历史误报记忆' in obs4


def test_run_tool_invalid_name_or_input_raises():
    """② run_tool 未知工具名抛 ValueError，tool_input 非 dict 抛 TypeError；缺必填项返回失败提示。"""
    with pytest.raises(ValueError):
        run_tool('unknown_tool', {})
    with pytest.raises(TypeError):
        run_tool('search_statutes', ['not_a_dict'])

    missing_obs = run_tool('search_statutes', {})
    assert missing_obs.startswith('工具调用失败：')


def test_calc_exposure_exact_formulas():
    """③ calc_exposure 精确验证四项计算口径：100万×20%=20万；100万×万分之五×90天=45000元；账期成本与年化率。"""
    obs = tool_calc_exposure(
        contract_amount=1000000,
        penalty_pct=20,
        overdue_rate_wanfen=5,
        overdue_days=90,
        payment_days=365,
        annual_capital_cost_pct=8.0,
    )
    # 违约金：1,000,000 * 20% = 200,000.00 元
    assert '200,000.00 元' in obs
    # 逾期利息：1,000,000 * 5/10000 * 90 = 45,000.00 元
    assert '45,000.00 元' in obs
    # 年化逾期成本率：5/10000 * 365 = 0.1825 (18.25%)
    assert '18.25%' in obs
    # 账期365天按8%年化资金占用：80,000.00 元
    assert '80,000.00 元' in obs
    # 仅传金额不传任何计算项时返回提示
    hint_obs = tool_calc_exposure(contract_amount=500000)
    assert '请至少提供' in hint_obs


def test_tool_query_memory_empty_and_populated(tmp_path):
    """④ tool_query_memory 空库返回友好提示，写入误报记录后可按 rule_id 与 keyword 检索且体现 tenant_id。"""
    db_file = str(tmp_path / 'test_feedback.db')
    obs_empty = tool_query_memory(tenant_id='dept_sales', db_path=db_file)
    assert '当前无历史误报记忆' in obs_empty
    assert 'dept_sales' in obs_empty

    init_db(db_file)
    add_feedback('penalty_over_limit', '违约金不超过合同总额20%', 'false_positive', db_path=db_file)
    obs_hit = tool_query_memory(rule_id='penalty_over_limit', tenant_id='dept_sales', db_path=db_file)
    assert 'penalty_over_limit' in obs_hit
    assert 'false_positive' in obs_hit
    assert '共 1 条' in obs_hit


# ---------------------------------------------------------------- ReAct 循环引擎测试
def test_react_single_step_finish():
    """⑤ 单步 finish：FakeLLM 第一步直接输出 finish，steps 恰 1 步且条款引用保留。"""
    review_res, text = _make_sample_review_result()
    fake_client = FakeLLMClient([
        {
            'thought': '问题仅询问第五条违约金现状，已有上下文足够直接回答。',
            'action': 'finish',
            'action_input': {},
            'answer': '合同第五条约定了50%的违约金，明显偏高。',
            'citations': ['第五条'],
        }
    ])
    qa = run_legal_qa("第五条违约金是多少？", review_res, text, client=fake_client, max_steps=3)
    assert isinstance(qa, QAResponse)
    assert len(qa.steps) == 1
    assert qa.steps[0].action == 'finish'
    assert '50%' in qa.answer
    assert qa.citations == ['第五条']


def test_react_two_step_tool_chain_context_injection():
    """⑥ 两步工具链：第一步调用 search_statutes，第二步收到 Observation 并引用第五百八十五条完成回答。"""
    review_res, text = _make_sample_review_result()

    def step2_responder(messages):
        last_user_msg = messages[-1]['content']
        # 验证第一步工具的 Observation 确实注入到了第二步上下文中
        assert '第五百八十五条' in last_user_msg
        return json.dumps({
            'thought': '已从 Observation 获得民法典第五百八十五条条文，现在给出最终答复。',
            'action': 'finish',
            'action_input': {},
            'answer': '依据《中华人民共和国民法典》第五百八十五条，第五条约定的50%违约金过分高于造成的损失，可请求法院适当减少。',
            'citations': ['第五条', '《中华人民共和国民法典》第五百八十五条'],
        }, ensure_ascii=False)

    fake_client = FakeLLMClient([
        {
            'thought': '需要检索民法典关于违约金过高调减的条文。',
            'action': 'search_statutes',
            'action_input': {'query': '违约金过高能否请求调减', 'top_k': 2},
            'answer': '',
        },
        step2_responder,
    ])

    qa = run_legal_qa("违约金50%能不能要求法院调低？", review_res, text, client=fake_client, max_steps=3)
    assert len(qa.steps) == 2
    assert qa.steps[0].action == 'search_statutes'
    assert '第五百八十五条' in qa.steps[0].observation
    assert qa.steps[1].action == 'finish'
    assert '第五条' in qa.citations
    assert '《中华人民共和国民法典》第五百八十五条' in qa.citations


def test_react_max_steps_forced_convergence():
    """⑦ max_steps 硬上限截断：FakeLLM 在步数内持续调工具不 finish，触发强制收敛调用且绝不死循环。"""
    review_res, text = _make_sample_review_result()
    fake_client = FakeLLMClient([
        {
            'thought': '第1步查法规',
            'action': 'search_statutes',
            'action_input': {'query': '违约金', 'top_k': 1},
            'answer': '',
        },
        {
            'thought': '第2步算敞口',
            'action': 'calc_exposure',
            'action_input': {'contract_amount': 1000000, 'penalty_pct': 50},
            'answer': '',
        },
        # 第 3 次为达上限后的强制收敛调用（不计入 max_steps=2 的工具步）
        {
            'thought': '强制收敛输出最终结论',
            'action': 'finish',
            'action_input': {},
            'answer': '综合法规与敞口计算，50%违约金敞口达50万元，建议按第五百八十五条下调。',
            'citations': ['第五条'],
        },
    ])

    qa = run_legal_qa("帮我全面评估第五条风险", review_res, text, client=fake_client, max_steps=2)
    assert len(qa.steps) == 2
    assert len(fake_client.calls) == 3
    assert '50万元' in qa.answer


def test_react_anti_hallucination_citation_filtering():
    """⑧ 防幻觉清洗：FakeLLM 在 citations 中编造未在 Observation 出现的法条和不存在的条款号，必须被清洗剔除。"""
    review_res, text = _make_sample_review_result()
    fake_client = FakeLLMClient([
        {
            'thought': '先检索违约金法条',
            'action': 'search_statutes',
            'action_input': {'query': '违约金过高调减', 'top_k': 1},
            'answer': '',
        },
        {
            'thought': '完成回答并故意混入编造的《刑法》第999条与不存在的第九十九条',
            'action': 'finish',
            'action_input': {},
            'answer': '第五条违约金过高，依据《民法典》第五百八十五条可调减。',
            'citations': [
                '第五条',                          # 合法：存在于 review_result.clauses
                '《民法典》第五百八十五条',        # 合法：存在于步骤1 Observation
                '《民法典》第九百九十九条',        # 编造法条：Observation 中未出现 -> 应被丢弃
                '第九十九条',                      # 编造条款号：合同中不存在 -> 应被丢弃
            ],
        },
    ])

    qa = run_legal_qa("违约金依据是什么？", review_res, text, client=fake_client, max_steps=3)
    assert '第五条' in qa.citations
    assert '《民法典》第五百八十五条' in qa.citations
    assert '《民法典》第九百九十九条' not in qa.citations
    assert '第九十九条' not in qa.citations


def test_react_tool_failure_graceful_continuation(monkeypatch):
    """⑨ 工具内部异常降级：某工具抛异常时转为'工具调用失败'Observation 写入轨迹，ReAct 继续到 finish。"""
    review_res, text = _make_sample_review_result()

    def broken_search(query, top_k=3):
        raise RuntimeError("模拟法规库磁盘读取故障")

    monkeypatch.setattr(tools_mod, 'search_statutes', broken_search)

    fake_client = FakeLLMClient([
        {
            'thought': '尝试调用法规检索',
            'action': 'search_statutes',
            'action_input': {'query': '违约金'},
            'answer': '',
        },
        {
            'thought': '看到法规检索工具报错，改用合同现有第五条信息直接回答',
            'action': 'finish',
            'action_input': {},
            'answer': '虽然法规库暂不可用，但第五条50%违约金超出常规20%上限。',
            'citations': ['第五条'],
        },
    ])

    qa = run_legal_qa("检查第五条", review_res, text, client=fake_client, max_steps=3)
    assert len(qa.steps) == 2
    assert qa.steps[0].observation.startswith("工具调用失败：")
    assert "模拟法规库磁盘读取故障" in qa.steps[0].observation
    assert "50%" in qa.answer


def test_react_token_and_cost_accumulation():
    """⑩ Token 与成本计量：逐次累加每次 LLM 调用的 prompt_tokens / completion_tokens / cost_estimate。"""
    review_res, text = _make_sample_review_result()
    fake_client = FakeLLMClient([
        "```json\n{\"thought\": \"查敞口\", \"action\": \"calc_exposure\", \"action_input\": {\"contract_amount\": 1000000, \"penalty_pct\": 50}, \"answer\": \"\"}\n```",
        "```json\n{\"thought\": \"结束\", \"action\": \"finish\", \"action_input\": {}, \"answer\": \"违约金敞口为50万元。\", \"citations\": [\"第五条\"]}\n```",
    ])
    qa = run_legal_qa("算一下违约金敞口", review_res, text, client=fake_client, max_steps=3)
    # 共调用 2 次 FakeLLMClient，每次 100 prompt + 50 completion + 0.0002 元
    assert qa.prompt_tokens == 200
    assert qa.completion_tokens == 100
    assert qa.cost_estimate == pytest.approx(0.0004)


def test_react_llm_retry_and_service_degradation():
    """⑥-b LLM 调用偶发失败重试 1 次成功；若连续失败则优雅降级返回'服务暂时不可用'。"""
    review_res, text = _make_sample_review_result()
    # 第一次抛错，重试第二次成功
    client_ok = FakeLLMClient([
        RuntimeError("网络抖动超时"),
        {'thought': '重试成功', 'action': 'finish', 'action_input': {}, 'answer': '重试后正常回答。'},
    ])
    qa_ok = run_legal_qa("测试重试", review_res, text, client=client_ok, max_steps=2)
    assert qa_ok.answer == '重试后正常回答。'

    # 连续两次均失败 -> 触发降级人话返回
    client_fail = FakeLLMClient([
        RuntimeError("网关彻底断开1"),
        RuntimeError("网关彻底断开2"),
    ])
    qa_fail = run_legal_qa("测试降级", review_res, text, client=client_fail, max_steps=2)
    assert "服务暂时不可用" in qa_fail.answer


@pytest.mark.parametrize("bad_q", [None, 123, "", "   "])
def test_react_invalid_params_raise(bad_q):
    """⑪ 参数校验：question 空/非str、review_result 非法、max_steps<1 抛对应异常。"""
    review_res, text = _make_sample_review_result()
    with pytest.raises((TypeError, ValueError)):
        run_legal_qa(bad_q, review_res, text)
    with pytest.raises(TypeError):
        run_legal_qa("合法问题", {"not": "ReviewResult"}, text)
    with pytest.raises(ValueError):
        run_legal_qa("合法问题", review_res, text, max_steps=0)

def test_12_parse_json_object_multi_object_raw_decode():
    """⑫ v2.0.6：深思考档偶发「多个连排 JSON 对象」——raw_decode 取第一个完整对象。

    复现：max 档模型一次输出 {calc_exposure 步骤 JSON}\n{后续 JSON}，
    旧 find('{')+rfind('}') 切片导致 json.loads 报 Extra data 全体失败。
    """
    from core.react_agent import _parse_json_object
    multi = (
        '{\n  "thought": "先算敞口",\n  "action": "calc_exposure",\n'
        '  "action_input": {"contract_amount": 480000}\n}\n'
        '{\n  "thought": "再检索",\n  "action": "search_statutes",\n  "action_input": {}\n}'
    )
    obj = _parse_json_object(multi)
    assert obj['action'] == 'calc_exposure'
    assert obj['action_input'] == {'contract_amount': 480000}
    # 单对象与围栏行为不回归
    assert _parse_json_object('{"action": "finish"}')['action'] == 'finish'
    fenced = '```json\n{"thought": "t", "action": "finish", "action_input": {}}\n```'
    assert _parse_json_object(fenced)['action'] == 'finish'


def test_12_parse_json_object_multi_object_raw_decode():
    """⑫ v2.0.6：深思考档偶发「多个连排 JSON 对象」——raw_decode 取第一个完整对象。

    复现：max 档模型一次输出 {calc_exposure 步骤 JSON}\n{后续 JSON}，
    旧 find('{')+rfind('}') 切片导致 json.loads 报 Extra data 全体失败。
    """
    from core.react_agent import _parse_json_object
    multi = (
        '{\n  "thought": "先算敞口",\n  "action": "calc_exposure",\n'
        '  "action_input": {"contract_amount": 480000}\n}\n'
        '{\n  "thought": "再检索",\n  "action": "search_statutes",\n  "action_input": {}\n}'
    )
    obj = _parse_json_object(multi)
    assert obj['action'] == 'calc_exposure'
    assert obj['action_input'] == {'contract_amount': 480000}
    # 单对象与围栏行为不回归
    assert _parse_json_object('{"action": "finish"}')['action'] == 'finish'
    fenced = '```json\n{"thought": "t", "action": "finish", "action_input": {}}\n```'
    assert _parse_json_object(fenced)['action'] == 'finish'
