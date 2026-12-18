"""``我的助战`` 的端到端回归：**返回了图、但图里没有内容**。

两层修复都在这里钉住：

1. 数据层：支援位为 ``NULL`` 的老缓存不能被 ``support_position != 0`` 漏掉，
   跨账号缓存要能被上层识别（否则默认账号一换就"没缓存"）；
2. 表现层：以前是把头像贴到 ``support.png`` 截图上，缺任何一张素材就整条指令
   报错；现在改为自绘表格（支援位 / 角色 / 等级 / Rank），只依赖字体和可选头像，
   素材缺失时用灰块占位。

画图用例在没有 Pillow 时自动跳过；不需要 hoshino，也不需要游戏账号。
"""

import asyncio
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: 图片测试的渲染结果统一落盘到这里，跑完测试可以直接打开看效果（目录已 gitignore）。
TEST_OUTPUT_DIR = ROOT / "tests" / "output"
#: 渲染测试用的真实图标素材（从旧缓存 / pcr-data 缓存整理进测试目录，不参与运行时）。
FIXTURE_DIR = ROOT / "tests" / "fixtures"


def _save_preview(image, name: str) -> Path:
    TEST_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = TEST_OUTPUT_DIR / name
    image.save(path)
    return path


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _namespace(name, directory):
    """``database`` / ``util`` 没有 __init__.py，按命名空间包挂上去。"""
    module = types.ModuleType(name)
    module.__path__ = [str(directory)]
    sys.modules[name] = module
    parent, _, leaf = name.rpartition(".")
    if parent:
        setattr(sys.modules[parent], leaf, module)
    return module


if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

_pkg = types.ModuleType("kanna_connection_redive_2")
_pkg.__path__ = [str(ROOT)]
sys.modules.setdefault("kanna_connection_redive_2", _pkg)
_basedata = _load("kanna_connection_redive_2.basedata", ROOT / "basedata.py")
_pkg.basedata = _basedata

# 数据库那几条用例要 sqlmodel / aiosqlite；缺依赖时跳过而不是误报失败
HAS_DB = all(
    importlib.util.find_spec(name) is not None for name in ("sqlmodel", "aiosqlite")
)

try:  # 真正渲染需要 PIL + hoshino 的角色头像
    from PIL import Image  # noqa: F401

    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False


def _load_dal():
    """加载 kanna 的 models/dal；父包 __init__ 要 hoshino，只能手动拼。"""
    _namespace("kanna_connection_redive_2.database", ROOT / "database")
    models = _load(
        "kanna_connection_redive_2.database.models", ROOT / "database" / "models.py"
    )
    dal = _load("kanna_connection_redive_2.database.dal", ROOT / "database" / "dal.py")
    return models, dal


def make_row(models, unit_id, position, pcrid=111, user_id=100):
    return models.PlayerUnit(
        user_id=user_id,
        pcrid=pcrid,
        unit_id=unit_id,
        name="玩家",
        rarity=5,
        love_level=8,
        level=200,
        rank=24,
        equip_1="1",
        equip_2="1",
        equip_3="1",
        equip_4="1",
        equip_5="1",
        equip_6="1",
        support_position=position,
    )


@unittest.skipUnless(HAS_DB, "需要 sqlmodel / aiosqlite")
class SupportCacheDalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.models, self.dal = _load_dal()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test.db")
        self.sqla = self.dal.SQALA(self.db_path)
        await self.sqla.create_all()

    async def asyncTearDown(self):
        await self.sqla.engine.dispose()
        self.tmpdir.cleanup()

    async def test_zero_position_rows_are_not_support(self):
        await self.sqla.refresh_player_units(
            [make_row(self.models, 104301, 1), make_row(self.models, 105301, 0)],
            100,
            111,
        )
        rows = await self.sqla.get_player_support_units(100, pcrid=111)
        self.assertEqual([r.unit_id for r in rows], [104301])

    async def test_null_position_rows_are_not_support(self):
        """老库这一列是 NULL，``!= 0`` 不成立会静默漏掉——现在显式排掉。"""
        async with self.sqla.engine.begin() as conn:
            await conn.exec_driver_sql(
                "INSERT INTO playerunit (user_id, pcrid, unit_id, name, rarity,"
                " battle_rarity, unique_level, unique_level2, love_level, level,"
                " rank, main_1, main_2, ex, union_burst, equip_1, equip_2,"
                " equip_3, equip_4, equip_5, equip_6, support_position,"
                " cb_ex_equip_1, cb_ex_equip_2, cb_ex_equip_3,"
                " cb_ex_equip_1_level, cb_ex_equip_2_level, cb_ex_equip_3_level)"
                " VALUES (100,111,104301,'n',5,5,0,0,8,200,24,0,0,0,0,"
                "'1','1','1','1','1','1',NULL,0,0,0,0,0,0)"
            )
        self.assertEqual(await self.sqla.get_player_support_units(100, pcrid=111), [])
        # 同一份数据里插一条有效支援位，NULL 那条不能影响它
        await self.sqla.refresh_player_units([make_row(self.models, 105301, 3)], 100, 111)
        rows = await self.sqla.get_player_support_units(100, pcrid=111)
        self.assertEqual([r.unit_id for r in rows], [105301])

    async def test_empty_cache_is_visible_as_empty(self):
        self.assertEqual(await self.sqla.get_player_support_units(100, pcrid=111), [])

    async def test_other_account_cache_is_reachable(self):
        """默认账号查不到时，要能拿到别的账号的缓存来给提示，而不是当成没缓存。"""
        await self.sqla.refresh_player_units([make_row(self.models, 104301, 1, pcrid=222)], 100, 222)
        self.assertEqual(await self.sqla.get_player_support_units(100, pcrid=111), [])
        any_rows = await self.sqla.get_player_support_units_any_account(100)
        self.assertEqual([(r.unit_id, r.pcrid) for r in any_rows], [(104301, 222)])

    async def test_pcrid_scoping_still_holds(self):
        await self.sqla.refresh_player_units([make_row(self.models, 104301, 1, pcrid=111)], 100, 111)
        await self.sqla.refresh_player_units([make_row(self.models, 105301, 2, pcrid=222)], 100, 222)
        self.assertEqual(
            [r.unit_id for r in await self.sqla.get_player_support_units(100, pcrid=111)],
            [104301],
        )
        self.assertEqual(
            [r.unit_id for r in await self.sqla.get_player_support_units(100, pcrid=222)],
            [105301],
        )


class SqliteSchemaSyncTests(unittest.TestCase):
    """``NULL`` 场景一条要手写 INSERT，列名一旦漂移这里先炸，而不是线上炸。"""

    @unittest.skipUnless(HAS_DB, "需要 sqlmodel")
    def test_insert_column_list_matches_model(self):
        models, _dal = _load_dal()
        columns = set(models.PlayerUnit.__table__.columns.keys())
        used = {
            "user_id", "pcrid", "unit_id", "name", "rarity", "battle_rarity",
            "unique_level", "unique_level2", "love_level", "level", "rank",
            "main_1", "main_2", "ex", "union_burst", "equip_1", "equip_2",
            "equip_3", "equip_4", "equip_5", "equip_6", "support_position",
            "cb_ex_equip_1", "cb_ex_equip_2", "cb_ex_equip_3",
            "cb_ex_equip_1_level", "cb_ex_equip_2_level", "cb_ex_equip_3_level",
        }
        self.assertEqual(used - columns, set())


class SupportCardsLayoutTests(unittest.TestCase):
    """``我的助战`` 改成自绘表格后的内容规则（不画图，纯布局）。"""

    def setUp(self):
        self.create_img = _load_create_img()

    def row(self, position, unit_id=1043, level=200, rank=24):
        return types.SimpleNamespace(
            unit_id=unit_id, level=level, rank=rank, support_position=position,
            name="玩家", union_burst=200, main_1=200, main_2=200,
            ex=200,
            ex_equip_1=140003, ex_equip_1_level=2,
            ex_equip_2=0, ex_equip_2_level=0,
            ex_equip_3=0, ex_equip_3_level=0,
            cb_ex_equip_1=140001, cb_ex_equip_1_level=4,
            cb_ex_equip_2=140002, cb_ex_equip_2_level=3, cb_ex_equip_3=0,
            cb_ex_equip_3_level=0,
        )

    def test_always_six_rows_in_game_order(self):
        entries = self.create_img.build_support_cards([])
        self.assertEqual([e.position for e in entries], [1, 2, 3, 4, 5, 6])
        self.assertEqual(
            [(e.group, e.slot) for e in entries],
            [
                ("关卡·活动", 1),
                ("关卡·活动", 2),
                ("地下城·追忆的战场", 1),
                ("地下城·追忆的战场", 2),
                ("团队战·露娜之塔", 1),
                ("团队战·露娜之塔", 2),
            ],
        )

    def test_draw_order_follows_guofu_tabs(self):
        """列序跟国服页面一致：地下城 → 团队战 → 关卡（卡片本身仍按缓存位 1~6）。"""
        order = self.create_img.SLOT_DRAW_ORDER
        self.assertEqual(sorted(order), list(range(1, 7)))
        self.assertEqual(
            [self.create_img.SLOT_GROUPS[p][0] for p in order],
            ["地下城·追忆的战场"] * 2
            + ["团队战·露娜之塔"] * 2
            + ["关卡·活动"] * 2,
        )

    def test_position_maps_to_expected_slot(self):
        entries = self.create_img.build_support_cards(
            [self.row(1), self.row(3, 1053), self.row(5, 1063)]
        )
        self.assertEqual(entries[0].unit.unit_id, 1043)
        self.assertEqual(entries[2].unit.unit_id, 1053)
        self.assertEqual(entries[4].unit.unit_id, 1063)
        self.assertFalse(entries[1].filled)

    def test_empty_slots_are_marked_unset(self):
        entries = self.create_img.build_support_cards([self.row(2)])
        filled = [e.position for e in entries if e.filled]
        self.assertEqual(filled, [2])
        self.assertEqual(entries[0].name, "")

    def test_invalid_positions_are_ignored(self):
        bad = [self.row(p) for p in (0, 7, -1, None)]
        entries = self.create_img.build_support_cards(bad)
        self.assertEqual([e.filled for e in entries], [False] * 6)

    def test_duplicate_position_keeps_first(self):
        entries = self.create_img.build_support_cards(
            [self.row(1, 1043), self.row(1, 1053)]
        )
        self.assertEqual(entries[0].unit.unit_id, 1043)

    def test_level_and_rank_are_strings(self):
        entries = self.create_img.build_support_cards([self.row(1, 1043, 200, 24)])
        self.assertEqual((entries[0].level, entries[0].rank), ("200", "24"))

    def test_star_and_unique_are_filled(self):
        unit = types.SimpleNamespace(
            unit_id=1043, support_position=1, name="玩家", level=200, rank=24,
            rarity=6, unique_level=50, unique_level2=30, love_level=12,
        )
        entries = self.create_img.build_support_cards([unit])
        self.assertEqual(entries[0].star, "★6")
        self.assertEqual(entries[0].unique, "Lv50 / Lv30")

    def test_power_skills_and_cb_ex_are_filled(self):
        entries = self.create_img.build_support_cards([self.row(1)])
        card = entries[0]
        self.assertEqual(card.skills, "技能 200/200/200/200")
        self.assertEqual(card.ex_normal, "2/0/0")
        self.assertEqual(card.ex, "4/3/0")
        # 列内顺序：等级/rank、专武、通常EX、团队EX、技能
        self.assertEqual(card.lines()[:4], [
            "等级 200 / Rank 24",
            "专武 无 / 无",
            "通常EX 2/0/0",
            "团队EX 4/3/0",
        ])
        self.assertIn("技能 200/200/200/200", card.lines())

    def test_unset_star_and_unique(self):
        unit = types.SimpleNamespace(
            unit_id=1043, support_position=3, name="玩家", level=200, rank=24,
            rarity=0, unique_level=-1, unique_level2=-1, love_level=0,
        )
        entries = self.create_img.build_support_cards([unit])
        slot = entries[2]  # support_position=3 -> 地下城 1
        self.assertEqual(slot.star, "-")
        self.assertEqual(slot.unique, "无 / 无")


    def test_name_lookup_failure_falls_back_to_id(self):
        def broken(unit):
            raise RuntimeError("没有角色表")

        entries = self.create_img.build_support_cards([self.row(1, 1043)], name_of=broken)
        self.assertEqual(entries[0].name, "角色1043")

    def test_missing_level_rank_do_not_raise(self):
        unit = types.SimpleNamespace(unit_id=1043, support_position=1)
        entries = self.create_img.build_support_cards([unit])
        self.assertEqual((entries[0].level, entries[0].rank), ("", ""))


class FormatHelperTests(unittest.TestCase):
    """星级 / 专武 的显示规则（数据来自缓存列，可能为 -1/None）。"""

    def setUp(self):
        self.create_img = _load_create_img()

    def test_star(self):
        cases = {5: "★5", 6: "★6", 0: "-", None: "-", "x": "-"}
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(self.create_img.format_star(value), expected)

    def test_skills(self):
        self.assertEqual(
            self.create_img.format_skills(200, 199, 198, 197),
            "技能 200/199/198/197",
        )
        self.assertEqual(self.create_img.format_skills(0, 0, 0, 0), "")
        self.assertEqual(self.create_img.format_skills(None, None, None, None), "")

    def test_cb_ex_line(self):
        unit = types.SimpleNamespace(
            cb_ex_equip_1=140001, cb_ex_equip_1_level=4,
            cb_ex_equip_2=140002, cb_ex_equip_2_level=3,
            cb_ex_equip_3=0, cb_ex_equip_3_level=0,
        )
        self.assertEqual(self.create_img.format_cb_ex_line(unit), "4/3/0")

        empty = types.SimpleNamespace(
            cb_ex_equip_1=0, cb_ex_equip_1_level=0,
            cb_ex_equip_2=0, cb_ex_equip_2_level=0,
            cb_ex_equip_3=0, cb_ex_equip_3_level=0,
        )
        self.assertEqual(self.create_img.format_cb_ex_line(empty), "0/0/0")

    def test_normal_ex_line(self):
        unit = types.SimpleNamespace(
            ex_equip_1=140003, ex_equip_1_level=2,
            ex_equip_2=0, ex_equip_2_level=0,
            ex_equip_3=0, ex_equip_3_level=0,
        )
        self.assertEqual(self.create_img.format_normal_ex_line(unit), "2/0/0")

    def test_unique_line(self):
        cases = [
            ((-1, -1), "无 / 无"),
            ((None, None), "无 / 无"),
            ((30, -1), "Lv30 / 无"),
            ((30, 0), "Lv30 / 无"),
            ((50, 30), "Lv50 / Lv30"),
            ((0, 10), "无 / Lv10"),
        ]
        for (first, second), expected in cases:
            with self.subTest(first=first, second=second):
                self.assertEqual(
                    self.create_img.format_unique_line(first, second), expected
                )

class SupportCardsRenderTests(unittest.TestCase):
    """真的画一张图：素材缺失也必须出图，不许抛异常。"""

    def setUp(self):
        if not HAS_PIL:
            self.skipTest("需要 Pillow")
        self.create_img = _load_create_img()

    def row(self, position, unit_id=1043):
        return types.SimpleNamespace(
            unit_id=unit_id, level=200, rank=24, support_position=position,
            name="宵宵", rarity=5,
        )

    def render(self, rows):
        return asyncio.run(
            self.create_img.generate_support_cards_img(
                rows, name_of=lambda unit: "测试角色"
            )
        )

    def test_renders_when_all_slots_filled(self):
        image = self.render([self.row(p) for p in range(1, 7)])
        _save_preview(image, "support_cards_all.png")
        self.assertGreater(image.width, 0)
        self.assertGreater(image.height, 0)
        # 有内容的图不是纯色：至少要有第一组列头底色
        colors = [color for _, color in image.convert("RGB").getcolors(maxcolors=100000)]
        self.assertIn(self.create_img.SLOT_GROUP_COLORS[1], colors)

    def test_renders_when_no_rows(self):
        image = self.render([])
        _save_preview(image, "support_cards_empty.png")
        self.assertGreater(image.height, 0)

    def test_renders_when_avatar_missing(self):
        """头像资源拿不到时用灰块占位，表还得画出来。"""

        class BrokenIcon:
            def __init__(self, *args, **kwargs):
                pass

            @property
            def name(self):
                return "测试角色"

            async def get_icon(self):
                raise FileNotFoundError("icon_unit_104331.png")

        self.create_img._chara_fromid = BrokenIcon
        image = self.render([self.row(1)])
        self.assertGreater(image.height, 0)

    def test_invalid_positions_do_not_raise(self):
        image = self.render([self.row(p) for p in (0, 7, None)])
        self.assertGreater(image.height, 0)


class BoxDetailRenderTests(unittest.TestCase):
    """box 详情卡改成自绘后：两组 EX 都要能画，缺头像/缺图标也不能崩。"""

    def setUp(self):
        if not HAS_PIL:
            self.skipTest("需要 Pillow")
        from PIL import Image as PILImage

        self.create_img = _load_create_img()
        # 渲染用例不联网：从 tests/fixtures 读真实图标素材，方便直接看渲染效果
        self._orig_fetch_equipment = self.create_img._fetch_equipment_icon
        self._orig_fetch_ex = self.create_img._fetch_ex_equip_icon

        def load_fixture(folder, equipment_id):
            path = FIXTURE_DIR / folder / f"{int(equipment_id)}.png"
            if not path.exists():
                return None
            return PILImage.open(path).convert("RGBA")

        async def fixture_equipment(equipment_id):
            return load_fixture("equipment", equipment_id)

        async def fixture_ex(equipment_id):
            return load_fixture("ex_equipment", equipment_id)

        self.create_img._fetch_equipment_icon = fixture_equipment
        self.create_img._fetch_ex_equip_icon = fixture_ex

    def tearDown(self):
        if not HAS_PIL:
            return
        self.create_img._fetch_equipment_icon = self._orig_fetch_equipment
        self.create_img._fetch_ex_equip_icon = self._orig_fetch_ex

    def info(self, **kwargs):
        base = dict(
            unit_id=1043, name="测试角色", rarity=5, battle_rarity=5,
            level=200, rank=24, unique_level=30, unique_level2=-1,
            love_level=12, union_burst=200, main_1=200, main_2=200, ex=200,
            equip_1="3", equip_2="5", equip_3="2",
            equip_4="4", equip_5="1", equip_6="2",
            equip_id_1=10022038, equip_id_2=10022039, equip_id_3=10061038,
            equip_id_4=10061039, equip_id_5=10022038, equip_id_6=10022039,
            ex_equip_1=4101251, ex_equip_1_level=2,
            ex_equip_2=4101351, ex_equip_2_level=4,
            ex_equip_3=4102351, ex_equip_3_level=5,
            cb_ex_equip_1=4103351, cb_ex_equip_1_level=3,
            cb_ex_equip_2=4201351, cb_ex_equip_2_level=5,
            cb_ex_equip_3=4301351, cb_ex_equip_3_level=4,
        )
        base.update(kwargs)
        return types.SimpleNamespace(**base)

    def render(self, infos):
        return asyncio.run(self.create_img.generate_box_img(infos))

    def test_renders_card_with_both_ex_rows(self):
        image = self.render([self.info()])
        _save_preview(image, "box_detail_single.png")
        self.assertEqual(
            image.size,
            (self.create_img.IMAGE_WIDTH, self.create_img.IMAGE_HEIGHT),
        )
        # 白色卡片底 + 浅灰面板都应出现（说明是自绘卡片而非旧底图）
        colors = {color for _, color in image.convert("RGB").getcolors(maxcolors=100000)}
        self.assertIn(self.create_img._UNIT_BG, colors)
        self.assertIn(self.create_img._UNIT_PANEL, colors)

    def test_renders_grid_for_multiple_units(self):
        image = self.render([self.info(unit_id=1043), self.info(unit_id=1053)])
        _save_preview(image, "box_detail_grid.png")
        self.assertEqual(image.width, self.create_img.IMAGE_WIDTH)
        self.assertEqual(image.height, self.create_img.IMAGE_HEIGHT * 2)

    def test_empty_list_does_not_raise(self):
        image = self.render([])
        self.assertGreater(image.width, 0)

    def test_missing_fields_do_not_raise(self):
        image = self.render([types.SimpleNamespace(unit_id=1043, rarity=5)])
        _save_preview(image, "box_detail_missing_fields.png")
        self.assertGreater(image.height, 0)

    def test_equipment_icons_are_fetched_from_pcr_data_hook(self):
        calls = []
        original = self.create_img._fetch_equipment_icon

        async def recording_fetch(equipment_id):
            calls.append(equipment_id)
            return await original(equipment_id)

        self.create_img._fetch_equipment_icon = recording_fetch
        try:
            image = self.render([self.info()])
        finally:
            self.create_img._fetch_equipment_icon = original
        _save_preview(image, "box_detail_equipment_icons.png")
        self.assertEqual(
            calls,
            [10022038, 10022039, 10061038, 10061039, 10022038, 10022039],
        )
        self.assertGreater(image.height, 0)



def _load_create_img():
    """按文件路径加载 create_img；hoshino 依赖是惰性的，缺了也能画表格。"""
    _namespace("kanna_connection_redive_2.support_query", ROOT / "support_query")
    return _load(
        "kanna_connection_redive_2.support_query.create_img",
        ROOT / "support_query" / "create_img.py",
    )


if __name__ == "__main__":
    unittest.main()
