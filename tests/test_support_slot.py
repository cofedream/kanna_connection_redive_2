"""【上/挂 X支援】指令正则与坑位换算。

两处容易踩的坑，都用测试钉住：

1. 末尾的坑位数字是**可选**的——不写就是「按旧逻辑先填空位」，写了才指定；
   名字本身必须完整（「露易丝玛丽」不能被吃掉一个字）；
2. 用户视角的第 1/2 位和接口 position 不是同一套编号（团队战/露娜塔是 3/4）。
"""

import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    """按文件路径加载，绕开父包 ``__init__``（它要 hoshino）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


slot = _load("kanna_support_slot", ROOT / "support_query" / "support_slot.py")
rex = re.compile(slot.COMMAND_PATTERN)


def parse(text):
    """返回 (动作, 模式, 坑位, 角色名)；不匹配返回 None。"""
    match = rex.search(text)
    if not match:
        return None
    return match.group(1), match.group(2), match.group(3), match.group(4)


class TestCommandPattern(unittest.TestCase):
    def test_without_slot_runs_old_logic(self):
        self.assertEqual(parse("上公会战支援 环奈"), ("上", "公会战", None, "环奈"))
        self.assertEqual(parse("挂地下城支援 环奈"), ("挂", "地下城", None, "环奈"))

    def test_slot_right_after_verb(self):
        self.assertEqual(parse("上公会战支援2 环奈"), ("上", "公会战", "2", "环奈"))
        self.assertEqual(parse("上公会战支援1 环奈"), ("上", "公会战", "1", "环奈"))

    def test_slot_without_space_before_name(self):
        self.assertEqual(parse("上公会战支援2环奈"), ("上", "公会战", "2", "环奈"))

    def test_space_between_slot_and_name_is_optional(self):
        self.assertEqual(parse("上公会战支援 2 环奈"), ("上", "公会战", "2", "环奈"))

    def test_name_is_not_truncated(self):
        """名字必须整串留给 name2id。"""
        self.assertEqual(
            parse("上公会战助战 露易丝玛丽"), ("上", "公会战", None, "露易丝玛丽")
        )
        self.assertEqual(
            parse("上公会战支援1 露易丝玛丽"), ("上", "公会战", "1", "露易丝玛丽")
        )

    def test_extra_spaces(self):
        self.assertEqual(parse("上公会战支援  环奈"), ("上", "公会战", None, "环奈"))

    def test_out_of_range_slot_still_matches(self):
        """「支援3 环奈」要能被接住并回话，不能当没收到。"""
        self.assertEqual(parse("上公会战支援3 环奈"), ("上", "公会战", "3", "环奈"))
        self.assertTrue(slot.slot_error(3))

    def test_other_commands_untouched(self):
        for text in ("上树 3", "上公会战支援", "精准助战 环奈"):
            with self.subTest(text=text):
                self.assertIsNone(parse(text))

    def test_slot_error(self):
        self.assertIsNone(slot.slot_error(None))
        self.assertIsNone(slot.slot_error(1))
        self.assertIsNone(slot.slot_error(2))
        self.assertIsNotNone(slot.slot_error(0))
        self.assertIsNotNone(slot.slot_error(9))


class TestPositionMapping(unittest.TestCase):
    def test_positions(self):
        self.assertEqual(slot.positions(1), [1, 2])
        self.assertEqual(slot.positions(2), [3, 4])
        self.assertEqual(slot.positions(3), [1, 2])

    def test_game_position(self):
        self.assertEqual(slot.game_position(1, 1), 1)
        self.assertEqual(slot.game_position(1, 2), 2)
        self.assertEqual(slot.game_position(2, 1), 3)
        self.assertEqual(slot.game_position(2, 2), 4)
        self.assertEqual(slot.game_position(3, 2), 2)

    def test_slot_index_round_trip(self):
        for mode in (1, 2, 3):
            for user_slot in (1, 2):
                position = slot.game_position(mode, user_slot)
                self.assertEqual(slot.slot_index(mode, position), user_slot)

    def test_cache_slot(self):
        """缓存里的编号：好友/关卡 1-2、地下城 3-4、团队战 5-6。"""
        self.assertEqual(slot.cache_slot(3, 1), 1)
        self.assertEqual(slot.cache_slot(3, 2), 2)
        self.assertEqual(slot.cache_slot(1, 1), 3)
        self.assertEqual(slot.cache_slot(1, 2), 4)
        self.assertEqual(slot.cache_slot(2, 3), 5)
        self.assertEqual(slot.cache_slot(2, 4), 6)


if __name__ == "__main__":
    unittest.main()
