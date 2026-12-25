import re
import time

import nonebot
from hoshino import Service, priv
from hoshino.typing import CQEvent, HoshinoBot
from hoshino.util import pic2b64
from nonebot import MessageSegment

from pcr_account import Account, get_ready_service
from pcr_client import check_client

from ..account import monitor_session_source, query
from ..database.dal import pcr_sqla
from ..monitor_session import start_monitor_session
from ..util.runtime import run_group
from .get_img import general_img
from .model import ArenaPool, PrioritizedQueryItem, ArenaItem, arena_manager
from ..setting import ClientSetting
from ..util.decorator import check_account_qqid, reject_at_others
from ..util.member import format_monitor_name, get_member_name, remember_member_name

arena_pool = ArenaPool(ClientSetting.jjc_max.value, 30, 20)

help_text = """
* “+” 表示空格；“#” 开头的指令使用/注册的是群监控
【竞技场监控】监视自己的排名变化（需绑号，不支持 @ 别人）
【#竞技场监控】注册为群监控，群内其他人无需再挂即可使用下面的查询
【竞技场状态】查看竞技场监控状态
【竞技场杀手 + （开启|关闭）+ 竞技场】开启/关闭竞技场提醒，默认全开
【竞技场杀手 + （开启|关闭）+ 公主竞技场】开启/关闭公主竞技场提醒，默认全开
【取消竞技场监控】（监控人或管理）退出自己的监控
【#取消竞技场监控】（监控人或管理）退出群监控
【#竞技场排行榜 + 数字】群监控版，数字1～5，每页10名，输出图片
【竞技场排行榜 + 数字】个人/群监控版，数字1～3，输出文字列表
【公主竞技场排行榜 + 数字】同上，公主竞技场
【竞技场查ID + 排名】查询该排名玩家的信息（输入排名数字，不是UID）
【公主竞技场查ID + 排名】同上，公主竞技场
以上查询类指令都需要先开启【竞技场监控】，或本群已有【#竞技场监控】
⚠️ 监控（含 #群监控）只认发送者本人：不支持 @ 别人 替他开监控（那会拿别人的账号上号，把人在游戏里顶下线）。
""".strip()

sv = Service(
    name="竞技场杀手",  # 功能名
    visible=True,  # 可见性
    enable_on_default=True,  # 默认启用
    help_=help_text,  # 帮助说明
    bundle="pcr竞技场",  # 帮助分类
)


@sv.on_fullmatch("竞技场杀手帮助")
async def jjc_help(bot: HoshinoBot, ev: CQEvent):
    await bot.send(ev, help_text)


@sv.on_prefix("竞技场监控", "#竞技场监控")
@reject_at_others
@check_account_qqid
async def jjc_monitor(bot: HoshinoBot, ev: CQEvent, account: Account, qq_id: int):
    is_group = "#" in ev.raw_message

    await bot.send(ev, f"正在登录账号，请耐心等待，当前监控玩家为{account.name}")

    service = await get_ready_service()
    # 保存账号与会话入口，供每日重置后的下一次会话惰性恢复。
    # 台服不参与共享登录会话，保持原有的退出行为。
    session_kwargs = monitor_session_source(account)
    try:
        arena = arena_manager.generate_arena(qq_id, ev.group_id if is_group else None)

        async def init_monitor(client):
            await arena.init(
                client,
                ev.group_id,
                ev.self_id,
                account.platform,
                account.name or "",
                account.viewer_id or 0,
                **session_kwargs,
            )
            return client

        client = await start_monitor_session(
            account, init=init_monitor, provider=query
        )
    except Exception as e:
        # print(traceback.format_exc())
        await bot.send(ev, str(e))
        return

    run_group[ev.group_id] = ev.self_id
    loop_num = arena.loop_num
    # 监控人以游戏昵称为主（登录后刷新），QQ 昵称只作括注，官方机器人拿不到群名片
    game_name = ""
    try:
        load_index = await check_client(client)
        if load_index and load_index.user_info:
            game_name = load_index.user_info.user_name or ""
    except Exception:
        pass
    arena.account_name = game_name or account.name or arena.account_name
    # 已禁止 @ 别人（见 reject_at_others），qq_id 一定是发送者本人
    arena.monitor_name = remember_member_name(ev)
    message = (
        f"开始监控中, 可以发送【{'#' if is_group else ''}取消竞技场监控】或者顶号退出\n"
        f"#监控编号HN100{loop_num}"
    )
    if len(await service.list_accounts(qq_id)) > 1:
        message += "\n当前使用默认账号，如需换号请先发送【切换默认账号 序号】"
    await bot.send(ev, message)
    await arena_pool.add_task(PrioritizedQueryItem(data=ArenaItem(arena, loop_num)))


@sv.on_fullmatch("竞技场状态")
async def jjc_state(bot: HoshinoBot, ev: CQEvent):
    if not (arena := arena_manager.get_arena(ev.user_id, ev.group_id)):
        await bot.send(ev, "请先开启竞技场监控")
        return

    msg = "监控状态："
    if arena.loop_check:
        msg += "开启" + ("(高占用)" if time.time() - arena.loop_check > 30 else "")
    else:
        msg += "关闭"
    if arena.setting.jjc_notice:
        msg += f"\njjc: {arena.jjc_rank} ({arena.jjc_group})场"
    else:
        msg += "\n竞技场已关闭"
    if arena.setting.grand_notice:
        msg += f"\npjjc: {arena.grand_rank} ({arena.grand_group})场"
    else:
        msg += "\n公主竞技场已关闭"
    msg += f"\n当前监控编号HN100{arena.loop_num}"
    # 游戏昵称不依赖官方机器人接口权限，QQ 昵称拿得到时才括注
    qq_name = arena.monitor_name or await get_member_name(
        bot, ev.group_id, arena.user_id
    )
    msg += f"\n当前监控人{format_monitor_name(arena.account_name, qq_name)}"
    await bot.send(ev, msg)


@sv.on_rex(r"竞技场杀手(开启|关闭)(公主)?竞技场")
async def jjc_set(bot: HoshinoBot, ev: CQEvent):
    ret: re.Match = ev["match"]
    await pcr_sqla.update_jjc_setting(
        ev.user_id,
        {"grand_notice" if bool(ret[2]) else "jjc_notice": ret[1] == "开启"},
    )
    await bot.send(ev, "设置成功")


@sv.on_prefix("竞技场查ID", "公主竞技场查ID")
async def query_jjc_id(bot: HoshinoBot, ev: CQEvent):
    num: str = ev.message.extract_plain_text().strip()
    if not num.isdigit():
        await bot.send(ev, "你一定输入了奇怪的东西，爬爬")
        return
    if not (arena := arena_manager.get_arena(ev.user_id, ev.group_id)):
        await bot.send(ev, "请先开启竞技场监控")
        return
    num = int(num)
    is_grand = "公主" in ev.raw_message
    await arena.refresh_jjc_info(is_grand)
    if (is_grand and arena.grand_rank == num) or (
        not is_grand and arena.jjc_rank == num
    ):
        await bot.send(ev, "此为监控人，无需查询")
        return
    await bot.send(ev, await arena.jjc_query_id(num, is_grand))


@sv.on_fullmatch("取消竞技场监控", "#取消竞技场监控")
async def delete_jjc(bot: HoshinoBot, ev: CQEvent):
    is_group = "#" in ev.raw_message
    if not (
        arena := arena_manager.get_arena(ev.user_id, ev.group_id if is_group else None)
    ):
        await bot.send(ev, "未曾开过竞技场监控")
        return
    if ev.user_id == arena.user_id or priv.check_priv(ev, priv.ADMIN):
        arena.loop_num += 1
        arena_manager.delete_arena(ev.user_id, ev.group_id if is_group else None)
    else:
        await bot.send(ev, "你不是监控人或者管理")


@sv.on_prefix("#竞技场排行榜", "#公主竞技场排行榜")
async def jjc_rank_page(bot: HoshinoBot, ev: CQEvent):
    num: str = ev.message.extract_plain_text().strip()
    is_grand = "公主" in ev.raw_message
    if not num.isdigit():
        await bot.send(ev, "你一定输入了奇怪的东西，爬爬")
        return
    num = int(num)
    if num > 5 or num <= 0:
        await bot.send(ev, "?爬爬，你这个数")
        return
    if not (arena := arena_manager.get_arena(ev.user_id, ev.group_id)):
        await bot.send(ev, "请先开启竞技场监控")
        return
    msg = f"{'公主' if is_grand else ''}竞技场{arena.grand_group if is_grand else arena.jjc_group}号场"
    await bot.send(ev, f"正在查询，请稍等。当前为{msg}")
    imgs = await arena.jjc_query_page(num, is_grand)
    await bot.send(
        ev,
        MessageSegment.image(pic2b64(await general_img(imgs, True))),
    )


@sv.on_prefix("竞技场排行榜", "公主竞技场排行榜")
async def jjc_rank_page_simple(bot: HoshinoBot, ev: CQEvent):
    num: str = ev.message.extract_plain_text().strip()
    is_grand = "公主" in ev.raw_message
    if not num.isdigit():
        await bot.send(ev, "你一定输入了奇怪的东西，爬爬")
        return
    num = int(num)
    if num > 3 or num <= 0:
        await bot.send(ev, "?爬爬，你这个数")
        return
    if not (arena := arena_manager.get_arena(ev.user_id, ev.group_id)):
        await bot.send(ev, "请先开启竞技场监控")
        return
    msg = f"{'公主' if is_grand else ''}竞技场{arena.grand_group if is_grand else arena.jjc_group}号场"
    await bot.send(ev, f"正在查询，请稍等。当前为{msg}")
    msg = await arena.jjc_query_simple(num, is_grand)
    await bot.send(ev, "\n".join(msg))


@nonebot.on_startup
async def start_loop_handle():
    arena_pool.init()
