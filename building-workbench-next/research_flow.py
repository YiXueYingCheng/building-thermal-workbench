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
from result_purpose import preview


def filters(query):
    allowed = {'city', 'surface', 'start', 'end', 'focus', 'batch', 'index', 'sha', 'frequency', 'days', 'season', 'minutes', 'brief'}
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
            and f.setdefault('frequency','auto') in ('auto','Timestep','Hourly')
            and f.get('season','summer')=='summer','请核对观测量、保存频率或季节。')
    require(f.get('brief','1')=='1', '精简返回请使用 brief=1。')
    if 'minutes' in f:
        require(re.fullmatch(r'[1-9][0-9]?',f['minutes']) and int(f['minutes'])<=60,
                '请填写 1 至 60 的整数分钟。逐日或更粗的值无法回答日内峰值。')
        wanted = 'Hourly' if f['minutes']=='60' else 'Timestep'
        require(f['frequency'] in ('auto',wanted), '指定的分钟数与保存频率不一致。')
        f['frequency'] = wanted
    require('days' not in f or f['days'].isdigit() and 1<=int(f['days'])<=31, '请指定 1 至 31 天。')
    require(('start' in f)==('end' in f),'请选择完整日期范围。')
    if 'start' in f:
        require(all(re.fullmatch(r'\d\d-\d\d',f[k]) for k in ('start','end')),'请使用 MM-DD 日期。')
        n=(date.fromisoformat('2025-'+f['end'])-date.fromisoformat('2025-'+f['start'])).days+1
        require(1<=n<=31 and ('days' not in f or n==int(f['days'])), '时段与天数不一致或超过 31 天。')
    return f


def find_sources(root, f, *, parent=None):
    path = owned(Path(root)/'data/execution/queue.sqlite',root)
    if not path.is_file():
        return []
    clause, args = '', []
    if parent:
        clause=""" WHERE json_extract(b.plan,'$.probe_derivation.source.batch')=?
                    AND json_extract(b.plan,'$.probe_derivation.source.index')=?
                    AND json_extract(b.plan,'$.probe_derivation.source.sha256')=?"""
        args=[parent['batch'],parent['index'],parent['sha256']]
    elif 'batch' in f:
        clause=' WHERE j.batch=?'
        args=[f['batch']]
        if 'index' in f:
            clause+=' AND j.idx=?'
            args.append(int(f['index']))
    rows=[]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        sql="""SELECT j.*,
            json_extract(b.plan,'$.cases['||j.idx||'].city') AS city,
            json_extract(b.plan,'$.cases['||j.idx||'].period') AS period,
            json_extract(b.plan,'$.record_name') AS name, json_extract(b.plan,'$.revision') AS revision,
            json_extract(b.plan,'$.probe_derivation.source') AS parent,
            json_extract(b.plan,'$.cases['||j.idx||'].step_minutes') AS step_minutes,
            json_extract(b.plan,'$.cases['||j.idx||'].mode') AS mode
            FROM jobs j JOIN batches b ON j.batch=b.id
            AND typeof(j.idx)='integer' AND j.idx>=0 AND j.idx<json_array_length(b.plan,'$.cases')"""
        for row in db.execute(sql+clause+' ORDER BY j.updated DESC,j.batch,j.idx',args):
            city,p=row['city'],row['period']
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
            if 'sha' in f:
                require(row['result_sha256']==f['sha'],'结果指纹已改变，请重新选择。')
            rows.append(dict(row,period=period))
            if len(rows)>80 and 'batch' not in f and not parent:
                raise ValueError('候选算例过多，请指定日期或通过结果索引选择一个批次。')
    def candidate(job):
        keys=('batch','status','city','period','step_minutes','name','revision','mode')
        return dict({k:job[k] for k in keys}, index=job['idx'], sha=job['result_sha256'],
                    parent=json.loads(job['parent']) if job['parent'] else None,
                    purpose=preview(root,job,selected='index' in f))
    return [candidate(row) for row in rows]


def _params(f, row):
    return {k:f[k] for k in ('start','end','surface','frequency','focus') if k in f} | {
        k:row[k] for k in ('batch','index','sha')}


def _existing_steps(root, ref, point, rows):
    """Only check registered children. Do not plan a new run for an hourly gap."""
    from output_reuse import reuse
    result = dict(checked=0, rejected=[], reused=None)
    for row in rows:
        if (row.get('parent') != ref or row['status'] not in ('passed','reused')
                or row.get('purpose',{}).get('state') != 'automatic'):
            continue
        child = dict(batch=row['batch'], index=row['index'], sha256=row['sha'])
        decision = reuse(root, ref, child, 'selected', points=[point])
        result['checked'] += 1
        if decision['reusable']:
            require(decision['target']==ref and decision['source']==child, '复用依据已有变化，请重新核对。')
            result['reused'] = decision
            break
        if len(result['rejected']) < 5:
            result['rejected'].append(dict(batch=row['batch'], reason=decision['reason']))
    return result


def _answer(root,store,query):
    f=filters(query)
    sources=find_sources(root,f)
    result=dict(schema=1,scope=f,choices=sources,readonly=True,status='choose',new_cases=None)
    eligible=[r for r in sources if r['status'] in ('passed','reused') and r['sha']
              and r.get('purpose',{}).get('state') in (None,'automatic','unexamined')]
    if not eligible:
        message=('选择一条记录核对原件，查看签收范围或待复核原因。' if sources else
                 '没有匹配的自动核验结果。请核对地点、天数和结果状态。')
        return dict(result,status='unavailable',message=message)
    # A derivative can only answer for its parent through the full physical
    # and SQL checks below. Never select the newest of unrelated versions.
    refs={(r['batch'],r['index'],r['sha']) for r in eligible}
    originals=[]
    for r in eligible:
        p=r['parent'] or {}
        if (p.get('batch'),p.get('index'),p.get('sha256')) not in refs:
            originals.append(r)
        if 'minutes' in f and f['frequency']=='Timestep' and r.get('step_minutes')!=int(f['minutes']):
            r['frequency_mismatch']=True
        else:
            r['link']='/research-questions.html?'+urlencode(_params(f,r))
    if any(r not in eligible and r['status'] in ('passed','reused','review') for r in sources):
        return dict(result,message='有的来源用途受限。请选择要核对的原算例，不会自动换用另一份结果。')
    if len(originals)!=1:
        return dict(result,message='存在不同来源。请从候选中明确指定一个原结果，不能并用不同方案的两条曲线。')
    primary=originals[0]
    if primary.get('purpose',{}).get('state') == 'unexamined':
        return dict(result,message='请先选定这份汇总，再核对用途与记录。')
    if primary.get('frequency_mismatch'):
        step = primary.get('step_minutes') or '未核实'
        return dict(result, status='unavailable', original=primary, reason='frequency_mismatch',
                    message=f"指定每 {f['minutes']} 分钟。该算例求解步长为 {step} 分钟，逐步与逐时均不匹配。"
                            '请明确改选保存频率或另选来源。未替换记录，也未估计补算量。')
    if 'start' not in f and days(primary['period'])>31:
        primary.pop('link',None)
        return dict(result,message='请选择原时段内连续 1 至 31 天，再核对屋面和房间的记录。')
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
    existing_only=answer.get('check_timestep_reuse')
    if not proposal or not (existing_only or answer['links'].get('probe')):
        return dict(result,status='missing',message='原时序不足，不能自动按当前范围补测。请核对频率和时段。')
    point={k:proposal[k] for k in ('zone','fields')}
    point['wall']=proposal['surface']
    ref=dict(batch=q['batch'],index=q['index'],sha256=q['sha'])
    try:
        if existing_only:
            rows=find_sources(root,{},parent=ref) if 'batch' in f else sources
            checked=_existing_steps(root,ref,point,rows)
        else:
            from probe_planning import resolve as plan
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
        require(answer['status']=='ready' and answer['frequency']=='Timestep'
                and answer['source']['sql_sha256']==hit['sql_sha256']
                and all(answer[k]==proposal[k] for k in ('surface','zone','start','end')),
                '复用依据已有变化，请重新核对。')
        return dict(result,status='ready',answer=answer,new_cases=0,link='/research-questions.html?'+urlencode(q),
                    reuse=dict(source=r,reason=hit['reason'],physical_digest=hit['physical_digest']),
                    message='同条件的已存结果完整覆盖本题，两项取自同一次计算。')
    if existing_only:
        return dict(result,status='missing',message='原逐时记录有缺项，未核实可复用的同源逐步配对。请核对频率和时段。')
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
    original=result.get('original')
    scope=result['scope']
    if original:
        scope={**scope, **{k:original[k] for k in ('batch','index','sha')}}
    result['query_url']='/api/research-flow?'+urlencode(scope)
    full={k:v for k,v in scope.items() if k!='brief'}
    result['question_url']='/research-flow.html?'+urlencode(full)
    if result.get('reason')=='frequency_mismatch':
        result['frequency_note']='未读取其他频率的峰值。'
        return result
    if result['status']=='unavailable' and result['choices'] and not result.get('answer'):
        result['frequency_note']='用途登记不代表测点齐全。核对依据只读原件，不会签收或提交。'
        return result
    result['frequency_note'] = (result.get('answer') or {}).get(
        'frequency_note', '尚未确定唯一来源，不能确认模型求解步长或实际保存频率。')
    answer = result.get('answer') or {}
    if result['status']=='ready':
        # Locations always follow the measured source, including a proven derivative.
        ref=answer['source']
        if 'minutes' in scope:
            require(answer['saved_minutes']==int(scope['minutes']), '实际记录与指定分钟数不符，请重新核对来源。')
        for day in answer['days']:
            for key, variable in zip(('surface_peak','air_peak'),answer['required'],strict=True):
                peak=day[key]
                where=dict(batch=ref['batch'],index=ref['index'],sha=ref['summary_sha256'],
                           variable=variable['variable'],time=peak['start'])
                peak['reading_url']='/api/result-timeline/reading?'+urlencode(
                    dict(where,start=day['date'],end=day['date']))
                peak['catalog_url']='/agent-tasks.html?'+urlencode(dict(where,day=day['date']))
                peak['chart_url']=result['link']+'&point='+str(peak['point'])
    if 'brief' in scope and answer:
        answer['intervals_returned_in_full']=len(answer.pop('series',[]))
        result['full_url']='/api/research-flow?'+urlencode(full)
    other = answer.get('alternative')
    if other and result['status'] in ('missing', 'unavailable'):
        requested = '逐步' if answer['frequency']=='Timestep' else '逐时'
        note = f"本次指定的{requested}记录不齐。若接受{other['label']}区间均值，可直接查看同一算例的已有记录。"
        if result['status']=='unavailable':
            note += result['message']
        elif result.get('review'):
            note += '已有补测预算，请核对已有进度。'
        elif result.get('plan'):
            note += f'仅在仍需{requested}读数时考虑补测，提交前须另行确认预算。'
        result['message'] = note
    if result.get('original'):
        from output_footprint import footprint
        def ref(v):
            return dict(batch=v['batch'],index=v['index'],sha256=v.get('sha',v.get('summary_sha256')))
        try:
            result['files']=footprint(root,[ref(result['original']),ref(result['answer']['source'])])
        except (ValueError,OSError,KeyError,sqlite3.Error):
            result['files']=dict(rows=[],note='登记文件未能完整核实，体积未知。')
    return result

