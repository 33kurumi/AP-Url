"""本地历史自检：给出证据和可选修改，不凭时间戳自动去重。"""
from __future__ import annotations

import copy
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher

from .characters import catalog
from .dicts import Dictionary
from .models import POOL_CATEGORIES
from .store import Store


@dataclass
class Finding:
    kind: str
    index: int
    message: str
    suggestion: str
    changes: dict = field(default_factory=dict)
    delete: bool = False
    confidence: str = '需核对'


def file_digest(store, uid):
    path = store.records_path(uid)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ''


def inspect_history(doc: dict, data_dir, expected_counts=None) -> list[Finding]:
    if not isinstance(doc, dict) or not isinstance(doc.get('records'), list):
        raise ValueError('历史 JSON 应包含 records 数组')
    dic = Dictionary()
    known = {v['name']: v for v in dic.items.values() if not v['name'].startswith('[test]')}
    known.update({name: item for name, item in catalog(data_dir).items()})
    findings, exact, variants = [], {}, defaultdict(list)
    proposals = {}
    for index, row in enumerate(doc['records']):
        if not isinstance(row, dict):
            findings.append(Finding('结构异常', index, '记录不是 JSON 对象', '核对原始文件，不自动删除'))
            continue
        name = str(row.get('name', '')).strip()
        if name not in known:
            if name not in proposals:
                scored = sorted(((SequenceMatcher(None, name, n).ratio(), n) for n in known if name), reverse=True)
                proposal = None
                if scored:
                    score, candidate = scored[0]
                    second = scored[1][0] if len(scored) > 1 else 0
                    prefix = name and candidate.startswith(name) and len(name) >= 1
                    if (score >= .72 and score - second >= .12) or (prefix and score >= .60 and score - second >= .12):
                        proposal = candidate
                proposals[name] = proposal
            candidate = proposals[name]
            findings.append(Finding('名称疑似 OCR 错字', index, f'「{name or "空名称"}」不在本地已知目录',
                f'建议核对并改为「{candidate}」' if candidate else '没有唯一可靠候选，请核对截图或补充角色目录',
                {'name': candidate, 'suspect': False} if candidate else {}))
        else:
            candidate = name
            expected_stars = known[name].get('stars')
            if expected_stars in (3, 4, 5) and row.get('stars') != expected_stars:
                findings.append(Finding('星级与目录不符', index,
                    f'{name}：记录 {row.get("stars")} 星，目录 {expected_stars} 星',
                    '核对后按目录修正；目录并非绝对真值', {'stars': expected_stars}))
        try:
            datetime.strptime(str(row.get('time', '')), '%Y-%m-%d %H:%M')
        except ValueError:
            findings.append(Finding('时间异常', index, f'无法解析时间：{row.get("time", "")}', '请核对截图或 JSON 来源'))
        if row.get('pool_category') not in POOL_CATEGORIES:
            findings.append(Finding('分类异常', index, f'未知分类：{row.get("pool_category")}', '请核对所属卡池'))
        # 只把带明确页/行且字段全一致的副本列为删除候选；仍需人工确认。
        position = (row.get('page', 0), row.get('row', 0))
        key = tuple(str(row.get(k, '')) for k in ('pool_category', 'time', 'type', 'name', 'stars', 'page', 'row'))
        if all(position) and key in exact:
            findings.append(Finding('强疑似重复副本', index,
                f'与第 {exact[key]+1} 条的分类、时间、名称、星级、页码和行号完全相同',
                '删除此副本（可能来自不同采集批次，需核对；普通同分钟重复不自动删除）', delete=True))
        else:
            exact[key] = index
        if candidate:
            variants[(row.get('pool_category'), row.get('time'), row.get('type'), row.get('stars'), candidate)].append((index, name))
    for entries in variants.values():
        if len({name for _, name in entries}) > 1:
            index = entries[-1][0]
            findings.append(Finding('同分钟名称变体', index,
                '可能指向同一道具的写法：' + '、'.join(sorted({n for _, n in entries})),
                '先核对名称，再完整重扫校准；也可能是同分钟的多条真实抽卡，不自动合并'))
    if expected_counts:
        for pool, count in expected_counts.items():
            actual = sum(isinstance(r, dict) and r.get('pool_category') == pool for r in doc['records'])
            if actual != count:
                findings.append(Finding('扫描数量不一致', -1, f'{pool}：本地 {actual}，最近完整扫描 {count}',
                                        '仅供核验：游戏只显示180天，本地可保留更早历史，数量不同不等于错误；不据此删除记录。'))
    for pool in POOL_CATEGORIES:
        group = [r for r in doc['records'] if isinstance(r, dict) and r.get('pool_category') == pool]
        if any(r.get('source') == 'ocr' and not r.get('draw_index') for r in group):
            findings.append(Finding('抽卡顺序待核验', -1, f'{pool} 旧 OCR 记录没有可靠抽卡序号',
                                    '不据名称变体增加抽数。先核验疑似错字/重复，再由用户主动完整校准；180天以外历史保留。'))
        indexed = [r for r in group if r.get('draw_index')]
        numbers = sorted(r['draw_index'] for r in indexed)
        if numbers and numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            findings.append(Finding('抽卡序号重复或缺口', -1, f'{pool} 抽卡顺序不连续，不能可靠计算跨缺口出金间隔',
                                    '核对原始记录与备份；不自动补抽数或删除历史。'))
    return findings


def preview_fixes(doc, findings):
    proposed = copy.deepcopy(doc)
    deletions = set()
    changes = defaultdict(dict)
    for finding in findings:
        if finding.index < 0:
            continue
        if finding.delete:
            deletions.add(finding.index)
        else:
            changes[finding.index].update(finding.changes)
    for index, update in changes.items():
        row = proposed['records'][index]
        row.setdefault('audit_original', {k: row.get(k) for k in update})
        row.update(update)
    proposed['records'] = [row for i, row in enumerate(proposed['records']) if i not in deletions]
    return proposed


def apply_fixes(store: Store, uid, findings, expected_digest):
    if file_digest(store, uid) != expected_digest:
        raise ValueError('档案在自检后发生变化，请重新自检后再确认')
    selected = [f for f in findings if f.changes or f.delete]
    if not selected:
        raise ValueError('没有选择可执行的修改')
    doc = preview_fixes(store.load(uid), selected)
    doc['exported_at'] = datetime.now().astimezone().isoformat(timespec='seconds')
    store.save(doc, uid)
    state = store.load_state(uid)
    for pool in POOL_CATEGORIES:
        state.setdefault('pools', {}).setdefault(pool, {})['count'] = sum(r.get('pool_category') == pool for r in doc['records'])
    state['last_audit_at'] = doc['exported_at']
    store.save_state(state, uid)
    return doc
