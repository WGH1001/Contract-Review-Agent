# -*- coding: utf-8 -*-
"""T49 / T51 / T52 / T63 / T64 · 法条与标准模板知识库管理路由：/api/knowledge。

支持：
1. GET    /api/knowledge/statutes              查询法条列表（登录用户可用，支持关键词、法典筛选与四键排序）
2. POST   /api/knowledge/statutes              新增法条（管理员守卫，T63 真伪/格式/查重校验 + 原子写 + 备份 + BM25 热刷新 + 审计）
3. PUT    /api/knowledge/statutes              更新法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
4. DELETE /api/knowledge/statutes              删除法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
5. POST   /api/knowledge/statutes/batch        批量导入法条包（管理员守卫，支持 append 或 replace 模式）
6. POST   /api/knowledge/statutes/parse        T63 AI 辅助智能解析法条文本（只解析校验不入库，返回带 verify_status 与 conflict 的候选列表）
7. POST   /api/knowledge/statutes/verify       T63 单条法条保存前真伪与格式预检端点
8. POST   /api/knowledge/sync                  T64 一键同步白名单权威法条库（0 Token 正则切条 + diff 入库 + 同步更新 statutes.json 与 official/ 底表）
9. GET    /api/knowledge/sync/last             T64 获取上次法条同步记录与更新清单
10. GET   /api/knowledge/sync/export-package   T64 导出官方底表与法规同步离线包（JSON）
11. POST  /api/knowledge/sync/import-package   T64 导入离线底表包或官方 .docx/.pdf/.txt/.json 法规文件（双账同步）
12. GET   /api/knowledge/templates             动态扫描获取标准模板列表与元信息（含 is_builtin 标记）
13. POST  /api/knowledge/templates/upload      上传 .docx/.pdf/.md/.txt 范本自动解析切分生成标准模板（管理员守卫）
14. GET   /api/knowledge/templates/{template_key} 获取指定模板 Markdown 源码（支持内置与自定义模板）
15. PUT   /api/knowledge/templates/{template_key} 更新指定模板 Markdown 源码（管理员守卫，原子写 + 自动备份 + 审计留痕）
16. DELETE /api/knowledge/templates/{template_key} 删除自定义模板（管理员守卫，内置 3 套返 422 不可删，删前自动备份）
"""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field

from backend import auth as auth_mod
from backend.models import User, UserModelConfig
from backend.utils.crypto import decrypt_api_key
import core.law_fetcher as _law_fetcher_mod
from core.law_fetcher import (
    LawFetchError,
    diff_and_merge_law_articles,
    fetch_whitelist_laws,
    parse_official_law_file,
    split_law_articles,
)
import core.llm_gateway as _llm_gateway_mod
from core.llm_gateway import LLMClient, get_llm_client
from core.parser import parse_document
from core.rag import normalize_contract_type, reload_statutes_cache
from core.splitter import split_clauses
import core.statute_verifier as _statute_verifier_mod
from core.statute_verifier import canonical_law_name, verify_statute

_ROOT = Path(__file__).resolve().parent.parent.parent
_KNOWLEDGE_DIR = _ROOT / 'data' / 'knowledge'
_STATUTES_PATH = _KNOWLEDGE_DIR / 'statutes.json'
_TEMPLATES_DIR = _KNOWLEDGE_DIR / 'templates'
_BACKUP_DIR = _KNOWLEDGE_DIR / 'backup'
_OFFICIAL_DIR = _KNOWLEDGE_DIR / 'official'
_LAST_SYNC_PATH = _KNOWLEDGE_DIR / 'last_sync.json'
_WHITELIST_PATH = _ROOT / 'config' / 'law_whitelist.yaml'

_ORIG_KNOWLEDGE_DIR = _KNOWLEDGE_DIR
_ORIG_OFFICIAL_DIR = _OFFICIAL_DIR
_ORIG_LAST_SYNC_PATH = _LAST_SYNC_PATH
_ORIG_WHITELIST_PATH = _WHITELIST_PATH
_ORIG_VERIFIER_OFFICIAL_DIR = _statute_verifier_mod.OFFICIAL_DIR
_ORIG_FETCHER_WHITELIST_PATH = _law_fetcher_mod.WHITELIST_PATH
_ORIG_GET_LLM_CLIENT = get_llm_client

# T49/T52 内置标准模板映射（T52 架构约束 3：保留作为内置集合定义，不再当目录索引使用）
TEMPLATE_MAPPING = {
    '采购': '标准采购合同.md',
    '销售': '标准销售合同.md',
    'NDA': '标准NDA.md',
}

# T52 上传模板文件大小上限（5MB）与允许的扩展名集合
MAX_TEMPLATE_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_TEMPLATE_EXTS = {'.docx', '.pdf', '.md', '.txt'}
_SAFE_TYPE_RE = re.compile(r'^[\u4e00-\u9fa5A-Za-z0-9\-]+$')
_CLAUSE_HEAD_LINE_RE = re.compile(r'^(?:#+\s*)?(第[零一二三四五六七八九十百千万0-9]{1,7}[条章节])\s*(.*)$')

_STATUTE_PARSE_SYSTEM_PROMPT = (
    "你是资深中国法律文献结构化解析助手。请将用户粘贴的法律法规文本（可能是单条、多条或整节）"
    "拆解为结构化的法条 JSON 数组。\n\n"
    "【解析铁律】\n"
    "1. 严禁篡改、删减、缩写或编造法条正文！content 必须 100% 保持输入文本中的原字原句，绝不能出现省略号（…或...）；\n"
    "2. 条文号 article 必须统一为中文数字格式「第X条」（如：第五百八十六条、第一百五十三条），若输入为阿拉伯数字（如第586条）请转换为中文数字条文号；\n"
    "3. 法规名称 law 必须带中文书名号《》（如：《中华人民共和国民法典》），若原文未写明法规名称，优先采用用户提供的 law_hint；\n"
    "4. 为每条法条提炼简明明晰的主旨简称 title（4~16 字）与 3~6 个核心检索关键词 keywords；\n"
    "5. 必须严格输出 JSON 对象且仅输出 JSON（不要输出任何 Markdown 解释文字）：\n"
    '{"articles": [{"law": "《中华人民共和国民法典》", "article": "第五百八十六条", '
    '"title": "定金合同与定金上限", "keywords": ["定金", "百分之二十", "担保"], "content": "完整法条原文"}]}'
)


class StatuteItem(BaseModel):
    law: str = Field(min_length=1, max_length=128)
    article: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=64)
    keywords: list[str] = Field(default_factory=list)
    content: str = Field(min_length=1)


class StatuteUpdateRequest(BaseModel):
    law: str = Field(min_length=1, max_length=128)
    article: str = Field(min_length=1, max_length=64)
    target_law: Optional[str] = None
    target_article: Optional[str] = None
    title: str = Field(min_length=1, max_length=64)
    keywords: list[str] = Field(default_factory=list)
    content: str = Field(min_length=1)


class StatuteBatchImportRequest(BaseModel):
    mode: Literal['append', 'replace'] = 'append'
    articles: list[StatuteItem] = Field(min_length=1)


class StatuteParseRequest(BaseModel):
    """T63 POST /api/knowledge/statutes/parse 请求体（AI 辅助解析法条原文，不直接入库）。"""
    raw_text: str = Field(min_length=1, max_length=50000)
    law_hint: Optional[str] = Field(default=None, max_length=128)


class StatuteVerifyRequest(BaseModel):
    """T63 POST /api/knowledge/statutes/verify 请求体（单条法条真伪与格式预检）。"""
    law: str = Field(min_length=1, max_length=128)
    article: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1)


class LawSyncRequest(BaseModel):
    """T64 POST /api/knowledge/sync 可选请求体（laws 为空时同步白名单全部已启用法规）。"""
    laws: Optional[list[str]] = None


class TemplateUpdateRequest(BaseModel):
    content: str = Field(min_length=1)


class TemplateRenameRequest(BaseModel):
    """T68 自定义模板改名请求体。"""
    new_type: str = Field(min_length=1, max_length=32)


def _now_timestamp() -> str:
    """统一生成法条元数据时间戳（字符串字典序可直接排序）。"""
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _build_statute_entry(item, existing: dict | None = None) -> dict:
    """构建法条落盘对象：新增写双时间戳；编辑保留 created_at 并刷新 updated_at。"""
    now = _now_timestamp()
    return {
        'law': item.law.strip(),
        'article': item.article.strip(),
        'title': item.title.strip(),
        'keywords': [k.strip() for k in item.keywords if k and k.strip()],
        'content': item.content.strip(),
        'created_at': (existing or {}).get('created_at') or now,
        'updated_at': now,
    }


def _resolve_official_dir() -> Path:
    """解析官方底表目录（兼容测试对 knowledge._OFFICIAL_DIR、statute_verifier.OFFICIAL_DIR 或 knowledge._KNOWLEDGE_DIR 的 monkeypatch）。"""
    if _OFFICIAL_DIR is not _ORIG_OFFICIAL_DIR:
        return Path(_OFFICIAL_DIR)
    if _statute_verifier_mod.OFFICIAL_DIR is not _ORIG_VERIFIER_OFFICIAL_DIR:
        return Path(_statute_verifier_mod.OFFICIAL_DIR)
    if _KNOWLEDGE_DIR is not _ORIG_KNOWLEDGE_DIR:
        return Path(_KNOWLEDGE_DIR) / 'official'
    return Path(_OFFICIAL_DIR)


def _resolve_last_sync_path() -> Path:
    """解析上次同步记录文件路径（兼容测试 monkeypatch _LAST_SYNC_PATH 或 _KNOWLEDGE_DIR）。"""
    if _LAST_SYNC_PATH is not _ORIG_LAST_SYNC_PATH:
        return Path(_LAST_SYNC_PATH)
    if _KNOWLEDGE_DIR is not _ORIG_KNOWLEDGE_DIR:
        return Path(_KNOWLEDGE_DIR) / 'last_sync.json'
    return Path(_LAST_SYNC_PATH)


def _resolve_whitelist_path() -> Path:
    """解析白名单配置文件路径（兼容测试 monkeypatch _WHITELIST_PATH 或 law_fetcher.WHITELIST_PATH）。"""
    if _WHITELIST_PATH is not _ORIG_WHITELIST_PATH:
        return Path(_WHITELIST_PATH)
    if _law_fetcher_mod.WHITELIST_PATH is not _ORIG_FETCHER_WHITELIST_PATH:
        return Path(_law_fetcher_mod.WHITELIST_PATH)
    return Path(_WHITELIST_PATH)


def _resolve_llm_client():
    """获取默认 LLM 客户端（照搬 qa.py 模式，兼容测试对本模块或 core.llm_gateway.get_llm_client 的 monkeypatch）。"""
    if get_llm_client is not _ORIG_GET_LLM_CLIENT:
        return get_llm_client()
    if _llm_gateway_mod.get_llm_client is not _ORIG_GET_LLM_CLIENT:
        return _llm_gateway_mod.get_llm_client()
    return _llm_gateway_mod.get_llm_client()


def _build_user_llm_client(
    base_url: str,
    api_key: str,
    model_flash: str,
    model_flagship: Optional[str] = None,
    supports_reasoning_effort: bool = False,
) -> LLMClient:
    """用 LLMClient(env_config, api_key) 构造用户专属客户端（照搬 qa.py 模式）。"""
    builder = getattr(_llm_gateway_mod, 'build_client_from_user_config', None)
    if callable(builder):
        client = builder(
            base_url=base_url,
            api_key=api_key,
            model_flash=model_flash,
            model_flagship=model_flagship,
            supports_reasoning_effort=supports_reasoning_effort,
        )
    else:
        flash_clean = str(model_flash).strip()
        flagship_clean = str(model_flagship or flash_clean).strip() or flash_clean
        chat_options = {'reasoning_effort': 'low'} if supports_reasoning_effort else {}
        env_config = {
            'provider': 'user_custom',
            'base_url': str(base_url).strip().rstrip('/'),
            'models': {
                'flash': flash_clean,
                'flagship': flagship_clean,
            },
            'chat_options': chat_options,
            'pricing': {},
        }
        client = _llm_gateway_mod.LLMClient(env_config, str(api_key).strip())

    client.supports_reasoning_effort = bool(supports_reasoning_effort)
    if not supports_reasoning_effort:
        orig_chat = client.chat
        orig_chat_stream = client.chat_stream

        def _chat_no_effort(messages, model_tier='flagship', max_tokens=None, reasoning_effort=None):
            return orig_chat(messages, model_tier=model_tier, max_tokens=max_tokens, reasoning_effort=None)

        def _chat_stream_no_effort(messages, model_tier='flagship', max_tokens=None, reasoning_effort=None):
            return orig_chat_stream(messages, model_tier=model_tier, max_tokens=max_tokens, reasoning_effort=None)

        client.chat = _chat_no_effort
        client.chat_stream = _chat_stream_no_effort

    return client


def _resolve_user_custom_client(
    session_factory,
    user_payload: Optional[dict],
) -> Optional[LLMClient]:
    """根据当前 Bearer token 用户解析 enabled 的个人模型配置（未配置或异常静默返回 None）。"""
    if session_factory is None or not user_payload or not isinstance(user_payload, dict):
        return None
    username = str(user_payload.get('sub') or user_payload.get('username') or '').strip()
    if not username:
        return None

    session = session_factory()
    try:
        db_user = session.query(User).filter_by(username=username).first()
        if db_user is None:
            return None
        cfg = session.query(UserModelConfig).filter_by(user_id=db_user.id).first()
        if cfg is None or not bool(cfg.enabled):
            return None
        base_url = str(cfg.base_url or '').strip()
        cipher_text = str(cfg.api_key_cipher or '').strip()
        model_flash = str(cfg.model_flash or '').strip()
        model_flagship = str(cfg.model_flagship or model_flash).strip() or model_flash
        supports_effort = bool(cfg.supports_reasoning_effort)
    except Exception:
        return None
    finally:
        session.close()

    if not base_url or not cipher_text or not model_flash:
        return None

    try:
        plain_key = decrypt_api_key(cipher_text)
        return _build_user_llm_client(
            base_url=base_url,
            api_key=plain_key,
            model_flash=model_flash,
            model_flagship=model_flagship,
            supports_reasoning_effort=supports_effort,
        )
    except Exception:
        return None


def _parse_llm_statutes_json(raw_text: str) -> list[dict]:
    """容错解析 LLM 返回的法条 JSON（兼容 ```json 围栏、{"articles": [...]} 或顶层 [...] 数组）。"""
    if not raw_text or not isinstance(raw_text, str):
        raise ValueError("LLM 返回内容为空")

    cleaned = raw_text.strip()
    fence_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    parsed_obj = None
    try:
        parsed_obj = json.loads(cleaned)
    except json.JSONDecodeError:
        first_brace = cleaned.find('{')
        first_bracket = cleaned.find('[')
        candidates_pos = [p for p in (first_brace, first_bracket) if p != -1]
        if not candidates_pos:
            raise
        start_pos = min(candidates_pos)
        parsed_obj, _ = json.JSONDecoder().raw_decode(cleaned[start_pos:])

    if isinstance(parsed_obj, list):
        return [item for item in parsed_obj if isinstance(item, dict)]
    if isinstance(parsed_obj, dict):
        for key in ('articles', 'items', 'statutes', 'data'):
            val = parsed_obj.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
        if 'article' in parsed_obj and 'content' in parsed_obj:
            return [parsed_obj]
    raise ValueError("LLM 未返回合法的法条数组结构")


def parse_statutes_with_llm(
    raw_text: str,
    law_hint: Optional[str] = None,
    client=None,
    existing_articles: Optional[list[dict]] = None,
    official_dir: Optional[Path] = None,
) -> list[dict]:
    """T63 调用 LLM 拆解法条文本并逐条运行 statute_verifier 真伪与查重校验（client=None 参数化）。"""
    text_clean = (raw_text or '').strip()
    if not text_clean:
        raise ValueError("待解析的法条文本（raw_text）不能为空")

    hint_clean = canonical_law_name(law_hint or '') if (law_hint and law_hint.strip()) else ''
    if client is None:
        client = _resolve_llm_client()

    user_prompt = (
        f"【所属法规提示（law_hint）】{hint_clean or '未指定（请从文本中识别，若无则填《中华人民共和国民法典》）'}\n"
        f"【待拆解法条原文】\n{text_clean}\n\n"
        '请严格按要求仅输出 JSON 对象：{"articles": [{"law": "《...》", "article": "第...条", '
        '"title": "主旨简称", "keywords": ["关键词1", "关键词2"], "content": "原字原句法条正文"}]}'
    )
    messages = [
        {'role': 'system', 'content': _STATUTE_PARSE_SYSTEM_PROMPT},
        {'role': 'user', 'content': user_prompt},
    ]

    rsp = client.chat(messages, model_tier='flash')
    raw_content = (getattr(rsp, 'content', None) or '').strip()
    if not raw_content:
        rsp = client.chat(messages, model_tier='flash')
        raw_content = (getattr(rsp, 'content', None) or '').strip()
    if not raw_content:
        raise ValueError("大模型返回内容为空")

    raw_items = _parse_llm_statutes_json(raw_content)
    if not raw_items:
        raise ValueError("未从文本中解析出有效法条条目")

    resolved_official_dir = official_dir if official_dir is not None else _resolve_official_dir()
    baseline = _statute_verifier_mod.load_official_baseline(resolved_official_dir)

    candidates: list[dict] = []
    for item in raw_items:
        raw_law = str(item.get('law') or '').strip()
        law_name = canonical_law_name(raw_law) if raw_law else (hint_clean or '《中华人民共和国民法典》')
        article_no = str(item.get('article') or '').strip()
        title_str = str(item.get('title') or '').strip() or f"{article_no}条文"
        content_str = str(item.get('content') or '').strip()
        raw_kws = item.get('keywords') or []
        if isinstance(raw_kws, str):
            keywords_list = [k.strip() for k in re.split(r'[,，;；\s]+', raw_kws) if k.strip()]
        elif isinstance(raw_kws, list):
            keywords_list = [str(k).strip() for k in raw_kws if str(k).strip()]
        else:
            keywords_list = []

        v_res = verify_statute(
            law=law_name,
            article=article_no,
            content=content_str,
            existing_articles=existing_articles,
            official_dir=resolved_official_dir,
            official_baseline=baseline,
        )

        candidates.append({
            'law': law_name,
            'article': article_no,
            'title': title_str[:64],
            'content': content_str,
            'keywords': keywords_list,
            'verify_status': v_res['verify_status'],
            'conflict': bool(v_res['conflict']),
            'format_valid': bool(v_res['format_valid']),
            'format_errors': list(v_res['format_errors']),
            'similarity': float(v_res['similarity']),
            'matched_article': v_res['matched_article'],
            'official_content': v_res['official_content'],
            'diffs': list(v_res['diffs']),
            'verify_message': str(v_res['verify_message']),
        })

    return candidates


def _ensure_knowledge_dirs():
    _KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    _TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    _BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    _resolve_official_dir().mkdir(parents=True, exist_ok=True)


def _load_statutes_raw() -> dict:
    _ensure_knowledge_dirs()
    if not _STATUTES_PATH.exists():
        return {
            'meta': {
                'version': '2.0',
                'source': '企业法务知识库',
                'count': 0,
                'description': '合同风险审查 Agent 本地法规库',
                'updated_at': datetime.now().strftime('%Y-%m-%d'),
            },
            'articles': [],
        }
    try:
        with open(_STATUTES_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f'读取法规库文件失败: {e}') from e


def _atomic_write_json(file_path: Path, data: dict, backup_prefix: str = 'statutes'):
    _ensure_knowledge_dirs()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    if file_path.exists():
        ts = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        backup_path = _BACKUP_DIR / f"{backup_prefix}_{ts}.json"
        try:
            shutil.copy2(file_path, backup_path)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f'创建备份文件失败: {e}') from e

    tmp_path = file_path.with_suffix(f'.tmp_{os.getpid()}')
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        tmp_path.replace(file_path)
    except Exception as e:
        if tmp_path.exists():
            tmp_path.unlink()
        raise HTTPException(status_code=500, detail=f'写入知识库文件失败: {e}') from e


def _atomic_write_text(file_path: Path, content: str, backup_prefix: str = 'template'):
    _ensure_knowledge_dirs()
    if file_path.exists():
        ts = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        backup_path = _BACKUP_DIR / f"{backup_prefix}_{file_path.stem}_{ts}{file_path.suffix}"
        try:
            shutil.copy2(file_path, backup_path)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f'创建模板备份失败: {e}') from e

    tmp_path = file_path.with_suffix(f'.tmp_{os.getpid()}')
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            f.write(content)
        tmp_path.replace(file_path)
    except Exception as e:
        if tmp_path.exists():
            tmp_path.unlink()
        raise HTTPException(status_code=500, detail=f'写入模板文件失败: {e}') from e


def _resolve_official_target_file(
    official_dir: Path,
    law_canon: str,
    preferred_filename: str = '',
) -> Path:
    """定位某部法规在 data/knowledge/official/ 下的目标 JSON 文件路径。

    优先级：
    1. 若 official_dir 下已有某个 *.json 的 law 字段等于 law_canon，直接复用该文件；
    2. 若传入了合法的 preferred_filename（如 min-fa-dian.json），使用该文件名；
    3. 查白名单配置中匹配的 official_file；
    4. 按法规名哈希生成稳定的 official_<hash8>.json。
    """
    official_dir.mkdir(parents=True, exist_ok=True)
    for fpath in sorted(official_dir.glob('*.json')):
        if not fpath.is_file():
            continue
        try:
            obj = json.loads(fpath.read_text(encoding='utf-8'))
            if isinstance(obj, dict) and canonical_law_name(str(obj.get('law') or '')) == law_canon:
                return fpath
        except Exception:
            continue

    clean_pref = Path(preferred_filename).name if preferred_filename else ''
    if clean_pref and clean_pref.endswith('.json') and '..' not in clean_pref:
        return official_dir / clean_pref

    try:
        wl = _law_fetcher_mod.load_law_whitelist(_resolve_whitelist_path(), only_enabled=False)
        for w in wl:
            if w['law'] == law_canon and w.get('official_file'):
                return official_dir / Path(w['official_file']).name
    except Exception:
        pass

    digest = hashlib.sha256(law_canon.encode('utf-8')).hexdigest()[:8]
    return official_dir / f"official_{digest}.json"


def _sync_official_baseline_files(official_dir: Path, incoming_laws: list[dict]) -> list[str]:
    """将同步进来的法规条文合并更新至 data/knowledge/official/*.json（走 _atomic_write_json 自动备份）。"""
    updated_files: list[str] = []
    official_dir.mkdir(parents=True, exist_ok=True)

    for law_pack in (incoming_laws or []):
        if not isinstance(law_pack, dict):
            continue
        law_canon = canonical_law_name(str(law_pack.get('law') or ''))
        inc_articles = law_pack.get('articles') or []
        if not law_canon or not isinstance(inc_articles, list) or not inc_articles:
            continue

        pref_file = str(law_pack.get('official_file') or '').strip()
        target_path = _resolve_official_target_file(official_dir, law_canon, preferred_filename=pref_file)

        existing_list: list[dict] = []
        if target_path.is_file():
            try:
                old_obj = json.loads(target_path.read_text(encoding='utf-8'))
                if isinstance(old_obj, dict) and isinstance(old_obj.get('articles'), list):
                    existing_list = [
                        {'article': str(a.get('article') or '').strip(), 'content': str(a.get('content') or '').strip()}
                        for a in old_obj['articles']
                        if isinstance(a, dict) and a.get('article') and a.get('content')
                    ]
            except Exception:
                existing_list = []

        pos_by_art = {item['article']: idx for idx, item in enumerate(existing_list)}
        for a in inc_articles:
            if not isinstance(a, dict):
                continue
            art_no = str(a.get('article') or '').strip()
            cnt_str = str(a.get('content') or '').strip()
            if not art_no or not cnt_str:
                continue
            if art_no in pos_by_art:
                existing_list[pos_by_art[art_no]] = {'article': art_no, 'content': cnt_str}
            else:
                pos_by_art[art_no] = len(existing_list)
                existing_list.append({'article': art_no, 'content': cnt_str})

        official_payload = {
            'law': law_canon,
            'articles': existing_list,
        }
        _atomic_write_json(
            target_path,
            official_payload,
            backup_prefix=f"official_{target_path.stem}",
        )
        updated_files.append(target_path.name)

    return updated_files


def _apply_laws_sync_and_persist(
    session_factory,
    user_payload: Optional[dict],
    incoming_laws: list[dict],
    failed_laws: Optional[list[dict]] = None,
    sync_mode: str = 'online',
) -> dict:
    """执行双账同步（statutes.json + official/*.json）并持久化 last_sync.json 与审计日志（0 Token）。"""
    failed_list = list(failed_laws or [])
    now = _now_timestamp()
    data = _load_statutes_raw()
    existing_articles = data.get('articles', [])

    if incoming_laws:
        diff_res = diff_and_merge_law_articles(
            existing_statutes=existing_articles,
            incoming_laws=incoming_laws,
            now_str=now,
        )
        data['articles'] = diff_res['merged_articles']
        if 'meta' in data and isinstance(data['meta'], dict):
            data['meta']['count'] = len(data['articles'])
            data['meta']['updated_at'] = datetime.now().strftime('%Y-%m-%d')

        _atomic_write_json(_STATUTES_PATH, data, backup_prefix='statutes_sync')
        official_updated_files = _sync_official_baseline_files(
            _resolve_official_dir(), incoming_laws
        )
        reload_statutes_cache()

        added_count = diff_res['added_count']
        updated_count = diff_res['updated_count']
        unchanged_count = diff_res['unchanged_count']
        added_items = diff_res['added_items']
        updated_items = diff_res['updated_items']
    else:
        official_updated_files = []
        added_count = 0
        updated_count = 0
        unchanged_count = 0
        added_items = []
        updated_items = []

    synced_laws = [canonical_law_name(str(p.get('law') or '')) for p in (incoming_laws or []) if isinstance(p, dict) and p.get('law')]

    if incoming_laws and not failed_list:
        status = 'ok'
        msg = f"同步完成：新增 {added_count} 条，修订更新 {updated_count} 条，未变化 {unchanged_count} 条"
    elif incoming_laws and failed_list:
        status = 'partial'
        msg = (
            f"部分同步完成：成功 {len(synced_laws)} 部（新增 {added_count} 条 / 更新 {updated_count} 条），"
            f"失败 {len(failed_list)} 部"
        )
    else:
        status = 'failed'
        first_err = failed_list[0].get('error', '未知原因') if failed_list else '未获取到任何法规数据'
        msg = f"在线同步未获取到数据（{first_err}），请使用离线底表包或官方文档导入"

    sync_record = {
        'has_record': True,
        'status': status,
        'mode': sync_mode,
        'synced_at': now,
        'synced_laws': synced_laws,
        'official_files_updated': official_updated_files,
        'added_count': added_count,
        'updated_count': updated_count,
        'unchanged_count': unchanged_count,
        'total_count': len(data.get('articles', [])),
        'added_items': added_items,
        'updated_items': updated_items,
        'failed_laws': failed_list,
        'message': msg,
    }

    _atomic_write_json(_resolve_last_sync_path(), sync_record, backup_prefix='last_sync')

    if user_payload:
        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f'statutes:sync_{sync_mode}',
            detail=json.dumps(
                {
                    'status': status,
                    'mode': sync_mode,
                    'added_count': added_count,
                    'updated_count': updated_count,
                    'failed_count': len(failed_list),
                },
                ensure_ascii=False,
            ),
        )

    return sync_record


def _validate_and_resolve_template_target(raw_type: str) -> tuple[str, str, Path]:
    """T52 架构约束 1：清洗校验模板类型参数防路径穿越，由后端安全拼接目标文件名与路径。"""
    if not isinstance(raw_type, str) or not raw_type.strip():
        raise HTTPException(status_code=422, detail='模板类型（type）不能为空')
    if '/' in raw_type or '\\' in raw_type or '..' in raw_type:
        raise HTTPException(
            status_code=422,
            detail='模板类型包含非法路径字符（严禁包含 /、\\ 或 ..）',
        )

    cleaned = raw_type.strip()
    if len(cleaned) > 32 or not _SAFE_TYPE_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=422,
            detail='模板类型名称非法：仅允许中英文、数字与连字符，且长度不超过 32 个字符',
        )

    norm_key = normalize_contract_type(cleaned)
    if not norm_key or not _SAFE_TYPE_RE.fullmatch(norm_key):
        raise HTTPException(
            status_code=422,
            detail='模板类型不能仅为“合同”二字，请填写具体业务类型（如：租赁、技术开发）',
        )

    fname = TEMPLATE_MAPPING.get(norm_key, f"标准{norm_key}合同.md")
    _ensure_knowledge_dirs()
    target_path = (_TEMPLATES_DIR / fname).resolve()
    if target_path.parent != _TEMPLATES_DIR.resolve():
        raise HTTPException(status_code=422, detail='非法的模板目标路径')
    return norm_key, fname, target_path


def _extract_type_key_from_md_filename(filename: str) -> str:
    """从 templates/*.md 文件名反推模板类型键。"""
    for k, v in TEMPLATE_MAPPING.items():
        if v == filename:
            return k
    stem = Path(filename).stem.strip()
    m = re.match(r'^标准(.+)合同$', stem)
    if m and m.group(1).strip():
        return m.group(1).strip()
    if stem.startswith('标准') and len(stem) > 2:
        stem = stem[2:].strip()
    return normalize_contract_type(stem) or stem


def _scan_all_templates_meta() -> list[dict]:
    """T52 动态扫描 _TEMPLATES_DIR 构建模板元信息列表（内置 3 套排前 + 自定义模板按文件名排序，附 is_builtin）。"""
    _ensure_knowledge_dirs()
    items: list[dict] = []
    seen_filenames: set[str] = set()

    for key, fname in TEMPLATE_MAPPING.items():
        seen_filenames.add(fname)
        fpath = _TEMPLATES_DIR / fname
        updated_at = None
        size_bytes = 0
        exists = fpath.is_file()
        if exists:
            try:
                updated_at = datetime.fromtimestamp(fpath.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
                size_bytes = fpath.stat().st_size
            except Exception:
                pass
        items.append({
            'type': key,
            'name': fname.replace('.md', ''),
            'filename': fname,
            'exists': exists,
            'size_bytes': size_bytes,
            'updated_at': updated_at,
            'is_builtin': True,
        })

    for fpath in sorted(_TEMPLATES_DIR.glob('*.md'), key=lambda p: p.name):
        if not fpath.is_file() or fpath.name in seen_filenames:
            continue
        t_key = _extract_type_key_from_md_filename(fpath.name)
        if not t_key:
            continue
        updated_at = None
        size_bytes = 0
        try:
            updated_at = datetime.fromtimestamp(fpath.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            size_bytes = fpath.stat().st_size
        except Exception:
            pass
        items.append({
            'type': t_key,
            'name': fpath.stem,
            'filename': fpath.name,
            'exists': True,
            'size_bytes': size_bytes,
            'updated_at': updated_at,
            'is_builtin': t_key in TEMPLATE_MAPPING,
        })

    return items


def _build_standard_template_markdown(raw_text: str, clauses: list, tpl_type: str) -> tuple[str, list[str]]:
    """T52 将 parse_document 提取文本与 split_clauses 切分结果转为带 '# 第X条' 标准头的 Markdown，并返回前 3 条预览。"""
    doc_header = f"# 标准{tpl_type}合同"
    markdown_blocks: list[str] = []
    previews: list[str] = []
    seq_no = 0

    for c in clauses:
        seg = (raw_text[c.start:c.end] or '').strip()
        if not seg:
            continue
        if c.no == '首部':
            first_line = seg.splitlines()[0].lstrip('#').strip()
            if first_line:
                doc_header = f"# {first_line}"
            continue

        seq_no += 1
        lines = [ln.rstrip() for ln in seg.splitlines() if ln.strip()]
        first_line = lines[0].strip() if lines else ''
        rest_lines = lines[1:] if len(lines) > 1 else []

        m = _CLAUSE_HEAD_LINE_RE.match(first_line)
        if m:
            c_no_str = m.group(1).strip()
            tail_on_first = m.group(2).strip()
            if rest_lines:
                title_str = tail_on_first or (c.title or '').strip()
                header_line = f"# {c_no_str} {title_str}".strip()
                body_text = "\n".join(rest_lines).strip()
            else:
                if '：' in tail_on_first or ':' in tail_on_first:
                    sep = '：' if '：' in tail_on_first else ':'
                    t_part, b_part = tail_on_first.split(sep, 1)
                    title_str = t_part.strip() or (c.title or '').strip()
                    body_text = b_part.strip() or tail_on_first
                else:
                    title_str = (c.title or '').strip()
                    body_text = tail_on_first or first_line
                header_line = f"# {c_no_str} {title_str}".strip()
        else:
            c_no_str = str(c.no) if str(c.no).startswith('第') else f"第{seq_no}条"
            title_str = (c.title or '').strip()
            header_line = f"# {c_no_str} {title_str}".strip()
            body_text = seg

        block_md = f"{header_line}\n{body_text}".strip() if body_text else header_line
        markdown_blocks.append(block_md)
        if len(previews) < 3:
            flat_body = re.sub(r'\s+', ' ', body_text).strip()
            preview_item = f"{header_line.lstrip('#').strip()}：{flat_body}" if flat_body else header_line.lstrip('#').strip()
            previews.append(preview_item[:120])

    if not markdown_blocks and raw_text.strip():
        clean_raw = re.sub(r'^#+\s*', '', raw_text.strip())
        header_line = "# 第一条 合同通用条款"
        markdown_blocks.append(f"{header_line}\n{clean_raw}")
        previews.append(f"第一条 合同通用条款：{re.sub(r'\\s+', ' ', clean_raw)[:100]}")

    full_md = doc_header + "\n\n" + "\n\n".join(markdown_blocks) + "\n"
    return full_md, previews


def create_knowledge_router(session_factory) -> APIRouter:
    router = APIRouter(prefix='/api/knowledge', tags=['knowledge'])

    @router.get('/statutes')
    def list_statutes(
            keyword: Optional[str] = Query(None, description='关键词搜索（匹配法典/条文号/标题/内容/标签）'),
            law: Optional[str] = Query(None, description='按法规名称精确筛选'),
            sort_by: Literal['created_at', 'updated_at', 'law', 'title'] = Query(
                'created_at', description='排序字段：添加时间/修改时间/法规名称/主旨简称'
            ),
            order: Literal['asc', 'desc'] = Query('desc', description='排序方向'),
            user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """查询法条列表（登录用户即可访问，支持模糊检索与多键排序）。"""
        if user_payload is None and os.environ.get('REQUIRE_AUTH') == '1':
            raise HTTPException(status_code=401, detail='请先登录后再访问知识库')

        data = _load_statutes_raw()
        articles = data.get('articles', [])
        kw_clean = (keyword or '').strip().lower()
        law_clean = (law or '').strip()

        filtered = []
        for item in articles:
            if law_clean and item.get('law') != law_clean:
                continue
            if kw_clean:
                content_str = (
                    f"{item.get('law', '')} {item.get('article', '')} "
                    f"{item.get('title', '')} {' '.join(item.get('keywords', []))} "
                    f"{item.get('content', '')}"
                ).lower()
                if kw_clean not in content_str:
                    continue
            filtered.append(item)

        sorted_items = sorted(
            filtered,
            key=lambda item: str(item.get(sort_by, '') or ''),
            reverse=(order == 'desc'),
        )

        meta_updated_at = str(data.get('meta', {}).get('updated_at') or '')
        display_items = []
        for item in sorted_items:
            display = dict(item)
            if not display.get('created_at'):
                display['created_at'] = (
                        display.get('updated_at') or meta_updated_at or ''
                )
            if not display.get('updated_at'):
                display['updated_at'] = (
                        display.get('created_at') or meta_updated_at or ''
                )
            display_items.append(display)

        laws_set = sorted({a.get('law') for a in articles if a.get('law')})
        return {
            'meta': data.get('meta', {}),
            'total': len(display_items),
            'items': display_items,
            'available_laws': laws_set,
        }

    # ── T64 权威法规白名单一键同步与离线包导入/导出四端点（纯确定性，零大模型调用） ──
    @router.post('/sync')
    def sync_whitelist_laws(
        req: Optional[LawSyncRequest] = None,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T64 按白名单同步权威法规库：在线抓取 -> 确定性正则切条 -> 与 statutes.json diff ->
        新增自动入库、修订覆盖并保留痕迹 -> 同步更新 statutes.json 与 official/ 底表。
        """
        auth_mod.require_admin(user_payload)
        laws_filter = req.laws if (req is not None and req.laws) else None

        try:
            fetch_res = _law_fetcher_mod.fetch_whitelist_laws(
                whitelist_path=_resolve_whitelist_path(),
                laws_filter=laws_filter,
            )
        except LawFetchError as lfe:
            raise HTTPException(status_code=422, detail=str(lfe)) from lfe
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"执行法规白名单同步失败：{exc}") from exc

        fetched_laws = fetch_res.get('fetched_laws') or []
        failed_laws = fetch_res.get('failed_laws') or []

        return _apply_laws_sync_and_persist(
            session_factory=session_factory,
            user_payload=user_payload,
            incoming_laws=fetched_laws,
            failed_laws=failed_laws,
            sync_mode='online',
        )

    @router.get('/sync/last')
    def get_last_sync_record(
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T64 获取上次法条同步记录与更新清单（管理员守卫）。"""
        auth_mod.require_admin(user_payload)
        last_path = _resolve_last_sync_path()
        if not last_path.is_file():
            return {
                'has_record': False,
                'status': 'never',
                'mode': None,
                'synced_at': None,
                'synced_laws': [],
                'official_files_updated': [],
                'added_count': 0,
                'updated_count': 0,
                'unchanged_count': 0,
                'total_count': len(_load_statutes_raw().get('articles', [])),
                'added_items': [],
                'updated_items': [],
                'failed_laws': [],
                'message': '暂无历史同步记录',
            }
        try:
            record = json.loads(last_path.read_text(encoding='utf-8'))
            if isinstance(record, dict):
                record.setdefault('has_record', True)
                return record
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"读取上次同步记录失败：{exc}") from exc
        raise HTTPException(status_code=500, detail='上次同步记录格式非法')

    @router.get('/sync/export-package')
    def export_official_sync_package(
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T64 导出官方底表与法规同步离线包（供内网离线环境一键升级）。"""
        auth_mod.require_admin(user_payload)
        official_dir = _resolve_official_dir()
        statutes_data = _load_statutes_raw()
        statutes_articles = statutes_data.get('articles', [])

        meta_by_key: dict[tuple[str, str], dict] = {}
        for row in statutes_articles:
            if not isinstance(row, dict):
                continue
            lk = canonical_law_name(str(row.get('law') or ''))
            ak = str(row.get('article') or '').strip()
            if lk and ak:
                meta_by_key[(lk, ak)] = row

        laws_list: list[dict] = []
        total_articles = 0

        if official_dir.is_dir():
            for fpath in sorted(official_dir.glob('*.json')):
                if not fpath.is_file():
                    continue
                try:
                    raw_obj = json.loads(fpath.read_text(encoding='utf-8'))
                except Exception:
                    continue
                if not isinstance(raw_obj, dict):
                    continue
                law_canon = canonical_law_name(str(raw_obj.get('law') or ''))
                if not law_canon:
                    continue
                art_items: list[dict] = []
                for a in (raw_obj.get('articles') or []):
                    if not isinstance(a, dict):
                        continue
                    art_no = str(a.get('article') or '').strip()
                    cnt_str = str(a.get('content') or '').strip()
                    if not art_no or not cnt_str:
                        continue
                    meta_row = meta_by_key.get((law_canon, art_no), {})
                    art_entry: dict = {
                        'article': art_no,
                        'content': cnt_str,
                    }
                    title_str = str(a.get('title') or meta_row.get('title') or '').strip()
                    if title_str:
                        art_entry['title'] = title_str
                    kws_list = a.get('keywords') or meta_row.get('keywords')
                    if isinstance(kws_list, list) and kws_list:
                        art_entry['keywords'] = list(kws_list)
                    art_items.append(art_entry)

                if art_items:
                    total_articles += len(art_items)
                    laws_list.append({
                        'law': law_canon,
                        'slug': fpath.stem,
                        'official_file': fpath.name,
                        'articles': art_items,
                    })

        return {
            'package_version': '2.0',
            'exported_at': _now_timestamp(),
            'total_laws': len(laws_list),
            'total_articles': total_articles,
            'laws': laws_list,
        }

    @router.post('/sync/import-package')
    async def import_official_sync_package(
        request: Request,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T64 离线升级通道：导入官方底表包（JSON）或官方 .docx/.pdf/.txt/.json 法规文件，
        自动切条并与 statutes.json 及 official/ 底表双账同步。
        """
        auth_mod.require_admin(user_payload)
        content_type = (request.headers.get('content-type') or '').lower()
        incoming_laws: list[dict] = []

        if 'multipart/form-data' in content_type:
            form = await request.form()
            upload = form.get('file')
            law_param = str(form.get('law') or '').strip()
            if upload is None or not hasattr(upload, 'read'):
                raise HTTPException(status_code=422, detail='请上传有效的离线法规包或官方文档（file）')
            orig_name = getattr(upload, 'filename', '') or 'official_law.json'
            ext = Path(orig_name).suffix.lower()
            if ext not in {'.json', '.docx', '.pdf', '.txt', '.md'}:
                raise HTTPException(
                    status_code=422,
                    detail=f"不支持的离线法规文件格式：{ext or '无扩展名'}（仅支持 .json / .docx / .pdf / .txt / .md）",
                )
            raw_bytes = await upload.read()
            if not raw_bytes:
                raise HTTPException(status_code=422, detail='上传的离线法规文件内容为空')

            if ext == '.json':
                try:
                    payload = json.loads(raw_bytes.decode('utf-8'))
                except Exception as exc:
                    raise HTTPException(status_code=422, detail=f"离线包 JSON 解析失败：{exc}") from exc
                incoming_laws = _normalize_imported_package_payload(payload, default_law=law_param)
            else:
                with tempfile.TemporaryDirectory() as tmp_dir:
                    tmp_file = Path(tmp_dir) / f"official_import{ext}"
                    tmp_file.write_bytes(raw_bytes)
                    try:
                        parsed_law = parse_official_law_file(tmp_file, law_name=law_param or None)
                    except LawFetchError as lfe:
                        raise HTTPException(status_code=422, detail=str(lfe)) from lfe
                    incoming_laws = [parsed_law]
        else:
            try:
                payload = await request.json()
            except Exception as exc:
                raise HTTPException(status_code=422, detail=f"请求体必须为合法的 JSON 或 multipart 文件：{exc}") from exc
            incoming_laws = _normalize_imported_package_payload(payload)

        if not incoming_laws:
            raise HTTPException(status_code=422, detail='导入包中未包含有效的法规与条文数据')

        return _apply_laws_sync_and_persist(
            session_factory=session_factory,
            user_payload=user_payload,
            incoming_laws=incoming_laws,
            failed_laws=[],
            sync_mode='offline_package',
        )

    def _normalize_imported_package_payload(
        payload: object,
        default_law: str = '',
    ) -> list[dict]:
        """兼容解析离线底表包：支持 {'laws': [...]}、单部 {'law': '...', 'articles': [...]} 或 {'law': '...', 'raw_text': '...'}。"""
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail='离线包顶层必须为 JSON 对象')

        raw_laws_list: list[dict] = []
        if isinstance(payload.get('laws'), list):
            raw_laws_list = [x for x in payload['laws'] if isinstance(x, dict)]
        elif isinstance(payload.get('articles'), list):
            raw_laws_list = [payload]
        elif isinstance(payload.get('raw_text'), str) and payload['raw_text'].strip():
            law_canon = canonical_law_name(str(payload.get('law') or default_law))
            if not law_canon:
                raise HTTPException(status_code=422, detail='导入纯文本法规时必须提供法规名称（law）')
            sliced = split_law_articles(payload['raw_text'])
            if not sliced:
                raise HTTPException(status_code=422, detail='未能从文本中切分出符合『第X条』格式的条文')
            return [{
                'law': law_canon,
                'official_file': str(payload.get('official_file') or ''),
                'articles': sliced,
            }]
        else:
            raise HTTPException(status_code=422, detail='离线包缺少 laws 或 articles 字段')

        normalized: list[dict] = []
        for item in raw_laws_list:
            law_canon = canonical_law_name(str(item.get('law') or default_law))
            if not law_canon:
                continue
            arts = item.get('articles')
            if isinstance(arts, list) and arts:
                clean_arts = [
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
                    for a in arts
                    if isinstance(a, dict)
                    and str(a.get('article') or '').strip()
                    and str(a.get('content') or '').strip()
                ]
                if clean_arts:
                    normalized.append({
                        'law': law_canon,
                        'slug': str(item.get('slug') or ''),
                        'official_file': str(item.get('official_file') or ''),
                        'articles': clean_arts,
                    })
        return normalized

    @router.post('/statutes/verify')
    def verify_single_statute(
        req: StatuteVerifyRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T63 单条法条真伪与格式预检端点（管理员守卫）。"""
        auth_mod.require_admin(user_payload)
        data = _load_statutes_raw()
        existing_articles = data.get('articles', [])
        v_res = verify_statute(
            law=req.law.strip(),
            article=req.article.strip(),
            content=req.content.strip(),
            existing_articles=existing_articles,
            official_dir=_resolve_official_dir(),
        )
        return v_res

    @router.post('/statutes/parse')
    def parse_statutes_endpoint(
        req: StatuteParseRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T63 AI 辅助智能解析法条文本（只解析与真伪校验，不直接入库）。"""
        auth_mod.require_admin(user_payload)
        raw_clean = (req.raw_text or '').strip()
        if not raw_clean:
            raise HTTPException(status_code=422, detail='待解析的法条文本（raw_text）不能为空白字符串')

        data = _load_statutes_raw()
        existing_articles = data.get('articles', [])

        active_client = None
        if get_llm_client is not _ORIG_GET_LLM_CLIENT or _llm_gateway_mod.get_llm_client is not _ORIG_GET_LLM_CLIENT:
            try:
                active_client = _resolve_llm_client()
            except Exception as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"未配置可用的大模型 API Key，无法执行法条智能解析（{exc}）。请先在右上角「模型配置」中配置 Key 或设置服务端环境变量。",
                ) from exc
        else:
            active_client = _resolve_user_custom_client(session_factory, user_payload)
            if active_client is None:
                try:
                    active_client = _resolve_llm_client()
                except Exception as exc:
                    raise HTTPException(
                        status_code=422,
                        detail=f"未配置可用的大模型 API Key，无法执行法条智能解析（{exc}）。请先在右上角「模型配置」中配置 Key 或设置服务端环境变量。",
                    ) from exc

        try:
            candidates = parse_statutes_with_llm(
                raw_text=raw_clean,
                law_hint=req.law_hint,
                client=active_client,
                existing_articles=existing_articles,
                official_dir=_resolve_official_dir(),
            )
        except HTTPException:
            raise
        except ValueError as ve:
            raise HTTPException(status_code=422, detail=f"法条智能解析失败：{ve}") from ve
        except RuntimeError as re_err:
            err_msg = str(re_err)
            if '未配置' in err_msg or 'API_KEY' in err_msg or 'api_key' in err_msg.lower():
                raise HTTPException(
                    status_code=422,
                    detail=f"未配置可用的大模型 API Key，无法执行法条智能解析（{err_msg}）",
                ) from re_err
            raise HTTPException(
                status_code=502,
                detail=f"大模型法条解析服务暂不可用：{err_msg}",
            ) from re_err
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"大模型法条解析服务异常：{exc}",
            ) from exc

        return {
            'status': 'ok',
            'total': len(candidates),
            'items': candidates,
            'candidates': candidates,
        }

    @router.post('/statutes')
    def add_statute(
        item: StatuteItem,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """新增法条（管理员守卫，T63 同款真伪/查重/格式校验 + 原子写 + 自动备份 + BM25 热刷新 + 审计留痕）。"""
        auth_mod.require_admin(user_payload)
        data = _load_statutes_raw()
        articles = data.get('articles', [])

        law = item.law.strip()
        article = item.article.strip()
        content = item.content.strip()

        v_res = verify_statute(
            law=law,
            article=article,
            content=content,
            existing_articles=articles,
            official_dir=_resolve_official_dir(),
        )

        if v_res['conflict']:
            raise HTTPException(
                status_code=422,
                detail=f"法条已存在：{law} {article}（如需修改请使用编辑功能）",
            )

        if not v_res['format_valid']:
            raise HTTPException(
                status_code=422,
                detail=f"法条格式校验未通过：{'；'.join(v_res['format_errors'])}",
            )

        if v_res['verify_status'] in ('tampered', 'mismatched_article'):
            raise HTTPException(
                status_code=422,
                detail=f"法条真伪校验未通过（{v_res['verify_status']}）：{v_res['verify_message']}",
            )

        new_entry = _build_statute_entry(item)
        articles.append(new_entry)
        data['articles'] = articles
        if 'meta' in data and isinstance(data['meta'], dict):
            data['meta']['count'] = len(articles)
            data['meta']['updated_at'] = datetime.now().strftime('%Y-%m-%d')

        _atomic_write_json(_STATUTES_PATH, data, backup_prefix='statutes_add')
        reload_statutes_cache()

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"statutes:{law}-{article}",
            detail=json.dumps(
                {
                    'operation': 'add',
                    'title': item.title.strip(),
                    'verify_status': v_res['verify_status'],
                },
                ensure_ascii=False,
            ),
        )

        msg = f"法条 {law} {article} 已添加并刷新检索索引"
        if v_res['verify_status'] == 'unverifiable':
            msg = f"{msg}（提示：该法规不在官方底表中，状态为未核验）"

        return {
            'status': 'ok',
            'message': msg,
            'entry': new_entry,
            'verify_status': v_res['verify_status'],
            'verify_message': v_res['verify_message'],
        }

    @router.put('/statutes')
    def update_statute(
        req: StatuteUpdateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """修改法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）。"""
        auth_mod.require_admin(user_payload)
        data = _load_statutes_raw()
        articles = data.get('articles', [])

        search_law = (req.target_law or req.law).strip()
        search_art = (req.target_article or req.article).strip()

        matched_idx = -1
        for idx, ex in enumerate(articles):
            if ex.get('law') == search_law and ex.get('article') == search_art:
                matched_idx = idx
                break

        if matched_idx == -1:
            raise HTTPException(status_code=404, detail=f"未找到目标法条：{search_law} {search_art}")

        updated_entry = _build_statute_entry(req, existing=articles[matched_idx])
        articles[matched_idx] = updated_entry
        data['articles'] = articles
        if 'meta' in data and isinstance(data['meta'], dict):
            data['meta']['updated_at'] = datetime.now().strftime('%Y-%m-%d')

        _atomic_write_json(_STATUTES_PATH, data, backup_prefix='statutes_update')
        reload_statutes_cache()

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"statutes:{req.law.strip()}-{req.article.strip()}",
            detail=json.dumps({'operation': 'update', 'title': req.title.strip()}, ensure_ascii=False),
        )

        return {'status': 'ok', 'message': f'法条 {req.law} {req.article} 已更新并生效', 'entry': updated_entry}

    @router.delete('/statutes')
    def delete_statute(
        law: str = Query(..., min_length=1),
        article: str = Query(..., min_length=1),
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """删除指定法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）。"""
        auth_mod.require_admin(user_payload)
        data = _load_statutes_raw()
        articles = data.get('articles', [])

        law_clean = law.strip()
        art_clean = article.strip()

        matched_idx = -1
        for idx, ex in enumerate(articles):
            if ex.get('law') == law_clean and ex.get('article') == art_clean:
                matched_idx = idx
                break

        if matched_idx == -1:
            raise HTTPException(status_code=404, detail=f"未找到要删除的法条：{law_clean} {art_clean}")

        removed_entry = articles.pop(matched_idx)
        data['articles'] = articles
        if 'meta' in data and isinstance(data['meta'], dict):
            data['meta']['count'] = len(articles)
            data['meta']['updated_at'] = datetime.now().strftime('%Y-%m-%d')

        _atomic_write_json(_STATUTES_PATH, data, backup_prefix='statutes_delete')
        reload_statutes_cache()

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"statutes:{law_clean}-{art_clean}",
            detail=json.dumps({'operation': 'delete', 'removed': removed_entry.get('title')}, ensure_ascii=False),
        )

        return {'status': 'ok', 'message': f'法条 {law_clean} {art_clean} 已成功移除'}

    @router.post('/statutes/batch')
    def batch_import_statutes(
        req: StatuteBatchImportRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """批量导入法条包（管理员守卫，支持 append 追加或 replace 全量替换模式）。"""
        auth_mod.require_admin(user_payload)
        data = _load_statutes_raw()
        existing_articles = data.get('articles', [])

        imported_count = 0
        if req.mode == 'replace':
            new_articles = [
                _build_statute_entry(item) for item in req.articles
            ]
            data['articles'] = new_articles
            imported_count = len(new_articles)
        else:
            article_keys = {
                (a.get('law'), a.get('article')) for a in existing_articles
            }
            for item in req.articles:
                key = (item.law.strip(), item.article.strip())
                if key in article_keys:
                    for idx, a in enumerate(existing_articles):
                        if (a.get('law'), a.get('article')) == key:
                            existing_articles[idx] = _build_statute_entry(
                                item,
                                existing=a,
                            )
                            break
                else:
                    existing_articles.append(_build_statute_entry(item))
                    article_keys.add(key)
                imported_count += 1
            data['articles'] = existing_articles

        if 'meta' in data and isinstance(data['meta'], dict):
            data['meta']['count'] = len(data['articles'])
            data['meta']['updated_at'] = datetime.now().strftime('%Y-%m-%d')

        _atomic_write_json(_STATUTES_PATH, data, backup_prefix='statutes_batch')
        reload_statutes_cache()

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target='statutes:batch_import',
            detail=json.dumps({'mode': req.mode, 'count': imported_count}, ensure_ascii=False),
        )

        return {'status': 'ok', 'imported_count': imported_count, 'total_count': len(data['articles'])}

    @router.get('/templates')
    def list_templates(
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """获取系统标准合同模板清单（T52 动态扫描目录，保留既有响应键并新增 is_builtin 字段）。"""
        return {'items': _scan_all_templates_meta()}

    @router.post('/templates/upload')
    def upload_template(
        file: UploadFile = File(...),
        type: str = Form(...),
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T52 上传 .docx/.pdf/.md/.txt 公司范本自动解析切分生成标准模板 Markdown。"""
        auth_mod.require_admin(user_payload)
        tpl_type, fname, target_path = _validate_and_resolve_template_target(type)

        orig_filename = file.filename or ''
        ext = Path(orig_filename).suffix.lower()
        if ext not in ALLOWED_TEMPLATE_EXTS:
            raise HTTPException(
                status_code=422,
                detail=f"不支持的模板文件格式：{ext or '无扩展名'}（仅支持 .docx / .pdf / .md / .txt）",
            )

        raw_bytes = file.file.read()
        if not raw_bytes:
            raise HTTPException(status_code=422, detail='上传的模板文件内容为空')
        if len(raw_bytes) > MAX_TEMPLATE_UPLOAD_BYTES:
            raise HTTPException(
                status_code=422,
                detail=f'上传文件大小超过 5MB 上限（当前 {len(raw_bytes) / (1024 * 1024):.2f}MB），请精简后重试',
            )

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_file = Path(tmp_dir) / f"upload_tpl{ext}"
            tmp_file.write_bytes(raw_bytes)
            try:
                parsed_doc = parse_document(str(tmp_file))
            except ValueError as ve:
                raise HTTPException(status_code=422, detail=f"模板文件解析失败：{ve}") from ve
            except Exception as exc:
                raise HTTPException(status_code=422, detail=f"无法解析上传的模板文件：{exc}") from exc

        raw_text = (parsed_doc.text or '').strip()
        if not raw_text:
            raise HTTPException(status_code=422, detail='模板文件解析后未提取到有效文本内容')

        clauses = split_clauses(raw_text)
        full_md, previews = _build_standard_template_markdown(raw_text, clauses, tpl_type)
        clause_count = sum(1 for c in clauses if c.no != '首部') or (1 if full_md.strip() else 0)
        char_count = len(raw_text)

        _atomic_write_text(target_path, full_md, backup_prefix='template_upload')

        is_builtin = tpl_type in TEMPLATE_MAPPING
        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"template:{tpl_type}",
            detail=json.dumps(
                {
                    'operation': 'upload',
                    'filename': fname,
                    'source_file': orig_filename,
                    'clause_count': clause_count,
                    'char_count': char_count,
                    'is_builtin': is_builtin,
                },
                ensure_ascii=False,
            ),
        )

        return {
            'status': 'ok',
            'message': f'标准模板《{fname[:-3]}》上传并转换成功（共 {clause_count} 条款，{char_count} 字）',
            'type': tpl_type,
            'name': fname[:-3],
            'filename': fname,
            'is_builtin': is_builtin,
            'clause_count': clause_count,
            'char_count': char_count,
            'total_chars': char_count,
            'preview_clauses': previews,
        }

    @router.get('/templates/{template_key}')
    def get_template_detail(
        template_key: str,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """获取指定标准模板的 Markdown 源码（T52 支持内置与自定义动态模板）。"""
        _ensure_knowledge_dirs()
        norm_key, fname, fpath = _validate_and_resolve_template_target(template_key)
        if not fpath.exists():
            raise HTTPException(status_code=404, detail=f"未找到模板：{norm_key}（文件 {fname} 不存在）")
        try:
            content = fpath.read_text(encoding='utf-8')
            updated_at = datetime.fromtimestamp(fpath.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            return {
                'type': norm_key,
                'filename': fname,
                'content': content,
                'updated_at': updated_at,
                'is_builtin': norm_key in TEMPLATE_MAPPING,
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"读取模板文件失败: {e}") from e

    @router.put('/templates/{template_key}')
    def update_template(
        template_key: str,
        req: TemplateUpdateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """在线更新指定标准模板内容（管理员守卫，原子写 + 自动备份 + 审计留痕）。"""
        auth_mod.require_admin(user_payload)
        _ensure_knowledge_dirs()
        norm_key, fname, fpath = _validate_and_resolve_template_target(template_key)
        if norm_key not in TEMPLATE_MAPPING and not fpath.exists():
            raise HTTPException(status_code=404, detail=f"未知模板类型：{norm_key}")

        _atomic_write_text(fpath, req.content, backup_prefix='template')

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"template:{norm_key}",
            detail=json.dumps({'filename': fname, 'bytes': len(req.content.encode('utf-8'))}, ensure_ascii=False),
        )

        return {'status': 'ok', 'message': f'标准模板《{fname.replace(".md", "")}》已更新并生效'}

    @router.delete('/templates/{template_key}')
    def delete_template(
        template_key: str,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T52 删除自定义标准合同模板（管理员守卫；内置 3 套返 422 不可删；删除前自动备份）。"""
        auth_mod.require_admin(user_payload)
        _ensure_knowledge_dirs()
        norm_key, fname, fpath = _validate_and_resolve_template_target(template_key)

        if norm_key in TEMPLATE_MAPPING:
            raise HTTPException(
                status_code=422,
                detail=f"系统内置标准模板（{norm_key}）受保护不可删除，如需更新请直接上传新版本覆盖或在线编辑",
            )

        if not fpath.is_file():
            raise HTTPException(status_code=404, detail=f"未找到要删除的自定义模板：{norm_key}")

        ts = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        backup_path = _BACKUP_DIR / f"template_delete_{fpath.stem}_{ts}{fpath.suffix}"
        try:
            shutil.copy2(fpath, backup_path)
            fpath.unlink()
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"删除模板失败：{e}") from e

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"template:{norm_key}",
            detail=json.dumps({'operation': 'delete', 'filename': fname}, ensure_ascii=False),
        )

        return {
            'status': 'ok',
            'message': f'自定义模板《{fname[:-3]}》已备份并成功删除',
            'deleted_type': norm_key,
        }

    @router.put('/templates/{template_key}/rename')
    def rename_template(
        template_key: str,
        req: TemplateRenameRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """T68 自定义标准模板改名（管理员守卫；内置模板受保护；同名冲突 409）。"""
        auth_mod.require_admin(user_payload)
        _ensure_knowledge_dirs()
        old_key, old_fname, old_path = _validate_and_resolve_template_target(template_key)

        if old_key in TEMPLATE_MAPPING:
            raise HTTPException(
                status_code=422,
                detail=f"系统内置标准模板（{old_key}）受保护不可改名",
            )
        if not old_path.is_file():
            raise HTTPException(status_code=404, detail=f"未找到要改名的自定义模板：{old_key}")

        new_key, new_fname, new_path = _validate_and_resolve_template_target(req.new_type)
        if new_key in TEMPLATE_MAPPING:
            raise HTTPException(
                status_code=422,
                detail=f"不能改名为内置模板类型（{new_key}），会与系统内置模板冲突",
            )
        if new_key == old_key:
            raise HTTPException(status_code=422, detail='新类型名与当前类型相同，无需修改')
        if new_path.exists():
            raise HTTPException(
                status_code=409,
                detail=f"已存在同名模板《{new_fname.replace('.md', '')}》（类型：{new_key}），请先删除它或换一个名称",
            )

        try:
            old_path.rename(new_path)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"模板改名失败：{e}") from e

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"template:{old_key}",
            detail=json.dumps(
                {'operation': 'rename', 'old_type': old_key, 'new_type': new_key, 'filename': new_fname},
                ensure_ascii=False,
            ),
        )

        return {
            'status': 'ok',
            'message': f'自定义模板类型已由「{old_key}」改名为「{new_key}」',
            'old_type': old_key,
            'new_type': new_key,
            'filename': new_fname,
        }

    return router