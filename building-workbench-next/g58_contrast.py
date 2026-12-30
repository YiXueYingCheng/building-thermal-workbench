"""Read-only contrast of two pinned workbench results, in kWh.

The caller supplies trusted workspace roots, never paths from an HTTP request.
This is a descriptive comparison, not pairing, adoption, or a calculation job.
"""
from contextlib import closing, contextmanager
from datetime import timedelta
from itertools import groupby, islice
import math
from pathlib import Path
import re
import sqlite3

from design_purpose import comparison_use
from execution_queue import bound_case
from g58_check import _ABS_TOL_J, _REL_TOL
from g58_ledger import _selection
import g58_results as g
import g58_room_state as room_state
from reference_readiness import frozen_batch
from result_timeline import require
from site_recalculation import parent_job


_KEYS = ('zh', 'zc', 'zt', 'sh', 'sc', 'ss', 'hl', 'sl', 'lt', 'qh', 'qc', 'st')
_TOTALS = {'qh': ('sh', 'hl'), 'qc': ('sc', 'sl')}
_SUM_CHECKS = (('zt', ('zh','zc')), ('ss', ('sh','sc')), ('lt', ('hl','sl')),
               *_TOTALS.items(), ('st', ('qh','qc')), ('st', ('ss','lt')),
               ('st', ('sh','sc','hl','sl')))
_LABELS = dict(g._LABELS, qh='送风供暖总量', qc='送风制冷总量')
_NOTE = ('右侧减左侧，变化率以左侧为分母，左侧为零或在能量核对的零值容差内时不算百分比。按模拟当地日期对齐，24:00 归当日。'
         '供暖、制冷需求取正值相加。送风总量只核对送风端显热与潜热，不另加房间显热。'
         '只读数值对照，不改变签收用途，不能据此直接推算耗电或认定单一因素的影响。')


def _lineage(db, root, plan, job, case):
    """Only an adopted, still-matching child may display an adoption label."""
    link = plan.get('site_recalculation')
    if not link:
        return None
    parent, idx = link['parent'], link['idx']
    purpose = link.get('purpose', 'recovery')
    row = db.execute('SELECT * FROM site_recalculations WHERE child=?', (job['batch'],)).fetchone()
    original = parent_job(db, parent, idx, link['original_attempt'], purpose)
    old, _, _ = frozen_batch(original, root)
    before = bound_case(old, original)
    require(row and row['parent'] == parent and row['idx'] == idx
            and row['original_attempt'] == original['attempt']
            and row['step'] == case['step_minutes'] == link['step']
            and link['original_step'] == before['step_minutes']
            and link['original_identity'] == original['identity']
            and link['original_model_sha256'] == before['model_sha256']
            and link['parent_checksum'] == original['checksum']
            and (purpose != 'comparison' or link['original_result_sha256'] == original['result_sha256'])
            and all(case[k] == before[k] for k in ('site_id', 'period', 'mode', 'dependencies')),
            '补算或对照加算与原算例不符。')
    if row['adopted']:
        require(purpose == 'recovery' and row['selected_hash'] == job['result_sha256']
                and row['selected_attempt'] == job['attempt'], '已采用的补算结果发生变化。')
    return dict(parent=parent, index=idx, original_attempt=original['attempt'],
                original_step=before['step_minutes'], step=case['step_minutes'], purpose=purpose,
                adopted=row['adopted'], label='对照加算' if purpose == 'comparison' else
                '已采用补算' if row['adopted'] else '单独查看补算，未并入原批次')


def _control(meta, raw):
    if raw['mode'] != 'controlled':
        return '自然室温'
    cfg = meta.get('thermal_control') or {}
    from g58_control import humidity_label
    scope = f"指定 {len(cfg['zones'])} 间，" if cfg.get('zones') else ''
    if cfg.get('mode') == 'legacy':
        return scope + '启停温控，' + humidity_label(cfg.get('humidity', {'mode':'inherit'}))
    if cfg.get('mode') == 'native':
        return '沿用原生温控，' + humidity_label(cfg.get('humidity', {'mode':'inherit'}))
    if cfg.get('mode') != 'dual':
        return '原温控设置'
    rh = cfg.get('humidity')
    return scope + f"双设定点 {cfg['heating']}–{cfg['cooling']} ℃，" + humidity_label(rh)


def _info(root, ref, raw, meta, model):
    """Keep the requested job, original execution, and frozen conditions distinct."""
    path = root / 'data/execution/queue.sqlite'
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        row = db.execute('SELECT * FROM batches WHERE id=?', (ref['batch'],)).fetchone()
        job = db.execute('SELECT * FROM jobs WHERE batch=? AND idx=?', (ref['batch'], ref['index'])).fetchone()
        require(row and job and row['checksum'] == meta['plan_sha256']
                and job['result_sha256'] == ref['sha'] and job['identity'] == meta['identity']
                and job['status'] == meta['registered_status'], '核对期间结果登记已变化。')
        plan, record, _ = frozen_batch(row, root)
        case = bound_case(plan, job)
        lineage = _lineage(db, root, plan, job, case)
    weather = case['dependencies'].get(case['weather'])
    require(isinstance(weather, str) and re.fullmatch('[a-f0-9]{64}', weather), '原算例缺少可核对的气象指纹。')
    require(record['factors']['scope']['period'] == case['period'] and
            record['numerics']['step_minutes'] == (lineage['original_step'] if lineage else case['step_minutes']),
            '算例与冻结方案的时段或步长不符。')
    review = comparison_use(root, dict(raw, status=meta['registered_status'], evidence=dict(
        batch_id=ref['batch'], index=ref['index'], result_sha256=ref['sha'],
        scientific_review=meta.get('review_info'))))
    b = record['factors']['building']
    origin = (plan.get('probe_derivation') or {}).get('source')
    probe = (dict(batch=origin['batch'], index=origin['index'], sha=origin['sha256']) if origin else None)
    source = dict(batch=meta['source_batch'], index=meta['source_index'], sha=ref['sha'])
    fields = ('record_id', 'revision', 'registered_status', 'source_attempt', 'plan_sha256', 'model_sha256',
              'sql_sha256', 'site_id', 'city', 'step_minutes', 'period', 'days', 'thermal_control',
              'acceptance_note', 'dual_rooms', 'identity', 'layer_history')
    return dict({k: meta[k] for k in fields}, ref=ref, source_ref=source, name=record['name'],
                building_id=b['id'], building_name=b.get('name'), conditioned_area_m2=b.get('conditioned_area_m2'),
                snapshot_id=record.get('provenance', {}).get('snapshot_id'), mode=raw['mode'],
                control_label=_control(meta, raw), weather_sha256=weather, review=review,
                engine_sha256=plan.get('engine_files', {}).get(plan.get('engine')),
                start_weekday=next(iter(model['RunPeriod'].values())).get('day_of_week_for_start_day'),
                physical_digest=case.get('physical_digest'), recalculation=lineage, probe_source=probe,
                _profile=room_state.profile(record))


def _md(d):
    return d.strftime('%m-%d')


def _calendar(a, b, start, end):
    first, last = max(a[0], b[0]), min(a[-1], b[-1])
    if first > last:
        return dict(common_start='', common_end='', start='', end='', days=0), []
    dates = [d for d in a if first <= d <= last]
    labels = [_md(d) for d in dates]
    require((start == '' or start in labels) and (end == '' or end in labels),
            '日期须在双方共同计算时段内，格式 MM-DD。未自动截短。')
    i, j = labels.index(start or labels[0]), labels.index(end or labels[-1])
    require(i <= j, '起始日期不能晚于结束日期。')
    return dict(common_start=labels[0], common_end=labels[-1], start=labels[i], end=labels[j],
                days=j-i+1), dates[i:j+1]


def _conditions(a, b, selected, grain):
    warnings = []
    if not selected:
        warnings.append('两侧没有共同模拟日期。')
    if a['source_attempt'] == b['source_attempt'] or a['ref']['sha'] == b['ref']['sha']:
        warnings.append('共用同一份执行结果，算术差不能作为独立的效果证据。')
    if a['physical_digest'] and a['physical_digest'] == b['physical_digest']:
        warnings.append('两侧物理模型指纹相同，请核对是否仅保存范围或来源不同。')
    if (a['building_id'], a['snapshot_id']) != (b['building_id'], b['snapshot_id']):
        warnings.append('建筑或来源快照不同，仅可并列核对整栋需求，不根据同名房间配对。')
    if a['conditioned_area_m2'] != b['conditioned_area_m2']:
        warnings.append('温控面积不同，整栋总量未按面积折算。')
    if a['site_id'] != b['site_id'] or a['weather_sha256'] != b['weather_sha256']:
        warnings.append('地点或气象文件不同，仅可对照各自条件下的需求。')
    if a['period'] != b['period']:
        warnings.append('原计算时段不同，仅取共同日期。起算、预热或此前的蓄热状态可能不同。')
    if selected:
        weekdays = ('monday','tuesday','wednesday','thursday','friday','saturday','sunday')
        def weekday(info):
            name = (info['start_weekday'] or '').lower()
            if name in weekdays:
                start = selected[0].replace(month=info['period'][0], day=info['period'][1])
                return (weekdays.index(name) + (selected[0]-start).days) % 7
        if weekday(a) != weekday(b):
            warnings.append('共同日期的星期设置不同或有一侧未指定，请核对工作日和周末作息。')
    if a['step_minutes'] != b['step_minutes']:
        warnings.append('求解步长不同，可看共同统计区间，不能将不同宽度的原步直接相减。')
    if a['thermal_control'] != b['thermal_control'] or a['mode'] != b['mode']:
        warnings.append('温控或控湿条件不同，需求差包含服务条件变化。')
    if a['engine_sha256'] != b['engine_sha256']:
        warnings.append('引擎指纹不同或信息不全，请核对计算条件。')
    if grain == 'month' and selected and (selected[0].day != 1 or (selected[-1]+timedelta(days=1)).day != 1):
        warnings.append('包含未覆盖整月的区间，按标注日期累计。')
    for side, info in [('左', a), ('右', b)]:
        if info['review']:
            warnings.append(side+'侧原签收范围限定。'+info['review']['reason'])
        if info['recalculation']:
            warnings.append(side+'侧为'+info['recalculation']['label']+'，请保留原批次与实际步长。')
    return warnings


def _restriction(info, key, zone, grain, full):
    if info['mode'] != 'controlled':
        return '自然室温模式不适用主动冷热需求，不能记成零。'
    review = info['review']
    if review:
        if not review['eligible']:
            return review['reason']
        if not (zone == 'building' and key in g._ZONE_METRICS and grain == 'year' and full):
            return '原签收仅覆盖整栋全年显热，不外推到其他指标、房间或日期。'
    return ''

def _read_grain(grain, dates, selected):
    """Never split a native month or run-period total at the window edge."""
    full = selected == dates
    if grain == 'year' and not full:
        grain = 'month'
    if grain == 'month' and selected:
        first, last = selected[0], selected[-1]
        if ((first != dates[0] and first.day != 1) or
                (last != dates[-1] and (last + timedelta(days=1)).day != 1)):
            return 'day'
    return grain


def _intervals(dates, grain, step):
    if not dates:
        return
    if grain in ('step', 'hour'):
        width = step if grain == 'step' else 60
        for d in dates:
            day = _md(d)
            for end in range(width, 1441, width):
                yield dict(start=day, end=day, start_minute=end-width, end_minute=end,
                           label=f'{day} {end//60:02}:{end%60:02}')
    else:
        for _, group in groupby(dates, lambda d: d if grain == 'day' else d.month if grain == 'month' else 1):
            days = list(group)
            first, last = _md(days[0]), _md(days[-1])
            yield dict(start=first, end=last, start_minute=0, end_minute=1440,
                       label=first if first == last else f'{first} 至 {last}')


def _total_choice(key, fields, targets, grain, step):
    """Add the two supply-side subtotals absent from the single-series UI.

    Use complete, unscheduled J/Sum series of one frequency. When both
    representations exist, check equality per system and interval before summing.
    """
    native = {}
    parts = _TOTALS[key]
    for name, freq in g._FREQ.items():
        for keys in [(key,), parts]:
            tokens = [(part, g._norm(obj), freq) for part in keys for obj in targets]
            if tokens and all(fields.get(t) is not None for t in tokens):
                ids = [fields[t] for t in tokens]
                choice = dict(frequency=freq, derived=name != grain, formula=' + '.join(keys),
                              source_label=g._source_label(grain, name, step), dictionary_ids=ids)
                checks, extra = [], []
                for obj in targets:
                    triple = [fields.get((k, g._norm(obj), freq)) for k in (*parts, key)]
                    if all(i is not None for i in triple):
                        checks.append(triple)
                        extra.extend(i for i in triple if i not in ids)
                slots = {i: n for n, i in enumerate(ids + extra)}
                choice.update(check_ids=extra, _checks=[('供暖' if key == 'qh' else '制冷',
                                                        [slots[i] for i in t]) for t in checks])
                native[name] = choice
                break
            if any(t in fields for t in tokens):
                native[name] = None
    use = next((n for n in reversed(g._GRAINS[:g._GRAINS.index(grain)+1]) if n in native), None)
    return native.get(use), [c['frequency'] for c in native.values() if c]


def _describe(root, ref, opened, zone):
    db, env, raw, meta, model, dates, rows = opened
    metrics, choices = g._inventory(raw, meta, model, rows)
    fields, _ = g._fields(rows, model)
    _, equipment = g._objects(model, raw, fields)
    rooms = {k: targets for k, _, targets in equipment}
    info = _info(root, ref, raw, meta, model)
    info['systems'] = rooms.get(zone, [])
    return dict(root=root, db=db, env=env, raw=raw, meta=meta, model=model, dates=dates, rows=rows,
                profile=info.pop('_profile', None),
                fields=fields, choices=choices, rooms=rooms, metrics={m['key']: m for m in metrics},
                info=info, targets=info['systems'])


def _choices(side, zone, grain, selected):
    pick, evidence = {}, {}
    original = _read_grain(grain, side['dates'], selected)
    info = side['info']
    for key in _KEYS:
        issue = _restriction(info, key, zone, grain, selected == side['dates'])
        if key in _TOTALS:
            choice, freqs = _total_choice(key, side['fields'], side['targets'], original, info['step_minutes'])
            reason = '缺少同频送风分项或对应送风总量。'
        else:
            metric = side['metrics'][key]
            obj = next((o for o in metric['objects'] if o['id'] == zone), None)
            freqs = obj['frequencies'] if obj else []
            choice = side['choices'].get((key, zone, original))
            reason = metric['reason'] or '所选对象缺少完整、同频的记录。'
        if not side['targets']:
            issue = issue or ('缺少可核实的整栋系统对应关系。' if zone == 'building' else
                              '该房间无可核实的理想负荷系统。')
        src = dict(frequency=None, frequencies=freqs, source_label='', formula='',
                   dictionary_ids=[], check_ids=[], reason='')
        if not choice and freqs:
            reason = '已存频率无法完整覆盖所选粒度和起止日期，不能拆分月度或全期合计。'
        if issue or not choice:
            src['reason'] = issue or reason
        else:
            pick[key] = choice
            src.update({k: choice[k] for k in src if k in choice})
            if original != grain:
                freq = next(k for k, f in g._FREQ.items() if f == choice['frequency'])
                src.update(derived=True, source_label=g._source_label(grain, freq, info['step_minutes'])+'（按所选日期）')
        evidence[key] = src
    return original, pick, evidence


def _whole_days(side):
    db, env, raw, meta, rows = (side[k] for k in ('db', 'env', 'raw', 'meta', 'rows'))
    return g.tl._building_days(side['root'], db, env, raw, meta, rows,
                               g.tl.systems(rows), 1, len(side['dates']))


def _window(points, selected, grain):
    """Subset already verified day or month records, then optionally combine."""
    dates = {_md(d) for d in selected}
    groups = {}
    for p in points:
        start, end = p['label'][:5], p['label'][-5:]
        if start in dates and end in dates:
            k = start if grain == 'day' else start[:2] if grain == 'month' else 'period'
            groups.setdefault(k, []).append(p['value'])
    return [math.fsum(v) for v in groups.values()]


def _read_values(side, zone, grain, selected, slots, planned, warnings, *, grid=None):
    original, chosen, evidence = planned
    db, env, raw, meta, dates = (side[k] for k in ('db', 'env', 'raw', 'meta', 'dates'))
    whole = zone == 'building'
    daily = {k for k, v in chosen.items() if whole and k in g._ZONE_METRICS and
             original == 'day' and v['frequency'] in ('Daily', 'Zone Timestep')}
    daily_rows, issue = [], ''
    if daily:
        try:
            daily_rows, origin = _whole_days(side)
            if origin.get('warning'):
                warnings.append(origin['warning'])
        except ValueError as exc:
            issue = str(exc)
    if grid is None:
        grid = g._selected_rows(db, env, dates, raw, meta, [v for k, v in chosen.items() if k not in daily])
    values = {}
    for key, choice in chosen.items():
        try:
            if key in daily:
                require(not issue, issue)
                require(origin['source_frequency'] == choice['frequency'], '整栋逐日来源已变化。')
                field = {'zh': 'heating_kWh', 'zc': 'cooling_kWh', 'zt': 'total_kWh'}[key]
                points = [dict(label=p['date'], value=p[field]) for p in daily_rows]
            else:
                readings = g._read(db, env, raw, meta, dates, key, choice, '', selected=grid)
                if grain in ('step', 'hour'):
                    # Hour-ending labels repeat on successive days. Reset at midnight.
                    points = []
                    for day, group in groupby(readings, lambda r: r[0]):
                        if selected[0] <= day <= selected[-1]:
                            points.extend(g._rollup(group, grain, key))
                else:
                    points = g._rollup(readings, original, key)
            if whole and key in g._ZONE_METRICS and original in ('day', 'month', 'year'):
                g._checked_totals(raw, key, original, points)
            data = ([p['value'] for p in points] if grain in ('step', 'hour')
                    else _window(points, selected, grain))
            require(len(data) == len(slots) and all(g.tl.derived.valid(x) for x in data),
                    '所选日期的有效记录数量与时间轴不符。')
            values[key] = data
        except ValueError as exc:
            evidence[key]['reason'] = str(exc)
    _check_sums(values, evidence)
    return values


def _check_sums(values, evidence):
    # Components may come from a different native frequency than their total.
    # A conflict at any displayed interval must not disappear in a period sum.
    for key, parts in _SUM_CHECKS:
        if key in values and all(p in values for p in parts):
            if any(not math.isclose(total, math.fsum(items), rel_tol=_REL_TOL, abs_tol=_ABS_TOL_J/3.6e6)
                   for total, *items in zip(values[key], *(values[p] for p in parts), strict=True)):
                evidence[key]['reason'] = '该侧合计与同一时段分项不一致，请复核原始记录。'
                del values[key]


def _pair(left, right):
    delta = right-left
    # Real models can report about 1e-16 kWh of humidification when no
    # humidification was requested. Preserve readings, avoid a spurious ratio.
    return dict(left=left, right=right, delta=delta,
                percent=100*(delta/left) if left > _ABS_TOL_J/3.6e6 else None)


def _reason(sources):
    return '。'.join(label+src['reason'].rstrip('。') for label, src in
                    [('左侧', sources['left']), ('右侧', sources['right'])] if src['reason'])


def _join(key, a, b, sources, slots, blocked):
    reason = blocked or _reason(sources)
    result = dict(label=_LABELS[key], unit='kWh', available=not reason, reason=reason,
                  sources=sources, points=[], total=None)
    if not reason:
        result['points'] = [dict(t, **_pair(x, y)) for t, x, y in zip(slots, a[key], b[key], strict=True)]
        result['total'] = _pair(math.fsum(a[key]), math.fsum(b[key]))
    return result

def _scope(a, b, grain, zone, start, end):
    left, right = a['info'], b['info']
    calendar, selected = _calendar(a['dates'], b['dates'], start, end)
    warnings = _conditions(left, right, selected, grain)
    same_building = (left['building_id'], left['snapshot_id']) == (right['building_id'], right['snapshot_id'])
    zones = [z for z in a['rooms'] if z in b['rooms'] and (z == 'building' or same_building)]
    blocked = ''
    if not selected:
        blocked = '没有共同模拟日期。'
    elif grain == 'step' and left['step_minutes'] != right['step_minutes']:
        blocked = '原步长不同，不能逐步相减，请改用双方都有的逐时或逐日记录。'
    elif zone != 'building' and not same_building:
        blocked = '不能确认两个建筑中同名房间为同一对象。'
    return calendar, selected, warnings, zones, blocked


def _compare(a, b, grain, zone, start, end):
    left, right = a['info'], b['info']
    calendar, selected, warnings, zones, blocked = _scope(a, b, grain, zone, start, end)
    plans = [_choices(side, zone, grain, selected) for side in (a, b)]
    common = plans[0][1].keys() & plans[1][1].keys()
    slots = list(_intervals(selected, grain, left['step_minutes'])) if common and not blocked else []
    results = []
    for label, side, plan in zip(('左侧', '右侧'), (a, b), plans):
        notes = []
        wanted = (plan[0], {k: v for k, v in plan[1].items() if k in common}, plan[2])
        results.append(_read_values(side, zone, grain, selected, slots, wanted, notes) if slots else {})
        warnings.extend(label+x for x in notes)
    metrics = {k: _join(k, *results, dict(left=plans[0][2][k], right=plans[1][2][k]), slots, blocked)
               for k in _KEYS}
    return dict(left=left, right=right, calendar=calendar, zone=zone, zones=zones, grain=grain,
                unit='kWh', direction='right-left', denominator='left', zero_tolerance_J=_ABS_TOL_J, note=_NOTE,
                warnings=warnings, metrics=metrics, available=any(m['available'] for m in metrics.values()))


@contextmanager
def _sources(left_root, left_ref, right_root, right_ref, grain, zone, start, end):
    require(isinstance(grain, str) and grain in g._GRAINS and isinstance(zone, str) and zone.strip(),
            '请选择有效的统计粒度与对象。')
    require(all(isinstance(v, str) and (not v or re.fullmatch('[0-9]{2}-[0-9]{2}', v))
                for v in (start, end)), '日期请使用 MM-DD。')
    lref, rref = _selection(left_ref), _selection(right_ref)
    lroot, rroot = Path(left_root).resolve(), Path(right_root).resolve()
    try:
        with g._source(lroot, **lref) as ls, g._source(rroot, **rref) as rs:
            yield _describe(lroot, lref, ls, zone), _describe(rroot, rref, rs, zone)
    except (OSError, sqlite3.Error, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError('无法核对原批次、冻结条件、补算来源或数据完整性。') from exc


def contrast(left_root, left_ref, right_root, right_ref, grain='day', zone='building', start='', end=''):
    """Compare selected registered energy series. No discovery, fallback or writes."""
    with _sources(left_root, left_ref, right_root, right_ref, grain, zone, start, end) as (a, b):
        return _compare(a, b, grain, zone, start, end)


def _locations(side):
    """A common label does not imply the two rooms have the same geometry."""
    from g58_saved import plan_geometry
    positions = {}
    for item in plan_geometry(side['model'])['rooms']:
        zone = g._zone_id(item['zone'])
        key = item.get('envelope_key')
        positions[zone] = (item['elevation'], key) if key and zone not in positions else None
    return positions


def _page(dates, grain, step, width, offset):
    # Limit the transport, not the selected dates. The range totals and colour
    # scale are always based on all slots. Midnight belongs to the preceding day.
    if grain in ('step', 'hour'):
        per_day = 1440 // step if grain == 'step' else 24
        count = len(dates) * per_day
        day, skip = divmod(offset, per_day)
        visible = _intervals(dates[day:], grain, step)
    else:
        visible = list(_intervals(dates, grain, step))
        count, skip = len(visible), offset
    require(offset < count or offset == 0, '读数位置超出共同日期范围。')
    return count, list(islice(visible, skip, skip + min(12000, 120000 // width)))


def _room_plan(side, zone, grain, selected):
    # Use exactly the per-room system bindings used by the two-line chart.
    return _choices(dict(side, targets=side['rooms'].get(zone, [])), zone, grain, selected)


def _room_states(side):
    observed = (obj for k,obj,_ in side['fields'] if k in g._ENERGY)
    states = room_state.classify(side['model'], side['raw'], side.get('profile'), observed)
    return {g._zone_id(zone):state for zone,state in states.items()}


def _unavailable(side, zone, metric, plan, grain, selected):
    """Explain an unavailable column without treating an unverified value as zero."""
    original, picks, evidence = plan
    src = evidence[metric]
    if src['conditioning'] == 'unknown':
        return 'conflict', src['conditioning_reason']
    if src['conditioning'] == 'unconditioned':
        return 'not_applicable', src['conditioning_reason']
    issue = _restriction(side['info'], metric, zone, grain, selected == side['dates'])
    if issue or not side['rooms'].get(zone):
        return 'conflict', issue or '房间与空调系统的对应关系待核对。'
    if metric in picks:
        return None, ''
    variants = g._SUMS.get(metric, ((metric,),))
    if metric in _TOTALS:
        variants = ((metric,), _TOTALS[metric])
    targets = {g._norm(obj) for obj in side['rooms'][zone]}
    keys = {key for group in variants for key in group}
    seen = set()
    for (key, obj, freq), column in side['fields'].items():
        if key in keys and obj in targets:
            if column is None or freq not in g._FREQ.values():
                return 'conflict', '记录重复、带日程或单位、统计方式、频率不符，请核对原输出。'
            seen.add((key,obj))
    freqs = src['frequencies']
    if freqs:
        rates = [k for k,f in g._FREQ.items() if f in freqs]
        if rates and all(g._GRAINS.index(k) > g._GRAINS.index(original) for k in rates):
            saved = '、'.join(g._DISPLAY[k] for k in rates)
            return 'coarse', '已配置空调，仅有'+saved+'记录，不能拆分至所选频率或时段。'
        return 'conflict', '已有记录，但未通过所选时段的输出完整性或汇总规则核对。'
    if any(all((key,obj) in seen for key in group for obj in targets) for group in variants):
        return 'conflict', '所需记录的频率不一致，不能按同一时间轴相加。'
    return 'missing', '已配置空调，未保存完整的'+_LABELS[metric]+'记录。'


def _explain(sources):
    """Name both sides, distinguishing a dictionary entry from checked values."""
    return ''.join(label+'：'+(src['reason'] or '已配置空调，已登记该指标。')
                   for label,src in (('参考侧',sources['left']),('对照侧',sources['right'])))


def _difference(a, b, metric, zones, grain, start, end, offset):
    calendar, selected, warnings, common, blocked = _scope(a, b, grain, zones[0], start, end)
    count, slots = _page(selected, grain, a['info']['step_minutes'], len(zones), offset)
    cut = slice(offset, offset + len(slots))
    sides = (a, b)
    first, second = (_locations(side) for side in sides)
    states = [_room_states(side) for side in sides]
    # Include the same cross-checks as _compare, even for totals and composite
    # metrics. Accumulate the columns for a shared read per registered database.
    needed = {metric}
    for total, parts in reversed(_SUM_CHECKS):
        if total in needed:
            needed.update(parts)
    results, plans = [], []
    for zone in zones:
        reason = blocked
        if not reason and any(zone not in state for state in states):
            reason = '该房间在两批模型中未能按同一编号核对。'
        if not reason and (not first.get(zone) or first[zone] != second.get(zone)):
            reason = '两批的房间标高或空间轮廓未能对应。'
        row = dict(zone=zone, available=False, status='conflict', reason=reason, sources={}, left=[], right=[],
                   delta=[], total=None, extent=None)
        results.append(row)
        if reason:
            continue
        choices = [_room_plan(s, zone, grain, selected) for s in sides]
        row['sources'] = {k: v[2][metric] for k, v in zip(('left', 'right'), choices)}
        issues = set()
        for side, plan, state in zip(sides, choices, states):
            src = plan[2][metric]
            src['conditioning'], src['conditioning_reason'] = state[zone]
            status, detail = _unavailable(side, zone, metric, plan, grain, selected)
            if status:
                issues.add(status)
                src['reason'] = detail
        if issues:
            row['status'] = next(k for k in ('conflict','not_applicable','missing','coarse') if k in issues)
            row['reason'] = _explain(row['sources'])
            continue
        matched = needed.intersection(choices[0][1], choices[1][1])
        if zone not in common or metric not in matched:
            row['reason'] = '该房间不是两批共有的可核对对象。'
            continue
        row['envelope_key'] = first[zone][1]
        row['elevation'] = first[zone][0]
        plans.append((row, [(rate, {k: pick[k] for k in matched}, evidence)
                            for rate, pick, evidence in choices]))
    grids = []
    for i, s in enumerate(sides):
        try:
            grids.append(g._selected_rows(s['db'], s['env'], s['dates'], s['raw'], s['meta'],
                          (v for _, plans_for_room in plans for v in plans_for_room[i][1].values())))
        except ValueError as exc:
            # A malformed clock invalidates that shared read; never retry as
            # an unverified per-column read or report an unrecorded signal.
            grids.append(None)
            for _, pair in plans:
                pair[i][2][metric]['reason'] = str(exc)
    for row, pair in plans:
        if None in grids:
            row['reason'] = _explain(row['sources'])
            continue
        values = [_read_values(s, row['zone'], grain, selected, range(count), choice, warnings, grid=grid)
                  for s, choice, grid in zip(sides, pair, grids)]
        if any(metric not in value for value in values):
            row['reason'] = _explain(row['sources'])
            continue
        left, right = (value[metric] for value in values)
        delta = [y-x for x, y in zip(left, right, strict=True)]
        row.update(available=True, status='available', left=left[cut], right=right[cut], delta=delta[cut],
                   total=_pair(math.fsum(left), math.fsum(right)), extent=max(map(abs, delta)))
    # 'systems' belongs to a single chart. Here the evidence is per room.
    def identity(s):
        from layer_history import unknown
        info = s['info']
        out = {k: info[k] for k in ('ref','source_ref','sql_sha256','model_sha256','step_minutes')}
        out['layer_history'] = info.get('layer_history') or unknown(info['model_sha256'])
        return out
    return dict(left=identity(a), right=identity(b), metric=metric, label=_LABELS[metric],
                unit='kWh', direction='right-left', grain=grain, calendar=calendar, warnings=warnings,
                count=count, offset=offset, slots=slots, rooms=results, zero_tolerance_J=_ABS_TOL_J)


def difference(left_root, left_ref, right_root, right_ref, metric, zones, grain='day', start='', end='', offset=0):
    """One aligned metric in several rooms. No inferred locations or values."""
    require(isinstance(metric, str) and metric in _KEYS, '请选择两批对照中的冷热指标。')
    require(isinstance(zones, list) and 1 <= len(zones) <= 64 and
            all(isinstance(x, str) and x.strip() and x != 'building' for x in zones)
            and len(set(zones)) == len(zones), '请按每组最多 64 间指定不重复的房间。')
    require(type(offset) is int and offset >= 0, '请指定有效的区间起点。')
    with _sources(left_root, left_ref, right_root, right_ref, grain, zones[0], start, end) as (a, b):
        return _difference(a, b, metric, zones, grain, start, end, offset)
