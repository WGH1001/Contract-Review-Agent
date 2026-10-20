# -*- coding: utf-8 -*-
"""T44 · 问答历史会话路由（多轮对话持久化 + 历史侧栏数据源）。

租户隔离红线：tenant_id / username 一律取自 token 解析结果，绝不信任前端
传参；跨租户访问一律 404（不泄露存在性）。列表按 updated_at 倒序且轻量化
（不含 messages），详情接口才返回完整多轮消息。
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from backend.auth import get_optional_user
from backend.models import QaSession
from backend.schemas import QaSessionCreate, QaSessionUpdate


def _derive_title(messages: list, fallback: str = '新对话') -> str:
    """标题自动取首条 user 消息前 30 字；无 user 消息用 fallback。"""
    for m in messages or []:
        if isinstance(m, dict) and m.get('role') == 'user' and str(m.get('text') or '').strip():
            return str(m['text']).strip()[:30]
    return fallback


def _detail_dict(row: QaSession) -> dict:
    return {
        'id': row.id,
        'task_id': row.task_id,
        'tenant_id': row.tenant_id,
        'username': row.username,
        'title': row.title,
        'messages': row.messages or [],
        'message_count': len(row.messages or []),
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def _meta_dict(row: QaSession) -> dict:
    d = _detail_dict(row)
    d.pop('messages', None)
    return d


def _require_user(user: Optional[dict]) -> tuple[int, str]:
    """登录守卫：返回 (tenant_id, username)；未登录 401。"""
    if user is None:
        raise HTTPException(status_code=401, detail='需要登录后访问（Authorization: Bearer <token>）')
    # token payload 的用户名字段为 sub（verify_token 签发口径）
    username = str(user.get('username') or user.get('sub') or '')
    return int(user.get('tenant_id')), username


def create_qa_sessions_router(session_factory):
    router = APIRouter(prefix='/api/qa/sessions', tags=['qa-sessions'])

    @router.get('')
    def list_sessions(task_id: Optional[int] = None, user: Optional[dict] = Depends(get_optional_user)):
        """历史会话列表（本租户强制隔离，updated_at 倒序，轻量化不含 messages）。"""
        tenant_id, _ = _require_user(user)
        session = session_factory()
        try:
            q = session.query(QaSession).filter_by(tenant_id=tenant_id)
            if task_id is not None:
                q = q.filter_by(task_id=task_id)
            rows = (q.order_by(QaSession.updated_at.desc(), QaSession.id.desc())
                    .limit(200).all())
            return [_meta_dict(r) for r in rows]
        finally:
            session.close()

    @router.get('/{session_id}')
    def get_session(session_id: int, user: Optional[dict] = Depends(get_optional_user)):
        """会话详情（含完整多轮 messages）。"""
        tenant_id, _ = _require_user(user)
        session = session_factory()
        try:
            row = session.query(QaSession).filter_by(id=session_id, tenant_id=tenant_id).first()
            if row is None:
                raise HTTPException(status_code=404, detail='会话不存在或无权访问')
            return _detail_dict(row)
        finally:
            session.close()

    @router.post('')
    def create_session(payload: QaSessionCreate, user: Optional[dict] = Depends(get_optional_user)):
        """新建会话；title 缺省时自动取首条 user 消息前 30 字（title_custom=False）。"""
        tenant_id, username = _require_user(user)
        explicit_title = (payload.title or '').strip()
        session = session_factory()
        try:
            row = QaSession(
                task_id=payload.task_id,
                tenant_id=tenant_id,
                username=username,
                title=explicit_title or _derive_title(payload.messages),
                title_custom=bool(explicit_title),
                messages=payload.messages or [],
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _detail_dict(row)
        finally:
            session.close()

    @router.put('/{session_id}')
    def update_session(session_id: int, payload: QaSessionUpdate,
                       user: Optional[dict] = Depends(get_optional_user)):
        """更新会话：显式传 title → 视为用户重命名（title_custom=True，此后不再
        被自动取名覆盖）；未自定义过且只传 messages → 自动重取首问标题。"""
        tenant_id, _ = _require_user(user)
        session = session_factory()
        try:
            row = session.query(QaSession).filter_by(id=session_id, tenant_id=tenant_id).first()
            if row is None:
                raise HTTPException(status_code=404, detail='会话不存在或无权访问')
            if payload.messages is not None:
                row.messages = payload.messages
            if payload.title is not None and payload.title.strip():
                row.title = payload.title.strip()[:200]
                row.title_custom = True
            elif payload.messages is not None and not row.title_custom:
                row.title = _derive_title(payload.messages, fallback=row.title)
            session.commit()
            session.refresh(row)
            return _detail_dict(row)
        finally:
            session.close()

    @router.delete('/{session_id}')
    def delete_session(session_id: int, user: Optional[dict] = Depends(get_optional_user)):
        """删除单条会话（本租户隔离）。"""
        tenant_id, _ = _require_user(user)
        session = session_factory()
        try:
            row = session.query(QaSession).filter_by(id=session_id, tenant_id=tenant_id).first()
            if row is None:
                raise HTTPException(status_code=404, detail='会话不存在或无权访问')
            session.delete(row)
            session.commit()
            return {'ok': True, 'deleted_id': session_id}
        finally:
            session.close()

    return router
