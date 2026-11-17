# -*- coding: utf-8 -*-
"""T70 专项验收测试：四维业务筛选 + 立场/业务场景注入 + 会议新规则 + WorkBuddy 误报修复（v2.0.35）。"""
import csv
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
import pytest

from backend.database import get_engine, get_session_factory, init_db
from backend.main import create_app
from backend.models import RuleConfig, Tenant
from backend.worker import TaskWorker
from core import llm_gateway as llm_gateway_mod
from core import orchestrator as orch_mod
from core.domain_classifier import REVIEW_DOMAINS, classify_finding_domain
from core.interfaces import LLMResponse
from core.llm_review import _to_finding
from core.rule_engine import load_rules, run_rules
from core.splitter import split_clauses
from core.stance_resolver import extract_contract_parties, resolve_stance


class _FakeStanceClient:
    def __init__(self, payload: list[dict]):
        self.payload = payload
        self.calls: list[dict] = []

    def chat(self, messages, model_tier='flash'):
        self.calls.append({'tier': model_tier, 'messages': messages})
        if len(self.calls) == 1:
            return LLMResponse(
                content='[{"甲方":"甲公司","乙方":"乙云公司","标的":"MaaS平台服务","合同类型":"服务合同"}]',
                model='fake-flash',
                prompt_tokens=20,
                completion_tokens=20,
                cost_estimate=0.0001,
            )
        return LLMResponse(
            content=json.dumps(self.payload, ensure_ascii=False),
            model='fake-flash',
            prompt_tokens=60,
            completion_tokens=40,
            cost_estimate=0.0004,
        )

    def total_usage(self):
        return {'prompt_tokens': 80, 'completion_tokens': 60, 'cost': 0.0005}


def test_01_four_domain_classifier_all_rules_and_llm_fallback():
    """① 全部 23 条内置规则及 LLM 语义风险均可稳定归口至四大业务维度之一。"""
    cfg = load_rules()
    assert len(cfg['rules']) == 23
    for r in cfg['rules']:
        dom = classify_finding_domain(r['id'], r.get('category', ''), r.get('name', ''), r.get('message', ''))
        assert dom in REVIEW_DOMAINS, (r['id'], dom)

    text = '第五条 付款方式\n甲方应于每月5日前结清上月Token服务费并按期开具增值税专用发票。'
    # LLM 显式带 domain='财务账'
    f1 = _to_finding(
        {
            'clause_no': '第五条',
            'severity': 'medium',
            'domain': '财务账',
            'quote': '甲方应于每月5日前结清上月Token服务费并按期开具增值税专用发票',
            'message': '结算与发票时间衔接偏紧',
            'suggestion': '明确对账周期与开票时限',
        },
        text,
    )
    assert f1 is not None
    assert f1.category == '财务账'

    # 未带 domain 时依据风险文本关键词兜底分类
    f2 = _to_finding(
        {
            'clause_no': '第五条',
            'severity': 'high',
            'quote': '结清上月Token服务费',
            'message': '单方调价且涉及服务费退费争议风险',
            'suggestion': '明确通知期',
        },
        text,
    )
    assert f2 is not None
    assert f2.category == '财务账'


def test_02_ai_model_check_sensitivity_tiers_and_placeholder_fix():
    """② 模型敏感性分层（GPT/OpenAI 等高危 vs GLM/DeepSeek 提示）且彻底修复 {val} 未替换问题。"""
    cfg = load_rules()
    text_sens = (
        '第一条 技术服务\n'
        '乙方平台对接 OpenAI 的 GPT-4 与 Claude 大模型接口为客户提供问答能力，需明确SLA与数据安全及发票开具与保密争议解决法院管辖。\n'
    )
    findings_sens = run_rules(text_sens, split_clauses(text_sens), cfg, our_side='乙方', business_scene='software_service')
    hits_sens = [f for f in findings_sens if f.rule_id == 'ai_model_check']
    assert len(hits_sens) == 1
    assert hits_sens[0].severity == 'high'
    assert '{val}' not in hits_sens[0].message
    assert 'GPT' in hits_sens[0].message or 'OpenAI' in hits_sens[0].message

    text_dom = (
        '第一条 技术服务\n'
        '乙方采用 GLM Coding Plan 与 DeepSeek 国产模型提供推理，具备SLA、数据安全、发票及保密和不可抗力、北京市法院管辖。\n'
    )
    findings_dom = run_rules(text_dom, split_clauses(text_dom), cfg, our_side='乙方', business_scene='software_service')
    hits_dom = [f for f in findings_dom if f.rule_id == 'ai_model_check']
    assert len(hits_dom) == 1
    assert hits_dom[0].severity == 'low'
    assert '{val}' not in hits_dom[0].message
    assert 'GLM Coding' in hits_dom[0].message


def test_03_software_service_vs_hardware_mismatch_and_missing_acceptance():
    """③ 软件服务场景跳过缺少硬件验收误报，且精确检出混入硬件交付验收条款（忽略免责泛称）。"""
    cfg = load_rules()
    text_sw_mixed = (
        '第一条 服务内容\n'
        '本协议为MaaS云平台SaaS订阅及API调用Token服务协议。\n'
        '第二条 免责\n'
        '第三方提供的产品（包括不限于任何硬件、软件、应用）乙方不作保证。\n'
        '第三条 错误混入的硬件交付\n'
        '货物抵达甲方后，双方应共同开箱签收并完成现场安装调试终检。\n'
    )
    f_sw = run_rules(text_sw_mixed, split_clauses(text_sw_mixed), cfg, our_side='乙方', business_scene='software_service')
    ids_sw = {f.rule_id for f in f_sw}
    assert 'missing_acceptance' not in ids_sw
    assert 'hardware_clause_in_software' in ids_sw
    hw_hit = next(f for f in f_sw if f.rule_id == 'hardware_clause_in_software')
    assert hw_hit.severity == 'high'
    assert '开箱签收' in hw_hit.message or '货物抵达' in hw_hit.message
    assert classify_finding_domain(hw_hit.rule_id, hw_hit.category, hw_hit.rule_name, hw_hit.message) == '技术条款'

    # 硬件采购场景不应报软件混入硬件错误
    f_hw = run_rules(text_sw_mixed, split_clauses(text_sw_mixed), cfg, our_side='乙方', business_scene='hardware_purchase')
    assert 'hardware_clause_in_software' not in {f.rule_id for f in f_hw}

    # 纯净 MaaS（仅有第三方免责泛称"硬件、软件"）不应误报 hardware_clause_in_software
    text_clean_maas = (
        '第一条 MaaS 订阅与 Token 服务\n'
        '乙方提供云平台API调用服务。对于第三方提供的任何硬件、软件、应用，乙方不承担保证责任。\n'
    )
    f_clean = run_rules(text_clean_maas, split_clauses(text_clean_maas), cfg, our_side='乙方', business_scene='software_service')
    assert 'hardware_clause_in_software' not in {f.rule_id for f in f_clean}
    assert 'missing_acceptance' not in {f.rule_id for f in f_clean}


def test_04_payment_direction_and_price_arithmetic_checks():
    """④ 付款周期前后方向（后X/前X）与价格算术（表格/正文/分期比例）确定性校验。"""
    cfg = load_rules()

    # 4a. 乙方视角：多重后置条件付款告警；客户先款后充值不报警
    text_postpay = '第五条 结算与付款\n验收、安装调试终检合格、发票开具后支付100%货款。本协议实行先款后充值。\n'
    f_seller = run_rules(text_postpay, split_clauses(text_postpay), cfg, our_side='乙方')
    dir_seller = [f for f in f_seller if f.rule_id == 'payment_direction_risk']
    assert len(dir_seller) == 1
    assert '后付款' in dir_seller[0].message

    # 甲方视角：先款后充值 / 全额预付告警 high
    text_prepay = '第六条 充值方式\n本协议实行先款后充值，甲方付款后方可开通账户。\n'
    f_buyer = run_rules(text_prepay, split_clauses(text_prepay), cfg, our_side='甲方')
    dir_buyer = [f for f in f_buyer if f.rule_id == 'payment_direction_risk']
    assert len(dir_buyer) == 1
    assert dir_buyer[0].severity == 'high'
    assert '前置预付' in dir_buyer[0].message

    # 4b. 价格算术错位：表格单价*数量!=小计 + 分期比例合计!=100%
    bad_table = (
        '第二条 产品报价\n'
        '| 产品名称 | 单价 | 数量 | 小计 |\n'
        '| --- | --- | --- | --- |\n'
        '| GPU 算力包 | 1200 | 3 | 3200 |\n'
    )
    f_bad_tbl = run_rules(bad_table, split_clauses(bad_table), cfg)
    assert any(f.rule_id == 'price_arithmetic_mismatch' for f in f_bad_tbl)

    good_table = (
        '第二条 产品报价\n'
        '| 产品名称 | 单价 | 数量 | 小计 |\n'
        '| --- | --- | --- | --- |\n'
        '| GPU 算力包 | 1200 | 3 | 3600 |\n'
        '| 合计 | | | 3600 |\n'
    )
    f_good_tbl = run_rules(good_table, split_clauses(good_table), cfg)
    assert not any(f.rule_id == 'price_arithmetic_mismatch' for f in f_good_tbl)

    bad_pct = '第三条 付款\n本合同预付款30%，上线验收款50%，尾款10%，合计支付合同全款。\n'
    f_bad_pct = run_rules(bad_pct, split_clauses(bad_pct), cfg)
    assert any(f.rule_id == 'price_arithmetic_mismatch' and '90%' in f.message for f in f_bad_pct)


def test_05_workbuddy_false_positive_fixes():
    """⑤ 修复 WorkBuddy 盲测指出的硬误报：条件违约解除、任意一方管辖、平台既有 IP 归属。"""
    cfg = load_rules()
    text_maas = (
        '第四条 保证金\n'
        '4.6 有下列情形之一的，甲方有权追回代理费：（1）充值不达标；（2）合作首年内乙方单方解除本协议或因乙方违约导致甲方解除本协议。\n'
        '第八条 违约责任\n'
        '如甲方逾期付款超过三十（30）个工作日，乙方有权单方解除本协议。\n'
        '第十条 知识产权\n'
        'Token服务相关的商标、专利、软件著作权及其他知识产权均归甲方或其合法权利人所有。\n'
        '第十五条 争议解决\n'
        '协商不成的，向任意一方所在地人民法院提起诉讼。\n'
    )
    findings = run_rules(text_maas, split_clauses(text_maas), cfg, our_side='乙方', business_scene='software_service')
    hit_ids = {f.rule_id for f in findings}
    assert 'unilateral_termination' not in hit_ids
    assert 'jurisdiction_external' not in hit_ids
    assert 'ip_ownership' not in hit_ids

    # 反例对照：无前提"随时解除"+外地具体法院+开发成果归甲方仍须命中
    text_adverse = (
        '第四条 知识产权\n本合同项下开发成果的知识产权归甲方所有。\n'
        '第六条 合同解除\n甲方有权提前三日书面通知乙方，随时解除本合同。\n'
        '第十条 争议解决\n双方因本合同发生争议的，由上海市浦东新区人民法院管辖。\n'
    )
    adv_findings = run_rules(text_adverse, split_clauses(text_adverse), cfg, our_side='乙方')
    adv_ids = {f.rule_id for f in adv_findings}
    assert {'unilateral_termination', 'jurisdiction_external', 'ip_ownership'}.issubset(adv_ids)


def test_06_orchestrator_and_api_end_to_end_stance_scene_and_filtered_csv(tmp_path, monkeypatch):
    """⑥ 全链路端到端：POST /api/tasks 立场与场景入库透传、LLM Prompt 注入及四维过滤 CSV 导出。"""
    sample_contract = tmp_path / 'MaaS客户协议.txt'
    sample_contract.write_text(
        '第一条 服务内容\n'
        '乙方提供SaaS与MaaS平台Token服务，接入OpenAI GPT-4模型。\n'
        '第二条 交付验收\n'
        '货物抵达后双方共同开箱签收。\n'
        '第三条 付款方式\n'
        '验收、安装调试终检合格、发票开具后支付100%货款，合同总价大写伍拾万元整（¥480,000.00）。\n',
        encoding='utf-8',
        newline='\n',
    )

    fake_client = _FakeStanceClient([
        {
            'clause_no': '第一条',
            'severity': 'medium',
            'domain': '销售+客户反馈',
            'quote': '乙方提供SaaS与MaaS平台Token服务',
            'message': '需关注客户关于套餐退订机制的沟通说明',
            'suggestion': '乙方可在补充说明中明示套餐到期规则',
            'legal_basis': '经验判断',
        }
    ])
    monkeypatch.setattr(llm_gateway_mod, 'get_llm_client', lambda env=None: fake_client)

    res = orch_mod.run_review(
        str(sample_contract),
        use_llm=True,
        our_side='乙方',
        business_scene='software_service',
    )
    assert len(fake_client.calls) >= 2
    sys_prompt = fake_client.calls[1]['messages'][0]['content']
    assert '我方为本合同【乙方】' in sys_prompt
    assert '软件 / SaaS / MaaS 服务' in sys_prompt
    assert any(f.rule_id.startswith('llm_') and f.category == '销售+客户反馈' for f in res.findings)

    # Backend API + DB + filtered CSV
    db_file = tmp_path / 't70.db'
    engine = get_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(f"sqlite:///{db_file.as_posix()}", seed=False)
    SessionLocal = get_session_factory(engine)
    with SessionLocal() as s:
        tenant = Tenant(code='dept_legal', name='法务部')
        s.add(tenant)
        s.flush()
        s.add(RuleConfig(
            tenant_id=tenant.id,
            penalty_max_pct=20.0,
            deposit_max_pct=20.0,
            payment_max_days=60,
            overdue_max_wanfen=5.0,
            our_side='乙方',
            our_city='北京市',
            disabled_rule_ids=[],
            custom_rules=[],
        ))
        s.commit()
        tid_tenant = tenant.id

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    try:
        # 非法 scene / our_side 应返回 422
        r_bad = client.post(
            '/api/tasks',
            data={'mode': 'rules', 'tenant_id': str(tid_tenant), 'our_side': '丙方', 'business_scene': 'general'},
            files=[('files', ('a.txt', sample_contract.read_bytes(), 'text/plain'))],
        )
        assert r_bad.status_code == 422

        r_bad_scene = client.post(
            '/api/tasks',
            data={'mode': 'rules', 'tenant_id': str(tid_tenant), 'our_side': '乙方', 'business_scene': 'unknown_scene'},
            files=[('files', ('a.txt', sample_contract.read_bytes(), 'text/plain'))],
        )
        assert r_bad_scene.status_code == 422

        r_ok = client.post(
            '/api/tasks',
            data={
                'mode': 'rules',
                'tenant_id': str(tid_tenant),
                'our_side': '乙方',
                'business_scene': 'software_service',
            },
            files=[('files', ('MaaS测试.txt', sample_contract.read_bytes(), 'text/plain'))],
        )
        assert r_ok.status_code == 200
        created = r_ok.json()
        assert len(created) == 1
        task_id = created[0]['id']
        assert created[0]['our_side'] == '乙方'
        assert created[0]['business_scene'] == 'software_service'

        assert worker.wait_all(timeout=15.0) is True

        detail = client.get(f'/api/tasks/{task_id}').json()
        assert detail['task']['status'] == 'done'
        findings_out = detail['findings']
        domains_found = {f['domain'] for f in findings_out}
        assert '技术条款' in domains_found and '财务账' in domains_found

        # 默认 CSV 保持 9 列向后兼容
        csv_all = client.get(f'/api/reports/{task_id}/csv')
        assert csv_all.status_code == 200
        all_rows = list(csv.reader(io.StringIO(csv_all.content.decode('utf-8-sig'))))
        assert len(all_rows[0]) == 9

        # 按「技术条款,财务账」维度筛选导出 CSV（含「业务维度」列且仅保留目标维度）
        csv_flt = client.get(f'/api/reports/{task_id}/csv', params={'domain': '技术条款,财务账'})
        assert csv_flt.status_code == 200
        flt_rows = list(csv.reader(io.StringIO(csv_flt.content.decode('utf-8-sig'))))
        assert flt_rows[0][3] == '业务维度'
        assert len(flt_rows) > 1 and len(flt_rows) <= len(all_rows)
        assert all(r[3] in ('技术条款', '财务账') for r in flt_rows[1:])

        # 非法筛选维度返回 422
        assert client.get(f'/api/reports/{task_id}/csv', params={'domain': '不存在维度'}).status_code == 422
    finally:
        worker.shutdown(wait=True)
        engine.dispose()


class _ExplodingClient:
    def chat(self, messages, model_tier='flash'):
        raise AssertionError('0-Token 确定性匹配命中时不应调用 LLM！')


class _StanceFlashClient:
    def __init__(self, json_text: str):
        self.json_text = json_text
        self.calls: list[dict] = []

    def chat(self, messages, model_tier='flash'):
        self.calls.append({'tier': model_tier, 'messages': messages})
        return LLMResponse(
            content=self.json_text,
            model='fake-flash',
            prompt_tokens=30,
            completion_tokens=25,
            cost_estimate=0.0002,
        )


def test_07_stance_resolver_deterministic_zero_token_and_llm_fallback():
    """⑦ T70-A 立场解析器：公司名/角色词/租户企业名 0-Token 确定性匹配 + Flash LLM 回退 + 绝不瞎猜兜底。"""
    header_contract = (
        '合同名称：MaaS 大模型服务协议\n'
        '甲方：华南智算采购中心\n'
        '乙方：并行科技（广州）有限公司\n'
        '居间方：星辰经纪有限公司\n'
        '第一条 服务内容：乙方为甲方提供云端算力与模型推理服务。\n'
    )
    parties = extract_contract_parties(header_contract)
    assert parties['甲方'] == '华南智算采购中心'
    assert parties['乙方'] == '并行科技（广州）有限公司'
    assert parties['居间'] == '星辰经纪有限公司'

    # 1) 用户描述直接命中合同首部公司名 → 0 Token
    r_comp = resolve_stance(
        header_contract,
        stance_input='我司是并行科技（广州）有限公司，负责提供模型算力',
        client=_ExplodingClient(),
    )
    assert r_comp['resolved'] is True
    assert r_comp['our_party_role'] == '乙方'
    assert r_comp['stance_source'] == 'user_desc_deterministic'

    # 2) 用户描述明确包含“居间方” → 0 Token
    r_broker = resolve_stance(
        header_contract,
        stance_input='我是居间方，负责撮合双方签约',
        client=_ExplodingClient(),
    )
    assert r_broker['resolved'] is True
    assert r_broker['our_party_role'] == '居间'
    assert r_broker['company_name'] == '星辰经纪有限公司'

    # 3) 租户级我方公司名称配置在无自由描述时 → 0 Token 自动定立场
    r_tenant_comp = resolve_stance(
        header_contract,
        stance_input='',
        tenant_our_company='并行科技（广州）有限公司',
        client=_ExplodingClient(),
    )
    assert r_tenant_comp['resolved'] is True
    assert r_tenant_comp['our_party_role'] == '乙方'
    assert r_tenant_comp['stance_source'] == 'company_match'

    # 4) 口语化描述未直接命中公司名 → 调用 Flash LLM 解析并标明“用户描述+LLM识别”
    flash_client = _StanceFlashClient(
        '{"our_party_role":"乙方","company_name":"并行科技（广州）有限公司","role_desc":"MaaS平台运营方"}'
    )
    r_llm = resolve_stance(
        '委托方：华南采购中心\n服务方：广州算力云有限公司\n第一条 服务方运维MaaS平台。\n',
        stance_input='我是MaaS平台方，卖算力和Token的',
        client=flash_client,
    )
    assert r_llm['resolved'] is True
    assert r_llm['our_party_role'] == '乙方'
    assert r_llm['role_desc'] == 'MaaS平台运营方'
    assert r_llm['stance_source'] == 'user_desc_llm'
    assert r_llm['basis_note'] == '用户描述+LLM识别'
    assert flash_client.calls[0]['tier'] == 'flash'

    # 5) 无法判断（LLM 返回空 role）或网关异常 → 不猜、不报错、安全回退
    r_ambig = resolve_stance(
        '甲方：A公司\n乙方：B公司\n',
        stance_input='我是卖服务的',
        client=_StanceFlashClient('{"our_party_role":""}'),
    )
    assert r_ambig['resolved'] is False
    assert r_ambig['stance_source'] == 'fallback'

    r_err = resolve_stance(
        '甲方：A公司\n乙方：B公司\n',
        stance_input='我是卖服务的',
        client=_ExplodingClient(),
    )
    assert r_err['resolved'] is False
    assert r_err['stance_source'] == 'fallback'


def test_08_intermediary_stance_rules_and_prompt(tmp_path, monkeypatch):
    """⑧ T70-A 居间立场全链路透传：跳过买/卖方专属 IP 告警，注入居中撮合提示词并写入 stance_note。"""
    cfg = load_rules()
    text_ip = '第四条 知识产权\n本合同项下既有平台软件著作权均归甲方或乙方各自原权利人所有。\n'
    f_broker = run_rules(text_ip, split_clauses(text_ip), cfg, our_side='居间')
    assert not any(f.rule_id == 'ip_ownership' for f in f_broker)

    sample = tmp_path / '居间协议.txt'
    sample.write_text(
        '合同名称：算力采购与运营服务居间合作协议\n'
        '甲方：华南买方公司\n乙方：北方供方公司\n居间方：桥联信息咨询有限公司\n'
        '第一条 居间服务\n居间方促成甲方与乙方签署算力合作协议，并协助双方核对服务清单、验收节点及对账单据。\n'
        '第二条 居间报酬与保密\n双方按最终成交额的3%向居间方支付居间服务费，各方对商业秘密与费率承担保密义务。\n',
        encoding='utf-8',
        newline='\n',
    )
    fake_client = _FakeStanceClient([])
    monkeypatch.setattr(llm_gateway_mod, 'get_llm_client', lambda env=None: fake_client)

    res = orch_mod.run_review(
        str(sample),
        use_llm=True,
        our_side='居间',
        stance_context={
            'our_party_role': '居间',
            'company_name': '桥联信息咨询有限公司',
            'role_desc': '居间撮合方',
            'basis_note': '用户描述明确指定角色（0 Token）',
        },
    )
    sys_prompt = fake_client.calls[1]['messages'][0]['content']
    assert '我方为本合同【居间】' in sys_prompt
    assert '居间/撮合服务方' in sys_prompt
    assert '桥联信息咨询有限公司' in sys_prompt
    assert '我方=居间' in res.stats.get('stance_note', '')


def test_09_api_resolve_stance_persist_company_auto_match_and_reports(tmp_path, monkeypatch):
    """⑨ T70-A 前后端全链路：resolve-stance 回显确认、stance_input/stance_parsed 落库、租户 our_company 0-Token 自动定立场及 Word/CSV 标注。"""
    import docx

    contract_file = tmp_path / '并行MaaS签约.txt'
    contract_file.write_text(
        '甲方：华南智算采购中心\n'
        '乙方：并行科技（广州）有限公司\n'
        '第一条 服务内容\n'
        '乙方为甲方提供SaaS与MaaS平台Token服务，涉及OpenAI GPT-4模型接入。\n'
        '第二条 合同解除\n'
        '甲方有权随时解除本协议且无需说明理由。\n',
        encoding='utf-8',
        newline='\n',
    )

    db_file = tmp_path / 't70a.db'
    engine = get_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(f"sqlite:///{db_file.as_posix()}", seed=False)
    SessionLocal = get_session_factory(engine)
    with SessionLocal() as s:
        tenant = Tenant(code='dept_sales', name='销售法务组')
        s.add(tenant)
        s.flush()
        s.add(RuleConfig(
            tenant_id=tenant.id,
            penalty_max_pct=20.0,
            deposit_max_pct=20.0,
            payment_max_days=60,
            overdue_max_wanfen=5.0,
            our_side='我方为采购方（甲方）',
            our_company='',
            our_city='北京市',
            disabled_rule_ids=[],
            custom_rules=[],
        ))
        s.commit()
        tid_tenant = tenant.id

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    try:
        # 1) 测试 0-Token 公司名识别：即使底层 LLM 网关抛错也不影响 resolve-stance 精确命中乙方
        monkeypatch.setattr(
            llm_gateway_mod,
            'get_llm_client',
            lambda env=None: (_ for _ in ()).throw(RuntimeError('不应调 LLM')),
        )
        r_det = client.post(
            '/api/tasks/resolve-stance',
            data={'stance_input': '我司是并行科技（广州）有限公司', 'tenant_id': str(tid_tenant)},
            files={'file': ('并行MaaS签约.txt', contract_file.read_bytes(), 'text/plain')},
        )
        assert r_det.status_code == 200
        det_json = r_det.json()
        assert det_json['resolved'] is True
        assert det_json['our_party_role'] == '乙方'
        assert det_json['stance_source'] == 'user_desc_deterministic'

        # 2) 测试 LLM 解析回显 + 网关异常不阻塞
        monkeypatch.setattr(
            llm_gateway_mod,
            'get_llm_client',
            lambda env=None: _StanceFlashClient(
                '{"our_party_role":"乙方","company_name":"并行广州","role_desc":"MaaS平台运营方"}'
            ),
        )
        r_llm = client.post(
            '/api/tasks/resolve-stance',
            data={
                'header_text': '委托方：华南采购中心\n服务方：广州算力云\n第一条 服务方提供算力。',
                'stance_input': '我是MaaS平台方',
                'tenant_id': str(tid_tenant),
            },
        )
        assert r_llm.status_code == 200
        llm_json = r_llm.json()
        assert llm_json['resolved'] is True
        assert llm_json['our_party_role'] == '乙方'
        assert llm_json['company_name'] == '并行广州'
        assert llm_json['role_desc'] == 'MaaS平台运营方'
        assert llm_json['basis_note'] == '用户描述+LLM识别'

        # 3) 用户确认回显结果后提交审查 → stance_input + stance_parsed 入库，Word/CSV 均注明本次审查立场
        confirmed_payload = {
            'resolved': True,
            'our_party_role': '乙方',
            'company_name': '并行广州',
            'role_desc': '平台运营方',
            'stance_source': 'user_desc_llm',
            'basis_note': '用户描述+LLM识别',
            'confirmed': True,
        }
        r_create = client.post(
            '/api/tasks',
            data={
                'mode': 'rules',
                'tenant_id': str(tid_tenant),
                'our_side': '乙方',
                'business_scene': 'software_service',
                'stance_input': '我是MaaS平台方',
                'stance_parsed': json.dumps(confirmed_payload, ensure_ascii=False),
            },
            files=[('files', ('并行MaaS签约.txt', contract_file.read_bytes(), 'text/plain'))],
        )
        assert r_create.status_code == 200
        task_out = r_create.json()[0]
        assert task_out['our_side'] == '乙方'
        assert task_out['stance_input'] == '我是MaaS平台方'
        assert task_out['stance_parsed']['company_name'] == '并行广州'

        assert worker.wait_all(timeout=15.0) is True
        detail = client.get(f"/api/tasks/{task_out['id']}").json()
        assert detail['task']['stance_parsed']['basis_note'] == '用户描述+LLM识别'

        # 验证 Word .docx 含「本次审查立场：我方=乙方 · 并行广州（平台运营方）（依据：用户描述+LLM识别）」
        r_docx = client.get(f"/api/reports/{task_out['id']}/docx")
        assert r_docx.status_code == 200
        doc_obj = docx.Document(io.BytesIO(r_docx.content))
        all_paras = '\n'.join(p.text for p in doc_obj.paragraphs)
        assert '本次审查立场：我方=乙方' in all_paras
        assert '用户描述+LLM识别' in all_paras

        # 验证 CSV 含「审查立场」注释行
        r_csv = client.get(f"/api/reports/{task_out['id']}/csv")
        assert r_csv.status_code == 200
        csv_text = r_csv.content.decode('utf-8-sig')
        assert '本次审查立场：我方=乙方' in csv_text
        assert '用户描述+LLM识别' in csv_text

        # 4) 验证部门 RuleConfig 归一化兜底（our_side='我方为采购方（甲方）' 时不报错且归一为 '甲方'）
        r_norm = client.post(
            '/api/tasks',
            data={'mode': 'rules', 'tenant_id': str(tid_tenant), 'our_side': ''},
            files=[('files', ('fallback_side.txt', contract_file.read_bytes(), 'text/plain'))],
        )
        assert r_norm.status_code == 200
        assert r_norm.json()[0]['our_side'] == '甲方'

        # 5) PUT /api/rules 设置租户「我方公司名称」并验证新建任务时 0-Token 自动匹配合同首部定立场
        r_put = client.put(
            '/api/rules',
            json={
                'tenant_id': tid_tenant,
                'penalty_max_pct': 20.0,
                'deposit_max_pct': 20.0,
                'payment_max_days': 60,
                'overdue_max_wanfen': 5.0,
                'our_side': '甲方',
                'our_company': '并行科技（广州）有限公司',
                'our_city': '北京市',
                'disabled_rule_ids': [],
            },
        )
        assert r_put.status_code == 200
        assert r_put.json()['config']['our_company'] == '并行科技（广州）有限公司'

        r_auto = client.post(
            '/api/tasks',
            data={'mode': 'rules', 'tenant_id': str(tid_tenant), 'our_side': ''},
            files=[('files', ('auto_company.txt', contract_file.read_bytes(), 'text/plain'))],
        )
        assert r_auto.status_code == 200
        auto_task = r_auto.json()[0]
        assert auto_task['our_side'] == '乙方'
        assert auto_task['stance_parsed']['stance_source'] == 'company_match'
    finally:
        worker.shutdown(wait=True)
        engine.dispose()


def test_10_reversed_parties_lease_epc_user_model_key_and_business_role(tmp_path, monkeypatch):
    """⑩ 甲乙角色解耦、租赁/总包称谓识别、长封面抽样与个人模型 Key 透传。"""
    from backend.auth import create_token
    from backend.models import User, UserModelConfig
    from backend.utils.crypto import encrypt_api_key

    # 1. 甲方=服务方、乙方=采购方（反常规排版），严禁被词典强行反转
    reversed_txt = (
        '服务方（甲方）：并行科技（广州）有限公司\n'
        '采购方（乙方）：华南智算采购中心\n'
    )
    p_rev = extract_contract_parties(reversed_txt)
    assert p_rev['甲方'] == '并行科技（广州）有限公司'
    assert p_rev['乙方'] == '华南智算采购中心'

    # 2. 租赁与总包专业称谓兜底
    p_lease = extract_contract_parties('出租人：贤丰资产控股有限公司\n承租人：南方算力中心有限公司\n')
    assert p_lease['甲方'] == '贤丰资产控股有限公司'
    assert p_lease['乙方'] == '南方算力中心有限公司'

    p_epc = extract_contract_parties('发包人：中汽工业集团有限公司\n承包人：中机建设工程有限公司\n')
    assert p_epc['甲方'] == '中汽工业集团有限公司'
    assert p_epc['乙方'] == '中机建设工程有限公司'

    # 3. 业务身份与合同称谓解耦：甲方 + 业务身份='服务/供货/平台方' 时，Prompt 不得再强说甲方是采购方
    sample_rev = tmp_path / '甲方卖服务协议.txt'
    sample_rev.write_text(
        reversed_txt
        + '第一条 服务内容\n甲方向乙方提供算力集群运维与Token调用服务，乙方按月核对账单并按期支付服务费，各方需履行保密义务与数据安全管理责任。\n'
        + '第二条 违约责任与争议解决\n双方应严格依约履行各自义务，因本协议引起的争议友好协商解决。\n',
        encoding='utf-8',
        newline='\n',
    )
    fake_llm = _FakeStanceClient([])
    monkeypatch.setattr(llm_gateway_mod, 'get_llm_client', lambda env=None: fake_llm)
    res_rev = orch_mod.run_review(
        str(sample_rev),
        use_llm=True,
        our_side='甲方',
        stance_context={'our_party_role': '甲方', 'role_desc': '服务/供货/平台方'},
    )
    sys_prompt = fake_llm.calls[1]['messages'][0]['content']
    assert '我方实际业务身份为：服务/供货/平台方' in sys_prompt
    assert '采购方/客户、付款方' not in sys_prompt
    assert res_rev is not None

    # 4. 超长封面（>3000 字）+ 个人模型配置（UserModelConfig）在 /api/tasks/resolve-stance 生效
    long_cover = ('项目招标采购文件封面及目录占位说明。\n' * 180)
    long_contract = tmp_path / '长封面政采合同.txt'
    long_contract.write_text(
        long_cover
        + '\n甲方：北京市海淀政务采购中心\n乙方：中科智算科技有限公司\n'
        + '第一条 采购标的\n乙方承担本项目平台建设与算力托管，甲方按验收节点支付价款。\n'
        + ('附则与签章页占位说明。\n' * 50),
        encoding='utf-8',
        newline='\n',
    )

    db_file = tmp_path / 't70_user_key.db'
    engine = get_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(f"sqlite:///{db_file.as_posix()}", seed=False)
    SessionLocal = get_session_factory(engine)
    with SessionLocal() as s:
        tenant = Tenant(code='dept_op', name='运维部')
        s.add(tenant)
        s.flush()
        u = User(username='alice', display_name='Alice', role='specialist', tenant_id=tenant.id)
        s.add(u)
        s.flush()
        s.add(UserModelConfig(
            user_id=u.id,
            provider_name='DeepSeek',
            base_url='https://api.deepseek.com',
            api_key_cipher=encrypt_api_key('sk-user-test-key-123456'),
            model_flash='deepseek-flash',
            model_flagship='deepseek-v4-pro',
            supports_reasoning_effort=False,
            enabled=True,
        ))
        s.commit()
        tid_tenant = tenant.id

    tok = create_token('alice', 'specialist', tid_tenant)
    user_client_calls: list[dict] = []

    def _fake_user_builder(base_url, api_key, model_flash, model_flagship=None, supports_reasoning_effort=False):
        user_client_calls.append({'api_key': api_key, 'model_flash': model_flash})
        return _StanceFlashClient(
            '{"our_party_role":"乙方","company_name":"中科智算科技有限公司","role_desc":"项目承建及服务方"}'
        )

    monkeypatch.setattr(llm_gateway_mod, 'build_client_from_user_config', _fake_user_builder)
    monkeypatch.setattr(
        llm_gateway_mod,
        'get_llm_client',
        lambda env=None: (_ for _ in ()).throw(AssertionError('已配置个人模型 Key 时不应再走默认网关！')),
    )

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)
    try:
        r_res = client.post(
            '/api/tasks/resolve-stance',
            headers={'Authorization': f'Bearer {tok}'},
            data={'stance_input': '我们是负责承建和提供算力服务的那一方', 'tenant_id': str(tid_tenant)},
            files={'file': ('长封面政采合同.txt', long_contract.read_bytes(), 'text/plain')},
        )
        assert r_res.status_code == 200
        rj = r_res.json()
        assert rj['resolved'] is True
        assert rj['our_party_role'] == '乙方'
        assert rj['role_desc'] == '项目承建及服务方'
        assert len(user_client_calls) == 1
        assert user_client_calls[0]['api_key'] == 'sk-user-test-key-123456'

        # 5. 提交任务携带 business_role 参数持久化落库
        r_create = client.post(
            '/api/tasks',
            headers={'Authorization': f'Bearer {tok}'},
            data={
                'mode': 'rules',
                'tenant_id': str(tid_tenant),
                'our_side': '甲方',
                'business_scene': 'software_service',
                'business_role': '出租方',
            },
            files=[('files', ('lease_rev.txt', long_contract.read_bytes(), 'text/plain'))],
        )
        assert r_create.status_code == 200
        t_out = r_create.json()[0]
        assert t_out['our_side'] == '甲方'
        assert t_out['stance_parsed']['role_desc'] == '出租方'
    finally:
        worker.shutdown(wait=True)
        engine.dispose()
