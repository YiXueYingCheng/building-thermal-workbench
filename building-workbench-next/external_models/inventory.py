"""Read explicit output requests. Never promote an SQL dictionary row to verified data."""
from .g59b_model import _Model, _s
from collections import defaultdict

METER=('output:meter','output:meter:meterfileonly','output:meter:cumulative','output:meter:cumulative:meterfileonly')
GRAIN={'timestep':'step','zonetimestep':'step','hourly':'hour','daily':'day','monthly':'month','environment':'period','runperiod':'period','detailed':'detail'}
def norm(v):
    return str(v or '').strip().casefold()
def meter_requests(content,filename):
    m=_Model(content,filename)
    if m.fmt=='IDF':
        rows=((r[0].casefold(),r[1:],None) for r,_ in m.rows if r[0].casefold() in METER)
    else:
        rows=((k,[o.get('key_name'),o.get('reporting_frequency')],name) for k in METER for name,o in m.group(k))
    found=[]
    for kind,row,objname in rows:
        name,freq=(_s(x) for x in (row+[None,None])[:2])
        if not name:continue
        found.append(dict(object='*',variable=name,frequency=freq or 'Hourly',schedule=None,
           meter=True,file_only='meterfileonly' in kind,cumulative='cumulative' in kind))
    return found

def match_requests(desc,history,*,applicability=None):
    lookup=defaultdict(list)
    for s in history['series']:
        lookup[norm(s['name']),s['grain'],bool(s['is_meter'])].append(s)
    seen=set()
    result=[]
    for r in [*desc['existing'],*desc['meters']]:
        grain=GRAIN.get(norm(r['frequency']).replace(' ',''))
        wildcard=r['object']=='*'
        candidates=lookup.get((norm(r['variable']),grain,bool(r.get('meter'))),[])
        check=not grain or r.get('cumulative') or (not wildcard and any(c in r['object'] for c in r'\[]^$|*?+{}'))
        ids=[s['dictionary_id'] for s in candidates if not check and
             (wildcard or norm(r['object'])==norm(s['object'])) and norm(r.get('schedule'))==norm(s.get('schedule'))]
        item={**r,'grain':grain,'ids':ids,'count':len(ids),'status':'verify' if check else 'listed' if ids else 'unlisted'}
        if r.get('cumulative'):item['reason']='累计表需另核对'
        elif check:item['reason']='频率或匹配表达式待核对'
        elif not ids:
            item['reason']='原库未保存该对象、指标及频率的记录。'
            if r.get('meter') and norm(r['variable'])=='naturalgas:facility':
                from .reuse_match import _gas_state
                diagnostics=_gas_state(applicability or {},history['series'])
                if diagnostics:
                    item['status']='not_applicable' if diagnostics['kind']=='not_applicable' else 'verify'
                    item.update(reason=diagnostics['reason'],basis=diagnostics['basis'])
        result.append(item);seen.update(ids)
    return dict(items=result,matched=len(seen),dictionary=len(history['series']),
        unmatched_ids=[s['dictionary_id'] for s in history['series'] if s['dictionary_id'] not in seen],
        history_only=True,note='比较输入请求与结果字典。已登记不代表每个区间都有数值。不适用项无需补算，未保存或待核对项也不能填零。')

