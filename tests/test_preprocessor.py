# -*- coding: utf-8 -*-
"""T14 单元测试：非标语料清洗器（上市公司公告头尾剥离 + 可选 OCR 兜底）。

覆盖验收锚点（共 12 个纯离线用例）：
    1. 标准合同零误伤（逐字节相等）
    2. 含复杂条款的长本标准合同零误伤
    3. 公告头 + 合同正文：头部精确剥离、正文逐字保留、计数对账
    4. 合同正文 + 公告尾（备查文件 + 保荐核查意见）：尾部精确剥离、计数对账
    5. 头尾双噪音（完整巨潮公告样式）：双端剥离、is_announcement=True、对账等式成立
    6. is_announcement 布尔判定准确性对照
    7. 弱特征防误伤（正文中间或末尾仅出现单一"特此公告"或"董事会"字样，绝不触发剥离）
    8. OCR 关闭（enable_ocr=False）时空文本/扫描件短文本原样返回，ocr_used=False
    9. OCR 开启（enable_ocr=True）但默认无后端：抛 RuntimeError 且含"OCR"提示
    10. OCR 开启且通过 monkeypatch 挂载模拟后端：成功提取文本且 ocr_used=True
    11. 参数异常校验：text=None 或非 str 类型抛出 TypeError
    12. 极端防御边界：全篇仅有公告无合同正文时不误砍为空串，原样退回
"""
import pytest

import core.preprocessor as preprocessor
from core.preprocessor import strip_announcement_noise

# ---------------------------------------------------------------- 构造测试语料
SAMPLE_CONTRACT_BODY = (
    "技术服务合同\n"
    "合同编号：HT-2026-088\n"
    "甲方：北京星辰科技有限公司\n"
    "乙方：上海云智软件开发有限公司\n\n"
    "第一条 服务内容与范围\n"
    "乙方应按照本合同约定为甲方提供企业级智能体系统定制开发服务，交付源代码与技术文档。\n\n"
    "第二条 合同金额与付款方式\n"
    "本合同总金额为人民币壹佰万元整（¥1,000,000.00）。甲方应于验收合格后30日内支付尾款。\n\n"
    "第三条 违约责任\n"
    "任何一方违约，应向守约方支付合同总额20%的违约金。\n\n"
    "第四条 争议解决\n"
    "因本合同引起的任何争议，双方应友好协商；协商不成的，提交甲方所在地人民法院诉讼解决。\n\n"
    "甲方（盖章）：北京星辰科技有限公司\n"
    "乙方（盖章）：上海云智软件开发有限公司\n"
    "签署日期：2026年10月15日\n"
)

SAMPLE_ANNOUNCEMENT_HEAD = (
    "证券代码：300999          证券简称：星辰科技          公告编号：2026-085\n"
    "北京星辰科技有限公司\n"
    "关于签署日常经营重大技术服务合同的公告\n"
    "本公司及董事会全体成员保证信息披露的内容真实、准确、完整，没有虚假记载、误导性陈述或重大遗漏。\n"
    "重要内容提示：\n"
    "1、合同类型：日常经营技术服务合同；\n"
    "2、特别风险提示：本合同履行过程中可能面临不可抗力、市场环境变化等不确定性风险，敬请广大投资者注意投资风险。\n"
    "3、审议程序：本事项已经公司第四届董事会第十二次会议审议通过。\n"
    "一、合同签署概况\n"
    "近日，公司与上海云智软件开发有限公司正式签署了《技术服务合同》，具体全文如下：\n"
)

SAMPLE_ANNOUNCEMENT_TAIL = (
    "特此公告。\n"
    "备查文件：\n"
    "1、第四届董事会第十二次会议决议；\n"
    "2、保荐机构关于公司签署重大合同的核查意见；\n"
    "3、双方签署的《技术服务合同》原件。\n"
    "北京星辰科技有限公司 董事会\n"
    "2026年10月16日\n"
)


# ---------------------------------------------------------------- 测试用例
def test_standard_contract_zero_harm():
    """① 标准合同零误伤：必须逐字节相等，计数全为 0。"""
    cleaned, meta = strip_announcement_noise(SAMPLE_CONTRACT_BODY)
    assert cleaned == SAMPLE_CONTRACT_BODY
    assert meta == {
        'stripped_head_chars': 0,
        'stripped_tail_chars': 0,
        'is_announcement': False,
        'ocr_used': False,
    }


def test_standard_contract_with_board_mentions_zero_harm():
    """② 标准合同正文中提及'董事会审批/公告'等正常业务词汇时零误伤。"""
    contract_with_words = (
        SAMPLE_CONTRACT_BODY
        + "\n第五条 生效条件\n本合同自双方加盖公章且经甲方董事会批准之日起生效，任何一方不得擅自对外发布公告。"
    )
    cleaned, meta = strip_announcement_noise(contract_with_words)
    assert cleaned == contract_with_words
    assert meta['is_announcement'] is False
    assert meta['stripped_head_chars'] == 0
    assert meta['stripped_tail_chars'] == 0


def test_strip_announcement_head_only():
    """③ 公告头 + 合同正文：头部精确剥离，合同正文逐字保留，计数对账成立。"""
    raw = SAMPLE_ANNOUNCEMENT_HEAD + SAMPLE_CONTRACT_BODY
    cleaned, meta = strip_announcement_noise(raw)
    assert cleaned == SAMPLE_CONTRACT_BODY
    assert meta['is_announcement'] is True
    assert meta['stripped_head_chars'] == len(SAMPLE_ANNOUNCEMENT_HEAD)
    assert meta['stripped_tail_chars'] == 0
    assert meta['ocr_used'] is False
    assert len(cleaned) + meta['stripped_head_chars'] + meta['stripped_tail_chars'] == len(raw)


def test_strip_announcement_tail_only():
    """④ 合同正文 + 公告尾（含备查文件与保荐核查意见）：尾部精确剥离，计数对账成立。"""
    raw = SAMPLE_CONTRACT_BODY + SAMPLE_ANNOUNCEMENT_TAIL
    cleaned, meta = strip_announcement_noise(raw)
    assert cleaned == SAMPLE_CONTRACT_BODY
    assert meta['is_announcement'] is True
    assert meta['stripped_head_chars'] == 0
    assert meta['stripped_tail_chars'] == len(SAMPLE_ANNOUNCEMENT_TAIL)
    assert len(cleaned) + meta['stripped_head_chars'] + meta['stripped_tail_chars'] == len(raw)


def test_strip_both_head_and_tail():
    """⑤ 头尾双噪音（盲测 #11/#58 典型样式）：双端剥离，正文一字不差，对账等式成立。"""
    raw = SAMPLE_ANNOUNCEMENT_HEAD + SAMPLE_CONTRACT_BODY + SAMPLE_ANNOUNCEMENT_TAIL
    cleaned, meta = strip_announcement_noise(raw)
    assert cleaned == SAMPLE_CONTRACT_BODY
    assert meta == {
        'stripped_head_chars': len(SAMPLE_ANNOUNCEMENT_HEAD),
        'stripped_tail_chars': len(SAMPLE_ANNOUNCEMENT_TAIL),
        'is_announcement': True,
        'ocr_used': False,
    }
    assert len(cleaned) + meta['stripped_head_chars'] + meta['stripped_tail_chars'] == len(raw)


def test_is_announcement_flag_distinction():
    """⑥ is_announcement 判定：公告包装文本为 True，普通采购/保密协议为 False。"""
    nda_text = (
        "保密协议\n甲方：甲公司\n乙方：乙公司\n"
        "第一条 保密义务\n双方应对合作期间获知的商业秘密承担永久保密义务，违约金50万元。\n"
    )
    _, meta_normal = strip_announcement_noise(nda_text)
    _, meta_ann = strip_announcement_noise(SAMPLE_ANNOUNCEMENT_HEAD + nda_text)
    assert meta_normal['is_announcement'] is False
    assert meta_ann['is_announcement'] is True


def test_weak_single_feature_no_false_strip():
    """⑦ 弱特征防误伤：正文末尾仅有一句孤立的'特此公告。'，无证券代码/备查文件等组合证据时不剥离。"""
    raw = SAMPLE_CONTRACT_BODY + "特此公告。\n"
    cleaned, meta = strip_announcement_noise(raw)
    assert cleaned == raw
    assert meta['is_announcement'] is False
    assert meta['stripped_head_chars'] == 0
    assert meta['stripped_tail_chars'] == 0


def test_ocr_disabled_short_or_empty_text():
    """⑧ OCR 关闭（enable_ocr=False）时，空文本或扫描件极短文本原样返回，ocr_used=False。"""
    short_scan = "   \n  扫描件水印  \n "
    cleaned, meta = strip_announcement_noise(short_scan, enable_ocr=False)
    assert cleaned == short_scan
    assert meta == {
        'stripped_head_chars': 0,
        'stripped_tail_chars': 0,
        'is_announcement': False,
        'ocr_used': False,
    }


def test_ocr_enabled_without_backend_raises_runtime_error():
    """⑨ OCR 开启（enable_ocr=True）且文本过短，默认未挂载引擎时抛 RuntimeError 且含'OCR'提示。"""
    with pytest.raises(RuntimeError) as exc_info:
        strip_announcement_noise("扫描件残余11字", enable_ocr=True, ocr_image_path="scan.pdf")
    assert "OCR" in str(exc_info.value)


def test_ocr_enabled_with_mocked_hook_succeeds(monkeypatch):
    """⑩ OCR 开启且挂载 _try_ocr 钩子时，成功返回 OCR 识别文本且 ocr_used=True。"""
    monkeypatch.setattr(preprocessor, "_try_ocr", lambda path: SAMPLE_CONTRACT_BODY)
    cleaned, meta = strip_announcement_noise("", enable_ocr=True, ocr_image_path="scan.pdf")
    assert cleaned == SAMPLE_CONTRACT_BODY
    assert meta == {
        'stripped_head_chars': 0,
        'stripped_tail_chars': 0,
        'is_announcement': False,
        'ocr_used': True,
    }


@pytest.mark.parametrize("bad_input", [None, 12345, ["合同文本"], {"text": "合同"}])
def test_invalid_text_type_raises_error(bad_input):
    """⑪ 参数类型校验：text 为 None 或非 str 时抛出 TypeError。"""
    with pytest.raises((TypeError, ValueError)):
        strip_announcement_noise(bad_input)


def test_pure_announcement_without_contract_anchor_safe_fallback():
    """⑫ 防御性边界：只有董事会公告正文、完全不包含合同锚点时，宁可不剥离也绝不误删。"""
    only_ann = (
        "证券代码：000001 证券简称：平安银行 公告编号：2026-001\n"
        "本公司及董事会全体成员保证信息披露的内容真实、准确、完整。\n"
        "近日公司召开了年度股东大会，审议通过了年度利润分配方案，具体分红派息日另行通知。\n"
    )
    cleaned, meta = strip_announcement_noise(only_ann)
    assert cleaned == only_ann
    assert meta['stripped_head_chars'] == 0