import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


class TestDataPageLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_group_order_version_and_single_json_locator(self):
        from apurl.gui import DataPage
        from apurl import __version__
        from PySide6.QtWidgets import QLabel
        from qfluentwidgets import SettingCardGroup, PushSettingCard
        callbacks = ['pick_limited', 'export_pool_image', 'import_json', 'open_dir', 'check_software_updates',
                     'update_public_data', 'open_backups', 'audit_history', 'set_auto_software_updates',
                     'export_resources', 'import_resources', 'open_project', 'export_logs']
        with tempfile.TemporaryDirectory() as folder:
            window = SimpleNamespace(data_dir=Path(folder), uid='123', _software_auto_enabled=True,
                                     **{name: Mock() for name in callbacks})
            page = DataPage(window)
            groups = page.findChildren(SettingCardGroup)
            self.assertEqual([group.titleLabel.text() for group in groups],
                             ['统计口径', '导入导出', '更新同步', '项目反馈'])
            titles = [card.titleLabel.text() for card in page.findChildren(PushSettingCard)]
            self.assertEqual(titles.count('JSON 导出定位'), 1)
            for removed in ('工具内分析', '刷新分析', '定位当前账号数据文件', '数据目录'):
                self.assertNotIn(removed, titles)
            self.assertEqual(page.findChild(QLabel, 'currentVersion').text(), f'v{__version__}')
            self.assertIn('设置', [label.text() for label in page.findChildren(QLabel)])
            page.resize(1200, 900)
            page.show()
            self.app.processEvents()
            gaps = [groups[i + 1].y() - (groups[i].y() + groups[i].height()) for i in range(2)]
            self.assertEqual(gaps[0], gaps[1])
            self.assertGreater(gaps[0], 0)
            from apurl.store import Store
            store = Store(Path(folder))
            store.save({'uid': '123', 'records': []}, '123')
            state = store.load_state('123')
            state['pending_manual_scan'] = {'frames': 1}
            store.save_state(state, '123')
            page.refresh()
            self.assertIn('无法定位的页面', page.stat.text())
            page.close()

    def test_locator_opens_current_account_folder(self):
        from apurl.gui import MainWindow
        from apurl.store import Store
        with tempfile.TemporaryDirectory() as folder:
            window = SimpleNamespace(data_dir=Path(folder), uid='123')
            store = Store(Path(folder))
            store.save({'uid': '123', 'records': []}, '123')
            with patch('apurl.gui.os.startfile', create=True) as start:
                MainWindow.open_dir(window)
            start.assert_called_once_with(str(Path(folder) / 'user' / '123'))

    def test_analysis_shows_withheld_notice_and_handles_non_object_archive(self):
        from apurl.analysis import AnalysisPage
        from apurl.store import Store
        from PySide6.QtWidgets import QLabel
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.save({'uid': '123', 'records': [dict(name='角色', stars=5, source='json',
                time='2026-11-27 12:22', pool_category='弦定观测')]}, '123')
            state = store.load_state('123')
            state['pools']['弦定观测']['pending_scan'] = {'pages': [4], 'reason': 'manual_rejected_page'}
            store.save_state(state, '123')
            window = SimpleNamespace(data_dir=Path(folder), uid='123', data=Mock(), _toast=Mock())
            page = AnalysisPage(window)
            notices = [label.text() for label in page.body.findChildren(QLabel)]
            self.assertTrue(any('尚未入库' in text and '弦定观测' in text for text in notices))
            store.records_path('123').write_text('[]', encoding='utf-8')
            page.refresh()
            self.assertTrue(page.stats['empty'])
            self.assertTrue(page.load_error)
            page.close()
