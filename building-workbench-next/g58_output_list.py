"""Read-only view of the output requests that would reach one site's input models.

The model, control and output writers remain authoritative. This module never
submits, writes a model, guesses values from a result, or expands wildcards
into a claim that a run has already returned a particular object.
"""
import json
from collections import defaultdict
from pathlib import Path

import execution_inputs as ex
import g58_planning as plan
import stack_response as layers
import wall_observations as walls
from foundation import canonical, digest
from workspace_setup import engine_files
from g58_planning import require
from model_adapter import VerifiedReader, compile_case


def _sig(key, name, frequency):
    return (key or '*').strip().casefold(), name.strip().casefold(), frequency.casefold()


def _signature(row):
    return _sig(row.get('key_value'), row['variable_name'], row.get('reporting_frequency', 'Hourly'))


def _index(rows):
    lookup = defaultdict(list)
    for uid, row in rows.items():
        lookup[_signature(row)].append(uid)
    return lookup


def _cover(index, key):
    return index.get(key, []) + ([] if key[0] == '*' else index.get(('*', *key[1:]), []))


def _count(frequency, period, step):
    if frequency == 'RunPeriod':
        return 1
    return plan.expected_count(frequency, period, step) if frequency in plan.FREQUENCIES else None


def _surfaces(model):
    found = {}
    for key, row in model.get('BuildingSurface:Detailed', {}).items():
        zone = row.get('zone_name') or model.get('Space', {}).get(row.get('space_name'), {}).get('zone_name')
        if zone:
            found[key] = zone
    return found


def _prior_points(base, zones, stack, contract):
    """Only still applicable, identical observations of the saved revision count as retained."""
    saved = base['execution']
    config = saved.get('wall_observations') or {}
    fixed = set()
    for point in config.get('points', []):
        wall = point['wall']
        if wall not in zones or point.get('zone', zones[wall]) != zones[wall]:
            continue
        for key in point['fields']:
            if key in walls.METRICS:
                obj = zones[wall] if key == 'air' else wall
                for rate in (config['frequency'], 'Monthly', 'RunPeriod'):
                    fixed.add(_sig(obj, walls.METRICS[key][0], rate))
    for item in stack:
        if any(all(choice[k] == item[k] for k in ('wall', 'layer', 'sha256'))
               for choice in saved.get('stack_response', [])):
            for _, obj, name in layers.signals(item):
                rates = ['Timestep', 'Monthly', 'RunPeriod'] if contract == 'timeseries_timestep_v1' else ['Timestep']
                for rate in rates:
                    fixed.add(_sig(obj, name, rate))
    return fixed


def _intent(spec, model, mode, period, step, report):
    """Recover contributors dropped by the execution writer's cross-group de-duplication.

    Replay only the request matching on the already prepared in-memory declarations.
    The authoritative, single combined request above is the one that must reach EP.
    """
    if not spec:
        return
    rates = spec['frequencies']
    if len(rates) == 1:
        yield from report['requests']
        return
    # A separate dictionary prevents the explanatory pass modifying the final model.
    view = dict(model)
    view['Output:Variable'] = model['Output:Variable'].copy()
    seen = set()
    for group, rate in rates.items():
        if mode == 'natural' and group in plan.LOADS:
            continue
        part = plan.requests(view, dict(spec, frequencies={group: rate}), mode, period, step)
        require(not part['new_ids'], '分项清单和实际输入不一致，请重新核对选择。')
        for row in part['requests']:
            seen.add(_signature(row))
            yield row
    require(seen == {_signature(r) for r in report['requests']}, '分项与合并清单不一致。')


_FIXED = {'inside': '内表面温度', 'outside': '外表面温度', 'air': '房间室温', 'inward': '内表面导热流密度'}
_STACK = dict(inside='层内侧节点温度', outside='层外侧节点温度', face='表面朝向状态', state='热阻状态')
_STAGES = ('main', 'layer', 'fixed', 'envelope', 'extra', 'warmup')


def _inventory(model, base, stages, stack, fixed, envelope, spec, report, case, contract):
    period, step = case['period'], case['step_minutes']
    zones = _surfaces(model)
    saved = _prior_points(base, zones, stack, contract)
    declarations = model['Output:Variable']
    lookup = _index(declarations)
    main = _index({uid: declarations[uid] for uid in stages['main']})
    covered = {_sig(x['key'], x['name'], 'Timestep') for x in envelope}
    selected = {}
    linked = defaultdict(list)

    def origin_of(sig):
        if _cover(main, sig):
            return 'main'
        if sig in covered:
            return 'envelope'
        return 'saved' if sig in saved else 'new'

    def select(obj, name, rate, label, unit, zone, group, *, point='', layer=None):
        sig = _sig(obj, name, rate)
        if sig not in selected:
            ids = _cover(lookup, sig)
            require(ids and all(not declarations[uid].get('schedule_name') for uid in ids),
                    '未能确认完全覆盖所选范围，请核对 '+obj+' 的 '+label+'。')
            origin = origin_of(sig)
            # The same room temperature appears as both a comfort and a surface request.
            if name.casefold() == 'zone mean air temperature':
                label = '房间室温'
            selected[sig] = dict(object=obj, variable=name, frequency=rate, label=label,
                                 unit=unit, zone=zone, sources=[], origin=origin, ids=ids,
                                 count=_count(rate, period, step))
            for uid in ids:
                linked[uid].append(len(selected)-1)
        source = dict(group=group)
        if point:
            source['point'] = point
        if layer is not None:
            source['layer'] = layer
        sources = selected[sig]['sources']
        if source not in sources:
            sources.append(source)

    for item in stack:
        for field, obj, name in layers.signals(item):
            select(obj, name, 'Timestep', _STACK[field], 'C' if name.startswith(layers.NODE) else '',
                   zones.get(item['wall'], ''), 'layer', point=item['wall'], layer=item['layer'])
    for item in (fixed or {}).get('points', []):
        for field in item['fields']:
            name, unit = walls.METRICS[field]
            obj = item['zone'] if field == 'air' else item['wall']
            select(obj, name, fixed['frequency'], _FIXED[field], unit, item['zone'], 'fixed', point=item['wall'])
    if spec:
        rooms = defaultdict(list)
        for x in report['requests']:
            if x['group'] == 'roof' and x['field'] != 't' and x['key_value'] not in rooms[x['zone']]:
                rooms[x['zone']].append(x['key_value'])
        for x in _intent(spec, model, case['mode'], period, step, report):
            points = ['']
            if x['group'] == 'roof':
                points = rooms[x['zone']] if x['field'] == 't' else [x['key_value']]
                require(points, '相邻房间未找到对应表面，请重新核对。')
            for point in points:
                select(x['key_value'], x['variable_name'], x['reporting_frequency'], x['label'],
                       x['unit'], x['zone'], x['group'], point=point)

    items = list(selected.values())
    def partition(r):
        groups = {s['group'] for s in r['sources']}
        return bool(groups.intersection(plan.GROUPS)), bool(groups.intersection(('fixed','layer')))
    counts = dict(total=len(items), points=sum(r['count'] for r in items),
                  original=sum(r['origin'] != 'new' for r in items),
                  added=sum(r['origin'] == 'new' for r in items),
                  shared=sum(len(r['sources']) > 1 for r in items),
                  both=sum(all(partition(r)) for r in items),
                  once=sum(partition(r)[0] for r in items),
                  fixed=sum(partition(r)[1] for r in items))
    require(counts['once'] == report.get('count', 0) and
            counts['once'] + counts['fixed'] - counts['both'] == counts['total'],
            '选点清单和模型输出计数不一致。')
    raw = []
    owner = {uid:stage for stage in _STAGES for uid in stages[stage]}
    for uid, row in declarations.items():
        freq = row.get('reporting_frequency', 'Hourly')
        raw.append(dict(id=uid, object=row.get('key_value') or '*', variable=row['variable_name'],
                        frequency=freq, stage=owner[uid], selection=linked.get(uid, []),
                        origin=owner[uid] if owner[uid] in ('warmup', 'envelope') else origin_of(_signature(row)),
                        schedule=row.get('schedule_name') or '',
                        count=None if row.get('schedule_name') else _count(freq, period, step)))
    meters = {k:v for k,v in model.items() if k.startswith('Output:Meter') and v}
    for kind, bucket in meters.items():
        for uid, row in bucket.items():
            rate = row.get('reporting_frequency', 'Hourly')
            raw.append(dict(id=uid, object=kind, variable=row.get('key_name') or uid,
                            frequency=rate, stage='meter', origin='meter', count=_count(rate,period,step),
                            selection=[], schedule=''))
    return dict(selected=items, counts=counts, declarations=raw, variables_sha256=digest(declarations),
                step=step, period=period, meters=sum(len(v) for v in meters.values()))


def _source_requests(inventory, original):
    """Tag source-file requests by identity, even when a platform wildcard already covers one."""
    def norm(value): return (value or '').strip().casefold()
    rows = inventory['declarations']
    buckets = defaultdict(dict)
    for row in rows:
        bucket = row['object'] if row['stage']=='meter' else 'Output:Variable'
        obj = '*' if row['stage']=='meter' else norm(row['object']) or '*'
        key = (bucket, norm(row['variable']), norm(row['frequency']), norm(row['schedule']))
        buckets[key].setdefault(obj, row)
    variables = meters = missing = 0
    for kind, values in original.items():
        is_meter = kind.startswith('Output:Meter')
        if kind != 'Output:Variable' and not is_meter: continue
        for uid, item in values.items():
            if is_meter: meters += 1
            else: variables += 1
            obj = '*' if is_meter else norm(item.get('key_value')) or '*'
            name = item.get('key_name',uid) if is_meter else item['variable_name']
            key = (kind, norm(name), norm(item.get('reporting_frequency') or 'Hourly'), norm(item.get('schedule_name')))
            matches = buckets.get(key,{})
            found = matches.get(obj) or matches.get('*')
            if found is None: missing += 1
            else: found['from_file'] = True
    inventory['from_file'] = dict(variables=variables, meters=meters, missing=missing)


def _side(base, record, catalog, contract, site, mode, spec, *, on_model=None):
    reader = VerifiedReader(catalog)
    model, audit = compile_case(record, site, catalog, reader, operation_mode=mode)
    # Some old fixed templates cannot take an operation override. A controlled
    # model must never acquire a natural-temperature label merely by request.
    if mode == 'natural':
        require(audit.get('mode') == 'natural', '此模型尚未确认能关闭空调，不能作为自然室温算例。')
    step = record['numerics']['step_minutes']
    if step != base['numerics']['step_minutes']:
        values = list(model.get('Timestep', {}).values())
        require(len(values) == 1 and values[0].get('number_of_timesteps_per_hour') == 60 // step,
                '生成输入的求解步长与本次选择不一致，请核对模型。')
        ex.check_condfd_step(audit, ex.condfd_step_scope(model))
    building = record['factors']['building']
    native_source = None
    if building.get('definition_status') == 'checked_energyplus_import':
        ref = catalog['ordinary_buildings'][building['id']]['models']['controlled']
        native_source = reader.json(ref)
    reader.unchanged()
    period = record['factors']['scope']['period']
    # Mirror input_pipeline.primary / compact_write and the readback performed by
    # execution_inputs.bundle. Its ordered iteration assigns the NX_Output_* ids.
    # File relocations and spectral forcing do not change the output declarations.
    # Never invoke the solar run or any other engine from a read-only preview.
    row = dict(mode=mode, period=period, step_minutes=step)
    if spec:
        row['thermal_recording'] = plan.primary(model, audit, spec, record)
    model = plan.base_model(json.loads(canonical(model)), row)
    native_original = model
    if contract == ex.DAILY_CONTRACT:
        from daily_reference import prepare_model
        model = prepare_model(model)
    elif contract in ex.output_resolution.CONTRACTS:
        model = ex.output_resolution.prepare(model, contract)
    else:
        model = ex.compact_model(model)
    ex.retain_native(model, native_original, record)
    stages, assigned = {}, set()
    def mark(stage):
        stages[stage] = set(model.get('Output:Variable', {})) - assigned
        assigned.update(stages[stage])
    mark('main')
    choices = record['execution'].get('stack_response')
    stack = layers.configure(model, audit.get('material_application') or {}, choices, contract) if choices else []
    mark('layer')
    fixed = walls.attach(model, record, contract)
    mark('fixed')
    envelope = ex.add_envelope(model, row, record, contract) or []
    mark('envelope')
    report = plan.finalize(model, row) or {}
    mark('extra')
    notes = []
    try:
        engines = [p for p in engine_files(record, catalog) if Path(p).name.lower() == 'energyplus.exe']
    except ValueError:
        engines = []
    if len(engines) == 1:
        ex.add_warmup_observer(model, engines[0])
    else:
        notes.append('缺少唯一的引擎绑定，暂时不能确认预热核验附加项。')
    mark('warmup')
    if on_model is not None:
        # Internal evidence check against the exact preview, never serialized to the browser.
        on_model(model)
    inventory = _inventory(model,base,stages,stack,fixed,envelope,spec,report,row,contract)
    if native_source is not None:
        _source_requests(inventory,native_source)
        unmatched = inventory['from_file']['missing']
        if unmatched: notes.append(f'原文件有 {unmatched} 项请求未在本侧找到等效项，请先核对。')
    groups = []
    for key in plan.GROUPS:
        part = [r for r in report.get('requests', []) if r['group'] == key]
        if part:
            groups.append(dict(group=key,frequency=part[0]['reporting_frequency'],count=len(part),
                               added=sum(r['status']=='added' for r in part)))
    return dict(mode=mode, count=report.get('count',0), points=report.get('points',0),
                added=report.get('added',0), groups=groups, warnings=report.get('warnings',[])+notes,
                humidistats=len(model.get('ZoneControl:Humidistat',{})),
                dual=plan.dual_count(model), inventory=inventory)


def review(base, record, catalog, body, *, modes=None):
    sites = record['factors']['scope']['site_ids']
    site = body.get('preview_site', sites[0])
    require(site in sites, '地点不属于当前方案，请重新选择。')
    contract = body['contract']
    ex.validate_output(record, contract)
    spec = plan.params(body.get('thermal'))
    if modes is None:
        from g58_arrangement import run_modes
        modes = run_modes(record, body.get('include_natural'))
    require(contract != ex.DAILY_CONTRACT or modes == ['controlled'],
            '逐日参考只适用于温控算例，请在普通计算安排中追加自然室温。')
    require(not spec or modes != ['natural'] or not set(spec['frequencies']).intersection(plan.LOADS),
            '自然室温不能记录主动空调出力。')
    cases = [_side(base,record,catalog,contract,site,side,spec) for side in modes]
    names = [dict(id=s,name=catalog['sites'][s].get('name') or s) for s in sites]
    return dict(cases=cases, site=site, locations=len(sites), sites=names, new_simulations=0,
                revision=base['revision'], contract=contract)
