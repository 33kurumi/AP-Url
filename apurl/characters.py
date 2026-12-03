"""角色元数据：本地词典、历史记录、手动补充和显式 Wiki 同步分开保存。"""
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from .banners import clean
from .dicts import Dictionary
from .data_layout import settings_file

API = 'https://wiki.biligame.com/ap/api.php'


def _read(path):
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def catalog(data_dir):
    base = Path(data_dir)
    dic = Dictionary()
    result = {}
    from .resources import resource_file
    avatars = _read(resource_file('avatars.json', base))
    by_name = {v['name']: v for v in dic.items.values()}
    role_names = {v['name'] for key, v in dic.items.items() if key.startswith('1:')}
    other_names = {v['name'] for key, v in dic.items.items() if key.split(':', 1)[0] not in ('1', 'public')}
    for name in avatars:
        if name in other_names and name not in role_names:
            continue  # 兼容旧头像索引，皮肤/道具不进入角色目录。
        result[name] = dict(name=name, stars=by_name.get(name, {}).get('stars', 0), source='本地头像索引')
    for name, item in _read(settings_file(base, 'characters.wiki.json')).get('characters', {}).items():
        previous = result.get(name, {})
        result[name] = {**previous, **item, 'name': name, 'source': 'Wiki 缓存'}
        result[name]['stars'] = item.get('stars') or previous.get('stars', 0)
    from .resources import resource_file
    public = _read(resource_file('characters.json', base))
    local_time = _read(settings_file(base, 'characters.wiki.json')).get('updated_at', '')
    for name, item in public.get('characters', {}).items():
        if name not in result or public.get('updated_at', '') >= local_time:
            result[name] = {**result.get(name, {}), **item, 'name': name, 'source': '作者公共资源包'}
    for path in [*base.glob('records*.json'), *(base / 'user').glob('*/records.json')]:
        rows = _read(path).get('records', [])
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get('type') != '角色':
                continue
            name = clean(row.get('name', ''))
            if name:
                result.setdefault(name, dict(name=name, stars=row.get('stars', 0), source='抽卡记录'))
                if not result[name].get('stars'):
                    result[name]['stars'] = row.get('stars', 0)
    for name, item in _read(settings_file(base, 'characters.local.json')).items():
        result[name] = {**result.get(name, {}), **item, 'name': name, 'source': '手动补充'}
    return result


def add_character(data_dir, name, stars):
    name = clean(name)
    if not name:
        raise ValueError('请输入角色名')
    path = settings_file(data_dir, 'characters.local.json', write=True)
    data = _read(path)
    data[name] = dict(stars=stars)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def wiki_request(params):
    query = urllib.parse.urlencode({'format': 'json', **params})
    req = urllib.request.Request(API + '?' + query, headers={'User-Agent': 'AP-Url/0.1 (local gacha analysis)'})
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read().decode('utf-8'))


def sync_wiki(data_dir):
    titles, continuation = [], {}
    while True:
        data = wiki_request(dict(action='query', list='categorymembers', cmtitle='Category:角色',
                                 cmtype='page', cmlimit='500', **continuation))
        titles.extend(r['title'] for r in data.get('query', {}).get('categorymembers', []))
        continuation = data.get('continue', {})
        if not continuation:
            break
    if not titles:
        raise ValueError('Wiki 没有返回角色条目，保留原本地数据')
    characters = {}
    for index in range(0, len(titles), 30):
        data = wiki_request(dict(action='query', prop='revisions', rvprop='content', rvslots='main', titles='|'.join(titles[index:index+30])))
        for page in data.get('query', {}).get('pages', {}).values():
            revision = (page.get('revisions') or [{}])[0]
            text = revision.get('slots', {}).get('main', {}).get('*', revision.get('*', ''))
            match = re.search(r'\|\s*(?:稀有度|星级)\s*=\s*([45])', text)
            name = clean(page.get('title', '')).replace(' ', '')
            if name and ':' not in name:
                kind = re.search(r'\|\s*角色类型\s*=\s*([^\n\r|]+)', text)
                release = re.search(r'\|\s*实装日期\s*=\s*(\d{4})年(\d{1,2})月(\d{1,2})日', text)
                characters[name] = dict(stars=int(match[1]) if match else 0,
                    wiki_title=page['title'],
                    id=(re.search(r'\|\s*id\s*=\s*(\d+)', text)[1] if re.search(r'\|\s*id\s*=\s*(\d+)', text) else ''),
                    suggested_classification={'限定': 'limited', '常驻': 'standard'}.get(kind[1].strip(), 'unknown') if kind else 'unknown',
                    release_date=f'{int(release[1]):04d}-{int(release[2]):02d}-{int(release[3]):02d}' if release else '')
    if not characters:
        raise ValueError('未能解析 Wiki 角色目录，保留本地数据')
    path = settings_file(data_dir, 'characters.wiki.json', write=True)
    old = _read(path).get('characters', {})
    path.write_text(json.dumps(dict(updated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
                                   characters={**old, **characters}), ensure_ascii=False, indent=2), encoding='utf-8')
    return len(characters)
