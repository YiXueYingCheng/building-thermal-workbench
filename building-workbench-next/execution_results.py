"""Independent result checks for controlled and natural short/annual runs."""
import calendar
import datetime as dt
import math
import output_resolution
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from foundation import read_json,sha,now

HEAT='Zone Ideal Loads Zone Sensible Heating Energy'
COOL='Zone Ideal Loads Zone Sensible Cooling Energy'

def require(condition,message):
    if not condition:raise ValueError(message)

def timestep_mismatch(minutes, steps, log=''):
    if type(steps) is not int or steps <= 0:
        return f'方案要求 {minutes} 分钟步长，结果库未记录有效的每小时步数。'
    message = f'方案要求 {minutes} 分钟（每小时 {60/minutes:g} 步），引擎实际使用 {60/steps:g} 分钟（每小时 {steps} 步）。'
    if (f'Requested number ({60/minutes:g}) cannot be used when Conduction Finite Difference algorithm is selected.' in log
            and f'Timestep is set to {steps}.' in log):
        message += '引擎因有限差分导热调整了步长。'
    return message

def close(a,b):
    require(math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-7),f'汇总不能闭合：{a} / {b}')

def verify(folder,case,returncode,elapsed,*,progress=None,before_index=None,compare_index=False):
    if compare_index or before_index:
        from variable_outputs import SOURCE_CONTRACTS
        require('variable_profile' in case and case.get('output_contract','monthly_period_v1')
                in SOURCE_CONTRACTS
                and not (compare_index and before_index), '只支持核对全量结果的输出目录。')
    return _read(folder,case,returncode,elapsed,inspect_warmup=False,progress=progress,
                 before_index=before_index,compare_index=compare_index)

def inspect_annual_warmup(folder,case,returncode,elapsed):
    """Inspect the annual demand of a completed non-reference run, including detailed output."""
    require(case.get('output_contract','monthly_period_v1') in ('monthly_period_v1', *output_resolution.CONTRACTS) and
            case['mode']=='controlled' and case['period']==[1,1,12,31],
            '此用途核对整栋全年温控显热需求。逐日参考日历需另行核对。')
    require(sha(Path(folder)/'model.epJSON')==case['model_sha256'],'实际模型与绑定输入不一致。')
    return _read(folder,case,returncode,elapsed,inspect_warmup=True)

def _read(folder,case,returncode,elapsed,*,inspect_warmup,progress=None,before_index=None,compare_index=False):
    folder=Path(folder);out=folder/'run';model=read_json(folder/'model.epJSON')
    contract=case.get('output_contract','monthly_period_v1')
    require(contract in ('monthly_period_v1','daily_sensible_reference_v1','envelope_probes_v1',*output_resolution.CONTRACTS),'结果输出类型未知。')
    daily=None
    if contract=='daily_sensible_reference_v1':
        require(case['mode']=='controlled' and case['period']==[1,1,12,31] and not case.get('validation_trace'),'逐日参考仅支持全年温控精简输出。')
    require(returncode==0,'计算引擎未正常退出。')
    logs=[(out/n).read_text(encoding='utf-8',errors='replace') for n in ('eplusout.err','eplusout.end')]
    require(all('EnergyPlus Completed Successfully' in s for s in logs),'缺少正常结束记录。')
    serious=re.findall(r'\*\*\s*(Severe|Fatal)\s*\*\*\s*([^\r\n]+)',logs[0])
    warmup=[]
    if inspect_warmup and serious:
        maximum=next(iter(model['Building'].values()))['maximum_number_of_warmup_days']
        zones={z.upper() for z in model['Zone']}
        for level,message in serious:
            match=re.fullmatch(r'CheckWarmupConvergence: Loads Initialization, Zone="([^"]+)" did not converge after (\d+) warmup days\.',message.strip())
            require(level=='Severe' and match and match[1].upper() in zones and int(match[2])==maximum,
                    '有其他严重错误，无法按预热问题采用。')
            warmup.append(dict(zone=match[1],maximum_days=maximum,message=message.strip()))
    else:
        require(not re.search(r'\*\*\s*(Severe|Fatal)\s*\*\*',logs[0]),'引擎报告严重错误。')
    warnings=re.findall(r'\*\* Warning \*\* (.*)',logs[0])
    pending=[s for s in warnings if not any(x in s for x in ('CheckUsedConstructions:','autocalculated deep ground depth'))]
    pending.extend(row['message'] for row in warmup)
    start=dt.date(2025,*case['period'][:2]);end=dt.date(2025,*case['period'][2:]);days=(end-start).days+1
    expected={}
    for i in range(days):
        date=start+dt.timedelta(days=i);expected[date.month]=expected.get(date.month,0)+1440
    with closing(sqlite3.connect((out/'eplusout.sql').as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        def rows(sql,args=()):return [dict(x) for x in db.execute(sql,args)]
        if progress:progress('integrity')
        row_keys={}
        if 'variable_profile' in case:
            db.execute('BEGIN')  # One snapshot for the scan and all secondary lookups.
        require(db.execute('PRAGMA quick_check').fetchone()[0]=='ok','结果数据库完整性检查失败。')
        if progress:progress('calendar')
        sim=rows('select * from Simulations')
        require(len(sim)==1,'结果库需要一条模拟记录，实际为 '+str(len(sim))+' 条。')
        steps=sim[0]['NumTimestepsPerHour']
        if steps!=60//case['step_minutes']:
            raise ValueError(timestep_mismatch(case['step_minutes'],steps,logs[0]))
        native=None
        if case.get('native_output_scope')==1:
            import native_weather
            require(sha(folder/'model.epJSON')==case['model_sha256'],'原生模型与冻结输入不一致。')
            native=native_weather.native_check(db,model,case,out,logs[0],pending)
        env=rows('select * from EnvironmentPeriods');require(len(env)==1 and env[0]['EnvironmentType']==3,'存在非预期的计算环境。')
        ts=rows('select * from Time order by TimeIndex');period=[t for t in ts if t['IntervalType']==4];months=[t for t in ts if t['IntervalType']==3]
        require(len(period)==1 and period[0]['Interval']==days*1440 and period[0]['SimulationDays']==days,'计算时段未完整覆盖。')
        # EnergyPlus writes the FULL calendar-month Interval even for partial months.
        # SimulationDays records actual elapsed days; RunPeriod gives actual minutes.
        require(len(months)==len(expected) and {t['Month'] for t in months}==set(expected),'分月输出时段不符。')
        cumulative=0
        for t in months:
            cumulative+=expected[t['Month']]//1440
            require(t['SimulationDays']==cumulative and t['Interval']==calendar.monthrange(2025,t['Month'])[1]*1440,'分月累计模拟天数不符。')
        trace=[t for t in ts if t['IntervalType'] not in ((2,3,4) if contract=='daily_sensible_reference_v1' else (3,4))]
        probes=case.get('stack_response',[])
        observations=case.get('wall_observations')
        extra_intervals={-1} if probes else set()
        if native:extra_intervals.update(native_weather.clocks_needed(model))
        thermal_check=None
        thermal_rows=(case.get('thermal_recording') or {}).get('requests')
        if thermal_rows:
            from g58_check import verify as verify_g58
            thermal_check=verify_g58(db,case,model,thermal_rows)
            extra_intervals.update(thermal_check['interval_types'])
        variable_report=None
        if 'variable_profile' in case:
            from variable_outputs import verify as verify_variables
            variable_report=verify_variables(db,env[0]['EnvironmentPeriodIndex'],case,model,
                                             row_keys=row_keys,progress=progress)
            extra_intervals.add(-1)
        if progress:progress('measurements')
        probe_data=None
        if 'probe_requirements' in case:
            from output_tiers import verify as verify_probes
            require(bool(case['probe_requirements']), '补测方案未登记输出要求。')
            probe_data=verify_probes(db,env[0]['EnvironmentPeriodIndex'],case,case['probe_requirements'])
            extra_intervals.add(-1)
        if observations:
            from wall_observations import FREQUENCIES,verify as verify_walls
            extra_intervals.add(FREQUENCIES[observations['frequency']][1])
            verify_walls(db,observations,case['step_minutes'],days,row_keys=row_keys)
        if probes:
            from stack_response import verify as verify_stack
            stack_detail=verify_stack(db,out,probes,days*1440//case['step_minutes'])
            detail_times=[t for t in ts if t['IntervalType']==-1]
            require(len(detail_times)==days*1440//case['step_minutes'] and all(t['Interval']==case['step_minutes'] for t in detail_times),'分层响应时段不完整。')
        if contract in output_resolution.CONTRACTS:
            it=output_resolution.CONTRACTS[contract][1]
            require(all(t['IntervalType'] in (3,4,it) or t['IntervalType'] in extra_intervals for t in ts),'明细包含非预期频率。')
            if variable_report and contract=='timeseries_timestep_v1':
                time_detail=variable_report.pop('time_detail')
            else:
                time_detail=output_resolution.verify(db,case,model)
        elif case.get('validation_trace'):
            require(len(trace)==days*24*60//case['step_minutes'] and all(t['Interval']==case['step_minutes'] for t in trace),'验证轨迹的求解步数不符。')
        else:require(all(t['IntervalType'] in extra_intervals for t in trace),'存在非预期的详细时序输出。')
        if progress:progress('summary')
        keys=row_keys.get('summary')
        restrict=(' AND r.ReportDataIndex IN ('+','.join(str(int(i)) for i in keys)+')' if keys else '')
        data=rows("select d.*,r.Value,t.Month,t.Interval,e.MinValue,e.MaxValue from ReportData r join ReportDataDictionary d using(ReportDataDictionaryIndex) join Time t using(TimeIndex) left join ReportExtendedData e using(ReportDataIndex) WHERE d.ReportingFrequency IN ('Monthly','Run Period')"+restrict)
        require(all(math.isfinite(x['Value']) for x in data),'结果包含非有限数值。')
        def variable(name,freq):return [x for x in data if x['Name']==name and x['ReportingFrequency']==freq]
        def unique(rr,keys,label):require(len(rr)==len(keys) and {x['KeyValue'].upper() for x in rr}==keys,label+'缺失或重复。')
        zonekeys={k.upper() for k in model['Zone']}
        temps=variable('Zone Mean Air Temperature','Run Period');unique(temps,zonekeys,'房间室温')
        require(all(x['Units']=='C' and x['MinValue'] is not None and x['MaxValue'] is not None and math.isfinite(x['MinValue']) and math.isfinite(x['MaxValue']) for x in temps),'室温极值或单位缺失。')
        monthly=[];loads=None;rooms=[]
        if case['mode']=='controlled':
            keys={k.upper() for k in model.get('ZoneHVAC:IdealLoadsAirSystem',{})};require(bool(keys),'温控模型缺少理想负荷系统。')
            loads={}
            for kind,var in [('heating',HEAT),('cooling',COOL)]:
                rr=variable(var,'Run Period');unique(rr,keys,var)
                require(all(x['Units']=='J' and x['Type']=='Sum' and x['Value']>=0 for x in rr),'负荷单位、类型或符号不符。')
                loads[kind+'_kWh']=sum(x['Value'] for x in rr)/3.6e6
                mm=variable(var,'Monthly')
                for month in expected:
                    values=[x for x in mm if x['Month']==month];unique(values,keys,var+'分月')
                    require(all(x['Value']>=0 and x['Units']=='J' for x in values),'分月负荷不符。')
                for x in rr:
                    parts=[y['Value'] for y in mm if y['KeyValue']==x['KeyValue']];close(x['Value'],sum(parts))
                    rooms.append(dict(system=x['KeyValue'],kind=kind,kWh=x['Value']/3.6e6))
            loads['total_kWh']=loads['heating_kWh']+loads['cooling_kWh']
            for month in expected:
                v={kind+'_kWh':sum(x['Value'] for x in variable(var,'Monthly') if x['Month']==month)/3.6e6 for kind,var in [('heating',HEAT),('cooling',COOL)]}
                monthly.append(dict(month=month,**v,total_kWh=sum(v.values())))
        for x in temps:
            parts=[y for y in variable('Zone Mean Air Temperature','Monthly') if y['KeyValue']==x['KeyValue']]
            require(len(parts)==len(expected),'分月室温不完整。')
            close(x['Value'],sum(y['Value']*expected[y['Month']] for y in parts)/(days*1440))
        extrema=dict(min_C=min(x['MinValue'] for x in temps),max_C=max(x['MaxValue'] for x in temps))
        if extrema['min_C'] < -80 or extrema['max_C']>70:pending.append('室温超出常见范围，需要复核。')
        # Keep original SQL flags. This engine build has known false flags despite complete output.
        flags={k:sim[0][k] for k in ('Completed','CompletedSuccessfully')}
    if contract=='daily_sensible_reference_v1':
        from daily_reference import verify_sql,daily_csv
        daily=verify_sql(out/'eplusout.sql',model,case['step_minutes'])
        for key,value in daily['totals'].items():close(value,loads[key])
        (folder/'daily-loads.csv').write_text(daily_csv(daily),encoding='utf-8-sig',newline='')
    if progress:progress('files')
    if before_index:
        require(variable_report and not pending,'试跑需要复核，无法直接登记为通过。原文件已保留。')
        folder=before_index()
        out=folder/'run'
    artifacts={str(folder/'model.epJSON'):sha(folder/'model.epJSON')}
    if case.get('warmup_observer'):
        artifacts[str(folder/'wb_warmup.py')] = sha(folder/'wb_warmup.py')
    artifacts.update({str(out/n):sha(out/n) for n in ('eplusout.sql','eplusout.err','eplusout.end')})
    if native:
        for name in native['gas']['files']:
            artifacts[str(out/name)]=sha(out/name)
    if variable_report:
        from foundation import write_json
        index_file=folder/'variable-index.json'
        index=dict(schema=1,identity=case['identity'],model_sha256=case['model_sha256'],
                  sql_sha256=artifacts[str(out/'eplusout.sql')],environment=env[0]['EnvironmentPeriodIndex'],
                  series=variable_report.pop('series_index'))
        if compare_index:
            require(read_json(index_file)==index,'已存全量目录与原始记录不符。')
        else:
            write_json(index_file,index,folder)
        artifacts[str(index_file)]=sha(index_file)
        variable_report.update(index_file=index_file.name,index_sha256=artifacts[str(index_file)],
                               calibration=case['variable_profile']['calibration'])
    if daily:artifacts[str(folder/'daily-loads.csv')]=sha(folder/'daily-loads.csv')
    result=dict(created=now(),status='review' if pending else 'passed',site_id=case['site_id'],city=case['city'],mode=case['mode'],period=case['period'],days=days,step_minutes=case['step_minutes'],
        loads=loads,monthly=monthly,rooms=rooms,temperatures=[dict(zone=x['KeyValue'],mean_C=x['Value'],min_C=x['MinValue'],max_C=x['MaxValue']) for x in temps],temperature_extrema=extrema,
        warnings=warnings,pending_warnings=pending,elapsed_seconds=elapsed,output_bytes=sum(p.stat().st_size for p in folder.rglob('*') if p.is_file()),
        checks=dict(process_exit_zero=True,err_end_success=True,sqlite_quick_check='ok',full_period=True,monthly_reconciliation=True,sqlite_completion_flags=flags,
            completion_basis='Process + end/err + independent full-period coverage + monthly reconciliation; SQL flags retained unmodified.'),artifacts=artifacts)
    if native:result['native_outputs']=native
    if warmup:
        result['warmup_diagnostic']=dict(origin='failed_warmup_result',automatic_acceptance=False,severe_records=warmup)
        result['checks']['warmup_converged']=False
    if case.get('schedule_sharing'):result['schedule_sharing']=case['schedule_sharing']
    if probes:result['stack_response']=stack_detail
    if contract=='envelope_probes_v1':
        require(probe_data is not None, '整栋详细记录未核对。')
        result['output_contract']=contract
    if probe_data:result['probe_data']=probe_data
    if thermal_check:result['thermal_check']=thermal_check
    if variable_report:result['variable_outputs']=variable_report
    if observations:result['wall_observations']=observations
    if daily:result.update(output_contract=contract,daily_reference=daily)
    if contract in output_resolution.CONTRACTS:result.update(output_contract=contract,time_detail=time_detail)
    return result

def verify_artifacts(result,root=None):
    from history_locations import workspace_path
    for path,checksum in result['artifacts'].items():
        actual=workspace_path(root,path) if root is not None else path
        if sha(actual)!=checksum:raise ValueError('已完成结果文件变化，不能复用：'+path)
    return result
