"""角色名解析的回归测试：**名字被截成单字**那次故障。

症状：发【上公会战支援 露易丝玛丽】时机器人把单字角色「露」挂上了支援位。

原因链（都在 ``chara.roster.parse_team`` + ``util.tools.name2id``）：

1. ``parse_team`` 是「最长前缀 + 残留丢弃」：``露易斯玛丽``（少一个字）被拆成
   ``露`` + ``易斯玛丽``，返回 ``([1093], '易斯玛丽')``；
2. 旧 ``name2id`` 只要 ``units`` 非空就 return，残留连报错都没有；
3. 调用侧只校验 ``len(ids) > 1``，而残留永远不会变成 id，所以也拦不住。

规则现在收在 ``util/chara_name.py``（不 import hoshino），这里用桩替换
``parse_team`` / ``guess_id``，钉住「残留非空 → 一律不动手」。
"""

import difflib
import importlib.util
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


cn = _load("kanna_chara_name", ROOT / "util" / "chara_name.py")


# 别名表只要覆盖测试用到的几条，行为与 hoshino 的 CharTrie 一致：
# 从当前位置向后取最长的一条别名，取不到就丢一个字进 unknown。
ALIASES = {
    "露": 1093,
    "露娜": 1114,
    "露易丝玛莉": 1323,
    "露易丝玛丽": 1323,
    "露易丝玛莉(夏日)": 1399,
    "露易丝玛丽(夏日)": 1399,
    "环奈": 1100,
    "剑": 1101,
}


def parse_team(text):
    units, unknown = [], []
    rest = text
    while rest:
        hit = next((rest[:n] for n in range(len(rest), 0, -1) if rest[:n] in ALIASES), None)
        if hit is None:
            unknown.append(rest[0])
            rest = rest[1:]
        else:
            units.append(ALIASES[hit])
            rest = rest[len(hit):]
    return units, "".join(unknown)


def guess_id(text):
    best, score = "", 0
    for alias in ALIASES:
        ratio = int(difflib.SequenceMatcher(None, text, alias).ratio() * 100)
        if ratio > score:
            best, score = alias, ratio
    return ALIASES[best], best, score


ID2NAME = {unit_id: alias for alias, unit_id in ALIASES.items()}


def resolve(name, sanitize=None):
    kwargs = {} if sanitize is None else {"sanitize": sanitize}
    return cn.resolve_name(
        name,
        parse_team=parse_team,
        guess_id=guess_id,
        id2name=lambda unit_id: ID2NAME[unit_id],
        **kwargs,
    )


class TestResolveName(unittest.TestCase):
    def test_full_name_is_accepted(self):
        self.assertEqual(resolve("露易丝玛丽"), ([1323], ""))
        self.assertEqual(resolve("露易丝玛丽(夏日)"), ([1399], ""))

    def test_typo_does_not_fall_back_to_single_char(self):
        """本次故障本体：少一个字不能变成「露」，也不能反过来建议用户选「露」。"""
        ids, msg = resolve("露易斯玛丽")
        self.assertEqual(ids, [])
        self.assertIn("只认到", msg)
        self.assertNotIn('您是要"露"', msg)

    def test_typo_with_separator_suggests_full_name(self):
        """「露易丝·玛丽」多一个间隔号时，整串重猜能猜中，就该提示纠正。"""
        ids, msg = resolve("露易丝·玛丽")
        self.assertEqual(ids, [])
        self.assertIn("您是要", msg)
        self.assertIn("露易丝玛丽", msg)

    def test_leftover_suffix_is_rejected(self):
        for name in ("露易丝玛莉(新年)", "露易丝玛丽儿", "露x"):
            with self.subTest(name=name):
                ids, msg = resolve(name)
                self.assertEqual(ids, [], "有残留就不许动手")
                self.assertTrue(msg)
                self.assertIn("已取消这次操作", msg)

    def test_multi_character_input_still_works(self):
        """「环奈剑」这种连写是既有用法，不能一起废掉。"""
        self.assertEqual(resolve("环奈剑"), ([1100, 1101], ""))

    def test_all_keyword(self):
        self.assertEqual(resolve("所有"), ([-1], ""))

    def test_noise_punctuation_is_ignored(self):
        self.assertEqual(resolve("环奈，"), ([1100], ""))

    def test_unknown_name(self):
        ids, msg = resolve("璐易丝玛丽")
        self.assertEqual(ids, [])
        self.assertIn("无法识别", msg)

    def test_empty_name(self):
        ids, msg = resolve("   ")
        self.assertEqual(ids, [])
        self.assertTrue(msg)

    def test_sanitize_applies_to_echoed_text(self):
        _, msg = resolve("露易斯玛丽", sanitize=lambda s: s.replace("露", "*"))
        self.assertNotIn("露易斯玛丽", msg)


if __name__ == "__main__":
    unittest.main()
