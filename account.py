"""账号登录入口：登录会话由 pcr-account 的进程级单例统一提供。

绑定/查看/解绑/切换默认账号的指令已经由 pcr-account 插件注册，kanna 不再
重复实现。业务模块（出刀监控、竞技场、BOX/助战查询）只需要 ``query``：
拿到的是和其他插件共享的已登录客户端缓存，不会为同一个账号重复登录。
"""

from __future__ import annotations

import time
from typing import Optional

from pcr_account import get_ready_service

from .basedata import Platform


async def query(account, is_force: bool = False):
    """返回已登录客户端；``is_force`` 为真时强制重新登录。"""
    service = await get_ready_service()
    return await service.query(account, is_force)


def live_session(service, account, now: Optional[float] = None):
    """账号当前可复用的登录会话；没有则返回 ``None``。

    后台任务（例如定时刷新 BOX 缓存）必须先问过它再拿 client：``service.query``
    在没有缓存时会**重新登录**，那一下会把正在游戏里的玩家顶下线。这里只读
    pcr-account 的共享登录会话（``service.shared_session``），绝不触发登录。

    共享会话有效时返回快照；已过游戏每日重置（``expires_at``）或被玩家顶号
    失效（``invalidated``）都算没有会话——重置后重登交给下一条前台指令，
    后台任务不抢这个动作。

    台服不参与共享登录会话，以及旧测试里没有 ``shared_session`` 的服务对象，
    仍按旧的 ``session.cache`` 结构判断，保持原行为。
    """
    if now is None:
        now = time.time()

    getter = getattr(service, "shared_session", None)
    if callable(getter):
        try:
            snapshot = getter(account)
        except Exception:
            snapshot = None
        if snapshot is not None:
            checker = getattr(snapshot, "is_valid", None)
            if callable(checker):
                try:
                    return snapshot if checker(now) else None
                except Exception:
                    return None
            # 兼容没有 is_valid 的旧快照/stub：与下面的旧缓存判断保持一致。
            if getattr(snapshot, "invalidated", False):
                return None
            expires_at = getattr(snapshot, "expires_at", None)
            if expires_at is not None and now >= expires_at:
                return None
            return snapshot
        # B服/渠道服没有共享会话就是没有可用会话，不能再退回旧客户端缓存。
        if getattr(account, "platform", None) != Platform.tw_id.value:
            return None

    cache = getattr(getattr(service, "session", None), "cache", None)
    if not cache:
        return None
    try:
        entry = cache.get((account.viewer_id, account.platform))
    except Exception:  # 账号字段异常时按「没有会话」处理，宁可少刷
        return None
    if entry is None or getattr(entry, "invalidated", False):
        return None
    expires_at = getattr(entry, "expires_at", None)
    if expires_at is not None and now >= expires_at:
        return None
    return entry
