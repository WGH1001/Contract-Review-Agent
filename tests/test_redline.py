# -*- coding: utf-8 -*-
"""T17 单元测试：Redline 双引擎（Word 原生 OOXML 批注气泡 + PDF 高亮批注副本，共 11 个纯离线用例）。

所有 docx / pdf 样例均在 tmp_path 下运行时动态构造，不依赖外部语料，100% 离线可复现。
"""
import io
import zipfile

import docx
from docx.oxml.ns import qn
import pymupdf
import lxml.etree as ET
import pytest

from core.interfaces import Finding
from core.redline import inject_pdf_highlights, inject_word_comments

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_COMMENTS_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments"
_COMMENTS_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"


# ---------------------------------------------------------------- 动态测试文档构造器
def _make_finding(rule_id='r1', rule_name='违约金比例过高', severity='high',
                  clause_no='第一条', quote='支付合同总额50%的违约金',
                  message='违约金比例50%超过20%红线',
                  suggestion='建议将违约金下调至20%以内',
                  legal_basis='《民法典》第五百八十五条') -> Finding:
    return Finding(
        rule_id=rule_id,
        rule_name=rule_name,
        severity=severity,
        category='违约责任',
        legal_basis=legal_basis,
        clause_no=clause_no,
        quote=quote,
        message=message,
        suggestion=suggestion,
        pos=10,
    )


def _create_sample_docx(path: str):
    """动态构造含标题首段、单 Run 段落、跨多 Run（4个Run）段落的测试 .docx。"""
    doc = docx.Document()
    doc.add_Paragraph if hasattr(doc, 'add_Paragraph') else None
    doc.add_paragraph("技术开发服务合同")
    # 单 Run 段落
    doc.add_paragraph("第一条 违约责任：任何一方违约，应向守约方支付合同总额50%的违约金，并赔偿损失。")
    # 跨多个 Run 的段落（4 个独立 Run）
    p_multi = doc.add_paragraph()
    r1 = p_multi.add_run("第二条 争议解决：因本合同引起的争议，双方应")
    r1.bold = True
    r2 = p_multi.add_run("提交甲方")
    r2.italic = True
    r3 = p_multi.add_run("所在地人民")
    r4 = p_multi.add_run("法院诉讼解决。")
    doc.save(path)


def _create_sample_pdf(path: str):
    """使用 PyMuPDF (fitz) 动态生成 2 页测试 PDF。"""
    pdf = pymupdf.open()
    page1 = pdf.new_page(width=595, height=842)
    page1.insert_text(pymupdf.Point(50, 80), "Contract Title: Service Agreement 2026", fontsize=12)
    page1.insert_text(pymupdf.Point(50, 130), "Clause 1: Penalty shall be 50% of total contract price.", fontsize=11)
    page1.insert_text(pymupdf.Point(50, 180), "Clause 2: Payment cycle is 120 days after acceptance.", fontsize=11)

    page2 = pdf.new_page(width=595, height=842)
    page2.insert_text(pymupdf.Point(50, 100), "Clause 3:Overdue rate is 0.5% per day.", fontsize=11)
    pdf.save(path)
    pdf.close()


# ---------------------------------------------------------------- Word 侧测试用例
def test_word_single_run_comment_injection(tmp_path):
    """① 单 Run 定位：quote 落在单个 run 内，注入批注后 comments.xml 存在且 w:comment 数 = findings 数。"""
    src_path = str(tmp_path / "single_run.docx")
    _create_sample_docx(src_path)
    f1 = _make_finding(quote="支付合同总额50%的违约金")

    out_bytes = inject_word_comments(src_path, [f1], author="测试法务员")
    with zipfile.ZipFile(io.BytesIO(out_bytes), 'r') as zf:
        assert "word/comments.xml" in zf.namelist()
        comments_root = ET.fromstring(zf.read("word/comments.xml"))
        comments = comments_root.findall(f"{{{_W_NS}}}comment")
        assert len(comments) == 1
        assert comments[0].get(f"{{{_W_NS}}}author") == "测试法务员"
        full_text = "\n".join(t.text or "" for t in comments[0].findall(f".//{{{_W_NS}}}t"))
        assert full_text == (
            "🔴 高风险｜违约金比例过高\n"
            "▸ 风险：违约金比例50%超过20%红线\n"
            "▸ 建议：建议将违约金下调至20%以内\n"
            "▸ 依据：《民法典》第五百八十五条"
        )


def test_word_cross_multiple_runs_wrapping(tmp_path):
    """② 跨 Run 定位：quote 横跨 3 个以上 run，切分并精确包裹 commentRangeStart 与 commentRangeEnd。"""
    src_path = str(tmp_path / "cross_run.docx")
    _create_sample_docx(src_path)
    # 该 quote 横跨 p_multi 的 r1("应")、r2("提交甲方")、r3("所在地人民")、r4("法院")
    f_cross = _make_finding(
        rule_id="jurisdiction_bias",
        rule_name="管辖法院偏离",
        severity="medium",
        clause_no="第二条",
        quote="提交甲方所在地人民法院",
        message="管辖地非我方城市",
        suggestion="改为乙方所在地人民法院",
        legal_basis="《民事诉讼法》第三十五条",
    )

    out_bytes = inject_word_comments(src_path, [f_cross])
    reopened = docx.Document(io.BytesIO(out_bytes))
    p_multi = reopened.paragraphs[2]
    # 段落纯文本必须一字不差
    assert p_multi.text == "第二条 争议解决：因本合同引起的争议，双方应提交甲方所在地人民法院诉讼解决。"

    # 检查底层 XML：commentRangeStart 与 commentRangeEnd 之间的文本拼接恰好等于 quote
    children = list(p_multi._p)
    tags = [ET.QName(ch.tag).localname for ch in children]
    assert "commentRangeStart" in tags
    assert "commentRangeEnd" in tags
    start_idx = tags.index("commentRangeStart")
    end_idx = tags.index("commentRangeEnd")
    assert start_idx < end_idx

    wrapped_runs = children[start_idx + 1: end_idx]
    wrapped_text = "".join(
        "".join(t.text or "" for t in r.findall(qn("w:t")))
        for r in wrapped_runs
    )
    assert wrapped_text == "提交甲方所在地人民法院"


def test_word_unmatched_and_global_missing_fallback_to_first_paragraph(tmp_path):
    """③ 绝不丢失：全篇缺失类风险或 quote 未匹配到任何段落时，挂载到文档首段且批注正文前置 '[全篇]'。"""
    src_path = str(tmp_path / "fallback.docx")
    _create_sample_docx(src_path)
    f_missing = _make_finding(
        rule_id="missing_confidentiality",
        rule_name="缺失保密条款",
        severity="low",
        clause_no="全篇",
        quote="",
        message="未发现保密条款",
        suggestion="补充保密义务章节",
        legal_basis="《民法典》第五百零一条",
    )
    f_unmatched = _make_finding(
        rule_id="llm_1",
        rule_name="AI 语义风险",
        severity="high",
        clause_no="第九十九条",
        quote="一段在原合同中完全不存在的句子XYZ",
        message="测试未命中兜底",
        suggestion="核实原文",
        legal_basis="经验判断",
    )

    out_bytes = inject_word_comments(src_path, [f_missing, f_unmatched])
    reopened = docx.Document(io.BytesIO(out_bytes))
    p0_xml = ET.tostring(reopened.paragraphs[0]._p, encoding="unicode")
    # 两条未命中/全篇批注均应挂在首段 p0 上
    assert p0_xml.count("commentRangeStart") == 2
    assert p0_xml.count("commentRangeEnd") == 2

    with zipfile.ZipFile(io.BytesIO(out_bytes), 'r') as zf:
        comments_root = ET.fromstring(zf.read("word/comments.xml"))
        comments = comments_root.findall(f"{{{_W_NS}}}comment")
        assert len(comments) == 2
        for c in comments:
            text_joined = "\n".join(t.text or "" for t in c.findall(f".//{{{_W_NS}}}t"))
            assert text_joined.startswith("[全篇]")
            assert "｜" in text_joined and "▸ 风险：" in text_joined


def test_word_ooxml_four_parts_integrity(tmp_path):
    """④ OOXML 四件套结构合法性：comments.xml、[Content_Types].xml、document.xml.rels 与 w:id 一一对应。"""
    src_path = str(tmp_path / "ooxml.docx")
    _create_sample_docx(src_path)
    findings = [
        _make_finding(quote="支付合同总额50%的违约金", severity="high"),
        _make_finding(quote="提交甲方所在地人民法院", severity="medium"),
    ]
    out_bytes = inject_word_comments(src_path, findings)

    with zipfile.ZipFile(io.BytesIO(out_bytes), 'r') as zf:
        # 1. comments.xml
        c_root = ET.fromstring(zf.read("word/comments.xml"))
        c_ids = [c.get(f"{{{_W_NS}}}id") for c in c_root.findall(f"{{{_W_NS}}}comment")]
        assert len(c_ids) == 2 and len(set(c_ids)) == 2
        for c in c_root.findall(f"{{{_W_NS}}}comment"):
            assert c.get(f"{{{_W_NS}}}author")
            assert "T" in c.get(f"{{{_W_NS}}}date")

        # 2. [Content_Types].xml
        ct_root = ET.fromstring(zf.read("[Content_Types].xml"))
        overrides = [
            el for el in ct_root.findall(f"{{{_CT_NS}}}Override")
            if el.get("PartName") == "/word/comments.xml"
            and el.get("ContentType") == _COMMENTS_CONTENT_TYPE
        ]
        assert len(overrides) == 1

        # 3. word/_rels/document.xml.rels
        rels_root = ET.fromstring(zf.read("word/_rels/document.xml.rels"))
        comment_rels = [
            el for el in rels_root.findall(f"{{{_REL_NS}}}Relationship")
            if el.get("Type") == _COMMENTS_REL_TYPE and el.get("Target") == "comments.xml"
        ]
        assert len(comment_rels) == 1

        # 4. document.xml 中 commentReference 的 w:id 与 comments.xml 一一对应
        doc_root = ET.fromstring(zf.read("word/document.xml"))
        ref_ids = [
            el.get(f"{{{_W_NS}}}id")
            for el in doc_root.findall(f".//{{{_W_NS}}}commentReference")
        ]
        assert sorted(ref_ids) == sorted(c_ids)


def test_word_reopenable_and_paragraph_count_preserved(tmp_path):
    """⑤ 可打开性：输出 bytes 可被 python-docx 重新打开，且段落数、各段正文与源文档完全一致。"""
    src_path = str(tmp_path / "reopen.docx")
    _create_sample_docx(src_path)
    orig_doc = docx.Document(src_path)
    orig_texts = [p.text for p in orig_doc.paragraphs]

    out_bytes = inject_word_comments(src_path, [_make_finding()])
    new_doc = docx.Document(io.BytesIO(out_bytes))
    assert len(new_doc.paragraphs) == len(orig_doc.paragraphs)
    assert [p.text for p in new_doc.paragraphs] == orig_texts


def test_word_source_readonly_and_out_path_bytes_equal(tmp_path):
    """⑥ 源文件只读红线与落盘一致性：源文件注入前后字节级不变，out_docx_path 文件与返回 bytes 相等。"""
    src_path = str(tmp_path / "readonly.docx")
    out_path = str(tmp_path / "out_redline.docx")
    _create_sample_docx(src_path)
    before_src_bytes = open(src_path, "rb").read()

    ret_bytes = inject_word_comments(src_path, [_make_finding()], out_docx_path=out_path)
    after_src_bytes = open(src_path, "rb").read()
    disk_out_bytes = open(out_path, "rb").read()

    assert before_src_bytes == after_src_bytes
    assert ret_bytes == disk_out_bytes


# ---------------------------------------------------------------- PDF 侧测试用例
def test_pdf_highlights_and_severity_colors(tmp_path):
    """⑦ PDF 高亮生成与颜色映射：high→红(1,0,0)、medium→橙(1,0.5,0)、low→黄(1,1,0)，弹窗三段式正确。"""
    src_pdf = str(tmp_path / "sample.pdf")
    out_pdf = str(tmp_path / "out.pdf")
    _create_sample_pdf(src_pdf)
    before_bytes = open(src_pdf, "rb").read()

    findings = [
        _make_finding(rule_id="r_high", severity="high", clause_no="Clause 1",
                      quote="Penalty shall be 50% of total contract price."),
        _make_finding(rule_id="r_med", severity="medium", clause_no="Clause 2",
                      quote="Payment cycle is 120 days after acceptance."),
        _make_finding(rule_id="r_low", severity="low", clause_no="Clause 3",
                      quote="Overdue rate is 0.5% per day."),
    ]

    ret_bytes = inject_pdf_highlights(src_pdf, findings, out_pdf_path=out_pdf, author="AI审查员")
    # 源文件只读不变，落盘文件与返回值一致
    assert open(src_pdf, "rb").read() == before_bytes
    assert open(out_pdf, "rb").read() == ret_bytes

    doc = pymupdf.open(stream=ret_bytes, filetype="pdf")
    # 持有 page 引用（同⑧，PyMuPDF 1.28 页生命周期要求）
    p1 = doc[0]
    p2 = doc[1]
    p1_annots = list(p1.annots())
    p2_annots = list(p2.annots())
    assert len(p1_annots) == 2
    assert len(p2_annots) == 1

    # 校验颜色与三段式批注弹窗内容
    stroke_high = p1_annots[0].colors.get("stroke")
    stroke_med = p1_annots[1].colors.get("stroke")
    stroke_low = p2_annots[0].colors.get("stroke")
    assert stroke_high == pytest.approx((1.0, 0.0, 0.0), abs=0.02)
    assert stroke_med == pytest.approx((1.0, 0.5, 0.0), abs=0.02)
    assert stroke_low == pytest.approx((1.0, 1.0, 0.0), abs=0.02)

    info_high = p1_annots[0].info
    assert info_high.get("title") == "AI审查员"
    assert info_high.get("content").startswith("🔴 高风险｜")
    assert "\n▸ 建议：" in info_high.get("content")
    assert "\n▸ 依据：" in info_high.get("content")
    doc.close()


def test_pdf_unmatched_and_global_fallback_text_annotation(tmp_path):
    """⑧ PDF 绝不丢失兜底：quote 全页未命中或全篇缺失类风险，在首页顶部插入带 '[全篇]' 的 Text Annotation。"""
    src_pdf = str(tmp_path / "fallback.pdf")
    _create_sample_pdf(src_pdf)
    f_unmatched = _make_finding(
        severity="high",
        clause_no="全篇",
        quote="Non-existent clause text in PDF 99999",
        message="缺失不可抗力定义",
        suggestion="补充不可抗力条款",
        legal_basis="《民法典》第五百九十条",
    )

    ret_bytes = inject_pdf_highlights(src_pdf, [f_unmatched])
    doc = pymupdf.open(stream=ret_bytes, filetype="pdf")
    # PyMuPDF 1.28 注意：必须持有 page 引用，临时页 doc[0] 被 GC 后
    # annot.type 等需页绑定的属性会抛 "annotation not bound to any page"
    page0 = doc[0]
    annots = list(page0.annots())
    assert len(annots) == 1
    annot = annots[0]
    assert annot.type[1] == "Text"
    content = annot.info.get("content", "")
    assert content.startswith("[全篇]🔴 高风险｜")
    assert "▸ 建议：补充不可抗力条款" in content
    doc.close()


def test_pdf_normalized_fragment_retry_hit(tmp_path):
    """⑧-b PDF 归一化分片重试：当 quote 含多余空格或跨段差异导致整句未命中时，首尾20字符分片重试命中。"""
    src_pdf = str(tmp_path / "retry.pdf")
    _create_sample_pdf(src_pdf)
    # 故意在后半段加入原文不存在的后缀，使整句 search_for 失败，但前 20 字符分片能命中 Page 1
    f_partial = _make_finding(
        severity="medium",
        clause_no="Clause 1",
        quote="Penalty shall be 50% of total contract price — extra tail noise",
    )
    ret_bytes = inject_pdf_highlights(src_pdf, [f_partial])
    doc = pymupdf.open(stream=ret_bytes, filetype="pdf")
    # 同⑧：持有 page 引用，避免临时页 GC 导致 annot.type 失去页绑定
    page0 = doc[0]
    annots = list(page0.annots())
    assert len(annots) >= 1
    assert annots[0].type[1] == "Highlight"
    doc.close()


def test_empty_findings_returns_original_bytes_verbatim(tmp_path):
    """⑨ findings 为空列表时，Word 与 PDF 均原样返回源文件 bytes（逐字节相等）。"""
    src_docx = str(tmp_path / "empty_op.docx")
    src_pdf = str(tmp_path / "empty_op.pdf")
    _create_sample_docx(src_docx)
    _create_sample_pdf(src_pdf)

    raw_docx = open(src_docx, "rb").read()
    raw_pdf = open(src_pdf, "rb").read()

    assert inject_word_comments(src_docx, []) == raw_docx
    assert inject_pdf_highlights(src_pdf, []) == raw_pdf


def test_invalid_source_path_raises_runtime_error(tmp_path):
    """⑨-b 源路径不存在或文件格式错误时，双引擎均抛出 RuntimeError 人话提示。"""
    with pytest.raises(RuntimeError):
        inject_word_comments(str(tmp_path / "missing.docx"), [])
    with pytest.raises(RuntimeError):
        inject_pdf_highlights(str(tmp_path / "missing.pdf"), [])

    bad_file = tmp_path / "not_a_zip.docx"
    bad_file.write_text("plain text not a docx", encoding="utf-8")
    with pytest.raises(RuntimeError):
        inject_word_comments(str(bad_file), [_make_finding()])
# ---------------------------------------------------------------- T46 扫描件双路线专项测试用例
def _create_scanned_image_pdf(path: str, text_lines: list[str]) -> None:
    """动态构造纯位图扫描件 PDF（页内无任何文本层）。"""
    src = pymupdf.open()
    page = src.new_page(width=595, height=842)
    y = 80
    for line in text_lines:
        page.insert_text(pymupdf.Point(50, y), line, fontsize=14, fontname="china-s")
        y += 28
    pix = page.get_pixmap(dpi=200)

    dst = pymupdf.open()
    dst_page = dst.new_page(width=595, height=842)
    dst_page.insert_image(dst_page.rect, pixmap=pix)
    dst.save(path)
    dst.close()
    src.close()


def test_t46_pdf_sandwich_text_insertion(tmp_path):
    """T46-① 夹心层透明文本写入与可搜索性：
    纯图片 PDF 注入夹心层后，页面 get_text 包含文字，且 search_for 可命中对应文本坐标。
    """
    from core.redline import _apply_sandwich_layer

    pdf_path = str(tmp_path / "sandwich_test.pdf")
    lines = ["工程设备采购合同", "第一条 合同金额：本合同总价为人民币伍拾万元整。"]
    _create_scanned_image_pdf(pdf_path, lines)

    doc_raw = pymupdf.open(pdf_path)
    # 原扫描件位图确认无任何文字
    assert doc_raw[0].get_text().strip() == ""
    assert doc_raw[0].search_for("合同金额") == []

    # 模拟 OCR 提取的数据
    ocr_data = [{
        'page_index': 0,
        'page_width': 595.0,
        'page_height': 842.0,
        'img_width': 1653.0,
        'img_height': 2339.0,
        'lines': [
            {'box': [[138.0, 222.0], [500.0, 222.0], [500.0, 260.0], [138.0, 260.0]],
             'text': "第一条 合同金额：本合同总价为人民币伍拾万元整。", 'score': 0.99}
        ]
    }]

    doc_sandwich = _apply_sandwich_layer(doc_raw, ocr_data)
    # 注入夹心层后：可提取文字且 search_for 能命中
    page0 = doc_sandwich[0]
    assert "合同金额" in page0.get_text()
    rects = page0.search_for("合同金额")
    assert len(rects) >= 1
    assert rects[0].width > 0 and rects[0].height > 0
    doc_sandwich.close()


def test_t46_pdf_scanned_redline_highlight_injection(tmp_path):
    """T46-② 扫描件端到端导出有效高亮批注：
    纯图片扫描件输入带 quote 的 Finding，导出 Redline 包含有效 Highlight 批注（而非退化为首页顶部 Text 批注）。
    """
    from core.parser import parse_document

    pdf_path = str(tmp_path / "scanned_contract.pdf")
    out_pdf_path = str(tmp_path / "scanned_out.pdf")
    lines = [
        "工程设备采购合同",
        "第一条 合同金额：本合同总价为人民币伍拾万元整。",
        "第二条 付款方式：合同签订后七个工作日内支付预付款。",
        "第三条 违约责任：任何一方违约应支付合同总额50%的违约金。",
        "第四条 验收标准：设备安装调试完成后，由甲方组织连续七十二小时试运行验收。",
        "第五条 质保期：验收合格之日起提供三十六个月免费质保服务。",
    ]
    _create_scanned_image_pdf(pdf_path, lines)

    # 先走正常文档解析，生成伴生 OCR 缓存与 .ocr.json
    parsed = parse_document(pdf_path)
    assert len(parsed.text) >= 50

    finding = _make_finding(
        rule_id="r1",
        rule_name="违约金比例过高",
        severity="high",
        clause_no="第三条",
        quote="违约应支付合同总额50%的违约金",
        message="50%违约金超过红线",
        suggestion="调减至20%以内",
        legal_basis="《民法典》第五百八十五条"
    )

    out_bytes = inject_pdf_highlights(pdf_path, [finding], out_pdf_path=out_pdf_path)
    assert len(out_bytes) > 0

    doc_out = pymupdf.open(stream=out_bytes, filetype="pdf")
    page0 = doc_out[0]
    annots = list(page0.annots())

    # 验证产生的高亮批注
    highlight_annots = [a for a in annots if a.type[1] == "Highlight"]
    assert len(highlight_annots) >= 1, "扫描件必须命中并生成 Highlight 类型批注"

    info = highlight_annots[0].info
    assert "🔴 高风险｜违约金比例过高" in info.get("content", "")
    assert "▸ 建议：调减至20%以内" in info.get("content", "")
    doc_out.close()


def test_t46_pdf_text_layer_behavior_unaffected(tmp_path):
    """T46-③ 文本型 PDF 行为不回归验证：
    普通含文本层的 PDF 导出 Redline 时不触发 OCR、不生成 .ocr.json，既有高亮行为保持一致。
    """
    from pathlib import Path

    pdf_path = str(tmp_path / "normal_text.pdf")
    _create_sample_pdf(pdf_path)

    finding = _make_finding(
        severity="medium",
        clause_no="Clause 2",
        quote="Payment cycle is 120 days after acceptance."
    )

    out_bytes = inject_pdf_highlights(pdf_path, [finding])
    # 确认普通文本型 PDF 不会产生 .ocr.json 缓存
    assert not Path(pdf_path + ".ocr.json").exists()

    doc_out = pymupdf.open(stream=out_bytes, filetype="pdf")
    page0 = doc_out[0]
    annots = [a for a in page0.annots() if a.type[1] == "Highlight"]
    assert len(annots) >= 1
    doc_out.close()


def test_t46_pdf_route_b_ocr_fuzzy_bbox_fallback(tmp_path):
    """T46-④ 路线 B 兜底容错验证：
    当 Finding.quote 包含 OCR 漏字/错别字致 search_for 无法精确匹配时，路线 B 通过 OCR bbox 实现模糊匹配高亮。
    """
    from core.redline import _match_ocr_boxes_fallback

    doc = pymupdf.open()
    doc.new_page(width=595, height=842)

    ocr_data = [{
        'page_index': 0,
        'page_width': 595.0,
        'page_height': 842.0,
        'img_width': 1000.0,
        'img_height': 1400.0,
        'lines': [
            {'box': [[100.0, 200.0], [400.0, 200.0], [400.0, 240.0], [100.0, 240.0]],
             'text': "逾期付款违约金按日万分之五计算", 'score': 0.95}
        ]
    }]

    # quote 与 OCR 文本有轻微差异（末尾缺少几字），测试路线 B 依然能锁定 bbox
    imperfect_quote = "逾期付款违约金按日"
    hits = _match_ocr_boxes_fallback(ocr_data, imperfect_quote, doc)
    assert len(hits) == 1
    p_idx, rects = hits[0]
    assert p_idx == 0
    assert len(rects) == 1
    assert rects[0].width > 0 and rects[0].height > 0
    doc.close()


# ---------------------------------------------------------------- T77 Word 字符级底纹专项测试用例
def _get_run_shading_fill(r_el) -> str | None:
    rPr = r_el.find(qn("w:rPr"))
    if rPr is None:
        return None
    shd = rPr.find(qn("w:shd"))
    if shd is None:
        return None
    return shd.get(qn("w:fill"))


def test_t77_word_severity_shading_colors_and_preserve_rpr(tmp_path):
    """T77-① 高/中/低危字符级底纹颜色映射（FCE4E4/FFF0DB/FFFBE0）且保留原 rPr 格式、不染前后文。"""
    from docx.oxml import OxmlElement

    src_path = str(tmp_path / "t77_colors.docx")
    doc = docx.Document()
    doc.add_paragraph("采购框架合同")
    p_high = doc.add_paragraph("第一条：违约方须支付合同总额50%的违约金，请核实。")
    p_med = doc.add_paragraph()
    r_m1 = p_med.add_run("第二条：")
    r_m1.bold = True
    r_m2 = p_med.add_run("提交甲方所在地")
    r_m2.italic = True
    r_m3 = p_med.add_run("人民法院诉讼。")
    r_m3.underline = True
    p_low = doc.add_paragraph("第三条：本合同有效期为十年整。")
    doc.save(src_path)

    findings = [
        _make_finding(rule_id="r_h", severity="high", clause_no="第一条", quote="支付合同总额50%的违约金"),
        _make_finding(rule_id="r_m", severity="medium", clause_no="第二条", quote="提交甲方所在地人民法院"),
        _make_finding(rule_id="r_l", severity="low", clause_no="第三条", quote="有效期为十年"),
    ]
    out_bytes = inject_word_comments(src_path, findings)
    reopened = docx.Document(io.BytesIO(out_bytes))

    # 校验高危段仅命中区间着 FCE4E4，前后文无底纹
    p1_runs = [r._r for r in reopened.paragraphs[1].runs if "".join(t.text or "" for t in r._r.findall(qn("w:t")))]
    assert [( "".join(t.text or "" for t in r.findall(qn("w:t"))), _get_run_shading_fill(r)) for r in p1_runs] == [
        ("第一条：违约方须", None),
        ("支付合同总额50%的违约金", "FCE4E4"),
        ("，请核实。", None),
    ]

    # 校验中危跨 Run 着 FFF0DB，且保留斜体/下划线，未命中的加粗前缀与句号无底纹
    p2_runs = [r._r for r in reopened.paragraphs[2].runs if "".join(t.text or "" for t in r._r.findall(qn("w:t")))]
    p2_map = [("".join(t.text or "" for t in r.findall(qn("w:t"))), _get_run_shading_fill(r), r) for r in p2_runs]
    assert [(txt, fill) for txt, fill, _ in p2_map] == [
        ("第二条：", None),
        ("提交甲方所在地", "FFF0DB"),
        ("人民法院", "FFF0DB"),
        ("诉讼。", None),
    ]
    assert p2_map[1][2].find(qn("w:rPr")).find(qn("w:i")) is not None
    assert p2_map[2][2].find(qn("w:rPr")).find(qn("w:u")) is not None

    # 校验低危着 FFFBE0
    p3_runs = [r._r for r in reopened.paragraphs[3].runs if "".join(t.text or "" for t in r._r.findall(qn("w:t")))]
    assert [(_get_run_shading_fill(r), "".join(t.text or "" for t in r.findall(qn("w:t")))) for r in p3_runs] == [
        (None, "第三条：本合同"),
        ("FFFBE0", "有效期为十年"),
        (None, "整。"),
    ]

    # 校验 CommentReference 引用节点未被注入 w:shd
    doc_root = ET.fromstring(zipfile.ZipFile(io.BytesIO(out_bytes)).read("word/document.xml"))
    for ref in doc_root.findall(f".//{{{_W_NS}}}commentReference"):
        parent_r = ref.getparent()
        assert _get_run_shading_fill(parent_r) is None
    assert OxmlElement is not None


def test_t77_word_overlapping_severity_priority_both_orders(tmp_path):
    """T77-② 重叠命中优先级：无论低→高还是高→低顺序，重叠区间均保留高危 FCE4E4，非重叠区间保留各自等级色。"""
    src_a = str(tmp_path / "overlap_low_then_high.docx")
    src_b = str(tmp_path / "overlap_high_then_low.docx")
    for p_file in (src_a, src_b):
        d = docx.Document()
        d.add_paragraph("主合同")
        d.add_paragraph("甲方有权单方解除合同并要求支付百分之五十违约金。")
        d.save(p_file)

    f_low = _make_finding(rule_id="r_low", severity="low", clause_no="第一条", quote="单方解除合同并要求支付")
    f_high = _make_finding(rule_id="r_high", severity="high", clause_no="第一条", quote="要求支付百分之五十违约金")

    # 顺序 A：先低危后高危
    out_a = inject_word_comments(src_a, [f_low, f_high])
    doc_a = docx.Document(io.BytesIO(out_a))
    runs_a = [
        ("".join(t.text or "" for t in r._r.findall(qn("w:t"))), _get_run_shading_fill(r._r))
        for r in doc_a.paragraphs[1].runs
        if "".join(t.text or "" for t in r._r.findall(qn("w:t")))
    ]
    assert runs_a == [
        ("甲方有权", None),
        ("单方解除合同并", "FFFBE0"),
        ("要求支付", "FCE4E4"),
        ("百分之五十违约金", "FCE4E4"),
        ("。", None),
    ]

    # 顺序 B：先高危后低危（高危绝不被低危降级覆盖）
    out_b = inject_word_comments(src_b, [f_high, f_low])
    doc_b = docx.Document(io.BytesIO(out_b))
    runs_b = [
        ("".join(t.text or "" for t in r._r.findall(qn("w:t"))), _get_run_shading_fill(r._r))
        for r in doc_b.paragraphs[1].runs
        if "".join(t.text or "" for t in r._r.findall(qn("w:t")))
    ]
    assert runs_b == [
        ("甲方有权", None),
        ("单方解除合同并", "FFFBE0"),
        ("要求支付", "FCE4E4"),
        ("百分之五十违约金", "FCE4E4"),
        ("。", None),
    ]


def test_t77_word_rpr_schema_order_and_preserve_custom_shading(tmp_path):
    """T77-③ OOXML <w:rPr> 子元素顺序合法（插在 w:lang/eastAsianLayout/rPrChange 前），且保留非三色自定义底纹。"""
    from docx.oxml import OxmlElement

    src_path = str(tmp_path / "rpr_schema_custom.docx")
    doc = docx.Document()
    doc.add_paragraph("合同标题")

    # 段落 1：含 w:b、w:lang、w:eastAsianLayout、w:rPrChange，无现有底纹
    p1 = doc.add_paragraph()
    r1 = p1.add_run("付款周期为验收后一百八十天。")
    r1.bold = True
    rPr1 = r1._r.get_or_add_rPr()
    for tag in ("w:lang", "w:eastAsianLayout", "w:rPrChange"):
        el = OxmlElement(tag)
        if tag == "w:lang":
            el.set(qn("w:val"), "zh-CN")
        elif tag == "w:rPrChange":
            el.set(qn("w:id"), "99")
            el.set(qn("w:author"), "tester")
        rPr1.append(el)

    # 段落 2：自带灰色自定义底纹 D9D9D9 与原有 highlight，不应被风险底纹覆盖
    p2 = doc.add_paragraph()
    r2 = p2.add_run("核心违约责任条款须支付总额50%违约金。")
    rPr2 = r2._r.get_or_add_rPr()
    hl = OxmlElement("w:highlight")
    hl.set(qn("w:val"), "cyan")
    rPr2.append(hl)
    shd2 = OxmlElement("w:shd")
    shd2.set(qn("w:val"), "clear")
    shd2.set(qn("w:color"), "auto")
    shd2.set(qn("w:fill"), "D9D9D9")
    rPr2.append(shd2)

    # 段落 3：w:fill="auto" 的空底纹，应写入我方风险色
    p3 = doc.add_paragraph()
    r3 = p3.add_run("逾期每日按万分之十计息。")
    rPr3 = r3._r.get_or_add_rPr()
    shd3 = OxmlElement("w:shd")
    shd3.set(qn("w:val"), "clear")
    shd3.set(qn("w:color"), "auto")
    shd3.set(qn("w:fill"), "auto")
    rPr3.append(shd3)

    doc.save(src_path)

    findings = [
        _make_finding(rule_id="r1", severity="medium", quote="验收后一百八十天"),
        _make_finding(rule_id="r2", severity="high", quote="支付总额50%违约金"),
        _make_finding(rule_id="r3", severity="high", quote="逾期每日按万分之十计息"),
    ]
    out_bytes = inject_word_comments(src_path, findings)
    reopened = docx.Document(io.BytesIO(out_bytes))

    # 校验 p1 中 w:shd 排在 w:b 之后且严格在 w:lang / w:eastAsianLayout / w:rPrChange 之前
    target_r1 = next(
        r._r for r in reopened.paragraphs[1].runs
        if "".join(t.text or "" for t in r._r.findall(qn("w:t"))) == "验收后一百八十天"
    )
    child_tags = [ET.QName(c.tag).localname for c in target_r1.find(qn("w:rPr"))]
    assert "shd" in child_tags
    assert child_tags.index("b") < child_tags.index("shd")
    assert child_tags.index("shd") < child_tags.index("lang")
    assert child_tags.index("shd") < child_tags.index("eastAsianLayout")
    assert child_tags.index("shd") < child_tags.index("rPrChange")

    # 校验 p2 原非三色自定义底纹 D9D9D9 与 cyan highlight 均原样保留
    target_r2 = next(
        r._r for r in reopened.paragraphs[2].runs
        if "".join(t.text or "" for t in r._r.findall(qn("w:t"))) == "支付总额50%违约金"
    )
    assert _get_run_shading_fill(target_r2) == "D9D9D9"
    assert target_r2.find(qn("w:rPr")).find(qn("w:highlight")).get(qn("w:val")) == "cyan"

    # 校验 p3 原 auto 空底纹被覆盖写入 FCE4E4
    target_r3 = next(
        r._r for r in reopened.paragraphs[3].runs
        if "".join(t.text or "" for t in r._r.findall(qn("w:t"))) == "逾期每日按万分之十计息"
    )
    assert _get_run_shading_fill(target_r3) == "FCE4E4"


def test_t77_word_table_cell_shading_and_global_fallback_clean(tmp_path):
    """T77-④ 表格单元格内命中着字符级底纹且不污染 w:tcPr；全篇缺失/未命中挂首段不染花标题。"""
    from docx.oxml import OxmlElement

    src_path = str(tmp_path / "table_and_global.docx")
    doc = docx.Document()
    doc.add_paragraph("设备供货框架协议")
    tbl = doc.add_table(rows=2, cols=2)
    # 表头单元格设置深蓝底色
    hdr_tcPr = tbl.cell(0, 0)._tc.get_or_add_tcPr()
    hdr_shd = OxmlElement("w:shd")
    hdr_shd.set(qn("w:val"), "clear")
    hdr_shd.set(qn("w:color"), "auto")
    hdr_shd.set(qn("w:fill"), "1F4E79")
    hdr_tcPr.append(hdr_shd)
    tbl.cell(0, 0).text = "条款项目"
    tbl.cell(0, 1).text = "约定内容"
    tbl.cell(1, 0).text = "违约金"
    tbl.cell(1, 1).text = "若延期交货，供方应支付合同总价30%的违约金。"
    doc.save(src_path)

    findings = [
        _make_finding(rule_id="r_tbl", severity="high", clause_no="报价表", quote="支付合同总价30%的违约金"),
        _make_finding(rule_id="r_global", severity="low", clause_no="全篇", quote="", message="缺失保密条款"),
        _make_finding(rule_id="r_miss", severity="medium", clause_no="第九条", quote="一段原合同中完全不存在的条文"),
    ]
    out_bytes = inject_word_comments(src_path, findings)
    reopened = docx.Document(io.BytesIO(out_bytes))

    # 表格表头 tcPr 底色保持 1F4E79，数据格无 tcPr 底色，命中的正文 Run 仅着字符级底纹 FCE4E4
    out_tbl = reopened.tables[0]
    assert out_tbl.cell(0, 0)._tc.find(qn("w:tcPr")).find(qn("w:shd")).get(qn("w:fill")) == "1F4E79"
    body_tcPr = out_tbl.cell(1, 1)._tc.find(qn("w:tcPr"))
    assert body_tcPr is None or body_tcPr.find(qn("w:shd")) is None

    cell_runs = [
        ("".join(t.text or "" for t in r._r.findall(qn("w:t"))), _get_run_shading_fill(r._r))
        for r in out_tbl.cell(1, 1).paragraphs[0].runs
        if "".join(t.text or "" for t in r._r.findall(qn("w:t")))
    ]
    assert cell_runs == [
        ("若延期交货，供方应", None),
        ("支付合同总价30%的违约金", "FCE4E4"),
        ("。", None),
    ]

    # 首段（合同标题）挂载了 2 条全篇/未命中批注，但没有任何 Run 被加底纹
    p0 = reopened.paragraphs[0]
    p0_xml = ET.tostring(p0._p, encoding="unicode")
    assert p0_xml.count("commentRangeStart") == 2
    for r in p0.runs:
        assert _get_run_shading_fill(r._r) is None