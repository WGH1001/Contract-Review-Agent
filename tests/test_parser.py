# -*- coding: utf-8 -*-
"""T1 文档解析验收测试（运行时动态生成样例，不依赖外部文件）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.parser import parse_document
from core.interfaces import ParsedDoc


@pytest.fixture(scope='module')
def docx_path(tmp_path_factory):
    from docx import Document
    d = Document()
    d.add_paragraph('第一条 服务内容')
    d.add_paragraph('乙方为甲方开发软件系统一套。')
    d.add_paragraph('')
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text = '合同金额'
    t.cell(0, 1).text = '人民币伍拾万元整'
    p = tmp_path_factory.mktemp('samples') / 't.docx'
    d.save(str(p))
    return p


@pytest.fixture(scope='module')
def pdf_path(tmp_path_factory):
    pymupdf = pytest.importorskip('pymupdf')
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), '第一条 服务内容\n乙方为甲方开发软件系统一套。', fontname='china-s')
    p = tmp_path_factory.mktemp('samples') / 't.pdf'
    doc.save(str(p))
    doc.close()
    return p


@pytest.fixture(scope='module')
def gbk_path(tmp_path_factory):
    p = tmp_path_factory.mktemp('samples') / 't.txt'
    p.write_bytes('第一条 服务内容\n乙方为甲方开发软件系统一套。'.encode('gbk'))
    return p


def test_parse_docx(docx_path):
    r = parse_document(str(docx_path))
    assert isinstance(r, ParsedDoc) and r.source_type == 'docx' and r.pages == 1
    assert '服务内容' in r.text and '开发软件系统' in r.text
    assert '合同金额' in r.text and '伍拾万元整' in r.text  # 表格文字必须提取到
    assert '\n' in r.text


def test_parse_pdf(pdf_path):
    r = parse_document(str(pdf_path))
    assert r.source_type == 'pdf' and r.pages == 1
    assert '服务内容' in r.text


def test_parse_txt_utf8(tmp_path):
    p = tmp_path / 't.txt'
    p.write_text('合同正文测试', encoding='utf-8')
    r = parse_document(str(p))
    assert r.source_type == 'txt' and '合同正文测试' in r.text


def test_parse_txt_gbk(gbk_path):
    r = parse_document(str(gbk_path))
    assert '服务内容' in r.text  # gbk 兜底解码


def test_file_not_found():
    with pytest.raises(FileNotFoundError):
        parse_document('Z:/不存在的文件.docx')


def test_unsupported_ext(tmp_path):
    p = tmp_path / 't.zip'
    p.write_bytes(b'PK')
    with pytest.raises(ValueError):
        parse_document(str(p))


def test_corrupted_docx(tmp_path):
    p = tmp_path / 'bad.docx'
    p.write_bytes(b'this is not a zip')
    with pytest.raises(RuntimeError):
        parse_document(str(p))


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
