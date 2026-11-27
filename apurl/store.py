"""去重 / 增量合并 / state / 导出。

去重不能用时间：一次十连的 5 条时间戳完全相同，时间做不了边界。
这里用「序列尾部对齐」：本次扫到的序列尾部，必然与已有序列的头部重合。
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .models import Record


class Store:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    # ---------- 路径 ----------
    def records_path(self, uid: str = "") -> Path:
        name = f"records.{uid}.json" if uid else "records.json"
        return self.dir / name

    def state_path(self, uid: str = "") -> Path:
        name = f"state.{uid}.json" if uid else "state.json"
        return self.dir / name

    # ---------- 读写 ----------
    def load(self, uid: str = "") -> dict:
        p = self.records_path(uid)
        if not p.exists():
            return {"schema": "lsxy-gacha-ocr", "schema_version": 1, "uid": uid, "records": []}
        return json.loads(p.read_text(encoding="utf-8"))

    def save(self, doc: dict, uid: str = "") -> Path:
        p = self.records_path(uid)
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        return p

    def load_state(self, uid: str = "") -> dict:
        p = self.state_path(uid)
        if not p.exists():
            return {"uid": uid, "last_import_at": "", "pools": {}}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {"uid": uid, "last_import_at": "", "pools": {}}

    def save_state(self, state: dict, uid: str = "") -> Path:
        p = self.state_path(uid)
        p.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        return p

    # ---------- 增量合并 ----------
    @staticmethod
    def _fp(r: dict | Record) -> str:
        if isinstance(r, Record):
            return r.fingerprint
        return f'{r.get("time","")}|{r.get("type","")}|{r.get("name","")}|{r.get("stars",0)}'

    def merge_pool(self, old: list[dict], new: list[Record], pool: str) -> tuple[list[dict], int, bool]:
        """把该池新扫到的记录并进旧列表。

        用**计数配额**而不是序列对齐：一次十连的 5 条时间戳完全相同，key 会撞，
        所以按 fingerprint 的出现次数对齐——旧数据里有 n 条，就只放行超出 n 的部分。

        好处是用户来回翻页、重复抓同一页都不会产生重复记录。
        返回 (合并后的列表, 新增条数, 是否与旧数据发生了重叠)。
        """
        from collections import Counter

        old_pool = [r for r in old if r.get("pool_category") == pool]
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
        full_scan_pools = full_scan_pools or set()
        total_new = 0
        detail = {}
        records = doc.get("records", [])
        for pool, rows in pages_by_pool.items():
            if not rows:
                detail[pool] = {"new": 0, "total": sum(1 for r in records if r.get("pool_category") == pool)}
                continue
            records, added, overlapped = self.merge_pool(records, rows, pool)
            total_new += added
            detail[pool] = {
                "new": added,
                "total": sum(1 for r in records if r.get("pool_category") == pool),
                "overlap": overlapped,
                "full_scan": pool in full_scan_pools or not overlapped,
            }
        doc["records"] = records
        doc["uid"] = uid or doc.get("uid", "")
        doc["exported_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        doc["engine"] = doc.get("engine", {"ocr": "PP-OCRv4", "runtime": "rapidocr_onnxruntime"})
        return {"doc": doc, "new": total_new, "detail": detail}
