"""BOX 缓存的落库层：把一次 ``load_index`` 写成 ``PlayerUnit`` 行。

不 import hoshino / nonebot：``刷新box缓存``、``我的助战`` 和后台定时刷新都走
这里，逻辑一致，也能用临时 sqlite 直接测。

``load_index`` 的支援设置（``friend_support_units`` / ``dispatch_units``）和
``user_chara_info`` 都是可选字段，服务器不给时必须降级成「没设支援」，不能整份
BOX 刷新失败——否则用户端只会看到「发了没反应」，然后一直用着空缓存。
"""

from typing import List

from pcr_client.common import (
    ExtraEquipInfo,
    SupportUnitSetting,
    UnitDataForClanMember,
)
from pcr_client.response import UnitData, UserChara

from ..database.dal import pcr_sqla
from ..database.models import PlayerUnit
from .support_cache import (
    as_list,
    build_player_unit_rows,
    cb_ex_equip_slots,
    ex_equip_slots,
    support_slot_count,
)


async def save_player_units(
    units: List[UnitData],
    loves: List[UserChara],
    user_ex_equip: List[ExtraEquipInfo],
    qid: int,
    name: str,
    viewer_id: int,
    friend_support_list: List[SupportUnitSetting] = None,
    support_list: List[UnitDataForClanMember] = None,
    *,
    dal=None,
) -> int:
    """把一次 ``load_index`` 写进 BOX 缓存，返回其中真正占着支援位的条数。"""
    dal = dal or pcr_sqla
    apply_ex_equips(as_list(units), user_ex_equip)
    rows = build_player_unit_rows(
        units,
        loves,
        qid,
        name,
        viewer_id,
        friend_support_list=friend_support_list,
        support_list=support_list,
    )
    temp_units = [PlayerUnit(**row) for row in rows]
    await dal.refresh_player_units(temp_units, qid, viewer_id)
    return support_slot_count(rows)


def apply_ex_equips(units, user_ex_equip):
    """``load_index`` 的通常/会战 ex 装备只给了 serial_id，要按背包补上真实装备与强化值。"""
    equip_dict = {
        equip.serial_id: (equip.ex_equipment_id, equip.enhancement_pt)
        for equip in as_list(user_ex_equip)
        if getattr(equip, "serial_id", None)
    }
    for unit_data in units:
        for slots in (
            ex_equip_slots(unit_data),
            cb_ex_equip_slots(unit_data),
        ):
            for equip in slots:
                if equip is not None and getattr(equip, "serial_id", None):
                    equip.ex_equipment_id, equip.enhancement_pt = equip_dict.get(
                        equip.serial_id, (0, 0)
                    )


#: 兼容旧调用名（只处理会战时留下的名字）。
apply_cb_ex_equips = apply_ex_equips
