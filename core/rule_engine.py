# -*- coding: utf-8 -*-
r"""T3 红线规则引擎 [Gemini-Pro] —— 全系统唯一"确定性判断"层，零 token（T18 / T48 / T61 兼容扩展）

实现规格（签名向后兼容扩展）：
    load_rules(path=None) -> dict            # 加载 config/rules.yaml
    run_rules(text, clauses, config=None, contract_type=None, disabled_rule_ids=None, custom_rules=None) -> list[Finding]

规则 type 一共 9 种，逐一实现（规则内容已在 config/rules.yaml，不要改规则文件）：

    1. numeric_ratio  数值百分比比对：
       正则 r'百分之([零一二三四五六七八九十百]{1,8})|([0-9]+(?:\.[0-9]+)?)\s*[%％]'
       提取百分比（中文数字用 cn_to_num 转换）；context 正则在命中点前后 ±28 字符窗口内
       命中才有效；val > threshold（从 meta 取，规则里的 threshold 字段是 meta 的键名）则报风险。
    2. numeric_days   付款天数比对：
       正则 r'([0-9]+|[零一二三四五六七八九十百]{1,6})\s*(?:个)?(?:工作)?日(?:之内?|以内)'；
       同样 context 窗口 ±28；val > threshold 报风险。
    3. rate_wanfen    逾期利率（万分之/千分之）：
       正则 r'(万分之|千分之)\s*([0-9]+|[零一二三四五六七八九十百]{1,6})'；
       千分之的值 ×10 折算为万分之口径；> threshold 报风险；context 窗口 ±28。
    4. keyword        关键词组：patterns 列表中任一正则命中即报；一条规则聚合为
       一个 Finding（message 列出命中表述，quote 取第一处命中前后 ±25 字符）。
    5. jurisdiction   管辖地比对：
       正则 r'(?:由|提交|向|诉至|移送)\s*([^\s，。；、,]{2,22}?)\s*(?:人民法院|中级法院|法院|仲裁委员会|仲裁委)'；
       捕获地不含 meta.our_city 则报；message 用 {loc} {our_city} 占位；
       捕获地为中性约定（原告/被告/起诉/被诉/各自/双方 + 住所地/所在地）时跳过不报。
    6. ip_check       知识产权归属：
       正则 r'知识产权[^。；\n]{0,30}?归\s*(甲方|乙方|丙方|对方|双方|各方|各自)'；
       捕获组不在 ('双方','各方','各自') 且 != meta.our_side 则报。
    7. blank          空白栏检测：
       正则 r'_{3,}|＿{2,}|【\s*】|（\s*）|\(\s*\)'；命中数>0 报一条，
       message 用 {val}=命中处数，quote 取第一处上下文。
    8. amount_mismatch 大小写金额一致性：
       大写 r'[人民币RMB]{0,3}\s*([壹贰叁肆伍陆柒捌玖拾佰仟万亿零]{2,})\s*[元圆]' 用 cn_to_num 转数值；
       小写两个来源：r'[¥￥]\s*([0-9][0-9,，]*(?:\.[0-9]+)?)' 和
       r'([0-9][0-9,，]*(?:\.[0-9]+)?)\s*(万)?\s*[元圆]'（万则 ×10000；去千分位逗号）；
       两个集合均非空且交集为空 → 报一条 high，message 用 {upper}/{lower} 占位（数值列表）。
    9. missing        缺失条款：keywords 任一出现在全文则通过（不报）；
       全部未出现 → 报一条，clause_no='全篇'，quote=''。

通用要求：
    a. 每条 Finding：clause_no 用条款定位（按 pos 落在哪个 Clause 的 [start,end) 内，
       取 c.no；不在任何条款内为 '首部'）；pos = 命中位置（missing 类为 -1）；
       message/suggestion 中的 {val}{threshold}{loc}{our_city}{upper}{lower} 占位符要填充。
    b. 返回前排序：severity(high<0,medium<1,low<2) → pos 升序。
    c. 中文数字转换 cn_to_num(s)->int|None 需一并实现（模块内私有函数即可）：
       支持壹贰叁肆伍陆柒捌玖拾佰仟万亿零（大小写归一），如 '伍拾万'->500000，'五十'->50，'三'->3。
    d. 单条规则抛异常不得中断整体：捕获后跳过该规则继续（保证 15 条盲测 100% 出报告）。
    e. 不得引入第三方库（yaml 用于 load_rules）。

验收时我会用埋好 13 处风险的样本合同逐条核对召回。
"""
import re
from pathlib import Path
import yaml

from core.interfaces import Finding, Clause
from core.quote_verifier import normalize_zh

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[1] / 'config' / 'rules.yaml'
SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}

# T61 数值阈值模式（mode='numeric'）预设提取正则与默认展示单位
NUMERIC_EXTRACT_PRESETS = {
    'percent': r'([0-9]+(?:\.[0-9]+)?)\s*[%％]|百分之([零一二三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]+)',
    'amount': r'(?:[¥￥]\s*)?([0-9][0-9,，]*(?:\.[0-9]+)?)\s*(?:万元|元|圆)?',
    'days': r'([0-9]+|[零一二三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]+)\s*(?:个)?(?:工作|自然)?(?:日|天)',
}

NUMERIC_DEFAULT_UNITS = {
    'percent': '%',
    'amount': '元',
    'days': '天',
    'custom': '',
}

# T61 自定义正则危险结构检测：捕获组（非 ?: 开头）内含量词且组本身被再量化（如 (a+)+）
_CUSTOM_NESTED_QUANT_RE = re.compile(r'\((?!\?:)[^()]*[+*][^()]*\)\s*(?:[+*]|\{)')

_OPERATOR_SYMBOLS = {
    'gt': '>',
    'lt': '<',
    'gte': '>=',
    'lte': '<=',
}


def _cn_to_num(cn_str: str):
    """将中文数字字符串转换为整数。支持简繁体。"""
    if not cn_str:
        return None
    cn_str = cn_str.replace('零', '')
    if not cn_str:
        return 0

    num_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9,
               '壹': 1, '贰': 2, '叁': 3, '肆': 4, '伍': 5, '陆': 6, '柒': 7, '捌': 8, '玖': 9, '两': 2}
    unit_map = {'十': 10, '百': 100, '千': 1000, '万': 10000, '亿': 100000000,
                '拾': 10, '佰': 100, '仟': 1000}

    total = 0
    unit = 1

    # Simple recursive approach to handle 万 and 亿 correctly
    def _parse(s):
        if not s: return 0

        # Handle highest units first
        for u in ['亿', '万']:
            if u in s:
                parts = s.split(u, 1)
                left_val = _parse(parts[0]) if parts[0] else 1  # e.g. 十万 -> left is 十
                right_val = _parse(parts[1])
                return left_val * unit_map[u] + right_val

        # Handle lower units
        val = 0
        cur = 0
        for char in s:
            if char in num_map:
                cur = num_map[char]
            elif char in unit_map:
                if cur == 0: cur = 1  # handle '十' instead of '一十'
                val += cur * unit_map[char]
                cur = 0
        val += cur
        return val

    try:
        if re.match(r'^[0-9]+$', cn_str):
            return int(cn_str)
        return _parse(cn_str)
    except Exception:
        return None


def _get_clause_no(pos: int, clauses: list[Clause]) -> str:
    """根据全文偏移 pos 确定所在条款编号"""
    if pos < 0:
        return '全篇'
    for c in clauses:
        if c.start <= pos < c.end:
            return c.no
    return '首部'


def _get_context(text: str, pos: int, window: int) -> str:
    start = max(0, pos - window)
    end = min(len(text), pos + window)
    return text[start:end]


def _find_normalized_keyword_pos(text: str, norm_text_lower: str, pos_map: list[int], keyword: str) -> int:
    """T48 约束 4：复用 normalize_zh 归一化且大小写无关检索关键词，返回原文偏移 pos（未命中返 -1）。"""
    norm_kw = normalize_zh(keyword or '').lower()
    if not norm_kw or not norm_text_lower:
        return -1
    hit_idx = norm_text_lower.find(norm_kw)
    if hit_idx == -1 or hit_idx >= len(pos_map):
        return -1
    return pos_map[hit_idx]


def _format_num_display(val: float) -> str:
    """将浮点数格式化为紧凑展示串（如 25.0 -> '25'，12.5 -> '12.5'）。"""
    fval = float(val)
    return str(int(fval)) if fval.is_integer() else str(fval)


def _compare_numeric_value(val: float, operator: str, threshold: float) -> bool:
    """按比较运算符（gt / lt / gte / lte）执行确定性数值比较。"""
    if operator == 'gt':
        return val > threshold
    if operator == 'lt':
        return val < threshold
    if operator == 'gte':
        return val >= threshold
    if operator == 'lte':
        return val <= threshold
    return False


def _parse_extracted_token(raw_token: str) -> float | None:
    """将正则捕获的数值片段（阿拉伯数字或中文数字）解析为 float，失败返 None。"""
    if not raw_token or not isinstance(raw_token, str):
        return None
    cleaned = raw_token.strip().replace(',', '').replace('，', '')
    if not cleaned:
        return None
    m_num = re.search(r'[0-9]+(?:\.[0-9]+)?', cleaned)
    if m_num:
        try:
            return float(m_num.group(0))
        except Exception:
            return None
    cn_cleaned = re.sub(r'[^零一二三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟两]', '', cleaned)
    if cn_cleaned:
        cn_val = _cn_to_num(cn_cleaned)
        if cn_val is not None:
            return float(cn_val)
    return None


def _run_Single_numeric_rule(
    text: str,
    clauses: list[Clause],
    item: dict,
    rid: str,
    rname: str,
    severity: str,
    category: str,
    legal_basis: str,
    keywords: list[str],
    msg_tmpl: str,
    sugg_tmpl: str,
) -> list[Finding]:
    """T61 模式 C：执行单条数值阈值自定义规则（锚点词定位条款 -> 正则提取数值 -> 阈值比较）。"""
    try:
        threshold_val = float(item.get('threshold', 0.0) or 0.0)
    except Exception:
        return []
    if threshold_val <= 0:
        return []

    operator = str(item.get('operator') or 'gt').strip().lower()
    if operator not in _OPERATOR_SYMBOLS:
        operator = 'gt'
    op_symbol = _OPERATOR_SYMBOLS[operator]

    extract_template = str(item.get('extract_template') or 'percent').strip().lower()
    if extract_template not in ('percent', 'amount', 'days', 'custom'):
        extract_template = 'percent'

    raw_pattern = str(item.get('extract_pattern') or '').strip()
    if raw_pattern:
        pattern_str = raw_pattern
    elif extract_template != 'custom':
        pattern_str = NUMERIC_EXTRACT_PRESETS.get(extract_template, '')
    else:
        return []

    if not pattern_str:
        return []

    # T61 ReDoS 防护：仅对用户自定义正则（extract_pattern）生效——限长 ≤200 且
    # 禁"捕获组整体再量化"危险结构（如 (a+)+ 灾难回溯）；(?:...) 非捕获组豁免；
    # 预设模板（extract_template）为内置安全正则，不做该检查
    if raw_pattern:
        if len(pattern_str) > 200:
            return []
        if _CUSTOM_NESTED_QUANT_RE.search(pattern_str):
            return []

    try:
        compiled_pat = re.compile(pattern_str)
    except Exception:
        return []

    unit_str = str(item.get('unit') or '').strip()
    if not unit_str:
        unit_str = NUMERIC_DEFAULT_UNITS.get(extract_template, '')

    # 构建待扫描条款区间列表：(start, end, clause_no)
    segments: list[tuple[int, int, str]] = []
    if clauses:
        if clauses[0].start > 0:
            segments.append((0, clauses[0].start, '首部'))
        for c in clauses:
            segments.append((c.start, c.end, c.no))
    else:
        segments.append((0, len(text or ''), '首部'))

    norm_keywords = [normalize_zh(kw).lower() for kw in keywords if normalize_zh(kw)]

    for seg_start, seg_end, seg_no in segments:
        seg_text = (text or '')[seg_start:seg_end]
        if not seg_text:
            continue

        # 若配置了锚点关键词，仅在归一化匹配命中的条款文本内提取数值
        if norm_keywords:
            norm_seg = normalize_zh(seg_text).lower()
            if not any(nkw in norm_seg for nkw in norm_keywords):
                continue

        for m in compiled_pat.finditer(seg_text):
            raw_token = None
            if m.lastindex:
                for g in m.groups():
                    if g is not None and str(g).strip():
                        raw_token = str(g)
                        break
            if raw_token is None:
                raw_token = m.group(0)

            val = _parse_extracted_token(raw_token)
            if val is None:
                continue

            if _compare_numeric_value(val, operator, threshold_val):
                hit_pos = seg_start + m.start()
                clause_no = _get_clause_no(hit_pos, clauses) if clauses else seg_no
                cmp_desc = (
                    f"实际 {_format_num_display(val)}{unit_str} "
                    f"{op_symbol} 阈值 {_format_num_display(threshold_val)}{unit_str}"
                )
                if msg_tmpl:
                    msg = msg_tmpl if cmp_desc in msg_tmpl else f"{msg_tmpl}（{cmp_desc}）"
                else:
                    msg = f"检出部门自定义数值红线【{rname}】风险（{cmp_desc}）"

                return [
                    Finding(
                        rid,
                        rname,
                        severity,
                        category,
                        legal_basis,
                        clause_no,
                        _get_context(text, hit_pos, 25),
                        msg,
                        sugg_tmpl,
                        hit_pos,
                    )
                ]

    return []


def _apply_custom_rules(
    text: str,
    clauses: list[Clause],
    custom_rules: list,
    disabled_set: set,
) -> list[Finding]:
    """T48 / T61：执行部门自定义确定性规则（模式 A 关键词/必备项 + 模式 C 数值阈值比对，0 Token）。"""
    if not custom_rules or not isinstance(custom_rules, (list, tuple)):
        return []

    norm_chars: list[str] = []
    pos_map: list[int] = []
    for idx, ch in enumerate(text or ''):
        n_ch = normalize_zh(ch).lower()
        for sub_ch in n_ch:
            norm_chars.append(sub_ch)
            pos_map.append(idx)
    norm_text_lower = ''.join(norm_chars)

    out: list[Finding] = []
    # 遵循每租户自定义规则 <= 20 条上限
    for idx, raw_item in enumerate(custom_rules[:20], start=1):
        try:
            item = raw_item if isinstance(raw_item, dict) else getattr(raw_item, '__dict__', {})
            if not isinstance(item, dict):
                continue
            if not item.get('enabled', True):
                continue
            mode = str(item.get('mode') or 'keyword').strip().lower()
            if mode not in ('keyword', 'numeric'):
                continue

            rid = str(item.get('id') or f'custom_{mode}_{idx}').strip()
            if disabled_set and rid in disabled_set:
                continue

            rname = str(item.get('name') or '自定义红线规则').strip()
            severity = str(item.get('severity') or 'medium').strip().lower()
            if severity not in ('high', 'medium', 'low'):
                severity = 'medium'
            category = str(item.get('category') or '部门自定义红线').strip()
            legal_basis = str(item.get('legal_basis') or '部门自定义风控红线').strip()
            keywords = [
                str(k).strip()
                for k in (item.get('keywords') or [])
                if isinstance(k, (str, int, float)) and str(k).strip()
            ]
            msg_tmpl = str(item.get('message') or '').strip()
            sugg_tmpl = str(item.get('suggestion') or '建议按本部门自定义红线标准修订该条款').strip()

            if mode == 'numeric':
                out.extend(
                    _run_Single_numeric_rule(
                        text=text,
                        clauses=clauses,
                        item=item,
                        rid=rid,
                        rname=rname,
                        severity=severity,
                        category=category,
                        legal_basis=legal_basis,
                        keywords=keywords,
                        msg_tmpl=msg_tmpl,
                        sugg_tmpl=sugg_tmpl,
                    )
                )
                continue

            if not keywords:
                continue

            logic = str(item.get('logic') or 'contains_any').strip().lower()
            if logic == 'missing_all':
                # 全文缺失关键词触发：任一关键词命中即通过，全部未出现则报全篇缺失风险
                found_any = False
                for kw in keywords:
                    if _find_normalized_keyword_pos(text, norm_text_lower, pos_map, kw) != -1:
                        found_any = True
                        break
                if not found_any:
                    msg = msg_tmpl or f"合同全文缺失部门必备关键词（需包含：{' / '.join(keywords)}）"
                    out.append(Finding(
                        rid, rname, severity, category, legal_basis,
                        '全篇', '', msg, sugg_tmpl, -1
                    ))
            else:
                # 默认 contains_any：包含任一敏感词即触发
                hit_pos = -1
                hit_kw = ''
                for kw in keywords:
                    pos = _find_normalized_keyword_pos(text, norm_text_lower, pos_map, kw)
                    if pos != -1:
                        hit_pos = pos
                        hit_kw = kw
                        break
                if hit_pos != -1:
                    msg = msg_tmpl or f"检出部门自定义敏感词【{hit_kw}】"
                    out.append(Finding(
                        rid, rname, severity, category, legal_basis,
                        _get_clause_no(hit_pos, clauses),
                        _get_context(text, hit_pos, 25),
                        msg, sugg_tmpl, hit_pos
                    ))
        except Exception:
            continue

    return out


# 保持旧私有函数名别名，向后兼容任何直接引用的单测
_run_custom_keyword_rules = _apply_custom_rules


def load_rules(path=None) -> dict:
    """加载规则库 YAML，返回 {'meta': {...}, 'rules': [...]}；缺省键补空。"""
    p = Path(path) if path else DEFAULT_RULES_PATH
    with open(p, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)
    return {
        'meta': data.get('meta', {}),
        'rules': data.get('rules', [])
    }


def run_rules(text: str, clauses: list[Clause], config: dict = None,
              contract_type: str = None, disabled_rule_ids: list[str] = None,
              custom_rules: list = None) -> list[Finding]:
    """对全文执行全部规则，返回排序后的 Finding 列表。

    contract_type: 合同类型（来自全局定义提取）；规则带 applies_to 字段时，
    类型不在列表内则跳过该规则（Planner 路由：不同合同类型启用不同规则子集）。
    disabled_rule_ids: V2.0 T18 新增可选参数，规则 id 在其中则跳过该规则。
    custom_rules: V2.0 T48/T61 新增可选参数，支持传入部门自定义规则列表（亦可置于 config['custom_rules']）。
    """
    if config is None:
        config = load_rules()
    disabled_set = set(disabled_rule_ids) if disabled_rule_ids else set()

    findings = []
    meta = config.get('meta', {})
    rules = config.get('rules', [])

    for r in rules:
        try:
            rule_id = r.get('id', '')
            if disabled_set and rule_id in disabled_set:
                continue
            applies = r.get('applies_to')
            if contract_type and applies and contract_type not in applies:
                continue
            rtype = r.get('type')
            severity = r.get('severity', 'low')
            category = r.get('category', '')
            legal_basis = r.get('legal_basis', '')
            rule_name = r.get('name', '')
            msg_tmpl = r.get('message', '')
            sugg_tmpl = r.get('suggestion', '')

            if rtype == 'numeric_ratio':
                pattern = re.compile(r'百分之([零一二三四五六七八九十百]{1,8})|([0-9]+(?:\.[0-9]+)?)\s*[%％]')
                context_pat = re.compile(r.get('context', ''))
                threshold_key = r.get('threshold')
                threshold = meta.get(threshold_key, float('inf'))

                for m in pattern.finditer(text):
                    pos = m.start()
                    ctx = _get_context(text, pos, 28)
                    if context_pat.search(ctx):
                        val_str = m.group(1) if m.group(1) else m.group(2)
                        val = _cn_to_num(val_str) if m.group(1) else float(val_str)
                        if val is not None and val > float(threshold):
                            msg = msg_tmpl.format(val=val, threshold=threshold)
                            sugg = sugg_tmpl.format(val=val, threshold=threshold)
                            findings.append(Finding(
                                rule_id, rule_name, severity, category, legal_basis,
                                _get_clause_no(pos, clauses), _get_context(text, pos, 25),
                                msg, sugg, pos
                            ))

            elif rtype == 'numeric_days':
                # 覆盖"180日内/三个工作日内/60日之内/60日以内"等常见写法
                pattern = re.compile(r'([0-9]+|[零一二三四五六七八九十百]{1,6})\s*(?:个)?(?:工作)?日(?:之?内|以内)')
                context_pat = re.compile(r.get('context', ''))
                threshold_key = r.get('threshold')
                threshold = meta.get(threshold_key, float('inf'))

                for m in pattern.finditer(text):
                    pos = m.start()
                    ctx = _get_context(text, pos, 28)
                    if context_pat.search(ctx):
                        val_str = m.group(1)
                        val = _cn_to_num(val_str) if not val_str.isdigit() else int(val_str)
                        if val is not None and val > float(threshold):
                            msg = msg_tmpl.format(val=val, threshold=threshold)
                            sugg = sugg_tmpl.format(val=val, threshold=threshold)
                            findings.append(Finding(
                                rule_id, rule_name, severity, category, legal_basis,
                                _get_clause_no(pos, clauses), _get_context(text, pos, 25),
                                msg, sugg, pos
                            ))

            elif rtype == 'rate_wanfen':
                pattern = re.compile(r'(万分之|千分之)\s*([0-9]+|[零一二三四五六七八九十百]{1,6})')
                context_pat = re.compile(r.get('context', ''))
                threshold_key = r.get('threshold')
                threshold = meta.get(threshold_key, float('inf'))

                for m in pattern.finditer(text):
                    pos = m.start()
                    ctx = _get_context(text, pos, 28)
                    if context_pat.search(ctx):
                        unit = m.group(1)
                        val_str = m.group(2)
                        val = _cn_to_num(val_str) if not val_str.isdigit() else int(val_str)
                        if val is not None:
                            actual_val = val * 10 if unit == '千分之' else val
                            if actual_val > float(threshold):
                                msg = msg_tmpl.format(val=actual_val, threshold=threshold)
                                sugg = sugg_tmpl.format(val=actual_val, threshold=threshold)
                                findings.append(Finding(
                                    rule_id, rule_name, severity, category, legal_basis,
                                    _get_clause_no(pos, clauses), _get_context(text, pos, 25),
                                    msg, sugg, pos
                                ))

            elif rtype == 'keyword':
                patterns = [re.compile(p) for p in r.get('patterns', [])]
                for p in patterns:
                    m = p.search(text)
                    if m:
                        pos = m.start()
                        findings.append(Finding(
                            rule_id, rule_name, severity, category, legal_basis,
                            _get_clause_no(pos, clauses), _get_context(text, pos, 25),
                            msg_tmpl, sugg_tmpl, pos
                        ))
                        break  # Only report once per keyword rule

            elif rtype == 'jurisdiction':
                pattern = re.compile(
                    r'(?:由|提交|向|诉至|移送)\s*([^\s，。；、,]{2,22}?)\s*(?:人民法院|中级法院|法院|仲裁委员会|仲裁委)')
                # 中性管辖约定（原告/被告住所地等）对双方对等、不构成"异地"风险，跳过不报
                # （真实-02 盲测 #5 误报改进项：'由原告住所地人民法院管辖'曾被判为异地）
                neutral = re.compile(r'(原告|被告|起诉|被诉|各自|双方)方?(住所地|所在地)')
                our_city = meta.get('our_city', '')

                for m in pattern.finditer(text):
                    loc = m.group(1)
                    if our_city not in loc and not neutral.search(loc):
                        pos = m.start()
                        msg = msg_tmpl.format(loc=loc, our_city=our_city)
                        sugg = sugg_tmpl.format(loc=loc, our_city=our_city)
                        findings.append(Finding(
                            rule_id, rule_name, severity, category, legal_basis,
                            _get_clause_no(pos, clauses), _get_context(text, pos, 25),
                            msg, sugg, pos
                        ))
                        break

            elif rtype == 'ip_check':
                pattern = re.compile(r'知识产权[^。；\n]{0,30}?归\s*(甲方|乙方|丙方|对方|双方|各方|各自)')
                our_side = meta.get('our_side', '')

                for m in pattern.finditer(text):
                    owner = m.group(1)
                    if owner not in ('双方', '各方', '各自') and owner != our_side:
                        pos = m.start()
                        msg = msg_tmpl.format(owner=owner, our_side=our_side)
                        sugg = sugg_tmpl.format(owner=owner, our_side=our_side)
                        findings.append(Finding(
                            rule_id, rule_name, severity, category, legal_basis,
                            _get_clause_no(pos, clauses), _get_context(text, pos, 25),
                            msg, sugg, pos
                        ))
                        break

            elif rtype == 'blank':
                pattern = re.compile(r'_{3,}|＿{2,}|【\s*】|（\s*）|\(\s*\)')
                matches = list(pattern.finditer(text))
                if matches:
                    pos = matches[0].start()
                    count = len(matches)
                    msg = msg_tmpl.format(val=count)
                    sugg = sugg_tmpl.format(val=count)
                    findings.append(Finding(
                        rule_id, rule_name, severity, category, legal_basis,
                        _get_clause_no(pos, clauses), _get_context(text, pos, 25),
                        msg, sugg, pos
                    ))

            elif rtype == 'amount_mismatch':
                pat_upper = re.compile(r'[人民币RMB]{0,3}\s*([壹贰叁肆伍陆柒捌玖拾佰仟万亿零]{2,})\s*[元圆]')
                pat_lower1 = re.compile(r'[¥￥]\s*([0-9][0-9,，]*(?:\.[0-9]+)?)')
                pat_lower2 = re.compile(r'([0-9][0-9,，]*(?:\.[0-9]+)?)\s*(万)?\s*[元圆]')

                upper_vals = set()
                for m in pat_upper.finditer(text):
                    val = _cn_to_num(m.group(1))
                    if val is not None:
                        upper_vals.add(float(val))

                lower_vals = set()
                for m in pat_lower1.finditer(text):
                    val_str = m.group(1).replace(',', '').replace('，', '')
                    try:
                        lower_vals.add(float(val_str))
                    except:
                        pass

                for m in pat_lower2.finditer(text):
                    val_str = m.group(1).replace(',', '').replace('，', '')
                    is_wan = bool(m.group(2))
                    try:
                        val = float(val_str)
                        if is_wan: val *= 10000
                        lower_vals.add(val)
                    except:
                        pass

                if upper_vals and lower_vals and not (upper_vals & lower_vals):
                    upper_list = [str(int(v)) if v.is_integer() else str(v) for v in sorted(upper_vals)]
                    lower_list = [str(int(v)) if v.is_integer() else str(v) for v in sorted(lower_vals)]
                    msg = msg_tmpl.format(upper='/'.join(upper_list), lower='/'.join(lower_list))
                    sugg = sugg_tmpl.format(upper='/'.join(upper_list), lower='/'.join(lower_list))

                    pos = next(pat_upper.finditer(text)).start() if pat_upper.search(text) else -1
                    findings.append(Finding(
                        rule_id, rule_name, severity, category, legal_basis,
                        _get_clause_no(pos, clauses), _get_context(text, max(0, pos), 25),
                        msg, sugg, pos
                    ))

            elif rtype == 'missing':
                keywords = r.get('keywords', [])
                found = False
                for kw in keywords:
                    if kw in text:
                        found = True
                        break
                if not found:
                    findings.append(Finding(
                        rule_id, rule_name, severity, category, legal_basis,
                        '全篇', '',
                        msg_tmpl, sugg_tmpl, -1
                    ))

        except Exception as e:
            # 单条规则抛异常不得中断整体，记录日志或者忽略
            continue

    # T48 / T61：执行模式 A 关键词规则与模式 C 数值阈值规则（支持显式传参或置于 config['custom_rules']）
    effective_custom_rules = (
        custom_rules
        if custom_rules is not None
        else (config.get('custom_rules') if isinstance(config, dict) else None)
    )
    if effective_custom_rules:
        findings.extend(_apply_custom_rules(text, clauses, effective_custom_rules, disabled_set))

    # 排序：severity (high<0, medium<1, low<2) -> pos 升序
    findings.sort(key=lambda x: (SEVERITY_RANK.get(x.severity, 3), x.pos))
    return findings