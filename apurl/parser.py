"""把一页截图解析成 Record 列表。"""
from __future__ import annotations

import re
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

    items = engine.run(panel_img)
    meta["items"] = len(items)
    texts = [t for _, t, _ in items]
    if any("暂无记录" in t for t in texts):
        meta["empty_text"] = True
        return Page(page_no=page_no, rows=[], empty=True), meta

    cols, header_y = detect_header(items, pw)
    if cols is None:
        cols = list(FALLBACK_COLS)
        header_y = ph * 0.14
        meta["header_fallback"] = True

    rows = group_rows(items, pw, cols, header_y)
    meta["row_count"] = len(rows)
    meta["col_centers"] = cols

    out: list[Record] = []
    for idx, row in enumerate(rows, start=1):
        type_raw, name_raw, pool_raw, time_raw = row["cells"]
        name, stars = split_stars(name_raw)
        if stars == 0:
            stars = guess_stars_by_color(row_bg_color(panel_img, row["bbox"]))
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

        suspect = name_suspect or not time_fixed or stars == 0
        out.append(Record(
            pool_category=category,
            time=time_fixed,
            name=name_fixed,
            type=type_raw.strip(),
            stars=stars,
            pool_name=pool_fixed,
            page=page_no,
            row=idx,
            raw_name=name_raw.strip(),
            suspect=suspect,
        ))

    if debug_dir:
        debug_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(debug_dir / f"panel_p{page_no}.png"), panel_img)
        meta["debug_panel"] = str(debug_dir / f"panel_p{page_no}.png")

    return Page(page_no=page_no, rows=out), meta
