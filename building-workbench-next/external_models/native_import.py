"""Bring an inspected local model through ordinary building review and publication.

The inspection is in-memory. Only the user's explicit '加入建筑列表' action
writes a small staged source. No external model code is ever executed.
"""
from __future__ import annotations
from pathlib import Path
from copy import deepcopy
import hashlib,csv,re,math,os,shutil

import accdb_import
from accdb_import import ref,folder
from foundation import sha,digest,write_json,read_json,owned,now
from manage import current
from .native_reader import convert, ImportIssue
from .native_operations import make_usage, natural, control
from .desk import verify
from .catalog import registered_file
from . import native_operations as ops

def _sha(data):return hashlib.sha256(data).hexdigest()

def weather_info(raw):
    try:
        head=next(csv.reader([raw.split(b'\n',1)[0].decode('utf-8-sig')]))
        loc=list(map(float,head[6:10]))
        if head[0].upper()!='LOCATION' or len(loc)!=4 or not all(map(math.isfinite,loc)) or not (-90<=loc[0]<=90 and -180<=loc[1]<=180 and -12<=loc[2]<=14):
            raise ValueError()
        # The ordinary workbench calendar expects a complete annual EPW.
        seen=set()
        for i,line in enumerate(raw.splitlines()[8:]):
            if not line.strip():continue
            _,month,day,hour,_=line.split(b',',4)
            key=(int(month),int(day),int(hour))
            if key in seen or not 1<=key[2]<=24:raise ValueError()
            seen.add(key)
        import calendar
        if any((month,day,h) not in seen for month in range(1,13)
               for day in range(1,calendar.monthrange(2025,month)[1]+1) for h in range(1,25)):
            raise ValueError()
    except (IndexError,ValueError,StopIteration,csv.Error,UnicodeError):
        raise ValueError('需包含位置表头和全年逐时记录的 EPW，请核对所选气象。') from None
    return dict(city=head[1],station=head[5],lat=loc[0],lon=loc[1],location=dict(zip(
        ('latitude','longitude','time_zone','elevation'),loc)),sha256=_sha(raw))


def _building_shape(m):
    """Only compare registered geometry. Never infer the operating recipe."""
    zones=m.get('Zone',{})
    faces=m.get('BuildingSurface:Detailed',{})
    windows=m.get('FenestrationSurface:Detailed',{})
    if not zones or not faces or len(m.get('Building',{}))!=1:return None
    def shapes(rows):
        return {k:{f:v for f,v in row.items() if f!='construction_name'} for k,row in rows.items()}
    return dict(zones=zones,faces=shapes(faces),openings=shapes(windows),
        rules=m.get('GlobalGeometryRules',{}),spaces=m.get('Space',{}),
        north=next(iter(m['Building'].values())).get('north_axis',0))

def _local_paths(catalog,workspace,m,issue):
    """Offer explicit local alternatives to an archived snapshot with its own dependencies."""
    from model_adapter import VerifiedReader
    from record_store import Store
    shape=_building_shape(m)
    options=[];matches={}
    if shape is not None:
        reader=VerifiedReader(catalog)
        for bid,src in catalog.get('ordinary_buildings',{}).items():
            if src.get('native_import') or src['building']['zones']!=len(shape['zones']):continue
            try:
                local=reader.json(src['models']['controlled'])
                if _building_shape(local)!=shape:continue
                same=all(local.get(field)==m.get(field) for field in set(m)|set(local)
                         if field in ('BuildingSurface:Detailed','FenestrationSurface:Detailed','Construction') or
                         field.startswith(('Material','WindowMaterial')))
                matches[bid]=same
            except (OSError,KeyError,ValueError):continue
        if matches:
            reader.unchanged()
            for r in Store(catalog,workspace).all():
                f=r['factors'];bid=f['building']['id']
                if bid not in matches or r['status']!='draft' or r['archived']:continue
                places=[catalog['sites'][s]['name'] for s in f['scope']['site_ids'] if s in catalog['sites']]
                options.append(dict(id=r['id'],name=r['name'],version=r['revision'],sites=places,period=f['scope']['period'],
                    construction_matches=matches[bid],zones=len(shape['zones']),step=r['numerics']['step_minutes']))
    return dict(archive_only=True,warning=str(issue),dependencies=issue.dependencies,alternatives=options)

def _data(w,q,inspect=False):
    selection=q['selection']
    # Only validate the selected input itself. A history file is optional and
    # must never be read, copied or registered as a result of importing a model.
    sel={k:selection[k] for k in ('scope','rev','model') if k in selection}
    c,m,_=w.only(sel)
    if not m:raise ValueError('请先选择原始 IDF 或 epJSON。')
    raw=m.small()
    verify(_sha(raw),m.digest(True))
    model_hash=_sha(raw)
    if q.get('model_sha256')!=model_hash:
        raise ValueError('原始模型已经变化，请重新打开建筑并核对。')
    catalog=current(w.workspace)
    runtime=catalog.get('workspace_runtime')
    if not runtime:raise ValueError('请先登记工作台计算引擎。')
    try:model,report=convert(raw,m.file.name,runtime)
    except ImportIssue as issue:
        if not inspect:raise
        source={}
        if m.file.suffix.lower()=='.epjson':
            import json
            source=json.loads(raw.decode('utf-8-sig'))
        return _local_paths(catalog,w.workspace,source,issue)
    meteor=q.get('weather')
    if meteor is not None and isinstance(meteor,dict) and set(meteor)=={'site'}:
        station=catalog['sites'].get(meteor['site'])
        if not station or not station.get('eligible') or not station.get('weather'):
            raise ValueError('已登记气象有变化，请重新选择。')
        from source_locations import resolve
        reg,_=resolve(station['weather'],catalog)
        path=Path(reg['path'])
        if path.suffix.lower()!='.epw':
            raise ValueError('无法复核所选地点的 EPW。')
        met=registered_file(path).small(20*1024*1024)
        verify(_sha(met),reg['sha256'])
    else:met,_=w.conditions_for(meteor,force=True)
    weather=weather_info(met) if met else None
    return catalog,c,m,raw,model,report,met,weather

def _site_match(model,weather):
    if not weather:return None
    existing=next(iter(model.get('Site:Location',{}).values()),{})
    return all(key in existing and math.isclose(existing[key],val,abs_tol=1e-8) for key,val in weather['location'].items())

def summary(model,meta,weather):
    from ordinary_envelope import inventory
    from building_geometry import build
    inv=inventory(model)
    usage,sources,ctrl=make_usage(model,meta,'preview')
    plan=build(model,usage['rooms'])
    week=[r['zone'] for r in usage['rooms'] if any(s.get('weekend_change') for s in sources[r['id']]['native'].values())]
    warnings=list(meta.get('warnings',[]))
    if weather and not _site_match(model,weather):
        warnings.append('原地点与气象站坐标不同，工作台将按所选 EPW 设置本次地点。')
    if plan.get('warnings'):warnings.append('个别构件不能完整投影到平面图，可按编号查看原件。')
    return dict(format=meta['format'],version=meta['version'],target_version=meta['target_version'],
        rooms=len(usage['rooms']),storeys=meta['storeys'],conditioned=sum(r['conditioned'] for r in usage['rooms']),
        area_m2=round(sum(r['area_m2'] for r in usage['rooms']),4),weekends=week,
        walls=len(plan['walls']),roofs=len(plan['roofs']),openings=len(plan['openings']),surfaces=len(inv),
        period=meta['period'],step_minutes=meta['step_minutes'],source_sha256=meta['source_sha256'],
        year=meta['annual_calendar_year'],notes=meta['notes'],warnings=warnings,control=ctrl,
        weather=weather,location_matches=_site_match(model,weather),
        design_days=len(model.get('SizingPeriod:DesignDay',{})),
        design_active=next(iter(model.get('SimulationControl',{}).values()),{}).get('run_simulation_for_sizing_periods','Yes')=='Yes',
        outputs=len(model.get('Output:Variable',{})),meters=sum(len(v) for k,v in model.items() if k.startswith('Output:Meter')),
        ventilation=len(model.get('ZoneVentilation:DesignFlowRate',{})),infiltration=len(model.get('ZoneInfiltration:DesignFlowRate',{})))

def review(w,q,commit=False):
    result=_data(w,q,inspect=not commit)
    if isinstance(result,dict):return result
    catalog,c,entry,raw,m,meta,met,weather=result
    data=summary(m,meta,weather)
    design=q.get('design','source')
    if design not in ('source','weather'):raise ValueError('请确认是否保留原设计日计算。')
    title=q.get('title') or ''
    if not isinstance(title,str):raise ValueError('请填写建筑名称。')
    title=title.strip()
    if len(title)>60 or re.search(r'[\x00-\x1f]',title):raise ValueError('建筑名称限 60 字。')
    bind=dict(source=meta['source_sha256'],weather=(weather or {}).get('sha256'),design=design,
              runtime=digest(catalog['workspace_runtime']['engine_files']),model=digest(m),conversion='native_input_3')
    # Prevent duplicate source records for identical files, even from a copied folder.
    key=digest(bind)
    ident='import_'+key[:32];bid='energyplus_'+key[:16]
    known=catalog.get('ordinary_buildings',{}).get(bid)
    if known:
        if known.get('native_import',{}).get('key')!=key:raise ValueError('原件身份冲突，未覆盖已有建筑。')
        data['existing']=dict(id=known['record']['id'],name=known['building']['name'])
    data['claim']=digest(dict(bind=bind,summary=data))
    data['registered_weather']=[dict(id=site['id'],name=site['name']) for site in catalog['sites'].values()
                               if site.get('eligible') and site.get('weather') and Path(site['weather'].get('path','')).suffix.lower()=='.epw']
    if not commit:
        data['local_weather']=w.weather_options(c)
        if known:
            from record_store import Store
            data['drafts']=[dict(id=rec['id'],name=rec['name'],revision=rec['revision']) for rec in Store(catalog,w.workspace).all()
                             if rec['status']=='draft' and not rec.get('archived') and rec['factors']['building']['id']==bid]
        return data
    if not title or not weather:raise ValueError('请填写建筑名称并选择本次 EPW 气象。')
    if q.get('claim')!=data['claim']:raise ValueError('模型或气象已变化。请重新核对导入信息。')
    if known:return dict(record_id=known['record']['id'],id=ident,reused=True,registered=True,new_simulations=0)
    with accdb_import.LOCK,accdb_import.locked(w.workspace):
        return stage(w.workspace,catalog,ident,bid,key,title,raw,entry.file.name,m,meta,met,weather,design,data)

def _blob(p,data,root):
    p=owned(p,root)
    if not p.exists():
        p.parent.mkdir(parents=True,exist_ok=True)
        with p.open('xb') as f:f.write(data);f.flush();os.fsync(f.fileno())
    if sha(p)!=_sha(data):raise ValueError('保存的原始文件与读取内容不一致，未覆盖现有文件。')
    return p


def stage(root,catalog,ident,bid,key,title,raw,filename,m,meta,met,weather,design,ui):
    from accdb_conversion import building_weather_site,validation_workspace
    from foundation import config
    from legacy_import import base_record
    from ordinary_envelope import inventory
    from building_configuration import validate_content
    from workspace_setup import import_numerics
    from model_adapter import build_bundle
    p=folder(root,ident)
    receipt=p/'acceptance.json'
    if receipt.is_file() and (p/'status.json').is_file():
        accepted=read_json(receipt)
        if read_json(p/'status.json')['stage'] in ('review','published') and accepted.get('native_key')==key:
            return dict(id=ident,expected_sha256=accepted['sha256'],reused=True,registered=False,new_simulations=0)
    if shutil.disk_usage(root).free<100*1024**2+len(met)+len(raw)*8:
        raise ValueError('可用空间不足以准备原件和两份输入，未开始导入。')
    # Weather is content addressed so four related studies need only one EPW.
    epw=_blob(Path(root)/'data/native-weather'/(weather['sha256']+'.epw'),met,root)
    source=_blob(p/('source.idf' if meta['format'].lower()=='idf' else 'source.epJSON'),raw,root)
    if not ui['location_matches']:m['Site:Location']={'Selected station':weather['location']}
    if design=='weather':
        row=next(iter(m.setdefault('SimulationControl',{}).values()),None)
        if row is None:row=m['SimulationControl'].setdefault('Simulation',{})
        row['run_simulation_for_sizing_periods']='No'
        row['run_simulation_for_weather_file_run_periods']='Yes'
    ctrl=control(m,meta)
    usage,sources,ctrl=make_usage(m,meta,bid)
    validate_content(usage,usage)
    notes=list(ui['notes'])+[w for w in ui['warnings'] if design=='source' or '设计日' not in w]
    if design=='weather':notes.append('按导入选择，仅运行气象时段，保留原设计日定义。')
    if ui['weekends']:notes.append('沿用原生日历。人员、照明和设备中的周六与周日差异均按原件保留。')
    site=building_weather_site(bid,dict(name=weather['city']+' · '+weather['station'],weather=ref(epw)),epw)
    site['source_kind']='checked_energyplus_import'
    stage_info=dict(key=key,origin_name=filename,source_sha256=meta['source_sha256'],format=meta['format'],
        version=meta['version'],engine=meta['target_version'],period=meta['period'],step_minutes=meta['step_minutes'],
        calendar_year=meta['annual_calendar_year'],design_days=ui['design_days'],design=design,design_active=ui['design_active'] and design=='source',
        outputs=ui['outputs'],meters=ui['meters'],weekends=ui['weekends'],notes=notes,weather_sha256=weather['sha256'])
    write_json(p/'choices.json',dict(title=title,original=stage_info,method='native',control=ctrl),root)
    inventory_base=inventory(m)
    models={'controlled':m,'natural':natural(m)}
    if inventory(models['natural'])!=inventory_base or models['natural']['Zone']!=m['Zone']:
        raise ValueError('温控与自然室温的建筑实体不同。')
    model_refs={}
    for k,v in models.items():
        path=p/(k+'.epJSON')
        write_json(path,v,root)
        model_refs[k]=ref(path)
    numerics=import_numerics(catalog)
    numerics['step_minutes']=meta['step_minutes']
    building=dict(id=bid,name=title,zones=len(usage['rooms']),floors=meta['storeys'],area_m2=ui['area_m2'],
            conditioned_area_m2=sum(r['area_m2'] for r in usage['rooms'] if r['conditioned']),
            definition_status='checked_energyplus_import',source_project_id=bid,
            model_snapshot=model_refs['controlled'],input_snapshot=ref(p/'choices.json'),native_control=ctrl)
    refs=[ref(source),ref(p/'choices.json')]
    payload=dict(building=building,usage=usage,models=model_refs,dependencies=[],source_refs=refs,
                 weather=site['weather'],numerics=numerics,site=site,envelope=inventory_base,
                 usage_sources=sources,notes=notes,source_limitations=ui['warnings'],native_import=stage_info,
                 native_control=ctrl,evidence=dict(engine_run=False,geometric_checks=True,source_sha256=meta['source_sha256'],
                     template_expanded=meta['template_expanded'],source_annual_values_checked=0))
    payload['snapshot_id']=digest(payload)
    record=base_record(bid+'_reference',title+' · 导入原配置',payload['snapshot_id'],'ordinary_building_v1')
    record['factors'].update(building=building,
       condition=dict(operation=dict(mode='controlled' if ui['conditioned'] else 'natural',settings='ordinary_usage',
                                     load_basis='sensible_demand'),controls=[],reference_runs=[]),
       scope=dict(site_ids=[site['id']],period=meta['period'],aggregation=dict(kind='site_results')))
    record['numerics']=numerics;record['provenance'].update(source_refs=refs,notes=notes);payload['record']=record
    probe=deepcopy(catalog)
    probe.setdefault('ordinary_buildings',{})[bid]=payload
    probe['records'][record['id']]=record
    probe['sites'][site['id']]=site
    trial=deepcopy(record)
    if ui['conditioned']:trial['factors']['condition']['operation']['mode']='both'
    # Same compiler and review contract as the ACCDB route. Never start an engine.
    check=validation_workspace(root,p)
    check.mkdir(parents=True,exist_ok=False)
    write_json(check/'config.json',config(root),check)
    write_json(check/'origin.json',dict(kind='building_import_input_check_v1',import_id=p.name,import_path=str(p.resolve()),created=now()),check)
    bundle=build_bundle(trial,probe,check,compact_check=True)
    if bundle['case_count']!=(2 if ui['conditioned'] else 1):raise ValueError('建筑输入核对份数不符。')
    checks=dict(root=str(check),manifest=ref(check/'data/model-inputs'/bundle['id']/'manifest.json'),case_count=bundle['case_count'])
    write_json(p/'input-validation.json',checks,root)
    write_json(p/'source-record.json',payload,root)
    accepted=dict(passed=True,created=now(),sha256=digest(payload),building=building,native_key=key,
                  source_sha256=meta['source_sha256'],rooms=ui['rooms'],conditioned=ui['conditioned'],
                  area_m2=ui['area_m2'],surfaces=len(inventory_base),source_annual_values_checked=0,
                  bundle_id=bundle['id'],input_cases=bundle['case_count'],new_simulations=0,engine_run=False)
    write_json(receipt,accepted,root)
    write_json(p/'status.json',dict(id=ident,stage='review',updated=now(),message='模型输入核对完成，等待加入建筑列表。',origin='EnergyPlus'),root)
    return dict(id=ident,expected_sha256=accepted['sha256'],reused=False,registered=False,new_simulations=0)

