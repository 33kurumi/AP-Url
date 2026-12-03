"""公共模板、应用设置与按 UID 隔离的档案目录；兼容旧平铺目录。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import uuid
from datetime import datetime

from .storage_lock import directory_lock


class DataLayoutError(RuntimeError):
    pass


TEMPLATE_NAMES = ('mappings.json', 'avatars.json', 'characters.json')
SETTING_NAMES = ('banners.json', 'characters.local.json', 'characters.wiki.json',
                 'ui_preferences.json', 'window-state.json', 'software-update.json', 'learned_names.json')


def account_dir(base, uid=''):
    if uid and (not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', uid) or uid == '_local'):
        raise DataLayoutError('UID 不能用作安全的账号目录名。')
    return Path(base) / 'user' / (uid or '_local')


def settings_file(base, name, *, write=False):
    base = Path(base)
    new, old = base / 'settings' / name, base / name
    if write:
        base.mkdir(parents=True, exist_ok=True)
        with directory_lock(base):
            _move_shared(old, new)
            new.parent.mkdir(parents=True, exist_ok=True)
        return new
    return new if new.exists() or not old.exists() else old


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _move_shared(old, new):
    if not old.is_file():
        return
    if new.exists():
        if _digest(old) != _digest(new):
            raise DataLayoutError(f'新旧目录存在不同内容，已保留两份，请核验：{old} / {new}')
        old.unlink()
    else:
        new.parent.mkdir(parents=True, exist_ok=True)
        old.replace(new)


def _migration_files(base, uid):
    suffix = f'.{uid}' if uid else ''
    files = []
    for kind in ('records', 'state'):
        old = base / f'{kind}{suffix}.json'
        if old.is_file():
            files.append((old, f'{kind}.json'))
        for backup in (base / 'backups').glob(f'{kind}{suffix}-*.json'):
            stamp = backup.name[len(f'{kind}{suffix}-'):]
            files.append((backup, f'backups/{kind}-{stamp}'))
    return files


def _checked_paths(base, account, item):
    source = (base / item['source']).resolve()
    target = (account / item['target']).resolve()
    if not source.is_relative_to(base.resolve()) or not target.is_relative_to(account.resolve()):
        raise DataLayoutError('迁移清单包含越界路径，已保留现场。')
    if source == base.resolve() or target == account.resolve():
        raise DataLayoutError('迁移清单路径不是文件，已保留现场。')
    return source, target


def _finish_migration(base, account):
    marker = account / '.migration.json'
    meta = json.loads(marker.read_bytes())
    if meta.get('schema') != 'apurl-account-migration' or not isinstance(meta.get('files'), list):
        raise DataLayoutError(f'无法确认账号迁移清单：{marker}')
    # 先核验全部来源与副本，再删旧文件；中途退出后可以按清单继续清理。
    for item in meta['files']:
        source, target = _checked_paths(base, account, item)
        if not target.is_file() or _digest(target) != item['sha256']:
            raise DataLayoutError(f'迁移副本校验失败，原始文件未清理：{target}')
        if source.exists() and _digest(source) != item['sha256']:
            raise DataLayoutError(f'迁移期间旧文件改变，保留新旧两份：{source}')
    for item in meta['files']:
        source, _ = _checked_paths(base, account, item)
        if source.exists():
            if _digest(source) != item['sha256']:
                raise DataLayoutError(f'清理前检测到旧文件改变，已保留：{source}')
            source.unlink()
    marker.unlink()


def _publish_stage(base, stage):
    marker = stage / '.migration.json'
    if not marker.exists():
        # 尚未生成完整清单的预备副本不影响旧档案；保留供核验。
        return
    meta = json.loads(marker.read_bytes())
    target = account_dir(base, meta['uid'])
    for item in meta['files']:
        source, staged = _checked_paths(base, stage, item)
        if not staged.is_file() or _digest(staged) != item['sha256'] or not source.exists() or _digest(source) != item['sha256']:
            raise DataLayoutError(f'预备迁移内容已改变，保留原档案与副本：{stage}')
    if target.exists():
        if any(target.iterdir()):
            raise DataLayoutError(f'账号目录已存在内容，未覆盖：{target}')
        target.rmdir()
    stage.replace(target)
    _finish_migration(base, target)


def migrate_layout(base, write_bytes):
    """持有目录锁后调用。成对档案经校验、发布整个目录后才清理旧副本。"""
    base = Path(base)
    users = base / 'user'
    if users.exists():
        for account in users.iterdir():
            if account.is_dir() and not account.name.startswith('.migrating-') and (account / '.migration.json').exists():
                _finish_migration(base, account)
        for stage in users.glob('.migrating-*'):
            _publish_stage(base, stage)
    uids = set()
    for kind in ('records', 'state'):
        if (base / f'{kind}.json').is_file():
            uids.add('')
        for path in base.glob(f'{kind}.*.json'):
            uids.add(path.name[len(kind) + 1:-5])
    # 没有现档案、仅剩旧备份时也按 UID 归档。
    pattern = re.compile(r'^(?:records|state)(?:\.([A-Za-z0-9_-]+))?-\d{8}-.*\.json$')
    for path in (base / 'backups').glob('*.json'):
        match = pattern.fullmatch(path.name)
        if match:
            uids.add(match[1] or '')
    for uid in sorted(uids):
        target = account_dir(base, uid)
        files = _migration_files(base, uid)
        if not files:
            continue
        if target.exists() and any(target.iterdir()):
            raise DataLayoutError(f'旧平铺档案与新账号目录同时存在，未合并或覆盖，请核验：{target}')
        users.mkdir(parents=True, exist_ok=True)
        stage = users / f'.migrating-{uuid.uuid4().hex}'
        stage.mkdir()
        manifest = {'schema': 'apurl-account-migration', 'uid': uid, 'files': []}
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        for source, relative in files:
            raw = source.read_bytes()
            staged = stage / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            write_bytes(staged, raw)
            stat = source.stat()
            os.utime(staged, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            manifest['files'].append({'source': source.relative_to(base).as_posix(),
                                      'target': relative, 'sha256': hashlib.sha256(raw).hexdigest()})
            if relative in ('records.json', 'state.json'):
                snapshot = f'backups/{Path(relative).stem}-layout-{stamp}.json'
                (stage / 'backups').mkdir(exist_ok=True)
                write_bytes(stage / snapshot, raw)
                manifest['files'].append({'source': source.relative_to(base).as_posix(),
                                          'target': snapshot, 'sha256': hashlib.sha256(raw).hexdigest()})
        write_bytes(stage / '.migration.json', json.dumps(manifest, ensure_ascii=False).encode('utf-8'))
        _publish_stage(base, stage)
    for name in TEMPLATE_NAMES:
        _move_shared(base / name, base / 'templates' / name)
    for name in SETTING_NAMES:
        _move_shared(base / name, base / 'settings' / name)
    try:
        (base / 'backups').rmdir()  # 只清理已迁空的目录，ZIP/人工保留文件不动。
    except OSError:
        pass
    from .paths import asset
    example = base / 'templates' / 'json-import-example.json'
    seed = asset('data/templates/json-import-example.json')
    if not example.exists() and seed.is_file():
        example.parent.mkdir(parents=True, exist_ok=True)
        write_bytes(example, seed.read_bytes())
