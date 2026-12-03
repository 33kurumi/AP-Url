"""Frozen startup, elevation and an isolated, non-capturing bundle diagnostic."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback


def request_elevation(arguments):
    """Return None if already elevated, otherwise the relaunch result code."""
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return None
    if ctypes.windll.shell32.IsUserAnAdmin():
        return None
    shell = ctypes.windll.shell32.ShellExecuteW
    shell.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                      ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    shell.restype = ctypes.c_void_p
    # The elevated instance must unpack independently rather than inherit this
    # unprivileged onefile process's temporary directory and bootloader state.
    previous_reset = os.environ.get('PYINSTALLER_RESET_ENVIRONMENT')
    os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    try:
        result = shell(None, 'runas', sys.executable, subprocess.list2cmdline(arguments),
                       str(Path(sys.executable).resolve().parent), 1)
    finally:
        if previous_reset is None:
            os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT', None)
        else:
            os.environ['PYINSTALLER_RESET_ENVIRONMENT'] = previous_reset
    code = int(result or 0)
    if code > 32:
        return 0
    if code == 5:  # Includes a declined UAC prompt; leave without starting twice.
        return 1223
    raise OSError(code, 'Windows could not start the elevated application')


def self_test(destination):
    """No network, game input or personal records; all sample data is temporary."""
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    if sys.platform == 'win32':
        ctypes.windll.kernel32.SetErrorMode(3)
    result = {'ok': False, 'frozen': bool(getattr(sys, 'frozen', False)), 'checks': {}}
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    def save():
        destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    def require(condition, message):
        if not condition:
            raise RuntimeError(str(message))
    result['stage'] = 'imports'
    save()
    try:
        import importlib
        from .paths import asset, data_dir
        result['data_directory'] = str(data_dir())
        origins = {}
        for name in ['numpy', 'cv2', 'onnxruntime', 'rapidocr_onnxruntime', 'PySide6',
                     'qfluentwidgets', 'qframelesswindow', 'dxcam', 'mss', 'win32api',
                     'win32gui', 'pyautogui', 'yaml']:
            result['stage'] = 'import ' + name
            save()
            module = importlib.import_module(name)
            origins[name] = str(getattr(module, '__file__', ''))
        if result['frozen']:
            bundle = Path(sys._MEIPASS).resolve()
            require(all(Path(p).resolve().is_relative_to(bundle) for p in origins.values()), origins)
            require(data_dir() == Path(sys.executable).resolve().parent / 'data', 'incorrect user data path')
        result['checks']['bundled_imports'] = origins
        for relative in ['assets/icon.ico', 'data/templates/mappings.json', 'data/templates/characters.json',
                         'data/templates/avatars.json', 'LICENSE',
                         'THIRD_PARTY_NOTICES.txt', 'assets/update_app.ps1']:
            require(asset(relative).is_file(), relative)
        result['checks']['resources'] = True

        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from qfluentwidgets import setTheme, Theme
        app = QApplication.instance() or QApplication([])
        family = 'Microsoft YaHei UI'
        font_path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'msyh.ttc'
        if font_path.is_file():
            font_id = QFontDatabase.addApplicationFont(str(font_path))
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                family = families[0]
        app.setFont(QFont(family, 10))
        setTheme(Theme.DARK)
        require(not QIcon(str(asset('assets/icon.ico'))).isNull(), 'icon missing')
        image = QImage(720, 100, QImage.Format_RGB888)
        image.fill(QColor('white'))
        painter = QPainter(image)
        painter.setPen(QColor('black')); painter.setFont(QFont(family, 23))
        painter.drawText(image.rect(), Qt.AlignCenter, '抽卡记录 2026-11-30 12:22')
        painter.end()
        image.save(str(destination.with_suffix('.input.png')))
        import numpy as np
        array = np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.bytesPerLine())
        bgr = array[:, :image.width() * 3].reshape(image.height(), image.width(), 3)[:, :, ::-1].copy()
        from .ocr import OcrEngine
        result['stage'] = 'OCR inference'
        save()
        ocr = OcrEngine().run(bgr)
        text = ''.join(item[1] for item in ocr)
        require('2026' in text and '12' in text, text)
        result['checks']['ocr'] = text

        from types import SimpleNamespace
        from unittest.mock import Mock
        from .analysis import AnalysisPage
        from .dialogs import CharacterDialog, JsonImportDialog
        from .software_update import Release
        from .software_update_ui import SoftwareUpdateDialog
        from .store import Store
        from .characters import catalog
        with tempfile.TemporaryDirectory(prefix='apurl-bundle-check-') as folder:
            root = Path(folder)
            rows = [dict(pool_category='弦定观测', time=f'2026-11-29 12:0{i}',
                         name='涂山小玉' if i == 4 else '枫糖', stars=5 if i == 4 else 4,
                         type='角色', source='json') for i in range(5)]
            store = Store(root)
            store.save({'uid': 'bundle-test', 'records': rows}, 'bundle-test')
            store.save({'uid': 'bundle-test', 'records': rows}, 'bundle-test')
            require(list(store.backups_dir('bundle-test').glob('*.json')), 'backup missing')
            result['stage'] = 'analysis views and export'
            save()
            page = AnalysisPage(SimpleNamespace(data_dir=root, uid='bundle-test', data=Mock()))
            page.resize(1100, 800); page.show(); app.processEvents()
            for mode in range(3):
                page._mode_changed(mode)
                app.processEvents()
            page.set_zoom(.7); app.processEvents()
            page.export_pool_image_to(root / 'summary.png')
            require((root / 'summary.png').stat().st_size > 1000, 'empty PNG export')
            require(len(catalog(root)) >= 24, 'incomplete public catalog')
            release = Release('9.9.9', 'v9.9.9', '更新诊断', '离线测试，不连接网络。',
                'https://github.com/33kurumi/AP-Url/releases/tag/v9.9.9',
                'AP-Url-v9.9.9-windows-x64.exe', '', 128)
            for dialog in [CharacterDialog(root), JsonImportDialog(root, 'bundle-test'),
                           SoftwareUpdateDialog(release, root)]:
                dialog.close(); dialog.deleteLater()
            page.close(); page.deleteLater(); app.processEvents()
        result['checks']['analysis_dialogs_export_backup'] = True

        result['stage'] = 'scan results, settings and data migration'
        save()
        from .models import Record, Page
        from .session import Session
        from .gui import DataPage
        from qfluentwidgets import SettingCardGroup
        with tempfile.TemporaryDirectory(prefix='apurl-scan-check-') as folder:
            root = Path(folder)
            uid = '900000123'
            session = Session(root, log=lambda *_: None)
            session.uid = uid
            rows = [Record('弦定观测', f'2026-11-29 12:0{4-i}',
                           '涂山小玉' if i == 0 else '枫糖', stars=5 if i == 0 else 4,
                           type='角色', page=1, row=i+1) for i in range(5)]
            rows[2].stars, rows[2].rarity_unverified = 0, True
            session.accept_manual_page(Page(1, rows), {'page_position': (1, 1), 'row_count_verified': True})
            outcome = session.finalize()
            require(outcome['scan_preview_saved'] and not outcome['doc']['records'], 'uncertain scan overwrote archive')
            window = SimpleNamespace(data_dir=root, uid=uid, data=Mock())
            page = AnalysisPage(window)
            require(page.viewing_scan and page.stats['totals']['pulls'] == 5
                    and page.stats['totals']['unknown'] == 1, 'scan results missing')
            for mode in range(3):
                page._mode_changed(mode); app.processEvents()
            page.export_pool_image_to(root / 'scan-summary.png')
            require((root / 'scan-summary.png').stat().st_size > 1000, 'scan PNG export failed')
            page.close(); page.deleteLater()
            callbacks = ['pick_limited', 'export_pool_image', 'import_json', 'open_dir',
                         'check_software_updates', 'update_public_data', 'open_backups', 'audit_history',
                         'set_auto_software_updates', 'export_resources', 'import_resources',
                         'open_project', 'export_logs']
            settings = DataPage(SimpleNamespace(data_dir=root, uid=uid,
                **{name: Mock() for name in callbacks}))
            settings.resize(1100, 900); settings.show(); app.processEvents()
            groups = settings.findChildren(SettingCardGroup)
            gaps = [groups[i+1].y() - groups[i].y() - groups[i].height() for i in range(2)]
            require(gaps == [12, 12], f'settings group gaps: {gaps}')
            settings.close(); settings.deleteLater(); app.processEvents()
            legacy = root / 'legacy'
            legacy.mkdir()
            (legacy / f'records.{uid}.json').write_text(json.dumps({'uid': uid, 'records': []}), encoding='utf-8')
            (legacy / f'state.{uid}.json').write_text(json.dumps({'uid': uid, 'pools': {}}), encoding='utf-8')
            migrated = Store(legacy)
            require(migrated.load(uid)['records'] == [] and
                    migrated.records_path(uid) == legacy / 'user' / uid / 'records.json', 'legacy migration failed')
        result['checks']['scan_results_settings_migration'] = True
        result['ok'] = True
        result['stage'] = 'complete'
    except Exception:
        result['error'] = traceback.format_exc()
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1


def main():
    arguments = sys.argv[1:]
    # The explicit diagnostic only exercises local dummy data, so needs no UAC.
    if arguments[:1] == ['--self-test']:
        if len(arguments) != 2:
            return 2
        return self_test(arguments[1])
    try:
        elevated = request_elevation(arguments)
        if elevated is not None:
            return elevated
        from .cli import main as cli_main
        return cli_main(arguments)
    except Exception:
        from .paths import data_dir
        details = traceback.format_exc()
        try:
            log = data_dir() / 'debug' / 'startup-error.log'
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(details, encoding='utf-8')
            message = '程序启动失败，详情已保存：\n' + str(log)
        except OSError:
            message = '程序启动失败：\n' + details[-1800:]
        if sys.platform == 'win32':
            ctypes.windll.user32.MessageBoxW(None, message, 'AP-Url', 0x10)
        return 1
