"""【上/挂 X支援】坑位（1/2）的换算，以及三个分组的国服叫法。

不 import hoshino，可以直接跑测试。

坑位数字由正则的 ``([0-9])?`` 直接抓，抓不到就是 ``None``（走「先填空位」的
旧逻辑）。这个模块负责两件容易出错、又必须「只说一遍」的事：

1. **用户视角的第 1/2 位和接口里的 position 不是同一套编号**：

   - 地下城（mode 1）：``clan_support_units``，position 1/2
   - 团队战 / 露娜之塔（mode 2）：``clan_support_units``，position **3/4**
   - 关卡 / 活动（mode 3）：``friend_support_units``，position 1/2

2. **分组叫什么**：图片列头、换支援的回话、指令关键词都从这里取
   （见 :data:`MODE_TITLES`），免得一边写「冒险/战队」、一边写「关卡/团队战」。
"""

from typing import Dict, List, Optional

#: 三个模式在国服界面里的分组名，也是【我的助战】图片的列头。
#: 一个分组占两个坑位，所以六列其实只有三个标题。
MODE_TITLES: Dict[int, str] = {
    1: "地下城·追忆的战场",
    2: "团队战·露娜之塔",
    3: "关卡·活动",
}

#: 指令关键词 -> 模式。``COMMAND_PATTERN`` 里出现的每个词都要在这里有对应，
#: handler 直接查表，不再靠「关键词前两个字」反推（那样「团队战」「活动」
#: 这种非两字词会漏）。
KEYWORD_MODE: Dict[str, int] = {
    "地下城": 1,
    "追忆": 1,
    "追忆的战场": 1,
    "团队战": 2,
    "团队": 2,
    "公会战": 2,
    "公会": 2,
    "会战": 2,
    "工会战": 2,
    "工会": 2,
    "露娜之塔": 2,
    "露娜塔": 2,
    "露娜": 2,
    "关卡": 3,
    "活动": 3,
}

#: 【上/挂 + X支援（或 X助战） + 可选坑位 + 角色名】的指令正则，handler 直接用它。
#:
#: 坑位数字紧跟在「支援/助战」后面、角色名之前，例如
#: ``上公会战支援2 环奈``；不写就是 ``上公会战支援 环奈``，handler 拿到
#: ``None`` 后走旧逻辑（先填空位，两个都满就下掉挂得最久的那个），写了就只
#: 动那一位。这里写 ``[0-9]`` 而不是 ``[12]``，是为了让「上公会战支援3 环奈」
#: 也能命中——交给 :func:`slot_error` 回一句「只有第 1、2 位」，而不是当没收到。
COMMAND_PATTERN = (
    r"^(上|挂)(地下城|追忆的战场|追忆|团队战|团队|公会战|公会|会战|工会战|工会|"
    r"露娜之塔|露娜塔|露娜|关卡|活动)"
    r"(?:支援|助战)\s*([0-9])?\s*(\S+)$"
)

#: 每个模式下第一个坑位的 position
BASE_POSITION = {1: 1, 2: 3, 3: 1}

#: 每个模式固定两个坑位
SUPPORT_SLOTS = 2

#: 缓存列（``PlayerUnit.support_position`` 1~6）-> 模式，正好是
#: :func:`cache_slot` 的反函数：1/2 关卡、3/4 地下城、5/6 团队战。
CACHE_SLOT_MODE: Dict[int, int] = {1: 3, 2: 3, 3: 1, 4: 1, 5: 2, 6: 2}


def mode_of(keyword: str) -> int:
    """指令里的关键词（``团队战`` / ``露娜之塔`` …）-> 模式。"""
    return KEYWORD_MODE[keyword]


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
