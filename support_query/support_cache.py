"""助战 / BOX 缓存的纯逻辑。

这里只放**不依赖 hoshino、不碰数据库**的规则：

- 支援位映射：``friend_support_units`` 的 position 1/2 存成 1/2（冒险），
  ``dispatch_units`` 的 position 1~4 存成 3~6（3/4 地下城、5/6 战队竞赛）；
- 缺省值兜底：``load_index`` 里 ``friend_support_units`` / ``dispatch_units`` /
  ``user_chara_info`` 都是可选字段，装备格也不保证 6 格，缺了要当 0/未装备处理，
  不能整条 BOX 刷新炸掉；
- 缓存归属：``我的助战`` 按当前默认账号的 ``pcrid`` 精确查，查不到时判断是
  「根本没缓存」还是「缓存属于另一个账号」，两种情况给不同提示。

``util.py`` 负责登录与落库，``create_img.py`` 负责画图，两边的判断都走这里，
所以这些规则可以脱离 bot 单测（见 ``tests/test_support_cache.py``）。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from ..basedata import EquipRankExp

# 支援位总数：1/2 好友位，3~6 公会战（地下城）与关卡位
SLOT_COUNT = 6

# dispatch_units 的 position 上限，对应缓存列的 3~6
CLAN_SLOT_MAX = 4

bonus_dict = {
    "atk": "物理攻击力",
    "crt": "物理暴击率",
    "matk": "魔法攻击力",
    "mcrt": "魔法暴击率",
    "erec": "TP自动回复",
    "hp": "血量",
    "def": "物理防御力",
    "mdef": "魔法防御力",
    "hrec_rate": "回复量上升",
    "erec_rate": "TP上升",
}

unique_equipment_enhance_data = [
    [
        (0, 10),
        (90, 15),
        (240, 25),
        (490, 40),
        (890, 50),
        (1390, 60),
        (1990, 75),
        (2740, 100),
    ],
    [50, 60, 75, 95, 120, 150],
]
ex_equip_enhance_data = [
    (150, 400, 800),
    (150, 400, 800, 1300),
    (800, 1800, 3000, 4400, 6000),  # 后面一样了
]


def as_list(value) -> list:
    """可选列表字段统一成 list：``None`` / 单值 / 元组都不炸。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def chara_id_of(unit_id) -> int:
    """完整角色 id（104301）与简写角色 id（1043）都归一到 1043。"""
    try:
        unit_id = int(unit_id or 0)
    except (TypeError, ValueError):
        return 0
    if unit_id >= 100000:
        return unit_id // 100
    return unit_id


def is_valid_position(position) -> bool:
    """支援位只有 1~6，其余（0/None/负数/越界）都不是有效支援位。"""
    try:
        position = int(position or 0)
    except (TypeError, ValueError):
        return False
    return 1 <= position <= SLOT_COUNT


def friend_slots(friend_support_list) -> Dict[int, int]:
    """``friend_support_units`` -> {角色id: 支援位}，只收 1/2。"""
    slots: Dict[int, int] = {}
    for item in as_list(friend_support_list):
        chara_id = chara_id_of(getattr(item, "unit_id", None))
        position = getattr(item, "position", None)
        if not chara_id or not is_valid_position(position):
            continue
        slots.setdefault(chara_id, int(position))
    return slots


def clan_slots(clan_support_list) -> Dict[int, int]:
    """``dispatch_units`` -> {角色id: 支援位}，position 1~4 存成 3~6。"""
    slots: Dict[int, int] = {}
    for item in as_list(clan_support_list):
        chara_id = chara_id_of(getattr(item, "unit_id", None))
        try:
            position = int(getattr(item, "position", None) or 0)
        except (TypeError, ValueError):
            continue
        if not chara_id or not 1 <= position <= CLAN_SLOT_MAX:
            continue
        slots.setdefault(chara_id, position + 2)
    return slots


def support_position_for(unit_id, friend_map, clan_map) -> int:
    """同一个角色既在好友位又在公会位时，按好友位算（与游戏里两处独立展示一致）。"""
    chara_id = chara_id_of(unit_id)
    if not chara_id:
        return 0
    return int(friend_map.get(chara_id) or clan_map.get(chara_id) or 0)


def love_map(loves) -> Dict[int, int]:
    return {
        chara_id_of(getattr(love, "chara_id", None)): int(
            getattr(love, "love_level", 0) or 0
        )
        for love in as_list(loves)
        if chara_id_of(getattr(love, "chara_id", None))
    }


def love_level_for(mapping: Mapping[int, int], chara_id) -> int:
    """没练过的角色没有 user_chara_info 记录，按 0 级好感算，不是错误。"""
    return int(mapping.get(chara_id_of(chara_id), 0) or 0)


def equip_slots(unit_data) -> List[Any]:
    """补齐到 6 格；缺格用 None 表示，解析时当「未装备」。"""
    slots = as_list(getattr(unit_data, "equip_slot", None))[:6]
    return slots + [None] * (6 - len(slots))


def ex_equip_slots(unit_data) -> List[Any]:
    """通常 ex 装备只有 3 个坑，缺的当没装备。"""
    slots = as_list(getattr(unit_data, "ex_equip_slot", None))[:3]
    return slots + [None] * (3 - len(slots))


def cb_ex_equip_slots(unit_data) -> List[Any]:
    """会战 ex 装备只有 3 个坑，缺的当没装备。"""
    slots = as_list(getattr(unit_data, "cb_ex_equip_slot", None))[:3]
    return slots + [None] * (3 - len(slots))


def equip_exp2star(num: int, exp: int, rank: int) -> str:
    if num == 0:
        return "未装备"
    elif rank < 4:  # 没星
        return "已装备"
    elif 4 <= rank < 7:  # 3星
        return next(
            (
                str(i)
                for i in range(3)
                if EquipRankExp.sliver.value[i]
                <= exp
                < EquipRankExp.sliver.value[i + 1]
            ),
            "3",
        )
    elif 7 <= rank < 11:
        for i in range(5):
            if EquipRankExp.golden.value[i] <= exp < EquipRankExp.golden.value[i + 1]:
                return str(i)
    else:  # 以后都一样了
        for i in range(5):
            if EquipRankExp.purple.value[i] <= exp < EquipRankExp.purple.value[i + 1]:
                return str(i)
    return "5"


def ex_equip_exp2star(exp: int, equipment_id: int) -> int:
    if not equipment_id:
        return 0
    rank = equipment_id % 1000 // 100
    rank = 2 if rank > 3 else rank - 1
    exp_list = ex_equip_enhance_data[rank]
    return next(
        (i for i, star_exp in enumerate(exp_list) if exp < star_exp),
        len(exp_list),
    )


def get_unique_equip_level_from_pt(is_have: int, exp: int, slot_num=1) -> int:
    if is_have == 0:
        return -1
    if slot_num == 1:
        unquie_equip = unique_equipment_enhance_data[0]
        if exp <= unquie_equip[0][0]:  # z专武初始1级
            level = 1 + (exp / unquie_equip[0][1])
        elif exp <= unquie_equip[-1][0]:  # 一开始毫无规律，打表
            for index, stage in enumerate(unquie_equip):
                low = stage[0]
                if low < exp <= unquie_equip[index + 1][0]:
                    level = (exp - low) / stage[1] + index * 10
        else:  # 后面每升10级，升一级所需经验值+25，10级为一组，等差数列
            exp -= unquie_equip[-1][0]
            # 等差公式求出经验值多余多少个10级，向下取整
            n = int((-7 + (49 + 4 * exp / 125) ** 0.5) / 2)
            if n <= 7:  # 算出多多少级
                level = 70 + 10 * n + (exp - 875 * n - 125 * (n) ** 2) / (75 + 25 * n)
            else:  # 每次需要250经验值值时不再增长
                n = 7
                level = 70 + 10 * n + (exp - 875 * n - 125 * (n) ** 2) / 250
        return int(level)
    else:  # slot_num == 2
        unquie_equip = unique_equipment_enhance_data[1]
        return next(
            (index for index, stage in enumerate(unquie_equip) if exp <= stage),
            0,
        )


def letter2chinese(bonus_param: dict) -> str:
    bouns = ""
    for letter in list(bonus_param):
        if not bonus_param[letter]:
            continue
        if letter in bonus_dict:
            bouns += f"{bonus_dict[letter]}：{bonus_param[letter]}，"
    return bouns[:-1]


def _skill_level(skills, index: int) -> int:
    skills = as_list(skills)
    if index >= len(skills):
        return 0
    return int(getattr(skills[index], "skill_level", 0) or 0)


def parse_unit_data(unit_data) -> dict:
    """游戏侧 UnitData -> PlayerUnit 字段。

    所有可选字段都兜底：缺装备格 / 缺技能 / 缺 ex 装备都只会让对应项变成
    0 或「未装备」，不会抛异常把整个 BOX 刷新打断。
    """
    unit_info = {
        "unit_id": chara_id_of(getattr(unit_data, "id", None)),
        "rarity": int(getattr(unit_data, "unit_rarity", 0) or 0),
        "battle_rarity": int(getattr(unit_data, "battle_rarity", 0) or 0),
        "unique_level": -1,
        "unique_level2": -1,
        "level": int(getattr(unit_data, "unit_level", 0) or 0),
        "rank": int(getattr(unit_data, "promotion_level", 0) or 0),
        **{f"equip_id_{i}": 0 for i in range(1, 7)},
        **{
            f"{prefix}_{i}": 0
            for prefix in ("ex_equip", "cb_ex_equip")
            for i in range(1, 3 + 1)
        },
        **{
            f"{prefix}_{i}_level": 0
            for prefix in ("ex_equip", "cb_ex_equip")
            for i in range(1, 3 + 1)
        },
    }

    unique_slots = as_list(getattr(unit_data, "unique_equip_slot", None))
    if unique_slots:
        unit_info["unique_level"] = get_unique_equip_level_from_pt(
            unique_slots[0].is_slot,
            unique_slots[0].enhancement_pt,
        )
        if len(unique_slots) > 1:
            unit_info["unique_level2"] = get_unique_equip_level_from_pt(
                unique_slots[1].is_slot,
                unique_slots[1].enhancement_pt,
                slot_num=2,
            )

    for index, slot in enumerate(equip_slots(unit_data)):
        unit_info[f"equip_{index + 1}"] = (
            equip_exp2star(slot.is_slot, slot.enhancement_pt, unit_info["rank"])
            if slot is not None
            else "未装备"
        )
        if slot is not None:
            unit_info[f"equip_id_{index + 1}"] = int(
                getattr(slot, "id", 0) or 0
            )

    unit_info["union_burst"] = _skill_level(getattr(unit_data, "union_burst", None), 0)
    unit_info["main_1"] = _skill_level(getattr(unit_data, "main_skill", None), 0)
    unit_info["main_2"] = _skill_level(getattr(unit_data, "main_skill", None), 1)
    unit_info["ex"] = _skill_level(getattr(unit_data, "ex_skill", None), 0)

    for prefix, slots in (
        ("ex_equip", ex_equip_slots(unit_data)),
        ("cb_ex_equip", cb_ex_equip_slots(unit_data)),
    ):
        for index, ex_equip in enumerate(slots, 1):
            if ex_equip is None:
                continue
            equipment_id = int(getattr(ex_equip, "ex_equipment_id", 0) or 0)
            unit_info[f"{prefix}_{index}"] = equipment_id
            unit_info[f"{prefix}_{index}_level"] = ex_equip_exp2star(
                getattr(ex_equip, "enhancement_pt", 0) or 0,
                equipment_id,
            )
    return unit_info


def build_player_unit_rows(
    units,
    loves,
    qid: int,
    name: str,
    viewer_id: int,
    friend_support_list=None,
    support_list=None,
) -> List[dict]:
    """BOX + 支援设置 -> 待落库的 PlayerUnit 字段。

    ``friend_support_list`` / ``support_list`` / ``loves`` 允许为 None
    （``load_index`` 里这些字段都是可选的，服务器不给就没有），此时所有角色
    都存成「非支援位」，BOX 本身照样能查。
    """
    friend = friend_slots(friend_support_list)
    clan = clan_slots(support_list)
    loves_by_chara = love_map(loves)
    rows: List[dict] = []
    for unit_data in as_list(units):
        full_id = getattr(unit_data, "id", None)
        unit_info = parse_unit_data(unit_data)
        if not unit_info["unit_id"]:
            continue
        unit_info.update(
            {
                "love_level": love_level_for(loves_by_chara, unit_info["unit_id"]),
                "user_id": qid,
                "pcrid": viewer_id,
                "name": name,
                "support_position": support_position_for(full_id, friend, clan),
            }
        )
        rows.append(unit_info)
    return rows


def support_slot_count(rows) -> int:
    """落库行里真正占着支援位的条数，用于刷新反馈。"""
    return sum(
        1 for row in as_list(rows) if is_valid_position(row.get("support_position"))
    )


@dataclass
class CachedSupport:
    """``我的助战`` 查到的缓存：行 + 归属 + 与当前默认账号是否一致。"""

    rows: List[Any] = field(default_factory=list)
    pcrid: Optional[int] = None
    requested_pcrid: Optional[int] = None

    @property
    def empty(self) -> bool:
        return not self.rows

    @property
    def other_account(self) -> bool:
        return (
            bool(self.rows)
            and self.requested_pcrid is not None
            and self.pcrid is not None
            and self.pcrid != self.requested_pcrid
        )

    def hint(self) -> str:
        """图前面那句说明；没什么要解释的就返回空串。"""
        if self.empty:
            return ""
        if self.other_account:
            return (
                f"当前默认账号（{self.requested_pcrid}）没有助战缓存，"
                f"下面是账号 {self.pcrid} 的缓存。"
                "换了默认账号的话，用那个号重新发【刷新box缓存】。"
            )
        if self.requested_pcrid is None:
            return "没有找到默认账号，按已缓存的账号显示；请先绑定账号。"
        return ""


def pick_cached_support(rows, requested_pcrid=None) -> CachedSupport:
    """在一份（可能跨账号的）支援行里挑出要展示的那一组。

    优先用当前默认账号（``requested_pcrid``）的缓存；没有就退回到缓存最多的
    那个账号（同数量时取 pcrid 小的，保证结果可复现），并标记 ``other_account``。
    非法支援位在这里就丢掉，避免画图端下标越界。
    """
    grouped: Dict[Optional[int], List[Any]] = {}
    for row in as_list(rows):
        if not is_valid_position(getattr(row, "support_position", None)):
            continue
        grouped.setdefault(getattr(row, "pcrid", None), []).append(row)

    if not grouped:
        return CachedSupport([], None, requested_pcrid)

    if requested_pcrid is not None and requested_pcrid in grouped:
        return CachedSupport(grouped[requested_pcrid], requested_pcrid, requested_pcrid)

    best_pcrid = max(
        grouped, key=lambda pcrid: (len(grouped[pcrid]), -int(pcrid or 0))
    )
    return CachedSupport(grouped[best_pcrid], best_pcrid, requested_pcrid)
