import copy
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from apurl.models import Page, Record
from apurl.report import build_stats
from apurl.session import Session

POOL = '弦定观测'


def history(count=74, pool=POOL):
    result = []
    for offset in range(count):
        number = count - offset
        result.append(Record(pool, (datetime(2026, 11, 27) + timedelta(minutes=number)).strftime('%Y-%m-%d %H:%M'),
                             '五星' if number == count else '普通物品', stars=5 if number == count else 3,
                             page=offset // 5 + 1, row=offset % 5 + 1, position_verified=True))
    return result


class TestRejectedPages(unittest.TestCase):
    def feed(self, session, records, *, rejected=0):
        total = (len(records) + 4) // 5
        for page in range(1, total + 1):
            rows = copy.deepcopy(records[(page - 1) * 5:page * 5])
            if page == rejected:
                rows[0].rarity_unverified = True
            session.accept_manual_page(Page(page, rows), {'page_position': (page, total)}, f'page-{page}')

    def test_rejected_middle_page_does_not_save_shortened_first_history(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            self.feed(session, history(), rejected=4)
            result = session.finalize()
            self.assertEqual(result['doc']['records'], [])
            self.assertTrue(result['detail'][POOL]['withheld'])
            self.assertEqual(result['detail'][POOL]['rejected_pages'], [4])

    def test_resampling_rejected_page_restores_exact_74_draw_interval(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            rows = history()
            self.feed(session, rows, rejected=4)
            session.accept_manual_page(Page(4, copy.deepcopy(rows[15:20])), {'page_position': (4, 15)}, 'page-4')
            result = session.finalize()
            self.assertEqual(len(result['doc']['records']), 74)
            self.assertEqual(build_stats(result['doc'])['fives'][0]['pity'], 74)
            self.assertFalse(result['detail'][POOL].get('withheld'))

    def test_conflicting_gold_at_same_page_cannot_be_silently_first_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            rows = history(5)
            self.feed(session, rows)
            changed = copy.deepcopy(rows)
            changed[0].stars = 3
            session.accept_manual_page(Page(1, changed), {'page_position': (1, 1)}, 'changed')
            result = session.finalize()
            self.assertEqual(result['doc']['records'], [])
            self.assertTrue(result['detail'][POOL]['withheld'])

    def test_bad_attribute_is_repaired_from_archive_and_other_pool_is_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            rows = history()
            doc = session.store.apply(session.store.load('123'), {POOL: rows}, '123', full_scan_pools={POOL})['doc']
            session.store.save(doc, '123')
            before = session.store.load('123')['records']
            self.feed(session, history(), rejected=4)
            other = '角色常驻'
            self.feed(session, history(5, other))
            result = session.finalize()
            retained = [r for r in result['doc']['records'] if r['pool_category'] == POOL]
            self.assertEqual(retained, before)
            self.assertEqual(build_stats({'records': retained})['fives'][0]['pity'], 74)
            self.assertEqual(result['new'], 5)
            self.assertFalse(result['detail'][POOL].get('withheld'))

    def test_missing_terminal_page_on_first_scan_is_withheld(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            rows = history()
            for page in range(1, 15):
                session.accept_manual_page(Page(page, rows[(page - 1) * 5:page * 5]), {'page_position': (page, 15)})
            result = session.finalize()
            self.assertEqual(result['doc']['records'], [])
            self.assertTrue(result['detail'][POOL]['withheld'])

    def test_unknown_page_is_reported_without_discarding_complete_known_pool(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Session(Path(folder)); session.uid = '123'
            self.feed(session, history(5))
            session.accept_manual_page(Page(0, []), {}, 'unknown-frame')
            result = session.finalize()
            self.assertEqual(len(result['doc']['records']), 5)
            self.assertFalse(result['detail'][POOL].get('withheld'))
            self.assertTrue(result['detail']['未识别页面']['withheld'])

    def test_rejected_screenshot_is_diagnostic_not_a_training_label_or_record(self):
        import json
        import numpy as np
        from apurl.runlog import save_rejected_page
        with tempfile.TemporaryDirectory() as folder:
            rows = history(5)
            path = save_rejected_page(folder, '123', POOL, Page(1, rows),
                                     {'page_position': (1, 2), 'rejected_reason': 'gold_conflict'},
                                     np.full((12, 20, 3), 120, dtype=np.uint8))
            self.assertTrue(path.is_file())
            evidence = json.loads(path.with_suffix('.json').read_text('utf-8'))
            self.assertFalse(evidence['verified'])
            self.assertEqual(evidence['reason'], 'gold_conflict')
            self.assertFalse((Path(folder) / 'user').exists())
