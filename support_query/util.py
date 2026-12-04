import base64
import functools
import gzip
import json
import time

import traceback
from typing import Dict, List, Union

import pandas as pd
from hoshino.modules.priconne.chara import fromid
from hoshino.util import pic2b64
from pcr_account import Account
from pcr_client.common import SupportUnitSetting
from pcr_client.response import (
    ClanBattleSupportUnitList2Response,
    InventoryInfo,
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
from .support_cache import letter2chinese, parse_unit_data
from nonebot import MessageSegment

def search_target(
    targets: List[int], units: List[Union[PlayerUnit, SupportUnit]]
) -> List[Union[PlayerUnit, SupportUnit]]:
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


def generate_unit2library(target_rank: float, target_units: List[UnitData]) -> list:
    return [
        {
            "e": "".join(["1" if equip.is_slot else "0" for equip in unit.equip_slot]),
            "p": unit.promotion_level,
            "r": str(unit.unit_rarity),
            "u": hex(unit.id // 100)[2:],
            "t": str(target_rank),
            "q": (
                str(unit.unique_equip_slot[0].enhancement_level)
                if unit.unique_equip_slot and unit.unique_equip_slot[0].rank > 0
                else "0"
            ),
            "b": "true" if unit.exceed_stage else "false",
            "f": False,
        }
        for unit in target_units
    ]


def get_library_equip_data(equip_list: List[InventoryInfo]) -> list:
    return [
        {
            "c": hex(equip.stock)[2:],
            "e": hex(equip.id)[2:],
            "a": "1",
        }
        for equip in equip_list
    ]


def get_library_memory_data(target_units: List[UnitData]) -> list:
    return [{"c": "0", "u": hex(unit.id)[2:]} for unit in target_units]


async def export_library(target_units: Dict[float, List[int]], account: Account) -> str:
    index = await get_support_list("self_query", account)
    query_units: Dict[float, List[UnitData]] = {
        target_rank: [] for target_rank in target_units
    }
    for unit in index.unit_list:
        if not target_units:
            break
        for target_rank in target_units:
            if unit.id // 100 in target_units[target_rank]:
                query_units[target_rank].append(unit)
                target_units[target_rank].remove(unit.id // 100)
                if not target_units[target_rank]:
                    del target_units[target_rank]
                break
    units = []
    all_units = []
    for rank in query_units:
        units += generate_unit2library(rank, query_units[rank])
        all_units += query_units[rank]

    json_str = json.dumps(
        [
            units,
            get_library_equip_data(index.user_equip),
            get_library_memory_data(all_units),
        ]
    )
    return base64.b64encode(gzip.compress(json_str.encode("utf-8"))).decode("utf-8")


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
