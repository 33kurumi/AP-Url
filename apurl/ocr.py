"""PP-OCR 封装。默认 rapidocr_onnxruntime（模型随包自带）。"""
from __future__ import annotations

import numpy as np

Box = tuple[float, float, float, float]   # x0, y0, x1, y1
Item = tuple[Box, str, float]             # (框, 文本, 置信度)


class OcrEngine:
    """懒加载，只在第一次识别时初始化模型。"""

    def __init__(self, backend: str = "auto"):
        self.backend = backend
        self._engine = None

    def _init(self):
        if self._engine is not None:
            return
        if self.backend in ("auto", "rapidocr"):
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as e:
                raise RuntimeError(
                    "缺少 rapidocr_onnxruntime，请先 pip install -r requirements.txt"
                ) from e
            self._engine = RapidOCR()
            self.backend = "rapidocr"
        else:
            raise ValueError(f"不支持的 OCR 后端: {self.backend}")

    def run(self, img: np.ndarray) -> list[Item]:
        """img 为 BGR ndarray，返回 [(box, text, score)]。"""
        self._init()
        result, _ = self._engine(img)
        if not result:
            return []
        out: list[Item] = []
        for item in result:
            box, text = item[0], item[1]
            score = float(item[2]) if len(item) > 2 else 0.0
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            out.append(((min(xs), min(ys), max(xs), max(ys)), str(text), score))
        return out
