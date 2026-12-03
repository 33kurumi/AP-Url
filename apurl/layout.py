"""面板/表头/行 的定位。全部基于相对比例，适配任意分辨率。"""
from __future__ import annotations

import cv2
import numpy as np

Panel = tuple[int, int, int, int]   # x, y, w, h

# 表头缺失时的兜底列中心（相对面板宽度的比例），来自 2560x1600 实测
FALLBACK_COLS = (0.230, 0.528, 0.700, 0.847)
# 面板内 x 比例小于此值的是左侧分类菜单，不是表格
SIDEBAR_X = 0.19


def find_panel(img: np.ndarray) -> Panel | None:
    """找游戏弹窗面板：高亮度 + 低饱和的大连通域。"""
    # 抓图频率高时，不必每帧在 2K/4K 图上做大核形态学运算。
    original_h, original_w = img.shape[:2]
    scale = min(1.0, 960 / original_w)
    if scale < 1:
        img = cv2.resize(img, (960, round(original_h * scale)), interpolation=cv2.INTER_AREA)
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (0, 0, 185), (180, 48, 255))

    k = max(9, int(min(h, w) * 0.02))
    k += 1 - k % 2
    kernel = np.ones((k, k), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((max(5, k // 2),) * 2, np.uint8))

    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not contours:
        return None
    c = max(contours, key=cv2.contourArea)
    x, y, pw, ph = cv2.boundingRect(c)
    if pw < w * 0.4 or ph < h * 0.3:
        return None
    ratio = pw / ph
    if not (1.6 <= ratio <= 3.2):
        return None
    if cv2.contourArea(c) / (pw * ph) < 0.85:
        return None
    return (round(x / scale), round(y / scale),
            min(original_w - round(x / scale), round(pw / scale)),
            min(original_h - round(y / scale), round(ph / scale)))


# (表头关键词, 列下标)。顺序敏感：必须先匹配「卡池」再匹配「名称」，
# 先「抽卡时间」再「时间」，否则「卡池名称」会被当成名称列。
HEADER_RULES = (
    ("类型", 0),
    ("卡池", 2),
    ("抽卡时间", 3),
    ("时间", 3),
    ("名称", 1),
)
HEADER_MAX_LEN = 6   # 表头很短；长句里的「时间」是免责说明，必须排除


def detect_header(items, panel_w: int) -> tuple[list[float] | None, float | None]:
    """用表头四个词反推列中心与表头 y。找不到就返回 None，让上层走兜底比例。

    items: [(box, text, score)]，坐标相对面板。
    """
    found: dict[int, tuple[float, float]] = {}
    for (x0, y0, x1, y1), text, _ in items:
        t = text.replace(" ", "")
        if len(t) > HEADER_MAX_LEN:
            continue
        for key, idx in HEADER_RULES:
            if key in t and idx not in found:
                found[idx] = ((x0 + x1) / 2 / panel_w, float(y0))
                break
    if len(found) >= 3 and 1 in found:
        cols = []
        for i in range(4):
            cols.append(found[i][0] if i in found else FALLBACK_COLS[i])
        header_y = min(v[1] for v in found.values())
        return cols, header_y
    return None, None


def group_rows(items, panel_w: int, col_centers: list[float], header_y: float | None):
    """把 OCR 文本块聚成「行 × 4 列」。

    返回 [{'cells': [类型, 名称, 卡池, 时间], 'bbox': (x0,y0,x1,y1), 'cy': float}]
    """
    col_px = [c * panel_w for c in col_centers]
    bounds = [0.0]
    for i in range(1, len(col_px)):
        bounds.append((col_px[i] + col_px[i - 1]) / 2)
    bounds.append(float(panel_w))

    cells = []
    for (x0, y0, x1, y1), text, score in items:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if cx / panel_w < SIDEBAR_X:            # 左侧分类菜单
            continue
        if header_y is not None and cy < header_y + 34:
            continue                            # 表头本身和上方说明文字
        col = 0
        for i in range(len(col_px)):
            if bounds[i] <= cx < bounds[i + 1]:
                col = i
                break
        cells.append({"col": col, "cy": cy, "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                      "text": text, "score": score})

    if not cells:
        return []

    # 按 cy 聚类成行
    cells.sort(key=lambda c: c["cy"])
    cys = [c["cy"] for c in cells]
    gaps = [b - a for a, b in zip(cys, cys[1:]) if b - a > 2]
    tol = float(np.median(gaps)) * 0.45 if gaps else 20.0
    tol = max(tol, 10.0)

    rows: list[dict] = []
    cur: list[dict] = []
    for c in cells:
        if cur and c["cy"] - cur[-1]["cy"] > tol:
            rows.append(cur)
            cur = []
        cur.append(c)
    if cur:
        rows.append(cur)

    out = []
    for group in rows:
        joined = [""] * len(col_px)
        scores = [[] for _ in col_px]
        boxes = [[] for _ in col_px]
        for c in group:
            joined[c["col"]] = (joined[c["col"]] + c["text"]) if joined[c["col"]] else c["text"]
            scores[c["col"]].append(float(c.get('score', 0) or 0))
            boxes[c["col"]].append((c['x0'], c['y0'], c['x1'], c['y1']))
        if not any(joined):
            continue
        x0 = min(c["x0"] for c in group)
        y0 = min(c["y0"] for c in group)
        x1 = max(c["x1"] for c in group)
        y1 = max(c["y1"] for c in group)
        cell_boxes = []
        for values in boxes:
            cell_boxes.append((min(v[0] for v in values), min(v[1] for v in values),
                               max(v[2] for v in values), max(v[3] for v in values)) if values else None)
        out.append({
            "cells": joined,
            "scores": [min(values) if values else 0.0 for values in scores],
            "cell_boxes": cell_boxes,
            "bbox": (x0, y0, x1, y1),
            "cy": (y0 + y1) / 2,
        })

    # 名称列漏检不能让真实抽卡行消失；时间及其他列仍可证明该行存在。
    return [
        r for r in out
        if (r["cells"][1].strip() or r["cells"][3].strip())
        and r["cells"][2].strip() != "卡池名称"
        and r["cells"][3].strip() != "抽卡时间"
    ]


def text_row_centers(panel, header_y):
    """从名称/时间区域的文字笔画独立数行，避免只依赖 OCR 检测框。"""
    h, w = panel.shape[:2]
    y0 = max(int(h * .32), int((header_y or 0) + h * .045))
    y1 = int(h * .765)
    if y1 <= y0 or w < 100:
        return []
    gray = cv2.cvtColor(panel[y0:y1], cv2.COLOR_BGR2GRAY)
    block = max(15, int(h * .045) | 1)
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, block, 9)
    mask = np.zeros_like(ink)
    for left, right in ((.36, .60), (.78, .93)):
        mask[:, int(w * left):int(w * right)] = ink[:, int(w * left):int(w * right)]
    counts = np.count_nonzero(mask, axis=1)
    active = ((counts >= max(8, int(w * .008))) & (counts < w * .39 * .7)).astype(np.uint8)
    active = cv2.morphologyEx(active[:, None], cv2.MORPH_CLOSE,
                             np.ones((max(3, int(h * .007)), 1), np.uint8))[:, 0]
    edges = np.diff(np.r_[0, active, 0].astype(np.int16))
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    return [y0 + (a + b) / 2 for a, b in zip(starts, ends)
            if max(6, h * .009) <= b - a <= h * .065]


def row_bg_color(img_panel: np.ndarray, bbox, pad: int = 6) -> tuple[int, int, int]:
    """取一行左右留白的背景色，用于 5 星（金黄底）/ 4 星（浅紫底）校验。"""
    h, w = img_panel.shape[:2]
    x0, y0, x1, y1 = (int(v) for v in bbox)
    y0, y1 = max(0, y0 - pad), min(h, y1 + pad)
    strip = 10
    left = img_panel[y0:y1, max(0, x0 - strip - 4): max(1, x0 - 4)]
    right = img_panel[y0:y1, min(w - 1, x1 + 4): min(w, x1 + strip + 4)]
    samples = [s.reshape(-1, 3) for s in (left, right) if s.size]
    if not samples:
        return (255, 255, 255)
    px = np.vstack(samples)
    med = np.median(px, axis=0)
    return int(med[0]), int(med[1]), int(med[2])
