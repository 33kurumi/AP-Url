"""采集回归：模拟画面和输入，不操作真实游戏。"""
import tempfile
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from apurl.capture import require_input_access
from apurl.dicts import Dictionary
from apurl.models import Page, Record
from apurl.parser import page_position, parse_page
from apurl.session import Session
from apurl.walker import Walker

POOL = "弦定观测"


def rows():
    return [Record(POOL, "2026-11-27 12:22", "魂引", stars=3) for _ in range(5)]


class TestPagePosition(unittest.TestCase):
    def test_footer_only(self):
        items = [((510, 800, 620, 870), "2／10", 1)]
        self.assertEqual(page_position(items, 1000, 1000), (2, 10))
        self.assertIsNone(page_position([((100, 100, 200, 140), "2/10", 1)], 1000, 1000))
        self.assertIsNone(page_position([((510, 800, 620, 870), "11/10", 1)], 1000, 1000))

    def test_split_tokens(self):
        items = [((540, 800, 560, 860), "2", 1), ((565, 820, 580, 870), "/", 1),
                 ((580, 830, 620, 870), "10", 1)]
        self.assertEqual(page_position(items, 1000, 1000), (2, 10))

    def test_unknown_stars_flagged(self):
        # OCR 坐标相对裁图；解析器必须平移回面板坐标。
        items = [((30, 0, 70, 20), "类型", 1), ((290, 0, 350, 20), "名称", 1),
                 ((500, 0, 600, 20), "卡池名称", 1), ((650, 0, 750, 20), "抽卡时间", 1),
                 ((30, 60, 70, 80), "灵子", 1), ((290, 60, 350, 80), "魂引", 1),
                 ((500, 60, 600, 80), "桃笺为契", 1),
                 ((650, 60, 750, 80), "2026-11-27 12:22", 1)]
        engine = Mock(spec=["run"])
        engine.run.return_value = items
        page, _ = parse_page(np.full((1000, 1000, 3), 240, np.uint8), engine,
                             Dictionary(), panel=(0, 0, 1000, 1000))
        self.assertEqual(len(page.rows), 1)
        self.assertTrue(page.rows[0].suspect)


class TestAutoCollection(unittest.TestCase):
    def walker(self):
        w = Walker(Dictionary(), Mock(), dict(page_delay=0, switch_delay=0, max_pages=4))
        w.frame = Mock(return_value=(np.zeros((100, 200, 3), np.uint8), (0, 0, 200, 100)))
        w.click_rel = Mock()
        w.ensure_foreground = Mock()
        w.arrow_score = Mock(return_value=200)
        return w

    def test_blocked_click_is_not_end(self):
        w = self.walker()
        with patch("apurl.walker.parse_page", return_value=(Page(1, rows()), {"page_position": (1, 10)})):
            result, full, why = w.scan_pool(POOL, [])
        self.assertEqual(len(result), 5)
        self.assertFalse(full)
        self.assertEqual(why, "page_not_changed")
        self.assertEqual(w.click_rel.call_count, 2)  # 切分类 + 一次翻页，不盲目补点。

    def test_identical_records_on_different_pages_are_kept(self):
        w = self.walker()
        with patch("apurl.walker.parse_page", side_effect=[
            (Page(1, rows()), {"page_position": (1, 2)}),
            (Page(2, rows()), {"page_position": (2, 2)}),
        ]):
            result, full, why = w.scan_pool(POOL, [])
        self.assertEqual(len(result), 10)
        self.assertTrue(full)
        self.assertEqual(why, "last_page")

    def test_wrong_category_is_rejected(self):
        w = self.walker()
        with patch("apurl.walker.parse_page", return_value=(Page(1, rows()), {})):
            result, full, why = w.scan_pool("新手观测", [])
        self.assertEqual(result, [])
        self.assertFalse(full)
        self.assertEqual(why, "category_not_changed")

    def test_missing_row_on_middle_page_does_not_authorize_replacement(self):
        w = self.walker()
        with patch('apurl.walker.time.sleep'), patch('apurl.walker.parse_page', side_effect=[
            (Page(1, rows()), {'page_position': (1, 3)}),
            (Page(2, rows()[:4]), {'page_position': (2, 3)}),
            (Page(2, rows()[:4]), {'page_position': (2, 3)}),
            (Page(2, rows()[:4]), {'page_position': (2, 3)}),
            (Page(3, rows()), {'page_position': (3, 3)}),
        ]):
            result, full, why = w.scan_pool(POOL, [])
        self.assertEqual(len(result), 14)
        self.assertEqual(why, 'incomplete_scan')
        self.assertFalse(full)

    def test_unverified_five_rereads_then_continues_scanning(self):
        w = self.walker()
        bad = rows()
        bad[0].rarity_unverified = True
        with patch('apurl.walker.time.sleep'), \
             patch('apurl.walker.parse_page', side_effect=[
                 (Page(1, bad), {'page_position': (1, 2)}),
                 (Page(1, bad), {'page_position': (1, 2)}),
                 (Page(1, bad), {'page_position': (1, 2)}),
                 (Page(2, rows()), {'page_position': (2, 2)}),
             ]) as parsed:
            result, full, why = w.scan_pool(POOL, [])
        self.assertEqual(len(result), 10)
        self.assertTrue(full)
        self.assertEqual(why, 'last_page')
        self.assertEqual(parsed.call_count, 4)
        self.assertTrue(result[0].rarity_unverified)
        self.assertEqual(w.click_rel.call_count, 2)  # 原页读完后正常继续，不重复补点。

    def test_empty_ocr_result_is_reread_and_never_skipped(self):
        w = self.walker()
        with patch('apurl.walker.time.sleep'), patch('apurl.walker.parse_page', side_effect=[
                (Page(1, []), {'page_position': (1, 2)}),
                (Page(1, []), {'page_position': (1, 2)}),
                (Page(1, []), {'page_position': (1, 2)}),
                (Page(2, rows()), {'page_position': (2, 2)}),
        ]) as parsed:
            result, full, why = w.scan_pool(POOL, [])
        self.assertEqual(len(result), 5)
        self.assertFalse(full)
        self.assertEqual(why, 'incomplete_scan')
        self.assertEqual(parsed.call_count, 4)
        self.assertEqual(w.click_rel.call_count, 2)
        self.assertEqual(w.rejected_page, 1)

    def test_delayed_transition_is_reread_without_an_extra_click(self):
        w = self.walker()
        with patch('apurl.walker.time.sleep'), patch('apurl.walker.parse_page', side_effect=[
            (Page(1, rows()), {'page_position': (1, 3)}),
            (Page(2, rows()), {'page_position': (2, 3)}),
            (Page(2, rows()), {'page_position': (2, 3)}),
            (Page(3, rows()), {'page_position': (3, 3)}),
        ]):
            result, full, why = w.scan_pool(POOL, [])
        self.assertEqual(len(result), 15)
        self.assertTrue(full)
        self.assertEqual(why, 'last_page')
        self.assertEqual(w.click_rel.call_count, 3)  # 切分类 + 两次翻页。

    def test_skipped_page_is_rejected_before_accepting_terminal_rows(self):
        w = self.walker()
        with patch('apurl.walker.parse_page', side_effect=[
            (Page(1, rows()), {'page_position': (1, 3)}),
            (Page(3, rows()[:4]), {'page_position': (3, 3)}),
        ]):
            result, full, why = w.scan_pool(POOL, [])
        self.assertEqual(len(result), 5)
        self.assertFalse(full)
        self.assertEqual(why, 'page_gap')

    def test_failed_calibration_never_merges_ocr_variants_into_existing_history(self):
        for explicit in [False, True]:
            with self.subTest(explicit=explicit), tempfile.TemporaryDirectory() as folder:
                s = Session(Path(folder), {'full_rescan': explicit})
                s.uid = '123'
                old = [Record(POOL, '2026-11-27 12:22', '禁呪', stars=3).to_dict()]
                s.store.save({'uid': '123', 'records': old}, '123')
                s.store.latest_scan_counts = Mock(return_value={POOL: 74})
                walker = Mock()
                walker.frame.return_value = (np.zeros((100, 200, 3), np.uint8), (0, 0, 200, 100))
                walker.scan_pool.return_value = ([Record(POOL, '2026-11-27 12:22', '禁', stars=3)], False, 'last_page')
                with patch('apurl.walker.Walker', return_value=walker):
                    s.collect_auto([POOL])
                result = s.finalize()
                self.assertEqual(s.store.load('123')['records'], old)
                self.assertEqual(result['new'], 0)
                self.assertTrue(result['detail'][POOL]['withheld'])
                self.assertEqual(result['detail'][POOL]['scanned'], 1)

    def test_elevation_mismatch_stops_before_clicking(self):
        if sys.platform != "win32":
            self.skipTest("Windows 输入权限检查")
        with patch("win32process.GetWindowThreadProcessId", return_value=(1, 2)), \
             patch("apurl.capture.process_elevated", return_value=True), \
             patch("apurl.capture.self_elevated", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "管理员"):
                require_input_access(1)

    def test_stopped_session_does_not_click(self):
        stop = threading.Event()
        stop.set()
        w = Walker(Dictionary(), Mock(), {}, stop_event=stop)
        with patch("apurl.walker.click") as click:
            w.click_rel((0, 0, 200, 100), .93, .84)
        click.assert_not_called()

    def test_cancelled_before_collect_does_not_report_missing_panel(self):
        with tempfile.TemporaryDirectory() as folder:
            stop = threading.Event(); stop.set()
            s = Session(Path(folder), stop_event=stop)
            with patch('apurl.walker.Walker') as walker:
                self.assertEqual(s.collect_auto([POOL]), {})
                walker.assert_not_called()

    def test_transient_missing_panel_is_retried(self):
        w = Walker(Dictionary(), Mock(), {"panel_timeout": 1})
        w._rect = Mock(return_value=(0, 0, 200, 100))
        img = np.zeros((100, 200, 3), np.uint8)
        with patch("apurl.walker.grab", return_value=img), \
             patch("apurl.walker.find_panel", side_effect=[None, (0, 0, 200, 100)]):
            _, panel = w.frame()
        self.assertEqual(panel, (0, 0, 200, 100))


class TestManualCollection(unittest.TestCase):
    def test_partial_collection_is_not_saved_as_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            s = Session(Path(directory))
            s.collected[POOL] = rows()
            s.scan_reasons[POOL] = "page_not_changed"
            result = s.finalize()
            self.assertFalse(result["detail"][POOL]["full_scan"])
            status = s.store.load_state()["pools"][POOL]
            self.assertFalse(status["full_scan"])
            self.assertEqual(status["stop_reason"], "page_not_changed")

    def test_same_draws_across_pages_and_pools(self):
        with tempfile.TemporaryDirectory() as directory:
            s = Session(Path(directory))
            self.assertEqual(len(s._absorb(POOL, rows(), ("page", 1))), 5)
            self.assertEqual(s._absorb(POOL, rows(), ("page", 1)), [])
            self.assertEqual(len(s._absorb(POOL, rows(), ("page", 2))), 5)
            self.assertEqual(len(s._absorb("新手观测", rows(), ("page", 1))), 5)

    def test_stop_drains_more_than_eight_queued_frames(self):
        stop = threading.Event()
        sequence = iter([n * 5 for n in range(1, 13) for _ in range(2)])

        def grab(_rect):
            value = next(sequence, None)
            if value is None:
                stop.set()
                value = 60
            return np.full((8, 8, 3), value, np.uint8)

        def parse(crop, *_args, **_kwargs):
            time.sleep(.015)  # OCR 比抓图慢，确保队列长度超过原来的 8 帧。
            n = int(crop[0, 0, 0]) // 5
            return Page(n, rows()), {"page_position": (n, 12)}

        with tempfile.TemporaryDirectory() as directory:
            s = Session(Path(directory), {"manual_interval": .001}, stop_event=stop)
            s.rect = (0, 0, 8, 8)
            with patch("apurl.capture.grab", side_effect=grab), \
                 patch("apurl.layout.find_panel", return_value=s.rect), \
                 patch("apurl.session._signature", side_effect=lambda img: img[0, 0].astype("int16")), \
                 patch("apurl.parser.parse_page", side_effect=parse):
                result = s.collect_manual()
            self.assertTrue(stop.is_set())
            self.assertEqual(len(result[POOL]), 60)


if __name__ == "__main__":
    unittest.main()
