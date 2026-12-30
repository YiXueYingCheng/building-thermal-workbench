"""Prepare a native-input workbench review. No dispatch, file conversion or engine launch."""
from __future__ import annotations
import calendar
import datetime as dt
import json
import re
import shutil
from pathlib import Path

from . import g59c_prepare as prep
from .catalog import Problem, key, sha, changed
from .desk import Desk, Once, verify, registration
from .versions import Library
from .inventory import meter_requests, match_requests
from .g59b_model import parse_model
from .conditions import check_conditions
from .weekly import enrich

def declared_period(sim):
    rows=sim.get('periods',[])
    if sim.get('weather_run') is False or len(rows)!=1:return {}
    row=rows[0]
    try:
        y=row['begin_year'] or 2001
        first=dt.date(y,row['begin_month'],row['begin_day_of_month'])
        end_year=row['end_year'] or (y+int((row['end_month'],row['end_day_of_month'])<(first.month,first.day)))
        last=dt.date(end_year,row['end_month'],row['end_day_of_month'])
        if last<first:return {}
        return dict(days=(last-first).days+1, months=(last.year-first.year)*12+last.month-first.month+1,
            start=first.strftime('%m-%d'),end=last.strftime('%m-%d'),year=row['begin_year'] or None)
    except (ValueError,KeyError,TypeError,OverflowError):return {}

def increment(summary,desc,model):
    period=declared_period(model['simulation'])
    n=period.get('days')
    minutes=model['simulation'].get('step_minutes')
    steps=int(n*1440/minutes) if n and minutes and minutes>0 else None
    per={'Timestep':steps,'Hourly':n*24 if n else None,'Daily':n,'Monthly':period.get('months'),'RunPeriod':1 if n else None}
    count,readings,known=0,0,True
    for x in summary['added']:
        var=next((v for v in desc['variables'] if v['variable']==x['variable']),None)
        qty=(len(var['objects']) if var else None) if x['key']=='*' else 1
        intervals=per.get(x['frequency'])
        if not qty or not intervals:known=False
        else:
            count+=qty;readings+=qty*intervals
    return dict(**period,steps=steps,step_minutes=minutes,extra_series=count if known else None,
                extra_readings=readings if known else None,existing=len(desc['existing']))

def filtered_selection(s):
    keys=('scope','rev','model','db','proof')
    if not isinstance(s,dict) or not s.get('proof') or any(not isinstance(s.get(k,''),str) for k in keys):
        raise Problem('请先选择并核对一份输入。')
    return {k:s.get(k,'') for k in keys}

def input_info(result):
    m=result['summary'];notes=[]
    r=m.get('roof')
    if r and r.get('changed'):notes.append(f"{r['name']} 太阳吸收率 {r['old_solar']:g} → {r['solar']:g}")
    t=m.get('thermostat')
    if t and t.get('changed'):notes.append(f"{t['heat']:g}–{t['cool']:g} ℃")
    if (m.get('step') or {}).get('changed'):notes.append('调整求解步长')
    if m['added']:notes.append(f"增补 {len(m['added'])} 项输出")
    return ' · '.join(notes) or '保留原输入'

class Workbench(Desk):
    def __init__(self,workspace,profile=None):
        self.workspace=Path(workspace).absolute()
        self.private=self.workspace/'data'/('external-qa' if (profile or {}).get('qa') else 'external')
        self.versions=Library(self.private)
        super().__init__(self.private)
        self.interpret=Once(7)
        self.builds=Once(3)
        self.profile=profile or {}
        self.research=self.profile.get('study_reader')
        self.runtime=self.profile.get('registration') or self.workspace/'data/runtime-registration.json'
        self.default_epw=self.profile.get('study_weather')
        self.samples=self.profile.get('samples',{})
        # Scope names and presets belong to one host. A second server in the
        # same process must never inherit another workspace's selected folders.
        self.folders={slug:(Path(folder),title) for slug,(folder,title) in self.profile.get('folders',{}).items()}
        self.case_names={name:tuple(item) for name,item in self.profile.get('examples',{}).items()
                         if item[0] in self.folders}

    def features(self):
        meta={}
        for name,(scope,_,history) in self.case_names.items():
            title=self.profile.get('example_titles',{}).get(name) or self.folders[scope][1]
            row=dict(scope=scope,title=title,has_history=bool(history))
            for field in ('description','group'):
                value=self.profile.get('example_'+field+'s',{}).get(name)
                if value:row[field]=value
            meta[name]=row
        return dict(examples=list(meta),examples_meta=meta,studies=bool(self.research),
                    study_title=self.profile.get('study_title') or '已有研究档案',
                    study_examples=[name for name,item in meta.items() if item['scope']=='studies'],
                    run_enabled=False,registry_local=True,calendar='RunPeriod',api=1)

    def case(self,q):
        slug=q.get('scope')
        if slug in self.folders and slug not in self.scans:self.catalog({'scope':slug})
        return self.view(q)

    def weather_options(self,c):
        items=[]
        def add(src,e,route):
            with e.opening() as f:line=f.readline(1500).decode('utf-8-sig','replace').strip().split(',')
            city=line[1] if len(line)>6 and line[0].upper()=='LOCATION' else ''
            value=dict(scope=src.token,rev=src.revision,id=e.short)
            items.append(dict(key=key(value),selection=value,name=e.name,city=city,source=route))
        for e in c.list('weather'):add(c,e,'所选文件夹')
        if c.token=='studies' and self.default_epw:
            for slug in self.profile.get('weather_sources',()):
                if slug not in self.folders or slug==c.token:continue
                try:
                    self.catalog({'scope':slug})
                    cc=self.scans[slug]
                    for e in cc.list('weather'):
                        if e.digest()==self.default_epw:add(cc,e,'与研究登记气象一致')
                except (ValueError,OSError):continue
        return items

    def conditions_for(self, weather, force=False):
        if weather is None:return None,None
        if not isinstance(weather,dict) or not all(isinstance(weather.get(k),str) for k in ('scope','rev','id')):
            raise Problem('请从选定文件夹中选择 EPW。')
        c=self.scans.get(weather['scope'])
        if not c:raise Problem('请重新选择气象文件夹。','scope',409)
        verify(weather['rev'],c.revision)
        e=c.get(weather['id'],'weather')
        if e is None:raise Problem('没有选中的气象文件。')
        raw=e.small()
        verify(sha(raw),e.digest(force))
        return raw,dict(folder=str(c.base),name=e.name,sha=e.digest())

    def _describe(self,m):
        def make():
            raw=m.small()
            verify(sha(raw),m.digest())
            return dict(prep.describe(raw,m.file.name),meters=meter_requests(raw,m.file.name))
        return self.interpret(m,make)

    def stock(self,q,diagnose=None):
        selection=filtered_selection(q)
        _,m,d,_,history,p=self.state(selection)
        if not m or not d or p['mode']!='bound':raise Problem('只有已配对的输入和结果可以逐项核对。')
        desc=self._describe(m)
        evidence=None
        if diagnose and any(r['variable'].strip().casefold()=='naturalgas:facility' for r in desc['meters']):
            evidence=diagnose(selection,p)
        return match_requests(desc,history,applicability=evidence)

    def describe(self,q):
        c,m,d,model,history,p=self.state(filtered_selection(q))
        if not m or p['mode'] not in ('bound','model'):raise Problem('先核对模型和来源，再安排计算。')
        descriptor=self._describe(m)
        verify(descriptor['sha256'],p['model'])
        return {'input':descriptor,'weather':self.weather_options(c),'period':declared_period(model['simulation'])}

    def _calculate_input(self,m,options):
        def make():
            b=m.small()
            verify(sha(b),m.digest())
            return prep.prepare(b,m.file.name,options)
        return self.builds((m,key(options)),make)

    def _history_reference(self,c,original,made,weather):
        ref=dict(exact=False,match=None,condition_matches=[],weather_match=False,eligible_for_reuse=False)
        if not self.research or not made['summary']['format'].lower()=='idf':return ref
        if original['version']!='26.2' or not any(original['sha256']==pair[1] for pair in self.case_names.values()):
            return ref
        try:
            ref.update(self.research.match(made['bytes']))
            ref['weather_match']=bool(weather and weather['sha']==self.default_epw)
        except (ValueError,OSError):
            ref['unavailable']='研究档案暂不可核对。当前输入仍可单独保存。'
        return ref

    def _sample(self,model_hash,met,summary,pair):
        # Matching samples are tagged separately from context-only figures. They never
        # change queue state, issue run permits or supply readings for a modified input.
        for row in self.profile.get('history_cost',{}).values():
            if (row['model']==model_hash and row['history']==pair['history']
                and any(x['sha256']==row['summary'] for x in pair['proofs'])):
                return dict(name=f"{row['label']} · {row['days']} 天",same_input=False,
                    elapsed=row['elapsed'],bytes=row['bytes'],peak_gib=row.get('peak_gib'),kind='output',
                    notes=row.get('notes',[]),engine=row['engine'])
        candidates=[]
        if self.samples:
            for k,row in self.samples.items():
                if row['model']==model_hash:
                    candidates.append((k,row))
        if not candidates:return None
        k,sample=candidates[0]
        return dict(name=sample['title'],elapsed=sample['elapsed'],bytes=sample['bytes'],
            same_input=bool(met and sample['weather']==met['sha'] and model_hash==summary['sha256']),
            engine=sample['engine'])

    def _reference_range(self,model,summary,metref,ref):
        if not self.research or not ref.get('weather_match') or ref.get('unavailable'):return None
        try:return self.research.reference_range(model,summary,metref,self.case_names)
        except (ValueError,KeyError,TypeError,OSError):return None

    def review(self,q,*,force=False):
        s=filtered_selection(q.get('selection'))
        opts=q.get('options',{})
        if not isinstance(opts,dict):raise Problem('输入选择应来自当前计算安排。')
        c,m,d,model,history,p=self.state(s,force=force)
        if not m or p['mode'] not in ('bound','model') or c.incomplete:raise Problem('请先核实输入来源或选择范围更小的目录。')
        met,metref=self.conditions_for(q.get('weather'),force)
        result=self._calculate_input(m,opts)
        desc=self._describe(m)
        summary=result['summary']
        verify(summary['source_sha256'],p['model'])
        verify(summary['sha256'],sha(result['bytes']))
        altered=summary['changed']
        actual=parse_model(result['bytes'],m.file.name) if altered else model
        ck=check_conditions(result['bytes'],m.file.name,actual,met,base=self.workspace,registration=self.runtime)
        inc=increment(summary,desc,actual)
        sample=self._sample(p['model'],metref,summary,p)
        historical=self._history_reference(c,model,result,metref)
        if not ck['blockers'] and (actual['simulation'].get('weather_run') is False or not actual['simulation']['periods']):
            ck['notes'].append('没有可确认的气象模拟时段。不能据此推断有全年结果。')
        # The input, explicit weather, evidence and current engine checks form the receipt.
        # Available disk is live telemetry and never part of the signed-off identity.
        origin=registration(c,m,d,p)['identity']
        sid=key(origin)
        tag=key(dict(origin=sid,weather=metref,summary=summary,options=opts,conditions=ck,actual=inc,
                     source_match=historical.get('match'),schema=1))
        metrics=dict(free_bytes=shutil.disk_usage(self.workspace).free,sample=sample,
                     observed=self._reference_range(model,summary,metref,historical),
                     sample_only=True,dispatch=False,retained_source_sql_bytes=0)
        details=input_info(result)
        known=next((k for k,ids in self.case_names.items() if ids[1]==p['model'] and ids[2]==p['history']),None)
        spec=dict(origin=sid,identity=origin,options=opts,sha=summary['sha256'],size=summary['size_bytes'],
            format=summary['format'],anchor=p['model'],input_name=m.file.name,model_name=model['name'],
            zones=len(model['zones']),floors=len(model['floors']),claim_id=tag,from_example=known,
            engine=ck['engine'].get('required'),conditions_pending=len(ck['blockers']),details=details,
            weather_name=metref['name'] if metref else None,met=metref,raw=not altered,study_id=historical.get('match'),
            summary=summary,conditions=ck,scope=inc)
        if s['scope'] in self.scans and self.scans[s['scope']] is not c:raise changed()
        m.check()
        if d:d.check()
        out=dict(summary=summary,details=details,conditions=ck,budget=metrics,scope=inc,
            original_history=bool(d and not altered and p['mode']=='bound'),study=historical,claim=tag,
            can_submit=False,executed=False)
        return out,spec,result['bytes']


    def save_revision(self,q):
        reviewed,spec,data=self.review(q,force=True)
        verify(q.get('claim'),reviewed['claim'])
        return self.versions.save(spec,data,q.get('title'),q.get('parent',{}))

    def retrieve(self,q):
        spec=self.versions.read(q.get('project'),q.get('version'))
        buf=self.versions.contents(spec)
        current=parse_model(buf,spec['input_name'])
        enrich(current,buf,spec['input_name'])
        out=dict(version=self.versions.public(spec),model=current,options=spec['options'],weather=None,
            original=None,summary=spec['summary'],scope=spec['scope'],conditions=spec['conditions'],notices=[])
        def scan(root):
            origin=Path(root)
            slug=self.folder_id(origin) or 'reg-'+key(root)[:20]
            return self._scan(slug,origin)
        origin=spec['identity']
        try:
            c=scan(origin['folder'])
            mr=c.byname.get(origin['model'].casefold())
            db=c.byname.get((origin['history'] or '').casefold())
            if not mr or (origin['history'] and not db) or c.incomplete:raise changed()
            sel=dict(scope=c.token,rev=c.revision,model=mr.short,db=db.short if db else '')
            info=self.view(sel,force=True)
            pair=info['pair']
            if pair['mode'] not in ('bound','model') or key(registration(c,mr,db,pair)['identity'])!=spec['origin']:raise changed()
            out['original']=info
        except (OSError,ValueError):
            out['notices'].append('原输入、结果库或配对凭据已变动或离线。仍可查看本机输入快照。本次不连接旧曲线。')
        if spec['met']:
            try:
                met=spec['met']
                loc=scan(met['folder'])
                w=loc.byname[met['name'].casefold()]
                if w.typ!='weather' or w.digest(True)!=met['sha'] or w.name!=met['name']:raise changed()
                out['weather']=dict(scope=loc.token,rev=loc.revision,id=w.short)
            except (KeyError,ValueError,OSError):
                out['notices'].append('上次选择的气象文件不可用或已更改。请重新选择。')
        return out

    def saved_download(self,q):
        spec=self.versions.read(q.get('project'),q.get('version'))
        verify(q.get('claim'),spec['claim_id'])
        return self.versions.contents(spec),spec['summary']['filename']

    def download_input(self,q):
        out,spec,buf=self.review(q,force=True)
        verify(q.get('claim'),out['claim'])
        return buf,out['summary']['filename']

    def result(self,q):
        if q.get('scope') not in self.scans and q.get('scope') in self.folders:self.catalog({'scope':q['scope']})
        return self.records(q)

    def review_copy(self,q):
        """An auditable, inert manifest. No executable callback, submitted job or re-use flag."""
        out,spec,data=self.review(q,force=True)
        verify(q.get('claim'),out['claim'])
        return dict(schema='external_input_review_v1',input_file=spec['summary']['filename'],
            input_sha256=spec['sha'],original_sha256=spec['anchor'],weather_sha256=(spec['met'] or {}).get('sha'),
            requested=spec['options'],verified_changes=spec['summary'],conditions=spec['conditions'],scope=out['scope'],
            budget=out['budget'],source_match=out['study'],source_history=spec['identity'].get('history_sha'),
            can_submit=False,reference_only=True,queued=False,computed=False,
            note='这是本次输入的核对清单，不包含气象和外部依赖。未派发计算。')


    def from_batch(self,q):
        """Resolve an ordinary historical job using the candidate's verified copy, never a path in the job."""
        import sqlite3
        from contextlib import closing
        batch=q.get('batch','')
        number=q.get('index','')
        if not re.fullmatch('batch_[0-9a-f]{32}',batch) or not re.fullmatch('0|[1-9][0-9]{0,6}',number):
            raise Problem('请指定一个已有的批次和算例。')
        with closing(sqlite3.connect((self.workspace/'data/execution/queue.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
            row=db.execute("SELECT identity,attempt,result_sha256 FROM jobs WHERE batch=? AND idx=? AND status='passed'",(batch,int(number))).fetchone()
        if not row or not re.fullmatch(r'attempt_[0-9a-f]{32}',str(row[1])):raise Problem('该算例暂无已核过的原始结果。')
        if 'summary' in q:verify(q['summary'],row[2])
        run=self.workspace/'runs'/row[1][8:]
        if run.resolve()!=run:raise changed()
        c=self._scan('case-'+key([batch,number])[:22],run,refresh=q.get('refresh')=='1')
        meta=c.byname.get('result.json')
        if not meta or meta.digest(True)!=row[2]:raise changed()
        raw=json.loads(meta.small())
        if raw.get('identity')!=row[0] or raw.get('attempt')!=row[1]:raise changed()
        im=c.byname.get('model.epjson')
        sql=c.byname.get('run/eplusout.sql')
        if not im or not sql:raise Problem('当前结果没有同目录的输入和结果库。')
        view=self.view(dict(scope=c.token,rev=c.revision,model=im.short,db=sql.short),force=True)
        if view['pair']['mode']!='bound':raise changed()
        return dict(**view,native=dict(batch=batch,index=int(number),summary=row[2],city=raw.get('city'),
            days=raw.get('days'),step=raw.get('step_minutes')))

