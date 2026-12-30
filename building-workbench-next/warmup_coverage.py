"""Check the observer's day sequence independently of EnergyPlus convergence."""
from collections import deque
from contextlib import closing
import json
import math
import re
import sqlite3

from foundation import owned


def history(path, window):
    """Keep only the chart window, but count and check the entire stream."""
    rows = deque(maxlen=window)
    env = steps = room_keys = end = None
    count = complete = 0
    has_slots = True
    reason = ''
    if path.is_file():
        with path.open('rb') as stream:
            for line in stream:
                if not line.endswith(b'\n'):
                    # The live writer may still be appending a record.
                    if end is not None:
                        reason = '结束标记后还有未完成的记录。'
                    break
                row = json.loads(line)
                if not isinstance(row, dict) or end is not None:
                    raise ValueError('预热记录格式或顺序不符')
                if 'ended' in row:
                    end = row
                    if type(row['ended']) is not int or row['ended'] != env:
                        raise ValueError('预热环境不一致')
                    if ('days_seen' in row or 'complete_days' in row) and (
                            type(row.get('days_seen')) is not int or type(row.get('complete_days')) is not int or
                            row['days_seen'] != count or row['complete_days'] != complete):
                        reason = reason or '结束标记的天数与逐日记录不符。'
                    if 'days_seen' in row and not has_slots:
                        reason = reason or '逐日记录缺少热区步数。'
                    continue
                if not all(type(row.get(k)) is int and row[k] > 0 for k in ('env','day','steps')):
                    raise ValueError('无效的预热日或步长')
                if env is None:
                    env, steps = row['env'], row['steps']
                if (row['env'], row['steps']) != (env, steps):
                    raise ValueError('预热环境或步长变化')
                count += 1
                if row['day'] != count:
                    reason = reason or '预热日序号有缺失或重复。'
                rooms = row.get('rooms')
                has_slots = has_slots and 'slots' in row
                slots = row.get('slots', 24 * steps)
                if ('missing_slot' in row or type(slots) is not int or slots != 24 * steps
                        or not isinstance(rooms,dict) or not rooms):
                    reason = reason or f'第 {row["day"]} 天缺少完整热区步。'
                    continue
                if room_keys is None:
                    room_keys = set(rooms)
                size = {3:7, 2:4}.get(row.get('schema'), 2)
                if rooms.keys()!=room_keys or any(
                        not isinstance(values, list) or len(values)<size or
                        any(type(v) not in (float,int) or not math.isfinite(v) for v in values[:size]) or
                        values[0]>values[1] or (size>=4 and min(values[2:4])<0)
                        for values in rooms.values()):
                    reason = reason or f'第 {row["day"]} 天的房间或指标不完整。'
                    continue
                complete += 1
                if rows and row['day'] != rows[-1]['day'] + 1:
                    # Plot only a continuous stretch. A trailing partial day
                    # must not erase all the valid days preceding it.
                    rows.clear()
                rows.append(row)
    return list(rows), end is not None, complete, reason


def _days(value):
    if not re.fullmatch(r'[1-9]\d*', str(value).strip()):
        raise ValueError('引擎记录中的预热天数无效。')
    return int(value)


def _sql_days(db, environment, observed_env=None):
    """Select the weather run by its type and name before reading its row."""
    tables = {r[0].casefold() for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    weather = None
    if 'environmentperiods' in tables:
        rows = db.execute('SELECT EnvironmentPeriodIndex, EnvironmentName '
                          'FROM EnvironmentPeriods WHERE EnvironmentType=3').fetchall()
        if not rows:
            if observed_env is not None and db.execute(
                    'SELECT 1 FROM EnvironmentPeriods WHERE EnvironmentPeriodIndex=?',
                    (observed_env,)).fetchone():
                raise ValueError('逐日记录的环境编号属于设计日，不能用作正式天气时段。')
            return None  # The weather run may not yet have started.
        if (len(rows) != 1 or not isinstance(rows[0][1], str)
                or rows[0][1].strip().casefold() != environment):
            raise ValueError('结果库的正式天气时段与冻结算例不一致。')
        weather = rows[0][0]
        if observed_env is not None and weather != observed_env:
            raise ValueError('逐日记录的环境编号与正式天气时段不一致。')
    if 'tabulardatawithstrings' not in tables:
        return None
    fields = {r[1].casefold() for r in db.execute('PRAGMA table_info(TabularDataWithStrings)')}
    if 'rowname' not in fields or weather is None:
        # Older attachments may only contain a single summary value. Never
        # infer which of several environments it belongs to.
        if weather not in (None, 1) or observed_env not in (None, 1):
            return None
        values = db.execute("SELECT Value FROM TabularDataWithStrings "
                            "WHERE TableName='Environment:WarmupDays' LIMIT 2").fetchall()
        return _days(values[0][0]) if len(values) == 1 else None
    # InitializationSummary numbers the environment and warmup tables in
    # parallel. Match the environment row as well, not merely the last count.
    if 'columnname' in fields:
        labels = db.execute("SELECT RowName,ColumnName,Value FROM TabularDataWithStrings "
                            "WHERE TableName='Environment' "
                            "AND ColumnName IN ('Environment Name','Environment Type')").fetchall()
        if labels:
            names = {k for k, field, v in labels if field == 'Environment Name'
                     and isinstance(v, str) and v.strip().casefold() == environment}
            matches = [k for k, field, v in labels if field == 'Environment Type'
                       and isinstance(v, str) and v.strip().casefold() == 'weatherfilerunperiod' and k in names]
            if len(matches) != 1 or str(matches[0]).strip() != str(weather):
                raise ValueError('结果库的预热汇总未能对应正式天气时段。')
    values = db.execute("SELECT Value FROM TabularDataWithStrings "
                        "WHERE TableName='Environment:WarmupDays' AND trim(RowName)=? LIMIT 2",
                        (str(weather),)).fetchall()
    if len(values) > 1:
        raise ValueError('正式天气时段有重复的预热天数记录。')
    return _days(values[0][0]) if values else None


def _eio_days(lines, environment):
    active = found = False
    days = None
    for line in lines:
        fields = line.strip().split(',', 3)
        if fields[0] == 'Environment':
            active = (len(fields) >= 3 and fields[1].strip().casefold() == environment
                      and fields[2].strip().casefold() == 'weatherfilerunperiod')
            if active and found:
                raise ValueError('引擎初始化记录有重复的正式天气时段。')
            found = found or active
        elif active and fields[0] == 'Environment:WarmupDays' and len(fields) == 2:
            if days is not None:
                raise ValueError('正式天气时段有重复的预热天数记录。')
            days = _days(fields[1])
    return days


def _log_days(lines, environment, observed_env):
    last = None
    dated, legacy = [], []
    for line in lines:
        line = line.strip()
        if line == b'Initializing New Environment Parameters':
            last = None
        if match := re.fullmatch(rb'Warming up \{([1-9]\d*)\}', line):
            last = int(match[1])
        if last and line.startswith(b'Starting Simulation at '):
            stamp, _, name = line.partition(b' for ')
            if name.decode('utf8', errors='replace').strip().casefold() == environment:
                # Design days use MM/DD, the weather run uses MM/DD/YYYY.
                # Some older single-environment logs can omit the year.
                (dated if re.search(rb'/\d{4}$', stamp) else legacy).append(last)
            last = None
    if dated:
        return dated
    return legacy if observed_env in (None, 1) and len(legacy) == 1 else []


def engine_counts(folder, environment, checks, *, observed_env=None):
    """Use a finished weather environment only. Never use the configured maximum."""
    environment = environment.strip().casefold()
    counts = {r.get('days') for r in checks or () if r.get('environment_kind')=='RunPeriod'
              and r.get('environment','').strip().casefold()==environment and type(r.get('days')) is int}
    log = owned(folder/'engine.log', folder)
    if log.is_file():
        with log.open('rb') as f:
            counts.update(_log_days(f, environment, observed_env))
    eio = owned(folder/'run/eplusout.eio', folder)
    if eio.is_file():
        with eio.open('r', encoding='utf-8-sig', errors='replace') as f:
            days = _eio_days(f, environment)
        if days is not None:
            counts.add(days)
    sql = owned(folder/'run/eplusout.sql',folder)
    if sql.is_file():
        try:
            with closing(sqlite3.connect(sql.as_uri()+'?mode=ro',uri=True,timeout=0)) as db:
                days = _sql_days(db, environment, observed_env)
                if days is not None:
                    counts.add(days)
        except sqlite3.Error:
            # The optional SQL table may be absent or the running engine may hold a lock.
            pass
    return counts


def coverage(folder, settings, checks, ended, complete, reason, finished, *, observed_env=None):
    try:
        counts = engine_counts(folder, settings.get('environment',''), checks, observed_env=observed_env)
    except ValueError as exc:
        return dict(state='incomplete', engine_days=None, observed_days=complete,
                    reason=str(exc), unbound=True)
    expected = next(iter(counts)) if len(counts)==1 else None
    if len(counts)>1:
        reason = '引擎记录中的预热天数不一致。'
    elif expected is not None and expected != complete:
        reason = reason or '逐日记录与引擎天数不符。'
    elif (expected or finished) and not ended:
        reason = reason or '缺少观察程序的结束标记。'
    elif ended and complete < settings.get('minimum_days',1):
        reason = reason or '已记录天数少于模型的最低预热天数。'
    state = ('incomplete' if reason else 'complete' if expected and ended else
             'unconfirmed' if ended else 'recording')
    return dict(state=state, engine_days=expected, observed_days=complete, reason=reason)
