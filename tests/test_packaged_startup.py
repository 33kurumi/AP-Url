import subprocess
import sys
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from apurl import packaged_startup as startup


class TestPackagedElevation(TestCase):
    def test_source_mode_does_not_request_uac(self):
        with patch.object(sys, 'frozen', False, create=True), patch.object(startup.ctypes, 'windll') as dll:
            self.assertIsNone(startup.request_elevation([]))
            dll.shell32.ShellExecuteW.assert_not_called()

    def test_frozen_relaunch_preserves_unicode_arguments_and_quoting(self):
        arguments = ['gui', '--data', 'D:\\用户档案\\带空格的 data']
        with patch.object(sys, 'frozen', True, create=True), patch.object(startup.ctypes, 'windll') as dll:
            dll.shell32.IsUserAnAdmin.return_value = 0
            def launch(*args):
                self.assertEqual(os.environ['PYINSTALLER_RESET_ENVIRONMENT'], '1')
                return 42
            dll.shell32.ShellExecuteW.side_effect = launch
            original_reset = os.environ.get('PYINSTALLER_RESET_ENVIRONMENT')
            self.assertEqual(startup.request_elevation(arguments), 0)
            self.assertEqual(os.environ.get('PYINSTALLER_RESET_ENVIRONMENT'), original_reset)
            call = dll.shell32.ShellExecuteW.call_args.args
            self.assertEqual(call[1], 'runas')
            self.assertEqual(call[2], sys.executable)
            self.assertEqual(call[3], subprocess.list2cmdline(arguments))

    def test_already_admin_does_not_relaunch_and_cancel_does_not_start_gui(self):
        with patch.object(sys, 'frozen', True, create=True), patch.object(startup.ctypes, 'windll') as dll:
            dll.shell32.IsUserAnAdmin.return_value = 1
            self.assertIsNone(startup.request_elevation([]))
            dll.shell32.ShellExecuteW.assert_not_called()
            dll.shell32.IsUserAnAdmin.return_value = 0
            dll.shell32.ShellExecuteW.return_value = 5
            self.assertEqual(startup.request_elevation([]), 1223)

    def test_diagnostic_does_not_relaunch_or_collect(self):
        with patch.object(sys, 'argv', ['AP-Url.exe', '--self-test', 'report.json']), \
             patch.object(startup, 'self_test', return_value=0) as diagnose, \
             patch.object(startup, 'request_elevation') as elevate:
            self.assertEqual(startup.main(), 0)
            diagnose.assert_called_once_with('report.json')
            elevate.assert_not_called()
