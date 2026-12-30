"""Cross-output reuse: immutable source pins, a dense list of missing jobs only.

Target case numbers, input bundle numbers and original result indices are three
different namespaces. No cache aliases or synthetic jobs are ever registered.
"""
from contextlib import closing
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from foundation import digest, loads, owned, read_json, sha, write_json
from inspection_io import current


def require(ok, message='派发范围与原预算不一致，请重新核对。'):
    if not ok:
        raise ValueError(message)


def eligible(plan):
    from g59e_comparison import _native_target
    # Existing dedicated flows bind their own execution, e.g. an explicit
    # independent rerun or a follow-up for an actual failed attempt.
    return (not any(plan.get(k) for k in ('independent_rerun','site_recalculation',
                                          'observation_followup','dispatch_basis'))
            and not _native_target(plan))


def _summary(plan, sources):
    removed = len((plan.get('comparison') or {}).get('references', ()))
    covered = [i for i,s in enumerate(sources) if s and s.get('coverage_reference')]
    missing = [i for i,s in enumerate(sources) if s is None]
    total = removed+len(sources)
    require(total == plan.get('comparison',{}).get('requested',total))
    return dict(requested=total, reused=total-len(missing), pending=len(missing),
                missing_indices=missing, covered_indices=covered,
                previous_reused=total-len(missing)-len(covered),
                previous_pending=len(missing)+len(covered))


def _owner(root, source):
    from g59e_comparison import _sources
    slot = source['source_slot']
    require(type(slot) is int and slot >= 0)
    if not slot:
        require(source['source_origin']=='local')
        return Path(root)
    registered = _sources(root)
    require(source['source_origin']=='history' and slot<=len(registered))
    original,pins = registered[slot-1]
    require((source['batch'],source['index'],source['result_sha256']) in pins)
    return original


def _registered(root, source):
    path = _owner(root,source)/'data/execution/queue.sqlite'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        row = db.execute("""SELECT b.review,b.checksum,j.status,j.identity,j.attempt,j.result_sha256,
                         j.result,b.plan FROM batches b JOIN jobs j ON b.id=j.batch
                         WHERE b.id=? AND j.idx=?""",(source['batch'],source['index'])).fetchone()
    require(row and row[:6] == (source['review'],source['plan_sha256'],'passed',source['identity'],
            source['attempt'],source['result_sha256']), '原结果或其所属批次已变化，请重新核对。')
    return row[:7]+(digest(loads(row[7])),)


def watch(root, source):
    scope = current()
    if scope:
        stamp = _registered(root, source)
        scope.watch_value(('output-source', str(root), source['source_slot'],source['batch'],source['index']),
                          lambda: _registered(root,source), stamp, '复用来源登记已变化，请重新核对。')


def pinned_match(root, plan, case, pin, folder, *, indexes=None):
    """Revalidate the chosen owner, even if a newer successful batch exists."""
    import g59e_reuse as reuse
    owner = _owner(root,pin)
    require(type(pin['index']) is int and pin['index']>=0)
    slot=pin['source_slot']
    if indexes is None:
        rows=reuse._index(owner,{case['site_id']},case['mode'])
    else:
        key=(owner,case['mode'])
        if key not in indexes:
            sites={c['site_id'] for c in plan['cases'] if c['mode']==case['mode']}
            indexes[key]=reuse._index(owner,sites,case['mode'])
        rows=indexes[key]
    refs=[(owner,slot,r) for r in rows
          if (r['id'],r['idx'],r['result_sha256'])==(pin['batch'],pin['index'],pin['result_sha256'])]
    require(len(refs)==1,'已引用的原结果登记有变化，请重新核对。')
    hit=reuse._find(root,plan,case,refs,folder,False)
    require(hit['reusable'],hit['reason'])
    return hit


def match(root, plan, indexes, *, explain=None):
    """Find verified owners for unresolved budget rows only."""
    from g59e_reuse import find_covered
    from g59e_comparison import _sources
    if not indexes or not eligible(plan):
        return {}
    mounted = _sources(root)
    hits = find_covered(root,plan,sorted(indexes),source_roots=tuple(m[0] for m in mounted),
                        source_pins=tuple(m[1] for m in mounted))
    out = {}
    for i,row in hits.items():
        if not row.get('reusable'):
            if explain is not None:
                explain[i]=(row['state'],row['reason'])
            continue
        s = row['source']
        case = plan['cases'][i]
        require(i in indexes and case['index']==i and s['coverage'] in ('covered','exact')
                and all(s[k]==case[k] for k in ('mode','site_id','period','step_minutes'))
                and s['weather_sha256']==case['dependencies'][case['weather']]
                and s['result_sha256']==s['sha256'])
        _owner(root,s)
        watch(root,s)
        out[i] = dict(s, coverage_reference=True, target_index=i, target_review=plan['id'],
                      target_identity=case['identity'], requests=s.get('requested',row['requests']))
    return out


def _decision(plan, reasons):
    # An older client may omit every pin at precisely the moment a previously
    # valid source has become unreadable. Only a budget that actually showed
    # that change may queue its replacement. Ordinary new sites need no key.
    uncertain=[(i,plan['cases'][i]['identity'],reason) for i,(state,reason) in sorted(reasons.items())
               if state=='incomplete']
    return digest([plan['id'],uncertain]) if uncertain else None


def apply(root, plan, rows, extra=None):
    """Mark verified rows before computing any count, resource or storage total."""
    # A broken exact-cache entry is not evidence that another, independently
    # verified result could not cover this case. Use the same set in confirm.
    indexes = {r['index'] for r in rows if not r['reusable']}
    reasons={}
    hits = match(root,plan,indexes,explain=reasons)
    if extra is not None and (decision:=_decision(plan,reasons)):
        extra['coverage_decision']=decision
    if eligible(plan):
        for i in indexes-hits.keys():
            mode='温控' if rows[i]['mode']=='controlled' else '自然室温'
            if i in reasons:
                rows[i]['reason']=reasons[i][1]
            elif not rows[i]['cache_invalid']:
                rows[i]['reason']=f'该地点还没有可复用的{mode}结果。'
    if hits:
        for i,source in hits.items():
            rows[i].update(reusable=True,reuse_source=source,cache_invalid=False,
                           reason='原结果已逐项核对，覆盖本次所需输出')
        return _summary(plan,[r['reuse_source'] for r in rows])


def _frozen_sources(plan):
    return [r['source'] for r in plan.get('comparison',{}).get('checks',[]) if r['reusable']]


def confirm(queue, plan, supplied, coverage_decision=None):
    """Re-read evidence under the same inspection scope as exact cache hits.

    Refuse a changed, dropped, moved or newly available reference. In particular,
    an old client cannot convert an omitted cross-output reference into a rerun.
    """
    from g59e_comparison import verify
    root = queue.root
    require('dispatch_basis' not in plan, '这份清单由原预算派生，请从原预算核对。')
    if supplied is not None:
        require(isinstance(supplied,list) and len(supplied)==len(plan['cases'])
                and all(s is None or isinstance(s,dict) for s in supplied))
    pins = [None]*len(plan['cases']) if supplied is None else supplied
    verify(root,plan)
    for source in _frozen_sources(plan):
        watch(root,source)
    exact = [None if s and s.get('coverage_reference') else s for s in pins]
    refs = queue._confirmed_sources(plan,exact)
    unresolved = {i for i in range(len(pins)) if i not in refs}
    reasons={}
    hits = match(root,plan,unresolved,explain=reasons)
    require(coverage_decision==_decision(plan,reasons),
            '有原结果需要重新核对，请刷新预算，确认待算地点后再提交。')
    selected = {i:s for i,s in enumerate(pins) if s and s.get('coverage_reference')}
    require(digest(sorted(hits.items()))==digest(sorted(selected.items())),
            '可复用结果或所需计算范围有变化，请刷新预算。')
    if not hits:
        return refs,None
    return refs,_summary(plan,pins)

def subset(plan, checksum, sources, dispatch):
    """Derive the only permissible job list for this confirmation."""
    require(eligible(plan) and len(sources)==len(plan['cases']) and dispatch['covered_indices']
            and dispatch['pending'] and digest(_summary(plan,sources))==digest(dispatch))
    rows = []
    for i in dispatch['missing_indices']:
        case = plan['cases'][i]
        require(type(i) is int and case['index']==i and sources[i] is None)
        rows.append(dict(case,index=len(rows),bundle_index=case.get('bundle_index',i)))
    controls = list(_frozen_sources(plan))
    for i,s in enumerate(sources):
        if s is None:
            continue
        item=plan['cases'][i]
        require(s and type(s.get('index')) is int and s['index']>=0 and s['batch'] and s['result_sha256'])
        if s.get('coverage_reference'):
            require((s['target_review'],s['target_index'],s['target_identity'])==(plan['id'],i,item['identity'])
                    and type(s['target_index']) is int and all(item[k]==s[k] for k in ('site_id','mode','period','step_minutes')))
        if item['mode']=='controlled':
            controls.append(dict(site_id=item['site_id'],mode='controlled',period=item['period'],
                    step_minutes=item['step_minutes'],weather_sha256=item['dependencies'][item['weather']],
                    batch=s['batch'],index=s['index'],sha256=s['result_sha256']))
    basis = dict(review=plan['id'],plan_sha256=checksum,indices=dispatch['missing_indices'],
                 sources=sources,dispatch=dispatch,controls=controls)
    # A retry of the same resolved partition reuses identical, immutable files.
    token = 'review_'+digest(dict(kind='missing-output-cases-v1',basis=basis))[:32]
    child = dict(plan,id=token,dispatch_basis=basis,cases=rows,case_count=len(rows))
    for key in ('comparison','include_natural'):
        child.pop(key,None)
    return child


def original(root, child):
    """Check lineage without rediscovering any completed or pending result."""
    basis=child['dispatch_basis']
    ident=basis['review']
    require(re.fullmatch('review_[0-9a-f]{32}',ident))
    path=owned(Path(root)/'data/execution/reviews'/ident/'plan.json',root)
    require(sha(path)==basis['plan_sha256'],'派发依据的原预算已变化，请核对原文件。')
    parent=read_json(path)
    require(parent['id']==ident and 'dispatch_basis' not in parent)
    expected=subset(parent,basis['plan_sha256'],basis['sources'],basis['dispatch'])
    require(digest(child)==digest(expected),'派发清单与已核对的原预算、地点或来源不一致。')
    return parent


def review_bytes(root,plan,checksum,sources,dispatch):
    """Additional ready-to-run files only. No result database is copied."""
    import json
    child=subset(plan,checksum,sources,dispatch)
    folder=owned(Path(root)/'data/execution/reviews'/plan['id'],root)
    files={'record.json',*(c['model_file'] for c in child['cases'])}
    if any(c.get('warmup_observer') for c in child['cases']):
        files.add('wb_warmup.py')
    size=len(json.dumps(child,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8'))
    return size+sum(owned(folder/name,folder).stat().st_size for name in files)


def freeze(root, plan, checksum, sources, dispatch):
    """Persist only executable inputs. Publish the small review atomically."""
    from execution_inputs import stage_observer,load_review
    child=subset(plan,checksum,sources,dispatch)
    folder=owned(Path(root)/'data/execution/reviews',root)
    origin=owned(folder/plan['id'],folder)
    final=owned(folder/child['id'],folder)
    if not final.exists():
        with tempfile.TemporaryDirectory(prefix='.dispatch-',dir=folder) as tmp:
            stage=Path(tmp)/child['id']
            stage.mkdir()
            for case in child['cases']:
                name=case['model_file']
                require(Path(name).name==name)
                shutil.copyfile(owned(origin/name,origin),stage/name)
                require(sha(stage/name)==case['model_sha256'])
            shutil.copyfile(origin/'record.json',stage/'record.json')
            require(digest(read_json(stage/'record.json'))==plan['record_sha256'])
            if any(c.get('warmup_observer') for c in child['cases']):
                stage_observer(stage,child['code_hashes'],frozen_folder=origin)
            write_json(stage/'plan.json',child,root)
            stage.rename(final)
    signature=sha(final/'plan.json')
    frozen=load_review(root,child['id'],signature)
    require(digest(frozen)==digest(child))
    return frozen,signature


def binding(child):
    basis=child['dispatch_basis']
    return {k:basis[k] for k in ('review','plan_sha256','dispatch')}


def lookup(db, root, review, checksum):
    """Parent and child are a single submission, also after a partial success."""
    rows=db.execute("""SELECT id,review,checksum,plan FROM batches WHERE review=? OR
        CASE WHEN json_valid(plan) THEN json_extract(plan,'$.dispatch_basis.review') END=?""",
        (review,review)).fetchall()
    if not rows:
        return None
    require(len(rows)==1,'原预算存在多个派发记录，请核对批次。')
    row=rows[0]
    out=dict(id=row['id'],reused_submission=True)
    if row['review']==review:
        require(row['checksum']==checksum,'已登记清单与提交指纹不符。')
        return out
    child=loads(row['plan'])
    path=owned(Path(root)/'data/execution/reviews'/row['review']/'plan.json',root)
    require(child['id']==row['review'] and sha(path)==row['checksum'] and digest(read_json(path))==digest(child))
    parent=original(root,child)
    basis=child['dispatch_basis']
    require(parent['id']==review and basis['plan_sha256']==checksum)
    return dict(out,dispatch=basis['dispatch'],referenced=len(parent['cases'])-len(child['cases']),
                pending=len(child['cases']))


def review_binding(root, row):
    """For the original budget show its real batch, never a truncated plan."""
    child=row['plan']
    if 'dispatch_basis' not in child:
        return row
    parent=original(root,child)
    require(row['review']==child['id'])
    path=owned(Path(root)/'data/execution/reviews'/row['review']/'plan.json',root)
    require(sha(path)==row['checksum'] and digest(read_json(path))==digest(child))
    return dict(row,review=parent['id'],plan=parent,checksum=child['dispatch_basis']['plan_sha256'])

