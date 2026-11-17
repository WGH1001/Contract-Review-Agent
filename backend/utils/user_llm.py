# -*- coding: utf-8 -*-
"""根据当前登录用户的个人模型配置（UserModelConfig）解析可用 LLM 客户端的共享辅助模块。"""
from typing import Optional

from backend.models import User, UserModelConfig
from backend.utils.crypto import decrypt_api_key
from core import llm_gateway as _llm_gateway_mod


def resolve_user_llm_client(session_factory, user_payload: Optional[dict]):
    """读取用户启用的个人大模型配置（未登录、未配置、已停用或异常均静默返回 None，由调用方回退系统网关）。"""
    if session_factory is None or not user_payload or not isinstance(user_payload, dict):
        return None
    username = str(user_payload.get('sub') or user_payload.get('username') or '').strip()
    if not username:
        return None

    session = session_factory()
    try:
        db_user = session.query(User).filter_by(username=username).first()
        if db_user is None:
            return None
        cfg = session.query(UserModelConfig).filter_by(user_id=db_user.id).first()
        if cfg is None or not bool(cfg.enabled):
            return None
        base_url = str(cfg.base_url or '').strip()
        cipher_text = str(cfg.api_key_cipher or '').strip()
        model_flash = str(cfg.model_flash or '').strip()
        model_flagship = str(cfg.model_flagship or model_flash).strip() or model_flash
        supports_effort = bool(cfg.supports_reasoning_effort)
    except Exception:
        return None
    finally:
        session.close()

    if not base_url or not cipher_text or not model_flash:
        return None

    try:
        plain_key = decrypt_api_key(cipher_text)
        return _llm_gateway_mod.build_client_from_user_config(
            base_url=base_url,
            api_key=plain_key,
            model_flash=model_flash,
            model_flagship=model_flagship,
            supports_reasoning_effort=supports_effort,
        )
    except Exception:
        return None
