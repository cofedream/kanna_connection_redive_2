import functools
import time

import traceback
from typing import List, Optional, Union

import pandas as pd
from hoshino.modules.priconne.chara import fromid
from hoshino.util import pic2b64
from loguru import logger
from pcr_account import Account
from pcr_client.common import SupportUnitSetting
from pcr_client.response import (
    ClanBattleSupportUnitList2Response,
    LoadIndexResponse,
    ClanBattleSupportUnitLight,
    ProfileGetResponse,
    UnitData,
)

from ..account import query
from ..database.models import PlayerUnit, SupportUnit
from ..database.dal import pcr_sqla
from ..basedata import FilePath
from .box_cache import apply_cb_ex_equips, save_player_units
from .create_img import generate_box_img
from .support_cache import as_list, letter2chinese, parse_unit_data
from .support_slot import cache_slot, positions, slot_index
from nonebot import MessageSegment

def search_target(
    targets: List[int], units: List[Union[PlayerUnit, SupportUnit]]
) -> List[Union[PlayerUnit, SupportUnit]]:
    # 角色名没解析出来时 targets 是空列表，不能直接下标，否则整条指令静默失败
    if not targets:
        return []
    return (
        units
        if targets[0] == -1
        else [unit for unit in units if unit.unit_id in targets]
    )


async def get_support_list(
    info: str, account: Account
) -> Union[ClanBattleSupportUnitList2Response, LoadIndexResponse]:
    client = await query(account)
    if info == "support_query":
        home_index = await client.home_index()
        return await client.support_unit_list_2(home_index.user_clan.clan_id)
    if info == "self_query":
        return await client.load_index()


async def get_clan_members_info(account: Account) -> List[ProfileGetResponse]:
    client = await query(account)
    home_index = await client.home_index()
    clan_info = await client.clan_info(home_index.user_clan.clan_id)
    return [
        await client.profile_get(member.viewer_id) for member in clan_info.clan.members
    ]


async def get_clan_member_ids(account: Account) -> List[int]:
    """发送者账号所在游戏公会的成员 viewer_id（去重排序）。

    只发 home_index + clan_info 两次请求：公会 box 查询是拿这批 viewer_id
    去本地缓存里匹配，不需要像深域查询那样逐个 profile_get 读进度。
    不在公会（clan_id 为 0）时返回空列表。
    """
    client = await query(account)
    home_index = await client.home_index()
    clan_id = home_index.user_clan.clan_id
    if not clan_id:
        return []
    clan_info = await client.clan_info(clan_id)
    return sorted(
        {member.viewer_id for member in as_list(clan_info.clan.members)}
    )


async def save_support_units(
    support_units: List[Union[ClanBattleSupportUnitLight, UnitData]],
    gid: int,
    name: str,
    viewer_id: int,
):
    temp_units = []
    for unit in support_units:
        if isinstance(unit, ClanBattleSupportUnitLight):
            unit_data = unit.unit_data
            unit_info = {
                "pcrid": unit.owner_viewer_id,
                "name": unit.owner_name,
            }
        else:
            unit_data = unit
            unit_info = {"pcrid": viewer_id, "name": name}
        unit_info.update(parse_unit_data(unit_data))
        unit_info.update(
            {
                "group_id": gid,
                "special_attribute": (
                    letter2chinese(unit_data.bonus_param.dict())
                    if unit_data.bonus_param
                    else "刷新者本人，不显示加成"
                ),
            }
        )
        temp_units.append(SupportUnit(**unit_info))
    await pcr_sqla.refresh_support_units(temp_units, gid)


mode2str = {1: "地下城", 2: "团队战/露娜塔", 3: "关卡"}
str2mode = {v: k for k, v in mode2str.items()}
str2mode.update({"公会": 2, "露娜": 2, "地下": 1, "工会": 2, "会战": 2})


async def change_support_unit(
    account: Account,
    support_unit_id: int,
    mode: int,
    position: Optional[int] = None,
    include_image: bool = True,
    user_id: Optional[int] = None,
):
    """把某个角色挂到支援位。

    ``position`` 为接口里的坑位（1/2/3/4），``None`` 表示没指定：
    先填空位，两个都满了就下掉**挂得最久**的那个；指定了就只动那个坑位，
    占着的人同样受「不足 30 分钟不能结束」的限制。

    ``user_id`` 给了就在成功后顺手改本地缓存的那一行支援位，这样【我的助战】
    立刻是对的，不用等下一次【刷新box缓存】。
    """
    result = ""
    changed = False
    try:
        client = await query(account)
        player_info = await client.load_index()
        support_unit_name = fromid(support_unit_id).name
        unit_id = support_unit_id * 100 + 1
        mode_str = mode2str[mode]

        support_info = await client.get_support_unit_setting()

        current_support: List[List[SupportUnitSetting]] = [[], [], []]
        for unit in support_info.clan_support_units:
            if unit.position <= 2:
                current_support[0].append(unit)
            else:
                current_support[1].append(unit)

        for unit in support_info.friend_support_units:
            current_support[2].append(unit)

        for i in mode2str:
            for unit in current_support[i - 1]:
                if unit.unit_id == unit_id:
                    return (
                        f"{support_unit_name}已经在{mode2str[i]}支援中"
                        f"（第{slot_index(i, unit.position)}位）"
                    )

        unit_info = next(
            (unit for unit in player_info.unit_list if unit.id == unit_id),
            None,
        )
        if not unit_info:
            return f"未找到{support_unit_name}的数据，可能是未解锁"
        if unit_info.unit_level <= 10:
            return f"{support_unit_name}的等级过低(<=10级)，不可设置支援"

        # 地下城：clan_support_units support_type=1 position=1/2 mode=1
        # 团队战/露娜塔：clan_support_units support_type=1 position=3/4 mode=2
        # 关卡：friend_support_units support_type=2 position=1/2 mode=3
        # "action": 1=上 2=下
        # "unit_id": xxxx01
        target_support = current_support[mode - 1]
        support_type = 2 if mode == 3 else 1

        async def end_support(unit: SupportUnitSetting):
            """结束某个支援，返回回话片段。"""
            await client.change_support_unit(
                support_type=support_type,
                position=unit.position,
                action=2,
                unit_id=unit.unit_id,
            )
            return f"成功终止{fromid(unit.unit_id // 100).name}的{mode_str}支援\n"

        if position is None:
            # 没点名坑位：先填空位，两个都满了才下掉挂得最久的那个
            occupied_positions = {unit.position for unit in target_support}
            free = [p for p in positions(mode) if p not in occupied_positions]
            if free:
                try_position = free[0]
            else:
                available_change = [
                    x
                    for x in target_support
                    if time.time() - x.support_start_time > 1800
                ]
                if not available_change:  # 若无法终止原支援，程序终止
                    return f"{mode_str}当前已挂满且均不足30分钟，无法结束支援"
                # 若两个都可终止，终止挂的时间较早的那个
                try_change = min(available_change, key=lambda x: x.support_start_time)
                try_position = try_change.position
                result += await end_support(try_change)
        else:
            # 点名第几位：空着就放，占着就先结束那位（同样受 30 分钟限制）
            try_position = position
            occupied = next(
                (unit for unit in target_support if unit.position == position),
                None,
            )
            if occupied:
                hung = time.time() - occupied.support_start_time
                if hung <= 1800:
                    wait = int(1800 - hung) // 60 + 1
                    return (
                        f"{mode_str}第{slot_index(mode, position)}位正挂着"
                        f"{fromid(occupied.unit_id // 100).name}，"
                        f"不足30分钟不能结束（还要等{wait}分钟），"
                        f"可以换另一位或不指定坑位"
                    )
                result += await end_support(occupied)

        await client.change_support_unit(
            support_type=support_type,
            position=try_position,
            action=1,
            unit_id=unit_id,
        )
        changed = True
        result += (
            f"成功将{support_unit_name}挂上{mode_str}支援"
            f"（第{slot_index(mode, try_position)}位）\n"
        )

        # 本地缓存跟着改一行，否则【我的助战】还停在刷新前的样子
        if user_id is not None:
            try:
                await pcr_sqla.set_support_position(
                    user_id,
                    account.viewer_id,
                    cache_slot(mode, try_position),
                    support_unit_id,
                )
            except Exception:
                logger.exception("回写支援位缓存失败（不影响这次换支援）")

        # 下面都是「确认图」的收尾工作：支援已经改成功了，画不出来也只能少张图，
        # 不能让异常把结论翻成「更换失败」。
        try:
            apply_cb_ex_equips([unit_info], player_info.user_ex_equip)
            unit_info = parse_unit_data(unit_info)
            unit_info["support_position"] = try_position
            unit_info["user_id"] = account.user_id
            unit_info["pcrid"] = account.viewer_id
            unit_info["name"] = account.name
            unit_info["love_level"] = next(
                (
                    love.love_level
                    for love in player_info.user_chara_info
                    if love.chara_id == support_unit_id
                ),
                0,
            )
            if include_image:
                result += MessageSegment.image(
                    pic2b64(await generate_box_img([PlayerUnit(**unit_info)]))
                )
        except Exception as e:
            logger.exception("生成助战确认图失败")
            result += f"（确认图生成失败：{e}）"
    except Exception as e:
        traceback.print_exc()
        if changed:
            # 上支援那一步已经成功了，别把后面的异常说成「更换失败」
            return result + f"（后续处理出错：{e}）"
        return f"更换失败：{e}"
    return result


@functools.lru_cache(maxsize=128)
def read_knight_exp_rank(target_value: int) -> int:
    df = pd.read_csv(FilePath.data.value / "rank_exp.csv")
    exp_values = df.iloc[:, 0].values  # 第一列是经验值
    rank_values = df.iloc[:, 1].values  # 第二列是等级

    # 找到所有满足条件的索引
    valid_indices = exp_values <= target_value

    return int(rank_values[valid_indices][-1]) if valid_indices.any() else 1
