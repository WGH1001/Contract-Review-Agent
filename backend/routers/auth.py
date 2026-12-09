# -*- coding: utf-8 -*-
"""T23 / T29 / T42 / T50 · 登录、身份探测、密码设置/修改与公司智能体平台 SSO 路由：
- POST /api/auth/login    （支持 bcrypt 生产哈希校验 + 存量空哈希 DEMO_PASSWORDS/免密兼容 + must_change_password 提示）
- GET  /api/auth/me       （Bearer 身份探测）
- POST /api/auth/password （需登录态，设置或修改当前用户密码，已有哈希时强制校验 old_password）
- POST /api/auth/sso      （T50 公司智能体平台卡片跳转免密登录：SSO_SECRET 守卫 + HMAC-SHA256 验签 + 幂等建号）
"""
from datetime import datetime
import hashlib
import hmac
import os
import re
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func

from backend import auth as auth_mod
from backend import throttle as throttle_mod
from backend.database import _load_rules_yaml_bundle, get_session_factory
from backend.models import RuleConfig, Tenant, User
from backend.schemas import (
    AdminUserCreateRequest,
    AdminUserOut,
    AdminUserResetPasswordRequest,
    AdminUserUpdateRequest,
    AuditLogOut,  # noqa: F401  (审计契约同包导出)
    TenantCreateRequest,
    TenantOptionOut,
    TenantOut,
    TenantUpdateRequest,
)


# T29 预置演示账号密码映射：仅当数据库 user.password_hash 为空且请求体携带 password 时使用；
# 若 user.password_hash 非空，则强制走 T42 bcrypt.checkpw 校验（取代 DEMO_PASSWORDS）。
DEMO_PASSWORDS = {
    'specialist': '123456',
    'admin': 'admin123',
}

_VALID_ROLES = ('specialist', 'dept_admin', 'admin')
_USERNAME_RE = re.compile(r'^[A-Za-z0-9_.\-]{1,64}$')
_TENANT_CODE_RE = re.compile(r'^[A-Za-z0-9_\-]{1,64}$')


def _validate_username(raw_username: str) -> str:
    cleaned = (raw_username or '').strip()
    if not _USERNAME_RE.match(cleaned):
        raise HTTPException(
            status_code=422,
            detail='用户名仅允许 1~64 位字母、数字、下划线、点或短横线',
        )
    return cleaned


def _validate_password(raw_password: str) -> str:
    pw = (raw_password or '').strip()
    if len(pw) < 6:
        raise HTTPException(status_code=422, detail='密码长度不能少于 6 位')
    return pw


def _validate_role(raw_role: str) -> str:
    if raw_role not in _VALID_ROLES:
        raise HTTPException(
            status_code=422,
            detail=f"角色仅支持 {_VALID_ROLES}",
        )
    return raw_role


def _tenant_to_out(t: Tenant, user_count: int = 0) -> TenantOut:
    return TenantOut(
        id=t.id,
        code=t.code,
        name=t.name,
        is_active=bool(getattr(t, 'is_active', True)),
        user_count=int(user_count),
        created_at=t.created_at.isoformat() if getattr(t, 'created_at', None) else None,
        updated_at=t.updated_at.isoformat() if getattr(t, 'updated_at', None) else None,
    )


def _user_to_admin_out(u: User, tenant_names: dict[int, str]) -> AdminUserOut:
    return AdminUserOut(
        id=u.id,
        username=u.username,
        display_name=u.display_name or u.username,
        role=u.role,
        tenant_id=u.tenant_id,
        tenant_name=tenant_names.get(u.tenant_id, ''),
        is_active=bool(getattr(u, 'is_active', True)),
        last_login_at=u.last_login_at.isoformat() if getattr(u, 'last_login_at', None) else None,
        created_at=u.created_at.isoformat() if getattr(u, 'created_at', None) else None,
    )


def _init_tenant_rule_config(session, tenant_id: int) -> None:
    """为新建部门初始化默认 RuleConfig 行，避免首次打开红线配置为空。"""
    existing = session.query(RuleConfig).filter_by(tenant_id=tenant_id).first()
    if existing is not None:
        return
    meta_vals, _ = _load_rules_yaml_bundle()
    session.add(RuleConfig(
        tenant_id=tenant_id,
        penalty_max_pct=float(meta_vals['penalty_max_pct']),
        deposit_max_pct=float(meta_vals['deposit_max_pct']),
        payment_max_days=int(meta_vals['payment_max_days']),
        overdue_max_wanfen=float(meta_vals['overdue_max_wanfen']),
        our_side=str(meta_vals['our_side']),
        our_company='',
        our_city=str(meta_vals['our_city']),
        disabled_rule_ids=[],
        custom_rules=[],
    ))


def compute_sso_signature(sso_secret: str, username: str, role: str, tenant_id: int, exp: int) -> str:
    """计算 T50 通用 SSO 签名：HMAC-SHA256(key=SSO_SECRET, msg=f'{username}|{role}|{tenant_id}|{exp}') hex。"""
    msg = f"{username}|{role}|{tenant_id}|{exp}"
    return hmac.new(
        sso_secret.encode('utf-8'),
        msg.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()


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
            u_id = user.id
            u_name = user.username
            u_display = user.display_name
            u_role = user.role
            u_tenant_id = user.tenant_id
            u_pwd_hash = (user.password_hash or '').strip() if user.password_hash else ''
            u_active = bool(getattr(user, 'is_active', True))
            u_tv = int(getattr(user, 'token_version', 1) or 1)
            tenant = session.query(Tenant).filter_by(id=u_tenant_id).first()
            t_active = bool(getattr(tenant, 'is_active', True)) if tenant is not None else True
            t_name = tenant.name if tenant is not None else ''
        finally:
            session.close()

        # T53 登录防爆破：连续 5 次密码错误的账号锁定 5 分钟（校验前先检查）；
        # 用户不存在（上方 404）与格式错误（上方 422）均不计数。
        throttle_mod.check_locked(username)

        # T42 密码校验链
        if u_pwd_hash:
            if not isinstance(raw_password, str) or not auth_mod.verify_password(raw_password, u_pwd_hash):
                throttle_mod.record_failure(username)
                raise HTTPException(status_code=401, detail='用户名或密码错误')
            must_change_password = False
        else:
            if raw_password is not None and DEMO_PASSWORDS.get(username) != raw_password:
                throttle_mod.record_failure(username)
                raise HTTPException(status_code=401, detail='用户名或密码错误')
            must_change_password = True

        if not u_active:
            raise HTTPException(status_code=401, detail='该账号已被停用，请联系管理员')
        if not t_active:
            raise HTTPException(status_code=401, detail='所属部门已被停用，请联系管理员')

        throttle_mod.record_success(username)

        # 记录最近登录时间
        session_upd = session_factory()
        try:
            u_row = session_upd.query(User).filter_by(id=u_id).first()
            if u_row is not None:
                u_row.last_login_at = datetime.now()
                session_upd.commit()
        except Exception:
            session_upd.rollback()
        finally:
            session_upd.close()

        token = auth_mod.create_token(
            username=u_name,
            role=u_role,
            tenant_id=u_tenant_id,
            user_id=u_id,
            token_version=u_tv,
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
                'id': u_id,
                'username': u_name,
                'display_name': u_display,
                'role': u_role,
                'tenant_id': u_tenant_id,
                'tenant_name': t_name,
                'must_change_password': must_change_password,
            },
        }

    @router.post('/sso')
    def sso_login(body: dict):
        """T50 公司智能体平台 SSO 卡片跳转免密登录（通用 HMAC-SHA256 签名骨架）：

        规格:
            1. 架构侧硬约束 1：环境变量 SSO_SECRET 未配置（缺失或空白）时直接返回 503（防裸奔）；
            2. body = {'username': str, 'role': str, 'tenant_id': int, 'exp': int, 'sig': str}；
            3. exp 过期（< 当前 unix 时间戳）→ 401；
            4. sig != HMAC-SHA256(SSO_SECRET, f"{username}|{role}|{tenant_id}|{exp}").hexdigest() → 403；
            5. 架构侧硬约束 2（幂等建号）：username 已存在 → 直接匹配返回该用户；
               不存在 → 按平台参数自动创建 User（role/tenant_id 落库）；
            6. 调用 auth_mod.create_token 签发本系统 token，记录审计日志 action='sso_login'，
               返回 {'token', 'must_change_password', 'user'}（对齐 /api/auth/login 响应结构）。
        """
        sso_secret = os.environ.get('SSO_SECRET', '').strip()
        if not sso_secret:
            raise HTTPException(
                status_code=503,
                detail='SSO 单点登录未启用：服务端未配置环境变量 SSO_SECRET',
            )

        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail='请求体必须为 JSON 对象')

        raw_username = body.get('username')
        raw_role = body.get('role')
        raw_tenant_id = body.get('tenant_id')
        raw_exp = body.get('exp')
        raw_sig = body.get('sig')

        if not isinstance(raw_username, str) or not raw_username.strip():
            raise HTTPException(status_code=422, detail='username 不能为空')
        if not isinstance(raw_role, str) or raw_role.strip() not in _VALID_ROLES:
            raise HTTPException(
                status_code=422,
                detail="role 必须为 'specialist'、'dept_admin' 或 'admin'",
            )
        if raw_tenant_id is None or isinstance(raw_tenant_id, bool):
            raise HTTPException(status_code=422, detail='tenant_id 必须为整数')
        if raw_exp is None or isinstance(raw_exp, bool):
            raise HTTPException(status_code=422, detail='exp 必须为整数时间戳')
        if not isinstance(raw_sig, str) or not raw_sig.strip():
            raise HTTPException(status_code=422, detail='sig 签名不能为空')

        try:
            tenant_id = int(raw_tenant_id)
            exp = int(raw_exp)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail='tenant_id 与 exp 必须为有效整数') from exc

        username = raw_username.strip()
        role = raw_role.strip()
        sig = raw_sig.strip().lower()

        if exp < int(time.time()):
            raise HTTPException(status_code=401, detail='SSO 凭据已过期，请从公司智能体平台重新发起跳转')

        expected_sig = compute_sso_signature(sso_secret, username, role, tenant_id, exp).lower()
        if not hmac.compare_digest(expected_sig, sig):
            raise HTTPException(status_code=403, detail='SSO 签名校验失败，拒绝访问')

        raw_display = body.get('display_name')
        display_name = (
            raw_display.strip()
            if isinstance(raw_display, str) and raw_display.strip()
            else username
        )

        session = session_factory()
        try:
            user = session.query(User).filter_by(username=username).first()
            if user is None:
                tenant_obj = session.query(Tenant).filter_by(id=tenant_id).first()
                if tenant_obj is None:
                    tenant_obj = (
                        session.query(Tenant)
                        .filter(Tenant.is_active.is_(True))
                        .order_by(Tenant.id.asc())
                        .first()
                    )
                if tenant_obj is None:
                    tenant_obj = Tenant(
                        id=tenant_id,
                        code=f'dept_sso_{tenant_id}',
                        name=f'部门#{tenant_id}',
                        is_active=True,
                    )
                    session.add(tenant_obj)
                    session.flush()
                    _init_tenant_rule_config(session, tenant_obj.id)
                elif not bool(getattr(tenant_obj, 'is_active', True)):
                    raise HTTPException(status_code=401, detail='目标部门已被停用，无法完成 SSO 登录')

                user = User(
                    username=username,
                    display_name=display_name,
                    role=role,
                    tenant_id=tenant_obj.id,
                    is_active=True,
                    token_version=1,
                    last_login_at=datetime.now(),
                )
                session.add(user)
                session.commit()
                session.refresh(user)
                t_name = tenant_obj.name
            else:
                if not bool(getattr(user, 'is_active', True)):
                    raise HTTPException(status_code=401, detail='该账号已被停用，无法完成 SSO 登录')
                tenant_obj = session.query(Tenant).filter_by(id=user.tenant_id).first()
                if tenant_obj is not None and not bool(getattr(tenant_obj, 'is_active', True)):
                    raise HTTPException(status_code=401, detail='所属部门已被停用，无法完成 SSO 登录')
                user.last_login_at = datetime.now()
                session.commit()
                session.refresh(user)
                t_name = tenant_obj.name if tenant_obj is not None else ''

            u_id = user.id
            u_name = user.username
            u_display = user.display_name
            u_role = user.role
            u_tenant_id = user.tenant_id
            u_tv = int(getattr(user, 'token_version', 1) or 1)
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'SSO 登录建号失败：{exc}') from exc
        finally:
            session.close()

        token = auth_mod.create_token(
            username=u_name,
            role=u_role,
            tenant_id=u_tenant_id,
            user_id=u_id,
            token_version=u_tv,
        )
        auth_mod.record_audit(
            session_factory,
            user_name=u_name,
            role=u_role,
            tenant_id=u_tenant_id,
            action='sso_login',
            target=f'user:{u_name}',
        )
        return {
            'token': token,
            'must_change_password': False,
            'user': {
                'id': u_id,
                'username': u_name,
                'display_name': u_display,
                'role': u_role,
                'tenant_id': u_tenant_id,
                'tenant_name': t_name,
                'must_change_password': False,
            },
        }

    @router.get('/me')
    def me(user_payload: Optional[dict] = Depends(auth_mod.get_optional_user)):
        """返回当前身份：payload 有效 → {'id', 'username', 'display_name', 'role', 'tenant_id', 'tenant_name'}；
        无/坏 token → 401（本端点是身份探测点，宽松模式也必须明确 401 而非匿名）。"""
        if user_payload is None:
            raise HTTPException(
                status_code=401,
                detail='未登录或身份凭据无效，请提供有效的 Authorization: Bearer <token>',
            )
        uname = user_payload.get('sub')
        tid = user_payload.get('tenant_id')
        display_name = user_payload.get('display_name') or uname
        tenant_name = user_payload.get('tenant_name') or ''
        uid = user_payload.get('uid')

        if uid is None or not tenant_name:
            session = session_factory()
            try:
                u_row = session.query(User).filter_by(username=uname).first()
                if u_row is not None:
                    uid = u_row.id
                    display_name = u_row.display_name or u_row.username
                    tid = u_row.tenant_id
                if tid is not None:
                    t_row = session.query(Tenant).filter_by(id=int(tid)).first()
                    if t_row is not None:
                        tenant_name = t_row.name
            finally:
                session.close()

        return {
            'id': uid,
            'username': uname,
            'display_name': display_name,
            'role': user_payload.get('role'),
            'tenant_id': tid,
            'tenant_name': tenant_name,
        }

    @router.post('/password')
    def set_or_change_password(
        body: dict,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """设置或修改当前登录用户的密码（T42 / T79）：

        修改成功后自增 token_version 令其他设备旧会话失效，并签发返回新 token 供当前前端无缝刷新。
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
            user.token_version = int(getattr(user, 'token_version', 1) or 1) + 1
            u_id = user.id
            u_name = user.username
            u_role = user.role
            u_tenant_id = user.tenant_id
            u_tv = int(user.token_version)
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'修改密码失败：{exc}') from exc
        finally:
            session.close()

        new_token = auth_mod.create_token(
            username=u_name,
            role=u_role,
            tenant_id=u_tenant_id,
            user_id=u_id,
            token_version=u_tv,
        )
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
            'token': new_token,
        }

    # ── T79 部门/业务线管理与员工账号管理端点 ──────────────────────────────

    @router.get('/tenants/options', response_model=list[TenantOptionOut])
    def list_tenant_options(
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[登录用户] 获取所有活跃部门精简选项（供前端全站下拉与部门名映射使用）。"""
        auth_mod.require_user(user_payload)
        session = session_factory()
        try:
            tenants = (
                session.query(Tenant)
                .filter(Tenant.is_active.is_(True))
                .order_by(Tenant.id.asc())
                .all()
            )
            return [
                TenantOptionOut(id=t.id, code=t.code, name=t.name, label=t.name)
                for t in tenants
            ]
        finally:
            session.close()

    @router.get('/tenants', response_model=list[TenantOut])
    def list_tenants(
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[Admin] 列出全部业务部门（含停用部门与关联用户数）。"""
        auth_mod.require_admin(user_payload)
        session = session_factory()
        try:
            tenants = session.query(Tenant).order_by(Tenant.id.asc()).all()
            counts_rows = (
                session.query(User.tenant_id, func.count(User.id))
                .group_by(User.tenant_id)
                .all()
            )
            user_counts = {int(tid): int(cnt) for tid, cnt in counts_rows if tid is not None}
            return [_tenant_to_out(t, user_counts.get(t.id, 0)) for t in tenants]
        finally:
            session.close()

    @router.post('/tenants', response_model=TenantOut)
    def create_tenant(
        body: TenantCreateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[Admin] 新建业务部门并自动初始化默认 RuleConfig。"""
        admin = auth_mod.require_admin(user_payload)
        name = (body.name or '').strip()
        if not name:
            raise HTTPException(status_code=422, detail='部门名称不能为空')

        raw_code = (body.code or '').strip() if body.code is not None else ''
        if raw_code and not _TENANT_CODE_RE.match(raw_code):
            raise HTTPException(
                status_code=422,
                detail='部门编码仅允许 1~64 位字母、数字、下划线或短横线',
            )

        session = session_factory()
        try:
            dup_name = session.query(Tenant).filter_by(name=name).first()
            if dup_name is not None:
                raise HTTPException(status_code=409, detail=f'部门「{name}」已存在')

            if raw_code:
                dup_code = session.query(Tenant).filter_by(code=raw_code).first()
                if dup_code is not None:
                    raise HTTPException(status_code=409, detail=f'部门编码「{raw_code}」已存在')
                eff_code = raw_code
            else:
                seq = session.query(Tenant).count() + 1
                while session.query(Tenant).filter_by(code=f'dept_custom_{seq}').first() is not None:
                    seq += 1
                eff_code = f'dept_custom_{seq}'

            tenant = Tenant(
                code=eff_code,
                name=name,
                is_active=True,
                created_at=datetime.now(),
                updated_at=datetime.now(),
            )
            session.add(tenant)
            session.flush()
            _init_tenant_rule_config(session, tenant.id)
            session.commit()
            session.refresh(tenant)
            out = _tenant_to_out(tenant, 0)
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'新建部门失败：{exc}') from exc
        finally:
            session.close()

        auth_mod.record_audit(
            session_factory,
            user_name=str(admin.get('sub') or 'admin'),
            role=str(admin.get('role') or 'admin'),
            tenant_id=admin.get('tenant_id'),
            action='admin_create_tenant',
            target=f'tenant:{out.id}',
            detail=f'name={out.name}, code={out.code}',
        )
        return out

    @router.patch('/tenants/{tenant_id}', response_model=TenantOut)
    def update_tenant(
        tenant_id: int,
        body: TenantUpdateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[Admin] 重命名或启用/停用业务部门（含防自锁与末位超管保护护栏）。"""
        admin = auth_mod.require_admin(user_payload)
        session = session_factory()
        try:
            tenant = session.query(Tenant).filter_by(id=tenant_id).first()
            if tenant is None:
                raise HTTPException(status_code=404, detail='目标部门不存在')

            old_name = tenant.name
            was_active = bool(getattr(tenant, 'is_active', True))
            new_name = old_name
            if body.name is not None:
                new_name = body.name.strip()
                if not new_name:
                    raise HTTPException(status_code=422, detail='部门名称不能为空')
                dup = (
                    session.query(Tenant)
                    .filter(Tenant.name == new_name, Tenant.id != tenant_id)
                    .first()
                )
                if dup is not None:
                    raise HTTPException(status_code=409, detail=f'部门「{new_name}」已存在')

            new_active = was_active if body.is_active is None else bool(body.is_active)
            if was_active and not new_active:
                admin_tid = admin.get('tenant_id')
                if admin_tid is not None and int(admin_tid) == int(tenant_id):
                    raise HTTPException(
                        status_code=409,
                        detail='不能停用当前管理员自己所属的部门',
                    )
                other_active_admins = (
                    session.query(User)
                    .join(Tenant, User.tenant_id == Tenant.id)
                    .filter(
                        User.role == 'admin',
                        User.is_active.is_(True),
                        Tenant.is_active.is_(True),
                        Tenant.id != tenant_id,
                    )
                    .count()
                )
                if other_active_admins <= 0:
                    raise HTTPException(
                        status_code=409,
                        detail='系统至少需保留 1 名活跃管理员，无法停用该部门',
                    )

            tenant.name = new_name
            tenant.is_active = new_active
            tenant.updated_at = datetime.now()

            if was_active and not new_active:
                dept_users = session.query(User).filter_by(tenant_id=tenant_id).all()
                for du in dept_users:
                    du.token_version = int(getattr(du, 'token_version', 1) or 1) + 1

            user_cnt = session.query(User).filter_by(tenant_id=tenant_id).count()
            session.commit()
            session.refresh(tenant)
            out = _tenant_to_out(tenant, user_cnt)
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'更新部门失败：{exc}') from exc
        finally:
            session.close()

        auth_mod.record_audit(
            session_factory,
            user_name=str(admin.get('sub') or 'admin'),
            role=str(admin.get('role') or 'admin'),
            tenant_id=admin.get('tenant_id'),
            action='admin_update_tenant',
            target=f'tenant:{tenant_id}',
            detail=f'name={out.name}, is_active={out.is_active}',
        )
        return out

    @router.get('/users', response_model=list[AdminUserOut])
    def list_users(
        tenant_id: Optional[int] = None,
        role: Optional[str] = None,
        include_inactive: bool = True,
        keyword: Optional[str] = None,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[Admin] 查询平台员工账号列表（支持按部门/角色/状态/关键字过滤）。"""
        auth_mod.require_admin(user_payload)
        session = session_factory()
        try:
            tenant_names = {t.id: t.name for t in session.query(Tenant).all()}
            query = session.query(User)
            if tenant_id is not None:
                query = query.filter(User.tenant_id == tenant_id)
            if role is not None and role.strip():
                query = query.filter(User.role == role.strip())
            if not include_inactive:
                query = query.filter(User.is_active.is_(True))
            users = query.order_by(User.id.asc()).all()
            kw = (keyword or '').strip().lower()
            out_list = []
            for u in users:
                tname = tenant_names.get(u.tenant_id, '')
                if kw:
                    hay = f"{u.username} {u.display_name or ''} {tname}".lower()
                    if kw not in hay:
                        continue
                out_list.append(_user_to_admin_out(u, tenant_names))
            return out_list
        finally:
            session.close()

    @router.post('/users', response_model=AdminUserOut)
    def create_user(
        body: AdminUserCreateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[Admin] 新建员工账号并归属指定部门与角色。"""
        admin = auth_mod.require_admin(user_payload)
        username = _validate_username(body.username)
        password = _validate_password(body.password)
        role = _validate_role(body.role)
        display_name = (body.display_name or '').strip() or username

        session = session_factory()
        try:
            tenant = session.query(Tenant).filter_by(id=body.tenant_id).first()
            if tenant is None:
                raise HTTPException(status_code=404, detail='目标所属部门不存在')
            if not bool(getattr(tenant, 'is_active', True)):
                raise HTTPException(status_code=409, detail='目标所属部门已停用，无法归入新账号')

            existing = session.query(User).filter_by(username=username).first()
            if existing is not None:
                raise HTTPException(status_code=409, detail=f'用户名「{username}」已存在')

            now = datetime.now()
            user = User(
                username=username,
                display_name=display_name,
                role=role,
                tenant_id=tenant.id,
                password_hash=auth_mod.hash_password(password),
                is_active=True,
                token_version=1,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            session.commit()
            session.refresh(user)
            out = _user_to_admin_out(user, {tenant.id: tenant.name})
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'新建账号失败：{exc}') from exc
        finally:
            session.close()

        auth_mod.record_audit(
            session_factory,
            user_name=str(admin.get('sub') or 'admin'),
            role=str(admin.get('role') or 'admin'),
            tenant_id=admin.get('tenant_id'),
            action='admin_create_user',
            target=f'user:{out.username}',
            detail=f'role={out.role}, tenant_id={out.tenant_id}',
        )
        return out

    @router.patch('/users/{user_id}', response_model=AdminUserOut)
    def update_user(
        user_id: int,
        body: AdminUserUpdateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[Admin] 修改员工姓名、所属部门、角色或启停状态（含双护栏与 token_version 失效）。"""
        admin = auth_mod.require_admin(user_payload)
        session = session_factory()
        try:
            target_user = session.query(User).filter_by(id=user_id).first()
            if target_user is None:
                raise HTTPException(status_code=404, detail='目标用户不存在')

            old_role = target_user.role
            old_active = bool(getattr(target_user, 'is_active', True))
            old_tenant_id = target_user.tenant_id

            new_role = old_role if body.role is None else _validate_role(body.role)
            new_active = old_active if body.is_active is None else bool(body.is_active)
            new_tenant_id = old_tenant_id

            if body.tenant_id is not None and int(body.tenant_id) != int(old_tenant_id):
                target_tenant = session.query(Tenant).filter_by(id=int(body.tenant_id)).first()
                if target_tenant is None:
                    raise HTTPException(status_code=404, detail='目标所属部门不存在')
                if not bool(getattr(target_tenant, 'is_active', True)):
                    raise HTTPException(status_code=409, detail='目标所属部门已停用，无法调入账号')
                new_tenant_id = target_tenant.id

            # 护栏 1：系统至少保留 1 名活跃超级管理员（且所属部门须处于启用状态）
            old_tenant = session.query(Tenant).filter_by(id=old_tenant_id).first()
            old_tenant_active = bool(getattr(old_tenant, 'is_active', True)) if old_tenant is not None else False
            was_active_admin = old_role == 'admin' and old_active and old_tenant_active
            will_lose_active_admin = (not new_active) or (new_role != 'admin')
            if was_active_admin and will_lose_active_admin:
                active_admin_count = (
                    session.query(User)
                    .join(Tenant, User.tenant_id == Tenant.id)
                    .filter(
                        User.role == 'admin',
                        User.is_active.is_(True),
                        Tenant.is_active.is_(True),
                    )
                    .count()
                )
                if active_admin_count <= 1:
                    raise HTTPException(
                        status_code=409,
                        detail='系统至少需保留 1 名活跃管理员，无法禁用或降级最后一名管理员',
                    )

            # 护栏 2：禁止管理员禁用或降级自己
            admin_uname = str(admin.get('sub') or '').strip()
            if admin_uname and target_user.username == admin_uname and (
                not new_active or new_role != old_role
            ):
                raise HTTPException(
                    status_code=409,
                    detail='不能禁用自己或降级/更改自己的管理员角色',
                )

            if body.display_name is not None:
                cleaned = body.display_name.strip()
                target_user.display_name = cleaned or target_user.username
            target_user.role = new_role
            target_user.tenant_id = new_tenant_id
            target_user.is_active = new_active
            target_user.updated_at = datetime.now()

            if (new_active != old_active) or (new_role != old_role) or (new_tenant_id != old_tenant_id):
                target_user.token_version = int(getattr(target_user, 'token_version', 1) or 1) + 1

            session.commit()
            session.refresh(target_user)
            tenant_names = {t.id: t.name for t in session.query(Tenant).all()}
            out = _user_to_admin_out(target_user, tenant_names)
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'更新账号失败：{exc}') from exc
        finally:
            session.close()

        auth_mod.record_audit(
            session_factory,
            user_name=str(admin.get('sub') or 'admin'),
            role=str(admin.get('role') or 'admin'),
            tenant_id=admin.get('tenant_id'),
            action='admin_update_user',
            target=f'user:{out.username}',
            detail=f'role={out.role}, tenant_id={out.tenant_id}, is_active={out.is_active}',
        )
        return out

    @router.post('/users/{user_id}/reset-password')
    def reset_user_password(
        user_id: int,
        body: AdminUserResetPasswordRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """[Admin] 管理员为指定账号重置登录密码（审计绝不记录明文或哈希）。"""
        admin = auth_mod.require_admin(user_payload)
        new_pw = _validate_password(body.new_password)

        session = session_factory()
        try:
            target_user = session.query(User).filter_by(id=user_id).first()
            if target_user is None:
                raise HTTPException(status_code=404, detail='目标用户不存在')
            target_user.password_hash = auth_mod.hash_password(new_pw)
            target_user.token_version = int(getattr(target_user, 'token_version', 1) or 1) + 1
            target_user.updated_at = datetime.now()
            target_uname = target_user.username
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'重置密码失败：{exc}') from exc
        finally:
            session.close()

        throttle_mod.reset_login_throttle(target_uname)
        auth_mod.record_audit(
            session_factory,
            user_name=str(admin.get('sub') or 'admin'),
            role=str(admin.get('role') or 'admin'),
            tenant_id=admin.get('tenant_id'),
            action='admin_reset_password',
            target=f'user:{target_uname}',
        )
        return {'ok': True, 'message': f'已重置账号「{target_uname}」的登录密码'}

    return router