"""去重 / 增量合并 / state / 导出。

去重不能用时间：一次十连的 5 条时间戳完全相同，时间做不了边界。
这里用「序列尾部对齐」：本次扫到的序列尾部，必然与已有序列的头部重合。
"""
from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .models import Record


class Store:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.last_backup: Path | None = None

    def available_uids(self) -> list[str]:
        """最近写入的账号优先，重启工具后自动展示已有档案。"""
        paths = sorted(self.dir.glob("records.*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [p.name[len("records."):-len(".json")] for p in paths]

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
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        # 所有写入统一经过这里；备份失败时不替换旧档案。
        try:
            self.last_backup = self.backup(uid)
            tmp.replace(p)
        finally:
            tmp.unlink(missing_ok=True)
        return p

    def backup(self, uid: str = "") -> Path | None:
        p = self.records_path(uid)
        if not p.exists():
            return None
        folder = self.dir / "backups"
        folder.mkdir(exist_ok=True)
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
        """连续完整扫描覆盖的时间区间以本次页面为准；保留区间外历史和 JSON 新增。"""
        from collections import Counter
        if not new or any(not r.time for r in new):
            raise ValueError("完整校准需要每条记录均有有效时间")
        low, high = min(r.time for r in new), max(r.time for r in new)
        previous = [r for r in old if r.get("pool_category") == pool and low <= r.get("time", "") <= high]
        retained = [r for r in old if r not in previous]
        manual = [r for r in previous if r.get("source") == "json"]
        budget = Counter(self._fp(r) for r in manual)
        snapshot = []
        for r in new:
            if budget[r.fingerprint]:
                budget[r.fingerprint] -= 1
            else:
                snapshot.append(r.to_dict())
        old_budget = Counter(self._fp(r) for r in previous)
        new_budget = Counter(r.fingerprint for r in new)
        added = sum((new_budget - old_budget).values())
        removed = sum((old_budget - new_budget).values())
        return snapshot + manual + retained, added, removed

    def load_state(self, uid: str = "") -> dict:
        p = self.state_path(uid)
        if not p.exists():
            return {"uid": uid, "last_import_at": "", "pools": {}}
        try:
            state = json.loads(p.read_text(encoding="utf-8"))
            return state if isinstance(state, dict) else {"uid": uid, "pools": {}}
        except Exception:
            return {"uid": uid, "last_import_at": "", "pools": {}}

    def save_state(self, state: dict, uid: str = "") -> Path:
        p = self.state_path(uid)
        tmp = p.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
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
