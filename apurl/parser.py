"""把一页截图解析成 Record 列表。"""
from __future__ import annotations

import re
import time
from pathlib import Path

import cv2
import numpy as np

from .dicts import Dictionary
from .layout import FALLBACK_COLS, detect_header, find_panel, group_rows, row_bg_color
from .models import Page, Record
from .ocr import OcrEngine

FULL2HALF = str.maketrans({"（": "(", "）": ")", "：": ":", "／": "/", "－": "-", "　": " "})
STAR_RE = re.compile(r"\(\s*([0-9])\s*星\s*\)")
TIME_RE = re.compile(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\s*(\d{1,2}):(\d{2})")
TIME_COMPACT = re.compile(r"(20\d{2})(\d{2})(\d{2})(\d{2}):(\d{2})")
UID_RE = re.compile(r"UID[:：]?(\d{6,})", re.I)
PAGE_RE = re.compile(r"^(\d{1,3})/(\d{1,3})$")


def page_position(items, panel_w: int, panel_h: int) -> tuple[int, int] | None:
    """只在底部页码区域匹配，防止把日期或说明文字当页码。"""
    tokens = []
    for (x0, y0, x1, y1), text, _ in items:
        if 0.50 < (x0 + x1) / 2 / panel_w < 0.64 and y0 > panel_h * 0.77:
            tokens.append((x0, text.translate(FULL2HALF).replace(" ", "")))
    text = "".join(t for _, t in sorted(tokens))
    m = PAGE_RE.fullmatch(text)
    if m:
        current, total = map(int, m.groups())
        if 1 <= current <= total:
            return current, total
    return None


def read_uid(img: np.ndarray, engine: OcrEngine) -> str:
    """读屏幕左下角的 UID，用来给不同账号分文件。读不到就返回空串。"""
    h, w = img.shape[:2]
    crop = img[int(h * 0.83):, : int(w * 0.42)]
    try:
        items = engine.run(crop)
    except Exception:
        return ""
    for _, text, _ in items:
        m = UID_RE.search(text.translate(FULL2HALF).replace(" ", ""))
        if m:
            return m.group(1)
    return ""


def normalize_time(text: str) -> str:
    """把各种 OCR 变形统一成 YYYY-MM-DD HH:MM。

    实测变形：「2026-11-2712:22」「2026-11-27 12:22」「2026-11-2701:48」。
    """
    t = text.translate(FULL2HALF).replace(" ", "")
    m = TIME_RE.search(t)
    if m:
        y, mo, d, hh, mm = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d} {int(hh):02d}:{mm}"
    m = TIME_COMPACT.search(t)
    if m:
        y, mo, d, hh, mm = m.groups()
        return f"{y}-{mo}-{d} {hh}:{mm}"
    return ""


def split_stars(text: str) -> tuple[str, int]:
    """「焰境之灵(3星）」→ ("焰境之灵", 3)"""
    t = text.translate(FULL2HALF).strip()
    m = STAR_RE.search(t)
    stars = int(m.group(1)) if m else 0
    name = STAR_RE.sub("", t).strip()
    return name, stars


def guess_stars_by_color(bgr: tuple[int, int, int]) -> int:
    """5 星行整行是金黄底，这是图3 实测；4/3 星靠文本，不靠颜色。"""
    b, g, r = int(bgr[0]), int(bgr[1]), int(bgr[2])
    if r >= 205 and g >= 175 and b <= 195 and (r - b) >= 25:
        return 5
    return 0


def parse_page(
    img: np.ndarray,
    engine: OcrEngine,
    dic: Dictionary,
    page_no: int = 1,
    hint_category: str = "",
    debug_dir: Path | None = None,
    panel: tuple[int, int, int, int] | None = None,
) -> tuple[Page, dict]:
    """返回 (Page, meta)。meta 里带面板框和原始 OCR 结果，方便调参。

    panel 显式传入时说明 img 已经是裁好的面板图（手动模式为了省 OCR 时间会先裁再排队）。
    """
    meta: dict = {"panel": None, "items": 0, "empty_text": False}

    if panel is None:
        panel = find_panel(img)
    if panel is None:
        meta["error"] = "panel_not_found"
        return Page(page_no=page_no, rows=[]), meta
    meta["panel"] = panel
    px, py, pw, ph = panel
    panel_img = img[py:py + ph, px:px + pw]

    # 只识别表格和底部页码，排除菜单和很长的说明文字。
    x0, x1 = int(pw * 0.18), int(pw * 0.96)
    y0, y1 = int(ph * 0.27), int(ph * 0.91)
    started = time.perf_counter()
    items = [((a + x0, b + y0, c + x0, d + y0), text, score)
             for (a, b, c, d), text, score in engine.run(panel_img[y0:y1, x0:x1])]
    meta["ocr_seconds"] = time.perf_counter() - started
    position = page_position(items, pw, ph)
    if position is None and hasattr(engine, "read_line"):
        # 大字号当前页与小字号总页数分别识别，避免斜线被读成 i 或直接漏掉。
        current = engine.read_line(panel_img[int(ph * .795):int(ph * .865), int(pw * .525):int(pw * .567)])
        total = engine.read_line(panel_img[int(ph * .825):int(ph * .875), int(pw * .573):int(pw * .605)])
        text = f"{current}/{total}".translate(FULL2HALF).replace(" ", "")
        position = page_position([((pw * .54, ph * .80, pw * .595, ph * .87), text, 1)], pw, ph)
    meta["ocr_seconds"] = time.perf_counter() - started
    meta["page_position"] = position
    meta["items"] = len(items)
    texts = [t for _, t, _ in items]
    if any("暂无记录" in t for t in texts):
        meta["empty_text"] = True
        return Page(page_no=page_no, rows=[], empty=True), meta

    cols, header_y = detect_header(items, pw)
    if cols is None:
        cols = list(FALLBACK_COLS)
        header_y = ph * 0.27
        meta["header_fallback"] = True

    rows = group_rows(items, pw, cols, header_y)
    meta["row_count"] = len(rows)
    meta["col_centers"] = cols

    out: list[Record] = []
    for idx, row in enumerate(rows, start=1):
        type_raw, name_raw, pool_raw, time_raw = row["cells"]
        name, stars = split_stars(name_raw)
        color_stars = guess_stars_by_color(row_bg_color(panel_img, row['bbox']))
        gold_conflict = color_stars == 5 and stars in (3, 4)
        if stars == 0:
            stars = color_stars
        missing_stars = stars == 0
        if stars == 0:
            stars = 3   # 兜底，并在 suspect 里标出来

        name_fixed, name_suspect = dic.fix_item_name(name)
        pool_fixed = dic.fix_pool_name(pool_raw)
        time_fixed = normalize_time(time_raw)

        # 分类优先用「卡池名称」反推（分类与池 1:1），比读左侧高亮稳
        category = ""
        for pid, p in dic.pools.items():
            if p["name"] == pool_fixed:
                category = dic.categories.get(int(p["category"]), "")
                break
        category = category or dic.fix_category(hint_category)

        suspect = name_suspect or not time_fixed or missing_stars or gold_conflict
        out.append(Record(
            pool_category=category,
            time=time_fixed,
            name=name_fixed,
            type=type_raw.strip(),
            stars=stars,
            pool_name=pool_fixed,
            page=position[0] if position else page_no,
            row=idx,
            raw_name=name_raw.strip(),
            suspect=suspect,
            gold_conflict=gold_conflict,
        ))

    if debug_dir:
        debug_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(debug_dir / f"panel_p{page_no}.png"), panel_img)
        meta["debug_panel"] = str(debug_dir / f"panel_p{page_no}.png")

    return Page(page_no=position[0] if position else page_no, rows=out,
                total_pages=position[1] if position else None), meta
