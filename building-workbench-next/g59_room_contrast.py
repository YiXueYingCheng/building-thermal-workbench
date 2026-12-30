"""Compare room observations on their common registered simulation clock.

The *link* belongs to an immutable reviewed plan. The observation reader
independently validates both original jobs, models, SQL files and interval keys.
"""
from math import fsum, isfinite
from itertools import groupby
from g58_outputs import _COMFORT
from g58_results import _FREQ, _zone_id
from result_timeline import require

_METRICS = {k: (label, var, unit) for k, label, var, unit in _COMFORT}
_UNITS = {'C': '℃', '%': '%', 'kgWater/kgDryAir': 'g/kg 干空气'}


def partner(plan, item, batch, completed):
    """Only follow the exact original selected for this site, or a completed sibling."""
    from g58_saved import ref
    if item['mode'] != 'natural':
        return None
    site = item['site_id']
    checks = [row for row in (plan.get('comparison') or {}).get('checks', []) if row['site_id'] == site]
    if plan.get('dispatch_basis'):
        checks += [dict(reusable=True,source=s) for s in plan['dispatch_basis']['controls']
                   if s['site_id']==site]
    if len(checks) > 1:
        return None
    if checks and checks[0].get('reusable'):
        s = checks[0].get('source')
        if not s or s['mode'] != 'controlled' or s['site_id'] != site or s['period'] != item['period']:
            return None
        if s['step_minutes'] != item['step_minutes'] or s['weather_sha256'] != item['dependencies'][item['weather']]:
            return None
        return ref(dict(batch=s['batch'], index=s['index'], sha=s['sha256']))
    siblings = [c for c in plan['cases'] if c['site_id'] == site and c['mode'] == 'controlled']
    if len(siblings) == 1:
        pos = siblings[0]['index']
        digest = next((job['result_sha256'] for job in completed if job['idx'] == pos), None)
        if digest:
            return ref(dict(batch=batch, index=pos, sha=digest))
    return None


def _rooms(s):
    from g58_saved import _sources
    return {_zone_id(room['id']):room for room in _sources(s['rows'], s['model'], s['raw'], s['profile'])
            if room['kind']=='room'}


def _pick(room, metric, grain):
    # Prefer native records. Never borrow a dictionary id or a frequency
    # from the other side, or skip a conflicting native dictionary entry.
    freq = list(_FREQ.values())
    dest = _FREQ[grain]
    present = room['series'][metric]
    for saved in reversed(freq[:freq.index(dest)+1]):
        if saved in present:
            return saved, present[saved]
    return '', None


def _curve(side, room, metric, grain, selected):
    from g58_saved import _read_curve
    from g58_contrast import _read_grain, _md, _intervals
    # Never split a saved monthly/period average over a shorter date window.
    # Read complete days or whole months first, then weight by the actual span.
    first, last = _md(selected[0]), _md(selected[-1])
    read_grain = _read_grain(grain, side['dates'], selected)
    label, variable, unit = _METRICS[metric]
    saved, column = _pick(room, metric, read_grain)
    require(saved, f'所选房间未保存该频率或更细的{label}。')
    require(type(column) is int and column > 0, f'{label}的原始字典项无法唯一核对。')
    args = dict(column=column, frequency=_FREQ[read_grain], start=first, end=last,
                binding=dict(object=room['id'], saved=saved, variable=variable, unit=unit, statistic='Avg'))
    snapshot = tuple(side[k] for k in ('db', 'env', 'raw', 'meta', 'model', 'dates', 'rows'))
    data = _read_curve(snapshot, args)
    require(data['unit'] == _UNITS[unit] and data['aggregation']=='Avg',
            '读数单位或统计方式不符。')
    if read_grain != grain:
        ordinal = {_md(day): i for i, day in enumerate(selected)}
        raw = data['points']
        slots = _intervals(selected, read_grain, side['info']['step_minutes'])
        for row, stamp in zip(raw, slots, strict=True):
            require(row[:3] == [stamp['start'], stamp['end'], 1440] and isfinite(row[3]),
                    '所选日期的分段均值不完整。')
        groups = groupby(raw, lambda p: p[0][:2] if grain == 'month' else 'all')
        averages = []
        for _, records in groups:
            points = list(records)
            spans = [ordinal[p[1]] - ordinal[p[0]] + 1 for p in points]
            mean = fsum(p[3] * n for p, n in zip(points, spans)) / sum(spans)
            averages.append([points[0][0], points[-1][1], 1440, mean])
        data.update(frequency=_FREQ[grain], points=averages)
    return data


def _values(a, b, zone, grain, selected, metric, objects):
    import g58_contrast as contrast
    left = a['info']
    curves, issues, origins = [], [], {}
    for name, s, rooms in [('left', a, objects[0]), ('right', b, objects[1])]:
        try:
            curve = _curve(s, rooms[zone], metric, grain, selected)
        except ValueError as exc:
            issues.append(('参考侧' if name=='left' else '对照侧') + str(exc))
            continue
        origins[name] = {k:curve[k] for k in ('saved', 'frequency', 'column', 'variable',
                                               'key', 'original_unit', 'source_count')}
        curves.append(curve['points'])
    if issues:
        return dict(sources=origins, reason=' '.join(issues), points=[])
    rows = []
    stamps = contrast._intervals(selected, grain, left['step_minutes'])
    for x, y, stamp in zip(*curves, stamps, strict=True):
        require(x[:3] == y[:3] == [stamp['start'], stamp['end'], stamp['end_minute']]
                and isfinite(x[3]) and isfinite(y[3]), '两侧实际记录的区间或读数不完整，已停止配对。')
        rows.append([*x, y[3], y[3]-x[3]])
    require(rows, '没有可核对的共同区间。')
    return dict(sources=origins, reason='', points=rows)


def read(left_root, left_ref, right_root, right_ref, *, metric, grain, zone, start, end):
    from g58_contrast import _sources, _scope, _locations
    require(isinstance(metric, str) and metric in _METRICS, '请指定室温、相对湿度或含湿量。')
    require(zone is None or isinstance(zone, str) and zone.strip(), '房间编号无效。')
    with _sources(left_root, left_ref, right_root, right_ref, grain, 'building' if zone is None else zone, start, end) as (a,b):
        left, right = a['info'], b['info']
        calendar, selected, warnings, _, _ = _scope(a, b, grain, 'building', start, end)
        same = (left['building_id'], left['snapshot_id']) == (right['building_id'], right['snapshot_id'])
        objects = [_rooms(a), _rooms(b)]
        p, q = _locations(a), _locations(b)
        zones = sorted(z for z in objects[0] if same and z in objects[1] and p.get(z) and p[z]==q.get(z))
        if zone is None and zones:
            zone = next((z for z in zones if all(_pick(s[z], metric, grain)[1] for s in objects)), zones[0])
        reason = ''
        if not zones:
            reason = '未能核对两侧建筑、房间编号、标高与轮廓，未按同名房间配对。'
        elif zone not in zones:
            reason = '指定房间在两侧无法对应，未改用其他房间。'
        elif not selected:
            reason = '没有共同模拟日期。'
        elif grain == 'step' and left['step_minutes'] != right['step_minutes']:
            reason = '两侧求解步长不同，请选逐时或逐日均值。'
        payload = dict(points=[], sources={}, reason=reason) if reason else _values(
            a, b, zone, grain, selected, metric, objects)
        # The generic energy comparison describes loads; here the only
        # comparable observations are averaged room conditions.
        warnings = [x.replace('仅可对照各自条件下的需求。','室内差值包含气象的影响。')
                    for x in warnings if not x.startswith(('温控或控湿条件不同', '温控面积不同'))]
        unit = _UNITS[_METRICS[metric][2]]
        return dict(kind='room_conditions', left=left, right=right, grain=grain, calendar=calendar,
                    zone=zone, zones=zones, direction='right-left', metric=metric,
                    label=_METRICS[metric][0], unit=unit, delta_unit='个百分点' if metric=='rh' else unit,
                    warnings=warnings, **payload)
