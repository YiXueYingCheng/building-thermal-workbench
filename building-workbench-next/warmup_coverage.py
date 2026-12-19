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


def engine_counts(folder, environment, checks):
    """Use a finished weather environment only. Never use the configured maximum."""
    counts = {r.get('days') for r in checks or () if r.get('environment_kind')=='RunPeriod'
              and r.get('environment','').casefold()==environment and type(r.get('days')) is int}
    log = owned(folder/'engine.log', folder)
    if log.is_file():
        last = None
        with log.open('rb') as f:
            for line in f:
                line = line.strip()
                if line == b'Initializing New Environment Parameters':
                    last = None
                if match := re.fullmatch(rb'Warming up \{([1-9]\d*)\}',line):
                    last = int(match[1])
                if last and line.startswith(b'Starting Simulation at '):
                    name = line.partition(b' for ')[2].decode('utf8',errors='replace')
                    if name.casefold()==environment:
                        counts.add(last)
                    last = None
    sql = owned(folder/'run/eplusout.sql',folder)
    if sql.is_file():
        try:
            with closing(sqlite3.connect(sql.as_uri()+'?mode=ro',uri=True,timeout=0)) as db:
                records = db.execute("SELECT Value FROM TabularDataWithStrings "
                                     "WHERE TableName='Environment:WarmupDays' LIMIT 2").fetchall()
                if len(records)==1 and re.fullmatch(r'[1-9]\d*', str(records[0][0]).strip()):
                    counts.add(int(records[0][0]))
        except sqlite3.Error:
            # The optional SQL table may be absent or the running engine may hold a lock.
            pass
    return counts


def coverage(folder, settings, checks, ended, complete, reason, finished):
    counts = engine_counts(folder, settings.get('environment','').casefold(), checks)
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
