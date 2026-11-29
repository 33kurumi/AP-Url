import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from apurl.report import build_stats
from apurl.screen import ScreenCapture


def record(name, stars, page=1, row=1):
    return dict(name=name, stars=stars, pool_category="弦定观测", page=page, row=row,
                time="2026-11-29 12:00", type="角色")


class TestStatistics(unittest.TestCase):
    def test_same_minute_cross_page_order(self):
        data = {"records": [record("新五星", 5, 1, 1), record("普通", 3, 1, 2),
                            record("旧五星", 5, 2, 1), record("更早普通", 3, 2, 2)]}
        stats = build_stats(data)
        self.assertEqual([f['name'] for f in stats['fives']], ["旧五星", "新五星"])
        self.assertEqual([f['pity'] for f in stats['fives']], [2, 2])

    def test_average_excludes_current_unfinished_cycle(self):
        data = {"records": [record("最新普通", 3, 1, 1), record("五星", 5, 1, 2),
                            record("旧普通", 3, 1, 3)]}
        stats = build_stats(data)
        self.assertEqual(stats['pools'][0]['current_pity'], 1)
        self.assertEqual(stats['pools'][0]['avg_pity'], 2)


class TestFullscreenCapture(unittest.TestCase):
    def test_monitor_origin_and_static_frame(self):
        camera = Mock()
        camera._output.desc.DesktopCoordinates = SimpleNamespace(left=-1920, top=0, right=0, bottom=1080)
        camera.grab.return_value = np.ones((100, 200, 3), np.uint8)
        dxcam = Mock()
        dxcam.output_info.return_value = "Device[1] Output[0]: Res:(1920, 1080)"
        dxcam.create.return_value = camera
        capture = ScreenCapture()
        with patch.dict(sys.modules, {'dxcam': dxcam}):
            image = capture.grab((-1900, 10, 200, 100))
        self.assertEqual(image.shape, (100, 200, 3))
        camera.grab.assert_called_once_with(region=(20, 10, 220, 110), new_frame_only=False)
        capture.close()
        camera.release.assert_called_once()

    def test_unavailable_dxgi_falls_back_with_one_message(self):
        log = Mock()
        capture = ScreenCapture(log=log)
        with patch.object(capture, '_dxgi', side_effect=RuntimeError('unavailable')), \
             patch.object(capture, '_mss', return_value=np.ones((2, 2, 3))) as desktop:
            with patch('apurl.screen.time.monotonic', side_effect=[0, 0, 3, 3]):
                capture.grab()
                capture.grab()
        self.assertEqual(desktop.call_count, 2)
        log.assert_called_once()

    def test_explicit_desktop_capture(self):
        capture = ScreenCapture('mss')
        with patch.object(capture, '_dxgi') as dxgi, patch.object(capture, '_mss') as desktop:
            capture.grab((1, 2, 3, 4))
        dxgi.assert_not_called()
        desktop.assert_called_once_with((1, 2, 3, 4))


@unittest.skipUnless(sys.platform == 'win32', 'Windows token API')
class TestElevation(unittest.TestCase):
    def test_fullscreen_window_bounds_fall_back_when_dwm_fails(self):
        from apurl.capture import window_rect
        with patch('apurl.capture.ctypes.windll.dwmapi.DwmGetWindowAttribute', return_value=-1), \
             patch('win32gui.GetClientRect', return_value=(0, 0, 1920, 1080)), \
             patch('win32gui.ClientToScreen', return_value=(-1920, 0)):
            self.assertEqual(window_rect(1), (-1920, 0, 1920, 1080))

    def test_current_process_handle_is_not_truncated(self):
        from apurl.capture import self_elevated
        handle = (1 << 64) - 1
        with patch('win32api.GetCurrentProcess', return_value=handle), \
             patch('apurl.capture._token_elevated', return_value=True) as query:
            self.assertTrue(self_elevated())
        query.assert_called_once_with(handle)

    def test_query_failure_is_not_reported_as_unelevated(self):
        from apurl.capture import _token_elevated
        with patch('win32security.OpenProcessToken', side_effect=OSError('invalid handle')):
            with self.assertRaises(OSError):
                _token_elevated(123)

    def test_click_holds_and_releases_button(self):
        from apurl.capture import click
        with patch('pyautogui.moveTo'), patch('pyautogui.mouseDown') as down, \
             patch('pyautogui.mouseUp') as up, patch('apurl.capture.time.sleep') as sleep:
            click(100, 200)
        down.assert_called_once()
        up.assert_called_once()
        sleep.assert_called_once_with(.06)


class TestNativeAnalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_modes_pool_selection_and_account_switch(self):
        from PySide6.QtWidgets import QLabel
        from apurl.analysis import AnalysisPage
        from apurl.store import Store
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.save({'uid': '123', 'records': [record('最新五星', 5, 1), record('最早五星', 5, 2)]}, '123')
            window = SimpleNamespace(data_dir=Path(directory), uid='123', data=Mock())
            page = AnalysisPage(window)
            page.row_detail = 1
            page.refresh()
            page.resize(1050, 800)
            page.show()
            self.app.processEvents()
            texts = [w.text() for w in page.history_body.findChildren(QLabel)]
            self.assertLess(next(i for i, t in enumerate(texts) if '最新五星  ·' in t),
                            next(i for i, t in enumerate(texts) if '最早五星  ·' in t))
            for index in range(3):
                page._mode_changed(index)
                self.assertEqual(page.stack.currentIndex(), index)
            page._pool_changed(4)
            self.assertEqual(page.pool_index, 4)
            page.accounts.setCurrentIndex(0)
            self.assertEqual(window.uid, '')
            self.assertTrue(page.stats['empty'])
            page.close()
            page.deleteLater()
            self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
