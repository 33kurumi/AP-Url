"""纯逻辑单测，不依赖 OCR / 屏幕，任何环境都能跑：

    python -m unittest discover -s tests -v
"""
import sys
import unittest
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apurl.parser import normalize_time, split_stars
from apurl.models import Record
from apurl.dicts import Dictionary
from apurl.store import Store


class TestNormalize(unittest.TestCase):
    def test_compact(self):
        self.assertEqual(normalize_time("2026-11-2712:22"), "2026-11-27 12:22")

    def test_normal(self):
        self.assertEqual(normalize_time("2026-11-27 01:48"), "2026-11-27 01:48")

    def test_fullwidth(self):
        self.assertEqual(normalize_time("2026-11-２７ 12:22"), "2026-11-27 12:22")

    def test_garbage(self):
        self.assertEqual(normalize_time("暂无记录"), "")


class TestStars(unittest.TestCase):
    def test_half_width(self):
        self.assertEqual(split_stars("岚境之灵(3星)"), ("岚境之灵", 3))

    def test_full_width(self):
        self.assertEqual(split_stars("焰境之灵（3星）"), ("焰境之灵", 3))

    def test_five(self):
        self.assertEqual(split_stars("法兰塔(5星)"), ("法兰塔", 5))

    def test_fullwidth_digits_in_stars(self):
        self.assertEqual(split_stars("法兰塔（５星）"), ("法兰塔", 5))


class TestDict(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Dictionary()

    def test_pool_fix(self):
        self.assertEqual(self.d.fix_pool_name("桃笔为契"), "桃笺为契")
        self.assertEqual(self.d.fix_pool_name("桃笺为契"), "桃笺为契")

    def test_lookalike_items_kept(self):
        # 岚境之灵 / 焰境之灵 都是真实条目，不能被互相纠错
        self.assertEqual(self.d.fix_item_name("岚境之灵"), ("岚境之灵", False))
        self.assertEqual(self.d.fix_item_name("焰境之灵"), ("焰境之灵", False))

    def test_unknown_item_flagged(self):
        name, suspect = self.d.fix_item_name("完全不存在的名字")
        self.assertEqual(name, "完全不存在的名字")
        self.assertTrue(suspect)


def _r(t, name, stars=3, pool="弦定观测"):
    return Record(pool_category=pool, time=t, name=name, stars=stars)


class TestMerge(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='apurl-merge-')
        self.addCleanup(temporary.cleanup)
        self.s = Store(Path(temporary.name))

    def test_full_overlap_no_dup(self):
        old = [_r("2026-11-27 12:22", "枫糖", 4).to_dict(),
               _r("2026-11-27 12:22", "魂引").to_dict()]
        new = [_r("2026-11-27 13:00", "法兰塔", 5), _r("2026-11-27 12:22", "枫糖", 4)]
        old2 = old + [new[1].to_dict()]
        merged, added, overlapped = self.s.merge_pool(old2, new, "弦定观测")
        self.assertEqual(added, 1)       # 只有 13:00 那条是新的
        self.assertTrue(overlapped)

    def test_same_timestamp_not_boundary(self):
        # 十连：5 条时间完全相同，尾部对齐仍要正确
        old = [_r("2026-11-27 12:22", n).to_dict() for n in ["E", "D", "C", "B", "A"]]
        new = [_r("2026-11-27 12:22", n) for n in ["J", "I", "H", "G", "F"]] + \
              [_r("2026-11-27 12:22", n) for n in ["E", "D", "C", "B", "A"]]
        old_with = old
        merged, added, overlapped = self.s.merge_pool(old_with, new, "弦定观测")
        self.assertEqual(added, 5)
        self.assertTrue(overlapped)
        self.assertEqual(len(merged), 10)

    def test_no_overlap(self):
        old = [_r("2026-01-01 00:00", "旧").to_dict()]
        new = [_r("2026-11-27 12:22", "新")]
        merged, added, overlapped = self.s.merge_pool(old, new, "弦定观测")
        self.assertEqual(added, 1)
        self.assertFalse(overlapped)

    def test_reimport_same_page(self):
        # 手动模式反复抓同一页，不能重复入库
        old = [_r("2026-11-27 12:22", "魂引").to_dict()]
        new = [_r("2026-11-27 12:22", "魂引")]
        merged, added, _ = self.s.merge_pool(old, new, "弦定观测")
        self.assertEqual(added, 0)
        self.assertEqual(len(merged), 1)

    def test_same_name_same_minute_counts(self):
        # 同一分钟出现两条同名（十连里很常见），旧有 1 条 → 只补 1 条
        old = [_r("2026-11-27 12:22", "岚境之灵").to_dict()]
        new = [_r("2026-11-27 12:22", "岚境之灵"), _r("2026-10-01 09:00", "岚境之灵")]
        merged, added, _ = self.s.merge_pool(old, new, "弦定观测")
        self.assertEqual(added, 1)


if __name__ == "__main__":
    unittest.main()
