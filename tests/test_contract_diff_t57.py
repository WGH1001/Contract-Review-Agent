# -*- coding: utf-8 -*-
"""T57 · 双版本合同比对审查与谈判轮次防暗改引擎纯离线单元测试套件。

覆盖任务卡全部 9 大必测场景及架构侧终审注记 A/B：
1. 插入新条款导致全文条款号顺延 -> 零误报（renumbered / unchanged，modified_count=0，暗改=0）；
2. 跨位置条款重排对齐正确（Stage 3.5 高阈值回收 + 终审注记 B 0.42~0.75 灰区如实降级为 deleted+added）；
3. 一拆二（split）识别与一对多索引映射；
4. 二合一（merged）识别与多对一索引映射；
5. 模板化高相似条款（3 条套话结构雷同的通知/保密/廉洁条款）不得跨条误配；
6. 首部块（no=='首部'）暗改（偷换签约主体）被雷达精准检出；
7. 暗改雷达 5 类探针（金额/比例异动、管辖与争议方式、主体反转、否定与强弱语气、期限口径）逐类断言；
8. risk_delta 三态（resolved / persisted / new）在条款顺延场景下零假阳性（基于序列索引集合映射）；
9. API 端到端：双源组合（base_task_id + target_file）、临时文件即用即毁不落 uploads、
   跨租户 task_id 返回 404、单文件 >10MB 返回 422、POST /api/diff/assess 空答案自动重试一次与审计落库。
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, ReviewTask, Tenant
import backend.routers.diff as diff_router_mod
import backend.routers.tasks as tasks_router_mod
from backend.worker import TaskWorker, reset_worker
from core.contract_diff import (
    CROSS_BLOCK_MOVE_THRESHOLD,
    LOCAL_MATCH_THRESHOLD,
    LONG_CLAUSE_CHAR_LIMIT,
    SPLIT_MERGE_GAIN_MIN,
    SPLIT_MERGE_THRESHOLD,
    TITLE_EXACT_BODY_MIN_THRESHOLD,
    compare_contracts,
    compute_risk_delta,
)
import core.feedback as feedback_mod
from core.feedback import init_db as init_fb_db
from core.interfaces import LLMResponse
import core.llm_gateway as llm_gateway_mod


def test_01_inserted_clause_causes_full_renumbering_zero_false_positives():
    """① 插入新条款致全文顺延 -> 零误报（全部 unchanged / renumbered，modified=0，暗改=0）。"""
    assert LOCAL_MATCH_THRESHOLD == 0.42
    assert TITLE_EXACT_BODY_MIN_THRESHOLD == 0.25
    assert SPLIT_MERGE_THRESHOLD == 0.60
    assert SPLIT_MERGE_GAIN_MIN == 0.15
    assert CROSS_BLOCK_MOVE_THRESHOLD == 0.75
    assert LONG_CLAUSE_CHAR_LIMIT == 3000

    v1 = (
        "技术服务合同\n甲方：北京甲科技术有限公司\n乙方：上海乙云信息技术有限公司\n"
        "第一条 服务内容\n乙方按照本合同附件一的技术规范向甲方提供系统运维服务。\n"
        "第二条 服务费用\n本合同年度技术服务费总额为人民币伍拾万元整（¥500,000.00），分两期支付。\n"
        "第三条 保密义务\n任何一方对因履行本合同知悉的对方商业秘密承担保密义务，保密期三年。\n"
        "第四条 违约责任\n任何一方违约的，应向守约方支付合同总额15%的违约金。\n"
        "第五条 争议解决\n因本合同引起的争议，由甲方所在地人民法院诉讼管辖。\n"
    )
    # V2 在第一条后插入一条“第二条 驻场人员要求”，原第二~五条顺延为第三~六条，正文一字未改
    v2 = (
        "技术服务合同\n甲方：北京甲科技术有限公司\n乙方：上海乙云信息技术有限公司\n"
        "第一条 服务内容\n乙方按照本合同附件一的技术规范向甲方提供系统运维服务。\n"
        "第二条 驻场人员要求\n乙方应派遣不少于两名具备高级工程师资质的技术人员常驻甲方现场。\n"
        "第三条 服务费用\n本合同年度技术服务费总额为人民币伍拾万元整（¥500,000.00），分两期支付。\n"
        "第四条 保密义务\n任何一方对因履行本合同知悉的对方商业秘密承担保密义务，保密期三年。\n"
        "第五条 违约责任\n任何一方违约的，应向守约方支付合同总额15%的违约金。\n"
        "第六条 争议解决\n因本合同引起的争议，由甲方所在地人民法院诉讼管辖。\n"
    )

    res = compare_contracts(v1, v2)
    summary = res['summary']

    # 首部 + 第一条 unchanged = 2；原第二~五条顺延 renumbered = 4；新插入的第二条 added = 1
    assert summary['unchanged_count'] == 2
    assert summary['renumbered_count'] == 4
    assert summary['added_count'] == 1
    assert summary['deleted_count'] == 0
    # 硬约束 4：renumbered 不计入 modified_count、不触发暗改告警
    assert summary['modified_count'] == 0

    renumbered_items = [it for it in res['items'] if it['diff_type'] == 'renumbered']
    assert len(renumbered_items) == 4
    for item in renumbered_items:
        assert item['is_critical_change'] is False
        assert item['critical_tags'] == []
        assert item['v1_clause_no'] != item['v2_clause_no']


def test_02_cross_position_clause_reorder_and_gray_zone_degradation():
    """② 跨位置条款重排对齐正确（Stage 3.5 高阈值回收 + 终审注记 B 灰区降级验证）。"""
    v1 = (
        "第一条 合同标的\n甲方向乙方采购工业传感器设备共计一百套，型号详见附件清单。\n"
        "第二条 知识产权归属\n本合同履行过程中产生的全部定制软件源代码及技术文档著作权归甲方独占所有，乙方不得留存副本。\n"
        "第三条 交付与验收\n乙方应于合同生效后三十日内将全部设备运抵甲方指定仓库并完成通电联调验收。\n"
        "第四条 质量保证期\n设备自验收合格之日起算提供二十四个月免费质保服务，质保期内故障四小时内响应。\n"
    )
    # V2 将原“第二条 知识产权归属”跨块移至末尾变成“第四条”，且做小幅润色（综合相似度 >= 0.75）
    v2 = (
        "第一条 合同标的\n甲方向乙方采购工业传感器设备共计一百套，型号详见附件清单。\n"
        "第二条 交付与验收\n乙方应于合同生效后三十日内将全部设备运抵甲方指定仓库并完成通电联调验收。\n"
        "第三条 质量保证期\n设备自验收合格之日起算提供二十四个月免费质保服务，质保期内故障四小时内响应。\n"
        "第四条 知识产权归属\n本合同履行过程中产生的全部定制软件源代码及技术文档著作权归乙方独占所有，甲方不得留存副本。\n"
    )

    res = compare_contracts(v1, v2)
    ip_items = [
        it for it in res['items']
        if it['v1_clause_no'] == '第二条' and it['v2_clause_no'] == '第四条'
    ]
    assert len(ip_items) == 1
    ip_item = ip_items[0]
    assert ip_item['diff_type'] == 'modified'
    assert ip_item['similarity'] >= CROSS_BLOCK_MOVE_THRESHOLD
    assert ip_item['is_critical_change'] is True
    assert '主体反转' in ip_item['critical_tags']

    # 终审注记 B：跨块移位且大幅重写（综合相似度落在 0.42~0.75 灰区）如实降级为 deleted + added
    v1_gray = (
        "第一条 合同标的\n甲方向乙方采购工业传感器设备共计一百套，型号详见附件清单。\n"
        "第二条 培训服务约定\n乙方应当为甲方操作人员提供为期五天的现场操作技术培训，培训教材由乙方免费编制提供。\n"
        "第三条 交付与验收\n乙方应于合同生效后三十日内将全部设备运抵甲方指定仓库并完成通电联调验收。\n"
    )
    v2_gray = (
        "第一条 合同标的\n甲方向乙方采购工业传感器设备共计一百套，型号详见附件清单。\n"
        "第二条 交付与验收\n乙方应于合同生效后三十日内将全部设备运抵甲方指定仓库并完成通电联调验收。\n"
        "第三条 培训与考核方案\n双方同意改用线上录播视频方式开展远程指导，甲方工程师自行完成考核认证且费用自理。\n"
    )
    res_gray = compare_contracts(v1_gray, v2_gray)
    types_gray = [it['diff_type'] for it in res_gray['items']]
    assert 'deleted' in types_gray
    assert 'added' in types_gray


def test_03_one_to_two_split_detection():
    """③ 一拆二识别（V1 单条复合条款在 V2 被拆分为相邻两条独立条款 -> diff_type='split'）。"""
    v1 = (
        "第一条 合同标的\n甲方向乙方采购定制软件系统一套。\n"
        "第二条 保密与竞业限制\n"
        "双方应对本合同履行中知悉的商业秘密承担保密义务，保密期限为五年。"
        "未经甲方书面许可，乙方在合同期内不得为甲方直接竞争对手提供同类定制研发服务。\n"
        "第三条 争议解决\n合同争议提交北京仲裁委员会仲裁解决。\n"
    )
    v2 = (
        "第一条 合同标的\n甲方向乙方采购定制软件系统一套。\n"
        "第二条 保密义务\n双方应对本合同履行中知悉的商业秘密承担保密义务，保密期限为五年。\n"
        "第三条 竞业限制\n未经甲方书面许可，乙方在合同期内不得为甲方直接竞争对手提供同类定制研发服务。\n"
        "第四条 争议解决\n合同争议提交北京仲裁委员会仲裁解决。\n"
    )

    res = compare_contracts(v1, v2)
    split_items = [it for it in res['items'] if it['diff_type'] == 'split']
    assert len(split_items) == 1
    sp = split_items[0]
    assert sp['v1_clause_no'] == '第二条'
    assert sp['v2_clause_no'] == '第二条 / 第三条'
    # 校验序列索引一对多映射："v1:1" -> ["v2:1", "v2:2"]
    assert res['alignment_map']['v1:1'] == ['v2:1', 'v2:2']


def test_04_two_to_one_merge_detection():
    """④ 二合一识别（V1 相邻两条条款在 V2 合并为单条条款 -> diff_type='merged'）。"""
    v1 = (
        "第一条 合同标的\n甲方向乙方采购定制软件系统一套。\n"
        "第二条 包装要求\n全部硬件设备应采用防潮防震木箱独立封装并附装箱单。\n"
        "第三条 运输与保险\n乙方负责办理设备抵达甲方仓库前的全程陆路运输及货运一切险。\n"
        "第四条 争议解决\n合同争议提交北京仲裁委员会仲裁解决。\n"
    )
    v2 = (
        "第一条 合同标的\n甲方向乙方采购定制软件系统一套。\n"
        "第二条 包装运输与保险\n"
        "全部硬件设备应采用防潮防震木箱独立封装并附装箱单。"
        "乙方负责办理设备抵达甲方仓库前的全程陆路运输及货运一切险。\n"
        "第三条 争议解决\n合同争议提交北京仲裁委员会仲裁解决。\n"
    )

    res = compare_contracts(v1, v2)
    merged_items = [it for it in res['items'] if it['diff_type'] == 'merged']
    assert len(merged_items) == 1
    mg = merged_items[0]
    assert mg['v1_clause_no'] == '第二条 / 第三条'
    assert mg['v2_clause_no'] == '第二条'
    # 校验序列索引多对一映射："v1:1" -> ["v2:1"] 且 "v1:2" -> ["v2:1"]
    assert res['alignment_map']['v1:1'] == ['v2:1']
    assert res['alignment_map']['v1:2'] == ['v2:1']


def test_05_template_boilerplate_similar_clauses_do_not_mispair():
    """⑤ 模板化相似条款（构造 3 条高相似套话结构的通知/保密/廉洁条款）不得跨条误配。"""
    # V1 含：第一条 标的、第二条 保密条款（套话）、第三条 通知条款（套话）
    v1 = (
        "第一条 合同标的\n甲方向乙方采购云计算资源服务。\n"
        "第二条 保密条款：任何一方对于因签署或履行本合同而知悉的对方商业秘密及技术资料，"
        "均应承担严格的保密责任，未经对方书面同意不得向任何第三方披露，违者应支付违约金人民币拾万元整。\n"
        "第三条 通知条款：任何一方对于因签署或履行本合同而发出的各类书面通知及催告函件，"
        "均应按照本合同确认的通讯地址邮寄送达，未经对方书面同意不得随意变更地址，违者应承担全部法律后果。\n"
    )
    # V2 删除了“第二条 保密条款”，保留“通知条款”（顺延为第二条），并在末尾新增高度套话雷同的“第三条 廉洁条款”
    v2 = (
        "第一条 合同标的\n甲方向乙方采购云计算资源服务。\n"
        "第二条 通知条款：任何一方对于因签署或履行本合同而发出的各类书面通知及催告函件，"
        "均应按照本合同确认的通讯地址邮寄送达，未经对方书面同意不得随意变更地址，违者应承担全部法律后果。\n"
        "第三条 廉洁条款：任何一方对于因签署或履行本合同而涉及的商务洽谈及采购往来，"
        "均应承担严格的廉洁自律责任，未经对方书面同意不得向对方人员提供任何回扣或不正当利益，违者应支付违约金人民币拾万元整。\n"
    )

    res = compare_contracts(v1, v2)
    summary = res['summary']

    # 保密条款必须被识别为 deleted，廉洁条款必须被识别为 added，绝不能把“保密条款”与“廉洁条款”误配为 modified！
    assert summary['modified_count'] == 0
    assert summary['deleted_count'] == 1
    assert summary['added_count'] == 1
    assert summary['renumbered_count'] == 1

    deleted_item = [it for it in res['items'] if it['diff_type'] == 'deleted'][0]
    added_item = [it for it in res['items'] if it['diff_type'] == 'added'][0]
    assert '保密条款' in deleted_item['v1_text']
    assert '廉洁条款' in added_item['v2_text']


def test_06_header_block_party_swap_sneak_edit_detected():
    """⑥ 首部暗改（换签约主体）作为一等公民参与对齐并被雷达检出。"""
    v1 = (
        "采购合同\n"
        "甲方：深圳华星智能集团股份有限公司\n"
        "乙方：广州远航精密制造有限公司\n"
        "第一条 标的物\n甲方向乙方采购精密齿轮箱二十台。\n"
        "第二条 价款\n合同总价为人民币壹佰万元整。\n"
    )
    v2 = (
        "采购合同\n"
        "甲方：深圳华星智能集团股份有限公司\n"
        "乙方：广州远航劳务派遣空壳服务部\n"
        "第一条 标的物\n甲方向乙方采购精密齿轮箱二十台。\n"
        "第二条 价款\n合同总价为人民币壹佰万元整。\n"
    )

    res = compare_contracts(v1, v2)
    header_items = [
        it for it in res['items']
        if it['v1_clause_no'] == '首部' or it['v2_clause_no'] == '首部'
    ]
    assert len(header_items) == 1
    hdr = header_items[0]
    assert hdr['diff_type'] == 'modified'
    assert hdr['is_critical_change'] is True
    assert '主体反转' in hdr['critical_tags']


def test_07_critical_radar_all_five_categories_individually():
    """⑦ 暗改雷达 5 类探针逐类精准断言。"""
    base_prefix = "第一条 标的\n甲方向乙方采购软件系统。\n"

    # 1. 金额/比例异动
    r_amount = compare_contracts(
        base_prefix + "第二条 违约金\n逾期交付的，违约金上限为合同总价的20%。\n",
        base_prefix + "第二条 违约金\n逾期交付的，违约金上限为合同总价的5%。\n",
    )
    mod_amount = [i for i in r_amount['items'] if i['diff_type'] == 'modified'][0]
    assert mod_amount['is_critical_change'] is True
    assert '金额/比例异动' in mod_amount['critical_tags']

    # 2. 管辖与争议方式
    r_juris = compare_contracts(
        base_prefix + "第二条 争议解决\n争议提交甲方所在地人民法院诉讼解决。\n",
        base_prefix + "第二条 争议解决\n争议提交深圳国际仲裁院申请仲裁解决。\n",
    )
    mod_juris = [i for i in r_juris['items'] if i['diff_type'] == 'modified'][0]
    assert mod_juris['is_critical_change'] is True
    assert '管辖与争议方式' in mod_juris['critical_tags']

    # 3. 主体反转
    r_party = compare_contracts(
        base_prefix + "第二条 知识产权\n本合同定制研发成果的知识产权归甲方所有。\n",
        base_prefix + "第二条 知识产权\n本合同定制研发成果的知识产权归乙方所有。\n",
    )
    mod_party = [i for i in r_party['items'] if i['diff_type'] == 'modified'][0]
    assert mod_party['is_critical_change'] is True
    assert '主体反转' in mod_party['critical_tags']

    # 4. 否定与强弱语气
    r_modal = compare_contracts(
        base_prefix + "第二条 转包限制\n未经书面同意，服务商不得将项目转包第三方。\n",
        base_prefix + "第二条 转包限制\n根据项目需要，服务商可以将项目转包第三方且概不负责。\n",
    )
    mod_modal = [i for i in r_modal['items'] if i['diff_type'] == 'modified'][0]
    assert mod_modal['is_critical_change'] is True
    assert '否定与强弱语气' in mod_modal['critical_tags']

    # 5. 期限口径
    r_deadline = compare_contracts(
        base_prefix + "第二条 验收期限\n收货后5个工作日内完成验收，逾期不自动顺延。\n",
        base_prefix + "第二条 验收期限\n收货后30个自然日内完成验收，到期自动续期一年。\n",
    )
    mod_deadline = [i for i in r_deadline['items'] if i['diff_type'] == 'modified'][0]
    assert mod_deadline['is_critical_change'] is True
    assert '期限口径' in mod_deadline['critical_tags']


def test_08_risk_delta_three_states_with_renumbered_clauses_zero_false_positives():
    """⑧ risk_delta 三态（resolved / persisted / new）正确，且顺延条款绝不产生假阳性。"""
    # V1：
    # - 第二条 定金 35%（触发 R01 定金超 20% 限额）-> 在 V2 中改为 15%（应归为 resolved）
    # - 第三条 违约金 50%（触发 R02 违约金过高 >30%）-> 在 V2 中因前面插入新条款顺延为第四条，内容未改（应归为 persisted，绝不能误判为 resolved + new！）
    v1 = (
        "采购合同\n"
        "第一条 合同标的\n甲方向乙方采购服务器设备一批，总价100万元。\n"
        "第二条 定金条款\n甲方应于合同签订之日起三日内向乙方支付合同总额35%的定金。\n"
        "第三条 违约责任\n任何一方违约的，应向守约方支付合同总额50%的违约金。\n"
    )
    # V2：
    # - 在第一条后插入“第二条 交付地点”
    # - 原第二条顺延为“第三条 定金条款”，且定金比例下调为 15%（修复 R01）
    # - 原第三条顺延为“第四条 违约责任”，50% 违约金未改（R02 存续 persisted）
    # - 末尾新增“第五条 免责条款”，含“对间接损失概不负责”（新引入风险 new）
    v2 = (
        "采购合同\n"
        "第一条 合同标的\n甲方向乙方采购服务器设备一批，总价100万元。\n"
        "第二条 交付地点\n设备交付地点为甲方北京亦庄数据中心机房。\n"
        "第三条 定金条款\n甲方应于合同签订之日起三日内向乙方支付合同总额15%的定金。\n"
        "第四条 违约责任\n任何一方违约的，应向守约方支付合同总额50%的违约金。\n"
        "第五条 责任限制\n甲方有权随时解除合同，且对间接损失概不负责。\n"
    )

    diff_res = compare_contracts(v1, v2)
    delta = compute_risk_delta(v1, v2, diff_result=diff_res)

    assert delta['resolved_count'] >= 1
    assert delta['persisted_count'] >= 1
    assert delta['new_count'] >= 1

    # 原第三条（违约金 50%）顺延为第四条后，必须精准归入 persisted，且记录了 v1_clause_no='第三条' -> v2_clause_no='第四条'
    persisted_Match = [
        p for p in delta['persisted']
        if p['v1_clause_no'] == '第三条' and p['v2_clause_no'] == '第四条'
    ]
    assert len(persisted_Match) >= 1

    # 定金 35% -> 15% 必须出现在 resolved 中
    resolved_clauses = {r['v1_clause_no'] for r in delta['resolved']}
    assert '第二条' in resolved_clauses

    # 新增第五条的风险必须出现在 new 中，且不包含顺延的第四条违约金规则
    new_clauses = {n['v2_clause_no'] for n in delta['new']}
    assert '第五条' in new_clauses
    assert '第四条' not in new_clauses


class _FakeAssessLLMClient:
    """模拟首次返回空串、第二次返回合法 JSON 的离线 LLM 客户端。"""

    def __init__(self):
        self.call_count = 0
        self.last_messages = None

    def chat(self, messages, model_tier='flash', **kwargs):
        self.call_count += 1
        self.last_messages = messages
        if self.call_count == 1:
            return LLMResponse(
                content="",
                model="fake-flash",
                prompt_tokens=50,
                completion_tokens=0,
                cost_estimate=0.0,
            )
        payload = {
            "assessments": [
                {
                    "item_id": 2,
                    "clause_label": "第二条",
                    "rating": "trap",
                    "analysis": "对方将管辖法院由甲方所在地暗改为乙方所在地仲裁，显著增加我方维权成本。",
                    "counter_proposal": "建议坚持原第一版约定，由甲方所在地有管辖权的人民法院诉讼解决。",
                }
            ]
        }
        return LLMResponse(
            content=json.dumps(payload, ensure_ascii=False),
            model="fake-flash",
            prompt_tokens=120,
            completion_tokens=80,
            cost_estimate=0.0001,
        )


@pytest.fixture()
def diff_api_env(tmp_path, monkeypatch):
    """隔离初始化临时 SQLite 企业库与 TestClient（严禁触碰 data/enterprise.db）。"""
    db_file = tmp_path / "t57_enterprise.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", upload_dir)

    fb_file = tmp_path / "t57_feedback.db"
    init_fb_db(str(fb_file))
    monkeypatch.setattr(feedback_mod, "DB_PATH", fb_file)

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    # 登录 specialist（属于默认法务租户）
    login_resp = client.post("/api/auth/login", json={"username": "specialist"})
    assert login_resp.status_code == 200
    token = login_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 在数据库预置两个任务：task_own（归属当前用户租户）与 task_other_tenant（归属另一租户）
    v1_file = upload_dir / "v1_base.txt"
    v1_file.write_text(
        "采购合同\n"
        "第一条 合同标的\n甲方向乙方采购服务器十台。\n"
        "第二条 争议解决\n因本合同产生的争议，提交甲方所在地人民法院诉讼管辖。\n",
        encoding="utf-8",
        newline="\n",
    )

    with SessionLocal() as session:
        user_tenant_id = login_resp.json()["user"]["tenant_id"]
        other_tenant = session.query(Tenant).filter(Tenant.id != user_tenant_id).first()
        if other_tenant is None:
            other_tenant = Tenant(code="dept_other_t57", name="其他外部事业部")
            session.add(other_tenant)
            session.flush()

        task_own = ReviewTask(
            title="V1基准采购合同.txt",
            file_name="v1_base.txt",
            file_path=v1_file.as_posix(),
            mode="rules",
            status="done",
            tenant_id=user_tenant_id,
        )
        task_other = ReviewTask(
            title="跨租户保密合同.txt",
            file_name="v1_base.txt",
            file_path=v1_file.as_posix(),
            mode="rules",
            status="done",
            tenant_id=other_tenant.id,
        )
        session.add_all([task_own, task_other])
        session.commit()
        own_id = task_own.id
        other_id = task_other.id

    yield {
        "client": client,
        "headers": headers,
        "own_task_id": own_id,
        "other_task_id": other_id,
        "upload_dir": upload_dir,
        "SessionLocal": SessionLocal,
    }
    worker.shutdown(wait=False)
    reset_worker()


def test_09_api_dual_source_tenant_404_10mb_422_and_assess_retry(diff_api_env, monkeypatch):
    """⑨ API 层：双源组合（task_id+file）/ 临时文件不落 uploads / 跨租户 404 / 10MB 超限 422 / assess 空答案重试。"""
    client: TestClient = diff_api_env["client"]
    headers: dict = diff_api_env["headers"]
    own_task_id: int = diff_api_env["own_task_id"]
    other_task_id: int = diff_api_env["other_task_id"]
    upload_dir: Path = diff_api_env["upload_dir"]
    SessionLocal = diff_api_env["SessionLocal"]

    before_uploads = set(upload_dir.iterdir())

    # 9a) 正常双源比对：base_task_id + target_file
    v2_bytes = (
        "采购合同\n"
        "第一条 合同标的\n甲方向乙方采购服务器十台。\n"
        "第二条 争议解决\n因本合同产生的争议，提交乙方所在地仲裁委员会仲裁管辖。\n"
    ).encode("utf-8")

    resp = client.post(
        "/api/diff/compare",
        data={"base_task_id": str(own_task_id), "run_rule_check": "true"},
        files={"target_file": ("v2_revised.txt", v2_bytes, "text/plain")},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["summary"]["modified_count"] == 1
    assert body["summary"]["critical_change_count"] == 1
    assert body["risk_delta"] is not None

    # 硬约束 2：临时上传文件即用即毁，严禁落入 uploads 目录
    after_uploads = set(upload_dir.iterdir())
    assert after_uploads == before_uploads

    # 9b) 跨租户访问他人的 task_id -> 必须返回 404（硬约束 3）
    resp_cross = client.post(
        "/api/diff/compare",
        data={"base_task_id": str(other_task_id)},
        files={"target_file": ("v2_revised.txt", v2_bytes, "text/plain")},
        headers=headers,
    )
    assert resp_cross.status_code == 404

    # 9c) 单文件超过 10MB -> 必须返回 422（硬约束 2）
    oversized_bytes = b"A" * (10 * 1024 * 1024 + 64)
    resp_big = client.post(
        "/api/diff/compare",
        data={"base_task_id": str(own_task_id)},
        files={"target_file": ("huge.txt", oversized_bytes, "text/plain")},
        headers=headers,
    )
    assert resp_big.status_code == 422
    assert "10MB" in resp_big.json()["detail"]

    # 9d) POST /api/diff/assess：空答案自动重试一次 + <clause_diff_sandbox> 包裹 + 审计日志
    fake_llm = _FakeAssessLLMClient()
    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda: fake_llm)
    monkeypatch.setattr(diff_router_mod, "get_llm_client", lambda: fake_llm)

    assess_resp = client.post(
        "/api/diff/assess",
        json={
            "changed_items": [
                {
                    "item_id": 2,
                    "diff_type": "modified",
                    "v1_clause_no": "第二条",
                    "v2_clause_no": "第二条",
                    "v1_text": "因本合同产生的争议，提交甲方所在地人民法院诉讼管辖。",
                    "v2_text": "因本合同产生的争议，提交乙方所在地仲裁委员会仲裁管辖。",
                    "critical_tags": ["管辖与争议方式", "主体反转"],
                }
            ],
            "contract_type": "采购合同",
            "our_side": "甲方",
        },
        headers=headers,
    )
    assert assess_resp.status_code == 200, assess_resp.text
    assess_data = assess_resp.json()
    assert fake_llm.call_count == 2  # 首次空串触发自动重试
    assert "<clause_diff_sandbox>" in fake_llm.last_messages[1]["content"]
    assert len(assess_data["assessments"]) == 1
    assert assess_data["assessments"][0]["rating"] == "trap"

    # 校验 contract_diff 与 diff_assess 审计日志均已落库
    with SessionLocal() as session:
        actions = {row.action for row in session.query(AuditLog).all()}
        assert "contract_diff" in actions
        assert "diff_assess" in actions
