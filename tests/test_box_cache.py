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


if __name__ == "__main__":
    unittest.main()
