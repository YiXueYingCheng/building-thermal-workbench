"""Read heat and moisture series from the selected, registered workbench result.

No simulation, queue management, result discovery or file writes.  Calendar and
acceptance rules come from the workbench that owns the supplied root.
"""
from collections import defaultdict
from contextlib import closing, contextmanager
from itertools import groupby
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import time

from execution_queue import bound_case, completion_verified, OUTPUT_CONTRACT
from execution_results import HEAT, COOL
from g58_outputs import _commands, _names, _norm, _systems
from reference_readiness import frozen_batch
from result_purpose import _reuse_owner
import result_timeline as tl
from result_timeline import require


# Explicit EnergyPlus dictionary names. Never substitute a zone energy for a
# supply energy, or an equipment power for a control signal.
_SUPPLY = 'Zone Ideal Loads Supply Air '
_ENERGY = {
    'zh': HEAT, 'zc': COOL,
    'sh': _SUPPLY + 'Sensible Heating Energy', 'sc': _SUPPLY + 'Sensible Cooling Energy',
    'hl': _SUPPLY + 'Latent Heating Energy', 'sl': _SUPPLY + 'Latent Cooling Energy',
    'qh': _SUPPLY + 'Total Heating Energy', 'qc': _SUPPLY + 'Total Cooling Energy',
}
_INDOOR = {
    'T': ('Zone Mean Air Temperature', 'C', '°C'),
    'RH': ('Zone Air Relative Humidity', '%', '%'),
    'W': ('Zone Mean Air Humidity Ratio', 'kgWater/kgDryAir', 'g/kg 干空气'),
}
_LABELS = {
    'zh': '房间供暖显热', 'zc': '房间制冷显热', 'zt': '房间显热合计',
    'sh': '送风供暖显热', 'sc': '送风制冷显热', 'ss': '送风显热合计',
    'sl': '送风除湿潜热', 'hl': '送风加湿潜热', 'lt': '送风潜热合计', 'st': '送风冷热总量',
    'T': '室内平均空气温度', 'RH': '室内相对湿度', 'W': '室内含湿量', 'mode': '控制指令',
}
_SUMS = {
    'zt': (('zh', 'zc'),), 'ss': (('sh', 'sc'),), 'lt': (('sl', 'hl'),),
    'st': (('sh', 'sc', 'sl', 'hl'), ('qh', 'qc')),
}
_FREQ = dict(step='Zone Timestep', hour='Hourly', day='Daily', month='Monthly', year='Run Period')
_GRAINS = tuple(_FREQ)
_DISPLAY = dict(step='逐步', hour='逐时', day='逐日', month='逐月', year='全期')
_ZONE_METRICS = {'zh', 'zc', 'zt'}
_CANONICAL = {_norm(x): x for x in (*_ENERGY.values(), *(t[0] for t in _INDOOR.values()),
                                   *_FREQ.values(), 'Avg', 'Sum')}


def _binding(root, job, raw, model_sha):
    """Use the immutable case and reuse event, never the mutable result cache."""
    require(job['status'] in ('passed', 'reused') and raw['status'] == 'passed' and not raw.get('pending_warnings')
            and completion_verified(raw, reviewed_warmup=bool(raw.get('scientific_review'))),
            '这项结果尚未通过完成核验，不能替代为其他批次。')
    owner = _reuse_owner(root, job, raw, verify_plans=True) if job['status'] == 'reused' else job
    require(owner.get('attempt') and owner['attempt'] == raw.get('attempt'), '原执行编号与结果不一致。')
    path = root / 'data/execution/queue.sqlite'
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute('SELECT * FROM batches WHERE id=?', (job['batch'],)).fetchone()
        require(row, '未找到冻结批次。')
        plan, record, _ = frozen_batch(row, root)
    case = bound_case(plan, job)
    require(all(case[k] == raw[k] for k in ('mode', 'site_id', 'period', 'step_minutes'))
            and case['model_sha256'] == model_sha
            and case.get('output_contract', OUTPUT_CONTRACT) == plan['output_contract']
            == raw.get('output_contract', OUTPUT_CONTRACT), '原模型、保存频率约定或算例条件不符。')
    from g58_planning import effective_control
    control = effective_control(record) if case['mode'] == 'controlled' else None
    binding = dict(thermal_control=control, source_batch=owner['batch'], source_index=owner['idx'], source_attempt=owner['attempt'],
                   record_id=plan['record_id'], revision=plan['revision'], plan_sha256=row['checksum'],
                   site_id=raw['site_id'], days=raw['days'], model_sha256=model_sha)
    original = record['factors'].get('building', {}).get('native_control')
    if original and control and control.get('zones'):
        binding['native_control'] = original
    return binding


@contextmanager
def _source(root, batch, index, sha):
    root = Path(root).resolve()
    try:
        registered = tl.registered_source(root, batch, index, time.monotonic() + 30)
        job, raw = registered[:2]
        require(sha is None or sha == job['result_sha256'], '所选结果摘要已变化，请重新核对原批次。')
        path, before, expected = tl.model_binding(root, raw)
        require(path and before[0] <= 64 * 1024**2, '缺少可核对的运行模型，无法判断房间和系统的对应关系。')
        binding = _binding(root, job, raw, expected)
        data = path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == expected, '运行模型指纹与登记不一致。')
        model = json.loads(data)
        del data
        dates, _ = tl.derived._calendar(model, raw)
        with tl.source(root, batch, index, registered=registered) as (db, raw, env, meta):
            meta.update(binding)
            import layer_history
            meta['layer_history'] = layer_history.verified(root,expected,model)
            rows = _canonical_rows(tl.dictionary(db, raw))
            yield db, env, raw, meta, model, dates, rows
            require(tl.stamp(path) == before and _binding(root, job, raw, expected) == binding,
                    '读取期间模型或原批次发生变化，请重新读取。')
    except (OSError, sqlite3.Error, TypeError, KeyError, IndexError, AttributeError, OverflowError) as exc:
        raise ValueError('无法核对原始记录、冻结方案或模型，请检查所选结果。') from exc


def _canonical_rows(rows):
    # Case is not significant for EnergyPlus output names and object keys.
    # Keep physical units case sensitive and the original database untouched.
    canonical = []
    for row in rows:
        item = dict(row, **{k: _CANONICAL.get(_norm(row[k]), row[k])
                            for k in ('Name', 'Type', 'ReportingFrequency')})
        if item['Name'] in _ENERGY.values():
            item['KeyValue'] = _norm(item['KeyValue']).upper()
        canonical.append(item)
    return canonical


def _fields(rows, model):
    """Index by exact quantity, object and frequency. Ambiguity is an absence."""
    names = {name: (key, 'J', 'Sum') for key, name in _ENERGY.items()}
    names.update({name: (key, unit, 'Avg') for key, (name, unit, _) in _INDOOR.items()})
    candidates = {z + ' control mode' for z in _names(model, 'Zone')}
    try:
        # A like-named export alone cannot prove that the thermostat was driven.
        controls = {_norm(name): zone for zone, name in _commands(model).items()}
    except ValueError:
        controls = {}  # Ambiguous EMS declarations must not hide unrelated temperature readings.
    fields = {}
    observed = defaultdict(set)
    for row in rows:
        if row['IsMeter'] != 0:
            continue
        name, obj, freq = row['Name'], row['KeyValue'], row['ReportingFrequency']
        if name in names:
            key, unit, stat = names[name]
        elif _norm(obj) == 'ems' and _norm(name) in candidates:
            observed['mode'].add(freq)
            if _norm(name) not in controls:
                continue
            key, unit, stat, obj = 'mode', '', 'Avg', controls[_norm(name)]
        else:
            continue
        observed[key].add(freq)
        token = (key, _norm(obj), freq)
        valid = (row['Type'] == stat and row['Units'] == unit and not row.get('ScheduleName')
                 and token not in fields and (key != 'mode' or freq == _FREQ['step']))
        fields[token] = row['ReportDataDictionaryIndex'] if valid else None
    return fields, observed


def _zone_id(zone):
    # The building's stable ID must not hide a zone of that name.
    return 'zone:' + zone if zone == 'building' or zone.startswith('zone:') else zone


def _objects(model, raw, fields):
    zones = _names(model, 'Zone')
    systems = _names(model, 'ZoneHVAC:IdealLoadsAirSystem')
    units, errors = _systems(model, zones)
    linked = {_norm(row.get('zone_name')) for row in model.get('ZoneHVAC:EquipmentConnections', {}).values()}
    rooms = [(_zone_id(name), name, units[z]) for z, name in zones.items() if z not in errors and units[z]]
    model_ids = set(systems)
    mapped = [_norm(unit) for _, _, group in rooms for unit in group]
    recorded = {obj for key, obj, _ in fields if key in _ENERGY}
    # Unconditioned rooms need no unit. A broken connection, an orphaned unit,
    # or an extra SQL system must never make a partial sum look like a building.
    whole = (model_ids and set(mapped) == model_ids and len(mapped) == len(model_ids)
             and linked <= zones.keys() and not linked.intersection(errors) and recorded <= model_ids)
    if raw.get('rooms') is not None:
        pairs = [(_norm(r.get('system')), _norm(r.get('kind'))) for r in raw['rooms']]
        whole = (whole and len(pairs) == 2*len(model_ids) and
                 set(pairs) == {(name, k) for name in model_ids for k in ('heating', 'cooling')})
    if whole:
        rooms.insert(0, ('building', '整栋', list(systems.values())))
    return list(zones.values()), rooms


def _supply_checks(choice, fields, targets, freq):
    """Reconcile each available side separately, including partial companion outputs."""
    ids = choice['dictionary_ids']
    checks, extra = [], []
    for obj in targets:
        for side, keys in [('供暖', ('sh', 'hl', 'qh')), ('制冷', ('sc', 'sl', 'qc'))]:
            triplet = [fields.get((k, _norm(obj), freq)) for k in keys]
            if all(i is not None for i in triplet):
                checks.append((side, triplet))
                extra.extend(i for i in triplet if i not in ids)
    if checks:
        slots = {i: k for k, i in enumerate(ids + extra)}
        choice.update(check_ids=extra,
                      _checks=[(side, [slots[i] for i in triplet]) for side, triplet in checks])


def _source_label(grain, original, step):
    text = f' {step} 分钟记录' if original == 'step' else _DISPLAY[original] + '记录'
    return '原生' + text if grain == original else '由' + text + '汇总为' + _DISPLAY[grain]


def _room_control(meta, zone):
    """Scope partial edits to their rooms. Other imported rooms retain the source control."""
    scope = meta.get('thermal_control') or {}
    targets = {_norm(z) for z in scope.get('zones', [])}
    return (meta.get('native_control') or {}) if targets and _norm(zone) not in targets else scope


def dual_rooms(model, meta):
    """Only treat the retired EMS command as not applicable for bound dual thermostats."""
    if not any((meta.get(k) or {}).get('mode') == 'dual' for k in ('thermal_control','native_control')):
        return set()
    from g58_control import schedule_is
    dual = model.get('ThermostatSetpoint:DualSetpoint', {})
    connected = {_norm(row.get('zone_name')) for row in model.get('ZoneHVAC:EquipmentConnections', {}).values()}
    commands = _commands(model)
    found = set()
    for node in model.get('ZoneControl:Thermostat', {}).values():
        zone = node.get('zone_or_zonelist_name')
        if not zone or zone not in model.get('Zone', {}) or (connected and _norm(zone) not in connected):
            continue
        scope = _room_control(meta, zone)
        if scope.get('mode') != 'dual':
            continue
        band = dual.get(node.get('control_1_name'))
        if (node.get('control_1_object_type') != 'ThermostatSetpoint:DualSetpoint' or not band
                or not schedule_is(model, node.get('control_type_schedule_name'), 4) or _norm(zone) in commands):
            continue
        if all(schedule_is(model, band.get(k+'_setpoint_temperature_schedule_name'), scope[k])
               for k in ('heating', 'cooling')):
            found.add(zone)
    return found


def _inventory(raw, meta, model, rows):
    fields, observed = _fields(rows, model)
    zones, equipment = _objects(model, raw, fields)
    equipment_rooms = {ident for ident, _, _ in equipment}
    meta['dual_rooms'] = sorted(_zone_id(z) for z in dual_rooms(model, meta)
                                if _zone_id(z) in equipment_rooms)
    if (meta.get('thermal_control') or {}).get('mode') == 'legacy':
        # A building-wide request may include naturally ventilated rooms.
        # Only claim an actual on/off control where the EMS wiring and HVAC agree.
        try:
            commands = _commands(model)
        except ValueError:
            commands = {}
        meta['legacy_rooms'] = sorted(_zone_id(z) for z in zones
                                     if _norm(z) in commands and _zone_id(z) in equipment_rooms
                                     and _room_control(meta, z).get('mode') == 'legacy')
    metrics = []
    choices = {}
    for key, label in _LABELS.items():
        room_field = key in _INDOOR or key == 'mode'
        unit = _INDOOR[key][2] if key in _INDOOR else ('' if key == 'mode' else 'kWh')
        objects = []
        candidates = [(_zone_id(z), z, [z]) for z in zones] if room_field else equipment
        variants = _SUMS.get(key, ((key,),))
        for ident, title, targets in candidates:
            if not targets:
                continue
            native, incomplete = {}, set()
            for grain, freq in _FREQ.items():
                for components in variants:
                    tokens = [(part, _norm(obj), freq) for part in components for obj in targets]
                    if all(fields.get(t) is not None for t in tokens):
                        native[grain] = (components, [fields[t] for t in tokens])
                        break
                    if any(t in fields for t in tokens):
                        incomplete.add(grain)
            # A requested or partially saved daily contract cannot be silently
            # replaced by a sum of steps with an equal monthly total.
            if key in _ZONE_METRICS and 'day' not in native:
                daily = (raw.get('time_detail') or {}).get('frequency') == 'Daily'
                if (daily or raw.get('output_contract') in ('timeseries_daily_v1', 'daily_sensible_reference_v1')
                        or tl.derived.has_loads(rows, 'Daily') or not tl.derived.eligible(raw, meta)):
                    incomplete.add('day')
            sources = {}
            for n, grain in enumerate(_GRAINS):
                if key == 'mode' and grain != 'step':
                    continue
                original = next((g for g in reversed(_GRAINS[:n+1]) if g in native or g in incomplete), None)
                if original not in native:
                    continue
                components, ids = native[original]
                freq = _FREQ[original]
                source = dict(frequency=freq, derived=grain != original, formula=' + '.join(components),
                              source_label=_source_label(grain, original, raw['step_minutes']))
                sources[grain] = source
                choice = dict(source, dictionary_ids=ids, unit=unit)
                if key == 'st':
                    _supply_checks(choice, fields, targets, freq)
                choices[key, ident, grain] = choice
            if sources:
                objects.append(dict(id=ident, label=title, frequencies=[_FREQ[g] for g in native],
                                    grains=list(sources), sources=sources))
        reason = ''
        available = sorted({f for variant in variants for part in variant for f in observed[part]})
        applicable = True
        if not objects:
            if key == 'mode' and _FREQ['step'] in available:
                reason = '有同名逐步记录，但未能核实控制程序、温控日程和指令输出的绑定或读数类型。'
            elif key == 'mode' and zones and set(meta['dual_rooms']) == {_zone_id(z) for z in zones}:
                applicable = False
                reason = '双设定点由引擎直接调节，旧启停指令不适用。可核对温度和冷热出力。'
            elif key == 'mode':
                reason = '缺少逐步控制指令。平均状态码或冷热量不能还原启停。'
            elif available:
                reason = '缺少同一对象、同一频率下可核对的完整分项，或单位、统计类型不符。'
            else:
                reason = '原结果未保存此项所需的记录。'
        metrics.append(dict(key=key, label=label, unit=unit, objects=objects, reason=reason, applicable=applicable,
                            recorded_frequencies=available))
    return metrics, choices


def catalog(root, batch, index, sha=None):
    """Describe native frequencies and supported aggregations, without inventing rows."""
    with _source(root, batch, index, sha) as (_, _, raw, meta, model, _, rows):
        metrics, _ = _inventory(raw, meta, model, rows)
        meta.update(metrics=metrics, note='按原库各对象的保存频率列出。打开读数时另核对所选时段的完整性。')
    return meta


def _convert(metric, values):
    if metric == 'mode':
        require(len(values) == 1 and values[0] in (0, 1, 2), '控制指令不是逐步的关、供暖或制冷状态。')
        return int(values[0])
    if metric in _INDOOR:
        require(len(values) == 1, '室内指标必须对应唯一房间和变量。')
        value = values[0]
        if metric == 'RH':
            # A saturated timestep can average to 100 + a few double-precision
            # units in the archived SQL. Preserve the raw value for export.
            require(0 <= value <= 100 + 8*math.ulp(100.), '相对湿度超出有效范围。')
        if metric == 'W':
            require(value >= 0 and math.isfinite(value * 1000), '含湿量超出有效范围。')
            return value * 1000
        return value
    require(all(v >= 0 for v in values), '冷热量中存在负值，无法按正向需求累计。')
    return math.fsum(values) / 3.6e6


def _selected_rows(db, env, dates, raw, meta, choices):
    """Read selected columns once inside source(), without any temporary database.

    Bounded in memory. More extensive grids continue through the shared chunk
    reader. Never assume that periods are at the tail of the raw table.
    """
    limit, step = 150_000, raw['step_minutes']
    choices = tuple(c for c in choices if c)
    specs = {'Run Period': (4, 1), 'Monthly': (3, len({d.month for d in dates})),
             'Daily': (2, len(dates)), 'Hourly': (1, len(dates)*24),
             'Zone Timestep': (-1, len(dates)*1440//step)}
    reserve = limit
    grids, kinds, columns = {}, {}, {}
    for frequency, (kind, slots) in specs.items():
        ids = {i for c in choices if c['frequency'] == frequency
               for i in c['dictionary_ids'] + c.get('check_ids', [])}
        if not ids or slots*len(ids) > reserve:
            continue
        require(not ids.intersection(columns), '同一原始变量不能属于多个记录频率。')
        reserve -= slots*len(ids)
        kinds[kind] = frequency
        columns.update({i: {} for i in ids})
        grids[frequency] = (slots, {}, columns)
    if not grids:
        return {}
    marks = ','.join('?' for _ in kinds)
    clock = db.execute(f'''SELECT TimeIndex,Month,Day,Hour,Minute,Interval,SimulationDays,IntervalType,Year
                           FROM Time WHERE EnvironmentPeriodIndex=? AND COALESCE(WarmupFlag,0)=0
                           AND IntervalType IN ({marks}) LIMIT ?''', (env, *kinds, limit+1))
    for count, row in enumerate(clock, 1):
        times = grids[kinds[row['IntervalType']]][1]
        require(count <= limit and row['TimeIndex'] not in times, '时间编号重复或超出登记范围。')
        times[row['TimeIndex']] = row
    data = None
    # For an already verified full variable grid, retain the workbench's
    # primary-key lookup. The first-block hint can fail across month boundaries.
    if kinds.keys() == {-1} and len(dates) <= tl.MAX_DAYS and specs['Zone Timestep'][1] <= 12000:
        plan = tl._step_offsets(db, raw, columns, meta['sql_sha256'])
        if plan:
            found = tl._seek_steps(db, plan, env, 1, len(dates), specs['Zone Timestep'][1])
            if found is not None:
                data = ((r['TimeIndex'], r['ReportDataDictionaryIndex'], r['Value']) for r in found)
    if data is None:
        marks = ','.join('?' for _ in columns)
        data = db.execute(f'''SELECT r.TimeIndex,r.ReportDataDictionaryIndex,r.Value
                              FROM ReportData r JOIN Time t USING(TimeIndex)
                              WHERE r.ReportDataDictionaryIndex IN ({marks}) AND t.EnvironmentPeriodIndex=?
                                AND COALESCE(t.WarmupFlag,0)=0 LIMIT ?''', (*columns, env, limit+1))
    for count, (tid, vid, value) in enumerate(data, 1):
        require(count <= limit, '记录数量超出所选系统或时段的核对范围。')
        column = columns[vid]
        if column is None:
            continue
        if tid in column or type(value) not in (int, float) or not math.isfinite(value):
            columns[vid] = None  # One bad companion column must not hide independent measurements.
        else:
            column[tid] = value
    return grids


def _on_grid(grid, dates, step, frequency, ids):
    """Validate every original slot and ID, including partial-month end semantics."""
    expected, times, columns = grid
    selected = [columns[i] for i in ids]
    require(all(c is not None and len(c) == expected for c in selected),
            '所选范围的数据缺失、重复或无效，未插值或补零。')
    keys = selected[0].keys()
    require(keys <= times.keys() and all(c.keys() == keys for c in selected),
            '分项的时间编号或原始记录频率不一致。')
    summary = frequency in ('Monthly', 'Run Period')
    if summary:
        # A short run can end on the 21st while the SQL month is stamped the 31st.
        ends = ([len(dates)] if frequency == 'Run Period' else
                [n for n, d in enumerate(dates, 1) if n == len(dates) or d.month != dates[n].month])
        ordered = sorted(keys, key=lambda tid: times[tid]['SimulationDays'])
        start = 0
    else:
        minutes = {'Daily': 1440, 'Hourly': 60, 'Zone Timestep': step}[frequency]
        ordered = sorted(keys)
        years = {}
    for index, tid in enumerate(ordered):
        row = times[tid]
        if summary:
            stop = ends[index]
            first, last, end = dates[start], dates[stop-1], 1440
            require(row['SimulationDays'] == stop and
                    (frequency == 'Run Period' or row['Month'] == last.month),
                    '统计时段与原登记不符。')
            start = stop
        else:
            offset, slot = divmod(index, 1440 // minutes)
            first = last = dates[offset]
            end = (slot+1) * minutes
            require(row['SimulationDays'] == offset+1 and row['Interval'] == minutes
                    and (row['Month'], row['Day']) == (first.month, first.day)
                    and (minutes == 1440 or (row['Hour'], row['Minute']) == divmod(end, 60)),
                    '日期、时刻或记录间隔缺失、重复或错位。')
            year = row['Year']
            if year not in (None, 0):
                require(years.setdefault(offset, year) == year, '同一模拟日内的年份不一致。')
        yield first, last, end, [c[tid] for c in selected]


def _read(db, env, raw, meta, dates, metric, choice, day, *, selected=None):
    """Yield (first date, last date, end minute, value) on one common grid."""
    primary, freq = choice['dictionary_ids'], choice['frequency']
    ids = primary + choice.get('check_ids', [])
    require(ids and len(set(ids)) == len(ids), '读数变量编号重复或缺失。')

    def value(values):
        result = _convert(metric, values[:len(primary)])
        for side, slots in choice.get('_checks', ()):
            sensible, latent, total = (values[i] for i in slots)
            require(min(sensible, latent, total) >= 0 and
                    tl.derived.close((sensible+latent)/3.6e6, total/3.6e6),
                    f'同一系统的送风总冷热量核对失败，{side}显热与潜热之和同该侧总量不一致。')
        return result

    def native(readings):
        require(len({p['TimeIndex'] for p in readings}) == 1, '同一时刻的分项未对齐。')
        return value([p['Value'] for p in readings])

    if not day:
        if selected is None:
            selected = _selected_rows(db, env, dates, raw, meta, [choice])
        if freq in selected:
            for first, last, end, values in _on_grid(selected[freq], dates, raw['step_minutes'], freq, ids):
                yield first, last, end, value(values)
            return
    if freq in ('Monthly', 'Run Period'):
        first, last = dates[0].strftime('%m-%d'), dates[-1].strftime('%m-%d')
        saved = [tl.period_points(db, env, raw, {'ReportingFrequency': freq, 'ReportDataDictionaryIndex': i},
                                  first, last) for i in ids]
        start = 0
        for readings in zip(*saved, strict=True):
            end = readings[0]['SimulationDays']
            yield dates[start], dates[end-1], 1440, native(readings)
            start = end
        require(start == len(dates), '统计时段未完整覆盖计算期。')
        return
    if day:
        dates = [dates[tl.day_number(day, raw['period']) - 1]]
    minutes = {'Zone Timestep': raw['step_minutes'], 'Hourly': 60, 'Daily': 1440}[freq]
    # Keep a bounded number of readings per call. The shared reader checks
    # the full local clock and every dictionary ID before yielding a point.
    chunk = min(tl.MAX_DAYS, max(1, min(12000, 96000 // len(ids)) // (1440 // minutes)))
    for start in range(0, len(dates), chunk):
        group = dates[start:start+chunk]
        saved = tl.interval_records(db, env, raw, ids, freq, group[0].strftime('%m-%d'),
                                    group[-1].strftime('%m-%d'), verified_sql=meta['sql_sha256'])
        for i, readings in enumerate(zip(*saved.values(), strict=True)):
            offset, within = divmod(i, 1440 // minutes)
            yield group[offset], group[offset], (within + 1) * minutes, native(readings)


def _rollup(records, grain, metric):
    def bucket(record):
        d, _, end, _ = record
        return {'step': end, 'hour': ((end + 59) // 60) * 60, 'day': d,
                'month': d.month, 'year': 1}[grain]

    result = []
    for key, items in groupby(records, bucket):
        values = []
        duration = 0
        for first, last, _, value in items:
            # Subdaily intervals at one frequency have equal duration. Native
            # monthly means need the actual simulated day count as the weight.
            weight = (last - first).days + 1 if metric in _INDOOR else 1
            values.append(value * weight)
            duration += weight
            if len(values) == 1:
                begin = first
        total = math.fsum(values)
        point = dict(value=total / duration if metric in _INDOOR else total)
        if metric == 'mode':
            point['value'] = int(total)
        if grain in ('step', 'hour'):
            point.update(label=f'{key//60:02}:{key%60:02}', start_minute=result[-1]['end_minute'] if result else 0,
                         end_minute=key)
        elif grain == 'day':
            point.update(label=begin.strftime('%m-%d'))
        else:
            point.update(label=f'{begin:%m-%d} 至 {last:%m-%d}')
        result.append(point)
    require(result, '未找到所选范围的有效读数。')
    return result


def _checked_totals(raw, metric, grain, points):
    """For full-period building sensible loads, reconcile against the saved summary."""
    column = {'zh': 'heating_kWh', 'zc': 'cooling_kWh', 'zt': 'total_kWh'}[metric]
    expected = raw['loads'][column]
    require(tl.derived.valid(expected) and tl.derived.close(expected, math.fsum(p['value'] for p in points)),
            '整栋显热读数与登记全期汇总不一致。')
    if grain in ('day', 'month'):
        saved = raw['monthly']
        monthly = {m['month']: m[column] for m in saved}
        groups = groupby(points, lambda p: int(p['label'][:2]))
        sums = {month: math.fsum(p['value'] for p in group) for month, group in groups}
        require(len(monthly) == len(saved) and monthly.keys() == sums.keys()
                and all(tl.derived.valid(v) and tl.derived.close(v, sums[k]) for k, v in monthly.items()),
                '整栋显热读数与登记月度汇总不一致。')


def _room_day(db, env, raw, meta, rows, metrics, choices, zone, day, grain, choice):
    """Read one grid and snapshot for a room. Optional columns may fail independently."""
    freq = choice['frequency']
    native = 'step' if freq == _FREQ['step'] else 'hour'
    minutes = raw['step_minutes'] if native == 'step' else 60
    lookup = {'T': choice['dictionary_ids']}
    fields, missing = {}, {}
    info = {m['key']: m for m in metrics}
    for key in ('RH', 'W', 'mode', 'zh', 'zc', 'sh', 'sc', 'hl', 'sl'):
        candidate = choices.get((key, zone, native))
        if candidate and candidate['frequency'] == freq and not candidate['derived']:
            lookup[key] = candidate['dictionary_ids']
        elif key == 'mode' and zone in meta.get('dual_rooms', []):
            continue
        else:
            missing[key] = info[key]['reason'] or '该房间没有与室温同频的完整记录。'
    dry = [r for r in rows if _norm(r['Name']) == 'site outdoor air drybulb temperature'
           and _norm(r['KeyValue']) == 'environment' and r['ReportingFrequency'] == freq and r['IsMeter'] == 0]
    if len(dry) == 1 and dry[0]['Units'] == 'C' and dry[0]['Type'] == 'Avg' and not dry[0].get('ScheduleName'):
        lookup['odbt'] = [dry[0]['ReportDataDictionaryIndex']]
    else:
        missing['odbt'] = '未核实同频的室外干球温度。'

    reference = None

    def pull(keys):
        nonlocal reference
        ids = [i for key in keys for i in lookup[key]]
        require(len(ids) == len(set(ids)), '联动变量编号重复。')
        try:
            saved = tl.interval_records(db, env, raw, ids, freq, day, day, verified_sql=meta['sql_sha256'])
        except ValueError as exc:
            # Only split on an invalid optional series. Never open another SQL
            # or re-hash the source per column.
            if len(keys) > 1:
                half = len(keys) // 2
                pull(keys[:half])
                pull(keys[half:])
            elif keys[0] == 'T':
                raise
            else:
                missing[keys[0]] = str(exc)
            return
        if reference is None:
            reference = [p['TimeIndex'] for p in saved[lookup['T'][0]]]
        for key in keys:
            selected = lookup[key]
            try:
                require(all([p['TimeIndex'] for p in saved[i]] == reference for i in selected),
                        '原始时刻编号与室温不一致。')
                if key == 'odbt':
                    values = [p['Value'] for p in saved[selected[0]]]
                    label, unit = '室外干球温度', '°C'
                else:
                    values = [_convert(key, [r['Value'] for r in readings])
                              for readings in zip(*(saved[i] for i in selected), strict=True)]
                    label, unit = info[key]['label'], info[key]['unit']
                    if key in _ENERGY:
                        values = [v * 60 / minutes for v in values]
                        unit = 'kW'
                fields[key] = dict(label=label, unit=unit, dictionary_ids=selected, values=values)
            except ValueError as exc:
                if key == 'T':
                    raise
                missing[key] = str(exc)

    pull(list(lookup))
    values = fields['T']['values']
    width = 60 // minutes if grain == 'hour' else 1
    points = [dict(label=f'{(i+width)*minutes//60:02}:{(i+width)*minutes%60:02}',
                   start_minute=i*minutes, end_minute=(i+width)*minutes,
                   value=math.fsum(values[i:i+width])/width)
              for i in range(0, len(values), width)]
    linked = dict(minutes=minutes, fields=fields, missing=missing,
                  note='同一热区和时刻。冷热量除以原始区间时长得到平均热功率，房间与送风分列。指令不代表设备运行时长。')
    from g58_control import humidity_label
    c = _room_control(meta, zone.removeprefix('zone:'))
    if zone in meta.get('dual_rooms', []):
        rh = c.get('humidity')
        humid = (humidity_label(rh) + '。' if isinstance(rh, dict) else
                 f"相对湿度上限目标 {rh}%。" if rh is not None else '未开启主动控湿。')
        linked['note'] = (f"双设定点 {c['heating']}–{c['cooling']} ℃。"+humid+
                          '原启停指令不适用。热功率按原区间热量除以时长换算。')
    elif c.get('mode') == 'legacy' and zone in meta.get('legacy_rooms', []):
        linked['note'] += '启停温控，' + humidity_label(c.get('humidity', {'mode':'inherit'})) + '。'
        if isinstance(c.get('humidity'), (int,float)):
            linked['note'] += '湿度上限只在空调启用时生效。'
    return points, linked


def series(root, batch, index, metric, object_id, grain, day='', sha=None):
    """Read exactly the named object, with no fallback to another result or day."""
    require(metric in _LABELS and grain in _FREQ and isinstance(object_id, str) and object_id,
            '指标、对象或统计粒度无效。')
    if grain in ('step', 'hour'):
        require(isinstance(day, str) and re.fullmatch('[0-9]{2}-[0-9]{2}', day), '请用 MM-DD 指定一个模拟日。')
    else:
        require(not day, '逐日、逐月和全期按已保存的计算时段读取，请移除单日参数。')
    with _source(root, batch, index, sha) as (db, env, raw, meta, model, dates, rows):
        metrics, choices = _inventory(raw, meta, model, rows)
        choice = choices.get((metric, object_id, grain))
        info = next(m for m in metrics if m['key'] == metric)
        require(choice, info['reason'] or '该对象未保存可供此粒度读取的记录，不能拆分月度或全期统计。')
        whole = object_id == 'building' and metric in _ZONE_METRICS
        if metric == 'T' and grain in ('step', 'hour'):
            points, meta['linked'] = _room_day(db, env, raw, meta, rows, metrics, choices,
                                               object_id, day, grain, choice)
        elif whole and grain == 'day' and choice['frequency'] in ('Daily', 'Zone Timestep'):
            # Keep the workbench's explicit daily contract, full-period checks
            # and native-vs-derived discrepancy warning on this exact path.
            daily, origin = tl._building_days(root, db, env, raw, meta, rows, tl.systems(rows), 1, len(dates))
            require(origin['source_frequency'] == choice['frequency'], '整栋逐日来源已变化。')
            field = {'zh': 'heating_kWh', 'zc': 'cooling_kWh', 'zt': 'total_kWh'}[metric]
            points = [dict(label=p['date'], value=p[field]) for p in daily]
            if origin.get('warning'):
                meta['warning'] = origin['warning']
        else:
            points = _rollup(_read(db, env, raw, meta, dates, metric, choice, day), grain, metric)
        if whole and grain in ('day', 'month', 'year'):
            _checked_totals(raw, metric, grain, points)
        if metric == 'mode':
            note = '0 关闭，1 供暖，2 制冷。控制指令不能代表实际设备开启时长。'
        elif metric in _INDOOR:
            note = '采用所选热区的区间均值，跨时段按时长加权。'
        else:
            note = '所选时段累计需求，供暖和制冷均按正值相加。不能换算为设备耗电量。'
        choice.pop('_checks', None)
        meta.update(**choice, metric=metric, object_id=object_id, grain=grain, day=day, points=points,
                    note=note + ' 按模拟当地时间，24:00 归当日。仅供查看，不改变原签收用途。')
    return meta
