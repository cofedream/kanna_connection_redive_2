"""账号登录入口：登录会话由 pcr-account 的进程级单例统一提供。

绑定/查看/解绑/切换默认账号的指令已经由 pcr-account 插件注册，kanna 不再
重复实现。业务模块（出刀监控、竞技场、BOX/助战查询）只需要 ``query``：
拿到的是和其他插件共享的已登录客户端缓存，不会为同一个账号重复登录。
"""

from __future__ import annotations

from pcr_account import get_ready_service


async def query(account, is_force: bool = False):
    """返回已登录客户端；``is_force`` 为真时强制重新登录。"""
    service = await get_ready_service()
    return await service.query(account, is_force)
