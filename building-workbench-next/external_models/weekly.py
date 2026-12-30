"""Ordinary-week declarations for flat, unambiguous schedules. Never read an external file."""
from __future__ import annotations
import math
from collections import defaultdict
from .g59b_model import _Model, _s, _num, _list
DAYS=('sunday','monday','tuesday','wednesday','thursday','friday','saturday')
USES={'people':'人员在室','lights':'照明','electricequipment':'用电设备','gasequipment':'燃气设备',
      'zoneinfiltration:designflowrate':'渗透风','zoneventilation:designflowrate':'通风'}
def _intervals(pairs):
    result=[]
    last=0
    for t,v in pairs:
        try:
            h,m=map(int,str(t).split(':'))
            minute=h*60+m
        except (ValueError,TypeError):
            return
        v=_num(v)
        if not 0<=m<60 or not last<minute<=1440 or v is None or not math.isfinite(v):
            return
        result.append([f'{h:02d}:{m:02d}',v])
        last=minute
    if last==1440:return result

def enrich(model, data, filename):
    if not model['schedules']:return
    src=_Model(data,filename)
    norm=lambda x:_s(x).casefold()
    days={};weeks={};annual={};units={};uses=defaultdict(list);types={}
    def label(k,n):
        if src.fmt=='IDF':
            row=src.rows[src.ids[k,n]][0]
            return row[2] if len(row)>2 else ''
        return src.find(k,n)[1].get('schedule_type_limits_name','')
    for n,o in src.group('schedule:day:interval'):
        if '_values' in o:
            raw=o['_values']
            if len(raw)%2:continue
            fields=src.rows[src.ids['schedule:day:interval',n]][0]
            if len(fields)<4 or norm(fields[3]) not in ('no',''):continue
            it=zip(raw[::2],raw[1::2])
        else:
            if norm(o.get('interpolate_to_timestep')) not in ('no',''):continue
            it=((a.get('time'),a.get('value_until_time')) for a in _list(o.get('data')) if isinstance(a,dict))
        days[norm(n)]=_intervals(it)
    for n,o in src.group('schedule:day:hourly'):
        days[norm(n)]=_intervals((f'{i:02d}:00',o.get(f'hour_{i}')) for i in range(1,25))
    for n,o in src.group('schedule:week:daily'):
        refs=o.get('_days') or [o.get(d+'_schedule_day_name') for d in DAYS]
        if len(refs)<7:continue
        row={d[:3]:days.get(norm(r)) for d,r in zip(DAYS,refs)}
        if all(row.values()):weeks[norm(n)]={d:row[d] for d in ('mon','tue','wed','thu','fri','sat','sun')}
    for n,o in src.group('schedule:year'):
        periods=o.get('_periods') or [[p.get(k) for k in ('schedule_week_name','start_month','start_day','end_month','end_day')]
                                      for p in _list(o.get('schedule_weeks')) if isinstance(p,dict)]
        if len(periods)==1 and list(map(_num,periods[0][1:]))==[1,1,12,31]:
            annual[norm(n)]=weeks.get(norm(periods[0][0]))
    spaces={norm(n):o.get('zone_name') for n,o in src.group('space')}
    targets={norm(x['name']):[x['name']] for x in model['zones']}
    targets.update({s:[z] for s,z in spaces.items() if z})
    def use(s,kind,n,z):
        if not norm(s):return
        for zone in targets.get(norm(z),[z]) or [z]:
            item={'kind':kind,'name':str(n or ''),'zone':str(zone or '')}
            if item not in uses[norm(s)]:uses[norm(s)].append(item)
    if src.fmt=='IDF':
        for f,_ in src.rows:
            if len(f)<3:continue
            t=norm(f[0])
            if t in ('spacelist','zonelist'):
                targets[norm(f[1])]=list(dict.fromkeys(spaces.get(norm(r)) or r for r in f[2:]))
            elif t=='scheduletypelimits':types[norm(f[1])]=f[5] if len(f)>5 else ''
        for f,_ in src.rows:
            t=norm(f[0])
            if t in USES and len(f)>3:
                use(f[3],USES[t],f[1],f[2])
                if t=='people' and len(f)>10:use(f[10],'人员活动水平',f[1],f[2])
    else:
        for t,key,sub in [('spacelist','spaces','space_name'),('zonelist','zones','zone_name')]:
            for n,o in src.group(t):
                targets[norm(n)]=list(dict.fromkeys(spaces.get(norm(r.get(sub))) or r.get(sub) for r in _list(o.get(key)) if isinstance(r,dict)))
        for n,o in src.group('scheduletypelimits'):types[norm(n)]=o.get('unit_type')
        for t,kind in USES.items():
            for n,o in src.group(t):
                z=o.get('zone_or_zonelist_or_space_or_spacelist_name') or o.get('zone_or_zonelist_name')
                use(o.get('number_of_people_schedule_name' if t=='people' else 'schedule_name'),kind,n,z)
                if t=='people':use(o.get('activity_level_schedule_name'),'人员活动水平',n,z)
    for r in model['controls']:
        for k,name in [('control_schedule','温控方式'),('heating_schedule','供暖设定'),('cooling_schedule','制冷设定')]:
            use(r.get(k),name,r.get('name'),r.get('zone'))
        for system in r.get('systems',[]):
            for k,name in [('availability_schedule','空调可用性'),('heating_availability_schedule','供暖可用性'),('cooling_availability_schedule','制冷可用性')]:
                use(system.get(k),name,system.get('name'),r.get('zone'))
    for r in model['schedules']:
        n=r['name']; t=norm(r.get('type'))
        r['uses']=uses.get(norm(n),[])
        if not t or r.get('actuated'):continue
        limit=label(t,n)
        r['limits']=limit
        unit=norm(types.get(norm(limit))) or norm(limit)
        r['units']={'temperature':'℃','activitylevel':'W/人','fraction':'比例','on/off':'开关'}.get(unit,'')
        if t=='schedule:year' and annual.get(norm(n)):
            r['days']=annual[norm(n)]
        elif r.get('value') is not None and t in ('schedule:constant','schedule:compact'):
            r['days']={d:[['24:00',r['value']]] for d in ('mon','tue','wed','thu','fri','sat','sun')}

