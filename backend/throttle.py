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
_SHARE_KEY = 'share:fail:{}'

# 进程内兜底：{ident: (fail_count, expire_ts)}
_local_state: dict = {}
_share_local_state: dict = {}


def _norm(username: str) -> str:
    return (username or '').strip().lower()


def _bucket_fail_count(key_pattern: str, local_state: dict, ident: str):
    """返回 (count, remain_seconds)；remain<=0 视为无记录。"""
    r = cache_mod.get_redis()
    if r is not None:
        try:
            key = key_pattern.format(ident)
            ttl = r.ttl(key)
            if ttl is not None and ttl > 0:
                return int(r.get(key) or 0), ttl
            return 0, 0
        except Exception:
            pass
    rec = local_state.get(ident)
    if not rec:
        return 0, 0
    count, expire_ts = rec
    remain = int(expire_ts - time.time())
    if remain <= 0:
        local_state.pop(ident, None)
        return 0, 0
    return count, remain


def _bucket_record_failure(key_pattern: str, local_state: dict, ident: str) -> int:
    """记录一次失败并返回最新累计次数。"""
    r = cache_mod.get_redis()
    if r is not None:
        try:
            key = key_pattern.format(ident)
            n = int(r.incr(key))
            if n == 1:
                r.expire(key, _WINDOW_SECONDS)
            return n
        except Exception:
            pass   # Redis 异常回退内存
    count, _ = _bucket_fail_count(key_pattern, local_state, ident)
    new_count = count + 1
    local_state[ident] = (new_count, time.time() + _WINDOW_SECONDS)
    return new_count


def _bucket_clear(key_pattern: str, local_state: dict, ident: str) -> None:
    """清空单条限流状态。"""
    r = cache_mod.get_redis()
    if r is not None:
        try:
            r.delete(key_pattern.format(ident))
        except Exception:
            pass
    local_state.pop(ident, None)


def _bucket_reset_all(key_pattern: str, local_state: dict) -> None:
    """清空桶内全部限流状态。"""
    local_state.clear()
    r = cache_mod.get_redis()
    if r is not None:
        try:
            for k in r.scan_iter(key_pattern.format('*')):
                r.delete(k)
        except Exception:
            pass


def _fail_count(username: str):
    """返回 (count, remain_seconds)；remain<=0 视为无记录。"""
    return _bucket_fail_count(_KEY, _local_state, username)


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
    _bucket_record_failure(_KEY, _local_state, _norm(username))


def record_success(username: str) -> None:
    """登录成功（含免密）立即清零。"""
    _bucket_clear(_KEY, _local_state, _norm(username))


def reset_login_throttle(username: str = None) -> None:
    """测试隔离 / 运维手动解锁：清空指定账号或全部限流状态。"""
    if username is not None:
        _bucket_clear(_KEY, _local_state, _norm(username))
        return
    _bucket_reset_all(_KEY, _local_state)


def check_share_locked(share_key: str) -> None:
    """T78：分享提取码处于锁定窗口时抛 429。"""
    count, remain = _bucket_fail_count(_SHARE_KEY, _share_local_state, _norm(share_key))
    if count >= _MAX_FAILS and remain > 0:
        minutes = max(1, remain // 60)
        raise HTTPException(
            status_code=429,
            detail=f'提取码连续输错 {_MAX_FAILS} 次，该链接访问已临时锁定，请约 {minutes} 分钟后再试',
        )


def record_share_failure(share_key: str) -> int:
    """T78：记录一次提取码校验失败（首次记入时起算 5 分钟窗口）。"""
    return _bucket_record_failure(_SHARE_KEY, _share_local_state, _norm(share_key))


def record_share_success(share_key: str) -> None:
    """T78：提取码校验成功后立即清零计数。"""
    _bucket_clear(_SHARE_KEY, _share_local_state, _norm(share_key))


def reset_share_throttle(share_key: str = None) -> None:
    """T78：清空指定或全部提取码限流状态（供测试隔离）。"""
    if share_key is not None:
        _bucket_clear(_SHARE_KEY, _share_local_state, _norm(share_key))
        return
    _bucket_reset_all(_SHARE_KEY, _share_local_state)
