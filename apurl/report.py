"""统计 + 渲染分析页。"""
from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent / "templates" / "report.html"

from .banners import clean, load as load_banners

# 每金抽数 → 评级。阈值参考保底 80 抽。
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


def build_stats(doc: dict, limited: list[str] | None = None) -> dict:
    records = doc.get("records", [])
    lim = {clean(n) for n in (limited or []) if n}
    if not records:
        return {"empty": True}

    # 旧 → 新：时间升序，同一时刻 row 大的在前（row1 是最新）
    ordered = sorted(records, key=lambda r: (r.get("time", ""), -int(r.get("row", 0) or 0)))

    counters: dict[str, int] = {}
    fives: list[dict] = []
    pools: "OrderedDict[str, dict]" = OrderedDict()

    for r in ordered:
        pool = r.get("pool_category", "") or "未知"
        p = pools.setdefault(pool, {"name": pool, "pulls": 0, "five": 0, "four": 0})
        p["pulls"] += 1
        counters[pool] = counters.get(pool, 0) + 1
        stars = int(r.get("stars", 0) or 0)
        if stars == 5:
            p["five"] += 1
            name = r.get("name", "")
            hit = bool(lim) and clean(name) in lim
            fives.append({
                "name": name,
                "time": r.get("time", ""),
                "pool": pool,
                "pity": counters[pool],
                "index": len(fives) + 1,
                "type": r.get("type", ""),
                "pos": p["pulls"],
                "limited": hit,
                "off": bool(lim) and not hit,
            })
            counters[pool] = 0
        elif stars == 4:
            p["four"] += 1

    pulls = len(ordered)
    five_n = len(fives)
    stars_count = {"3": 0, "4": 0, "5": 0}
    for r in ordered:
        s = str(int(r.get("stars", 0) or 3))
        if s in stars_count:
            stars_count[s] += 1

    avg = (sum(f["pity"] for f in fives) / five_n) if five_n else 0.0
    grade_name, grade_color = _grade(avg) if five_n else ("数据太少", "#8fd6ff")

    up = sum(1 for f in fives if f["limited"])
    off = sum(1 for f in fives if f["off"])
    judged = up + off

    for p in pools.values():
        p["avg_pity"] = round(p["pulls"] / p["five"], 1) if p["five"] else 0.0
        p["rate"] = round(p["five"] / p["pulls"] * 100, 1) if p["pulls"] else 0.0

    return {
        "empty": False,
        "uid": doc.get("uid", ""),
        "exported_at": doc.get("exported_at", ""),
        "banner": {
            "judged": bool(judged),
            "up": up,
            "off": off,
            "up_rate": round(up / judged * 100, 1) if judged else 0.0,
        },
        "totals": {
            "pulls": pulls,
            "five": five_n,
            "four": stars_count["4"],
            "three": stars_count["3"],
            "avg_pity": round(avg, 1),
            "five_rate": round(five_n / pulls * 100, 2) if pulls else 0.0,
            "max_pity": max((f["pity"] for f in fives), default=0),
            "grade": grade_name,
            "grade_color": grade_color,
        },
        "pools": list(pools.values()),
        "fives": fives,
        "range": {
            "first": ordered[0].get("time", ""),
            "last": ordered[-1].get("time", ""),
        },
        "bars": [{"index": f["index"], "pity": f["pity"], "name": f["name"]} for f in fives],
    }


def load_avatars(data_dir: Path | str | None) -> dict[str, str]:
    """data/avatars.json → {名字: 图片相对路径或 URL}。没有就返回空，卡片退回首字占位。"""
    if not data_dir:
        return {}
    p = Path(data_dir) / "avatars.json"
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
        if rel and (base / rel).exists():
            out[name] = rel            # 本地缓存优先，离线也能看
        elif url:
            out[name] = url            # 缓存不在就直连 wiki
        elif rel:
            out[name] = rel
    return out


def render(doc: dict, data_dir: Path | str | None = None) -> str:
    limited = load_banners(data_dir)
    stats = build_stats(doc, limited)
    if not stats.get("empty"):
        stats["avatars"] = load_avatars(data_dir)
        stats["limited"] = limited
    tpl = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(stats, ensure_ascii=False)
    return tpl.replace("/*__DATA__*/", f"window.__DATA__ = {payload};")
