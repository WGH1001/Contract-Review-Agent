# -*- coding: utf-8 -*-
"""T1 文档解析模块 [Gemini-Flash]

实现规格（签名不得修改）：
    parse_document(file_path) -> ParsedDoc

行为要求：
    1. .docx：用 python-docx（from docx import Document）。
       - 正文段落：遍历 doc.paragraphs，跳过 strip 后为空的段落；
       - 表格文字：遍历 doc.tables 每行每格 cell.text，strip 后非空则追加；
       - 所有文本片段用 '\n' 连接成一个字符串；
       - pages = 1（docx 无固定分页概念）。
    2. .pdf：用 PyMuPDF（import fitz）。
       - fitz.open(file_path) 后逐页 page.get_text()，用 '\n' 连接；
       - pages = 页数；with 语句确保关闭。
    3. .txt / .md：按字节读取，依次尝试 utf-8 / gbk / utf-16 解码，
       全部失败则 utf-8 + errors='replace'；pages = 1。
    4. 其他扩展名：raise ValueError(f'不支持的文件类型: {ext}，当前支持 docx/pdf/txt')
    5. 文件不存在：raise FileNotFoundError（不得自行捕获吞掉）。
    6. 解析过程中的任何异常（docx 损坏、pdf 加密等）：
       raise RuntimeError(f'解析失败: {原始异常}') —— 不得吞异常返回空串。

禁止事项：
    - 不得引入 requirements.txt 之外的第三方库；
    - 不得修改函数签名与 core/interfaces.py；
    - 不得 print（库模块静默工作）。
"""
from pathlib import Path

from core.interfaces import ParsedDoc

SUPPORTED = {'.docx', '.pdf', '.txt', '.md'}


def parse_document(file_path: str) -> ParsedDoc:
    """解析合同文件为纯文本。

    Args:
        file_path: 合同文件路径（.docx / .pdf / .txt / .md）。

    Returns:
        ParsedDoc: text 为全文纯文本；source_type 为 'docx'|'pdf'|'txt'；pages 为页数。

    Raises:
        FileNotFoundError: 文件不存在。
        ValueError: 扩展名不支持。
        RuntimeError: 解析失败（文件损坏、加密等）。
    """
    path = Path(file_path)

    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    ext = path.suffix.lower()

    if ext not in SUPPORTED:
        raise ValueError(f"不支持的文件类型: {ext}，当前支持 docx/pdf/txt")

    source_type = ext.replace('.', '')
    if source_type == 'md':
        source_type = 'txt'

    try:
        if ext == '.docx':
            from docx import Document
            doc = Document(file_path)
            text_parts = []

            for para in doc.paragraphs:
                text = para.text.strip()
                if text:
                    text_parts.append(text)

            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        text = cell.text.strip()
                        if text:
                            text_parts.append(text)

            return ParsedDoc(text="\n".join(text_parts), source_type=source_type, pages=1)

        elif ext == '.pdf':
            import fitz
            text_parts = []
            pages = 0
            with fitz.open(file_path) as doc:
                pages = doc.page_count
                for page in doc:
                    text_parts.append(page.get_text())
            return ParsedDoc(text="\n".join(text_parts), source_type=source_type, pages=pages)

        elif ext in {'.txt', '.md'}:
            raw_bytes = path.read_bytes()
            text = None
            for encoding in ['utf-8', 'gbk', 'utf-16']:
                try:
                    text = raw_bytes.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue

            if text is None:
                text = raw_bytes.decode('utf-8', errors='replace')

            return ParsedDoc(text=text, source_type=source_type, pages=1)

    except Exception as e:
        raise RuntimeError(f"解析失败: {type(e).__name__}: {e}") from e