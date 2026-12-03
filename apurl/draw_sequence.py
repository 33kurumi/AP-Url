"""抽卡身份由可靠顺序决定；名称、三星/四星是可校准属性。"""


class SequenceConflict(ValueError):
    pass


def rank(row):
    get = row.get if isinstance(row, dict) else lambda key, default=None: getattr(row, key, default)
    return (int(get('page', 0)) - 1) * 5 + int(get('row', 0))


def validate_positions(rows):
    from .models import VALID_STARS
    if any(r.stars not in VALID_STARS for r in rows):
        raise SequenceConflict('存在无法确认的星级，不能据此确定五星数量或抽卡顺序，请重新采集。')
    if not all(r.position_verified and r.page > 0 and 1 <= r.row <= 5 for r in rows):
        raise SequenceConflict('页码或行位置未核实，无法安全计算出金间隔，请完整重扫校准。')
    positions = [rank(r) for r in rows]
    if positions != list(range(positions[0], positions[0] + len(rows))):
        raise SequenceConflict('记录位置不连续，不能把缺行当成少抽了几次。请完整重扫校准。')
    if any(r.gold_conflict or getattr(r, 'rarity_unverified', False) for r in rows):
        raise SequenceConflict('五星证据冲突或星级无法确认，保留旧数据，请复核后重扫。')
    from datetime import datetime
    try:
        for r in rows:
            datetime.strptime(r.time, '%Y-%m-%d %H:%M')
    except (TypeError, ValueError):
        raise SequenceConflict('时间缺失或不是真实日期，无法安全对齐抽卡位置，请重新采集该页。') from None
    if any(not r.time for r in rows) or any(a.time < b.time for a, b in zip(rows, rows[1:])):
        raise SequenceConflict('时间缺失或顺序异常，无法安全对齐抽卡位置，请完整重扫校准。')


def aligned_increment(old_pool, new, *, complete_window=False):
    """找唯一的结构对齐：时间和是否五星；不以名称或三星/四星区别决定新增。"""
    validate_positions(new)
    if rank(new[0]) != 1:
        raise SequenceConflict('增量扫描必须从第1页开始，当前无法确定新增抽数。')
    if not old_pool or any(not r.get('draw_index') for r in old_pool):
        raise SequenceConflict('旧档案尚未建立可靠抽卡序号，请先进行一次完整重扫校准。')
    old = sorted(old_pool, key=lambda r: r['draw_index'], reverse=True)
    indices = [r['draw_index'] for r in old]
    if indices != list(range(indices[0], indices[0] - len(old), -1)):
        raise SequenceConflict('旧档案抽卡序号有重复或缺口，请完整重扫校准。')
    signature = lambda r: (r.get('time'), r.get('stars') == 5)
    incoming = [r.to_dict() for r in new]
    minimum = min(5, len(old))
    offsets = []
    if complete_window and len(incoming) == len(old) and all(signature(a) == signature(b) for a, b in zip(incoming, old)):
        from datetime import datetime, timedelta, timezone
        cutoff = datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None) - timedelta(days=179)
        if all(datetime.strptime(r['time'], '%Y-%m-%d %H:%M') > cutoff for r in old):
            # 整个窗口且未接近过期，完整行数与所有边界相同，允许只校准属性。
            offsets = [0]
    for offset in range(len(incoming) - minimum + 1):
        overlap = incoming[offset:]
        if len({r['time'] for r in overlap}) < 2:
            continue  # 同一分钟的一页不能证明是旧页，也可能是同一分钟的新十连。
        if len(overlap) <= len(old) and all(signature(a) == signature(b) for a, b in zip(overlap, old)):
            if offset not in offsets:
                offsets.append(offset)
    if len(offsets) != 1:
        raise SequenceConflict('无法唯一对齐上次结束点（可能未扫够重叠记录，或结束点已超出180天窗口）。本次待核验，旧历史与出金间隔不变。')
    offset = offsets[0]
    head = indices[0]
    fresh = []
    updates = {}
    for i, row in enumerate(incoming):
        row['draw_index'] = head + offset - i
        if i < offset:
            fresh.append(row)
        else:
            previous = old[i - offset]
            if row.get('suspect') and not previous.get('suspect'):
                row['name'] = previous['name']
            updates[row['draw_index']] = {**previous, **row} if previous.get('source') != 'json' else {**row, **previous}
    return fresh, updates
