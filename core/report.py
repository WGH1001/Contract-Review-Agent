# -*- coding: utf-8 -*-
"""T8 审查报告生成 [Gemini-Flash] —— 将 ReviewResult 渲染为结构化 Word 报告

实现规格（签名不得修改）：
    build_report(result) -> Document     # 组装文档对象，不落盘（便于测试与 Web 字节流）
    save_report(result, out_path) -> str # 保存为 .docx 并返回实际路径
    report_bytes(result) -> bytes        # 返回 docx 字节流（Streamlit 下载按钮用）

报告版式（顺序固定）：
    1. 标题"合同风险审查报告"（居中 20pt 加粗 深蓝 #1F3864）
    2. 副题：审查文件名（居中 11pt 灰色 #595959）
    3. 信息表（2列：项目/内容）：审查文件、审查时间（datetime.now()，格式 %Y-%m-%d %H:%M）、
       条款数、字符数、总耗时（f"{elapsed_sec}s"）、token 用量（f"输入{pt}+输出{ct}"）、
       预估成本（f"{cost:.4f} 元"）
    4. 风险统计段：f"高风险 X 项｜中风险 Y 项｜低风险 Z 项"（加粗，X/Y/Z 用对应颜色：
       高 #C0392B / 中 #E67E22 / 低 #A16207）
    5. 明细表（6列：序号/等级/条款/风险点/说明/修改建议）：
       - 表头行加粗白字、深蓝底 #2E5395；数据行斑马纹 #F2F6FC
       - 等级列文本着色同上；列宽：1.0/1.4/1.8/3.0/4.4/4.6 (cm)
       - 字号 9.5，说明列左对齐其余居中
       - findings 为空时该表只有表头行
    5.5 需人工确认清单（T12，条件段）：severity=high 且（rule_id 前缀 llm_ 或
       legal_basis 含"经验判断"）的发现，逐条编号列出——AI 语义判断或经验类
       红线不能替代法务结论，提请人工逐条复核后再决策。无命中时整段跳过。
    6. 免责声明段（9pt 灰色）："本报告由合同风险审查 Agent 自动生成，仅作签约前初审参考；"
       "未标红条款不代表完全无风险，重要合同请以法务或律师审核为准。"
       "每条风险均附条款定位与修改建议，可逐条核验。"

全局要求：
    - 字体统一微软雅黑（rFonts eastAsia 必须设置）；正文字号 10.5
    - A4 页边距上下 2.0cm 左右 2.2cm
    - 只用 python-docx + 标准库（io/datetime/pathlib）；禁止 print
    - result.stats 的键见 core/interfaces.py ReviewResult docstring；缺键容错（.get 默认 0）

禁止事项：不得修改签名；不得改动版式顺序；不得引入新依赖。
"""
import io
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

DARK = RGBColor(0x1F, 0x38, 0x64)
GRAY = RGBColor(0x59, 0x59, 0x59)
RED = RGBColor(0xC0, 0x39, 0x2B)
ORANGE = RGBColor(0xE6, 0x7E, 0x22)
AMBER = RGBColor(0xA1, 0x62, 0x07)
SEV_COLOR = {'high': RED, 'medium': ORANGE, 'low': AMBER}
HEX_HEAD = '2E5395'
HEX_ZEBRA = 'F2F6FC'


def _set_font(run, size_pt, color=None, bold=False):
    run.font.name = '微软雅黑'
    run._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
    run.font.size = Pt(size_pt)
    if color:
        run.font.color.rgb = color
    run.bold = bold


def _set_cell_background(cell, hex_color):
    tc = cell._tc
    tcPr = tc.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), hex_color)
    tcPr.append(shd)


def build_report(result):
    """组装报告文档对象并返回（docx.document.Document），不落盘。"""
    doc = Document()

    # 页面设置
    section = doc.sections[0]
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.2)
    section.right_margin = Cm(2.2)

    # 默认字体
    style = doc.styles['Normal']
    style.font.name = '微软雅黑'
    style._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
    style.font.size = Pt(10.5)

    stats = result.stats if result and hasattr(result, 'stats') else {}

    # 1. 标题
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_title = p_title.add_run("合同风险审查报告")
    _set_font(r_title, 20, DARK, bold=True)

    # 2. 副题
    p_sub = doc.add_paragraph()
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    # Using 'document_name' from stats if available, else a placeholder
    doc_name = stats.get('document_name', '未命名合同')
    r_sub = p_sub.add_run(f"审查文件：{doc_name}")
    _set_font(r_sub, 11, GRAY)

    doc.add_paragraph()  # 空行

    # 3. 信息表
    info_table = doc.add_table(rows=6, cols=2)
    info_table.style = 'Table Grid'

    now_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    clause_count = stats.get('clause_count', 0)
    chars = stats.get('chars', 0)
    elapsed = stats.get('elapsed_sec', 0)
    pt = stats.get('prompt_tokens', 0)
    ct = stats.get('completion_tokens', 0)
    cost = stats.get('cost', 0.0)

    info_data = [
        ("审查文件", doc_name),
        ("审查时间", now_str),
        ("条款统计", f"{clause_count} 条 ({chars} 字符)"),
        ("总耗时", f"{elapsed}s"),
        ("Token 用量", f"输入{pt}+输出{ct}"),
        ("预估成本", f"{cost:.4f} 元")
    ]

    for i, (k, v) in enumerate(info_data):
        row = info_table.rows[i]

        row.cells[0].text = k
        _set_font(row.cells[0].paragraphs[0].runs[0], 10.5)

        row.cells[1].text = str(v)
        _set_font(row.cells[1].paragraphs[0].runs[0], 10.5)

        # Simple width setting
        row.cells[0].width = Cm(4)
        row.cells[1].width = Cm(10)

    stance_note = str(stats.get('stance_note') or '').strip()
    if stance_note:
        p_stance = doc.add_paragraph()
        _set_font(p_stance.add_run(f"本次审查立场：{stance_note}"), 9.5, DARK, bold=True)

    doc.add_paragraph()

    # 4. 风险统计段
    high = stats.get('high', 0)
    medium = stats.get('medium', 0)
    low = stats.get('low', 0)

    p_stat = doc.add_paragraph()
    _set_font(p_stat.add_run("高风险 "), 10.5, bold=True)
    _set_font(p_stat.add_run(str(high)), 10.5, RED, bold=True)
    _set_font(p_stat.add_run(" 项｜中风险 "), 10.5, bold=True)
    _set_font(p_stat.add_run(str(medium)), 10.5, ORANGE, bold=True)
    _set_font(p_stat.add_run(" 项｜低风险 "), 10.5, bold=True)
    _set_font(p_stat.add_run(str(low)), 10.5, AMBER, bold=True)
    _set_font(p_stat.add_run(" 项"), 10.5, bold=True)

    # 5. 明细表
    col_widths = [Cm(1.0), Cm(1.4), Cm(1.8), Cm(3.0), Cm(4.4), Cm(4.6)]
    table = doc.add_table(rows=1, cols=6)
    table.style = 'Table Grid'

    # 表头
    headers = ["序号", "等级", "条款", "风险点", "说明", "修改建议"]
    hdr_row = table.rows[0]
    for i, head in enumerate(headers):
        cell = hdr_row.cells[i]
        cell.width = col_widths[i]
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(head)
        _set_font(run, 9.5, RGBColor(255, 255, 255), bold=True)
        _set_cell_background(cell, HEX_HEAD)

    findings = result.findings if result and hasattr(result, 'findings') else []

    # 数据行
    sev_map = {'high': '高', 'medium': '中', 'low': '低'}

    for idx, f in enumerate(findings):
        row = table.add_row()
        for i in range(6):
            row.cells[i].width = col_widths[i]

        # 序号
        p0 = row.cells[0].paragraphs[0]
        p0.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(p0.add_run(str(idx + 1)), 9.5)

        # 等级
        p1 = row.cells[1].paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        sev_str = sev_map.get(f.severity, '未知')
        run1 = p1.add_run(sev_str)
        _set_font(run1, 9.5, SEV_COLOR.get(f.severity, GRAY))

        # 条款
        p2 = row.cells[2].paragraphs[0]
        p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(p2.add_run(f.clause_no), 9.5)

        # 风险点
        p3 = row.cells[3].paragraphs[0]
        p3.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(p3.add_run(f.rule_name), 9.5)

        # 说明 (Left aligned)
        p4 = row.cells[4].paragraphs[0]
        p4.alignment = WD_ALIGN_PARAGRAPH.LEFT
        _set_font(p4.add_run(f.message), 9.5)

        # 修改建议
        p5 = row.cells[5].paragraphs[0]
        p5.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_font(p5.add_run(f.suggestion), 9.5)

        # 斑马纹
        if idx % 2 == 1:
            for cell in row.cells:
                _set_cell_background(cell, HEX_ZEBRA)

    doc.add_paragraph()

    # 5.5 需人工确认清单（T12）：AI 语义判断 / 经验判断类高风险，提请法务逐条复核
    confirm_items = [f for f in findings
                     if f.severity == 'high'
                     and (f.rule_id.startswith('llm_') or '经验判断' in (f.legal_basis or ''))]
    if confirm_items:
        p_cf = doc.add_paragraph()
        r_cf = p_cf.add_run("需人工确认清单（AI 语义判断，建议法务逐条复核后再决策）")
        _set_font(r_cf, 11, DARK, bold=True)
        for i, f in enumerate(confirm_items):
            p_item = doc.add_paragraph()
            text = f"{i + 1}. 【{f.clause_no}】{f.rule_name}：{f.message}"
            if f.legal_basis:
                text += f"（依据：{f.legal_basis}）"
            _set_font(p_item.add_run(text), 9.5, GRAY)
        doc.add_paragraph()

    # 6. 免责声明段
    p_disc = doc.add_paragraph()
    disc_text = ("本报告由合同风险审查 Agent 自动生成，仅作签约前初审参考；"
                 "未标红条款不代表完全无风险，重要合同请以法务或律师审核为准。"
                 "每条风险均附条款定位与修改建议，可逐条核验。")
    run_disc = p_disc.add_run(disc_text)
    _set_font(run_disc, 9.0, GRAY)

    return doc


def save_report(result, out_path) -> str:
    """build_report 后保存到 out_path，返回实际路径字符串。"""
    doc = build_report(result)
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    actual_path = str(p.resolve())
    doc.save(actual_path)
    return actual_path


def report_bytes(result) -> bytes:
    """build_report 后写入 BytesIO，返回字节流（供 Web 下载）。"""
    doc = build_report(result)
    f = io.BytesIO()
    doc.save(f)
    return f.getvalue()