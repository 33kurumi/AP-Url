"""限定角色名单：出金命中名单算「中 UP」（不歪），没命中算「歪」。

名单存在 data/settings/banners.json，界面里勾选，随记录一起算不歪率。
"""

from __future__ import annotations

import json
from pathlib import Path
from .data_layout import settings_file

FILE = "banners.json"
NOTE = "出金命中这些角色名视为中 UP（不歪），其余算歪"


def clean(name: str) -> str:
    """去掉 OCR 带出来的尾巴，比如「法兰塔(4星)」「枫糖（4星）」。"""
    for sep in ("(", "（", "["):
        if sep in name:
            name = name.split(sep)[0]
    return name.strip()


def load(data_dir) -> list[str]:
    if not data_dir:
        return []
    p = settings_file(data_dir, FILE)
    if not p.exists():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(raw, dict):
        items = raw.get("limited") or raw.get("names") or []
    elif isinstance(raw, list):
        items = raw
    else:
        return []
    return sorted({clean(str(x)) for x in items if str(x).strip()})


def save(data_dir, names) -> Path:
    p = settings_file(data_dir, FILE, write=True)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = {"limited": sorted({clean(n) for n in names if clean(n)}), "note": NOTE}
    p.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_policy(data_dir) -> dict:
    from .resources import resource_file
    defaults = {}
    try:
        defaults = json.loads(resource_file('characters.json', data_dir).read_text('utf-8')).get('defaults', {}).get('roles', {})
    except (OSError, ValueError, TypeError):
        pass
    try:
        raw = json.loads(settings_file(data_dir, FILE).read_text(encoding='utf-8'))
        result = raw if isinstance(raw, dict) else {'limited': load(data_dir)}
    except (OSError, ValueError, TypeError):
        result = {'limited': []}
    if defaults:
        result['roles'] = {**defaults, **result.get('roles', {})}
    return result


def save_policy(data_dir, policy):
    p = settings_file(data_dir, FILE, write=True)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(policy, ensure_ascii=False, indent=2), encoding='utf-8')


def classify_event(name, category, pool_name, time, policy, legacy):
    role = policy.get('roles', {}).get(clean(name), {})
    classification = role.get('classification') or ('limited' if clean(name) in legacy else 'standard')
    if role.get('standard_since'):
        classification = 'standard' if time[:10] >= role['standard_since'] else 'limited'
    if classification not in ('limited', 'standard', 'unknown'):
        classification = 'unknown'
    rules = [r for r in policy.get('rules', []) if r.get('category') == category
             and (not r.get('pool_name') or r['pool_name'] == pool_name)
             and (not r.get('start') or time[:10] >= r['start'])
             and (not r.get('end') or time[:10] <= r['end'])]
    eligible = category in ('弦定观测', '羁点观测')
    up_names = {clean(n) for r in rules for n in r.get('up', [])} if policy.get('rules') else set(legacy)
    judged = eligible and bool(up_names)
    hit = judged and clean(name) in up_names
    return classification, hit, judged and not hit
