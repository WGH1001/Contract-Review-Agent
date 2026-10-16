# -*- coding: utf-8 -*-
"""T23 · 鉴权与审计基础设施（架构侧完整定桩，Gemini 零改动直接使用）。

设计决策（写死，不得翻案）：
    1. 零新依赖：token = HMAC-SHA256 自实现轻量签名（结构类 JWT：
       base64url(payload_json) + '.' + hmac_hex），不引入 pyjwt；
    2. 本地演示模式：users 表无密码字段（§4.7 契约），登录 = 用户名即
       身份（对应前端"角色选择登录门"）；生产强化留 W8；
    3. 宽松鉴权（T23 口径）：业务端点默认不强制登录（既有 199 项测试
       零回归红线），token 用于身份识别与审计归属；强制鉴权由
       REQUIRE_AUTH=1 环境变量开启（W8 生产模式启用）；
    4. 密钥：环境变量 AUTH_SECRET，缺省 dev 值仅限本地开发。
"""
import base64
import hashlib
import hmac
import json
import os
import time
from typing import Optional

from fastapi import Header, HTTPException

_TOKEN_TTL_SECONDS = 12 * 3600   # token 有效期 12 小时
_SECRET = os.environ.get('AUTH_SECRET', 'dev-secret-contract-review-agent')


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _b64url_decode(data: str) -> bytes:
    padding = '=' * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _sign(payload_b64: str) -> str:
    return hmac.new(_SECRET.encode('utf-8'), payload_b64.encode('utf-8'),
                    hashlib.sha256).hexdigest()


def create_token(username: str, role: str, tenant_id: int = None,
                 expires_hours: int = None) -> str:
    """签发身份 token：base64url(payload).hmac_hex。

    payload = {'sub': username, 'role': 'specialist'|'admin',
               'tenant_id': int|None, 'exp': unix 时间戳}
    expires_hours 缺省 12 小时（_TOKEN_TTL_SECONDS）。
    """
    ttl = int(expires_hours * 3600) if expires_hours else _TOKEN_TTL_SECONDS
    payload = {
        'sub': str(username),
        'role': str(role),
        'tenant_id': int(tenant_id) if tenant_id is not None else None,
        'exp': int(time.time()) + ttl,
    }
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


def get_optional_user(authorization: Optional[str] = Header(None)) -> Optional[dict]:
    """FastAPI 依赖（宽松模式）：从 Authorization: Bearer <token> 解析身份。
    无/坏 token → None（不拒绝）；REQUIRE_AUTH=1 时坏 token 401。"""
    if not authorization or not authorization.lower().startswith('bearer '):
        if os.environ.get('REQUIRE_AUTH') == '1':
            raise HTTPException(status_code=401, detail='缺少身份凭据（Authorization: Bearer <token>）')
        return None
    payload = verify_token(authorization[7:].strip())
    if payload is None:
        if os.environ.get('REQUIRE_AUTH') == '1':
            raise HTTPException(status_code=401, detail='身份凭据无效或已过期，请重新登录')
        return None
    return payload


def require_admin(user_payload: Optional[dict]) -> dict:
    """管理员守卫：payload 缺失 401、role != 'admin' 403；返回 payload。"""
    if user_payload is None:
        raise HTTPException(status_code=401, detail='需要登录后访问（Authorization: Bearer <token>）')
    if user_payload.get('role') != 'admin':
        raise HTTPException(status_code=403, detail='该操作仅管理员可执行')
    return user_payload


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
