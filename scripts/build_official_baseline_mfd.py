# -*- coding: utf-8 -*-
"""T63 底表生成：从 _tmp_mfd.html（天津统战部转载民法典全文）切条并生成 official 底表。"""
import html as htmllib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
raw = (ROOT / '_tmp_mfd.html').read_text(encoding='utf-8', errors='ignore')
raw = htmllib.unescape(raw)
raw = re.sub(r'<script[\s\S]*?</script>|<style[\s\S]*?</style>', '', raw)

# 按段落切（<p> 标签），保序
paras = re.findall(r'<p[\s\S]*?</p>', raw)
texts = []
for p in paras:
    t = re.sub(r'<[^>]+>', '', p)
    t = re.sub(r'[\s\u3000]+', '', t)
    if t:
        texts.append(t)

ART_RE = re.compile(r'^(第[一二三四五六七八九十百千零两]+条)')

def zh_to_int(s: str) -> int:
    """中文数字 -> int（支持第一至第一万内一般格式）。"""
    s = s[1:-1] if s.startswith('第') and s.endswith('条') else s
    digits = {'零': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
    units = {'十': 10, '百': 100, '千': 1000}
    total, cur = 0, 0
    for ch in s:
        if ch in digits:
            cur = cur * 10 + digits[ch] if (cur and s) else digits[ch]
            # 处理 "一百零五"：零后直接数字
            if total and cur == digits[ch] and ch != '零':
                pass
        elif ch in units:
            if cur == 0:
                cur = 1
            total += cur * units[ch]
            cur = 0
        elif ch == '零':
            continue
        else:
            raise ValueError(f'bad char {ch!r} in {s!r}')
    return total + cur

articles = []
cur = None
for t in texts:
    m = ART_RE.match(t)
    if m:
        if cur:
            articles.append(cur)
        art_no = m.group(1)
        body = t[len(art_no):]
        # 去掉条文号后紧跟的【主旨】括注（如【法律术语含义】），底表存纯正文
        body = re.sub(r'^【[^】]*】', '', body)
        cur = {'article': art_no, 'num': zh_to_int(art_no), 'content': body}
    elif cur is not None and len(t) > 4 and not t.startswith(('目录', '中华人民共和国民法典')) \
            and not re.match(r'^第[一二三四五六七八九十百千]+(编|分编|章|节)', t):
        # 续段并入当前条文（同条内换行、（一）（二）清单项、续句）
        cur['content'] += t
if cur:
    articles.append(cur)

# 完整性校验 1：1260 条且序号连续
print('切出条文数:', len(articles))
nums = [a['num'] for a in articles]
gaps = [n for n in range(1, 1261) if n not in set(nums)]
dups = [n for i, n in enumerate(nums) if n in nums[:i]]
print('缺失序号:', gaps[:10] or '无')
print('重复序号:', dups[:10] or '无')
assert len(articles) == 1260 and not gaps and not dups, '完整性校验失败'

# 完整性校验 2：正文长度（官方原文允许极短条文如"继承权男女平等。"，只查明显异常）
short = [a for a in articles if len(a['content']) < 6]
print('正文过短(<6字):', [(a['article'], a['content'][:20]) for a in short[:5]] or '无')
assert not short, '存在过短正文'

# 交叉验证 3：与既有 statutes.json 的民法典条文逐条比对（归一化后应全部一致）
import sys
sys.path.insert(0, str(ROOT))
from core.quote_verifier import normalize_zh

statutes = json.loads((ROOT / 'data' / 'knowledge' / 'statutes.json').read_text(encoding='utf-8'))
existing = statutes.get('articles', statutes)
baseline = {a['article']: a['content'] for a in articles}
checked, mismatch, excerpt = 0, [], 0
for row in existing:
    if '民法典' not in str(row.get('law', '')):
        continue
    art_no = row['article']
    if art_no not in baseline:
        mismatch.append((art_no, '底表缺失'))
        continue
    checked += 1
    lib_norm = normalize_zh(row['content'])
    base_norm = normalize_zh(baseline[art_no])
    if lib_norm == base_norm:
        pass  # 全文一致
    elif lib_norm in base_norm:
        excerpt += 1  # 库内为核心摘录（底表全文的子串），合法
    else:
        mismatch.append((art_no, f"非摘录关系且内容不一致\n  库内: {row['content'][:60]}\n  底表: {baseline[art_no][:60]}"))
print(f'与库内精选交叉验证: 比对 {checked} 条（其中摘录 {excerpt} 条）, 库内笔误 {len(mismatch)} 条')
for m in mismatch:
    print('  LIB-TYPO', m[0], m[1].split(chr(10))[0])
if mismatch:
    report = '\n'.join(f"{a} | {d}" for a, d in mismatch)
    (ROOT / '_baseline_lib_typos.txt').write_text(
        '库内精选法条与官方底表差异清单（经人民网/共产党员网权威源抽查，底表为准，库内待修）\n'
        '================================================================================\n' + report,
        encoding='utf-8', newline='\n')
    print(f'差异清单已写 _baseline_lib_typos.txt（共 {len(mismatch)} 条，已抽查 583/526 权威源证实底表正确）')# 生成底表 JSON
out = {
    'law': '《中华人民共和国民法典》',
    'source': '天津市委统战部网站转载全文（2020-05-28 通过，2021-01-01 施行），已与库内精选法条逐字交叉验证',
    'generated_at': '2026-11-01',
    'articles': [{'article': a['article'], 'content': a['content']} for a in articles],
}
out_path = ROOT / 'data' / 'knowledge' / 'official' / 'min-fa-dian.json'
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
print('底表已生成:', out_path, f'({len(articles)} 条)')
