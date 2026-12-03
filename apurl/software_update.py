"""GitHub Release software updates, separate from public character resources."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .paths import asset, is_frozen
from .data_layout import settings_file

REPOSITORY = '33kurumi/AP-Url'
LATEST_URL = f'https://api.github.com/repos/{REPOSITORY}/releases/latest'
RELEASES_URL = f'https://github.com/{REPOSITORY}/releases'
MAX_EXE_BYTES = 512 * 1024 * 1024
HOSTS = {'api.github.com', 'github.com', 'objects.githubusercontent.com',
         'release-assets.githubusercontent.com', 'github-releases.githubusercontent.com'}
EXE_RE = re.compile(r'AP-Url-v(\d+\.\d+\.\d+)-windows-x64(?:-(\d{8}-\d{6}))?\.exe')


class UpdateCancelled(Exception):
    pass


def version_key(version):
    match = re.fullmatch(r'[vV]?(\d+)\.(\d+)\.(\d+)', str(version))
    if not match:
        raise ValueError('软件版本应为 v主版本.次版本.修订号，例如 v0.1.1')
    return tuple(map(int, match.groups()))


def trusted_url(url):
    value = urllib.parse.urlsplit(url)
    if (value.scheme != 'https' or value.hostname not in HOSTS or value.username or value.password
            or value.port not in (None, 443)):
        raise ValueError('软件更新只接受 GitHub HTTPS 地址')
    return url


class GithubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        trusted_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_github(url):
    request = urllib.request.Request(trusted_url(url), headers={
        'User-Agent': 'AP-Url-software-updater/1', 'Accept': 'application/vnd.github+json',
        'Cache-Control': 'no-cache', 'X-GitHub-Api-Version': '2022-11-28'})
    return urllib.request.build_opener(GithubRedirect()).open(request, timeout=15)


def fetch_small(url, limit):
    with open_github(url) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError('更新信息超过大小限制')
    return content


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    title: str
    notes: str
    url: str
    filename: str
    download_url: str
    size: int
    checksum_url: str = ''
    digest: str = ''


def parse_release(raw):
    if not isinstance(raw, dict) or raw.get('draft') or raw.get('prerelease'):
        return None
    tag = raw.get('tag_name', '')
    key = version_key(tag)
    assets = raw.get('assets', [])
    if not isinstance(assets, list):
        raise ValueError('Release 附件列表无效')
    candidates = []
    for item in assets:
        if not isinstance(item, dict):
            continue
        match = EXE_RE.fullmatch(str(item.get('name', '')))
        if match and version_key(match[1]) == key and item.get('state', 'uploaded') == 'uploaded':
            candidates.append((match[2] or '', item))
    if not candidates:
        raise ValueError('最新正式版尚未上传匹配版本的 Windows x64 独立 EXE')
    item = max(candidates, key=lambda pair: pair[0])[1]
    name, size = item['name'], item.get('size')
    if type(size) is not int or not 0 < size <= MAX_EXE_BYTES:
        raise ValueError('软件安装包大小无效')
    def asset_url(value, filename):
        trusted_url(value)
        path = urllib.parse.unquote(urllib.parse.urlsplit(value).path)
        if urllib.parse.urlsplit(value).hostname != 'github.com' or path != f'/{REPOSITORY}/releases/download/{tag}/{filename}':
            raise ValueError('安装包必须来自本项目的 Release 附件')
        return value
    download = asset_url(item.get('browser_download_url', ''), name)
    checksum_name = str(Path(name).with_suffix('.sha256'))
    checksum = next((a for a in assets if isinstance(a, dict) and a.get('name') == checksum_name
                     and a.get('state', 'uploaded') == 'uploaded'), None)
    checksum_url = asset_url(checksum['browser_download_url'], checksum_name) if checksum else ''
    digest = item.get('digest') or ''
    digest = digest[7:].lower() if isinstance(digest, str) and re.fullmatch(r'sha256:[a-fA-F0-9]{64}', digest) else ''
    if not checksum_url and not digest:
        raise ValueError('新版缺少 SHA-256 校验信息，请作者上传同名 .sha256 文件')
    return Release('.'.join(map(str, key)), tag, str(raw.get('name') or tag)[:200],
                   str(raw.get('body') or '作者尚未填写更新说明。')[:50000],
                   f'{RELEASES_URL}/tag/{urllib.parse.quote(tag, safe="")}', name,
                   download, size, checksum_url, digest)


def check_update(current_version, *, fetch=None):
    fetch = fetch or fetch_small
    try:
        raw = json.loads(fetch(LATEST_URL, 2 * 1024 * 1024))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        if exc.code in (403, 429):
            raise ValueError('GitHub 暂时限制请求，请稍后重试') from exc
        raise
    if isinstance(raw, dict) and not raw.get('draft') and not raw.get('prerelease'):
        if version_key(raw.get('tag_name', '')) <= version_key(current_version):
            return None
    release = parse_release(raw)
    return release if release and version_key(release.version) > version_key(current_version) else None


def checksum_for(raw, filename):
    for line in raw.decode('utf-8-sig').splitlines():
        match = re.fullmatch(r'([a-fA-F0-9]{64})\s+\*?(.+?)\s*', line)
        if match and match[2] == filename:
            return match[1].lower()
    raise ValueError('SHA-256 文件没有匹配的安装包名称')


def validate_executable(path):
    """Reject an HTML error page or a non-x64 PE before it can be installed."""
    with Path(path).open('rb') as file:
        header = file.read(64)
        if len(header) != 64 or header[:2] != b'MZ':
            raise ValueError('下载内容不是 Windows EXE')
        offset = struct.unpack_from('<I', header, 60)[0]
        if not 64 <= offset < 1024 * 1024:
            raise ValueError('EXE 头无效')
        file.seek(offset)
        if file.read(6) != b'PE\x00\x00\x64\x86':
            raise ValueError('安装包不是 Windows x64 程序')


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def download_update(release, data_dir, *, progress=None, cancel=None, opener=None, fetch=None):
    if not EXE_RE.fullmatch(release.filename):
        raise ValueError('安装包名称无效')
    fetch, opener = fetch or fetch_small, opener or open_github
    expected = checksum_for(fetch(release.checksum_url, 8192), release.filename) if release.checksum_url else release.digest
    if not re.fullmatch('[a-f0-9]{64}', expected) or release.digest and expected != release.digest:
        raise ValueError('Release 校验信息不一致')
    folder = Path(data_dir) / 'updates' / 'downloads'
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f'{uuid.uuid4().hex}.part'
    destination = folder / release.filename
    if destination.is_file() and destination.stat().st_size == release.size and file_sha256(destination) == expected:
        validate_executable(destination)
        if progress:
            progress(release.size, release.size)
        return destination, expected
    digest = hashlib.sha256(); size = 0
    try:
        with opener(release.download_url) as response, temporary.open('wb') as file:
            while True:
                if cancel and cancel.is_set():
                    raise UpdateCancelled('下载已取消')
                chunk = response.read(512 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > release.size or size > MAX_EXE_BYTES:
                    raise ValueError('安装包超过声明大小')
                digest.update(chunk); file.write(chunk)
                if progress:
                    progress(size, release.size)
        if size != release.size or digest.hexdigest() != expected:
            raise ValueError('下载不完整或 SHA-256 校验失败，旧版本未修改')
        validate_executable(temporary)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination, expected


def load_settings(data_dir):
    try:
        value = json.loads(settings_file(data_dir, 'software-update.json').read_text('utf-8'))
        return bool(value.get('auto_check', True))
    except (OSError, ValueError, AttributeError):
        return True


def save_settings(data_dir, enabled):
    folder = Path(data_dir); folder.mkdir(parents=True, exist_ok=True)
    path = settings_file(folder, 'software-update.json', write=True); tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps({'auto_check': bool(enabled)}), encoding='utf-8')
    tmp.replace(path)


def prepare_install(candidate, digest, data_dir, version, *, restart=True):
    if sys.platform != 'win32' or not is_frozen():
        raise ValueError('源码模式不能替换 Python；请使用下载的独立 EXE，或通过 Git 更新源码')
    target = Path(sys.executable).resolve()
    candidate = Path(candidate).resolve()
    cache = (Path(data_dir) / 'updates').resolve()
    if not candidate.is_relative_to(cache / 'downloads'):
        raise ValueError('安装包不在已验证的下载目录内')
    if not re.fullmatch('[a-f0-9]{64}', digest) or file_sha256(candidate) != digest:
        raise ValueError('安装包发生变化，请重新下载')
    validate_executable(candidate)
    identity = uuid.uuid4().hex
    job = cache / 'jobs' / identity; job.mkdir(parents=True)
    helper = job / 'update-app.ps1'
    helper.write_text(asset('assets/update_app.ps1').read_text('utf-8-sig'), encoding='utf-8-sig')
    plan = dict(schema=1, pid=os.getpid(), target=str(target), candidate=str(candidate),
                cache=str(cache), sha256=digest, old_sha256=file_sha256(target),
                version=version, restart=restart, arguments=subprocess.list2cmdline(sys.argv[1:]),
                backup=str(target.parent / '.apurl-update-backups' / f'{target.stem}-{identity}.backup.exe'))
    path = job / 'plan.json'
    path.write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
    return path, helper


def launch_installer(plan, helper):
    powershell = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    return subprocess.Popen([str(powershell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                             '-WindowStyle', 'Hidden', '-File', str(helper), '-PlanFile', str(plan)],
                            cwd=str(Path(plan).parent), creationflags=subprocess.CREATE_NO_WINDOW)


def write_startup_ready(data_dir):
    marker = os.environ.pop('APURL_UPDATE_READY_FILE', '')
    if not marker:
        return
    path = Path(marker).resolve()
    allowed = (Path(data_dir) / 'updates' / 'jobs').resolve()
    if path.name != 'startup-ready.json' or not path.is_relative_to(allowed) or not path.parent.is_dir():
        return
    from . import __version__
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps({'version': __version__, 'pid': os.getpid()}), encoding='utf-8')
    temp.replace(path)
