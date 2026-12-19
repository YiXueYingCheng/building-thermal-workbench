"""Purpose-bound review of an original W00 daily run, separate from annual acceptance."""
import json
import re
from pathlib import Path

from foundation import digest, now, owned, read_json, sha, write_json
from daily_reference import CONTRACT, daily_csv, require, require_baseline, verify_sql
from calendar_preview import PARAMETERS, calculate
from history_locations import engine_location, input_path
from output_storage import attempt_folder
from warmup_review import failure_binding, source

WORKFLOW = 'local_calendar_sensitivity'
SCOPE = '仅用于本地点、本次冻结原构造与气象的光学切换日历'


def location(root, j):
    require(re.fullmatch(r'attempt_[a-f0-9]{32}', j['attempt'] or ''), '原计算记录编号无效。')
    return owned(Path(root)/'verification/calendar-references'/j['attempt'], root)


def applicable(b, j):
    return j['status']=='failed' and j['attempt'] and json.loads(b['plan']).get('output_contract')==CONTRACT


def changes(heat, cool, warning_dates=(), *, loads=('供暖',)):
    base=calculate(heat,cool)
    def switches(cal):
        return [dict(date=s['date'],face=s['face_label']) for s in cal['switches']]
    rows=[]
    def compare(label,h,c):
        try:
            calc=calculate(h,c)
        except ValueError as exc:
            rows.append(dict(label=label,error=str(exc)))
            return
        changed=[b['date'] for a,b in zip(base['days'],calc['days']) if a['face']!=b['face']]
        rows.append(dict(label=label,switches=switches(calc),changed_days=changed,
                         initial_face=calc['days'][0]['face_label']))
    for length,name in ((7,'首周'),(31,'首月')):
        for load in loads:
            values=heat if load=='供暖' else cool
            for factor in (0,2):
                varied=[v*factor if i<length else v for i,v in enumerate(values)]
                compare(name+load+'量'+('归零' if not factor else '加倍'),
                        varied if load=='供暖' else heat, varied if load=='制冷' else cool)
    if warning_dates:
        for h,c,label in ((0,2,'警告日供暖归零、制冷加倍'),(2,0,'警告日供暖加倍、制冷归零')):
            compare(label,[v*h if d['date'] in warning_dates else v for v,d in zip(heat,base['days'])],
                    [v*c if d['date'] in warning_dates else v for v,d in zip(cool,base['days'])])
    return dict(original=switches(base),original_initial_face=base['days'][0]['face_label'],rows=rows,
                calendar_sha256=base['calendar_sha256'],rule=dict(PARAMETERS),warning_dates=sorted(warning_dates))


def signature(refs):
    return {str(k):[s.st_size,s.st_mtime_ns] for k in refs for s in [Path(k).stat()]}


def analyse(root,ident):
    import calendar_weather as weather_trace
    from execution_inputs import load_review, observer_checksum
    from execution_failure_view import describe
    from result_review import folder
    from warmup_scope import summary
    p=folder(root,ident)
    job=read_json(p/'job.json')
    b,j=source(root,job['batch'],job['index'])
    require(applicable(b,j) and job['failure']==failure_binding(j),'原算例状态或输入已经变化。')
    plan=load_review(root,b['review'],b['checksum'],historical=True,only_index=j['idx'])
    plan_dir=Path(root)/'data/execution/reviews'/b['review']
    require_baseline(read_json(plan_dir/'record.json'))
    case=plan['cases'][j['idx']]
    run=attempt_folder(root,j['attempt'])
    launch=read_json(run/'launch.json')
    finished=read_json(run/'execution.json')
    require(case['identity']==j['identity'] and launch['case']==case and launch['batch']==b['id']
            and launch['pid']==finished['pid'] and finished['returncode']==0,'运行、地点或冻结清单不匹配。')
    model=read_json(run/'model.epJSON')
    require(sha(run/'model.epJSON')==case['model_sha256'],'原计算模型与冻结版本不一致。')
    info=describe(j,root)
    require(info and info['kind']=='warmup_convergence' and not info['truncated'],'存在其他严重错误或预热记录不完整。')
    maximum=next(iter(model['Building'].values()))['maximum_number_of_warmup_days']
    require(all(z['zone'].upper() in {name.upper() for name in model['Zone']} and z['warmup_days']==maximum
                for z in info['zones']) and len(info['zones'])==info['severe_records'],'预热错误与原模型不符。')
    log_path=run/'run/eplusout.err'
    log=log_path.read_text(encoding='utf8',errors='replace')
    require('EnergyPlus Completed Successfully' in log and 'EnergyPlus Completed Successfully' in
            (run/'run/eplusout.end').read_text(encoding='utf8') and sha(log_path)==info['log_sha256'],'引擎正常结束记录不完整。')
    sql=run/'run/eplusout.sql'
    daily=verify_sql(sql,model,case['step_minutes'])
    engine,files=engine_location(root,plan)
    refs={str(input_path(root,k,v)):v for k,v in case['dependencies'].items()}
    refs.update(files)
    refs.update({str(path):sha(path) for path in [
        plan_dir/'plan.json',plan_dir/'record.json',run/'model.epJSON',run/'launch.json',run/'execution.json',
        run/'run/eplusout.end',Path(__file__),Path(weather_trace.__file__),Path(__file__).with_name('calendar_preview.py')]})
    refs[str(sql)]=daily['source_sql_sha256']
    refs[str(log_path)]=info['log_sha256']
    if case.get('warmup_observer'):
        refs[str(run/'wb_warmup.py')]=observer_checksum(plan['code_hashes'])
    if (run/'warmup.jsonl').is_file():
        refs[str(run/'warmup.jsonl')]=sha(run/'warmup.jsonl')
    issues=[]
    warnings=list(dict.fromkeys(block[0] for block in weather_trace.blocks(log)))
    weather_names={weather_trace.SAT,weather_trace.WET,weather_trace.WET_SUMMARY}
    other=[w for w in warnings if w not in weather_names and not w.startswith('CheckUsedConstructions:')]
    if other:
        issues.append('另有未核对的引擎警告：'+'、'.join(other))
    events=[]
    if weather_names.intersection(warnings):
        try:
            weather=input_path(root,case['weather'],case['dependencies'][case['weather']])
            events=weather_trace.scan_events(Path(engine).parent,weather,case['step_minutes'],log)
        except (OSError,ImportError,ValueError,ArithmeticError) as exc:
            issues.append('湿球警告日期未能完整核实：'+str(exc))
    failed=info['failed_checks']
    if {r['zone'] for r in failed}!={z['zone'] for z in info['zones']} or any(
            r['environment_kind']!='RunPeriod' for r in failed):
        issues.append('原日志未能逐房间确认运行时段内的未收敛指标。')
    measures={r['measure'] for r in failed}
    both=bool(measures & {'Max Temp','Min Temp'}) or not measures
    loads=[name for name,measure in [('供暖','Max Heat Load'),('制冷','Max Cool Load')] if both or measure in measures]
    result=changes([r['heating_kWh'] for r in daily['daily']],[r['cooling_kWh'] for r in daily['daily']],
                   {e['date'] for e in events},loads=loads)
    if any(r.get('error') or r['changed_days'] for r in result['rows']):
        issues.append('试算中有日期变化或无法得到稳定日历。')
    require(all(sha(k)==v for k,v in refs.items()),'核对期间原文件发生变化，请重试。')
    csv_path=p/'daily-loads.csv'
    csv_path.write_bytes(daily_csv(daily).encode('utf-8-sig'))
    refs[str(csv_path)]=sha(csv_path)
    raw=dict(site_id=case['site_id'],city=case['city'],identity=j['identity'],attempt=j['attempt'],period=case['period'],
             step_minutes=case['step_minutes'],mode=case['mode'],days=daily['days'],output_contract=CONTRACT,
             daily_reference=daily,loads=daily['totals'],monthly=daily['monthly'],warnings=warnings,
             reviewed_warnings=[*info['log_excerpt'],*warnings],pending_warnings=[],artifacts=refs,
             acceptance_scope=WORKFLOW,status='unaccepted')
    write_json(p/'daily-source.json',raw,root)
    refs=dict(refs)
    refs[str(p/'daily-source.json')]=sha(p/'daily-source.json')
    report=dict(contract=WORKFLOW,recommendation='needs_analysis' if issues else 'calendar_decision',
                title='日历仍有待核查项' if issues else '各项试算的全年朝向均与原日历一致',
                explanation='按原始 365 天逐日冷热需求及当前日历规则重新推导。',city=case['city'],scope=SCOPE,
                calendar=result, issues=issues, warning_events=events, warnings=raw['reviewed_warnings'],
                warmup_windows=summary(root,run,info,j['attempt']),
                limits=['首周、首月按原预热未通过的指标分别扰动'+'和'.join(loads)+'量，其余数值沿用原输出。警告日试算只改变列出的日期。',
                        '这是对逐日输入的假设扰动，无法量出改变预热终点后的实际负荷误差。'],
                created=now(), verified_sources=refs)
    write_json(p/'report.json',report,root)
    write_json(p/'validity.json',dict(report=sha(p/'report.json'),files=signature(refs)),root)


def current_report(p, root=None, *, receipt=None):
    try:
        from history_locations import workspace_path
        from calendar_rule_snapshots import signed_paths
        meta=read_json(p/'validity.json')
        report=read_json(p/'report.json')
        sources=report.get('verified_sources', {})
        if meta['report'] != sha(p/'report.json') or meta['files'].keys() != sources.keys():
            return False
        frozen=signed_paths(root,p,receipt,report) if receipt is not None else {}
        for original, expected in meta['files'].items():
            if original in frozen:
                continue  # Exact bytes already checked against this signed report.
            path = workspace_path(root, original) if root is not None else Path(original)
            if path == Path(original):
                stat = path.stat()
                if [stat.st_size, stat.st_mtime_ns] != expected:
                    return False
            if sha(path) != sources[original]:
                return False
        return True
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return False


def latest(root,b,j):
    from result_review import status,folder
    loc=location(root,j)
    pointer=loc/'latest.json'
    if pointer.exists():
        p=folder(root,read_json(pointer)['id'])
        task=read_json(p/'job.json')
        if task.get('failure')==failure_binding(j):
            return status(root,task['id'])
    return dict(id=None,state='ready',workflow=WORKFLOW,batch=j['batch'],index=j['idx'])


def accept(root,p,job,expected,decision):
    require(isinstance(decision,dict) and decision.get('acknowledged') is True
            and decision.get('scope')==WORKFLOW,'请明确确认仅用于当地日历。')
    b,j=source(root,job['batch'],job['index'])
    require(job['failure']==failure_binding(j) and applicable(b,j),'原算例已变化。')
    loc=location(root,j)
    require(read_json(loc/'latest.json')['id']==job['id'] and job['state']=='ready'
            and sha(p/'report.json')==expected and current_report(p),'请重开本算例的最新试算。')
    report=read_json(p/'report.json')
    require(report['recommendation']=='calendar_decision' and report['contract']==WORKFLOW and not report['issues'],
            '本次日历仍有待核查项。')
    require(all(sha(k)==v for k,v in report['verified_sources'].items()),'核对依据发生变化，请重新试算。')
    if (loc/'accepted.json').is_file():
        prior=read_json(loc/'accepted.json')
        if prior['id']==job['id'] and prior['report_sha256']==expected:
            return prior
    raw=read_json(p/'daily-source.json')
    note=str(decision.get('reason','')).strip()
    require(len(note)<=3000,'采用说明过长。')
    at=now()
    review=dict(id=job['id'],decision='accepted_with_notes',reviewed_at=at,scope=SCOPE,display_scope=SCOPE,
                method='当地日历敏感性试算',note=note or report['title'],label='仅用于当地日历，附说明采用',
                original_result=str(p/'daily-source.json'),original_result_sha256=sha(p/'daily-source.json'),
                evidence=str(p/'report.json'),evidence_sha256=expected)
    result=dict(raw,status='passed',scientific_review=review)
    write_json(p/'calendar-result.json',result,root)
    receipt=dict(id=job['id'],status='calendar_only',scope=SCOPE,reason=review['note'],created=at,
                 binding=failure_binding(j),report_sha256=expected,result=str(p/'calendar-result.json'),
                 result_sha256=sha(p/'calendar-result.json'))
    require(failure_binding(source(root,b['id'],j['idx'])[1])==receipt['binding'],'原算例已变化。')
    from calendar_rule_snapshots import freeze
    freeze(root,p,expected)
    write_json(loc/'accepted.json',receipt,root)
    return receipt


def calendar_binding(root,j):
    """Overlay a receipt only in the W00 calendar inventory. Never write a queue job."""
    if j.get('status')!='failed' or not re.fullmatch(r'attempt_[a-f0-9]{32}',str(j.get('attempt',''))):
        return j
    path=location(root,j)/'accepted.json'
    if not path.is_file():
        return j
    receipt=read_json(path)
    if receipt.get('binding')!=failure_binding(j) or receipt.get('status')!='calendar_only':
        return j
    return dict(j,calendar_only=True,result=receipt['result'],result_sha256=receipt['result_sha256'],
                calendar_report_sha256=receipt['report_sha256'])
