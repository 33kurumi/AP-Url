"""把一页截图解析成 Record 列表。"""
from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .dicts import Dictionary
from .layout import FALLBACK_COLS, detect_header, find_panel, group_rows, row_bg_color, text_row_centers
from .models import Page, Record, VALID_STARS
from .ocr import OcrEngine

FULL2HALF = str.maketrans({"（": "(", "）": ")", "：": ":", "／": "/", "－": "-", "　": " "})
FULL2HALF.update(str.maketrans("０１２３４５６７８９", "0123456789"))
STAR_RE = re.compile(r"\(\s*([0-9]+)\s*星\s*\)")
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
    """把 OCR 变形统一成 YYYY-MM-DD HH:MM，并拒绝不存在的日期或时间。"""
    t = text.translate(FULL2HALF).replace(" ", "")
    for pattern in (TIME_RE, TIME_COMPACT):
        m = pattern.search(t)
        if not m:
            continue
        y, mo, d, hh, mm = (int(value) for value in m.groups())
        try:
            datetime(y, mo, d, hh, mm)
        except ValueError:
            return ""
        return f"{y:04d}-{mo:02d}-{d:02d} {hh:02d}:{mm:02d}"
    return ""


def _reread_cell(engine: OcrEngine, panel_img: np.ndarray, row: dict, column: int, validator=None) -> str:
    """只对异常字段做原图、放大和对比度单行 OCR；不点击或改变页码。"""
    if not hasattr(engine, 'read_line'):
        return ""
    boxes = row.get('cell_boxes', [])
    if column >= len(boxes) or boxes[column] is None:
        return ""
    x0, y0, x1, y1 = (int(v) for v in boxes[column])
    h, w = panel_img.shape[:2]
    pad = 4
    crop = panel_img[max(0, y0 - pad):min(h, y1 + pad), max(0, x0 - pad):min(w, x1 + pad)]
    if crop.size == 0:
        return ""
    # 只处理异常的小区域；正常页面不增加整张 OCR。
    variants = [crop, cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)]
    gray = cv2.cvtColor(variants[-1], cv2.COLOR_BGR2GRAY)
    variants.append(cv2.cvtColor(cv2.createCLAHE(clipLimit=2, tileGridSize=(4, 4)).apply(gray), cv2.COLOR_GRAY2BGR))
    for variant in variants:
        try:
            value = engine.read_line(variant).strip()
            if value and (validator is None or validator(value)):
                return value
        except Exception:
            continue
    return ""


def _cell_boxes(row, cols, width):
    bounds = [int(width * .19), *[int(width * (a + b) / 2) for a, b in zip(cols, cols[1:])], int(width * .95)]
    boxes = row.setdefault('cell_boxes', [None] * 4)
    for col in range(4):
        if boxes[col] is None:
            boxes[col] = (bounds[col], row['bbox'][1], bounds[col + 1], row['bbox'][3])


def _recover_visual_rows(rows, panel_img, engine, dic, cols, header_y, position):
    """用独立文字行位置补漏检行；不凭页数伪造名称或星级。"""
    h, w = panel_img.shape[:2]
    centers = text_row_centers(panel_img, header_y)
    if not 1 <= len(centers) <= 5:
        return rows, False
    tolerance = max(8, h * .022)
    if any(min(abs(row['cy'] - y) for y in centers) > tolerance for row in rows):
        return rows, False
    result = []
    for center in centers:
        matched = [row for row in rows if abs(row['cy'] - center) <= tolerance]
        if len(matched) > 1:
            return rows, False
        if matched:
            result.append(matched[0])
            continue
        row = {'cells': ['', '', '', ''], 'scores': [0.] * 4,
               'bbox': (w * .19, center - h * .022, w * .95, center + h * .022), 'cy': center}
        _cell_boxes(row, cols, w)
        row['cells'][1] = _reread_cell(engine, panel_img, row, 1,
            lambda value: split_stars(value)[1] in VALID_STARS or dic.item_stars(dic.fix_item_name(split_stars(value)[0])[0]) in VALID_STARS)
        row['cells'][3] = _reread_cell(engine, panel_img, row, 3, normalize_time)
        # 光标、分隔线或噪声不能变成一条抽卡记录。
        if not row['cells'][1] or not normalize_time(row['cells'][3]):
            return rows, False
        result.append(row)
    return result, True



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
        current_score = getattr(engine, 'last_line_score', 1.0)
        total = engine.read_line(panel_img[int(ph * .825):int(ph * .875), int(pw * .573):int(pw * .605)])
        total_score = getattr(engine, 'last_line_score', 1.0)
        scores = [value if isinstance(value, (int, float)) else 1.0 for value in (current_score, total_score)]
        meta['page_confidence'] = min(scores)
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

    body_items = [item for item in items if (item[0][1] + item[0][3]) / 2 < ph * .77]
    rows = group_rows(body_items, pw, cols, header_y)
    for row in rows:
        _cell_boxes(row, cols, pw)
    rows, visual_count = _recover_visual_rows(rows, panel_img, engine, dic, cols, header_y, position)
    meta['row_count_verified'] = len(rows) == 5 or visual_count
    meta["row_count"] = len(rows)
    meta["col_centers"] = cols

    out: list[Record] = []
    meta['field_retries'] = 0
    for idx, row in enumerate(rows, start=1):
        type_raw, name_raw, pool_raw, time_raw = row["cells"]
        retries = 0
        name, stars = split_stars(name_raw)

        # 只有异常字段才进行单行重读；这是对同一张图再次识别，不会点击或翻页。
        time_fixed = normalize_time(time_raw)
        if not time_fixed:
            alternate_time = _reread_cell(engine, panel_img, row, 3, normalize_time)
            retries += 1
            time_fixed = normalize_time(alternate_time)
            if time_fixed:
                time_raw = alternate_time
        if not name or stars not in VALID_STARS:
            alternate_name = _reread_cell(engine, panel_img, row, 1,
                lambda value: split_stars(value)[1] in VALID_STARS or dic.item_stars(dic.fix_item_name(split_stars(value)[0])[0]) in VALID_STARS)
            retries += 1
            if alternate_name:
                alternate_text, alternate_stars = split_stars(alternate_name)
                if not name and alternate_text:
                    name = alternate_text
                if stars not in VALID_STARS:
                    stars = alternate_stars

        name_fixed, name_suspect = dic.fix_item_name(name)
        catalog_stars = dic.item_stars(name_fixed)
        color_stars = guess_stars_by_color(row_bg_color(panel_img, row['bbox']))
        boundary_conflict = (stars in VALID_STARS and catalog_stars in VALID_STARS
                             and (stars == 5) != (catalog_stars == 5))
        if boundary_conflict and color_stars != 5:
            # 五星边界有分歧时不能只凭目录覆盖文字；重新识别同一单元格作单行复核。
            alternate = _reread_cell(engine, panel_img, row, 1)
            retries += 1
            alternate_name, alternate_stars = split_stars(alternate)
            alternate_fixed, _ = dic.fix_item_name(alternate_name)
            if alternate_fixed == name_fixed and alternate_stars == catalog_stars:
                stars = alternate_stars
                boundary_conflict = False
        text_stars = stars
        missing_stars = stars not in VALID_STARS
        gold_conflict = boundary_conflict
        rarity_unverified = False

        # 目录星级可纠正普通 OCR 错误；金色背景与目录/文字仍冲突时必须复核。
        if color_stars == 5 and (text_stars in (3, 4) or catalog_stars in (3, 4)):
            gold_conflict = catalog_stars != 5
        if catalog_stars in (3, 4, 5) and not gold_conflict:
            if stars not in (0, catalog_stars):
                name_suspect = True
            stars = catalog_stars
        elif color_stars == 5:
            stars = 5 if not gold_conflict else stars
        if stars not in VALID_STARS:
            # 无文字、无金色、无目录时不能证明它不是五星。保留待核验标记，拒绝确定顺序。
            rarity_unverified = True
            stars = 0

        pool_fixed = dic.fix_pool_name(pool_raw)

        # 分类优先用「卡池名称」反推（分类与池 1:1），比读左侧高亮稳。
        category = ""
        for pid, p in dic.pools.items():
            if p["name"] == pool_fixed:
                category = dic.categories.get(int(p["category"]), "")
                break
        category = category or dic.fix_category(hint_category)

        suspect = name_suspect or not time_fixed or missing_stars or gold_conflict or rarity_unverified
        scores = [score for score in row.get('scores', []) if score > 0]
        meta['field_retries'] += retries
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
            rarity_unverified=rarity_unverified,
            ocr_confidence=min(scores) if scores else 0.0,
            ocr_retries=retries,
        ))

    if position and position[0] < position[1] and len(out) != 5:
        # 非末页的五个位置由游戏页码证明。无法映射漏检行时，保留五个未知槽位，
        # 不把剩下四行前移，不猜漏掉的是普通记录还是五星。
        meta['unplaced_rows'] = [row.to_dict() for row in out]
        out = [Record(hint_category or (out[0].pool_category if out else ''), '', '未识别条目',
                      stars=0, page=position[0], row=i, suspect=True, rarity_unverified=True)
               for i in range(1, 6)]
        meta['row_count_verified'] = True

    if debug_dir:
        debug_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(debug_dir / f"panel_p{page_no}.png"), panel_img)
        meta["debug_panel"] = str(debug_dir / f"panel_p{page_no}.png")

    return Page(page_no=position[0] if position else page_no, rows=out,
                total_pages=position[1] if position else None), meta
