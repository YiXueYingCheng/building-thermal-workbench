"""Read-only question coverage. No solver, submissions or cross-result unions."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode
import sqlite3
import time

import execution_inputs as ex
from execution_queue import bound_case
from foundation import digest, owned, read_json, sha
import g58_check
import g58_planning as gp
import g58_results as results
from g58_outputs import _norm
from history_locations import workspace_path
from reference_readiness import frozen_batch
import result_timeline as tl
from result_timeline import require


_RATES = ('Timestep', 'Hourly', 'Daily', 'Monthly')
_SQL = dict(zip(_RATES, ('Zone Timestep', 'Hourly', 'Daily', 'Monthly')))
_GRAIN = dict(zip(_RATES, ('step', 'hour', 'day', 'month')))
# Automatic discovery budget only. The normal result viewer has its own
# deadline, not this SQL file-size limit. Always offer its explicit entry.
_AUTO_SQL_BYTES = 64*1024**2
_ERRORS = (ValueError, KeyError, TypeError, OSError, sqlite3.Error, IndexError, AttributeError, OverflowError)


def _candidates(root, base):
    """Only the saved revision and its explicitly attributed, single-case probes."""
    # Every reuse alias points to a passed owner. Visit the actual owner only,
    # so an alias cannot import a result from a different saved revision.
    path = root / 'data/execution/queue.sqlite'
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        query = """WITH original AS (
            SELECT id FROM batches WHERE json_extract(plan,'$.record_id')=?
                                     AND json_extract(plan,'$.revision')=?)
            SELECT b.id,b.review,b.plan,b.checksum,j.idx,j.status,j.identity,j.result_sha256,j.result,
                   b.id IN original AS direct_source
            FROM batches b JOIN jobs j ON b.id=j.batch
            WHERE j.status='passed' AND
              (b.id IN original OR json_extract(b.plan,'$.probe_derivation.source.batch') IN original)
            ORDER BY direct_source DESC,b.created DESC,j.idx"""
        for row in db.execute(query, (base['id'], base['revision'])):
            yield dict(row)


def _physical_record(record):
    # The archived run may have additional wall sensors on the same revision.
    # Keep all other settings, including any material, weather and control bindings.
    execution = dict(record['execution'])
    execution.pop('wall_observations', None)
    return dict(record, execution=execution)


def _lineage(base, record, plan, case, anchor):
    if anchor is None:
        require(_physical_record(base) == _physical_record(record), '原方案版本或冻结工况不同。')
        return
    parent = record['provenance']
    probe = plan.get('probe_derivation', {})
    require(all(isinstance(p,dict) and isinstance(p.get('source'),dict)
                and type(p['source'].get('index')) is int and type(p.get('revision')) is int
                for p in (probe, parent.get('probe_source')))
            and type(parent.get('parent_revision')) is int and type(anchor['ref'].get('index')) is int
            and (parent.get('parent_id'),parent.get('parent_revision')) == (base['id'],base['revision'])
            and parent.get('probe_source') == probe and probe.get('source') == anchor['ref']
            and probe.get('revision') == base['revision'] and probe.get('model_sha256') == anchor['model']
            and all(probe.get(k)==case[k] for k in ('period','step_minutes','mode'))
            and record['factors'] == base['factors'] and record['numerics'] == base['numerics']
            and parent['snapshot_id'] == base['provenance']['snapshot_id']
            and plan['case_count'] == 1 and not plan.get('site_recalculation'),
            '补测未对应原版本、原批次和原模型。')
    require(anchor['physical'] == case['physical_digest'] and anchor['dependencies'] == case['dependencies']
            and anchor['observer'] == case.get('warmup_observer')
            and anchor['engine'] == plan['engine'] and anchor['engine_files'] == plan['engine_files']
            and (not anchor['observer'] or anchor['observer_sha']==ex.observer_checksum(plan['code_hashes'])),
            '补测的物理模型、预热、引擎、气象或作息不一致。')


def _identity(root, catalog, record, plan, case, folder):
    f = record['factors']
    site, = f['scope']['site_ids']
    require((case['site_id'],case['mode'],case['period'],case['step_minutes']) ==
            (site,f['condition']['operation']['mode'],f['scope']['period'],record['numerics']['step_minutes'])
            and not plan.get('site_recalculation'), '地点、工况、时段或求解步长不同。')
    require(plan['engine'] in plan['engine_files'] and plan['engine_files']==record['numerics']['engine_files']
            and case['dependencies'][case['weather']]==catalog['sites'][site]['weather']['sha256'],
            '引擎或气象与登记不一致。')
    inputs = root/'data/model-inputs'
    package = owned(inputs/plan['bundle_id'],inputs)
    require(sha(package/'manifest.json') == plan['bundle_sha256'], '原输入清单已变化。')
    manifest = read_json(package/'manifest.json')
    require(manifest['id'] == plan['bundle_id'] and manifest['identity']['record'] == digest(record)
            and manifest['record_id']==record['id'] and manifest['revision']==record['revision']
            and manifest.get('probe_derivation')==plan.get('probe_derivation'),
            '原输入和保存版本不一致。')
    from g59e_scope import input_row
    entry = input_row(manifest,case)
    require(all(entry.get(k)==case[k] for k in ('site_id','mode','period','step_minutes')),
            '原输入与运行范围不同。')
    registered = catalog.get('ordinary_buildings', {}).get(f['building']['id'])
    if entry.get('source_model'):
        require(registered, '原建筑的登记快照已缺失。')
    if not plan.get('probe_derivation'):
        require(manifest['engine_files']==plan['engine_files']
                and set(case['dependencies'].values()) <= {r['sha256'] for r in manifest['verified_sources']},
                '原始输入缺少对应的引擎、天气或作息记录。')
    if registered:
        require(registered['snapshot_id']==record['provenance']['snapshot_id']
                and registered['numerics']['engine_files']==plan['engine_files']
                and (not entry.get('source_model') or
                     entry['source_model']['sha256']==registered['models'][case['mode']]['sha256']),
                '原建筑或引擎的登记快照已变化。')
    model_path = owned(folder/case['model_file'],folder)
    require(sha(model_path)==case['model_sha256'], '冻结模型已变化。')
    observer_sha = None
    if case.get('warmup_observer'):
        observer_sha = ex.observer_checksum(plan['code_hashes'])
        require(sha(folder/'wb_warmup.py')==observer_sha, '冻结预热记录程序已变化。')
    return dict(physical=case['physical_digest'], dependencies=case['dependencies'],
                engine=plan['engine'], engine_files=plan['engine_files'], model=case['model_sha256'],
                observer=case.get('warmup_observer'), observer_sha=observer_sha)


def _validate_run(root, model, raw, case, identity, anchor):
    require(not raw.get('scientific_review') and not raw.get('acceptance_scope')
            and not raw.get('warmup_diagnostic'), '附说明采用或预热复核结果需要单独核对用途。')
    require(digest({k:v for k,v in model.items() if not k.startswith('Output')})==identity['physical'],
            '实际物理模型与冻结身份不符。')
    identity['without_variables']=digest({k:v for k,v in model.items() if k!='Output:Variable'})
    require(not anchor or anchor['without_variables']==identity['without_variables'],
            '补测与原执行模型之间存在记录变量以外的变化。')
    if identity['observer']:
        probe = dict(model)
        probe['Output:Variable'] = dict(model['Output:Variable'])
        require(model.get('PythonPlugin:Instance') == ex.OBSERVER
                and ex.configure_warmup_record(probe)==identity['observer'], '实际预热设置不同。')
        observers = [(p,h) for p,h in raw['artifacts'].items() if Path(p).name=='wb_warmup.py']
        require(len(observers)==1 and observers[0][1]==identity['observer_sha']
                and ex.observer_checksum(raw['execution_revision']['code_hashes'])==identity['observer_sha']
                and sha(tl.path_checked(root,observers[0][0]))==identity['observer_sha'],
                '实际预热记录程序不一致。')
    else:
        require(not model.get('PythonPlugin:Instance'), '缺少原预热程序的登记。')
    require(all(v['file_name'] in case['dependencies'] for v in model.get('Schedule:File',{}).values()),
            '外部作息没有冻结登记。')


def _available(rows):
    by_key = defaultdict(list)
    for r in rows:
        if r['IsMeter']==0:
            by_key[_norm(r['Name']),_norm(r['KeyValue']),r['ReportingFrequency']].append(r)
    return by_key


def _pick(row, columns, declared):
    n, k, _ = g58_check._label(row)
    target = row['reporting_frequency']
    for rate in reversed(_RATES[:_RATES.index(target)+1]):
        items = columns.get((n,k,_SQL[rate]))
        if not items:
            if (n,k,rate.casefold()) in declared or (n,'*',rate.casefold()) in declared:
                return None, '原模型申请了该频率，但结果缺列。'
            continue
        if len(items)!=1:
            return None, '原记录中同名列重复。'
        r = items[0]
        if (r.get('ScheduleName') or r['Units']!=row['unit']
                or r['Type']!=('Sum' if row['unit']=='J' else 'Avg')):
            return None, '单位、统计方式或记录时段不符。'
        return (rate,r['ReportDataDictionaryIndex']), ''
    return None, '原结果没有该项或只保留了更粗的汇总。'


def _url(ref, item, case, choices, *, whole=False):
    date = '%02d-%02d' % tuple(case['period'][:2])
    args = dict(panel='case',section='result',**ref)
    group, field = item['group'], item['field']
    grain = _GRAIN[item['reporting_frequency']]
    metric = dict(t='T',rh='RH',w='W',command='mode',zh='zh',zc='zc',sh='sh',sc='sc',
                  lh='hl',lc='sl').get(field)
    room = results._zone_id(item['zone']) if group in ('comfort','actions','roof') else 'building'
    if whole and group in ('sensible','supply'):
        metric = 'zt' if group=='sensible' else 'st'
    chosen = choices.get((metric,room,grain))
    if chosen and chosen['frequency']==_SQL[item['saved']] and item['sql_id'] in chosen['dictionary_ids']:
        args.update(thermal=1,metric=metric,grain=grain)
        if room!='building':
            args.update(room=room)
        if grain in ('step','hour'):
            args.update(day=date)
    else:
        # The object explorer requires the whole saved month for Monthly.
        end = '%02d-%02d' % tuple(case['period'][2:]) if item['saved']=='Monthly' else date
        args.update(explorer=1,variables=item['sql_id'],start=date,end=end)
        if item['status']=='derived' and grain in ('hour','day') and (
                grain!='hour' or case['step_minutes']<60):
            args.update(bin=grain)
    return '/?' + urlencode(args)


def _counts(items):
    return dict(total=len(items), **{key:sum(i['status']==key for i in items)
                                    for key in ('direct','derived','missing')})


def _groups(items):
    groups = {}
    for item in items:
        groups.setdefault(item['group'],{}).setdefault(item['field'],[]).append(item)
    out=[]
    for group, by_field in groups.items():
        fields=[]
        for field, rows in by_field.items():
            first = rows[0]
            fields.append(dict(field=field, label=first['label'], frequency=first['reporting_frequency'],
                **_counts(rows), saved=sorted({r['saved'] for r in rows if r.get('saved')}),
                href=next((r['href'] for r in rows if r.get('href')),None),
                reason=next((r['reason'] for r in rows if r.get('reason')),'')))
        out.append(dict(group=group, fields=fields, **_counts([i for v in by_field.values() for i in v])))
    return out


def _coverage(root, db, env, raw, meta, model, rows, case, spec, contract, ref):
    # requests may append declarations. Use a separate map and verify only against
    # the untouched executed model and its registered SQL, never against this copy.
    trial = dict(model)
    trial['Output:Variable'] = dict(model['Output:Variable'])
    plan = gp.requests(trial, spec, case['mode'], case['period'], case['step_minutes'])
    items = plan['requests']
    columns = _available(rows)
    declared = {g58_check._label(v) for v in model['Output:Variable'].values()}
    verify = {}
    _, choices = results._inventory(raw,meta,model,rows)
    for item in items:
        choice, why = _pick(item,columns,declared)
        item.update(status='missing',reason=why)
        if choice:
            rate, code = choice
            item.update(status='direct' if rate==item['reporting_frequency'] else 'derived',
                        saved=rate,sql_id=code)
            verify[code] = dict(item,reporting_frequency=rate)
            item['href'] = _url(ref,item,case,choices)
    not_applicable = 0
    if plan['missing'] and spec['frequencies'].get('actions'):
        dual = {results._norm(z) for z in results.dual_rooms(model, meta)}
        selected = {results._norm(z) for z in spec.get('zones', [])}
        not_applicable = len(dual & selected if selected else dual)
        require(not_applicable <= plan['missing'], '双设定点和启停指令的记录数量不一致。')
    for _ in range(plan['missing']-not_applicable):
        items.append(dict(group='actions',field='command',label='温控模式指令',reporting_frequency='Timestep',
                          status='missing',reason='未能确认逐步温控指令，不能由出力还原。'))
    if verify:
        g58_check.verify(db,case,model,list(verify.values()))
    sensible=[r for r in items if r['group']=='sensible']
    if sensible and all(r['status']!='missing' for r in sensible):
        grain = _GRAIN[spec['frequencies']['sensible']]
        selected = choices.get(('zt','building',grain))
        require(selected and {_SQL[r['saved']] for r in sensible}=={selected['frequency']},
                '整栋显热缺少可共同核查的记录频率。')
        if grain=='day' and selected['frequency'] in ('Zone Timestep','Daily'):
            points, origin = tl._building_days(root,db,env,raw,meta,rows,tl.systems(rows),1,raw['days'])
            require(not origin.get('warning') and selected['frequency']==origin['source_frequency'],
                    '原生日值与细时序存在差异，需要先核对。')
            require(len(points)==raw['days'], '显热逐日记录缺日。')
    main = contract==ex.OUTPUT_CONTRACT or contract==case.get('output_contract',ex.OUTPUT_CONTRACT)
    if contract==ex.ENVELOPE and case.get('probe_requirements'):
        import output_tiers
        expected=output_tiers._requirements(model,case,'envelope',None)
        main = (case['probe_requirements']==expected and bool(raw.get('probe_data'))
                and output_tiers.verify(db,env,case,expected)==raw['probe_data'])
    counts=_counts(items)
    ready=bool(items and main and not counts['missing'])
    reason=('同一份原结果可满足当前查看范围。' if ready else
            '主记录档位未覆盖，不能免算。' if not main else '原结果仍缺部分指标，未拼接其他批次。')
    links = [r for r in items if r.get('href')]
    preferred = next((r for r in links if r['field'] in ('zh','t','outside')),None)
    href = (_url(ref,preferred or links[0],case,choices,whole=True) if links else
            '/?'+urlencode(dict(panel='case',section='result',**ref,thermal=1)))
    return dict(**counts,not_applicable=not_applicable,href=href,groups=_groups(items),main_covered=main,can_skip=ready,reason=reason)


def _empty(state, reason, *, deferred=None, issues=None):
    return dict(state=state, reason=reason, can_skip=False, total=0, direct=0, derived=0, missing=0,
                groups=[], best=None, sources=[], deferred=deferred or [], issues=issues or [], new_simulations=0)


def stock(root,store,catalog,body):
    """Answer a viewing question only. Never an execution cache or a submission."""
    root=Path(root).resolve()
    require(type(body.get('revision')) is int, '请明确保存版本。')
    include_large=body.get('include_large',False)
    require(type(include_large) is bool,'请明确是否主动核对大型原库。')
    base=store.get(body['id'],body['revision'])
    require(digest(base)==body['source'], '方案已变化，请重新打开。')
    if body.get('selection') and gp.changed(base,catalog,body['selection'])!=base['factors']:
        return _empty('changed','温控或作息有变化，请按新工况重新核对。')
    spec=gp.params(body.get('thermal'))
    if not spec:
        return _empty('empty','尚未选择要核对的附加指标。')
    contract=body['contract']
    ex.validate_output(base,contract)
    mode=base['factors']['condition']['operation']['mode']
    if len(base['factors']['scope']['site_ids'])!=1 or mode not in ('controlled','natural'):
        return _empty('scope','本次涉及多个地点或运行模式，需要逐算例核对。')
    if mode=='natural' and set(spec['frequencies']).intersection(gp.LOADS):
        return _empty('scope','自然室温不提供主动冷热输出。')
    anchors, sources, deferred, issues, read_sql = {}, [], [], [], set()
    for row in _candidates(root,base):
        checking_large=False
        try:
            plan, record, folder = frozen_batch(row,root)
            case=bound_case(plan,row)
            anchor=None
            if not row['direct_source']:
                parent=plan['probe_derivation']['source']
                anchor=anchors.get((parent['batch'],parent['index']))
                require(anchor is not None, '补测缺少已核对的原始批次。')
            _lineage(base,record,plan,case,anchor)
            identity=_identity(root,catalog,record,plan,case,folder)
            ref=dict(batch=row['id'],index=row['idx'],sha=row['result_sha256'])
            source=dict(**ref,name=plan['record_name'],record_id=record['id'],revision=record['revision'],
                        city=case['city'],period=case['period'],step_minutes=case['step_minutes'],
                        physical_digest=identity['physical'])
            identity['ref']=dict(batch=ref['batch'],index=ref['index'],sha256=ref['sha'])
            size=None
            hold=''
            if not workspace_path(root,row['result']).is_relative_to(root):
                hold='外部原件未自动读取。'
            else:
                registered=tl.registered_source(root,row['id'],row['idx'],time.monotonic()+15)
                require(registered[0]['result_sha256']==ref['sha'] and not registered[2],
                        '结果变化或采用用途受限。')
                sql,size=registered[4],registered[6][0]
                if not sql.is_relative_to(root):
                    hold='外部原库未自动读取。'
                elif size>_AUTO_SQL_BYTES and not include_large:
                    hold=f'原库 {size/1024**2:.1f} MiB，超过自动核对范围，尚未读取。'
            if anchor and anchor.get('deferred'):
                hold+='补测所依据的原批次仍待核对。'
            if hold:
                href='/?'+urlencode(dict(panel='case',section='result',**ref,thermal=1))
                deferred.append(dict(**source,href=href,bytes=size,reason=hold+'请主动核对或打开原结果。'))
                if row['direct_source']:
                    anchors[row['id'],row['idx']]=dict(identity,deferred=True)
                continue
            if sql in read_sql:
                continue
            read_sql.add(sql)
            checking_large=size>_AUTO_SQL_BYTES
            with results._source(root,**ref) as (db,env,raw,meta,model,dates,rows):
                require(meta['plan_sha256']==row['checksum'] and meta['sql_sha256']==registered[5],
                        '原批次或明细登记发生变化。')
                require((meta['source_batch'],meta['source_index'])==(row['id'],row['idx']), '原执行与所选版本不符。')
                _validate_run(root,model,raw,case,identity,anchor)
                view=_coverage(root,db,env,raw,meta,model,rows,case,spec,contract,ref)
            if row['direct_source']:
                anchors[row['id'],row['idx']]=identity
            sources.append(dict(**source,**view,sql_sha256=meta['sql_sha256'],
                                model_sha256=meta['model_sha256'],layer_history=meta['layer_history']))
        except _ERRORS as e:
            if checking_large:
                href='/?'+urlencode(dict(panel='case',section='result',**ref,thermal=1))
                deferred.append(dict(**source,href=href,bytes=size,reason='原库核对未完成。'+str(e)))
            issues.append(str(e))
    issues=list(dict.fromkeys(issues))
    pending=f'另有 {len(deferred)} 份登记结果尚未核查，请先打开原结果核对，再决定是否补算。'
    if not sources:
        if deferred:
            return _empty('unknown',pending.removeprefix('另'),deferred=deferred,issues=issues)
        return _empty('unknown' if issues else 'none', issues[0] if issues else '未查到同一保存版本已核验的原结果。',
                      issues=issues)
    best=max(sources,key=lambda x:(x['can_skip'],x['direct']+x['derived'],x['direct']))
    state='ready' if best['can_skip'] else ('unknown' if deferred else 'partial')
    return dict(state=state, best=best,sources=sources,deferred=deferred,issues=issues,new_simulations=0,
                reason=pending if state=='unknown' else best['reason'],
                **{k:best[k] for k in ('can_skip','total','direct','derived','missing','groups')})
