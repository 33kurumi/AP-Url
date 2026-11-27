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
        from .capture import (find_hwnd, find_hwnd_by_exe, focus_window, frame_is_black,
                              grab, is_fullscreen, process_elevated, self_elevated,
                              window_info, window_rect)
        from .parser import read_uid

        exe = (self.cfg.get("process_name") or "AzurPromilia.exe").strip()
        self.hwnd = find_hwnd_by_exe(exe) or 0
        if not self.hwnd:
            self.log(f"没找到进程 {exe} 的窗口，退回按标题「{self.title}」匹配（可能抓到启动器）")
            self.hwnd = find_hwnd(self.title) or 0
        if not self.hwnd:
            raise RuntimeError(f"找不到游戏窗口：进程 {exe} / 标题「{self.title}」。"
                               "先把游戏打开、别最小化。")

        info = window_info(self.hwnd)
        self.log(f"抓到窗口：{info['title']}　PID {info['pid']}　{info['exe']}")
        if info["exe"] and exe and info["exe"].lower() != exe.lower():
            self.log(f"注意：窗口进程是 {info['exe']}，不是 {exe}")

        if is_fullscreen(self.hwnd):
            self.log("提示：游戏是全屏。若截屏全黑，请把显示模式改成「窗口化」或「无边框全屏」。")

        try:
            if process_elevated(info["pid"]) and not self_elevated():
                self.log("⚠ 游戏是管理员权限、本程序不是：Windows 的 UIPI 会拦掉模拟点击"
                         "（表现为能截图、点了没反应）。请右键 AP-Url.exe「以管理员身份运行」。")
        except Exception:
            pass

        focus_window(self.hwnd)
        time.sleep(0.45)

        self.rect = window_rect(self.hwnd)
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
        walker = Walker(self.dic, self.engine,
                        {**self.cfg, "window_title": self.title, "hwnd": self.hwnd, "log": self.log},
                        stop_event=self.stop)

        img, panel = walker.frame()
        if panel is None:
            raise RuntimeError("没看到观测记录面板：请先在游戏里打开「概率说明 → 历史记录」页面")
        walker.cat_pos = walker.locate_categories(img, panel)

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
        """抓图和 OCR 拆成两个线程：抓图很便宜，OCR 要 2~4 秒，不能让 OCR 拖住抓图。"""
        import queue

        from .capture import grab
        from .layout import find_panel
        from .parser import parse_page

        interval = float(self.cfg.get("manual_interval", 0.35))
        diff_thr = float(self.cfg.get("manual_diff", 1.2))
        self.log(f"手动模式：你去翻页（也可以切分类），每 {interval:.2f}s 抓一次图，翻完按 F9。")

        frames: "queue.Queue" = queue.Queue(maxsize=8)
        lost = [0]

        def grabber():
            prev = None
            while not self.stop.is_set() and self.rect:
                try:
                    img = grab(self.rect)
                except Exception:
                    time.sleep(interval)
                    continue
                p = find_panel(img)
                if p is None:
                    time.sleep(interval)
                    continue
                x, y, w, h = p
                crop = img[y:y + h, x:x + w].copy()   # 只留面板，OCR 快一倍
                sig = _signature(crop)
                if prev is not None and _diff(prev, sig) < diff_thr:
                    time.sleep(interval)
                    continue
                prev = sig
                if frames.full():
                    try:
                        frames.get_nowait()
                        lost[0] += 1
                    except queue.Empty:
                        pass
                frames.put_nowait(crop)
                time.sleep(interval + 0.3)            # 等画面稳定，别连拍同一页

        t = threading.Thread(target=grabber, daemon=True)
        t.start()

        pages = 0
        while not self.stop.is_set():
            try:
                crop = frames.get(timeout=0.4)
            except queue.Empty:
                continue
            hh, ww = crop.shape[:2]
            page, _meta = parse_page(crop, self.engine, self.dic, page_no=pages + 1,
                                     panel=(0, 0, ww, hh))
            if page.empty or not page.rows:
                self.log("这一页没有记录（空池或已到末尾）")
                continue
            pages += 1
            pool = page.rows[0].pool_category or "未知"
            keep = self._absorb(pool, page.rows)
            if keep:
                self.collected.setdefault(pool, []).extend(keep)
                self.log(f"第 {pages} 页 · {pool} · {page.rows[0].time} → 新增 {len(keep)} 条")
            else:
                self.log(f"第 {pages} 页 · {pool} → 全是已有记录，跳过")

        if lost[0]:
            self.log(f"提示：翻页比识别快，有 {lost[0]} 帧被覆盖（可以减小抓图间隔）")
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
