# -*- coding: utf-8 -*-
"""backend.throttle · 登录防爆破限流（T53）。

规则（Codex/Gemini/WorkBuddy 三方评审定稿）：
    1. 只按【同一账号连续密码错误】计数（大小写归一）；
    2. 连续失败达 5 次 → 锁定 5 分钟（期间该账号登录一律 429，密码正确也拒绝）；
    3. 登录成功立即清零；用户不存在 / 请求格式错误不计入；
    4. Redis（REDIS_URL 配置时）/ 进程内字典 双模——缺 Redis 静默回退，
       与 T41 cache 层同一口径，离线单测零依赖；
    5. reset_login_throttle() 供测试隔离（315 项既有用例零污染）。

注意：锁定窗口与失败计数共用同一个 key 的 TTL——5 分钟内无新失败自动过期，
即窗口自动重置；达到 5 次后该 key 剩余 TTL 即锁定剩余时长。
"""
import time

from fastapi import HTTPException

from backend import cache as cache_mod

_MAX_FAILS = 5
_WINDOW_SECONDS = 300   # 失败计数窗口 = 锁定时长 = 5 分钟
_KEY = 'login:fail:{}'

# 进程内兜底：{username: (fail_count, expire_ts)}
_local_state: dict = {}


def _norm(username: str) -> str:
    return (username or '').strip().lower()


def _fail_count(username: str):
    """返回 (count, remain_seconds)；remain<=0 视为无记录。"""
    r = cache_mod.get_redis()
    if r is not None:
        try:
            ttl = r.ttl(_KEY.format(username))
            if ttl is not None and ttl > 0:
                return int(r.get(_KEY.format(username)) or 0), ttl
            return 0, 0
        except Exception:
            pass
    rec = _local_state.get(username)
    if not rec:
        return 0, 0
    count, expire_ts = rec
    remain = int(expire_ts - time.time())
    if remain <= 0:
        _local_state.pop(username, None)
        return 0, 0
    return count, remain


def check_locked(username: str) -> None:
    """该账号处于锁定窗口则抛 429（人话提示含剩余分钟数）。"""
    count, remain = _fail_count(_norm(username))
    if count >= _MAX_FAILS and remain > 0:
        minutes = max(1, remain // 60)
        raise HTTPException(
            status_code=429,
            detail=(f'该账号因连续 {_MAX_FAILS} 次密码错误已被临时锁定，'
                    f'请约 {minutes} 分钟后再试；如非本人操作请尽快联系管理员'),
        )


def record_failure(username: str) -> None:
    """记录一次密码失败（首次记入时起算 5 分钟窗口）。"""
    username = _norm(username)
    r = cache_mod.get_redis()
    if r is not None:
        try:
            key = _KEY.format(username)
            n = int(r.incr(key))
            if n == 1:
                r.expire(key, _WINDOW_SECONDS)
            return
        except Exception:
            pass   # Redis 异常回退内存
    count, _ = _fail_count(username)
    _local_state[username] = (count + 1, time.time() + _WINDOW_SECONDS)


def record_success(username: str) -> None:
    """登录成功（含免密）立即清零。"""
    username = _norm(username)
    r = cache_mod.get_redis()
    if r is not None:
        try:
            r.delete(_KEY.format(username))
        except Exception:
            pass
    _local_state.pop(username, None)


def reset_login_throttle(username: str = None) -> None:
    """测试隔离 / 运维手动解锁：清空指定账号或全部限流状态。"""
    if username is not None:
        u = _norm(username)
        r = cache_mod.get_redis()
        if r is not None:
            try:
                r.delete(_KEY.format(u))
            except Exception:
                pass
        _local_state.pop(u, None)
        return
    _local_state.clear()
    r = cache_mod.get_redis()
    if r is not None:
        try:
            for k in r.scan_iter(_KEY.format('*')):
                r.delete(k)
        except Exception:
            pass
