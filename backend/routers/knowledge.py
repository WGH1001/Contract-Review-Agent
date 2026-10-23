# -*- coding: utf-8 -*-
"""T49 · 法条与标准模板知识库管理路由：/api/knowledge。

支持：
1. GET  /api/knowledge/statutes       查询法条列表（登录用户可用，支持关键词与法典筛选）
2. POST /api/knowledge/statutes       新增法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
3. PUT  /api/knowledge/statutes       更新法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
4. DELETE /api/knowledge/statutes     删除法条（管理员守卫，原子写 + 自动备份 + BM25 热刷新 + 审计留痕）
5. POST /api/knowledge/statutes/batch 批量导入法条包（管理员守卫，支持 append 或 replace 模式）
6. GET  /api/knowledge/templates      获取标准模板列表与元信息
7. GET  /api/knowledge/templates/{template_key} 获取指定模板 Markdown 源码
8. PUT  /api/knowledge/templates/{template_key} 更新指定模板 Markdown 源码（管理员守卫，原子写 + 自动备份 + 审计留痕）
"""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend import auth as auth_mod
from core.rag import reload_statutes_cache

_ROOT = Path(__file__).resolve().parent.parent.parent
_KNOWLEDGE_DIR = _ROOT / 'data' / 'knowledge'
_STATUTES_PATH = _KNOWLEDGE_DIR / 'statutes.json'
_TEMPLATES_DIR = _KNOWLEDGE_DIR / 'templates'
_BACKUP_DIR = _KNOWLEDGE_DIR / 'backup'

TEMPLATE_MAPPING = {
    '采购': '标准采购合同.md',
    '销售': '标准销售合同.md',
    'NDA': '标准NDA.md',
}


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
        """获取系统标准合同模板清单。"""
        _ensure_knowledge_dirs()
        items = []
        for key, fname in TEMPLATE_MAPPING.items():
            fpath = _TEMPLATES_DIR / fname
            updated_at = None
            size_bytes = 0
            exists = fpath.exists()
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
            })
        return {'items': items}

    @router.get('/templates/{template_key}')
    def get_template_detail(
        template_key: str,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """获取指定标准模板的 Markdown 源码。"""
        _ensure_knowledge_dirs()
        if template_key not in TEMPLATE_MAPPING:
            raise HTTPException(status_code=404, detail=f"未找到模板类型：{template_key}，可选为：{list(TEMPLATE_MAPPING.keys())}")
        fname = TEMPLATE_MAPPING[template_key]
        fpath = _TEMPLATES_DIR / fname
        if not fpath.exists():
            raise HTTPException(status_code=404, detail=f"模板文件不存在：{fname}")
        try:
            content = fpath.read_text(encoding='utf-8')
            updated_at = datetime.fromtimestamp(fpath.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            return {
                'type': template_key,
                'filename': fname,
                'content': content,
                'updated_at': updated_at,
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
        if template_key not in TEMPLATE_MAPPING:
            raise HTTPException(status_code=404, detail=f"未知模板类型：{template_key}")

        fname = TEMPLATE_MAPPING[template_key]
        fpath = _TEMPLATES_DIR / fname

        _atomic_write_text(fpath, req.content, backup_prefix='template')

        auth_mod.record_audit(
            session_factory,
            user_name=user_payload.get('sub', 'admin'),
            role=user_payload.get('role', 'admin'),
            tenant_id=user_payload.get('tenant_id'),
            action='knowledge_update',
            target=f"template:{template_key}",
            detail=json.dumps({'filename': fname, 'bytes': len(req.content.encode('utf-8'))}, ensure_ascii=False),
        )

        return {'status': 'ok', 'message': f'标准模板《{fname.replace(".md", "")}》已更新并生效'}

    return router