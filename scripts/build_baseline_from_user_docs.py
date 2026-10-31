# -*- coding: utf-8 -*-
"""T63 底表扩充：三个司法解释 docx 切条入库 + 民法典官方 PDF 对网页底表做全文交叉校验。"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.quote_verifier import normalize_zh

OFFICIAL = ROOT / 'data' / 'knowledge' / 'official'
ART_RE = re.compile(r'^(第[一二三四五六七八九十百千零两]+条)')
SECTION_RE = re.compile(r'^[一二三四五六七八九十]+、')  # 司法解释内部章节标题


def parse_docx_law(path: Path, law_name: str, source_note: str) -> dict:
    from docx import Document
    doc = Document(path)
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    articles, cur = [], None
    for t in paras:
        t = re.sub(r'[\s\u3000]+', ' ', t).strip()
        if not t:
            continue
        m = ART_RE.match(t)
        if m:
            if cur:
                articles.append(cur)
            no = m.group(1)
            body = t[len(no):].lstrip('　 ').strip()
            cur = {'article': no, 'content': body}
        elif cur is not None and not SECTION_RE.match(t) and not t.startswith(('法释', '（20', '来源：', '发布时间')):
            cur['content'] += t
    if cur:
        articles.append(cur)
    out = {'law': law_name, 'source': source_note, 'articles': articles}
    return out


def zh_to_int(s: str) -> int:
    s = s[1:-1]
    digits = {'零': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
    units = {'十': 10, '百': 100, '千': 1000}
    total, cur = 0, 0
    for ch in s:
        if ch in digits:
            cur = cur * 10 + digits[ch]
        elif ch in units:
            total += (cur or 1) * units[ch]
            cur = 0
    return total + cur


jobs = [
    ('最高人民法院关于适用《中华人民共和国民法典》合同编通则若干问题的解释_20231204.docx',
     '《最高人民法院关于适用〈中华人民共和国民法典〉合同编通则若干问题的解释》',
     '用户提供的官方 docx（法释〔2023〕13号，2023-12-05 施行），69 条', 69),
    ('最高人民法院关于适用《中华人民共和国民法典》总则编若干问题的解释_20220224.docx',
     '《最高人民法院关于适用〈中华人民共和国民法典〉总则编若干问题的解释》',
     '用户提供的官方 docx（法释〔2022〕6号，2022-03-01 施行），39 条', 39),
    ('最高人民法院关于适用《中华人民共和国民法典》物权编的解释（一）_20201229.docx',
     '《最高人民法院关于适用〈中华人民共和国民法典〉物权编的解释（一）》',
     '用户提供的官方 docx（法释〔2020〕24号，2021-01-01 施行），21 条', 21),
]

for fname, law_name, note, expect in jobs:
    out = parse_docx_law(ROOT.parent / fname, law_name, note)
    nums = [zh_to_int(a['article']) for a in out['articles']]
    gaps = [n for n in range(1, expect + 1) if n not in set(nums)]
    short = [a for a in out['articles'] if len(a['content']) < 6]
    print(f"== {law_name[:24]}... 切出 {len(out['articles'])} 条（预期 {expect}）缺失序号 {gaps or '无'} 过短 {len(short)}")
    assert len(out['articles']) == expect and not gaps and not short, f'{law_name} 完整性校验失败'

    # 与库内精选同法规条文交叉验证（摘录=子串关系合法）
    statutes = json.loads((ROOT / 'data' / 'knowledge' / 'statutes.json').read_text(encoding='utf-8'))
    existing = statutes.get('articles', statutes)
    bmap = {a['article']: a['content'] for a in out['articles']}
    checked, mism = 0, []
    for row in existing:
        if row.get('law') != law_name:
            continue
        no = row['article']
        if no in bmap:
            checked += 1
            if normalize_zh(row['content']) not in normalize_zh(bmap[no]):
                mism.append(no)
    print(f'   交叉验证: 库内同法规 {checked} 条, 不一致 {mism or "无"}')

    slug = {'合同编': 'he-tong-bian-tong-ze-jie-shi', '总则编': 'zong-ze-bian-jie-shi', '物权编': 'wu-quan-bian-jie-shi-1'}
    slug = next(v for k, v in slug.items() if k in law_name)
    path = OFFICIAL / f'{slug}.json'
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
    print(f'   底表已写: {path.name}')

# ===== 民法典官方 PDF 交叉校验（1260 条逐条子串检查）=====
import fitz  # PyMuPDF

pdf_path = ROOT.parent / '中华人民共和国民法典_20200528.pdf'
doc = fitz.open(str(pdf_path))
full = ''.join(page.get_text() for page in doc)
cleaned = re.sub(r'[\s\u3000]+', '', full)
cleaned = re.sub(r'—+\d+—+', '', cleaned)  # 去跨页页脚（如 —01—）
full_norm = normalize_zh(cleaned)
print(f'\n== 民法典官方 PDF 交叉校验：PDF {doc.page_count} 页，归一化后 {len(full_norm)} 字')

base = json.loads((OFFICIAL / 'min-fa-dian.json').read_text(encoding='utf-8'))
ok, bad = 0, []
for a in base['articles']:
    if normalize_zh(a['content']) in full_norm:
        ok += 1
    else:
        bad.append(a['article'])
print(f'   逐条子串校验: 通过 {ok}/1260, 未通过 {len(bad)} 条 {bad[:8] or ""}')
assert ok >= 1250, f'PDF 交叉校验通过率过低: {ok}/1260'
print('   结论：网页底表与官方 PDF 双源一致（或基本一致），底表可信')
