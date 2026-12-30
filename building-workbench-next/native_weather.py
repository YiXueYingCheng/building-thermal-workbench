"""Validate and isolate the weather run of an imported EnergyPlus model.

The original database stays intact. Only an authenticated native case can
take this path. A scoped view exists for the lifetime of this connection.
"""
from collections import Counter
from datetime import date
import re
from math import isfinite
import g58_check as check
from foundation import digest


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _key(name):
    require(isinstance(name, str) and name.strip(), '结果环境名称为空。')
    return name.strip().casefold()


def environment(db, model=None, *, saved=None):
    """Return reproducible metadata and scope report rows to the one weather year/period."""
    sims = list(db.execute('SELECT SimulationIndex FROM main.Simulations'))
    require(len(sims) == 1, '需要唯一的计算登记。')
    envs = list(db.execute('SELECT EnvironmentPeriodIndex, SimulationIndex, EnvironmentName, '
                           'EnvironmentType FROM main.EnvironmentPeriods ORDER BY EnvironmentPeriodIndex'))
    weather = [(i, _key(n)) for i, _, n, t in envs if t == 3]
    design = [(i, _key(n)) for i, _, n, t in envs if t == 1]
    require(len(weather) == 1 and len(envs) == 1+len(design)
            and all(type(i) is int and i > 0 and s == sims[0][0] for i,s,_,_ in envs)
            and len({i for i, _, _, _ in envs}) == len(envs),
            '需且仅可有一个正式气象时段。无法核对额外的环境、编号或来源。')
    eid, name = weather[0]
    result = dict(schema=1, environment=eid, name=name, design_days=len(design), design_sha256=digest(design))
    if saved is not None:
        require(saved == result, '正式气象时段和设计日与核验记录不一致。')
    else:
        require(model is not None and list(map(_key, model.get('RunPeriod',{}))) == [name],
                '正式气象环境与原始运行时段不一致。')
        controls = list(model.get('SimulationControl',{}).values())
        require(len(controls) <= 1, '计算控制对象不唯一。')
        ctrl = controls[0] if controls else {}
        run_design = _key(ctrl.get('run_simulation_for_sizing_periods','Yes'))
        require(run_design in ('yes','no') and
                _key(ctrl.get('run_simulation_for_weather_file_run_periods','Yes')) == 'yes',
                '原模型的设计日或正式期设置不明确。')
        expected = Counter(map(_key, model.get('SizingPeriod:DesignDay',{}))) if run_design == 'yes' else Counter()
        require(Counter(n for _, n in design) == expected and all(v == 1 for v in expected.values()),
                '设计日名称、数量与冻结输入不符，已阻止混入正式结果。')
        require(not db.execute('SELECT 1 FROM main.Time t LEFT JOIN main.EnvironmentPeriods e '
                'USING(EnvironmentPeriodIndex) WHERE e.EnvironmentPeriodIndex IS NULL '
                'OR (t.WarmupFlag IS NOT NULL AND t.WarmupFlag NOT IN (0,1)) LIMIT 1').fetchone(),
                '时间记录有无效环境或预热标记。')
        require(not db.execute('SELECT 1 FROM main.ReportData r LEFT JOIN main.Time t USING(TimeIndex) '
                'LEFT JOIN main.ReportDataDictionary d USING(ReportDataDictionaryIndex) '
                'WHERE t.TimeIndex IS NULL OR d.ReportDataDictionaryIndex IS NULL LIMIT 1').fetchone(),
                '原始读数没有配对的时间或字典项。')
    # No writes to main. A temp view retains raw IDs, timestamps and units.
    db.execute('CREATE TEMP VIEW EnvironmentPeriods AS SELECT * FROM main.EnvironmentPeriods '
               f'WHERE EnvironmentPeriodIndex={eid}')
    db.execute('CREATE TEMP VIEW Time AS SELECT * FROM main.Time '
               f'WHERE EnvironmentPeriodIndex={eid} AND COALESCE(WarmupFlag,0)=0')
    db.execute('CREATE TEMP VIEW ReportData AS SELECT r.* FROM main.ReportData r '
               'JOIN temp.Time t ON t.TimeIndex=r.TimeIndex')
    return result


def day_meter_mode(db, codes):
    """Some daily meters are stamped at the final hourly key, not a separate day key."""
    if not codes:
        return set()
    marks = ','.join('?' for _ in codes)
    rows = list(db.execute(f'''SELECT r.ReportDataDictionaryIndex, t.IntervalType,
        min(t.Hour), max(t.Hour), min(t.Minute), max(t.Minute), min(t.Interval), max(t.Interval)
        FROM ReportData r JOIN Time t USING(TimeIndex)
        WHERE r.ReportDataDictionaryIndex IN ({marks})
        GROUP BY r.ReportDataDictionaryIndex,t.IntervalType''', tuple(codes)))
    require(len(rows)==len(codes) and {r[0] for r in rows}==set(codes),
            '逐日表计没有完整、一致的原始时间基准。')
    mapped = set()
    for code, it, *times in rows:
        if it == 2:
            continue
        require(it == 1 and times == [24,24,0,0,60,60], '逐日电表未对齐到日末时刻。')
        mapped.add(code)
    return mapped


def meter_slots(clocks, mapped):
    if mapped:
        # Slot numbers are zero-based; hour 23 ends at 24:00 on the same day.
        clocks['end_hour'] = {k:(n//24) for k,n in clocks[1].items() if n%24==23}


def applicable(requested, absent):
    return {k:v for k,v in requested.items() if not (
        k[:3] == (1,'naturalgas:facility','') and absent is True)}


def clocks_needed(model):
    """Extra clocks must correspond to declared outputs, not any available time."""
    freq = {'detailed':0, 'timestep':-1, 'hourly':1, 'daily':2, 'monthly':3, 'runperiod':4, 'environment':4}
    return {freq[f] for k, rows in model.items() if k == 'Output:Variable' or k.startswith('Output:Meter')
            for row in rows.values() if (f := _key(row.get('reporting_frequency','Hourly'))) in freq}


def days(case):
    return (date(2025,*case['period'][2:])-date(2025,*case['period'][:2])).days+1



# The compact DeST contract has a few primary fields beyond the research set.
_ZONE_PRIMARY = {
    'zone people occupant count': ('Avg', ''),
    'zone people sensible heating energy': ('Sum', 'J'),
    'zone electric equipment total heating energy': ('Sum', 'J'),
    'zone air system sensible heating rate': ('Avg', 'W'),
    'zone air system sensible cooling rate': ('Avg', 'W'),
}


def requested(model, _need=require, _same=None):
    """Expand wildcards against the target model, not against surviving SQL rows."""
    if _same is None:
        def _same(cond, msg, rank):
            require(cond, msg)
    specs, wanted = {}, {}
    for row in model['Output:Variable'].values():
        name, key, freq = check._label(row)
        _same(not row.get('schedule_name') and freq in check._FREQUENCY,
              '本次输出含按作息筛选或无法逐区间核对的频率。', 7)
        if name not in specs:
            if name in _ZONE_PRIMARY:
                stat, unit = _ZONE_PRIMARY[name]
                keys, units = model['Zone'], (unit,)
            else:
                try:
                    keys, stat, units = check._spec(model, name)
                except ValueError:
                    # An explicit native key can be checked directly. For an
                    # unknown wildcard, a dictionary cannot prove completeness.
                    keys, stat, units = None, None, None
            if keys is not None:
                unique = {check._norm(k) for k in keys}
                _need(len(unique) == len(keys) and not {'', '*'}.intersection(unique),
                      '模型里的输出对象重名或无法定位。')
                keys = unique
            specs[name] = keys, stat, units
        keys, stat, units = specs[name]
        _same(key != '*' or bool(keys), '原生变量的全部适用对象尚不能独立核实。', 7)
        frequency, it = check._FREQUENCY[freq]
        for kind in keys if key == '*' else [key]:
            _need(keys is None or kind in keys, '所需输出的对象与冻结模型不一致。')
            wanted[0, name, kind, frequency] = stat, units, it
    for group, rows in model.items():
        if group.startswith('Output:Meter'):
            _same('Cumulative' not in group, '累计表计和普通表计不能混用。', 7)
            for row in rows.values():
                name = check._norm(row['key_name'])
                rate = check._norm(row['reporting_frequency'])
                _same(rate in check._FREQUENCY, '所选表计频率尚未核实。', 7)
                freq, it = check._FREQUENCY[rate]
                units = ('J',) if name in ('naturalgas:facility','electricity:facility',
                    'districtheatingwater:facility','districtcooling:facility') else None
                wanted[1, name, '', freq] = 'Sum', units, it
    _need(wanted, '冻结温控模型没有可核对的输出。')
    return wanted


def verify_readings(db, tc, tm, wanted, raw, _need=require):
    """One bit per required reading. A row count alone can hide a missing interval."""
    requirements = (tc.get('thermal_recording') or {}).get('requests')
    if requirements:
        expected = {(0, *key): spec for key, spec in check._requirements(tm, requirements).items()}
        _need(expected.keys() <= wanted.keys(), '热湿测点清单和原始输出不一致。')
        wanted = {**wanted, **expected}  # Preserve the narrower units pinned by an individual request.
    selected, found, supplies, labels = {}, set(), {}, {}
    skipped = set()
    if (raw.get('variable_outputs') or {}).get('identical_series'):
        # Only equivalences already proven on this same, hashed SQL may be used.
        from variable_outputs import distinct_series
        rows = [dict(r) for r in db.execute('SELECT * FROM ReportDataDictionary')]
        distinct = distinct_series(rows, raw['variable_outputs'], 'ReportDataDictionaryIndex')
        skipped = {i for row in distinct for i in row.get('source_sql_ids', [])[1:]}
    for code, meter, name, key, freq, stat, unit, schedule in db.execute(
            'SELECT ReportDataDictionaryIndex, IsMeter, Name, KeyValue, ReportingFrequency, '
            'Type, Units, ScheduleName FROM ReportDataDictionary'):
        label = meter, check._norm(name), check._norm(key) if not meter else '', freq
        if label not in wanted or code in skipped:
            continue
        expected_stat, units, it = wanted[label]
        _need(type(code) is int and code > 0 and code not in selected and label not in found,
              '原始输出中存在重复或不明的记录编号。')
        _need(not check._norm(schedule) and stat in ('Avg','Sum')
              and (not expected_stat or stat == expected_stat) and (not units or unit in units),
              '实存输出的作息、统计方式或单位不符。')
        selected[code] = it
        labels[code] = label
        found.add(label)
        if label[1] in check._SUPPLY:
            supplies[code] = label[1:]
    _need(len(wanted) == len(found), '原结果库缺少本次请求的对象、指标或原始频率。')
    daily = [code for code,label in labels.items() if label[0] and selected[code] == 2]
    mapped = day_meter_mode(db, daily)
    for code in mapped:
        selected[code] = 'end_hour'
    kinds = set(selected.values())
    if mapped:
        kinds.remove('end_hour')
        kinds.add(1)
    clocks, warm = check._clock(db, tc, kinds)
    meter_slots(clocks, mapped)
    balance = check._SupplyBalance(supplies)
    bits = {code:bytearray((len(clocks[it])+7)//8) for code,it in selected.items()}
    total = sum(len(clocks[it]) for it in selected.values())
    ids = ','.join(map(str, selected))
    count = 0
    for code, tick, value in db.execute(
            f'SELECT ReportDataDictionaryIndex,TimeIndex,Value FROM ReportData '
            f'WHERE ReportDataDictionaryIndex IN ({ids})'):
        if tick in warm:
            continue
        pos = clocks[selected[code]].get(tick)
        _need(pos is not None and type(value) in (int, float) and isfinite(value) and abs(value) <= 1e300,
              '原始记录的时间或数值不完整。')
        cell, flag = pos >> 3, 1 << (pos & 7)
        _need(not bits[code][cell] & flag, '原结果库的同一序列同一时段出现重复。')
        bits[code][cell] |= flag
        if code in supplies:
            balance.add(code, tick, value)
        count += 1
    _need(total == count, '本次需要的部分时段没有读数。')
    balance.receipt()
    return dict(series=len(selected), readings=count, day_end_meter_ids=sorted(mapped),
                ids={str(i):list(labels[i]) for i in sorted(labels)})




def native_check(db, model, case, out, log, pending):
    """Cross-check what was requested, what was actually written, and what can be ruled out."""
    from native_meter_check import verify_gas
    gas = verify_gas(model, db, out)
    if gas['gas_absent']:
        # Clear only the exact equipment warnings backed by this run's evidence;
        # retain every line in the original warning list and keep other review flags.
        for line in gas['warnings']:
            require(line in pending, '天然气表的警告与本次运行不一致。')
            pending.remove(line)
    scope = environment(db, model)
    result = dict(scope=scope, gas=gas, not_applicable=0, unverified=0, day_end_meter_ids=[])
    ground = re.findall(r'GetHTSurfaceData: Surfaces with interface to Ground found but no "Ground Temperatures" were input\.'
                        r'(?:\s+\*\*\s+~~~\s+\*\*[^\n]*){0,2}?\s+\*\*\s+~~~\s+\*\*\s*Defaults, constant throughout '
                        r'the year of \((-?\d+(?:\.\d+)?)\) will be used\.', log)
    if len(ground)==1 and isfinite(float(ground[0])):
        result['ground_default_c'] = float(ground[0])
    try:
        wanted = requested(model)
    except (KeyError, ValueError) as exc:
        reason = '无法核对全部原生输出要求。' + str(exc)
        pending.append(reason)
        result.update(requested=None, series=None, readings=None, unverified=None, reason=reason)
        return result
    included = applicable(wanted, gas['gas_absent'])
    result.update(requested=len(wanted), not_applicable=len(wanted)-len(included))
    present = {(m,check._norm(n),'' if m else check._norm(k),f) for m,n,k,f in db.execute(
        'SELECT IsMeter,Name,KeyValue,ReportingFrequency FROM ReportDataDictionary')}
    absent = [list(key) for key in included if key not in present]
    if absent:
        # Never release a missing item or turn its absence into a zero. The
        # independent required workbench summary checks still run below.
        result.update(unverified=len(absent), absent=absent)
        pending.append('原模型有 '+str(len(absent))+' 项输出要求未在结果中核实。')
        included = {key:value for key,value in included.items() if key in present}
    require(included, '未找到可核实的正式结果。')
    verified = verify_readings(db, case, model, included, {})
    verified.pop('ids')
    result.update(verified)
    return result

