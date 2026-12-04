"""监控运行状态：``run_group`` 缓存与「缓存运行群 / 提醒掉线」维护指令。

账号指令已经迁移到 pcr-account，这两个指令只维护 kanna 自己的监控运行群
状态，所以继续留在 kanna。

指令仅限配置里的超管（SUPERUSERS）私聊使用。当前 HoshinoBot 核心不会把
私聊消息派发给 Service 触发器：``priv.check_priv`` 对私聊恒为 False，
``msghandler`` 的触发器链也只跑群消息。因此这里用 ``message_preprocessor``
在私聊里自行分发，Service 只保留名字、帮助和帮助分类。
"""

import contextlib

from hoshino import Service, message_preprocessor, priv
from hoshino.typing import CQEvent, HoshinoBot
from nonebot import get_bot

from .basedata import FilePath
from .util.runtime import run_group
from .util.tools import load_config, write_config

sv_help = """
【缓存运行群】把当前监控运行群写入文件（仅超管，仅私聊）
【提醒掉线】向缓存的运行群发送掉线提醒（仅超管，仅私聊）
账号绑定/查看/解绑请发送【绑定账号帮助】（由 pcr-account 提供）
"""

sv = Service(
    "监控维护",
    help_=sv_help,
    # 帮助面板只能按布尔值过滤，做不到「只对管理员展示」，所以整体隐藏。
    visible=False,
    # 没有任何群触发器，这个值只表达「不向普通群员开放」。
    use_priv=priv.ADMIN,
    bundle="pcr监控",
)


async def cache_run_group(bot: HoshinoBot, ev: CQEvent):
    write_config(FilePath.run_group.value, run_group)
    await bot.send(ev, "成功")


async def offline_remind(bot: HoshinoBot, ev: CQEvent):
    bot = get_bot()
    for gid in (group_dict := load_config(FilePath.run_group.value)):
        with contextlib.suppress(Exception):
            await bot.send_group_msg(
                self_id=group_dict[gid],
                group_id=gid,
                message="遭遇神秘的桥本环奈偷袭，请检查监控",
            )
    write_config(FilePath.run_group.value, {})
    await bot.send(ev, "成功")


_private_commands = {
    "缓存运行群": cache_run_group,
    "提醒掉线": offline_remind,
}


@message_preprocessor
async def private_maintenance_commands(bot: HoshinoBot, ev: CQEvent, _):
    """私聊入口：只认这两个指令，其余消息原样交给后面的处理链。"""
    if ev.get("message_type") != "private":
        return
    handler = _private_commands.get(ev.message.extract_plain_text().strip())
    if handler is None:
        return

    if priv.get_user_priv(ev) != priv.SUPERUSER:
        await bot.send(ev, "权限不足：该指令仅超管私聊可用")
    else:
        await handler(bot, ev)
    return True
