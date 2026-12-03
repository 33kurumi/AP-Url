"""独立保存窗口几何信息，避免与分析页偏好互相覆盖。"""
import json
from pathlib import Path
from .data_layout import settings_file

from PySide6.QtCore import QByteArray, Qt


def restore_window_state(window, data_dir):
    try:
        state = json.loads(settings_file(data_dir, 'window-state.json').read_text('utf-8'))
        raw = bytes.fromhex(state['geometry'])
        if not raw or len(raw) > 4096 or not window.restoreGeometry(QByteArray(raw)):
            return False
        flags = window.windowState() & ~(Qt.WindowMinimized | Qt.WindowFullScreen | Qt.WindowMaximized)
        if state.get('maximized') is True:
            flags |= Qt.WindowMaximized
        window.setWindowState(flags)
        return True
    except (OSError, ValueError, TypeError, KeyError):
        return False


def save_window_state(window, data_dir):
    path = settings_file(data_dir, 'window-state.json', write=True)
    state = dict(geometry=bytes(window.saveGeometry()).hex(),
                 maximized=bool(window.windowState() & Qt.WindowMaximized))
    temporary = path.with_suffix('.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(state), encoding='utf-8')
        temporary.replace(path)
        return True
    except OSError:
        return False
