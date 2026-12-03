import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apurl.audit import inspect_history, apply_fixes, file_digest
from apurl.models import Record
from apurl.store import Store
from apurl.resources import export_resource_pack, import_resource_pack, resource_file
from apurl.runlog import export_logs, format_line

POOL = '弦定观测'


class TestBackupsAndAudit(unittest.TestCase):
    def test_every_save_backs_up_previous_records_and_state(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            old = {'uid': '123', 'records': [Record(POOL, '2026-11-29 12:00', '魂引', stars=3).to_dict()]}
            store.save(old, '123')
            saved_old = dict(store.load('123'))
            store.save_state({'uid': '123', 'pools': {}, 'marker': 'old-state'}, '123')
            store.save({'uid': '123', 'records': []}, '123')
            self.assertEqual(json.loads(store.last_backup.read_text('utf-8')), saved_old)
            state_backup = store.last_backup.with_name(store.last_backup.name.replace('records', 'state', 1))
            self.assertEqual(json.loads(state_backup.read_text('utf-8'))['marker'], 'old-state')

    def test_backup_failure_prevents_replace(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder)); store.save({'records': []})
            before = store.records_path().read_bytes()
            with patch.object(store, 'backup', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    store.save({'records': [{'name': 'new'}]})
            self.assertEqual(store.records_path().read_bytes(), before)
            self.assertFalse(store.records_path().with_suffix('.json.tmp').exists())

    def test_typo_and_strong_duplicate_are_suggestions(self):
        with tempfile.TemporaryDirectory() as folder:
            row = Record(POOL, '2026-11-29 12:00', '夜鸡图腾', type='灵子', stars=3, page=2, row=1).to_dict()
            findings = inspect_history({'records': [row, row.copy()]}, Path(folder))
            self.assertTrue(any(f.changes.get('name') == '夜鸮图腾' for f in findings))
            self.assertEqual(sum(f.delete for f in findings), 1)

    def test_same_minute_real_draws_at_different_rows_are_not_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'records.999.json').write_text('{"records":null}', encoding='utf-8')
            rows = [Record(POOL, '2026-11-29 12:00', '岚境之灵', stars=3, page=1, row=n).to_dict() for n in (1, 2)]
            self.assertFalse(any(f.delete for f in inspect_history({'records': rows}, folder)))

    def test_confirmed_fixes_keep_backup_and_reject_stale_preview(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.save({'records': [Record(POOL, '2026-11-29 12:00', '夜鸡图腾', stars=3).to_dict()]})
            digest = file_digest(store, '')
            findings = inspect_history(store.load(), folder)
            apply_fixes(store, '', findings, digest)
            self.assertEqual(store.load()['records'][0]['name'], '夜鸮图腾')
            self.assertEqual(json.loads(store.last_backup.read_text('utf-8'))['records'][0]['name'], '夜鸡图腾')
            with self.assertRaises(ValueError):
                apply_fixes(store, '', findings, digest)


class TestPublicResources(unittest.TestCase):
    def source(self, root):
        (root / 'avatars').mkdir()
        (root / 'avatars' / 'demo.png').write_bytes(b'public-image')
        (root / 'avatars.json').write_text(json.dumps({'公开角色': {'file': 'avatars/demo.png'}}), encoding='utf-8')
        (root / 'characters.local.json').write_text(json.dumps({'公开角色': {'stars': 5}}), encoding='utf-8')
        (root / 'records.123.json').write_text(json.dumps({'uid': 'private-UID', 'records': [{'name': 'private-record', 'type': '角色', 'stars': 5}]}), encoding='utf-8')
        (root / 'banners.json').write_text('{"private-rule":true}', encoding='utf-8')

    def test_public_pack_contains_no_personal_history_and_import_preserves_it(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / 'source'; target = root / 'target'
            source.mkdir(); target.mkdir(); self.source(source)
            archive = root / 'public.zip'
            info = export_resource_pack(source, archive)
            self.assertEqual(info['images'], 1)
            with zipfile.ZipFile(archive) as zipped:
                blob = b'\n'.join(zipped.read(name) for name in zipped.namelist())
                self.assertNotIn(b'private-UID', blob)
                self.assertNotIn(b'private-record', blob)
                self.assertNotIn(b'private-rule', blob)
            existing = target / 'records.999.json'; existing.write_text('keep personal')
            import_resource_pack(target, archive)
            self.assertEqual(existing.read_text(), 'keep personal')
            self.assertEqual(resource_file('avatars.json', target).parent.name,
                             json.loads((target / 'resources' / 'active.json').read_text())['pack'])

    def test_invalid_paths_and_checksum_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, content, checksum in [('records.json', b'private', hashlib.sha256(b'private').hexdigest()),
                                             ('avatars/x.png', b'image', 'bad-hash')]:
                archive = root / 'bad.zip'
                manifest = {'schema': 'apurl-public-resources', 'schema_version': 1, 'files': {name: checksum}}
                with zipfile.ZipFile(archive, 'w') as zipped:
                    zipped.writestr('manifest.json', json.dumps(manifest)); zipped.writestr(name, content)
                with self.assertRaises(ValueError):
                    import_resource_pack(root / 'target', archive)
                self.assertFalse((root / 'target' / 'resources' / 'active.json').exists())

    def test_author_defaults_do_not_override_user_classification(self):
        from apurl.banners import load_policy
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / 'source'; target = root / 'target'
            source.mkdir(); target.mkdir(); self.source(source)
            (source / 'banners.json').write_text(json.dumps({'roles': {'公开角色': {'stars': 5, 'classification': 'limited'}}}), encoding='utf-8')
            (target / 'banners.json').write_text(json.dumps({'roles': {'公开角色': {'stars': 5, 'classification': 'standard'}}}), encoding='utf-8')
            archive = root / 'public.zip'; export_resource_pack(source, archive); import_resource_pack(target, archive)
            self.assertEqual(load_policy(target)['roles']['公开角色']['classification'], 'standard')
            (target / 'banners.json').unlink()
            self.assertEqual(load_policy(target)['roles']['公开角色']['classification'], 'limited')


class TestDiagnosticLogs(unittest.TestCase):
    def test_timestamped_log_counts_still_work(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root / 'debug').mkdir()
            text = format_line('读到 UID 123') + '\n' + format_line('  弦定观测：共采集 74 行，停止原因 last_page（已到最后一页）')
            (root / 'debug' / 'session-1.log').write_text(text, encoding='utf-8')
            self.assertEqual(Store(root).latest_scan_counts('123'), {POOL: 74})
            bundle = root / 'logs.zip'; export_logs(root, bundle)
            with zipfile.ZipFile(bundle) as zipped:
                self.assertIn('environment.json', zipped.namelist())
                self.assertIn('session-1.log', zipped.namelist())


class TestUiRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QFontDatabase, QFont
        cls.app = QApplication.instance() or QApplication([])
        if os.name == 'nt':
            QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc')
            cls.app.setFont(QFont('Microsoft YaHei', 10))

    def test_four_star_detail_switch_does_not_replace_header_or_keep_inactive_pages(self):
        from apurl.analysis import AnalysisPage
        from PySide6.QtWidgets import QLabel
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            rows = [Record(POOL, '2026-11-29 12:00', '五星', stars=5, type='角色', row=1).to_dict()]
            rows += [Record(POOL, '2026-11-29 12:00', '很长的四星角色名字', stars=4, type='角色', row=i+2).to_dict() for i in range(8)]
            store.save({'uid': '123', 'records': rows}, '123')
            page = AnalysisPage(SimpleNamespace(data_dir=Path(folder), uid='123', data=Mock()))
            page.resize(950, 800); page.show(); self.app.processEvents()
            header = page.accounts
            for mode in (2, 0, 1, 2, 0):
                page._mode_changed(mode)
                page._detail_changed(2)
                self.app.processEvents()
                self.assertIs(page.accounts, header)
                self.assertEqual(page.stack.currentIndex(), mode)
                self.assertEqual(sum(page.stack.widget(i).layout() is not None for i in range(3)), 1)
            texts = [item.text() for item in page.body.findChildren(QLabel)]
            self.assertNotIn('累计抽数', texts)
            self.assertTrue(any('抽/金' == t for t in texts))
            self.assertFalse(any('github.com' in t for t in texts))
            page.close()

    def test_dialog_title_is_dark_custom_frame(self):
        from apurl.dialogs import CharacterDialog
        from PySide6.QtCore import Qt
        with tempfile.TemporaryDirectory() as folder:
            dialog = CharacterDialog(folder); dialog.show(); self.app.processEvents()
            self.assertTrue(dialog.windowFlags() & Qt.FramelessWindowHint)
            self.assertIsNotNone(dialog.title_bar)
            dialog.close()

    def test_spin_values_fit_available_text_area(self):
        from apurl.gui import MainWindow
        with tempfile.TemporaryDirectory() as folder:
            window = MainWindow(Path(folder), {}); window._timer.stop()
            window.show(); window.switchTo(window.home); self.app.processEvents()
            for spin, value in [(window.home.spin_grab, .08), (window.home.spin_grab, 2.0), (window.home.spin_page, 5.0)]:
                spin.setValue(value)
                self.app.processEvents()
                self.assertGreaterEqual(spin.lineEdit().width(), spin.fontMetrics().horizontalAdvance(spin.text()))
            window.close()


if __name__ == '__main__':
    unittest.main()
