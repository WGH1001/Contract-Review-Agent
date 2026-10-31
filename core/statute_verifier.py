# -*- coding: utf-8 -*-
"""T63 · 法条真伪校验与辅助格式/查重校验模块（纯函数，0 Token 确定性比对）。

核心职责：
1. 官方底表加载（data/knowledge/official/*.json）：
   schema: {"law": "《中华人民共和国民法典》", "articles": [{"article": "第五百八十六条", "content": "..."}]}
2. 内容级真伪四类判定（比对前双方文本均经 core.quote_verifier.normalize_zh 归一化）：
   - verified：条文号与正文均与官方底表一致；
   - tampered：条文号相同但正文相似度在 0.85~<1.0 之间（或同条文号正文存在篡改），
     使用 difflib 定位并返回差异片段列表 diffs；
   - mismatched_article：正文与底表中其他条文（第Y条）一致但条文号对不上，
     提示“正文与底表第Y条一致，条文号疑似有误”；
   - not_found：所属法规在底表中，但底表无此条文号；
   - unverifiable：所属法规不在底表中（降级允许入库，界面标注“未核验”）。
3. 两道辅助校验：
   - 与 statutes.json 查重（law + article 精确匹配 -> conflict=True）；
   - 格式校验：条文号正则 ^第[一二三四五六七八九十百千零两]+条$、content 非空且不少于 10 字、正文无截断省略号。
"""
import difflib
import json
from pathlib import Path
import re
from typing import Optional

from core.quote_verifier import normalize_zh

OFFICIAL_DIR = Path(__file__).resolve().parents[1] / 'data' / 'knowledge' / 'official'

# 条文号正则：^第[一二三四五六七八九十百千零两]+条$
ARTICLE_NO_RE = re.compile(r'^第[一二三四五六七八九十百千零两]+条$')

# 正文截断省略号检测正则（拦截 ... / … / …… / 。。。）
TRUNCATION_ELLIPSIS_RE = re.compile(r'(?:\.{2,}|…+|。。。+)')

TAMPERED_MIN_SIMILARITY = 0.85


def canonical_law_name(law: str) -> str:
    """将法规名称归一化为带《》的标准格式（如 '中华人民共和国民法典' -> '《中华人民共和国民法典》'）。"""
    cleaned = (law or '').strip()
    inner = cleaned.strip('《》<>〈〉 \t\r\n')
    return f"《{inner}》" if inner else ''


def validate_statute_format(article: str, content: str) -> tuple[bool, list[str]]:
    """执行法条格式校验：
    1. 条文号须匹配 ^第[一二三四五六七八九十百千零两]+条$；
    2. 正文 content 非空且不少于 10 字；
    3. 正文不得包含截断省略号（... 或 …）。
    返回 (format_valid, format_errors)。
    """
    errors: list[str] = []
    art_clean = (article or '').strip()
    cnt_clean = (content or '').strip()

    if not art_clean or not ARTICLE_NO_RE.match(art_clean):
        errors.append('条文号格式不合法（须匹配 ^第[一二三四五六七八九十百千零两]+条$，如“第五百八十六条”）')

    if not cnt_clean or len(cnt_clean) < 10:
        errors.append('法条正文不能为空且长度不得少于 10 个字符')

    if cnt_clean and TRUNCATION_ELLIPSIS_RE.search(cnt_clean):
        errors.append('法条正文包含截断省略号（… 或 ...），请录入完整条文原文')

    return (len(errors) == 0), errors


def check_statute_conflict(
    law: str,
    article: str,
    existing_articles: Optional[list[dict]] = None,
) -> bool:
    """与 statutes.json 已有条文查重（law + article 精确匹配返回 True）。"""
    if not existing_articles:
        return False
    law_clean = (law or '').strip()
    law_canon = canonical_law_name(law_clean)
    art_clean = (article or '').strip()
    if not law_clean or not art_clean:
        return False

    for row in existing_articles:
        if not isinstance(row, dict):
            continue
        ex_law = str(row.get('law') or '').strip()
        ex_art = str(row.get('article') or '').strip()
        if ex_art == art_clean and (
            ex_law == law_clean or canonical_law_name(ex_law) == law_canon
        ):
            return True
    return False


def load_official_baseline(
    official_dir: Optional[Path] = None,
) -> dict[str, dict[str, str]]:
    """从 data/knowledge/official/*.json 加载官方底表数据。
    返回 { "《中华人民共和国民法典》": { "第五百八十六条": "官方正文...", ... } }。
    """
    target_dir = Path(official_dir) if official_dir is not None else OFFICIAL_DIR
    baseline: dict[str, dict[str, str]] = {}
    if not target_dir.is_dir():
        return baseline

    for fpath in sorted(target_dir.glob('*.json')):
        if not fpath.is_file():
            continue
        try:
            data = json.loads(fpath.read_text(encoding='utf-8'))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        law_name = canonical_law_name(str(data.get('law') or ''))
        if not law_name:
            continue
        art_dict = baseline.setdefault(law_name, {})
        for item in (data.get('articles') or []):
            if not isinstance(item, dict):
                continue
            art_no = str(item.get('article') or '').strip()
            art_cnt = str(item.get('content') or '').strip()
            if art_no and art_cnt:
                art_dict[art_no] = art_cnt

    return baseline


def compute_content_diffs(official_text: str, input_text: str) -> list[dict]:
    """使用 difflib.SequenceMatcher 定位官方原文与输入正文的逐处差异片段。"""
    off_clean = re.sub(r'[\s\u3000]+', '', official_text or '')
    inp_clean = re.sub(r'[\s\u3000]+', '', input_text or '')
    sm = difflib.SequenceMatcher(None, off_clean, inp_clean, autojunk=False)

    diffs: list[dict] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == 'equal':
            continue
        off_seg = off_clean[i1:i2]
        inp_seg = inp_clean[j1:j2]
        if normalize_zh(off_seg) == normalize_zh(inp_seg):
            continue
        ctx_off = off_clean[max(0, i1 - 6):min(len(off_clean), i2 + 6)]
        ctx_inp = inp_clean[max(0, j1 - 6):min(len(inp_clean), j2 + 6)]
        if tag == 'replace':
            detail = f"官方原文「{off_seg}」（…{ctx_off}…）被改为「{inp_seg}」（…{ctx_inp}…）"
        elif tag == 'delete':
            detail = f"缺失官方原文「{off_seg}」（…{ctx_off}…）"
        else:
            detail = f"多出非官方内容「{inp_seg}」（…{ctx_inp}…）"

        diffs.append({
            'op': tag,
            'official': off_seg,
            'input': inp_seg,
            'expected': off_seg,
            'actual': inp_seg,
            'context_official': ctx_off,
            'context_input': ctx_inp,
            'detail': detail,
        })
    return diffs


def verify_statute(
    law: str,
    article: str,
    content: str,
    existing_articles: Optional[list[dict]] = None,
    official_dir: Optional[Path] = None,
    official_baseline: Optional[dict[str, dict[str, str]]] = None,
) -> dict:
    """对单条法条执行真伪核验、查重与格式校验（纯函数）。

    返回字典包含：
        - verify_status: 'verified' | 'tampered' | 'mismatched_article' | 'not_found' | 'unverifiable'
        - conflict: bool（是否与 statutes.json 已有法条重复）
        - format_valid: bool（格式校验是否通过）
        - format_errors: list[str]
        - similarity: float（0.0 ~ 1.0）
        - matched_article: str | None
        - official_content: str | None
        - diffs: list[dict]（tampered / mismatched_article 差异详情列表）
        - verify_message: str（人话核验结论）
    """
    law_clean = (law or '').strip()
    art_clean = (article or '').strip()
    cnt_clean = (content or '').strip()

    format_valid, format_errors = validate_statute_format(art_clean, cnt_clean)
    conflict = check_statute_conflict(law_clean, art_clean, existing_articles)

    baseline = (
        official_baseline
        if official_baseline is not None
        else load_official_baseline(official_dir)
    )
    law_canon = canonical_law_name(law_clean)
    law_articles = baseline.get(law_canon)

    # 法规不在官方底表 -> unverifiable（降级允许入库，界面标注“未核验”）
    if not law_articles:
        return {
            'verify_status': 'unverifiable',
            'conflict': conflict,
            'format_valid': format_valid,
            'format_errors': format_errors,
            'similarity': 0.0,
            'matched_article': None,
            'official_content': None,
            'diffs': [],
            'verify_message': '该法规不在官方底表中（未核验）',
        }

    norm_input = normalize_zh(cnt_clean)
    norm_official_map = {k: normalize_zh(v) for k, v in law_articles.items()}

    # ① 条文号 + 正文都与底表一致 -> verified
    if art_clean in norm_official_map and norm_input and norm_input == norm_official_map[art_clean]:
        return {
            'verify_status': 'verified',
            'conflict': conflict,
            'format_valid': format_valid,
            'format_errors': format_errors,
            'similarity': 1.0,
            'matched_article': art_clean,
            'official_content': law_articles[art_clean],
            'diffs': [],
            'verify_message': '与官方底表原文逐字一致',
        }

    # ③-a 若正文与其他条文归一化后 100% 精确一致（直接抓抄错条文号） -> mismatched_article
    if norm_input:
        for other_art, other_norm in norm_official_map.items():
            if other_art != art_clean and other_norm and norm_input == other_norm:
                other_raw = law_articles[other_art]
                msg = f"正文与底表{other_art}一致，条文号疑似有误"
                return {
                    'verify_status': 'mismatched_article',
                    'conflict': conflict,
                    'format_valid': format_valid,
                    'format_errors': format_errors,
                    'similarity': 1.0,
                    'matched_article': other_art,
                    'official_content': other_raw,
                    'diffs': [{
                        'op': 'mismatched_article',
                        'official': f"{other_art}：{other_raw}",
                        'input': f"{art_clean}：{cnt_clean}",
                        'expected': other_art,
                        'actual': art_clean,
                        'context_official': other_raw,
                        'context_input': cnt_clean,
                        'detail': msg,
                    }],
                    'verify_message': msg,
                }

    # ② 条文号相同且正文相似度在 0.85~<1.0 之间 -> tampered
    self_sim = 0.0
    if art_clean in norm_official_map and norm_input and norm_official_map[art_clean]:
        self_sim = difflib.SequenceMatcher(
            None, norm_official_map[art_clean], norm_input, autojunk=False
        ).ratio()
        if TAMPERED_MIN_SIMILARITY <= self_sim < 1.0:
            off_raw = law_articles[art_clean]
            diffs = compute_content_diffs(off_raw, cnt_clean)
            if not diffs:
                diffs = [{
                    'op': 'replace',
                    'official': off_raw,
                    'input': cnt_clean,
                    'expected': off_raw,
                    'actual': cnt_clean,
                    'context_official': off_raw,
                    'context_input': cnt_clean,
                    'detail': '输入正文与官方底表原文存在差异',
                }]
            return {
                'verify_status': 'tampered',
                'conflict': conflict,
                'format_valid': format_valid,
                'format_errors': format_errors,
                'similarity': round(self_sim, 4),
                'matched_article': art_clean,
                'official_content': off_raw,
                'diffs': diffs,
                'verify_message': f"与官方底表原文存在差异（相似度 {self_sim * 100:.1f}%，检出 {len(diffs)} 处差异）",
            }

    # ③-b 正文与底表其他条文高度相似（>=0.85）但条文号对不上 -> mismatched_article
    if norm_input:
        best_other_art: Optional[str] = None
        best_other_sim = 0.0
        for other_art, other_norm in norm_official_map.items():
            if other_art == art_clean or not other_norm:
                continue
            sim_other = difflib.SequenceMatcher(
                None, other_norm, norm_input, autojunk=False
            ).ratio()
            if sim_other >= TAMPERED_MIN_SIMILARITY and sim_other > best_other_sim:
                best_other_art = other_art
                best_other_sim = sim_other

        if best_other_art is not None:
            other_raw = law_articles[best_other_art]
            msg = f"正文与底表{best_other_art}一致，条文号疑似有误"
            return {
                'verify_status': 'mismatched_article',
                'conflict': conflict,
                'format_valid': format_valid,
                'format_errors': format_errors,
                'similarity': round(best_other_sim, 4),
                'matched_article': best_other_art,
                'official_content': other_raw,
                'diffs': [{
                    'op': 'mismatched_article',
                    'official': f"{best_other_art}：{other_raw}",
                    'input': f"{art_clean}：{cnt_clean}",
                    'expected': best_other_art,
                    'actual': art_clean,
                    'context_official': other_raw,
                    'context_input': cnt_clean,
                    'detail': msg,
                }],
                'verify_message': msg,
            }

    # 若条文号存在于底表但正文被大幅度篡改（相似度 < 0.85 且不匹配其他任何条文），同样归为 tampered 阻断入库
    if art_clean in norm_official_map:
        off_raw = law_articles[art_clean]
        diffs = compute_content_diffs(off_raw, cnt_clean)
        return {
            'verify_status': 'tampered',
            'conflict': conflict,
            'format_valid': format_valid,
            'format_errors': format_errors,
            'similarity': round(self_sim, 4),
            'matched_article': art_clean,
            'official_content': off_raw,
            'diffs': diffs,
            'verify_message': f"与官方底表原文存在显著差异（相似度 {self_sim * 100:.1f}%）",
        }

    # ④ 底表中无此条文号 -> not_found
    return {
        'verify_status': 'not_found',
        'conflict': conflict,
        'format_valid': format_valid,
        'format_errors': format_errors,
        'similarity': 0.0,
        'matched_article': None,
        'official_content': None,
        'diffs': [],
        'verify_message': f"官方底表{law_canon}中未找到{art_clean}",
    }