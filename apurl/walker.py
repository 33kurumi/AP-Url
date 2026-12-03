"""翻页状态机：点分类 → 截图 → 解析 → 翻页 → 判停。"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from .capture import click, find_hwnd, find_hwnd_by_exe, grab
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
        self.max_pages = int(cfg.get("max_pages", 2000))
        self.rect: tuple[int, int, int, int] | None = None
        self.debug_dir = Path(cfg["debug_dir"]) if cfg.get("debug_dir") else None
        self.log = cfg.get("log") or (lambda _s: None)
        self.cat_pos: dict[str, float] = {}   # 菜单名 → 面板内 y 比例（OCR 实测）
        self.rejected_page = None

    # ---------- 基础动作 ----------
    def _rect(self):
        hwnd = self.cfg.get("hwnd")
        if hwnd:
            from .capture import window_rect

            self.rect = window_rect(int(hwnd))
        if self.rect is None:
            hwnd = find_hwnd_by_exe(self.cfg.get("process_name") or "AzurPromilia.exe") or find_hwnd(self.window_title)
            if hwnd:
                from .capture import window_rect

                self.cfg["hwnd"] = hwnd
                self.rect = window_rect(hwnd)
            if self.rect is None:
                raise RuntimeError(f"找不到窗口：{self.window_title}（请把游戏窗口打开并取消最小化）")
        return self.rect

    def frame(self) -> tuple[np.ndarray, tuple[int, int, int, int] | None]:
        # 切池/翻页期间可能短暂没有面板，不能凭一张过渡帧结束整个池。
        deadline = time.monotonic() + float(self.cfg.get("panel_timeout", 2.0))
        while True:
            img = grab(self._rect())
            panel = find_panel(img)
            if panel is not None or time.monotonic() >= deadline:
                return img, panel
            if self.stop_event is not None and self.stop_event.wait(0.1):
                return img, panel
            if self.stop_event is None:
                time.sleep(0.1)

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
        if self.stop_event is not None and self.stop_event.is_set():
            return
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

    # ---------- 前台 / 菜单定位 ----------
    def ensure_foreground(self) -> None:
        """模拟点击只能落到前台窗口；不在前台就先抢回来，否则会点到你自己正在看的窗口。"""
        from .capture import focus_window, is_foreground, require_input_access

        if self.stop_event is not None and self.stop_event.is_set():
            return
        hwnd = int(self.cfg.get("hwnd") or 0)
        if not hwnd:
            return
        require_input_access(hwnd)
        if not is_foreground(hwnd):
            focus_window(hwnd)
            time.sleep(0.25)
        if not is_foreground(hwnd):
            raise RuntimeError("无法把游戏切到前台，已停止点击。请切回游戏后重新采集。")

    def locate_categories(self, img=None, panel=None) -> dict[str, float]:
        """OCR 左侧菜单，得到「分类名 → 面板内 y」，别再靠 index*dy 硬算。

        菜单项顺序/间距一旦和代码假设不一致，硬算会点到隔壁池，
        表现为「明明有记录却 panel_not_found」。
        """
        if img is None or panel is None:
            img, panel = self.frame()
        if panel is None:
            return {}
        px, py, pw, ph = panel
        crop = img[py:py + ph, px:px + int(pw * 0.22)]
        try:
            items = self.engine.run(crop)
        except Exception:
            return {}
        out: dict[str, float] = {}
        for (_x0, y0, _x1, y1), text, _score in items:
            t = str(text).replace(" ", "").replace("：", "").replace(":", "")
            for cat in POOL_CATEGORIES:
                if cat in t or (len(t) >= 2 and t in cat):
                    out.setdefault(cat, ((y0 + y1) / 2) / ph)
                    break
        if out:
            self.log("  菜单识别：" + "　".join(f"{k}@{v:.3f}" for k, v in out.items()))
        else:
            self.log("  菜单没识别出来，按默认间距点")
        return out

    # ---------- 单个池 ----------
    def scan_pool(self, category: str, old_fps: list[str], dry_run: bool = False):
        """扫一个池，返回 (rows, full_scan, stop_reason)。"""
        self.rejected_page = None
        rows: list[Record] = []
        full_scan = False
        reason = "max_pages"

        img, panel = self.frame()
        if panel is None:
            return rows, False, "panel_not_found"

        if not dry_run:
            idx = POOL_CATEGORIES.index(category) if category in POOL_CATEGORIES else 0
            y_rel = self.cat_pos.get(
                category,
                self.geom["sidebar_y0"] + idx * self.geom["sidebar_dy"],
            )
            self.ensure_foreground()
            self.click_rel(panel, self.geom["sidebar_x"], y_rel)
            time.sleep(self.switch_delay)
            img, panel = self.frame()
            if panel is None:
                self.log(f"  {category}：切过去没看到面板（菜单 y={y_rel:.3f}）")
                return rows, False, "panel_not_found"

        prev_fp: list[str] | None = None
        prev_position = None
        unchanged_reads = 0
        validation_reads = 0
        visited = set()
        expected_total = None
        complete_rows = True
        p = 0
        while p < self.max_pages:
            p += 1
            if self.stop_event is not None and self.stop_event.is_set():
                reason = "user_stop"
                break

            page, meta = parse_page(img, self.engine, self.dic, page_no=p,
                                   hint_category=category, debug_dir=self.debug_dir, panel=panel)
            if self.cfg.get('trace_path'):
                from .runlog import trace_page
                trace_page(self.cfg['trace_path'], category, page, meta)
            if page.empty:
                reason = "empty"
                break
            actual = {r.pool_category for r in page.rows if r.pool_category}
            if actual and actual != {category}:
                self.log(f"  分类未切换：期望 {category}，实际 {'、'.join(sorted(actual))}")
                reason = "category_not_changed"
                break

            position = meta.get("page_position")
            self.log(f"  页码 {position or '未读到'} · {len(page.rows)} 行 · OCR {meta.get('ocr_seconds', 0):.2f}s")
            valid_positions = bool(position) and (len(page.rows) == 5 if position and position[0] < position[1] else 1 <= len(page.rows) <= 5)
            if prev_position and position == prev_position:
                if unchanged_reads < 2 and not dry_run:
                    unchanged_reads += 1
                    self.log('页码尚未改变，等待画面稳定后重新读取，不重复点击。')
                    if self.stop_event is not None:
                        self.stop_event.wait(max(.25, self.page_delay))
                    else:
                        time.sleep(max(.25, self.page_delay))
                    p -= 1
                    img, panel = self.frame()
                    if panel is None:
                        reason = 'panel_not_found'
                        break
                    continue
                reason = 'page_not_changed'
                break
            if position and prev_position and (position[1] != prev_position[1] or position[0] != prev_position[0] + 1):
                reason = 'page_gap'
                break
            callback = self.cfg.get('on_page')
            if callable(callback):
                page = callback(category, page, meta)
            valid_positions = (bool(position) and (len(page.rows) == 5 if position[0] < position[1] else 1 <= len(page.rows) <= 5)
                               and bool(meta.get('row_count_verified', True)))
            validation_reason = ''
            if not page.rows:
                validation_reason = 'no_rows'
            elif any(r.gold_conflict for r in page.rows):
                validation_reason = 'gold_conflict'
            elif any(r.stars not in (3, 4, 5) or getattr(r, 'rarity_unverified', False) for r in page.rows):
                validation_reason = 'rarity_unverified'
            elif any(not r.time for r in page.rows):
                validation_reason = 'time_unverified'
            elif any(a.time < b.time for a, b in zip(page.rows, page.rows[1:])):
                validation_reason = 'time_order_changed'
            elif not position or not valid_positions:
                validation_reason = 'incomplete_scan'
            if validation_reason:
                if validation_reads < 2:
                    validation_reads += 1
                    self.log(f'  当前页校验为 {validation_reason}，第 {validation_reads}/2 次原地重读；不点击翻页')
                    if self.stop_event is not None:
                        self.stop_event.wait(.25)
                    else:
                        time.sleep(.25)
                    p -= 1
                    img, panel = self.frame()
                    if panel is None:
                        reason = 'panel_not_found'
                        break
                    continue
                self.log(f'  当前页仍有 {validation_reason}，保留位置和原图，继续扫描；不会将未知星级当三星。')
                self.rejected_page = position[0] if position else 0
                if self.cfg.get('data_dir'):
                    try:
                        from .runlog import save_rejected_page
                        meta['rejected_reason'] = validation_reason
                        x, y, w, h = panel
                        saved = save_rejected_page(self.cfg['data_dir'], self.cfg.get('uid', ''), category,
                                                   page, meta, img[y:y + h, x:x + w])
                        self.log(f'  待核验截图：{saved}')
                    except Exception as exc:
                        self.log(f'  ⚠ 可疑页诊断保存失败：{exc}；继续保留已读结果。')
                if not position:
                    reason = validation_reason
                    break
                if validation_reason == 'time_order_changed':
                    for record in page.rows:
                        record.time = ''
                        record.suspect = True
                # 页码可确认时，属性错误不再中止整池。末页条数不能确认则保留不完整标记。
            validation_reads = 0
            for i, record in enumerate(page.rows, 1):
                record.position_verified = valid_positions
                if valid_positions:
                    record.page, record.row = position[0], i
            last_time = next((row.time for row in reversed(rows) if row.time), '')
            if last_time:
                for record in page.rows:
                    if record.time and record.time > last_time:
                        record.time, record.suspect = '', True

            fp = [r.fingerprint for r in page.rows]
            # 同页可能是动画/网络尚未完成：只重新取帧，不能盲目补点而跳过中间页。
            unchanged = position == prev_position if position and prev_position else prev_fp == fp
            if prev_fp is not None and unchanged:
                if unchanged_reads < 2 and not dry_run:
                    unchanged_reads += 1
                    self.log(f"  页码尚未变化，第 {unchanged_reads}/2 次等待重读，不重复点击右箭头")
                    if self.stop_event is not None:
                        self.stop_event.wait(max(.25, self.page_delay))
                    else:
                        time.sleep(max(.25, self.page_delay))
                    p -= 1
                    img, panel = self.frame()
                    if panel is None:
                        reason = "panel_not_found"
                        break
                    continue
                # 没翻动也可能是点击被拦截，不能宣称扫完。
                reason = "page_not_changed"
                break
            if position and prev_position and (position[1] != prev_position[1] or position[0] != prev_position[0] + 1):
                self.log(f"  页码不连续：{prev_position} → {position}，停止接收该页；本池未完成，不允许校准覆盖")
                reason = 'page_gap'
                break
            # 2) 命中旧记录头部 → 到重叠边界
            combined = rows + page.rows
            signatures = [r.fingerprint for r in combined]
            overlap_found = any(
                len(signatures[offset:]) >= min(5, len(old_fps))
                and old_fps[:len(signatures[offset:])] == signatures[offset:]
                and len({r.time for r in combined[offset:]}) >= 2
                for offset in range(len(signatures))
            ) if old_fps else False
            if overlap_found:
                if not valid_positions:
                    reason = 'incomplete_scan'
                    break
                reason = "overlap"
                rows.extend(page.rows)      # 这一页仍并入（不足一页的新记录在这里）
                break

            rows.extend(page.rows)
            if position:
                visited.add(position[0])
                expected_total = position[1] if expected_total is None else expected_total
                complete_rows = complete_rows and (len(page.rows) == 5 if position[0] < position[1] else 1 <= len(page.rows) <= 5)
            else:
                complete_rows = False
            complete_rows = complete_rows and valid_positions
            prev_fp = fp
            prev_position = position
            unchanged_reads = 0

            if self.stop_event is not None and self.stop_event.is_set():
                reason = "user_stop"
                break

            if position and position[0] == position[1]:
                full_scan = complete_rows and expected_total == position[1] and visited == set(range(1, position[1] + 1))
                if full_scan:
                    reason = 'last_page'
                else:
                    missing = sorted(set(range(1, position[1] + 1)) - visited)
                    self.log(f'  已到末页但扫描不完整：缺页 {missing or "无"}，行数/时间完整性 {complete_rows}；不允许校准覆盖')
                    reason = 'incomplete_scan'
                break

            if p >= self.max_pages:
                break

            # 3) 箭头已置灰就不用点了
            score = self.arrow_score(img, panel, *self.geom["next_btn"])
            thr = float(self.cfg.get("arrow_min_score", 150))
            self.log(f"  第 {p} 页 · 箭头亮度 {score:.0f}（阈值 {thr:.0f}）")
            if not position and score < thr:
                full_scan = False  # 没有可靠页码，不能用亮度触发覆盖旧数据。
                reason = "arrow_disabled"
                break

            if dry_run:
                reason = "dry_run"
                break
            self.ensure_foreground()
            self.click_rel(panel, *self.geom["next_btn"])
            time.sleep(self.page_delay)
            img, panel = self.frame()
            if panel is None:
                reason = "panel_not_found"
                break

        if full_scan and reason == "max_pages":
            full_scan = True
        return rows, full_scan, reason

    # ---------- 全部池 ----------
    def scan_all(self, old_by_pool: dict[str, list[str]], pools: list[str] | None = None,
                 dry_run: bool = False):
        pools = pools or POOL_CATEGORIES
        img, panel = self.frame()
        if panel is None:
            raise RuntimeError("没看到观测记录面板：请先在游戏里打开「概率说明 → 历史记录」页面")
        self.cat_pos = self.locate_categories(img, panel)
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
