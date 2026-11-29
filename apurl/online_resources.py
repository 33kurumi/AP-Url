"""作者发布 GitHub 公共资料，用户显式点击下载；不访问个人档案。"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .resources import export_resource_pack, import_resource_pack

DEFAULT_MANIFEST_URL = 'https://raw.githubusercontent.com/33kurumi/AP-Url/main/public-data/manifest.json'
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
GITHUB_HOSTS = {'raw.githubusercontent.com', 'github.com', 'objects.githubusercontent.com',
                'release-assets.githubusercontent.com'}


def _github_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname not in GITHUB_HOSTS or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError('公共资料地址必须使用 GitHub 的 HTTPS 地址')
    return url


class _GithubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _github_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_github(url, limit):
    request = urllib.request.Request(_github_url(url), headers={'User-Agent': 'AP-Url-resource-updater/1', 'Cache-Control': 'no-cache'})
    opener = urllib.request.build_opener(_GithubRedirect())
    with opener.open(request, timeout=25) as response:
        content = response.read(limit + 1)
    if len(content) > limit:
        raise ValueError('公共资料下载超过大小限制')
    return content


def publish_resources(data_dir, output_dir):
    """生成可提交的 manifest + 不可变 ZIP，不提交、不上传 GitHub。"""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        archive = Path(folder) / 'resources.zip'
        counts = export_resource_pack(data_dir, archive, prefer_local=True)
        content = archive.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        with zipfile.ZipFile(archive) as zipped:
            version = json.loads(zipped.read('manifest.json'))['version']
        filename = f'resources-{digest[:20]}.zip'
        (output / filename).write_bytes(content)
        manifest = dict(schema='apurl-resource-update', schema_version=1, version=version,
                        file=filename, sha256=digest, size=len(content), **counts)
        temporary = output / 'manifest.json.tmp'
        temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(output / 'manifest.json')
    return manifest


def update_resources(data_dir, manifest_url=DEFAULT_MANIFEST_URL, *, fetch=None):
    """全部校验完成后激活。失败时旧公共资料仍可用，个人记录/规则不变。"""
    fetch = fetch or fetch_github
    _github_url(manifest_url)
    raw = fetch(manifest_url, 64 * 1024)
    if len(raw) > 64 * 1024:
        raise ValueError('更新清单过大')
    manifest = json.loads(raw)
    if manifest.get('schema') != 'apurl-resource-update' or manifest.get('schema_version') != 1:
        raise ValueError('更新清单版本不兼容')
    filename, digest, size = manifest.get('file', ''), manifest.get('sha256', ''), manifest.get('size')
    if not isinstance(filename, str) or not re.fullmatch(r'resources-[a-f0-9]{20}\.zip', filename):
        raise ValueError('更新包文件名无效')
    if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('更新包校验值无效')
    if type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES:
        raise ValueError('更新包大小无效')
    if not isinstance(manifest.get('version'), str) or not manifest['version']:
        raise ValueError('更新版本为空')
    try:
        active = json.loads((Path(data_dir) / 'resources' / 'active.json').read_text('utf-8'))
        if active.get('archive_sha256') == digest and re.fullmatch('[a-f0-9]{20}', active.get('pack', '')):
            root = Path(data_dir) / 'resources' / 'packs' / active['pack']
            if all((root / n).is_file() for n in ('mappings.json', 'characters.json', 'avatars.json')):
                return dict(updated=False, version=manifest['version'])
    except (OSError, ValueError, TypeError):
        pass
    content = fetch(_github_url(urllib.parse.urljoin(manifest_url, filename)), size)
    if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
        raise ValueError('下载包校验失败，请稍后重试')
    with tempfile.TemporaryDirectory() as folder:
        archive = Path(folder) / filename
        archive.write_bytes(content)
        with zipfile.ZipFile(archive) as zipped:
            if zipped.getinfo('manifest.json').file_size > 512 * 1024:
                raise ValueError('包内清单过大')
            if json.loads(zipped.read('manifest.json')).get('version') != manifest['version']:
                raise ValueError('更新清单与包内版本不一致')
        version = import_resource_pack(data_dir, archive, archive_sha256=digest)
    return dict(updated=True, version=version)
