"""``公会深域查询`` 改成【当前战报】同款表格后的回归。

要点：

1. 表格列固定为 排名 / 昵称 / 骑士等级 / 各深域，「阶段-层」由 clear_count 折算，
   0 层写「—」而不是空串（空串在表格里看着像缺一格）；
2. 单个成员等级或进度读不出来时，只把他的等级列标成「读取失败」，人还在表里，
   整条指令不会因此没反应；
3. 排序按骑士等级降序，等级相同再按总通关层数，最后按昵称，保证输出稳定。

这里只测数据整形（``support_query/deep_domain.py`` 不依赖 hoshino / 游戏账号），
画图交给 convert2img，不在单测里跑。
"""

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    """按文件路径加载，绕开父包 ``__init__``（它要 hoshino）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

_pkg = types.ModuleType("kanna_connection_redive_2")
_pkg.__path__ = [str(ROOT)]
sys.modules.setdefault("kanna_connection_redive_2", _pkg)

_basedata = _load("kanna_connection_redive_2.basedata", ROOT / "basedata.py")
_pkg.basedata = _basedata

_sq = types.ModuleType("kanna_connection_redive_2.support_query")
_sq.__path__ = [str(ROOT / "support_query")]
sys.modules["kanna_connection_redive_2.support_query"] = _sq
_pkg.support_query = _sq

dd = _load(
    "kanna_connection_redive_2.support_query.deep_domain",
    ROOT / "support_query" / "deep_domain.py",
)


def member(name, rank=20, talents=None, exp_raises=False):
    """最低限度的 profile_get 对象：只带 deep_domain 真正读的字段。

    ``rank`` 直接当经验值塞进去，测试里的 ``rank_reader`` 是恒等函数。
    """
    quests = [
        SimpleNamespace(talent_id=talent_id, clear_count=clear_count)
        for talent_id, clear_count in (talents or {}).items()
    ]
    return SimpleNamespace(
        user_info=SimpleNamespace(
            user_name=name,
            princess_knight_rank_total_exp=("坏数据" if exp_raises else rank),
        ),
        quest_info=SimpleNamespace(talent_quest=quests),
    )


class DeepDomainTableTest(unittest.TestCase):
    def table(self, members):
        headers, rows, failed = dd.build_deep_domain_table(members, int)
        return headers, rows, failed

    def test_stage_level_from_clear_count(self):
        self.assertEqual(dd._stage_level(0), "—")
        self.assertEqual(dd._stage_level(1), "1-1")
        self.assertEqual(dd._stage_level(10), "1-10")
        self.assertEqual(dd._stage_level(11), "2-1")
        self.assertEqual(dd._stage_level(35), "4-5")

    def test_headers_follow_talent_id_order(self):
        headers, _, _ = self.table([member("a", talents={2: 5, 1: 3})])
        self.assertEqual(
            headers, ["排名", "昵称", "骑士等级", "火深域", "水深域"]
        )

    def test_unknown_talent_gets_own_column(self):
        headers, rows, _ = self.table([member("a", talents={7: 12})])
        self.assertEqual(headers[-1], "深域#7")
        self.assertEqual(rows[0][-1], "2-2")

    def test_missing_talent_and_zero_clear(self):
        headers, rows, _ = self.table([member("a", talents={1: 0, 2: 7})])
        row = rows[0]
        self.assertEqual(row[3], "—")  # 火：0 层
        self.assertEqual(row[4], "1-7")  # 水

    def test_failed_member_stays_in_table(self):
        members = [
            member("坏", exp_raises=True),
            member("好", rank=33, talents={1: 11}),
        ]
        headers, rows, failed = self.table(members)
        self.assertEqual(failed, ["坏"])
        # 排名第一是好号（等级 33），坏号排在后面显示读取失败
        self.assertEqual([row[1] for row in rows], ["好", "坏"])
        self.assertEqual(rows[1][2], "读取失败")
        self.assertEqual(rows[1][3], "—")

    def test_sort_by_rank_then_clear_then_name(self):
        members = [
            member("低等级", rank=1, talents={1: 100}),
            member("同等级少", rank=10, talents={1: 1}),
            member("同等级多", rank=10, talents={1: 9}),
        ]
        _, rows, _ = self.table(members)
        self.assertEqual(
            [row[1] for row in rows], ["同等级多", "同等级少", "低等级"]
        )

    def test_empty_members_returns_no_rows(self):
        headers, rows, failed = self.table([])
        self.assertEqual(rows, [])
        self.assertEqual(failed, [])
        self.assertEqual(headers, ["排名", "昵称", "骑士等级"])


if __name__ == "__main__":
    unittest.main()
