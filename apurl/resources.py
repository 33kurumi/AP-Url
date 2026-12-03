"""作者分发的公共数据包。仅包含词典、角色资料和头像，不包含个人档案。"""
import hashlib
import json
import re
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from .paths import data_dir as default_data_dir, asset


def resource_file(name, data_dir=None):
    base = Path(data_dir) if data_dir is not None else default_data_dir()
    try:
        active = json.loads((base / 'resources' / 'active.json').read_text('utf-8'))['pack']
        if re.fullmatch('[a-f0-9]{20}', active):
            path = base / 'resources' / 'packs' / active / name
            if path.is_file():
                return path
    except (OSError, ValueError, TypeError, KeyError):
        pass
    for candidate in (base / 'templates' / name, base / name,
                      asset('data/templates') / name, asset('data') / name):
        if candidate.exists():
            return candidate
    return asset('data/templates') / name


def export_resource_pack(data_dir, destination, *, prefer_local=False):
    from .characters import catalog
    from .banners import load_policy
    base = Path(data_dir)
    def source_file(name):
        local = base / 'templates' / name
        if not local.is_file():
            local = base / name
        return local if prefer_local and local.is_file() else resource_file(name, base)
    files = {'mappings.json': source_file('mappings.json').read_bytes()}
    characters = {}
    policy = load_policy(base)
    for name, info in catalog(base).items():
        if info.get('source') == '抽卡记录':
            continue
        characters[name] = {key: info[key] for key in ['stars', 'wiki_title', 'suggested_classification', 'release_date', 'id'] if key in info}
        stars = policy.get('roles', {}).get(name, {}).get('stars')
        if stars in (4, 5):
            characters[name]['stars'] = stars
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    defaults = {name: {key: info[key] for key in ['stars', 'classification', 'standard_since'] if key in info}
                for name, info in policy.get('roles', {}).items() if name in characters}
    files['characters.json'] = json.dumps(dict(updated_at=now, characters=characters,
        defaults={'roles': defaults}), ensure_ascii=False, indent=2).encode('utf-8')
    index_path = source_file('avatars.json')
    avatars = json.loads(index_path.read_text('utf-8')) if index_path.exists() else {}
    for name, info in avatars.items():
        if not isinstance(info, dict):
            continue
        rel = str(info.get('file', ''))
        parts = PurePosixPath(rel)
        if rel and len(parts.parts) == 2 and parts.parts[0] == 'avatars' and parts.suffix.lower() in ('.png', '.jpg', '.webp'):
            candidates = [index_path.parent / rel, base / rel]
            source = next((p for p in candidates if p.is_file()), None)
            if source:
                files[rel] = source.read_bytes()
    files['avatars.json'] = json.dumps(avatars, ensure_ascii=False, indent=2).encode('utf-8')
    manifest = dict(schema='apurl-public-resources', schema_version=1, version=now,
                    files={name: hashlib.sha256(content).hexdigest() for name, content in files.items()})
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        for name, content in files.items():
            archive.writestr(name, content)
    return dict(characters=len(characters), images=sum(name.startswith('avatars/') for name in files), files=len(files))


def import_resource_pack(data_dir, archive_path, *, archive_sha256=None):
    base = Path(data_dir) / 'resources'
    packs = base / 'packs'
    packs.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        if len(names) > 2000 or len(names) != len(set(names)) or sum(i.file_size for i in archive.infolist()) > 100 * 1024 * 1024:
            raise ValueError('资源包过大或包含重复文件')
        raw = archive.read('manifest.json')
        manifest = json.loads(raw)
        if manifest.get('schema') != 'apurl-public-resources' or manifest.get('schema_version') != 1:
            raise ValueError('不是兼容的 AP-Url 公共资源包')
        expected = manifest.get('files', {})
        if set(names) != {'manifest.json', *expected}:
            raise ValueError('资源包文件与清单不一致')
        for name, digest in expected.items():
            path = PurePosixPath(name)
            allowed = name in ('mappings.json', 'characters.json', 'avatars.json') or (
                len(path.parts) == 2 and path.parts[0] == 'avatars' and path.suffix.lower() in ('.png', '.jpg', '.webp'))
            if not allowed or path.is_absolute() or '..' in path.parts or '\\' in name:
                raise ValueError('资源包包含非法路径或非公共数据')
            content = archive.read(name)
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError(f'文件校验失败：{name}')
            if name.endswith('.json') and not isinstance(json.loads(content), dict):
                raise ValueError(f'元数据格式错误：{name}')
        if not {'mappings.json', 'characters.json', 'avatars.json'} <= set(expected):
            raise ValueError('资源包缺少必要文件')
        mapping = json.loads(archive.read('mappings.json'))
        if not all(isinstance(mapping.get(k), dict) for k in ['items', 'pools', 'categories']):
            raise ValueError('词典结构无效')
        characters = json.loads(archive.read('characters.json'))
        if not isinstance(characters.get('characters'), dict) or not isinstance(characters.get('defaults', {}).get('roles', {}), dict):
            raise ValueError('角色目录或默认分类结构无效')
        identity = hashlib.sha256(raw).hexdigest()[:20]
        target = packs / identity
        if not target.exists():
            with tempfile.TemporaryDirectory(prefix='staging-', dir=packs) as folder:
                root = Path(folder)
                for name in expected:
                    path = root.joinpath(*PurePosixPath(name).parts)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(archive.read(name))
                root.rename(target)
        active = base / 'active.json'
        temporary = active.with_suffix('.tmp')
        temporary.write_text(json.dumps(dict(pack=identity, version=manifest.get('version'),
                                            archive_sha256=archive_sha256)), encoding='utf-8')
        temporary.replace(active)
    return manifest.get('version', identity)
