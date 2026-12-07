import functools

from hoshino import priv
from pcr_account import get_ready_service

from .tools import at_others, get_qid
from hoshino.typing import HoshinoBot, CQEvent


AT_OTHERS_TIP = (
    "本功能不再支持 @ 别人，请去掉 @ 后只操作自己的账号；"
    "需要用别人的账号请让本人来发。"
)


def reject_at_others(func):
    """只允许操作本人账号的指令不再接受 @ 别人。

    目前用于助战/BOX 分类与出刀、竞技场监控。必须放在 ``check_account_qqid``
    **外层**：先拦 @，避免拿被 @ 者的账号做权限判断，甚至替别人上号
    （会顶号，助战还会清掉他已挂的支援）。
    """

    @functools.wraps(func)
    async def wrapper(bot: HoshinoBot, ev: CQEvent, *arg, **kwarg):
        if at_others(ev):
            await bot.send(ev, AT_OTHERS_TIP)
            return
        return await func(bot, ev, *arg, **kwarg)

    return wrapper


def check_account_qqid(func):
    """取发送者本人的默认账号，注入 ``account`` 与 ``qq_id``。

    只认发送者：调用点外层都有 ``reject_at_others``，``@ 别人`` 在进来之前
    就被拦掉了，所以这里不再有「替别人找账号」的分支（原先那套
    ``allow_others`` 权限等级也没有指令能改了）。
    """

    @functools.wraps(func)
    async def wrapper(bot: HoshinoBot, ev: CQEvent, *arg, **kwarg):
        qq_id = ev.user_id

        service = await get_ready_service()
        if not (account := await service.default_account(qq_id)):
            await bot.send(ev, "没有绑定账号，请发送【绑定账号帮助】（先加机器人好友）")
            return

        return await func(bot, ev, *arg, account=account, qq_id=qq_id, **kwarg)

    return wrapper


def check_priv_adimin(allow_self: bool = True):

    def decorator(func):

        @functools.wraps(func)
        async def wrapper(bot: HoshinoBot, ev: CQEvent, *arg, **kwarg):
            qq_id, is_other = get_qid(ev)
            if not priv.check_priv(ev, priv.ADMIN) and (not allow_self or is_other):
                await bot.send(ev, "权限不足,需要管理员权限")
                return

            return await func(bot, ev, *arg, qq_id=qq_id, **kwarg)

        return wrapper

    return decorator
