# -*- coding: utf-8 -*-
"""W1 数据层收尾：生成 15 份盲测合同语料（NDA/采购/销售 各5，含2份干净合同）+ ground truth。
生成后立即自检：逐份跑完整管线，核对 expected 命中。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from docx import Document
from core.parser import parse_document
from core.splitter import split_clauses
from core.rule_engine import load_rules, run_rules

RISK_MAP = {
    'penalty': 'penalty_over_limit', 'deposit': 'deposit_over_limit',
    'overdue': 'overdue_rate_high', 'days': 'payment_days_over',
    'jurisdiction': 'jurisdiction_external', 'unilateral': 'unilateral_termination',
    'exemption': 'one_side_exemption', 'renewal': 'auto_renewal',
    'ip': 'ip_ownership', 'blank': 'blank_unfilled', 'mismatch': 'amount_mismatch',
    'no_force': 'missing_force_majeure', 'no_accept': 'missing_acceptance',
}

# 签署栏不含下划线占位（否则 blank_unfilled 每份必报，成为常量噪音）
SIG = ['甲方（签字盖章）：', '乙方（签字盖章）：', '签订日期：      年    月    日']


def nda_sections(r, fid):
    n = [f'保密协议（{fid}）',
         '甲方：上海某某科技有限公司', '乙方：北京某某信息技术有限公司',
         '鉴于双方拟开展业务合作并进行信息交换，经协商订立本保密协议。']
    n.append('第一条 保密范围\n双方在合作过程中知悉的对方技术资料、客户信息、经营计划均属保密信息。')
    n.append('第二条 保密期限\n本协议保密期限为三年，自信息披露之日起算。')
    n.append('第三条 资料交接\n乙方向甲方交付保密资料清单后，甲方应在三日内完成验收确认并回执。')
    n.append('第四条 违约责任\n任何一方违反本协议的，应向守约方支付守约方实际损失的合理赔偿。')
    # 风险条款为可选项，编号必须动态递增（此前写死导致跳号 + "第十条"重复，被 AI 语义层查出）
    c = 5
    if 'penalty' in r:
        n.append(f'第{c}条 特别违约约定\n任何一方违反本协议的，应向守约方支付本协议总价的{r["penalty"]}%的违约金。')
        c += 1
    if 'renewal' in r:
        n.append(f'第{c}条 协议期限\n本协议有效期为一年，期满前30日内双方均未提出书面异议的，本协议自动顺延一年。')
        c += 1
    if 'unilateral' in r:
        n.append(f'第{c}条 协议解除\n甲方有权提前三日书面通知乙方，随时解除本协议，且无需承担任何违约责任。')
        c += 1
    if 'exemption' in r:
        n.append(f'第{c}条 免责\n乙方对因履行本协议给甲方造成的一切损失概不负责。')
        c += 1
    if 'blank' in r:
        n.append(f'第{c}条 其他\n回函地址：＿＿＿＿＿＿＿＿；联系人及电话：＿＿＿＿＿＿＿＿。')
        c += 1
    n.append(f'第{c}条 不可抗力\n因不可抗力不能履行本协议的，根据不可抗力的影响，部分或全部免除责任。')
    c += 1
    n.append(f'第{c}条 争议解决\n双方因本协议发生争议的，由{r.get("jurisdiction", "北京市")}人民法院管辖。')
    n.append('本协议一式两份，双方各执一份，自签字盖章之日起生效。')
    n += SIG
    return n


def purchase_sections(r, fid):
    p = [f'设备采购合同（{fid}）',
         '甲方（采购方）：上海某某制造有限公司', '乙方（供应方）：北京某某信息技术有限公司']
    if 'mismatch' in r:
        p.append('第一条 标的与价款\n本合同标的为智能检测设备一批，总价款为人民币伍拾万元整（¥480,000.00）。')
    else:
        p.append('第一条 标的与价款\n本合同标的为智能检测设备一批，总价款为人民币叁拾万元整（¥300,000）。')
    dep = f'，金额为合同总价的{r["deposit"]}%' if 'deposit' in r else ''
    ack = '确认无误' if 'no_accept' in r else '验收合格'
    days = (f'甲方收到货物并{ack}后{r["days"]}日内付清全部货款。' if 'days' in r
            else f'甲方收到货物并{ack}后45日内付清全部货款。')
    p.append(f'第二条 付款方式\n本合同签订后三个工作日内，甲方向乙方支付定金{dep}；{days}')
    if 'no_accept' not in r:
        p.append('第三条 交付与验收\n乙方于合同签订后30日内交付设备，甲方按双方确认的《验收标准》组织验收，验收合格后签署验收单。')
    if 'penalty' in r:
        p.append(f'第四条 违约责任\n任何一方违约的，应向守约方支付本合同总价的{r["penalty"]}%的违约金。')
    if 'overdue' in r:
        p.append(f'第五条 逾期责任\n甲方逾期付款的，每逾期一日按万分之{r["overdue"]}向乙方支付滞纳金。')
    n = 6
    if 'no_force' not in r:
        p.append(f'第{n}条 不可抗力\n因不可抗力不能履行合同的，根据不可抗力的影响，部分或全部免除责任。')
        n += 1
    p.append(f'第{n}条 保密\n双方对在履行本合同过程中知悉的对方商业秘密负有保密义务。')
    n += 1
    if 'blank' in r:
        p.append(f'第{n}条 其他约定\n设备交付地点：＿＿＿＿＿＿＿＿；联系人与通知地址：＿＿＿＿＿＿＿＿。')
        n += 1
    p.append(f'第{n}条 争议解决\n双方因本合同发生争议的，由{r.get("jurisdiction", "北京市")}人民法院管辖。')
    p.append('本合同一式两份，自双方签字盖章之日起生效。')
    p += SIG
    return p


def sales_sections(r, fid):
    s = [f'软件销售合同（{fid}）',
         '甲方（买方）：广州市某某贸易有限公司', '乙方（卖方）：北京某某信息技术有限公司']
    s.append('第一条 产品与许可\n乙方向甲方销售企业管理软件一套，并授予甲方永久使用许可。')
    if 'mismatch' in r:
        s.append('第二条 合同价款\n本合同总价为人民币贰拾万元整（¥160,000.00），含一年技术支持服务。')
    else:
        s.append('第二条 合同价款\n本合同总价为人民币贰拾万元整（¥200,000），含一年技术支持服务。')
    if 'ip' in r:
        s.append('第三条 交付与知识产权\n乙方于合同签订后30日内完成部署交付；本软件的著作权及全部知识产权归甲方所有。')
    else:
        s.append('第三条 交付与知识产权\n乙方于合同签订后30日内完成部署交付；软件著作权归乙方所有，甲方享有永久使用权。')
    s.append('第四条 保修与支持\n乙方提供一年免费技术支持，响应时间不超过4小时。')
    days = (f'甲方应在软件部署完成并验收后{r["days"]}日内向乙方付清全部合同价款。' if 'days' in r
            else '甲方应在软件部署完成并验收后30日内向乙方付清全部合同价款。')
    s.append(f'第五条 付款方式\n{days}')
    if 'penalty' in r:
        s.append(f'第六条 违约责任\n任何一方违约的，应向守约方支付本合同总价的{r["penalty"]}%的违约金。')
    if 'overdue' in r:
        s.append(f'第七条 逾期责任\n甲方逾期付款的，每逾期一日按万分之{r["overdue"]}向乙方支付滞纳金。')
    if 'renewal' in r:
        s.append('第八条 服务期限\n技术支持服务期为一年，期满前30日内双方均未提出书面异议的，服务期自动顺延一年。')
    if 'unilateral' in r:
        s.append('第九条 合同解除\n甲方有权提前三日书面通知乙方，随时解除本合同，且无需承担任何违约责任。')
    if 'exemption' in r:
        s.append('第十条 免责\n乙方对因软件使用造成的数据丢失等一切损失概不负责。')
    if 'blank' in r:
        s.append('第十一条 其他约定\n实施地点：＿＿＿＿＿＿＿＿；培训场次：＿＿＿＿＿＿＿＿。')
        n = 12
    else:
        n = 11
    s.append(f'第{n}条 保密\n双方对在履行本合同过程中知悉的对方商业秘密负有保密义务。')
    n += 1
    if 'no_force' not in r:
        s.append(f'第{n}条 不可抗力\n因不可抗力不能履行合同的，根据不可抗力的影响，部分或全部免除责任。')
        n += 1
    s.append(f'第{n}条 争议解决\n双方因本合同发生争议的，由{r.get("jurisdiction", "北京市")}人民法院管辖。')
    s += SIG
    return s


# 15 份语料：NDA-05、销售-05 为干净合同（测误报）
CORPUS = [
    {'fid': 'NDA-01', 'kind': 'nda', 'risks': {'penalty': 35, 'jurisdiction': '上海市'}},
    {'fid': 'NDA-02', 'kind': 'nda', 'risks': {'renewal': 1, 'exemption': 1}},
    {'fid': 'NDA-03', 'kind': 'nda', 'risks': {'unilateral': 1, 'penalty': 30}},
    {'fid': 'NDA-04', 'kind': 'nda', 'risks': {'penalty': 25, 'blank': 1}},
    {'fid': 'NDA-05', 'kind': 'nda', 'risks': {}},
    {'fid': '采购-01', 'kind': 'purchase', 'risks': {'days': 120, 'mismatch': 1}},
    {'fid': '采购-02', 'kind': 'purchase', 'risks': {'deposit': 30, 'jurisdiction': '深圳市'}},
    {'fid': '采购-03', 'kind': 'purchase', 'risks': {'overdue': 8, 'days': 180}},
    {'fid': '采购-04', 'kind': 'purchase', 'risks': {'penalty': 50, 'no_accept': 1, 'no_force': 1}},
    {'fid': '采购-05', 'kind': 'purchase', 'risks': {'blank': 1, 'jurisdiction': '广州市'}},
    {'fid': '销售-01', 'kind': 'sales', 'risks': {'ip': 1, 'penalty': 40}},
    {'fid': '销售-02', 'kind': 'sales', 'risks': {'renewal': 1, 'exemption': 1}},
    {'fid': '销售-03', 'kind': 'sales', 'risks': {'mismatch': 1, 'unilateral': 1}},
    {'fid': '销售-04', 'kind': 'sales', 'risks': {'days': 90, 'overdue': 6}},
    {'fid': '销售-05', 'kind': 'sales', 'risks': {}},
]

TEMPLATES = {'nda': nda_sections, 'purchase': purchase_sections, 'sales': sales_sections}


def expected_of(case):
    return sorted(RISK_MAP[k] for k in case['risks'])


def main():
    out_dir = ROOT / 'data' / 'sample_contracts' / 'corpus'
    out_dir.mkdir(parents=True, exist_ok=True)
    config = load_rules()
    gt_rows, all_ok = [], True

    for case in CORPUS:
        sections = TEMPLATES[case['kind']](case['risks'], case['fid'])
        doc = Document()
        doc.add_heading(sections[0], level=1)
        for sec in sections[1:]:
            doc.add_paragraph(sec)
        fpath = out_dir / f'{case["fid"]}.docx'
        doc.save(str(fpath))

        parsed = parse_document(str(fpath))
        clauses = split_clauses(parsed.text)
        found = {f.rule_id for f in run_rules(parsed.text, clauses, config)}
        expected = set(expected_of(case))
        hit, extra = expected & found, found - expected
        ok = (hit == expected)
        all_ok &= ok
        status = 'OK ' if ok else 'DIFF'
        print(f'[{status}] {case["fid"]:8} 预期{len(expected):2} 命中{len(hit):2}'
              + (f' 漏:{sorted(expected - found)}' if expected - found else '')
              + (f' 计划外:{sorted(extra)}' if extra else ''))
        gt_rows.append({'file': f'{case["fid"]}.docx', 'kind': case['kind'],
                        'expected': sorted(expected)})

    gt_path = ROOT / 'data' / 'ground_truth' / 'corpus_ground_truth.json'
    gt_path.parent.mkdir(parents=True, exist_ok=True)
    gt_path.write_text(json.dumps({'corpus': gt_rows}, ensure_ascii=False, indent=2),
                       encoding='utf-8')
    print(f'\n{"ALL OK - 15份语料自检通过" if all_ok else "存在差异，需调整"} | ground truth: {gt_path.name}')


if __name__ == '__main__':
    main()
