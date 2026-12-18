# -*- coding: utf-8 -*-
"""T60 · 用户级模型页面配置路由（/api/model-config/my + /api/model-config/test）。

核心铁律：
1. 登录用户操作自己的配置，无需管理员权限；未登录或坏 token 一律 401；
2. token payload 仅含 {sub, role, tenant_id, exp}，user_id 一律通过 sub(username)
   反查 users 表获得，严禁信任前端请求体或查询参数中的 user_id；
3. base_url 安全校验：仅允许 http/https，严禁 localhost / 127.x / 169.254.* / ::1 / 0.0.0.0
   （允许企业内网私有地址如 10.0.2.81）；
4. API Key 经 backend.utils.crypto 加密后落入 user_model_configs.api_key_cipher，
   GET/PUT 响应仅回显尾 4 位（****xxxx），解密失败按“未配置”回退绝不抛 500；
5. 保存、删除、测试连接均写 audit_logs（action 取 model_config_save /
   model_config_delete / model_config_test），detail 严禁包含 Key 明文或密文；
6. /test 采用两段式极速探活：优先调 GET /models 验鉴权并校验 model_flash/model_flagship
   是否在可用列表中；仅当上游不支持 /models（404/405）时自动回退最小 chat 请求。
"""
from datetime import datetime
import ipaddress
import json
import math
import time
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.auth import get_optional_user, record_audit
from backend.models import User, UserModelConfig
from backend.utils.crypto import (
    decrypt_api_key,
    encrypt_api_key,
    mask_api_key_last4,
)
import core.llm_gateway as _llm_gateway_mod
from core.llm_gateway import LLMClient


def _validate_price_value(val):
    """T84 单价校验（单位：元 / 百万 Tokens）：拒绝负数、布尔值与 NaN/Infinity。"""
    if val is None or val == '':
        return 0.0
    if isinstance(val, bool):
        raise ValueError("计费单价不能为布尔值")
    num = float(val)
    if not math.isfinite(num) or num < 0.0:
        raise ValueError("计费单价必须为大于等于 0 的有限数值（元 / 百万 Tokens）")
    return num


class UserModelConfigSaveRequest(BaseModel):
    """PUT /api/model-config/my 请求体（忽略前端伪造的 user_id 等额外字段）。"""
    model_config = ConfigDict(extra='ignore')

    provider_name: str = Field(default='自定义服务商', max_length=64)
    base_url: str = Field(min_length=1, max_length=256)
    api_key: Optional[str] = Field(default=None, max_length=512)
    model_flash: str = Field(min_length=1, max_length=128)
    model_flagship: Optional[str] = Field(default=None, max_length=128)
    supports_reasoning_effort: bool = False
    flash_prompt_price: float = 0.0
    flash_completion_price: float = 0.0
    flagship_prompt_price: float = 0.0
    flagship_completion_price: float = 0.0
    enabled: bool = True

    @field_validator(
        'flash_prompt_price',
        'flash_completion_price',
        'flagship_prompt_price',
        'flagship_completion_price',
        mode='before',
    )
    @classmethod
    def _check_price(cls, v):
        return _validate_price_value(v)


class UserModelConfigTestRequest(BaseModel):
    """POST /api/model-config/test 请求体。"""
    model_config = ConfigDict(extra='ignore')

    provider_name: Optional[str] = Field(default='自定义服务商', max_length=64)
    base_url: str = Field(min_length=1, max_length=256)
    api_key: Optional[str] = Field(default=None, max_length=512)
    model_flash: str = Field(min_length=1, max_length=128)
    model_flagship: Optional[str] = Field(default=None, max_length=128)
    supports_reasoning_effort: bool = False
    flash_prompt_price: float = 0.0
    flash_completion_price: float = 0.0
    flagship_prompt_price: float = 0.0
    flagship_completion_price: float = 0.0

    @field_validator(
        'flash_prompt_price',
        'flash_completion_price',
        'flagship_prompt_price',
        'flagship_completion_price',
        mode='before',
    )
    @classmethod
    def _check_price(cls, v):
        return _validate_price_value(v)


class UserModelConfigOut(BaseModel):
    """GET/PUT /api/model-config/my 响应契约（Key 仅回显尾 4 位）。"""
    configured: bool = False
    provider_name: str = ''
    base_url: str = ''
    api_key_masked: str = ''
    api_key_last4: str = ''
    has_api_key: bool = False
    model_flash: str = ''
    model_flagship: str = ''
    supports_reasoning_effort: bool = False
    flash_prompt_price: float = 0.0
    flash_completion_price: float = 0.0
    flagship_prompt_price: float = 0.0
    flagship_completion_price: float = 0.0
    enabled: bool = False
    updated_at: Optional[str] = None


def validate_base_url(raw_url: str) -> str:
    """校验并归一化 base_url：仅允许 http/https，禁止回环地址与云元数据链路本地地址。"""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise HTTPException(status_code=422, detail="接口地址（base_url）不能为空")
    cleaned = raw_url.strip()
    if len(cleaned) > 256:
        raise HTTPException(status_code=422, detail="接口地址（base_url）长度不能超过 256 字符")

    try:
        parsed = urlparse(cleaned)
    except Exception as exc:
        raise HTTPException(status_code=422, detail="接口地址（base_url）格式非法") from exc

    scheme = (parsed.scheme or '').lower()
    if scheme not in ('http', 'https'):
        raise HTTPException(status_code=422, detail="接口地址（base_url）仅允许 http 或 https 协议")

    hostname = (parsed.hostname or '').strip().lower()
    if not hostname:
        raise HTTPException(status_code=422, detail="接口地址（base_url）缺少有效主机名")

    if (
        hostname == 'localhost'
        or hostname.endswith('.localhost')
        or hostname in ('0.0.0.0', '::1', '::')
    ):
        raise HTTPException(
            status_code=422,
            detail="安全策略禁止将接口地址指向本机回环地址（localhost）",
        )

    if hostname.startswith('127.') or hostname.startswith('169.254.'):
        raise HTTPException(
            status_code=422,
            detail="安全策略禁止将接口地址指向 127.0.0.0/8 回环或 169.254.0.0/16 链路本地地址",
        )

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified:
            raise HTTPException(
                status_code=422,
                detail="安全策略禁止将接口地址指向回环、未指定或链路本地 IP 地址",
            )

    return cleaned.rstrip('/')


def _build_client_for_user(
    base_url: str,
    api_key: str,
    model_flash: str,
    model_flagship: Optional[str] = None,
    supports_reasoning_effort: bool = False,
    pricing: Optional[dict] = None,
) -> LLMClient:
    """T84：统一收口至 core.llm_gateway.build_client_from_user_config（兼容 5 参旧 monkeypatch）。"""
    kwargs = {
        'base_url': base_url,
        'api_key': api_key,
        'model_flash': model_flash,
        'model_flagship': model_flagship,
        'supports_reasoning_effort': supports_reasoning_effort,
    }
    has_nonzero_price = bool(
        isinstance(pricing, dict)
        and any(
            (v.get('prompt', 0.0) or 0.0) > 0 or (v.get('completion', 0.0) or 0.0) > 0
            for v in pricing.values()
            if isinstance(v, dict)
        )
    )
    if has_nonzero_price:
        kwargs['pricing'] = pricing
    return _llm_gateway_mod.build_client_from_user_config(**kwargs)


def _is_models_endpoint_unsupported(exc: Exception) -> bool:
    """判断 /models 异常是否属于服务端未实现该端点（HTTP 404 / 405），仅此类情况回退 chat 验证。"""
    status_code = getattr(exc, 'status_code', None)
    if status_code is None and getattr(exc, 'response', None) is not None:
        status_code = getattr(exc.response, 'status_code', None)
    if status_code in (404, 405):
        return True
    msg_lower = str(exc).lower()
    if '404' in msg_lower or 'not found' in msg_lower or '405' in msg_lower:
        return True
    return False


def _extract_model_ids(models_page) -> list[str]:
    """从 OpenAI SDK SyncPage[Model] 或 JSON 字典/列表中提取模型 ID 字符串列表。"""
    if models_page is None:
        return []
    raw_list = getattr(models_page, 'data', None)
    if raw_list is None:
        if isinstance(models_page, dict):
            raw_list = models_page.get('data', [])
        elif isinstance(models_page, (list, tuple)):
            raw_list = models_page
        else:
            try:
                raw_list = list(models_page)
            except Exception:
                raw_list = []
    model_ids: list[str] = []
    for item in (raw_list or []):
        if isinstance(item, str) and item.strip():
            model_ids.append(item.strip())
        elif isinstance(item, dict) and item.get('id'):
            model_ids.append(str(item['id']).strip())
        elif getattr(item, 'id', None):
            model_ids.append(str(item.id).strip())
    return model_ids


def _fetch_available_models(client: LLMClient) -> Optional[list[str]]:
    """第一段探活：调用 GET /models 获取可用模型 ID 列表；若上游不支持（404/405）返 None 触发第二段 chat 回退。"""
    raw_sdk = getattr(client, 'client', None)
    if getattr(client, 'use_openai', False):
        models_resource = getattr(raw_sdk, 'models', None)
        list_fn = getattr(models_resource, 'list', None)
        if not callable(list_fn):
            return None
        try:
            try:
                page = list_fn(timeout=10.0)
            except TypeError:
                page = list_fn()
            return _extract_model_ids(page)
        except Exception as exc:
            if _is_models_endpoint_unsupported(exc):
                return None
            raise
    else:
        get_fn = getattr(raw_sdk, 'get', None)
        if not callable(get_fn):
            return None
        headers = {
            'Authorization': f'Bearer {client.api_key}',
            'Content-Type': 'application/json',
        }
        try:
            resp = get_fn(
                f"{str(client.base_url or '').rstrip('/')}/models",
                headers=headers,
                timeout=10.0,
            )
            if getattr(resp, 'status_code', None) in (404, 405):
                return None
            resp.raise_for_status()
            return _extract_model_ids(resp.json())
        except Exception as exc:
            if _is_models_endpoint_unsupported(exc):
                return None
            raise


def _empty_config_out() -> UserModelConfigOut:
    """未配置或密钥解密失效时的标准回退响应。"""
    return UserModelConfigOut(
        configured=False,
        provider_name='',
        base_url='',
        api_key_masked='',
        api_key_last4='',
        has_api_key=False,
        model_flash='',
        model_flagship='',
        supports_reasoning_effort=False,
        enabled=False,
        updated_at=None,
    )


def _row_to_config_out(row: Optional[UserModelConfig]) -> UserModelConfigOut:
    """将数据库行转化为脱敏响应；若解密失败则按无配置静默回退，绝不抛 500。"""
    if row is None:
        return _empty_config_out()
    try:
        plain_key = decrypt_api_key(row.api_key_cipher)
    except Exception:
        return _empty_config_out()

    masked = mask_api_key_last4(plain_key)
    last4 = plain_key.strip()[-4:] if plain_key and plain_key.strip() else ''
    updated_iso = (
        row.updated_at.isoformat()
        if getattr(row, 'updated_at', None) is not None
        else None
    )
    return UserModelConfigOut(
        configured=True,
        provider_name=str(row.provider_name or '自定义服务商'),
        base_url=str(row.base_url or ''),
        api_key_masked=masked,
        api_key_last4=last4,
        has_api_key=bool(plain_key),
        model_flash=str(row.model_flash or ''),
        model_flagship=str(row.model_flagship or row.model_flash or ''),
        supports_reasoning_effort=bool(row.supports_reasoning_effort),
        flash_prompt_price=float(getattr(row, 'flash_prompt_price', 0.0) or 0.0),
        flash_completion_price=float(getattr(row, 'flash_completion_price', 0.0) or 0.0),
        flagship_prompt_price=float(getattr(row, 'flagship_prompt_price', 0.0) or 0.0),
        flagship_completion_price=float(getattr(row, 'flagship_completion_price', 0.0) or 0.0),
        enabled=bool(row.enabled),
        updated_at=updated_iso,
    )


def _scrub_secret(msg: str, secret_key: str) -> str:
    """从异常消息中抹除可能回显的 API Key 明文。"""
    if not msg:
        return '未知错误'
    if secret_key and secret_key in msg:
        return msg.replace(secret_key, '****')
    return msg


def create_model_config_router(session_factory) -> APIRouter:
    """构建用户级大模型配置路由（依赖注入 session_factory）。"""
    router = APIRouter(prefix='/api/model-config', tags=['model_config'])

    def _require_db_user(session, user_payload: Optional[dict]) -> User:
        """从 Bearer token 的 sub(username) 解析数据库 User 行；未登录或不存在返 401。"""
        if user_payload is None or not isinstance(user_payload, dict):
            raise HTTPException(
                status_code=401,
                detail="需要登录后访问（Authorization: Bearer <token>）",
            )
        username = str(user_payload.get('sub') or user_payload.get('username') or '').strip()
        if not username:
            raise HTTPException(
                status_code=401,
                detail="身份凭据缺少有效用户名（sub），请重新登录",
            )
        db_user = session.query(User).filter_by(username=username).first()
        if db_user is None:
            raise HTTPException(
                status_code=401,
                detail="当前登录用户不存在或已被移除，请重新登录",
            )
        return db_user

    @router.get('/my', response_model=UserModelConfigOut)
    def get_my_model_config(user: Optional[dict] = Depends(get_optional_user)):
        """读取当前登录用户的模型配置（API Key 仅返回尾 4 位）。"""
        session = session_factory()
        try:
            db_user = _require_db_user(session, user)
            row = (
                session.query(UserModelConfig)
                .filter_by(user_id=db_user.id)
                .first()
            )
            return _row_to_config_out(row)
        finally:
            session.close()

    @router.put('/my', response_model=UserModelConfigOut)
    def save_my_model_config(
        body: UserModelConfigSaveRequest,
        user: Optional[dict] = Depends(get_optional_user),
    ):
        """保存或更新当前登录用户的模型配置（校验 base_url，加密存储 Key，写审计）。"""
        clean_base_url = validate_base_url(body.base_url)
        clean_flash = (body.model_flash or '').strip()
        if not clean_flash:
            raise HTTPException(status_code=422, detail="快速模型名（model_flash）不能为空")
        clean_flagship = (body.model_flagship or '').strip() or clean_flash
        clean_provider = (body.provider_name or '').strip() or '自定义服务商'
        raw_api_key = (body.api_key or '').strip()

        session = session_factory()
        try:
            db_user = _require_db_user(session, user)
            row = (
                session.query(UserModelConfig)
                .filter_by(user_id=db_user.id)
                .first()
            )

            if raw_api_key:
                cipher_text = encrypt_api_key(raw_api_key)
            else:
                if row is None or not row.api_key_cipher:
                    raise HTTPException(
                        status_code=422,
                        detail="首次配置必须填写有效的 API Key",
                    )
                try:
                    decrypt_api_key(row.api_key_cipher)
                except Exception as exc:
                    raise HTTPException(
                        status_code=422,
                        detail="已存密钥无法解密，请重新输入有效的 API Key",
                    ) from exc
                cipher_text = row.api_key_cipher

            now = datetime.now()
            if row is None:
                row = UserModelConfig(
                    user_id=db_user.id,
                    provider_name=clean_provider,
                    base_url=clean_base_url,
                    api_key_cipher=cipher_text,
                    model_flash=clean_flash,
                    model_flagship=clean_flagship,
                    supports_reasoning_effort=bool(body.supports_reasoning_effort),
                    flash_prompt_price=float(body.flash_prompt_price or 0.0),
                    flash_completion_price=float(body.flash_completion_price or 0.0),
                    flagship_prompt_price=float(body.flagship_prompt_price or 0.0),
                    flagship_completion_price=float(body.flagship_completion_price or 0.0),
                    enabled=bool(body.enabled),
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                row.provider_name = clean_provider
                row.base_url = clean_base_url
                row.api_key_cipher = cipher_text
                row.model_flash = clean_flash
                row.model_flagship = clean_flagship
                row.supports_reasoning_effort = bool(body.supports_reasoning_effort)
                row.flash_prompt_price = float(body.flash_prompt_price or 0.0)
                row.flash_completion_price = float(body.flash_completion_price or 0.0)
                row.flagship_prompt_price = float(body.flagship_prompt_price or 0.0)
                row.flagship_completion_price = float(body.flagship_completion_price or 0.0)
                row.enabled = bool(body.enabled)
                row.updated_at = now

            session.commit()
            session.refresh(row)
            out = _row_to_config_out(row)
            audit_user = db_user.username
            audit_role = db_user.role
            audit_tenant = db_user.tenant_id
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail="保存个人模型配置失败") from exc
        finally:
            session.close()

        record_audit(
            session_factory,
            user_name=audit_user,
            role=audit_role,
            tenant_id=audit_tenant,
            action='model_config_save',
            target=f'user:{audit_user}',
            detail=json.dumps(
                {
                    'provider_name': clean_provider,
                    'base_url': clean_base_url,
                    'model_flash': clean_flash,
                    'model_flagship': clean_flagship,
                    'supports_reasoning_effort': bool(body.supports_reasoning_effort),
                    'flash_prompt_price': float(body.flash_prompt_price or 0.0),
                    'flash_completion_price': float(body.flash_completion_price or 0.0),
                    'flagship_prompt_price': float(body.flagship_prompt_price or 0.0),
                    'flagship_completion_price': float(body.flagship_completion_price or 0.0),
                    'enabled': bool(body.enabled),
                },
                ensure_ascii=False,
            ),
        )
        return out

    @router.delete('/my')
    def delete_my_model_config(user: Optional[dict] = Depends(get_optional_user)):
        """清除当前登录用户的模型配置，回退至系统默认 models.yaml。"""
        session = session_factory()
        try:
            db_user = _require_db_user(session, user)
            row = (
                session.query(UserModelConfig)
                .filter_by(user_id=db_user.id)
                .first()
            )
            existed = row is not None
            if row is not None:
                session.delete(row)
                session.commit()
            audit_user = db_user.username
            audit_role = db_user.role
            audit_tenant = db_user.tenant_id
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail="清除个人模型配置失败") from exc
        finally:
            session.close()

        record_audit(
            session_factory,
            user_name=audit_user,
            role=audit_role,
            tenant_id=audit_tenant,
            action='model_config_delete',
            target=f'user:{audit_user}',
            detail=json.dumps({'deleted': existed}, ensure_ascii=False),
        )
        return {
            'ok': True,
            'configured': False,
            'message': '已清除个人模型配置，恢复使用系统默认模型',
        }

    @router.post('/test')
    def test_my_model_config(
        body: UserModelConfigTestRequest,
        user: Optional[dict] = Depends(get_optional_user),
    ):
        """两段式验证模型配置连通性：优先调 GET /models 验鉴权与模型名；若 404 不支持则回退最小 chat 请求。"""
        clean_base_url = validate_base_url(body.base_url)
        clean_flash = (body.model_flash or '').strip()
        if not clean_flash:
            raise HTTPException(status_code=422, detail="快速模型名（model_flash）不能为空")
        clean_flagship = (body.model_flagship or '').strip() or clean_flash
        raw_api_key = (body.api_key or '').strip()

        session = session_factory()
        try:
            db_user = _require_db_user(session, user)
            audit_user = db_user.username
            audit_role = db_user.role
            audit_tenant = db_user.tenant_id
            if not raw_api_key:
                row = (
                    session.query(UserModelConfig)
                    .filter_by(user_id=db_user.id)
                    .first()
                )
                if row is not None and row.api_key_cipher:
                    try:
                        raw_api_key = decrypt_api_key(row.api_key_cipher)
                    except Exception:
                        raw_api_key = ''
        finally:
            session.close()

        if not raw_api_key:
            raise HTTPException(status_code=422, detail="请提供有效的 API Key 后再执行连接测试")

        target_models = [clean_flash]
        if clean_flagship and clean_flagship != clean_flash:
            target_models.append(clean_flagship)

        t0 = time.perf_counter()
        try:
            pricing_map = _llm_gateway_mod.build_user_pricing_map(
                model_flash=clean_flash,
                model_flagship=clean_flagship,
                flash_prompt_price=float(body.flash_prompt_price or 0.0),
                flash_completion_price=float(body.flash_completion_price or 0.0),
                flagship_prompt_price=float(body.flagship_prompt_price or 0.0),
                flagship_completion_price=float(body.flagship_completion_price or 0.0),
            )
            client = _build_client_for_user(
                base_url=clean_base_url,
                api_key=raw_api_key,
                model_flash=clean_flash,
                model_flagship=clean_flagship,
                supports_reasoning_effort=bool(body.supports_reasoning_effort),
                pricing=pricing_map,
            )
            available_models = _fetch_available_models(client)
            if available_models is not None:
                latency_ms = int(round((time.perf_counter() - t0) * 1000))
                check_mode = 'models'
                available_count = len(available_models)
                reply_preview = f"models:{available_count}"
                if available_count > 0:
                    missing_models = [m for m in target_models if m not in available_models]
                    if not missing_models:
                        model_matched = True
                        models_label = ' / '.join(target_models)
                        message = (
                            f"鉴权通过（{latency_ms}ms，发现 {available_count} 个可用模型，"
                            f"配置的 {models_label} ✓ 在列表中）"
                        )
                    else:
                        model_matched = False
                        missing_label = ' / '.join(missing_models)
                        message = (
                            f"连通但模型名可能写错（{latency_ms}ms，发现 {available_count} 个可用模型，"
                            f"未在列表中找到 {missing_label}）"
                        )
                else:
                    model_matched = True
                    message = f"鉴权通过（{latency_ms}ms，服务端未返回模型列表，配置的模型：{clean_flash}）"
            else:
                rsp = client.chat(
                    [{'role': 'user', 'content': '请仅回复OK'}],
                    model_tier='flash',
                    max_tokens=16,
                )
                latency_ms = int(round((time.perf_counter() - t0) * 1000))
                check_mode = 'chat_fallback'
                available_count = 0
                model_matched = True
                reply_preview = str(getattr(rsp, 'content', '') or '').strip()[:80] or 'OK'
                message = f"鉴权通过（{latency_ms}ms，模型：{clean_flash}）"
        except Exception as exc:
            safe_err = _scrub_secret(str(exc), raw_api_key)
            record_audit(
                session_factory,
                user_name=audit_user,
                role=audit_role,
                tenant_id=audit_tenant,
                action='model_config_test',
                target=f'user:{audit_user}',
                detail=json.dumps(
                    {
                        'base_url': clean_base_url,
                        'model_flash': clean_flash,
                        'ok': False,
                    },
                    ensure_ascii=False,
                ),
            )
            raise HTTPException(
                status_code=502,
                detail=f"模型服务连接测试失败：{safe_err}",
            ) from exc

        record_audit(
            session_factory,
            user_name=audit_user,
            role=audit_role,
            tenant_id=audit_tenant,
            action='model_config_test',
            target=f'user:{audit_user}',
            detail=json.dumps(
                {
                    'base_url': clean_base_url,
                    'model_flash': clean_flash,
                    'ok': True,
                    'check_mode': check_mode,
                    'model_matched': model_matched,
                    'latency_ms': latency_ms,
                },
                ensure_ascii=False,
            ),
        )
        return {
            'ok': True,
            'latency_ms': latency_ms,
            'model': clean_flash,
            'check_mode': check_mode,
            'available_models_count': available_count,
            'model_matched': model_matched,
            'reply_preview': reply_preview,
            'message': message,
        }

    return router