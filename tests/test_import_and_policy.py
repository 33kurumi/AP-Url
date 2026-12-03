import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apurl.importer import EXAMPLE, preview_import, commit_import
from apurl.store import Store
from apurl.models import Record
from apurl.banners import classify_event
from apurl.report import build_stats

POOL = '弦定观测'


class TestJsonImport(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name))

    def test_example_preview_and_idempotent_commit(self):
        preview = preview_import(json.loads(EXAMPLE), self.store)
        self.assertEqual(preview.result['new'], 2)
        self.assertFalse(self.store.records_path(preview.uid).exists())
        self.assertFalse(self.store.state_path(preview.uid).exists())
        result = commit_import(preview, self.store)
        self.assertEqual(result['new'], 2)
        self.assertEqual(commit_import(preview, self.store)['new'], 0)
        self.assertTrue(list(self.store.backups_dir(preview.uid).glob('*.json')))

    def test_chinese_grouped_fields_and_quantity(self):
        data = {'UID': '321', '弦定观测': [dict(名称='涂山小玉(5星)', 时间='2026/11/28 02:48', 数量=2)]}
        preview = preview_import(data, self.store)
        self.assertEqual(preview.uid, '321')
        self.assertEqual(len(preview.rows), 2)
        self.assertEqual(preview.rows[0].stars, 5)
        self.assertEqual(preview.rows[0].time, '2026-11-28 02:48')

    def test_nested_list_case_aliases_and_row_uid(self):
        row = dict(UID='123', ItemName='魂引', Timestamp='2026-11-28T02:48:00+08:00', RankType='R', GachaType='2')
        preview = preview_import({'data': {'list': [row]}}, self.store)
        self.assertEqual(preview.uid, '123')
        self.assertEqual(preview.rows[0].pool_category, '羁点观测')

    def test_uid_mismatch_and_path_traversal_rejected(self):
        for target in ['987', '../escape']:
            with self.assertRaises(ValueError):
                preview_import(json.loads(EXAMPLE), self.store, target)

    def test_invalid_row_is_reported(self):
        data = json.loads(EXAMPLE)
        data['records'].append(dict(name='坏记录', time='not a date', stars=5, pool_category=POOL))
        preview = preview_import(data, self.store)
        self.assertEqual(len(preview.rows), 2)
        self.assertEqual(len(preview.errors), 1)
        self.assertIn('第 3 条', preview.errors[0])

    def test_unknown_category_requires_explicit_mapping(self):
        data = [dict(name='魂引', stars=3, time='2026-11-28 02:48')]
        self.assertEqual(len(preview_import(data, self.store).errors), 1)
        self.assertEqual(len(preview_import(data, self.store, default_category=POOL).rows), 1)


class TestCompleteReconciliation(unittest.TestCase):
    def test_log_counts_are_scoped_to_account(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            log = Path(folder) / 'debug'
            log.mkdir()
            (log / 'session-1.log').write_text('读到 UID 123\n  弦定观测：共采集 74 行，停止原因 last_page（已到最后一页）\n', encoding='utf-8')
            (log / 'session-2.log').write_text('读到 UID 123\n  弦定观测：共采集 40 行，停止原因 last_page\n', encoding='utf-8')
            self.assertEqual(store.latest_scan_counts('123'), {POOL: 74})
            self.assertEqual(store.latest_scan_counts('456'), {})

    def test_complete_scan_removes_stale_ocr_alias(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            old = [Record(POOL, '2026-11-27 22:17', name, stars=3).to_dict() for name in ['夜鸡图腾', '夜号图腾']]
            new = [Record(POOL, '2026-11-27 22:17', '夜鸮图腾', stars=3)]
            result = store.apply({'records': old}, {POOL: new}, full_scan_pools={POOL})
            self.assertEqual(len(result['doc']['records']), 1)
            self.assertEqual(result['doc']['records'][0]['name'], '夜鸮图腾')

    def test_real_identical_draws_and_json_history_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder))
            manual = Record(POOL, '2026-11-27 22:17', '手动新增', stars=5, source='json').to_dict()
            older = Record(POOL, '2025-01-01 00:00', '旧历史', stars=3).to_dict()
            new = [Record(POOL, '2026-11-27 22:17', '岚境之灵', stars=3) for _ in range(2)]
            result = store.apply({'records': [manual, older]}, {POOL: new}, full_scan_pools={POOL})
            names = [r['name'] for r in result['doc']['records']]
            self.assertEqual(names.count('岚境之灵'), 2)
            self.assertIn('旧历史', names)
            self.assertIn('手动新增', names)


class TestRolePolicy(unittest.TestCase):
    def test_wiki_metadata_does_not_automatically_change_policy(self):
        from apurl.characters import sync_wiki, catalog
        from apurl.banners import load_policy
        responses = [{'query': {'categorymembers': [{'title': '源千代'}]}},
                     {'query': {'pages': {'1': {'title': '源千代', 'revisions': [{'slots': {'main': {'*': '|稀有度=5星\n|角色类型=限定\n|实装日期=2026年12月17日'}}}]}}}}]
        with tempfile.TemporaryDirectory() as folder, patch('apurl.characters.wiki_request', side_effect=responses):
            self.assertEqual(sync_wiki(folder), 1)
            item = catalog(folder)['源千代']
            self.assertEqual(item['stars'], 5)
            self.assertEqual(item['suggested_classification'], 'limited')
            self.assertEqual(item['release_date'], '2026-12-17')
            self.assertEqual(load_policy(folder).get('roles', {}), {})

    def test_standard_pool_does_not_count_as_losing_up(self):
        result = classify_event('法兰塔', '角色常驻', '', '2026-11-29 00:00', {}, {'涂山小玉'})
        self.assertEqual(result, ('standard', False, False))

    def test_standard_since_keeps_historical_classification(self):
        policy = {'roles': {'源千代': dict(classification='limited', standard_since='2027-01-01')}}
        self.assertEqual(classify_event('源千代', POOL, '', '2026-12-01', policy, set())[0], 'limited')
        self.assertEqual(classify_event('源千代', POOL, '', '2027-01-01', policy, set())[0], 'standard')
        policy['roles']['源千代']['classification'] = 'standard'
        self.assertEqual(classify_event('源千代', POOL, '', '2026-12-01', policy, set())[0], 'limited')

    def test_up_rule_does_not_apply_outside_its_dates(self):
        policy = {'rules': [dict(category=POOL, start='2026-12-01', end='2026-12-31', up=['源千代'])]}
        self.assertEqual(classify_event('源千代', POOL, '', '2026-11-29', policy, {'源千代'})[1:], (False, False))
        self.assertEqual(classify_event('源千代', POOL, '', '2026-12-05', policy, set())[1:], (True, False))

    def test_four_star_characters_are_counted_per_cycle(self):
        data = {'records': [dict(name='五星', stars=5, pool_category=POOL, time='2026-11-29 12:00', row=1, type='角色'),
                            dict(name='枫糖', stars=4, pool_category=POOL, time='2026-11-29 12:00', row=2, type='角色')]}
        self.assertEqual(build_stats(data)['fives'][0]['four_characters'], {'枫糖': 1})


class TestDialogsAndScrolling(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_import_dialog_requires_preview_and_invalidates_after_edit(self):
        from apurl.dialogs import JsonImportDialog
        with tempfile.TemporaryDirectory() as folder:
            dialog = JsonImportDialog(folder, '')
            self.assertFalse(dialog.confirm.isEnabled())
            dialog.input.setPlainText(EXAMPLE)
            dialog._preview()
            self.assertTrue(dialog.confirm.isEnabled())
            dialog.input.setPlainText('{}')
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertIsNone(dialog.preview)
            dialog.close()

    def test_wheel_does_not_switch_pool(self):
        from apurl.analysis import ScrollTabBar
        bar = ScrollTabBar()
        bar.addTab('A'); bar.addTab('B')
        event = Mock()
        bar.wheelEvent(event)
        event.ignore.assert_called_once()
        self.assertEqual(bar.currentIndex(), 0)

    def test_character_manual_add_and_policy_save(self):
        from apurl.dialogs import CharacterDialog
        from apurl.banners import load_policy
        with tempfile.TemporaryDirectory() as folder:
            dialog = CharacterDialog(folder)
            dialog.new_name.setText('新角色')
            dialog._add()
            self.assertIn('新角色', dialog.entries)
            dialog._save()
            self.assertIn('新角色', load_policy(folder)['roles'])
            self.assertTrue((Path(folder) / 'settings' / 'characters.local.json').exists())


if __name__ == '__main__':
    unittest.main()
