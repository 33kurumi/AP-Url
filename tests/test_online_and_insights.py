import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from apurl.online_resources import publish_resources, update_resources, DEFAULT_MANIFEST_URL
from apurl.resources import resource_file
from apurl.report import build_stats
from apurl.store import Store


def public_source(root):
    root.mkdir()
    (root / 'mappings.json').write_text('{"items":{},"pools":{},"categories":{}}', encoding='utf-8')
    (root / 'avatars.json').write_text('{}', encoding='utf-8')
    (root / 'characters.local.json').write_text(json.dumps({'公开角色': {'stars': 5}}), encoding='utf-8')
    (root / 'records.123.json').write_text('{"uid":"private","records":[]}', encoding='utf-8')
    (root / 'banners.json').write_text(json.dumps({'roles': {'公开角色': {'classification': 'limited'}}, 'rules': [{'private': True}]}), encoding='utf-8')


class TestOnlineResources(unittest.TestCase):
    def test_publish_download_and_repeat_preserve_personal_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / 'source'; public_source(source)
            public = root / 'public'; manifest = publish_resources(source, public)
            target = root / 'target'; target.mkdir()
            personal = {}
            for name in ['records.456.json', 'state.456.json', 'banners.json', 'characters.local.json']:
                personal[name] = b'{"personal":true}'
                (target / name).write_bytes(personal[name])
            def fetch(url, limit):
                content = (public / url.rsplit('/', 1)[-1]).read_bytes()
                self.assertLessEqual(len(content), limit)
                return content
            result = update_resources(target, fetch=fetch)
            self.assertTrue(result['updated'])
            self.assertEqual(result['version'], manifest['version'])
            self.assertEqual(resource_file('characters.json', target).parent.parent.name, 'packs')
            self.assertFalse(update_resources(target, fetch=fetch)['updated'])
            for name, original in personal.items():
                self.assertEqual((target / name).read_bytes(), original)
            from apurl.banners import load_policy
            self.assertEqual(load_policy(target)['roles']['公开角色']['classification'], 'limited')

    def test_failure_does_not_activate_partial_download(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / 'source'; public_source(source)
            public = root / 'public'; publish_resources(source, public)
            target = root / 'target'
            update_resources(target, fetch=lambda url, limit: (public / url.rsplit('/', 1)[-1]).read_bytes())
            pointer = target / 'resources' / 'active.json'; before = pointer.read_bytes()
            manifest = json.loads((public / 'manifest.json').read_text('utf-8'))
            manifest['sha256'] = 'f' * 64
            def corrupt(url, limit):
                return json.dumps(manifest).encode() if url.endswith('manifest.json') else b'bad'
            with self.assertRaisesRegex(ValueError, '校验失败'):
                update_resources(target, fetch=corrupt)
            self.assertEqual(pointer.read_bytes(), before)

    def test_untrusted_urls_and_traversal_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            for url in ['http://raw.githubusercontent.com/a/manifest.json', 'https://evil.example/manifest.json']:
                with self.assertRaises(ValueError):
                    update_resources(folder, url, fetch=Mock())
            invalid = dict(schema='apurl-resource-update', schema_version=1, version='v1',
                           file='../resources.zip', sha256='a' * 64, size=30)
            fetch = Mock(return_value=json.dumps(invalid).encode())
            with self.assertRaisesRegex(ValueError, '文件名'):
                update_resources(folder, fetch=fetch)
            self.assertEqual(fetch.call_count, 1)

    def test_author_publishes_fresh_local_assets_after_downloading_a_pack(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / 'source'; public_source(source)
            public = root / 'public'; publish_resources(source, public)
            target = root / 'author'; target.mkdir()
            update_resources(target, fetch=lambda url, limit: (public / url.rsplit('/', 1)[-1]).read_bytes())
            # 作者已下载旧公共包，之后本地更新的头像仍必须进入下一版发布。
            (target / 'avatars').mkdir()
            (target / 'avatars' / 'fresh.png').write_bytes(b'fresh-icon')
            (target / 'avatars.json').write_text(json.dumps({'公开角色': {'file': 'avatars/fresh.png'}}), encoding='utf-8')
            release = publish_resources(target, root / 'new-public')
            import zipfile
            with zipfile.ZipFile(root / 'new-public' / release['file']) as zipped:
                self.assertEqual(zipped.read('avatars/fresh.png'), b'fresh-icon')

    def test_author_star_correction_is_published_to_metadata_too(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); source = root / 'source'; public_source(source)
            (source / 'banners.json').write_text(json.dumps({'roles': {'公开角色': {'stars': 4, 'classification': 'four'}}}), encoding='utf-8')
            public = root / 'public'; manifest = publish_resources(source, public)
            import zipfile
            with zipfile.ZipFile(public / manifest['file']) as zipped:
                data = json.loads(zipped.read('characters.json'))
                self.assertEqual(data['characters']['公开角色']['stars'], 4)
                self.assertEqual(data['defaults']['roles']['公开角色']['classification'], 'four')


class TestInsights(unittest.TestCase):
    def rows(self):
        rows = []
        for i, (day, stars, name) in enumerate([
                ('2026-11-26', 3, '三星'), ('2026-11-26', 5, '金一'),
                ('2026-11-28', 4, '四星'), ('2026-11-28', 5, '金二'),
                ('2026-11-29', 3, '三星')]):
            rows.append(dict(pool_category='弦定观测', time=f'{day} 12:0{i}', stars=stars, name=name, type='角色'))
        return rows

    def test_metrics_exclude_pending_and_activity_fills_blank_dates(self):
        stats = build_stats({'records': self.rows()})
        insights = stats['insights']
        self.assertEqual(insights['fastest'], 2)
        self.assertEqual(insights['longest'], 2)
        self.assertEqual(insights['four_interval'], 5)
        self.assertEqual(insights['close_golds'], 1)
        self.assertEqual(insights['common_four'], [('四星', 1)])
        self.assertEqual([d['pulls'] for d in insights['activity']], [2, 0, 2, 1])
        self.assertEqual([d['five'] for d in insights['activity']], [1, 0, 1, 0])
        self.assertEqual(stats['pools'][0]['current_pity'], 1)

    def test_no_gold_or_four_has_no_fake_metrics(self):
        stats = build_stats({'records': self.rows()[-1:]})
        self.assertIsNone(stats['insights']['fastest'])
        self.assertIsNone(stats['insights']['four_interval'])
        self.assertEqual(stats['insights']['close_golds'], 0)

    def test_activity_limit_and_no_cross_pool_double_gold(self):
        rows = self.rows()
        rows.append(dict(rows[-1], name='另一池五星', stars=5, pool_category='角色常驻'))
        rows.append(dict(rows[-1], time='2025-01-01 12:00', name='更早普通', stars=3))
        stats = build_stats({'records': rows})
        self.assertEqual(stats['insights']['close_golds'], 1)
        self.assertEqual(len(stats['insights']['activity']), 180)
        self.assertEqual(stats['insights']['activity'][-1]['date'], '2026-11-29')

    def test_avatar_lookup_uses_only_character_ids(self):
        from scripts import fetch_avatars
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mapping = {'items': {'1:101010': {'name': '涂山小玉'}, '9:10130': {'name': '皮肤'},
                                 '2:300000': {'name': '灵子'}}}
            (root / 'mappings.json').write_text(json.dumps(mapping), encoding='utf-8')
            with patch.object(fetch_avatars, 'DATA', root):
                self.assertEqual(fetch_avatars.load_items(), {'101010': '涂山小玉'})
            self.assertEqual(fetch_avatars.FILE_FMT.format('101010'), 'Tex_icon_hero_l_101010.png')

    def test_native_cards_and_table_order_with_empty_weapon_pool(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QLabel, QTableWidget
        from apurl.analysis import AnalysisPage
        from apurl.analysis_charts import DistributionChart, ActivityChart
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            Store(root).save({'uid': '123', 'records': self.rows()}, '123')
            page = AnalysisPage(SimpleNamespace(data_dir=root, uid='123', data=Mock()))
            page.resize(1000, 820); page.show(); app.processEvents()
            page._mode_changed(1); app.processEvents()
            texts = [w.text() for w in page.stack.currentWidget().findChildren(QLabel)]
            for category in ['弦定观测', '羁点观测', '新手观测', '角色常驻', '灵子常驻']:
                self.assertIn(category, texts)
            self.assertIn('垫1', texts)
            page._mode_changed(2); app.processEvents()
            table = page.body.findChild(QTableWidget, 'poolStatistics')
            self.assertEqual([table.item(i, 0).text() for i in range(table.rowCount())],
                             ['弦定观测', '羁点观测', '角色常驻', '灵子常驻'])
            self.assertEqual(len(page.body.findChildren(DistributionChart)), 1)
            self.assertEqual(len(page.body.findChildren(ActivityChart)), 1)
            page.grab()  # 图表的绘制路径也必须可执行。
            page.close()


if __name__ == '__main__':
    unittest.main()
