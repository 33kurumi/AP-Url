# Reproducible single-file build; invoked by scripts/build_release.py.
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

root = Path(SPECPATH).parent
sys.path.insert(0, str(root / 'runtime' / 'packages'))
seed = root / 'build' / 'release-seed'
version = os.environ.get('APURL_RELEASE_VERSION', '0.1.1')
stamp = os.environ.get('APURL_RELEASE_TIMESTAMP') or datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')
datas = [(str(seed / 'data'), 'data'), (str(seed / 'licenses'), 'licenses'),
         (str(seed / 'THIRD_PARTY_NOTICES.txt'), '.'), (str(root / 'LICENSE'), '.'),
         (str(root / 'assets' / 'icon.ico'), 'assets'),
         (str(root / 'assets' / 'update_app.ps1'), 'assets'),
         (str(root / 'apurl' / 'templates' / 'report.html'), 'apurl/templates')]
datas += collect_data_files('rapidocr_onnxruntime', includes=['*.yaml', 'models/*.onnx'])
for package in ['dxcam', 'onnxruntime', 'rapidocr-onnxruntime', 'numpy', 'PySide6',
                'PySide6-Fluent-Widgets', 'mss', 'opencv-python']:
    datas += copy_metadata(package)

a = Analysis([str(root / 'packaging' / 'entry.py')],
    pathex=[str(root), str(root / 'runtime' / 'packages')],
    binaries=[], datas=datas,
    hiddenimports=collect_submodules('dxcam') + ['win32timezone', 'pywin32_bootstrap'],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'scipy', 'pandas', 'torch', 'tensorflow',
              'IPython', 'notebook', 'pytest', 'PyQt5', 'PyQt6', 'PySide2',
              'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
              'PySide6.QtWebEngineQuick', 'PySide6.QtQml', 'PySide6.QtQuick',
              'PySide6.QtQuickWidgets', 'PySide6.QtQuickControls2',
              'PIL.AvifImagePlugin', 'PIL._avif',
              'onnxruntime.tools', 'onnxruntime.transformers', 'onnxruntime.quantization'],
    noarchive=False, optimize=1)
# OpenCV video decoding is unused by this screenshot tool. Keep image codecs,
# Qt's Windows/offscreen platforms and all OCR inference DLLs intact.
unused_qt = {'qpdf.dll', 'qt6pdf.dll', 'qtvirtualkeyboardplugin.dll', 'qt6virtualkeyboard.dll'}
a.binaries = [entry for entry in a.binaries
              if not (Path(entry[0]).name.lower().startswith(('opencv_videoio_ffmpeg', 'qt6qml', 'qt6quick'))
                      or Path(entry[0]).name.lower() in unused_qt)]
pyz = PYZ(a.pure)
if os.environ.get('APURL_BUILD_VALIDATION') == '1':
    # Same payload without temporary extraction, for restricted-token CI.
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
        name='AP-Url-validation', debug=False, console=True, upx=False,
        icon=str(root / 'assets' / 'icon.ico'), uac_admin=False)
    collect = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False,
        name='AP-Url-validation')
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [],
        name=f'AP-Url-v{version}-windows-x64-{stamp}', debug=False,
        bootloader_ignore_signals=False, strip=False, upx=False,
        runtime_tmpdir=None, console=os.environ.get('APURL_BUILD_CONSOLE') == '1', disable_windowed_traceback=False,
        icon=str(root / 'assets' / 'icon.ico'), uac_admin=True)
