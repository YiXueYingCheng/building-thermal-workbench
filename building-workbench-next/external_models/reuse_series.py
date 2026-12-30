"""Verify actual EnergyPlus output series for one already identified weather run.

The caller separately proves the origin and the requested model and conditions.
No row here can authorize a simulation or substitute a different output. Returned
digests use the native values, little-endian float64 in chronological order.
"""
from __future__ import annotations

from array import array
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import math
import sqlite3
import sys

import g58_check
from . import g59b_history as history


_NAMES = {'detail': 'Detailed', 'step': 'Timestep', 'hour': 'Hourly',
          'day': 'Daily', 'month': 'Monthly', 'period': 'RunPeriod'}
# Check known physical units even for a single-frequency source. Other explicit
# native variables still need an exact name, object, statistic and unit match
# against the caller's request; a registration is not a variable conversion.
_FACILITY_METERS = {'electricity:facility', 'naturalgas:facility', 'districtheatingwater:facility', 'districtcooling:facility'}
_NATIVE_AVG = {
    'zone predicted sensible load to setpoint heat transfer rate': 'W',
    'zone thermostat heating setpoint temperature': 'C',
    'zone thermostat cooling setpoint temperature': 'C',
    'surface outside face incident solar radiation rate per area': 'W/m2',
    'surface outside face solar radiation heat gain rate per area': 'W/m2',
}


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


@contextmanager
def _source(source, fingerprint):
    if isinstance(source, sqlite3.Connection):
        # The existing archive loader verifies a member before opening it and
        # supplies a read-only in-memory SQLite snapshot. Do not mutate its
        # row factory, authorizer, data, or lifetime.
        db = source
        _require(db.execute('PRAGMA query_only').fetchone()[0] == 1
                 and all(not x[2] for x in db.execute('PRAGMA database_list')),
                 '存档需要已核对的只读内存副本。')
        _require(hashlib.sha256(db.serialize()).hexdigest() == fingerprint,
                 '内存中的结果与登记的结果库指纹不符。')
        yield db, history._schema(db)
        return

    path = history._path(source)
    stamp = history._stamp(path)
    with path.open('rb') as f:
        _require(hashlib.file_digest(f, 'sha256').hexdigest() == fingerprint,
                 '结果库与登记指纹不符，请重新核对外部原件。')
    with history._open(path) as (db, schema, _):
        yield db, schema
    _require(history._stamp(path) == stamp, '核对期间结果库发生变化。')


def _timeline(db, schema, proof):
    eid, step = proof['environment'], proof['step_minutes']
    envs, _ = history._environments(db, history._simulations(db, schema))
    _require(type(eid) is int and eid in envs, '所选环境不是登记的正式天气期。')
    _require(type(step) is int and step == envs[eid]['step_minutes'], '原库求解步长与登记不符。')
    days, origin = history._calendar(db, schema, eid)
    cover = history._coverage(days, origin)
    _require(type(proof['days']) is int and proof['days'] == len(days)
             and ('year' not in proof or proof['year'] == days[0][0])
             and all(proof[k] in (cover[k], cover[k + '_date']) for k in ('start', 'end')),
             '原库正式期起止日期或天数与登记不符。')
    return days, cover.get('aggregate_warmup_null', False)


def _clocks(db, schema, eid, days, step, aggregate_null, detailed):
    """Map raw time keys to independent output clocks, never by row count."""
    months = history._month_groups(days)
    by_month = {last: (first, pos) for pos, (first, last) in enumerate(months)}
    clocks = {k: {} for k in (*_NAMES, 'day_meter')}
    sizes = dict(step=len(days)*1440//step, hour=len(days)*24, day=len(days),
                 month=len(months), period=1)
    spans = dict(step=step, hour=60, day=1440, month=[(b-a+1)*1440 for a,b in months],
                 period=len(days)*1440)
    detail_slots = []
    split = set()
    excluded = set()
    cols = history._columns(schema, 'Time', 'TimeIndex Year Month Day Hour Minute Interval '
                            'IntervalType SimulationDays Dst WarmupFlag')
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    for t in cursor.execute(f'SELECT {cols} FROM Time WHERE EnvironmentPeriodIndex=? ORDER BY TimeIndex', (eid,)):
        ti = history._id(t['TimeIndex'], '原时间编号')
        if t['WarmupFlag'] == 1:
            excluded.add(ti)
            continue
        typ = t['IntervalType']
        if not (t['WarmupFlag'] == 0 or
                (aggregate_null and t['WarmupFlag'] is None and typ in (3, 4))):
            continue
        grain = {-1: 'detail', 0: 'detail', 1: 'hour', 2: 'day', 3: 'month', 4: 'period'}.get(typ)
        n = t['SimulationDays']
        if (not grain or type(n) is not int or not 1 <= n <= len(days)
                or t['Dst'] not in (None, 0, 1)):
            continue
        b = n - 1
        if grain == 'month':
            if b not in by_month:
                continue
            a, pos = by_month[b]
        elif grain == 'period':
            if n != len(days):
                continue
            a, pos = 0, 0
        else:
            a = pos = b
        try:
            begin, finish, span = history._slot(t, grain, days, a, b, step, False)
        except ValueError:
            continue  # a series referencing this invalid slot cannot pass
        if grain == 'detail':
            start = b*1440 + begin
            parent = start // step
            if start + span > (parent+1)*step:
                continue
            if span == step:
                clocks['step'][ti] = parent
            elif detailed:
                split.add(parent)
            if detailed:
                detail_slots.append((ti, start, span))
        else:
            if grain == 'hour':
                pos = b*24 + begin//60
                # Some EnergyPlus daily meters share the day's final hourly
                # time key, even though their dictionary declares Daily.
                if finish == 1440:
                    clocks['day_meter'][ti] = b
            clocks[grain][ti] = pos
    clocks['day_meter'].update(clocks['day'])
    if detailed:
        elapsed = 0
        spans['detail'] = []
        for ti, start, span in detail_slots:
            if span == step and start//step in split:
                continue  # the parent step overlaps the HVAC substeps
            if start != elapsed:
                break
            clocks['detail'][ti] = len(spans['detail'])
            spans['detail'].append(span)
            elapsed += span
        if elapsed != len(days)*1440:
            clocks['detail'].clear()
            spans['detail'] = []
        sizes['detail'] = len(spans['detail'])
    return clocks, sizes, spans, excluded


def _definition(name):
    if name in _FACILITY_METERS:
        return ('J',), 'Sum', True
    if name in _NATIVE_AVG:
        return (_NATIVE_AVG[name],), 'Avg', False
    try:
        # Use the same unit and native statistic rules as ordinary results.
        # In particular, a blank Zone Air Humidity Ratio unit is preserved.
        _, stat, units = g58_check._spec({}, name)
    except ValueError:
        return None
    return units, stat, False


def _row(item, sizes):
    name = (item['name'] or '').strip().casefold()
    grain = item['grain']
    reason = item['reason']
    definition = _definition(name)
    if not reason:
        if definition and (item['unit'] not in definition[0]
                           or (item['stat'], item['is_meter']) != definition[1:]):
            reason = '指标的单位、统计方式或表计类型不符。'
        elif item['is_meter'] and item['stat'] != 'Sum':
            reason = '表计未登记为区间累计量。'
        elif not definition and not (item['unit'] or '').strip():
            reason = '原库未注明单位，不能确认与请求一致。'
        elif grain == 'detail' and not sizes.get('detail'):
            reason = '系统小步的原始时间轴有缺口或重叠，不能按固定求解步代替。'
    return dict(id=item['dictionary_id'], key=item['object'], name=item['name'],
                meter=item['is_meter'], unit=item['unit'], aggregation=item['stat'],
                frequency=_NAMES.get(grain), source_frequency=item['frequency'],
                count=0, expected=sizes.get(grain, 0), ok=not reason, reason=reason or '',
                value_sha256=None, summary=None, cross_checks=[])


def _reject(row, reason):
    if row['ok']:
        row.update(ok=False, reason=reason, summary=None)


def _read(db, eid, rows, items, clocks, excluded):
    # Scan ReportData once even on unindexed archives. Only allocate for values
    # actually present. A partial database with many empty series should not
    # require memory proportional to the theoretical full run.
    data = {}
    pending = defaultdict(dict)
    slots = {k: clocks.get('day_meter' if it['grain']=='day' and it['is_meter']
                           else it['grain'], {}) for k,it in items.items()}
    sql = ('SELECT r.ReportDataDictionaryIndex,r.TimeIndex,r.Value,r.ReportDataIndex '
           'FROM ReportData r LEFT JOIN Time t USING(TimeIndex) '
           'WHERE t.EnvironmentPeriodIndex=? OR t.TimeIndex IS NULL')
    for idx, tick, value, rid in db.execute(sql, (eid,)):
        if tick in excluded:
            continue
        _require(idx in rows, '正式期存在没有字典登记的读数。')
        row = rows[idx]
        row['count'] += 1
        if not row['ok']:
            continue
        pos = slots[idx].get(tick)
        if type(rid) is not int or rid <= 0 or type(tick) is not int:
            _reject(row, '原记录编号或时间编号无效。')
        elif pos is None:
            _reject(row, '原读数的时间、时长或保存频率与登记不符。')
        elif type(value) not in (int, float) or not math.isfinite(value):
            _reject(row, '存在空值或非有限读数，不能按零补齐。')
        else:
            if idx not in data:
                data[idx] = array('d')
            vec = data[idx]
            if pos < len(vec) or pos in pending[idx]:
                _reject(row, '同一指标在同一区间重复记录。')
            elif pos == len(vec):
                vec.append(value)
                while len(vec) in pending[idx]:
                    vec.append(pending[idx].pop(len(vec)))
            else:
                pending[idx][pos] = value
    for row in rows.values():
        if row['count'] != row['expected'] or pending[row['id']]:
            _reject(row, f"正式期需要 {row['expected']:,} 个读数，实存 {row['count']:,} 个。")
    return data


def _duration(widths, index):
    return widths if isinstance(widths, int) else widths[index]


def _reduce(values, widths, summed, start, end, minutes):
    if end - start == 1:
        return values[start]
    part = values[start:end]
    if summed:
        return math.fsum(part)
    if isinstance(widths, int):
        return math.fsum(v*widths for v in part)/minutes
    return math.fsum(v*w for v,w in zip(part, widths[start:end], strict=True))/minutes


def _compare(fine, coarse, data, spans, summed, unit, detailed):
    fv, cv = data[fine], data[coarse]
    fw, cw = spans
    audit = dict(fine=fine, coarse=coarse, unit=unit, count=0, max_abs_diff=0., ok=True, reason='')
    if detailed and not summed and len(set(fw)) > 1:
        # The SQLite clock rounds a 7.5-minute substep to 8 or 7 minutes.
        # These rounded timestamps cannot prove a duration-weighted mean.
        audit.update(ok=None, max_abs_diff=None, reason='系统小步只登记整数分钟，不能据此精确复算均值。')
        return audit
    first = 0
    for i, actual in enumerate(cv):
        minutes = _duration(cw, i)
        stop, left = first, minutes
        while left > 0 and stop < len(fv):
            left -= _duration(fw,stop)
            stop += 1
        _require(left == 0, '原始细分区间与汇总区间未对齐。')
        result = _reduce(fv, fw, summed, first, stop, minutes)
        error = abs(result-actual)
        _require(math.isfinite(error), '原始读数汇总超出可核对范围。')
        audit['max_abs_diff'] = max(audit['max_abs_diff'], error)
        audit['count'] += 1
        if not math.isclose(result, actual, rel_tol=1e-10, abs_tol=1e-8):
            audit.update(ok=False, reason=f'字典 #{fine} 的原始读数与 #{coarse} 的汇总不符。')
        first = stop
    _require(first == len(fv), '细分区间与汇总区间覆盖不同。')
    return audit


def _summarize(rows, items, data, spans, days):
    groups = defaultdict(list)
    minutes = len(days)*1440
    for idx, row in rows.items():
        if not row['ok']:
            continue
        grain = items[idx]['grain']
        vec = data[idx]
        buf = vec
        if sys.byteorder != 'little':
            buf = array('d',vec)
            buf.byteswap()
        row['value_sha256'] = hashlib.sha256(buf).hexdigest()
        summed = row['aggregation'] == 'Sum'
        try:
            value = _reduce(vec, spans[grain], summed, 0, len(vec), minutes)
            _require(math.isfinite(value), '汇总值超出可核对范围。')
        except (OverflowError, ValueError):
            _reject(row, '汇总值超出可核对范围。')
            continue
        row['summary'] = dict(count=len(vec), minutes=minutes, minimum=min(vec), maximum=max(vec),
                              value=value, unit=row['unit'], statistic='sum' if summed else 'mean')
        if grain == 'detail' and not summed:
            row['summary']['basis'] = '按原库登记的整数分钟加权，仅供核对系统小步。'
        groups[row['meter'],(row['key'] or '').strip().casefold(),row['name'].strip().casefold()].append(idx)
    for ids in groups.values():
        if len(ids) < 2:
            continue
        by_frequency = defaultdict(list)
        for i in ids:
            by_frequency[rows[i]['frequency']].append(i)
        for group in by_frequency.values():
            if len(group) > 1:
                for i in group:
                    _reject(rows[i], '同一对象与指标有重复的同频登记，无法唯一匹配。')
        ids = [i for i in ids if rows[i]['ok']]
        if len({(rows[i]['unit'],rows[i]['aggregation']) for i in ids}) > 1:
            for i in ids:
                _reject(rows[i], '同一对象与指标在各频率的单位或统计方式不一致。')
            continue
        ids.sort(key=lambda k: tuple(_NAMES).index(items[k]['grain']))
        for pos, fine in enumerate(ids):
            for coarse in ids[pos+1:]:
                widths = [spans[items[k]['grain']] for k in (fine,coarse)]
                a = rows[fine]
                audit = _compare(fine, coarse, data, widths, a['aggregation']=='Sum', a['unit'],
                                 items[fine]['grain']=='detail')
                for k in (fine,coarse):
                    rows[k]['cross_checks'].append(audit)
                    if audit['ok'] is False:
                        _reject(rows[k], audit['reason'])


def verify_series(sql_path, proof):
    """Return one audited row per SQL dictionary entry for this weather period."""
    try:
        with _source(sql_path, proof['sql_sha256']) as (db, schema):
            days, aggregate_null = _timeline(db, schema, proof)
            if not schema['ReportData_pk']:
                duplicate = db.execute('SELECT ReportDataIndex FROM ReportData '
                                       'GROUP BY ReportDataIndex HAVING count(*)>1 LIMIT 1')
                _require(duplicate.fetchone() is None, '原始读数编号不唯一。')
            items = history._dictionary(db,schema)
            _require(items, '原库没有输出字典。')
            eid = proof['environment']
            clocks, sizes, spans, excluded = _clocks(
                db, schema, eid, days, proof['step_minutes'], aggregate_null,
                any(it['grain']=='detail' for it in items.values()))
            rows = {k:_row(it,sizes) for k,it in sorted(items.items())}
            data = _read(db, eid, rows, items, clocks, excluded)
            _summarize(rows, items, data, spans, days)
            return list(rows.values())
    except (KeyError, TypeError, sqlite3.Error, OSError, OverflowError, UnicodeError) as exc:
        raise ValueError('原库或来源登记不完整，无法核对正式期输出。') from exc
