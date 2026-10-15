# -*- coding: utf-8 -*-
"""T23 · 登录与身份路由：POST /api/auth/login + GET /api/auth/me。

本地演示模式（架构决策见 backend/auth.py）：登录 = 用户名即身份（users 表
无密码字段，对应前端"角色选择登录门"）；token 为 HMAC 轻量签名（auth.py
已定桩实现），LoginResponse 含 token 与用户信息。
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from backend import auth as auth_mod
from backend.database import get_session_factory
from backend.models import User
from backend.schemas import AuditLogOut  # noqa: F401  (审计契约同包导出)


def create_auth_router(session_factory) -> APIRouter:
    """构建登录路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/auth', tags=['auth'])

    @router.post('/login')
    def login(body: dict):
        """登录（用户名即身份，演示模式）：

        规格:
            1. body = {'username': str}——username 缺失/空白 422；
            2. users 表按 username 精确查询，不存在 404（人话：
               "用户不存在，请使用系统预设账号（specialist / admin）登录"）；
            3. auth_mod.create_token(username, role, tenant_id) 签发；
            4. 审计留痕：auth_mod.record_audit(session_factory, username,
               role, tenant_id, action='login', target=f'user:{username}')；
            5. 返回 {'token': str, 'user': {'username', 'display_name',
               'role', 'tenant_id'}}。
        """
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail='请求体必须为 JSON 对象')
        raw_username = body.get('username')
        if not isinstance(raw_username, str) or not raw_username.strip():
            raise HTTPException(status_code=422, detail='username 不能为空')
        username = raw_username.strip()

        session = session_factory()
        try:
            user = session.query(User).filter_by(username=username).first()
            if user is None:
                raise HTTPException(
                    status_code=404,
                    detail='用户不存在，请使用系统预设账号（specialist / admin）登录',
                )
            u_name = user.username
            u_display = user.display_name
            u_role = user.role
            u_tenant_id = user.tenant_id
        finally:
            session.close()

        token = auth_mod.create_token(
            username=u_name,
            role=u_role,
            tenant_id=u_tenant_id,
        )
        auth_mod.record_audit(
            session_factory,
            user_name=u_name,
            role=u_role,
            tenant_id=u_tenant_id,
            action='login',
            target=f'user:{u_name}',
        )
        return {
            'token': token,
            'user': {
                'username': u_name,
                'display_name': u_display,
                'role': u_role,
                'tenant_id': u_tenant_id,
            },
        }

    @router.get('/me')
    def me(user_payload: Optional[dict] = Depends(auth_mod.get_optional_user)):
        """返回当前身份：payload 有效 → {'username': sub, 'role',
        'tenant_id'}；无/坏 token → 401（本端点是身份探测点，宽松模式也
        必须明确 401 而非匿名）。"""
        if user_payload is None:
            raise HTTPException(
                status_code=401,
                detail='未登录或身份凭据无效，请提供有效的 Authorization: Bearer <token>',
            )
        return {
            'username': user_payload.get('sub'),
            'role': user_payload.get('role'),
            'tenant_id': user_payload.get('tenant_id'),
        }

    return router