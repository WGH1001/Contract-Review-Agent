# -*- coding: utf-8 -*-
"""T49 / T51 / T52 · 法条与标准模板知识库管理路由：/api/knowledge。

支持：
1. GET    /api/knowledge/statutes              查询法条列表（登录用户可用，支持关键词、法典筛选与四键排序）
2. POST   /api/knowledge/statutes              新增法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
3. PUT    /api/knowledge/statutes              更新法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
4. DELETE /api/knowledge/statutes              删除法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
5. POST   /api/knowledge/statutes/batch        批量导入法条包（管理员守卫，支持 append 或 replace 模式）
6. GET    /api/knowledge/templates             动态扫描获取标准模板列表与元信息（含 is_builtin 标记）
7. POST   /api/knowledge/templates/upload      上传 .docx/.pdf/.md/.txt 范本自动解析切分生成标准模板（管理员守卫）
8. GET    /api/knowledge/templates/{template_key} 获取指定模板 Markdown 源码（支持内置与自定义模板）
9. PUT    /api/knowledge/templates/{template_key} 更新指定模板 Markdown 源码（管理员守卫，原子写 + 自动备份 + 审计留痕）
10. DELETE /api/knowledge/templates/{template_key} 删除自定义模板（管理员守卫，内置 3 套返 422 不可删，删前自动备份）
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from backend import auth as auth_mod
from core.parser import parse_document
from core.rag import normalize_contract_type, reload_statutes_cache
from core.splitter import split_clauses

_ROOT = Path(__file__).resolve().parent.parent.parent
_KNOWLEDGE_DIR = _ROOT / 'data' / 'knowledge'
_STATUTES_PATH = _KNOWLEDGE_DIR / 'statutes.json'
_TEMPLATES_DIR = _KNOWLEDGE_DIR / 'templates'
_BACKUP_DIR = _KNOWLEDGE_DIR / 'backup'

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


class StatuteBatchImportRequest(BaseModel):
    mode: Literal['append', 'replace'] = 'append'
    articles: list[StatuteItem] = Field(min_length=1)


class TemplateUpdateRequest(BaseModel):
    content: str = Field(min_length=1)


def _ensure_knowledge_dirs():
    _KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    _TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    _BACKUP_DIR.mkdir(parents=True, exist_ok=True)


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


def _validate_and_resolve_template_target(raw_type: str) -> tuple[str, str, Path]:
    """T52 架构约束 1：清洗校验模板类型参数防路径穿越，由后端安全拼接目标文件名与路径。

    规则：
        - 严禁包含 '/'、'\\'、'..' 等路径字符；
        - 仅允许中英文、数字与连字符（_SAFE_TYPE_RE），且 1 <= 长度 <= 32；
        - 自动归一化剥离尾部“合同”二字（如“租赁合同”->“租赁”）；
        - 内置类型映射为 TEMPLATE_MAPPING[key]，自定义类型固定拼接为 '标准{key}合同.md'。
    """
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

    # 1. 内置 3 套标准模板（is_builtin=True）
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

    # 2. 动态扫描目录下其余 *.md 自定义模板（is_builtin=False）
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

    @router.post('/statutes')
    def add_statute(
        item: StatuteItem,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """新增法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）。"""
        auth_mod.require_admin(user_payload)
        data = _load_statutes_raw()
        articles = data.get('articles', [])

        law = item.law.strip()
        article = item.article.strip()
        for ex in articles:
            if ex.get('law') == law and ex.get('article') == article:
                raise HTTPException(status_code=422, detail=f"法条已存在：{law} {article}（如需修改请使用编辑功能）")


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
            detail=json.dumps({'operation': 'add', 'title': item.title.strip()}, ensure_ascii=False),
        )

        return {'status': 'ok', 'message': f'法条 {law} {article} 已添加并刷新检索索引', 'entry': new_entry}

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
        """T52 上传 .docx/.pdf/.md/.txt 公司范本自动解析切分生成标准模板 Markdown。

        规格:
            1. require_admin 管理员守卫（非 admin 返 403）；
            2. type 清洗防路径穿越（仅允许中英文/数字/连字符，长度<=32，剥离尾部'合同'）；
            3. 文件大小 <= 5MB（超限 422），扩展名限 .docx/.pdf/.md/.txt；
            4. 写临时文件 -> parse_document 提取全文 -> split_clauses 切条款 ->
               每条冠 '# 第X条' 标准头拼 Markdown -> 原子写 templates/标准{type}合同.md
               （写前自动备份 + 审计 action='knowledge_update'）；
            5. 返回解析统计（条款数 clause_count / 总字数 char_count / 前 3 条预览 preview_clauses）。
        """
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

    return router