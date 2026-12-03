"""已核验 OCR 按位置/顺序对齐；名称纠错不增加抽数，滚动窗口不删除档案。

JSON 与旧低层入口仍兼容指纹计数，但不会凭该计数把旧 OCR 标记为顺序可信。
"""
from __future__ import annotations

import hashlib
import copy
import json
import os
import shutil
import uuid
from functools import wraps
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .models import Record, VALID_STARS
from .storage_lock import directory_lock
from .data_layout import account_dir, migrate_layout, DataLayoutError


class StateCorruptError(RuntimeError):
    """状态文件损坏或修订号不一致；禁止静默当成空状态继续覆盖。"""


class StoreConflictError(StateCorruptError):
    """读取后档案发生变化，拒绝用旧快照覆盖新版本。"""


class _ArchiveDocument(dict):
    """仅在内存保留读取时的文件指纹，不增加 JSON 字段。"""
    def __init__(self, value, token):
        super().__init__(value)
        self._storage_token = token


def _locked(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with directory_lock(self.dir):
            if method.__name__ in {'load', 'load_state', 'file_hashes', 'backup', 'save_state'}:
                # 长期存在的 Store 也可能遇到另一进程中断，不能只在构造时恢复。
                self.recover_pending()
            return method(self, *args, **kwargs)
    return call


class Store:
    _active_transactions = set()

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.last_backup: Path | None = None
        self.last_recovery = ''
        with directory_lock(self.dir):
            self.recover_pending()
            try:
                migrate_layout(self.dir, self._write_bytes)
            except (DataLayoutError, OSError, ValueError, KeyError) as exc:
                raise StateCorruptError(f'数据目录迁移未完成，已保留原始文件：{exc}') from exc

    @_locked
    def available_uids(self) -> list[str]:
        """最近写入的账号优先，重启工具后自动展示已有档案。"""
        accounts = []
        root = self.dir / 'user'
        for folder in root.iterdir() if root.exists() else []:
            if not folder.is_dir() or folder.name == '_local' or folder.name.startswith('.'):
                continue
            candidates = [p for p in (folder / 'records.json', folder / 'state.json') if p.is_file()]
            if not candidates:
                candidates = list((folder / 'backups').glob('records*.json'))
            if candidates:
                accounts.append((max(p.stat().st_mtime for p in candidates), folder.name))
        return [uid for _, uid in sorted(accounts, reverse=True)]

    # ---------- 路径 ----------
    def records_path(self, uid: str = "") -> Path:
        return account_dir(self.dir, uid) / 'records.json'

    def state_path(self, uid: str = "") -> Path:
        return account_dir(self.dir, uid) / 'state.json'

    def backups_dir(self, uid: str = '') -> Path:
        return account_dir(self.dir, uid) / 'backups'

    # ---------- 读写 ----------
    @_locked
    def load(self, uid: str = "") -> dict:
        p = self.records_path(uid)
        raw = p.read_bytes() if p.exists() else None
        value = json.loads(raw) if raw is not None else {
            "schema": "lsxy-gacha-ocr", "schema_version": 1, "uid": uid, "records": []}
        if not isinstance(value, dict):
            raise StateCorruptError(f'档案应为 JSON 对象：{p}')
        return _ArchiveDocument(value, {'records': self._hash_bytes(raw) if raw is not None else None,
                                        'state': self._file_hash(self.state_path(uid))})

    @_locked
    def file_hashes(self, uid: str = "") -> dict:
        return {'records': self._file_hash(self.records_path(uid)),
                'state': self._file_hash(self.state_path(uid))}

    @staticmethod
    def _revision(doc):
        try:
            value = int(doc.get('storage_revision', 0) or 0)
            if value < 0:
                raise ValueError
            return value
        except (TypeError, ValueError) as exc:
            raise StateCorruptError('存储修订号无效，请核验档案或恢复成对备份。') from exc

    @staticmethod
    def _update_counts(doc, state):
        from .models import POOL_CATEGORIES
        from collections import Counter
        if not isinstance(doc.get('records'), list) or not all(isinstance(r, dict) for r in doc['records']):
            raise StateCorruptError('records 必须是记录对象数组。')
        if not isinstance(state.setdefault('pools', {}), dict):
            raise StateCorruptError('state.pools 必须是对象。')
        counts = Counter(r.get('pool_category') for r in doc['records'])
        for pool in set(POOL_CATEGORIES) | set(state['pools']) | {p for p in counts if p}:
            info = state['pools'].setdefault(pool, {})
            if not isinstance(info, dict):
                raise StateCorruptError('state.pools 中的卡池信息必须是对象。')
            info['count'] = counts[pool]

    @staticmethod
    def _json_bytes(value: dict) -> bytes:
        return json.dumps(value, ensure_ascii=False, indent=1).encode('utf-8')

    @staticmethod
    def _hash_bytes(value: bytes) -> str:
        return hashlib.sha256(value).hexdigest()

    @classmethod
    def _file_hash(cls, path: Path) -> str | None:
        return cls._hash_bytes(path.read_bytes()) if path.exists() else None

    @staticmethod
    def _write_bytes(path: Path, value: bytes) -> None:
        """写临时文件并刷盘后原子替换；临时名避免两个写入者共用 .tmp。"""
        tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
        try:
            with tmp.open('wb') as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    def _write_json(self, path: Path, value: dict) -> None:
        self._write_bytes(path, self._json_bytes(value))

    def save(self, doc: dict, uid: str = "") -> Path:
        """兼容旧调用；正式档案始终连同当前 state 一起更新。"""
        return self.save_pair(doc, None, uid)

    @_locked
    def save_pair(self, doc: dict, state: dict | None, uid: str = "") -> Path:
        """一次逻辑提交 records/state；中途退出后在下次打开 Store 时恢复一致版本。

        日常文件路径不变。事务目录同时保留两份完整新文件、旧文件哈希和备份位置；
        只有新文件写完整且旧文件备份成功后才替换正式文件。
        """
        self.recover_pending()
        old = self.file_hashes(uid)
        expected = getattr(doc, '_storage_token', None)
        if expected is not None and old != expected:
            raise StoreConflictError('读取后档案或状态已改变，请重新加载后再保存，未覆盖新内容。')
        current = self.load(uid)
        current_state = self.load_state(uid)
        for candidate in (doc, state):
            if candidate is not None and 'storage_revision' in candidate and self._revision(candidate) != self._revision(current):
                raise StoreConflictError('保存的修订号已经过期，请重新加载档案，未覆盖新内容。')
        revision = max(self._revision(current), self._revision(current_state)) + 1
        record_doc = dict(doc)
        state_doc = copy.deepcopy(current_state if state is None else state)
        record_doc['storage_revision'] = state_doc['storage_revision'] = revision
        state_doc['uid'] = uid
        self._update_counts(record_doc, state_doc)
        return self._commit_pair(record_doc, state_doc, uid, old)

    @_locked
    def restore_pair(self, doc: dict, state: dict | None, uid: str = "", *, expected_hashes=None) -> Path:
        """显式恢复有效备份；原始损坏文件先按字节备份，不要求它们能被解析。"""
        self.recover_pending()
        if not isinstance(doc, dict) or str(doc.get('uid', '')) != uid:
            raise StateCorruptError('备份 UID 与目标档案不一致。')
        record_revision = self._revision(doc)
        if state is None:
            if record_revision:
                raise StateCorruptError('此备份使用成对修订号，请选择带有同批 state 的完整备份。')
            state = {'uid': uid, 'pools': {}}
        if not isinstance(state, dict) or str(state.get('uid', uid)) != uid:
            raise StateCorruptError('备份 state 格式或 UID 不一致。')
        if self._revision(state) != record_revision:
            raise StateCorruptError('备份 records/state 修订号不一致，未恢复。')
        old = self.file_hashes(uid)
        if expected_hashes is not None and old != expected_hashes:
            raise StoreConflictError('选择备份后当前档案或状态发生变化，请重新预览，未覆盖新内容。')
        revisions = [record_revision]
        for path in (self.records_path(uid), self.state_path(uid)):
            try:
                value = json.loads(path.read_bytes())
                if isinstance(value, dict):
                    revisions.append(self._revision(value))
            except (OSError, ValueError, StateCorruptError):
                pass
        record_doc, state_doc = copy.deepcopy(dict(doc)), copy.deepcopy(state)
        record_doc['storage_revision'] = state_doc['storage_revision'] = max(revisions) + 1
        self._update_counts(record_doc, state_doc)
        return self._commit_pair(record_doc, state_doc, uid, old)

    def _commit_pair(self, record_doc, state_doc, uid, old):
        # 调用方必须持有目录锁；同线程的嵌套只读 Store 不能回收活动事务。
        records_path = self.records_path(uid)
        state_path = self.state_path(uid)
        records_path.parent.mkdir(parents=True, exist_ok=True)
        record_bytes = self._json_bytes(record_doc)
        state_bytes = self._json_bytes(state_doc)
        if self.file_hashes(uid) != old:
            raise StoreConflictError('保存前检测到外部修改，请重新加载，未覆盖新内容。')
        new = {'records': self._hash_bytes(record_bytes),
               'state': self._hash_bytes(state_bytes)}
        root = self.dir / '.transactions'
        root.mkdir(exist_ok=True)
        transaction = root / uuid.uuid4().hex
        transaction.mkdir()
        meta_path = transaction / 'meta.json'
        meta = {'schema': 'apurl-store-transaction', 'version': 1, 'uid': uid,
                'include_state': True, 'layout': 2, 'old': old, 'new': new,
                'backups': {'records': None, 'state': None}}
        transaction_key = transaction.resolve()
        self._active_transactions.add(transaction_key)
        try:
            self._write_bytes(transaction / 'records.json', record_bytes)
            self._write_bytes(transaction / 'state.json', state_bytes)
            self._write_json(meta_path, meta)
            had_state = state_path.exists()
            self.last_backup = self.backup(uid)
            if self.last_backup is not None:
                meta['backups']['records'] = str(self.last_backup.relative_to(self.dir))
                if had_state:
                    stamp = self.last_backup.stem[len(records_path.stem) + 1:]
                    state_backup = self.backups_dir(uid) / f'{state_path.stem}-{stamp}.json'
                    if not state_backup.exists():
                        raise OSError('state 备份缺失，未替换正式文件')
                    meta['backups']['state'] = str(state_backup.relative_to(self.dir))
            elif had_state:
                # records 缺失时仍保全孤立 state，显式恢复不丢失故障现场。
                backup_dir = self.backups_dir(uid)
                backup_dir.mkdir(parents=True, exist_ok=True)
                state_backup = backup_dir / f'{state_path.stem}-{datetime.now():%Y%m%d-%H%M%S-%f}.json'
                shutil.copy2(state_path, state_backup)
                meta['backups']['state'] = str(state_backup.relative_to(self.dir))
                self.last_backup = state_backup
            self._write_json(meta_path, meta)
            if self.file_hashes(uid) != old:
                raise StoreConflictError('备份后检测到外部修改，已保留现场，未替换正式文件。')
            for key in ('records', 'state'):
                if old[key] is not None:
                    backup_name = meta['backups'][key]
                    if not backup_name or self._file_hash(self.dir / backup_name) != old[key]:
                        raise StoreConflictError('备份内容与读取快照不同，未替换正式文件。')
            (transaction / 'records.json').replace(records_path)
            if self._file_hash(state_path) != old['state']:
                raise StoreConflictError('records 写入后 state 出现外部修改，已保留事务，请核验。')
            (transaction / 'state.json').replace(state_path)
            if self.file_hashes(uid) != new:
                raise OSError('保存后校验失败，将按事务记录恢复')
        except Exception:
            # 先确认落盘结果，再向调用方报告原错误；绝不盲目重放写入。
            self._active_transactions.discard(transaction_key)
            self.recover_pending()
            raise
        else:
            shutil.rmtree(transaction)
            try:
                root.rmdir()
            except OSError:
                pass
        finally:
            self._active_transactions.discard(transaction_key)
        return records_path

    def _restore_pair(self, meta: dict, records_path: Path, state_path: Path) -> None:
        """仅在已知半提交且新临时文件不可用时回滚；意外的新修改绝不覆盖。"""
        for key, target in (('records', records_path), ('state', state_path)):
            old_hash = meta['old'].get(key)
            backup_name = meta.get('backups', {}).get(key)
            if old_hash is None:
                target.unlink(missing_ok=True)
                continue
            if not backup_name:
                raise StateCorruptError('事务缺少旧文件备份，已保留现场，请从 data/backups 人工恢复。')
            backup = self.dir / backup_name
            if self._file_hash(backup) != old_hash:
                raise StateCorruptError(f'备份校验失败：{backup}')
            self._write_bytes(target, backup.read_bytes())

    @_locked
    def recover_pending(self) -> None:
        root = self.dir / '.transactions'
        if not root.exists():
            return
        for meta_path in sorted(root.glob('*/meta.json')):
            transaction = meta_path.parent
            if transaction.resolve() in self._active_transactions:
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding='utf-8'))
                if meta.get('schema') != 'apurl-store-transaction' or not isinstance(meta.get('uid'), str):
                    raise ValueError('未知事务格式')
            except (OSError, ValueError) as exc:
                raise StateCorruptError(f'无法读取存储事务：{meta_path}；已保留现场。') from exc
            if meta.get('layout') == 2:
                records_path = self.records_path(meta['uid'])
                state_path = self.state_path(meta['uid'])
            else:
                # 先完成旧目录中断事务，再迁移到按 UID 的新目录。
                suffix = f".{meta['uid']}" if meta['uid'] else ''
                account_dir(self.dir, meta['uid'])  # 同样校验 UID，不信任清单中的路径片段。
                records_path = self.dir / f'records{suffix}.json'
                state_path = self.dir / f'state{suffix}.json'
            include_state = bool(meta.get('include_state'))
            old, new = meta['old'], meta['new']
            current_records = self._file_hash(records_path)
            current_state = self._file_hash(state_path) if include_state else None
            if current_records == new['records'] and (not include_state or current_state == new['state']):
                self.last_recovery = f'确认完整写入：{records_path.name}'
            elif current_records == old['records'] and (not include_state or current_state == old['state']):
                self.last_recovery = f'保留完整旧版本：{records_path.name}'
            elif include_state and current_records == new['records'] and current_state == old['state']:
                pending_state = transaction / 'state.json'
                if pending_state.exists() and self._file_hash(pending_state) == new['state']:
                    pending_state.replace(state_path)
                    if self._file_hash(state_path) != new['state']:
                        raise StateCorruptError('恢复 state 后校验失败，事务现场已保留。')
                    self.last_recovery = f'完成 records/state 成对恢复：{records_path.name}'
                else:
                    self._restore_pair(meta, records_path, state_path)
                    if (self._file_hash(records_path) != old['records']
                            or self._file_hash(state_path) != old['state']):
                        raise StateCorruptError('成对备份回滚后校验失败，事务现场已保留。')
                    self.last_recovery = f'从成对备份恢复：{records_path.name}'
            else:
                raise StateCorruptError(
                    f'检测到事务期间的外部修改或未知组合：{records_path.name}。'
                    '为避免覆盖新修改，已保留事务和备份，请人工核验。')
            shutil.rmtree(transaction)
        try:
            root.rmdir()
        except OSError:
            pass


    @_locked
    def backup(self, uid: str = "") -> Path | None:
        p = self.records_path(uid)
        if not p.exists():
            return None
        folder = self.backups_dir(uid)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = f'{datetime.now():%Y%m%d-%H%M%S-%f}'
        target = folder / f"{p.stem}-{stamp}.json"
        shutil.copy2(p, target)
        state = self.state_path(uid)
        if state.exists():
            shutil.copy2(state, folder / f'{state.stem}-{stamp}.json')
        return target

    def latest_scan_counts(self, uid: str | None = None) -> dict[str, int]:
        """兼容旧状态文件：从成功完整扫描的日志读取扫描行数，用于提示差异。"""
        import re
        result = {}
        for path in sorted((self.dir / "debug").glob("session-*.log"), reverse=True):
            text = path.read_text(encoding='utf-8')
            text = re.sub(r'(?m)^\d{4}-\d{2}-\d{2}T\S+\s+\[(?:INFO|WARN|ERROR)\]\s?', '', text)
            account = re.search(r'读到 UID (\d+)', text)
            if uid is not None and (account[1] if account else '') != uid:
                continue
            for category, count in re.findall(r"^\s*(.+?)：共采集 (\d+) 行，.*停止原因 last_page（已到最后一页）", text, re.M):
                result.setdefault(category.strip(), int(count))
        return result

    def reconcile_pool(self, old: list[dict], new: list[Record], pool: str):
        """已核验档案按结束点对齐并保留旧序号；首次主动校准旧格式才处理时间范围。"""
        from collections import Counter
        if any(r.source == 'ocr' and (r.stars not in VALID_STARS or r.gold_conflict or r.rarity_unverified) for r in new):
            from .draw_sequence import SequenceConflict
            raise SequenceConflict('完整校准存在未确认的五星或星级证据，本池不覆盖，请复核。')
        if not new or any(not r.time for r in new):
            raise ValueError("完整校准需要每条记录均有有效时间")
        old_pool = [r for r in old if r.get('pool_category') == pool]
        if old_pool and all(r.get('draw_index') for r in old_pool) and all(r.position_verified for r in new):
            from .draw_sequence import aligned_increment
            fresh, updates = aligned_increment(old_pool, new, complete_window=True)
            corrected = sum(any(row.get(key) != previous.get(key) for key in ('name', 'stars', 'type'))
                            for previous in old_pool if (row := updates.get(previous['draw_index'])) is not None)
            # 当前窗口仅是历史的一段；未出现的更老序号全部保留，含窗口边界同一分钟的记录。
            retained = [updates.get(r.get('draw_index'), r) if r.get('pool_category') == pool else r for r in old]
            return fresh + retained, len(fresh), corrected
        low, high = min(r.time for r in new), max(r.time for r in new)
        previous = [r for r in old if r.get("pool_category") == pool and low <= r.get("time", "") <= high]
        retained = [r for r in old if r not in previous]
        manual = [dict(r) for r in previous if r.get("source") == "json"]
        sequenced = bool(new) and all(r.position_verified for r in new)
        if sequenced:
            from .draw_sequence import validate_positions, rank, SequenceConflict
            validate_positions(new)
            if old_pool:
                from datetime import timedelta, timezone
                cutoff = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None) - timedelta(days=180)
                if datetime.strptime(low, '%Y-%m-%d %H:%M') <= cutoff + timedelta(days=1):
                    raise SequenceConflict('旧档案没有可信序号，当前扫描接近180天截断边界，不能按时间覆盖旧记录。请先核验断档。')
            if rank(new[0]) != 1:
                raise SequenceConflict('完整校准未从第1页开始，不能建立抽卡序号。')
            older = [r for r in old if r.get('pool_category') == pool and r.get('time', '') < low]
            base = max((int(r.get('draw_index', 0)) for r in older), default=0) or len(older)
            trusted = {r['draw_index']: r for r in old if r.get('pool_category') == pool and r.get('draw_index')}
            for i, row in enumerate(new):
                row.draw_index = base + len(new) - i
                known = trusted.get(row.draw_index)
                if known and (known.get('time') != row.time or (known.get('stars') == 5) != (row.stars == 5)):
                    raise SequenceConflict('已确认的抽卡序号或五星位置与新扫描冲突，本池不覆盖，请复核五星所在页。')
                if known and row.suspect and not known.get('suspect'):
                    row.name = known['name']
        budget = Counter(self._fp(r) for r in manual)
        snapshot = []
        for r in new:
            if budget[r.fingerprint]:
                budget[r.fingerprint] -= 1
                if sequenced:
                    manual_matches = [item for item in manual if self._fp(item) == r.fingerprint and not item.get('_snapshot_matched')]
                    if manual_matches:
                        manual_matches[0].update(draw_index=r.draw_index, position_verified=True, _snapshot_matched=True)
            else:
                snapshot.append(r.to_dict())
        old_budget = Counter(self._fp(r) for r in previous)
        new_budget = Counter(r.fingerprint for r in new)
        added = sum((new_budget - old_budget).values())
        removed = sum((old_budget - new_budget).values())
        for item in manual:
            item.pop('_snapshot_matched', None)
        return snapshot + manual + retained, added, removed

    @_locked
    def load_state(self, uid: str = "") -> dict:
        p = self.state_path(uid)
        record_revision = self._revision(self.load(uid))
        if not p.exists():
            if record_revision:
                raise StateCorruptError('已使用成对修订号的档案缺少 state，请恢复同一组备份。')
            return {"uid": uid, "last_import_at": "", "pools": {}}
        try:
            state = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StateCorruptError(f'状态文件损坏：{p}；请先从 data/backups 恢复，未按空状态继续。') from exc
        if not isinstance(state, dict):
            raise StateCorruptError(f'状态文件格式错误：{p}；请先从 data/backups 恢复。')
        state_revision = self._revision(state)
        if record_revision != state_revision:
            raise StateCorruptError(
                f'records/state 修订号不一致（{record_revision}/{state_revision}）；'
                '请重新打开工具完成事务恢复，或从同一组备份恢复。')
        return state

    @_locked
    def save_state(self, state: dict, uid: str = "") -> Path:
        """兼容只需更新诊断状态的旧入口；档案修改应使用 save_pair。"""
        p = self.state_path(uid)
        self.load_state(uid)  # 不以诊断状态更新掩盖现有损坏。
        doc = self.load(uid)
        value = copy.deepcopy(state)
        if self._revision(doc):
            value['storage_revision'] = self._revision(doc)
        self._update_counts(doc, value)
        p.parent.mkdir(parents=True, exist_ok=True)
        self._write_json(p, value)
        return p

    # ---------- 增量合并 ----------
    @staticmethod
    def _fp(r: dict | Record) -> str:
        if isinstance(r, Record):
            return r.fingerprint
        return f'{r.get("time","")}|{r.get("type","")}|{r.get("name","")}|{r.get("stars",0)}'

    def merge_pool(self, old: list[dict], new: list[Record], pool: str) -> tuple[list[dict], int, bool]:
        """已核验 OCR 按唯一序列对齐，只更新原位置属性和追加真正的新前缀。

        外部 JSON/无位置旧入口保留计数配额兼容；不把它提升为可信 OCR 顺序。
        返回 (合并后的列表, 新增条数, 是否重叠)。
        """
        from collections import Counter

        if any(r.source == 'ocr' and (r.stars not in VALID_STARS or r.gold_conflict or getattr(r, 'rarity_unverified', False) or not r.time)
               for r in new):
            from .draw_sequence import SequenceConflict
            raise SequenceConflict('OCR 时间或五星证据未确认，本页不合并；请校正或补采后再导入。')
        old_pool = [r for r in old if r.get("pool_category") == pool]
        if any(r.get('draw_index') for r in old_pool) and any(r.source == 'ocr' for r in new) and not all(r.position_verified for r in new):
            from .draw_sequence import SequenceConflict
            raise SequenceConflict('新 OCR 缺少可靠位置，不修改已确认序号与出金间隔。请核验页面。')
        if new and all(r.source == 'ocr' for r in new) and any(r.position_verified for r in new):
            from .draw_sequence import aligned_increment
            fresh, updates = aligned_increment(old_pool, new)
            retained = [updates.get(r.get('draw_index'), r) if r.get('pool_category') == pool else r for r in old]
            return fresh + retained, len(fresh), len(fresh) < len(new)
        budget = Counter(self._fp(r) for r in old_pool)

        fresh: list[Record] = []
        for r in new:
            fp = self._fp(r)
            if budget[fp] > 0:
                budget[fp] -= 1
                continue
            fresh.append(r)

        # 新记录在前，保持「新 → 旧」的顺序
        merged = [r.to_dict() for r in fresh] + old
        return merged, len(fresh), len(fresh) < len(new)

    def apply(self, doc: dict, pages_by_pool: dict[str, list[Record]], uid: str = "",
              full_scan_pools: set[str] | None = None) -> dict:
        """把各池结果写进文档，返回统计。"""
        has_scan_status = full_scan_pools is not None
        full_scan_pools = full_scan_pools or set()
        total_new = 0
        detail = {}
        records = doc.get("records", [])
        for pool, rows in pages_by_pool.items():
            if not rows:
                detail[pool] = {"new": 0, "total": sum(1 for r in records if r.get("pool_category") == pool)}
                continue
            corrected = 0
            if pool in full_scan_pools:
                records, added, corrected = self.reconcile_pool(records, rows, pool)
                overlapped = bool(doc.get("records"))
            else:
                records, added, overlapped = self.merge_pool(records, rows, pool)
            total_new += added
            detail[pool] = {
                "new": added,
                "total": sum(1 for r in records if r.get("pool_category") == pool),
                "overlap": overlapped,
                "reconciled": corrected,
                "full_scan": pool in full_scan_pools if has_scan_status else not overlapped,
            }
        doc["records"] = records
        doc["uid"] = uid or doc.get("uid", "")
        doc["exported_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        doc["engine"] = doc.get("engine", {"ocr": "PP-OCRv4", "runtime": "rapidocr_onnxruntime"})
        return {"doc": doc, "new": total_new, "detail": detail}
