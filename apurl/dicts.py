"""卡池 / 分类 / 道具 词典，以及 OCR 结果的纠错。"""
import json
from difflib import SequenceMatcher
from pathlib import Path

from .paths import asset, data_dir
from .data_layout import settings_file

DATA_DIR = data_dir()                       # 用户数据（可写）
ASSET_DATA = asset("data/templates")        # 包内词典（只读）
LEARNED_PATH = DATA_DIR / 'settings' / "learned_names.json"


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


class Dictionary:
    def __init__(self, path: Path | None = None):
        from .resources import resource_file
        path = path or resource_file('mappings.json')
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self.resource_version: str = raw.get("resource_version", "")
        # {"1": "弦定观测", ...}
        self.categories: dict[int, str] = {int(k): v for k, v in raw["categories"].items()}
        # {"1001": {"name": "桃笺为契", "category": 1}}
        self.pools: dict[int, dict] = {int(k): v for k, v in raw["pools"].items()}
        # {"1:101010": {"name": "涂山小玉", "stars": 5}} — 只作纠错参考，不作为真值
        self.items: dict[str, dict] = raw.get("items", {})
        try:
            public = json.loads(resource_file('characters.json').read_text(encoding='utf-8'))
            for name, info in public.get('characters', {}).items():
                self.items.setdefault('public:' + name, {'name': name, 'stars': info.get('stars', 0)})
        except (OSError, ValueError):
            pass

        self.category_names = list(self.categories.values())
        self.pool_names = sorted({v["name"] for v in self.pools.values()})
        self.item_names = sorted({v["name"] for v in self.items.values()})
        self.known_stars = {v['name']: int(v.get('stars', 0)) for v in self.items.values()
                            if v.get('name') and int(v.get('stars', 0) or 0) in (3, 4, 5)}

        self._learned: set[str] = set()
        learned = settings_file(DATA_DIR, 'learned_names.json')
        if learned.exists():
            try:
                self._learned = set(json.loads(learned.read_text(encoding="utf-8")))
            except Exception:
                self._learned = set()

    # ---------------- 纠错 ----------------
    def fix_category(self, text: str) -> str:
        """左侧分类名纠错（集合只有 5 个）。"""
        text = text.strip()
        if text in self.category_names:
            return text
        best, score = text, 0.0
        for cand in self.category_names:
            r = _ratio(text, cand)
            if r > score:
                best, score = cand, r
        return best if score >= 0.55 else text

    def fix_pool_name(self, text: str) -> str:
        """卡池名称纠错（集合只有 5 个）。实测「桃笺为契」常被读成「桃笔/桃笼」。"""
        text = text.strip()
        if text in self.pool_names:
            return text
        best, score = text, 0.0
        for cand in self.pool_names:
            r = _ratio(text, cand)
            if r > score:
                best, score = cand, r
        return best if score >= 0.5 else text

    def fix_item_name(self, text: str) -> tuple[str, bool]:
        """道具/角色名纠错。

        这里必须保守：游戏里存在「岚境之灵」和「焰境之灵」这种只差一个字的真实条目，
        误纠会把数据整体串掉。所以只在相似度很高且唯一时才替换。

        返回 (名称, 是否可疑)
        """
        text = text.strip()
        vocab = set(self.item_names) | self._learned
        if not vocab:
            return text, False
        if text in vocab:
            return text, False

        scored = sorted(((_ratio(text, c), c) for c in vocab), reverse=True)
        if not scored:
            return text, False
        top_r, top = scored[0]
        second_r = scored[1][0] if len(scored) > 1 else 0.0
        # 唯一且非常接近才替换
        if top_r >= 0.92 and top_r - second_r >= 0.08:
            return top, False
        return text, True

    def learn(self, name: str) -> bool:
        """把确认过的新名字写进学习表，下次直接当合法词。"""
        name = name.strip()
        if not name or name in self._learned:
            return False
        self._learned.add(name)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        settings_file(DATA_DIR, 'learned_names.json', write=True).write_text(
            json.dumps(sorted(self._learned), ensure_ascii=False, indent=1), encoding="utf-8"
        )
        return True

    # ---------------- 查询 ----------------
    def item_stars(self, name: str) -> int:
        """已确认的目录星级只校正属性；抽卡位置仍由页行与顺序决定。"""
        return self.known_stars.get(name.strip(), 0)

    def pool_for_category(self, category: str) -> str:
        """分类 → 该分类下唯一的池名（1:1 对应）。"""
        for cid, name in self.categories.items():
            if name == category:
                for p in self.pools.values():
                    if p["category"] == cid:
                        return p["name"]
        return ""
