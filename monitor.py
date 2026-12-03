"""监控运行状态：``run_group`` 缓存与「缓存运行群 / 提醒掉线」维护指令。

账号指令已经迁移到 pcr-account，这两个指令只维护 kanna 自己的监控运行群
状态，所以继续留在 kanna。
"""

import contextlib

from hoshino import Service
from hoshino.typing import CQEvent, HoshinoBot
from nonebot import get_bot

from .basedata import FilePath
from .util.runtime import run_group
from .util.tools import load_config, write_config

sv_help = """
【缓存运行群】把当前监控运行群写入文件
【提醒掉线】向缓存的运行群发送掉线提醒
账号绑定/查看/解绑请发送【绑定账号帮助】（由 pcr-account 提供）
"""

sv = Service(
    "你只需要好好出刀", help_=sv_help, visible=True, bundle="pcr账号"
)


@sv.on_fullmatch("缓存运行群")
async def cache_run_group(bot: HoshinoBot, ev: CQEvent):
    write_config(FilePath.run_group.value, run_group)
    await bot.send(ev, "成功")


@sv.on_fullmatch("提醒掉线")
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
