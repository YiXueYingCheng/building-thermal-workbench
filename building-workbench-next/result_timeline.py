"""On-demand output inventory and bounded daily loads. No solver or source writes.

Daily building totals cover the saved period. Single-system queries support up to 31 days.
"""
from contextlib import contextmanager, closing
from pathlib import Path
from itertools import groupby
import datetime as dt
import calendar
import hashlib, json, math, re, sqlite3, time
from urllib.parse import urlencode
from foundation import digest, now
from schedule_sharing import display_dictionary
from execution_results import HEAT, COOL
import daily_load_derivation as derived
from result_availability import jobs, check_file, path_checked, stamp
from review_evidence import reviewed
from review_annotations import summary as review_summary

MAX_DAYS = 31
MAX_DICTIONARY = 20000
FREQUENCIES = {-1:'区域步', 0:'HVAC 系统步', 1:'逐小时', 2:'逐日', 3:'月度', 4:'整个计算时段'}


def require(ok, message):
    if not ok: raise ValueError(message)


def model_binding(root, raw):
    """Only trust the model that was registered with this result."""
    paths = [k for k in raw['artifacts'] if Path(k).name.lower() == 'model.epjson']
    if len(paths) == 1:
        try:
            path = path_checked(root, paths[0])
            return path, stamp(path), raw['artifacts'][paths[0]]
        except (OSError, ValueError):
            pass
    return None, None, None


def label_dictionary(root, raw, rows, *, history=None):
    from result_vocabulary import describe
    path, before, checksum = model_binding(root, raw)
    model = {}
    if path and before[0] <= 64 * 1024**2:
        try:
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() == checksum and stamp(path) == before:
                model = json.loads(data)
        except (OSError, ValueError):
            pass
    if not isinstance(model, dict):
        model = {}
    request = [dict(id=r['ReportDataDictionaryIndex'], object=r['KeyValue'], name=r['Name'],
                    stat=r['Type'], unit=r['Units']) for r in rows]
    labels = describe(model, request)
    require(len(labels) == len(rows), '中文指标与原清单条数不一致。')
    for row, label in zip(rows, labels):
        row['display'] = label
    if history is not None:
        import layer_history
        history['layer_history'] = layer_history.verified(root,checksum,model) if model else layer_history.unknown(None)
    return checksum if model else None


def registered_source(root, batch, index, deadline):
    require(type(index) is int and index >= 0, '算例序号无效。')
    job=next((j for j in jobs(root,batch) if j['idx']==index),None)
    require(job is not None and job.get('result'), '此算例尚无已登记结果。')
    summary,sw=check_file(root,job['result'],job.get('result_sha256'),deadline)
    require(summary['status']=='verified', '汇总未通过核对：'+summary.get('reason',''))
    require(summary['bytes']<=8*1024**2, '汇总超过本次读取范围。')
    raw=json.loads(sw[0].read_text('utf8'))
    review_info=reviewed(raw,root)
    require(raw.get('identity')==job['identity'], '结果身份与任务登记不一致。')
    require((job['status'] in ('passed','reused') and raw.get('status')=='passed') or
            (job['status']=='review' and raw.get('status')=='review'), '结果接受状态需要核对。')
    artifacts=raw.get('artifacts',{})
    require(isinstance(artifacts,dict), '原始资料清单无效。')
    paths=[p for p in artifacts if Path(p).name.lower()=='eplusout.sql']
    require(len(paths)==1, '结果未登记唯一的 SQL 明细；不能从汇总还原逐日或逐时数据。')
    p=path_checked(root,paths[0])
    ensure_closed_sql(p)
    try:
        sql_stamp=stamp(p)
    except OSError as exc:
        raise ValueError('原始 SQL 明细不可用（缺失、已清理或未通过核对）。汇总不能还原明细。') from exc
    token=digest([str(p),sql_stamp,p.stat().st_ctime_ns,str(sw[0]),sw[1],job,review_info,model_binding(root,raw)[1]])
    return job,raw,review_info,sw,p,artifacts[paths[0]],sql_stamp,token


def ensure_closed_sql(p):
    require(not any(Path(str(p)+s).exists() for s in ('-wal','-journal')), '原始结果存在写入日志，暂不读取明细。')


@contextmanager
def source(root, batch, index, budget=30, registered=None):
    """Verify the registered summary and its exact SQL; guard concurrent changes."""
    started=time.monotonic();deadline=started+budget
    job,raw,review_info,sw,p,checksum,expected,token=registered or registered_source(root,batch,index,deadline)
    sql,watch=check_file(root,p,checksum,deadline)
    require(sql['status']=='verified', '原始 SQL 明细不可用（缺失、已清理或未通过核对）。'+sql.get('reason','')+' 汇总不能还原明细。')
    require(watch[1]==expected,'读取期间结果资料发生变化，请重新读取。')
    ensure_closed_sql(p)
    verified=time.monotonic()
    with closing(sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        db.row_factory=sqlite3.Row
        if 'native_outputs' in raw:
            from native_weather import environment
            environment(db, saved=raw['native_outputs']['scope'])
        db.execute('PRAGMA query_only=ON')
        db.set_progress_handler(lambda: int(time.monotonic()>deadline),10000)
        db.execute('BEGIN')
        try:
            env=list(db.execute('SELECT EnvironmentPeriodIndex,EnvironmentType FROM EnvironmentPeriods'))
            require(len(env)==1 and env[0]['EnvironmentType']==3, '仅支持单一正式天气计算环境，不能混入设计日。')
            out=dict(batch=batch,index=index,identity=job['identity'],summary_sha256=job['result_sha256'],
                     sql_sha256=checksum,view_token=token,city=raw.get('city'),period=raw.get('period'),
                     step_minutes=raw.get('step_minutes'),registered_status=job['status'],checked_at=now(),
                     acceptance_note=(review_summary(review_info) or review_info['label']+'；'+review_info['display_scope']) if review_info else ('警告待复核' if job['status']=='review' else '原结果自动校验通过'),
                     review_info=review_info,
                     note='只读已登记输出；不改变接受结论，不提交计算。日期按原模拟日历，未换算为当前年份或浏览器时区。')
            yield db,raw,env[0]['EnvironmentPeriodIndex'],out
            ensure_closed_sql(p)
            require(all(stamp(path)==before for path,before in (sw,watch)), '读取期间结果资料发生变化，请重新读取。')
            require(next((j for j in jobs(root,batch) if j['idx']==index),None)==job, '读取期间任务登记变化，请重新读取。')
            out['timing']=dict(verification_seconds=round(verified-started,6),query_seconds=round(time.monotonic()-verified,6),
                               total_seconds=round(time.monotonic()-started,6))
        except sqlite3.Error as e:
            raise ValueError('结果数据库读取未完成；可能超出本次时间限制或结构不受支持。') from e


def dictionary(db, raw=None):
    rows=[dict(r) for r in db.execute('SELECT * FROM ReportDataDictionary ORDER BY ReportDataDictionaryIndex LIMIT ?', (MAX_DICTIONARY+1,))]
    require(len(rows)<=MAX_DICTIONARY, '输出清单超过 20,000 项，请使用原始 SQL 分批核查。')
    report = (raw or {}).get('variable_outputs')
    if report and report.get('identical_series'):
        from variable_outputs import distinct_series
        return distinct_series(rows, report, 'ReportDataDictionaryIndex')
    return rows


def saved_objects(db):
    """Names and adjacency come from the registered SQL, never from a naming convention."""
    columns = {name: {c[1] for c in db.execute('PRAGMA table_info('+name+')')}
               for name in ('Zones', 'Surfaces')}
    zones, surfaces = {}, []
    if {'ZoneIndex', 'ZoneName'} <= columns['Zones']:
        zones = {r[0]: r[1] for r in db.execute('SELECT ZoneIndex,ZoneName FROM Zones LIMIT 10001')}
    if {'SurfaceName', 'ClassName', 'ZoneIndex', 'ExtBoundCond'} <= columns['Surfaces']:
        for name, kind, zone, boundary in db.execute(
                'SELECT SurfaceName,ClassName,ZoneIndex,ExtBoundCond FROM Surfaces ORDER BY SurfaceName LIMIT 10001'):
            surfaces.append(dict(name=name, kind=kind, zone=zones.get(zone), outdoors=boundary == 0))
    return dict(zones=list(zones.values())[:10000], surfaces=surfaces[:10000],
                partial=len(surfaces) > 10000 or len(zones) > 10000)


def systems(rows):
    """Use exact output keys, never infer zone names from system name strings."""
    found={}
    for r in rows:
        if r['Name'] in (HEAT,COOL) and r['ReportingFrequency']=='Daily' and not r['IsMeter']:
            require(r['Units']=='J' and r['Type']=='Sum', '逐日冷热需求的单位或累加类型不符。')
            item=found.setdefault(r['KeyValue'],{})
            require(r['Name'] not in item, '同一系统的逐日输出项重复。')
            item[r['Name']]=r['ReportDataDictionaryIndex']
    return {k:v for k,v in found.items() if set(v)=={HEAT,COOL}}


def signal(name):
    if control_metric(name): return '材料控制状态'
    if name in (HEAT,COOL): return '显热需求'
    if name in ('Zone Mean Air Temperature','Zone Operative Temperature'): return '房间温度'
    if name=='Site Outdoor Air Drybulb Temperature': return '室外温度'
    if name.endswith((' State',' Face',' Factor')) or name=='Schedule Value': return '状态／作息原始输出'
    return '其他输出'


# Output names and binary conventions defined by the material adapters.
CONTROL_OUTPUTS = {
    'NX_SC_StackStateOutput': ('layer_state_c', 'Avg'),
    'NX_SC_StackChangedOutput': ('switches', 'Sum'),
    'NX_SC_StateOutput': ('compressed', 'Avg'),
    'NX_SC_FaceOutput': ('face_a', 'Avg'),
    'NX_FiveStorey_Flip_FaceOutput': ('face_a', 'Avg'),
    'NX_Fb_StateOutput': ('compressed', 'Avg'),
    'NX_Fb_ChangedOutput': ('switches', 'Sum'),
}


def control_metric(name):
    if name in CONTROL_OUTPUTS:
        return CONTROL_OUTPUTS[name][0]
    parts = name.split()
    if len(parts) == 3 and parts[0] == 'NX':
        return {'State': 'compressed', 'Face': 'face_a'}.get(parts[2])
    return None


def period_points(db, env, raw, variable, start, end):
    period = raw['period']
    origin = dt.date(2025, *period[:2])
    finish = dt.date(2025, *period[2:])
    first = origin + dt.timedelta(days=day_number(start, period)-1)
    last = origin + dt.timedelta(days=day_number(end, period)-1)
    annual = variable['ReportingFrequency'] == 'Run Period'
    ends = [finish] if annual else [
        min(finish, dt.date(2025, m, calendar.monthrange(2025, m)[1]))
        for m in range(first.month, last.month+1)]
    expected_start = origin if annual else max(origin, first.replace(day=1))
    require(ends and first == expected_start and last == ends[-1],
            '请选择完整的已保存统计时段。')
    rows = [dict(r) for r in db.execute('''SELECT t.TimeIndex,t.Year,t.Month,t.Day,t.Hour,t.Minute,t.Interval,
        t.SimulationDays,r.Value FROM ReportData r JOIN Time t USING(TimeIndex)
        WHERE r.ReportDataDictionaryIndex=? AND t.EnvironmentPeriodIndex=? AND t.IntervalType=?
        AND COALESCE(t.WarmupFlag,0)=0 AND t.SimulationDays BETWEEN ? AND ? ORDER BY t.SimulationDays LIMIT 13''',
        (variable['ReportDataDictionaryIndex'], env, 4 if annual else 3,
         (first-origin).days+1, (last-origin).days+1))]
    require(len(rows) == len(ends), '所选时段的统计值缺失或重复。')
    for row, stop in zip(rows, ends):
        require(row['SimulationDays'] == (stop-origin).days+1 and
                (annual or row['Month'] == stop.month) and isinstance(row['Value'], (int,float)) and
                math.isfinite(row['Value']), '统计时段或读数与登记不符。')
        begin = origin if annual else max(origin, stop.replace(day=1))
        row['label'] = f'{begin:%m-%d} 至 {stop:%m-%d}'
    return rows


def monthly_controls(db, env, raw, dictionary_rows):
    result = {}
    for name, (key, statistic) in CONTROL_OUTPUTS.items():
        matches = [r for r in dictionary_rows if r['Name'] == name and r['KeyValue'] == 'EMS'
                   and r['ReportingFrequency'] == 'Monthly' and not r['IsMeter']]
        if not matches:
            continue
        try:
            require(len(matches) == 1 and matches[0]['Type'] == statistic and not matches[0]['Units'],
                    '控制输出的单位、统计方式或登记数量不符。')
            period = raw['period']
            rows = period_points(db, env, raw, matches[0], '%02d-%02d' % tuple(period[:2]),
                                 '%02d-%02d' % tuple(period[2:]))
            values = {}
            for row in rows:
                value = row['Value']
                if key == 'switches':
                    require(value >= 0 and value == round(value), '切换次数不符合非负整数。')
                else:
                    require(0 <= value <= 1, '状态占比超出有效范围。')
                values[row['Month']] = value
            result[key] = {'months': values}
        except ValueError as exc:
            result[key] = {'error': str(exc)}
    return result


def registration_unchanged(root,batch,index,registered):
    job,_,_,summary_watch,sql,_,sql_stamp,_=registered
    ensure_closed_sql(sql)
    return (stamp(summary_watch[0])==summary_watch[1] and stamp(sql)==sql_stamp
            and next((j for j in jobs(root,batch) if j['idx']==index),None)==job)


def _building_source(raw, meta, rows, paired):
    """Choose the same read path in the inventory and the daily reader."""
    if derived.has_loads(rows, 'Daily'):
        return False, building_daily_issue(rows, raw, paired)
    declared = raw.get('output_contract') in ('timeseries_daily_v1', 'daily_sensible_reference_v1')
    detail = raw.get('time_detail')
    if declared or (isinstance(detail, dict) and detail.get('frequency') == 'Daily'):
        return False, '登记要求逐日冷热需求，但原生逐日记录缺失。请核对原件，未用逐步汇总替换。'
    if not derived.has_loads(rows, derived.STEP):
        return False, '缺少整栋逐日冷热需求或可汇总的逐步显热记录。月度合计不能拆成日值。'
    if not derived.eligible(raw, meta):
        return False, '仅可汇总自动核验通过且无复核附注的温控结果。'
    return True, ''


def inventory(root,batch,index,known=None):
    if known:
        registered=registered_source(root,batch,index,time.monotonic()+30)
        if known==registered[-1] and registration_unchanged(root,batch,index,registered):
            return dict(view_token=known,unchanged=True)
    with source(root,batch,index) as (db,raw,env,out):
        rows=display_dictionary(dictionary(db,raw),raw)
        out["model_sha256"] = label_dictionary(root, raw, rows, history=out)
        times=[dict(t) for t in db.execute('''SELECT IntervalType,MIN(Interval) AS min_minutes,MAX(Interval) AS max_minutes,
            COUNT(*) AS records,MIN(SimulationDays) AS first_day,MAX(SimulationDays) AS last_day
            FROM Time WHERE EnvironmentPeriodIndex=? AND (WarmupFlag=0 OR WarmupFlag IS NULL)
            GROUP BY IntervalType ORDER BY IntervalType''',(env,))]
        require(all(t['IntervalType'] in FREQUENCIES for t in times), '存在未知时间频率。')
        for t in times:t['label']=FREQUENCIES[t['IntervalType']]
        groups={}
        for r in rows:
            key=(signal(r['Name']),r['ReportingFrequency'])
            groups[key]=groups.get(key,0)+1
        coverage=[dict(signal=k[0],frequency=k[1],items=v) for k,v in sorted(groups.items())]
        detailed=any(t['IntervalType'] in (-1,0,1) for t in times)
        daily=systems(rows) if any(t['IntervalType']==2 for t in times) else {}
        if raw.get('variable_outputs'):
            report=raw['variable_outputs']
            visible = {k:report[k] for k in ('series','readings','points','index_sha256') if k in report}
            if report.get('identical_series'):
                visible.update(raw_series=report['series'], raw_readings=report['readings'],
                               series=report['distinct_series'], readings=report['distinct_readings'])
            out['variable_outputs']=visible
        out['monthly_loads'] = raw.get('monthly') or []
        out['stack_selections'] = raw.get('stack_response',{}).get('selections',[])
        out['monthly_controls'] = monthly_controls(db, env, raw, rows)
        candidate, issue = _building_source(raw, out, rows, daily)
        out.update(objects=saved_objects(db),frequencies=times,coverage=coverage,dictionary=rows,systems=sorted(daily),
                   building_daily_candidate=candidate,
                   # Candidate means a full-period check is still required. The lack of
                   # native Daily rows is not itself an error on this read path.
                   building_daily_issue=issue,
                   has_subdaily_time_records=detailed,max_days=MAX_DAYS,
                   hourly_note='发现小时／步级时间记录，可按原变量和对象读取有限日期范围；房间与表面位置不从对象名称自动推断。' if detailed else '本结果没有逐小时／逐步时间记录。求解步长不等于输出频率；月均室温和平均状态不能还原变化过程。',
                   state_note='状态／作息按原变量名称列出。平均状态值不代表瞬时状态，也不能据此推断精确切换时刻。')
    return out


def series(root,batch,index,variable,start,end):
    """Single-variable API retains its original response shape."""
    out = linked_series(root,batch,index,[variable],start,end)
    out.update(out.pop('series')[0])
    return out


def reading(root, batch, index, variable, start, end, sha, time=None):
    """Bound one shared answer to its original result. Return no raw trajectory or local paths."""
    require(re.fullmatch(r'batch_[a-f0-9]{32}', batch) and re.fullmatch(r'[0-9]{1,9}', index)
            and re.fullmatch(r'-?[1-9][0-9]{0,8}', variable) and re.fullmatch('[a-f0-9]{64}', sha)
            and all(re.fullmatch('[0-9]{2}-[0-9]{2}', d) for d in (start, end)), '读数地址中的来源或日期无效。')
    require(time is None or re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', time), '时刻应为 00:00 至 23:59。')
    case, code = int(index), int(variable)
    data = series(root, batch, case, code, start, end)
    require(data['summary_sha256'] == sha, '原结果标识已变，请重新核对来源。')
    require(data['registered_status'] in ('passed','reused') and not data['review_info'],
            '请先核对该结果的接受状态及适用范围。')
    v, rows = data['variable'], data['rows']
    require(not v['IsMeter'] and v['Type'] in ('Avg','Sum') and rows, '该项没有可直接使用的记录。')
    freq = v['ReportingFrequency']
    position = dict(panel='case', section='result', batch=batch, index=case, explorer=1,
                    sha=sha, variables=code, start=start, end=end)
    step = {'Zone Timestep': data['step_minutes'], 'Hourly': 60, 'Daily': 1440}.get(freq)
    if step is None:
        require(time is None and len(rows)==1 and freq in ('Monthly','Run Period'), '仅能读取一个已保存统计时段。')
        interval = rows[0]['label']
    else:
        require(start==end and len(rows)*step==1440, '单次读数须核对完整的一个模拟日。')
        interval = start+' 00:00–24:00'
        if time is not None:
            require(step<1440, '仅有逐日值，无法还原指定时刻。')
            hour, minute = map(int,time.split(':'))
            # SQL labels the end. An exact boundary belongs to the interval starting there.
            point = (hour*60+minute)//step
            position['point'] = point
            rows = [rows[point]]
            begin = point*step
            interval = f"{start} {begin//60:02d}:{begin%60:02d}–{rows[0]['label'][-5:]}"
        elif step<1440:
            position['bin'] = 'day'
    value = math.fsum(r['Value'] for r in rows)
    if v['Type']=='Avg':
        value /= len(rows)
    result = {k:data[k] for k in ('batch','index','city','period','step_minutes','registered_status',
                                  'acceptance_note','summary_sha256','sql_sha256')}
    result.update(object=v['KeyValue'], variable=code, name=v['Name'], unit=v['Units'],
                  frequency=freq, saved_minutes=step, interval=interval, samples=len(rows),
                  statistic=v['Type'], value=value, first_time_index=rows[0]['TimeIndex'],
                  last_time_index=rows[-1]['TimeIndex'], position='/?'+urlencode(position))
    if v.get('source_sql_ids'):
        result['source_sql_ids']=v['source_sql_ids']
    if v['Name']=='Surface Inside Face Conduction Heat Transfer Rate per Area':
        result['direction']='正值向相邻热区，负值向构件内部。'
    return result


def linked_series(root,batch,index,variables,start,end):
    """One verified SQL snapshot for up to four equal-frequency series."""
    require(1 <= len(variables) <= 4 and all(type(v) is int for v in variables) and
            len(variables) == len(set(variables)), '请选择 1—4 个不同的输出项。')
    with source(root,batch,index) as (db,raw,env,out):
        by_id = {v:r for r in display_dictionary(dictionary(db,raw), raw)
                 for v in r.get('source_sql_ids', [r['ReportDataDictionaryIndex']])}
        require(all(v in by_id for v in variables), '输出项不存在。')
        rows = [by_id[v] for v in variables]
        require(len({r['ReportDataDictionaryIndex'] for r in rows})==len(rows),
                '所选编号来自同一条已核实相同的记录，请只选一次。')
        freq = rows[0]['ReportingFrequency']
        require(all(r['ReportingFrequency'] == freq for r in rows), '联动读数需要相同的保存频率。')
        ids = [r.get('SourceDictionaryIndex', r['ReportDataDictionaryIndex']) for r in rows]
        out.update(start=start, end=end, series=[])
        if freq in ('Monthly','Run Period'):
            for row, vid in zip(rows, ids):
                points = period_points(db, env, raw, dict(row, ReportDataDictionaryIndex=vid), start, end)
                out['series'].append(dict(variable=row, rows=points))
            out['note']='读数对应所示模拟时段。Sum 为累积量，Avg 为均值。'
            return out
        saved = interval_records(db, env, raw, ids, freq, start, end, verified_sql=out.get('sql_sha256'))
        out['series']=[dict(variable=row,rows=saved[vid]) for row,vid in zip(rows,ids)]
        out['note']='时间为原模拟当地时间的区间结束时刻。Sum 是区间累积量，Avg 是区间均值；原单位保留，不自动换算为耗电量。'
    return out


def _step_offsets(db, raw, ids, verified_sql):
    """Only use a validated all-variable grid within source()'s verified snapshot.

    variable_outputs.inspect_sql already proved exactly one value per slot
    and dictionary ID. Row order is NOT part of that contract. Use the first
    block as a hint only, and verify every hit against both IDs below.
    """
    profile = raw.get('variable_outputs')
    if (not verified_sql or not isinstance(profile, dict)
            or raw.get('checks', {}).get('full_period') is not True
            or not any(Path(k).name.lower() == 'eplusout.sql' and v == verified_sql
                       for k,v in raw.get('artifacts', {}).items())):
        return None
    width = profile.get('series')
    count = profile.get('points')
    if (type(width) is not int or not 1 <= width <= MAX_DICTIONARY
            or type(count) is not int or count <= 0 or len(ids) > 64
            or profile.get('readings') != width * count
            or not any(r[1] == 'ReportDataIndex' and r[2].upper() == 'INTEGER' and r[5] == 1
                       for r in db.execute('PRAGMA table_info(ReportData)'))):
        return None
    marks = ','.join('?' for _ in ids)
    rows = db.execute(f'''SELECT ReportDataDictionaryIndex, ReportDataIndex FROM ReportData
                          WHERE ReportDataIndex BETWEEN 1 AND ? AND TimeIndex = 1
                          AND ReportDataDictionaryIndex IN ({marks})''', (width, *ids))
    offsets = dict(rows)
    return (width, offsets) if len(offsets) == len(ids) else None


def _seek_steps(db, plan, env, first, last, expected):
    width, offsets = plan
    # Clock first, then a primary-key seek per requested point. A month
    # boundary, warmup rows or reordered data can invalidate the hint.
    picks = ','.join('(?,?)' for _ in offsets)
    pairs = [item for pair in offsets.items() for item in pair]
    size = expected * len(offsets)
    rows = list(db.execute(f'''WITH picks(code, pos) AS (VALUES {picks})
        SELECT r.ReportDataDictionaryIndex, t.TimeIndex,t.Year,t.Month,t.Day,t.Hour,t.Minute,
               t.Interval,t.SimulationDays,r.Value
        FROM Time t CROSS JOIN picks p CROSS JOIN ReportData r
        WHERE t.EnvironmentPeriodIndex=? AND t.IntervalType=-1 AND COALESCE(t.WarmupFlag,0)=0
          AND t.SimulationDays BETWEEN ? AND ?
          AND r.ReportDataIndex=(t.TimeIndex-1)*?+p.pos
          AND r.TimeIndex=t.TimeIndex AND r.ReportDataDictionaryIndex=p.code
        ORDER BY t.TimeIndex LIMIT ?''', (*pairs,env,first,last,width,size+1)))
    return rows if len(rows) == size else None


def interval_records(db, env, raw, ids, freq, start, end, *, verified_sql=None):
    """Validate local clock, coverage and alignment in a single registered snapshot."""
    first=day_number(start,raw['period']);last=day_number(end,raw['period'])
    require(1<=last-first+1<=MAX_DAYS,'每次请选择连续 1—31 天。')
    types={'Daily':(2,1440),'Hourly':(1,60),'Zone Timestep':(-1,raw['step_minutes'])}
    require(freq in types,'请选择逐日、逐时或区域步输出。')
    it,minutes=types[freq];expected=(last-first+1)*1440//minutes
    require(expected<=12000,'本次范围超过 12,000 个时间点，请缩短日期范围。')
    saved = {vid: [] for vid in ids}
    marks = ','.join('?' for _ in saved)
    mapped = set(raw.get('native_outputs',{}).get('day_end_meter_ids',())) & saved.keys() if it == 2 else set()
    if mapped:
        # Daily meters can refer to the hour ending at 24:00. Keep their real
        # SQL time ID and value. Do not average or relabel hourly variables.
        require(len(mapped)==len(saved), '逐日电表与独立逐日时间轴不同，请分别查阅。')
        require(set(r[0] for r in db.execute(f"""SELECT ReportDataDictionaryIndex FROM ReportDataDictionary
            WHERE IsMeter=1 AND ReportingFrequency='Daily' AND Type='Sum'
            AND ReportDataDictionaryIndex IN ({marks})""", tuple(saved))) == mapped, '逐日电表来源与登记不一致。')
    plan = _step_offsets(db, raw, saved, verified_sql) if it == -1 else None
    points = _seek_steps(db, plan, env, first, last, expected) if plan else None
    if points is None:
        points = db.execute(f'''SELECT r.ReportDataDictionaryIndex, t.TimeIndex,t.Year,t.Month,t.Day,t.Hour,t.Minute,
                t.Interval,t.SimulationDays,r.Value
            FROM ReportData r JOIN Time t USING(TimeIndex)
            WHERE r.ReportDataDictionaryIndex IN ({marks}) AND t.EnvironmentPeriodIndex=? AND t.IntervalType=?
            AND COALESCE(t.WarmupFlag,0)=0 AND t.SimulationDays BETWEEN ? AND ? ORDER BY t.TimeIndex LIMIT ?''',
            (*saved,env,1 if mapped else it,first,last,len(saved)*expected+1))
    for result in points:
        point = dict(result)
        if mapped:
            require((point['Hour'],point['Minute'],point['Interval'])==(24,0,60), '逐日电表没有登记在当天末尾。')
            point.update(source_interval_minutes=point['Interval'],Interval=1440)
        saved[point.pop('ReportDataDictionaryIndex')].append(point)
    origin=dt.date(2025,*raw['period'][:2])
    reference=None
    for series_points in saved.values():
        require(len(series_points)==expected and len({p['TimeIndex'] for p in series_points})==expected,
                '所选范围的数据缺失或重复；未插值或补零。')
        ticks=[]
        for p in series_points:
            date=origin+dt.timedelta(days=p['SimulationDays']-1)
            require((p['Month'],p['Day'])==(date.month,date.day) and p['Interval']==minutes and
                    isinstance(p['Value'],(int,float)) and math.isfinite(p['Value']),'时间或数值未通过核对。')
            ending=1440 if it==2 else p['Hour']*60+p['Minute']
            require(minutes<=ending<=1440 and ending%minutes==0,'明细时刻与统计间隔不一致。')
            ticks.append((p['SimulationDays'],ending))
            p['label']=f"{p['Month']:02}-{p['Day']:02} {ending//60:02}:{ending%60:02}"
        require(len(set(ticks))==expected,'明细时刻重复。')
        require(ticks==sorted(ticks) and (reference is None or reference==ticks), '明细时刻与联动范围不一致。')
        reference=ticks
    return saved


def day_number(text,period):
    try:
        # Accepted contracts use a single non-leap simulation year, not local time.
        month,day=map(int,text.split('-'));date=dt.date(2025,month,day)
        first=dt.date(2025,*period[:2]);last=dt.date(2025,*period[2:])
    except (ValueError,TypeError,AttributeError): raise ValueError('日期请使用月-日，例如 01-01。')
    require(first<=date<=last, '所选日期超出该结果的计算时段。')
    return (date-first).days+1


def building_daily_issue(rows, raw, paired):
    """The building total must cover the systems used by the verified load summary."""
    names = {r['system'].upper() for r in raw.get('rooms', []) if r.get('system')}
    for row in rows:
        if (row['Name'] in (HEAT, COOL) and not row['IsMeter']
                and row['ReportingFrequency']=='Daily' and row.get('ScheduleName')):
            return '逐日冷热需求受作息筛选，不能代表整栋全天的显热需求。请核对原始输出。'
        if (row['Name'] in (HEAT, COOL) and not row['IsMeter']
                and row['ReportingFrequency'] in ('Monthly', 'Run Period')):
            names.add(row['KeyValue'].upper())
    if not names:
        return '缺少可核对的整栋建筑系统清单。'
    daily_names = {r['KeyValue'].upper() for r in rows if r['Name'] in (HEAT, COOL)
                   and r['ReportingFrequency']=='Daily' and not r['IsMeter']}
    if names != {s.upper() for s in paired} or daily_names != names or len(paired) != len(names):
        return '逐日供暖和制冷未完整覆盖建筑的全部系统。'
    return ''


def daily_points(db, env, raw, selected, first, last, room_by_system=None):
    """Sum a complete pair from every selected system at each formal daily timestamp."""
    kinds = {pair[HEAT]:'heating_kWh' for pair in selected.values()}
    kinds.update({pair[COOL]:'cooling_kWh' for pair in selected.values()})
    if room_by_system is not None:
        room_for_id = {i:room_by_system[system] for system,pair in selected.items() for i in pair.values()}
    require(bool(kinds), '缺少成对的系统逐日冷热需求。')
    ids = ','.join(str(int(i)) for i in kinds)
    rows = db.execute(f'''SELECT t.TimeIndex,t.Year,t.Month,t.Day,t.Hour,t.Minute,t.Dst,t.Interval,
        t.SimulationDays,r.ReportDataDictionaryIndex,r.Value FROM Time t JOIN ReportData r USING(TimeIndex)
        WHERE t.EnvironmentPeriodIndex=? AND COALESCE(t.WarmupFlag,0)=0 AND t.IntervalType=2
        AND t.SimulationDays BETWEEN ? AND ? AND r.ReportDataDictionaryIndex IN ({ids})
        ORDER BY t.SimulationDays,t.TimeIndex,r.ReportDataDictionaryIndex''',(env,first,last))
    origin = dt.date(2025,*raw['period'][:2])
    points = []
    for day, readings in groupby(rows, key=lambda r:r['SimulationDays']):
        expected = origin + dt.timedelta(days=day-1)
        require(day==first+len(points), '逐日记录缺失或重复。')
        stamp = None
        energy = {'heating_kWh':[], 'cooling_kWh':[]}
        by_room = {}
        seen = set()
        for r in readings:
            require((r['Month'],r['Day'])==(expected.month,expected.day) and r['Interval']==1440,
                    '日期或逐日统计间隔不符。')
            if stamp is None:
                stamp = {k:r[k] for k in ('TimeIndex','Year','Month','Day','Hour','Minute','Dst','Interval','SimulationDays')}
            ident = r['ReportDataDictionaryIndex']
            require(r['TimeIndex']==stamp['TimeIndex'] and ident not in seen, '系统冷热记录重复或时间基准不一致。')
            require(isinstance(r['Value'],(int,float)) and math.isfinite(r['Value']) and r['Value']>=0,
                    '逐日需求包含无效数值。')
            seen.add(ident)
            energy[kinds[ident]].append(r['Value'])
            if room_by_system is not None:
                room_values = by_room.setdefault(room_for_id[ident], {'heating_kWh':[], 'cooling_kWh':[]})
                room_values[kinds[ident]].append(r['Value'])
        require(seen==kinds.keys(), '逐日冷热记录缺失，无法核对所选系统。')
        point = {k:math.fsum(v)/3.6e6 for k,v in energy.items()}
        points.append(dict(date=expected.strftime('%m-%d'),time=stamp,**point,total_kWh=sum(point.values())))
        if room_by_system is not None:
            rooms = []
            for name,values in by_room.items():
                loads = {k:math.fsum(v)/3.6e6 for k,v in values.items()}
                rooms.append(dict(room=name,total_kWh=sum(loads.values()),**loads))
            points[-1]['rooms'] = rooms
    require(len(points)==last-first+1,'所选范围的逐日记录缺失。')
    return points


def check_daily_months(raw, points):
    """Reconcile only months whose entire simulated date range is in the selection."""
    period = raw['period']
    for m in raw.get('monthly') or []:
        month = m['month']
        first = period[1] if month==period[0] else 1
        last = period[3] if month==period[2] else calendar.monthrange(2025,month)[1]
        days = [p for p in points if p['time']['Month']==month]
        if len(days)==last-first+1:
            for key in ('heating_kWh','cooling_kWh'):
                require(math.isclose(math.fsum(p[key] for p in days), m[key], rel_tol=1e-8, abs_tol=1e-7),
                        f'{month} 月建筑逐日冷热需求之和与原月度汇总不符。')


def system_rooms(model, systems):
    """Resolve reported systems through the simulated equipment connections."""
    reported = {system.upper():system for system in systems}
    equipment = {name.upper():item for name,item in model.get('ZoneHVAC:EquipmentList',{}).items()}
    zones = {name.upper():name for name in model.get('Zone',{})}
    mapped = {}
    for connection in model.get('ZoneHVAC:EquipmentConnections',{}).values():
        group = connection.get('zone_conditioning_equipment_list_name','').upper()
        zone = zones.get(connection.get('zone_name','').upper())
        for entry in equipment.get(group,{}).get('equipment',[]):
            if entry.get('zone_equipment_object_type','').lower()!='zonehvac:idealloadsairsystem':
                continue
            system = reported.get(entry.get('zone_equipment_name','').upper())
            if system is None:
                continue
            require(zone and system not in mapped, f'系统 {system} 的房间连接缺失或不唯一。')
            mapped[system] = zone
    missing = sorted(set(systems)-mapped.keys())
    require(not missing, '运行模型中找不到以下系统的房间连接：'+'、'.join(missing[:5]))
    return mapped


def daily_rooms(root,batch,index,start,end,known=None):
    registered = registered_source(root,batch,index,time.monotonic()+30)
    job,raw,_,_,_,_,_,sql_token = registered
    paths = [p for p in raw['artifacts'] if Path(p).name.lower()=='model.epjson']
    require(len(paths)==1, '结果未登记唯一的运行模型，无法确认房间与系统的对应关系。')
    model_path = path_checked(root,paths[0])
    require(model_path.is_file(), '登记的运行模型缺失，无法读取房间连接。')
    model_stamp = stamp(model_path)
    token = digest([sql_token,str(model_path),model_stamp,start,end])
    if known==token and registration_unchanged(root,batch,index,registered) and model_stamp==stamp(model_path):
        return dict(view_token=token,unchanged=True)
    with source(root,batch,index,registered=registered) as (db,raw,env,out):
        require(job['status'] in ('passed','reused'), '算例的接受状态已改变，请重新读取对比结果。')
        first,last = day_number(start,raw['period']),day_number(end,raw['period'])
        require(1<=last-first+1<=MAX_DAYS, '请选择连续 1—31 天的房间明细。')
        rows = dictionary(db)
        items = systems(rows)
        issue = building_daily_issue(rows,raw,items)
        require(not issue,issue)
        content = model_path.read_bytes()
        require(hashlib.sha256(content).hexdigest()==raw['artifacts'][paths[0]], '运行模型与结果登记不一致，无法确认房间连接。')
        mapped = system_rooms(json.loads(content),items)
        points = daily_points(db,env,raw,items,first,last,room_by_system=mapped)
        check_daily_months(raw,points)
        require(stamp(model_path)==model_stamp, '读取期间运行模型发生变化，请重新读取。')
        out.update(view_token=token,start=start,end=end,rows=points)
    return out


def _derived_building(root,db,env,raw,out,rows):
    path,before,checksum=model_binding(root,raw)
    require(path and before[0]<=64*1024**2,'缺少可核对的登记模型，不能确认整栋系统清单。')
    try:
        content=path.read_bytes()
        require(hashlib.sha256(content).hexdigest()==checksum,'原模型指纹不符，不能汇总整栋逐日需求。')
        model=json.loads(content)
        points,info=derived.derive(db,env,raw,out,model,rows)
        require(stamp(path)==before,'读取期间模型变化，请重新读取。')
    except OSError as exc:
        raise ValueError('运行模型无法读取，请核对原件。') from exc
    info['model_sha256']=checksum
    return points,info


def _building_days(root,db,env,raw,out,rows,items,first,last):
    candidate, issue = _building_source(raw, out, rows, items)
    require(not issue, issue)
    if candidate:
        points,info=_derived_building(root,db,env,raw,out,rows)
        return points[first-1:last],info
    steps=derived.has_loads(rows,derived.STEP)
    points=daily_points(db,env,raw,items,first,last)
    check_daily_months(raw,points)
    info=dict(kind='native',label='原生逐日记录',source_frequency='Daily',system_count=len(items))
    if steps and derived.eligible(raw,out):
        try:
            other,_=_derived_building(root,db,env,raw,out,rows)
        except ValueError as exc:
            info['warning']='逐步记录未通过交叉核对，保留原生逐日记录。'+str(exc)
        else:
            for p,q in zip(points,other[first-1:last]):
                if any(not derived.close(p[k],q[k]) for k in ('heating_kWh','cooling_kWh')):
                    info['warning']=p['date']+' 的原生日值与逐步汇总冲突。当前展示原生逐日记录，请核查来源。'
                    break
    return points,info


def daily(root,batch,index,system,start,end,scope='system'):
    require(scope in ('system','building'), '逐日需求范围无效。')
    building = scope=='building'
    with source(root,batch,index) as (db,raw,env,out):
        first=day_number(start,raw['period']);last=day_number(end,raw['period'])
        require(first<=last, '开始日期须早于或等于结束日期。')
        require(building or last-first+1<=MAX_DAYS, '每次请选择连续 1—31 天；不会自动截断或抽样。')
        rows=dictionary(db);items=systems(rows)
        if building:
            points,info=_building_days(root,db,env,raw,out,rows,items,first,last)
            out['daily_source']=info
            count=info['system_count']
        else:
            require(system in items, '没有该系统成对的逐日供暖／制冷输出。')
            items={system:items[system]}
            count=1
            points=daily_points(db,env,raw,items,first,last)
        out.update(scope=scope,system='整栋建筑' if building else system,system_count=count,
                   start=start,end=end,rows=points,units='kWh',source_units='J',frequency='Daily',aggregation='Sum',
                   meaning=(f'{info["label"]}，合计 {count} 个理想负荷系统。' if building else '')+'供暖和制冷均为每日累计显热需求，单位 kWh。',
                   sums={k:math.fsum(p[k] for p in points) for k in ('heating_kWh','cooling_kWh','total_kWh')})
    return out
