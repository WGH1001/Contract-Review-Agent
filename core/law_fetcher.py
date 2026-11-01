# -*- coding: utf-8 -*-
"""T64 · 权威法规白名单同步、确定性正则切条与官方文档降级解析模块（纯确定性实现，0 Token）。

设计铁律：
1. 法源范围由 config/law_whitelist.yaml 人工白名单锁定，绝不抓取白名单外内容；
2. 条文切分采用确定性正则（split_law_articles），全程零大模型调用，杜绝任何生成式幻觉；
3. 在线检索与详情抓取采用“接口可配置 + 请求构造/重试/UA/响应解析各自独立函数 + 失败显式报错不静默”架构，
   检测到 flk.npc.gov.cn 返回前端 SPA HTML 时立即抛出清晰的 LawFetchError；
4. 完整支持离线降级通道：支持直接解析官方 .docx / .pdf / .txt / .json 文件并切条比对入库。
"""
from datetime import datetime
import io
import json
import os
from pathlib import Path
import re
import time
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import yaml

from core import parser as doc_parser
from core.quote_verifier import normalize_zh
from core.statute_verifier import canonical_law_name

ROOT_DIR = Path(__file__).resolve().parents[1]
WHITELIST_PATH = ROOT_DIR / 'config' / 'law_whitelist.yaml'

DEFAULT_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/128.0.0.0 Safari/537.36'
)

# 编 / 分编 / 章 / 节 / 目录 / 纯页码行过滤正则
_DIVISION_LINE_RE = re.compile(
    r'^(?:第[一二三四五六七八九十百零]+(?:编|分编|章|节)(?:[\s\u3000：:]|$)|目[\s\u3000]*录$)'
)
_PAGE_NUMBER_LINE_RE = re.compile(r'^(?:-\s*\d+\s*-|\d+|第\s*\d+\s*页)$')

# 条文起始行正则：匹配“第X条 正文”或独立一行的“第X条”
_ARTICLE_START_RE = re.compile(
    r'^(第[一二三四五六七八九十百千零两]+条)(?:[\s\u3000：:]+(.*)|$)'
)
# 紧凑无空格条文头（排除折行到行首的内部引用如“第一百四十二条第一款”、“第五百八十五条规定的”）
_ARTICLE_TIGHT_RE = re.compile(
    r'^(第[一二三四五六七八九十百千零两]+条)'
    r'(?!(?:第[一二三四五六七八九十百千零两0-9]+[款项]|的|之|规定|所列|第))'
    r'(.+)$'
)

# 确定性法务高频词表（用于新增条文在无人工关键词时的 0 Token 自动标签提取）
_LEGAL_KEYWORDS_POOL = (
    '违约金', '定金', '不可抗力', '格式条款', '合同无效', '法定解除', '约定解除',
    '赔偿损失', '连带责任', '保证责任', '抵押权', '质权', '留置权', '优先受偿权',
    '不安抗辩权', '同时履行', '先履行', '情势变更', '债权转让', '债务转移', '诉讼时效',
    '缔约过失', '商业秘密', '保密义务', '知识产权', '技术秘密', '专利权', '委托开发',
    '合作开发', '检验期限', '质量瑕疵', '风险转移', '分期付款', '租赁期限', '转租',
    '承揽合同', '任意解除', '善意取得', '显失公平', '公序良俗', '诚实守信', '公平原则',
    '迟延履行', '预期违约', '减损义务', '表见代理', '无权代理', '留置', '担保',
)


class LawFetchError(RuntimeError):
    """权威法规源在线检索、下载或响应解析失败时抛出的显式异常（绝不静默吞错）。"""


def load_fetcher_config(whitelist_path: Optional[Path] = None) -> dict:
    """加载权威法规源请求配置（支持环境变量覆盖 search_url / detail_url / timeout）。"""
    path = Path(whitelist_path) if whitelist_path is not None else WHITELIST_PATH
    cfg = {
        'name': '国家法律法规数据库',
        'search_url': 'https://flk.npc.gov.cn/api/',
        'detail_url': 'https://flk.npc.gov.cn/api/detail',
        'download_base_url': 'https://wb.flk.npc.gov.cn',
        'timeout_sec': 10.0,
        'max_retries': 2,
        'user_agent': DEFAULT_USER_AGENT,
    }
    if path.is_file():
        try:
            raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            src = raw.get('source') or {}
            if isinstance(src, dict):
                for k in cfg:
                    if src.get(k) is not None:
                        cfg[k] = src[k]
        except Exception:
            pass

    if os.environ.get('LAW_SYNC_SEARCH_URL'):
        cfg['search_url'] = os.environ['LAW_SYNC_SEARCH_URL'].strip()
    if os.environ.get('LAW_SYNC_DETAIL_URL'):
        cfg['detail_url'] = os.environ['LAW_SYNC_DETAIL_URL'].strip()
    if os.environ.get('LAW_SYNC_TIMEOUT_SEC'):
        try:
            cfg['timeout_sec'] = float(os.environ['LAW_SYNC_TIMEOUT_SEC'])
        except ValueError:
            pass
    return cfg


def load_law_whitelist(
    whitelist_path: Optional[Path] = None,
    only_enabled: bool = True,
) -> list[dict]:
    """从 config/law_whitelist.yaml 读取法规白名单列表。"""
    path = Path(whitelist_path) if whitelist_path is not None else WHITELIST_PATH
    if not path.is_file():
        raise LawFetchError(f"法规白名单配置文件不存在：{path}")

    try:
        raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception as exc:
        raise LawFetchError(f"解析法规白名单配置文件失败：{exc}") from exc

    laws = raw.get('laws') if isinstance(raw, dict) else None
    if not isinstance(laws, list):
        raise LawFetchError(f"法规白名单配置缺少有效的 laws 列表：{path}")

    result: list[dict] = []
    for item in laws:
        if not isinstance(item, dict):
            continue
        law_name = canonical_law_name(str(item.get('law') or ''))
        if not law_name:
            continue
        enabled = bool(item.get('enabled', True))
        if only_enabled and not enabled:
            continue
        slug = str(item.get('slug') or '').strip()
        official_file = str(item.get('official_file') or '').strip()
        if not official_file and slug:
            official_file = f"{slug}.json"
        query = str(item.get('query') or law_name.strip('《》')).strip()
        result.append({
            'slug': slug or 'custom-law',
            'law': law_name,
            'query': query,
            'official_file': official_file or 'custom-law.json',
            'category': str(item.get('category') or '商事法规').strip(),
            'enabled': enabled,
        })
    return result


def build_user_agent(custom_ua: Optional[str] = None) -> str:
    """独立 UA 构造函数，便于本地探测时调整请求头。"""
    if custom_ua and str(custom_ua).strip():
        return str(custom_ua).strip()
    return DEFAULT_USER_AGENT


def build_search_request(query: str, config: Optional[dict] = None) -> dict:
    """独立构造法规检索请求描述字典（method / url / headers / params）。"""
    cfg = config or load_fetcher_config()
    q_clean = (query or '').strip()
    if not q_clean:
        raise ValueError("法规检索词（query）不能为空")

    params = {
        'searchType': 'title;vague',
        'sortTr': 'f_bbrq_s;desc',
        'gbrqStart': '',
        'gbrqEnd': '',
        'sxrqStart': '',
        'sxrqEnd': '',
        'sort': 'true',
        'page': '1',
        'size': '10',
        'kw': q_clean,
    }
    base_url = str(cfg.get('search_url') or 'https://flk.npc.gov.cn/api/').strip()
    sep = '&' if '?' in base_url else '?'
    full_url = f"{base_url}{sep}{urlencode(params)}"
    headers = {
        'User-Agent': build_user_agent(cfg.get('user_agent')),
        'Accept': 'application/json, text/plain, */*',
        'Referer': 'https://flk.npc.gov.cn/',
    }
    return {
        'method': 'GET',
        'url': full_url,
        'headers': headers,
        'params': params,
        'body': None,
    }


def build_detail_request(law_id: str, config: Optional[dict] = None) -> dict:
    """独立构造法规正文详情/附件元数据请求描述字典。"""
    cfg = config or load_fetcher_config()
    id_clean = (law_id or '').strip()
    if not id_clean:
        raise ValueError("法规详情 ID（law_id）不能为空")

    detail_url = str(cfg.get('detail_url') or 'https://flk.npc.gov.cn/api/detail').strip()
    body_bytes = urlencode({'id': id_clean}).encode('utf-8')
    headers = {
        'User-Agent': build_user_agent(cfg.get('user_agent')),
        'Accept': 'application/json, text/plain, */*',
        'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        'Referer': 'https://flk.npc.gov.cn/',
    }
    return {
        'method': 'POST',
        'url': detail_url,
        'headers': headers,
        'params': {'id': id_clean},
        'body': body_bytes,
    }


def request_with_retry(
    req_spec: dict,
    max_retries: int = 2,
    timeout: float = 10.0,
    http_sender: Optional[Callable] = None,
) -> tuple[int, dict, bytes]:
    """独立 HTTP 发送与重试函数（支持注入 http_sender 供单测与本地探测替换）。

    返回 (status_code, headers_dict, raw_bytes)；失败显式抛出 LawFetchError。
    """
    method = str(req_spec.get('method') or 'GET').upper()
    url = str(req_spec.get('url') or '').strip()
    headers = dict(req_spec.get('headers') or {})
    body = req_spec.get('body')

    if not url:
        raise LawFetchError("请求 URL 不能为空")

    last_err: Optional[Exception] = None
    attempts = max(1, int(max_retries) + 1)

    for attempt in range(attempts):
        try:
            if callable(http_sender):
                status, resp_headers, raw_bytes = http_sender(
                    req_spec, timeout=timeout
                )
            else:
                req_obj = Request(url=url, data=body, headers=headers, method=method)
                with urlopen(req_obj, timeout=float(timeout)) as resp:
                    status = int(getattr(resp, 'status', 200))
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    raw_bytes = resp.read()

            if status >= 400:
                raise LawFetchError(f"上游接口返回 HTTP {status}（URL: {url}）")
            return status, resp_headers, raw_bytes
        except HTTPError as he:
            last_err = LawFetchError(f"上游接口 HTTP 错误 {he.code}: {he.reason}（URL: {url}）")
        except URLError as ue:
            last_err = LawFetchError(f"网络连接失败: {ue.reason}（URL: {url}）")
        except LawFetchError as lfe:
            last_err = lfe
        except Exception as exc:
            last_err = LawFetchError(f"请求异常: {exc}（URL: {url}）")

        if attempt < attempts - 1:
            time.sleep(0.2 * (attempt + 1))

    raise last_err or LawFetchError(f"请求重试耗尽（URL: {url}）")


def _detect_spa_html_payload(raw_text: str, content_type: str = '') -> bool:
    """检测上游响应是否为前端 SPA 的 HTML 壳页面（如 flk.npc.gov.cn 改版后返回 index.html）。"""
    ct_lower = (content_type or '').lower()
    if 'text/html' in ct_lower:
        return True
    head = (raw_text or '').lstrip()[:300].lower()
    if head.startswith('<!doctype html') or head.startswith('<html') or '<div id="app"' in head:
        return True
    return False


def parse_search_response(
    raw_bytes: bytes,
    content_type: str = '',
    expected_law: str = '',
) -> dict:
    """独立解析检索响应：若返回 SPA HTML 或非 JSON 结构，显式抛出 LawFetchError。"""
    if not raw_bytes:
        raise LawFetchError("权威法规源检索响应为空")

    text = raw_bytes.decode('utf-8', errors='replace')
    if _detect_spa_html_payload(text, content_type):
        raise LawFetchError(
            "国家法律法规数据库（flk.npc.gov.cn）返回前端 SPA HTML 页面而非结构化 JSON 数据"
            "（旧版检索 API 已失效），请使用「离线底表包 / 官方文档导入」通道或更新接口配置"
        )

    try:
        data = json.loads(text)
    except Exception as exc:
        raise LawFetchError(f"检索响应非合法 JSON 格式：{exc}") from exc

    if not isinstance(data, dict):
        raise LawFetchError("检索响应 JSON 顶层不是对象")

    # 兼容直接返回含 articles 或 text 的自定义探测网关结构
    if isinstance(data.get('articles'), list) and data['articles']:
        return {
            'id': str(data.get('id') or 'direct'),
            'title': str(data.get('law') or data.get('title') or expected_law),
            'articles': data['articles'],
        }
    if isinstance(data.get('content'), str) and data['content'].strip():
        return {
            'id': str(data.get('id') or 'direct_text'),
            'title': str(data.get('law') or data.get('title') or expected_law),
            'content': data['content'],
        }

    result_block = data.get('result') or data
    rows = (
        result_block.get('data')
        if isinstance(result_block, dict)
        else (data.get('data') if isinstance(data.get('data'), list) else None)
    )
    if not isinstance(rows, list) or not rows:
        raise LawFetchError(f"未在权威法规源检索到匹配法规：{expected_law or '未知法规'}")

    expected_clean = (expected_law or '').strip('《》 \t\r\n')
    chosen = rows[0]
    for row in rows:
        if not isinstance(row, dict):
            continue
        r_title = str(row.get('title') or row.get('law') or '').strip('《》 \t\r\n')
        if expected_clean and r_title == expected_clean:
            chosen = row
            break

    if not isinstance(chosen, dict):
        raise LawFetchError("检索结果条目结构非法")

    law_id = str(chosen.get('id') or chosen.get('bbbs') or '').strip()
    if not law_id and not chosen.get('articles') and not chosen.get('content'):
        raise LawFetchError("检索结果缺少法规标识（id / bbbs）")

    return {
        'id': law_id,
        'title': str(chosen.get('title') or chosen.get('law') or expected_law),
        'articles': chosen.get('articles') if isinstance(chosen.get('articles'), list) else None,
        'content': chosen.get('content') if isinstance(chosen.get('content'), str) else None,
    }


def parse_detail_response(raw_bytes: bytes, content_type: str = '') -> dict:
    """独立解析法规详情响应：提取全文文本、结构化条文列表或 docx/pdf 下载路径。"""
    if not raw_bytes:
        raise LawFetchError("权威法规源详情响应为空")

    text = raw_bytes.decode('utf-8', errors='replace')
    if _detect_spa_html_payload(text, content_type):
        raise LawFetchError(
            "国家法律法规数据库详情端点返回 SPA HTML 页面而非 JSON 数据，请使用离线包或官方文档导入"
        )

    try:
        data = json.loads(text)
    except Exception as exc:
        raise LawFetchError(f"详情响应非合法 JSON 格式：{exc}") from exc

    if not isinstance(data, dict):
        raise LawFetchError("详情响应 JSON 顶层不是对象")

    if isinstance(data.get('articles'), list) and data['articles']:
        return {'articles': data['articles'], 'content': '', 'download_url': ''}
    if isinstance(data.get('content'), str) and data['content'].strip():
        return {'articles': None, 'content': data['content'], 'download_url': ''}

    res_body = data.get('result') or data.get('data') or {}
    if isinstance(res_body, dict):
        if isinstance(res_body.get('articles'), list) and res_body['articles']:
            return {'articles': res_body['articles'], 'content': '', 'download_url': ''}
        if isinstance(res_body.get('content'), str) and res_body['content'].strip():
            return {'articles': None, 'content': res_body['content'], 'download_url': ''}

        body_files = res_body.get('body') or res_body.get('files') or []
        if isinstance(body_files, list):
            for f_item in body_files:
                if not isinstance(f_item, dict):
                    continue
                path_str = str(f_item.get('path') or f_item.get('url') or '').strip()
                if path_str:
                    return {'articles': None, 'content': '', 'download_url': path_str}

    raise LawFetchError("详情响应中未找到有效法规正文或文档下载链接")


def split_law_articles(raw_text: str) -> list[dict]:
    """使用确定性正则将整部法律法规原文切分为 [{'article': '第X条', 'content': '...'}]（0 Token）。

    规则：
    1. 自动跳过“第X编 / 第X分编 / 第X章 / 第X节 / 目录 / 页码”行，绝不将其混入上一条法条末尾；
    2. 识别行首“第[一二三四五六七八九十百千零两]+条”，同时排除折行到行首的内部交叉引用
       （如“第一百四十二条第一款的规定”）；
    3. 同一条文跨多段（多款）时自动拼接为完整条文正文；若存在前言目录与正文重复条文号，保留正文较长的真实条文。
    """
    if not raw_text or not isinstance(raw_text, str):
        return []

    raw_items: list[tuple[str, list[str]]] = []
    current_art: Optional[str] = None
    current_buf: list[str] = []

    for raw_line in raw_text.splitlines():
        line = raw_line.strip().strip('\u3000').strip()
        if not line:
            continue
        if _PAGE_NUMBER_LINE_RE.match(line):
            continue
        if _DIVISION_LINE_RE.match(line):
            continue

        m = _ARTICLE_START_RE.match(line)
        if not m:
            m = _ARTICLE_TIGHT_RE.match(line)

        if m:
            art_no = m.group(1).strip()
            rest = (m.group(2) or '').strip().lstrip('\u3000').strip()
            if current_art is not None and current_buf:
                raw_items.append((current_art, current_buf))
            current_art = art_no
            current_buf = [rest] if rest else []
        else:
            if current_art is not None:
                current_buf.append(line)

    if current_art is not None and current_buf:
        raw_items.append((current_art, current_buf))

    merged_map: dict[str, str] = {}
    order_keys: list[str] = []
    for art_no, buf in raw_items:
        joined = ''.join(buf).strip()
        cleaned = re.sub(r'[ \t\r\n\u3000]+', '', joined)
        if len(cleaned) < 5:
            continue
        if art_no not in merged_map:
            order_keys.append(art_no)
            merged_map[art_no] = cleaned
        else:
            if len(cleaned) >= len(merged_map[art_no]):
                merged_map[art_no] = cleaned

    return [{'article': k, 'content': merged_map[k]} for k in order_keys]


def derive_article_title(article: str, content: str, existing_title: str = '') -> str:
    """确定性提取条文主旨简称（0 Token）：优先保留既有人工标题，否则截取首句核心短语。"""
    if existing_title and existing_title.strip():
        return existing_title.strip()[:64]
    cleaned = re.sub(r'[\s\u3000]+', '', content or '')
    if not cleaned:
        return f"{article}条文"
    first_clause = re.split(r'[，。；：、]', cleaned)[0]
    if 4 <= len(first_clause) <= 20:
        return first_clause
    return cleaned[:16]


def derive_article_keywords(
    content: str,
    title: str = '',
    existing_keywords: Optional[list] = None,
) -> list[str]:
    """确定性提取条文检索关键词（0 Token）：优先保留既有人工关键词，否则匹配法务高频词表。"""
    if existing_keywords:
        kws = [str(k).strip() for k in existing_keywords if str(k).strip()]
        if kws:
            return kws[:8]
    combined = f"{title or ''} {content or ''}"
    matched = [kw for kw in _LEGAL_KEYWORDS_POOL if kw in combined]
    if matched:
        return matched[:6]
    cleaned = re.sub(r'[\s\u3000]+', '', content or '')
    pieces = [p for p in re.split(r'[，。；：、（）]', cleaned) if 2 <= len(p) <= 8]
    return pieces[:4] if pieces else ['合同法条']


def parse_official_law_file(
    file_path: str | Path,
    law_name: Optional[str] = None,
) -> dict:
    """降级通道：解析官方 .docx / .pdf / .txt / .md / .json 法规文件并切条返回标准底表结构。

    返回: {"law": "《...》", "articles": [{"article": "第X条", "content": "..."}, ...]}
    """
    fpath = Path(file_path)
    if not fpath.is_file():
        raise LawFetchError(f"待导入的官方文件不存在：{fpath}")

    ext = fpath.suffix.lower()
    if ext == '.json':
        try:
            raw_obj = json.loads(fpath.read_text(encoding='utf-8'))
        except Exception as exc:
            raise LawFetchError(f"解析 JSON 法规文件失败：{exc}") from exc
        if isinstance(raw_obj, dict) and isinstance(raw_obj.get('articles'), list):
            detected_law = canonical_law_name(
                str(law_name or raw_obj.get('law') or fpath.stem)
            )
            valid_arts = [
                {
                    'article': str(a.get('article') or '').strip(),
                    'content': str(a.get('content') or '').strip(),
                    **(
                        {'title': str(a['title']).strip()}
                        if a.get('title')
                        else {}
                    ),
                    **(
                        {'keywords': list(a['keywords'])}
                        if isinstance(a.get('keywords'), list)
                        else {}
                    ),
                }
                for a in raw_obj['articles']
                if isinstance(a, dict)
                and str(a.get('article') or '').strip()
                and str(a.get('content') or '').strip()
            ]
            if not valid_arts:
                raise LawFetchError("JSON 法规文件中未包含有效的条文（articles）")
            return {'law': detected_law, 'articles': valid_arts}
        raise LawFetchError("JSON 文件结构不合法（须包含 law 与 articles 数组）")

    # .docx / .pdf / .txt / .md 走 core.parser.parse_document + split_law_articles
    try:
        parsed_doc = doc_parser.parse_document(str(fpath))
    except Exception as exc:
        raise LawFetchError(f"解析官方文档失败（{fpath.name}）：{exc}") from exc

    raw_text = (parsed_doc.text or '').strip()
    if not raw_text:
        raise LawFetchError(f"官方文档解析后文本为空：{fpath.name}")

    detected_law = canonical_law_name(law_name or '')
    if not detected_law:
        for line in raw_text.splitlines()[:10]:
            ln = line.strip().strip('\u3000').strip()
            if ln and ('法' in ln or '解释' in ln or '条例' in ln) and len(ln) <= 60:
                detected_law = canonical_law_name(ln)
                break
    if not detected_law:
        detected_law = canonical_law_name(fpath.stem)

    articles = split_law_articles(raw_text)
    if not articles:
        raise LawFetchError(f"未能从文档「{fpath.name}」中切分出符合『第X条』格式的法条")

    return {'law': detected_law, 'articles': articles}


def fetch_single_law(
    law_entry: dict,
    config: Optional[dict] = None,
    http_sender: Optional[Callable] = None,
) -> dict:
    """按白名单单条配置执行在线检索 -> 获取详情/下载正文 -> 正则切条。"""
    cfg = config or load_fetcher_config()
    law_name = canonical_law_name(str(law_entry.get('law') or ''))
    query = str(law_entry.get('query') or law_name.strip('《》')).strip()
    slug = str(law_entry.get('slug') or 'custom-law').strip()
    official_file = str(law_entry.get('official_file') or f"{slug}.json").strip()
    timeout = float(cfg.get('timeout_sec', 10.0))
    max_retries = int(cfg.get('max_retries', 2))

    search_spec = build_search_request(query, config=cfg)
    _, s_headers, s_bytes = request_with_retry(
        search_spec, max_retries=max_retries, timeout=timeout, http_sender=http_sender
    )
    s_info = parse_search_response(
        s_bytes,
        content_type=s_headers.get('content-type', ''),
        expected_law=law_name,
    )

    if isinstance(s_info.get('articles'), list) and s_info['articles']:
        articles = [
            {
                'article': str(a.get('article') or '').strip(),
                'content': str(a.get('content') or '').strip(),
            }
            for a in s_info['articles']
            if isinstance(a, dict)
            and str(a.get('article') or '').strip()
            and str(a.get('content') or '').strip()
        ]
        if not articles:
            raise LawFetchError(f"{law_name} 在线返回条文列表为空")
        return {
            'law': law_name,
            'slug': slug,
            'official_file': official_file,
            'articles': articles,
        }

    if isinstance(s_info.get('content'), str) and s_info['content'].strip():
        articles = split_law_articles(s_info['content'])
        if not articles:
            raise LawFetchError(f"{law_name} 正文切条结果为空")
        return {
            'law': law_name,
            'slug': slug,
            'official_file': official_file,
            'articles': articles,
        }

    detail_spec = build_detail_request(s_info['id'], config=cfg)
    _, d_headers, d_bytes = request_with_retry(
        detail_spec, max_retries=max_retries, timeout=timeout, http_sender=http_sender
    )
    d_info = parse_detail_response(
        d_bytes, content_type=d_headers.get('content-type', '')
    )

    if isinstance(d_info.get('articles'), list) and d_info['articles']:
        articles = [
            {
                'article': str(a.get('article') or '').strip(),
                'content': str(a.get('content') or '').strip(),
            }
            for a in d_info['articles']
            if isinstance(a, dict)
            and str(a.get('article') or '').strip()
            and str(a.get('content') or '').strip()
        ]
    elif d_info.get('content'):
        articles = split_law_articles(d_info['content'])
    elif d_info.get('download_url'):
        dl_path = str(d_info['download_url']).strip()
        if dl_path.startswith('http://') or dl_path.startswith('https://'):
            dl_url = dl_path
        else:
            dl_base = str(cfg.get('download_base_url') or 'https://wb.flk.npc.gov.cn').rstrip('/')
            dl_url = f"{dl_base}/{dl_path.lstrip('/')}"
        dl_spec = {
            'method': 'GET',
            'url': dl_url,
            'headers': {'User-Agent': build_user_agent(cfg.get('user_agent'))},
            'body': None,
        }
        _, _, file_bytes = request_with_retry(
            dl_spec, max_retries=max_retries, timeout=timeout, http_sender=http_sender
        )
        if dl_url.lower().endswith('.docx') or file_bytes[:2] == b'PK':
            import docx
            doc_obj = docx.Document(io.BytesIO(file_bytes))
            full_txt = '\n'.join(p.text for p in doc_obj.paragraphs if p.text)
            articles = split_law_articles(full_txt)
        else:
            articles = split_law_articles(file_bytes.decode('utf-8', errors='replace'))
    else:
        articles = []

    if not articles:
        raise LawFetchError(f"未能从上游切分出有效法条：{law_name}")

    return {
        'law': law_name,
        'slug': slug,
        'official_file': official_file,
        'articles': articles,
    }


def fetch_whitelist_laws(
    whitelist_path: Optional[Path] = None,
    laws_filter: Optional[list[str]] = None,
    http_sender: Optional[Callable] = None,
    single_fetcher: Optional[Callable] = None,
) -> dict:
    """遍历白名单启用法规执行抓取，汇总成功列表 fetched_laws 与失败列表 failed_laws。"""
    cfg = load_fetcher_config(whitelist_path)
    whitelist = load_law_whitelist(whitelist_path, only_enabled=True)

    if laws_filter:
        norm_filter = {canonical_law_name(x) for x in laws_filter if x and str(x).strip()}
        whitelist = [w for w in whitelist if w['law'] in norm_filter]

    fetcher_fn = single_fetcher if callable(single_fetcher) else fetch_single_law
    fetched_laws: list[dict] = []
    failed_laws: list[dict] = []

    for entry in whitelist:
        try:
            res = fetcher_fn(entry, config=cfg, http_sender=http_sender)
            if isinstance(res, dict) and res.get('articles'):
                fetched_laws.append({
                    'law': canonical_law_name(str(res.get('law') or entry['law'])),
                    'slug': str(res.get('slug') or entry.get('slug') or 'custom-law'),
                    'official_file': str(
                        res.get('official_file')
                        or entry.get('official_file')
                        or f"{entry.get('slug', 'custom-law')}.json"
                    ),
                    'articles': list(res['articles']),
                })
            else:
                failed_laws.append({
                    'law': entry['law'],
                    'query': entry.get('query', ''),
                    'error': '上游未返回任何有效条文数据',
                })
        except Exception as exc:
            failed_laws.append({
                'law': entry['law'],
                'query': entry.get('query', ''),
                'error': str(exc),
            })

    return {
        'fetched_laws': fetched_laws,
        'failed_laws': failed_laws,
    }


def diff_and_merge_law_articles(
    existing_statutes: list[dict],
    incoming_laws: list[dict],
    now_str: Optional[str] = None,
) -> dict:
    """确定性比对并合并法条（按 law + article 匹配，正文经 normalize_zh 比对）：

    - 新增条文：自动补齐 created_at / updated_at / title / keywords 并入库，记入 added_items；
    - 修订条文（normalize_zh 不一致）：覆盖 content、刷新 updated_at、保留 created_at，
      并在 updated_items 中完整记录 old_content 与 new_content 修订痕迹；
    - 无变化条文：保持原样不刷时间戳，计入 unchanged_count。
    """
    now = now_str or datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    merged: list[dict] = [dict(row) for row in (existing_statutes or []) if isinstance(row, dict)]

    index_map: dict[tuple[str, str], int] = {}
    for idx, row in enumerate(merged):
        law_k = canonical_law_name(str(row.get('law') or ''))
        art_k = str(row.get('article') or '').strip()
        if law_k and art_k:
            index_map[(law_k, art_k)] = idx

    added_items: list[dict] = []
    updated_items: list[dict] = []
    unchanged_count = 0

    for law_pack in (incoming_laws or []):
        if not isinstance(law_pack, dict):
            continue
        law_canon = canonical_law_name(str(law_pack.get('law') or ''))
        if not law_canon:
            continue

        for art_item in (law_pack.get('articles') or []):
            if not isinstance(art_item, dict):
                continue
            art_no = str(art_item.get('article') or '').strip()
            new_cnt = str(art_item.get('content') or '').strip()
            if not art_no or not new_cnt:
                continue

            key = (law_canon, art_no)
            inc_title = str(art_item.get('title') or '').strip()
            inc_kws = art_item.get('keywords') if isinstance(art_item.get('keywords'), list) else None

            if key not in index_map:
                title_val = derive_article_title(art_no, new_cnt, existing_title=inc_title)
                kws_val = derive_article_keywords(new_cnt, title=title_val, existing_keywords=inc_kws)
                new_entry = {
                    'law': law_canon,
                    'article': art_no,
                    'title': title_val,
                    'keywords': kws_val,
                    'content': new_cnt,
                    'created_at': now,
                    'updated_at': now,
                }
                index_map[key] = len(merged)
                merged.append(new_entry)
                added_items.append({
                    'law': law_canon,
                    'article': art_no,
                    'title': title_val,
                    'content': new_cnt,
                })
            else:
                pos = index_map[key]
                old_entry = merged[pos]
                old_cnt = str(old_entry.get('content') or '').strip()
                if normalize_zh(old_cnt) == normalize_zh(new_cnt):
                    unchanged_count += 1
                else:
                    title_val = derive_article_title(
                        art_no,
                        new_cnt,
                        existing_title=inc_title or str(old_entry.get('title') or ''),
                    )
                    kws_val = derive_article_keywords(
                        new_cnt,
                        title=title_val,
                        existing_keywords=inc_kws or old_entry.get('keywords'),
                    )
                    updated_entry = {
                        'law': law_canon,
                        'article': art_no,
                        'title': title_val,
                        'keywords': kws_val,
                        'content': new_cnt,
                        'created_at': old_entry.get('created_at') or now,
                        'updated_at': now,
                    }
                    merged[pos] = updated_entry
                    updated_items.append({
                        'law': law_canon,
                        'article': art_no,
                        'title': title_val,
                        'old_content': old_cnt,
                        'new_content': new_cnt,
                    })

    return {
        'merged_articles': merged,
        'added_count': len(added_items),
        'updated_count': len(updated_items),
        'unchanged_count': unchanged_count,
        'added_items': added_items,
        'updated_items': updated_items,
        'synced_at': now,
    }