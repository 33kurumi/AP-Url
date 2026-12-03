"""数据结构定义。"""
from dataclasses import dataclass, asdict
from typing import Optional

# 左侧五个分类，顺序即游戏内从上到下
POOL_CATEGORIES = ["弦定观测", "羁点观测", "新手观测", "角色常驻", "灵子常驻"]
VALID_STARS = (3, 4, 5)


@dataclass
class Record:
    """一条抽卡记录。"""
    pool_category: str          # 左侧分类，如「弦定观测」
    time: str                   # 归一化后：YYYY-MM-DD HH:MM
    name: str                   # 纯名称，去掉 (N星)
    type: str = ""              # 类型列：灵子 / 角色
    stars: int = 0              # 3 / 4 / 5
    pool_name: str = ""         # 卡池名称列，如「桃笺为契」
    page: int = 0               # 采集时所在页码（1 起）
    row: int = 0                # 页内行号（1 起）
    raw_name: str = ""          # OCR 原始文本，便于排查
    suspect: bool = False       # 词典有疑问，建议人工复核
    source: str = "ocr"
    position_verified: bool = False  # 页码明确且页内行数完整，不能拿回退页号当证据。
    draw_index: int = 0             # 本账号/卡池内校准后的抽卡序号，名称纠错不改变它。
    gold_conflict: bool = False     # 文字与金色背景存在冲突，必须复核。
    rarity_unverified: bool = False # 没有任何可靠星级证据；不能假定它不是五星。
    ocr_confidence: float = 1.0     # 本行各 OCR 字段的最低置信度，供诊断与样本校准。
    ocr_retries: int = 0            # 字段级原地重读次数，不包含点击或翻页。

    @property
    def fingerprint(self) -> str:
        return f"{self.time}|{self.type}|{self.name}|{self.stars}"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Page:
    """一页的解析结果。"""
    page_no: int
    rows: list[Record]
    empty: bool = False         # 该池显示「暂无记录」
    total_pages: Optional[int] = None
