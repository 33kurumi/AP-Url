"""JSON 字段适配、预览与增量写入。预览阶段不改动任何档案。"""
from __future__ import annotations

import copy
import json
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .dicts import Dictionary
from .models import POOL_CATEGORIES, Record
from .parser import normalize_time, split_stars
from .store import Store

EXAMPLE = json.dumps({"uid": "123456789", "records": [
    {"pool_category": "弦定观测", "time": "2026-11-28 02:48", "name": "涂山小玉", "type": "角色", "stars": 5},
    {"pool_category": "羁点观测", "time": "2026-11-28 02:47", "name": "魂引", "type": "灵子", "stars": 3}
]}, ensure_ascii=False, indent=2)


def pick(row, *keys, default=""):
    folded = {re.sub(r'[_\s-]', '', str(k)).casefold(): v for k, v in row.items()}
    for key in keys:
        value = folded.get(re.sub(r'[_\s-]', '', key).casefold())
        if value is not None and str(value).strip():
            return value
    return default


def valid_uid(uid):
    uid = str(uid).strip()
    if uid and not re.fullmatch(r"\d{1,32}", uid):
        raise ValueError("UID 只能包含 1～32 位数字")
    return uid


def parse_time(value):
    text = unicodedata.normalize("NFKC", str(value)).strip()
    if re.fullmatch(r"\d{10}|\d{13}", text):
        stamp = float(text) / (1000 if len(text) == 13 else 1)
        return datetime.fromtimestamp(stamp, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    try:
        date = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if date.tzinfo:
            date = date.astimezone(timezone(timedelta(hours=8)))
        return date.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        normalized = normalize_time(text.replace("年", "-").replace("月", "-").replace("日", " "))
        if not normalized:
            raise ValueError("无法识别时间，示例：2026-11-28 02:48")
        return datetime.strptime(normalized, "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M")


def extract(payload):
    """支持记录数组、常见包裹字段和按卡池分组；不猜测未知游戏的分类编号。"""
    if isinstance(payload, list):
        uids = {valid_uid(pick(row, 'uid', 'UID')) for row in payload if isinstance(row, dict) and pick(row, 'uid', 'UID')}
        if len(uids) > 1:
            raise ValueError('记录数组包含多个不同 UID，请分账号导入')
        return payload, next(iter(uids), '')
    if not isinstance(payload, dict):
        raise ValueError("JSON 顶层应为对象或记录数组")
    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
    uid = valid_uid(pick(payload, "uid", "UID", "账号", default=pick(info, "uid", "UID")))
    if any(k in payload for k in ("name", "名称", "item_name")):
        return [payload], uid
    for key in ("records", "list", "items", "data", "result", "gacha_records", "抽卡记录"):
        if key in payload:
            rows, child_uid = extract(payload[key])
            if uid and child_uid and uid != child_uid:
                raise ValueError("文件包含多个不同 UID，不能混合导入")
            return rows, uid or child_uid
    rows = []
    for key, group in payload.items():
        if isinstance(group, list):
            rows.extend({"pool_category": key, **r} if isinstance(r, dict) else r for r in group)
    if rows:
        return rows, uid
    raise ValueError("没有找到记录数组；支持 records / list / data 等字段")


@dataclass
class ImportPreview:
    uid: str
    rows: list[Record]
    errors: list[str]
    result: dict
    source_uid: str


def preview_import(payload, store: Store, target_uid="", default_category="") -> ImportPreview:
    raw, source_uid = extract(payload)
    uid = valid_uid(target_uid or source_uid)
    if source_uid and uid != source_uid:
        raise ValueError(f"文件 UID {source_uid} 与目标 UID {uid} 不一致，请切换到文件账号")
    if len(raw) > 100000:
        raise ValueError("单次最多导入 100000 条，请拆分文件")
    dic = Dictionary()
    known = {v['name']: v for v in dic.items.values()}
    from .characters import catalog
    roles = catalog(store.dir)
    for name, info in roles.items():
        if info.get('stars') in (4, 5):
            known.setdefault(name, {'stars': info['stars']})
    rows, errors = [], []
    for index, entry in enumerate(raw, 1):
        try:
            if not isinstance(entry, dict):
                raise ValueError("记录应为 JSON 对象")
            row_uid = str(pick(entry, 'uid', 'UID'))
            if row_uid and row_uid != uid:
                raise ValueError("行 UID 与导入账号不一致")
            raw_name = str(pick(entry, "name", "item_name", "character", "名称", "角色名")).strip()
            name, suffix_stars = split_stars(unicodedata.normalize('NFKC', raw_name))
            if not name:
                raise ValueError("缺少名称")
            value = pick(entry, "stars", "rank_type", "rarity", "星级", "稀有度", default=suffix_stars or known.get(name, {}).get('stars', ''))
            star_text = str(value).upper().strip()
            stars = {'SSR': 5, 'SR': 4, 'R': 3}.get(star_text)
            if stars is None:
                stars = len(star_text) if star_text and set(star_text) <= {'★', '⭐'} else int(re.sub(r'[星★⭐]', '', star_text))
            if stars not in (3, 4, 5):
                raise ValueError("星级必须是 3、4、5 或 R/SR/SSR")
            category = str(pick(entry, 'pool_category', 'category', 'gacha_type', '卡池分类', '分类', '卡池类型', default=default_category)).strip()
            pool_name = str(pick(entry, 'pool_name', 'banner_name', '卡池名称', '卡池')).strip()
            if category in POOL_CATEGORIES:
                pass
            elif category.isdigit() and int(category) in dic.categories:
                category = dic.categories[int(category)]
            else:
                pool = next((p for p in dic.pools.values() if p['name'] == pool_name or p['name'] == category), None)
                if pool:
                    category = dic.categories[int(pool['category'])]
                else:
                    raise ValueError("缺少或未知卡池分类，请在预览中指定默认分类")
            kind = str(pick(entry, 'type', 'item_type', '类型')).strip()
            if not kind:
                kind = '角色' if name in roles or any(k.startswith('1:') and int(k.split(':')[-1]) >= 100000 and v['name'] == name for k, v in dic.items.items()) else '灵子'
            record = Record(category, parse_time(pick(entry, 'time', 'timestamp', 'datetime', 'date', '抽卡时间', '时间')),
                               name, type=kind, stars=stars, pool_name=pool_name or dic.pool_for_category(category),
                               page=int(pick(entry, 'page', '页码', default=0)), row=int(pick(entry, 'row', '行号', default=0)),
                               raw_name=raw_name, suspect=name not in known, source='json')
            count = int(pick(entry, 'count', 'quantity', '数量', default=1))
            if not 1 <= count <= 1000 or len(rows) + count > 100000:
                raise ValueError('单项数量需为 1～1000，导入总量不超过 100000')
            rows.extend(replace(record) for _ in range(count))
        except (ValueError, TypeError, OverflowError, OSError) as exc:
            errors.append(f"第 {index} 条：{exc}")
    grouped = {}
    for r in rows:
        grouped.setdefault(r.pool_category, []).append(r)
    result = store.apply(copy.deepcopy(store.load(uid)), grouped, uid=uid, full_scan_pools=set())
    return ImportPreview(uid, rows, errors, result, source_uid)


def commit_import(preview: ImportPreview, store: Store):
    # 确认时重新合并，防止预览后档案变化或重复确认造成重复新增。
    grouped = {}
    for row in preview.rows:
        grouped.setdefault(row.pool_category, []).append(row)
    result = store.apply(store.load(preview.uid), grouped, uid=preview.uid, full_scan_pools=set())
    store.save(result['doc'], preview.uid)
    state = store.load_state(preview.uid)
    state.update(uid=preview.uid, last_import_at=result['doc']['exported_at'], last_import_source='json')
    for category in grouped:
        state.setdefault('pools', {}).setdefault(category, {})['count'] = sum(r.get('pool_category') == category for r in result['doc']['records'])
    store.save_state(state, preview.uid)
    return result
