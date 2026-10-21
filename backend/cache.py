# -*- coding: utf-8 -*-
"""T41 · Redis 可选缓存/队列辅助层（零依赖回退设计，Gemini 硬约束 1）。

启用条件（三者同时满足才生效）：
    1. 环境变量 REDIS_URL 非空；
    2. redis-py 可导入；
    3. PING 连通。
任一不满足 → is_enabled()=False，所有 cache_* / get_redis() 静默回退
进程内实现（调用方无需关心），既有离线单测行为 100% 不变。

线程安全：探测/惰性连接由模块级锁保护；redis-py 客户端自身线程安全。
"""
import json
import os
import threading

_LOCK = threading.Lock()
_REDIS_URL = (os.environ.get('REDIS_URL') or '').strip()
_PROBED = False
_CLIENT = None            # redis.Redis 实例或 None
_ENABLED = False


def _probe() -> None:
    """惰性探测：只执行一次（结果缓存）。"""
    global _PROBED, _CLIENT, _ENABLED
    with _LOCK:
        if _PROBED:
            return
        _PROBED = True
        if not _REDIS_URL:
            return
        try:
            import redis  # 延迟导入：未装 redis-py 时静默回退
            client = redis.Redis.from_url(
                _REDIS_URL,
                socket_connect_timeout=2,
                socket_timeout=2,
                decode_responses=True,
            )
            client.ping()
            _CLIENT = client
            _ENABLED = True
        except Exception:
            _CLIENT = None
            _ENABLED = False


def reset_probe(redis_url: str = None) -> None:
    """重置探测状态（测试专用）：可注入新的 REDIS_URL 后重新探测。"""
    global _REDIS_URL, _PROBED, _CLIENT, _ENABLED
    with _LOCK:
        _REDIS_URL = (redis_url if redis_url is not None else _REDIS_URL).strip()
        _PROBED = False
        _CLIENT = None
        _ENABLED = False


def is_enabled() -> bool:
    """Redis 是否可用（探测一次，结果缓存）。"""
    _probe()
    return _ENABLED


def get_redis():
    """返回 redis 客户端（未启用返回 None）。"""
    _probe()
    return _CLIENT


def cache_get(key: str):
    """读缓存（JSON 反序列化）。未启用/键不存在/异常 → None。"""
    if not is_enabled():
        return None
    try:
        raw = _CLIENT.get(key)
        return json.loads(raw) if raw is not None else None
    except Exception:
        return None


def cache_set(key: str, value, ttl_seconds: int = 60) -> bool:
    """写缓存（JSON 序列化 + TTL）。未启用/异常 → False（调用方无需处理）。"""
    if not is_enabled():
        return False
    try:
        _CLIENT.setex(key, int(ttl_seconds), json.dumps(value, ensure_ascii=False))
        return True
    except Exception:
        return False


def cache_delete(*keys: str) -> int:
    """删除缓存键。返回实际删除数（未启用 → 0）。"""
    if not is_enabled() or not keys:
        return 0
    try:
        return int(_CLIENT.delete(*keys) or 0)
    except Exception:
        return 0


def cache_delete_prefix(prefix: str) -> int:
    """按前缀删除（SCAN 增量，键空间小；未启用 → 0）。"""
    if not is_enabled():
        return 0
    try:
        keys = list(_CLIENT.scan_iter(match=f'{prefix}*'))
        return int(_CLIENT.delete(*keys) or 0) if keys else 0
    except Exception:
        return 0


def invalidate_dashboard(tenant_id=None) -> int:
    """使大盘统计缓存失效（task 状态变更/删除/反馈时调用）。

    tenant_id 已知则精准删除；未知则清空全部 stats 键（键空间 = 租户数+1，
    开销可忽略）。
    """
    if tenant_id is not None:
        return cache_delete(f'dashboard:stats:{tenant_id}')
    return cache_delete_prefix('dashboard:stats')
