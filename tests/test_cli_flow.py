import tempfile
import unittest
import contextlib
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apurl.cli import cmd_capture, cmd_parse
from apurl.models import Page, Record
from apurl.store import Store
from apurl.session import UidRequiredError


def arguments(folder, uid='', dry_run=False):
    return SimpleNamespace(config='', data=folder, backend='auto', debug='', pages=None,
                           delay=None, window='', uid=uid, dry_run=dry_run, full_rescan=False,
                           pool=['弦定观测'])


class TestCliUsesSession(unittest.TestCase):
    def test_offline_parse_updates_archive_and_state_in_same_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.save({'uid': '123', 'records': []}, '123')
            row = Record('弦定观测', '2026-11-27 12:22', '测试五星', stars=5)
            args = SimpleNamespace(images=['sample.png'], backend='auto', page=1, pool='弦定观测',
                                   debug='', data=folder, uid='123', out='')
            with patch('apurl.cli._dic'), patch('apurl.cli._engine'), \
                 patch('apurl.cli.imread_unicode', return_value=object()), \
                 patch('apurl.parser.parse_page', return_value=(Page(1, [row]), {})), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cmd_parse(args), 0)
            doc, state = store.load('123'), store.load_state('123')
            self.assertEqual(len(doc['records']), 1)
            self.assertEqual(state['pools']['弦定观测']['count'], 1)
            self.assertEqual(state['last_import_source'], 'offline_ocr')
            self.assertEqual(doc['storage_revision'], state['storage_revision'])
            self.assertEqual(doc['storage_revision'], 2)

    def test_manual_uid_and_dry_run_share_session_without_saving(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch('apurl.cli.load_config', return_value={}), \
             patch('apurl.screen.close_capture'), \
             patch('apurl.session.Session') as session_type:
            session = session_type.return_value
            session.uid = '123'
            session.scan_reasons = {}
            session.full_scan_pools = set()
            self.assertEqual(cmd_capture(arguments(folder, '123', True)), 0)
            cfg = session_type.call_args.args[1]
            self.assertEqual(cfg['manual_uid'], '123')
            self.assertTrue(cfg['dry_run'])
            session.collect_auto.assert_called_once_with(['弦定观测'])
            session.finalize.assert_not_called()

    def test_uid_failure_has_no_finalize_or_archive_fallback(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch('apurl.cli.load_config', return_value={}), \
             patch('apurl.screen.close_capture'), \
             patch('apurl.session.Session') as session_type:
            session = session_type.return_value
            session.prepare.side_effect = UidRequiredError('UID 未识别')
            self.assertEqual(cmd_capture(arguments(folder)), 2)
            session.collect_auto.assert_not_called()
            session.finalize.assert_not_called()


if __name__ == '__main__':
    unittest.main()
