import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from apurl.models import Record
from apurl.parser import parse_page
from apurl.session import Session, UidRequiredError


class FakeEngine:
    def __init__(self, line_text=''):
        self.line_text = line_text
        self.last_line_score = .95

    def run(self, _img):
        return []

    def read_line(self, _img):
        return self.line_text


def fake_dictionary(stars=0):
    return SimpleNamespace(
        pools={1: {'name': '桃笺为契', 'category': 1}},
        categories={1: '弦定观测'},
        fix_item_name=lambda name: (name, False),
        item_stars=lambda _name: stars,
        fix_pool_name=lambda _name: '桃笺为契',
        fix_category=lambda name: name,
    )


def parse_row(name='测试物品(3星)', time='2026-11-27 12:22', color=(255, 255, 255),
              known_stars=0, line_text=''):
    image = np.full((800, 1000, 3), 255, np.uint8)
    row = {
        'cells': ['角色', name, '桃笺为契', time],
        'scores': [.99, .98, .99, .97],
        'cell_boxes': [(10, 100, 100, 130), (150, 100, 350, 130),
                       (450, 100, 650, 130), (700, 100, 950, 130)],
        'bbox': (10, 100, 950, 130),
    }
    with patch('apurl.parser.page_position', return_value=(1, 1)), \
         patch('apurl.parser.group_rows', return_value=[row]), \
         patch('apurl.parser.row_bg_color', return_value=color), \
         patch('apurl.parser.detect_header', return_value=([.23, .528, .7, .847], 0)):
        page, _meta = parse_page(image, FakeEngine(line_text), fake_dictionary(known_stars),
                                 panel=(0, 0, 1000, 800))
    return page.rows[0]


class TestOcrCorrection(unittest.TestCase):
    def test_invalid_calendar_values_are_rejected(self):
        from apurl.parser import normalize_time
        self.assertEqual(normalize_time('2026-99-99 25:61'), '')
        self.assertEqual(normalize_time('2026-02-29 12:00'), '')
        self.assertEqual(normalize_time('2028-02-29 12:00'), '2028-02-29 12:00')

    def test_known_four_star_text_five_is_corrected(self):
        row = parse_row(name='测试四星(5星)', known_stars=4, line_text='测试四星(4星)')
        self.assertEqual(row.stars, 4)
        self.assertFalse(row.gold_conflict)
        self.assertFalse(row.rarity_unverified)

    def test_known_five_star_text_four_is_corrected(self):
        row = parse_row(name='测试五星(4星)', known_stars=5, line_text='测试五星(5星)')
        self.assertEqual(row.stars, 5)
        self.assertFalse(row.gold_conflict)
        self.assertFalse(row.rarity_unverified)

    def test_gold_boundary_cannot_be_overridden_by_catalog_without_confirmation(self):
        for raw, known in [('测试四星(5星)', 4), ('测试五星(4星)', 5)]:
            row = parse_row(name=raw, known_stars=known)
            self.assertTrue(row.gold_conflict)
            self.assertGreater(row.ocr_retries, 0)

    def test_invalid_stars_must_be_reread_and_never_receive_trusted_positions(self):
        from apurl.draw_sequence import validate_positions, SequenceConflict
        for value in (0, 1, 2, 6, 7, 8, 9, 10):
            row = parse_row(name=f'未知物品({value}星)')
            row.position_verified = True
            self.assertTrue(row.rarity_unverified)
            self.assertGreater(row.ocr_retries, 0)
            with self.assertRaises(SequenceConflict):
                validate_positions([row])
        row = parse_row(name='未知物品(8星)', line_text='未知物品(5星)')
        self.assertEqual(row.stars, 5)
        self.assertFalse(row.rarity_unverified)

    def test_low_level_sequence_rejects_invalid_stars_even_without_flags(self):
        from apurl.draw_sequence import validate_positions, SequenceConflict
        row = Record('弦定观测', '2026-11-27 12:22', '未知', stars=8,
                     page=1, row=1, position_verified=True)
        with self.assertRaises(SequenceConflict):
            validate_positions([row])

    def test_gold_background_recovers_missing_five_text(self):
        row = parse_row(name='新五星', color=(120, 210, 240))
        self.assertEqual(row.stars, 5)
        self.assertFalse(row.rarity_unverified)

    def test_unknown_name_without_any_rarity_evidence_is_not_assumed_safe(self):
        row = parse_row(name='新物品')
        self.assertTrue(row.rarity_unverified)
        self.assertTrue(row.suspect)

    def test_invalid_time_field_is_reread_without_clicking(self):
        row = parse_row(time='2026-99-99 25:61', line_text='2026-11-27 12:23')
        self.assertEqual(row.time, '2026-11-27 12:23')
        self.assertEqual(row.ocr_retries, 1)

    def test_three_four_attribute_correction_does_not_move_five_boundary(self):
        from apurl.draw_sequence import aligned_increment
        def saved(index, name, stars):
            return dict(draw_index=index, time=f'2026-11-27 12:{index:02d}', name=name,
                        stars=stars, pool_category='弦定观测', suspect=False, source='ocr')
        old = [saved(2, '五星', 5), saved(1, '四星', 4)]
        new = [Record(pool_category='弦定观测', time='2026-11-27 12:02', name='五星', stars=5,
                      page=1, row=1, position_verified=True),
               Record(pool_category='弦定观测', time='2026-11-27 12:01', name='四星', stars=3,
                      page=1, row=2, position_verified=True)]
        fresh, updates = aligned_increment(old, new)
        self.assertEqual(fresh, [])
        self.assertEqual(updates[2]['stars'], 5)
        self.assertEqual(updates[1]['stars'], 3)


class TestUidRequired(unittest.TestCase):
    def make_session(self, directory, manual_uid='', read_result=''):
        with patch('apurl.session.Dictionary', return_value=Mock()), \
             patch('apurl.session.OcrEngine', return_value=Mock()), \
             patch('apurl.screen.configure_capture'), \
             patch('apurl.capture.find_hwnd_by_exe', return_value=100), \
             patch('apurl.capture.window_info', return_value={'title': '游戏', 'pid': 1, 'exe': 'AzurPromilia.exe'}), \
             patch('apurl.capture.is_fullscreen', return_value=False), \
             patch('apurl.capture.self_elevated', return_value=True), \
             patch('apurl.capture.process_elevated', return_value=True), \
             patch('apurl.capture.focus_window'), \
             patch('apurl.capture.window_rect', return_value=(0, 0, 1920, 1080)), \
             patch('apurl.capture.grab', return_value=np.full((1080, 1920, 3), 255, np.uint8)), \
             patch('apurl.capture.frame_is_black', return_value=False), \
             patch('apurl.parser.read_uid', return_value=read_result) as read_uid, \
             patch('apurl.session.time.sleep'):
            session = Session(Path(directory), {'manual_uid': manual_uid} if manual_uid else {})
            session.prepare()
        return session, read_uid

    def test_failed_uid_never_falls_back_to_shared_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(UidRequiredError):
                self.make_session(directory)
            self.assertEqual(list(Path(directory).glob('records*.json')), [])

    def test_manual_uid_skips_ocr_and_selects_account(self):
        with tempfile.TemporaryDirectory() as directory:
            session, read_uid = self.make_session(directory, manual_uid='123456')
            self.assertEqual(session.uid, '123456')
            read_uid.assert_not_called()

    def test_invalid_manual_uid_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                self.make_session(directory, manual_uid='abc')


if __name__ == '__main__':
    unittest.main()
