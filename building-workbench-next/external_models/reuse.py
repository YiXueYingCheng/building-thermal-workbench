"""Formal reference-only reviews for local external results.

A receipt binds one source and an explicit data request. It is addressable via
the calculation budget API, never an executable queue id. The source files
are reopened and verified at use, not imported into the simulation cache.
"""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
from collections import OrderedDict
from copy import deepcopy
import hashlib, re, sqlite3, threading
from urllib.parse import urlencode

from foundation import digest, owned, sha, read_json, write_json, now
from .catalog import key
from .desk import registration
from . import reuse_match as match
from .reuse_proof import verify_package
from .reuse_series import verify_series

_SERVICES={}
_BAD=(ValueError,TypeError,KeyError,IndexError,StopIteration,ArithmeticError,AttributeError,
      OSError,sqlite3.Error,RuntimeError)
_ID=re.compile(r'external_[0-9a-f]{64}')
def _require(ok,text):
    if not ok:raise ValueError(text)


def _message(exc,default='原件缺失或当前无法核对。请确认资料仍在原处。'):
    s=str(exc)
    return s[:360] if isinstance(exc,ValueError) and re.search('[一-龥]',s) and not re.search(r'[A-Za-z]:[\\/]|\\\\|Traceback',s) else default


def mount(w):
    instance=Service(w)
    _SERVICES[w.workspace.resolve()]=instance
    return instance


def service(root):
    result=_SERVICES.get(Path(root).resolve())
    _require(result,'本工作区尚未接入外部原件，请在原工作台重新核对。')
    return result


def imported(record):
    return record.get('factors',{}).get('building',{}).get('definition_status')=='checked_energyplus_import'


class Service:
    def __init__(self,w):
        self.w=w
        self.folder=w.workspace/'data'/'execution'/'external-reuse'
        self.lock=threading.RLock()
        self._columns=OrderedDict()
        self._evidence={}

    def _weather(self,hint,preferred=None):
        # Only server-registered roots are consulted. Never follow paths in IDFs,
        # OSW files, archives or HTTP parameters.
        if preferred and sha(preferred)==hint:return preferred
        local=self.w.workspace/'data/native-weather'/(hint+'.epw')
        if local.is_file() and sha(owned(local,self.w.workspace))==hint:return local
        for slug in self.w.profile.get('weather_sources',()):
            c=self.w._scan(slug,self.w.folders[slug][0],refresh=False)
            for e in c.list('weather'):
                if e.digest(True)==hint:return e.file
        raise ValueError('没有找到与原登记内容相同的 EPW 气象文件。')

    def _package(self,ref,selection=None):
        w=self.w
        if ref['type']=='example':
            scope,mid,sid=w.case_names[ref['id']]
            catalog=w.catalog(dict(scope=scope,example=ref['id'],refresh='1'))
            selection=dict(scope=scope,rev=catalog['rev'],**catalog['preset'])
        elif selection is None:
            selection=w.reopen({'id':ref['id']})['case']['selection']
        c,m,d,mdl,history,p=w.state(selection,force=True)
        _require(p['mode']=='bound' and not c.incomplete,'缺少能把输入和原库对应起来的交付包，请先核对来源。')
        if ref['type']=='example':
            _require((p['model'],p['history'])==(mid,sid),'外部原件与登记不一致。')
        else:
            _require(key(registration(c,m,d,p)['identity'])==ref['id'],'这份原件的配对凭据已变化。')
        # If more than one weather file is present the OSM and station checks,
        # not a directory order or the city string, select the admissible file.
        found={};problems=[]
        for e in c.list('weather'):
            try:
                met=e.digest(True)
                if met in found:continue
                applicability={}
                proof=verify_package(m.file,d.file,e.file,model_sha=p['model'],sql_sha=p['history'],
                                     weather_sha=met,applicability=applicability)
                proof.update(model_sha256=p['model'],sql_sha256=p['history'],weather_sha256=met)
                found[met]=proof,applicability
            except _BAD as err:problems.append(_message(err))
        if not found:raise ValueError(problems[0] if problems else '未找到可与原交付包核对的气象文件。')
        _require(len(found)==1,'原交付包对应多份气象文件，请先核对实际运行使用的那一份。')
        proof,applicability=next(iter(found.values()))
        return proof,m,d,applicability

    @contextmanager
    def _source(self,ref,selection=None,preferred=None,*,need_rows=True):
        if ref['type']=='archive':
            name=ref['id']
            study=self.w.research
            _require(study and name in study.labels,'这份研究结果未登记。')
            cached=self._evidence.get(name)
            if need_rows or (cached and (cached[0]['evidence_sha256'],cached[0]['sql_sha256']) not in self._columns):
                cached=None
            with study.source(name,lambda hint:self._weather(hint,preferred),cached) as data:
                yield data
            self._evidence[name]=data[0],data[4]
        elif ref['type'] in ('example','registered'):
            proof,m,d,applicability=self._package(ref,selection)
            raw=m.small()
            _require(hashlib.sha256(raw).hexdigest()==proof['model_sha256'],'运行输入已变化。')
            yield proof,raw,m.file.name,d.check().file,applicability
            m.check();d.check()
        else:raise ValueError('未识别的外部来源。')

    def _verified(self,db,proof):
        # The package and SQL hashes have just been checked, including on cache hits.
        # Retain only column summaries, never a second SQLite file or raw time rows.
        stamp=proof['evidence_sha256'],proof['sql_sha256']
        if stamp not in self._columns:
            data=verify_series(db,proof)
            for row in data:row['label']=match.display(row)
            self._columns[stamp]=data
            if len(self._columns)>18:self._columns.popitem(last=False)
        self._columns.move_to_end(stamp)
        return deepcopy(self._columns[stamp])

    def _choice(self,ref,label,t=None,selection=None,meta=None):
        import layer_history
        with self._source(ref,selection,t['weather_file'] if t else None,need_rows=False) as (p,raw,filename,db,applicability):
            if meta:_require(p['model_sha256']==meta['model_sha256'] and p['engine']==meta['engine'],
                             '核对期间研究模型或版本发生变化。')
            notes=[]
            if t:
                reasons,notes=match.compare(t,p,raw,filename)
                if reasons:raise ValueError('，'.join(reasons)+'。')
                period=t['stamp']['period']
                _require(p['step_minutes']==t['stamp']['step_minutes'] and
                         [int(x) for x in (p['start']+'-'+p['end']).split('-')]==period,
                         '实际计算日期或步长与方案不符。')
            columns=self._verified(db,p)
            absent=match.source_scope(raw,filename,columns,applicability)
            scope=match.coverage(t,columns,applicability) if t else None
            if t:
                requested={(item['id'],item['frequency']) for item in scope['items'] if item['kind']=='direct'}
                for column in columns:
                    column['requested']=(column['id'],column['frequency']) in requested
            usable=[r for r in columns if r['ok']]
            _require(usable,'没有通过完整性核对的原始记录。')
            return dict(ref=ref,label=label,proof=p,notes=notes,series=columns,**match.split_source(absent),
                        layer_history=layer_history.from_bytes(self.w.workspace,p['model_sha256'],raw,filename,
                                                               study=ref['type']=='archive'),
                        count=len(usable),points=sum(r['count'] for r in usable),coverage=scope)

    def _raw_ref(self,selection):
        if selection.get('scope')=='research':
            _require(self.w.research,'当前工作区还没有接入研究档案。')
            archive=self.w.research.identify(selection)
            return dict(type='archive',id=archive),self.w.research.labels[archive]
        c,m,d,model,sql,p=self.w.state(selection,force=True)
        _require(selection.get('proof')==p['token'] and p['mode']=='bound','请在配对成功的模型下核对原始结果。')
        for name,(slug,mid,sid) in self.w.case_names.items():
            if c.token==slug and (mid,sid)==(p['model'],p['history']):
                return dict(type='example',id=name), self.w.folders[slug][1]+' 原件'
        reg=registration(c,m,d,p)
        return dict(type='registered',id=key(reg['identity'])),reg['title']

    def stock_evidence(self,selection,pair):
        # Historical reading remains possible even without the original package.
        # Never infer a negative from a missing SQL dictionary entry alone.
        with self.lock:
            try:
                ref,_=self._raw_ref(selection)
                with self._source(ref,selection,need_rows=False) as (proof,_,_,_,evidence):
                    _require((proof['sql_sha256'],proof['model_sha256'])==(pair['history'],pair['model']),
                             '原输入与当前结果库不对应。')
                    return evidence
            except _BAD as err:
                return dict(gas_absent=False,gas_reason=_message(err))

    def _targets(self,request):
        from manage import current
        from record_store import Store
        from g58_arrangement import _edits
        from g58_output_list import _side
        from g58_planning import params
        import execution_inputs as ex
        catalog=current(self.w.workspace)
        store=Store(catalog,self.w.workspace)
        base,changes,record,modes=_edits(store,catalog,request)
        _require(imported(record),'请从已导入外部模型的方案打开。')
        sites=record['factors']['scope']['site_ids']
        site=request.get('preview_site',sites[0])
        _require(site in sites,'这个地点不在当前方案内。')
        contract=request.get('contract',ex.OUTPUT_CONTRACT)
        ex.validate_output(record,contract)
        spec=params(request.get('thermal'))
        mode='controlled' if 'controlled' in modes else modes[0]
        capture=[]
        _side(base,record,catalog,contract,site,mode,spec,on_model=capture.append)
        t=match.target(capture[0],record,site,catalog['sites'][site]['weather'],mode,catalog,
                       scope=dict(contract=contract,extra_natural=len(modes)>1,sites=len(sites),
                                  modified=digest(base)!=digest(record)))
        return t


    def _find(self,t):
        stamp=t['stamp'];available=[];rejected=[];origin=stamp['origin']
        def reject(label,reasons):
            rejected.append(dict(label=label,reasons=reasons))
        if self.w.research:
            indexed=[]
            origins={origin}
            for group,label in self.w.research.labels.items():
                try:
                    meta,raw=self.w.research.index(group)
                    indexed.append((group,label,meta,raw))
                    if meta['model_sha256']==origin:origins.add(meta['source_idf'])
                except _BAD as err:
                    reject(label,[_message(err)])
            for group,label,meta,raw in indexed:
                if meta['source_idf'] not in origins:continue
                try:
                    problems,_=match.compare(t,meta,raw,'input.idf')
                    if problems:
                        reject(label,problems);continue
                    available.append(self._choice(dict(type='archive',id=group),label,t,meta=meta))
                except _BAD as err:
                    reject(label,[_message(err)])
        # Registrations and host-provided examples are separate from research
        # runs. Only inspect the exact imported model, never a sibling by name.
        packages=[]
        for name,(slug,mid,sid) in self.w.case_names.items():
            if mid==origin and sid:packages.append((dict(type='example',id=name),self.w.folders[slug][1]+' 原件'))
        try:
            for name,row in self.w.store.rows().items():
                if row['mode']=='bound' and row['identity']['input_sha']==origin:
                    packages.append((dict(type='registered',id=name),row['title']))
        except _BAD as err:reject('原件登记',[_message(err)])
        seen=set()
        for ref,label in packages:
            try:
                result=self._choice(ref,label,t)
                if result['proof']['sql_sha256'] not in seen:available.append(result)
                seen.add(result['proof']['sql_sha256'])
            except _BAD as err:reject(label,[_message(err)])
        match.same_values(available)
        available.sort(key=lambda v:(v['coverage']['direct'],v['coverage']['derived'],v['count']),reverse=True)
        return available,rejected

    def _check(self,q):
        _require(isinstance(q,dict) and len(q)==1,'请明确选择原模型，或按本次计算安排核对。')
        if 'selection' in q:
            selection=q['selection']
            _require(isinstance(selection,dict) and set(selection)=={'scope','rev','model','db','proof'}
                     and all(type(v) is str for v in selection.values()),'请从已配对的原始结果打开。')
            ref,label=self._raw_ref(selection)
            options=[self._choice(ref,label,selection=selection)]
            target=None;other=[]
        elif 'review' in q:
            a=q['review']
            _require(isinstance(a,dict) and set(a)=={'review_id','plan_sha256','site'} and
                     all(type(i) is str for i in a.values()),'请从已核对的输入清单选择地点。')
            t=self._frozen(a['review_id'],a['plan_sha256'],a['site'])
            target=t['stamp'];options,other=self._find(t)
        elif 'target' in q:
            request=q['target']
            _require(isinstance(request,dict) and not set(request)-{'id','revision','source','selection','probes',
                     'include_natural','thermal','contract','step_minutes','preview_site'},'有无法核实的方案选择。')
            t=self._targets(request)
            target=t['stamp'];options,other=self._find(t)
        else:raise ValueError('请从一份结果或计算安排打开。')
        for row in options:
            # Display metadata must not change the signed choice or the saved receipt.
            row['claim']=digest(dict(target=target,**{k:v for k,v in row.items() if k!='layer_history'}))
        result=dict(target=target,options=options,rejected=other,new_simulations=0)
        if target:
            name=next((k for k,(_,mid,sid) in self.w.case_names.items() if mid==target['origin'] and sid),None)
            if name:result['origin']=dict(panel='external',example=name,tab='reuse')
        return result

    def check(self,q):
        with self.lock:
            result=self._check(q)
            for row in result['options']:
                row['proof']=dict(row['proof'],layer_history=row.pop('layer_history'))
            return result

    def _payload(self,q):
        review=self._check(q['request'])
        selected=[option for option in review['options'] if option['claim']==q.get('claim')]
        _require(len(selected)==1,'原件、本次条件或覆盖情况有变化，请重新核对后再选择。')
        source=selected[0]
        terms=q.get('items')
        _require(isinstance(terms,list) and terms and all(type(i) is str for i in terms) and len(set(terms))==len(terms),
                 '请选择至少一条记录，不要重复加入同一项。')
        accepted={}
        rows={r['id']:r for r in source['series'] if r['ok']}
        for r in rows.values():
            accepted[f"{r['id']}_{r['frequency']}"]=(r,r['frequency'])
        for item in (source['coverage'] or {}).get('items',[]):
            if item['kind']=='derived':accepted[f"{item['id']}_{item['frequency']}"]=(rows[item['id']],item['frequency'])
        items=[]
        for term in sorted(terms):
            _require(term in accepted,'选中项缺少原值、核对未通过或所选频率无法还原。')
            r,rate=accepted[term]
            items.append(dict(term=term,rate=rate,**{k:r[k] for k in ('id','label','name','key','meter',
                              'frequency','unit','count','aggregation','value_sha256')}))
        ref=source['ref']
        if ref['type']=='registered' and 'selection' in q['request']:
            # Only this explicit adoption (or a separate Register click) remembers the local path.
            rid=self.w.register(q['request']['selection'])['id']
            _require(rid==ref['id'],'原件已变化，请重新配对。')
        return dict(format='external_reference_v1',target=review['target'],ref=ref,label=source['label'],
                    proof=source['proof'],items=items,notes=source['notes'])

    def _file(self,ident):
        _require(type(ident) is str and _ID.fullmatch(ident),'未识别的结果复用清单。')
        return owned(self.folder/(ident+'.json'),self.w.workspace)

    def _receipt(self,ident):
        file=self._file(ident)
        data=read_json(file)
        _require('external_'+digest(data['request'])==ident and data['request']['format']=='external_reference_v1',
                 '复用清单与原登记不一致，未采用其中的记录。')
        return data

    def prepare(self,q):
        with self.lock:
            request=self._payload(q)
            ident='external_'+digest(request)
            path=self._file(ident);created=not path.exists()
            if created:write_json(path,dict(request=request,created=now()),self.w.workspace)
            result=self._brief(ident,self._receipt(ident))
            return dict(result,created_new=created,plan_sha256=sha(path),new_simulations=0,submitted=False)

    def _brief(self,ident,item):
        data=item['request']
        target=data['target']
        return dict(id=ident,created=item['created'],title=(target['title'] if target else data['label']),
                    source=data['label'],engine=data['proof']['engine'],count=len(data['items']),
                    record_id=target['record'] if target else None,revision=target['revision'] if target else None,
                    href='/?'+urlencode(dict(panel='external',bookmark=ident)))

    def listing(self):
        rows=[]
        with self.lock:
            if self.folder.is_dir():
                for path in self.folder.glob('external_*.json'):
                    try:rows.append(self._brief(path.stem,self._receipt(path.stem)))
                    except _BAD:continue
        return sorted(rows,key=lambda v:v['created'],reverse=True)


    @contextmanager
    def _open_receipt(self,ident,checksum=None,*,need_rows=True):
        stored=self._receipt(ident)
        current=sha(self._file(ident))
        if checksum is not None:
            _require(current==checksum,'清单和原核对记录不一致，请重新打开这份结果。')
        data=stored['request']
        with self._source(data['ref'],need_rows=need_rows) as (proof,raw,filename,db,applicability):
            _require(digest(proof)==digest(data['proof']),
                     '原始输入、气象或结果凭据发生变化，已停止引用。请从原件重新核对。')
            columns=self._verified(db,proof)
            absent=match.source_scope(raw,filename,columns,applicability)
            available={r['id']:r for r in columns if r['ok']}
            for item in data['items']:
                row=available.get(item['id'])
                _require(row and row['ok'] and all(item[k]==row[k] for k in ('id','name','key','meter','frequency','unit',
                                    'count','aggregation','value_sha256')) and
                         item['term']==f"{row['id']}_{item['rate']}" and
                         (item['rate']==row['frequency'] or match._smaller(row['frequency'],item['rate'],row['aggregation'])),
                         '所选序列的对象、频率、单位或原值不再匹配。请重新核对。')
            detail=match.split_source(absent)
            if not need_rows:
                import layer_history
                detail['layer_history']=layer_history.from_bytes(self.w.workspace,proof['model_sha256'],raw,
                                                                filename,study=data['ref']['type']=='archive')
            if not need_rows and data.get('target'):
                detail['coverage']=self._saved_coverage(data['target'],columns,applicability)
            yield stored,current,db,available,detail

    def _saved_coverage(self,target,columns,applicability):
        # v1 receipts pin the compiled model but do not contain every UI choice.
        # Never reconstruct missing choices from the current editable draft. Show
        # the old target breakdown only if the *entire* frozen stamp is recovered.
        if target.get('scope',{}).get('modified'):return None
        try:
            t=self._targets(dict(id=target['record'],revision=target['revision'],
                source=target['record_sha256'],contract=target['scope']['contract'],
                include_natural=target['scope']['extra_natural'],preview_site=target['site']))
            if digest(t['stamp'])==digest(target):
                return match.coverage(t,columns,applicability)
        except _BAD:
            pass  # Reading the selected data does not require an installed editor.
        return None

    def budget(self,ident,checksum=None):
        # A selected output request has no engine job or queue lifecycle. Never
        # count the same channel twice just because another archive contains it.
        try:
            with self.lock,self._open_receipt(ident,checksum,need_rows=False) as (stored,current,db,rows,detail):
                req=stored['request']
                items=[dict(i,derived=i['frequency']!=i['rate']) for i in req['items']]
                direct=sum(not i['derived'] for i in items)
                proof=dict(req['proof'],layer_history=detail.pop('layer_history'))
                return dict(self._brief(ident,stored),kind='external_reference',plan_sha256=current,
                    reference_bytes=self._file(ident).stat().st_size,case_count=1,reusable=1,needs_compute=0,
                    new_simulations=0,submitted=False,executed=False,can_submit=False,reference_only=True,
                    target=req['target'],proof=proof,notes=req['notes'],items=items,direct=direct,**detail,
                    derived=len(items)-direct,source_columns=len({i['id'] for i in items}))
        except _BAD as exc:
            raise ValueError(_message(exc,'未找到这份清单或与之绑定的原件。请检查原件是否仍在原处，再重试。')) from None

    def series(self,q):
        ident=q.get('id')
        with self.lock,self._open_receipt(ident) as (stored,current,db,rows,_):
            from .reuse_read import read_verified
            req=stored['request']
            chosen=[item for item in req['items'] if item['term']==q.get('term')]
            _require(len(chosen)==1,'该序列不在这份已核对的清单里。')
            item=chosen[0]
            r=read_verified(db,req['proof'],rows[item['id']])
            r=match.view(match.aggregate(r,item['rate']),q.get('span'))
            r.update(receipt=ident,term=item['term'],origin=req['label'],reference_only=True,
                     derived=item['frequency']!=item['rate'],requested_frequency=item['rate'],
                     value_sha256=item['value_sha256'],sql_sha256=req['proof']['sql_sha256'],
                     evidence_sha256=req['proof']['evidence_sha256'])
            return r

    def _frozen(self,ident,checksum,site,plan=None):
        from manage import current
        from execution_inputs import load_review
        root=self.w.workspace
        if plan is None:plan=load_review(root,ident,checksum)
        folder=owned(root/'data/execution/reviews'/ident,root)
        record=read_json(owned(folder/'record.json',folder))
        _require(digest(record)==plan['record_sha256'] and imported(record),
                 '本次输入与原导入记录不符，请从当前方案重新核对。')
        catalog=current(root)
        _require(catalog['workspace_runtime']['engine_files']==plan['engine_files'],
                 '引擎已变化，请重新生成本次输入后核对。')
        rows=plan['cases']+plan.get('comparison',{}).get('references',[])
        choices=[v for v in rows if v['site_id']==site]
        _require(choices,'该地点不在本次输入清单中。')
        row=next((v for v in choices if v['mode']=='controlled'),choices[0])
        path=owned(folder/row['model_file'],folder)
        _require(sha(path)==row['model_sha256'],'原先核对的输入已变化。')
        epw=row['weather']
        _require(row['dependencies'].get(epw)==catalog['sites'][site]['weather']['sha256'],
                 '所选气象文件与原清单不一致，请核对地点。')
        return match.target(read_json(path),record,site,dict(path=epw,sha256=row['dependencies'][epw]),
               row['mode'],catalog,scope=dict(contract=plan['output_contract'],extra_natural=len(choices)>1,
               sites=len({v['site_id'] for v in rows}),modified=False))

    def frozen_summary(self,plan):
        """Inform the regular budget without mutating any frozen review or its local reuse keys."""
        rows=plan['cases']+plan.get('comparison',{}).get('references',[])
        folder=owned(self.w.workspace/'data/execution/reviews'/plan['id'],self.w.workspace)
        if not imported(read_json(owned(folder/'record.json',folder))):return []
        summary=[]
        for site in dict.fromkeys(v['site_id'] for v in rows):
            try:
                check=dict(review_id=plan['id'],plan_sha256=sha(folder/'plan.json'),site=site)
                t=self._frozen(plan['id'],None,site,plan)
                with self.lock:options,rejected=self._find(t)
                head=options[0] if options else None
                stamp=t['stamp']
                extra=bool((stamp.get('scope') or {}).get('extra_natural') and stamp['mode']=='controlled')
                detail={}
                if head:
                    cov=head['coverage']
                    source=f"{head['label']} · 原库已核对 {head['count']} 条原始序列"
                    note=source+'。'
                    if cov['total'] is not None:
                        lines=match.summary(cov,period=stamp.get('period'),step_minutes=stamp.get('step_minutes'),
                                            as_lines=True)
                        detail=dict(source=source,lines=lines)
                        note+=''.join(lines.values())
                else:
                    note=(rejected[0]['label']+' · '+'，'.join(rejected[0]['reasons']) if rejected
                          else '没有找到与这份原模型配对的已登记结果。')
                if extra:note=note.rstrip('。')+'。这里只核对温控侧，另算的自然室温单独核对。'
                summary.append(dict(site=site,city=stamp['city'],mode=stamp['mode'],request=check,
                             note=note,extra_natural=extra,available=len(options),
                             full=bool(head and head['coverage']['full']),**detail))
            except _BAD as e:
                summary.append(dict(site=site,available=0,full=False,note=_message(e)))
        return summary


def reviews(root,plan):
    srv=_SERVICES.get(Path(root).resolve())
    if not srv or not plan.get('id'):return []
    try:return srv.frozen_summary(plan)
    except _BAD:return []

