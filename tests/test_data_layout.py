import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from apurl.store import StateCorruptError, Store


class TestDataLayout(unittest.TestCase):
    def legacy(self, root, uid='123'):
        suffix = f'.{uid}' if uid else ''
        doc = json.dumps({'uid': uid, 'storage_revision': 7, 'records': [
            {'name': '五星', 'stars': 5, 'draw_index': 74, 'pool_category': '弦定观测'}]}, ensure_ascii=False).encode()
        state = json.dumps({'uid': uid, 'storage_revision': 7, 'pools': {}}).encode()
        (root / f'records{suffix}.json').write_bytes(doc)
        (root / f'state{suffix}.json').write_bytes(state)
        return doc, state

    def test_multiple_accounts_and_backups_migrate_without_changing_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            expected = {uid: self.legacy(root, uid) for uid in ('123', '456', '')}
            backups = root / 'backups'
            backups.mkdir()
            for kind, content in zip(('records', 'state'), expected['123']):
                (backups / f'{kind}.123-20261203-010203-000000.json').write_bytes(content)
            (root / 'mappings.json').write_text('{}', encoding='utf-8')
            (root / 'ui_preferences.json').write_text('{"zoom":0.8}', encoding='utf-8')
            store = Store(root)
            for uid, (doc, state) in expected.items():
                self.assertEqual(store.records_path(uid).read_bytes(), doc)
                self.assertEqual(store.state_path(uid).read_bytes(), state)
                self.assertEqual(store.load_state(uid)['storage_revision'], 7)
            self.assertEqual(set(store.available_uids()), {'123', '456'})
            self.assertEqual(store.records_path('123'), root / 'user' / '123' / 'records.json')
            self.assertEqual((store.backups_dir('123') / 'records-20261203-010203-000000.json').read_bytes(), expected['123'][0])
            self.assertFalse(list(root.glob('records*.json')))
            self.assertFalse(list(root.glob('state*.json')))
            self.assertTrue((root / 'templates' / 'mappings.json').exists())
            self.assertTrue((root / 'settings' / 'ui_preferences.json').exists())
            Store(root)  # 重复启动不能重复迁移或改写档案。
            self.assertEqual(store.records_path('123').read_bytes(), expected['123'][0])

    def test_restart_finishes_interrupted_old_file_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            expected = self.legacy(root)
            unlink = Path.unlink
            def interrupt(path, *args, **kwargs):
                if path == root / 'records.123.json':
                    raise OSError('simulated interruption')
                return unlink(path, *args, **kwargs)
            with patch.object(Path, 'unlink', interrupt), self.assertRaises(StateCorruptError):
                Store(root)
            self.assertTrue((root / 'records.123.json').exists())
            store = Store(root)
            self.assertEqual(store.records_path('123').read_bytes(), expected[0])
            self.assertEqual(store.state_path('123').read_bytes(), expected[1])
            self.assertFalse((root / 'records.123.json').exists())
            self.assertFalse((root / 'user' / '123' / '.migration.json').exists())

    def test_restart_publishes_prepared_directory_after_interruption(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            expected = self.legacy(root)
            replace = Path.replace
            def interrupt(path, target):
                if path.name.startswith('.migrating-'):
                    raise OSError('simulated interruption before publish')
                return replace(path, target)
            with patch.object(Path, 'replace', interrupt), self.assertRaises(StateCorruptError):
                Store(root)
            self.assertEqual((root / 'records.123.json').read_bytes(), expected[0])
            store = Store(root)
            self.assertEqual(store.records_path('123').read_bytes(), expected[0])
            self.assertEqual(store.state_path('123').read_bytes(), expected[1])
            self.assertFalse(list((root / 'user').glob('.migrating-*')))

    def test_conflicting_new_and_legacy_records_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            expected = self.legacy(root)
            target = root / 'user' / '123' / 'records.json'
            target.parent.mkdir(parents=True)
            target.write_bytes(b'newer external content')
            with self.assertRaises(StateCorruptError):
                Store(root)
            self.assertEqual((root / 'records.123.json').read_bytes(), expected[0])
            self.assertEqual(target.read_bytes(), b'newer external content')

    def test_legacy_pending_transaction_is_recovered_before_layout_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old_doc, old_state = self.legacy(root)
            new_doc = old_doc.replace(b'"storage_revision": 7', b'"storage_revision": 8')
            new_state = old_state.replace(b'"storage_revision": 7', b'"storage_revision": 8')
            pending = root / '.transactions' / 'legacy'
            pending.mkdir(parents=True)
            (root / 'records.123.json').write_bytes(new_doc)
            (pending / 'state.json').write_bytes(new_state)
            h = lambda data: hashlib.sha256(data).hexdigest()
            meta = {'schema': 'apurl-store-transaction', 'version': 1, 'uid': '123', 'include_state': True,
                    'old': {'records': h(old_doc), 'state': h(old_state)},
                    'new': {'records': h(new_doc), 'state': h(new_state)}}
            (pending / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
            store = Store(root)
            self.assertEqual(store.records_path('123').read_bytes(), new_doc)
            self.assertEqual(store.load_state('123')['storage_revision'], 8)
            self.assertFalse((root / '.transactions').exists())

    def test_changed_source_during_migration_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.legacy(root)
            writer = Store._write_bytes
            def modify_after_staging(path, raw):
                writer(path, raw)
                if path.name == '.migration.json':
                    (root / 'records.123.json').write_bytes(b'external new content')
            with patch.object(Store, '_write_bytes', side_effect=modify_after_staging), self.assertRaises(StateCorruptError):
                Store(root)
            self.assertEqual((root / 'records.123.json').read_bytes(), b'external new content')
            self.assertFalse((root / 'user' / '123' / 'records.json').exists())

    def test_account_with_only_backups_remains_selectable_for_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            doc, state = self.legacy(root)
            store = Store(root)
            store.records_path('123').unlink()
            store.state_path('123').unlink()
            self.assertIn('123', store.available_uids())
            store.restore_pair(json.loads(doc), json.loads(state), '123')
            self.assertEqual(store.load('123')['records'], json.loads(doc)['records'])
