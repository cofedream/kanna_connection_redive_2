import functools
import time

import traceback
from typing import List, Union

import pandas as pd
from hoshino.modules.priconne.chara import fromid
from hoshino.util import pic2b64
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
    include_image: bool = True,
):
    result = ""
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
                    return f"{support_unit_name}已经在{mode2str[i]}支援中"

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
        num_support = len(target_support)

        try_position = {1, 2} if mode != 2 else {3, 4}  # 查询目标支援是否有坑位。
        if num_support == 0:  # 若有坑位，记录坑位。
            try_position = try_position.pop()
        elif num_support == 1:
            try_position = (try_position - {target_support[0].position}).pop()
        else:  # 若无坑位，查询是否可终止原支援
            available_change = [
                x for x in target_support if time.time() - x.support_start_time > 1800
            ]
            if not available_change:  # 若无法终止原支援，程序终止
                return f"{mode_str}当前已挂满且均不足30分钟，无法结束支援"
            # 若两个都可终止，终止挂的时间较早的那个
            try_change = min(available_change, key=lambda x: x.support_start_time)
            try_position = try_change.position

            await client.change_support_unit(
                support_type=2 if mode == 3 else 1,
                position=try_position,
                action=2,
                unit_id=try_change.unit_id,
            )
            result += (
                f"成功终止{fromid(try_change.unit_id // 100).name}的{mode_str}支援\n"
            )

        await client.change_support_unit(
            support_type=2 if mode == 3 else 1,
            position=try_position,
            action=1,
            unit_id=unit_id,
        )
        result += f"成功将{support_unit_name}挂上{mode_str}支援\n"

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
        traceback.print_exc()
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
