"""采集流程（与界面无关）：GUI 和 CLI 共用同一套逻辑。"""
from __future__ import annotations

import threading
import time
import copy
from collections import Counter
from datetime import datetime
from pathlib import Path

from .dicts import Dictionary
from .models import POOL_CATEGORIES, Record
from .ocr import OcrEngine
from .store import Store
from .scan_results import ScanEvidence, repair_from_archive, known_rarity, valid_time, save_scan_result


class UidRequiredError(RuntimeError):
    """OCR 无法确定账号；调用方必须重试、取得手动 UID 或取消。"""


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
        self.calibration_pools: set[str] = set()
        self.withheld_scan_counts: dict[str, int] = {}
        self.rejected_pages: dict[str, set[int]] = {}
        self.unidentified_frames = set()
        self.conflicting_pools = set()
        self.manual_evidence = {}
        self.manual_positions = {}
        self.manual_totals = {}
        self.unlocated_pages = {}
        self.scan_evidence = ScanEvidence()

    def observe_page(self, category, page, meta):
        return self.scan_evidence.observe(category, page, meta)

    def accept_manual_page(self, page, meta, frame_id=''):
        """按位置保留与融合手动页面；字段异常继续处理，不跳过缺页拼接。"""
        meta.pop('rejected_reason', None)
        if page.empty:
            self.unidentified_frames.discard(frame_id)
            return []
        position = meta.get('page_position')
        pools = {r.pool_category for r in page.rows}
        pool = next(iter(pools)) if len(pools) == 1 else ''
        if pool not in POOL_CATEGORIES:
            meta['rejected_reason'] = 'pool_unverified'
            self.unidentified_frames.add(frame_id or f'unknown-{len(self.unidentified_frames)}')
            self.log('⚠ 当前画面无法确认所属卡池，保留诊断并继续处理后续页面；不会将该画面计为抽卡次数。')
            return []
        page = self.observe_page(pool, page, meta)
        valid = bool(position) and (len(page.rows) == 5 if position[0] < position[1] else 1 <= len(page.rows) <= 5)
        valid = valid and bool(meta.get('row_count_verified', True))
        invalid = (not valid or any(r.stars not in (3, 4, 5) or r.gold_conflict or r.rarity_unverified or not r.time
                                   for r in page.rows)
                   or any(a.time < b.time for a, b in zip(page.rows, page.rows[1:])))
        if invalid:
            meta['rejected_reason'] = 'page_evidence_unverified'
            self.rejected_pages.setdefault(pool, set()).add(position[0] if position else 0)
            if not position:
                self.unlocated_pages.setdefault(pool, set()).add(frame_id or 'unknown')
            self.log(f'{pool} 第 {position[0] if position else "未知"} 页有字段正在校准，已保留识别结果，继续处理后续页面。')
            if not valid:
                return []
        key = (pool, position[0])
        evidence = (position[1], tuple((r.time, r.stars == 5) for r in page.rows))
        previous = self.manual_evidence.get(key)
        if previous is not None and previous[0] != evidence[0]:
            meta['rejected_reason'] = 'conflicting_page_evidence'
            self.conflicting_pools.add(pool)
            self.log(f'{pool} 页数发生变化，继续保留本轮结果，暂不自动拼接历史。')
        self.manual_evidence[key] = evidence
        if not invalid:
            self.rejected_pages.setdefault(pool, set()).discard(position[0])
        if frame_id:
            self.unidentified_frames.discard(frame_id)
            self.unlocated_pages.setdefault(pool, set()).discard(frame_id)
            if not self.unlocated_pages[pool]:
                self.rejected_pages[pool].discard(0)
        for i, row in enumerate(page.rows, 1):
            row.page, row.row, row.position_verified = position[0], i, True
        self.manual_positions.setdefault(pool, set()).add(position[0])
        self.manual_totals.setdefault(pool, set()).add(position[1])
        totals = self.manual_totals[pool]
        if len(totals) == 1 and self.manual_positions[pool] == set(range(1, position[1] + 1)):
            self.full_scan_pools.add(pool)
        keep = self._absorb(pool, page.rows, page_key=('page', position[0]))
        if keep:
            self.collected.setdefault(pool, []).extend(keep)
        return keep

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

        manual_uid = str(self.cfg.get('manual_uid', '')).strip()
        if manual_uid:
            from .importer import valid_uid
            self.uid = valid_uid(manual_uid)
            self.log(f'使用本次手动确认的 UID：{self.uid}')
        else:
            uid = read_uid(img, self.engine)
            if not uid:
                raise UidRequiredError('未能识别 UID；请重新识别或手动输入，未写入任何档案。')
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

        if self.stop.is_set():
            self.log('已取消自动采集，不再读取面板或发送点击。')
            return self.collected

        if self.hwnd:
            require_input_access(self.hwnd)

        old_fps = self._old_fps()
        state = self.store.load_state(self.uid)
        if self.cfg.get("full_rescan"):
            old_fps = {}
            self.calibration_pools.update(pools)
        else:
            legacy = {r.get('pool_category') for r in self.store.load(self.uid).get('records', []) if not r.get('draw_index')}
            for category in legacy & set(pools):
                self.log(f'⚠ {category} 旧档案尚未建立可靠抽卡序号，本次可扫描供核验，但不会自动覆盖；请先核验后主动选择完整校准。')
            for category in pools:
                checkpoint = state.get('pools', {}).get(category, {}).get('checkpoint')
                if checkpoint:
                    self.log(f'{category} 上次结束点：序号 {checkpoint.get("draw_index")}，时间 {checkpoint.get("time")}；本次向前增量，不按180天窗口条数删历史。')
        walker = Walker(self.dic, self.engine,
                        {**self.cfg, "window_title": self.title, "hwnd": self.hwnd, "log": self.log,
                         'data_dir': str(self.data_dir), 'uid': self.uid, 'on_page': self.observe_page},
                        stop_event=self.stop)

        img, panel = walker.frame()
        if self.stop.is_set():
            self.log('已取消自动采集，不再读取面板或发送点击。')
            return self.collected
        if panel is None:
            raise RuntimeError("没看到观测记录面板：请先在游戏里打开「概率说明 → 历史记录」页面")
        walker.cat_pos = walker.locate_categories(img, panel)

        for cat in pools:
            if self.stop.is_set():
                break
            self.log(f"扫描 {cat} …")
            rows, full, why = walker.scan_pool(cat, old_fps.get(cat, []), dry_run=bool(self.cfg.get('dry_run')))
            self.scan_reasons[cat] = why
            rejected = getattr(walker, 'rejected_page', None)
            if isinstance(rejected, int):
                self.rejected_pages.setdefault(cat, set()).add(rejected)
            if full:
                self.full_scan_pools.add(cat)
            if not full and (cat in self.calibration_pools or why in {'page_gap', 'incomplete_scan', 'page_not_changed', 'category_not_changed', 'panel_not_found', 'no_rows', 'max_pages', 'arrow_disabled', 'gold_conflict', 'rarity_unverified', 'time_unverified', 'time_order_changed'}):
                self.withheld_scan_counts[cat] = len(rows)
                self.log(f'⚠ {cat} 扫描未完成（{why}）：保留本次识别结果供展示，继续扫描其他卡池；不凭窗口条数覆盖旧档案。')
                continue
            keep = self._absorb(cat, rows)
            if keep:
                self.collected.setdefault(cat, []).extend(keep)
            tag = "（已到最后一页）" if full else ""
            self.log(f"  {cat}：共采集 {len(rows)} 行，本次接收 {len(keep)} 条，停止原因 {why}{tag}")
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
                    import hashlib
                    frame_id = hashlib.sha256(_signature(crop).tobytes()).hexdigest()
                    keep = self.accept_manual_page(page, meta, frame_id)
                    if meta.get('rejected_reason'):
                        try:
                            from .runlog import save_rejected_page
                            saved = save_rejected_page(self.data_dir, self.uid,
                                page.rows[0].pool_category if page.rows else '', page, meta, crop)
                            self.log(f'待核验截图：{saved}')
                        except Exception as exc:
                            self.log(f'⚠ 可疑页诊断保存失败：{exc}；继续保留已读结果。')
                    if not keep:
                        continue
                    pages += 1
                    pool = page.rows[0].pool_category
                    position = meta.get('page_position')
                    self.log(f"{pool} · 页码 {position or '未读到'} · 接收 {len(keep)} 条 · "
                             f"OCR {meta.get('ocr_seconds', 0):.2f}s · 待识别 {frames.qsize()} 页")
            finally:
                cancel.set()
                t.join()
            if errors:
                raise errors[0]
        for pool, seen in self.manual_positions.items():
            totals = self.manual_totals[pool]
            if len(totals) == 1 and seen == set(range(1, next(iter(totals)) + 1)):
                self.full_scan_pools.add(pool)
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
        groups = {}
        for r in doc.get('records', []):
            groups.setdefault(r.get('pool_category', ''), []).append(r)
        for pool, records in groups.items():
            if all(r.get('draw_index') for r in records):
                records.sort(key=lambda r: r['draw_index'], reverse=True)
            out[pool] = [Store._fp(r) for r in records]
        return out

    def finalize(self) -> dict:
        doc = self.store.load(self.uid)
        from .draw_sequence import rank, validate_positions, SequenceConflict
        for pool in {category for category, _ in self.scan_evidence.pages}:
            rows = self.scan_evidence.rows(pool)
            complete = self.scan_evidence.complete(pool)
            old = [row for row in doc.get('records', []) if row.get('pool_category') == pool]
            rows, corrected = repair_from_archive(old, rows, complete=complete)
            if corrected:
                self.log(f'{pool} 已按唯一历史位置自动校正 {corrected} 条，不改变原有五星位置。')
            self.scan_evidence.update_rows(pool, rows)
            self.collected[pool] = rows
            if complete:
                self.full_scan_pools.add(pool)
            if rows and all(row.position_verified and known_rarity(row) and valid_time(row.time) for row in rows):
                self.rejected_pages.pop(pool, None)
                self.withheld_scan_counts.pop(pool, None)
        detail, total_new = {}, 0
        for pool, rows in list(self.collected.items()):
            previous = [r for r in doc.get('records', []) if r.get('pool_category') == pool]
            reason = ''
            pending = self.rejected_pages.get(pool, set())
            if pending or pool in self.conflicting_pools or (self.unidentified_frames and not self.scan_evidence.complete(pool)):
                reason = 'manual_rejected_page'
            elif not previous and pool not in self.full_scan_pools:
                reason = 'first_scan_incomplete'
            if previous and any(not r.get('draw_index') for r in previous) and not self.cfg.get('full_rescan'):
                reason = 'legacy_sequence_unverified'
            try:
                if reason:
                    raise SequenceConflict(reason)
                ordered = sorted(rows, key=rank)
                validate_positions(ordered)
                if rank(ordered[0]) != 1:
                    raise SequenceConflict('必须从第 1 页开始，不把缺页当成少抽。')
                if self.cfg.get('full_rescan') and pool not in self.full_scan_pools:
                    raise SequenceConflict('完整校准未覆盖全部页面。')
                merged = self.store.apply(copy.deepcopy(doc), {pool: ordered}, uid=self.uid,
                                          full_scan_pools={pool} if pool in self.full_scan_pools else set())
                doc = merged['doc']
                total_new += merged['new']
                detail.update(merged['detail'])
                self.collected[pool] = ordered
            except (SequenceConflict, ValueError) as exc:
                self.withheld_scan_counts[pool] = len(rows)
                if reason != 'first_scan_incomplete' or pool not in self.scan_reasons:
                    self.scan_reasons[pool] = reason or 'sequence_unverified'
                self.full_scan_pools.discard(pool)
                self.collected.pop(pool)
                self.log(f'{pool} 已保留本轮识别结果：{exc}；无法确认的区间单独标记，其余结果可直接查看。')
        for pool, pending in self.rejected_pages.items():
            if pending and pool not in detail:
                self.withheld_scan_counts.setdefault(pool, 0)
                self.scan_reasons[pool] = 'manual_rejected_page'
        result = {'doc': doc, 'new': total_new, 'detail': detail}
        if self.unidentified_frames:
            self.withheld_scan_counts['未识别页面'] = len(self.unidentified_frames)
        for pool, count in self.withheld_scan_counts.items():
            result['detail'][pool] = dict(new=0, total=sum(r.get('pool_category') == pool for r in result['doc']['records']),
                                         full_scan=False, withheld=True, scanned=count, reconciled=0,
                                         rejected_pages=sorted(self.rejected_pages.get(pool, set())))
        for pool in self.full_scan_pools:
            detail = result['detail'].get(pool, {})
            self.log(f"{pool} 完整校准：本次扫描 {len(self.collected.get(pool, []))} 条，"
                     f"保存后 {detail.get('total', 0)} 条，替换旧差异 {detail.get('reconciled', 0)} 条；将在写入前备份旧档案。")
        state = self.store.load_state(self.uid)
        state["last_import_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        state["uid"] = self.uid or state.get("uid", "")
        if self.unidentified_frames:
            state['pending_manual_scan'] = {'frames': len(self.unidentified_frames), 'at': state['last_import_at']}
        elif self.collected:
            state.pop('pending_manual_scan', None)
        for pool in self.collected.keys() | self.scan_reasons.keys():
            ps = state.setdefault("pools", {}).setdefault(pool, {})
            ps["full_scan"] = pool in self.full_scan_pools
            if pool in self.full_scan_pools:
                ps["last_scan_count"] = len(self.collected.get(pool, []))
            if pool in self.scan_reasons:
                ps["stop_reason"] = self.scan_reasons[pool]
            if pool in self.withheld_scan_counts:
                ps['pending_scan'] = {'reason': self.scan_reasons.get(pool, 'unverified'),
                                      'pages': sorted(self.rejected_pages.get(pool, set())),
                                      'at': state['last_import_at']}
            elif pool in self.collected:
                ps.pop('pending_scan', None)
            ps["count"] = sum(1 for r in result["doc"]["records"]
                              if r.get("pool_category") == pool)
            if pool in self.collected:
                records = [r for r in result['doc']['records'] if r.get('pool_category') == pool]
                if records and all(r.get('draw_index') for r in records):
                    head = max(records, key=lambda r: r['draw_index'])
                    ps['checkpoint'] = {k: head.get(k) for k in ('draw_index', 'time', 'name', 'stars')}
        self.store.save_pair(result['doc'], state, self.uid)
        preview = self.scan_evidence.document(self.uid, self.withheld_scan_counts,
                                               set(self.collected), result['doc']['records'])
        preview['unassigned_frames'] = len(self.unidentified_frames)
        saved_doc = dict(result['doc'])
        saved_doc['storage_revision'] = int(result['doc'].get('storage_revision', 0) or 0) + 1
        preview['archive_hash'] = self.store._hash_bytes(self.store._json_bytes(saved_doc))
        preview_saved = False
        if self.scan_evidence.pages:
            try:
                preview_saved = save_scan_result(self.data_dir, self.uid, preview)
            except OSError as exc:
                self.log(f'⚠ 已确认档案已保存，但本次识别结果视图保存失败：{exc}。请检查磁盘空间和目录权限。')
        result['scan_preview'] = preview['scan_preview'] and preview_saved
        result['scan_preview_saved'] = preview_saved
        result['scanned'] = len(preview['records'])
        self.log(f'保存完成：UID {self.uid or "通用档案"}，共 {len(result["doc"]["records"])} 条；'
                 f'上一份备份：{self.store.last_backup.name if self.store.last_backup else "首次创建，无旧档案"}')
        return result

    def all_pools(self) -> list[str]:
        return list(POOL_CATEGORIES)
