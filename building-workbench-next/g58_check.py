"""Read-only check of extra thermal and moisture outputs of a frozen case.

The frozen requests, rather than the SQL dictionary, define the required
objects. A missing series must fail even if every remaining series is complete.
"""
from calendar import monthrange
from datetime import date, timedelta
from math import isclose, isfinite


# epJSON request -> SQL label and Time.IntervalType
_FREQUENCY = {'timestep': ('Zone Timestep', -1), 'hourly': ('Hourly', 1),
              'daily': ('Daily', 2), 'monthly': ('Monthly', 3), 'runperiod': ('Run Period', 4)}
_ZONES = {
    'zone mean air temperature': ('C',), 'zone air temperature': ('C',),
    'zone operative temperature': ('C',), 'zone air relative humidity': ('%',),
    # Some EnergyPlus builds leave the HVAC-system ratio's unit blank.
    # Keep that fact in the receipt. Never substitute the zone-mean series.
    'zone air humidity ratio': ('', 'kgWater/kgDryAir'),
    'zone mean air humidity ratio': ('kgWater/kgDryAir',),
}
_LOADS = {f'zone ideal loads {side} {kind} {mode} energy'
          for side in ('zone', 'supply air') for kind in ('sensible', 'latent', 'total')
          for mode in ('heating', 'cooling')}
_SUPPLY = {f'zone ideal loads supply air {part} {mode} energy': (mode, i)
           for mode in ('heating', 'cooling') for i, part in enumerate(('sensible', 'latent', 'total'))}
# Same numerical policy as execution_results.close when comparing native J values.
_REL_TOL, _ABS_TOL_J = 1e-8, 1e-7
_SURFACES = {'surface outside face temperature': 'C', 'surface inside face temperature': 'C',
             'surface inside face conduction heat transfer rate per area': 'W/m2'}


def _require(ok, message):
    if not ok:
        raise ValueError('热湿输出核对失败。' + message)


def _norm(value):
    _require(value is None or isinstance(value, str), '名称或频率必须是文本。')
    return (value or '').strip().casefold()


def _label(row):
    # Match g58_outputs._signature. Only epJSON can use the Hourly default.
    # The SQL dictionary must declare its actual frequency explicitly.
    name = _norm(row.get('variable_name'))
    _require(name, '变量名称为空。')
    return name, _norm(row.get('key_value')) or '*', _norm(row.get('reporting_frequency')) or 'hourly'


def _spec(model, name):
    """Object names, statistic and permitted SQL units for a single variable."""
    if name == 'site outdoor air drybulb temperature':
        return ['Environment'], 'Avg', ('C',)
    if name in _ZONES:
        return model.get('Zone', {}), 'Avg', _ZONES[name]
    if name in _LOADS:
        return model.get('ZoneHVAC:IdealLoadsAirSystem', {}), 'Sum', ('J',)
    if name in _SURFACES:
        keys = list(model.get('BuildingSurface:Detailed', {}))
        if _SURFACES[name] == 'C':
            keys.extend(model.get('FenestrationSurface:Detailed', {}))
        return keys, 'Avg', (_SURFACES[name],)
    if name == 'zone thermostat control type':
        zones = {_norm(z) for z in model.get('Zone', {})}
        lists = {_norm(k): v['zones'] for k, v in model.get('ZoneList', {}).items()}
        keys = []
        for thermostat in model.get('ZoneControl:Thermostat', {}).values():
            target = _norm(thermostat['zone_or_zonelist_name'])
            members = [_norm(r['zone_name']) for r in lists[target]] if target in lists else [target]
            _require(set(members) <= zones, '温控器引用了模型外的房间。')
            keys.extend(members)
        return keys, 'Avg', ('',)
    if name == 'schedule value':
        return [k for kind, items in model.items() if kind.startswith('Schedule:') for k in items], 'Avg', ('',)
    ems = [v for k, v in model.get('EnergyManagementSystem:OutputVariable', {}).items() if _norm(k) == name]
    _require(len(ems) == 1, '没有对应的变量或 EMS 定义。' + name)
    statistic = {'averaged': 'Avg', 'summed': 'Sum'}.get(_norm(ems[0].get('type_of_data_in_variable')))
    _require(statistic, 'EMS 输出统计方式无效。' + name)
    return ['EMS'], statistic, (ems[0].get('units', ''),)


def _requirements(model, rows):
    _require(isinstance(rows, (list, tuple)) and rows, '缺少冻结的额外请求。')
    declared, limited = set(), set()
    for r in model.get('Output:Variable', {}).values():
        target = limited if _norm(r.get('schedule_name')) else declared
        target.add(_label(r))
    specs, expected = {}, {}
    for row in rows:
        _require(isinstance(row, dict) and not _norm(row.get('schedule_name')), '仅支持完整时段的变量记录。')
        name, key, frequency = _label(row)
        _require(frequency in _FREQUENCY, '不支持的频率。' + frequency)
        if name not in specs:
            objects, stat, units = _spec(model, name)
            keys = {_norm(s) for s in objects}
            _require(keys and len(keys) == len(objects) and '*' not in keys and '' not in keys,
                     '模型对象为空或有同名对象。' + name)
            specs[name] = keys, stat, units
        keys, stat, units = specs[name]
        _require(row.get('statistic', stat) == stat, '登记的统计方式不符。' + name)
        if 'unit' in row:
            _require(row['unit'] in units, '登记的单位不符。' + name)
            units = (row['unit'],)
        _require(key == '*' or key in keys, '对象不在此模型中。' + key + ' · ' + name)
        for obj in (keys if key == '*' else [key]):
            _require((name, obj, frequency) not in limited and (name, '*', frequency) not in limited,
                     '该对象存在按日程筛选的同频请求。' + obj + ' · ' + name)
            _require((name, obj, frequency) in declared or (name, '*', frequency) in declared,
                     '实际模型没有申请该对象、指标和频率。' + obj + ' · ' + name)
            label = (name, obj, _FREQUENCY[frequency][0])
            _require(label not in expected, '重复登记。' + obj + ' · ' + name)
            expected[label] = stat, units, _FREQUENCY[frequency][1]
    return expected


def detail_only_ids(model, rows, dictionary):
    """For output_resolution.verify, exclude only unpaired extra detail.

    The caller still verifies every detail slot and reconciles the original
    main list. A requested monthly summary stays required even if SQL lost it.
    """
    wanted = _requirements(model, rows)
    monthly = {(n, k) for n, k, f in map(_label, model['Output:Variable'].values()) if f == 'monthly'}
    extra = set()
    for item in dictionary:
        n, k = _norm(item['Name']), _norm(item['KeyValue'])
        if ((n, k, item['ReportingFrequency']) in wanted
                and (n, k) not in monthly and (n, '*') not in monthly):
            extra.add(item['ReportDataDictionaryIndex'])
    return extra


def unpaired_monthly_keys(model, rows):
    """Monthly-only additions cannot define a main Timestep series."""
    wanted = _requirements(model, rows)
    steps = {(n, k) for n, k, f in map(_label, model['Output:Variable'].values()) if f == 'timestep'}
    return {(n, k) for n, k, f in wanted if f == 'Monthly'
            and (n, k) not in steps and (n, '*') not in steps}


def _clock(db, case, intervals):
    step = case['step_minutes']
    _require(type(step) is int and step > 0 and 60 % step == 0, '求解步长无效。')
    steps = list(db.execute('SELECT NumTimestepsPerHour FROM Simulations'))
    envs = list(db.execute('SELECT EnvironmentPeriodIndex, EnvironmentType FROM EnvironmentPeriods'))
    _require(len(steps) == 1 and steps[0][0] == 60 // step and len(envs) == 1 and envs[0][1] == 3,
             '实际求解步长或正式天气环境有误。')
    p = case['period']
    start, end = date(2025, *p[:2]), date(2025, *p[2:])
    days = (end - start).days + 1
    _require(days > 0, '日期范围无效。')
    dates = [start + timedelta(days=i) for i in range(days)]
    month_ends = {d.month: i for i, d in enumerate(dates, 1)}
    lengths = {-1: step, 1: 60, 2: 1440}
    slots = {it: {} for it in intervals}
    warmup = set()
    for tid, it, env, warm, day, month, dom, hour, minute, duration in db.execute(
            'SELECT TimeIndex, IntervalType, EnvironmentPeriodIndex, WarmupFlag, SimulationDays, '
            'Month, Day, Hour, Minute, Interval FROM Time'):
        if warm:
            warmup.add(tid)
            continue
        if it not in slots:
            continue
        _require(env == envs[0][0] and type(day) is int and 1 <= day <= days, '正式时段或环境不符。')
        if it in lengths:
            _require(type(hour) is int and type(minute) is int and 0 <= minute < 60, '时间戳无效。')
            tick = hour * 60 + minute
            d = dates[day - 1]
            _require((month, dom) == (d.month, d.day) and duration == lengths[it]
                     and 0 < tick <= 1440 and tick % duration == 0, '日期、间隔或区间结束时刻不符。')
            pos = ((day - 1) * 1440 + tick) // duration - 1
        elif it == 3:
            _require(month_ends.get(month) == day and duration == 1440 * monthrange(2025, month)[1],
                     '分月累计天数或月份不符。')
            pos = month - start.month
        else:
            _require(day == days and duration == 1440 * days, '全期天数或时长不符。')
            pos = 0
        slots[it][tid] = pos
    for it, index in slots.items():
        count = days * 1440 // lengths[it] if it in lengths else len(month_ends) if it == 3 else 1
        _require(len(index) == count and len(set(index.values())) == count, '正式时间轴缺失或重复。')
    return slots, warmup


class _SupplyBalance:
    """Reconcile same-system, same-direction energy triples at each SQL clock.

    EnergyPlus 26.2 ReportPurchasedAir splits sensible and latent rates by
    direction before addition. A system may have heating and cooling together.
    Neither net energy nor zone-side energy is a substitute for either total.
    """
    def __init__(self, columns):
        groups = {}
        for code, (name, key, freq) in columns.items():
            mode, part = _SUPPLY[name]
            groups.setdefault((key, freq, mode), {})[part] = code
        self.codes = {}
        self.partial = 0
        for group, codes in groups.items():
            if len(codes) < 3:
                self.partial += 1
                continue
            pending = {}
            for part, code in codes.items():
                self.codes[code] = group, part, pending
        self.count = 0
        self.max_error = 0.0

    def add(self, code, tid, value):
        if value < 0:
            raise ValueError(f'送风能量编号 {code} 在 TimeIndex={tid} 出现负值。')
        if code not in self.codes:
            return
        group, part, pending = self.codes[code]
        # Keep only unfinished triples. Never rely on dictionary or SQL row order.
        triple = pending.get(tid)
        if triple is None:
            pending[tid] = triple = [None, None, None]
        triple[part] = value
        if None in triple:
            return
        del pending[tid]
        sensible, latent, total = triple
        parts = sensible + latent
        if not isclose(parts, total, rel_tol=_REL_TOL, abs_tol=_ABS_TOL_J):
            key, frequency, mode = group
            action = '供暖' if mode == 'heating' else '制冷'
            raise ValueError(f'{key} 送风{action}能量不闭合（{frequency}，TimeIndex={tid}）。'
                             f'显热 {sensible:.12g} J，潜热 {latent:.12g} J，总量 {total:.12g} J。')
        self.count += 1
        self.max_error = max(self.max_error, abs(parts - total))

    def receipt(self):
        _require(not any(pending for _, _, pending in self.codes.values()), '送风三项读数未对齐。')
        return dict(checked_groups=len(self.codes)//3, partial_groups=self.partial,
                    checked_intervals=self.count, max_abs_error_J=self.max_error if self.count else None,
                    rel_tol=_REL_TOL, abs_tol_J=_ABS_TOL_J)


def verify(db, case, model, rows):
    """Validate frozen SQL series and same-frequency supply triples in one pass."""
    wanted = _requirements(model, rows)
    selected, found, supply = {}, set(), {}
    blank = 0
    for code, name, key, freq, stat, unit, schedule in db.execute(
            'SELECT ReportDataDictionaryIndex, Name, KeyValue, ReportingFrequency, Type, Units, ScheduleName '
            'FROM ReportDataDictionary WHERE IsMeter=0'):
        label = (_norm(name), _norm(key), freq)
        if label not in wanted:
            continue
        statistic, units, it = wanted[label]
        _require(type(code) is int and code > 0 and code not in selected and label not in found,
                 '同一对象、变量和频率重复。' + name)
        _require(not _norm(schedule) and stat == statistic and unit in units, '统计方式、单位或作息不符。' + name)
        if label[0] in _SUPPLY:
            supply[code] = label
        if not unit and label[0] == 'zone air humidity ratio':
            blank += 1
        selected[code] = it
        found.add(label)
    if len(found) != len(wanted):
        n, k, f = min(wanted.keys() - found)
        raise ValueError(f'热湿输出缺少 {k} · {n} · {f}。')
    intervals = sorted(set(selected.values()))
    slots, warmup = _clock(db, case, intervals)
    balance = _SupplyBalance(supply)
    # One bit per requested slot. No SQL sort, temporary table or value arrays.
    seen = {code: bytearray((len(slots[it]) + 7) // 8) for code, it in selected.items()}
    expected = sum(len(slots[it]) for it in selected.values())
    ids = ','.join(str(code) for code in selected)  # positive SQLite integers only
    cursor = db.cursor()
    cursor.row_factory = None
    count = 0
    for code, tid, value in cursor.execute(
            f'SELECT ReportDataDictionaryIndex, TimeIndex, Value FROM ReportData WHERE ReportDataDictionaryIndex IN ({ids})'):
        if tid in warmup:
            continue
        pos = slots[selected[code]].get(tid)
        if pos is None or type(value) not in (int, float) or not isfinite(value) or abs(value) > 1e300:
            raise ValueError(f'热湿输出编号 {code} 的时段或数值无效。')
        buf = seen[code]
        i, bit = pos >> 3, 1 << (pos & 7)
        if buf[i] & bit:
            raise ValueError(f'热湿输出编号 {code} 的同一时刻重复。')
        buf[i] |= bit
        if code in supply:
            balance.add(code, tid, value)
        count += 1
    _require(count == expected, f'正式期读数不完整，实有 {count}，应有 {expected}。')
    receipt = dict(interval_types=intervals, series_count=len(selected), readings=count,
                   humidity_ratio_series_without_unit=blank)
    if supply:
        receipt['supply_balance'] = balance.receipt()
    return receipt
