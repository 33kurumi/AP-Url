"""翻页状态机：点分类 → 截图 → 解析 → 翻页 → 判停。"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from .capture import click, find_window, grab
from .dicts import Dictionary
from .layout import find_panel
from .models import POOL_CATEGORIES, Record
from .ocr import OcrEngine
from .parser import parse_page

DEFAULT_GEOM = {
    "sidebar_x": 0.090,        # 左侧分类菜单的点击 x（面板内比例）
    "sidebar_y0": 0.256,       # 第一个分类的 y
    "sidebar_dy": 0.099,       # 分类之间的间距
    "prev_btn": (0.199, 0.841),
    "next_btn": (0.930, 0.841),
    "arrow_box": 0.028,        # 箭头取样框半宽
}


class Walker:
    def __init__(self, dic: Dictionary, engine: OcrEngine, cfg: dict, stop_event=None):
        self.dic = dic
        self.engine = engine
        self.cfg = cfg
        self.stop_event = stop_event
        self.geom = {**DEFAULT_GEOM, **cfg.get("geometry", {})}
        self.window_title = cfg.get("window_title", "蓝色星原")
        self.page_delay = float(cfg.get("page_delay", 1.1))
        self.switch_delay = float(cfg.get("switch_delay", 1.3))
        self.max_pages = int(cfg.get("max_pages", 30))
        self.stable_ratio = float(cfg.get("stable_ratio", 0.8))
        self.rect: tuple[int, int, int, int] | None = None
        self.debug_dir = Path(cfg["debug_dir"]) if cfg.get("debug_dir") else None

    # ---------- 基础动作 ----------
    def _rect(self):
        if self.rect is None:
            hwnd = self.cfg.get("hwnd")
            if hwnd:
                from .capture import window_rect

                self.rect = window_rect(int(hwnd)) or None
            if self.rect is None:
                self.rect = find_window(self.window_title)
            if self.rect is None:
                raise RuntimeError(f"找不到窗口：{self.window_title}（请把游戏窗口打开并取消最小化）")
        return self.rect

    def frame(self) -> tuple[np.ndarray, tuple[int, int, int, int] | None]:
        img = grab(self._rect())
        return img, find_panel(img)

    def detect_uid(self) -> str:
        """截一帧读左下角 UID；读不到返回空串。"""
        from .parser import read_uid

        try:
            img = grab(self._rect())
        except Exception:
            return ""
        return read_uid(img, self.engine)

    def _to_screen(self, panel, x_rel: float, y_rel: float) -> tuple[int, int]:
        x, y, w, h = self._rect()
        px, py, pw, ph = panel
        return int(x + px + x_rel * pw), int(y + py + y_rel * ph)

    def click_rel(self, panel, x_rel: float, y_rel: float):
        sx, sy = self._to_screen(panel, x_rel, y_rel)
        click(sx, sy)

    def arrow_score(self, img: np.ndarray, panel, x_rel: float, y_rel: float) -> float:
        """箭头区域最亮像素的 V 值。可用箭头是白的(~240+)，禁用是灰的。"""
        px, py, pw, ph = panel
        half = self.geom["arrow_box"]
        x0 = max(0, int((x_rel - half) * pw))
        x1 = min(pw, int((x_rel + half) * pw))
        y0 = max(0, int((y_rel - half) * ph))
        y1 = min(ph, int((y_rel + half) * ph))
        crop = img[py + y0: py + y1, px + x0: px + x1]
        if crop.size == 0:
            return 0.0
        import cv2
        v = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[:, :, 2]
        return float(np.percentile(v, 92))

    # ---------- 单个池 ----------
    def scan_pool(self, category: str, old_fps: list[str], dry_run: bool = False):
        """扫一个池，返回 (rows, full_scan, stop_reason)。"""
        rows: list[Record] = []
        full_scan = False
        reason = "max_pages"

        idx = POOL_CATEGORIES.index(category)
        y_rel = self.geom["sidebar_y0"] + idx * self.geom["sidebar_dy"]

        img, panel = self.frame()
        if panel is None:
            return rows, False, "panel_not_found"
        if not dry_run:
            self.click_rel(panel, self.geom["sidebar_x"], y_rel)
            time.sleep(self.switch_delay)

        prev_fp: list[str] | None = None
        for p in range(1, self.max_pages + 1):
            if self.stop_event is not None and self.stop_event.is_set():
                reason = "user_stop"
                break
            img, panel = self.frame()
            if panel is None:
                time.sleep(0.5)
                img, panel = self.frame()
                if panel is None:
                    reason = "panel_not_found"
                    break

            page, meta = parse_page(img, self.engine, self.dic, page_no=p,
                                    hint_category=category, debug_dir=self.debug_dir)
            if page.empty:
                reason = "empty"
                break
            if not page.rows:
                reason = "no_rows"
                break

            fp = [r.fingerprint for r in page.rows]
            # 1) 翻到最后一页后再点右箭头，画面不动 → 指纹重复
            if prev_fp is not None and _similar(prev_fp, fp) >= self.stable_ratio:
                full_scan = True
                reason = "page_repeat"
                break
            # 2) 命中旧记录头部 → 到重叠边界
            if old_fps and _similar(old_fps[:len(fp)], fp) >= self.stable_ratio:
                reason = "overlap"
                # 这一页仍然并入（不足一页的新记录会出现在这里）
                rows.extend(page.rows)
                break

            rows.extend(page.rows)
            prev_fp = fp

            if p >= self.max_pages:
                break

            # 3) 箭头已置灰就不用点了
            score = self.arrow_score(img, panel, *self.geom["next_btn"])
            if score < float(self.cfg.get("arrow_min_score", 150)):
                full_scan = True
                reason = "arrow_disabled"
                break

            if dry_run:
                reason = "dry_run"
                break
            self.click_rel(panel, *self.geom["next_btn"])
            time.sleep(self.page_delay)
        else:
            full_scan = True

        if reason in ("max_pages", "overlap", "page_repeat"):
            full_scan = full_scan or reason == "page_repeat"
        return rows, full_scan, reason

    # ---------- 全部池 ----------
    def scan_all(self, old_by_pool: dict[str, list[str]], pools: list[str] | None = None,
                 dry_run: bool = False):
        pools = pools or POOL_CATEGORIES
        result: dict[str, list[Record]] = {}
        full: set[str] = set()
        reasons: dict[str, str] = {}
        for cat in pools:
            rows, fs, why = self.scan_pool(cat, old_by_pool.get(cat, []), dry_run=dry_run)
            result[cat] = rows
            reasons[cat] = why
            if fs:
                full.add(cat)
        return result, full, reasons


def _similar(a: list[str], b: list[str]) -> float:
    """两个指纹序列的重合比例（短的一方为分母）。"""
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    same = sum(1 for x, y in zip(a[:n], b[:n]) if x == y)
    return same / n
