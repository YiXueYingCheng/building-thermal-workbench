"""Match the actual compiled input and requested channels to one outside run.

A raw column, a calculation made from that column, and a whole execution have
different validity. Never turn an external SQL row into a queue/cache owner.
"""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import math

import execution_inputs as ex
from foundation import digest, sha, read_json
from .native_reader import convert
from .catalog import normalize
from .reuse_requests import requests

FREQ = {'Zone Timestep':'Timestep','HVAC System Timestep':'Detailed','Run Period':'RunPeriod'}
RANK = ('Detailed','Timestep','Hourly','Daily','Monthly','RunPeriod')
TERMS = {
 'zone air temperature':'室内空气温度', 'zone air relative humidity':'室内相对湿度',
 'zone mean air temperature':'热区平均空气温度','zone operative temperature':'操作温度',
 'zone mean air humidity ratio':'室内空气含湿量','zone air humidity ratio':'空气含湿量',
 'site outdoor air drybulb temperature':'室外干球温度','site outdoor air relative humidity':'室外相对湿度',
 'site outdoor air humidity ratio':'室外含湿量',
 'zone air system sensible cooling rate':'房间制冷显热功率','zone air system sensible heating rate':'房间供暖显热功率',
 'zone ideal loads zone sensible cooling energy':'房间制冷显热',
 'zone ideal loads zone sensible heating energy':'房间供暖显热',
 'zone thermostat heating setpoint temperature':'供暖设定温度','zone thermostat cooling setpoint temperature':'制冷设定温度',
 'surface inside face temperature':'内表面温度','surface outside face temperature':'外表面温度',
 'surface inside face conduction heat transfer rate per area':'内表面导热流密度',
 'surface outside face incident solar radiation rate per area':'外表面入射太阳辐射强度',
 'surface outside face solar radiation heat gain rate per area':'外表面吸收太阳辐射强度',
 'zone predicted sensible load to setpoint heat transfer rate':'达到设定点所需显热功率',
 'zone predicted sensible load to heating setpoint heat transfer rate':'达到供暖设定点所需显热功率',
 'zone predicted sensible load to cooling setpoint heat transfer rate':'达到制冷设定点所需显热功率',
 'zone thermostat air temperature':'温控器空气温度',
 'electricity:facility':'整栋用电','naturalgas:facility':'整栋天然气用量',
 'districtheatingwater:facility':'整栋区域供热','districtcooling:facility':'整栋区域供冷',
}
for _side,_tag in (('heating','供暖'),('cooling','制冷')):
    for _a,_name in (('sensible','显热'),('latent','潜热'),('total','总量')):
        TERMS[f'zone ideal loads supply air {_a} {_side} energy']='送风'+_tag+_name
TERMS.update({'site outdoor air barometric pressure':'室外大气压力',
              'zone total internal latent gain energy':'室内总潜热得热量',
              'zone people latent gain energy':'人员潜热得热量',
              'zone infiltration latent heat loss energy':'渗风潜热损失量',
              'zone infiltration latent heat gain energy':'渗风潜热得热量',
              'zone infiltration mass':'渗入空气质量',
              'zone ventilation latent heat loss energy':'通风潜热损失量',
              'zone ventilation latent heat gain energy':'通风潜热得热量',
              'zone ventilation mass':'通风空气质量',
              'zone ideal loads zone latent cooling energy':'房间制冷潜热',
              'zone ideal loads outdoor air mass flow rate':'新风质量流量',
              'zone ideal loads supply air mass flow rate':'送风质量流量',
              'zone ideal loads supply air temperature':'送风温度',
              'zone ideal loads supply air humidity ratio':'送风含湿量',
              'zone ideal loads mixed air temperature':'混合空气温度',
              'zone ideal loads mixed air humidity ratio':'混合空气含湿量',
              'zone ideal loads supply air latent cooling energy':'送风除湿潜热',
              'zone ideal loads supply air total cooling energy':'送风总冷量',
              'zone ideal loads supply air latent heating energy':'送风加湿潜热',
              'zone ideal loads supply air total heating energy':'送风总热量'})

_IGNORED = {'Output:Variable','Output:JSON','Output:SQLite','OutputControl:Files',
            'Output:Meter','Output:Meter:MeterFileOnly','Output:Meter:Cumulative',
            'Output:Meter:Cumulative:MeterFileOnly','Output:VariableDictionary'}
def _material_default(runtime):
    # EnergyPlus v26.2 Material.cc L226-229. The verified local schema must also
    # explicitly declare the fallback. Never equate arbitrary missing properties.
    if not runtime['version'].endswith('26.2.0-4bd7a1f26f'):return False
    candidates=[(p,h) for p,h in runtime['engine_files'].items() if Path(p).name=='Energy+.schema.epJSON']
    if len(candidates)!=1:return False
    path,expected=candidates[0]
    if sha(Path(path))!=expected:return False
    behavior=next(iter(read_json(Path(path))['properties']['Material']['patternProperties'].values()))
    note=behavior['properties']['solar_absorptance_inside_face']['note']
    return 'When blank, this value is equal to the Solar Absorptance field above.' in note


def physics(model, *, defaults=False):
    out={k:v for k,v in model.items() if k not in _IGNORED}
    if out.get('PythonPlugin:Instance')==ex.OBSERVER:out.pop('PythonPlugin:Instance')
    if defaults and 'Material' in out and not any(k.startswith(('EnergyManagementSystem:', 'PythonPlugin:')) for k in out):
        materials=out['Material']=deepcopy(out['Material'])
        for mat in materials.values():
            if 'solar_absorptance' in mat and 'solar_absorptance_inside_face' not in mat:
                mat['solar_absorptance_inside_face']=mat['solar_absorptance']
    return out


def target(model,record,site,weather,mode,catalog,*,scope):
    runtime=catalog['workspace_runtime']
    building=record['factors']['building']
    registered=catalog['ordinary_buildings'][building['id']]
    info=registered['native_import']
    if (building.get('definition_status')!='checked_energyplus_import'
            or registered['snapshot_id']!=record['provenance']['snapshot_id']
            or not any(ref.get('sha256')==info['source_sha256'] for ref in record['provenance']['source_refs'])):
        raise ValueError('本次方案的原始输入凭据不一致，请核对导入来源。')
    if runtime['engine_files']!=record['numerics']['engine_files']:
        raise ValueError('工作台计算引擎已变化，请先核对方案使用的版本。')
    from source_locations import resolve
    from .catalog import registered_file
    location,_=resolve(weather,catalog)
    weather_file=Path(location['path'])
    if registered_file(weather_file).digest(True)!=weather['sha256']:raise ValueError('本次所选气象文件已变化。')
    period=record['factors']['scope']['period']
    engine=runtime['version'].split('Version ')[-1].strip()
    step=record['numerics']['step_minutes']
    literal=physics(model)
    defaults=_material_default(runtime)
    return dict(model=model, raw_physics=literal, normalized=physics(model,defaults=defaults),
                runtime=runtime, defaults=defaults, weather_file=weather_file,
                stamp=dict(record=record['id'],revision=record['revision'],record_sha256=digest(record),
                    origin=info['source_sha256'],title=record['name'],mode=mode,scope=scope,
                    site=site,city=catalog['sites'][site]['name'],weather_sha256=weather['sha256'],
                    engine=engine,step_minutes=step,period=period,physics_sha256=digest(literal),
                    engine_sha256=digest(runtime['engine_files']),output_sha256=digest(model)))


def _skin_diff(a,b):
    """Report effective exterior values, not an old layer left in a library."""
    def layer(model,face):
        s=model['BuildingSurface:Detailed'][face]
        c=model['Construction'][s['construction_name']]
        mat=model['Material'][c['outside_layer']]
        return s,mat
    for face in a.get('BuildingSurface:Detailed',{}):
        try:
            s,now=layer(a,face)
            _,old=layer(b,face)
        except (KeyError,TypeError):
            continue
        for prop,label in (('solar_absorptance','外侧太阳吸收率'),('solar_absorptance_inside_face','内侧太阳吸收率'),
                           ('thermal_absorptance','长波吸收率'),('conductivity','导热率'),('thickness','厚度')):
            v,w=now.get(prop),old.get(prop)
            if v!=w and all(type(z) in (int,float) for z in (v,w)):
                side={'Roof':'屋面','Wall':'墙面','Floor':'地面'}.get(s.get('surface_type'),'构件')
                return f'{side} {face} {label}不同（原结果 {w:g}，本次 {v:g}）'
    return ''


def _differences(a,b):
    fields=sorted(k for k in set(a)|set(b) if digest(a.get(k))!=digest(b.get(k)))
    found=[]
    skin=_skin_diff(a,b) if any(k in fields for k in ('Construction','BuildingSurface:Detailed','Material')) else ''
    now_t,then_t=(setpoints(a),setpoints(b)) if any(k.startswith('Schedule:') for k in fields) else (None,None)
    for k in fields:
        if k=='Timestep':continue
        if k=='RunPeriod':txt='模拟日期或日历不同'
        elif k=='Material':
            txt=skin or '材料物性或材料引用不同'
        elif k.startswith('Schedule:'):
            now,then=now_t,then_t
            txt='温控或作息表不同'
            if now and then and now!=then:
                txt=f'温控不同（原结果 {then[0]:g}–{then[1]:g} ℃，本次 {now[0]:g}–{now[1]:g} ℃）'
        elif k.startswith(('ZoneControl:', 'ZoneHVAC:', 'Thermostat', 'HVACTemplate:')):
            txt='空调、温控或除湿设置不同'
            if k in ('ZoneControl:Humidistat','ZoneHVAC:IdealLoadsAirSystem'):
                def humidity(model):
                    systems=list(model.get('ZoneHVAC:IdealLoadsAirSystem',{}).values())
                    if len(systems)!=1:return None
                    ctrl=systems[0];mode=ctrl.get('dehumidification_control_type')
                    if mode=='ConstantSensibleHeatRatio':
                        shr=ctrl.get('cooling_sensible_heat_ratio')
                        return '固定显热比 '+str(shr) if shr is not None else '固定显热比'
                    if mode=='None':return '不主动控湿'
                    if mode=='Humidistat':
                        hs=list(model.get('ZoneControl:Humidistat',{}).values())
                        if len(hs)==1:
                            key=hs[0].get('dehumidifying_setpoint_schedule_name')
                            num=model.get('Schedule:Constant',{}).get(key,{}).get('hourly_value')
                            if type(num) in (float,int):return f'相对湿度上限 {num:g}%'
                        return '按湿度控制'
                now,then=humidity(a),humidity(b)
                if now and then and now!=then:txt=f'除湿不同（原结果 {then}，本次 {now}）'
        elif k in ('SimulationControl','SizingPeriod:DesignDay'):txt='设计日或计算范围不同'
        elif k=='Site:Location':txt='气象站坐标不同'
        elif k in ('BuildingSurface:Detailed','Construction','FenestrationSurface:Detailed'):txt=skin or '构造或建筑表面不同'
        else:txt=f'模型中的 {k} 不同'
        if txt not in found:found.append(txt)
    if any(s.startswith(('温控不同','除湿不同')) for s in found):
        found=[s for s in found if s not in ('温控或作息表不同','空调、温控或除湿设置不同')]
    return found

def compare(t, metadata, raw, filename):
    stamp=t['stamp'];reasons=[];notes=[]
    if stamp['engine']!=metadata['engine']:
        reasons.append(f"引擎版本不同（原结果 {metadata['engine'].split('-')[0]}，本次 {stamp['engine'].split('-')[0]}）")
    if stamp['weather_sha256']!=metadata['weather_sha256']:reasons.append('气象文件不同')
    if stamp['mode']!='controlled':reasons.append('该来源是温控算例，不能代替关闭空调的自然室温')
    if reasons:return reasons,notes
    converted,meta=convert(raw,filename,t['runtime'])
    if meta['source_sha256']!=metadata['model_sha256']:raise ValueError('运行输入与原登记不一致。')
    if meta['step_minutes']!=stamp['step_minutes']:
        reasons.append(f"求解步长不同（原结果 {meta['step_minutes']} 分钟，本次 {stamp['step_minutes']} 分钟）")
    if meta['period']!=stamp['period']:reasons.append('正式统计起止日不同')
    old=physics(converted,defaults=t['defaults'])
    if 'Schedule:File' in old or 'Schedule:File' in t['normalized']:
        reasons.append('模型有外置作息文件，尚未核实运行时实际读取的内容')
    if 'PythonPlugin:Instance' in converted or 'PythonPlugin:Instance' in t['normalized']:
        reasons.append('原运行有另附程序，须核实其内容与实际动作')
    if digest(t['normalized'])!=digest(old):
        from .reuse_controls import equivalents, layers
        current=t['normalized']
        expanded=layers(current,old) if not reasons else None
        left,right=expanded or (current,old)
        equal_layers=expanded and digest(left)==digest(right)
        bounds=setpoints(current) if not reasons and not equal_layers else None
        equal_controls=bounds and bounds==setpoints(old) and equivalents(left,right)
        if equal_layers or equal_controls:
            if expanded:
                notes.append('工作台为修改的构件单独复制了构造。已逐面核对实际材料、正反面吸收率和层次顺序，其他构件也未发生变化。')
            if equal_controls:
                notes.append('两份输入的控制日程写法不同。全年各日型（含节假日和设计日）的恒定上下限、控湿、设备作息和其他物理输入均已核对相同。')
        else:
            other=_differences(current,old)
            if expanded and all(digest(left.get(k))==digest(right.get(k)) for k in
                    ('Material','Construction','BuildingSurface:Detailed','FenestrationSurface:Detailed')):
                other=[v for v in other if v not in ('构造或建筑表面不同','材料物性或材料引用不同')]
            if other or not reasons:reasons.extend(other or ['运行输入的物理设置不同'])
    elif digest(t['raw_physics'])!=digest(physics(converted)):
        notes.append('材料的内侧太阳吸收率一份明确填写，一份沿用外侧值。按本机引擎规则展开后相同。')
    return reasons,notes


def display(column):
    return TERMS.get(normalize(column['name']),column['name'])


def _smaller(saved,requested,aggregation=None):
    # Rounding HVAC durations to whole minutes does not change a sum of
    # interval energies. It can change any weighted mean of temperatures.
    if saved=='Detailed' and aggregation!='Sum':return False
    return saved in RANK and requested in RANK and RANK.index(saved)<RANK.index(requested)


def _gas_state(evidence, columns):
    # Never suppress an existing meter, even one that has invalid units,
    # a different frequency, or a damaged series.
    if any('naturalgas' in normalize(r['name']) for r in columns):return None
    if evidence.get('gas_absent') is True:
        return dict(kind='not_applicable',reason='模型没有用气设备，引擎未生成天然气表。无需为此补算，也不能填 0。',
                    basis=evidence['gas_reason'])
    return dict(kind='unverified',reason='原库没有天然气表。现有依据不足以判断是否用气，不能填 0。',
                basis=evidence.get('gas_reason',''))


def _room_status(item, evidence, columns):
    name,obj=item['name'],item['object']
    if name not in evidence.get('variables',()) or evidence.get('zones',[]).count(obj)!=1:return
    room=[r for r in columns if not r['meter'] and normalize(r['key'])==obj and r['ok']]
    if not room:return
    # The dictionary lists availability only. Require a matching saved object
    # too. A different variable can provide context, never fabricated data.
    item['basis']='原运行的可输出变量表中有该指标。'
    if 'declared' in evidence and name not in evidence['declared']:
        item['basis']+='原输入没有请求它，结果库也没有这个字段。'
        item['not_requested']=True
    item['applicable']=True
    if name=='zone operative temperature':
        if not any(normalize(r['name'])=='zone mean radiant temperature' for r in room):
            item['reason']='原库也缺这个房间的平均辐射温度。仅凭室温或单个表面的温度无法还原操作温度。'
    elif name in ('zone air system sensible cooling rate','zone air system sensible heating rate'):
        item['reason']='需要房间空气系统的显热功率（W）。理想空调的显热量（J）统计位置不同，不能直接除以时长替代。'


def _shared_air(t, requested, evidence):
    # Keep the original variable absent. Point to an already verified, same
    # zone/time weighted mean only. Never count a second series or change its ID.
    if not evidence.get('well_mixed') or not t.get('stamp',{}).get('engine','').startswith('26.2.'):return
    if any(k.casefold().startswith(('roomair','airflownetwork:','energymanagementsystem:',
            'externalinterface:','zoneairbalance:outdoorair')) for k in t['model']):return
    if t['model'].get('PythonPlugin:Instance') not in (None,ex.OBSERVER):return
    for item in requested:
        if (item['kind']!='missing' or item['name']!='zone mean air temperature' or not item.get('applicable')
                or item['frequency'] not in ('Monthly','RunPeriod') or not item.get('not_requested')):continue
        shared=[r for r in requested if r['kind'] in ('direct','derived') and r['name']=='zone air temperature'
                and not r['meter'] and r['object']==item['object'] and r['frequency']==item['frequency']
                and r['source_frequency'] in ('Timestep','Hourly','Daily','Monthly','RunPeriod')]
        if len(shared)==1:
            r=shared[0]
            item.update(shared_term=f"{r['id']}_{r['frequency']}",shared_label=r['label'],
                        shared_source_frequency=r['source_frequency'],
                        reason='该热区按空气均匀混合计算。可共用同房间、同时段的室内空气温度均值，保留原名称，只计一次。')


def _budget_fields(rows, period, step_minutes):
    """Group repeated object requests only when their frequency sets agree."""
    rates=dict(Detailed='系统小步',Timestep=f'每 {step_minutes} 分钟' if step_minutes else '逐步',
               Hourly='逐时',Daily='逐日',Monthly='逐月',
               RunPeriod='全年' if list(period or ())==[1,1,12,31] else '整期')
    objects={}
    for row in rows:
        key=(row.get('meter',False),row['name'],row['label'],row.get('object'))
        objects.setdefault(key,set()).add(row['frequency'])
    def rank(f):
        return RANK.index(f) if f in RANK else len(RANK),f
    groups=Counter()
    for (meter,name,label,_),freqs in objects.items():
        groups[meter,name,label or name or '未命名指标',tuple(sorted(freqs,key=rank))]+=1
    labels=[]
    for (_,_,label,freqs),count in groups.items():
        spans='、'.join(rates.get(f,f) or '频率待核对' for f in freqs)
        labels.append(f"{label}（{str(count)+' 个对象，' if count>1 else ''}{spans}）")
    return '、'.join(labels)


def summary(cov, *, period=None, step_minutes=None, as_lines=False):
    """Explain one candidate without changing its coverage or the local job count."""
    def fields(rows):
        return _budget_fields(rows,period,step_minutes)
    rows=cov.get('items',[])
    missing=[r for r in rows if r['kind']=='missing' and not r.get('shared_term')]
    shared=[r for r in rows if r['kind']=='missing' and r.get('shared_term')]
    inactive=[r for r in rows if r['kind']=='not_applicable']
    pending=[r for r in rows if r['kind']=='unverified']
    parts=[f"{cov['direct']} 项直接保存",f"{cov['derived']} 项可汇总"]
    for kind,label in [('missing','原字段未保存'),('not_applicable','不适用'),('unverified','待核对')]:
        if cov[kind]:parts.append(f"{cov[kind]} 项{label}")
    lines=dict(counts=f"本次 {cov['total']} 项中，"+'，'.join(parts)+'。')
    if missing:
        lines['missing']=f"仍缺 {len(missing)} 项 · {fields(missing)}。"
    if pending:
        lines['pending']=f"待核对 {len(pending)} 项 · {fields(pending)}。"
    relief=[]
    if shared:
        relief.append(f"{fields(shared)}这 {len(shared)} 项可共用同频率的室温均值，不重复计数")
    if inactive:
        relief.append(fields(inactive)+'不适用')
    if relief:
        lines['relief']='。'.join(relief)+'。无需为此补算。'
    # Keep the workbench attachment distinct from missing EnergyPlus fields.
    other=[x.rstrip('。') for x in cov.get('reasons',[]) if not x[:1].isdigit()]
    if other:
        lines['other']='。'.join(other)+'。'
    return lines if as_lines else ''.join(lines.values())


def coverage(t, columns, applicability=None):
    """Cover a real output contract, retaining distinct direct and derived counts."""
    evidence=applicability or {}
    wants,requested=requests(t['model'])
    for item in requested:
        item.update(label=TERMS.get(item['name'],item['label']),kind='unverified')
    for (meter,name,obj,raw_rate),(stat,units,_) in wants.items():
        rate=FREQ.get(raw_rate,raw_rate)
        if meter and not units and name in ('naturalgas:facility','electricity:facility',
                   'districtcooling:facility','districtheatingwater:facility'):units=('J',)
        item=dict(label=TERMS.get(name,name),name=name,object=obj,meter=bool(meter),frequency=rate,
                  kind='missing',reason='没有找到该对象和指标的记录')
        values=[c for c in columns if (c['meter'],normalize(c['name']),normalize(c['key']))==
                (bool(meter),name,obj)]
        good=[c for c in values if c['ok'] and stat and c['aggregation']==stat and units and c['unit'] in units]
        direct=[c for c in good if c['frequency']==rate]
        smaller=[c for c in good if _smaller(c['frequency'],rate,c['aggregation'])]
        origin=None
        if len(direct)==1:
            origin=direct[0];item.update(kind='direct',reason='')
        elif any(c['frequency']==rate for c in values):
            item.update(reason=next((c['reason'] for c in values if c['frequency']==rate and not c['ok']),
                                     '原始记录重名，或单位和统计方法未核实'))
        elif smaller:
            # Choose a single verified grain. Never splice days across files or dictionaries.
            closest=max(smaller,key=lambda c:RANK.index(c['frequency']))
            if sum(c['frequency']==closest['frequency'] for c in smaller)!=1:
                item.update(reason='同一频率有多份记录，须先确定唯一来源')
            else:
                origin=closest
                item.update(kind='derived',reason='由完整的较细记录汇总，原库没有直接保存此频率')
        elif any(v['frequency']=='Detailed' and v['aggregation']!='Sum' for v in good) and rate!='Detailed':
            item.update(reason='原库的小步时长只记到整数分钟，无法精确还原所需均值')
        elif good:item.update(reason='已存频率无法还原所需区间')
        elif values:item.update(reason=next((c['reason'] for c in values if not c['ok']),'所需单位或统计方式未经核对'))
        elif meter and name=='naturalgas:facility':
            item.update(_gas_state(evidence,columns) or dict(kind='unverified',reason='天然气表的对象或单位待核对。'))
        elif name=='zone mean air temperature' and any(c['ok'] and normalize(c['key'])==obj and
              normalize(c['name'])=='zone air temperature' for c in columns):
            item.update(reason='有室内空气温度，缺热区平均空气温度。两者在引擎内是不同的输出项')
        elif name=='zone operative temperature':
            item.update(reason='没有操作温度记录，不能直接拿空气温度代替')
        elif name in ('zone air system sensible cooling rate','zone air system sensible heating rate'):
            item.update(reason='没有该房间的显热功率记录，未用其他热量表代替')
        if not values and not meter:_room_status(item,evidence,columns)
        if values and not good:item['kind']='unverified'
        if origin:item.update(id=origin['id'],source_frequency=origin['frequency'])
        if values:item.update(available=[c['frequency'] for c in good])
        requested.append(item)
    _shared_air(t,requested,evidence)
    n=Counter(i['kind'] for i in requested)
    notes=[]
    if n['missing']:notes.append(f"{n['missing']} 项未保存所需记录")
    if n['unverified']:notes.append(f"{n['unverified']} 项待核对")
    if n['derived']:notes.append(f"{n['derived']} 项可汇总查看，未直接保存所需频率")
    if t['model'].get('PythonPlugin:Instance')==ex.OBSERVER:
        notes.append('缺工作台逐房预热附件，原引擎的预热收敛记录仍保留')
    return dict(total=len(requested), direct=n['direct'],derived=n['derived'],missing=n['missing'],
                not_applicable=n['not_applicable'],unverified=n['unverified'],
                shared=sum(bool(i.get('shared_term')) for i in requested),
                items=requested, reasons=notes,full=not notes and n['direct']>0)


def source_id(row):
    return (bool(row['meter']),normalize(row['name']),normalize(row.get('key')),
            row['frequency'],row['unit'],row['aggregation'])


def same_values(choices):
    # A shared numerical channel is one piece of evidence, never a second
    # copy of a demand. If equal-condition sources disagree, make that visible.
    seen={}
    for c in choices:
        for row in c['series']:
            if not row['ok']:continue
            seen.setdefault(source_id(row),set()).add(row['value_sha256'])
    for c in choices:
        common=conflicts=points=0
        for row in c['series']:
            if not row['ok']:continue
            k=source_id(row)
            if not any(o is not c and any(x['ok'] and source_id(x)==k for x in o['series']) for o in choices):continue
            if len(seen[k])>1:conflicts+=1
            else:common+=1;points+=row['count']
        c.update(common=common,common_points=points,conflicts=conflicts)


def aggregate(result,rate):
    """Summarize exactly the verified direct column, preserving J and time spans."""
    import itertools
    row=result['series'];points=result['points']
    saved=FREQ.get(row['frequency'],row['frequency'])
    if rate==saved:return result
    if not _smaller(saved,rate,row['stat']):raise ValueError('所选频率不能由该原始记录汇总。')
    step=result['simulation']['step_minutes'] if saved=='Detailed' else None
    def bucket(p):
        period=(p['start_year'],p['start_date'][:2])
        if rate=='Timestep':return period+(p['simulation_day'],p['start_minute']//step)
        if rate=='Hourly':return period+(p['simulation_day'],p['start_minute']//60)
        if rate=='Daily':return period+(p['simulation_day'],)
        if rate=='Monthly':return period
        return ()
    summed=row['stat']=='Sum'
    def reduce(items):
        if summed:return math.fsum(v['value'] for v in items)
        return math.fsum(v['value']*v['minutes'] for v in items)/sum(v['minutes'] for v in items)
    out=[]
    for _,part in itertools.groupby(points,bucket):
        group=list(part);a,b=group[0],group[-1]
        span=sum(p['minutes'] for p in group)
        width={'Timestep':step,'Hourly':60,'Daily':1440}.get(rate)
        if width and (span!=width or a['start_minute']%width!=0 or b['end_minute']%width!=0):
            raise ValueError('原始时段未能组成完整的目标区间。')
        value=reduce(group)
        out.append(dict(date=b['date'],start_date=a['start_date'],start_year=a['start_year'],year=b['year'],
            start_minute=a['start_minute'],end_minute=b['end_minute'],minutes=span, value=value,
            first_time_index=a['time_index'],last_time_index=b['time_index'],source_count=len(group)))
    summary=dict(result['summary'],count=len(out),minimum=min(p['value'] for p in out),
                 maximum=max(p['value'] for p in out),value=reduce(out))
    return dict(result,points=out,summary=summary,derived=True,
                series=dict(row,grain={'Timestep':'step','Hourly':'hour','Daily':'day','Monthly':'month','RunPeriod':'period'}[rate]),
                requested_frequency=rate,minutes=out[0]['minutes'] if len({p['minutes'] for p in out})==1 else None)


def split_source(absent):
    return dict(unrecorded=[r for r in absent if r['kind']=='missing'],
                not_applicable=[r for r in absent if r['kind']=='not_applicable'],
                unverified=[r for r in absent if r['kind']=='unverified'])


def source_scope(raw,filename,columns,applicability=None):
    """Explain declarations that never reached SQL, and exclude filtered series."""
    from .workflow import prep, meter_requests
    declarations=prep.describe(raw,filename)['existing']+meter_requests(raw,filename)
    unresolved={}
    for item in declarations:
        name=normalize(item['variable'])
        rate=normalize(item.get('frequency') or 'Hourly')
        if rate=='environment':rate='runperiod'
        field=normalize(item.get('object') or '*')
        meter=bool(item.get('meter'))
        rows=[r for r in columns if r['meter']==meter and normalize(r['name'])==name and
              normalize(r['frequency'])==rate and (meter or field=='*' or normalize(r['key'])==field)]
        if item.get('cumulative') or item.get('schedule'):
            reason='原表计是累计读数，不能按区间值相加' if item.get('cumulative') else '原输出按作息筛选，不能作为完整时段使用'
            for row in rows:row.update(ok=False,reason=reason)
        if not rows:
            status=None
            if meter and name=='naturalgas:facility' and not item.get('cumulative'):
                status=_gas_state(applicability or {},columns)
            unresolved[(meter,name,field,rate)]=dict(name=item['variable'],object='' if meter else item.get('object'),
                meter=meter,label=TERMS.get(name,item['variable']),frequency=item.get('frequency') or 'Hourly',
                **(status or dict(kind='missing',reason='原输入有请求，结果库没有这个频率的对应记录。不能当作 0。')))
    return list(unresolved.values())


def setpoints(model):
    from .native_reader import _info,prepare
    try:
        info,parsed=_info(model)
        control=prepare._thermostat(parsed,info)
        if control['supported']:return (control['heat'],control['cool'])
    except (ValueError, KeyError, AttributeError, TypeError, IndexError):
        return None


def view(result,span):
    """Limit the visible date range only after verifying the complete stored series."""
    if not span:return result
    import re
    if (not re.fullmatch(r'\d{2}(?:-\d{2})?',span) or result['series']['grain']=='period'
        or len(span)==5 and result['series']['grain']=='month'):
        raise ValueError('请选择这条记录包含的完整月份或日期。')
    points=[p for p in result['points'] if p['start_date'].startswith(span)]
    if not points:raise ValueError('所选范围没有记录。')
    minutes=sum(v['minutes'] for v in points)
    total=result['series']['stat']=='Sum'
    values=[p['value'] for p in points]
    value=(math.fsum(values) if total else math.fsum(p['value']*p['minutes'] for p in points)/minutes)
    summary=dict(result['summary'],count=len(points),minutes=minutes,minimum=min(values),
                 maximum=max(values),value=value if len(points)>1 else values[0])
    sizes={v['minutes'] for v in points}
    return dict(result,points=points,start=points[0]['start_date'],end=points[-1]['date'],
                summary=summary,span=span,minutes=next(iter(sizes)) if len(sizes)==1 else None)

