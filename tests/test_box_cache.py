"""BOX 缓存按账号隔离的 DAL 测试。

账号表本身已经迁移到 pcr-account，这里只验证 kanna 自己的 ``PlayerUnit``
缓存仍然按 ``pcrid`` 区分。使用临时 sqlite 文件，不碰真实数据库。
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from kanna_connection_redive_2.database.dal import SQALA  # noqa: E402
from kanna_connection_redive_2.database.models import PlayerUnit  # noqa: E402


class DalTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test.db")
        self.sqla = SQALA(self.db_path)
        await self.sqla.create_all()

    async def asyncTearDown(self):
        await self.sqla.engine.dispose()
        self.tmpdir.cleanup()


def unit(unit_id, pcrid, user_id=100):
    return PlayerUnit(
        user_id=user_id,
        pcrid=pcrid,
        unit_id=unit_id,
        name="玩家",
        rarity=5,
        love_level=8,
        level=200,
        rank=20,
        equip_1="1",
        equip_2="1",
        equip_3="1",
        equip_4="1",
        equip_5="1",
        equip_6="1",
    )


class PlayerUnitScopeTests(DalTestCase):
    async def test_box_cache_isolated_per_viewer(self):
        await self.sqla.refresh_player_units([unit(1001, 111)], 100, 111)
        await self.sqla.refresh_player_units([unit(1002, 222)], 100, 222)
        first = await self.sqla.get_player_units(100, pcrid=111)
        second = await self.sqla.get_player_units(100, pcrid=222)
        self.assertEqual([item.unit_id for item in first], [1001])
        self.assertEqual([item.unit_id for item in second], [1002])
        self.assertEqual(len(await self.sqla.get_player_units(100)), 2)

    async def test_refresh_only_replaces_same_viewer(self):
        await self.sqla.refresh_player_units([unit(1001, 111)], 100, 111)
        await self.sqla.refresh_player_units([unit(1002, 222)], 100, 222)
        await self.sqla.refresh_player_units([unit(1003, 111)], 100, 111)
        self.assertEqual(
            [item.unit_id for item in await self.sqla.get_player_units(100, pcrid=111)],
            [1003],
        )
        self.assertEqual(
            [item.unit_id for item in await self.sqla.get_player_units(100, pcrid=222)],
            [1002],
        )


class SupportPositionTests(DalTestCase):
    """【上支援】成功后回写的那个坑位：换人时原来那位要清掉。"""

    def row(self, unit_id, pcrid, position):
        item = unit(unit_id, pcrid)
        item.support_position = position
        return item

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.sqla.refresh_player_units(
            [
                self.row(1001, 111, 1),  # 关卡 1
                self.row(1002, 111, 3),  # 地下城 1
                self.row(1003, 111, 0),  # 只是 box 里的角色
            ],
            100,
            111,
        )
        await self.sqla.refresh_player_units([self.row(2001, 222, 1)], 100, 222)

    async def positions(self, pcrid):
        rows = await self.sqla.get_player_units(100, pcrid=pcrid)
        return {item.unit_id: item.support_position for item in rows}

    async def test_move_into_empty_slot(self):
        await self.sqla.set_support_position(100, 111, 5, 1003)
        self.assertEqual((await self.positions(111))[1003], 5)

    async def test_replace_clears_previous_occupant(self):
        """往里塞人时原来那位要变成 0，否则【我的助战】会同时挂两个。"""
        await self.sqla.set_support_position(100, 111, 3, 1003)
        positions = await self.positions(111)
        self.assertEqual(positions[1003], 3)
        self.assertEqual(positions[1002], 0)

    async def test_other_viewer_untouched(self):
        await self.sqla.set_support_position(100, 111, 1, 1003)
        self.assertEqual((await self.positions(222))[2001], 1)
        self.assertEqual((await self.positions(111))[1001], 0)

    async def test_missing_unit_row_only_clears_slot(self):
        """目标角色不在缓存里时：宁可这一位空着，也不能继续显示原来那位。"""
        await self.sqla.set_support_position(100, 111, 1, 9999)
        positions = await self.positions(111)
        self.assertEqual(positions[1001], 0)
        self.assertEqual(positions[1002], 3)


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    """旧库没有通常 EX 列时，create_all 启动迁移要能补上。"""

    async def asyncSetUp(self):
        import sqlite3
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "old.db")
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE playerunit (id INTEGER PRIMARY KEY, user_id INTEGER,"
            " pcrid INTEGER, unit_id INTEGER)"
        )
        conn.execute(
            "CREATE TABLE supportunit (id INTEGER PRIMARY KEY, group_id INTEGER,"
            " unit_id INTEGER)"
        )
        conn.commit()
        conn.close()
        self.sqla = SQALA(self.db_path)

    async def asyncTearDown(self):
        await self.sqla.engine.dispose()
        self.tmpdir.cleanup()

    async def test_create_all_adds_normal_ex_columns(self):
        await self.sqla.create_all()
        async with self.sqla.engine.begin() as conn:
            for table in ("playerunit", "supportunit"):
                result = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
                columns = {row[1] for row in result.fetchall()}
                for name in (
                    "equip_id_1", "equip_id_2", "equip_id_3",
                    "equip_id_4", "equip_id_5", "equip_id_6",
                    "ex_equip_1", "ex_equip_2", "ex_equip_3",
                    "ex_equip_1_level", "ex_equip_2_level", "ex_equip_3_level",
                ):
                    self.assertIn(name, columns)


if __name__ == "__main__":
    unittest.main()
