"""命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from .paths import data_dir, pkg_root

PROJECT_ROOT = pkg_root()
DATA_DIR = data_dir()


def imread_unicode(path: Path) -> np.ndarray | None:
    """cv2.imread 在 Windows 上读不了中文路径，用 imdecode 绕开。"""
    import cv2

    buf = np.fromfile(str(path), dtype=np.uint8)
    if buf.size == 0:
        return None
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def load_config(path: str | None) -> dict:
    if not path:
        # exe 版的数据目录在 <exe 同级>\data，配置也跟着放那儿，别让用户去 _internal 里找
        for cand in (data_dir() / "config.local.yaml", PROJECT_ROOT / "config.local.yaml"):
            if cand.exists():
                path = str(cand)
                break
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    try:
        import yaml
    except ImportError:
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _dic():
    from .dicts import Dictionary
    return Dictionary()


def _engine(backend: str):
    from .ocr import OcrEngine
    return OcrEngine(backend)


# ---------------- 子命令 ----------------------------


def cmd_parse(args):
    """离线：图片 → 记录 → 合并 → JSON。"""
    from .parser import parse_page
    from .store import Store

    dic = _dic()
    engine = _engine(args.backend)
    files = sorted(Path(f) for f in args.images)
    if not files:
        print("没有输入图片", file=sys.stderr)
        return 2

    all_rows = []
    for i, f in enumerate(files):
        img = imread_unicode(f)
        if img is None:
            print(f"[skip] 读不到图片：{f}", file=sys.stderr)
            continue
        page, meta = parse_page(
            img, engine, dic,
            page_no=args.page + i,
            hint_category=args.pool or "",
            debug_dir=Path(args.debug) if args.debug else None,
        )
        if page.empty:
            print(f"[{f.name}] 暂无记录")
            continue
        print(f"[{f.name}] panel={meta.get('panel')} rows={len(page.rows)}")
        for r in page.rows:
            flag = " ?" if r.suspect else ""
            print(f"    {r.time:16} {r.type:4} {r.name:10} {r.stars}★{flag} | {r.pool_name} | {r.pool_category}")
        all_rows.extend(page.rows)

    store = Store(Path(args.data))
    doc = store.load(args.uid)
    by_pool = {}
    for r in all_rows:
        by_pool.setdefault(r.pool_category or "未知", []).append(r)
    result = store.apply(doc, by_pool, uid=args.uid)

    out = Path(args.out) if args.out else store.records_path(args.uid)
    if args.out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result["doc"], ensure_ascii=False, indent=1), encoding="utf-8")
    else:
        store.save(result["doc"], args.uid)

    print(f"\n新增 {result['new']} 条 → {out}")
    for pool, d in result["detail"].items():
        print(f"  {pool}: +{d['new']} (共 {d['total']})")
    return 0


def cmd_capture(args):
    """在游戏里自动翻页采集。"""
    from .dicts import Dictionary
    from .models import POOL_CATEGORIES
    from .ocr import OcrEngine
    from .store import Store
    from .walker import Walker

    cfg = load_config(args.config)
    if getattr(args, 'full_rescan', False):
        cfg['full_rescan'] = True
    cfg.setdefault("debug_dir", args.debug or "")
    if args.pages:
        cfg["max_pages"] = args.pages
    if args.delay:
        cfg["page_delay"] = args.delay
    if args.window:
        cfg["window_title"] = args.window

    dic = Dictionary()
    engine = OcrEngine(args.backend)
    store = Store(Path(args.data))

    pools = list(POOL_CATEGORIES) if args.pool in (None, ["all"]) else args.pool
    walker = Walker(dic, engine, cfg)
    if not args.uid:
        uid = walker.detect_uid()
        if uid:
            args.uid = uid
            print(f"检测到 UID {uid}")

    doc = store.load(args.uid)
    state = store.load_state(args.uid)
    old_fps: dict[str, list[str]] = {}
    for r in doc.get("records", []):
        old_fps.setdefault(r.get("pool_category", ""), []).append(Store._fp(r))
    if cfg.get('full_rescan'):
        old_fps = {}

    rows_by_pool, full, reasons = walker.scan_all(old_fps, pools=pools, dry_run=args.dry_run)

    for cat in pools:
        print(f"  {cat}: {len(rows_by_pool.get(cat, []))} 条, 停止原因={reasons.get(cat)}"
              f"{' (完整扫完)' if cat in full else ''}")

    if args.dry_run:
        print("dry-run：不写文件")
        return 0

    safe_rows = {}
    for cat, rows in rows_by_pool.items():
        previous = [r for r in doc.get('records', []) if r.get('pool_category') == cat]
        if previous and any(not r.get('draw_index') for r in previous) and not cfg.get('full_rescan'):
            print(f'  {cat}: 旧档案顺序待核验，不按当前180天窗口自动覆盖；核验后使用 --full-rescan')
        elif cat in full or reasons.get(cat) in {'overlap', 'user_stop'}:
            safe_rows[cat] = rows
        else:
            print(f'  {cat}: 扫描未完成，本次结果不合并旧档案（详见停止原因）')
    result = store.apply(doc, safe_rows, uid=args.uid, full_scan_pools=full)
    store.save(result["doc"], args.uid)

    from datetime import datetime
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    state["last_import_at"] = now
    state["uid"] = args.uid or state.get("uid", "")
    for cat in pools:
        rows = rows_by_pool.get(cat, [])
        ps = state.setdefault("pools", {}).setdefault(cat, {})
        ps["last_record_time"] = rows[0].time if rows else ps.get("last_record_time", "")
        ps["count"] = sum(1 for r in result["doc"]["records"] if r.get("pool_category") == cat)
        ps["full_scan"] = cat in full
    store.save_state(state, args.uid)

    print(f"\n新增 {result['new']} 条，已写入 {store.records_path(args.uid)}")
    return 0


def cmd_report(args):
    """JSON → 分析页 HTML。"""
    from .report import render

    src = Path(args.inp)
    if not src.exists():
        print(f"找不到 {src}", file=sys.stderr)
        return 2
    doc = json.loads(src.read_text(encoding="utf-8"))
    html = render(doc, src.parent)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"已生成 {out}")
    return 0


def cmd_state(args):
    from .store import Store

    store = Store(Path(args.data))
    state = store.load_state(args.uid)
    print(json.dumps(state, ensure_ascii=False, indent=1))
    doc = store.load(args.uid)
    print(f"records: {len(doc.get('records', []))} 条")
    return 0


def cmd_gui(args):
    from .gui import run

    cfg = load_config(getattr(args, "config", ""))
    run(Path(args.data), cfg)
    return 0


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["gui"]      # 不带参数直接开界面

    ap = argparse.ArgumentParser(prog="apurl", description="蓝色星原：旅谣 抽卡记录读屏工具")
    from . import __version__
    ap.add_argument("--version", action="version", version=f"apurl {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--data", default=str(DATA_DIR), help="数据目录")
        p.add_argument("--uid", default="", help="账号 UID，多账号隔离")
        p.add_argument("--backend", default="auto", help="OCR 后端")

    p0 = sub.add_parser("gui", help="打开图形界面（默认）")
    p0.add_argument("--config", default="", help="配置文件")
    common(p0)
    p0.set_defaults(func=cmd_gui)

    p1 = sub.add_parser("parse", help="离线解析截图")
    p1.add_argument("images", nargs="+")
    p1.add_argument("--pool", default="", help="分类名（留空则按卡池名反推）")
    p1.add_argument("--page", type=int, default=1, help="起始页码")
    p1.add_argument("--out", default="", help="导出 JSON 路径")
    p1.add_argument("--debug", default="", help="调试图输出目录")
    common(p1)
    p1.set_defaults(func=cmd_parse)

    p2 = sub.add_parser("capture", help="在游戏中自动翻页采集")
    p2.add_argument("--pool", nargs="*", default=None, help="只扫指定分类")
    p2.add_argument("--pages", type=int, default=0, help="最多翻几页/池")
    p2.add_argument("--delay", type=float, default=0.0, help="翻页后等待秒数")
    p2.add_argument("--window", default="", help="窗口标题关键词")
    p2.add_argument("--config", default="", help="配置文件")
    p2.add_argument("--debug", default="", help="调试图目录")
    p2.add_argument("--dry-run", action="store_true", help="只截图不点击、不写文件")
    p2.add_argument('--full-rescan', action='store_true', help='主动完整校准旧档案；不因窗口数量差异自动触发')
    common(p2)
    p2.set_defaults(func=cmd_capture)

    p3 = sub.add_parser("report", help="生成分析页")
    p3.add_argument("--in", dest="inp", default=str(DATA_DIR / "records.json"))
    p3.add_argument("--out", default=str(DATA_DIR / "report.html"))
    p3.set_defaults(func=cmd_report)

    p4 = sub.add_parser("state", help="查看导入状态")
    common(p4)
    p4.set_defaults(func=cmd_state)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
