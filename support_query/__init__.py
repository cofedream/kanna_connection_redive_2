import re
from pcr_account import Account, get_ready_service
from .create_img import generate_box_img, generate_support_cards_img
from .auto_refresh import BoxAutoRefresher, summary_text
from .support_cache import as_list, pick_cached_support
from .util import (
    get_clan_member_ids,
    get_clan_members_info,
    get_support_list,
    read_knight_exp_rank,
    apply_cb_ex_equips,
    save_support_units,
    save_player_units,
    search_target,
    str2mode,
    change_support_unit,
)
from ..util.tools import name2id
from ..util.decorator import check_account_qqid, reject_at_others
from ..database.dal import pcr_sqla
from ..basedata import TALENT
from ..setting import SupportQuerySetting
from ..util.text2img import image_draw
from loguru import logger

from hoshino import Service
from hoshino.util import pic2b64
from hoshino.typing import MessageSegment, CQEvent, HoshinoBot

help_text = """
* “+” 表示空格
* 本分类指令只操作自己的账号，不支持 @ 别人（防止误改支援、顶号）
【刷新box缓存】会顶号，请注意，机器人自动上号记录你的box与支援位
【box查询 + 角色名字】（只查自己；角色名输入【所有】则都查）
【公会box查询 + 角色名字】查询自己游戏内公会成员的box，不支持【所有】（需先绑号）
【刷新助战缓存】会顶号，请注意，机器人自动上号记录公会助战
【精准助战 + 角色名字】（别名【精确助战】；角色名输入【所有】则都查）
【上/挂 + X支援 + 角色名字】换自己的助战
　X 可为：公会战/会战/公会/工会战/工会/地下城/露娜塔/关卡
　例：【上公会战支援 环奈】【挂地下城支援 环奈】
【我的助战】查看自己的助战（不要带参数；没有缓存时先发【刷新box缓存】）
【公会深域查询】查询自己游戏内公会成员的深域进度（需先绑号）
""".strip()

sv = Service(
    name="精准助战",  # 功能名
    visible=True,  # 可见性
    enable_on_default=True,  # 默认启用
    help_=help_text,  # 帮助说明
    bundle="pcr助战",  # 帮助分类
)


async def _own_pcrid(qq_id: int):
    """当前默认账号的游戏ID，用于把 BOX 缓存限定在这个账号上。"""
    service = await get_ready_service()
    account = await service.default_account(qq_id)
    return account.viewer_id if account else None


# 会话还在时定时刷新 BOX 缓存：只是发 API 请求，不会重新登录，所以不会顶号。
# 没有会话的账号一律跳过（见 account.live_session），刷新名单只有用过 BOX 的 QQ。
auto_refresher = BoxAutoRefresher(
    interval=SupportQuerySetting.refresh_interval_minutes.value * 60
)


@sv.scheduled_job(
    "interval", minutes=SupportQuerySetting.refresh_interval_minutes.value
)
async def auto_refresh_box_cache():
    if not SupportQuerySetting.auto_refresh.value:
        return
    service = await get_ready_service()
    outcomes = await auto_refresher.run_once(service)
    text = summary_text(outcomes)
    if text:
        logger.info(text)


@sv.on_fullmatch("查box帮助")
async def query_help(bot: HoshinoBot, ev: CQEvent):
    img = image_draw(help_text)
    await bot.send(ev, img)


@sv.on_prefix("精准助战", "精确助战")
@reject_at_others
async def query_clanbattle_support(bot: HoshinoBot, ev: CQEvent):
    name = ev.message.extract_plain_text().strip()
    if not name:
        await bot.send(ev, "请输入角色名字，例如【精准助战 环奈】；输入【所有】查全部")
        return
    ids, msg = name2id(name)
    if msg:
        await bot.send(ev, msg)
        return
    supports = await pcr_sqla.get_support_units(ev.group_id)
    if not supports:
        await bot.send(
            ev, "本群还没有助战缓存，先发【刷新助战缓存】（会顶号，注意别在游戏里）"
        )
        return
    units = search_target(ids, supports)
    if not units:
        await bot.send(ev, "没有找到该角色")
        return
    images = await generate_box_img(units)
    await bot.send(ev, MessageSegment.image(pic2b64(images)))


@sv.on_fullmatch("刷新助战缓存")
@reject_at_others
@check_account_qqid
async def create_support_cache(
    bot: HoshinoBot, ev: CQEvent, account: Account, qq_id: int
):
    try:
        support = await get_support_list("support_query", account)
        self_support = await get_support_list("self_query", account)
    except Exception as e:
        # callapi 出错是抛异常（ApiException / 会话失效 / 断网），不是返回带
        # "server_error" 的 dict；以前那个判断是死代码，用户侧只会「没反应」。
        logger.exception("刷新助战缓存失败")
        await bot.send(ev, f"刷新失败：{e}")
        return

    support_units = as_list(getattr(support, "support_unit_list", None))
    if not support_units:
        # 不在公会、没开公会战、公会里没人设支援时服务器会给空列表；
        # 这时照常落库会先删掉本群已有缓存，再写进一份空的。
        await bot.send(
            ev, "没读到公会助战（可能不在公会、或当前不是会战），本群缓存未改动"
        )
        return

    # dispatch_units 是可选字段（不在公会/没设支援时服务器可能不给），
    # 当成空列表处理，不要在这里抛 TypeError 把整条指令吞掉。
    clan_positions = {
        unit.unit_id: unit.position
        for unit in as_list(self_support.dispatch_units)
        if unit.position in (3, 4)
    }
    self_unit_list = [
        unit_data
        for unit_data in as_list(self_support.unit_list)
        if unit_data.id in clan_positions
    ]
    apply_cb_ex_equips(self_unit_list, self_support.user_ex_equip)

    try:
        await save_support_units(
            support_units + self_unit_list,
            ev.group_id,
            self_support.user_info.user_name,
            self_support.user_info.viewer_id,
        )
    except Exception as e:
        logger.exception("写入助战缓存失败")
        await bot.send(ev, f"刷新失败：{e}")
        return
    await bot.send(ev, "刷新成功")


@sv.on_prefix("box查询")
@reject_at_others
async def query_box(bot: HoshinoBot, ev: CQEvent):
    qq_id = ev.user_id
    name = ev.message.extract_plain_text().strip()
    if not name:
        await bot.send(ev, "请输入角色名字，例如【box查询 环奈】；输入【所有】查全部")
        return
    ids, msg = name2id(name)
    if msg:
        await bot.send(ev, msg)
        return
    supports = await pcr_sqla.get_player_units(qq_id, pcrid=await _own_pcrid(qq_id))
    if not supports:
        await bot.send(
            ev, "没有你的BOX缓存，先发【刷新box缓存】（会顶号，注意别在游戏里）。"
        )
        return
    units = search_target(ids, supports)
    if not units:
        await bot.send(ev, "没有找到该角色")
        return
    images = await generate_box_img(units)
    await bot.send(ev, MessageSegment.image(pic2b64(images)))


@sv.on_prefix("我的助战")
@reject_at_others
async def query_support_box(bot: HoshinoBot, ev: CQEvent):
    if ev.message.extract_plain_text().strip():
        await bot.send(ev, "【我的助战】不要带参数")
        return
    qq_id = ev.user_id
    pcrid = await _own_pcrid(qq_id)
    cached = pick_cached_support(
        await pcr_sqla.get_player_support_units_any_account(qq_id),
        requested_pcrid=pcrid,
    )
    # 一行支援位都没有时不要再发那张空模板：用户只会看到「只有图、没内容」，
    # 根本不知道是没缓存还是没设助战。
    if cached.empty:
        await bot.send(
            ev,
            "没有你的助战缓存。发【刷新box缓存】让我上号读一次"
            "（会顶号，注意别在游戏里）。",
        )
        return
    hint = cached.hint()
    images = await generate_support_cards_img(cached.rows)
    await bot.send(ev, MessageSegment.image(pic2b64(images)))
    if hint:
        await bot.send(ev, hint)


@sv.on_rex(
    r"^(上|挂)(地下城|公会|公会战|会战|工会战|工会|露娜|露娜塔|关卡)支援 ?(\S+)$"
)
@reject_at_others
@check_account_qqid
async def change_player_support_unit(bot, ev, account: Account, qq_id: int):
    info: re.Match = ev["match"]
    mode = str2mode[info[2][:2]]
    ids, msg = name2id(info[3])
    if msg:
        await bot.send(ev, msg)
        return
    if not ids or ids[0] == -1:
        await bot.send(ev, "请指定一个角色，例如【上公会战支援 环奈】")
        return
    if len(ids) > 1:
        await bot.send(ev, "只能输入一个角色")
        return
    try:
        await bot.send(ev, await change_support_unit(account, ids[0], mode))
    except Exception as e:
        logger.exception("更换支援失败")
        await bot.send(ev, f"更换失败：{e}")


@sv.on_fullmatch("刷新box缓存")
@reject_at_others
@check_account_qqid
async def create_self_cache(bot: HoshinoBot, ev: CQEvent, account: Account, qq_id: int):

    player_info = await get_support_list("self_query", account)
    try:
        support_count = await save_player_units(
            player_info.unit_list,
            player_info.user_chara_info,
            player_info.user_ex_equip,
            qq_id,
            player_info.user_info.user_name,
            player_info.user_info.viewer_id,
            friend_support_list=player_info.friend_support_units,
            support_list=player_info.dispatch_units,
        )
    except Exception as e:
        # 以前这里只会写进 error.log，用户端看起来就是「发了没反应」，
        # 然后一直用着空缓存发【我的助战】。
        logger.exception("刷新box缓存失败")
        await bot.send(ev, f"刷新失败：{e}")
        return

    # 前台刚刷过，告诉定时任务这个账号本轮不用再刷，省一次 API 调用
    auto_refresher.mark_refreshed(qq_id, player_info.user_info.viewer_id)

    if support_count:
        await bot.send(ev, f"刷新成功，记录到 {support_count} 个支援位")
    else:
        await bot.send(
            ev,
            "BOX 已刷新，但没读到支援位。"
            "游戏里没设助战、或者不在公会都会这样；设好助战后重新刷新一次。",
        )


@sv.on_prefix("公会box查询")
@reject_at_others
@check_account_qqid
async def query_clanbattle_box(bot: HoshinoBot, ev: CQEvent, account: Account, qq_id: int):
    name = ev.message.extract_plain_text().strip()
    if name == "所有":
        await bot.send(ev, "爬爬，你想累死我")
        return
    if not name:
        await bot.send(ev, "请输入角色名字，例如【公会box查询 环奈】")
        return
    ids, msg = name2id(name)
    if msg:
        await bot.send(ev, msg)
        return

    # 数据源与【公会深域查询】一致：直接读自己账号所在游戏公会的成员，
    # 不再依赖本群绑定（ClanBattleMember）。只读缓存，不上号。
    try:
        pcrids = await get_clan_member_ids(account)
    except Exception as e:
        logger.exception("读取公会成员失败")
        await bot.send(ev, f"读取公会成员失败：{e}")
        return
    if not pcrids:
        await bot.send(ev, "没读到公会成员：你可能不在任何公会，或该账号还没加入公会")
        return

    clan_units = await pcr_sqla.get_player_units_by_pcrids(pcrids)
    if not clan_units:
        await bot.send(
            ev,
            f"公会 {len(pcrids)} 人，但还没有人刷新过 box 缓存。"
            "让成员各发一次【刷新box缓存】（会顶号）后再查。",
        )
        return

    cached_owners = len({unit.pcrid for unit in clan_units})
    coverage = f"公会 {len(pcrids)} 人，其中 {cached_owners} 人有 box 缓存"
    units = search_target(ids, clan_units)
    if not units:
        await bot.send(ev, f"没有找到该角色（{coverage}，图里只会有缓存过的人）")
        return
    images = await generate_box_img(units)
    await bot.send(ev, MessageSegment.image(pic2b64(images)))
    await bot.send(ev, f"{coverage}，只显示有缓存的人")


@sv.on_fullmatch("公会深域查询")
@reject_at_others
@check_account_qqid
async def query_deep_domain(bot: HoshinoBot, ev: CQEvent, account: Account, qq_id: int):
    members = await get_clan_members_info(account)
    member_infos = []
    for member in members:
        # 构建深域进度信息；单个成员字段异常只跳过他自己，不要让整条指令没反应
        try:
            talent_progress = []
            for quest in member.quest_info.talent_quest:
                stage = str((quest.clear_count - 1) // 10 + 1)
                level = (quest.clear_count % 10) or 10
                talent = (
                    TALENT[quest.talent_id - 1]
                    if 0 < quest.talent_id <= len(TALENT)
                    else f"未知深域#{quest.talent_id}"
                )
                talent_progress.append(f"{talent}: {stage}-{level}")

            progress = "/".join(talent_progress) or "无记录"
            member_infos.append(
                f"{member.user_info.user_name}：\n"
                f"公主骑士等级{read_knight_exp_rank(member.user_info.princess_knight_rank_total_exp)}\n"
                f"深域进度：{progress}"
            )
        except Exception:
            logger.exception(f"读取深域进度失败：{getattr(member.user_info, 'user_name', '?')}")
            member_infos.append(f"{getattr(member.user_info, 'user_name', '?')}：读取深域进度失败")

    msg = "公会成员深域进度：\n" + "\n\n".join(member_infos)
    await bot.send(ev, msg)
