"""Native EnergyPlus defaults at the ordinary-building boundary.

The three-day view is an editing surface. Keep the original schedules as the
authority, cloning only changed channels and their date-specific edits.
"""
from __future__ import annotations
from copy import deepcopy
import datetime as dt
import math
import re

from foundation import digest

IDEAL='ZoneHVAC:IdealLoadsAirSystem'
CTRL='ZoneControl:Thermostat'
TEMP='ThermostatSetpoint:DualSetpoint'
CONN='ZoneHVAC:EquipmentConnections'
EQL='ZoneHVAC:EquipmentList'
LOADS={'people':('People','number_of_people_schedule_name','number_of_people','people_per_floor_area','number_of_people_calculation_method','People'),
       'lighting':('Lights','schedule_name','lighting_level','watts_per_floor_area','design_level_calculation_method','LightingLevel'),
       'equipment':('ElectricEquipment','schedule_name','design_level','watts_per_floor_area','design_level_calculation_method','EquipmentLevel')}
DAYS=('monday','tuesday','wednesday','thursday','friday','saturday','sunday')
SURF='BuildingSurface:Detailed'

def get(model,kind,label,default=None):
    rows=model.get(kind,{})
    if label in rows:return rows[label]
    found=[v for k,v in rows.items() if k.casefold()==label.casefold()]
    if len(found)==1:return found[0]
    return default

def _unique(model,kind,name):
    if get(model,kind,name) is not None:
        raise ValueError('原件已使用预留对象名，请核对 '+name)
    return name

def _pair(value):
    return dict(weekday=[value]*24,weekend=[value]*24)

def _single(m,k):
    if len(m.get(k,{}))!=1:raise ValueError('请核对 '+k+' 的唯一来源。')
    return next(iter(m[k].values()))

def _day(m,name):
    row=get(m,'Schedule:Day:Interval',name)
    if row is not None:
        if row.get('interpolate_to_timestep') not in (None,'','No','Average'):return None
        out=[]
        for interval in row.get('data',[]):
            v=interval.get('value_until_time')
            clock=interval.get('time','')
            if not re.fullmatch(r'\d{1,2}:00',clock) or not isinstance(v,(int,float)) or v<0:return None
            stop=int(clock.split(':')[0])
            if not len(out)<stop<=24:return None
            out.extend([v]*(stop-len(out)))
        return out if len(out)==24 else None
    row=get(m,'Schedule:Day:Hourly',name)
    if row:
        values=[row.get('hour_'+str(i),0) for i in range(1,25)]
        if min(values)>=0:return values
    row=get(m,'Schedule:Day:List',name)
    if row and row.get('interpolate_to_timestep') in (None,'','No','Average'):
        minutes=row.get('minutes_per_item',0)
        if not minutes or 60%minutes:return None
        n=60//minutes
        vals=[v.get('value',0) for v in row.get('extensions',[])]
        if len(vals)==24*n and min(vals)>=0 and all(v==vals[i//n*n] for i,v in enumerate(vals)):
            return vals[::n]
    return None

_EDIT_DAYS={'weekday':DAYS[:5],'weekend':('saturday',),'sunday':('sunday',)}
_ALL_TYPES=(*DAYS,'holiday','summerdesignday','winterdesignday','customday1','customday2')
_DAY_KEYS={t:t+'_schedule_day_name' for t in _ALL_TYPES}

def _day_targets(selector,week):
    targets=set()
    for code in re.sub(r'^for(?::|\s)\s*','',selector.strip().lower()).split():
        if code=='alldays':targets.update(_ALL_TYPES)
        elif code=='allotherdays':targets.update(d for d,key in _DAY_KEYS.items() if key not in week)
        elif code=='weekdays':targets.update(DAYS[:5])
        elif code=='weekends':targets.update(DAYS[5:])
        elif code in _ALL_TYPES:targets.add(code)
        else:return None
    if any(_DAY_KEYS[t] in week for t in targets):return None
    return targets

def _compact_weeks(source):
    """Recognize only complete, explicit integer-hour sections. Leave the rest intact."""
    import collections
    data=collections.deque(item.get('field') for item in source.get('data',[]))
    def part(prefix):
        if not data or not isinstance(data[0],str):return None
        found=re.fullmatch(prefix+r'\s*(?::\s*|\s+)(.+)',data[0].strip(),re.I)
        if found:data.popleft();return found.group(1).strip().lower()
        return None
    start=dt.date(2000,1,1)
    weeks=[]
    while data:
        through=part('through')
        if not through or not re.fullmatch(r'\d{1,2}/\d{1,2}',through):return None
        try:end=dt.date(2000,*map(int,through.split('/')))
        except ValueError:return None
        if end<start:return None
        week={}
        while (selector:=part('for')):
            targets=_day_targets(selector,week)
            if not targets or part('interpolate') not in (None,'no','average'):return None
            values=[]
            while (clock:=part('until')):
                if not re.fullmatch(r'\d{1,2}:00',clock) or not data:return None
                stop=int(clock.split(':')[0]);v=data.popleft()
                if not len(values)<stop<=24 or type(v) not in (int,float) or v<0:return None
                values.extend([v]*(stop-len(values)))
            if len(values)!=24:return None
            week.update({key:values for d,key in _DAY_KEYS.items() if d in targets})
        if len(week)!=len(_ALL_TYPES):return None
        weeks.append((dict(start_month=start.month,start_day=start.day,end_month=end.month,end_day=end.day),week))
        start=end+dt.timedelta(days=1)
    return weeks if start.year==2001 and len(weeks)<=53 else None

def _native_weeks(m,name):
    """Yield the exact calendar partition and day references, or in-memory inline values."""
    year=get(m,'Schedule:Year',name)
    if year:
        spans=[]
        for span in year.get('schedule_weeks',[]):
            week=get(m,'Schedule:Week:Daily',span['schedule_week_name'])
            if not week:
                compact=get(m,'Schedule:Week:Compact',span['schedule_week_name']) or {}
                week={}
                for entry in compact.get('data',[]):
                    targets=_day_targets(entry['daytype_list'],week)
                    if not targets:return None
                    week.update({key:entry['schedule_day_name'] for d,key in _DAY_KEYS.items() if d in targets})
            if not week or any(not week.get(k) for k in _DAY_KEYS.values()):return None
            spans.append((span,week))
        return (year,spans) if spans else None
    const=get(m,'Schedule:Constant',name) if name else dict(hourly_value=1)
    if const is not None:
        value=const.get('hourly_value',0)
        if value<0:return None
        span=dict(start_month=1,start_day=1,end_month=12,end_day=31)
        return const,[(span,{k:[value]*24 for k in _DAY_KEYS.values()})]
    compact=get(m,'Schedule:Compact',name)
    spans=_compact_weeks(compact) if compact else None
    return (compact,spans) if spans else None

def _week(m,key,scale=1.0,*,binary=False):
    source=_native_weeks(m,key)
    if not source:return None
    _,spans=source
    first=None
    for _,week in spans:
        current={}
        for tag in DAYS:
            ref=week[_DAY_KEYS[tag]]
            vals=_day(m,ref) if isinstance(ref,str) else ref
            if not vals or (binary and any(x not in (0,1) for x in vals)):return None
            current[tag]=[x*scale for x in vals]
        if not first:first=current
    first['multi']=len(spans)>1 or any(first[d]!=first['monday'] for d in DAYS[1:5])
    return first

def _room_scopes(m):
    scope={}
    def append(name,z):
        scope.setdefault(name.casefold(),set()).add(z.casefold())
    for z in m['Zone']:append(z,z)
    for s,v in m.get('Space',{}).items():append(s,v['zone_name'])
    for k,lkey,nkey in [('SpaceList','spaces','space_name'),('ZoneList','zones','zone_name')]:
        for name,row in m.get(k,{}).items():
            for ref in row.get(lkey,[]):
                for z in tuple(scope.get(ref.get(nkey,'').casefold(),())):append(name,z)
    return scope

def unit_map(m):
    from g58_outputs import _systems,_norm
    units,issues=_systems(m,[_norm(z) for z in m['Zone']])
    return {z:names[0] for z in m['Zone'] if len(names:=units.get(_norm(z),[]))==1 and _norm(z) not in issues}

def dehum(unit):
    mode=unit.get('dehumidification_control_type','ConstantSensibleHeatRatio')
    if mode=='None':return None
    if mode=='ConstantSensibleHeatRatio':return {'mode':'shr','ratio':unit.get('cooling_sensible_heat_ratio',.7)}
    if mode=='ConstantSupplyHumidityRatio':return {'mode':'supply','ratio':unit.get('minimum_cooling_supply_air_humidity_ratio',.0077)}
    return {'mode':'inherit'}

def control(m,meta):
    thermostat=meta['thermostat'] or {}
    systems=unit_map(m)
    policies=[dehum(m[IDEAL][name]) for name in systems.values()]
    if not systems:return dict(mode='native',reason='原模型未接入独立的理想空调。')
    if thermostat.get('supported') and policies and all(p==policies[0] for p in policies) and (policies[0] or {}).get('mode')!='inherit':
        return dict(mode='dual',heating=thermostat['heat'],cooling=thermostat['cool'],
                    availability='inherit',zones=[],humidity=policies[0])
    return dict(mode='native',reason=thermostat.get('reason') or '各房间沿用原文件中的温湿度控制。')

def load_source(m,zone,area,scope,channel):
    kind,schedule,num,per,method,methodname=LOADS[channel]
    label='zone_or_zonelist_or_space_or_spacelist_name'
    matched=[(n,r) for n,r in m.get(kind,{}).items() if zone.casefold() in scope.get(r.get(label,'').casefold(),())]
    if len(matched)!=1:
        return dict(supported=False,reason='原有多个对象分摊，保留各自作息。' if matched else '未识别到该项独立对象，保留原设置。')
    name,item=matched[0]
    meta=dict(name=name,schedule=item.get(schedule,''),supported=False)
    if len(scope.get(item[label].casefold(),()))!=1:
        return meta|dict(reason='多个房间共用该对象，保留原设置。')
    if item.get(method,methodname)==methodname:level=item.get(num)
    elif item.get(method) in ('Watts/Area','People/Area'):
        if item.get(per) is None:return meta|dict(reason='未核实单位面积设计值，保留原设置。')
        level=item[per]*area
        # A space subset of a multi-space zone does not represent its full floor area.
        if item[label].casefold()!=zone.casefold() and len([s for s in m.get('Space',{}).values() if s.get('zone_name','').casefold()==zone.casefold()])!=1:
            return meta|dict(reason='按局部空间面积分配，沿用原设置。')
    else:level=None
    if level is None or level<0:return meta|dict(reason='原配置按其他对象计算，保留该公式。')
    if not meta['schedule']:return meta|dict(reason='未标明该项独立作息，保留原设置。')
    week=_week(m,meta['schedule'],level)
    if not week:return meta|dict(reason='原计划含非整点或变化规则，沿用原时序。')
    weekend_change=week['saturday']!=week['sunday']
    multi=week['multi']
    return meta|dict(supported=True,weekend_change=weekend_change,first_week_only=multi,
                      sunday=week['sunday'],scale=level,
                      pair=dict(weekday=week['monday'],weekend=week['saturday']))

def make_usage(m,meta,ident):
    byzone={r['zone']:r for r in meta['rooms']}
    scopes=_room_scopes(m)
    rooms=[];sources={};units=unit_map(m)
    native=control(m,meta)
    for i,z in enumerate(m['Zone'],1):
        rid=f'R{i}';r=byzone[z];area=r['area_m2']
        if not isinstance(area,(int,float)) or area<=0 or not math.isfinite(area):
            raise ValueError('未核实房间面积，不能生成房间配置。'+z)
        loads={};channels={}
        for k in LOADS:
            group=load_source(m,z,area,scopes,k)
            loads[k]=group.pop('pair',_pair(0))
            loads[k]['sunday']=deepcopy(group.get('sunday',loads[k]['weekend']))
            channels[k]=group
        hvac=None
        if z in units:
            equip=m[IDEAL][units[z]]
            avail=equip.get('availability_schedule_name','')
            week=_week(m,avail,binary=True)
            # A placeholder only when the original schedule cannot be represented.
            # Such a value is never shown as a measured or editable plan.
            available={tag:list(week[days[0]]) if week else [0]*24 for tag,days in _EDIT_DAYS.items()}
            h=native.get('heating',16);c=native.get('cooling',26)
            # Distinct from the native dual setpoints. These four thresholds are
            # proposals only for an explicit transition to on/off control.
            hvac=dict(low=h,heat=h,cool=c,high=c,available=available)
            channels['available']=dict(supported=bool(week),schedule=avail or '全天')
            if week:
                channels['available'].update(weekend_change=week['saturday']!=week['sunday'],
                                              sunday=week['sunday'],first_week_only=week['multi'])
            else:
                channels['available']['reason']='原空调可用计划包含非整点、非 0/1 或其他时序规则，沿用原计划。'
        rooms.append(dict(id=rid,zone=z,conditioned=z in units,area_m2=area,hvac=hvac,loads=loads))
        sources[rid]=dict(use='原模型',native=channels,system=units.get(z))
    usage=dict(schema_version=1,building_id=ident,calendar_basis='native_source',rooms=rooms)
    usage['baseline_sha256']=digest(usage)
    return usage,sources,native

def natural(m):
    result=deepcopy(m)
    for k in list(result):
        if k.startswith(('ZoneHVAC:','ZoneControl:Thermostat','ThermostatSetpoint:','ZoneControl:Humidistat','Sizing:Zone')):
            del result[k]
    for label,row in list(result.get('Output:Variable',{}).items()):
        if row['variable_name'].casefold().startswith(('zone ideal loads','system node','zone thermostat','zone air system')):
            del result['Output:Variable'][label]
    return result


def _schedule_changes(original,current):
    return {day:current[day] for day in _EDIT_DAYS if current[day]!=original[day]}

def schedule(m,name,edits,original='',*,zero_base=False,details=None):
    """Copy only the edited calendar. Never rewrite shared days, weeks or limits."""
    source=_native_weeks(m,original)
    if not source:raise ValueError('作息日历未完整识别，不能更改 '+original)
    spec,spans=source
    occupied={key.casefold() for k in m if k.startswith('Schedule') for key in m[k]}
    additions={}
    def store(kind,stem,body):
        key=stem;i=1
        while key.casefold() in occupied:
            i+=1;key=stem+'_'+str(i)
        occupied.add(key.casefold())
        additions.setdefault(kind,{})[key]=body
        return key

    # Retain design levels and unchanged day references even when a user enters
    # more than the original nominal level. Widen limits only on this schedule.
    limit=spec.get('schedule_type_limits_name','')
    limits=get(m,'ScheduleTypeLimits',limit) if limit else None
    values=[v for day in edits.values() for v in day]+([0.] if zero_base else [])
    if not values or any(not math.isfinite(v) or v<0 for v in values):
        raise ValueError('作息实际值超出可表示范围，未生成新日程。')
    if limits:
        revised=dict(limits)
        if min(values)<limits.get('lower_limit_value',-math.inf):revised['lower_limit_value']=min(values)
        if max(values)>limits.get('upper_limit_value',math.inf):revised['upper_limit_value']=max(values)
        if limits.get('numeric_type')=='Discrete' and not all(float(x).is_integer() for x in values):
            revised['numeric_type']='Continuous'
        if revised!=limits:
            limit=store('ScheduleTypeLimits',name+'_Limits',revised)
            if details is not None:details['new_limits']=limit
    type_ref={'schedule_type_limits_name':limit} if limit else {}
    days={};weeks={}
    def make_day(values):
        key=tuple(values)
        if key not in days:
            intervals=[dict(time='%02d:00'%h,value_until_time=v) for h,v in enumerate(values,1)
                       if h==24 or values[h]!=v]
            body=dict(**type_ref,data=intervals,interpolate_to_timestep='No')
            days[key]=store('Schedule:Day:Interval',name+'_D'+str(len(days)+1),body)
        return days[key]

    by_key={_DAY_KEYS[day]:make_day(seq) for tag,seq in edits.items() for day in _EDIT_DAYS[tag]}
    result=[]
    for span,week in spans:
        # A zero design level suppresses every original day, even if the raw
        # fractions were nonzero. Keep all unedited and special days at zero.
        changed=dict(week)
        for key,ref in week.items():
            if key in by_key:changed[key]=by_key[key]
            elif zero_base:changed[key]=make_day([0]*24)
            elif isinstance(ref,list):changed[key]=make_day(ref)
        group=tuple(sorted(changed.items()))
        if group not in weeks:
            weeks[group]=store('Schedule:Week:Daily',name+'_W'+str(len(weeks)+1),changed)
        result.append(dict(span,schedule_week_name=weeks[group]))
    key=store('Schedule:Year',name,dict(**type_ref,schedule_weeks=result))
    for kind,objects in additions.items():m.setdefault(kind,{}).update(objects)
    if details is not None:
        details.update(original=original or None,applied=key,changed_days=list(edits),week_count=len(result),
                       special_days='zero_preserved' if zero_base else 'retained')
    return key

def apply_time(m,source,period):
    rp=_single(m,'RunPeriod')
    initial=source['native_import']['period']
    if period==initial:return
    year=rp.get('begin_year')
    if year is not None and rp.get('end_year',year)!=year:
        raise ValueError('跨自然年的原始日历不能直接缩短，请核对起止年。')
    weekday=rp.get('day_of_week_for_start_day','').lower()
    if year:
        offset=dt.date(year,*period[:2]).weekday()
    elif weekday in DAYS:
        offset=(DAYS.index(weekday)+(dt.date(2025,*period[:2])-dt.date(2025,*initial[:2])).days)%7
    else:offset=None
    if offset is not None:rp['day_of_week_for_start_day']=DAYS[offset].title()
    for k,v in zip(('begin_month','begin_day_of_month','end_month','end_day_of_month'),period):rp[k]=v

def usage_check(base,content):
    from usage_schedules import actual_pair
    for old,row in zip(base['usage']['rooms'],content['rooms']):
        src=base['usage_sources'][old['id']]['native']
        if 'gain_settings' in row:
            raise ValueError('原模型保留人员活动量和得热分配。更改原生得热系数前，需核对显热和潜热的分配方式。')
        for k in LOADS:
            val=actual_pair(row['loads'][k],row['area_m2'])
            if old['loads'][k]!=val and not src[k]['supported']:
                raise ValueError(old['zone']+' 的该项计划不能直接替换。'+src[k]['reason'])
        if row['hvac'] and not src['available']['supported'] and old['hvac']['available']!=row['hvac']['available']:
            raise ValueError(old['zone']+' 的空调作息不能直接替换。'+src['available']['reason'])

def apply_configuration(m,report,record,s,effective,mode):
    from model_adapter import changes
    before=deepcopy(m)
    b=record['factors']['building']
    op=record['factors']['condition']['operation']
    units=unit_map(m)
    altered=[]
    for old,row in zip(s['usage']['rooms'],effective['rooms']):
        prefix='WB_'+row['id']+'_'
        src=s['usage_sources'][row['id']]['native']
        for k in LOADS:
            edits=_schedule_changes(old['loads'][k],row['loads'][k])
            if not edits:continue
            conf=src[k]
            if not conf['supported']:raise ValueError(conf['reason'])
            kind,field,num,per,method,mode_name=LOADS[k]
            obj=m[kind][conf['name']]
            ratio=conf['scale']
            zero=ratio==0
            change=dict(zone=row['zone'],channel=k,original_design_level=ratio)
            if zero:
                ratio=max(max(seq) for seq in edits.values())
                if ratio<=0:continue
                change['note']='原设计值为 0，按本次最高实际值设置独立设计值。其他日及特殊日仍为 0。'
            # Round-tripping an unchanged value through design-level division can
            # alter its last bit. Keep the original nominal fractions verbatim.
            native=_week(m,conf['schedule']) if not zero else None
            relative={}
            for tag,seq in edits.items():
                day=_EDIT_DAYS[tag][0]
                relative[tag]=[native[day][h] if native and v==old['loads'][k][tag][h] else v/ratio
                               for h,v in enumerate(seq)]
            if any(max(seq)>1 for seq in relative.values()):
                change['note']='本次实际值超过原设计值，已为该项建立独立作息，允许超过 100%。'
            change['design_level']=ratio
            obj[field]=schedule(m,prefix+k,relative,conf['schedule'],zero_base=zero,details=change)
            if zero:
                obj[method]=mode_name
                obj.pop(per,None);obj[num]=ratio
            altered.append(change)
        if mode=='controlled' and row['hvac']:
            edits=_schedule_changes(old['hvac']['available'],row['hvac']['available'])
            if not edits:continue
            conf=src['available']
            if not conf['supported']:raise ValueError(conf['reason'])
            device=m[IDEAL][units[row['zone']]]
            change=dict(zone=row['zone'],channel='available')
            device['availability_schedule_name']=schedule(m,prefix+'available',edits,
                device.get('availability_schedule_name',''),details=change)
            altered.append(change)
    report.update(usage_configuration=effective,usage_version=b.get('usage_profile'),gain_parameters={},
                  operation_overrides=op.get('overrides',{}),usage_differences=changes(before,m),
                  native_source=s['native_import'],native_schedule_changes=altered)
    return m,report

def pin_back(m,inv,applied):
    """Keep the old absorptance of the back face when changing only the exterior."""
    for entry in applied:
        old=inv[entry['surface']]
        if old['boundary']!='Outdoors' or old['kind']!=SURF:continue
        lay=old['layers'][0]
        if lay['kind'] not in ('Material','Material:NoMass'):continue
        name=m['Construction'][entry['construction']]['outside_layer']
        new=m[lay['kind']][name]
        if new.get('solar_absorptance')!=lay['values'].get('solar_absorptance'):
            new.setdefault('solar_absorptance_inside_face',lay['values'].get('solar_absorptance',.7))
            entry['preserved_inside_absorptance']=new['solar_absorptance_inside_face']

def _wire_onoff(model,rooms):
    """Use the workbench controller, keeping each native device and its connections."""
    def add(k,n,**values):
        model.setdefault(k,{})[_unique(model,k,n)]=values
    def output(n,f):
        rows=model.setdefault('Output:Variable',{})
        key='WB_'+digest((n,f))[:16]
        add('Output:Variable',key,variable_name=n,key_value='*',reporting_frequency=f)
    globals_=[];initial=[];programs=[]
    units=unit_map(model)
    for room in rooms:
        zone=room['zone'];prefix='WBN_'+room['id']
        eq=model[IDEAL][units[zone]]
        old=eq.get('availability_schedule_name')
        ids={}
        for k,v in room['hvac'].items():
            if k=='available' and old:ids[k]=old;continue
            key=prefix+'_Schedule_'+k
            if any(get(model,kind,key) is not None for kind in model if kind.startswith('Schedule:')):
                raise ValueError('已有同名日程 '+key)
            add('Schedule:Constant',key,hourly_value=v if k!='available' else 1)
            ids[k]=key
        for key,row in list(model.get(CTRL,{}).items()):
            if row.get('zone_or_zonelist_name','').casefold()==zone.casefold():del model[CTRL][key]

        state=prefix+'_state';ref=prefix+'_ref';prev=prefix+'_previous'
        globals_ += [state,ref,prev];initial += [f'SET {state} = 0',f'SET {ref} = 20',f'SET {prev} = 0']
        add('EnergyManagementSystem:Sensor',prefix+'_T',output_variable_or_output_meter_index_key_name=zone,output_variable_or_output_meter_name='Zone Mean Air Temperature')
        for k,sid in ids.items():
            add('EnergyManagementSystem:Sensor',prefix+'_'+k,output_variable_or_output_meter_index_key_name=sid,output_variable_or_output_meter_name='Schedule Value')
        ctrl=prefix+'_control';enable=prefix+'_enable'
        for name in [ctrl,enable]:
            # Nonzero seed is required by the thermostat input checker; EMS
            # overwrites both schedules before each heat-balance prediction.
            add('Schedule:Constant',name,hourly_value=1)
            add('EnergyManagementSystem:Actuator',name+'_act',actuated_component_unique_name=name,actuated_component_type='Schedule:Constant',actuated_component_control_type='Schedule Value')
        t=prefix+'_T';lo=prefix+'_low';heat=prefix+'_heat';cool=prefix+'_cool';hi=prefix+'_high';av=prefix+'_available'
        lines=[f'SET {ref} = {t}',f'SET {prev} = {state}',f'IF {av} <= 0',f' SET {state} = 0',
               f'ELSEIF ({state} == 1) && ({t} < ({heat} - 0.01))',f' SET {state} = 1',
               f'ELSEIF ({state} == 2) && ({t} > ({cool} + 0.01))',f' SET {state} = 2',
               f'ELSEIF {t} < {lo}',f' SET {state} = 1',f'ELSEIF {t} > {hi}',f' SET {state} = 2',
               'ELSE',f' SET {state} = 0','ENDIF',f'SET {ctrl}_act = {state}',f'SET {enable}_act = 0',
               f'IF {state} > 0',f' SET {enable}_act = 1','ENDIF']
        pname=prefix+'_controller';add('EnergyManagementSystem:Program',pname,lines=[{'program_line':l} for l in lines]);programs.append({'program_name':pname})
        for label,var in [('Mode',state),('Reference Temperature',ref),('Previous Mode',prev)]:
            outname=zone+' Control '+label
            add('EnergyManagementSystem:OutputVariable',outname,ems_variable_name=var,type_of_data_in_variable='Averaged',update_frequency='ZoneTimestep');output(outname,'Timestep')
        add('ThermostatSetpoint:SingleHeating',prefix+'_heating',setpoint_temperature_schedule_name=ids['heat'])
        add('ThermostatSetpoint:SingleCooling',prefix+'_cooling',setpoint_temperature_schedule_name=ids['cool'])
        add('ZoneControl:Thermostat',prefix+'_thermostat',zone_or_zonelist_name=zone,control_type_schedule_name=ctrl,
            control_1_object_type='ThermostatSetpoint:SingleHeating',control_1_name=prefix+'_heating',
            control_2_object_type='ThermostatSetpoint:SingleCooling',control_2_name=prefix+'_cooling')
        eq['availability_schedule_name']=enable
    add('EnergyManagementSystem:GlobalVariable','Controller memory',variables=[{'erl_variable_name':v} for v in globals_])
    add('EnergyManagementSystem:Program','InitializeControllers',lines=[{'program_line':l} for l in initial])
    add('EnergyManagementSystem:ProgramCallingManager','Initialize',energyplus_model_calling_point='BeginNewEnvironment',programs=[{'program_name':'InitializeControllers'}])
    add('EnergyManagementSystem:ProgramCallingManager','Control',energyplus_model_calling_point='BeginTimestepBeforePredictor',programs=programs)

def apply_native_legacy(model,report,record,catalog,params):
    """Only an explicit on/off choice replaces a native thermostat."""
    from model_adapter import changes
    before=deepcopy(model)
    usage=report['usage_configuration']
    zones=set(params.get('zones') or [r['zone'] for r in usage['rooms'] if r['conditioned']])
    rooms=[r for r in usage['rooms'] if r['zone'] in zones and r.get('hvac')]
    if not rooms or {r['zone'] for r in rooms}!=zones:raise ValueError('请核对启停空调房间。')
    _wire_onoff(model,rooms)
    report.setdefault('differences',[]).extend(changes(before,model))
    report.update(thermal_control=dict(mode='legacy',zones=sorted(zones),
                      source='native_onoff',preserved_dehumidification=True),
                  exact_input_match=False,generated_model_digest=digest(model))
    return model,report

def retain_outputs(model,original,record):
    """Keep native requests at source frequencies and coalesce platform additions."""
    if record['factors']['building'].get('definition_status')!='checked_energyplus_import':return
    def norm(s):return str(s or '').strip().casefold()
    def key(v):
        return norm(v.get('key_value') or '*'),norm(v['variable_name']),norm(v.get('schedule_name')),norm(v.get('reporting_frequency') or 'Hourly')
    rows=model.setdefault('Output:Variable',{})
    merged={key(v) for v in rows.values()}
    for name,item in original.get('Output:Variable',{}).items():
        k=key(item)
        if k in merged:continue
        if k[0]!='*' and ('*',*k[1:]) in merged:continue
        if k[0]=='*':
            for other in [n for n,row in rows.items() if key(row)[1:]==k[1:]]:
                del rows[other]
        row=deepcopy(item)
        row.setdefault('reporting_frequency','Hourly')
        row.setdefault('key_value','*')
        rows['WB_Original_'+digest([name,item])[:20]]=row
        merged.add(k)
    for kind in ('Output:Meter','Output:Meter:MeterFileOnly','Output:Meter:Cumulative','Output:Meter:Cumulative:MeterFileOnly'):
        if kind in original:model[kind]=deepcopy(original[kind])

