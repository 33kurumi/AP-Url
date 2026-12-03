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
        self.last_line_score = 0.0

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
            # 游戏文字始终朝上。保留检测分辨率，过度缩小会把「4星」读成「4昼」。
            self._engine = RapidOCR(use_cls=False)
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

    def read_line(self, img: np.ndarray) -> str:
        """已定位的单行文字直接识别，省掉文本检测和方向分类。"""
        self._init()
        result, _ = self._engine(img, use_det=False, use_cls=False)
        texts = [str(item[0]) for item in (result or [])]
        scores = [float(item[1]) for item in (result or [])
                  if len(item) > 1 and isinstance(item[1], (int, float))]
        self.last_line_score = min(scores) if scores else 0.0
        return "".join(texts)
