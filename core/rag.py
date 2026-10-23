# -*- coding: utf-8 -*-
"""T15 / T49 / T52 · 法规库混合检索 + 标准合同模板 Diff 引擎 + 知识库热刷新与动态模板发现。

模块定位（V2.0 混合智能体编排层 ③ 的知识基座，HANDOVER_V2.md 第二节）：
    为 ReAct 引擎（T16）的 Tool 1 [search_statutes] 与 Tool 2 [diff_template]
    提供底层实现，也为 rule_engine / llm_review 的 legal_basis 提供《民法典》
    原文级引用来源。本模块 100% 离线、零 token、确定性可复现——检索与比对
    全部在本地知识资产（data/knowledge/）上进行，不调用任何 LLM。
    T49 新增 reload_statutes_cache() 接口，支持知识库在保存后零停机热刷新。
    T52 新增标准模板目录动态发现与 contract_type 归一化精确匹配。

数据资产（由本任务卡一并构建，规格见 data/knowledge/README.md）：
    data/knowledge/statutes.json      《民法典》合同编及司法解释核心条文库（≥60条）
    data/knowledge/templates/         我方标准合同模板（标准采购合同.md /
                                      标准销售合同.md / 标准NDA.md 及自定义上传模板）

设计红线：
    ★ 确定性：同输入必同输出（无随机、无时间戳参与打分）。
    ★ 纯本地：不联网、不调 LLM、不落盘（只读 data/knowledge/）。
    ★ 依赖白名单：仅可用标准库 + requirements.txt 现有依赖
      （BM25 须纯 Python 自实现；相似度复用 difflib.SequenceMatcher，
       归一化复用 core.quote_verifier.normalize_zh，技术栈与 feedback.py 对齐）。
    ★ 库模块只抛不打印。
"""
import difflib
import json
import math
import os
import re
from pathlib import Path

from core.quote_verifier import normalize_zh

_ROOT = Path(__file__).resolve().parent.parent
_STATUTES_PATH = str(_ROOT / 'data' / 'knowledge' / 'statutes.json')
_TEMPLATES_DIR = str(_ROOT / 'data' / 'knowledge' / 'templates')

# 合同类型与模板文件名映射（T52 架构约束 3：保留作为内置集合定义，实际比对走目录动态发现）
_TEMPLATE_FILES = {
    '采购': '标准采购合同.md',
    '销售': '标准销售合同.md',
    'NDA': '标准NDA.md',
}

# 法规检索同义词与法务术语扩展表（双向/单向关联锚词）
_SYNONYM_MAP = {
    '违约金': ['赔偿损失', '迟延履行', '过分高于', '第五百八十五条', '百分之三十'],
    '过高': ['过分高于造成的损失', '调减', '适当减少', '第五百八十五条'],
    '调减': ['适当减少', '过分高于造成的损失', '违约金', '第五百八十五条'],
    '迟延履行': ['违约金', '逾期', '催告', '第五百八十五条', '第五百六十三条'],
    '定金': ['担保', '百分之二十', '双倍返还', '定金罚则', '第五百八十六条', '第五百八十七条'],
    '担保': ['定金', '百分之二十', '第五百八十六条'],
    '解除': ['法定解除', '合同目的不能实现', '催告', '单方解除', '第五百六十三条'],
    '免责': ['免责条款无效', '故意', '重大过失', '人身损害', '第五百零六条'],
    '格式条款': ['提示说明', '加重对方责任', '排除主要权利', '第四百九十六条', '第四百九十七条'],
    '验收': ['检验期限', '视为合格', '质量瑕疵', '怠于通知', '第六百二十条', '第六百二十一条'],
    '付款': ['价款', '同时履行抗辩权', '先履行抗辩权', '第五百二十五条', '第五百二十六条', '第六百二十八条'],
    '知识产权': ['委托开发', '技术秘密', '专利申请权', '权利瑕疵担保', '第八百五十九条', '第八百六十一条'],
    '保密': ['商业秘密', '泄露', '不正当使用', '第五百零一条'],
    '不可抗力': ['不能预见', '不能避免', '免除责任', '第五百九十条'],
    '转包': ['债务转移', '第三人完成', '债权人同意', '第五百五十一条', '第七百七十二条'],
}

# 模块级缓存：(file_path, mtime) -> parsed_articles
_STATUTES_CACHE = {}

# 中文与数字分词单元提取：提取 2-gram / 3-gram 及完整词汇，保证纯 Python 离线召回精度
_STOP_CHARS = set('的了是在有和与及或等将对由按向于之其但而若如则被把为以可也应当可以或者以及')


def reload_statutes_cache() -> None:
    """热刷新法规库缓存（T49）：清空内部缓存，使下一次检索强制重新读取并解析 statutes.json。"""
    global _STATUTES_CACHE
    _STATUTES_CACHE.clear()


def normalize_contract_type(contract_type: str) -> str:
    """T52 合同类型名称归一化：strip 后剥离尾部"合同"二字（如"采购合同"→"采购"），随后精确匹配。
    严禁宽松包含匹配。
    """
    if not isinstance(contract_type, str):
        return ''
    cleaned = contract_type.strip()
    # T52 修正：剥离无条件化——'合同' 本身剥离后为空串，由下游校验拒绝
    # （422）/ diff 匹配不到时优雅降级，避免生成 '标准合同合同.md' 这类
    # 语义重复文件名。
    if cleaned.endswith('合同'):
        cleaned = cleaned[:-2].strip()
    return cleaned


def _extract_type_from_filename(filename: str) -> str:
    """从模板文件名推导归一化类型键（如 '标准采购合同.md' -> '采购'，'标准NDA.md' -> 'NDA'）。"""
    for k, v in _TEMPLATE_FILES.items():
        if v == filename:
            return k
    stem = Path(filename).stem.strip()
    m = re.match(r'^标准(.+)合同$', stem)
    if m and m.group(1).strip():
        return m.group(1).strip()
    if stem.startswith('标准') and len(stem) > 2:
        stem = stem[2:].strip()
    return normalize_contract_type(stem) or stem


def discover_template_files(templates_dir: str = None) -> dict[str, str]:
    """T52 动态扫描 templates/*.md 构建可用模板映射 {type_key: filename}。"""
    target_dir = Path(templates_dir or _TEMPLATES_DIR)
    mapping: dict[str, str] = {}
    if not target_dir.is_dir():
        return mapping

    # 1. 先按内置顺序登记实际存在的内置模板
    for k, fname in _TEMPLATE_FILES.items():
        if (target_dir / fname).is_file():
            mapping[k] = fname

    # 2. 扫描目录下全部 .md 文件动态纳入自定义模板
    for fpath in sorted(target_dir.glob('*.md'), key=lambda p: p.name):
        if not fpath.is_file():
            continue
        t_key = _extract_type_from_filename(fpath.name)
        if t_key and t_key not in mapping:
            mapping[t_key] = fpath.name
    return mapping


def _tokenize_zh(text: str) -> list[str]:
    """纯 Python 确定性中文字符 + 2-gram + 3-gram 混合切词器。"""
    norm = normalize_zh(text)
    if not norm:
        return []
    tokens = []
    # 提取连续中文串与字母数字串
    chunks = re.findall(r'[\u4e00-\u9fa5]+|[a-z0-9]+', norm)
    for chunk in chunks:
        if re.match(r'^[a-z0-9]+$', chunk):
            tokens.append(chunk)
            continue
        filtered = ''.join(ch for ch in chunk if ch not in _STOP_CHARS)
        for s in (chunk, filtered):
            if not s:
                continue
            n = len(s)
            if n == 1:
                tokens.append(s)
            else:
                for i in range(n - 1):
                    tokens.append(s[i:i + 2])
                for i in range(n - 2):
                    tokens.append(s[i:i + 3])
    return tokens


def _expand_query_terms(query: str) -> tuple[list[str], list[str]]:
    """对用户 query 做分词，并结合 _SYNONYM_MAP 扩展同义检索词。"""
    base_tokens = _tokenize_zh(query)
    expanded_phrases = []
    for key, syns in _SYNONYM_MAP.items():
        if key in query:
            expanded_phrases.extend(syns)
        else:
            for syn in syns:
                if len(syn) >= 2 and syn in query:
                    expanded_phrases.append(key)
                    break
    expanded_tokens = []
    for phrase in expanded_phrases:
        expanded_tokens.extend(_tokenize_zh(phrase))
    return base_tokens, expanded_tokens


def _load_statutes_db(path: str = None) -> list[dict]:
    """加载并校验 statutes.json，异常时抛出带明确路径与原因的 RuntimeError。"""
    target_path = path or _STATUTES_PATH
    if not os.path.exists(target_path):
        raise RuntimeError(f"法规库文件不存在：{target_path}")

    try:
        mtime = os.path.getmtime(target_path)
    except OSError as e:
        raise RuntimeError(f"无法读取法规库文件状态 {target_path}: {e}") from e

    cache_key = (target_path, mtime)
    if cache_key in _STATUTES_CACHE:
        return _STATUTES_CACHE[cache_key]

    try:
        with open(target_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        raise RuntimeError(f"法规库文件 JSON 解析失败 ({target_path}): {e}") from e

    if not isinstance(data, dict) or 'articles' not in data or not isinstance(data['articles'], list):
        raise RuntimeError(f"法规库 schema 非法（缺少 articles 列表）：{target_path}")

    articles = data['articles']
    if not articles:
        raise RuntimeError(f"法规库 articles 列表为空：{target_path}")

    required_keys = {'law', 'article', 'title', 'keywords', 'content'}
    validated = []
    for idx, item in enumerate(articles):
        if not isinstance(item, dict) or not required_keys.issubset(item.keys()):
            missing = required_keys - (set(item.keys()) if isinstance(item, dict) else set())
            raise RuntimeError(f"法规库第 {idx} 条记录字段不全，缺少 {missing} ({target_path})")
        if not isinstance(item['keywords'], list) or not str(item['content']).strip():
            raise RuntimeError(f"法规库第 {idx} 条记录 keywords 或 content 非法 ({target_path})")
        validated.append(item)

    _STATUTES_CACHE[cache_key] = validated
    return validated


def search_statutes(query: str, top_k: int = 3) -> list[dict]:
    """从 data/knowledge/statutes.json 检索最相关的《民法典》及司法解释条文。

    参数:
        query: 自然语言检索式（如"违约金过高能否请求调减""定金上限"）。
        top_k: 返回条数上限，默认 3。

    返回:
        list[dict]，按 score 降序，每条恰含五键:
            'law':     法规名（如"《民法典》"、"《最高人民法院关于适用
                       〈中华人民共和国民法典〉合同编通则若干问题的解释》"）
            'article': 条文号（如"第五百八十五条"）
            'title':   条文主旨简称（如"违约金调减"）
            'content': 条文全文
            'score':   相似度得分（float，>0，越高越相关）
    """
    if query is None or not isinstance(query, str):
        raise TypeError("query 必须为 str 类型")
    if not query.strip():
        raise ValueError("query 不能为空字符串")
    if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1:
        raise ValueError("top_k 必须为大于等于 1 的整数")

    articles = _load_statutes_db(_STATUTES_PATH)
    base_tokens, exp_tokens = _expand_query_terms(query)
    if not base_tokens and not exp_tokens:
        return []

    # 构建语料文档词频（BM25 参数：k1=1.5, b=0.75）
    k1 = 1.5
    b = 0.75
    n_docs = len(articles)
    doc_token_counts = []
    doc_lengths = []
    df_map = {}

    for item in articles:
        # 标题与 keywords 赋予更高权重（重复计入词频）
        kw_text = ' '.join(item.get('keywords', []))
        combined = f"{item['article']} {item['title']} {kw_text} {kw_text} {item['content']}"
        tokens = _tokenize_zh(combined)
        counts = {}
        for t in tokens:
            counts[t] = counts.get(t, 0) + 1
        doc_token_counts.append(counts)
        doc_lengths.append(len(tokens) or 1)
        for t in counts:
            df_map[t] = df_map.get(t, 0) + 1

    avgdl = sum(doc_lengths) / max(1, n_docs)

    def _bm25_term_score(term: str, doc_idx: int) -> float:
        tf = doc_token_counts[doc_idx].get(term, 0)
        if tf == 0:
            return 0.0
        df = df_map.get(term, 0)
        idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
        dl = doc_lengths[doc_idx]
        denom = tf + k1 * (1.0 - b + b * (dl / avgdl))
        return idf * ((tf * (k1 + 1.0)) / denom)

    scored_results = []
    norm_query = normalize_zh(query)

    for idx, item in enumerate(articles):
        score = 0.0
        # 1. 原始查询词 BM25 得分（权重 1.0）
        for t in base_tokens:
            score += _bm25_term_score(t, idx)
        # 2. 同义扩展词 BM25 得分（权重 0.45）
        for t in exp_tokens:
            score += 0.45 * _bm25_term_score(t, idx)
        # 3. 精确锚词/条文号/标题短语命中加成
        if item['article'] in query:
            score += 8.0
        if item['title'] and normalize_zh(item['title']) in norm_query:
            score += 4.0
        for kw in item.get('keywords', []):
            n_kw = normalize_zh(kw)
            if n_kw and (n_kw in norm_query or norm_query in n_kw):
                score += 2.5

        if score > 0.0:
            scored_results.append((
                round(float(score), 4),
                -idx,  # 同分时按条文顺序稳定排序，保证 100% 确定性
                {
                    'law': item['law'],
                    'article': item['article'],
                    'title': item['title'],
                    'content': item['content'],
                    'score': round(float(score), 4),
                }
            ))

    scored_results.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [entry[2] for entry in scored_results[:top_k]]


# ---------------------------------------------------------------- 模板 Diff 引擎
_CLAUSE_SPLIT_RE = re.compile(
    r'(?m)^(?:\s*#+\s*)?(第[零一二三四五六七八九十百千万0-9]{1,7}[条章节][^\n]*)'
)


def _parse_template_clauses(md_text: str) -> list[str]:
    """将标准模板 Markdown 按'第X条 标题'切分为条款块列表。"""
    matches = list(_CLAUSE_SPLIT_RE.finditer(md_text))
    if not matches:
        return [md_text.strip()] if md_text.strip() else []

    clauses = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md_text)
        block = md_text[start:end].strip()
        # 去掉前导 Markdown 井号以便干净展示
        block = re.sub(r'^\s*#+\s*', '', block)
        if block:
            clauses.append(block)
    return clauses


def _detect_deviations(template_clause: str, target_clause: str) -> list[str]:
    """以命中的我方标准模板条款为基准，检测待审条款缺失/弱化的关键保护点。"""
    deviations = []
    t_norm = template_clause
    c_norm = target_clause

    # 1. 违约金上限保护点（模板要求 20% 上限）
    if ('违约金' in t_norm or '赔偿' in t_norm) and ('20%' in t_norm or '百分之二十' in t_norm):
        pcts = [int(x) for x in re.findall(r'(\d+)\s*%', c_norm)]
        cn_high = re.search(r'百分之(?:二十五|三十|四十|五十|六十|七十|八十|九十|百)', c_norm)
        if any(p > 20 for p in pcts) or cn_high:
            deviations.append("违约金或赔偿比例超出我方标准模板20%的上限红线")
        elif not pcts and '百分之' not in c_norm and ('上限' not in c_norm and '不超过' not in c_norm):
            deviations.append("缺失我方标准模板要求的违约金/赔偿总额上限（20%）封顶保护条款")

    # 2. 账期与付款周期保护点（模板要求 60日内 / 发票先决）
    if '付款' in t_norm or '账期' in t_norm:
        days = [int(x) for x in re.findall(r'(\d+)\s*(?:日|天|个工作日)', c_norm)]
        if any(d > 60 for d in days) or re.search(r'(?:九十|一百|120|180)\s*[日天]', c_norm):
            deviations.append("付款周期超出我方标准模板60天账期上限")
        if '发票' in t_norm and '发票' not in c_norm:
            deviations.append("缺失‘收到合规增值税发票后再行付款’的先决抗辩保护")

    # 3. 逾期日利率上限保护点（万分之五）
    if '万分之' in t_norm:
        wan = [int(x) for x in re.findall(r'万分之(\d+)', c_norm)]
        cn_wan = re.search(r'万分之(?:六|七|八|九|十|十五|二十|三十|五十)', c_norm)
        if any(w > 5 for w in wan) or cn_wan or '千分之' in c_norm or '百分之' in c_norm and '日' in c_norm:
            deviations.append("逾期日利率超出我方标准模板万分之五的上限")

    # 4. 定金 20% 法定上限保护点
    if '定金' in t_norm and ('20%' in t_norm or '百分之二十' in t_norm):
        pcts = [int(x) for x in re.findall(r'(\d+)\s*%', c_norm)]
        if any(p > 20 for p in pcts) or re.search(r'百分之(?:三十|四十|五十)', c_norm):
            deviations.append("定金比例超出法定及标准模板20%上限")

    # 5. 验收期限与异议期保护点
    if '验收' in t_norm or '检验' in t_norm:
        if '视为' in c_norm and re.search(r'[123一二三]\s*(?:日|天|个工作日)[^。]*视为', c_norm):
            deviations.append("默认视为验收合格的期限过短，弱化了我方标准模板的验收检验期保护")
        if '验收' not in c_norm and '检验' not in c_norm:
            deviations.append("缺失我方标准模板明确的验收标准与书面验收确认程序")

    # 6. 知识产权归属保护点
    if '知识产权' in t_norm:
        if '不侵犯' in t_norm and ('不侵犯' not in c_norm and '侵权' not in c_norm):
            deviations.append("缺失对方关于标的物不侵犯第三方知识产权的权利瑕疵担保承诺")
        if ('归甲方' in t_norm and '归乙方' in c_norm) or ('归乙方' in t_norm and '归甲方' in c_norm):
            deviations.append("知识产权归属约定与我方标准模板立场相反，存在核心资产流失风险")

    # 7. 保密期限与范围保护点
    if '保密' in t_norm:
        if ('3年' in t_norm or '5年' in t_norm or '长期' in t_norm) and (
            '年' not in c_norm and '长期' not in c_norm and '永久' not in c_norm
        ):
            deviations.append("缺失明确的保密期限约定（我方标准模板要求合同终止后3~5年或长期保密）")

    # 8. 争议管辖法院保护点（北京市 / 我方所在地）
    if '管辖' in t_norm or '人民法院' in t_norm:
        if '北京市' in t_norm and '北京市' not in c_norm:
            if any(city in c_norm for city in ('上海', '深圳', '广州', '杭州', '成都', '武汉')) or '对方所在地' in c_norm:
                deviations.append("争议管辖偏离我方标准模板所在地（北京市），增加了异地应诉成本")

    # 9. 单方任意解除权防范
    if '解除' in t_norm and '不得单方面' in t_norm:
        if ('有权随时解除' in c_norm or '单方解除' in c_norm) and '违约' not in c_norm:
            deviations.append("赋予了无过错单方任意解除权，背离我方标准模板严禁任意解约的保护立场")

    # 10. 通用兜底偏差检出：若整体相似度较低（<0.75）且尚未命中特定规则，提取模板中缺失的核心限制句
    if not deviations:
        sim = difflib.SequenceMatcher(None, normalize_zh(t_norm), normalize_zh(c_norm)).ratio()
        if sim < 0.78:
            t_sents = [s.strip() for s in re.split(r'[。；;\n]', t_norm) if len(s.strip()) >= 8]
            c_norm_clean = normalize_zh(c_norm)
            for sent in t_sents[1:]:  # 跳过第一行标题
                s_clean = normalize_zh(sent)
                if s_clean and s_clean not in c_norm_clean:
                    part_sim = difflib.SequenceMatcher(None, s_clean, c_norm_clean).ratio()
                    if part_sim < 0.45:
                        deviations.append(f"缺失或大幅删改了标准模板条款要素：「{sent[:36]}」")
                        break

    return deviations


def diff_with_template(contract_type: str, clause_text: str) -> dict:
    """将待审合同条款与 data/knowledge/templates/ 下对应类型的我方标准
    模板条款进行比对（T52 支持动态模板发现与类型名称归一化精确匹配）。
    """
    if clause_text is None or not isinstance(clause_text, str):
        raise TypeError("clause_text 必须为 str 类型")
    if not clause_text.strip():
        raise ValueError("clause_text 不能为空字符串")

    fallback_resp = {
        'matched_template_clause': '',
        'similarity': 0.0,
        'deviations': [],
        'risk_hint': '（该类型暂无标准模板，跳过比对）',
    }

    norm_type = normalize_contract_type(contract_type)
    if not norm_type:
        return fallback_resp

    available_map = discover_template_files(_TEMPLATES_DIR)
    if norm_type not in available_map:
        return fallback_resp

    tpl_filename = available_map[norm_type]
    tpl_path = os.path.join(_TEMPLATES_DIR, tpl_filename)
    if not os.path.exists(tpl_path):
        return fallback_resp

    try:
        with open(tpl_path, 'r', encoding='utf-8') as f:
            tpl_content = f.read()
    except OSError:
        return fallback_resp

    tpl_clauses = _parse_template_clauses(tpl_content)
    if not tpl_clauses:
        return fallback_resp

    norm_target = normalize_zh(clause_text)
    target_tokens = set(_tokenize_zh(clause_text))
    best_clause = ''
    best_sim = -1.0
    best_rank_score = -1.0

    for tc in tpl_clauses:
        norm_tc = normalize_zh(tc)
        seq_sim = difflib.SequenceMatcher(None, norm_target, norm_tc).ratio()
        # 结合标题与主题词重叠度辅助定位最匹配条款，返回的 similarity 严格为 SequenceMatcher 值
        first_line = tc.splitlines()[0] if tc.splitlines() else tc
        title_tokens = set(_tokenize_zh(first_line))
        tc_tokens = set(_tokenize_zh(tc))
        title_overlap = len(target_tokens & title_tokens) / max(1, len(title_tokens))
        body_overlap = len(target_tokens & tc_tokens) / max(1, len(tc_tokens))
        rank_score = seq_sim * 0.55 + title_overlap * 0.30 + body_overlap * 0.15

        if rank_score > best_rank_score:
            best_rank_score = rank_score
            best_sim = seq_sim
            best_clause = tc

    similarity = round(float(max(0.0, best_sim)), 4)
    deviations = _detect_deviations(best_clause, clause_text)

    if deviations:
        risk_hint = (
            f"与我方《{tpl_filename[:-3]}》对应条款相似度为 {similarity:.2f}，"
            f"检出 {len(deviations)} 处关键保护点偏差：" + "；".join(deviations)
        )
    elif similarity >= 0.80:
        risk_hint = f"与我方标准模板条款高度一致（相似度 {similarity:.2f}），核心保护点齐全。"
    else:
        risk_hint = f"与我方标准模板对应条款表述存在差异（相似度 {similarity:.2f}），建议人工核对细节。"

    return {
        'matched_template_clause': best_clause,
        'similarity': similarity,
        'deviations': deviations,
        'risk_hint': risk_hint,
    }