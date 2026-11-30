import copy
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from apurl.models import Record
from apurl.store import Store
from apurl.report import build_stats
from apurl.draw_sequence import SequenceConflict
from apurl.session import Session

POOL = '弦定观测'


def snapshot(count, golds=()):
    start = datetime(2026, 11, 27)
    rows = []
    for i, number in enumerate(range(count, 0, -1)):
        rows.append(Record(POOL, (start + timedelta(minutes=(number - 1) // 3)).strftime('%Y-%m-%d %H:%M'),
                           f'道具{number}', stars=5 if number in golds else 3,
                           page=i // 5 + 1, row=i % 5 + 1, position_verified=True))
    return rows


class TestDrawSequence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name))

    def establish(self, count, golds=()):
        return self.store.apply({'records': []}, {POOL: snapshot(count, golds)}, full_scan_pools={POOL})['doc']

    def test_first_verified_snapshot_uses_seventy_four_slots(self):
        doc = self.establish(74, {74})
        stats = build_stats(doc)
        self.assertEqual([f['pity'] for f in stats['fives']], [74])
        self.assertEqual(sorted(r['draw_index'] for r in doc['records']), list(range(1, 75)))
        self.assertEqual(stats['unverified_pools'], [])

    def test_name_and_three_four_star_corrections_do_not_change_gold_spacing(self):
        old = self.establish(55, {6, 44})
        new = snapshot(60, {6, 44, 59})[:10]
        for row in new:
            if row.stars != 5:
                row.name = '重新识别的名字'
                row.stars = 4
        result = self.store.apply(old, {POOL: new}, full_scan_pools=set())
        self.assertEqual(result['new'], 5)
        self.assertEqual(len(result['doc']['records']), 60)
        self.assertEqual([f['pity'] for f in build_stats(result['doc'])['fives']], [6, 38, 15])

    def test_same_minute_page_is_not_an_identity_anchor(self):
        old = self.establish(12)
        for row in old['records']:
            row['time'] = '2026-11-27 12:22'
        new = snapshot(5)
        for row in new:
            row.time = '2026-11-27 12:22'
        before = copy.deepcopy(old)
        with self.assertRaises(SequenceConflict):
            self.store.apply(old, {POOL: new}, full_scan_pools=set())
        self.assertEqual(old, before)

    def test_complete_recent_same_minute_snapshot_can_correct_attributes_without_extra_pulls(self):
        old = self.establish(20, {5, 18})
        new = snapshot(20, {5, 18})
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M')
        for row in old['records']:
            row['time'] = stamp
        for row in new:
            row.time = stamp
            row.name = '校正后的名称'
        result = self.store.apply(old, {POOL: new}, full_scan_pools={POOL})
        self.assertEqual(result['new'], 0)
        self.assertEqual([f['pity'] for f in build_stats(result['doc'])['fives']], [5, 13])

    def test_gold_boundary_change_is_not_silently_accepted(self):
        old = self.establish(20, {5, 18})
        new = snapshot(20, {5})
        before = copy.deepcopy(old)
        with self.assertRaises(SequenceConflict):
            self.store.apply(old, {POOL: new}, full_scan_pools={POOL})
        self.assertEqual(old, before)

    def test_rolling_window_keeps_archived_tail_even_with_same_boundary_minute(self):
        old = self.establish(80, {6, 44, 78})
        result = self.store.apply(old, {POOL: snapshot(80, {6, 44, 78})[:57]}, full_scan_pools={POOL})
        self.assertEqual(result['new'], 0)
        self.assertEqual(len(result['doc']['records']), 80)
        self.assertEqual([f['pity'] for f in build_stats(result['doc'])['fives']], [6, 38, 34])

    def test_new_prefix_and_smaller_visible_window_do_not_delete_archive(self):
        old = self.establish(80, {6, 44, 78})
        result = self.store.apply(old, {POOL: snapshot(85, {6, 44, 78, 84})[:40]}, full_scan_pools={POOL})
        self.assertEqual(result['new'], 5)
        self.assertEqual(len(result['doc']['records']), 85)
        self.assertEqual([f['pity'] for f in build_stats(result['doc'])['fives']], [6, 38, 34, 6])

    def test_expired_checkpoint_is_held_for_review(self):
        old = self.establish(20, {5, 18})
        new = snapshot(10, {8})
        for r in new:
            r.time = '2026-11-30 12:22'
        before = copy.deepcopy(old)
        with self.assertRaises(SequenceConflict):
            self.store.apply(old, {POOL: new}, full_scan_pools={POOL})
        self.assertEqual(old, before)

    def test_missing_slot_is_not_counted_as_a_shorter_interval(self):
        new = snapshot(20, {5, 18}); new.pop(8)
        with self.assertRaises(SequenceConflict):
            self.store.apply({'records': []}, {POOL: new}, full_scan_pools={POOL})

    def test_unpositioned_ocr_cannot_change_a_confirmed_history(self):
        old = self.establish(20, {5, 18})
        before = copy.deepcopy(old)
        with self.assertRaises(SequenceConflict):
            self.store.apply(old, {POOL: [Record(POOL, '2026-11-30 12:22', '识别变体', stars=4)]}, full_scan_pools=set())
        self.assertEqual(old, before)

    def test_legacy_ocr_is_not_presented_as_a_verified_gold_interval(self):
        rows = [r.to_dict() for r in snapshot(20, {5, 18})]
        stats = build_stats({'records': rows})
        self.assertEqual([f['pity'] for f in stats['fives']], [None, None])
        self.assertEqual(stats['totals']['avg_pity'], 0)
        self.assertIn(POOL, stats['unverified_pools'])
        self.assertIsNone(stats['insights']['fastest'])
        self.assertIsNone(stats['insights']['longest'])

    def test_old_page_numbers_do_not_override_stable_sequence(self):
        doc = self.establish(10, {2, 8})
        for row in doc['records']:
            row['time'] = '2026-11-27 12:22'
            row['page'] = row['draw_index']
            row['row'] = 5
        self.assertEqual([f['pity'] for f in build_stats(doc)['fives']], [2, 6])

    def test_scan_count_mismatch_does_not_trigger_a_rescan_or_delete(self):
        doc = self.establish(80, {6, 44, 78})
        self.store.save(doc, '123')
        s = Session(Path(self.temp.name)); s.uid = '123'
        s.store.latest_scan_counts = Mock(return_value={POOL: 20})
        walker = Mock()
        walker.frame.return_value = (np.zeros((10, 10, 3), np.uint8), (0, 0, 10, 10))
        walker.scan_pool.return_value = (snapshot(80, {6, 44, 78})[:10], False, 'overlap')
        with patch('apurl.walker.Walker', return_value=walker):
            s.collect_auto([POOL])
        result = s.finalize()
        s.store.latest_scan_counts.assert_not_called()
        self.assertEqual(len(result['doc']['records']), 80)
        self.assertEqual(s.store.load_state('123')['pools'][POOL]['checkpoint']['draw_index'], 80)


if __name__ == '__main__':
    unittest.main()
