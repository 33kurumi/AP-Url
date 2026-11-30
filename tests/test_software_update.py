import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error

from apurl import software_update as update


def executable(payload=b'new-version'):
    raw = bytearray(128)
    raw[:2] = b'MZ'; struct.pack_into('<I', raw, 60, 64)
    raw[64:70] = b'PE\x00\x00\x64\x86'
    return bytes(raw) + payload


def release_data(version='0.1.2', content=None, stamp='20261201-120000'):
    content = content or executable()
    name = f'AP-Url-v{version}-windows-x64-{stamp}.exe'
    url = f'https://github.com/{update.REPOSITORY}/releases/download/v{version}/'
    return dict(tag_name='v'+version, name='新版', body='说明', draft=False, prerelease=False,
        assets=[dict(name=name, browser_download_url=url+name, size=len(content), state='uploaded',
                     digest='sha256:'+hashlib.sha256(content).hexdigest()),
                dict(name=name[:-4]+'.sha256', browser_download_url=url+name[:-4]+'.sha256', size=112)])


class SoftwareReleaseTests(unittest.TestCase):
    def test_versions_are_numeric_and_equal_or_older_releases_do_not_update(self):
        self.assertGreater(update.version_key('v0.1.10'), update.version_key('0.1.9'))
        for bad in ['main', 'v0.1', '../1.2.3', '1.2.3-beta.1']:
            with self.assertRaises(ValueError): update.version_key(bad)
        for version in ['0.1.0', '0.1.1']:
            raw = dict(tag_name='v'+version, assets=[])
            self.assertIsNone(update.check_update('0.1.1', fetch=lambda *_: json.dumps(raw).encode()))

    def test_latest_matching_x64_asset_and_checksum_are_selected(self):
        raw = release_data(stamp='20261201-010000')
        raw['assets'] += release_data(stamp='20261201-020000')['assets']
        raw['assets'] += release_data(version='0.1.3')['assets']
        found = update.parse_release(raw)
        self.assertIn('020000.exe', found.filename)
        self.assertTrue(found.checksum_url.endswith('020000.sha256'))
        self.assertEqual(found.version, '0.1.2')

    def test_missing_asset_bad_url_or_size_are_rejected(self):
        for mutation in ['wrong_repo', 'wrong_version', 'oversize', 'no_hash']:
            raw=release_data()
            if mutation=='wrong_repo': raw['assets'][0]['browser_download_url']=raw['assets'][0]['browser_download_url'].replace('33kurumi/AP-Url','evil/repo')
            elif mutation=='wrong_version': raw['assets']=release_data('1.0.0')['assets']
            elif mutation=='oversize': raw['assets'][0]['size']=update.MAX_EXE_BYTES+1
            else: raw['assets']=raw['assets'][:1]; raw['assets'][0]['digest']=None
            with self.subTest(mutation=mutation), self.assertRaises(ValueError): update.parse_release(raw)
        for url in ['http://github.com/a','https://github.com.evil.example/a','https://user@github.com/a','https://github.com:123/a']:
            with self.assertRaises(ValueError): update.trusted_url(url)

    def test_prerelease_draft_and_unpublished_are_not_offered(self):
        for flag in ['draft','prerelease']:
            raw=release_data();raw[flag]=True
            self.assertIsNone(update.parse_release(raw))
        def absent(*_):raise urllib.error.HTTPError(update.LATEST_URL,404,'not found',{},None)
        self.assertIsNone(update.check_update('0.1.1',fetch=absent))

    def test_checksum_attachment_is_optional_when_github_provides_a_digest(self):
        raw=release_data();raw['assets']=raw['assets'][:1]
        release=update.parse_release(raw)
        self.assertEqual(release.checksum_url,'')
        self.assertEqual(release.digest,hashlib.sha256(executable()).hexdigest())
        with tempfile.TemporaryDirectory() as folder:
            path,_=update.download_update(release,folder,opener=lambda _:io.BytesIO(executable()))
            self.assertEqual(path.read_bytes(),executable())


class DownloadTests(unittest.TestCase):
    def test_stream_download_validates_and_does_not_touch_personal_files(self):
        content=executable(); release=update.parse_release(release_data(content=content))
        digest=hashlib.sha256(content).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); personal=root/'records.123.json';personal.write_bytes(b'private')
            progress=[]
            path, actual=update.download_update(release,root,opener=lambda _:io.BytesIO(content),
                fetch=lambda *_:f'{digest}  {release.filename}\n'.encode(),progress=lambda *p:progress.append(p))
            self.assertEqual(path.read_bytes(),content);self.assertEqual(actual,digest)
            self.assertEqual(progress[-1],(len(content),len(content)))
            self.assertEqual(personal.read_bytes(),b'private')

    def test_cancel_partial_corrupt_or_html_download_does_not_replace_cached_good_file(self):
        for kind in ['cancel','truncated','corrupt','html']:
            content=executable() if kind!='html' else b'<html>not an exe</html>'
            release=update.parse_release(release_data(content=content));digest=hashlib.sha256(content).hexdigest()
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                root=Path(folder);folder_path=root/'updates/downloads';folder_path.mkdir(parents=True)
                old=folder_path/release.filename;old.write_bytes(b'old cached package')
                stop=threading.Event()
                if kind=='cancel':stop.set()
                data=content[:-1] if kind=='truncated' else b'X'*len(content) if kind=='corrupt' else content
                with self.assertRaises((ValueError,update.UpdateCancelled)):
                    update.download_update(release,root,opener=lambda _:io.BytesIO(data),cancel=stop,
                        fetch=lambda *_:f'{digest}  {release.filename}\n'.encode())
                self.assertEqual(old.read_bytes(),b'old cached package')
                self.assertFalse(list(folder_path.glob('*.part')))

    def test_checksum_filename_and_api_digest_must_agree(self):
        with self.assertRaises(ValueError):update.checksum_for(b'a'*64+b'  other.exe','ours.exe')
        release=update.parse_release(release_data())
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError,'不一致'):
            update.download_update(release,folder,fetch=lambda *_:f'{"f"*64}  {release.filename}'.encode())


class InstallerTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform=='win32','Windows helper')
    def test_native_restart_and_startup_confirmation(self):
        windows=Path(os.environ['SystemRoot'])
        compiler=windows/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        if not compiler.is_file():self.skipTest('C# compiler unavailable')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            program=root/'health.cs';compiled=root/'health.exe'
            program.write_text('using System; using System.IO; class Health { static void Main() { string p=Environment.GetEnvironmentVariable("APURL_UPDATE_READY_FILE"); if (!String.IsNullOrEmpty(p)) File.WriteAllText(p,"{\\"version\\":\\"0.1.2\\"}"); } }',encoding='ascii')
            compile_result=subprocess.run([str(compiler),'/nologo','/target:winexe','/platform:x64','/out:'+str(compiled),str(program)],capture_output=True,timeout=20)
            self.assertEqual(compile_result.returncode,0,compile_result.stdout)
            content=compiled.read_bytes();target=root/'AP-Url.exe';target.write_bytes(content+b'OLD')
            data=root/'data';candidate=data/'updates/downloads/AP-Url-v0.1.2-windows-x64-20261201-120000.exe'
            candidate.parent.mkdir(parents=True);candidate.write_bytes(content)
            with patch.object(update,'is_frozen',return_value=True),patch.object(sys,'executable',str(target)):
                plan,helper=update.prepare_install(candidate,hashlib.sha256(content).hexdigest(),data,'0.1.2')
            value=json.loads(plan.read_text('utf-8'));value['pid']=0
            plan.write_text(json.dumps(value),encoding='utf-8')
            ps=windows/'System32/WindowsPowerShell/v1.0/powershell.exe'
            result=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',str(helper),'-PlanFile',str(plan),'-RetryCount','2'],capture_output=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
            status=json.loads((plan.parent/'status.json').read_text('utf-8-sig'))
            self.assertEqual(result.returncode,0,(status,result.stderr))
            self.assertEqual(status['state'],'complete')
            self.assertEqual(target.read_bytes(),content)
            self.assertEqual(json.loads((plan.parent/'startup-ready.json').read_text())['version'],'0.1.2')

    def test_source_mode_can_never_replace_the_python_interpreter(self):
        with patch.object(update,'is_frozen',return_value=False), self.assertRaisesRegex(ValueError,'源码模式'):
            update.prepare_install(Path('unused.exe'),'a'*64,'.','1.0.0')

    @unittest.skipUnless(sys.platform=='win32','Windows helper')
    def test_real_helper_replace_and_failed_launch_rollback_preserve_data(self):
        for rollback in [False,True]:
            with self.subTest(rollback=rollback), tempfile.TemporaryDirectory() as folder:
                root=Path(folder)/'用户 $() 与 空格';root.mkdir()
                target=root/'AP-Url.exe';old=executable(b'old');new=executable(b'new')
                target.write_bytes(old)
                data=root/'data';candidate=data/'updates/downloads/AP-Url-v0.1.2-windows-x64-20261201-120000.exe'
                candidate.parent.mkdir(parents=True);candidate.write_bytes(new)
                personal=data/'records.123.json';personal.write_bytes(b'keep my history')
                with patch.object(update,'is_frozen',return_value=True),patch.object(sys,'executable',str(target)):
                    plan,helper=update.prepare_install(candidate,hashlib.sha256(new).hexdigest(),data,'0.1.2',restart=rollback)
                value=json.loads(plan.read_text('utf-8'));value['pid']=0;plan.write_text(json.dumps(value),encoding='utf-8')
                launch=helper
                if rollback:
                    launch=plan.parent/'test-launch.ps1'
                    launch.write_text("param([string]$PlanFile,[int]$RetryCount)\nfunction Start-Process { throw 'Simulated start failure' }\n& (Join-Path $PSScriptRoot 'update-app.ps1') -PlanFile $PlanFile -RetryCount $RetryCount\nexit $LASTEXITCODE\n",encoding='utf-8-sig')
                ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
                completed=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',str(launch),'-PlanFile',str(plan),'-RetryCount','2'],
                    capture_output=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
                status=json.loads((plan.parent/'status.json').read_text('utf-8-sig'))
                self.assertEqual(completed.returncode,1 if rollback else 0,(status,completed.stderr))
                self.assertEqual(target.read_bytes(),old if rollback else new)
                self.assertEqual(personal.read_bytes(),b'keep my history')
                self.assertEqual(status['state'],'error' if rollback else 'complete')
                if rollback:self.assertIn('restored',status['message'])
                else:self.assertEqual(Path(value['backup']).read_bytes(),old)
                self.assertFalse(list(root.glob('.apurl-incoming-*.exe')))

    def test_startup_marker_is_bounded_to_the_update_job_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);job=root/'updates/jobs/abc';job.mkdir(parents=True)
            marker=job/'startup-ready.json'
            with patch.dict(os.environ,APURL_UPDATE_READY_FILE=str(marker)):
                update.write_startup_ready(root)
            self.assertTrue(marker.exists())
            outside=root/'personal.json'
            with patch.dict(os.environ,APURL_UPDATE_READY_FILE=str(outside)):
                update.write_startup_ready(root)
            self.assertFalse(outside.exists())


class SoftwareDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])

    def test_data_page_exposes_separate_software_and_resource_update_controls(self):
        from unittest.mock import Mock
        from apurl.gui import DataPage
        window=Mock();window._software_auto_enabled=False
        page=DataPage(window)
        self.assertIsNot(page.software_card,page.update_card)
        self.assertFalse(page.auto_software.isChecked())
        page.auto_software.setChecked(True)
        window.set_auto_software_updates.assert_called_once_with(True)
        page.close();page.deleteLater();self.app.processEvents()

    def test_manual_check_refreshes_release_even_after_a_previous_update_was_found(self):
        from unittest.mock import Mock
        from apurl.gui import MainWindow
        window=Mock();window.software_check_worker=None
        window._software_release=update.parse_release(release_data())
        with patch('apurl.software_update_ui.CheckWorker') as worker:
            MainWindow.check_software_updates(window)
            worker.return_value.start.assert_called_once()
            window._show_software_update.assert_not_called()

    def test_exit_stops_game_input_before_waiting_for_a_network_check(self):
        from unittest.mock import Mock
        from apurl.gui import MainWindow
        window=Mock();event=Mock()
        window.worker.isRunning.return_value=True
        window.software_check_worker.isRunning.return_value=True
        MainWindow.closeEvent(window,event)
        window.worker.stop.assert_called_once()
        window.software_check_worker.requestInterruption.assert_called_once()
        event.ignore.assert_called_once()

    def test_closing_a_download_waits_for_worker_and_requests_cancellation(self):
        from unittest.mock import Mock
        from apurl.software_update_ui import SoftwareUpdateDialog
        with tempfile.TemporaryDirectory() as folder:
            dialog=SoftwareUpdateDialog(update.parse_release(release_data()),folder)
            worker=Mock();worker.isRunning.return_value=True;dialog.worker=worker
            dialog.reject()
            worker.cancel.set.assert_called_once()
            self.assertTrue(dialog._closing)
            worker.isRunning.return_value=False
            dialog._finished();dialog.deleteLater();self.app.processEvents()

    def test_install_only_emits_after_download_and_source_mode_opens_folder(self):
        from apurl.software_update_ui import SoftwareUpdateDialog
        with tempfile.TemporaryDirectory() as folder:
            dialog=SoftwareUpdateDialog(update.parse_release(release_data()),folder)
            dialog.downloaded=(str(Path(folder)/'checked.exe'),'a'*64)
            calls=[];dialog.installRequested.connect(lambda *args:calls.append(args))
            with patch('apurl.software_update_ui.is_frozen',return_value=True):dialog._action()
            self.assertEqual(len(calls),1)
            with patch('apurl.software_update_ui.is_frozen',return_value=False),patch('apurl.software_update_ui.QDesktopServices.openUrl') as open_url:
                dialog._action();open_url.assert_called_once()
            self.assertEqual(len(calls),1)
            dialog.close();dialog.deleteLater();self.app.processEvents()
