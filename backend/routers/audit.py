# -*- coding: utf-8 -*-
"""T23 · 审计日志查询路由：GET /api/audit/logs（管理员专属）。

数据源：audit_logs 表（T19 建；写入口 = 各端点 record_audit + main.py
审计 middleware 对 POST/PUT/DELETE /api/* 自动埋点）。
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from backend import auth as auth_mod
from backend.models import AuditLog
from backend.schemas import AuditLogOut


def create_audit_router(session_factory) -> APIRouter:
    """构建审计查询路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/audit', tags=['audit'])

    def _log_to_out(row: AuditLog) -> AuditLogOut:
        created_iso = (
            row.created_at.isoformat()
            if getattr(row, 'created_at', None) is not None
            else None
        )
        return AuditLogOut(
            id=row.id,
            user_name=row.user_name,
            role=row.role,
            tenant_id=row.tenant_id,
            action=row.action,
            target=row.target,
            detail=row.detail,
            created_at=created_iso,
        )

    @router.get('/logs')
    def list_audit_logs(user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
                        user_name: str = None, action: str = None,
                        tenant_id: int = None, page: int = 1, page_size: int = 20):
        """审计日志分页查询（管理员专属）：

        规格:
            1. auth_mod.require_admin(user_payload) 守卫（401/403）；
            2. user_name/action 精确过滤、tenant_id 过滤、id 倒序、
               page/page_size 分页（page_size<=100 非法 422）；
            3. 返回 {'total': int, 'items': [AuditLogOut,...]}
               （created_at 转 ISO 字符串）。
        """
        auth_mod.require_admin(user_payload)

        if page < 1 or page_size < 1 or page_size > 100:
            raise HTTPException(
                status_code=422,
                detail='分页参数非法：要求 page >= 1 且 1 <= page_size <= 100',
            )

        session = session_factory()
        try:
            query = session.query(AuditLog)
            if user_name is not None and user_name.strip():
                query = query.filter(AuditLog.user_name == user_name.strip())
            if action is not None and action.strip():
                query = query.filter(AuditLog.action == action.strip())
            if tenant_id is not None:
                query = query.filter(AuditLog.tenant_id == tenant_id)

            total = query.count()
            offset = (page - 1) * page_size
            rows = (
                query.order_by(AuditLog.id.desc())
                .offset(offset)
                .limit(page_size)
                .all()
            )
            return {
                'total': total,
                'items': [_log_to_out(r) for r in rows],
            }
        finally:
            session.close()

    return router