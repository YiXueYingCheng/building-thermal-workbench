"""Append-only observations on one frozen model. No files, queue, or solver.

Call prepare on trusted material from a verified plan. Persist/recompute the
requirements server-side. verify checks those observations, not the whole job.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta
import hashlib
import json
import sqlite3

# This module participates in the frozen execution fingerprint. Keep all
# verification rules here; parity with probe_preview is tested separately.
FIELDS = {
    'outside': ('Surface Outside Face Temperature', 'C', 'Avg'),
    'inside': ('Surface Inside Face Temperature', 'C', 'Avg'),
    'inward': ('Surface Inside Face Conduction Heat Transfer Rate per Area', 'W/m2', 'Avg'),
    'air': ('Zone Mean Air Temperature', 'C', 'Avg'),
    'heating': ('Zone Ideal Loads Zone Sensible Heating Energy', 'J', 'Sum'),
    'cooling': ('Zone Ideal Loads Zone Sensible Cooling Energy', 'J', 'Sum'),
}
MAX_DICTIONARY = 20000
SURFACE_FIELDS = ('outside', 'inside', 'inward')
LOADS = ('heating', 'cooling')
FREQUENCY = 'Zone Timestep'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _unique(labels):
    lookup = {s.casefold(): s for s in labels}
    require(len(lookup) == len(labels) and all(k and k != '*' for k in lookup), '对象为空、重名或含通配符。')
    return lookup


def _assignments(model, zones, systems):
    groups = model.get('ZoneHVAC:EquipmentList', {})
    labels = _unique(groups)
    assigned = {}
    for conn in model.get('ZoneHVAC:EquipmentConnections', {}).values():
        room = conn.get('zone_name', '').casefold()
        label = conn.get('zone_conditioning_equipment_list_name', '').casefold()
        require(room in zones and label in labels, '不能确认房间设备清单。')
        for item in groups[labels[label]].get('equipment', []):
            if item.get('zone_equipment_object_type', '').casefold() == 'zonehvac:idealloadsairsystem':
                key = item.get('zone_equipment_name', '').casefold()
                require(key in systems and key not in assigned, '理想负荷系统缺失或对应多个房间。')
                assigned[key] = zones[room]
    return assigned


def grid(case, model=None):
    period, step = case.get('period'), case.get('step_minutes')
    require(case.get('mode') in ('natural', 'controlled')
            and case.get('output_contract') != 'daily_sensible_reference_v1',
            '仅支持温控或自然运行短例，逐日参考不能派生逐步观测。')
    require(isinstance(period, (tuple, list)) and len(period) == 4
            and all(type(i) is int for i in period)
            and type(step) is int and step > 0 and 60 % step == 0, '原时段或求解步长无效。')
    origin = date(2025, *period[:2])
    duration = (date(2025, *period[2:]) - origin).days + 1
    require(1 <= duration <= 31, '逐步观测仅限原时段为 1 至 31 天的短例。')
    if model is not None:
        runs, steps = model.get('RunPeriod', {}), model.get('Timestep', {})
        require(len(runs) == len(steps) == 1, '冻结模型应只有一个计算时段和步长。')
        r = next(iter(runs.values()))
        values = [r.get(k) for k in ('begin_month', 'begin_day_of_month', 'end_month', 'end_day_of_month')]
        require(values == list(period) and r.get('begin_year') == r.get('end_year') and
                next(iter(steps.values())).get('number_of_timesteps_per_hour') == 60 // step,
                '模型与冻结时段或步长不一致。')
        if 'physical_digest' in case:
            require(digest({k: v for k, v in model.items() if not k.startswith('Output')})
                    == case['physical_digest'], '冻结模型物理内容不一致。')
    return origin, step, duration * (1440 // step)


def geometry(model, case):
    zones = _unique(model.get('Zone', {}))
    systems = _unique(model.get('ZoneHVAC:IdealLoadsAirSystem', {})) if case['mode'] == 'controlled' else {}
    surfaces = {}
    objects = model.get('BuildingSurface:Detailed', {})
    _unique(objects)
    for name, item in objects.items():
        kind = item.get('surface_type', '').casefold()
        if kind not in ('wall', 'roof') or item.get('outside_boundary_condition', '').casefold() != 'outdoors':
            continue
        zone = item.get('zone_name', '').casefold()
        require(zone in zones, '室外表面的相邻房间不明确。')
        surfaces[name.casefold()] = (name, zones[zone], kind)
    require(surfaces and zones, '未找到可观测的室外墙面或屋面。')
    return surfaces, zones, systems


def _spec(key, field):
    name, unit, stat = FIELDS[field]
    return dict(key=key, field=field, name=name, unit=unit, statistic=stat, frequency=FREQUENCY)


def _requirements(model, case, tier, points):
    surfaces, zones, systems = geometry(model, case)
    wanted = {}

    def add(key, field):
        wanted[key.casefold(), field] = _spec(key, field)

    if tier == 'envelope':
        require(points is None, '整栋详细档不接受部分测点。')
        for name, _, _ in surfaces.values():
            for field in SURFACE_FIELDS:
                add(name, field)
        for zone in zones.values():
            add(zone, 'air')
        for system in systems.values():
            for field in LOADS:
                add(system, field)
    else:
        require(tier == 'selected' and isinstance(points, list) and points, '请选择输出档位和表面测点。')
        assigned = {}
        for point in points:
            require(isinstance(point, dict) and set(point) <= {'wall', 'zone', 'fields'}
                    and isinstance(point.get('wall'), str), '测点格式无效。')
            key, fields = point['wall'].casefold(), point.get('fields')
            require(key in surfaces, '所选对象不属于本模型的室外墙面或屋面。')
            name, zone, _ = surfaces[key]
            require('zone' not in point or (isinstance(point['zone'], str)
                    and point['zone'].casefold() == zone.casefold()), '表面的相邻房间已变化。')
            require(isinstance(fields, list) and fields
                    and all(isinstance(f, str) and f in FIELDS for f in fields), '观测量为空或无法识别。')
            for field in fields:
                if field in LOADS:
                    if not assigned:
                        assigned = _assignments(model, zones, systems)
                    keys = [systems[s] for s, z in assigned.items() if z == zone]
                    require(keys, '相邻房间没有可确认的温控理想负荷系统。')
                    for system in keys:
                        add(system, field)
                else:
                    add(zone if field == 'air' else name, field)
    require(len(wanted) <= MAX_DICTIONARY, '目标逐步变量超过当前读取上限，请缩小范围。')
    return [wanted[k] for k in sorted(wanted)]


def _requests(model):
    entries = defaultdict(list)
    for item in model.get('Output:Variable', {}).values():
        if item.get('reporting_frequency', 'Hourly').casefold() == 'timestep':
            name = item['variable_name'].casefold()
            key = (item.get('key_value') or '*').casefold()
            entries[name].append((key, bool(item.get('schedule_name'))))
    return entries


def append_requests(model, pairs):
    result = deepcopy(model)
    outputs = result.setdefault('Output:Variable', {})
    added = []
    for i, (key, name) in enumerate(pairs, 1):
        code = f'WB_Tier_{i}'
        while code in outputs:
            code += '_'
        row = dict(key_value=key, variable_name=name, reporting_frequency='Timestep')
        outputs[code] = row
        added.append(dict(id=code, **row))
    return result, added


def prepare(model, case, tier, *, points=None):
    """Only append Timestep requests. Existing schedules and summaries stay intact."""
    _, step, count = grid(case, model)
    requirements = _requirements(model, case, tier, points)
    existing = _requests(model)
    missing = []
    for spec in requirements:
        name, key = spec['name'].casefold(), spec['key'].casefold()
        matches = [limited for label, limited in existing[name] if label in ('*', key)]
        require(len(matches) <= 1 and not any(matches),
                spec['key'] + ' 的原逐步请求重复或受作息限制，请先核对。')
        if not matches:
            missing.append((spec['key'], spec['name']))
    result, added = append_requests(model, missing)
    estimate = dict(added_requests=len(added), added_series=len(missing),
                    required_series=len(requirements), points_per_series=count,
                    added_readings=count * len(missing), required_readings=count * len(requirements),
                    step_minutes=step, sql_bytes=None, elapsed_seconds=None, peak_gib=None,
                    note='按原请求推算新增逐步读数。原请求是否实际写出须查 SQL，资源开销需同条件样本。')
    return dict(tier=tier, model=result, added=added, requirements=requirements, estimate=estimate)


def _clock(db, env, case):
    origin, step, count = grid(case)
    envs = db.execute('SELECT EnvironmentPeriodIndex,EnvironmentType FROM EnvironmentPeriods LIMIT 2').fetchall()
    require(len(envs) == 1 and tuple(envs[0]) == (env, 3), '需要唯一正式天气环境。')
    steps = db.execute('SELECT NumTimestepsPerHour FROM Simulations LIMIT 2').fetchall()
    require(len(steps) == 1 and steps[0][0] == 60 // step, 'SQL 求解步长不一致。')
    rows = db.execute("""SELECT TimeIndex,SimulationDays,Month,Day,Hour,Minute,Interval
        FROM Time WHERE EnvironmentPeriodIndex=? AND COALESCE(WarmupFlag,0)=0 AND IntervalType=-1
        ORDER BY SimulationDays,Hour,Minute LIMIT ?""", (env, count+1))
    seen = set()
    for pos, row in enumerate(rows):
        day, tick = divmod(pos, 1440 // step)
        d = origin + timedelta(days=day)
        hour, minute = divmod((tick+1)*step, 60)
        require(type(row[0]) is int and row[0] not in seen and
                tuple(row)[1:] == (day+1, d.month, d.day, hour, minute, step),
                '正式逐步日期、区间或时间编号不连续。')
        seen.add(row[0])
    require(len(seen) == count, '正式逐步时段覆盖不完整。')
    return count


def _match(db, requirements):
    require(isinstance(requirements, list) and 0 < len(requirements) <= MAX_DICTIONARY, '观测要求为空或过多。')
    lookup = {}
    for spec in requirements:
        require(isinstance(spec, dict) and spec.get('field') in FIELDS and
                isinstance(spec.get('key'), str) and spec['key'] and spec['key'] != '*' and
                spec == _spec(spec['key'], spec['field']), '观测要求含无效对象、单位、频率或统计方式。')
        key = (spec['key'].casefold(), spec['name'].casefold())
        require(key not in lookup, '观测要求重复。')
        lookup[key] = spec
    matches = {}
    for code, key, name, unit, stat, schedule in db.execute("""
            SELECT ReportDataDictionaryIndex,KeyValue,Name,Units,Type,ScheduleName
            FROM ReportDataDictionary WHERE IsMeter=0 AND ReportingFrequency='Zone Timestep'"""):
        tag = ((key or '').casefold(), (name or '').casefold())
        if tag not in lookup:
            continue
        spec = lookup[tag]
        require(type(code) is int and code > 0 and tag not in matches,
                spec['key'] + ' 的逐步变量同名重复，不能自动选取。')
        require(not schedule and stat == spec['statistic'] and unit == spec['unit'],
                spec['key'] + ' 的单位、统计方式或记录作息不符。')
        matches[tag] = code
    for tag, spec in lookup.items():
        require(tag in matches, f"缺少 {spec['key']} 的逐步记录 {spec['name']}。")
    selected = {matches[tag]: spec for tag, spec in lookup.items()}
    require(len(selected) == len(lookup), '逐步变量编号不唯一。')
    return selected


def verify(db, env, case, requirements):
    """Read only, one scan for the selected IDs; every tick must have one finite value."""
    try:
        count = _clock(db, env, case)
        selected = _match(db, requirements)
        # Only strictly positive int IDs taken from SQL, never caller-provided text.
        ids = ','.join(map(str, sorted(selected)))
        rows = db.execute(f"""
            SELECT r.ReportDataDictionaryIndex, COUNT(*), COUNT(DISTINCT r.TimeIndex),
                   SUM(CASE WHEN typeof(r.Value) IN ('integer','real')
                       AND abs(1.0*r.Value)<=1e300 AND t.IntervalType=-1
                       AND t.EnvironmentPeriodIndex=? THEN 1 ELSE 0 END), MIN(r.Value), MAX(r.Value)
            FROM ReportData r LEFT JOIN Time t USING(TimeIndex)
            WHERE r.ReportDataDictionaryIndex IN ({ids}) AND COALESCE(t.WarmupFlag,0)=0
            GROUP BY r.ReportDataDictionaryIndex""", (env,))
        actual = {}
        for code, n, distinct, valid, lo, hi in rows:
            spec = selected[code]
            require(n == distinct == valid == count and (spec['field'] not in LOADS or lo >= 0),
                    spec['key'] + ' 的逐步数据缺失、重复、非有限或负荷无效。')
            actual[code] = dict(spec, sql_id=code, points=count, minimum=lo, maximum=hi)
        require(actual.keys() == selected.keys(), '有逐步变量仅登记名称，缺少实际读数。')
        return dict(series=[actual[k] for k in selected], readings=len(selected)*count,
                    points_per_series=count, step_minutes=case['step_minutes'], period=list(case['period']))
    except sqlite3.Error as exc:
        raise ValueError('逐步结果核验未完成，请核对 SQL 结构和读取时限。') from exc
