import json
import copy
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from apurl.store import StateCorruptError, Store, StoreConflictError


class TestStoreTransactions(unittest.TestCase):
    def pair(self, root):
        store = Store(Path(root))
        store.save_pair({'uid': '123', 'records': [{'name': 'old', 'pool_category': '弦定观测'}]},
                        {'uid': '123', 'pools': {}}, '123')
        return store, store.load('123'), store.load_state('123')

    def test_external_write_after_backup_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            store, doc, state = self.pair(folder)
            backup = store.backup
            def external_write(uid):
                path = backup(uid)
                changed = copy.deepcopy(doc)
                changed['records'].append({'name': 'external'})
                store.records_path(uid).write_text(json.dumps(changed), encoding='utf-8')
                return path
            with patch.object(store, 'backup', side_effect=external_write):
                with self.assertRaises(StateCorruptError):
                    store.save_pair(doc, state, '123')
            self.assertIn('external', store.records_path('123').read_text('utf-8'))
            self.assertTrue((Path(folder) / '.transactions').exists())

    def test_another_store_in_same_thread_does_not_remove_live_transaction(self):
        with tempfile.TemporaryDirectory() as folder:
            store, doc, state = self.pair(folder)
            backup = store.backup
            def nested_reader(uid):
                path = backup(uid)
                other = Store(Path(folder))
                self.assertEqual(other.load(uid)['storage_revision'], 1)
                return path
            with patch.object(store, 'backup', side_effect=nested_reader):
                store.save_pair(doc, state, '123')
            self.assertEqual(store.load_state('123')['storage_revision'], 2)

    def test_reader_waits_for_active_writer_and_sees_complete_new_pair(self):
        with tempfile.TemporaryDirectory() as folder:
            store, doc, state = self.pair(folder)
            ready, resume, done = threading.Event(), threading.Event(), threading.Event()
            errors, observed = [], []
            backup = store.backup
            def pause_backup(uid):
                path = backup(uid)
                ready.set()
                if not resume.wait(3):
                    raise TimeoutError('test writer not resumed')
                return path
            def write():
                try:
                    with patch.object(store, 'backup', side_effect=pause_backup):
                        store.save_pair(doc, state, '123')
                except Exception as exc:
                    errors.append(exc)
            def read():
                try:
                    observed.append(Store(Path(folder)).load_state('123')['storage_revision'])
                except Exception as exc:
                    errors.append(exc)
                finally:
                    done.set()
            writer = threading.Thread(target=write)
            reader = threading.Thread(target=read)
            writer.start()
            try:
                self.assertTrue(ready.wait(3))
                reader.start()
                self.assertFalse(done.wait(.1))
            finally:
                resume.set()
                writer.join(4)
                if reader.ident is not None:
                    reader.join(4)
            self.assertFalse(errors)
            self.assertEqual(observed, [2])

    def test_directory_lock_excludes_another_process(self):
        from apurl.storage_lock import directory_lock
        with tempfile.TemporaryDirectory() as folder:
            script = '''
import sys
from pathlib import Path
from apurl.storage_lock import directory_lock, StorageBusyError
try:
    with directory_lock(Path(sys.argv[1]), timeout=.15):
        print('acquired')
except StorageBusyError:
    print('busy')
'''
            with directory_lock(Path(folder)):
                result = subprocess.run([sys.executable, '-c', script, folder], capture_output=True,
                                        text=True, timeout=10, cwd=Path(__file__).resolve().parents[1],
                                        env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'busy')

    def test_stale_in_memory_document_cannot_replace_newer_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            store, stale, state = self.pair(folder)
            other = Store(Path(folder))
            newer = other.load('123')
            newer['records'].append({'name': 'newer'})
            other.save(newer, '123')
            with self.assertRaises(StoreConflictError):
                store.save_pair(stale, state, '123')
            self.assertEqual(store.load('123')['records'][-1]['name'], 'newer')

    def test_explicit_restore_works_with_corrupt_or_missing_current_files(self):
        for target in ('records', 'state', 'revision', 'missing_records', 'missing_state'):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as folder:
                store, good_doc, good_state = self.pair(folder)
                path = store.records_path('123') if 'records' in target else store.state_path('123')
                if target.startswith('missing_'):
                    path.unlink()
                elif target == 'revision':
                    broken = dict(good_state, storage_revision=99)
                    path.write_text(json.dumps(broken), encoding='utf-8')
                else:
                    path.write_text('{broken', encoding='utf-8')
                old_bytes = path.read_bytes() if path.exists() else None
                store.restore_pair(good_doc, good_state, '123', expected_hashes=store.file_hashes('123'))
                loaded = store.load('123')
                self.assertEqual(loaded['records'], good_doc['records'])
                self.assertGreater(loaded['storage_revision'], good_doc['storage_revision'])
                self.assertEqual(loaded['storage_revision'], store.load_state('123')['storage_revision'])
                if old_bytes is not None:
                    self.assertIn(old_bytes, [p.read_bytes() for p in store.backups_dir('123').glob('*.json')])

    def test_restore_refuses_incomplete_backup_or_changed_preview(self):
        with tempfile.TemporaryDirectory() as folder:
            store, doc, state = self.pair(folder)
            token = store.file_hashes('123')
            with self.assertRaises(StateCorruptError):
                store.restore_pair(doc, None, '123')
            with self.assertRaises(StateCorruptError):
                store.restore_pair(doc, dict(state, storage_revision=9), '123')
            store.state_path('123').write_text('{changed', encoding='utf-8')
            with self.assertRaises(StoreConflictError):
                store.restore_pair(doc, state, '123', expected_hashes=token)
            self.assertEqual(store.state_path('123').read_text('utf-8'), '{changed')

    def test_restore_dialog_uses_valid_backup_without_loading_corrupt_state(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from apurl.audit_dialog import AuditDialog
        from apurl.audit import file_digest
        with tempfile.TemporaryDirectory() as folder:
            store, doc, state = self.pair(folder)
            store.state_path('123').write_text('{broken', encoding='utf-8')
            dialog = SimpleNamespace(store=store, uid='123', pending_restore=doc,
                                     pending_restore_state=state, restore_hashes=store.file_hashes('123'),
                                     digest=file_digest(store, '123'), accept=Mock(), status=Mock(), changed=False)
            AuditDialog.apply(dialog)
            dialog.accept.assert_called_once()
            self.assertTrue(dialog.changed)
            self.assertEqual(store.load_state('123')['storage_revision'], 2)

    def test_records_only_compatibility_save_updates_count_and_pair_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            store, doc, state = self.pair(folder)
            doc['records'].append({'name': 'new', 'pool_category': '弦定观测'})
            store.save(doc, '123')
            self.assertEqual(store.load('123')['storage_revision'], 2)
            state = store.load_state('123')
            self.assertEqual(state['storage_revision'], 2)
            self.assertEqual(state['pools']['弦定观测']['count'], 2)
            self.assertNotIn('_storage_token', store.records_path('123').read_text('utf-8'))

    def test_new_revision_requires_matching_state_but_legacy_pair_remains_readable(self):
        with tempfile.TemporaryDirectory() as folder:
            store, doc, state = self.pair(folder)
            store.state_path('123').unlink()
            with self.assertRaises(StateCorruptError):
                store.load_state('123')
            state.pop('storage_revision')
            store.state_path('123').write_text(json.dumps(state), encoding='utf-8')
            with self.assertRaises(StateCorruptError):
                store.load_state('123')
            doc.pop('storage_revision')
            store.records_path('123').write_text(json.dumps(doc), encoding='utf-8')
            self.assertEqual(store.load_state('123')['uid'], '123')

    def test_pair_save_uses_matching_revisions(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.save_pair({'uid': '123', 'records': [{'name': '一'}]},
                            {'uid': '123', 'pools': {'弦定观测': {'count': 1}}}, '123')
            doc, state = store.load('123'), store.load_state('123')
            self.assertEqual(doc['storage_revision'], 1)
            self.assertEqual(state['storage_revision'], 1)
            store.save_pair({'uid': '123', 'records': [{'name': '二'}]}, state, '123')
            self.assertEqual(store.load('123')['storage_revision'], 2)
            self.assertEqual(store.load_state('123')['storage_revision'], 2)

    def _crash_during_pair_save(self, root, fail_on):
        store = Store(root)
        original_replace = Path.replace
        def replace(source, target):
            if (source.parent.parent == root / '.transactions' and source.name == fail_on
                    and Path(target).parent == store.records_path('123').parent):
                raise OSError(f'simulated crash before {fail_on} replacement')
            return original_replace(source, target)
        # 禁止本次调用内自动恢复，模拟进程已经消失；新 Store 再执行启动恢复。
        with patch.object(store, 'recover_pending', return_value=None), \
             patch.object(Path, 'replace', replace):
            with self.assertRaises(OSError):
                store.save_pair({'uid': '123', 'records': [{'name': 'new'}]},
                                {'uid': '123', 'pools': {}, 'marker': 'new'}, '123')

    def test_crash_after_records_replacement_recovers_complete_new_pair(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = Store(root)
            store.save_pair({'uid': '123', 'records': [{'name': 'old'}]},
                            {'uid': '123', 'pools': {}, 'marker': 'old'}, '123')
            self._crash_during_pair_save(root, 'state.json')
            self.assertTrue((root / '.transactions').exists())
            recovered = Store(root)
            self.assertEqual(recovered.load('123')['records'][0]['name'], 'new')
            self.assertEqual(recovered.load_state('123')['marker'], 'new')
            self.assertEqual(recovered.load('123')['storage_revision'],
                             recovered.load_state('123')['storage_revision'])
            self.assertIn('成对恢复', recovered.last_recovery)
            self.assertFalse((root / '.transactions').exists())

    def test_crash_before_records_replacement_keeps_complete_old_pair(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = Store(root)
            store.save_pair({'uid': '123', 'records': [{'name': 'old'}]},
                            {'uid': '123', 'pools': {}, 'marker': 'old'}, '123')
            self._crash_during_pair_save(root, 'records.json')
            recovered = Store(root)
            self.assertEqual(recovered.load('123')['records'][0]['name'], 'old')
            self.assertEqual(recovered.load_state('123')['marker'], 'old')
            self.assertFalse((root / '.transactions').exists())

    def test_existing_store_recovers_another_interrupted_writer_before_reading(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store, _, _ = self.pair(root)
            self._crash_during_pair_save(root, 'state.json')
            self.assertTrue((root / '.transactions').exists())
            self.assertEqual(store.load_state('123')['marker'], 'new')
            self.assertEqual(store.load('123')['records'][0]['name'], 'new')
            self.assertFalse((root / '.transactions').exists())

    def test_corrupt_state_is_not_silently_reset(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.save_pair({'uid': '123', 'records': []}, {'uid': '123', 'pools': {}}, '123')
            store.state_path('123').write_text('{broken', encoding='utf-8')
            with self.assertRaises(StateCorruptError):
                store.load_state('123')
            self.assertEqual(store.state_path('123').read_text(encoding='utf-8'), '{broken')

    def test_external_change_during_recovery_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = Store(root)
            store.save_pair({'uid': '123', 'records': [{'name': 'old'}]},
                            {'uid': '123', 'pools': {}, 'marker': 'old'}, '123')
            self._crash_during_pair_save(root, 'state.json')
            store.records_path('123').write_text('{"uid":"123","records":[{"name":"external"}]}', encoding='utf-8')
            with self.assertRaises(StateCorruptError):
                Store(root)
            self.assertIn('external', store.records_path('123').read_text(encoding='utf-8'))
            self.assertTrue((root / '.transactions').exists())


if __name__ == '__main__':
    unittest.main()
