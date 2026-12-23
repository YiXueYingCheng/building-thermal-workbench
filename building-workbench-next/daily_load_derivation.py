"""Read-only building totals from registered EnergyPlus zone-step sensible energy.

Called only for a single location, inside result_timeline.source's verified snapshot.
Do not use derived rows for calendar adoption, single-system or room evidence.
"""
from collections import defaultdict
from datetime import date, timedelta
import math

from execution_results import HEAT, COOL

FIELDS = {HEAT: 'heating', COOL: 'cooling'}
STEP = 'Zone Timestep'
FREQUENCIES = {STEP: -1, 'Monthly': 3, 'Run Period': 4}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def has_loads(rows, frequency):
    return any(r['Name'] in FIELDS and r['ReportingFrequency'] == frequency
               and not r['IsMeter'] for r in rows)


def eligible(raw, meta):
    return (raw.get('mode') == 'controlled' and raw.get('status') == 'passed'
            and meta.get('registered_status') in ('passed', 'reused')
            and not meta.get('review_info') and not raw.get('scientific_review')
            and not raw.get('pending_warnings'))


def close(a, b):
    # Match the existing reconciliation policy in execution_results and result_timeline.
    return math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-7)


def valid(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def check_totals(expected, actual, label):
    require(isinstance(expected, dict) and all(
        valid(expected.get(key)) and close(expected[key], actual[key])
        for key in ('heating_kWh', 'cooling_kWh', 'total_kWh')), label + '与逐步显热汇总不符。')


def _coverage(model, raw, rows):
    systems = model.get('ZoneHVAC:IdealLoadsAirSystem')
    require(isinstance(systems, dict) and systems, '原模型缺少可核对的理想负荷系统。')
    names = {name.upper() for name in systems}
    require(len(names) == len(systems) and all(name.strip() for name in names), '模型中的系统名称不唯一或为空。')
    required = {(name, field) for name in names for field in FIELDS.values()}
    rooms = {}
    for room in raw.get('rooms') or []:
        key = (room['system'].upper(), room['kind'])
        require(key not in rooms and valid(room['kWh']), '原汇总中的系统记录重复或无效。')
        rooms[key] = room['kWh']
    require(rooms.keys() == required, '原汇总与模型的系统清单或冷热分项不一致。')

    ids = {freq: {} for freq in FREQUENCIES}
    for r in rows:
        freq = r['ReportingFrequency']
        if r['Name'] not in FIELDS or freq not in ids or r['IsMeter']:
            continue
        require(r['IsMeter'] == 0 and r['Units'] == 'J' and r['Type'] == 'Sum'
                and not r.get('ScheduleName'), '只可汇总未按作息筛选的非表计显热能量（J / Sum）。')
        key = (r['KeyValue'].upper(), FIELDS[r['Name']])
        require(key not in ids[freq], '同一系统的显热输出重复。')
        ids[freq][key] = r['ReportDataDictionaryIndex']
    for freq, label in ((STEP, '逐步'), ('Monthly', '月度'), ('Run Period', '全期')):
        require(ids[freq].keys() == required, label + '显热未覆盖模型的全部系统和冷热分项。')
    all_ids = [i for pairs in ids.values() for i in pairs.values()]
    require(len(set(all_ids)) == len(all_ids) and all(type(i) is int for i in all_ids), '显热字典编号重复或无效。')
    return rooms, ids


def _calendar(model, raw):
    step = raw['step_minutes']
    require(type(step) is int and step > 0 and 60 % step == 0, '求解步长无效。')
    timing = model.get('Timestep', {})
    require(len(timing) == 1 and next(iter(timing.values()))['number_of_timesteps_per_hour'] == 60 // step,
            '原模型与结果的求解步长不符。')
    periods = model.get('RunPeriod', {})
    require(len(periods) == 1, '原模型没有唯一的模拟时段。')
    run = next(iter(periods.values()))
    period = [run[k] for k in ('begin_month', 'begin_day_of_month', 'end_month', 'end_day_of_month')]
    require(period == list(raw['period']), '原模型与结果时段不一致。')
    start, end = date(2025, *period[:2]), date(2025, *period[2:])
    days = (end - start).days + 1
    require(days > 0 and days == raw.get('days'), '原正式期天数不符。')
    return [start + timedelta(days=i) for i in range(days)], step


def _energies(db, env, dates, step, ids):
    """One pass over selected energy rows. Never join different time keys by position."""
    ticks = 1440 // step
    month_end = {day.month: i for i, day in enumerate(dates, 1)}
    last = {}
    times = {}
    years = {}
    select = """SELECT TimeIndex,Year,Month,Day,Hour,Minute,Interval,IntervalType,SimulationDays
                FROM Time WHERE EnvironmentPeriodIndex=? AND COALESCE(WarmupFlag,0)=0
                AND IntervalType IN (-1,3,4) ORDER BY TimeIndex"""
    count = 0
    for tid, year, month, day, hour, minute, duration, kind, ordinal in db.execute(select, (env,)):
        require(tid not in times, '正式期时间编号重复。')
        if kind == -1:
            offset, within = divmod(count, ticks)
            ending = (within + 1) * step
            require(offset < len(dates) and ordinal == offset + 1 and duration == step
                    and (month, day) == (dates[offset].month, dates[offset].day)
                    and (hour, minute) == divmod(ending, 60), '逐步时刻缺失、重复或日期与步长不符。')
            # A stitched weather year may change at day boundaries. Never combine
            # two explicit years within a single simulated day.
            if year not in (None, 0):
                require(years.setdefault(ordinal, year) == year, '同一模拟日的逐步记录年份不一致。')
            count += 1
        else:
            # EnergyPlus can stamp a partial month with its calendar month-end.
            key = month if kind == 3 else None
            require(key not in last and (kind != 3 or month in month_end)
                    and ordinal == (month_end[month] if kind == 3 else len(dates)),
                    '月度或全期时间记录不完整。')
            last[key] = tid
        times[tid] = (kind, ordinal, month)
    require(count == len(dates) * ticks, '正式期逐步时间轴不完整。')
    require(last.keys() == set(month_end) | {None}, '月度或全期时间记录缺失。')

    lookup = {vid: (FREQUENCIES[f], key) for f, pairs in ids.items() for key, vid in pairs.items()}
    marks = ','.join('?' for _ in lookup)
    # Bound the sort to the selected systems. A single day is retained for summation.
    query = f"""SELECT r.TimeIndex,r.ReportDataDictionaryIndex,r.Value
                FROM ReportData r LEFT JOIN Time t USING(TimeIndex)
                WHERE r.ReportDataDictionaryIndex IN ({marks}) AND COALESCE(t.WarmupFlag,0)=0
                ORDER BY r.TimeIndex"""
    per_day = defaultdict(list)
    daily = []
    monthly, period = {}, {}
    previous, seen, total = None, set(), 0
    width = len(ids[STEP])
    for tid, vid, value in db.execute(query, tuple(lookup)):
        kind, key = lookup[vid]
        require(tid in times and times[tid][0] == kind, '显热记录混入其他频率或没有对应正式时刻。')
        if tid != previous:
            require(previous is None or len(seen) == width, '同一时刻有系统显热读数缺失。')
            previous, seen = tid, set()
        require(vid not in seen, '同一时刻的显热记录重复。')
        require(valid(value), '显热读数为空、为负或非有限值。')
        seen.add(vid)
        total += 1
        _, ordinal, month = times[tid]
        if kind == -1:
            require(len(daily) + 1 == ordinal, '逐步日期不连续。')
            per_day[key].append(value)
            if len(seen) == width and len(per_day[key]) == ticks:
                daily.append({key: math.fsum(values) / 3.6e6 for key, values in per_day.items()})
                per_day.clear()
        elif kind == 3:
            monthly[month, key] = value / 3.6e6
        else:
            period[key] = value / 3.6e6
    require(total == len(times) * width and len(daily) == len(dates),
            '系统逐步、月度或全期读数缺失，不能补零。')
    return daily, monthly, period


def _totals(values):
    loads = {f + '_kWh': math.fsum(v for (_, field), v in values.items() if field == f)
             for f in FIELDS.values()}
    return dict(loads, total_kWh=math.fsum(loads.values()))


def derive(db, env, raw, meta, model, rows):
    """Check the entire original period before serving even a single requested day."""
    require(eligible(raw, meta), '仅可汇总自动核验通过且无复核附注的温控结果。')
    try:
        rooms, ids = _coverage(model, raw, rows)
        dates, step = _calendar(model, raw)
        daily, monthly, period = _energies(db, env, dates, step, ids)
        months = {m['month']: m for m in raw['monthly']}
        require(len(months) == len(raw['monthly']) and months.keys() == {d.month for d in dates},
                '原月度汇总月份缺失或重复。')
        for month, summary in months.items():
            subset = [values for d, values in zip(dates, daily) if d.month == month]
            sums = {k: math.fsum(day[k] for day in subset) for k in rooms}
            require(all(close(v, monthly[month, k]) for k, v in sums.items()), '逐系统月度显热不闭合。')
            check_totals(summary, _totals(sums), '原月度汇总')
        sums = {k: math.fsum(day[k] for day in daily) for k in rooms}
        require(all(close(v, period[k]) and close(v, rooms[k]) for k, v in sums.items()),
                '逐系统全期显热不闭合。')
        check_totals(raw['loads'], _totals(sums), '原全期汇总')
    except (AttributeError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError('缺少有效的模型、时间或系统分项依据，无法汇总逐日需求。') from exc
    points = [dict(date=d.strftime('%m-%d'), time=dict(Month=d.month, Day=d.day,
                   SimulationDays=i, Interval=1440), **_totals(values))
              for i, (d, values) in enumerate(zip(dates, daily), 1)]
    info = dict(kind='derived', label=f'由 {step} 分钟记录汇总', source_frequency=STEP,
                step_minutes=step, intervals_per_day=1440 // step, system_count=len(rooms) // 2,
                checked_days=len(dates), dictionary_ids=sorted(ids[STEP].values()))
    return points, info
