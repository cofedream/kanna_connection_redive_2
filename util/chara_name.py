"""角色名 → 角色 id 的**严格**解析。不 import hoshino，可以直接跑测试。

hoshino 的 ``chara.roster.parse_team`` 是「最长前缀 + 残留丢弃」的宽松解析：
``露易斯玛丽``（少写一个字）会被拆成 ``露`` + 残留 ``易斯玛丽``，返回
``([1093], '易斯玛丽')``。``util.tools.name2id`` 以前只要 ``units`` 非空就
当成功，于是【上公会战支援 露易丝玛丽】真把单字角色「露」挂上了支援位，
而且全程一句提示都没有——残留连 ``guess_id`` 都过了 90 分，连「您说的是不是
××」都不会说。

改支援是**有副作用**的动作（会顶掉原来那个位置），所以这里定成：

- 残留必须为空，否则一律识别失败、返回空列表（宁可让用户重发一次）；
- 识别失败时用整串再猜一遍，够像就提示「您是要 X 吗」；
- 猜出来的候选只是输入的一个片段时不给建议——``guess_id`` 用的是
  fuzzywuzzy 的 WRatio，会做部分匹配，``露易斯玛丽`` 会猜成「露」，
  拿来建议等于把用户又绕回那个错的角色。

``parse_team`` / ``guess_id`` / ``id2name`` / ``sanitize`` 都由调用方注入，
模块本身不碰 hoshino，测试里给个桩就够。
"""

import re
from typing import Callable, List, Optional, Sequence, Tuple

#: 模糊匹配到这个分数才敢提示「您是要 X 吗」
CLOSE_ENOUGH = 70

#: 用户输入里常带的标点，先剔掉再交给别名表
_NOISE = re.compile(r"[?？，,_]")

ParseTeam = Callable[[str], Tuple[Sequence[int], str]]
GuessId = Callable[[str], Tuple[int, str, int]]
Id2Name = Callable[[int], str]


def clean_name(name: str) -> str:
    """去掉会干扰别名匹配的标点与首尾空白。"""
    return _NOISE.sub("", (name or "").strip())


def _usable_suggestion(guess_name: str, cleaned: str, score: int, threshold: int) -> bool:
    """这个候选值不值得拿出来问用户。"""
    if not guess_name or score < threshold:
        return False
    # 候选只是输入里的一段（"露" ⊂ "露易丝玛丽"）：那是 parse_team 已经用过的
    # 前缀，再建议一遍毫无意义。
    if guess_name in cleaned:
        return False
    # 输入 6 个字却只猜到 2 个字的候选，多半也是部分匹配的产物。
    return len(guess_name) * 2 >= len(cleaned)


def resolve_name(
    name: str,
    parse_team: ParseTeam,
    guess_id: GuessId,
    id2name: Optional[Id2Name] = None,
    sanitize: Callable[[str], str] = lambda text: text,
    threshold: int = CLOSE_ENOUGH,
) -> Tuple[List[int], str]:
    """解析用户输入的角色名。

    返回 ``(ids, msg)``。``msg`` 非空表示这次不该动手，直接把这句话回给用户。
    """
    raw = (name or "").strip()
    if raw == "所有":
        return [-1], ""
    cleaned = clean_name(raw)
    if not cleaned:
        return [], "请输入角色名字，例如【环奈】"

    units, unknown = parse_team(cleaned)
    if not unknown:
        # 全部字符都落在别名表里：可以是一个角色，也可以是「环奈剑」这种多角色写法
        return list(units), ""

    _, guess_name, score = guess_id(cleaned)
    head = f'"{sanitize(cleaned)}"'
    tail = (
        f'您是要"{sanitize(guess_name)}"吗？确认后请重新发送'
        if _usable_suggestion(guess_name, cleaned, score, threshold)
        else "请检查角色名有没有写错、或多带了后缀"
    )
    if units:
        # 最危险的一种：前缀命中了角色，后面还有认不出的字。
        # 绝不能拿这个前缀角色去做事（挂支援会顶掉原有位置）。
        matched = (
            "、".join(id2name(unit) for unit in units) if id2name else ""
        )
        where = f'，只认到"{sanitize(matched)}"' if matched else ""
        return [], (
            f"{head}里有认不出的部分\"{sanitize(unknown)}\"{where}，"
            f"已取消这次操作；{tail}"
        )
    return [], f"{head}无法识别；{tail}"
