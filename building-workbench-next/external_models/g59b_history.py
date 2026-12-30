"""Generic read-only EnergyPlus history, Python 3.12 stdlib.

Caller authorizes a static, local, verified SQL file. No sibling reports, models,
scripts or services are loaded. Dictionary registration does not prove coverage.
Public functions return JSON-compatible Python data or raise ValueError.
"""
from __future__ import annotations

import calendar
import contextlib
import datetime as dt
import math
import os
from pathlib import Path
import re
import sqlite3
import stat


_REQUIRED = {
    'Simulations': 'SimulationIndex EnergyPlusVersion NumTimestepsPerHour',
    'EnvironmentPeriods': 'EnvironmentPeriodIndex SimulationIndex EnvironmentName EnvironmentType',
    'Time': ('TimeIndex Month Day Hour Minute Interval IntervalType SimulationDays '
             'EnvironmentPeriodIndex WarmupFlag'),
    'ReportDataDictionary': 'ReportDataDictionaryIndex Name KeyValue Type Units ReportingFrequency IsMeter',
    'ReportData': 'ReportDataIndex ReportDataDictionaryIndex TimeIndex Value',
}
_OPTIONAL = {'Zones': 'ZoneIndex ZoneName', 'Surfaces': 'SurfaceIndex SurfaceName ZoneIndex'}
_TABLES = {t.lower() for t in (*_REQUIRED, *_OPTIONAL)}
_FREQUENCY = {
    'zone timestep': 'step', 'timestep': 'step', 'hourly': 'hour', 'daily': 'day',
    'monthly': 'month', 'run period': 'period', 'runperiod': 'period',
    'hvac system timestep': 'detail', 'detailed': 'detail',
}
_PROBE = 4096  # index pairs only, each end of ReportData; never a limit on returned series
_SCOPE = {'history_only': True, 'eligible_for_reuse': False, 'same_source_verified': False}
_WARNING = '这里只查阅历史。列出指标不代表时段完整。请到「复用结果」核对本次条件和所需数据。'
_MONTH_NOTICE = ('仅有汇总时间行，部分或全部预热标记为空。已按天气期、月末日期、时长和模拟日序核对。'
                 '只能读取实存的完整月段或整期，不能拆成逐日或逐步读数。')


def _need(ok, msg):
    if not ok:
        raise ValueError(msg)


def _id(v, title):
    _need(type(v) is int and 0 < v < 2**63, title + '须为正整数。')
    return v


def _stamp(path):
    info = path.lstat()
    _need(stat.S_ISREG(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x441400,
          '仅读本地普通文件，不跟随链接或离线占位文件。')
    for suffix in ('-wal', '-shm', '-journal'):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise ValueError('存在 SQLite 旁文件，无法确认静止快照。')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _path(path):
    p = Path(path)
    _need(p.is_absolute() and p.name and '..' not in p.parts and not p.anchor.startswith(('//', '\\\\')),
          '需要本地文件绝对路径。')
    if os.name == 'nt':
        import ctypes
        _need(re.fullmatch('[A-Za-z]:', p.drive) and
              all(':' not in n and n.rstrip(' .') == n and not Path(n).is_reserved() for n in p.parts[1:])
              and ctypes.windll.kernel32.GetDriveTypeW(p.anchor) in (2, 3, 6), '拒绝网络或设备路径。')
    for folder in reversed(p.parents):
        s = folder.lstat()
        _need(stat.S_ISDIR(s.st_mode) and not getattr(s, 'st_file_attributes', 0) & 0x441400,
              '不跟随链接或重解析目录。')
    return p


def _authorize(action, first, _second, database, origin):
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and _second.lower() == 'count':
        return sqlite3.SQLITE_OK
    if (action == sqlite3.SQLITE_READ and database == 'main' and not origin
            and first.lower() in _TABLES):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _schema(db):
    tables = {r[1].lower(): r[2] for r in db.execute('PRAGMA table_list') if r[0] == 'main'}
    cols = {}
    for table, fields in {**_REQUIRED, **_OPTIONAL}.items():
        typ = tables.get(table.lower())
        if typ is None and table in _OPTIONAL:
            continue
        _need(typ == 'table', f'需要普通表 {table}，不接受视图或虚拟表替代。')
        rows = db.execute(f'PRAGMA table_xinfo("{table}")').fetchall()
        _need(not any(r[6] for r in rows), f'{table} 含隐藏或生成列。')
        cols[table] = {r[1].lower() for r in rows}
        _need(set(fields.lower().split()) <= cols[table], f'{table} 缺少识别结果所需字段。')
        if table in ('ReportData', 'Time'):
            key = table.lower() + 'index'
            pk = [(r[1].lower(), r[2].upper()) for r in rows if r[5]]
            cols[table + '_pk'] = pk == [(key, 'INTEGER')]
    return cols


@contextlib.contextmanager
def _open(path):
    try:
        # The archive reader can pass an already verified in-memory SQLite snapshot.
        # Never accept path strings, member names or handles in an HTTP parameter.
        if isinstance(path, sqlite3.Connection):
            db = path
            _need(db.execute('PRAGMA query_only').fetchone()[0]==1, '存档读取需为只读。')
            _need(all(row[2]=='' for row in db.execute('PRAGMA database_list')), '只允许已核对的内存副本。')
            size=db.execute('PRAGMA page_size').fetchone()[0]*db.execute('PRAGMA page_count').fetchone()[0]
            if hasattr(sqlite3, 'SQLITE_DBCONFIG_DEFENSIVE'):
                db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            schema = _schema(db)
            db.row_factory = sqlite3.Row
            db.set_authorizer(_authorize)
            yield db, schema, {'size_bytes': size, 'archive': True}
            return
        p = _path(path)
        before = _stamp(p)
        with contextlib.closing(sqlite3.connect(p.as_uri() + '?mode=ro&immutable=1',
                                              uri=True, timeout=0)) as db:
            db.execute('PRAGMA query_only=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA temp_store=MEMORY')
            if hasattr(sqlite3, 'SQLITE_DBCONFIG_DEFENSIVE'):
                db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            schema = _schema(db)
            db.row_factory = sqlite3.Row
            db.set_authorizer(_authorize)
            yield db, schema, {'size_bytes': before[2], 'mtime_ns': str(before[3])}
        _need(_stamp(p) == before, '读取中结果库已变化，请重新核对来源。')
    except (OSError, sqlite3.Error, UnicodeError, TypeError, OverflowError) as exc:
        raise ValueError('结果库无法只读打开、字段格式异常或尚未静止。') from exc


def _columns(schema, table, fields):
    # Identifiers always come from module constants, never user input or file content.
    return ','.join(name if name.lower() in schema[table] else f'NULL AS {name}'
                    for name in fields.split())


def _text(value, what):
    _need(isinstance(value, str), what + '缺失或格式错误。')
    return value


def _flag(raw):
    return {'true': True, '1': True, 'false': False, '0': False}.get(str(raw).strip().lower())


def completion_note(simulations, end=None):
    """Describe the stored fields, without issuing a reuse decision.

    EnergyPlus 24.1 and 26.2 initialize both fields to literal text FALSE.
    Do not generalize this to numeric zeros or to a recorded unsuccessful exit.
    """
    notes = []
    for sim in simulations:
        done, ok = sim.get('completed'), sim.get('completed_successfully')
        if (sim.get('Completed'), sim.get('CompletedSuccessfully')) == ('FALSE', 'FALSE'):
            message = '库内的 FALSE / FALSE 可能是未更新的初始值，单看这两项无法判断成败。'
        elif done is True and ok is False:
            message = '结果库记录为已结束但未成功，请核对错误日志。'
        elif done is not True or ok is not True:
            message = '结果库没有明确的成功记录，请核对运行日志。'
        else:
            continue
        if message not in notes:
            notes.append(message)
    if end and end.get('ok') is False:
        notes.insert(0, '结束日志未确认成功，请先检查错误记录。')
    elif notes and end and end.get('ok') is True:
        notes.insert(0, '结束日志显示成功。')
    return ''.join(notes)


def _simulations(db, schema):
    cols = _columns(schema, 'Simulations', 'SimulationIndex EnergyPlusVersion NumTimestepsPerHour '
                    'Completed CompletedSuccessfully TimeStamp')
    sims = {}
    for sid, version, steps, done, success, stamp in db.execute('SELECT ' + cols + ' FROM Simulations'):
        _need(_id(sid, '模拟编号') not in sims, '模拟编号重复。')
        _need(all(isinstance(x, (str, int, type(None))) for x in (done, success, stamp, steps)),
              '完成标志或模拟字段格式异常。')
        minutes = 60 // steps if type(steps) is int and steps > 0 and 60 % steps == 0 else None
        sims[sid] = dict(id=sid, version=_text(version, '引擎版本'), timestamp=stamp,
                         steps_per_hour=steps, step_minutes=minutes, Completed=done,
                         CompletedSuccessfully=success, completed=_flag(done),
                         completed_successfully=_flag(success))
    _need(sims, '无模拟登记。')
    return sims


def _environments(db, sims):
    weather = {}
    seen = set()
    excluded = {}
    for eid, sid, name, kind in db.execute('SELECT EnvironmentPeriodIndex,SimulationIndex,'
                                           'EnvironmentName,EnvironmentType FROM EnvironmentPeriods'):
        _need(_id(eid,'环境编号') not in seen and sid in sims, '环境编号重复或没有对应的模拟。')
        seen.add(eid)
        if kind != 3:
            excluded[str(kind)] = excluded.get(str(kind), 0) + 1
            continue
        weather[eid] = dict(id=eid, simulation_id=sid, name=_text(name, '环境名'), type=3,
                            step_minutes=sims[sid]['step_minutes'])
    return weather, excluded


def _geometry(db, schema, warnings):
    zones, surfaces = {}, {}
    def numbers(*values):
        _need(all(v is None or (type(v) in (int,float) and math.isfinite(v)) for v in values),
              '几何字段格式异常，不能据此配对。')

    if 'Zones' in schema:
        fields = _columns(schema, 'Zones', 'ZoneIndex ZoneName FloorArea Volume CeilingHeight '
                          'Multiplier ListMultiplier CentroidX CentroidY CentroidZ')
        for zid, name, area, volume, height, mult, group, x, y, z in db.execute('SELECT '+fields+' FROM Zones'):
            _need(_id(zid, '热区编号') not in zones, '热区编号重复。')
            numbers(area, volume, height, mult, group, x, y, z)
            zones[zid] = dict(id=zid, name=_text(name, '热区名'), floor_area=area, volume=volume,
                              ceiling_height=height, multiplier=mult, list_multiplier=group,
                              centroid=[x, y, z])
    if 'Surfaces' in schema:
        fields = _columns(schema, 'Surfaces', 'SurfaceIndex SurfaceName ZoneIndex ClassName Area '
                          'GrossArea Tilt Azimuth ExtBoundCond ExtSolar BaseSurfaceIndex ConstructionIndex')
        for sid, name, zid, cls, area, gross, tilt, az, bound, sun, parent, cons in db.execute(
                'SELECT '+fields+' FROM Surfaces'):
            _need(_id(sid, '表面编号') not in surfaces, '表面编号重复。')
            numbers(zid, area, gross, tilt, az, bound, sun, parent, cons)
            _need(cls is None or isinstance(cls, str), '表面类别格式异常。')
            surfaces[sid] = dict(id=sid, name=_text(name, '表面名'), zone_id=zid,
                                 zone_name=zones.get(zid, {}).get('name'), kind=cls, area=area,
                                 gross_area=gross, tilt=tilt, azimuth=az, ext_bound_cond=bound,
                                 ext_solar=sun, base_surface_id=parent, construction_id=cons)
    for label, items in [('热区', zones), ('表面', surfaces)]:
        names = [item['name'].strip().casefold() for item in items.values()]
        if not names:
            warnings.append(label+'清单缺失。')
        if '' in names or len(names) != len(set(names)):
            warnings.append(label+'名为空或重复，不能按名称唯一配对。')
    if any(s['zone_id'] not in zones for s in surfaces.values()):
        warnings.append('部分表面没有已登记的所属热区，不能按名称猜测。')
    return list(zones.values()), list(surfaces.values())


def _dictionary(db, schema, wanted=None):
    fields = _columns(schema, 'ReportDataDictionary', 'ReportDataDictionaryIndex Name KeyValue '
                      'Type Units ReportingFrequency IsMeter TimestepType IndexGroup ScheduleName')
    sql = 'SELECT ' + fields + ' FROM ReportDataDictionary'
    args = ()
    if wanted is not None:
        sql += ' WHERE ReportDataDictionaryIndex=?'
        args = (wanted,)
    items = {}
    for idx, name, owner, stat_name, unit, freq, meter, step, group, schedule in db.execute(sql, args):
        _need(_id(idx, '字典编号') not in items, '字典编号重复。')
        _need(all(isinstance(v, (str, type(None))) for v in
                  (name, owner, stat_name, unit, freq, step, group, schedule)), '字典字段格式异常。')
        kind = _FREQUENCY.get((freq or '').strip().lower())
        reason = None
        if not name or not name.strip() or meter not in (0, 1) or (not meter and not (owner or '').strip()):
            reason = '指标或对象标识不明确。'
        elif stat_name not in ('Avg','Sum'):
            reason = '未知统计方式，不能推定为均值或累计。'
        elif not kind:
            reason = '该登记频率的区间含义尚未核实。'
        elif (schedule or '').strip():
            reason = '存在报告日程，无法保证代表完整区间。'
        items[idx] = dict(dictionary_id=idx, name=name, object=owner, is_meter=bool(meter),
                          stat=stat_name, unit=unit, frequency=freq, grain=kind, timestep_type=step,
                          index_group=group, schedule=schedule, supported=not reason, reason=reason)
    return items


def _day(year, month, day):
    _need((year is None or type(year) is int and 0 <= year <= 9999) and
          type(month) is int and type(day) is int, '日期字段无法定位。')
    dt.date(year or 2000, month, day)
    return year or None, month, day


def _label(d, full=False):
    y, m, n = d
    return (f'{y:04}-' if full and y else '') + f'{m:02}-{n:02}'


def _successor(a, b):
    y, m, d = a
    if y and b[0]:
        return dt.date(*b) - dt.date(*a) == dt.timedelta(days=1)
    _need(not y and not b[0], '同一环境有部分年份缺失。')
    # Without a year a leap day is possible, but never invent it.
    return (b[1:] == (3, 1) and (m, d) == (2, 28)) or (
        (dt.date(2000, m, d) + dt.timedelta(days=1)).timetuple()[1:3] == b[1:])


def _month_groups(days):
    groups = []
    for pos, day in enumerate(days):
        if pos == 0 or day[:2] != days[pos-1][:2]:
            groups.append((pos, pos))
        else:
            groups[-1] = (groups[-1][0], pos)
    return groups


def _whole_months(db, year, eid):
    """No finer calendar. Establish bounds from complete native months, never from a total.

    EnergyPlus may leave the aggregate warmup flag NULL. This exception is local
    to a verified aggregate-only weather environment. Explicit warmup is excluded.
    """
    rows = db.execute(f'SELECT SimulationDays,{year},Month,Day,Hour,Minute,Interval,IntervalType,'
                      'WarmupFlag FROM Time WHERE EnvironmentPeriodIndex=? '
                      'AND (WarmupFlag IS NULL OR WarmupFlag<>1) ORDER BY TimeIndex', (eid,))
    days, period, null_flags = [], None, False
    for sd, y, m, d, h, minute, length, kind, warm in rows:
        _need(warm in (None, 0) and type(kind) is int and kind in (3, 4),
              '存在无法确认的时间行，不能按纯月表读取。')
        null_flags |= warm is None
        _need(type(sd) is int and type(length) is int, '汇总记录缺少模拟日序或时长。')
        if kind == 4:
            _need(period is None, '整期时间行重复。')
            period = (sd, length, y, m, d, h, minute)
            continue
        first = _day(y, m, 1)
        _need(all(type(x) is int for x in (d, h, minute)) and
              (y or m != 2) and calendar.monthrange(y or 2000, m)[1] == d and
              (h, minute, length, sd) == (24, 0, d*1440, len(days)+d) and
              (not days or _successor(days[-1], first)),
              '月标签的日期、时长或日序不连续，不能确定实际覆盖日期。')
        days.extend(_day(y, m, n) for n in range(1, d+1))
    _need(days, '无可核实起止日的正式期，不能从整期合计猜日期。')
    _need(not null_flags or days[0][0], '预热标记为空的月表缺少确切年份。')
    if period is not None:
        sd, length, y, m, d, h, minute = period
        _need(sd == len(days) and length == len(days)*1440, '整期时长或日序与月表不符。')
        if any(v is not None for v in (y, m, d, h, minute)):
            _need(_day(y, m, d) == days[-1] and (h, minute) == (24, 0),
                  '整期终点与月表不符。')
    return days, 'whole_months_null' if null_flags else 'whole_months'


def _calendar(db, schema, eid):
    year = 'Year' if 'year' in schema['Time'] else 'NULL'
    where = ' FROM Time WHERE EnvironmentPeriodIndex=? AND WarmupFlag=0 '
    if not schema['Time_pk']:
        dup = db.execute('SELECT TimeIndex FROM Time GROUP BY TimeIndex HAVING count(*)>1 LIMIT 1')
        _need(dup.fetchone() is None, '时间编号不唯一。')
    dates = db.execute(f'SELECT DISTINCT SimulationDays,{year},Month,Day' + where +
                       'AND IntervalType IN (-1,0,1,2) ORDER BY SimulationDays', (eid,))
    days = []
    for sd, y, m, d in dates:
        date = _day(y, m, d)
        _need(type(sd) is int and sd == len(days)+1 and (not days or _successor(days[-1], date)),
              '正式期日历有缺日、重号或不连续，不能确定时段。')
        days.append(date)
    if not days:
        return _whole_months(db, year, eid)
    for sd, length in db.execute('SELECT SimulationDays,Interval' + where + 'AND IntervalType=4', (eid,)):
        _need(sd == len(days) and length == len(days)*1440, '整期时长与日历不符。')
    return days, 'dated_intervals'


def _coverage(days, origin):
    partial = []
    for a, b in _month_groups(days):
        y, m, d = days[b]
        if days[a][2] != 1 or d != calendar.monthrange(y or 2000,m)[1]:
            partial.append(dict(start=_label(days[a],True), end=_label(days[b],True)))
    extra = {}
    if origin == 'whole_months_null':
        origin = 'whole_months'
        extra['aggregate_warmup_null'] = True
    return dict(start=_label(days[0]), end=_label(days[-1]), start_date=_label(days[0],True),
                end_date=_label(days[-1],True), days=len(days), calendar_source=origin,
                partial_months=partial, **extra)


def _locate(days, label):
    _need(isinstance(label, str) and re.fullmatch(r'(?:[0-9]{4}-)?[0-9]{2}-[0-9]{2}', label),
          '日期请使用 MM-DD 或 YYYY-MM-DD。')
    found = [i for i, d in enumerate(days) if _label(d, len(label)==10) == label]
    _need(found, label + ' 不在所选天气期内。')
    _need(len(found) == 1, label + ' 出现多次，请明确年份。年份不明时不能代选。')
    return found[0]


def _probe(db, schema, envs, items):
    # Read only pairs of integer keys, bounded even when the file has millions of data rows.
    observed = {key:set() for key in items}
    full = False
    sampled = set()
    if schema['Time_pk'] and schema['ReportData_pk'] and envs:
        prefix = ('SELECT r.ReportDataIndex,r.ReportDataDictionaryIndex,t.EnvironmentPeriodIndex,'
                  't.WarmupFlag,t.IntervalType FROM ReportData r NOT INDEXED LEFT JOIN Time t ON t.TimeIndex=r.TimeIndex '
                  'ORDER BY r.ReportDataIndex ')
        for direction in ('ASC','DESC'):
            rows = db.execute(prefix+direction+' LIMIT ?', (_PROBE+1,)).fetchall()
            if direction == 'ASC':
                full = len(rows) <= _PROBE
            elif len(rows) <= _PROBE or rows[-1][0] in sampled:
                full = True
            for ri, di, ei, warm, kind in rows:
                sampled.add(ri)
                if ei not in envs or di not in observed:
                    continue
                if warm == 0 or (warm is None and envs[ei].get('aggregate_warmup_null')
                                 and (kind,items[di]['grain']) in ((3,'month'),(4,'period'))):
                    observed[di].add(ei)
            if full:
                break
    for di, item in items.items():
        item['observed_in'] = sorted(observed[di])
        item['availability'] = 'observed' if observed[di] else ('absent' if full else 'unverified')
    return dict(sampled_rows=len(sampled), all_keys_checked=full, values_checked=False)


def inspect_history(path: Path) -> dict:
    """Inspect schema, weather calendars and dictionary. No ReportData.Value scan."""
    with _open(path) as (db, schema, source):
        warnings = [_WARNING]
        sims = _simulations(db, schema)
        envs, excluded = _environments(db, sims)
        zones, surfaces = _geometry(db, schema, warnings)
        items = _dictionary(db, schema)
        for eid, env in envs.items():
            try:
                env.update(_coverage(*_calendar(db,schema,eid)), selectable=True, reason=None)
            except ValueError as exc:
                env.update(selectable=False, reason=str(exc))
        probe = _probe(db, schema, envs, items)
        if any(e.get('aggregate_warmup_null') for e in envs.values()):
            warnings.append(_MONTH_NOTICE)
        if not probe['all_keys_checked']:
            warnings.append('仅抽查结果索引。未见的字典项仍待按环境和区间实读，不能判为零或缺测。')
        if any(e.get('partial_months') for e in envs.values()):
            warnings.append('存在不足整月的天气期。月末标签不能证明记录覆盖整月。')
        if note := completion_note(sims.values()):
            warnings.append(note)
        if not items:
            warnings.append('无指标登记。')
        if not envs:
            warnings.append('未找到天气期。设计工况不代替正式期。')
        if len(sims) > 1:
            warnings.append('多次模拟共用文件级字典与几何表，不能凭名称确定其归属。')
        ready = any(e['selectable'] for e in envs.values()) and any(
            item['supported'] and item['availability'] != 'absent' for item in items.values())
        return dict(**_SCOPE, status='review' if ready else 'unavailable', source=source,
                    simulations=list(sims.values()), environments=list(envs.values()),
                    excluded_environment_types=excluded, series=list(items.values()), probe=probe,
                    zones=zones, surfaces=surfaces, warnings=warnings,
                    geometry_scope='SQL Zones 为热区，未将热区等同于物理房间。Surfaces 按 ZoneIndex 关联。')


def _blocks(days, grain, first, last):
    if grain == 'period':
        _need(first == 0 and last == len(days)-1, '整期指标只支持整个天气期，不能按日分摊。')
        return {last: first}
    if grain == 'month':
        groups = [(a, b) for a,b in _month_groups(days) if a <= last and b >= first]
        _need(groups[0][0] == first and groups[-1][1] == last,
              '月表只能读取完整的实存月份区间，不能截取其中几天。')
        return {b: a for a,b in groups}
    return {n:n for n in range(first,last+1)}


def _slot(t, grain, days, a, b, step, meter):
    typ, span, h, minute = t['IntervalType'], t['Interval'], t['Hour'], t['Minute']
    _need(type(span) is int and span > 0 and type(typ) is int, '原始区间长度或类型无效。')
    target = days[b]
    duration = (b-a+1)*1440
    if grain == 'period':
        _need(typ == 4 and span == duration, '整期记录与天气期时长不符。')
        if t['Month'] is not None or t['Day'] is not None:
            _need(_day(t['Year'],t['Month'],t['Day']) == target and (h,minute) == (24,0),
                  '整期终点与日历不符。')
        return 0, 1440, duration
    stamp = _day(t['Year'], t['Month'], t['Day'])
    _need(type(h) is int and type(minute) is int and 0 <= h <= 24 and 0 <= minute < 60,
          '时间字段无效。')
    stop = h*60+minute
    _need(0 < stop <= 1440, '区间终点不是当日的有效时间。')
    if grain == 'month':
        y, m, d = target
        last_day = calendar.monthrange(y or 2000,m)[1]
        _need(typ == 3 and stop == 1440 and stamp[:2] == target[:2] and
              stamp[2] in (d, last_day) and span in (duration, last_day*1440),
              '月记录与原日历或时长不符。')
        return 0, stop, duration
    _need(stamp == target, '原读数日期与日历不一致。')
    if grain == 'day':
        # e.g. EnergyPlus 24.1 daily meters can reference the final hourly Time row.
        _need(stop == 1440 and ((typ,span)==(2,1440) or (meter and (typ,span)==(1,60))),
              '日值没有可靠的日末标记。')
        return 0, stop, 1440
    if grain == 'hour':
        _need(typ == 1 and span == 60 and stop % 60 == 0, '逐时记录与时间表不符。')
    elif grain == 'step':
        _need(step and typ in (-1,0) and span == step and stop % step == 0,
              '逐步记录的原步长与时间表不符。')
    else:
        _need(grain == 'detail' and typ in (-1,0), '不能识别该详细步的时间标记。')
    _need(stop >= span, '区间起点越过日界。')
    return stop-span, stop, span


def _points(db, schema, eid, item, days, blocks, step, aggregate_null=False):
    fields = _columns(schema, 'Time', 'TimeIndex Year Month Day Hour Minute Interval IntervalType SimulationDays Dst')
    flags = 't.WarmupFlag=0'
    if aggregate_null:
        _need(item['grain'] in ('month','period'), '月表无法提供日值或更细的读数。')
        flags = '(t.WarmupFlag=0 OR (t.WarmupFlag IS NULL AND t.IntervalType IN (3,4)))'
    sql = (f'SELECT {fields},r.ReportDataIndex,r.Value FROM ReportData r JOIN Time t USING(TimeIndex) '
           f'WHERE r.ReportDataDictionaryIndex=? AND t.EnvironmentPeriodIndex=? AND {flags} '
           'AND t.SimulationDays BETWEEN ? AND ? ORDER BY t.TimeIndex,r.ReportDataIndex')
    points = []
    expected = min(blocks.values())*1440
    last_id = 0
    for t in db.execute(sql, (item['dictionary_id'], eid, min(blocks.values())+1, max(blocks)+1)):
        ti = _id(t['TimeIndex'], '原时间编号')
        ri = _id(t['ReportDataIndex'], '原记录编号')
        _need(ti > last_id, '重复的时间步编号。')
        last_id = ti
        v = t['Value']
        _need(type(v) in (int,float) and math.isfinite(v), '原读数为空或非有限数。')
        _need(t['Dst'] is None or t['Dst'] in (0,1), '夏令时标记异常。')
        b = _id(t['SimulationDays'], '模拟日序') - 1
        _need(b in blocks, '记录终点不是所选频率的区间终点。')
        a = blocks[b]
        begin, finish, span = _slot(t,item['grain'],days,a,b,step,item['is_meter'])
        _need(a*1440 + begin == expected, f'{_label(days[a])} 存在缺步、重复、重叠或时刻错位。')
        expected = b*1440 + finish
        points.append(dict(date=_label(days[b]), start_date=_label(days[a]),
                           start_year=days[a][0], year=days[b][0], start_minute=begin,
                           end_minute=finish, minutes=span, value=v, raw=v,
                           time_index=ti, report_data_index=ri, simulation_day=b+1,
                           raw_month=t['Month'], raw_day=t['Day'], raw_minutes=t['Interval'],
                           interval_type=t['IntervalType'], dst=t['Dst']))
    _need(points, '该天气期、字典编号和区间没有实存读数。')
    _need(expected == (max(blocks)+1)*1440, '区间末尾缺步，不能补零或外推。')
    return points


def read_series(path: Path, environment: int, dictionary_id: int, start: str, end: str) -> dict:
    """Read a single weather series in raw units for inclusive simulation dates."""
    eid, idx = _id(environment, '环境编号'), _id(dictionary_id, '字典编号')
    with _open(path) as (db, schema, source):
        sims = _simulations(db,schema)
        envs, _ = _environments(db,sims)
        _need(eid in envs, '所选环境不在天气期清单，不能代选或使用设计工况。')
        env = envs[eid]
        sim = sims[env['simulation_id']]
        item = _dictionary(db,schema,idx).get(idx)
        _need(item, '未找到所选字典编号。')
        _need(item['supported'], item['reason'])
        days, origin = _calendar(db,schema,eid)
        env.update(_coverage(days,origin), selectable=True, reason=None)
        first, last = _locate(days,start), _locate(days,end)
        _need(first <= last, '请按该天气期的模拟顺序选择起止日。')
        grain = item['grain']
        blocks = _blocks(days,grain,first,last)
        aggregate_null = env.get('aggregate_warmup_null', False)
        points = _points(db,schema,eid,item,days,blocks,sim['step_minutes'],aggregate_null)
        duration = sum(x['minutes'] for x in points)
        summed = item['stat']=='Sum'
        if len(points) == 1:
            value = points[0]['value']
        elif summed:
            value = math.fsum(x['value'] for x in points)
        else:
            value = math.fsum(x['value']*x['minutes'] for x in points)/duration
        _need(math.isfinite(value), '统计结果超出有限数值范围。')
        summary = dict(count=len(points), value=value, unit=item['unit'], minutes=duration,
                       statistic='sum' if summed else 'mean', minimum=min(x['value'] for x in points),
                       maximum=max(x['value'] for x in points))
        source.update(environment_id=eid, dictionary_id=idx, simulation_id=sim['id'],
                      engine=sim['version'], name=item['name'], object=item['object'],
                      frequency=item['frequency'], unit=item['unit'], stat=item['stat'])
        warnings = [_WARNING]
        if aggregate_null:
            warnings.append(_MONTH_NOTICE)
        if note := completion_note([sim]):
            warnings.append(note)
        if grain=='month' and any(days[a][2]!=1 or days[b][2]!=calendar.monthrange(
                days[b][0] or 2000, days[b][1])[1] for b,a in blocks.items()):
            warnings.append('月表在所选天气期只覆盖部分月份，原月末标签不代表整月。')
        if not item['unit']:
            warnings.append('原字典未提供单位，不推定单位。')
        sizes = {p['minutes'] for p in points}
        return dict(**_SCOPE, status='review', source=source, environment=env, simulation=sim,
                    series=item, start=start, end=end, unit=item['unit'],
                    minutes=next(iter(sizes)) if len(sizes)==1 else None,
                    summary=summary, points=points, warnings=warnings)
