"""为原生 Qt 分析页和 PNG 导出提供统一统计结构。"""
from __future__ import annotations

import json
from collections import OrderedDict, Counter
from datetime import date, timedelta
from pathlib import Path
import heapq

from .banners import clean, classify_event
from .scan_results import known_rarity

# 每金抽数 → 评级；条形长度另按角色 90 抽、灵子 80 抽保底计算。
GRADES = [
    (45, "欧皇临世", "#ffd479"),
    (52, "欧气十足", "#ffc255"),
    (58, "运势平稳", "#8fd6ff"),
    (66, "略有非气", "#b9a7ff"),
    (999, "非酋本色", "#ff8f8f"),
]


def _grade(avg_pity: float) -> tuple[str, str]:
    for bound, name, color in GRADES:
        if avg_pity <= bound:
            return name, color
    return GRADES[-1][1], GRADES[-1][2]


def build_stats(doc: dict, limited: list[str] | None = None, policy: dict | None = None) -> dict:
    records = doc.get("records", [])
    lim = {clean(n) for n in (limited or []) if n}
    policy = policy or {}
    if not records:
        return {"empty": True}

    # 旧 → 新。十连可跨页且时间完全相同：先比较页，再比较行，最后保留存储次序。
    ordered = [r for _, r in sorted(enumerate(records), key=lambda item: (
        item[1].get("time", ""), -int(item[1].get("page", 0) or 0),
        -int(item[1].get("row", 0) or 0), -item[0]))]
    grouped = OrderedDict()
    for record in ordered:
        grouped.setdefault(record.get('pool_category') or '未知', []).append(record)
    verified = {}
    numbered = {}
    last_gold_index = {}
    scan_status = doc.get('scan_results', {})
    for category, group in grouped.items():
        indices = sorted(int(r.get('draw_index', 0)) for r in group)
        sequenced = bool(indices) and indices[0] > 0 and indices == list(range(indices[0], indices[0] + len(indices)))
        verified[category] = sequenced or not any(r.get('source') == 'ocr' for r in group)
        numbered[category] = sequenced
        if sequenced:
            group.sort(key=lambda r: r['draw_index'])
            last_gold_index[category] = group[0]['draw_index'] - 1
    # 各池内部以抽卡序号排序；跨池仍按时间合并，名称纠错不改变五星先后顺序。
    ordered = list(heapq.merge(*grouped.values(), key=lambda r: r.get('time', '')))

    counters: dict[str, int] = {}
    fives: list[dict] = []
    pools: "OrderedDict[str, dict]" = OrderedDict()
    four_counts = {}
    unknown_since_gold = {}
    first_gold_seen = set()

    for r in ordered:
        pool = r.get("pool_category", "") or "未知"
        p = pools.setdefault(pool, {"name": pool, "pulls": 0, "five": 0, "four": 0, 'unknown': 0})
        p["pulls"] += 1
        counters[pool] = counters.get(pool, 0) + 1
        stars = int(r.get("stars", 0) or 0)
        if not known_rarity(r):
            p['unknown'] += 1
            unknown_since_gold[pool] = True
            continue
        if stars == 5:
            p["five"] += 1
            pity = counters[pool] if verified[pool] else None
            if numbered[pool]:
                pity = r['draw_index'] - last_gold_index[pool]
                last_gold_index[pool] = r['draw_index']
            if unknown_since_gold.get(pool) or (pool not in first_gold_seen and
                    scan_status.get(pool, {}).get('view') == 'scan' and
                    (not scan_status[pool].get('complete') or not scan_status[pool].get('history_start_known', True))):
                pity = None
            first_gold_seen.add(pool)
            unknown_since_gold[pool] = False
            name = r.get("name", "")
            classification, hit, off = classify_event(name, pool, r.get('pool_name', ''), r.get('time', ''), policy, lim)
            fives.append({
                "name": name,
                "time": r.get("time", ""),
                "pool": pool,
                "pity": pity,
                "pity_verified": verified[pool] and pity is not None,
                "index": len(fives) + 1,
                "type": r.get("type", ""),
                "pos": p["pulls"],
                "limited": hit,
                "off": off,
                "classification": classification,
                "four_characters": dict(four_counts.get(pool, {})),
            })
            counters[pool] = 0
            four_counts[pool] = {}
        elif stars == 4:
            p["four"] += 1
            if r.get('type') == '角色':
                counts = four_counts.setdefault(pool, {})
                counts[r['name']] = counts.get(r['name'], 0) + 1

    pulls = len(ordered)
    five_n = len(fives)
    stars_count = {"3": 0, "4": 0, "5": 0}
    for r in ordered:
        s = str(int(r.get("stars", 0) or 0))
        if s in stars_count and known_rarity(r):
            stars_count[s] += 1

    average_fives = [f for f in fives if f['pool'] != '新手观测' and f['pity'] is not None]
    avg = sum(f['pity'] for f in average_fives) / len(average_fives) if average_fives else 0.0
    average_pending = any(f['pool'] != '新手观测' and f['pity'] is None for f in fives)
    if average_pending and not doc.get('scan_preview'):
        avg = 0.0
    grade_name, grade_color = _grade(avg) if average_fives else ("待完整校准" if any(not v for v in verified.values()) else "数据太少", "#8fd6ff")
    if average_pending:
        grade_name, grade_color = '待完整校准', '#8fd6ff'
    unknown_n = sum(pool['unknown'] for pool in pools.values())
    if doc.get('scan_preview') and (unknown_n or average_pending):
        grade_name, grade_color = '部分字段待识别', '#8fd6ff'

    up = sum(1 for f in fives if f["limited"])
    off = sum(1 for f in fives if f["off"])
    judged = up + off

    for p in pools.values():
        completed = [f["pity"] for f in fives if f["pool"] == p["name"] and f['pity'] is not None]
        p["avg_pity"] = round(sum(completed) / len(completed), 1) if completed else 0.0
        p['sequence_verified'] = verified[p['name']]
        p["current_pity"] = counters[p["name"]] if verified[p['name']] else None
        if numbered[p['name']]:
            p['current_pity'] = grouped[p['name']][-1]['draw_index'] - last_gold_index[p['name']]
        if unknown_since_gold.get(p['name']):
            p['current_pity'] = None
        p['current_four_characters'] = four_counts.get(p['name'], {})
        p["rate"] = round(p["five"] / p["pulls"] * 100, 1) if p["pulls"] else 0.0

    common_four = Counter(r.get('name', '') for r in ordered
                          if known_rarity(r) and int(r.get('stars', 0) or 0) == 4 and r.get('type') == '角色')
    by_day = {}
    for r in ordered:
        try:
            day = date.fromisoformat(r.get('time', '')[:10])
        except (ValueError, TypeError):
            continue
        cell = by_day.setdefault(day, {'pulls': 0, 'five': 0})
        cell['pulls'] += 1
        cell['five'] += int(known_rarity(r) and int(r.get('stars', 0) or 0) == 5)
    activity = []
    if by_day:
        # 长期导入时显示最近 180 个自然日，补零以保留实际时间间隔。
        end = max(by_day)
        start = max(min(by_day), end - timedelta(days=179))
        day = start
        while day <= end:
            activity.append(dict(date=day.isoformat(), **by_day.get(day, {'pulls': 0, 'five': 0})))
            day += timedelta(days=1)
    seen_pool = set()
    close_golds = 0
    for f in fives:
        if f['pool'] in seen_pool and f['pity'] is not None and f['pity'] <= 10:
            close_golds += 1
        seen_pool.add(f['pool'])
    intervals_pending = bool(unknown_n) or any(f['pity'] is None for f in fives)

    return {
        "empty": False,
        "uid": doc.get("uid", ""),
        "exported_at": doc.get("exported_at", ""),
        "banner": {
            "judged": bool(judged),
            "up": up,
            "off": off,
            "limited": sum(f['classification'] == 'limited' for f in fives),
            "standard": sum(f['classification'] == 'standard' for f in fives),
            "unknown": sum(f['classification'] == 'unknown' for f in fives),
            "up_rate": round(up / judged * 100, 1) if judged else 0.0,
        },
        "totals": {
            "pulls": pulls,
            "five": five_n,
            "four": stars_count["4"],
            "three": stars_count["3"],
            'unknown': unknown_n,
            "avg_pity": round(avg, 1),
            "avg_pity_samples": len(average_fives),
            "five_rate": round(five_n / pulls * 100, 2) if pulls else 0.0,
            "max_pity": 0 if intervals_pending else max((f["pity"] for f in fives), default=0),
            "grade": grade_name,
            "grade_color": grade_color,
        },
        "pools": list(pools.values()),
        'unverified_pools': [name for name, status in verified.items() if not status],
        "fives": fives,
        "range": {
            "first": ordered[0].get("time", ""),
            "last": ordered[-1].get("time", ""),
        },
        "bars": [{"index": f["index"], "pity": f["pity"], "name": f["name"]} for f in fives if f['pity'] is not None],
        "insights": {
            'fastest': None if intervals_pending else min((f['pity'] for f in fives), default=None),
            'longest': None if intervals_pending else max((f['pity'] for f in fives), default=None),
            'four_interval': round(pulls / stars_count['4'], 1) if stars_count['4'] else None,
            'close_golds': close_golds,
            'common_four': common_four.most_common(),
            'activity': activity,
        },
    }


def load_avatars(data_dir: Path | str | None) -> dict[str, str]:
    """data/avatars.json → {名字: 图片相对路径或 URL}。没有就返回空，卡片退回首字占位。"""
    if not data_dir:
        return {}
    from .resources import resource_file
    p = resource_file('avatars.json', data_dir)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[str, str] = {}
    base = Path(data_dir)
    for name, info in raw.items():
        if isinstance(info, dict):
            rel = info.get("file") or ""
            url = info.get("url") or ""
        else:
            rel, url = str(info), ""
        if rel and p.parent != base and (p.parent / rel).exists():
            out[name] = str((p.parent / rel).resolve())
        elif rel and (base / rel).exists():
            out[name] = rel            # 本地缓存优先，离线也能看
        elif url:
            out[name] = url            # 缓存不在就直连 wiki
        elif rel:
            out[name] = rel
    return out
