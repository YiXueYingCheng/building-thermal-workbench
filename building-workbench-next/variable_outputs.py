"""Execution contract for small, calibrated non-meter observations.

The SQL directory is local to the completed run. The expected layout is a
multiset of typed objects, never a list of IDs obtained from a different SQL.
"""
from calendar import monthrange
from collections import defaultdict
from hashlib import sha256
from math import ceil, isfinite
from pathlib import Path
import platform
import sqlite3
from contextlib import closing
import struct

import output_storage
import resources
from foundation import loads
from output_tiers import grid, _clock, MAX_DICTIONARY, digest, require

FREQ = 'Zone Timestep'
MIB = 2**20
MAX_DAYS = 7
MAX_STEPS = 4320
MONTH_STEP = 5
MONTH_TEMP_GIB = 3
MONTH_SECONDS = 600
MONTH_MEMORY_GIB = 1


def check_window(points, step, period=None):
    """Return the admitted window for the frozen run, never a chart selection."""
    require(type(points) is int and points > 0 and type(step) is int and step > 0
            and 60 % step == 0, '原时段或求解步长无效。')
    days = points * step // 1440
    if points * step <= MAX_DAYS * 1440 and points <= MAX_STEPS:
        return 'short'
    # grid() and all other workbench dates use the same non-leap calendar.
    if (step == MONTH_STEP and isinstance(period, (tuple, list)) and len(period) == 4
            and all(type(v) is int for v in period) and 1 <= period[0] <= 12
            and period[0] == period[2] and period[1] == 1
            and period[3] == monthrange(2025, period[0])[1]
            and points * step == period[3] * 1440):
        return 'month'
    raise ValueError(f'原算例共 {days} 天、{points:,} 步。全变量短例最多 {MAX_DAYS} 天、{MAX_STEPS:,} 步。'
                     f'按 {step} 分钟步长最多 {min(MAX_DAYS, MAX_STEPS * step // 1440)} 天。'
                     '整月仅支持 5 分钟步长、同月 1 日至月末，不能截取或跨月。')


def device():
    return digest([platform.node(), platform.machine(), platform.processor()])


# Each accepted source can be verified without inventing an output interval.
SOURCE_CONTRACTS = ('monthly_period_v1', 'envelope_probes_v1', 'timeseries_timestep_v1')


def scope(model, case):
    _, step, points = grid(case, model)
    check_window(points, step, case['period'])
    require(0 < len(model.get('Zone', {})) <= 8
            and len(model.get('BuildingSurface:Detailed', {})) <= 60
            and len(model.get('FenestrationSurface:Detailed', {})) <= 60,
            '全变量试验限 8 个热区以内，建筑面和窗面各至多 60 面。请另选短例。')
    require(not any(k.casefold().startswith('output:meter') for k in model), '全变量试验不含表计，不会删除原表计。')
    require(case.get('output_contract', 'monthly_period_v1') in SOURCE_CONTRACTS
            and not case.get('validation_trace'), '此原输出格式尚未核对全变量兼容性，请使用原档。')
    return points


def _dense_start(db):
    """Return the first key only for an ordinary INTEGER PRIMARY KEY table.

    A strictly increasing integer key sequence with N elements and width N-1
    has no holes. The caller checks the width after counting *every* row in
    the same read transaction. Never infer an ID from an EnergyPlus layout.
    """
    if not db.in_transaction:
        return None
    pk = [(r[1],r[2]) for r in db.execute('PRAGMA table_info(ReportData)') if r[5]]
    if pk != [('ReportDataIndex','INTEGER')] or any(
            r[3]=='pk' for r in db.execute('PRAGMA index_list(ReportData)')):
        return None
    first = db.execute('SELECT ReportDataIndex FROM ReportData ORDER BY ReportDataIndex LIMIT 1').fetchone()
    return first[0] if first and type(first[0]) is int else None


def _identical_series(db, fingerprints):
    """A shared name is insufficient. Keep every raw SQL ID as evidence.

    Compare all dictionary fields except the local ID and the complete
    (time slot, binary64) stream. Different row order fails closed.
    """
    if not fingerprints:
        return []
    groups = defaultdict(list)
    cursor = db.execute('SELECT * FROM ReportDataDictionary ORDER BY ReportDataDictionaryIndex')
    index = [d[0] for d in cursor.description].index('ReportDataDictionaryIndex')
    for row in cursor:
        code = row[index]
        if code in fingerprints:
            record = tuple(row)
            meta = record[:index]+record[index+1:]
            groups[meta, fingerprints[code].hexdigest()].append(code)
    return [dict(ids=ids, sha256=checksum) for (_,checksum),ids in groups.items() if len(ids)>1]


def distinct_series(rows, report, field='sql_id'):
    """Use the result's own verified equivalences, never IDs from another run."""
    groups = (report or {}).get('identical_series')
    if not groups:
        return rows
    by_id = {r[field]: r for r in rows}
    merged, skip = {}, set()
    for item in groups:
        ids = item['ids']
        require(isinstance(item.get('sha256'),str) and len(item['sha256'])==64,
                '等值记录缺少逐值核验指纹。')
        require(len(ids)>1 and all(type(i) is int and i in by_id for i in ids)
                and sorted(set(ids))==ids and not (set(ids) & (skip | merged.keys())),
                '等值记录的编号与原库不一致。')
        fields = {k:v for k,v in by_id[ids[0]].items() if k!=field}
        require(all({k:v for k,v in by_id[i].items() if k!=field}==fields for i in ids[1:]),
                '等值记录的物理量或对象不一致。')
        merged[ids[0]] = ids
        skip.update(ids[1:])
    return [dict(r, source_sql_ids=merged[r[field]]) if r[field] in merged else r
            for r in rows if r[field] not in skip]


def inspect_sql(db, env, case, *, original=None, expected=None, progress=None, row_keys=None, model=None):
    """One scan. Preserve duplicate labels, check each series against exact time slots.

    original=None builds a baseline. Otherwise verify the retained quantities
    independently of local SQL IDs or row order. Include all monthly and
    period values, not just the two building totals.
    """
    version = list(db.execute('SELECT EnergyPlusVersion FROM Simulations'))
    require(len(version)==1 and version[0][0], '缺少唯一的引擎版本。')
    version = version[0][0].split(', YMD=')[0]
    rows = list(db.execute("""SELECT ReportDataDictionaryIndex,IsMeter,ReportingFrequency,Name,
            KeyValue,Units,Type,TimestepType,ScheduleName FROM ReportDataDictionary
            ORDER BY ReportDataDictionaryIndex LIMIT ?""", (MAX_DICTIONARY+1,)))
    require(0 < len(rows) <= MAX_DICTIONARY, '实际输出目录为空或超过 20000 项。')
    columns, step, labels = {}, {}, defaultdict(list)
    for code, meter, freq, name, key, unit, stat, kind, schedule in rows:
        require(type(code) is int and code not in columns and meter == 0 and not schedule and
                freq in (FREQ,'Monthly','Run Period') and stat in ('Avg','Sum') and name,
                '全变量记录包含未登记的频率、表计、作息或无效编号。')
        label = (freq,name,key or '',unit,stat,kind)
        columns[code] = label
        labels[label].append(code)
        if freq == FREQ:
            step[code] = label
    points = grid(case)[2]
    check_window(points, case['step_minutes'], case['period'])
    if step:
        _clock(db,env,case)
    require(step or original is None, '缺少全变量逐步记录。')
    layout = digest(sorted(columns.values()))
    if expected is not None:
        require(layout == expected['layout'] and version == expected['version'],
                '全变量的引擎、对象、统计方式、单位或重复项与同条件字典不符。')
    retained = list(step.values()) if original is None else [tuple(x) for x in original['step']]
    if case.get('output_contract')=='timeseries_timestep_v1':
        from output_resolution import check_timestep_sources
        check_timestep_sources(columns.values(), retained, model)
    require(all(len(labels.get(k, []))==1 for k in retained),
            '原逐步输出缺失或同名，无法确认原读数。')
    keep = {labels[k][0] for k in retained} | (columns.keys()-step.keys())
    require(all(len(labels[columns[i]])==1 for i in keep), '原有输出有重复定义，不能合并。')
    # This additional evidence is scoped to newly appended outputs. A
    # collision with any frozen quantity was already rejected above.
    fingerprints = {}
    if original is not None and case.get('output_contract')=='timeseries_timestep_v1':
        fingerprints = {i:sha256() for codes in labels.values() if len(codes)>1 for i in codes}
    slots, times, warmup = defaultdict(list), {}, set()
    for tid, e, typ, day, month, date, hour, minute, interval, warm in db.execute("""
            SELECT TimeIndex,EnvironmentPeriodIndex,IntervalType,SimulationDays,Month,Day,
                   Hour,Minute,Interval,WarmupFlag FROM Time ORDER BY SimulationDays,Hour,Minute,TimeIndex"""):
        if warm:
            warmup.add(tid)
            continue
        freq = {-1:FREQ,3:'Monthly',4:'Run Period'}.get(typ)
        require(freq and e==env and tid not in times, '存在非预期时段或计算环境。')
        times[tid] = (freq, len(slots[freq]))
        slots[freq].append((day,month,date,hour,minute,interval))
    require(len(slots['Run Period'])==1 and 1<=len(slots['Monthly'])<=2 and
            (not step or len(slots[FREQ])==points), '正式记录日历不完整。')
    seen = {i:bytearray(len(slots[label[0]])) for i,label in columns.items()}
    saved = {i:bytearray(len(seen[i])*8) for i in keep}
    total = 0
    count = sum(map(len,seen.values()))
    if progress:
        progress('readings',0,count)
    start = None
    if row_keys is not None:
        row_keys.clear()
        # Only retain a bounded number of row keys. Unusual schemas, warmup
        # rows and larger selections keep the independent original queries.
        # For large retained sets we need indexed lookups for summaries only.
        summary_only = sum(len(seen[i]) for i in keep)>200000
        if not warmup and (not summary_only or case.get('output_contract')=='timeseries_timestep_v1'):
            start = _dense_start(db)
    narrow = defaultdict(list)
    scan = 'SELECT ReportDataDictionaryIndex,TimeIndex,Value FROM ReportData'
    if start is not None:
        scan += ' ORDER BY ReportDataIndex'
    cursor = db.cursor()
    cursor.row_factory = None
    tick = 262144 if progress else -1
    for code, tid, val in cursor.execute(scan):
        if tid in warmup:
            continue
        if code not in columns or tid not in times:
            raise ValueError('实际数据有未登记的时间或变量编号。')
        freq, pos = times[tid]
        if (freq!=columns[code][0] or seen[code][pos] or type(val) not in (float,int)
                or not isfinite(val) or abs(val)>1e300):
            raise ValueError(f'全变量 SQL 编号 {code} 存在错期、重复或无效值。')
        seen[code][pos] = 1
        total += 1
        if total==tick:
            progress('readings',total,count)
            tick += 262144
        if code in fingerprints:
            fingerprints[code].update(struct.pack('<Id',pos,val))
        if code in saved:
            struct.pack_into('<d',saved[code],8*pos,val)
            if start is not None and (code not in step or not summary_only):
                narrow[code if code in step else 'summary'].append(start+total-1)
    for code, flags in seen.items():
        require(0 not in flags, f'全变量 SQL 编号 {code} 缺少正式期读数。')
    data = sorted((columns[i],sha256(v).hexdigest()) for i,v in saved.items())
    prior = dict(step=sorted(map(list,retained)), readings=sum(len(seen[i]) for i in keep),
                 sha256=digest([data,{columns[i][0]:slots[columns[i][0]] for i in keep}]))
    if original is not None:
        require(prior == original,'原有观测或汇总值与同条件原结果不一致，请复核。')
    if start is not None:
        last = db.execute('SELECT ReportDataIndex FROM ReportData ORDER BY ReportDataIndex DESC LIMIT 1').fetchone()
        if last and type(last[0]) is int and last[0]-start+1==total:
            row_keys.update(narrow)
    if progress:
        progress('readings',total,count)
    detail = {}
    if fingerprints:
        same = _identical_series(db, fingerprints)
        if same:
            count = len(step) - sum(len(group['ids'])-1 for group in same)
            detail.update(identical_series=same, distinct_series=count, distinct_readings=count*points)
    if model is not None and case.get('output_contract')=='timeseries_timestep_v1':
        from output_resolution import verify_retained
        detail['time_detail'] = verify_retained(case, model, columns, saved, slots)
    return dict(**detail,layout=layout,version=version,series=len(step),readings=len(step)*points,
                total_rows=total,original=prior,points=points,
                duplicates=[dict(name=k[1],key=k[2],sql_ids=v) for k,v in labels.items() if len(v)>1],
                series_index=[dict(sql_id=i,frequency=f,name=n,key=k,unit=u,statistic=s,timestep=t)
                              for i,(f,n,k,u,s,t) in step.items()])


def verify(db, env, case, model, *, progress=None, row_keys=None):
    profile = case['variable_profile']
    scope(model,case)
    require(digest(model)==profile['model'], '实际模型与全变量请求不一致。')
    actual = inspect_sql(db,env,case,original=profile['original'],expected=profile,
                         progress=progress,row_keys=row_keys,model=model)
    require(actual['series']==profile['estimate']['total_series'] and
            actual['readings']==profile['estimate']['total_readings'], '实际落盘数量与核准范围不符。')
    return actual


def allowance(sample, points=None):
    for field in ('sql_bytes','run_bytes','peak_run_bytes'):
        require(type(sample.get(field)) is int and sample[field]>0, '缺少有效的实测磁盘依据。')
    require(sample['peak_run_bytes']>=sample['run_bytes']>=sample['sql_bytes'], '磁盘实测依据不一致。')
    for field in ('peak_gib','peak_commit_gib','elapsed_seconds'):
        v = sample.get(field)
        require(type(v) in (int,float) and isfinite(v) and v>0, '缺少有效的实测内存或耗时依据。')
    # Extra headroom on top of the user's reserves. Includes the SQL side index.
    monthly = points is not None and points > MAX_STEPS
    return dict(target_bytes=max(MONTH_TEMP_GIB*2**30 if monthly else 160*MIB,
                                 2*sample['peak_run_bytes']+32*MIB),
                workspace_bytes=80*MIB,
                memory_gib=max(MONTH_MEMORY_GIB if monthly else .75,
                               2*max(sample['peak_gib'],sample['peak_commit_gib'])+.125))


def profile_allowance(profile):
    return allowance(profile['sample'], profile.get('estimate', {}).get('points_per_series'))


def month_limits(profile):
    """Runtime protection for a new monthly job after its own local trial."""
    if not profile or profile.get('estimate',{}).get('points_per_series',0) <= MAX_STEPS:
        return None
    reserve = profile_allowance(profile)
    return dict(seconds=max(MONTH_SECONDS,ceil(2*profile['sample']['elapsed_seconds'])),
                memory_gib=reserve['memory_gib'], target_bytes=reserve['target_bytes'])


def check_running(limits, seconds, peak, size, machine, target_free, policy):
    """Check only this attempt. A completed result is never modified here."""
    require(seconds<=limits['seconds'], '整月全量记录超过引擎时限。')
    require(peak<=limits['memory_gib'], '整月全量记录超过本次进程内存限额。')
    require(size<=limits['target_bytes'], '整月全量记录超过本次运行目录限额。')
    require(min(machine['available_gib'],machine['commit_available_gib'])>=policy['reserve_gib'],
            '整月全量记录期间，内存低于预留。')
    require(min(machine['disk_free_gib'],target_free)>=policy['disk_reserve_gib'],
            '整月全量记录期间，工作区或结果盘空间低于预留。')


def validate(case,model):
    points = scope(model,case)
    profile = case['variable_profile']
    estimate = profile['estimate']
    require(profile.get('schema')==2 and profile['device']==device() and digest(model)==profile['model'] and
            profile['allowance']==allowance(profile['sample'], points) and
            points==estimate['points_per_series'] and 0<estimate['total_series']<=MAX_DICTIONARY and
            estimate['total_readings']==estimate['total_series']*points,
            '全变量的设备、冻结模型、预算或字典已变化，请重新核对。')


def preflight(root, profile, *, destination=None, policy=None, machine=None):
    reserve = profile_allowance(profile)
    require(profile.get('schema')==2 and profile['device']==device() and profile['allowance']==reserve, '全变量试验的设备或开销依据失效。')
    if policy is None:
        dbpath = Path(root)/'data/execution/queue.sqlite'
        with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
            row = db.execute("SELECT value FROM settings WHERE key='resources'").fetchone()
        policy = resources.settings(loads(row[0]) if row else None)
    machine = machine or resources.snapshot(root)
    cap = output_storage.start_capacity(root,destination or output_storage.capture(root=root),policy,allowance=reserve)
    need = policy['reserve_gib']+reserve['memory_gib']
    reason = None
    if not cap['fits']:
        reason = cap['reason']
    elif not all(type(machine.get(k)) in (int,float) and isfinite(machine[k]) and machine[k]>=need
                 for k in ('available_gib','commit_available_gib')):
        reason = f'全变量试验要求可用和可提交内存均达到 {need:.2f} GiB，请稍后再核对。'
    return dict(allowed=reason is None,reason=reason,required_disk_bytes=cap['target_required_bytes'],
                required_workspace_bytes=cap['workspace_required_bytes'],required_memory_gib=need,
                available_gib=machine.get('available_gib'),commit_available_gib=machine.get('commit_available_gib'),
                capacity=cap,allowance=reserve,month_limits=month_limits(profile))
