"""从 B 站 wiki（蓝色星原:旅谣 WIKI）抓取观测道具/角色头像，缓存到 data/avatars/。

思路：角色一览的头像文件名就是游戏内的资源名 —— `Tex_icon_hero_l_<物品ID>.png`，
而 data/mappings.json 里每个条目正好有 `1:<物品ID>` 这样的键，所以不需要按名字模糊匹配，
直接按 ID 拼文件名去取，OCR 名字纠错错了也不影响。

用法（项目根目录）：
    python scripts/fetch_avatars.py              # 全部
    python scripts/fetch_avatars.py 法兰塔 枫糖   # 只处理列出的名字
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://wiki.biligame.com/ap/api.php"
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36 apurl/0.1"
}
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from apurl.resources import resource_file
from apurl.data_layout import settings_file
DATA = ROOT / "data"
OUT = DATA / "avatars"
SIZE = 192
FILE_FMT = "Tex_icon_hero_l_{}.png"


def api(params: dict) -> dict:
    params = {**params, "format": "json"}
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def load_items() -> dict[str, str]:
    """{物品ID: 中文名}"""
    d = json.loads(resource_file('mappings.json', DATA).read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for key, val in d["items"].items():
        if key.split(':', 1)[0] != '1':
            continue  # 仅角色；同名资源 ID 也可能对应皮肤、道具，不能混成角色目录。
        name = val.get("name", "")
        if not name or name.startswith("[test]"):
            continue
        out[key.split(":")[-1]] = name
    wiki = settings_file(DATA, 'characters.wiki.json')
    if wiki.exists():
        for name, info in json.loads(wiki.read_text(encoding='utf-8')).get('characters', {}).items():
            if info.get('id'):
                out[str(info['id'])] = name
    return out


def image_urls(ids: list[str]) -> dict[str, str]:
    """{物品ID: 缩略图 URL}，只返回 wiki 上确实存在的。"""
    import re
    import time

    urls: dict[str, str] = {}
    batch = 5  # 标题一多 URL 太长，wiki 会直接断连
    for i in range(0, len(ids), batch):
        chunk = ids[i:i + batch]
        titles = "|".join("File:" + FILE_FMT.format(n) for n in chunk)
        data = None
        for attempt in range(3):
            try:
                data = api({"action": "query", "prop": "imageinfo", "iiprop": "url",
                            "iiurlwidth": str(SIZE), "titles": titles})
                break
            except Exception:
                time.sleep(1 + attempt)
        if not data:
            print(f"  跳过一批（连不上）：{chunk}")
            continue
        for page in data.get("query", {}).get("pages", {}).values():
            if "missing" in page or "imageinfo" not in page:
                continue
            info = page["imageinfo"][0]
            src = info.get("thumburl") or info.get("url")
            # 标题会被规范成「文件:Tex icon hero l 111001.png」，直接取里面的数字
            m = re.search(r"(\d{4,})", page.get("title", ""))
            if src and m:
                urls[m.group(1)] = src
    return urls


def download(name: str, url: str) -> str | None:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"{name}.png"
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=25) as r:
            content = r.read()
        temporary = p.with_suffix('.tmp')
        temporary.write_bytes(content)
        temporary.replace(p)
        return f"avatars/{p.name}"
    except Exception as e:
        print(f"  下载失败 {name}: {e}")
        return None


def main(argv: list[str]) -> int:
    items = load_items()
    only = set(argv[1:])

    ids = sorted(n for n, name in items.items() if not only or name in only)
    urls = image_urls(ids)
    print(f"物品 {len(items)} 个，wiki 上找到图标 {len(urls)} 个")

    mapping: dict[str, dict] = {}
    old = DATA / 'templates' / 'avatars.json'
    source = resource_file('avatars.json', DATA)
    if source.exists():
        try:
            mapping = json.loads(source.read_text(encoding="utf-8"))
            valid_names = set(items.values())
            mapping = {name: info for name, info in mapping.items() if name in valid_names}
        except Exception:
            mapping = {}

    ok = 0
    for num, name in items.items():
        if only and name not in only:
            continue
        url = urls.get(num)
        if not url:
            continue
        rel = download(name, url)
        if rel:
            mapping[name] = {"url": url, "file": rel, "id": num, "wiki_file": FILE_FMT.format(num)}
            ok += 1
        if ok <= 12 or only:
            print(f"  {name} ({num}) -> {rel or '(仅链接)'}")

    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"共 {ok} 张，写入 {old}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
