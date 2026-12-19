"""Read-only discovery for a specific roof/zone question. No queue commands."""
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode
import json
import re
import sqlite3
from datetime import date

from foundation import owned
from output_resolution import days
from result_timeline import require
from research_questions import handle


def filters(query):
    allowed = {'city', 'surface', 'start', 'end', 'focus', 'batch', 'index', 'sha', 'frequency', 'days', 'season'}
    require(isinstance(query,dict) and set(query)<=allowed, '研究范围只能包含地点、来源、屋面、时段及指标。')
    f = {}
    for k,v in query.items():
        if isinstance(v, list):
            require(len(v)==1, '不能重复指定同一个条件。')
            v=v[0]
        require(isinstance(v,str) and v.strip()==v and v.isprintable() and 0<len(v)<=160, '研究条件无效。')
        f[k]=v
    pin = {'batch','index','sha'}
    require(not pin.intersection(f) or (pin<=f.keys() and re.fullmatch('batch_[a-f0-9]{32}',f['batch'])
            and re.fullmatch('[0-9]{1,9}', f['index']) and re.fullmatch('[0-9a-f]{64}', f['sha'])),
            '请用原批次、算例序号与结果指纹共同定位。')
    require('batch' in f or f.get('city'), '请指定地点，或指定已核对的原批次。')
    require(f.setdefault('focus','outside') in ('outside','inside','inward')
            and f.setdefault('frequency','Timestep') in ('Timestep','Hourly')
            and f.get('season','summer')=='summer','请核对观测量、保存频率或季节。')
    require('days' not in f or f['days'].isdigit() and 1<=int(f['days'])<=31, '请指定 1 至 31 天。')
    require(('start' in f)==('end' in f),'请选择完整日期范围。')
    if 'start' in f:
        require(all(re.fullmatch(r'\d\d-\d\d',f[k]) for k in ('start','end')),'请使用 MM-DD 日期。')
        n=(date.fromisoformat('2025-'+f['end'])-date.fromisoformat('2025-'+f['start'])).days+1
        require(1<=n<=31 and ('days' not in f or n==int(f['days'])), '时段与天数不一致或超过 31 天。')
    return f


def find_sources(root, f):
    path = owned(Path(root)/'data/execution/queue.sqlite',root)
    if not path.is_file():
        return []
    clause, args = '', []
    if 'batch' in f:
        clause=' WHERE j.batch=? AND j.idx=?'
        args=[f['batch'],int(f['index'])]
    rows=[]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        sql="""SELECT j.batch,j.idx,j.result_sha256,j.status,
            json_extract(b.plan,'$.cases['||j.idx||'].city'),
            json_extract(b.plan,'$.cases['||j.idx||'].period'),
            json_extract(b.plan,'$.record_name'), json_extract(b.plan,'$.revision'),
            json_extract(b.plan,'$.probe_derivation.source'),
            json_extract(b.plan,'$.cases['||j.idx||'].step_minutes')
            FROM jobs j JOIN batches b ON j.batch=b.id"""
        for b,i,h,s,city,p,name,rev,parent,step in db.execute(sql+clause+' ORDER BY j.updated DESC,j.batch,j.idx',args):
            if not p or f.get('city','').casefold() not in (city or '').casefold():
                continue
            period=json.loads(p)
            if f.get('season') and not (6<=period[0]<=period[2]<=8):
                continue
            if 'start' in f:
                lo,hi=('%02d-%02d'%tuple(period[k:k+2]) for k in (0,2))
                if not lo<=f['start']<=f['end']<=hi:
                    continue
            elif 'days' in f and days(period)!=int(f['days']):
                continue
            if 'batch' in f:
                require(h==f['sha'],'结果指纹已改变，请重新选择。')
            rows.append(dict(batch=b,index=i,sha=h,status=s,city=city,period=period,step_minutes=step,
                             name=name,revision=rev,parent=json.loads(parent) if parent else None))
            if len(rows)>80:
                raise ValueError('候选算例过多，请指定日期或通过结果索引选择一个批次。')
    return rows


def _params(f, row):
    return {k:f[k] for k in ('start','end','surface','frequency','focus') if k in f} | {
        k:row[k] for k in ('batch','index','sha')}


def _answer(root,store,query):
    f=filters(query)
    sources=find_sources(root,f)
    result=dict(schema=1,scope=f,choices=sources,readonly=True,status='choose',new_cases=None)
    eligible=[r for r in sources if r['status'] in ('passed','reused') and r['sha']]
    if not eligible:
        return dict(result,status='unavailable',message='没有匹配的自动核验结果。请核对地点、天数和结果状态。')
    # A derivative can only answer for its parent through the full physical
    # and SQL checks below. Never select the newest of unrelated versions.
    refs={(r['batch'],r['index'],r['sha']) for r in eligible}
    originals=[]
    for r in eligible:
        p=r['parent'] or {}
        if (p.get('batch'),p.get('index'),p.get('sha256')) not in refs:
            originals.append(r)
        r['link']='/research-questions.html?'+urlencode(_params(f,r))
    if len(originals)!=1:
        return dict(result,message='存在不同来源。请从候选中明确指定一个原结果，不能并用不同方案的两条曲线。')
    primary=originals[0]
    q=_params(f,primary)
    answer=handle(root,q)
    result.update(original=primary,answer=answer,message=answer['message'],link=primary['link'])
    if answer['status']=='choose':
        if 'surface' in f and 'surface' not in answer:
            result['status']='object_missing'
        return result
    if answer['status']=='ready':
        return dict(result,status='ready',new_cases=0)
    proposal=answer.get('suggestion')
    if not proposal or not answer['links'].get('probe'):
        return dict(result,status='missing',message='原时序不足，不能自动按当前范围补测。请核对频率和时段。')
    point={k:proposal[k] for k in ('zone','fields')}
    point['wall']=proposal['surface']
    ref=dict(batch=q['batch'],index=q['index'],sha256=q['sha'])
    from probe_planning import resolve as plan
    try:
        checked=plan(root,store,dict(source=ref,points=[point],tier='selected'))
    except (ValueError, OSError, KeyError) as exc:
        text=str(exc) if isinstance(exc,ValueError) else '请先核对原模型、气象、作息和程序。'
        return dict(result,status='unavailable',message='已有结果缺项，补测依据未通过。'+text)
    result['checked']=checked['checked']
    result['rejected']=checked['rejected']
    if checked['reused']:
        hit=checked['reused']
        r=hit['source']
        q.update(batch=r['batch'],index=r['index'],sha=r['sha256'])
        answer=handle(root,q)
        require(answer['status']=='ready' and answer['source']['sql_sha256']==hit['sql_sha256']
                and answer['zone']==proposal['zone'], '复用依据已有变化，请重新核对。')
        return dict(result,status='ready',answer=answer,new_cases=0,link='/research-questions.html?'+urlencode(q),
                    reuse=dict(source=r,reason=hit['reason'],physical_digest=hit['physical_digest']),
                    message='同条件的已存结果完整覆盖本题，两项取自同一次计算。')
    result['plan']=checked['derivation']
    result['cost']=checked.get('cost')
    result['new_cases']=checked['new_cases']
    review=checked['review']
    if review:
        result['review']={k:review[k] for k in ('id','record_name','revision','existing_batch') if k in review}
    if review and review.get('existing_batch'):
        return dict(result,status='registered',message='已登记补测批次，请检查进度或核对失败原因。不要重复提交。')
    return dict(result,status='missing',message='如需回答，建议只补所选。沿用原完整时段另算一次，需要独立确认预算。')


def resolve(root,store,query):
    result=_answer(root,store,query)
    result['frequency_note'] = (result.get('answer') or {}).get(
        'frequency_note', '尚未确定唯一来源，不能确认模型求解步长或实际保存频率。')
    if result.get('original'):
        from output_footprint import footprint
        def ref(v):
            return dict(batch=v['batch'],index=v['index'],sha256=v.get('sha',v.get('summary_sha256')))
        try:
            result['files']=footprint(root,[ref(result['original']),ref(result['answer']['source'])])
        except (ValueError,OSError,KeyError,sqlite3.Error):
            result['files']=dict(rows=[],note='登记文件未能完整核实，体积未知。')
    return result

