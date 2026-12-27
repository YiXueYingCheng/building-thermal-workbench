"""A material by exterior-wall design, based on immutable inputs and controlled loads."""
import copy

from calendar_library import stable_numbers
from component_library import Library, verify
from contracts import calculation_recipe, normalize
from design_purpose import comparison_use
from foundation import canonical, digest, loads, now
from inspection_io import reading
from pair_evidence import pin, source
from research_sets import require
import comparison_results as results


def records(store, base):
    with store.connect() as db:
        versions = [loads(r[0]) for r in db.execute(
            'SELECT payload FROM versions WHERE json_extract(payload,\'$.factors.building.id\')=? ORDER BY created DESC,revision DESC,id',
            (base['factors']['building']['id'],))]
    by_pin = {}
    for r in [base, *versions, *store.catalog['records'].values()]:
        if (r['factors']['building'] == base['factors']['building'] and
                r['provenance']['snapshot_id'] == base['provenance']['snapshot_id'] and
                r['provenance']['adapter'] == base['provenance']['adapter']):
            by_pin.setdefault((r['id'], r['revision']), r)
    return list(by_pin.values())


def installed(r):
    materials = r['factors']['materials']
    if not materials['applications'] and not materials['definitions']:
        return None
    ref = verify(materials.get('definition_reference'), 'material')
    expected = normalize({'factors': {'materials': {'definitions': [ref['content']]}}})
    require(len(materials['applications']) == 1 and normalize(r)['factors']['materials']['definitions'] ==
            expected['factors']['materials']['definitions'], '起始方案须采用一份可核对的已保存材料版本。')
    return ref


def inventory(store, base):
    from building_configuration import baseline, resolve
    from drawing_wall_scope import exterior_walls
    from g58_planning import base_record, compatible
    from model_adapter import VerifiedReader
    import ordinary_building
    # Validate the full thermal choice first. The legacy readers only resolve
    # wall ownership; fingerprints and all four targets keep the original record.
    compatible(base, store.catalog)
    geometry = base_record(base)
    reader = VerifiedReader(store.catalog)
    b = base['factors']['building']
    usage, model, _ = baseline(store.catalog, reader, b['id'])
    if ordinary_building.supported_source(base):
        _, effective = ordinary_building.resolve(geometry, store.catalog, usage)
        rooms = effective['rooms']
    else:
        require(base['provenance']['adapter'] == 'global_frozen_v011', '此建筑尚无可核对的外墙清单。')
        _, effective = resolve(geometry, store.catalog, usage)
        rooms = effective['rooms']
    walls = exterior_walls(model, {r['zone']: r['conditioned'] for r in rooms})
    require(walls and all(type(w['conditioned']) is bool for w in walls), '请核对外墙与空调房间的归属。')
    reader.unchanged()
    return [sorted(w['id'] for w in walls), sorted(w['id'] for w in walls if w['conditioned'])]


def materials(store, versions):
    rows = {r['sha256']: r for r in Library(store.root).all('material')}
    for version in versions:
        ref = version['factors']['materials'].get('definition_reference')
        if ref:
            rows[ref['sha256']] = verify(ref, 'material')
    return rows


def choices(store, base_pin):
    base = store.study_record(base_pin)
    first = installed(base)
    choices = materials(store, records(store, base))
    return dict(first=first['sha256'] if first else 'original', materials=[
        dict(key=r['sha256'], name=r['name'], revision=r['revision'], id=r['id']) for r in choices.values()])


def fingerprint(record, *, omit_step=False):
    recipe = calculation_recipe(normalize(record))
    f = recipe['factors']
    for item in [*f['materials']['applications'], *f['condition']['controls']]:
        if 'target_ids' in item:
            item['target_ids'] = sorted(item['target_ids'])
    if omit_step:
        recipe['numerics'] = {k:v for k,v in recipe['numerics'].items() if k != 'step_minutes'}
    return digest(stable_numbers(recipe))


def target(base, material, walls, all_walls):
    result = copy.deepcopy(base)
    f = result['factors']
    if material is None:
        f['materials'] = dict(definitions=[], applications=[])
        controlled_refs = {c.get('reference_id') for c in f['condition']['controls']}
        f['condition']['controls'] = []
        f['condition']['reference_runs'] = [r for r in f['condition']['reference_runs'] if r['id'] not in controlled_refs]
        return result
    require(walls, '此建筑没有符合范围的外墙。')
    if not f['materials']['applications']:
        # A bare wall carries no layer, orientation or initial state to transfer.
        raise ValueError('请选用已铺材料的起始方案，以确定层位、初始状态和控制。')
    previous = f['materials']['applications'][0]
    require(set(previous['target_ids']) <= set(all_walls), '起始方案还包含外墙以外的构件。')
    if set(walls) != set(previous['target_ids']):
        from drawing_wall_scope import select
        require(set(walls) <= set(previous['target_ids']), '起始方案未覆盖这些墙，缺少可沿用的逐墙设置。')
        active = {w for c in f['condition']['controls'] if c['mode']=='feedback' for w in c['target_ids']}
        result = select(result, all_walls, walls, sorted(active & set(walls)))
        result['numerics']['step_minutes'] = base['numerics']['step_minutes']
        f = result['factors']
    f['materials']['definition_reference'] = copy.deepcopy(material)
    f['materials']['definitions'] = [copy.deepcopy(material['content'])]
    f['materials']['applications'][0]['material_id'] = material['content']['id']
    return result


_STATUS = {'passed':'核验通过', 'reused':'已复用', 'review':'待复核', 'failed':'执行失败', 'excluded':'来源待核对',
           'pending':'已排队', 'running':'计算中', 'cancelled':'已取消', 'interrupted':'已中断'}


def _candidate(store, r, sid, option, case):
    """Keep the batch visible without exporting private evidence or unusable readings."""
    site = store.catalog['sites'][sid]
    status = case.get('status') or 'unknown'
    evidence = case.get('evidence') or {}
    key = option['id']
    identity = evidence.get('result_sha256') or case.get('identity') or digest(case)
    row = dict(source=key, identity=identity, name=option.get('name') or key, status=status,
               label=_STATUS.get(status, '待核对'), eligible=False, reason='', selected=False)
    if evidence.get('batch_id') == key and type(evidence.get('index')) is int and evidence['index'] >= 0:
        row['index'] = evidence['index']
        if status in ('passed','reused') and evidence.get('result_sha256'):
            row['detail'] = dict(batch=key, index=evidence['index'], site=sid, sha256=identity, pin=pin(r))
    if status not in ('passed', 'reused'):
        row['reason'] = case.get('choice_error') or row['label']+'，尚无可复用的核验结果'
    elif (case.get('mode') != 'controlled' or case.get('period') != r['factors']['scope']['period']
          or case.get('step_minutes') != r['numerics']['step_minutes'] or not site.get('eligible',True)
          or not case.get('weather_sha256') or case['weather_sha256'] != site['weather'].get('sha256')):
        row['reason'] = '已有结果的气象、时段或步长不符合本次要求'
    else:
        purpose = comparison_use(store.root, case)
        if purpose:
            row.update(purpose=purpose, label=purpose['label'])
            if not purpose['eligible']:
                row['reason'] = purpose['reason']
                return row
        loads = case.get('loads') or {}
        try:
            row['loads'] = {k:results.finite(loads[k]) for k in ('heating_kWh','cooling_kWh','total_kWh')}
        except (ValueError, KeyError, TypeError):
            row['reason'] = '已有结果缺少完整的供暖、制冷或合计需求'
        else:
            row['eligible'] = True
    return row


def _reading(row):
    return {k:row[k] for k in ('source','identity','detail','purpose','loads') if k in row}


def _check_aliases(rows):
    # Even a pinned batch cannot bypass the signed scope on the same result.
    held = {o['identity'] for o in rows if o.get('purpose') and not o['purpose']['eligible']}
    signed = {o['identity'] for o in rows if o.get('purpose') and o['eligible']}
    loads, conflicts = {}, set()
    for o in rows:
        if o['eligible'] and loads.setdefault(o['identity'], o['loads'])!=o['loads']:
            conflicts.add(o['identity'])
    for o in rows:
        if o['eligible'] and o['identity'] in conflicts:
            o.update(eligible=False, reason='同一结果指纹对应的读数不一致，请核对原批次。')
            del o['loads']
        elif o['eligible'] and o['identity'] in held:
            o.update(eligible=False, reason='同一结果有尚未核准本次用途的记录，仅供查阅。')
            del o['loads']
        elif o['eligible'] and o['identity'] in signed and not o.get('purpose'):
            o.update(eligible=False, reason='同一结果已有用途说明，请从带说明的原来源核对。')
            del o['loads']


def _distinct_readings(valid, rerun_sources):
    """A repeated reference or a verified, agreeing rerun does not add a new contrast."""
    hits = {}
    for row in valid:
        key = row['identity']
        if key not in hits or row.get('purpose'):
            hits[key] = row
    redundant = set()
    originals = {(o['source'],o['identity'],o['detail']['index']):o for o in valid if o.get('detail')}
    for identity, hit in hits.items():
        ref = rerun_sources.get(hit['source'])
        if not ref or not hit.get('detail'):
            continue
        parent = originals.get((ref['parent'],ref['result_sha256'],ref['index']))
        if parent and identity!=ref['result_sha256'] and hit['loads']==parent['loads']:
            redundant.add(identity)
    return {key:v for key,v in hits.items() if key not in redundant} or hits


def observations(store, r, index, expected, *, candidates=None, requested=None, edge_cases=None):
    """Resolve each site independently. Keep unselected history separate from readings."""
    options = results.choices(r, store.catalog, store.root, index)
    rerun_sources = {o['id']:o['rerun_source'] for o in options if o.get('rerun_source')}
    by_site = {sid:[] for sid in r['factors']['scope']['site_ids']}
    sites = store.catalog['sites']
    common = set()
    for option in options:
        if 'controlled' not in option['modes']:
            continue
        data, problem = source(r, options, option['id'], 'controlled', store.catalog, store.root)
        if problem:
            common.add(problem)
            continue
        for sid, case in (data or {}).get('cases', {}).items():
            if sid in by_site:
                row = _candidate(store, r, sid, option, case)
                by_site[sid].append(row)
                if edge_cases is not None and row['eligible']:
                    edge_cases[r['id'], r['revision'], sid, row['source'], row['identity']] = case
    ready, local, restricted = [], {}, {}
    for sid, rows in by_site.items():
        _check_aliases(rows)
        binding = expected.get(sid, (requested or {}).get(sid))
        if candidates is not None and rows:
            candidates[sid] = rows
        reasons = set()
        current = rows
        if binding is not None:
            current = [o for o in rows if o['source']==binding['source'] and o['identity']==binding['identity']]
            if len(current)!=1:
                reasons.add('保存时采用的结果未能复核，请检查原批次。')
                reasons.update(o['reason']+'如需改用其他来源，请新建设计并重新选择。'
                               for o in rows if o['source']==binding['source'] and o['status']=='excluded')
            if sid in expected:
                for o in rows:
                    o['bound'] = o in current
                    if o['eligible'] and not o['bound']:
                        reason = ('原批次的结果指纹已变化。' if o['source']==binding['source']
                                  else '本地点已绑定其他来源，不能自动替换。')
                        o.update(eligible=False, reason=reason)
                        del o['loads']
        held = [o for o in current if o.get('purpose') and not o['purpose']['eligible']]
        if held:
            restricted[sid] = [dict(site=sid, city=sites[sid]['name'], **_reading(o)) for o in held]
        valid = [o for o in current if o['eligible']]
        scoped = {o['identity'] for o in held+valid if o.get('purpose')}
        reasons.update(o['reason'] for o in current if o['reason'] and
                       (o['identity'] not in scoped or o['status'] not in ('passed','reused')))
        hits = _distinct_readings(valid, rerun_sources)
        if candidates is not None and valid and (reasons or held or len(hits)>1):
            reasons = {'同一地点有多条记录，请明确选择一份可用来源。'}
        elif len(hits)>1:
            reasons.add('同一地点有多份不同结果，须先核对来源')
        if common:
            for o in valid:
                o.update(eligible=False, reason='另有整批来源未能核验，请先核对。')
                del o['loads']
        if reasons:
            local[sid] = sorted(reasons)
        elif hits and not common:
            chosen = next(iter(hits.values()))
            chosen['selected'] = True
            ready.append(dict(site=sid, city=sites[sid]['name'], **_reading(chosen)))
    issues = dict(common=sorted(common), sites=local)
    if restricted:
        issues['restricted'] = restricted
    return ready, issues


def _source_choices(body, scope):
    choices = [{} for _ in range(4)]
    items = body.get('source_choices', [])
    require(isinstance(items, list), '请按格和地点选择来源。')
    for item in items:
        require(isinstance(item,dict) and set(item)=={'cell','site','source','identity'}
                and type(item['cell']) is int and 0<=item['cell']<4
                and all(isinstance(item[k], str) and item[k] for k in ('site','source','identity'))
                and item['site'] in scope['site_ids'], '来源选择的格号、地点或身份不符。')
        group = choices[item['cell']]
        require(item['site'] not in group, '同一格同一地点只能选择一份来源。')
        group[item['site']] = dict(source=item['source'], identity=item['identity'])
    return choices


def _check_selection(cell, requested):
    for site, choice in requested.items():
        require(any(o['site']==site and o['source']==choice['source'] and o['identity']==choice['identity']
                    for o in cell['observations']), '所选来源无法核验或不满足本次用途，请重新选择。')


def site_reading(cell, site):
    """Use the current preview for display, comparison and budget eligibility."""
    issues = cell.get('evidence_issues', {})
    problems = list(issues.get('common', ())) + issues.get('sites', {}).get(site, [])
    restricted = issues.get('restricted', {}).get(site, [])
    hit = next((o for o in cell['observations'] if o['site'] == site), None)
    return hit, restricted, problems


def preview(store, body, *, saved=None, editing=False, edge_cases=None):
    base = store.study_record(body['base'])
    selections = _source_choices(body, base['factors']['scope'])
    require(base['factors']['condition']['operation']['mode'] in ('controlled','both'), '这项对照需要温控冷热需求。')
    versions = records(store, base)
    refs = materials(store, versions)
    prior = saved['material_scope'] if saved else {}
    selecting = (saved and any(selections) and saved['base']==body['base']
                 and prior['other_material']==body.get('other_material'))
    if selecting:
        editing = False  # A source choice must not populate previously empty cells.
    bindings = prior.get('sources', [{} for _ in range(4)])
    require(isinstance(bindings,list) and len(bindings)==4 and all(
        isinstance(b,dict) and all(isinstance(ref,dict) and ref.get('source') and ref.get('identity')
                                  for ref in b.values()) for b in bindings), '保存的来源清单不完整。')
    if prior.get('other_snapshot'):
        ref = verify(prior['other_snapshot'], 'material')
        refs[ref['sha256']] = ref
    first = installed(base)
    require(first is not None, '请先选择已铺材料的起始方案；原墙可作为第二行。')
    keys = [first['sha256'], body.get('other_material')]
    require(keys[1] == 'original' or isinstance(keys[1], str) and keys[1] in refs, '请选择第二种材料版本。')
    require(keys[0] != keys[1], '请选择两种不同的材料版本。')
    wall_sets = inventory(store, base)
    require(not saved or wall_sets==prior['walls'], '建筑的逐墙范围发生变化，请重新预览。')
    pins = {}
    other_steps = {}
    for r in versions:
        pins.setdefault(fingerprint(r), []).append(r)
        other_steps.setdefault(fingerprint(r, omit_step=True), []).append(r)
    index = results.choice_index(store.root, {r['id'] for r in versions})
    memo = {}
    cells = []
    labels = []
    for row, key in enumerate(keys):
        material = refs.get(key)
        labels.append(material['name']+' · v'+str(material['revision']) if material else '原墙')
        for col, walls in enumerate(wall_sets):
            i = 2*row+col
            item = dict(pin=None, walls=walls if material else [], observations=[], notes=[], source_candidates={})
            cells.append(item)
            try:
                expected = target(base, material, walls, wall_sets[0])
            except ValueError as exc:
                item['status'] = str(exc)
                continue
            sig = fingerprint(expected)
            item['input'] = sig
            unchanged = saved and saved['base']==body['base'] and (row==0 or keys[1]==prior['other_material'])
            keep = saved and (not editing or unchanged or prior['inputs'][i]==sig)
            if col and cells[i-1].get('input')==sig:
                if keep:
                    origins = saved.get('cell_origins', {})
                    require(prior['inputs'][i-1]==prior['inputs'][i]==sig
                            and saved['cells'][i-1]==saved['cells'][i] and bindings[i-1]==bindings[i]
                            and origins.get(str(i-1))==origins.get(str(i)), '两格共用的版本、输入或来源不一致，请核对原设计。')
                require(all(selections[i-1].get(sid)==ref for sid,ref in selections[i].items()),
                        '共用格请从左格选择同一份来源。')
                cells[i] = dict(cells[i-1], shared=i-1)
                continue
            matches = pins.get(sig, [])
            if keep:
                require(prior['inputs'][i]==sig,'保存的逐墙输入已变化，请重新预览。')
                bound = saved['cells'][i]
                if not bound and matches and not editing:
                    item['status']='发现匹配方案，调整设计后可确认选用'
                    continue
                if bound:
                    matches = [r for r in matches if pin(r)==bound]
                    if not matches:
                        require(not editing, '已绑定的方案版本待核对，请检查原设计。')
                        item['status']='已绑定的方案版本待核对'
                        continue
            if not matches:
                alternatives = [r for r in other_steps.get(fingerprint(expected, omit_step=True), [])
                                if r['numerics']['step_minutes']!=base['numerics']['step_minutes']]
                steps = sorted({r['numerics']['step_minutes'] for r in alternatives})
                item['status'] = '缺匹配方案'
                if steps:
                    item['notes'].append('已有 '+'、'.join(map(str,steps))+' min 方案，本设计要求 '+str(base['numerics']['step_minutes'])+' min。')
                    for other in alternatives:
                        observations_, _ = observations(store, other, index, {})
                        if observations_:
                            item.setdefault('other_steps', []).append(dict(pin=pin(other), step=other['numerics']['step_minutes'],
                                sources=sorted({o['source'] for o in observations_})))
                continue
            found = []
            expected = bindings[i] if keep else {}
            require(all(sid not in expected or expected[sid]==ref for sid,ref in selections[i].items()),
                    '该地点已绑定来源，不能换用其他批次。')
            for r in matches:
                k = (r['id'],r['revision'],digest([expected,selections[i]]))
                if k not in memo:
                    candidates = {}
                    obs, issues = observations(store, r, index, expected, candidates=candidates,
                                               requested=selections[i], edge_cases=edge_cases)
                    memo[k] = obs, issues, candidates
                found.append((r,*memo[k]))
            ready = [x for x in found if x[1] or any(o['eligible'] for rows in x[3].values() for o in rows)]
            if len(ready)>1 and len({digest([x[1],x[3]]) for x in ready})>1:
                item['status']='有多份已核验来源，待选用'
                continue
            r, obs, evidence, candidates = (ready or [x for x in found if x[2].get('restricted')] or found)[0]
            notes = sorted(set(evidence['common']).union(*evidence['sites'].values()))
            item.update(pin=pin(r), name=r['name'], observations=obs, notes=notes, evidence_issues=evidence,
                        source_candidates=candidates)
            n = len(base['factors']['scope']['site_ids'])
            item['status'] = ('已有核验结果' if len(obs)==n else f'{len(obs)}/{n} 地点有核验结果' if obs
                              else '来源待核对' if notes else '用途待核对' if evidence.get('restricted')
                              else '已有方案，缺核验结果')
    for item, requested in zip(cells, selections):
        _check_selection(item, requested)
    if labels[0]==labels[1]:
        labels=[label+' · '+refs[key]['id'][-8:] for label,key in zip(labels,keys)]
    axes = [dict(name='材料版本', values=labels),dict(name='铺设范围', values=['全部外墙','空调房外墙'])]
    out = dict(base=pin(base), other_material=keys[1], axes=axes, cells=cells, wall_sets=wall_sets,
               step=base['numerics']['step_minutes'], same_scope=wall_sets[0]==wall_sets[1])
    # An original-wall run with another step can explain coverage without entering the paired comparison.
    alternate = []
    original = target(base, None, [], wall_sets[0])
    for other in other_steps.get(fingerprint(original, omit_step=True), []):
        step = other['numerics']['step_minutes']
        if step == out['step']:
            continue
        observed, issues = observations(store, other, index, {})
        for obs in observed:
            if not issues['common'] and not issues['sites'].get(obs['site']):
                alternate.append(dict(step=step, **obs))
    out['original_wall_references'] = alternate
    if selecting:
        out['source_updates'] = [selections[cell.get('shared',i)] for i,cell in enumerate(cells)]
    out['token']=digest(out)
    if body.get('action')=='confirm-material-scope':
        out['other_snapshot']=refs.get(keys[1])
    return out


def handle(store, body):
    from comparison_designs import save, ensure
    from theme_groups import valid_pin
    action = body['action']
    if action in ('preview-original-wall','confirm-original-wall'):
        return original_wall(store, body, action=='confirm-original-wall')
    if action == 'read-material-scope':
        with store.connect() as db:
            ensure(db)
            row = db.execute('SELECT payload FROM comparison_designs WHERE id=? AND revision=?',
                             (body.get('id'),body.get('revision'))).fetchone()
        require(row, '找不到这个保存版本。')
        saved = loads(row[0])
        require('material_scope' in saved,'该设计使用其他对照因素。')
        return preview(store, dict(base=saved['base'],other_material=saved['material_scope']['other_material']),
                       saved=saved)
    valid_pin(store, body.get('base'))
    if action == 'material-scope-options':
        return choices(store, body['base'])
    saved = None
    if body.get('expected_revision'):
        with store.connect() as db:
            ensure(db)
            row = db.execute('SELECT payload FROM comparison_designs WHERE id=? AND revision=?',
                             (body.get('id'), body['expected_revision'])).fetchone()
        require(row and type(body['expected_revision']) is int, '设计版本已变化，请重开设计。')
        saved = loads(row[0])
        require('material_scope' in saved, '该设计使用其他对照因素。')
    with reading():
        report = preview(store, body, saved=saved, editing=True)
    if action == 'preview-material-scope':
        return report
    require(action=='confirm-material-scope' and report['token']==body.get('token'), '输入或结果来源已变化，请重新预览后确认。')
    return save(store, dict(id=body.get('id'),name=body.get('name'),expected_revision=body.get('expected_revision'),
                            base=report['base'],axes=report['axes'],cells=[x['pin'] for x in report['cells']]),
                material_preview=report)


def prepare_site_budgets(store, body, progress=None):
    from input_pipeline import build_bundle
    from preparation_recovery import prepare
    from execution_inputs import load_review
    from calculation_budget import estimate
    site=body.get('site_id')
    report=handle(store,dict(action='read-material-scope',id=body.get('id'),revision=body.get('revision')))
    require(report['token']==body.get('token'),'设计或核验来源已变化，请重新查看地点缺项。')
    base=store.study_record(report['base'])
    scope=base['factors']['scope']
    require(isinstance(site,str) and site in scope['site_ids'],'所选地点不在本设计范围内。')
    weather=store.catalog['sites'][site]
    require(weather.get('eligible') and weather.get('weather',{}).get('sha256'),'所选地点缺少有效气象。')
    groups={}
    for i,c in enumerate(report['cells']):
        hit, restricted, problems = site_reading(c, site)
        if not c['pin'] or hit or restricted or problems:continue
        pin_=c['pin']
        key=(pin_['id'],pin_['revision'],c['input'])
        groups.setdefault(key,[]).append(i)
    require(groups,'该地点没有已绑定版本且可准备预算的缺项。')
    budgets=[]
    for index,((record_id,revision,_),cells) in enumerate(groups.items(),1):
        record=store.get(record_id,revision)
        def emit(**state):
            if progress:
                progress(stage=state['stage'],name=record['name'],index=index,total=len(groups))
        expected=(site,'controlled',scope['period'],report['step'])
        def case_scope(row):
            return (row['site_id'],row.get('mode') or record['factors']['condition']['operation']['mode'],
                    row['period'],row['step_minutes'])
        require(site in record['factors']['scope']['site_ids'] and record['factors']['scope']['period']==scope['period']
                and record['numerics']['step_minutes']==report['step'],'本格保存版本的地点、时段或步长已变化。')
        bundle=build_bundle(record,store.catalog,store.root,site_ids=[site],selected_mode='controlled',progress=emit)
        require(bundle['identity']['selected_site_ids']==[site] and len(bundle['cases'])==1
                and case_scope(bundle['cases'][0])==expected and bundle['cases'][0]['weather']['sha256']==weather['weather']['sha256'],
                '输入清单与所选地点的气象或计算条件不符。')
        emit(stage='核对冻结输入和预算')
        prepared=prepare(store.root,bundle['id'],store,dict(id=record_id,revision=revision))
        plan=load_review(store.root,prepared['id'],prepared['plan_sha256'])
        require(plan['case_count']==len(plan['cases'])==1 and case_scope(plan['cases'][0])==expected
                and plan['record_sha256']==digest(record),'冻结清单没有精确绑定单地点与保存版本。')
        case=plan['cases'][0]
        require(case['dependencies'][case['weather']]==weather['weather']['sha256'],'冻结气象与所选地点不符。')
        budget=estimate(store.root,plan,prepared['plan_sha256'])
        budgets.append(dict(pin=pin(record),name=record['name'],cells=cells,site_id=site,
            bundle_id=bundle['id'],bundle_sha256=plan['bundle_sha256'],review=prepared['id'],checksum=prepared['plan_sha256'],
            record_sha256=plan['record_sha256'],weather_sha256=weather['weather']['sha256'],model_sha256=case['model_sha256'],
            step=case['step_minutes'],period=case['period'],case_count=budget['case_count'],prepared_bytes=budget['storage']['prepared_bytes'],
            serial_seconds=budget['serial_seconds'],unknown_estimate_cases=budget['unknown_estimate_cases'],
            existing_batch=prepared['existing_batch'],reused=prepared['preparation_reused']))
    return dict(design=body['id'],revision=body['revision'],site_id=site,city=weather['name'],budgets=budgets)


def original_wall(store, body, confirm):
    ident, revision = body.get('id'), body.get('revision')
    require(type(revision) is int and type(body.get('cell')) is int and body['cell'] in (2,3),
            '请选择已保存设计中的原墙格。')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE' if confirm else 'BEGIN')
        row=db.execute('SELECT payload FROM comparison_designs WHERE id=? ORDER BY revision DESC LIMIT 1',(ident,)).fetchone()
        require(row,'找不到该设计。')
        design=loads(row[0])
        old=design.get('original_wall_action',{})
        if confirm and design['revision']==revision+1 and old.get('token') and old['token']==body.get('token'):
            return design
        spec=design.get('material_scope') or {}
        require(design['revision']==revision and spec.get('other_material')=='original'
                and design['cells'][2:]==[None,None],'原墙格或设计版本已更新，请重开设计。')
        base=store.study_record(design['base'])
        walls=inventory(store,base)
        require(walls==spec['walls'],'逐墙范围已变化，请重新预览设计。')
        material=installed(base)
        require(material and not base['factors']['materials'].get('legacy_construction_overrides'),
                '起始材料或额外构造覆盖需要单独核对。')
        expected=target(base,None,walls[0],walls[0])
        key=fingerprint(expected)
        require(spec['inputs'][2:]==[key,key],'两列的原墙输入与保存设计不一致。')
        apps=base['factors']['materials']['applications']
        controls=base['factors']['condition']['controls']
        require(all(c['application_id'] in {a['id'] for a in apps} for c in controls),
                '另有不属于该材料的控制，请单独核对。')
        bare=store.update_payload(base,dict(name=base['factors']['building']['name']+' · 原墙',
                                            factors=expected['factors']))
        require(fingerprint(bare)==key,'原墙版本与预览输入不一致。')
        existing=[v for v in records(store,base) if fingerprint(v)==key]
        chosen=existing[0] if existing else None
        report=dict(source=design['base'], source_name=base['name'], material=material['name'],
                    material_revision=material['revision'], walls=sorted({w for a in apps for w in a['target_ids']}),
                    controls=controls, building=base['factors']['building']['name'],
                    zones=base['factors']['building'].get('zones'),
                    scope=base['factors']['scope'],step=base['numerics']['step_minutes'],
                    name=bare['name'], existing=pin(chosen) if chosen else None)
        report['token']=digest([ident,revision,digest(base),key,report])
        if not confirm:return report
        require(report['token']==body.get('token'),'起始版本或已有原墙方案发生变化，请重新预览。')
        if chosen is None:chosen=store.insert_draft(db,base,bare)
        bound=pin(chosen)
        design['cells'][2:]=[bound,bound]
        origin=dict(kind='existing' if report['existing'] else 'derive',source=base['name'],source_version=design['base'],
                    bound=bound,name=chosen['name'],walls=report['walls'],controls=controls,material=material['name'])
        design.setdefault('cell_origins',{}).update({'2':origin,'3':origin})
        design.update(revision=revision+1,updated=now(),original_wall_action=dict(token=report['token'],bound=bound))
        db.execute('INSERT INTO comparison_designs VALUES(?,?,?)',(ident,revision+1,canonical(design)))
        return design
