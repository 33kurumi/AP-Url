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
    """只比较表格和页码，排除面板背景及鼠标悬停的箭头。"""
    import cv2
    import numpy as np

    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    table = cv2.resize(g[int(h * .28):int(h * .75), int(w * .19):int(w * .94)], (160, 80))
    footer = cv2.resize(g[int(h * .79):int(h * .89), int(w * .53):int(w * .60)], (80, 40))
    return np.concatenate((table.ravel(), footer.ravel())).astype("int16")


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
        self.seen_pages: set[tuple] = set()
        self.full_scan_pools: set[str] = set()
        self.scan_reasons: dict[str, str] = {}

    # ---------------- 准备 ----------------
    def prepare(self) -> None:
        from .capture import (find_hwnd, find_hwnd_by_exe, focus_window, frame_is_black,
                              grab, is_fullscreen, process_elevated, self_elevated,
                              window_info, window_rect)
        from .parser import read_uid
        from .screen import configure_capture

        configure_capture(self.cfg.get("capture_backend", "auto"), self.log)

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
            self.log("检测到全屏窗口，使用 DirectX 截图通道采集。")

        try:
            own_admin = self_elevated()
            game_admin = process_elevated(info["pid"])
            self.log(f"权限检查：工具{'管理员' if own_admin else '普通权限'}，游戏{'管理员' if game_admin else '普通权限'}")
            if game_admin and not own_admin:
                self.log("⚠ 游戏是管理员权限、本程序不是：Windows 的 UIPI 会拦掉模拟点击"
                         "（表现为能截图、点了没反应）。请右键 AP-Url.exe「以管理员身份运行」。")
        except Exception as exc:
            self.log(f"权限状态读取失败：{exc}")

        focus_window(self.hwnd)
        time.sleep(0.45)

        self.rect = window_rect(self.hwnd)
        if not self.rect:
            raise RuntimeError("窗口拿不到尺寸，可能被最小化了。")
        self.log(f'窗口物理区域：x={self.rect[0]} y={self.rect[1]} w={self.rect[2]} h={self.rect[3]}')

        img = grab(self.rect)
        deadline = time.monotonic() + 3
        while frame_is_black(img) and time.monotonic() < deadline and not self.stop.is_set():
            self.stop.wait(.1)
            img = grab(self.rect)
        if frame_is_black(img):
            raise RuntimeError("DirectX 与桌面截图均未取得有效游戏画面。请确认游戏在前台、"
                               "没有最小化；若驱动或显示模式不兼容，可尝试无边框全屏。")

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
        from .capture import require_input_access

        if self.hwnd:
            require_input_access(self.hwnd)

        old_fps = self._old_fps()
        state = self.store.load_state(self.uid)
        scan_counts = self.store.latest_scan_counts(self.uid)
        if self.cfg.get("full_rescan"):
            old_fps = {}
        else:
            for category, count in scan_counts.items():
                stored = len(old_fps.get(category, []))
                if stored != count and state.get("last_import_source") != "json":
                    old_fps.pop(category, None)
                    self.log(f"{category} 本地 {stored} 条、上次完整扫描 {count} 条，本次将完整重扫校准。")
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
            self.scan_reasons[cat] = why
            if full:
                self.full_scan_pools.add(cat)
            keep = self._absorb(cat, rows)
            if keep:
                self.collected.setdefault(cat, []).extend(keep)
            tag = "（已到最后一页）" if full else ""
            self.log(f"  {cat}：共采集 {len(rows)} 行，本次接收 {len(keep)} 条，停止原因 {why}{tag}")
            if why in {"category_not_changed", "page_not_changed", "panel_not_found"}:
                self.log("自动操作未完成，已停止后续点击。请检查权限、前台窗口和按钮位置。")
                break
        return self.collected

    # ---------------- 手动切页 ----------------
    def collect_manual(self) -> dict:
        """稳定画面落临时文件后排队；停止抓图后继续处理已捕获的页面。"""
        import queue
        import tempfile
        import cv2

        from .capture import grab, window_rect
        from .layout import find_panel
        from .parser import parse_page
        from .screen import close_capture, configure_capture

        interval = float(self.cfg.get("manual_interval", 0.08))
        diff_thr = float(self.cfg.get("manual_diff", 1.2))
        stable_thr = float(self.cfg.get("manual_stable_diff", .45))
        self.log(f"手动模式：每 {interval:.2f}s 抓图，连续两帧稳定后排队；翻完按 F9，等待队列处理完成。")
        frames: queue.Queue = queue.Queue()
        done = threading.Event()
        cancel = threading.Event()
        errors = []
        close_capture()  # DXGI 对象由抓图线程创建和释放，避免跨线程复用同一个相机。

        with tempfile.TemporaryDirectory(prefix="apurl-frames-") as spool:
            def grabber():
                configure_capture(self.cfg.get("capture_backend", "auto"), self.log)
                prev = candidate = None
                count = 0
                try:
                    while not self.stop.is_set() and not cancel.is_set():
                        rect = window_rect(self.hwnd) if self.hwnd else self.rect
                        if rect:
                            img = grab(rect)
                            p = find_panel(img)
                            if p is not None:
                                x, y, w, h = p
                                crop = img[y:y + h, x:x + w].copy()
                                sig = _signature(crop)
                                stable = candidate is not None and _diff(candidate, sig) <= stable_thr
                                candidate = sig
                                if stable and (prev is None or _diff(prev, sig) >= diff_thr):
                                    path = Path(spool) / f"{count:06d}.png"
                                    if not cv2.imwrite(str(path), crop, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
                                        raise RuntimeError("无法缓存截图，已停止抓图。")
                                    frames.put(path)
                                    count += 1
                                    prev = sig
                                    self.log(f"已捕获画面 {count}，待识别 {frames.qsize()} 页")
                        self.stop.wait(interval)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    close_capture()
                    done.set()

            t = threading.Thread(target=grabber, daemon=True)
            t.start()
            pages = 0
            try:
                while not done.is_set() or not frames.empty():
                    try:
                        path = frames.get(timeout=.2)
                    except queue.Empty:
                        continue
                    crop = cv2.imread(str(path))
                    path.unlink()
                    if crop is None:
                        raise RuntimeError("缓存截图读取失败。")
                    hh, ww = crop.shape[:2]
                    page, meta = parse_page(crop, self.engine, self.dic, page_no=pages + 1,
                                            panel=(0, 0, ww, hh))
                    if self.cfg.get('trace_path'):
                        from .runlog import trace_page
                        trace_page(self.cfg['trace_path'], page.rows[0].pool_category if page.rows else '', page, meta)
                    if page.empty or not page.rows:
                        self.log("当前画面没有可识别记录")
                        continue
                    pages += 1
                    pool = page.rows[0].pool_category or "未知"
                    position = meta.get("page_position")
                    key = ("page", position[0]) if position else ("content", tuple(r.fingerprint for r in page.rows))
                    keep = self._absorb(pool, page.rows, page_key=key)
                    if keep:
                        self.collected.setdefault(pool, []).extend(keep)
                    self.log(f"{pool} · 页码 {position or '未读到'} · 接收 {len(keep)} 条 · "
                             f"OCR {meta.get('ocr_seconds', 0):.2f}s · 待识别 {frames.qsize()} 页")
            finally:
                cancel.set()
                t.join()
            if errors:
                raise errors[0]
        return self.collected

    # ---------------- 去重 / 落盘 ----------------
    def _absorb(self, pool: str, rows: list[Record], page_key=None) -> list[Record]:
        """按 fingerprint 计数额度去重：同一页抓两遍也只算一次。"""
        if page_key is not None:
            key = (pool, page_key)
            if key in self.seen_pages:
                return []
            self.seen_pages.add(key)
            return rows
        page_counts = Counter(r.fingerprint for r in rows)
        used: dict[str, int] = {}
        for fp, m in page_counts.items():
            need = m - self.acc[(pool, fp)]
            if need > 0:
                self.acc[(pool, fp)] += need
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
        result = self.store.apply(doc, self.collected, uid=self.uid,
                                  full_scan_pools=self.full_scan_pools)
        for pool in self.full_scan_pools:
            detail = result['detail'].get(pool, {})
            self.log(f"{pool} 完整校准：本次扫描 {len(self.collected.get(pool, []))} 条，"
                     f"保存后 {detail.get('total', 0)} 条，替换旧差异 {detail.get('reconciled', 0)} 条；旧档案已备份。")
        self.store.save(result["doc"], self.uid)
        self.log(f'保存完成：UID {self.uid or "通用档案"}，共 {len(result["doc"]["records"])} 条；'
                 f'上一份备份：{self.store.last_backup.name if self.store.last_backup else "首次创建，无旧档案"}')

        state = self.store.load_state(self.uid)
        state["last_import_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        state["uid"] = self.uid or state.get("uid", "")
        for pool in self.collected.keys() | self.scan_reasons.keys():
            ps = state.setdefault("pools", {}).setdefault(pool, {})
            ps["full_scan"] = pool in self.full_scan_pools
            if pool in self.full_scan_pools:
                ps["last_scan_count"] = len(self.collected.get(pool, []))
            if pool in self.scan_reasons:
                ps["stop_reason"] = self.scan_reasons[pool]
            ps["count"] = sum(1 for r in result["doc"]["records"]
                              if r.get("pool_category") == pool)
        self.store.save_state(state, self.uid)
        return result

    def all_pools(self) -> list[str]:
        return list(POOL_CATEGORIES)
