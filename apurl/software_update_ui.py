"""Dark software-update dialog; downloads in a worker and never blocks collection shutdown."""
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout

from . import __version__
from .dialogs import DARK, DarkDialog
from .paths import is_frozen
from .software_update import check_update, download_update, UpdateCancelled


class CheckWorker(QThread):
    result = Signal(object)
    error = Signal(str)

    def run(self):
        try:
            release = check_update(__version__)
            if not self.isInterruptionRequested():
                self.result.emit(release)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.error.emit(str(exc))


class DownloadWorker(QThread):
    progress = Signal(int, int)
    result = Signal(str, str)
    error = Signal(str)

    def __init__(self, release, data_dir, parent=None):
        super().__init__(parent)
        self.release, self.data_dir = release, data_dir
        self.cancel = threading.Event()

    def run(self):
        try:
            path, digest = download_update(self.release, self.data_dir,
                progress=self.progress.emit, cancel=self.cancel)
            self.result.emit(str(path), digest)
        except UpdateCancelled:
            self.error.emit('下载已取消，当前版本未修改。')
        except Exception as exc:
            self.error.emit(str(exc))


class SoftwareUpdateDialog(DarkDialog):
    installRequested = Signal(str, str, str)

    def __init__(self, release, data_dir, parent=None):
        super().__init__(parent)
        self.release, self.data_dir = release, data_dir
        self.worker = None
        self.downloaded = None
        self._closing = False
        self.setWindowTitle('软件更新')
        self.setStyleSheet(DARK + '\nQProgressBar{background:#222940;color:#dce6ff;border:1px solid #424c6c;border-radius:5px;text-align:center;min-height:18px;} QProgressBar::chunk{background:#eabd64;border-radius:4px;}')
        self.resize(720, 590)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f'当前版本 v{__version__}　→　最新版本 v{release.version}'))
        layout.addWidget(QLabel(release.title))
        self.notes = QPlainTextEdit(release.notes)
        self.notes.setReadOnly(True)
        layout.addWidget(self.notes, 1)
        self.status = QLabel(f'Windows x64 · {release.size / 1048576:.1f} MiB\n下载并校验后，可在工具内安装并重启；抽卡档案和设置保留。')
        self.status.setWordWrap(True)
        if not is_frozen():
            self.status.setText(self.status.text() + '\n当前为源码模式：可下载独立版，继续开发源码请通过 Git 更新。')
        layout.addWidget(self.status)
        self.bar = QProgressBar(); self.bar.setRange(0, 100); self.bar.setValue(0)
        layout.addWidget(self.bar)
        row = QHBoxLayout()
        page = QPushButton('查看 Release')
        page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(release.url)))
        row.addWidget(page); row.addStretch()
        self.cancel_button = QPushButton('关闭'); self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.cancel_button)
        self.action = QPushButton('下载新版'); self.action.setObjectName('confirm')
        self.action.clicked.connect(self._action)
        row.addWidget(self.action); layout.addLayout(row)

    def _action(self):
        if self.downloaded:
            if is_frozen():
                self.installRequested.emit(*self.downloaded, self.release.version)
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.downloaded[0]).parent)))
            return
        self.action.setEnabled(False)
        self.cancel_button.setText('取消下载')
        self.worker = DownloadWorker(self.release, self.data_dir, self)
        self.worker.progress.connect(self._progress)
        self.worker.result.connect(self._downloaded)
        self.worker.error.connect(self._error)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _progress(self, done, total):
        self.bar.setValue(int(done * 100 / total))
        self.status.setText(f'正在下载：{done / 1048576:.1f} / {total / 1048576:.1f} MiB')

    def _downloaded(self, path, digest):
        self.downloaded = (path, digest)
        self.bar.setValue(100)
        self.status.setText('SHA-256 校验通过。安装会关闭工具、保留旧版备份并重启，个人数据保留。'
                            if is_frozen() else 'SHA-256 校验通过。请打开下载目录，运行新的独立 EXE。')

    def _error(self, text):
        self.status.setText('更新下载未完成：' + text)

    def _finished(self):
        self.action.setEnabled(True)
        self.cancel_button.setText('关闭')
        self.action.setText(('安装并重启' if is_frozen() else '打开下载目录') if self.downloaded else '重试下载')
        if self._closing:
            super().reject()

    def reject(self):
        if self.worker and self.worker.isRunning():
            self._closing = True
            self.worker.cancel.set()
            self.status.setText('正在取消下载，请稍候…')
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.reject(); event.ignore()
        else:
            super().closeEvent(event)
