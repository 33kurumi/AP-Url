import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from apurl.dicts import Dictionary
from apurl.layout import FALLBACK_COLS, group_rows, text_row_centers
from apurl.parser import _cell_boxes, _recover_visual_rows, _reread_cell, normalize_time, parse_page


class TestLocalOcrRecovery(unittest.TestCase):
    def test_timestamp_only_row_is_not_silently_dropped(self):
        items = [((800, 250, 950, 270), '2026-12-01 12:00', .97)]
        result = group_rows(items, 1000, list(FALLBACK_COLS), 180)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['cells'][1], '')
        self.assertTrue(result[0]['cells'][3])

    def test_invalid_date_uses_enlarged_and_contrast_rereads(self):
        engine = Mock()
        engine.read_line.side_effect = ['2026-13-01 12:00', '???', '2026-12-01 12:00']
        value = _reread_cell(engine, np.full((200, 800, 3), 230, np.uint8),
                             {'cell_boxes': [(0, 0, 0, 0)] * 3 + [(500, 80, 760, 110)]},
                             3, normalize_time)
        self.assertEqual(value, '2026-12-01 12:00')
        self.assertEqual(engine.read_line.call_count, 3)

    def test_missing_row_requires_both_name_and_valid_date(self):
        image = np.full((700, 1000, 3), 230, np.uint8)
        existing = [{'cells': ['灵子', '魂引(3星)', '桃笺为契', '2026-12-01 12:00'],
                     'scores': [1] * 4, 'bbox': (200, 250, 950, 270), 'cy': 260}]
        _cell_boxes(existing[0], list(FALLBACK_COLS), 1000)
        engine = Mock()
        engine.read_line.side_effect = ['魂引(3星)', '2026-12-01 12:00']
        with patch('apurl.parser.text_row_centers', return_value=[260, 320]):
            recovered, verified = _recover_visual_rows(existing, image, engine, Dictionary(), list(FALLBACK_COLS), 200, (1, 1))
        self.assertTrue(verified)
        self.assertEqual(len(recovered), 2)
        engine.read_line.side_effect = ['魂引(3星)', 'bad', 'bad', 'bad']
        with patch('apurl.parser.text_row_centers', return_value=[260, 320]):
            recovered, verified = _recover_visual_rows(existing, image, engine, Dictionary(), list(FALLBACK_COLS), 200, (1, 1))
        self.assertFalse(verified)
        self.assertEqual(len(recovered), 1)

    def test_pixel_count_ignores_background_bands_and_counts_text(self):
        image = np.full((700, 1400, 3), 235, np.uint8)
        for i, y in enumerate((275, 330, 385, 440, 495)):
            if i == 2:
                cv2.rectangle(image, (280, y - 21), (1340, y + 24), (170, 212, 240), -1)
            cv2.putText(image, 'Item(3)', (515, y + 9), cv2.FONT_HERSHEY_SIMPLEX, .8, (65, 65, 65), 2)
            cv2.putText(image, '2026-12-01', (1100, y + 9), cv2.FONT_HERSHEY_SIMPLEX, .65, (65, 65, 65), 2)
        self.assertEqual(len(text_row_centers(image, 220)), 5)
        self.assertEqual(text_row_centers(np.full_like(image, 235), 220), [])

    def test_known_nonterminal_page_keeps_five_unknown_slots_when_mapping_missing(self):
        engine = Mock()
        engine.run.return_value = []
        engine.read_line.return_value = ''
        image = np.full((700, 1000, 3), 230, np.uint8)
        with patch('apurl.parser.page_position', return_value=(1, 2)):
            page, meta = parse_page(image, engine, Dictionary(), panel=(0, 0, 1000, 700), hint_category='弦定观测')
        self.assertEqual(len(page.rows), 5)
        self.assertTrue(meta['row_count_verified'])
        self.assertTrue(all(row.stars == 0 and row.rarity_unverified for row in page.rows))

