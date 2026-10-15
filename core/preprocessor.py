# -*- coding: utf-8 -*-
"""T14 · 非标语料清洗器：上市公司公告头尾剥离 + 可选 OCR 兜底。

模块定位（V2.0 深度文档工程层，HANDOVER_V2.md 第二节 ② 层）：
    解决 V1.0 真实盲测中的两个已知问题——
    1. 盲测 #11/#58 误报：上市公司公告附件合同（巨潮资讯网 PDF）混入公告头尾
       非合同正文文字（证券代码头、董事会决议说明、保荐核查意见尾等），导致
       AI 语义层把"风险提示"等公告套话当成合同条款审查产生误报；
    2. 第 1 份政府采购合同为扫描件，解析后文本量过小被 orchestrator 防护拦截
       退出，缺乏可选的轻量级 OCR 兜底提取通道。

    本模块在 PARSE 之前/之后对文本做净化，T18 起由 orchestrator 以
    preprocess=True 接线（V1.0 默认不经过本模块，行为零变化）。

设计红线（最高优先级约束）：
    ★ 零误伤：标准合同（无公告特征且无需 OCR）必须原样返回，一个字符都不能动。
      宁可漏剥离，不可误剥离——误剥离会砍掉合同正文导致漏审，是本模块唯一
      不可接受的失败模式。
    ★ 纯函数：不落盘、不 print、不依赖全局状态；同输入必同输出。
    ★ 依赖白名单：不得引入 requirements.txt 之外的第三方库（OCR 以可插拔
      钩子形式预留，默认无 OCR 后端时优雅降级，见下）。
"""
import re

# OCR 触发的正文最小有效字符阈值（去除空白后不足此长度视为空/扫描件）
_MIN_TEXT_CHARS = 50

# 头部扫描窗口上限（前 4000 字符内寻找公告头与合同正文起点）
_HEAD_SCAN_WINDOW = 4000

# 尾部扫描窗口上限（后 4000 字符内寻找合同签署栏/结尾与公告尾起点）
_TAIL_SCAN_WINDOW = 4000

# 公告头部特征正则组（每项为 (pattern, weight)，累计权重 >= 2 判定存在公告头）
_ANNOUNCEMENT_HEAD_PATTERNS = [
    (re.compile(r'证券代码[：:\s]*\d{6}'), 2),
    (re.compile(r'股票代码[：:\s]*\d{6}'), 2),
    (re.compile(r'证券简称[：:\s]*\S+'), 1),
    (re.compile(r'公告编号[：:\s]*[\w\-—]+'), 2),
    (re.compile(r'本公司及董事会全体成员保证信息披露的内容真实、准确、完整'), 2),
    (re.compile(r'本公司及董事会全体成员保证公告内容真实、准确和完整'), 2),
    (re.compile(r'关于[^\n]{2,45}(?:签署|签订|日常关联交易|重大合同|战略合作)[^\n]{0,25}的公告'), 2),
    (re.compile(r'第[一二三四五六七八九十\d]+届董事会第[一二三四五六七八九十\d]+次(?:临时)?会议'), 1),
    (re.compile(r'重要内容提示[：:]|特别风险提示[：:]'), 1),
]

# 公告尾部特征正则组（每项为 (pattern, weight)，累计权重 >= 2 判定存在公告尾）
_ANNOUNCEMENT_TAIL_PATTERNS = [
    (re.compile(r'特此公告[。！!．.]?'), 1),
    (re.compile(r'备查文件(?:目录|清单)?[：:\n]'), 2),
    (re.compile(r'保荐(?:机构|人)[^\n]{0,30}核查意见'), 2),
    (re.compile(r'独立董事(?:专门会议)?[^\n]{0,20}(?:独立|审核)意见'), 2),
    (re.compile(r'[^\n]{2,25}股份有限公司\s*董事会'), 2),
    (re.compile(r'上海证券交易所网站|深圳证券交易所网站|巨潮资讯网'), 1),
]

# 合同正文起点锚点行（按行扫描：识别真正进入合同标题或甲乙方定义的边界行）
_CONTRACT_TITLE_LINE_RE = re.compile(
    r'^\s*(?:附件[一二三四五六七八九十\d]*[：:\s]*)?'
    r'(?:《[^》\n]{2,35}(?:合同|协议|协议书|合同书)》|'
    r'[\u4e00-\u9fa5A-Za-z0-9（）()\-—]{2,35}(?:合同|协议|协议书|合同书))\s*$'
)
_CONTRACT_NUMBER_LINE_RE = re.compile(
    r'^\s*(?:合同|协议)编号[：:\s]*[\w\-—()（）]+'
)
_CONTRACT_PARTY_LINE_RE = re.compile(
    r'^\s*(?:甲方|乙方|发包人|承包人|委托方|受托方|采购方|供应方|买方|卖方|出租方|承租方|披露方|接收方)'
    r'(?:（[^）\n]{1,15}）|\([^)\n]{1,15}\))?\s*[：:]'
)
_CONTRACT_FIRST_CLAUSE_LINE_RE = re.compile(
    r'^\s*第[一1][条章节][\s :：、.]'
)

# 公告尾部截断块起点行（必须在合同正文/签署区之后出现）
_TAIL_CUT_LINE_PATTERNS = [
    re.compile(r'^\s*[一二三四五六七八九十\d]+[、.．]\s*备查文件'),
    re.compile(r'^\s*备查文件(?:目录|清单)?\s*[：:]?\s*$'),
    re.compile(r'^\s*[一二三四五六七八九十\d]*[、.．]?\s*保荐(?:机构|人)[^\n]{0,25}核查意见'),
    re.compile(r'^\s*独立董事[^\n]{0,20}(?:独立|审核)意见'),
    re.compile(r'^\s*特此公告[。！!．.]?\s*$'),
]


def _try_ocr(ocr_image_path: str = None) -> str:
    """可插拔轻量级 OCR 兜底钩子（模块私有函数）。

    默认未挂载 OCR 引擎时明确抛出 RuntimeError，绝不静默返回空字符串；
    测试或生产环境可通过 monkeypatch 或挂载本地 RapidOCR 实现替换此钩子。
    """
    raise RuntimeError(
        f"扫描件或空文本无法直接解析，且当前环境未配置 OCR 服务"
        f"（ocr_image_path={ocr_image_path!r}）。请挂载本地 OCR 插件或上传可复制文本版合同。"
    )


def _score_patterns(segment: str, patterns: list) -> int:
    """计算文本片段命中的特征权重总和。"""
    score = 0
    for regex, weight in patterns:
        if regex.search(segment):
            score += weight
    return score


def _find_head_cut_index(text: str) -> int:
    """在确认存在公告头特征的前提下，从头扫描定位合同正文起点字符偏移量。

    若未找到安全可靠的合同正文锚点，为保证"宁可漏剥离、绝不误剥离"，返回 0。
    """
    head_score = _score_patterns(text[:_HEAD_SCAN_WINDOW], _ANNOUNCEMENT_HEAD_PATTERNS)
    if head_score < 2:
        return 0

    lines = text.splitlines(keepends=True)
    offset = 0
    seen_announcement_marker = False
    marker_re = re.compile(
        r'证券代码|股票代码|公告编号|董事会|监事会|重要内容提示|特别风险提示|关于.+的公告|信息披露'
    )

    for idx, line in enumerate(lines):
        if offset > _HEAD_SCAN_WINDOW:
            break
        stripped = line.strip()
        if marker_re.search(stripped):
            seen_announcement_marker = True

        if seen_announcement_marker and stripped:
            # 1. 命中合同编号行或甲乙方首部定义行 -> 确认为合同正文起点
            if _CONTRACT_NUMBER_LINE_RE.match(stripped) or _CONTRACT_PARTY_LINE_RE.match(stripped):
                # 向上回看最多 3 行（跳过空行），若紧邻独立合同标题行则把标题行一并保留进正文
                back_offset = offset
                for prev_i in range(idx - 1, max(-1, idx - 4), -1):
                    prev_line = lines[prev_i].strip()
                    if not prev_line:
                        back_offset -= len(lines[prev_i])
                        continue
                    if (
                        _CONTRACT_TITLE_LINE_RE.match(prev_line)
                        and '公告' not in prev_line
                        and '决议' not in prev_line
                    ):
                        back_offset -= len(lines[prev_i])
                    break
                return max(0, back_offset)

            # 2. 命中独立合同标题行（不含"公告/决议"），且后续 10 行内出现甲方/乙方/第一条
            if (
                _CONTRACT_TITLE_LINE_RE.match(stripped)
                and '公告' not in stripped
                and '决议' not in stripped
            ):
                lookahead = ''.join(lines[idx + 1: idx + 12])
                if (
                    _CONTRACT_PARTY_LINE_RE.search(lookahead)
                    or _CONTRACT_FIRST_CLAUSE_LINE_RE.search(lookahead)
                    or '甲方' in lookahead
                    or '第一条' in lookahead
                ):
                    return offset

            # 3. 命中"第一条"且前面未找到甲乙方行
            if _CONTRACT_FIRST_CLAUSE_LINE_RE.match(stripped):
                return offset

        offset += len(line)

    return 0


def _find_tail_cut_index(text: str, start_from: int, has_announcement_head: bool) -> int:
    """在文本尾部寻找公告尾起点字符偏移量（返回保留正文的结束下标，默认 len(text)）。

    要求尾部强特征命中（tail_score >= 2），或者已有公告头（has_announcement_head=True）
    且尾部命中明确公告落款/备查/核查特征。单一弱特征（如孤立的"特此公告"）绝不触发剥离。
    """
    n = len(text)
    tail_start = max(start_from, n - _TAIL_SCAN_WINDOW)
    tail_segment = text[tail_start:]
    tail_score = _score_patterns(tail_segment, _ANNOUNCEMENT_TAIL_PATTERNS)

    # 判定门槛：尾部独立得分 >= 2，或（头部已确认是公告 且 尾部得分 >= 2）
    if tail_score < 2:
        return n

    lines = tail_segment.splitlines(keepends=True)
    rel_offset = 0
    for idx, line in enumerate(lines):
        abs_pos = tail_start + rel_offset
        # 绝不切入合同正文前半段（至少保留 start_from 之后 40 个有效字符）
        if abs_pos <= start_from + 40:
            rel_offset += len(line)
            continue

        stripped = line.strip()
        for pat in _TAIL_CUT_LINE_PATTERNS:
            if pat.match(stripped):
                # 二次校验：从该行往后的剩余尾部必须包含至少 2 项公告尾要素（或 1 项权重>=2 的要素）
                rest_tail = tail_segment[rel_offset:]
                if _score_patterns(rest_tail, _ANNOUNCEMENT_TAIL_PATTERNS) >= 2 or (
                    has_announcement_head and _score_patterns(rest_tail, _ANNOUNCEMENT_TAIL_PATTERNS) >= 1
                ):
                    return abs_pos
        rel_offset += len(line)

    return n


def strip_announcement_noise(text: str, enable_ocr: bool = False,
                             ocr_image_path: str = None) -> tuple[str, dict]:
    """剥离上市公司公告类 PDF 头尾的非合同正文噪音，并在文本为空/过短且
    enable_ocr=True 时调用轻量级 OCR 兜底提取文本。

    参数:
        text: 待清洗的合同全文（通常来自 parser.parse_document 的 ParsedDoc.text）。
        enable_ocr: 是否启用 OCR 兜底，默认 False（关闭，行为与不清洗一致）。
        ocr_image_path: 可选的扫描件图像路径，供 OCR 后端读取；None 表示无图像可用。

    返回:
        (cleaned_text, meta_info) 二元组，meta_info 含四个键:
            'stripped_head_chars': int  —— 从头部剥离的字符数
            'stripped_tail_chars': int  —— 从尾部剥离的字符数
            'is_announcement': bool     —— 是否判定为公告类文档（命中足够多的公告特征）
            'ocr_used': bool            —— 本次调用是否实际启用了 OCR 提取

    规格细则:
        1. 【零误伤判据】若输入为标准合同（无公告特征且无需 OCR），必须原样返回
           (text, {'stripped_head_chars': 0, 'stripped_tail_chars': 0,
                   'is_announcement': False, 'ocr_used': False})——一个字符都不能改。
           单一弱特征（如正文末尾恰好出现"特此公告"字样）不得触发剥离。
        2. 【公告判定】is_announcement=True 需要"充分证据"：头部与/或尾部命中
           上市公司公告的典型特征组合（如 6 位证券代码 + 公司简称 + "公告"标题、
           "董事会决议"、"保荐机构核查意见"、"备查文件"等），而非单一关键词。
        3. 【头部剥离】从文本开头向后扫描，跳过公告头（证券代码行、公告标题、
           董事会/监事会决议说明、"重要提示"段等），定位到合同正文起点锚点
           （如合同标题行、"甲方："、"乙方："、首部定义段）为止；
           stripped_head_chars = 剥离掉的头部字符长度。
        4. 【尾部剥离】从合同签署栏/正文结束点向后，剥离公告尾（"特此公告"、
           备查文件清单、保荐机构核查意见、公司地址与公告日期块等）；
           stripped_tail_chars = 剥离掉的尾部字符长度。
        5. 【计数一致性】cleaned_text 长度 + stripped_head_chars +
           stripped_tail_chars 应等于 len(text)（OCR 启用时以 OCR 输出为
           cleaned_text，此条不适用），且剥离只发生在首尾两段、绝不切入正文。
        6. 【OCR 兜底】仅当 enable_ocr=True 且 text 为空/过短（低于正文阈值）
           时触发；OCR 后端以可插拔钩子实现（模块私有函数 _try_ocr），默认
           未挂载任何 OCR 引擎时必须优雅降级——抛出带明确人话提示的
           RuntimeError（说明"未配置 OCR 服务"），绝不静默返回空文本；
           OCR 成功提取时 ocr_used=True，提取文本作为 cleaned_text 返回
           （此时头尾剥离不再执行，stripped_*_chars 均为 0）。
        7. 【异常约定】库模块只抛不打印；text 非 str 或为 None 抛
           TypeError/ValueError；其余内部异常向上传播，不吞。

    验收锚点（对应 tests/test_preprocessor.py，≥8 用例）:
        - 标准合同（含 V1.0 样本合同全文）零误伤原样返回；
        - 构造的"公告头+合同正文+公告尾"样本：头尾剥离、正文逐字保留、计数对账；
        - is_announcement 判定：公告类 True、普通合同 False；
        - 弱特征（仅"特此公告"一处）不误伤；
        - OCR 关闭时空文本原样返回；OCR 开启但无后端时明确抛错不静默。
    """
    if text is None or not isinstance(text, str):
        raise TypeError("text 必须为 str 类型且不能为 None")

    # 1. 检查是否需要触发 OCR 兜底（仅当 enable_ocr=True 且有效非空白字符少于阈值）
    effective_len = len(re.sub(r'\s+', '', text))
    if effective_len < _MIN_TEXT_CHARS:
        if enable_ocr:
            ocr_text = _try_ocr(ocr_image_path)
            if not ocr_text or not ocr_text.strip():
                raise RuntimeError("OCR 服务未返回有效文本内容")
            return ocr_text, {
                'stripped_head_chars': 0,
                'stripped_tail_chars': 0,
                'is_announcement': False,
                'ocr_used': True,
            }
        return text, {
            'stripped_head_chars': 0,
            'stripped_tail_chars': 0,
            'is_announcement': False,
            'ocr_used': False,
        }

    # 2. 定位公告头与公告尾切分点
    head_cut = _find_head_cut_index(text)
    has_ann_head = head_cut > 0
    tail_cut = _find_tail_cut_index(text, start_from=head_cut, has_announcement_head=has_ann_head)

    # 防御性边界保护：若切分后剩余正文过短，放弃剥离以确保零误伤
    if tail_cut <= head_cut or len(text[head_cut:tail_cut].strip()) < _MIN_TEXT_CHARS:
        return text, {
            'stripped_head_chars': 0,
            'stripped_tail_chars': 0,
            'is_announcement': False,
            'ocr_used': False,
        }

    stripped_head = head_cut
    stripped_tail = len(text) - tail_cut
    is_ann = (stripped_head > 0) or (stripped_tail > 0)

    if not is_ann:
        return text, {
            'stripped_head_chars': 0,
            'stripped_tail_chars': 0,
            'is_announcement': False,
            'ocr_used': False,
        }

    cleaned = text[head_cut:tail_cut]
    return cleaned, {
        'stripped_head_chars': stripped_head,
        'stripped_tail_chars': stripped_tail,
        'is_announcement': True,
        'ocr_used': False,
    }