"""【上/挂 X支援】坑位（1/2）的换算。不 import hoshino，可以直接跑测试。

坑位数字由正则的 ``([12])?`` 直接抓，抓不到就是 ``None``（走「先填空位」的
旧逻辑）。这个模块只负责一件容易出错的事：**用户视角的第 1/2 位和接口里的
position 不是同一套编号**。

- 地下城（mode 1）：``clan_support_units``，position 1/2
- 团队战 / 露娜塔（mode 2）：``clan_support_units``，position **3/4**
- 关卡（mode 3）：``friend_support_units``，position 1/2
"""

from typing import List, Optional

#: 【上/挂 + X支援（或 X助战） + 可选坑位 + 角色名】的指令正则，handler 直接用它。
#:
#: 坑位数字紧跟在「支援/助战」后面、角色名之前，例如
#: ``上公会战支援2 环奈``；不写就是 ``上公会战支援 环奈``，handler 拿到
#: ``None`` 后走旧逻辑（先填空位，两个都满就下掉挂得最久的那个），写了就只
#: 动那一位。这里写 ``[0-9]`` 而不是 ``[12]``，是为了让「上公会战支援3 环奈」
#: 也能命中——交给 :func:`slot_error` 回一句「只有第 1、2 位」，而不是当没收到。
COMMAND_PATTERN = (
    r"^(上|挂)(地下城|公会|公会战|会战|工会战|工会|露娜|露娜塔|关卡)"
    r"(?:支援|助战)\s*([0-9])?\s*(\S+)$"
)

#: 每个模式下第一个坑位的 position
BASE_POSITION = {1: 1, 2: 3, 3: 1}

#: 每个模式固定两个坑位
SUPPORT_SLOTS = 2


def slot_error(slot: Optional[int]) -> Optional[str]:
    """坑位越界时给出回话，合法（含没写）返回 ``None``。"""
    if slot is None or 1 <= slot <= SUPPORT_SLOTS:
        return None
    return f"坑位只有第 1、2 位，没有第{slot}位"


def positions(mode: int) -> List[int]:
    """该模式两个坑位对应的 position。"""
    base = BASE_POSITION[mode]
    return [base + offset for offset in range(SUPPORT_SLOTS)]


def game_position(mode: int, slot: int) -> int:
    """用户说的「第 1/2 位」→ 接口里的 position。"""
    return BASE_POSITION[mode] + slot - 1


def slot_index(mode: int, position: int) -> int:
    """接口里的 position → 用户视角的「第几位」。"""
    return position - BASE_POSITION[mode] + 1


def cache_slot(mode: int, position: int) -> int:
    """接口 position → ``PlayerUnit.support_position``（1~6）。

    缓存里的编号和接口又不一样：好友/关卡存 1-2，地下城 3-4，团队战 5-6
    （见 ``support_cache.clan_slots`` 的 ``position + 2``）。【上支援】改完
    支援后要按这一套回写缓存，否则【我的助战】还是老图。
    """
    return position if mode == 3 else position + 2
