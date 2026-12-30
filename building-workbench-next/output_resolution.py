"""Explicit output-only resolutions. Existing summary contracts stay unchanged."""
from collections import defaultdict
import datetime as dt
import math
import struct

CONTRACTS = {'timeseries_daily_v1': ('Daily', 2, '逐日'),
             'timeseries_hourly_v1': ('Hourly', 1, '逐时'),
             'timeseries_timestep_v1': ('Timestep', -1, '逐步')}


def days(period):
    return (dt.date(2025, *period[2:])-dt.date(2025, *period[:2])).days+1


def validate(record, contract):
    if contract not in CONTRACTS:
        raise ValueError('不支持的结果输出类型。')
    if contract == 'timeseries_timestep_v1' and days(record['factors']['scope']['period']) > 31:
        raise ValueError('逐步输出用于连续不超过 31 天的短算例；较长时段请选择逐时或逐日。')


def prepare(original, contract):
    from execution_inputs import compact_model
    model = compact_model(original)
    frequency = CONTRACTS[contract][0]
    # Each retained variable/object keeps its existing semantics. All resolutions
    # retain monthly and run-period reports for old comparisons and exports.
    for name, row in list(model['Output:Variable'].items()):
        if row['reporting_frequency'] == 'Monthly':
            model['Output:Variable'][name+'_Detail'] = {**row, 'reporting_frequency': frequency}
    return model


def description(contract, period, step):
    count = days(period)
    monthly = period[2]-period[0]+1
    if contract not in CONTRACTS:
        return dict(label='逐日参考' if contract=='daily_sensible_reference_v1' else '月度',
                    points_per_series=count if contract=='daily_sensible_reference_v1' else monthly,
                    additional_points_per_series=count if contract=='daily_sensible_reference_v1' else 0,
                    note='保留月度与整个计算时段汇总。')
    frequency, _, label = CONTRACTS[contract]
    points = count * (1440//step if frequency=='Timestep' else 24 if frequency=='Hourly' else 1)
    return dict(label=label, points_per_series=points, additional_points_per_series=points,
                summary_points_per_series=monthly+1,
                note='时间点数按每个变量、每个对象计算，再乘房间／系统／表面及算例数量；不是文件大小估计。保留月度与整个时段汇总。')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _required(model, keys):
    for kind, name in [('Zone','Zone Mean Air Temperature'),('Zone','Zone Operative Temperature'),
                       ('ZoneHVAC:IdealLoadsAirSystem','Zone Ideal Loads Zone Sensible Heating Energy'),
                       ('ZoneHVAC:IdealLoadsAirSystem','Zone Ideal Loads Zone Sensible Cooling Energy')]:
        require(all((k.upper(),name) in keys for k in model.get(kind,{})), '明细缺少房间温度或冷热需求输出。')


def _balance(name, statistic, unit, minimum, value, monthly):
    if name in ('Zone Ideal Loads Zone Sensible Heating Energy','Zone Ideal Loads Zone Sensible Cooling Energy'):
        require(statistic=='Sum' and unit=='J' and minimum>=0, '明细冷热需求单位、类型或符号不符。')
    require(math.isfinite(value) and math.isclose(value, monthly, rel_tol=1e-7, abs_tol=1e-6),
            '明细与月度汇总不一致。')


def _requested_frequencies(model):
    requested = defaultdict(set)
    for item in model.get('Output:Variable', {}).values():
        key = item['variable_name'].casefold(), (item.get('key_value') or '*').casefold()
        requested[key].add(item.get('reporting_frequency', 'Hourly').casefold())
    return requested


def check_timestep_sources(columns, retained, model=None, *, optional_period=frozenset()):
    """The main Timestep contract expands every compact monthly request.

    Check in both directions, including a missing *entire* wall. New
    Timestep-only requests do not participate in the summary matching.
    """
    paired = defaultdict(set)
    for freq, *label in columns:
        if freq in ('Monthly', 'Run Period'):
            paired[freq].add(tuple(label))
    detail = {tuple(label[1:]) for label in retained}
    require(detail and detail==paired['Monthly'] and
            detail - optional_period <= paired['Run Period'] <= detail,
            '原逐步记录与月度、全期汇总的对象或指标不齐，请核对原结果。')
    if model is None:
        return
    available = {(name.casefold(),key.casefold()) for name,key,*_ in detail}
    for (name,key), frequencies in _requested_frequencies(model).items():
        if key!='*' and {'monthly','timestep'} <= frequencies:
            require((name,key) in available, '原模型指定的逐步对象或指标缺失，请核对 '+key+' · '+name+'。')


def _ordinary_timestep(db, model, dictionary, extra_monthly=()):
    """Match the ordinary main list, without assigning summaries to extra probes."""
    requested = _requested_frequencies(model)
    def frequencies(row):
        name, key = row['Name'].casefold(), (row['KeyValue'] or '').casefold()
        return requested.get((name,key),set()) | requested.get((name,'*'),set())

    def label(row):
        return (row['ReportingFrequency'], row['Name'], row['KeyValue'] or '',
                row['Units'], row['Type'], row.get('TimestepType'))

    summaries = []
    for row in db.execute("""SELECT * FROM ReportDataDictionary WHERE IsMeter=0
                             AND ReportingFrequency IN ('Monthly','Run Period')"""):
        row = dict(row)
        freqs = frequencies(row)
        # An hourly wall observation or a RunPeriod-only warmup handle
        # does not imply a Timestep request. Unknown rows still need a match.
        if ('timestep' not in freqs and (freqs & {'hourly','daily'} or freqs == {'runperiod'})) or (row['Name'].casefold(), (row['KeyValue'] or '').casefold()) in extra_monthly:
            continue
        summaries.append(label(row))

    main, extra, optional_period = [], set(), set()
    for row in dictionary:
        freqs = frequencies(row)
        if 'timestep' in freqs and not freqs & {'monthly','runperiod'}:
            extra.add(row['ReportDataDictionaryIndex'])
            continue
        item = label(row)
        main.append(item)
        # observation_followup explicitly requests Timestep + Monthly only.
        if {'timestep','monthly'} <= freqs and 'runperiod' not in freqs:
            optional_period.add(item[1:])
    check_timestep_sources(summaries, main, model, optional_period=optional_period)
    _required(model, {(key.upper(),name) for _,name,key,*_ in main})
    return extra


def check_timestep_receipt(actual, registered):
    """Compare every recorded field; older summaries can lack optional detail."""
    require(isinstance(actual, dict) and actual.get('monthly_reconciliation') is True,
            '缺少重新核对的逐步主项。')
    if registered is not None:
        require(isinstance(registered, dict) and all(
            k in actual and type(v) is type(actual[k]) and v==actual[k]
            for k,v in registered.items()), '逐步主项与原批次登记不符，请核对原件。')


def verify_retained(case, model, columns, saved, slots):
    """Reconcile only the frozen main series with their own monthly reports.

    inspect_sql has already verified the clock, unique labels and every slot,
    including the added observations. These byte buffers are ordered by time,
    so there is no second scan or SQL grouping of the expanded report.
    """
    freq = 'Zone Timestep'
    step = case['step_minutes']
    n = days(case['period'])*1440//step
    months = [t[1] for t in slots['Monthly']]
    require(len(set(months))==len(months) and len(slots[freq])==n,
            '明细时段或月度汇总不完整。')
    spans = {}
    for pos, (_, month, *_) in enumerate(slots[freq]):
        start, end = spans.get(month, (pos, pos))
        require(pos==end, '逐步日期跨月顺序错误。')
        spans[month] = start, pos+1
    require(set(spans)==set(months), '明细缺少对应月度汇总。')
    buffers = {columns[i]:data for i,data in saved.items()}
    keys = set()
    for (frequency,name,key,unit,stat,kind), data in buffers.items():
        if frequency!=freq:
            continue
        identity = key.upper(), name
        require(identity not in keys and len(data)==8*n, '原逐步序列重复或不完整。')
        keys.add(identity)
        monthly = buffers.get(('Monthly',name,key,unit,stat,kind))
        require(monthly is not None and len(monthly)==8*len(months), '明细缺少对应月度汇总。')
        for i,month in enumerate(months):
            start,end = spans[month]
            values = [v for v, in struct.iter_unpack('<d', memoryview(data)[8*start:8*end])]
            total = math.fsum(values)
            _balance(name, stat, unit, min(values), total if stat=='Sum' else total/len(values),
                     struct.unpack_from('<d',monthly,8*i)[0])
    require(keys, '缺少原逐步主输出。')
    _required(model, keys)
    return dict(frequency=freq, points_per_series=n, series_count=len(keys), monthly_reconciliation=True)


def verify(db, case, model):
    """Bounded SQL aggregates, not a Python copy of the full time series."""
    contract = case['output_contract']
    frequency, interval_type, _ = CONTRACTS[contract]
    sql_frequency = 'Zone Timestep' if frequency=='Timestep' else frequency
    minutes = case['step_minutes'] if interval_type==-1 else 60 if interval_type==1 else 1440
    n = days(case['period'])*1440//minutes
    coverage = [dict(r) for r in db.execute('''SELECT SimulationDays,Month,Day,COUNT(*) n,
        COUNT(DISTINCT Hour*60+Minute) slots,MIN(Hour*60+Minute) first,MAX(Hour*60+Minute) last,
        SUM(CASE WHEN Hour IS NULL OR Minute IS NULL OR Minute<0 OR Minute>=60
        OR (Hour*60+Minute)%?<>0 OR Interval<>? THEN 1 ELSE 0 END) invalid
        FROM Time WHERE IntervalType=? AND COALESCE(WarmupFlag,0)=0 GROUP BY SimulationDays,Month,Day''',
        (minutes,minutes,interval_type))]
    origin=dt.date(2025,*case['period'][:2]);count=days(case['period'])
    require(len(coverage)==count and {r['SimulationDays'] for r in coverage}==set(range(1,count+1)),
            '明细日期覆盖不完整或重复。')
    for row in coverage:
        date=origin+dt.timedelta(days=row['SimulationDays']-1)
        require((row['Month'],row['Day'])==(date.month,date.day) and row['n']==row['slots']==1440//minutes
                and row['first']==minutes and row['last']==1440 and row['invalid']==0,
                '明细日期或区间结束时刻不一致。')
    dictionary = [dict(r) for r in db.execute('SELECT * FROM ReportDataDictionary WHERE ReportingFrequency=?', (sql_frequency,))]
    if case.get('native_output_scope')==1:
        # These meters were already verified separately, including their own
        # clock. They have no role in measured variable/monthly reconciliation.
        dictionary = [r for r in dictionary if not r['IsMeter']]
    require(bool(dictionary), '缺少所选频率的时序输出。')
    keys = {(r['KeyValue'].upper(),r['Name']) for r in dictionary if not r['IsMeter']}
    require(len(keys)==len(dictionary), '明细变量／对象重复或包含非预期表计。')
    extra = set()
    if contract=='timeseries_timestep_v1':
        thermal_rows=(case.get('thermal_recording') or {}).get('requests')
        monthly_only=()
        if thermal_rows:
            from g58_check import unpaired_monthly_keys
            monthly_only=unpaired_monthly_keys(model,thermal_rows)
        extra = _ordinary_timestep(db, model, dictionary, monthly_only)
    else:
        _required(model, keys)
        thermal_rows=(case.get('thermal_recording') or {}).get('requests')
        if thermal_rows:
            from g58_check import detail_only_ids
            extra=detail_only_ids(model,thermal_rows,dictionary)
    grouped={}
    for part in db.execute('''SELECT r.ReportDataDictionaryIndex,t.Month, COUNT(*) n,COUNT(DISTINCT r.TimeIndex) unique_n,
            MIN(t.Interval) min_interval, MAX(t.Interval) max_interval,
            MIN(r.Value) minimum,MAX(r.Value) maximum,
            SUM(CASE WHEN r.Value IS NULL OR ABS(r.Value)>1e300 THEN 1 ELSE 0 END) invalid,
            SUM(r.Value) total,SUM(r.Value*t.Interval)/SUM(t.Interval) average
            FROM ReportData r JOIN Time t USING(TimeIndex) JOIN ReportDataDictionary d USING(ReportDataDictionaryIndex)
            WHERE d.ReportingFrequency=? AND t.IntervalType=? AND COALESCE(t.WarmupFlag,0)=0
            GROUP BY r.ReportDataDictionaryIndex,t.Month''',(sql_frequency,interval_type)):
        grouped.setdefault(part['ReportDataDictionaryIndex'],[]).append(dict(part))
    summaries={}
    for row in db.execute('''SELECT d.Name,d.KeyValue,d.Units,d.Type,t.Month,r.Value FROM ReportData r
            JOIN ReportDataDictionary d USING(ReportDataDictionaryIndex) JOIN Time t USING(TimeIndex)
            WHERE d.ReportingFrequency='Monthly' AND COALESCE(t.WarmupFlag,0)=0'''):
        key=(row['Name'],row['KeyValue'],row['Units'],row['Type'])
        monthly=summaries.setdefault(key,{})
        require(row['Month'] not in monthly, '月度输出重复。')
        monthly[row['Month']]=row['Value']
    for row in dictionary:
        require(row['Type'] in ('Avg','Sum'), '明细统计方式不受支持。')
        parts=grouped.get(row['ReportDataDictionaryIndex'],[])
        require(sum(p['n'] for p in parts)==n and all(p['unique_n']==p['n'] and p['invalid']==0 and
                p['min_interval']==p['max_interval']==minutes for p in parts), '明细时间覆盖不完整、重复或含无效数值。')
        if row['ReportDataDictionaryIndex'] in extra:
            continue
        monthly=summaries.get((row['Name'],row['KeyValue'],row['Units'],row['Type']),{})
        require(set(monthly)=={p['Month'] for p in parts}, '明细缺少对应月度汇总。')
        for part in parts:
            _balance(row['Name'], row['Type'], row['Units'], part['minimum'],
                     part['total' if row['Type']=='Sum' else 'average'], monthly[part['Month']])
    return dict(frequency=sql_frequency, points_per_series=n, series_count=len(dictionary)-len(extra), monthly_reconciliation=True)
