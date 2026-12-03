"""Build a standalone EXE using public resources only (never copy local data/)."""
import hashlib
import argparse
import importlib
import importlib.metadata as metadata
import json
import os
import platform
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'runtime' / 'packages'))


def prepare_seed():
    manifest = json.loads((ROOT / 'public-data' / 'manifest.json').read_text('utf-8'))
    name = manifest['file']
    if Path(name).name != name or not re.fullmatch(r'resources-[a-f0-9]+\.zip', name):
        raise ValueError('Invalid public resource filename')
    archive = ROOT / 'public-data' / name
    content = archive.read_bytes()
    if len(content) != manifest['size'] or hashlib.sha256(content).hexdigest() != manifest['sha256']:
        raise ValueError('Public resource archive does not match manifest')
    seed = ROOT / 'build' / 'release-seed'
    # Validate with the same allowlist and file checks the client uses.
    from apurl.resources import import_resource_pack
    import_resource_pack(ROOT / 'build' / 'resource-validation', archive)
    with zipfile.ZipFile(archive) as z:
        allowed = json.loads(z.read('manifest.json'))['files']
        for relative in allowed:
            path = seed / 'data' / 'templates' / Path(*PurePosixPath(relative).parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(z.read(relative))
    example = ROOT / 'data' / 'templates' / 'json-import-example.json'
    if example.is_file():
        (seed / 'data' / 'templates' / example.name).write_bytes(example.read_bytes())
    licenses = seed / 'licenses'
    licenses.mkdir(parents=True, exist_ok=True)
    notices = ['AP-Url third-party components', '',
        'Project source: https://github.com/33kurumi/AP-Url',
        'Source code is distributed separately in the same repository/release.',
        'Bundled components retain their own licenses; see licenses/.',
        'PySide6-Fluent-Widgets (qfluentwidgets) is GPLv3; its license applies to distribution.',
        'Game/Wiki images remain the property of their respective rights holders.', '']
    for name in ['pyinstaller', 'Python', 'PySide6', 'PySide6_Essentials', 'PySide6_Addons',
                 'shiboken6', 'PySide6-Fluent-Widgets', 'PySideSix-Frameless-Window',
                 'rapidocr-onnxruntime', 'onnxruntime', 'numpy', 'opencv-python', 'Pillow',
                 'mss', 'dxcam', 'comtypes', 'pywin32', 'PyAutoGUI', 'PyYAML', 'shapely',
                 'pyclipper', 'coloredlogs', 'humanfriendly', 'flatbuffers', 'packaging',
                 'darkdetect', 'PyRect', 'PyScreeze', 'pytweening', 'PyMsgBox', 'MouseInfo',
                 'pyperclip', 'typing_extensions', 'six']:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        notices.append(f'{dist.metadata["Name"]} {dist.version}: ' +
            str(dist.metadata.get('License-Expression') or dist.metadata.get('License') or 'see license files'))
        for item in dist.files or []:
            if any(token in item.as_posix().lower() for token in ['license', 'copying', 'notice', 'copyright']):
                source = Path(dist.locate_file(item))
                if source.is_file():
                    target = licenses / name / Path(*item.parts)
                    # Metadata paths are not used verbatim outside this destination.
                    if not target.resolve().is_relative_to(licenses.resolve()):
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.read_bytes())
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if python_license.is_file():
        (licenses / 'Python-LICENSE.txt').write_bytes(python_license.read_bytes())
    (seed / 'THIRD_PARTY_NOTICES.txt').write_text('\n'.join(notices) + '\n', encoding='utf-8')
    return manifest


def configure_hooks():
    """Prefer installed hooks; use the retained local copy if installation is incomplete."""
    try:
        hooks = importlib.import_module('_pyinstaller_hooks_contrib')
    except ImportError:
        hooks = None
    if callable(getattr(hooks, 'get_hook_dirs', None)):
        return None
    fallback = ROOT / 'build' / 'build-tools'
    if (fallback / '_pyinstaller_hooks_contrib' / '__init__.py').is_file():
        sys.modules.pop('_pyinstaller_hooks_contrib', None)
        sys.path.insert(0, str(fallback))
        importlib.invalidate_caches()
        hooks = importlib.import_module('_pyinstaller_hooks_contrib')
        if callable(getattr(hooks, 'get_hook_dirs', None)):
            print('Using local build hooks: ' + str(getattr(hooks, '__version__', 'unknown')))
            return fallback
    raise RuntimeError('PyInstaller contrib hooks are incomplete; reinstall requirements-build.txt in a clean build venv')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-zip', action='store_true', help='Also snapshot working source; GitHub normally supplies tag archives')
    args = parser.parse_args()
    if sys.platform != 'win32' or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise RuntimeError('Build this release using Windows x64 Python')
    fallback = configure_hooks()
    from apurl import __version__
    manifest = prepare_seed()
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')
    env = {**os.environ, 'APURL_RELEASE_VERSION': __version__,
           'APURL_RELEASE_TIMESTAMP': stamp, 'PYTHONDONTWRITEBYTECODE': '1'}
    if fallback:
        env['PYTHONPATH'] = os.pathsep.join(filter(None, [str(fallback), env.get('PYTHONPATH', '')]))
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm',
        '--distpath', str(ROOT / 'release-artifacts'),
        '--workpath', str(ROOT / 'build' / 'pyinstaller-release'),
        str(ROOT / 'packaging' / 'release.spec')], cwd=ROOT, env=env, check=True)
    exe = ROOT / 'release-artifacts' / f'AP-Url-v{__version__}-windows-x64-{stamp}.exe'
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    exe.with_suffix('.sha256').write_text(f'{digest}  {exe.name}\n', encoding='ascii')
    if not args.source_zip:
        print(json.dumps(dict(file=str(exe), size=exe.stat().st_size, sha256=digest,
                             public_resources=manifest['version']), ensure_ascii=False))
        return
    # Snapshot reviewed working files, including new packaging code. git archive
    # HEAD would silently leave uncommitted fixes out of this release's source.
    paths = subprocess.check_output(['git', 'ls-files', '--cached', '--others',
        '--exclude-standard', '-z'], cwd=ROOT).split(b'\0')
    source_zip = exe.parent / f'AP-Url-v{__version__}-source-{stamp}.zip'
    with zipfile.ZipFile(source_zip, 'w', zipfile.ZIP_DEFLATED) as archive:
        for raw in sorted(set(paths)):
            if not raw:
                continue
            relative = os.fsdecode(raw)
            source = ROOT / relative
            if relative == 'AP-Url.exe' or not source.is_file() or source.is_symlink():
                continue
            if relative.startswith('data/') and relative not in ('data/templates/mappings.json', 'data/templates/avatars.json', 'data/templates/json-import-example.json'):
                continue
            if relative.startswith(('bin/', 'runtime/', 'build/', 'dist/', 'release-artifacts/')):
                continue
            if Path(relative).name in ('config.local.yaml', 'python.txt', 'operation-guide.local.md'):
                continue
            archive.write(source, relative)
        seed = ROOT / 'build' / 'release-seed'
        archive.write(seed / 'THIRD_PARTY_NOTICES.txt', 'THIRD_PARTY_NOTICES.txt')
        for license in (seed / 'licenses').rglob('*'):
            if license.is_file():
                archive.write(license, 'third-party-licenses/' + license.relative_to(seed / 'licenses').as_posix())
    print(json.dumps(dict(file=str(exe), size=exe.stat().st_size, sha256=digest,
                         source=str(source_zip), public_resources=manifest['version']), ensure_ascii=False))


if __name__ == '__main__':
    main()
