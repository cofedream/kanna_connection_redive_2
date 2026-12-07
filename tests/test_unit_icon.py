"""角色头像取不到时，画图不能把整条指令打断。

线上踩到的形态：`上公会战支援` 已经改成功了，收尾画确认图时
`hoshino.Chara.get_icon` 去 redive.estertion.win 下载超时，回落到
``icon_unit_100031.png``（未知角色占位），而这张图在 res 里不存在，
直接 open 就 FileNotFoundError —— 用户看到的是「更换失败」，其实支援早挂上了。

规则：头像只是装饰，取不到就用本地 ``unknown.png`` 占位。
"""

import importlib.util
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _namespace(name, directory):
    module = types.ModuleType(name)
    module.__path__ = [str(directory)]
    sys.modules[name] = module
    parent, _, leaf = name.rpartition(".")
    if parent and parent in sys.modules:
        setattr(sys.modules[parent], leaf, module)
    return module


if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

_pkg = types.ModuleType("kanna_connection_redive_2")
_pkg.__path__ = [str(ROOT)]
sys.modules.setdefault("kanna_connection_redive_2", _pkg)
_pkg.basedata = _load("kanna_connection_redive_2.basedata", ROOT / "basedata.py")
_namespace("kanna_connection_redive_2.database", ROOT / "database")
_namespace("kanna_connection_redive_2.support_query", ROOT / "support_query")
create_img = _load(
    "kanna_connection_redive_2.support_query.create_img",
    ROOT / "support_query" / "create_img.py",
)

try:
    from PIL import Image

    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False


class _FakeUnit:
    unit_id = 1323
    rarity = 6


class _FakeRes:
    def __init__(self, path):
        self.path = path


class _FakeChara:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    async def get_icon(self, star=0):
        return self.behaviour(star)


@unittest.skipUnless(HAS_PIL, "需要 Pillow")
class LoadUnitIconTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.original = create_img._chara_fromid
        self.placeholder = create_img.res_path / "unknown.png"
        self.assertTrue(self.placeholder.exists(), "占位图应随仓库提供")

    def tearDown(self):
        create_img._chara_fromid = self.original

    async def test_uses_remote_icon_when_available(self):
        create_img._chara_fromid = lambda unit_id: _FakeChara(
            lambda star: _FakeRes(self.placeholder)
        )
        icon = await create_img.load_unit_icon(_FakeUnit(), 64)
        self.assertEqual(icon.size, (64, 64))

    async def test_falls_back_when_download_failed(self):
        """线上那次：下载超时后回落的占位文件不存在。"""

        def boom(star):
            raise FileNotFoundError("./res/img/priconne/unit/icon_unit_100031.png")

        create_img._chara_fromid = lambda unit_id: _FakeChara(boom)
        icon = await create_img.load_unit_icon(_FakeUnit(), 64)
        self.assertEqual(icon.size, (64, 64))

    async def test_falls_back_without_hoshino(self):
        def missing(*args, **kwargs):
            raise RuntimeError("缺少 hoshino 角色模块，无法渲染角色信息")

        create_img._chara_fromid = missing
        icon = await create_img.load_unit_icon(_FakeUnit(), 32)
        self.assertEqual(icon.size, (32, 32))


if __name__ == "__main__":
    unittest.main()
