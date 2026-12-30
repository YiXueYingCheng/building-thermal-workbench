"""One persistent queue and resource budget for every batch in this workspace."""
from contextlib import contextmanager, closing
import json
from pathlib import Path
import sqlite3
import subprocess
import uuid
from foundation import ROOT, now, owned, read_json, sha, canonical, loads, digest
import hashlib
import output_storage
from execution_inputs import indexed_case, load_review, OUTPUT_CONTRACT, weather_digest, check_input_weather
from execution_results import verify_artifacts
import resources
from inspection_io import reading, current

CACHE_ERRORS=(OSError,ValueError,KeyError,TypeError,IndexError,AttributeError)

def cache_owners(jobs,batches=()):
    owners={}
    plans={b['id']:b for b in batches}
    for j in jobs:
        if j['status']!='passed' or not (j['result'] and j['result_sha256'] and j['attempt']):continue
        key=(j['identity'],j['result'],j['result_sha256'],j['attempt'])
        b=plans.get(j['batch'])
        owner=dict(j,source_plan=b['plan'],source_review=b['review'],source_hash=b['checksum']) if b else j
        owners[key]=owner if key not in owners else None
    return owners

def bound_case(plan,job):
    """Do not let a negative or stale queue index select a different case."""
    item = indexed_case(plan, job['idx'])
    if not item.get('identity') or item['identity'] != job['identity']:
        raise ValueError('原任务与批次中的算例不一致。')
    return item

def queue_case_view(plan,job):
    """Keep other queue rows visible if a registration no longer matches its case."""
    try:
        case = bound_case(plan,job)
    except ValueError as error:
        return dict(city='算例登记待核',site_id='',mode='',period=None,step_minutes=None,
                    registration_issue=str(error))
    return {k:case[k] for k in ('city','mode','site_id','period','step_minutes')}

def _original_plan(root,job,case):
    """Check the old batch as recorded. Do not require a new run of its executor."""
    from model_adapter import VerifiedReader
    review=job['source_review']
    folder=owned(Path(root)/'data/execution/reviews'/review,Path(root)/'data/execution/reviews')
    plan=loads(job['source_plan'])
    if 'dispatch_basis' in plan:
        from coverage_dispatch import original
        original(root,plan)
    source=bound_case(plan,job)
    if weather_digest(source)!=weather_digest(case) or source['dependencies']!=case['dependencies']:
        raise ValueError('本次气象或作息依赖与原结果不一致，不能直接复用。')
    record=read_json(folder/'record.json')
    if (plan['id']!=review
            or sha(folder/'plan.json')!=job['source_hash'] or read_json(folder/'plan.json')!=plan
            or digest(record)!=plan['record_sha256'] or record['id']!=plan['record_id'] or record['revision']!=plan['revision']
            or any(source[k]!=case[k] for k in ('identity','site_id','mode','period','step_minutes','model_sha256'))
            or source.get('output_contract',OUTPUT_CONTRACT)!=plan['output_contract']
            or plan['output_contract']!=case.get('output_contract',OUTPUT_CONTRACT)):
        raise ValueError('原批次的冻结清单或方案版本与算例不符。')
    # An equivalent new budget may point to a different input bundle. Check
    # the original in the same historical locations used by the results page.
    reader=VerifiedReader(history_root=root)
    inputs=Path(root)/'data/model-inputs'
    bundle=owned(inputs/plan['bundle_id'],inputs)
    manifest=reader.json(dict(path=str(bundle/'manifest.json'),sha256=plan['bundle_sha256']))
    check_input_weather(root,manifest,source)
    reader.check(dict(path=str(owned(folder/source['model_file'],folder)),sha256=source['model_sha256']))
    for path,checksum in source['dependencies'].items():
        reader.check(dict(path=path,sha256=checksum))
    reader.unchanged()
    return plan

def _artifact_key(root,folder,raw,path,checksum):
    if path.is_relative_to(folder):return path.relative_to(folder).as_posix()
    # A reviewed calendar may have produced its bound daily table on the workspace drive.
    from daily_reference import CONTRACT, daily_csv
    if (raw.get('scientific_review') and raw.get('output_contract')==CONTRACT
            and path.parent.parent==Path(root)/'verification/result-reviews'
            and path.name=='daily-loads.csv' and raw.get('daily_reference')
            and hashlib.sha256(daily_csv(raw['daily_reference']).encode('utf-8-sig')).hexdigest()==checksum):
        return path.name
    raise ValueError('缓存资料不属于原执行或已核验的逐日表。')

def completion_verified(raw, *, reviewed_warmup=False):
    """Require the five recorded checks. A warmup exception still needs its own scoped review."""
    checks = raw.get('checks')
    return (isinstance(checks, dict) and checks.get('sqlite_quick_check') == 'ok'
            and all(checks.get(name) is True for name in
                    ('process_exit_zero', 'err_end_success', 'full_period', 'monthly_reconciliation'))
            and (reviewed_warmup or (checks.get('warmup_converged', True) is True
                                     and not raw.get('warmup_diagnostic'))))

def verified_cache(root,case,entry,owners):
    """Match a completed attempt to the requested case, including any acceptance notes."""
    from review_evidence import reviewed
    from result_timeline import ensure_closed_sql
    from daily_reference import CONTRACT
    path=output_storage.checked_path(entry['path'],root)
    if current():current().watch(path)
    if path.stat().st_size>32*1024*1024:raise ValueError('JSON 文件超出读取上限。')
    content=path.read_bytes()
    if hashlib.sha256(content).hexdigest()!=entry['checksum']:
        raise ValueError('原结果摘要已变化。')
    raw=loads(content.decode('utf-8-sig'))
    binding=(case['identity'],entry['path'],entry['checksum'],raw['attempt'])
    if (entry['identity']!=case['identity'] or not owners.get(binding)
            or raw['status']!='passed' or raw.get('pending_warnings')):
        raise ValueError('缓存和通过核验的原任务不一致。')
    plan=_original_plan(root,owners[binding],case)
    if (any(raw[k]!=case[k] for k in ('identity','site_id','mode','period','step_minutes'))
            or raw.get('output_contract',OUTPUT_CONTRACT)!=case.get('output_contract',OUTPUT_CONTRACT)):
        raise ValueError('缓存的地点、时段、步长或输出条件不一致。')
    folder=output_storage.result_folder(raw,root)
    notes=reviewed(raw,root)
    if (not completion_verified(raw, reviewed_warmup=bool(notes))
            or not notes and raw.get('acceptance_scope')
            or plan['output_contract']==CONTRACT and not raw.get('daily_reference')):
        raise ValueError('原核验状态、输出要求或采用范围不完整。')
    if not notes and path!=folder/'result.json':
        raise ValueError('原结果摘要不在原执行目录。')
    if notes and path.parent!=Path(root)/'data/execution/scientific-reviews'/raw['scientific_review']['id']:
        raise ValueError('原结果摘要与复核登记不符。')
    required={'model.epJSON','run/eplusout.sql','run/eplusout.err','run/eplusout.end'}
    if case.get('warmup_observer'):required.add('wb_warmup.py')
    if case.get('variable_profile'):required.add('variable-index.json')
    if raw.get('daily_reference'):required.add('daily-loads.csv')
    files={}
    for name,checksum in raw['artifacts'].items():
        relative=_artifact_key(root,folder,raw,output_storage.checked_path(name,root),checksum)
        if relative in files:raise ValueError('缓存中的原始资料登记重复。')
        files[relative]=checksum
    if not required<=files.keys() or files['model.epJSON']!=case['model_sha256']:
        raise ValueError('缓存缺少原始资料或模型已变化。')
    if case.get('warmup_observer'):
        from execution_inputs import observer_checksum
        if observer_checksum(plan['code_hashes'])!=files['wb_warmup.py']:
            raise ValueError('实际预热记录程序与冻结输入不符。')
    if case.get('variable_profile') and raw.get('variable_outputs',{}).get('index_sha256')!=files['variable-index.json']:
        raise ValueError('全量目录与原结果不一致。')
    sql=folder/'run/eplusout.sql'
    if current():
        for suffix in ('-wal','-journal'):current().watch(str(sql)+suffix)
    ensure_closed_sql(sql)
    verify_artifacts(raw,root)
    if case.get('native_output_scope') or 'native_outputs' in raw:
        from native_adoption import require_reusable
        owner=owners[binding]
        require_reusable(root,case,raw,notes,batch=owner['batch'],index=owner['idx'],plan=plan)
    ensure_closed_sql(sql)
    if sha(path)!=entry['checksum']:raise ValueError('核对期间原结果摘要已变化。')
    return raw

def reuse_source(case,entry,owners,raw):
    """A public binding. Never expose raw paths in the confirmation request."""
    job=owners[case['identity'],entry['path'],entry['checksum'],raw['attempt']]
    review=raw.get('scientific_review') or {}
    from review_evidence import SCOPE_LABELS
    scope=review.get('scope')
    return dict(batch=job['batch'],index=job['idx'],attempt=job['attempt'],
                plan_sha256=job['source_hash'],result_sha256=entry['checksum'],review_id=review.get('id'),
                scope=scope,display_scope=SCOPE_LABELS.get(scope,scope))

def _source_rows(db,identity):
    rows=db.execute("""SELECT c.path,c.checksum,j.*,b.plan source_plan,b.review source_review,b.checksum source_hash
        FROM cache c JOIN jobs j
        ON j.identity=c.identity AND j.result=c.path AND j.result_sha256=c.checksum
        LEFT JOIN batches b ON b.id=j.batch
        WHERE c.identity=? AND j.status='passed' ORDER BY j.batch,j.idx""",(identity,))
    return [dict(row) for row in rows]

def _proof_stamp(scope):
    # Hash complete files outside the write transaction. Recheck their location,
    # metadata, missing journals and registered volumes at the commit boundary.
    from resource_history import CheckedFiles
    return {p:(str(Path(p).resolve()),CheckedFiles.stamp(p)) if Path(p).exists() else None for p in scope.hashes}

def _proof_unchanged(scope,stamp):
    if (_proof_stamp(scope)!=stamp or
            any(loader()!=expected for loader,expected,_ in scope.values.values())):
        raise ValueError('登记前原件或输入发生变化，请重新核对预算。')

def _source_check(root,case,rows):
    if not rows:raise ValueError('已核对的原批次无法定位。')
    owners=cache_owners(rows)
    raw=verified_cache(root,case,rows[0],owners)
    return reuse_source(case,rows[0],owners,raw)

class CacheMiss(ValueError):
    """A failed integrity check is only relevant while that same evidence is current."""
    def __init__(self,scope,rows):
        super().__init__('原件未通过核验，需按实算重新核对资源。')
        self.scope=scope.evidence()
        self.stamp=_proof_stamp(self.scope)
        self.rows=rows
        self.expired=False

    def changed(self):
        return self.expired or _proof_stamp(self.scope)!=self.stamp

class Queue:
    def __init__(self,root=ROOT):
        self.root=Path(root).resolve();self.folder=owned(self.root/'data/execution',self.root);self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'queue.sqlite'
        with self.db() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,review TEXT UNIQUE NOT NULL,plan TEXT NOT NULL,checksum TEXT NOT NULL,mode TEXT NOT NULL,created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs(batch TEXT NOT NULL,idx INTEGER NOT NULL,status TEXT NOT NULL,identity TEXT NOT NULL,attempt TEXT,pid INTEGER,result TEXT,error TEXT,updated TEXT NOT NULL,PRIMARY KEY(batch,idx));
            CREATE TABLE IF NOT EXISTS cache(identity TEXT PRIMARY KEY,path TEXT NOT NULL,checksum TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS site_recalculations(parent TEXT NOT NULL,idx INTEGER NOT NULL,original_attempt TEXT NOT NULL,child TEXT PRIMARY KEY,step INTEGER NOT NULL,predecessor TEXT NOT NULL,adopted TEXT,selected_attempt TEXT,selected_hash TEXT,UNIQUE(parent,idx,original_attempt,step,predecessor));
            CREATE TABLE IF NOT EXISTS comparison_step_choices(comparison TEXT NOT NULL,left_batch TEXT NOT NULL,right_batch TEXT NOT NULL,mode TEXT NOT NULL,site TEXT NOT NULL,selection TEXT NOT NULL,PRIMARY KEY(comparison,left_batch,right_batch,mode,site));
            CREATE UNIQUE INDEX IF NOT EXISTS one_adopted_site ON site_recalculations(parent,idx) WHERE adopted IS NOT NULL;
            CREATE TRIGGER IF NOT EXISTS preserve_failed_site BEFORE UPDATE OF status,attempt,result,result_sha256 ON jobs
            WHEN OLD.status='failed' AND EXISTS(SELECT 1 FROM site_recalculations WHERE parent=OLD.batch AND idx=OLD.idx)
            BEGIN SELECT RAISE(ABORT,'原失败记录已关联地点补算，请在原地点确认补算结果。'); END;
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,created TEXT NOT NULL,batch TEXT,action TEXT NOT NULL,details TEXT NOT NULL);
            ''')
            output_storage.schema(c)
            if 'result_sha256' not in [r[1] for r in c.execute('PRAGMA table_info(jobs)')]:c.execute('ALTER TABLE jobs ADD COLUMN result_sha256 TEXT')
            if 'manual_start' not in [r[1] for r in c.execute('PRAGMA table_info(jobs)')]:
                c.execute('ALTER TABLE jobs ADD COLUMN manual_start TEXT')
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_exclusive_start ON jobs(manual_start) WHERE manual_start='exclusive'")
            c.execute('INSERT OR IGNORE INTO settings VALUES(?,?)',('resources',canonical(resources.settings({'profile':'custom','max_parallel':1,'reserve_gib':2}))))

    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path,timeout=15);c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA busy_timeout=15000');c.execute('BEGIN IMMEDIATE')
            yield c;c.commit()
        except BaseException:c.rollback();raise
        finally:c.close()

    @contextmanager
    def read_db(self):
        with closing(sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            db.execute('BEGIN')
            yield db

    def event(self,c,batch,action,details):c.execute('INSERT INTO events(created,batch,action,details) VALUES(?,?,?,?)',(now(),batch,action,canonical(details)))

    def policy(self):
        with self.db() as c:value=json.loads(c.execute("SELECT value FROM settings WHERE key='resources'").fetchone()[0])
        # Old workspaces retain their policy; the new optional control is off.
        return dict(value,cpu_limit_enabled=value.get('cpu_limit_enabled',False),cpu_limit_percent=value.get('cpu_limit_percent',80))

    def set_policy(self,value):
        value=resources.settings(value)
        with self.db() as c:
            c.execute("UPDATE settings SET value=? WHERE key='resources'",(canonical(value),));self.event(c,None,'resources',value)
        return value

    def _confirmed_sources(self,plan,requested):
        if requested is None:return {}
        if (not isinstance(requested,list) or len(requested)!=len(plan['cases'])
                or any(x is not None and not isinstance(x,dict) for x in requested)):
            raise ValueError('复用清单与算例数不一致，请重新核对预算。')
        want=[(i,x) for i,x in enumerate(requested) if x is not None]
        if not want:return {}
        if plan.get('independent_rerun'):raise ValueError('独立重跑必须保留独立计算身份。')
        from resource_history import check_building,CheckedFiles
        folder=owned(self.folder/'reviews'/plan['id'],self.root)
        record=read_json(folder/'record.json')
        files=CheckedFiles()
        with self.read_db() as db:
            rows={i:_source_rows(db,plan['cases'][i]['identity']) for i,_ in want}
        refs={}
        for i,expected in want:
            case=plan['cases'][i]
            if case['index']!=i:raise ValueError('冻结算例序号不符。')
            check_building(record,read_json(owned(folder/case['model_file'],folder)),files.check)
            source=_source_check(self.root,case,rows[i])
            if source!=expected:raise ValueError('复用来源或采用范围已变化。')
            refs[i]=(source,rows[i])
        return refs

    def _reference(self,db,batch,index,source,rows):
        row=rows[0]
        if _source_rows(db,row['identity'])!=rows:
            raise ValueError('原计算登记已变化，请重新核对。')
        attempt='attempt_'+uuid.uuid4().hex
        update=db.execute("""UPDATE jobs SET status='reused',attempt=?,manual_start=NULL,
            result=?,result_sha256=?,error=NULL,updated=?
            WHERE batch=? AND idx=? AND status='pending' AND identity=? AND pid IS NULL""",
            (attempt,row['path'],source['result_sha256'],now(),batch,index,row['identity']))
        if update.rowcount!=1:raise ValueError('任务已变化，请刷新队列。')
        self.event(db,batch,'reused',dict(index=index,attempt=attempt,result=row['path'],source=source))

    def submit(self,review,checksum,storage=None,*,reuse_sources=None,coverage_decision=None):
        import coverage_dispatch as coverage
        def existing(db):
            return coverage.lookup(db,self.root,review,checksum)
        with self.read_db() as db:
            previous=existing(db)
        if previous:return previous
        if isinstance(reuse_sources,list) and any(isinstance(v,dict) and v.get('direct_reference') for v in reuse_sources):
            from g59e_comparison import verified_direct
            return verified_direct(self.root,load_review(self.root,review,checksum),reuse_sources)
        # Check the submitted source partition again, including previously
        # missing rows. A dropped or changed pin never becomes a new job.
        try:
            with reading() as scope:
                plan=load_review(self.root,review,checksum)
                if plan['id']!=review:raise ValueError('计算清单与登记不一致。')
                refs,dispatch=coverage.confirm(self,plan,reuse_sources,coverage_decision)
                if not refs and not dispatch and any(c.get('native_output_scope') for c in plan['cases']):
                    from g59e_comparison import reject_unbound_direct
                    reject_unbound_direct(self.root,plan)
                stamp=_proof_stamp(scope)
        except CACHE_ERRORS as error:
            with self.read_db() as db:
                previous=existing(db)
            if previous:return previous
            if not reuse_sources:raise
            raise ValueError('复用依据未通过复核，未转为实算。请刷新预算后再确认。') from error
        need=dispatch['pending'] if dispatch else len(plan['cases'])-len(refs)
        if need:
            destination=storage or output_storage.capture(root=self.root)
            output_storage.verify(destination,self.root,probe=True)
        else:
            destination=output_storage.reference_destination(self.root,storage.get('id') if storage else None)
            if storage and storage!=destination:raise ValueError('保存位置登记改变，请重新核对。')
        with self.db() as c:
            previous=existing(c)
            if previous:return previous
            if refs or dispatch or plan.get('comparison'):
                if c.execute("SELECT 1 FROM settings WHERE key='panel_shutdown'").fetchone():
                    raise ValueError('工作台正在停止，请重新打开后核对。')
                _proof_unchanged(scope,stamp)
            if dispatch:
                for source,rows in refs.values():
                    if _source_rows(c,rows[0]['identity'])!=rows:
                        raise ValueError('原计算登记已变化，请重新核对。')
                if not need:
                    return dict(direct_reference=True,pending=0,referenced=len(plan['cases']),
                                dispatch=dispatch,reused_submission=True,sources=reuse_sources)
            if need:output_storage.verify(destination,self.root)
            if need and 'variable_profile' in plan['cases'][0]:
                from variable_outputs import preflight
                policy=json.loads(c.execute("SELECT value FROM settings WHERE key='resources'").fetchone()[0])
                gate=preflight(self.root,plan['cases'][0]['variable_profile'],destination=destination,policy=policy)
                if not gate['allowed']:raise ValueError(gate['reason'])
            submitted_sha=checksum
            if dispatch:
                plan,submitted_sha=coverage.freeze(self.root,plan,checksum,reuse_sources,dispatch)
                _proof_unchanged(scope,stamp)
            ident='batch_'+uuid.uuid4().hex
            c.execute('INSERT INTO batches VALUES(?,?,?,?,?,?)',(ident,plan['id'],canonical(plan),submitted_sha,'run',now()))
            if 'site_recalculation' in plan:
                from site_recalculation import attach
                attach(c,plan,ident)
            c.execute('INSERT INTO batch_storage VALUES(?,?,?)',(ident,canonical(destination),digest(destination)))
            for case in plan['cases']:c.execute('INSERT INTO jobs(batch,idx,status,identity,updated) VALUES(?,?,?,?,?)',(ident,case['index'],'pending',case['identity'],now()))
            details=dict(review=plan['id'],case_count=len(plan['cases']),storage=destination)
            if dispatch:details['dispatch_basis']=coverage.binding(plan)
            self.event(c,ident,'submit',details)
            if not dispatch:
                for i,(source,rows) in refs.items():self._reference(c,ident,i,source,rows)
        result=dict(id=ident,reused_submission=False)
        if dispatch:result.update(dispatch=dispatch,referenced=len(reuse_sources)-need,pending=need)
        elif refs:result.update(referenced=len(refs),pending=need)
        return result

    def control(self,ident,action):
        if action not in ('pause','resume','cancel_pending','retry'):raise ValueError('不支持的队列操作。')
        with self.db() as c:
            if not c.execute('SELECT 1 FROM batches WHERE id=?',(ident,)).fetchone():raise ValueError('未找到批次。')
            mode='pause' if action=='pause' else 'cancel' if action=='cancel_pending' else 'run'
            c.execute('UPDATE batches SET mode=? WHERE id=?',(mode,ident))
            if action=='pause':c.execute("UPDATE jobs SET manual_start=NULL WHERE batch=? AND status='pending'",(ident,))
            if action=='cancel_pending':c.execute("UPDATE jobs SET status='cancelled',manual_start=NULL,updated=? WHERE batch=? AND status IN ('pending','interrupted')",(now(),ident))
            if action=='retry':
                c.execute("UPDATE jobs SET status='pending',pid=NULL,error=NULL,updated=? WHERE batch=? AND status IN ('failed','interrupted') AND NOT EXISTS (SELECT 1 FROM site_recalculations s WHERE s.parent=jobs.batch AND s.idx=jobs.idx)",(now(),ident))
            self.event(c,ident,action,{})
        return dict(id=ident,action=action)

    def control_job(self,batch,index,action):
        if type(index) is not int or index < 0 or action not in ('requeue_cancelled','force_one','release_force'):
            raise ValueError('请选择有效的算例和操作。')
        with self.db() as db:
            row=db.execute('SELECT j.status,j.manual_start,b.mode FROM jobs j JOIN batches b ON b.id=j.batch WHERE j.batch=? AND j.idx=?',(batch,index)).fetchone()
            if not row:raise ValueError('找不到所选算例。')
            if action=='requeue_cancelled':
                if row['status']!='cancelled':raise ValueError('仅能重新排队已取消的算例，请刷新队列。')
                # A paused batch may contain other pending jobs. Wake just this row.
                db.execute("UPDATE jobs SET status='pending',manual_start='normal',pid=NULL,error=NULL,updated=? WHERE batch=? AND idx=?",(now(),batch,index))
                if not db.execute("SELECT 1 FROM jobs WHERE batch=? AND idx<>? AND status='pending'",(batch,index)).fetchone():
                    db.execute("UPDATE batches SET mode='run' WHERE id=?",(batch,))
            elif action=='force_one':
                if row['status']!='pending' or (row['mode']!='run' and not row['manual_start']):
                    raise ValueError('请先将该算例加入运行队列。')
                if row['manual_start']=='exclusive':return dict(id=batch,index=index,action=action)
                if db.execute("SELECT 1 FROM jobs WHERE manual_start='exclusive'").fetchone():
                    raise ValueError('已有一个算例申请或正在独占运行。请等它结束或撤回申请。')
                db.execute("UPDATE jobs SET manual_start='exclusive' WHERE batch=? AND idx=?",(batch,index))
            else:
                if row['status']!='pending' or row['manual_start']!='exclusive':raise ValueError('独占申请已结束或已经开始运行，请刷新队列。')
                db.execute("UPDATE jobs SET manual_start='normal' WHERE batch=? AND idx=?",(batch,index))
            self.event(db,batch,action,dict(index=index))
        return dict(id=batch,index=index,action=action)

    def recover(self):
        # Only the exclusively locked worker calls this. Successful jobs stay intact.
        with self.db() as c:
            rows=c.execute("SELECT DISTINCT batch FROM jobs WHERE status='running'").fetchall()
            for row in rows:
                c.execute("UPDATE batches SET mode='pause' WHERE id=?",(row[0],));self.event(c,row[0],'worker_interruption',{})
            c.execute("UPDATE jobs SET status='interrupted',manual_start=NULL,pid=NULL,error='调度进程中断；现场保留，需重试未完成项。',updated=? WHERE status='running'",(now(),))

    def _pending(self,db):
        # Both this check and the claim run in the same write transaction.
        if db.execute("SELECT 1 FROM settings WHERE key='panel_shutdown'").fetchone():
            return None
        return db.execute("""SELECT j.*,b.plan,b.checksum FROM jobs j JOIN batches b ON b.id=j.batch
            WHERE j.status='pending' AND (b.mode='run' OR j.manual_start IS NOT NULL)
            ORDER BY CASE WHEN j.manual_start='exclusive' THEN 0 ELSE 1 END,b.created,b.rowid,j.idx LIMIT 1""").fetchone()

    def next_pending(self):
        with self.db() as c:
            row=self._pending(c)
            match=self._match(c,row) if row else None
        if not row:return None
        plan=loads(row['plan'])
        case=bound_case(plan,row)
        result=dict(batch=row['batch'],idx=row['idx'],mode=case['mode'],exclusive=row['manual_start']=='exclusive',
                    match=match,independent=bool(plan.get('independent_rerun')))
        if 'variable_profile' in case:result['variable_profile']=case['variable_profile']
        return result

    def claim(self,expected=None):
        miss=expected.get('miss') if expected else None
        if miss and (miss.changed() or not miss.scope.valid()):
            miss.expired=True
            return None
        with self.db() as c:
            row=self._pending(c)
            if not row:return None
            exclusive=row['manual_start']=='exclusive'
            if expected and (row['batch'],row['idx'],exclusive)!=(expected['batch'],expected['idx'],expected.get('exclusive',False)):return None
            if expected and 'match' in expected and self._match(c,row)!=expected['match']:return None
            if expected and expected.get('match') and not loads(row['plan']).get('independent_rerun'):
                if not miss:return None
                if miss.changed() or _source_rows(c,row['identity'])!=miss.rows:
                    miss.expired=True
                    return None
            if c.execute("SELECT 1 FROM jobs WHERE status='running' AND (? OR manual_start='exclusive') LIMIT 1",(exclusive,)).fetchone():return None
            row=dict(row);row['plan']=json.loads(row['plan']);row['case']=bound_case(row['plan'],row)
            attempt='attempt_'+uuid.uuid4().hex
            c.execute("UPDATE jobs SET status='running',attempt=?,result=NULL,error=NULL,updated=? WHERE batch=? AND idx=?",(attempt,now(),row['batch'],row['idx']))
            self.event(c,row['batch'],'claim',dict(index=row['idx'],attempt=attempt,exclusive=exclusive))
            row['storage']=output_storage.bind_attempt(c,row['batch'],attempt,self.root)
            row['attempt']=attempt
            return row

    def set_pid(self,job,pid):
        with self.db() as c:c.execute('UPDATE jobs SET pid=?,updated=? WHERE batch=? AND idx=?',(pid,now(),job['batch'],job['idx']))

    def finish(self,job,status,result=None,error=None):
        if status not in ('passed','review','failed'):raise ValueError('Invalid terminal job state')
        with self.db() as c:
            c.execute('UPDATE jobs SET status=?,manual_start=NULL,result=?,result_sha256=?,error=?,pid=NULL,updated=? WHERE batch=? AND idx=?',(status,result,sha(result) if result else None,error,now(),job['batch'],job['idx']))
            if status=='passed':c.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?)',(job['identity'],result,sha(result)))
            self.event(c,job['batch'],status,dict(index=job['idx'],attempt=job['attempt'],result=result,error=error))

    @staticmethod
    def _match(db,row):
        hit=db.execute('SELECT path,checksum FROM cache WHERE identity=?',(row['identity'],)).fetchone()
        if not hit:return None
        return (row['batch'],row['idx'],row['identity'],row['updated'],row['manual_start'],*hit)

    def matching_pending(self):
        # A cached item behind a blocked compute job may also advance. Paused
        # batches only contribute explicitly requeued individual jobs.
        with self.read_db() as db:
            if db.execute("SELECT 1 FROM settings WHERE key='panel_shutdown'").fetchone():return []
            return [tuple(row) for row in db.execute("""SELECT j.batch,j.idx,j.identity,j.updated,j.manual_start,c.path,c.checksum
                FROM jobs j JOIN batches b ON b.id=j.batch JOIN cache c ON c.identity=j.identity
                WHERE j.status='pending' AND j.pid IS NULL AND (b.mode='run' OR j.manual_start IS NOT NULL)
                AND typeof(j.idx)='integer' AND j.idx>=0 AND j.idx<json_array_length(b.plan,'$.cases')
                ORDER BY CASE WHEN j.manual_start='exclusive' THEN 0 ELSE 1 END,b.created,b.rowid,j.idx""")]

    def _pending_source(self,db,match):
        row=db.execute("""SELECT j.*,b.mode,b.review,b.plan,b.checksum FROM jobs j JOIN batches b ON b.id=j.batch
            WHERE j.batch=? AND j.idx=? AND j.status='pending' AND j.pid IS NULL
            AND (b.mode='run' OR j.manual_start IS NOT NULL)
            AND NOT EXISTS(SELECT 1 FROM settings WHERE key='panel_shutdown')""",match[:2]).fetchone()
        return dict(row) if row and self._match(db,row)==match else None

    def reuse_pending(self,match):
        """Verify a late hit outside the queue lock, then record a reference only."""
        with self.read_db() as db:
            row=self._pending_source(db,match)
            if not row:return False
            rows=_source_rows(db,row['identity'])
        batch,index=match[:2]
        with reading() as scope:
            try:
                plan=load_review(self.root,row['review'],row['checksum'],only_index=index)
                case=bound_case(plan,row)
                if plan.get('independent_rerun'):return False
                if plan!=loads(row['plan']) or plan['id']!=row['review']:
                    raise ValueError('任务与冻结清单不一致。')
                from resource_history import check_building,CheckedFiles
                folder=owned(self.folder/'reviews'/row['review'],self.root)
                check_building(read_json(folder/'record.json'),read_json(owned(folder/case['model_file'],folder)),CheckedFiles().check)
                source=_source_check(self.root,case,rows)
                stamp=_proof_stamp(scope)
            except CACHE_ERRORS as error:
                raise CacheMiss(scope,rows) from error
        with self.db() as db:
            if self._pending_source(db,match)!=row:return False
            _proof_unchanged(scope,stamp)
            self._reference(db,batch,index,source,rows)
        return True

    def state(self):
        with self.db() as c:
            batches=[dict(x) for x in c.execute('SELECT * FROM batches ORDER BY created DESC,rowid DESC')]
            jobs=[dict(x) for x in c.execute('SELECT * FROM jobs ORDER BY idx')]
        for b in batches:
            plan=json.loads(b.pop('plan'));b.pop('checksum');b.update(record_name=plan['record_name'],revision=plan['revision'],case_count=plan['case_count'],output_contract=plan.get('output_contract','monthly_period_v1'))
            b['storage']=output_storage.batch_destination(self.root,b['id'])
            if plan.get('dispatch_basis'):
                from coverage_dispatch import binding
                b['dispatch_basis']=binding(plan)
            b['jobs']=[]
            for row in jobs:
                if row['batch']!=b['id']:continue
                b['jobs'].append({k:row[k] for k in ('idx','status','pid','attempt','error','updated','manual_start')}
                                 | queue_case_view(plan,row))
            b['counts']={s:sum(j['status']==s for j in b['jobs']) for s in ('pending','running','passed','reused','review','failed','interrupted','cancelled')}
        from worker_runtime import status
        worker=status(self.root)
        return dict(resources=self.policy(),batches=batches,worker=worker)

    def results(self,ident):
        with self.db() as c:
            b=c.execute('SELECT plan FROM batches WHERE id=?',(ident,)).fetchone()
            if not b:raise ValueError('未找到批次。')
            jobs=[dict(x) for x in c.execute('SELECT * FROM jobs WHERE batch=? ORDER BY idx',(ident,))]
        plan=json.loads(b[0]);results=[]
        for j in jobs:
            if not j['result']:continue
            bound_case(plan,j)
            p=output_storage.checked_path(j['result'],self.root)
            if not j['result_sha256'] or sha(p)!=j['result_sha256']:raise ValueError('结果汇总的校验记录缺失或文件变化，请核查。')
            r=read_json(p)
            if r['identity']!=j['identity']:raise ValueError('结果与任务身份不符。')
            verify_artifacts(r,self.root);results.append(dict(index=j['idx'],**r))
        return dict(id=ident,record_name=plan['record_name'],record_id=plan['record_id'],revision=plan['revision'],bundle_id=plan['bundle_id'],conditioned_area_m2=plan['conditioned_area_m2'],results=results)

def ensure_worker(root=ROOT):
    from worker_runtime import ensure
    return ensure(root)
