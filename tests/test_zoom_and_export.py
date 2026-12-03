import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class TestZoomAndExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QFontDatabase, QFont
        cls.app = QApplication.instance() or QApplication([])
        if os.name == 'nt':
            QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc')
            cls.app.setFont(QFont('Microsoft YaHei', 10))

    def page(self, folder):
        from apurl.store import Store
        from apurl.analysis import AnalysisPage
        from apurl.models import POOL_CATEGORIES
        rows = []
        for pool in POOL_CATEGORIES:
            for i in range(30):
                rows.append(dict(pool_category=pool, time=f'2026-11-29 12:{i:02d}',
                                 name=f'角色{i}', stars=5 if i % 3 == 0 else 3, type='角色', source='json'))
        Store(Path(folder)).save({'uid': '123', 'records': rows}, '123')
        page = AnalysisPage(SimpleNamespace(data_dir=Path(folder), uid='123', data=Mock(), _toast=Mock()))
        page.resize(1100, 780); page.show(); page._mode_changed(2)
        for _ in range(3): self.app.processEvents()
        return page

    def wheel(self, page, control):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        event = QWheelEvent(QPointF(20, 300), QPointF(20, 300), QPoint(), QPoint(0, -120),
                            Qt.NoButton, Qt.ControlModifier if control else Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(page.viewport(), event)
        self.app.processEvents()

    def test_ctrl_wheel_scales_scene_without_changing_records_or_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            page = self.page(folder)
            from apurl.store import Store
            document_path = Store(Path(folder)).records_path('123')
            document = document_path.read_bytes()
            stats = page.stats
            maximum = page.verticalScrollBar().maximum()
            width = page.body.width()
            from PySide6.QtCore import QRect
            from PySide6.QtGui import QColor
            background = page.body.grab(QRect(0, 0, 1, 1)).toImage().pixelColor(0, 0)
            self.assertEqual(background, QColor('#101322'))
            self.wheel(page, True)
            self.assertAlmostEqual(page.zoom_factor, .9)
            page.set_zoom(.5)
            for _ in range(3): self.app.processEvents()
            self.assertGreater(page.body.width(), width)
            self.assertLess(page.verticalScrollBar().maximum(), maximum)
            self.assertEqual(page.stack.currentIndex(), 2)
            self.assertIs(page.stats, stats)
            self.assertEqual(document_path.read_bytes(), document)
            self.assertAlmostEqual(page.transform().m11(), .5)
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest
            page.setFocus()
            QTest.keyClick(page.viewport(), Qt.Key_0, Qt.ControlModifier)
            self.app.processEvents()
            self.assertEqual(page.zoom_factor, 1)
            page.set_zoom(.8)
            page.zoom_badge.click(); self.app.processEvents()
            self.assertEqual(page.zoom_factor, 1)
            page.close()

    def test_plain_wheel_scrolls_and_preferences_merge(self):
        with tempfile.TemporaryDirectory() as folder:
            page = self.page(folder)
            self.wheel(page, False)
            self.assertEqual(page.zoom_factor, 1)
            self.assertGreater(page.verticalScrollBar().value(), 0)
            page.set_zoom(.7)
            page._detail_changed(2)
            prefs = json.loads((Path(folder) / 'settings' / 'ui_preferences.json').read_text('utf-8'))
            self.assertEqual(prefs, dict(zoom=.7, row_detail=2))
            page.close()
            from apurl.analysis import AnalysisPage
            reopened = AnalysisPage(SimpleNamespace(data_dir=Path(folder), uid='123', data=Mock()))
            self.assertEqual(reopened.zoom_factor, .7)
            self.assertEqual(reopened.row_detail, 2)
            reopened.close()

    def test_scrollbar_and_zoom_layout_remain_stable_at_boundaries(self):
        from PySide6.QtCore import Qt
        with tempfile.TemporaryDirectory() as folder:
            page = self.page(folder)
            self.assertEqual(page.verticalScrollBarPolicy(), Qt.ScrollBarAlwaysOn)
            self.assertEqual(page.horizontalScrollBarPolicy(), Qt.ScrollBarAsNeeded)
            for mode, zooms in ((0, (.8, .6, .4)), (1, (.6,))):
                page._mode_changed(mode)
                for zoom in zooms:
                    page.set_zoom(zoom)
                    for height in (620, 660, 700, 740, 780, 820, 860):
                        page.resize(1100, height)
                        for _ in range(3):
                            self.app.processEvents()
                        measurements = []
                        for _ in range(4):
                            page._sync_content()
                            self.app.processEvents()
                            measurements.append((page.viewport().width(), page.body.width(), page.body.height(),
                                                 page.verticalScrollBar().maximum()))
                        self.assertEqual(len(set(measurements)), 1,
                                         f'布局持续抖动：mode={mode}, zoom={zoom}, height={height}: {measurements}')
            page.close()

    def test_zoomed_content_can_scroll_horizontally_and_normal_width_has_no_bar(self):
        with tempfile.TemporaryDirectory() as folder:
            page = self.page(folder)
            page.resize(900, 700)
            page.set_zoom(2)
            for _ in range(5):
                self.app.processEvents()
            bar = page.horizontalScrollBar()
            self.assertTrue(bar.isVisible())
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            self.assertEqual(bar.value(), bar.maximum())
            page.set_zoom(.6)
            for _ in range(5):
                self.app.processEvents()
            self.assertFalse(bar.isVisible())
            self.assertEqual(bar.maximum(), 0)
            page.close()

    def test_pity_bar_uses_role_and_spirit_hard_pity(self):
        from apurl.analysis import PityBar
        role = PityBar(79, pool='角色常驻')
        spirit = PityBar(79, pool='灵子常驻')
        self.assertEqual(role.limit, 90)
        self.assertEqual(spirit.limit, 80)
        self.assertAlmostEqual(role.fill_width(902), 900 * 79 / 90)
        self.assertAlmostEqual(spirit.fill_width(902), 900 * 79 / 80)
        self.assertLess(role.fill_width(902), spirit.fill_width(902))
        self.assertEqual(PityBar(90, pool='弦定观测').fill_width(902), 900)
        role.close(); spirit.close()

    def test_export_contains_all_five_sections_beyond_viewport_at_any_zoom(self):
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QFrame, QLabel
        from apurl.models import POOL_CATEGORIES
        from apurl.file_actions import save_widget_png
        with tempfile.TemporaryDirectory() as folder:
            page = self.page(folder)
            page.set_zoom(.4); self.app.processEvents()
            scene_zoom = page.zoom_factor
            seen = []
            sections = []
            headers = []
            def capture(widget, path):
                headers.append((widget.findChild(QLabel, 'exportTitle').text(),
                                widget.findChild(QLabel, 'exportUid').text()))
                seen.extend(w.property('poolCategory') for w in widget.findChildren(QFrame) if w.property('poolCategory'))
                sections.extend(widget.layout().itemAt(i).widget().property('exportSection')
                                for i in range(widget.layout().count())
                                if widget.layout().itemAt(i).widget() and widget.layout().itemAt(i).widget().property('exportSection'))
                return save_widget_png(widget, path, band_height=257)
            path = Path(folder) / 'all-pools.png'
            with patch('apurl.analysis.save_widget_png', side_effect=capture):
                result = page.export_pool_image_to(path)
            image = QImage(str(path))
            self.assertFalse(image.isNull())
            self.assertEqual(seen, POOL_CATEGORIES)
            self.assertEqual(sections, ['overview', 'fiveStarRoster'] + ['pool'] * len(POOL_CATEGORIES))
            self.assertEqual(headers, [('蓝色星原 · 抽卡分析', 'UID：123')])
            self.assertEqual(image.width(), 1100)
            self.assertEqual(image.height(), result['height'])
            self.assertGreater(image.height(), page.viewport().height() * 3)
            self.assertEqual(page.zoom_factor, scene_zoom)
            self.assertFalse(path.with_suffix('.png.tmp').exists())
            page.close()

    def test_very_long_png_keeps_bottom_pixels_and_band_boundaries(self):
        from PySide6.QtWidgets import QWidget
        from PySide6.QtGui import QPainter, QColor, QImage
        from apurl.file_actions import save_widget_png
        class Stripes(QWidget):
            def paintEvent(self, event):
                p = QPainter(self)
                p.fillRect(0, 0, self.width(), 14000, QColor('red'))
                p.fillRect(0, 14000, self.width(), 20000, QColor('green'))
                p.fillRect(0, 34000, self.width(), 6000, QColor('blue'))
        with tempfile.TemporaryDirectory() as folder:
            widget = Stripes(); widget.resize(24, 40000)
            path = Path(folder) / 'long.png'
            save_widget_png(widget, path)
            image = QImage(str(path))
            self.assertEqual(image.height(), 40000)
            self.assertEqual(image.pixelColor(12, 13999), QColor('red'))
            self.assertEqual(image.pixelColor(12, 14000), QColor('green'))
            self.assertEqual(image.pixelColor(12, 33999), QColor('green'))
            self.assertEqual(image.pixelColor(12, 39999), QColor('blue'))
            widget.close()

    def test_locator_selects_existing_file_and_never_creates_missing_history(self):
        from apurl.file_actions import reveal_file
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'records.123.json'; path.write_text('{}', encoding='utf-8')
            if os.name == 'nt':
                with patch('apurl.file_actions.subprocess.Popen') as start:
                    self.assertEqual(reveal_file(path), path.resolve())
                    self.assertEqual(start.call_args.args[0], ['explorer.exe', '/select,', str(path.resolve())])
            missing = Path(folder) / 'records.999.json'
            with self.assertRaises(FileNotFoundError): reveal_file(missing)
            self.assertFalse(missing.exists())


if __name__ == '__main__':
    unittest.main()
