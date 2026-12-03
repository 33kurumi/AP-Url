import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apurl.report import build_stats
from apurl.store import Store


def completed_pool(pool, pity):
    start = datetime(2026, 11, 29)
    return [dict(pool_category=pool, name='五星' if i == pity - 1 else '普通',
                 stars=5 if i == pity - 1 else 3, type='角色',
                 time=(start + timedelta(minutes=i)).strftime('%Y-%m-%d %H:%M'))
            for i in range(pity)]


class TestOverallAverage(unittest.TestCase):
    def test_average_excludes_beginner_but_keeps_pool_and_gold_totals(self):
        rows = completed_pool('弦定观测', 75) + completed_pool('新手观测', 30) + completed_pool('角色常驻', 35)
        stats = build_stats({'records': rows})
        self.assertEqual(stats['totals']['avg_pity'], 55)
        self.assertEqual(stats['totals']['avg_pity_samples'], 2)
        self.assertEqual(stats['totals']['five'], 3)
        self.assertEqual(next(p for p in stats['pools'] if p['name'] == '新手观测')['avg_pity'], 30)

    def test_beginner_only_is_not_an_overall_average_sample(self):
        stats = build_stats({'records': completed_pool('新手观测', 30)})
        self.assertEqual(stats['totals']['avg_pity'], 0)
        self.assertEqual(stats['totals']['avg_pity_samples'], 0)
        self.assertEqual(stats['totals']['grade'], '数据太少')


class TestWindowAndLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QFontDatabase, QFont
        cls.app = QApplication.instance() or QApplication([])
        if os.name == 'nt':
            QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc')
            cls.app.setFont(QFont('Microsoft YaHei', 10))

    def test_geometry_survives_reopen_and_corruption_falls_back(self):
        from PySide6.QtWidgets import QWidget
        from apurl.window_state import save_window_state, restore_window_state
        with tempfile.TemporaryDirectory() as folder:
            first = QWidget(); first.resize(480, 400); first.move(30, 30)
            first.show(); self.app.processEvents()
            self.assertTrue(save_window_state(first, folder))
            second = QWidget()
            self.assertTrue(restore_window_state(second, folder))
            second.show(); self.app.processEvents()
            self.assertEqual(second.size(), first.size())
            self.assertFalse(second.isMinimized())
            (Path(folder) / 'settings' / 'window-state.json').write_text('broken', encoding='utf-8')
            self.assertFalse(restore_window_state(second, folder))
            first.close(); second.close()

    def test_collection_lowers_instead_of_minimizing_and_restore_stops_worker(self):
        from apurl.gui import MainWindow
        from PySide6.QtWidgets import QWidget, QPushButton
        from apurl.window_state import save_window_state, restore_window_state

        # 控制逻辑绑定到普通 Qt 窗口，不让离屏测试调用 Windows 无边框/Mica API。
        class Harness(QWidget):
            start_collect = MainWindow.start_collect
            stop_collect = MainWindow.stop_collect
            restore_normal = MainWindow.restore_normal
            _show_back = MainWindow._show_back
            _set_bottom_mode = MainWindow._set_bottom_mode

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window = Harness()
            window.data_dir = root
            window.worker = window.resource_worker = None
            window._bottom_mode = False
            window._cfg_with_ui = Mock(return_value={})
            window._on_ok = window._on_err = window._on_worker_finished = Mock()
            window._on_uid_required = Mock()
            window._toast = Mock()
            window.home = Mock()
            window.home.btn = QPushButton()
            window.home.restore_btn = QPushButton()
            window.home.restore_btn.clicked.connect(window.restore_normal)
            window.home.selected_pools.return_value = ['弦定观测']
            window.home.current_mode.return_value = 0
            window.home._log_path = root / 'debug' / 'session-test.log'
            window.showMaximized(); self.app.processEvents()
            handle = window.winId()
            flags = window.windowFlags()
            worker = Mock(); worker.cfg = {}; worker.isRunning.return_value = False
            worker.start.side_effect = lambda: setattr(worker.isRunning, 'return_value', True)
            worker.stop.side_effect = lambda: setattr(worker.isRunning, 'return_value', False)
            with patch('apurl.gui.CollectWorker', return_value=worker), patch('apurl.capture.focus_window'):
                window.start_collect(); self.app.processEvents()
                self.assertTrue(window._bottom_mode)
                self.assertEqual(window.winId(), handle)
                self.assertEqual(window.windowFlags(), flags)
                self.assertTrue(window.isVisible())
                self.assertFalse(window.isMinimized())
                self.assertTrue(window.isMaximized())
                self.assertTrue(window.home.restore_btn.isEnabled())
                window.home.restore_btn.click(); self.app.processEvents()
                worker.stop.assert_called_once()
                self.assertFalse(window._bottom_mode)
                self.assertEqual(window.winId(), handle)
                self.assertFalse(window.home.restore_btn.isEnabled())
                self.assertTrue(window.isMaximized())
            window.worker = None
            self.assertTrue(save_window_state(window, root))
            window.close()
            saved = json.loads((root / 'settings' / 'window-state.json').read_text('utf-8'))
            self.assertTrue(saved['maximized'])
            reopened = QWidget()
            self.assertTrue(restore_window_state(reopened, root))
            self.assertTrue(reopened.isMaximized())
            reopened.close()

    def test_distribution_metadata_shares_title_row_and_half_widths(self):
        from apurl.analysis import AnalysisPage
        from PySide6.QtWidgets import QWidget, QLabel
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Store(root).save({'uid': '123', 'records': completed_pool('弦定观测', 75)}, '123')
            page = AnalysisPage(SimpleNamespace(data_dir=root, uid='123', data=Mock()))
            page.resize(1120, 860); page.show(); page._mode_changed(2); self.app.processEvents()
            head = page.body.findChild(QWidget, 'distributionHeader')
            row = head.layout()
            self.assertEqual(row.count(), 3)
            legend, sample = row.itemAt(1).widget(), row.itemAt(2).widget()
            self.assertLessEqual(abs(legend.width() - sample.width()), 2)
            self.assertEqual(legend.geometry().center().y(), sample.geometry().center().y())
            texts = [w.text() for w in page.body.findChildren(QLabel)]
            self.assertIn('角色池期望 58.3抽', texts)
            self.assertNotIn('UP池期望 58.3抽', texts)
            page.close()


if __name__ == '__main__':
    unittest.main()
