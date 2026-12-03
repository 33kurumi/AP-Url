"""本轮识别证据与结果视图：保存已读位置，未知字段不冒充已确认历史。"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from .data_layout import account_dir
from .models import Record, VALID_STARS
from .storage_lock import directory_lock


def known_rarity(row):
    get = row.get if isinstance(row, dict) else lambda key, default=None: getattr(row, key, default)
    return get('stars') in VALID_STARS and not get('gold_conflict', False) and not get('rarity_unverified', False)


def valid_time(value):
    try:
        datetime.strptime(value, '%Y-%m-%d %H:%M')
        return bool(value)
    except (ValueError, TypeError):
        return False


def repair_from_archive(old, rows, *, complete=False):
    """唯一位置对齐后，用原位置的可靠属性补缺；不凭相似名字猜新增。"""
    if not old or not rows or any(not row.get('draw_index') for row in old):
        return rows, 0
    old = sorted(old, key=lambda row: row['draw_index'], reverse=True)
    if [row['draw_index'] for row in old] != list(range(old[0]['draw_index'], old[0]['draw_index'] - len(old), -1)):
        return rows, 0
    def compatible(new, previous):
        if valid_time(new.time) and new.time != previous.get('time'):
            return False
        return not (known_rarity(new) and known_rarity(previous)
                    and (new.stars == 5) != (previous['stars'] == 5))
    offsets = set()
    if complete and len(rows) == len(old) and all(compatible(a, b) for a, b in zip(rows, old)):
        cutoff = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None) - timedelta(days=179)
        if all(valid_time(row.get('time')) and datetime.strptime(row['time'], '%Y-%m-%d %H:%M') > cutoff for row in old):
            offsets.add(0)
    minimum = min(5, len(old))
    for offset in range(max(0, len(rows) - minimum + 1)):
        overlap = rows[offset:]
        if len(overlap) > len(old):
            continue
        anchors = [row.time for row in overlap if valid_time(row.time)]
        if len(anchors) < minimum or len(set(anchors)) < 2:
            continue
        if all(compatible(row, previous) for row, previous in zip(overlap, old)):
            offsets.add(offset)
    if len(offsets) != 1:
        return rows, 0
    result, corrected = copy.deepcopy(rows), 0
    offset = offsets.pop()
    for row, previous in zip(result[offset:], old):
        changed = False
        if not valid_time(row.time) and valid_time(previous.get('time')):
            row.time, changed = previous['time'], True
        if not known_rarity(row) and known_rarity(previous):
            row.stars = previous['stars']
            row.gold_conflict = row.rarity_unverified = False
            changed = True
        if (not row.name or row.suspect) and previous.get('name'):
            row.name, changed = previous['name'], True
        row.type = row.type or previous.get('type', '')
        row.pool_name = row.pool_name or previous.get('pool_name', '')
        if changed:
            row.suspect = not (known_rarity(row) and valid_time(row.time))
            corrected += 1
    return result, corrected


class ScanEvidence:
    def __init__(self):
        self.pages = {}
        self.conflicts = set()
        self.ambiguous = set()

    def observe(self, pool, page, meta):
        position = meta.get('page_position')
        if not position or not pool:
            return page
        current, total = position
        count_ok = bool(meta.get('row_count_verified', bool(page.rows)))
        count_ok = count_ok and (len(page.rows) == 5 if current < total else 1 <= len(page.rows) <= 5)
        key = (pool, current)
        incoming = copy.deepcopy(page.rows)
        previous = self.pages.get(key)
        if previous:
            if previous['total'] != total:
                self.conflicts.add(pool)
            if len(previous['rows']) == len(incoming):
                for i, (old, new) in enumerate(zip(previous['rows'], incoming)):
                    if known_rarity(old) and known_rarity(new) and (old.stars == 5) != (new.stars == 5):
                        self.ambiguous.add((key, i))
                        new.stars = 0
                        new.gold_conflict = new.rarity_unverified = True
                    elif not known_rarity(new) and known_rarity(old):
                        new.stars, new.gold_conflict, new.rarity_unverified = old.stars, False, False
                    if valid_time(old.time) and not valid_time(new.time):
                        new.time = old.time
                    elif valid_time(old.time) and valid_time(new.time) and old.time != new.time:
                        new.time = ''
                    if new.suspect and not old.suspect:
                        new.name = old.name
                    if (key, i) in self.ambiguous:
                        new.stars = 0
                        new.gold_conflict = new.rarity_unverified = True
            elif previous['count_ok'] and count_ok:
                self.conflicts.add(pool)
            elif previous['count_ok']:
                incoming, count_ok = copy.deepcopy(previous['rows']), True
        for i, row in enumerate(incoming, 1):
            row.page, row.row, row.position_verified = current, i, count_ok and pool not in self.conflicts
        self.pages[key] = {'total': total, 'count_ok': count_ok, 'rows': incoming}
        meta['row_count_verified'] = count_ok
        page.rows = copy.deepcopy(incoming)
        return page

    def rows(self, pool):
        return [copy.deepcopy(row) for (category, number), entry in sorted(self.pages.items())
                if category == pool for row in entry['rows']]

    def update_rows(self, pool, rows):
        by_page = {}
        for row in rows:
            by_page.setdefault(row.page, []).append(copy.deepcopy(row))
        for page, values in by_page.items():
            if (pool, page) in self.pages:
                self.pages[(pool, page)]['rows'] = values

    def complete(self, pool):
        pages = {number: entry for (category, number), entry in self.pages.items() if category == pool}
        totals = {entry['total'] for entry in pages.values()}
        return (pool not in self.conflicts and len(totals) == 1
                and set(pages) == set(range(1, next(iter(totals)) + 1))
                and all(entry['count_ok'] for entry in pages.values()))

    def document(self, uid, withheld, archived_pools, old_records):
        records, statuses = [], {}
        pools = sorted({pool for pool, _ in self.pages})
        for pool in pools:
            if pool in archived_pools:
                # 已安全入库的卡池显示完整历史，避免增量扫描截断旧数据。
                records.extend(copy.deepcopy([row for row in old_records if row.get('pool_category') == pool]))
                statuses[pool] = {'complete': True, 'view': 'archive'}
                continue
            rows = self.rows(pool)
            positions = [(row.page - 1) * 5 + row.row for row in rows]
            contiguous = bool(positions) and positions == list(range(1, len(rows) + 1)) and all(row.position_verified for row in rows)
            for i, row in enumerate(rows):
                value = row.to_dict()
                value['draw_index'] = len(rows) - i if contiguous else 0
                if not known_rarity(value):
                    value['stars'] = 0
                records.append(value)
            statuses[pool] = {'complete': self.complete(pool), 'view': 'scan',
                              'position_verified': contiguous,
                              'count': len(rows), 'pending': pool in withheld}
            previous = [row for row in old_records if row.get('pool_category') == pool]
            cutoff = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None) - timedelta(days=179)
            statuses[pool]['history_start_known'] = not previous or (
                min((int(row.get('draw_index', 0)) for row in previous), default=0) == 1
                and all(valid_time(row.get('time')) and datetime.strptime(row['time'], '%Y-%m-%d %H:%M') > cutoff for row in previous))
        for pool in {row.get('pool_category') for row in old_records} - set(pools):
            records.extend(copy.deepcopy([row for row in old_records if row.get('pool_category') == pool]))
            statuses[pool] = {'complete': True, 'view': 'archive'}
        return {'schema': 'apurl-scan-results', 'version': 1, 'uid': uid, 'records': records, 'scan_results': statuses,
                'scan_preview': bool(withheld),
                'exported_at': datetime.now().astimezone().isoformat(timespec='seconds')}


def save_scan_result(data_dir, uid, doc):
    if not uid:
        return False
    from .store import Store
    path = account_dir(data_dir, uid) / 'scans' / 'latest.json'
    with directory_lock(Path(data_dir)):
        canonical = account_dir(data_dir, uid) / 'records.json'
        if doc.get('archive_hash') and (not canonical.exists() or Store._file_hash(canonical) != doc['archive_hash']):
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            previous_bytes = path.read_bytes()
            try:
                previous = json.loads(previous_bytes)
            except (ValueError, UnicodeError):
                previous = None
            if not isinstance(previous, dict) or previous.get('scan_preview'):
                backup = path.parent / 'history' / f'scan-{datetime.now():%Y%m%d-%H%M%S-%f}.json'
                backup.parent.mkdir(exist_ok=True)
                Store._write_bytes(backup, previous_bytes)
        Store._write_bytes(path, Store._json_bytes(doc))
    return True


def load_scan_result(data_dir, uid):
    path = account_dir(data_dir, uid) / 'scans' / 'latest.json'
    try:
        doc = json.loads(path.read_bytes())
        valid = (doc.get('schema') == 'apurl-scan-results' and doc.get('uid') == uid
                 and isinstance(doc.get('records'), list) and all(isinstance(row, dict) for row in doc['records'])
                 and isinstance(doc.get('scan_results'), dict) and all(isinstance(item, dict) for item in doc['scan_results'].values()))
        return doc if valid else None
    except (OSError, ValueError, AttributeError):
        return None
