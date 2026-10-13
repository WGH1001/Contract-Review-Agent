# -*- coding: utf-8 -*-
"""生成埋点样本合同（T3 规则引擎召回验收用）。
埋入 13 处风险 + 2 处"应命中但不埋"的对照条款，ground truth 写入 data/ground_truth/。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from docx import Document

SECTIONS = [
    '智慧园区设备管理系统开发服务合同',
    '甲方（委托方）：上海某某科技有限公司',
    '乙方（受托方）：北京某某信息技术有限公司',
    '鉴于乙方具备软件开发能力，甲方委托乙方开发智慧园区设备管理系统，经双方友好协商，订立本合同。',
    '第一条 服务内容\n乙方为甲方提供智慧园区设备管理系统的设计、开发与部署服务，具体功能以双方确认的需求说明书为准。',
    '第二条 合同价款\n本合同总价为人民币伍拾万元整（¥480,000.00），包含全部开发、实施及一年维护费用。',
    '第三条 付款方式\n本合同签订后三个工作日内，甲方向乙方支付定金，金额为合同总价的30%；甲方收到全部开发成果并确认后180日内向乙方支付合同尾款。',
    '第四条 交付与知识产权\n乙方应于合同签订后60日内完成全部开发成果交付；本合同项下开发成果的知识产权归甲方所有。',
    '第五条 违约责任\n任何一方违约的，应向守约方支付本合同总价的50%的违约金；甲方逾期付款的，每逾期一日按万分之八向乙方支付滞纳金。',
    '第六条 合同解除\n甲方有权提前三日书面通知乙方，随时解除本合同，且无需承担任何违约责任。',
    '第七条 免责\n乙方对因履行本合同给甲方造成的一切损失概不负责。',
    '第八条 合同期限\n本合同有效期为一年，期满前30日内双方均未提出书面异议的，本合同自动顺延一年。',
    '第九条 保密\n双方对在履行本合同过程中知悉的对方商业秘密负有保密义务。',
    '第十条 争议解决\n双方因本合同发生争议的，由上海市浦东新区人民法院管辖。',
    '本合同一式两份，甲乙双方各执一份，自双方签字盖章之日起生效。',
    '甲方（盖章）：＿＿＿＿＿＿＿＿',
    '乙方（盖章）：＿＿＿＿＿＿＿＿',
    '签订日期：＿＿＿＿年＿＿月＿＿日',
]

GROUND_TRUTH = {
    'file': '测试服务合同-含风险样本.docx',
    'expected': [
        {'rule_id': 'penalty_over_limit', 'where': '第五条', 'note': '违约金50%>20%'},
        {'rule_id': 'deposit_over_limit', 'where': '第三条', 'note': '定金30%>20%'},
        {'rule_id': 'overdue_rate_high', 'where': '第五条', 'note': '日万分之八>万分之五'},
        {'rule_id': 'payment_days_over', 'where': '第三条', 'note': '180日>60日'},
        {'rule_id': 'jurisdiction_external', 'where': '第十条', 'note': '上海法院,我方北京'},
        {'rule_id': 'unilateral_termination', 'where': '第六条', 'note': '随时解除'},
        {'rule_id': 'one_side_exemption', 'where': '第七条', 'note': '概不负责'},
        {'rule_id': 'auto_renewal', 'where': '第八条', 'note': '自动顺延'},
        {'rule_id': 'ip_ownership', 'where': '第四条', 'note': '知识产权归甲方,我方乙方'},
        {'rule_id': 'blank_unfilled', 'where': '签署栏', 'note': '空白栏3处'},
        {'rule_id': 'amount_mismatch', 'where': '第二条', 'note': '伍拾万 vs 480000'},
        {'rule_id': 'missing_force_majeure', 'where': '全篇', 'note': '无不可抗力条款'},
        {'rule_id': 'missing_acceptance', 'where': '全篇', 'note': '无验收条款'},
    ],
    'should_not_fire': [
        {'rule_id': 'missing_dispute', 'note': '有管辖条款'},
        {'rule_id': 'missing_confidentiality', 'note': '有保密条款'},
        {'rule_id': 'payment_days_over@三个工作日', 'note': '3日未超限'},
    ],
}


def main():
    doc = Document()
    for i, sec in enumerate(SECTIONS):
        if i == 0:
            doc.add_heading(sec, level=1)
        else:
            doc.add_paragraph(sec)
    out = ROOT / 'data' / 'sample_contracts' / '测试服务合同-含风险样本.docx'
    doc.save(str(out))

    gt = ROOT / 'data' / 'ground_truth' / '测试服务合同-标注.json'
    gt.parent.mkdir(parents=True, exist_ok=True)
    gt.write_text(json.dumps(GROUND_TRUTH, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'OK: {out.name} (埋点13处) + {gt.name}')


if __name__ == '__main__':
    main()
