"""位置连续性、字段恢复和可疑区间展示，均使用临时档案。"""
import copy
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from apurl.models import Page, Record
from apurl.report import build_stats
from apurl.scan_results import ScanEvidence, load_scan_result, repair_from_archive, save_scan_result
from apurl.session import Session
from apurl.store import Store

POOL = '弦定观测'


def rows(count=74, golds=(74,)):
    # 最近日期避免测试本身依赖游戏180天窗口的过期日。
    start = datetime.now().replace(second=0, microsecond=0) - timedelta(days=2)
    return [Record(POOL, (start + timedelta(minutes=n)).strftime('%Y-%m-%d %H:%M'),
                   '测试金' if n in golds else '测试物品', stars=5 if n in golds else 3,
                   page=i // 5 + 1, row=i % 5 + 1, position_verified=True)
            for i, n in enumerate(range(count, 0, -1))]


def feed(session, records):
    total = (len(records) + 4) // 5
    for page in range(1, total + 1):
        session.accept_manual_page(Page(page, copy.deepcopy(records[(page - 1) * 5:page * 5])),
                                   {'page_position': (page, total), 'row_count_verified': True})


class TestScanEvidence(unittest.TestCase):
    def test_reread_completes_missing_fields_without_duplicate_slots(self):
        evidence = ScanEvidence()
        incomplete = rows(5)
        incomplete[1].time = ''
        incomplete[1].stars = 0
        incomplete[1].rarity_unverified = True
        evidence.observe(POOL, Page(1, incomplete), {'page_position': (1, 1)})
        evidence.observe(POOL, Page(1, rows(5)), {'page_position': (1, 1)})
        self.assertEqual(len(evidence.rows(POOL)), 5)
        self.assertEqual(evidence.rows(POOL)[1].stars, 3)
        self.assertTrue(evidence.complete(POOL))

    def test_conflicting_gold_stays_unknown_instead_of_first_result_wins(self):
        evidence = ScanEvidence()
        evidence.observe(POOL, Page(1, rows(5, (5,))), {'page_position': (1, 1)})
        evidence.observe(POOL, Page(1, rows(5, ())), {'page_position': (1, 1)})
        evidence.observe(POOL, Page(1, rows(5, (5,))), {'page_position': (1, 1)})
        doc = evidence.document('123', {POOL}, set(), [])
        stats = build_stats(doc)
        self.assertEqual(stats['totals']['pulls'], 5)
        self.assertEqual(stats['totals']['five'], 0)
        self.assertEqual(stats['totals']['unknown'], 1)
        self.assertEqual(stats['totals']['three'], 4)

    def test_missing_middle_page_does_not_generate_shortened_interval(self):
        evidence = ScanEvidence()
        for page in (1, 3):
            evidence.observe(POOL, Page(page, rows(5, (5,))), {'page_position': (page, 3)})
        doc = evidence.document('123', {POOL}, set(), [])
        stats = build_stats(doc)
        self.assertFalse(evidence.complete(POOL))
        self.assertEqual([item['pity'] for item in stats['fives']], [None, None])

    def test_unknown_star_only_invalidates_intervals_that_cross_it(self):
        data = rows(20, (5, 15, 20))
        data[20 - 10].stars = 0
        evidence = ScanEvidence()
        for page in range(1, 5):
            evidence.observe(POOL, Page(page, data[(page - 1) * 5:page * 5]), {'page_position': (page, 4)})
        stats = build_stats(evidence.document('123', {POOL}, set(), []))
        self.assertEqual([item['pity'] for item in stats['fives']], [5, None, 5])
        self.assertEqual(stats['totals']['avg_pity'], 5)
        self.assertEqual(stats['totals']['avg_pity_samples'], 2)

    def test_partial_tail_first_gold_unknown_but_next_gold_distance_known(self):
        evidence = ScanEvidence()
        evidence.observe(POOL, Page(1, rows(5, (2, 5))), {'page_position': (1, 3)})
        stats = build_stats(evidence.document('123', {POOL}, set(), []))
        self.assertEqual([item['pity'] for item in stats['fives']], [None, 3])

    def test_archive_repairs_only_uniquely_aligned_positions(self):
        original = rows()
        old = [dict(row.to_dict(), draw_index=74 - i) for i, row in enumerate(original)]
        incoming = copy.deepcopy(original)
        incoming[17].time = ''
        incoming[17].stars = 0
        incoming[17].rarity_unverified = True
        repaired, count = repair_from_archive(old, incoming, complete=True)
        self.assertEqual(count, 1)
        self.assertEqual(repaired[17].time, original[17].time)
        self.assertEqual(repaired[17].stars, 3)
        self.assertTrue(incoming[17].rarity_unverified)  # 不修改调用者
        self.assertEqual([row.stars for row in repaired], [row.stars for row in original])

    def test_same_minute_partial_overlap_cannot_guess_new_draw_count(self):
        incoming = rows(10)
        for row in incoming:
            row.time = incoming[0].time
        old = [dict(row.to_dict(), draw_index=5 - i) for i, row in enumerate(incoming[:5])]
        incoming[2].stars = 0
        repaired, count = repair_from_archive(old, incoming)
        self.assertEqual(count, 0)
        self.assertEqual(repaired[2].stars, 0)


class TestScanPersistence(unittest.TestCase):
    def test_uncertain_row_keeps_all_74_slots_and_exact_safe_intervals(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            data = rows(74, (20, 74))
            data[74 - 10].stars = 0
            data[74 - 10].rarity_unverified = True
            feed(session, data)
            result = session.finalize()
            self.assertTrue(result['scan_preview_saved'])
            latest = load_scan_result(folder, '123')
            self.assertEqual(len(latest['records']), 74)
            self.assertEqual(build_stats(latest)['fives'][-1]['pity'], 54)
            self.assertEqual(result['doc']['records'], [])
            self.assertEqual(latest['archive_hash'], Store(Path(folder)).load('123')._storage_token['records'])

    def test_pending_snapshot_and_corrupt_previous_bytes_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            evidence = ScanEvidence()
            evidence.observe(POOL, Page(1, rows(5)), {'page_position': (1, 1)})
            doc = evidence.document('123', {POOL}, set(), [])
            save_scan_result(folder, '123', doc)
            save_scan_result(folder, '123', doc)
            root = Path(folder) / 'user' / '123' / 'scans'
            self.assertEqual(len(list((root / 'history').glob('*.json'))), 1)
            (root / 'latest.json').write_bytes(b'broken JSON')
            save_scan_result(folder, '123', doc)
            self.assertIn(b'broken JSON', [p.read_bytes() for p in (root / 'history').glob('*.json')])
            self.assertIsNotNone(load_scan_result(folder, '123'))

    def test_preview_disk_failure_does_not_report_canonical_commit_failed(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            feed(session, rows(74))
            with patch('apurl.session.save_scan_result', side_effect=OSError('disk full')):
                result = session.finalize()
            self.assertEqual(len(Store(Path(folder)).load('123')['records']), 74)
            self.assertFalse(result['scan_preview_saved'])

    def test_stale_snapshot_cannot_replace_new_archive_view(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder)); store.save({'uid': '123', 'records': []}, '123')
            self.assertFalse(save_scan_result(folder, '123', {'archive_hash': 'old-hash'}))
            self.assertIsNone(load_scan_result(folder, '123'))


class TestScanResultUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_results_visible_by_default_and_history_can_be_selected(self):
        from apurl.analysis import AnalysisPage
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            data = rows(74)
            data[30].stars = 0; data[30].rarity_unverified = True
            feed(session, data); session.finalize()
            window = SimpleNamespace(data_dir=Path(folder), uid='123', data=Mock(), _toast=Mock())
            page = AnalysisPage(window)
            self.assertTrue(page.viewing_scan)
            self.assertEqual(page.stats['totals']['pulls'], 74)
            self.assertIn('1 条星级尚未确认', page.quality_message)
            for mode in range(3):
                page._mode_changed(mode)
                self.app.processEvents()
            export = Path(folder) / 'scan-results.png'
            page.export_pool_image_to(export)
            self.assertTrue(export.is_file())
            page._result_view_changed(1)
            self.assertFalse(page.viewing_scan)
            self.assertTrue(page.stats['empty'])
            page.close()

    def test_corrupt_derived_result_does_not_hide_valid_archive(self):
        from apurl.analysis import AnalysisPage
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            feed(session, rows(5, (5,))); session.finalize()
            latest = load_scan_result(folder, '123')
            latest['scan_preview'] = True
            latest['records'][0]['draw_index'] = 'not-a-number'
            save_scan_result(folder, '123', latest)
            page = AnalysisPage(SimpleNamespace(data_dir=Path(folder), uid='123', data=Mock(), _toast=Mock()))
            self.assertFalse(page.viewing_scan)
            self.assertEqual(page.stats['totals']['pulls'], 5)
            page.close()

