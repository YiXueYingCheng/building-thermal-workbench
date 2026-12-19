"""Calendar-only review of weather warnings in a completed daily W00 result."""
import json
from pathlib import Path

import calendar_meridian
import calendar_preview
import calendar_weather
from calendar_warmup_review import WORKFLOW, SCOPE, changes, current_report, location, signature
from daily_reference import CONTRACT, daily_csv, require, require_baseline
from execution_inputs import load_review
from foundation import now, read_json, sha, write_json
from history_locations import engine_location, input_path, workspace_path
from output_storage import result_folder
from warmup_review import failure_binding, source


def applicable(batch, job):
    return job['status']=='review' and json.loads(batch['plan']).get('output_contract')==CONTRACT


def annual_scenarios(daily, dates):
    heat=[d['heating_kWh'] for d in daily]
    cool=[d['cooling_kWh'] for d in daily]
    base=calendar_preview.calculate(heat,cool)
    on_date=[day['date'] in dates for day in base['days']]
    result=changes(heat,cool,dates,loads=())
    if not dates:
        return result,base['totals'],base['totals']
    peak=max(cool)
    high=calendar_preview.calculate([0 if flag else v for flag,v in zip(on_date,heat)],
                                    [v+peak if flag else v for flag,v in zip(on_date,cool)])
    result['rows'].append(dict(label=f'警告日供暖归零，每天额外增加 {peak:.2f} kWh 制冷（全年单日最高值）',
        initial_face=high['days'][0]['face_label'], switches=[dict(date=s['date'],face=s['face_label']) for s in high['switches']],
        changed_days=[a['date'] for a,b in zip(base['days'],high['days']) if a['face']!=b['face']]))
    return result,base['totals'],high['totals']


def analyse(root, ident):
    from result_review import folder
    from user_result_review import inspect
    root=Path(root)
    p=folder(root,ident)
    task=read_json(p/'job.json')
    b,j,raw,checks,_,_=inspect(root,task)
    require(applicable(b,j) and task['failure']==failure_binding(j),'原逐日算例已变化。')
    plan=load_review(root,b['review'],b['checksum'],historical=True,only_index=j['idx'])
    frozen=root/'data/execution/reviews'/b['review']
    require_baseline(read_json(frozen/'record.json'))
    case=plan['cases'][j['idx']]
    run=result_folder(raw,root)
    engine,files=engine_location(root,plan)
    refs={str(workspace_path(root,k)):v for k,v in raw['artifacts'].items()}
    refs.update({str(input_path(root,k,v)):v for k,v in case['dependencies'].items()})
    refs.update(files)
    refs[str(frozen/'plan.json')]=b['checksum']
    refs[str(workspace_path(root,j['result']))]=j['result_sha256']
    rule_files=[Path(__file__).with_name(name) for name in
                ('calendar_preview.py','calendar_warmup_review.py','calendar_weather.py','weather_function_review.py','daily_reference.py','legacy_daily.py')]
    for file in (frozen/'record.json',run/'launch.json',run/'execution.json',Path(__file__),*rule_files):
        refs[str(file)]=sha(file)
    require(read_json(run/'launch.json')['case']==case and raw['attempt']==j['attempt'],'原运行与冻结工况不一致。')
    weather=input_path(root,case['weather'],case['dependencies'][case['weather']])
    warnings=raw['pending_warnings']
    meridian=[w for w in warnings if calendar_meridian.WARNING.fullmatch(w)]
    wet={calendar_weather.WET,calendar_weather.WET_SUMMARY,calendar_weather.SAT}
    issues=['尚未核对：'+w for w in dict.fromkeys(warnings) if w not in meridian and w not in wet]
    timing=None
    if meridian:
        try:
            timing,extra=calendar_meridian.check(root,run,refs)
            refs.update(extra)
        except (ValueError,OSError,KeyError) as exc:
            issues.append('时区核对未完成：'+str(exc))
    events=[]
    if wet.intersection(warnings):
        events=calendar_weather.scan_events(Path(engine).parent,weather,case['step_minutes'],(run/'run/eplusout.err').read_text('utf8',errors='replace'))
        require(events,'湿球警告缺少可核对的实际时刻。')
    dates={e['date'] for e in events}
    failed=[e for e in events if not e['converged']]
    trial_count=sum(len(e['trials']) for e in events)
    model=read_json(run/'model.epJSON')
    systems=model['ZoneHVAC:IdealLoadsAirSystem']
    keys=dict(humidification_control_type='None',dehumidification_control_type='None',
              outdoor_air_economizer_type='NoEconomizer',heat_recovery_type='None')
    no_equipment_path=bool(systems) and all(
        all(sys.get(k)==v for k,v in keys.items()) and not sys.get('design_specification_outdoor_air_object_name')
        for sys in systems.values()) and not any(k.startswith(('Coil:', 'CoolingTower:', 'EvaporativeCooler:')) for k in model)
    rain_off=all(r.get('use_weather_file_rain_indicators')=='No' for r in model['RunPeriod'].values())
    if events and not (no_equipment_path and rain_off):
        issues.append('模型含待核对的气象设备或雨淋传热路径。')
    daily=raw['daily_reference']
    calendar,totals,stress=annual_scenarios(daily['daily'],dates)
    if any(row.get('error') or row['changed_days'] for row in calendar['rows']):
        issues.append('警告日扰动改变了日历或未生成稳定日历。')
    days=[dict(date=date,heating_kWh=d['heating_kWh'],cooling_kWh=d['cooling_kWh'])
          for d in daily['daily'] if (date:='%02d-%02d'%(d['month'],d['day'])) in dates]
    info=dict(events=events,warning_days=days,nonconverged=len(failed),trial_count=trial_count,
              max_temperature_delta=max((abs(e['native_C']-e['bounded_C']) for e in events),default=0),
              daily_totals=totals,stress_totals=stress,systems=len(systems),direct_paths_off=no_equipment_path and rain_off)
    limits=['本复核把整栋逐日显热需求用作当地日历的输入。没有运行更改湿球算法或气象时标的建筑对照，逐日负荷误差尚未实测。',
            '警告日负荷扰动用于检验日历敏感性。警告日读数保留；这些扰动不构成逐日误差界限。']
    report=dict(contract=WORKFLOW,city=case['city'],scope=SCOPE,created=now(),calendar=calendar,meridian_check=timing,
        weather_load_check=info,checks=checks,issues=issues,warnings=warnings,limits=limits,
        recommendation='needs_analysis' if issues else 'calendar_decision',
        title='日历仍有待核查项' if issues else '逐日负荷可作当地日历输入，所测情形的朝向一致')
    csv_path=p/'daily-loads.csv'
    csv_path.write_bytes(daily_csv(daily).encode('utf-8-sig'))
    refs[str(csv_path)]=sha(csv_path)
    write_json(p/'daily-source.json',dict(raw,acceptance_scope=WORKFLOW),root)
    refs[str(p/'daily-source.json')]=sha(p/'daily-source.json')
    require(all(sha(k)==v for k,v in refs.items()),'核对期间原始依据发生变化。')
    report['verified_sources']=refs
    write_json(p/'report.json',report,root)
    write_json(p/'validity.json',dict(report=sha(p/'report.json'),files=signature(refs)),root)


def accept(root,p,task,expected,decision):
    """Record only a calendar decision. The original warning row stays under review."""
    b,j=source(root,task['batch'],task['index'])
    require(applicable(b,j) and task['failure']==failure_binding(j),'原逐日算例已变化。')
    require(isinstance(decision,dict) and decision.get('acknowledged') is True and decision.get('scope')==WORKFLOW,'请确认当地日历的采用范围。')
    loc=location(root,j)
    require(read_json(loc/'latest.json')['id']==task['id'] and task['state']=='ready'
            and sha(p/'report.json')==expected and current_report(p),'请重开最新的日历复核记录。')
    report=read_json(p/'report.json')
    require(report['contract']==WORKFLOW and report.get('weather_load_check') and not report['issues']
            and report['recommendation']=='calendar_decision','日历尚有待核查项。')
    require(all(sha(k)==v for k,v in report['verified_sources'].items()),'复核依据发生变化。')
    if (loc/'accepted.json').exists():
        prior=read_json(loc/'accepted.json')
        if prior['id']==task['id'] and prior['report_sha256']==expected:return prior
    note=str(decision.get('reason','')).strip() or report['title']
    require(len(note)<=3000,'采用说明过长。')
    at=now()
    raw=read_json(p/'daily-source.json')
    review=dict(id=task['id'],decision='accepted_with_notes',method='气象警告与逐日负荷敏感性复核',
                reviewed_at=at,scope=SCOPE,display_scope=SCOPE,note=note,label='仅用于当地日历，附说明采用',
                original_result=j['result'],original_result_sha256=j['result_sha256'],evidence=str(p/'report.json'),evidence_sha256=expected)
    result=p/'calendar-result.json'
    write_json(result,dict(raw,status='passed',scientific_review=review),root)
    receipt=dict(id=task['id'],status='calendar_only',scope=SCOPE,reason=note,created=at,binding=failure_binding(j),
                 report_sha256=expected,result=str(result),result_sha256=sha(result))
    require(failure_binding(source(root,b['id'],j['idx'])[1])==receipt['binding'],'原运行已变化。')
    from calendar_rule_snapshots import freeze
    freeze(root,p,expected)
    write_json(loc/'accepted.json',receipt,root)
    return receipt
