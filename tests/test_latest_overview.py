import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

from apurl.store import Store


class TestLatestOverview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_latest_up_and_standard_are_selected_from_separate_pool_groups(self):
        from apurl.analysis import AnalysisPage
        from PySide6.QtWidgets import QWidget, QLabel
        with tempfile.TemporaryDirectory() as folder:
            rows = [dict(pool_category=pool, time=f'2026-11-29 12:0{i}', name=name, stars=5, type='角色', source='json')
                    for i, (pool, name) in enumerate([
                        ('新手观测', '新手五星'), ('弦定观测', '限定角色'), ('角色常驻', '常驻角色'),
                        ('羁点观测', '限定灵子'), ('灵子常驻', '常驻灵子')])]
            root = Path(folder); Store(root).save({'uid': '123', 'records': rows}, '123')
            page = AnalysisPage(SimpleNamespace(data_dir=root, uid='123', data=Mock()))
            up = page.body.findChild(QWidget, 'latestUp')
            standard = page.body.findChild(QWidget, 'latestStandard')
            self.assertIn('限定灵子', [w.text() for w in up.findChildren(QLabel)])
            self.assertIn('常驻灵子', [w.text() for w in standard.findChildren(QLabel)])
            self.assertIn('羁点观测', up.toolTip())
            self.assertIn('灵子常驻', standard.toolTip())
            page.close()

    def test_missing_group_uses_placeholder_without_reusing_the_other_gold(self):
        from apurl.analysis import AnalysisPage
        from PySide6.QtWidgets import QWidget, QLabel
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Store(root).save({'uid': '123', 'records': [dict(pool_category='角色常驻', time='2026-11-29 12:00',
                name='常驻角色', stars=5, type='角色', source='json')]}, '123')
            page = AnalysisPage(SimpleNamespace(data_dir=root, uid='123', data=Mock()))
            up = page.body.findChild(QWidget, 'latestUp')
            texts = [w.text() for w in up.findChildren(QLabel)]
            self.assertIn('暂无记录', texts)
            self.assertNotIn('常驻角色', texts)
            page.close()


if __name__ == '__main__':
    unittest.main()
