"""Disposable navigation snapshots. Never used to authorize calculation or results.

File metadata invalidates ordinary viewing; scientific operations still perform
their original content checks. Each saved snapshot has its own content checksum.
"""
from pathlib import Path
from collections import defaultdict
import threading
import copy,json,sqlite3
from contextlib import closing
from foundation import digest,read_json,write_json,now,sha,owned
CODE=sha(__file__)
_locks=defaultdict(threading.RLock)
def stamps(paths):
    out=[]
    for p in sorted({str(Path(p).resolve()) for p in paths}):
        try:
            s=Path(p).stat();v=[s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_ino]
        except FileNotFoundError:v=None
        out.append([p,v])
    return out
def cached(root,slot,identity,watch,loader):
    root=Path(root);p=root/'data/navigation-cache'/('view-'+digest(slot)+'.json')
    with _locks[str(p)]:
        before=stamps(watch());key=digest([CODE,identity,before])
        try:
            saved=read_json(owned(p,root))
            if saved['key']==key and digest(saved['value'])==saved['sha256'] and stamps(saved.get('dependencies',[]))==saved.get('dependency_stamps',[]):
                return saved['value']
        except (OSError,ValueError,KeyError,TypeError):pass
        from inspection_io import reading
        with reading() as scope:value=loader()
        dependencies=list(scope.hashes);after=stamps(watch())
        if before!=after:raise ValueError('查看期间记录有更新，请重新打开。')
        saved=dict(key=key,value=value,sha256=digest(value),created=now(),dependencies=dependencies,dependency_stamps=stamps(dependencies))
        # Concurrent first writes on Windows can make the cache path fail
        # containment checks. Skip this snapshot, never retry an unchecked path.
        try:write_json(p,saved,root)
        except (OSError,ValueError):pass
        return value
def activity_watch(root):
    root=Path(root);paths=[root/'data/drafts.sqlite',root/'data/drafts.sqlite-wal']
    for pattern in ('data/model-inputs/inputs_*/record.json','data/model-inputs/inputs_*/manifest.json','data/execution/reviews/review_*/plan.json','data/execution/reviews/review_*/record.json'):
        paths.extend(root.glob(pattern))
    return paths
def reference_labels(db,jobs,batches):
    """Link the recorded source, without treating a navigation label as a new approval."""
    reused={(j['batch'],j['attempt']):j for j in jobs if j['status']=='reused'}
    if not reused or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'").fetchone():return
    originals={(j['batch'],j['idx']):j for j in jobs if j['status']=='passed'}
    plans={b['id']:b['checksum'] for b in batches}
    for batch,details in db.execute("SELECT batch,details FROM events WHERE action='reused'"):
        try:
            event=json.loads(details)
            job=reused.get((batch,event['attempt']))
            src=event.get('source')
            if not src or not job or event['index']!=job['idx']:continue
            parent=originals.get((src['batch'],src['index']))
            if (not parent or plans.get(src['batch'])!=src['plan_sha256'] or parent['attempt']!=src['attempt']
                    or src['result_sha256']!=job['result_sha256']
                    or any(job[k]!=parent[k] for k in ('identity','result','result_sha256'))):
                job['reference_changed']=True
                continue
            job['reuse_source']={k:src[k] for k in ('batch','index','result_sha256','display_scope')}
        except (ValueError,KeyError,TypeError,AttributeError):
            continue

def live_queue(root, *, with_recalculations=False):
    path=Path(root)/'data/execution/queue.sqlite'
    if not path.exists():return [],[],[]
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN')
        batches=[dict(r) for r in db.execute('SELECT id,review,checksum,mode,created FROM batches ORDER BY created DESC,rowid DESC')]
        columns='batch,idx,status,pid,attempt,error,updated'
        if with_recalculations:columns+=',manual_start,identity,result,result_sha256'
        jobs=[dict(r) for r in db.execute('SELECT '+columns+' FROM jobs ORDER BY idx')]
        if with_recalculations:
            reference_labels(db,jobs,batches)
            from step_followups import verified_links
            followups=verified_links(db,Path(root))
            history=defaultdict(list)
            for link in db.execute(
                'SELECT s.parent,s.idx,s.step,s.adopted,j.status FROM site_recalculations s '
                'LEFT JOIN jobs j ON j.batch=s.child AND j.idx=0 ORDER BY s.rowid'
            ):
                history[link['parent'],link['idx']].append(dict(
                    step=link['step'],adopted=link['adopted'] is not None,status=link['status']))
            for job in jobs:
                if job['status'] in ('failed','interrupted'):
                    key=(job['batch'],job['idx'])
                    job['recalculations']=history.get(key,[])
                    if key in followups:job['step_followup']=followups[key]
        storage=[tuple(r) for r in db.execute('SELECT * FROM batch_storage ORDER BY batch')] if db.execute("SELECT 1 FROM sqlite_master WHERE name='batch_storage'").fetchone() else []
    return batches,jobs,storage
def queue_identity(rows,storage):return [[{k:v for k,v in b.items() if k!='mode'} for b in rows],storage]
def refresh_batches(value,rows,jobs):
    from plan_activity import STATUSES
    from execution_queue import queue_case_view
    modes={b['id']:b['mode'] for b in rows};out=copy.deepcopy(value)
    for b in out['batches']:
        b['mode']=modes[b['id']];current=[j for j in jobs if j['batch']==b['id']]
        b['counts']={s:sum(j['status']==s for j in current) for s in STATUSES}
        if sum(b['counts'].values())!=b['case_count']:raise ValueError('批次状态有变化，请刷新任务摘要。')
        if '_cases' in b:
            plan = dict(cases=b.pop('_cases'), case_count=b['case_count'])
            b['jobs'] = [queue_case_view(plan,j) | {k:v for k,v in j.items() if k not in
                         ('batch','identity','result','result_sha256')} for j in current]
    return out
def activity(record,catalog,store,root):
    import plan_activity
    if not (Path(root)/'config.json').exists():return plan_activity.build(record,catalog,store,root)
    rows,jobs,storage=live_queue(root)
    value=cached(root,['activity',record['id'],record['revision']],[digest(record),queue_identity(rows,storage)],lambda:activity_watch(root),lambda:plan_activity.build(record,catalog,store,root))
    return refresh_batches(value,rows,jobs)
def geometry(record,catalog,root):
    import building_geometry
    building={k:v for k,v in record['factors']['building'].items() if k not in ('usage_profile','envelope_overrides')}
    context=[building,record['provenance']['adapter'],catalog.get('ordinary_buildings'),catalog.get('snapshot_id')]
    value=cached(root,['geometry_roof_planes_v1',building['id']],digest(context),lambda:[Path(root)/'data/current.json'],lambda:building_geometry.describe(record,catalog))
    return dict(value,record_id=record['id'],revision=record['revision'])
def queue_state(queue,root):
    from output_storage import batch_destination
    root=Path(root);dbpath=root/'data/execution/queue.sqlite'
    def build():
        batches=[]
        rerun_parents=set()
        version_names={}
        with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('BEGIN')
            for row in rows:
                saved=db.execute('SELECT plan FROM batches WHERE id=? AND checksum=?',(row['id'],row['checksum'])).fetchone()
                if saved is None:raise ValueError('批次清单已变化，请刷新任务摘要。')
                plan=json.loads(saved[0])
                cases=[{k:case.get(k) for k in ('index','identity','city','mode','site_id','period','step_minutes')}
                       for case in plan['cases']]
                batches.append(dict(id=row['id'],review=row['review'],created=row['created'],revision=plan['revision'],
                                    record_id=plan.get('record_id'),record_name=plan['record_name'],case_count=plan['case_count'],
                                    output_contract=plan.get('output_contract','monthly_period_v1'),
                                    _cases=cases))
                source=plan.get('independent_rerun')
                if source and source.get('parent'):
                    rerun_parents.add(source['parent'])
                    batches[-1]['rerun_role']='independent'
                    key=(plan.get('record_id'),plan['revision'],plan['record_sha256'])
                    if key not in version_names:
                        # The frozen snapshot retains the name at this revision, including
                        # when a later revision has been renamed or the parent is archived.
                        try:
                            record=read_json(owned(dbpath.parent/'reviews'/row['review']/'record.json',root))
                            if digest(record)==plan['record_sha256'] and record.get('name'):
                                version_names[key]=record['name']
                        except (OSError,ValueError):
                            pass
                    if key in version_names:
                        batches[-1]['version_name']=version_names[key]
        # Storage lookup opens its own connection. Release the plan read before
        # that lookup so a queue writer can finish between the two reads.
        for batch in batches:
            if batch['id'] in rerun_parents and 'rerun_role' not in batch:
                batch['rerun_role']='original'
            batch['storage']=batch_destination(root,batch['id'])
        return dict(batches=batches)
    rows,jobs,storage=live_queue(root,with_recalculations=True)
    value=cached(root,'queue',queue_identity(rows,storage),lambda:[],build)
    from calendar_adoption import label
    for job in jobs:
        adoption=label(root,job)
        if adoption:job['calendar_adoption']=adoption
    value=refresh_batches(value,rows,jobs)
    from execution_failure_view import explain_old_step_error
    for batch in value['batches']:
        for job in batch.get('jobs',[]):
            if job.get('error')=='求解步长不符。':
                job['error']=explain_old_step_error(root,job)
    from worker_runtime import status
    exclusive=next((dict(batch=j['batch'],index=j['idx']) for j in jobs if j.get('manual_start')=='exclusive'),None)
    return dict(value,resources=queue.policy(),worker=status(root),exclusive_job=exclusive)
