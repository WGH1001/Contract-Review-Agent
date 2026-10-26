# -*- coding: utf-8 -*-
"""T29 扫描件 PDF 离线 OCR 端到端测试（RapidOCR + fitz 渲染 + 伴生缓存）。

覆盖：
    ① 图片型 PDF（无文本层）→ parse_document 自动 OCR 提取文本；
    ② OCR 成功后写 <file>.ocr.txt 伴生缓存，第二次解析秒读缓存；
    ③ 空白图片 PDF → OCR 后仍不足 100 字 → ValueError（不包壳）；
    ④ 有文本层的正常 PDF 不触发 OCR（不产生缓存文件）。

全部离线：样例 PDF 运行时动态生成到 tmp_path（fitz 渲染文字页为位图
后嵌入新 PDF，模拟"无文本层的扫描件"），不依赖网络与真实语料。
"""
from pathlib import Path

import pymupdf
import pytest

from core.parser import parse_document


def _make_image_only_pdf(path: Path, text: str, fontsize: int = 14) -> None:
    """构造"图片型扫描件"PDF：先把文字渲染为位图页，再将位图嵌入新 PDF。

    产物不含任何文本层（page.get_text() 为空），与真实扫描件同构。
    """
    # 1. 在临时文档上绘制文字并渲染为高分辨率位图（保证 OCR 可识别）
    # ★ 必须用内置中文字体 china-s：默认 helv 渲染不了汉字（位图为空白）
    src = pymupdf.open()
    page = src.new_page(width=595, height=842)  # A4
    y = 80
    for line in text.splitlines():
        page.insert_text(pymupdf.Point(50, y), line, fontsize=14, fontname="china-s")
        y += fontsize * 2
    pix = page.get_pixmap(dpi=200)

    # 2. 新文档中嵌入该位图（无文本层）
    dst = pymupdf.open()
    dst_page = dst.new_page(width=595, height=842)
    dst_page.insert_image(dst_page.rect, pixmap=pix)
    dst.save(str(path))
    dst.close()
    src.close()


def _make_blank_image_pdf(path: Path) -> None:
    """构造纯白图片页 PDF（OCR 识别不出任何文字）。"""
    src = pymupdf.open()
    page = src.new_page(width=595, height=842)
    pix = page.get_pixmap(dpi=100)

    dst = pymupdf.open()
    dst_page = dst.new_page(width=595, height=842)
    dst_page.insert_image(dst_page.rect, pixmap=pix)
    dst.save(str(path))
    dst.close()
    src.close()


CONTRACT_LINES = "\n".join(
    [
        "工程设备采购合同",
        "甲方：豆神香港科技有限公司",
        "乙方：中科智算股份有限公司",
        "第一条 合同金额：本合同总价为人民币伍拾万元整。",
        "第二条 付款方式：合同签订后七个工作日内支付预付款。",
        "第三条 违约责任：任何一方违约应赔偿对方全部损失。",
        "第四条 争议解决：协商不成的提交甲方所在地法院诉讼。",
    ]
)


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_image_pdf_ocr_extracts_text(tmp_path):
    """① 图片型 PDF → 自动 OCR 提取中文文本（不再被扫描件防护拦截）。"""
    pdf = tmp_path / "scan_contract.pdf"
    _make_image_only_pdf(pdf, CONTRACT_LINES)

    doc = parse_document(str(pdf))
    assert doc.source_type == "pdf"
    # OCR 能识别出足够文本（断言长度而非逐字，容忍 OCR 个别字符误差）
    assert len(doc.text.strip()) >= 100
    assert "合同" in doc.text  # 高频核心词 OCR 置信度高


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_ocr_cache_written_and_reused(tmp_path):
    """② OCR 成功后写伴生缓存 <file>.ocr.txt；二次解析直接读缓存。"""
    pdf = tmp_path / "cached_contract.pdf"
    _make_image_only_pdf(pdf, CONTRACT_LINES)

    first = parse_document(str(pdf))
    cache = Path(str(pdf) + ".ocr.txt")
    assert cache.exists(), "OCR 成功后必须写伴生缓存文件"

    # 缓存内容与首次解析一致；二次解析走缓存（结果逐字节相同）
    second = parse_document(str(pdf))
    assert second.text == first.text == cache.read_text(encoding="utf-8")


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_blank_image_pdf_raises_valueerror(tmp_path):
    """③ 空白图片 PDF → OCR 后仍不足 100 字 → 抛 ValueError（不包壳）。"""
    pdf = tmp_path / "blank_scan.pdf"
    _make_blank_image_pdf(pdf)

    with pytest.raises(ValueError):
        parse_document(str(pdf))
    # 失败不得写缓存（避免坏结果被缓存放大）
    assert not Path(str(pdf) + ".ocr.txt").exists()


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_text_layer_pdf_skips_ocr(tmp_path):
    """④ 有文本层的正常 PDF 不触发 OCR（无缓存文件产生）。"""
    pdf = tmp_path / "normal.pdf"
    doc_src = pymupdf.open()
    page = doc_src.new_page(width=595, height=842)
    page.insert_text(pymupdf.Point(50, 80), CONTRACT_LINES, fontsize=11)
    doc_src.save(str(pdf))
    doc_src.close()

    doc = parse_document(str(pdf))
    assert len(doc.text.strip()) >= 100
    assert not Path(str(pdf) + ".ocr.txt").exists()


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
def test_image_png_ocr_extracts_text(tmp_path):
    """⑤ 直接上传合同拍照图片（.png）→ 自动 OCR 提取中文文本并写伴生缓存。"""
    src = pymupdf.open()
    page = src.new_page(width=595, height=842)
    y = 80
    for line in CONTRACT_LINES.splitlines():
        page.insert_text(pymupdf.Point(50, y), line, fontsize=14, fontname="china-s")
        y += 28
    pix = page.get_pixmap(dpi=200)
    png_path = tmp_path / "photo_contract.png"
    pix.save(str(png_path))
    src.close()

    doc = parse_document(str(png_path))
    assert doc.source_type == "txt"
    assert doc.pages == 1
    assert len(doc.text.strip()) >= 100
    assert "合同" in doc.text
    assert Path(str(png_path) + ".ocr.txt").exists()

