"""Connect room controls, run-only recording choices and the two model preparation paths."""
from __future__ import annotations

import copy
import datetime as dt
import math
from pathlib import Path

from foundation import canonical, digest, sha
from g58_control import dual_count, validate_humidity
from usage_schedules import DAYS, NATIVE_DAYS

FIELD = 'thermal_control'
FREQUENCIES = {'Monthly', 'Daily', 'Hourly', 'Timestep'}
GROUPS = ('sensible', 'supply', 'comfort', 'actions', 'roof')
LOADS = ('sensible', 'supply', 'actions')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def objects(value):
    require(isinstance(value, list) and all(isinstance(s, str) and s.strip() for s in value)
            and len({s.casefold() for s in value}) == len(value), '对象清单为空、重复或格式有误，请重新选择。')
    return sorted(value)


def physical(op):
    return op.get(FIELD)


def effective_control(record):
    """Read the frozen, effective strategy without changing earlier record identity."""
    factors = record['factors']
    op = factors['condition']['operation']
    if op.get('mode') == 'natural':
        return None
    native = factors.get('building', {}).get('native_control')
    value = physical(op)
    if value is None:
        return copy.deepcopy(native)
    effective = copy.deepcopy(value)
    if native and ('humidity' not in value or value['humidity'] == {'mode':'inherit'}):
        effective['humidity'] = copy.deepcopy(native.get('humidity', {'mode':'inherit'}))
    return effective


def base_record(record):
    if FIELD not in record['factors']['condition']['operation']:
        return record
    r = copy.deepcopy(record)
    r['factors']['condition']['operation'].pop(FIELD)
    return r


def validate_control(op):
    if FIELD not in op:
        return
    t = op[FIELD]
    if isinstance(t,dict) and t.get('mode') == 'legacy':
        require(set(t)-{'humidity'} == {'mode','zones'} and op.get('mode') in ('controlled','both'),
                '启停设置需明确运行模式及房间。')
        if 'humidity' in t:
            validate_humidity(t['humidity'])
            require(t['humidity'] != {'mode':'inherit'}, '沿用启停原除湿设置时请勿指定其他参数。')
        objects(t['zones'])
        return
    require(isinstance(t, dict) and set(t) == {'mode', 'heating', 'cooling', 'humidity', 'availability', 'zones'}
            and t['mode'] == 'dual' and op.get('mode') in ('controlled', 'both'),
            '双设定点需明确上下限、时段、房间和控湿方式。')
    require(number(t['heating']) and number(t['cooling']) and t['heating'] < t['cooling'],
            '供暖下限必须低于制冷上限。')
    validate_humidity(t['humidity'])
    require(t['availability'] in ('inherit', 'always'), '请选择沿用可用时段或全天可用。')
    objects(t['zones'])


def _availability_days(value, native):
    """Old two-day templates use 'weekend' for both days. Copy before editing."""
    if native and isinstance(value, dict) and 'weekend' in value and 'sunday' not in value:
        return dict(value, sunday=copy.deepcopy(value['weekend']))
    return value


def room_defaults(record, catalog):
    b = record['factors']['building']
    src = catalog.get('ordinary_buildings', {}).get(b['id'])
    raw = (b.get('usage_profile') or {}).get('content') or (src or {}).get('usage')
    if not raw and catalog.get('global_bundle', {}).get('building_source'):
        from building_configuration import baseline
        raw = baseline(catalog)[0]
    native = bool((src or {}).get('native_control') or (raw or {}).get('calendar_basis') == 'native_source')
    days = NATIVE_DAYS if native else DAYS
    rows = []
    op = record['factors']['condition']['operation']
    for room in (raw or {}).get('rooms', []):
        z = room['zone']
        setpoints = dict(room.get('hvac') or {})
        setpoints.update((op.get('overrides') or {}).get(room['id'], {}))
        available = _availability_days(setpoints.get('available') or {}, native)
        hours = [v for key in days for v in available.get(key, [])]
        rows.append(dict(zone=z, id=room['id'], controlled=bool(room.get('conditioned') and setpoints),
                         active=bool(room.get('conditioned') and setpoints and (not hours or any(hours))),
                         thresholds=[setpoints.get(k) for k in ('low','heat','cool','high')],
                         hours={k:list(available[k]) for k in days} if all(len(available.get(k, [])) == 24 for k in days) else None,
                         always=bool(hours and all(hours))))
    return rows


def compatible(record, catalog):
    cond = record['factors']['condition']
    op = cond['operation']
    validate_control(op)
    if not physical(op):
        return
    src = catalog.get('ordinary_buildings', {}).get(record['factors']['building']['id'], {})
    if 'humidity' not in physical(op) or physical(op).get('humidity')=={'mode':'inherit'}:
        require(src.get('native_control'), '此选项需要原生建筑模型的温控设置。')
    if any(x.get('mode') == 'calendar' for x in cond.get('controls', [])):
        raise ValueError('改温控后需要重新核对光学日历的参考工况，原日历没有自动移用。')
    rows = room_defaults(record, catalog)
    if rows:
        ids = {r['zone'] for r in rows if r['active']}
        require(ids and set(physical(op)['zones']) <= ids, '选中房间没有可用空调，或可用计划全天为关。请核对房间配置。')


def options(record,catalog):
    rooms = room_defaults(record, catalog)
    src = catalog.get('ordinary_buildings', {}).get(record['factors']['building']['id'], {})
    env = src.get('envelope', {})
    faces = []
    if env:
        faces = [dict(name=k, zone=v['zone'], type=v['type']) for k,v in env.items()
                 if v.get('kind') == 'BuildingSurface:Detailed' and v.get('type') in ('Wall', 'Roof')
                 and v.get('boundary') == 'Outdoors']
    if not faces:
        from building_configuration import preview
        view = preview(base_record(record), catalog)
        for k,v in (view.get('envelope') or {}).items():
            if v.get('type') in ('Wall','Roof') and v.get('boundary') == 'Outdoors':
                faces.append(dict(name=k, zone=v['zone'], type=v['type']))
    result = dict(rooms=rooms, faces=sorted(faces,key=lambda f:(f['type']!='Roof',f['name'])),
                  record_sha256=digest(record), id=record['id'], revision=record['revision'])
    if src.get('native_control'):
        result['native_control'] = copy.deepcopy(src['native_control'])
    return result


def changed(record, catalog, selection):
    """Version physical changes only. The selection must not carry any unrelated editor changes."""
    require(isinstance(selection,dict) and set(selection)-{'schedule','legacy_humidity'}=={'mode','thermal','thresholds','zones','availability'},
            '请核对本次温控选择。')
    factors = copy.deepcopy(record['factors'])
    op = factors['condition']['operation']
    mode = selection['mode']
    require(mode in ('controlled','natural','both'), '运行模式不支持。')
    op['mode'] = mode
    op.pop(FIELD, None)
    native = catalog.get('ordinary_buildings', {}).get(factors['building']['id'], {}).get('native_control')
    if native:
        # This full selection replaces the previous native run overrides. A user
        # returning to the source must not retain a hidden custom availability.
        op.pop('overrides', None)
    selection_source = dict(record, factors=factors) if native else record
    thermal, thresholds = selection['thermal'], selection['thresholds']
    wet_override = 'legacy_humidity' in selection
    if wet_override:
        require(thermal is None and mode!='natural','启停除湿不能与双设定点或自然室温重复指定。')
        validate_humidity(selection['legacy_humidity'])
    if thermal:
        require(thresholds is None and not selection['zones'] and selection['availability']=='inherit','不能重复指定空调控制。')
        op[FIELD] = copy.deepcopy(thermal)
        validate_control(op)
        require(thermal['mode']=='dual','启停控制请提供四个启停温度。')
        if (native and native.get('mode')=='dual' and 'schedule' not in selection and
            not thermal['zones'] and thermal['availability']=='inherit' and
            all(thermal[k]==native.get(k) for k in ('heating','cooling')) and
            thermal['humidity'] in ({'mode':'inherit'},native.get('humidity'))):
            op.pop(FIELD)
    elif thresholds is not None or selection['availability']=='always' or 'schedule' in selection or wet_override:
        require(thermal is None and mode!='natural' and (thresholds is None or
                isinstance(thresholds,list) and len(thresholds)==4 and all(number(t) for t in thresholds)
                and thresholds[0] <= thresholds[1] < thresholds[2] <= thresholds[3]),
                '启停温度应按供暖启动、供暖停止、制冷停止、制冷启动排序。')
        require(selection['availability'] in ('inherit','always'), '空调时段不明确。')
        rows = [r for r in room_defaults(selection_source,catalog) if r['active']]
        zones = objects(selection['zones']) or [r['zone'] for r in rows]
        require(zones and set(zones)<={r['zone'] for r in rows}, '所选房间没有可用温控。')
        if native:
            require(thresholds is not None, '切换为启停温控时请确定四个启停温度。')
            op[FIELD] = dict(mode='legacy',zones=objects(selection['zones']))
        if wet_override and (native or selection['legacy_humidity'] is not None):
            op[FIELD] = dict(mode='legacy',zones=objects(selection['zones']),
                             humidity=copy.deepcopy(selection['legacy_humidity']))
        for room in rows:
            if room['zone'] not in zones:
                continue
            updates = {}
            if thresholds is not None and (native or thresholds != room['thresholds']):
                updates.update(zip(('low','heat','cool','high'),thresholds))
            if selection['availability']=='always' and not room['always']:
                updates['available']={k:[1]*24 for k in (NATIVE_DAYS if native else DAYS)}
            if updates:
                op.setdefault('overrides',{}).setdefault(room['id'],{}).update(updates)
    else:
        require(thermal is None and not selection['zones'] and selection['availability']=='inherit','温控方式与附加设置不一致。')
    if 'schedule' in selection:
        day=_availability_days(selection['schedule'],native)
        days=NATIVE_DAYS if native else DAYS
        labels='工作日、周六和周日' if native else '工作日、周末'
        require(mode!='natural' and selection['availability']=='inherit' and
                (not thermal or thermal['availability']=='inherit') and
                isinstance(day,dict) and set(day)==set(days) and
                all(isinstance(v,list) and len(v)==24 and
                    all((number(x) if native else type(x) is int) and x in (0,1) for x in v)
                    for v in day.values())
                and any(any(v) for v in day.values()),f'自定义作息需分别选择{labels}的可用小时。全天关闭请使用自然室温。')
        if native:
            # Imported schedules read as floating-point 0.0 / 1.0. Keep the
            # override identical to the browser's integer JSON representation.
            day={k:[int(x) for x in day[k]] for k in days}
        src=[r for r in room_defaults(selection_source,catalog) if r['active']]
        targets=objects(thermal['zones'] if thermal else selection['zones']) or [r['zone'] for r in src]
        require(targets and set(targets)<={r['zone'] for r in src},'指定房间没有可用空调。')
        for room in src:
            if room['zone'] in targets:
                op.setdefault('overrides',{}).setdefault(room['id'],{})['available']=copy.deepcopy(day)
    if factors!=record['factors'] and any(x.get('mode')=='calendar' for x in factors['condition'].get('controls',[])):
        raise ValueError('温控有变化，请先核对已有光学日历和参考工况。')
    compatible(dict(record,factors=factors),catalog)
    return factors


def save_version(store, catalog, body):
    from model_adapter import capability
    ident, rev = body['id'], body['revision']
    base = store.get(ident,rev)
    require(type(rev) is int and digest(base)==body.get('source'), '原方案已变化，请重新载入。')
    factors = changed(base,catalog,body['selection'])
    proposed = store.update_payload(base,dict(factors=factors))
    if proposed['factors']==base['factors']:
        return dict(id=ident,revision=rev,changed=False)
    head = store.get(ident)
    if head['revision']!=rev and head['factors']==proposed['factors'] and all(head[k]==base[k] for k in ('execution','numerics','name','provenance')):
        return dict(id=ident,revision=head['revision'],changed=True,reused=True)
    require(head['revision']==rev,'本方案已有其他修改，请先核对最新版本。')
    cap=capability(proposed,catalog)
    require(cap.get('supported'), '；'.join(cap.get('reasons') or ['当前来源暂不能生成该温控模型。']))
    validate_model_control(proposed,catalog)
    saved=store.save(ident, rev,dict(factors=factors))
    return dict(id=saved['id'], revision=saved['revision'], changed=True)


def validate_model_control(record,catalog):
    """Preflight proposed controls in memory before making a revision."""
    from model_adapter import compile_case,VerifiedReader
    mode=record['factors']['condition']['operation']['mode']
    for which in (['controlled','natural'] if mode=='both' else [mode]):
        reader=VerifiedReader(catalog)
        compile_case(record,record['factors']['scope']['site_ids'][0],catalog,reader,operation_mode=which)
        reader.unchanged()


def apply_model(model,report,record,catalog,operation_mode):
    op=record['factors']['condition']['operation']
    if (operation_mode or report.get('mode') or op['mode'])=='natural':
        return model,report
    src=catalog.get('ordinary_buildings',{}).get(record['factors']['building']['id'],{})
    native=src.get('native_control')
    if not physical(op):
        if native:
            report['thermal_control']=copy.deepcopy(native)
        return model,report
    compatible(record,catalog)
    from g58_control import apply_control,apply_native_control,apply_legacy_humidity
    params=copy.deepcopy(physical(op))
    available=[r['zone'] for r in room_defaults(record,catalog) if r['active']]
    if not params['zones'] and available:
        params['zones']=available
    if native and params['mode']=='legacy':
        from external_models.native_operations import apply_native_legacy
        model,report=apply_native_legacy(model,report,record,catalog,params)
        if 'humidity' not in params:
            report.setdefault('thermal_control',{}).update(dict(effective_control(record),zones=params['zones']))
            return model,report
    before=copy.deepcopy(model)
    if params['mode']=='legacy':
        details=apply_legacy_humidity(model,params,native=bool(native))
    else:
        details=apply_native_control(model,params) if native else apply_control(model,params)
    retired={t.casefold() for t in details.get('retired_output_names',[])}
    if retired:
        for name, row in list(model.get('Output:Variable',{}).items()):
            if row['variable_name'].casefold() in retired:
                del model['Output:Variable'][name]
    from g58_control import verify_control
    verify_control(model,details)
    from model_adapter import changes
    report.setdefault('differences',[]).extend(changes(before,model))
    if native and details.get('humidity')=={'mode':'inherit'}:
        # Retain a verifiable receipt, but display the inherited effective
        # value in the generated inputs, budget and future results.
        details.update(inherited_humidity=True,humidity=effective_control(record)['humidity'])
        verify_control(model,details)
    report.update(thermal_control=details,generated_model_digest=digest(model),exact_input_match=False)
    return model,report


def params(data):
    if data is None:return None
    require(isinstance(data,dict) and set(data)=={'frequencies','zones','surfaces'}, '请核对保存范围和频率。')
    f=data['frequencies']
    require(isinstance(f,dict) and f and all(k in GROUPS and isinstance(v,str) and v in FREQUENCIES for k,v in f.items()),
            '请选择具体研究指标和可用的保存频率。')
    require('actions' not in f or f['actions']=='Timestep','启停动作按求解步长记录。')
    zones=objects(data['zones']);surfaces=objects(data['surfaces'])
    require(('roof' in f)==bool(surfaces),'请选择要记录的实际外墙或屋面。')
    return dict(frequencies={k:f[k] for k in GROUPS if k in f},zones=zones,surfaces=surfaces)


def expected_count(freq,period,step):
    start=dt.date(2025,*period[:2]);end=dt.date(2025,*period[2:])
    days=(end-start).days+1
    return {'Timestep':days*1440//step, 'Hourly':days*24, 'Daily':days,'Monthly':end.month-start.month+1}[freq]


def requests(model, selection, mode, period, step):
    """Keep load totals for the full building. The chosen rooms are for temperature and control traces."""
    from g58_outputs import apply_outputs, _systems, _names, _norm
    controlled=[]
    rates=selection['frequencies']
    if mode!='natural' and set(rates).intersection(LOADS):
        zones=_names(model,'Zone')
        links={_norm(v.get('zone_name')) for v in model.get('ZoneHVAC:EquipmentConnections',{}).values()}
        units,problems=_systems(model,links)
        known={n for z in links for n in units[z]}
        require(links and links<=zones.keys() and not problems and
                known==set(model.get('ZoneHVAC:IdealLoadsAirSystem',{})),
                '有空调系统无法与房间逐一对应，暂不能确认整栋冷热需求。请核对热区与设备连接。')
        controlled=[v for k,v in zones.items() if k in links]
    notices=[];missing=[];items=[];seen=set();new_ids=[]
    for group,freq in selection['frequencies'].items():
        if group in LOADS and mode=='natural':
            notices.append('自然室温算例没有主动冷热输出，相关选项仅用于温控一侧。')
            continue
        scope=selection['zones'] if group in ('comfort','actions') else []
        if group == 'actions' and scope:
            # The comfort series remain available for unconditioned rooms.
            # An empty target list means "all" to apply_outputs. Never turn an
            # explicitly selected, ineligible subset into a building-wide request.
            require(all(_norm(label) in zones for label in scope), '找不到指定热区，请重新选择房间。')
            with_equipment = [label for label in scope if _norm(label) in links]
            require(with_equipment, '所选房间均未连接可记录温控过程的设备。请另选空调房，或只记录室内温湿度。')
            if len(with_equipment) != len(scope):
                notices.append(f'所选 {len(scope)} 间中，温控过程仅记录有设备连接的 {len(with_equipment)} 间。')
            scope = with_equipment
        if group in LOADS and not scope:scope=controlled
        report=apply_outputs(model,dict(frequencies={group:freq},zones=scope,
                     surfaces=selection['surfaces'] if group=='roof' else []),linked=True)
        missing.extend(report['missing'])
        for x in report['items']:
            sig=(x['key_value'].casefold(),x['variable_name'].casefold(),x['reporting_frequency'])
            if sig in seen:continue
            seen.add(sig)
            if x['status']=='added':new_ids.append(x['output_id'])
            items.append(x)
    critical=[x for x in missing if x.get('field')!='command']
    require(not critical, (critical[0]['reason'] if critical else '')+' 请核对房间、运行方式和目标指标。')
    for x in missing:
        notices.append(x['reason'])
    rows=[{k:x[k] for k in ('key_value','variable_name','reporting_frequency','label','unit','group','field','zone','status')} for x in items]
    points=sum(expected_count(x['reporting_frequency'],period,step) for x in items)
    return dict(requests=rows,added=len(new_ids),new_ids=new_ids,count=len(rows),points=points,
                warnings=list(dict.fromkeys(notices)),missing=len(missing))


def primary(model,report,selection,record):
    if not selection:return None
    period=record['factors']['scope']['period']
    op=record['factors']['condition']['operation']['mode']
    mode=report.get('mode') or op
    require(op!='natural' or not set(selection['frequencies']).intersection(LOADS),'自然室温不能记录主动空调出力。')
    receipt=requests(model,selection,mode,period,record['numerics']['step_minutes'])
    report['thermal_recording']=receipt
    report.update(generated_model_digest=digest(model))
    if receipt['added']:report['exact_input_match']=False
    return {k:v for k,v in receipt.items() if k!='requests'} | dict(spec=selection,requests_sha256=digest(receipt['requests']))


def base_model(model,row):
    """Strip only our new declarations before the general resolution pass expands all variables."""
    info=row.get('thermal_recording')
    if info and info.get('new_ids'):
        model=dict(model)
        fields=model['Output:Variable'].copy()
        for uid in info['new_ids']:
            require(uid in fields,'新选的记录已经改变，请重新生成输入。')
            del fields[uid]
        model['Output:Variable']=fields
    return model


def finalize(model,row):
    info=row.get('thermal_recording')
    if not info:return None
    initial=set(model['Output:Variable'])
    r=requests(model,params(info['spec']),row['mode'],row['period'],row['step_minutes'])
    new=set(model['Output:Variable'])-initial
    require(new==set(r['new_ids']),'最终输出清单出现未登记的改动。')
    return r


def review_use(store,catalog,body):
    """Inspect the real requested objects in memory without creating a job or a new input."""
    import execution_inputs as ex
    from model_adapter import compile_case,VerifiedReader
    from wall_observations import attach
    r=store.get(body['id'],body['revision'])
    require(digest(r)==body['source'],'方案已变化，请重新打开。')
    if body.get('selection'):
        r=store.update_payload(r,{'factors':changed(r,catalog,body['selection'])})
    selection=params(body.get('thermal'))
    sites=r['factors']['scope']['site_ids']
    contract=body['contract']
    ex.validate_output(r,contract)
    mode=r['factors']['condition']['operation']['mode']
    require(not selection or mode!='natural' or not set(selection['frequencies']).intersection(LOADS),
            '自然室温不能记录主动空调出力。')
    results=[]
    for which in (['controlled','natural'] if mode=='both' else [mode]):
        reader=VerifiedReader(catalog)
        model,report=compile_case(r,sites[0],catalog,reader,operation_mode=which)
        reader.unchanged()
        native_original=model
        if contract in ex.output_resolution.CONTRACTS:
            model=ex.output_resolution.prepare(model,contract)
        else:
            model=ex.compact_model(model)
        ex.retain_native(model,native_original,r)
        attach(model,r,contract)
        row=dict(mode=which,period=r['factors']['scope']['period'],step_minutes=r['numerics']['step_minutes'])
        ex.add_envelope(model,row,r,contract)
        data=requests(model,selection,which,row['period'],row['step_minutes']) if selection else {}
        counts=[]
        for key in GROUPS:
            group=[x for x in data.get('requests',[]) if x['group']==key]
            if group:
                counts.append(dict(group=key,frequency=group[0]['reporting_frequency'],count=len(group),
                                   added=sum(x['status']=='added' for x in group)))
        results.append(dict(mode=which,count=data.get('count',0),points=data.get('points',0),added=data.get('added',0),
                            warnings=data.get('warnings',[]),groups=counts,
                            humidistats=len(model.get('ZoneControl:Humidistat',{})),
                            dual=dual_count(model)))
    return dict(cases=results,site=sites[0],locations=len(sites),new_simulations=0)


def guard_contract(manifest,output_contract):
    if output_contract=='daily_sensible_reference_v1' and any(x.get('thermal_recording') or x.get('thermal_control') for x in manifest['cases']):
        raise ValueError('逐日日历参考需要原温控和专用输出。请在日历参考流程核对原模型。')
