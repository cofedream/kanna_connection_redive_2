"""【公会深域查询】的表格化：把 profile_get 的成员信息排成【当前战报】同款表格。

分两层，互不依赖 bot / 游戏账号：

- ``build_deep_domain_table``：只做数据整形。单个成员的字段缺失/异常只把他自己
  的等级列标成「读取失败」，人来留在表里，不会再像以前那样整条指令没反应；
- ``render_deep_domain_table``：套用 convert2img 的 ``grid2imgb64``（【当前战报】
  用的同一支画笔），字体、边距、表头样式完全一致。

表格列：排名 / 昵称 / 骑士等级 / 火深域 / 水深域 / 风深域 / 光深域 / 暗深域，
深域单元格写成「阶段-层」（clear_count 折算，和游戏内显示一致）。
"""

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..basedata import TALENT

# 没打过这一域 / 字段读不到时的占位，别留空字符串（表格会显得缺一格）
UNKNOWN_CELL = "—"
FAIL_TEXT = "读取失败"
RANK_HEADER = "骑士等级"

# 成员的 talent_id 不在 TALENT 里（新深域/数据异常）时给一个能看懂的列名
UNKNOWN_TALENT_HEADER = "深域#{talent_id}"


def _stage_level(clear_count: int) -> str:
    """clear_count → 「阶段-层」；每 10 层一个阶段，0 表示这一域还没打过。"""
    if clear_count <= 0:
        return UNKNOWN_CELL
    stage = (clear_count - 1) // 10 + 1
    level = clear_count % 10 or 10
    return f"{stage}-{level}"


def _member_clear_counts(member: Any) -> Dict[int, int]:
    """成员各深域的已通关层数，按 talent_id 索引；缺字段当空处理。"""
    quest_info = getattr(member, "quest_info", None)
    quests = getattr(quest_info, "talent_quest", None) or []
    counts: Dict[int, int] = {}
    for quest in quests:
        talent_id = int(getattr(quest, "talent_id", 0) or 0)
        if talent_id <= 0:
            continue
        counts[talent_id] = int(getattr(quest, "clear_count", 0) or 0)
    return counts


def _talent_header(talent_id: int) -> str:
    if 0 < talent_id <= len(TALENT):
        return f"{TALENT[talent_id - 1]}深域"
    return UNKNOWN_TALENT_HEADER.format(talent_id=talent_id)


def _member_name(member: Any) -> str:
    return str(getattr(getattr(member, "user_info", None), "user_name", "?") or "?")


def build_deep_domain_table(
    members: Sequence[Any],
    rank_reader: Optional[Callable[[int], int]] = None,
) -> Tuple[List[str], List[List[str]], List[str]]:
    """成员列表 → (表头, 表格行, 读取失败的成员名)。

    ``rank_reader`` 默认用 ``util.read_knight_exp_rank``（要 pandas），单测里可以
    传个假的进来，免得为了测排序把 pandas 也拖进来。
    """
    if rank_reader is None:
        from .util import read_knight_exp_rank as rank_reader

    records: List[Tuple[str, Optional[int], Dict[int, int]]] = []
    failed: List[str] = []
    talent_ids = set()
    for member in members:
        name = _member_name(member)
        try:
            rank: Optional[int] = int(
                rank_reader(member.user_info.princess_knight_rank_total_exp)
            )
            counts = _member_clear_counts(member)
        except Exception:
            # 等级/进度任一读不出来，都不该连累其他成员
            rank, counts = None, {}
            failed.append(name)
        talent_ids.update(counts)
        records.append((name, rank, counts))

    # 排名按骑士等级降序（等级一样再看总通关层数、最后按昵称），深域进度本身
    # 和骑士等级强相关，这样一眼能看出谁在前面。
    records.sort(
        key=lambda record: (-(record[1] or 0), -sum(record[2].values()), record[0])
    )

    ordered_talents = sorted(talent_ids)
    headers = ["排名", "昵称", RANK_HEADER] + [
        _talent_header(talent_id) for talent_id in ordered_talents
    ]
    rows = []
    for index, (name, rank, counts) in enumerate(records, 1):
        row = [str(index), name, FAIL_TEXT if rank is None else str(rank)]
        row.extend(
            _stage_level(counts.get(talent_id, 0)) for talent_id in ordered_talents
        )
        rows.append(row)
    return headers, rows, failed


def render_deep_domain_table(
    headers: Sequence[str], rows: Sequence[Sequence[str]]
) -> str:
    """表格 → 可直接发群的 CQ 图片码（与【当前战报】同一套画法）。"""
    # 和 clanbattle/base.py（【当前战报】）共用 convert2img + 同一份字体，样式才一致
    from ...convert2img.convert2img import grid2imgb64
    from ..util.text2img import TABLE_FONT

    # 排名/等级/各深域居中，昵称左对齐（名字长短差别大，居中反而难扫）
    align = ["c", "l"] + ["c"] * (len(headers) - 2)
    return grid2imgb64(list(rows), list(headers), font=TABLE_FONT, align=align)
