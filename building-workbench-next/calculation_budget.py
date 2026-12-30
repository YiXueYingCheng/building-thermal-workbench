"""Read-only submission estimates. The frozen executor remains the authority."""
from contextlib import closing
from pathlib import Path
import json
import math
import sqlite3
import statistics
from foundation import read_json, sha, digest, owned, now
import output_storage
from execution_inputs import load_review
from execution_results import verify_artifacts
from execution_queue import bound_case, cache_owners, verified_cache, reuse_source, CACHE_ERRORS
import resources


def queue_snapshot(root):
    path = Path(root)/'data/execution/queue.sqlite'
    if not path.exists():
        return dict(batches=[], jobs=[], cache=[], settings=[])
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        return {t: [dict(r) for r in db.execute('SELECT * FROM '+t)]
                for t in ('batches', 'jobs', 'cache', 'settings')}


def verified_result(root, path, checksum, identity):
    path = output_storage.checked_path(path, root)
    if not checksum or sha(path) != checksum:
        raise ValueError('结果汇总校验不符')
    result = read_json(path)
    if result['identity'] != identity:
        raise ValueError('结果身份不符')
    verify_artifacts(result,root)
    return result


def sample_key(plan, record, case):
    # Conservative: changed building/material/controls get no inherited estimate.
    sample=dict(factors={k:v for k,v in record['factors'].items() if k!='scope'},
        numerics=record['numerics'], mode=case['mode'], period=case['period'],
        step_minutes=case['step_minutes'], engine=plan['engine_files'],
        code=plan['code_hashes'], output=plan['output_contract'])
    if case.get('thermal_recording'):
        sample['thermal_requests']=case['model_sha256']
    if case.get('variable_profile'):
        sample['variables'] = case['variable_profile']['calibration']
    if case.get('probe_requirements'):
        sample['research_outputs'] = case['model_sha256']
    if plan.get('observation_followup'):
        sample['probes']={k:plan['observation_followup'][k] for k in ('wall','zone','fields')}
    return digest(sample)


def range_of(values):
    return dict(min=min(values), median=statistics.median(values), max=max(values))


def retained_bytes(root, result_path, result):
    # Scientific review copies live elsewhere; count the original attempt, not
    # the small review-results directory (which can also contain other cases).
    from storage_recovery import walk_files
    paths={output_storage.checked_path(result_path,root),*(output_storage.checked_path(p,root) for p in result['artifacts'])}
    attempts=set()
    for path in paths:
        if path.is_relative_to(Path(root).resolve()/'runs'):
            rel=path.relative_to(Path(root).resolve()/'runs')
            if len(rel.parts)>=2:attempts.add(Path(root).resolve()/'runs'/rel.parts[0])
        elif not path.is_relative_to(Path(root).resolve()):attempts.add(output_storage.result_folder(result,root))
    if not attempts:raise ValueError('缺少可核对的原始算例目录')
    for folder in attempts:
        files,links=walk_files(folder)
        if links:raise ValueError('算例目录含未展开链接')
        paths.update(files)
    return sum(p.stat().st_size for p in paths)


def disk_evidence(root, state):
    """Match independently sampled attempts to their frozen queue identities."""
    from disk_sampling import load_observations, INTERVAL
    rows, issues = load_observations(root)
    jobs = {j.get('attempt'): j for j in state['jobs'] if j.get('attempt')}
    batches = {b['id']: b for b in state['batches']}
    matched = {}
    for row in rows:
        try:
            j = jobs[row['attempt']]; b = batches[j['batch']]; p = json.loads(b['plan']); c = bound_case(p,j)
            if (row['batch'],row['index'],row['identity'],row['plan_sha256'],row['model_sha256']) != (j['batch'],j['idx'],j['identity'],b['checksum'],c['model_sha256']):
                raise ValueError('采样与冻结任务不一致')
            if type(row['peak_bytes']) is not int or row['peak_bytes'] < 0 or row['sample_count'] < 1:
                raise ValueError('采样大小无效')
            adequate = (row['finalized'] and row['active_sample_count']>0 and not row['late_start'] and not row['failed_samples']
                        and not row['clock_discontinuity'] and isinstance(row['max_gap_seconds'],(int,float))
                        and math.isfinite(row['max_gap_seconds']) and 0<=row['max_gap_seconds']<=INTERVAL*2+2)
            matched[row['attempt']] = dict(**row,adequate=bool(adequate),current_status=j['status'])
        except CACHE_ERRORS:
            issues.append(dict(attempt=row.get('attempt'),error='采样身份、数值或队列记录未通过核对'))
    return matched, issues


def known_input_space(root, plan, cases):
    """Already stored inputs and deterministic future model copies; not output estimates."""
    from storage_recovery import walk_files
    folders=[owned(root/'data/execution/reviews'/plan['id'],root)]
    if plan.get('bundle_id'):folders.append(owned(root/'data/model-inputs'/plan['bundle_id'],root))
    files=set()
    for folder in folders:
        if not folder.is_dir():continue
        entries, links=walk_files(folder)
        if links:raise ValueError('准备目录含未展开链接，不能核算占用')
        files.update(entries)
    copies=0;complete=True
    for c,row in zip(plan['cases'],cases):
        if row['reusable']:continue
        if not c.get('model_file'):complete=False;continue
        copies+=owned(folders[0]/c['model_file'],folders[0]).stat().st_size
    return dict(prepared_bytes=sum(p.stat().st_size for p in files),prepared_files=len(files),
                execution_model_copy_bytes=copies if complete else None)


def build(root, ident, checksum, *, submitted_batch=None):
    root = Path(root).resolve()
    if submitted_batch is not None:
        # Reopening a known submission is a read, even after moving a workspace.
        # Its review may live only in the batch table (e.g. an adopted result).
        if not isinstance(submitted_batch, str) or not submitted_batch:
            raise ValueError('请指定已提交的批次。')
        plan = load_review(root, ident, checksum, historical=True)
        if plan.get('id') != ident:
            raise ValueError('原预算编号与清单不一致。')
        result = estimate(root, plan, checksum, submitted_batch=submitted_batch)
        return dict(result, submitted_batch=submitted_batch, read_only=True)
    if isinstance(ident,str) and ident.startswith('external_'):
        from external_models.reuse import service
        if not isinstance(checksum,str):raise ValueError('请核对复用清单。')
        return service(root).budget(ident,checksum)
    plan = load_review(root, ident, checksum)
    return estimate(root, plan, checksum)

def launch_check(root,destination,policy,state,plans,allowance):
    """Local snapshot for one more launch, including the current jobs' disk growth."""
    active=[]
    try:
        for job in state['jobs']:
            if job['status']!='running':continue
            case=bound_case(plans[job['batch']],job)
            folder=output_storage.attempt_folder(root,job['attempt'])
            pinned=output_storage.batch_destination(root,job['batch'])
            active.append(dict(job=dict(case=case),folder=folder,result_volume=pinned['volume']))
        return output_storage.start_capacity(root,destination,policy,active,allowance=allowance)
    except CACHE_ERRORS:
        return dict(fits=None,checks=[],reason='在算任务的磁盘或输入暂时无法核对，请检查原磁盘后刷新。')

def retained_observation(root,plan,case,batch,state):
    """Only the saved observation in its own historical batch, never a job-cache entry."""
    from output_reuse import reuse
    profile=case.get('variable_profile')
    origin=plan.get('probe_derivation',{}).get('source')
    if not profile or not origin or plan.get('independent_rerun'):return None
    rows=[j for j in state['jobs'] if j['batch']==batch['id'] and j['idx']==case['index']]
    if len(rows)!=1 or rows[0]['status']!='passed' or rows[0]['identity']!=case['identity']:return None
    job=rows[0]
    path=output_storage.checked_path(job['result'],root)
    if sha(path)!=job['result_sha256']:return None
    if read_json(path).get('retained_trial')!=dict(source=origin,calibration=profile['calibration']):return None
    ref=dict(batch=batch['id'],index=job['idx'],sha256=job['result_sha256'])
    proof=reuse(root,origin,ref,'variables',preview_profile=profile)
    if not proof['reusable']:return None
    return dict(batch=job['batch'],index=job['idx'],attempt=job['attempt'],
                plan_sha256=batch['checksum'],result_sha256=job['result_sha256'],review_id=None,
                scope='retained_observation',display_scope='本批次同源全量观测，不替代独立重跑')


def _paired_summary(plan, control, schedule):
    """Inventory of each side of a pair, including verified old references."""
    from g58_planning import LOADS
    if not plan.get('comparison'):
        return {}
    spec=plan.get('thermal_plan') or {}
    rows=plan['cases']+plan['comparison']['references']
    def side(mode):
        rates={k:v for k,v in spec.get('frequencies',{}).items()
               if mode=='controlled' or k not in LOADS}
        rows_for_mode=[c for c in rows if c['mode']==mode]
        receipts=[c.get('thermal_recording') or {} for c in rows_for_mode]
        return dict(frequencies=rates, cases=len(rows_for_mode),
                    zones=spec.get('zones',[]) if set(rates)&{'actions','comfort'} else [],
                    surfaces=spec.get('surfaces',[]) if 'roof' in rates else [],
                    **{k:sum(int(r.get(k,0)) for r in receipts) for k in ('count','points')})
    return dict(paired=dict(controls=control,schedule=schedule,
                            controlled=side('controlled'),natural=side('natural')))


def thermal_summary(plan,record):
    """Describe only frozen instructions, never the mutable editor selection."""
    operation=record['factors']['condition']['operation']
    from g58_planning import effective_control
    control=effective_control(record)
    spec=plan.get('thermal_plan')
    if not (control or spec or plan.get('comparison')):
        return {}
    saved_control=control
    # A comparison may keep its controlled input solely as a verified reference.
    # Thermal totals here describe the rows that actually reached this budget.
    if plan.get('comparison') or 'include_natural' in plan:
        run_modes={c['mode'] for c in plan['cases']}
        operation=dict(operation,mode='both' if len(run_modes)>1 else next(iter(run_modes)))
        if run_modes=={'natural'}:control=None
    schedule='always' if (control or {}).get('availability')=='always' else 'inherit'
    if schedule=='inherit' and any('available' in value for value in operation.get('overrides',{}).values()):
        schedule='custom'
    saved_schedule='always' if (saved_control or {}).get('availability')=='always' else schedule
    if operation['mode']=='natural' and spec:
        from g58_planning import LOADS
        rates={k:v for k,v in spec['frequencies'].items() if k not in LOADS}
        spec=dict(spec,frequencies=rates,zones=spec['zones'] if 'comfort' in rates else []) if rates else None
    receipts=[c.get('thermal_recording') or {} for c in plan['cases']]
    return {'thermal_summary':dict(control=control,schedule=schedule,plan=spec,
        **_paired_summary(plan,saved_control,saved_schedule),
        both=operation['mode']=='both',natural=operation['mode']=='natural',
        recording={k:sum(int(r.get(k,0)) for r in receipts) for k in ('count','added','points')})}


def _budget_layers(root, plan, record, cases, extra):
    """Display only. Keep original reuse pins and the frozen comparison signature intact."""
    from coverage_dispatch import _owner
    from layer_history import Directory, unknown, annotate_reuse
    root = Path(root).resolve()
    annotate_reuse(root, extra)
    directories = {}
    # A covered result may be a different execution model from the requested one.
    # Resolve it at its own location, never by the target city or model name.
    for row in cases:
        pin = row.get('reuse_source')
        if not pin:
            continue
        try:
            owner = _owner(root, pin) if 'source_slot' in pin or 'source_origin' in pin else root
            if owner not in directories:
                directories[owner] = Directory(owner)
            row['layer_history'] = directories[owner].pinned(pin)
        except (KeyError, ValueError, TypeError, OSError):
            row['layer_history'] = unknown(pin.get('model_sha256'))
        row['reuse_model_sha256'] = pin.get('model_sha256') or row['layer_history']['model_sha256']

    if record['factors']['building'].get('definition_status') != 'checked_accdb_import':
        return {}
    folder = owned(root/'data/execution/reviews'/plan['id'], root/'data/execution/reviews')
    directory = Directory(root)
    # References removed from the work queue still have their own frozen input.
    inputs = [*plan['cases'], *(plan.get('comparison') or {}).get('references', [])]
    counts = dict(legacy=0, corrected=0, unknown=0)
    details = set()
    for case in inputs:
        label = directory.frozen(folder, case)
        status = label['status']
        if status not in counts or not case.get('model_sha256') or label['model_sha256'] != case['model_sha256']:
            status = 'unknown'
        counts[status] += 1
        if status == 'legacy':
            details.add(label['detail'])
    summary = dict(**counts, total=len(inputs))
    if counts['legacy'] and len(details)==1:
        summary['detail'] = next(iter(details))
    # A link to a similarly named or newer draft would silently switch budgets.
    # Only offer the exact historical revision while it still exists unchanged.
    if (counts['legacy'] == len(inputs) and inputs and record.get('status') == 'draft'
            and (record['id'], record['revision'], digest(record)) ==
                (plan['record_id'], plan['revision'], plan['record_sha256'])):
        from layer_history import matching_draft
        editor=matching_draft(root,plan)
        if editor:
            summary['editor']=editor
    return dict(budget_layers=summary)


def _bound_submission(root, existing, batch_id, plan, checksum):
    """Match a direct receipt or its verified partial dispatch, never a different review."""
    from coverage_dispatch import review_binding
    matches = [b for b in existing if b['id']==batch_id]
    if len(matches)==1:
        row = matches[0]
        bound = review_binding(root,dict(row,plan=json.loads(row['plan'])))
        if (bound['review']==plan['id'] and bound['checksum']==checksum
                and digest(bound['plan'])==digest(plan)):
            return row
    raise ValueError('原批次、预算与冻结输入不一致。请回计算队列核对。')


def estimate(root, plan, checksum, *, submitted_batch=None):
    """Estimate a previously verified plan using current machine and sample data."""
    import coverage_dispatch as coverage
    ident = plan['id']
    record = read_json(root/'data/execution/reviews'/ident/'record.json')
    state = queue_snapshot(root)
    existing = [b for b in state['batches'] if b['review']==ident]
    linked = None
    for batch in state['batches']:
        if 'dispatch_basis' not in batch['plan']:continue
        child = json.loads(batch['plan'])
        if child.get('dispatch_basis',{}).get('review')!=ident:continue
        original=coverage.review_binding(root,dict(batch,plan=child))
        if existing or original['checksum']!=checksum or original['plan']!=plan:
            raise ValueError('原预算已有派发记录，关联信息不一致，请核对批次。')
        linked=child['dispatch_basis']
        existing.append(batch)
    if submitted_batch is not None:
        existing=[_bound_submission(root, existing, submitted_batch, plan, checksum)]
    disk_rows, disk_issues = disk_evidence(root, state)
    policy = next((json.loads(r['value']) for r in state['settings'] if r['key']=='resources'),
                  resources.settings(dict(profile='balanced')))
    import g59e_comparison as pairing
    if not existing and plan.get('comparison'):
        pairing.verify(root,plan)
    cache = {} if plan.get('independent_rerun') else {r['identity']:r for r in state['cache']}
    owners = cache_owners(state['jobs'],state['batches'])
    verified = {}
    def result(path, h, identity):
        key = (path, h, identity)
        if key not in verified:
            try: verified[key] = verified_result(root, path, h, identity)
            except CACHE_ERRORS: verified[key] = None
        return verified[key]
    from resource_history import CheckedFiles,check_building
    inputs=CheckedFiles()
    extra=pairing.export(plan,root)
    native=extra.get('native_reuse')
    cases = []
    for c in plan['cases']:
        entry = cache.get(c['identity'])
        source=None
        if existing and existing[0]['checksum']==checksum and c.get('variable_profile'):
            try:source=retained_observation(root,plan,c,existing[0],state)
            except CACHE_ERRORS:pass
        if entry and not source:
            try:
                folder=owned(root/'data/execution/reviews'/ident,root)
                check_building(record,read_json(owned(folder/c['model_file'],folder)),inputs.check)
                raw=verified_cache(root,c,entry,owners)
                source=reuse_source(c,entry,owners,raw)
                verified[(entry['path'],entry['checksum'],c['identity'])]=raw
            except CACHE_ERRORS:
                verified[(entry['path'],entry['checksum'],c['identity'])]=None
        if native and native['reused']:
            accepted=native['checks'][0]['source']
            if ((entry and source and all(accepted.get(k)==v for k,v in source.items())) or
                    (not entry and not existing and accepted['identity']!=c['identity'])):
                extra['direct_result']=dict(accepted,direct_reference=True)
                if not existing:
                    source=extra['direct_result']
            else:
                native['reused']=0
                native['checks'][0].update(state='incomplete',reusable=False,source=None,
                                           reason='原结果登记已变化，请重新核对预算。')
                source=None
        elif native and source:
            # Never call a native row reusable if the detailed check failed.
            source=None
        reusable = source is not None
        cases.append(dict(index=c['index'], city=c['city'], site_id=c['site_id'], mode=c['mode'],
            reusable=reusable, reuse_source=source, cache_invalid=bool(entry and not reusable),
            reason='本批次已保留完整观测' if source and source['scope']=='retained_observation' else
                   '独立重跑，不复用原结果' if plan.get('independent_rerun') else
                   '附说明采用，保留原用途' if source and source['review_id'] else
                   '原任务与结果文件核对通过' if reusable else '原件或复核依据未通过核验，计入需算' if entry else '没有已核验的相同结果'))
    if linked:
        # The receipt records which inputs went to the batch. A subsequent
        # success must not turn its own dispatch into a different decision.
        for row,pin in zip(cases,linked['sources'],strict=True):
            row.update(reuse_source=pin,reusable=pin is not None,cache_invalid=False,
                       reason='原预算引用，查看时复核来源' if pin else '已交给原批次')
        extra['existing_batch']={k:existing[0][k] for k in ('id','mode','created')}
        extra['dispatch']=linked['dispatch']
    elif not existing:
        dispatch=coverage.apply(root,plan,cases,extra)
        if dispatch:extra['dispatch']=dispatch
    samples = {}
    wanted={sample_key(plan,record,c) for c in plan['cases']}
    seen = set()
    historical = {}
    for b in state['batches']:
        try:
            p = json.loads(b['plan'])
            rec = read_json(owned(root/'data/execution/reviews'/p['id']/'record.json', root))
            if digest(rec) != p['record_sha256']: continue
            historical[b['id']] = (p,rec)
        except CACHE_ERRORS: continue
    excluded = 0
    for j in state['jobs']:
        if j['status'] not in ('passed','reused'):continue
        if not j['result'] or j['batch'] not in historical:
            excluded+=1;continue
        if j['result'] in seen:continue
        p,rec=historical[j['batch']]
        try:
            c=bound_case(p,j)
            key=sample_key(p,rec,c)
            if key not in wanted:continue  # Do not open unrelated results.
            r=result(j['result'],j.get('result_sha256'),j['identity'])
            if not r or type(r.get('elapsed_seconds')) not in (float,int) or not math.isfinite(r['elapsed_seconds']) or r['elapsed_seconds']<=0:
                excluded+=1;continue
            retained=retained_bytes(root,j['result'],r)
            observation=disk_rows.get(r.get('attempt'))
            peak=observation['peak_bytes'] if observation and observation['adequate'] and j.get('attempt')==r.get('attempt') else None
            sample=dict(elapsed=r['elapsed_seconds'],retained=retained,peak=peak,
                        batch=j['batch'],site_id=c['site_id'],result=j['result'])
        except CACHE_ERRORS:
            excluded+=1;continue
        seen.add(j['result'])
        samples.setdefault(key,[]).append(sample)
    groups = {}
    for c, row in zip(plan['cases'], cases):
        key = sample_key(plan,record,c)
        g = groups.setdefault(key,dict(mode=c['mode'],period=c['period'],step_minutes=c['step_minutes'],
            total=0,needs_compute=0,samples=samples.get(key,[])))
        g['total'] += 1; g['needs_compute'] += not row['reusable']
    estimates = []
    for g in groups.values():
        ss = g.pop('samples')
        usable = len(ss)>=3
        peaks=[s['peak'] for s in ss if s['peak'] is not None]
        estimates.append(dict(**g,sample_count=len(ss),sample_sites=sorted({s['site_id'] for s in ss}),
            sample_batches=sorted({s['batch'] for s in ss}),
            per_case_seconds=range_of([s['elapsed'] for s in ss]) if usable else None,
            per_case_retained_bytes=range_of([s['retained'] for s in ss]) if usable else None,
            disk_sample_count=len(peaks),observed_peak_range=range_of(peaks) if peaks else None,
            per_case_sampled_peak_bytes=range_of(peaks) if len(peaks)>=3 else None))
    unknown = sum(g['needs_compute'] for g in estimates if not g['per_case_seconds'])
    def total(field):
        if unknown: return None
        return {k:sum(g['needs_compute']*(g[field][k] if g[field] else 0) for g in estimates) for k in ('min','median','max')}
    serial = total('per_case_seconds'); retained = total('per_case_retained_bytes')
    needed = sum(not c['reusable'] for c in cases)
    lanes = min(policy['max_parallel'],needed) if needed else 0
    ideal = {k:v/lanes if lanes else 0 for k,v in serial.items()} if serial is not None else None
    machine = resources.snapshot(root)
    cpu = resources.cpu_budget.admission(policy,machine,[])
    known=known_input_space(root,plan,cases)
    known['available_after_reserve_bytes']=max(0,int((machine['disk_free_gib']-policy['disk_reserve_gib'])*2**30))
    unknown_peaks=sum(g['needs_compute'] for g in estimates if not g['per_case_sampled_peak_bytes'])
    # Sum each case's observed directory peak, including completed folders that remain.
    # This deliberately does not claim to reconstruct simultaneous workspace peaks.
    allocation=None if unknown_peaks else {k:sum(g['needs_compute']*(g['per_case_sampled_peak_bytes'][k] if g['per_case_sampled_peak_bytes'] else 0) for g in estimates) for k in ('min','median','max')}
    known.update(unknown_peak_cases=unknown_peaks,historical_peak_allocation_bytes=allocation,
        observations=[dict({k:r[k] for k in ('attempt','city','peak_bytes','last_bytes','sample_count','active_sample_count','finalized','adequate')},status=r['current_status'],sampled_status=r['status']) for r in disk_rows.values() if any(b['id']==r['batch'] for b in existing)],
        excluded_disk_observations=len(disk_issues))
    if existing:destination=output_storage.batch_destination(root,existing[0]['id'])
    elif needed:destination=output_storage.capture(root=root)
    else:destination=output_storage.reference_destination(root)
    workspace=0
    if needed and 'dispatch' in extra and not linked:
        workspace=coverage.review_bytes(root,plan,checksum,[c['reuse_source'] for c in cases],extra['dispatch'])
        known['dispatch_review_bytes']=workspace
    capacity=output_storage.capacity(destination,known['execution_model_copy_bytes'] or 0,workspace,policy['disk_reserve_gib'],root) if needed else None
    profile=plan['cases'][0].get('variable_profile') if plan['cases'] else None
    allowance=None
    if needed and profile:
        from variable_outputs import preflight
        from variable_samples import reference
        gate=preflight(root,profile,destination=destination,policy=policy,machine=machine)
        known['variables']=dict(estimate=profile['estimate'],cost=reference(profile),preflight=gate)
        capacity=gate['capacity']
        allowance=gate['allowance']
    known['destination']=destination;known['capacity']=capacity
    known['reference_only']=not needed
    known['startup']=None
    if needed:
        known['available_after_reserve_bytes']=max(0,capacity['target_free_bytes']-capacity['reserve_bytes'])
        if any(j['status']=='running' for j in state['jobs']):
            known['startup']=launch_check(root,destination,policy,state,{i:p for i,(p,_) in historical.items()},allowance)
        else:
            known['startup']=capacity if profile else output_storage.start_capacity(root,destination,policy)
    counts = {}
    for j in state['jobs']:
        if any(b['id']==j['batch'] for b in existing): counts[j['status']]=counts.get(j['status'],0)+1
    extra.update(_budget_layers(root,plan,record,cases,extra))
    if plan['output_contract']=='daily_sensible_reference_v1':
        from daily_reference import record_key
        extra['daily_record_sha256']=record_key(record)
    return dict(**extra,**thermal_summary(plan,record),created=now(),id=ident,record_id=record['id'],plan_sha256=checksum,case_count=len(cases),reusable=len(cases)-needed,
        needs_compute=needed,invalid_cache=sum(c['cache_invalid'] for c in cases),cases=cases,groups=estimates,
        unknown_estimate_cases=unknown,excluded_history=excluded,serial_seconds=serial,
        ideal_parallel_seconds=ideal,assumed_parallel=lanes,additional_retained_bytes=retained,cpu=cpu,
        peak_extra_bytes=None if needed else 0,storage=known,policy=policy,machine=machine,existing_counts=counts,
        queue_running=sum(j['status']=='running' for j in state['jobs']),
        queue_pending=sum(j['status']=='pending' for j in state['jobs']),
        basis='同建筑、材料、工况、数值配置、运行模式、时段、步长、引擎、执行程序及输出约定；至少 3 个不同结果，跨地点的实测范围。',
        limits=['耗时范围是历史观测，不是置信区间；理想并行值忽略排队、资源等待和并行减速，不是完成时间承诺。',
                '已准备输入已经占用当前磁盘；执行模型副本仅是确定的新增文件量，不包含输出与日志，不能作为完整预算。',
                '保留量按完整算例目录实测；采样空间参考按各算例历史采样最大值相加，保留结束后目录。它不是同时运行峰值或容量保证，也不按并行数简单乘除。',
                '采样参考要求至少 3 个同类已接受结果且观测覆盖合格；少量样本仅作参考。5 秒采样可能漏过瞬时峰值。',
                '预算只读；提交和派发时重新核验。已有批次的复用/需算是当前输入的重提预算，不会重新排队。'])
