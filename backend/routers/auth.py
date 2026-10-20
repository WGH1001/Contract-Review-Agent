# -*- coding: utf-8 -*-
"""T23 / T29 / T42 · 登录、身份探测与密码设置/修改路由：
- POST /api/auth/login    （支持 bcrypt 生产哈希校验 + 存量空哈希 DEMO_PASSWORDS/免密兼容 + must_change_password 提示）
- GET  /api/auth/me       （Bearer 身份探测）
- POST /api/auth/password （需登录态，设置或修改当前用户密码，已有哈希时强制校验 old_password）
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from backend import auth as auth_mod
from backend.database import get_session_factory
from backend.models import User
from backend.schemas import AuditLogOut  # noqa: F401  (审计契约同包导出)


# T29 预置演示账号密码映射：仅当数据库 user.password_hash 为空且请求体携带 password 时使用；
# 若 user.password_hash 非空，则强制走 T42 bcrypt.checkpw 校验（取代 DEMO_PASSWORDS）。
DEMO_PASSWORDS = {
    'specialist': '123456',
    'admin': 'admin123',
}


def create_auth_router(session_factory) -> APIRouter:
    """构建登录与密码管理路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/auth', tags=['auth'])

    @router.post('/login')
    def login(body: dict):
        """登录（T42 bcrypt 优先 + T29 演示密码/免密向后兼容）：

        规格:
            1. body = {'username': str, 'password'?: str|None}——username 缺失/空白 422；
            2. users 表按 username 精确查询，不存在 404（人话：
               "用户不存在，请使用系统预设账号（specialist / admin）登录"）；
            3. 密码校验优先级（T42）：
               a) 若 user.password_hash 非空：必须携带非空 password 且通过
                  auth_mod.verify_password(raw_password, user.password_hash)（bcrypt.checkpw），
                  否则 401（"用户名或密码错误"）；登录成功后 must_change_password = False；
               b) 若 user.password_hash 为空（存量演示账号）：沿用 T29 逻辑——携带非 None
                  的 password 时比对 DEMO_PASSWORDS，不匹配 401；未携带或为 None 时免密通过；
                  登录成功后附 must_change_password = True 提示首次登录改密；
            4. auth_mod.create_token(username, role, tenant_id) 签发；
            5. 审计留痕：action='login', target=f'user:{username}'；
            6. 返回 {'token': str, 'must_change_password': bool,
               'user': {'username', 'display_name', 'role', 'tenant_id', 'must_change_password'}}。
        """
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail='请求体必须为 JSON 对象')
        raw_username = body.get('username')
        if not isinstance(raw_username, str) or not raw_username.strip():
            raise HTTPException(status_code=422, detail='username 不能为空')
        username = raw_username.strip()
        raw_password = body.get('password')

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
            u_pwd_hash = (user.password_hash or '').strip() if user.password_hash else ''
        finally:
            session.close()

        # T42 密码校验链
        if u_pwd_hash:
            if not isinstance(raw_password, str) or not auth_mod.verify_password(raw_password, u_pwd_hash):
                raise HTTPException(status_code=401, detail='用户名或密码错误')
            must_change_password = False
        else:
            if raw_password is not None and DEMO_PASSWORDS.get(username) != raw_password:
                raise HTTPException(status_code=401, detail='用户名或密码错误')
            must_change_password = True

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
            'must_change_password': must_change_password,
            'user': {
                'username': u_name,
                'display_name': u_display,
                'role': u_role,
                'tenant_id': u_tenant_id,
                'must_change_password': must_change_password,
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

    @router.post('/password')
    def set_or_change_password(
        body: dict,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """设置或修改当前登录用户的密码（T42）：

        请求体:
            {'new_password': str, 'old_password'?: str}
        行为:
            1. 需登录态（Authorization: Bearer <token>），未登录返 401；
            2. new_password 必填且去除首尾空白后长度 >= 6，否则返 422；
            3. 若当前用户在库中已有非空 password_hash，则必须提供正确的 old_password
               并通过 bcrypt 校验，否则返 401（"原密码错误"）；
               若 password_hash 为空（首次设置密码），不强制要求 old_password；
            4. 将 new_password 经 bcrypt 哈希写入 users.password_hash，记录审计日志
               action='change_password'；
            5. 返回 {'status': 'ok', 'username': str, 'must_change_password': False}。
        """
        if user_payload is None:
            raise HTTPException(
                status_code=401,
                detail='未登录或身份凭据无效，请提供有效的 Authorization: Bearer <token>',
            )
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail='请求体必须为 JSON 对象')

        raw_new = body.get('new_password')
        if not isinstance(raw_new, str) or not raw_new.strip():
            raise HTTPException(status_code=422, detail='new_password 不能为空')
        new_password = raw_new.strip()
        if len(new_password) < 6:
            raise HTTPException(status_code=422, detail='new_password 长度不能少于 6 位')

        raw_old = body.get('old_password')
        username = str(user_payload.get('sub') or '').strip()

        session = session_factory()
        try:
            user = session.query(User).filter_by(username=username).first()
            if user is None:
                raise HTTPException(status_code=404, detail=f'未找到当前登录用户：{username}')

            existing_hash = (user.password_hash or '').strip() if user.password_hash else ''
            if existing_hash:
                if not isinstance(raw_old, str) or not auth_mod.verify_password(raw_old, existing_hash):
                    raise HTTPException(status_code=401, detail='原密码错误')

            user.password_hash = auth_mod.hash_password(new_password)
            u_name = user.username
            u_role = user.role
            u_tenant_id = user.tenant_id
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'修改密码失败：{exc}') from exc
        finally:
            session.close()

        auth_mod.record_audit(
            session_factory,
            user_name=u_name,
            role=u_role,
            tenant_id=u_tenant_id,
            action='change_password',
            target=f'user:{u_name}',
        )
        return {
            'status': 'ok',
            'username': u_name,
            'must_change_password': False,
        }

    return router