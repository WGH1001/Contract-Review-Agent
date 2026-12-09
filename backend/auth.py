# -*- coding: utf-8 -*-
"""T23 / T42 · 鉴权与审计基础设施（HMAC-SHA256 令牌 + bcrypt 密码哈希校验 + 生产密钥守卫）。

设计决策：
    1. 令牌：token = HMAC-SHA256 自实现轻量签名（结构类 JWT：
       base64url(payload_json) + '.' + hmac_hex），不引入 pyjwt；
    2. 密码体系（T42）：引入 bcrypt 哈希存储与校验（hash_password / verify_password）；
       User.password_hash 为空时保持演示免密/DEMO_PASSWORDS 兼容，非空时强制走 bcrypt 校验；
    3. 宽松鉴权（T23 口径）：业务端点默认不强制登录（既有测试零回归红线），
       强制鉴权由 REQUIRE_AUTH=1 环境变量开启；
    4. 密钥守卫（T42）：环境变量 AUTH_SECRET 缺失时启动发出强警告；
       开发默认密钥 dev-secret-contract-review-agent 仅允许在 DEBUG=1（默认开发态）下使用，
       当显式设置 DEBUG=0/false 且未配置 AUTH_SECRET 时抛出 RuntimeError 阻断。
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import time
from typing import Optional
import warnings

import bcrypt
from fastapi import Header, HTTPException, Request

logger = logging.getLogger(__name__)

_TOKEN_TTL_SECONDS = 12 * 3600   # token 有效期 12 小时
_DEV_DEFAULT_SECRET = 'dev-secret-contract-review-agent'
_SECRET = os.environ.get('AUTH_SECRET', _DEV_DEFAULT_SECRET)


def _check_startup_secret_warning() -> None:
    """模块加载时检查 AUTH_SECRET 环境变量，缺失时打印强安全警告。"""
    env_sec = os.environ.get('AUTH_SECRET', '').strip()
    if not env_sec:
        msg = (
            "[SECURITY WARNING] 未配置环境变量 AUTH_SECRET，当前使用开发默认密钥！"
            "生产环境部署请务必配置独立的 AUTH_SECRET（开发默认密钥仅允许在 DEBUG=1 时启用）。"
        )
        logger.warning(msg)
        warnings.warn(msg, UserWarning, stacklevel=2)


_check_startup_secret_warning()


def get_auth_secret() -> str:
    """获取当前生效的 HMAC 签名密钥。

    规则：
        1. 若环境变量 AUTH_SECRET 非空，直接采用；
        2. 若模块级 _SECRET 被外部显式覆盖为非默认值，采用 _SECRET；
        3. 若未设置 AUTH_SECRET：检查环境变量 DEBUG（缺省 '1' 兼容本地与单测），
           若 DEBUG 显式设为 '0'/'false'/'no'/'off' 则抛出 RuntimeError 拒绝启动/签发；
           否则返回开发默认密钥 _DEV_DEFAULT_SECRET。
    """
    env_sec = os.environ.get('AUTH_SECRET', '').strip()
    if env_sec:
        # T53 强化：显式把 AUTH_SECRET 设为开发默认值同样视为未配置——
        # 生产态（DEBUG=0）下阻断，防止"照抄文档默认值"的伪安全配置。
        if env_sec == _DEV_DEFAULT_SECRET:
            debug_flag0 = os.environ.get('DEBUG', '1').strip().lower()
            if debug_flag0 in ('0', 'false', 'no', 'off'):
                raise RuntimeError(
                    "AUTH_SECRET 被显式设置为开发默认值，且 DEBUG 已关闭——"
                    "生产环境严禁使用开发默认密钥！"
                )
        return env_sec
    if _SECRET and _SECRET != _DEV_DEFAULT_SECRET:
        return _SECRET
    debug_flag = os.environ.get('DEBUG', '1').strip().lower()
    if debug_flag in ('0', 'false', 'no', 'off'):
        raise RuntimeError(
            "未配置环境变量 AUTH_SECRET，且 DEBUG 已关闭（非 DEBUG=1 模式），"
            "生产环境严禁使用开发默认密钥！"
        )
    return _DEV_DEFAULT_SECRET


def hash_password(plain_password: str) -> str:
    """使用 bcrypt 对明文密码进行加盐哈希，返回 UTF-8 哈希字符串（$2b$...）。"""
    if not isinstance(plain_password, str) or not plain_password.strip():
        raise ValueError("密码不能为空白字符串")
    hashed = bcrypt.hashpw(plain_password.encode('utf-8'), bcrypt.gensalt())
    return hashed.decode('utf-8')


def verify_password(plain_password: Optional[str], password_hash: Optional[str]) -> bool:
    """使用 bcrypt.checkpw 校验明文密码与数据库 password_hash 是否匹配。"""
    if not plain_password or not isinstance(plain_password, str):
        return False
    if not password_hash or not isinstance(password_hash, str):
        return False
    try:
        return bool(
            bcrypt.checkpw(
                plain_password.encode('utf-8'),
                password_hash.encode('utf-8'),
            )
        )
    except Exception:
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _b64url_decode(data: str) -> bytes:
    padding = '=' * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _sign(payload_b64: str) -> str:
    secret = get_auth_secret()
    return hmac.new(secret.encode('utf-8'), payload_b64.encode('utf-8'),
                    hashlib.sha256).hexdigest()


def create_token(username: str, role: str, tenant_id: int = None,
                 expires_hours: int = None, user_id: int = None,
                 token_version: int = None) -> str:
    """签发身份 token：base64url(payload).hmac_hex。

    payload = {'sub': username, 'role': 'specialist'|'dept_admin'|'admin',
               'tenant_id': int|None, 'exp': unix 时间戳,
               可选 'uid': int, 'tv': int}
    expires_hours 缺省 12 小时（_TOKEN_TTL_SECONDS）。
    """
    ttl = int(expires_hours * 3600) if expires_hours else _TOKEN_TTL_SECONDS
    payload = {
        'sub': str(username),
        'role': str(role),
        'tenant_id': int(tenant_id) if tenant_id is not None else None,
        'exp': int(time.time()) + ttl,
    }
    if user_id is not None:
        payload['uid'] = int(user_id)
    if token_version is not None:
        payload['tv'] = int(token_version)
    payload_b64 = _b64url_encode(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
    return f"{payload_b64}.{_sign(payload_b64)}"


def verify_token(token: str) -> Optional[dict]:
    """校验 token：签名比对（恒时比较）+ 过期检查。

    返回 payload dict（含 sub/role/tenant_id/exp）；无效/过期/格式非法
    返回 None（不抛异常——宽松鉴权口径由调用方决定 401 或匿名降级）。
    """
    if not token or not isinstance(token, str) or token.count('.') != 1:
        return None
    payload_b64, sig = token.split('.', 1)
    if not hmac.compare_digest(_sign(payload_b64), sig):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode('utf-8'))
    except Exception:
        return None
    if not isinstance(payload, dict) or 'sub' not in payload:
        return None
    if int(payload.get('exp', 0)) < int(time.time()):
        return None
    return payload


def get_optional_user(request: Request,
                      authorization: Optional[str] = Header(None)) -> Optional[dict]:
    """FastAPI 依赖（宽松模式 + 状态/版本号校验）：从 Authorization: Bearer <token> 解析身份。

    - 无/坏/过期 token：REQUIRE_AUTH=1 时抛 401，否则返回 None；
    - 验签通过且 app.state.session_factory 可用时，若库中存在该用户则校验账号/部门启停
      与 token_version（被停用/换部门/改角色/重置密码后立即 401），并刷新最新角色与归属部门；
    - 库中查无此用户名（如老单测虚拟 token）时保留兼容放行。
    """
    if not authorization or not authorization.lower().startswith('bearer '):
        if os.environ.get('REQUIRE_AUTH') == '1':
            raise HTTPException(status_code=401, detail='缺少身份凭据（Authorization: Bearer <token>）')
        return None
    payload = verify_token(authorization[7:].strip())
    if payload is None:
        if os.environ.get('REQUIRE_AUTH') == '1':
            raise HTTPException(status_code=401, detail='身份凭据无效或已过期，请重新登录')
        return None

    app_state = getattr(getattr(request, 'app', None), 'state', None)
    session_factory = getattr(app_state, 'session_factory', None)
    if session_factory is None:
        return payload

    username = str(payload.get('sub') or '').strip()
    if not username:
        return payload

    session = session_factory()
    try:
        from backend.models import Tenant, User

        user = session.query(User).filter_by(username=username).first()
        if user is None:
            return payload

        if not bool(getattr(user, 'is_active', True)):
            raise HTTPException(status_code=401, detail='该账号已被停用，请联系管理员')

        tenant = session.query(Tenant).filter_by(id=user.tenant_id).first()
        if tenant is not None and not bool(getattr(tenant, 'is_active', True)):
            raise HTTPException(status_code=401, detail='所属部门已被停用，请联系管理员')

        db_tv = int(getattr(user, 'token_version', 1) or 1)
        tok_tv = payload.get('tv')
        if tok_tv is not None:
            try:
                if int(tok_tv) != db_tv:
                    raise HTTPException(status_code=401, detail='登录凭据已失效，请重新登录')
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=401, detail='登录凭据格式无效，请重新登录') from exc
        elif db_tv > 1:
            raise HTTPException(status_code=401, detail='登录凭据已失效，请重新登录')

        refreshed = dict(payload)
        refreshed['uid'] = user.id
        refreshed['role'] = user.role
        refreshed['tenant_id'] = user.tenant_id
        refreshed['display_name'] = user.display_name or user.username
        refreshed['tenant_name'] = tenant.name if tenant is not None else ''
        refreshed['tv'] = db_tv
        return refreshed
    finally:
        session.close()


def require_user(user_payload: Optional[dict]) -> dict:
    """登录用户守卫：payload 缺失 401，否则返回 payload。"""
    if user_payload is None:
        raise HTTPException(status_code=401, detail='需要登录后访问（Authorization: Bearer <token>）')
    return user_payload


def require_admin(user_payload: Optional[dict]) -> dict:
    """管理员守卫：payload 缺失 401、role != 'admin' 403；返回 payload。"""
    if user_payload is None:
        raise HTTPException(status_code=401, detail='需要登录后访问（Authorization: Bearer <token>）')
    if user_payload.get('role') != 'admin':
        raise HTTPException(status_code=403, detail='该操作仅管理员可执行')
    return user_payload


def require_rule_editor(
    target_tenant_id: int,
    user_payload: Optional[dict],
    session_factory,
    *,
    write: bool = True,
) -> Optional[dict]:
    """T79 部门级规则读写权限守卫（在查部门 404 前拦截，防跨部门枚举与越权修改）：

    - 未携带 Token（None）：保持历史无鉴权单测兼容性放行（REQUIRE_AUTH=1 已在 get_optional_user 拦 401）；
    - admin：放行全部门读写；
    - dept_admin：仅可读写自身所属 tenant_id；跨部门 403 并独立记审计；
    - specialist：仅可读自身所属 tenant_id；跨部门读或任何写操作均 403 并独立记审计。
    """
    if user_payload is None:
        return None

    role = str(user_payload.get('role') or '')
    user_tid = user_payload.get('tenant_id')
    uname = str(user_payload.get('sub') or 'anonymous')

    if role == 'admin':
        return user_payload

    if write:
        if role != 'dept_admin':
            record_audit(
                session_factory,
                user_name=uname,
                role=role,
                tenant_id=user_tid,
                action='rule_scope_violation',
                target=f'tenant:{target_tenant_id}',
                detail=f'role={role} 越权尝试修改部门红线配置',
            )
            raise HTTPException(status_code=403, detail='仅部门规则管理员或系统管理员可修改红线配置')
        if user_tid is None or int(user_tid) != int(target_tenant_id):
            record_audit(
                session_factory,
                user_name=uname,
                role=role,
                tenant_id=user_tid,
                action='rule_scope_violation',
                target=f'tenant:{target_tenant_id}',
                detail=f'跨部门越权修改规则：所属部门={user_tid}，目标部门={target_tenant_id}',
            )
            raise HTTPException(status_code=403, detail='无权修改其他业务部门的红线配置')
        return user_payload

    if role in ('specialist', 'dept_admin'):
        if user_tid is None or int(user_tid) != int(target_tenant_id):
            record_audit(
                session_factory,
                user_name=uname,
                role=role,
                tenant_id=user_tid,
                action='rule_scope_violation',
                target=f'tenant:{target_tenant_id}',
                detail=f'跨部门越权读取规则：所属部门={user_tid}，目标部门={target_tenant_id}',
            )
            raise HTTPException(status_code=403, detail='无权查看其他业务部门的红线配置')
        return user_payload

    raise HTTPException(status_code=403, detail='当前角色无权访问红线配置')


def record_audit(session_factory, user_name: str, role: str, tenant_id,
                 action: str, target: str = None, detail: str = None) -> None:
    """写一条审计日志（独立短 Session，失败静默——审计绝不阻断主流程）。"""
    try:
        from backend.models import AuditLog
        from datetime import datetime
        session = session_factory()
        try:
            session.add(AuditLog(
                user_name=str(user_name or 'anonymous'),
                role=str(role or 'anonymous'),
                tenant_id=int(tenant_id) if tenant_id is not None else None,
                action=str(action),
                target=str(target) if target is not None else None,
                detail=str(detail) if detail is not None else None,
                created_at=datetime.now(),
            ))
            session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()
    except Exception:
        pass