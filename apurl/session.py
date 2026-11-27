"""采集流程（与界面无关）：GUI 和 CLI 共用同一套逻辑。"""
from __future__ import annotations

import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from .dicts import Dictionary
from .models import POOL_CATEGORIES, Record
from .ocr import OcrEngine
from .store import Store


def _signature(img):
    """画面缩略指纹，用来判断两帧是否一样（避免重复跑 OCR）。"""
    import cv2

    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, (96, 60)).astype("int16")


def _diff(a, b) -> float:
    import numpy as np

    return float(np.abs(a - b).mean())


class Session:
    def __init__(self, data_dir: Path, cfg: dict | None = None, log=None, stop_event=None):
        self.data_dir = Path(data_dir)
        self.cfg = cfg or {}
        self.log = log or (lambda _s: None)
        self.stop = stop_event or threading.Event()
        self.title = self.cfg.get("window_title", "蓝色星原")

        self.dic = Dictionary()
        self.engine = OcrEngine(self.cfg.get("backend", "auto"))
        self.store = Store(self.data_dir)

        self.uid = ""
        self.hwnd = 0
        self.rect = None
        self.collected: dict[str, list[Record]] = {}
        self.acc: Counter = Counter()

    # ---------------- 准备 ----------------
    def prepare(self) -> None:
        from .capture import (find_hwnd, find_window, focus_window, frame_is_black,
                              grab, is_fullscreen)
        from .parser import read_uid

        self.hwnd = find_hwnd(self.title)
        if not self.hwnd:
            raise RuntimeError(f"找不到游戏窗口「{self.title}」。先把游戏打开，别最小化。")

        if is_fullscreen(self.hwnd):
            self.log("提示：游戏是全屏。若截屏全黑，请把显示模式改成「窗口化」或「无边框全屏」。")

        focus_window(self.hwnd)
        time.sleep(0.45)

        self.rect = find_window(self.title)
        if not self.rect:
            raise RuntimeError("窗口拿不到尺寸，可能被最小化了。")

        img = grab(self.rect)
        if frame_is_black(img):
            raise RuntimeError("截屏是全黑的 —— 游戏是独占全屏，抓不到画面。\n"
                               "请在游戏设置里把显示模式改成「窗口化」或「无边框全屏」。")

        uid = read_uid(img, self.engine)
        if uid:
            self.uid = uid
            self.log(f"读到 UID {uid}")

    def focus_game(self):
        if self.hwnd:
            from .capture import focus_window

            focus_window(self.hwnd)

    # ---------------- 自动切页 ----------------
    def collect_auto(self, pools: list[str]) -> dict:
        from .walker import Walker

        old_fps = self._old_fps()
        walker = Walker(self.dic, self.engine, {**self.cfg, "window_title": self.title},
                        stop_event=self.stop)
        for cat in pools:
            if self.stop.is_set():
                break
            self.log(f"扫描 {cat} …")
            rows, full, why = walker.scan_pool(cat, old_fps.get(cat, []))
            keep = self._absorb(cat, rows)
            if keep:
                self.collected.setdefault(cat, []).extend(keep)
            tag = "（已到最后一页）" if full else ""
            self.log(f"  {cat}：本页共 {len(rows)} 行，新增 {len(keep)} 条，停止原因 {why}{tag}")
        return self.collected

    # ---------------- 手动切页 ----------------
    def collect_manual(self) -> dict:
        from .capture import grab
        from .layout import find_panel
        from .parser import parse_page

        self.log("手动模式：你去游戏里翻页（也可以切分类），画面一变我就识别。翻完按 F9。")
        prev = None
        pages = 0
        while not self.stop.is_set():
            if not self.rect:
                break
            img = grab(self.rect)
            sig = _signature(img)
            if prev is not None and _diff(prev, sig) < 1.2:
                time.sleep(0.5)
                continue
            prev = sig

            if find_panel(img) is None:
                time.sleep(0.8)
                continue

            page, _meta = parse_page(img, self.engine, self.dic, page_no=pages + 1)
            if page.empty or not page.rows:
                self.log("这一页没有记录（空池或已到末尾）")
                time.sleep(0.8)
                continue

            pages += 1
            pool = page.rows[0].pool_category or "未知"
            keep = self._absorb(pool, page.rows)
            if keep:
                self.collected.setdefault(pool, []).extend(keep)
                self.log(f"第 {pages} 页 · {pool} · {page.rows[0].time} → 新增 {len(keep)} 条")
            else:
                self.log(f"第 {pages} 页 · {pool} → 全是已有记录，跳过")
            time.sleep(0.45)
        return self.collected

    # ---------------- 去重 / 落盘 ----------------
    def _absorb(self, pool: str, rows: list[Record]) -> list[Record]:
        """按 fingerprint 计数额度去重：同一页抓两遍也只算一次。"""
        page_counts = Counter(r.fingerprint for r in rows)
        used: dict[str, int] = {}
        for fp, m in page_counts.items():
            need = m - self.acc[fp]
            if need > 0:
                self.acc[fp] += need
                used[fp] = need
        keep: list[Record] = []
        for r in rows:
            fp = r.fingerprint
            if used.get(fp, 0) > 0:
                used[fp] -= 1
                keep.append(r)
        return keep

    def _old_fps(self) -> dict[str, list[str]]:
        doc = self.store.load(self.uid)
        out: dict[str, list[str]] = {}
        for r in doc.get("records", []):
            out.setdefault(r.get("pool_category", ""), []).append(Store._fp(r))
        return out

    def finalize(self) -> dict:
        doc = self.store.load(self.uid)
        result = self.store.apply(doc, self.collected, uid=self.uid)
        self.store.save(result["doc"], self.uid)

        state = self.store.load_state(self.uid)
        state["last_import_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        state["uid"] = self.uid or state.get("uid", "")
        for pool in self.collected:
            ps = state.setdefault("pools", {}).setdefault(pool, {})
            ps["count"] = sum(1 for r in result["doc"]["records"]
                              if r.get("pool_category") == pool)
        self.store.save_state(state, self.uid)
        return result

    def all_pools(self) -> list[str]:
        return list(POOL_CATEGORIES)
