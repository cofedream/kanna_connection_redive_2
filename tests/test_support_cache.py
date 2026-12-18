"""助战缓存的回归测试：**只有图、没有助战内容**那次故障。

当时的症状是 ``我的助战`` 回一张 1902x830 的空模板。原因有四层，这里逐层钉住：

1. 缓存一行都没有时，画出来的图与 ``support.png`` 模板**逐字节相同**，
   所以从用户视角看就是「返回了图片但没有内容」；
2. ``save_player_units`` 对 ``load_index`` 的可选字段没有兜底
   （``friend_support_units`` / ``dispatch_units`` 为 None、``user_chara_info``
   缺角色、``equip_slot`` 不足 6 格），一抛异常整份 BOX 刷新作废，
   用户端只看到「发了没反应」；
3. 支援位为 ``NULL``（老库/列后加）或越界时，查询会漏数据或画图下标越界；
4. 默认账号换了以后``WHERE pcrid = ?`` 一行都查不到，被当成「没缓存」。

这些规则都在 ``support_query/support_cache.py``（不依赖 hoshino），
所以这里直接测它，不需要起 bot、不需要游戏账号。
"""

import importlib.util
import sys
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


# basedata / support_cache 之间是相对 import，先造一个只含 __path__ 的包壳
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import types  # noqa: E402

_pkg = types.ModuleType("kanna_connection_redive_2")
_pkg.__path__ = [str(ROOT)]
sys.modules.setdefault("kanna_connection_redive_2", _pkg)

_basedata = _load("kanna_connection_redive_2.basedata", ROOT / "basedata.py")
_pkg.basedata = _basedata

_sq = types.ModuleType("kanna_connection_redive_2.support_query")
_sq.__path__ = [str(ROOT / "support_query")]
sys.modules["kanna_connection_redive_2.support_query"] = _sq
_pkg.support_query = _sq

sc = _load(
    "kanna_connection_redive_2.support_query.support_cache",
    ROOT / "support_query" / "support_cache.py",
)

# 最低限度的游戏侧对象：只带 support_cache 真正读的属性，
# 免得为了造 pydantic 模型把测试拴在 pcr_client 的版本上。
def unit(full_id, level=200, rank=24, equip_slots=6, unique_slots=0,
         cb_slots=0, ex_slots=0, skills=True):
    return SimpleNamespace(
        id=full_id,
        unit_rarity=5,
        battle_rarity=5,
        unit_level=level,
        promotion_level=rank,
        union_burst=[SimpleNamespace(skill_level=level)] if skills else None,
        main_skill=(
            [SimpleNamespace(skill_level=level), SimpleNamespace(skill_level=level)]
            if skills
            else None
        ),
        ex_skill=[SimpleNamespace(skill_level=level)] if skills else None,
        equip_slot=[
            SimpleNamespace(is_slot=1, enhancement_pt=160, serial_id=0)
            for _ in range(equip_slots)
        ],
        unique_equip_slot=[
            SimpleNamespace(is_slot=1, enhancement_pt=10) for _ in range(unique_slots)
        ],
        ex_equip_slot=[
            SimpleNamespace(
                serial_id=0, ex_equipment_id=0, enhancement_pt=0
            )
            for _ in range(ex_slots)
        ],
        cb_ex_equip_slot=[
            SimpleNamespace(
                serial_id=0, ex_equipment_id=0, enhancement_pt=0
            )
            for _ in range(cb_slots)
        ],
    )


def setting(unit_id, position):
    return SimpleNamespace(unit_id=unit_id, position=position)


def love(chara_id, level=8):
    return SimpleNamespace(chara_id=chara_id, love_level=level)


def row(unit_id, position, pcrid=111):
    return SimpleNamespace(unit_id=unit_id, support_position=position, pcrid=pcrid)


class CharaIdTests(unittest.TestCase):
    """完整 id 与简写 id 必须归一，否则支援位永远匹配不上。"""

    def test_full_and_short_ids_agree(self):
        self.assertEqual(sc.chara_id_of(104301), 1043)
        self.assertEqual(sc.chara_id_of(1043), 1043)

    def test_missing_id_is_zero(self):
        for value in (None, 0, "", "abc"):
            with self.subTest(value=value):
                self.assertEqual(sc.chara_id_of(value), 0)


class SlotValidationTests(unittest.TestCase):
    """支援位只有 1~6；越界数据在入库和画表格之前就被过滤掉。"""

    def test_valid_range(self):
        for position in range(1, sc.SLOT_COUNT + 1):
            with self.subTest(position=position):
                self.assertTrue(sc.is_valid_position(position))

    def test_invalid_positions(self):
        for position in (0, -1, 7, 99, None, "x", ""):
            with self.subTest(position=position):
                self.assertFalse(sc.is_valid_position(position))


class SlotMappingTests(unittest.TestCase):
    """好友位 1/2、公会位 1~4 -> 缓存列 3~6。"""

    def test_friend_positions_kept(self):
        found = sc.friend_slots([setting(104301, 1), setting(105301, 2)])
        self.assertEqual(found, {1043: 1, 1053: 2})

    def test_clan_positions_shifted_by_two(self):
        found = sc.clan_slots(
            [setting(106301, 1), setting(107301, 2), setting(108301, 3), setting(109301, 4)]
        )
        self.assertEqual(found, {1063: 3, 1073: 4, 1083: 5, 1093: 6})

    def test_out_of_range_clan_position_dropped(self):
        self.assertEqual(sc.clan_slots([setting(106301, 5)]), {})
        self.assertEqual(sc.clan_slots([setting(106301, 0)]), {})

    def test_slot_maps_accept_short_ids(self):
        """服务器给 ``unit_id=1043`` 这种简写时，不能把角色当成未设置。"""
        self.assertEqual(sc.clan_slots([setting(1063, 3)]), {1063: 5})

    def test_friend_wins_over_clan_for_same_unit(self):
        friend = sc.friend_slots([setting(104301, 2)])
        clan = sc.clan_slots([setting(104301, 3)])
        self.assertEqual(sc.support_position_for(104301, friend, clan), 2)

    def test_unset_unit_gets_zero(self):
        self.assertEqual(sc.support_position_for(104301, {}, {}), 0)


class OptionalFieldTests(unittest.TestCase):
    """``load_index`` 的可选字段缺失必须降级，不能整份 BOX 刷新失败。"""

    def build(self, **kwargs):
        base = dict(
            units=[unit(104301), unit(105301)],
            loves=[love(1043), love(1053)],
            qid=100,
            name="玩家",
            viewer_id=111,
        )
        base.update(kwargs)
        return sc.build_player_unit_rows(**base)

    def test_missing_friend_list_does_not_raise(self):
        rows = self.build(friend_support_list=None, support_list=[setting(105301, 3)])
        self.assertEqual([r["support_position"] for r in rows], [0, 5])

    def test_missing_clan_list_does_not_raise(self):
        rows = self.build(friend_support_list=[setting(104301, 1)], support_list=None)
        self.assertEqual([r["support_position"] for r in rows], [1, 0])

    def test_both_support_lists_missing_still_saves_box(self):
        rows = self.build(friend_support_list=None, support_list=None)
        self.assertEqual(len(rows), 2)
        self.assertEqual(sc.support_slot_count(rows), 0)

    def test_missing_love_entry_defaults_to_zero(self):
        """没练过的角色没有 user_chara_info 记录，以前会 KeyError 整份失败。"""
        rows = self.build(loves=[], friend_support_list=None, support_list=None)
        self.assertEqual([r["love_level"] for r in rows], [0, 0])

    def test_partial_love_entries(self):
        rows = self.build(loves=[love(1043, 5)], friend_support_list=None, support_list=None)
        self.assertEqual([r["love_level"] for r in rows], [5, 0])

    def test_short_equip_slot_list_is_padded(self):
        """``equip_slot`` 不足 6 格以前会 IndexError，缺的按「未装备」补。"""
        rows = self.build(
            units=[unit(104301, equip_slots=3)],
            loves=[love(1043)],
            friend_support_list=None,
            support_list=None,
        )
        # rank 24 + 160pt 落在 100~260 之间，前三格是 "1"；后三格没有装备格。
        self.assertEqual(
            [rows[0][f"equip_{i}"] for i in range(1, 7)],
            ["1", "1", "1", "未装备", "未装备", "未装备"],
        )

    def test_missing_skills_default_to_zero(self):
        rows = self.build(
            units=[unit(104301, skills=False)],
            loves=[love(1043)],
            friend_support_list=None,
            support_list=None,
        )
        self.assertEqual(
            (rows[0]["union_burst"], rows[0]["main_1"], rows[0]["ex"]), (0, 0, 0)
        )

    def test_normal_equipment_slot_ids_are_parsed(self):
        unit_data = unit(104301, equip_slots=6)
        unit_data.equip_slot[0] = SimpleNamespace(
            id=101001, is_slot=1, enhancement_pt=160, serial_id=0
        )
        rows = self.build(
            units=[unit_data],
            loves=[love(1043)],
            friend_support_list=None,
            support_list=None,
        )
        self.assertEqual(rows[0]["equip_id_1"], 101001)
        self.assertEqual(rows[0]["equip_1"], "1")
        self.assertEqual(rows[0]["equip_id_2"], 0)

    def test_missing_ex_equip_slots_default_to_zero(self):
        rows = self.build(
            units=[unit(104301, cb_slots=1)],
            loves=[love(1043)],
            friend_support_list=None,
            support_list=None,
        )
        self.assertEqual(
            [rows[0][f"cb_ex_equip_{i}"] for i in (1, 2, 3)], [0, 0, 0]
        )
        self.assertEqual(
            [rows[0][f"ex_equip_{i}"] for i in (1, 2, 3)], [0, 0, 0]
        )

    def test_normal_and_clan_battle_ex_equips_are_both_parsed(self):
        unit_data = unit(104301, ex_slots=3, cb_slots=3)
        unit_data.ex_equip_slot[0] = SimpleNamespace(
            serial_id=1, ex_equipment_id=4101351, enhancement_pt=5000
        )
        unit_data.cb_ex_equip_slot[1] = SimpleNamespace(
            serial_id=2, ex_equipment_id=4101351, enhancement_pt=5000
        )
        rows = self.build(
            units=[unit_data],
            loves=[love(1043)],
            friend_support_list=None,
            support_list=None,
        )
        row = rows[0]
        self.assertEqual(
            (row["ex_equip_1"], row["ex_equip_1_level"]), (4101351, 4)
        )
        self.assertEqual(
            (row["cb_ex_equip_2"], row["cb_ex_equip_2_level"]), (4101351, 4)
        )
        self.assertEqual(row["ex_equip_2"], 0)
        self.assertEqual(row["cb_ex_equip_1"], 0)

    def test_units_none_is_empty(self):
        self.assertEqual(self.build(units=None), [])

    def test_zero_id_unit_skipped(self):
        rows = self.build(
            units=[unit(0)],
            loves=[],
            friend_support_list=None,
            support_list=None,
        )
        self.assertEqual(rows, [])

    def test_support_slot_count_only_counts_valid_slots(self):
        rows = [
            {"support_position": 1},
            {"support_position": 0},
            {"support_position": None},
            {"support_position": 9},
        ]
        self.assertEqual(sc.support_slot_count(rows), 1)


class CachedSupportTests(unittest.TestCase):
    """``我的助战`` 的归属判断：空缓存 / 另一个账号，要给不同的话。"""

    def test_empty_cache_is_flagged(self):
        cached = sc.pick_cached_support([], requested_pcrid=111)
        self.assertTrue(cached.empty)
        self.assertFalse(cached.other_account)
        self.assertEqual(cached.hint(), "")

    def test_rows_for_requested_account_used_silently(self):
        cached = sc.pick_cached_support(
            [row(104301, 1, pcrid=111)], requested_pcrid=111
        )
        self.assertFalse(cached.empty)
        self.assertFalse(cached.other_account)
        self.assertEqual(cached.pcrid, 111)
        self.assertEqual(cached.hint(), "")

    def test_other_account_is_reported(self):
        cached = sc.pick_cached_support(
            [row(104301, 1, pcrid=222)], requested_pcrid=111
        )
        self.assertFalse(cached.empty)
        self.assertTrue(cached.other_account)
        self.assertIn("222", cached.hint())
        self.assertIn("111", cached.hint())

    def test_shared_cache_shows_something(self):
        # 两个账号都有缓存时，按当前默认账号取，不要串号。
        cached = sc.pick_cached_support(
            [row(104301, 1, pcrid=111), row(105301, 2, pcrid=222)],
            requested_pcrid=111,
        )
        self.assertEqual([r.unit_id for r in cached.rows], [104301])

    def test_invalid_positions_are_dropped_before_render(self):
        cached = sc.pick_cached_support([row(104301, 7, pcrid=111)], requested_pcrid=111)
        self.assertTrue(cached.empty)

    def test_no_bound_account_hint(self):
        cached = sc.pick_cached_support([row(104301, 1, pcrid=222)], requested_pcrid=None)
        self.assertFalse(cached.empty)
        self.assertIn("绑定", cached.hint())


if __name__ == "__main__":
    unittest.main()
