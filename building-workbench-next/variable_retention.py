"""Turn a verified second calibration into a completed local observation.

The browser supplies a frozen source, confirmation digest and an optional
storage preference. No import path, changed SQL bytes or dispatch is involved.
"""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import tempfile
import uuid

import execution_inputs as ex
import execution_results
from foundation import canonical, digest, now, owned, read_json, sha, write_json
from output_tiers import require
import output_storage
import probe_planning
import variable_samples as samples

REQUIRED = {'model.epJSON','execution.json','receipt.json','run/eplusout.sql',
            'run/eplusout.err','run/eplusout.end'}
OPTIONAL = {'engine.log','simulation-day.json','warmup.jsonl','wb_warmup.py'}


def _path(root, key, saved=False):
    require(isinstance(key,str) and re.fullmatch('[0-9a-f]{32}',key), '校准记录编号有误。')
    target = root/'runs'/key if saved else root/'data'/'observation-samples'/('trial-'+key)
    require(owned(target,root)==target,'校准目录不能重定向。')
    return target


def _evidence(folder, files):
    require(REQUIRED<=files.keys()<=REQUIRED|OPTIONAL,'试跑文件清单不符。')
    require((folder/'run').resolve()==folder/'run','试跑位置已改变。')
    for name,checksum in files.items():
        path = folder/name
        require(path.resolve()==path and path.is_file() and sha(path)==checksum,
                '试跑文件缺失或已变化，本次没有登记。')


def stage(root, source, item):
    key = uuid.uuid4().hex
    path = _path(root,key)
    path.parent.mkdir(parents=True,exist_ok=True)
    files = {name:sha(source/name) for name in sorted(REQUIRED|OPTIONAL) if (source/name).is_file()}
    _evidence(source,files)
    require(files['model.epJSON']==item['model'] and files['run/eplusout.sql']==item['reference_sql'] and
            files.get('wb_warmup.py')==item.get('trial_observer',item['binding']['observer']),
            '模型、观察程序或结果库与本次试跑不符。')
    execution = read_json(source/'execution.json')
    require(execution['returncode']==0 and execution['elapsed_seconds']==item['sample']['elapsed_seconds'],
            '试跑执行记录未通过。')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        hold=Path(tmp)/'held'
        (hold/'run').mkdir(parents=True)
        for name in files:
            (source/name).rename(hold/name)
        _evidence(hold,files)
        size=sum((hold/name).stat().st_size for name in files)
        hold.rename(path)
    return dict(key=key,files=files,bytes=size,dictionary_basis=item['baseline']['basis'],
                executor=digest(ex.code_hashes()),finished=execution['finished'])


def _registered(root,trial,ref,checksum):
    with closing(sqlite3.connect((root/'data/execution/queue.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute("""SELECT batch,result,result_sha256,status FROM jobs
                          WHERE attempt=?""",('attempt_'+trial['key'],)).fetchone()
    if row:
        batch,path,result_sha,status=row
        path=output_storage.checked_path(path,root)
        require(status=='passed' and sha(path)==result_sha, '留存的结果已改变，请从批次核对。')
        result=read_json(path)
        require(result.get('retained_trial')==dict(source=ref,calibration=checksum)
                and result['status']=='passed', '留存的结果与原试跑来源不一致。')
        execution_results.verify_artifacts(result,root)
        receipt = dict(state='saved',batch=batch,sha256=result_sha,index=0)
        if 'retained_sql_storage' in result:
            receipt['sql_storage'] = result['retained_sql_storage']
        return receipt


def describe(root,ref,saved,*,for_decision=False):
    item=saved['payload']
    if 'trial' not in item:
        return None
    require(saved['checksum']==digest(item) and item['binding']['source']==ref,'校准样本来源已改变。')
    trial=item['trial']
    held=_path(root,trial['key'])
    done=_registered(root,trial,ref,saved['checksum'])
    if done:
        return done
    if not held.exists():
        marker=held.with_suffix('.sample-only.json')
        require(marker.is_file() and read_json(marker)==dict(calibration=saved['checksum']),
                '暂存结果不在原位置，未自动转为重算。请检查原文件和登记记录。')
        return None
    if for_decision:
        _check_held(held,trial['files'])
    else:
        _evidence(held,trial['files'])
    return dict(state='held',bytes=trial['bytes'],finished=trial['finished'],calibration=saved['checksum'])


def _directory(held,files):
    require(held.resolve()==held and (held/'run').resolve()==held/'run','试跑目录已改变。')
    samples.ensure_closed_sql(held/'run/eplusout.sql')
    expected={held/name for name in files}|{held/'run'}
    require(set(held.iterdir())|set((held/'run').iterdir())==expected,
            '试跑目录含其他文件，请先核对，未处理。')


def _check_held(held,files):
    _evidence(held,files)
    _directory(held,files)


def _discard(held,files):
    # Never recurse over user-supplied paths or remove unexpected contents.
    _check_held(held,files)
    for name in files:
        (held/name).unlink()
    (held/'run').rmdir()
    held.rmdir()


class Registration:
    def __init__(self,root,ref,saved,compress_sql=False,progress=None):
        self.root,self.ref,self.saved=root,ref,saved
        self.trial=saved['payload']['trial']
        self.held=_path(root,self.trial['key'])
        self.folder=_path(root,self.trial['key'],True)
        self.moved=False
        self.compress_sql=compress_sql
        self.progress=progress

    def _move_verified(self):
        # Verify the database where it was measured. Do not invalidate a
        # warm file cache before quick_check or hide a held trial mid-scan.
        _directory(self.held,self.trial['files'])
        require(not self.folder.exists() and self.folder.resolve()==self.folder,'本地结果位置冲突。')
        self.held.rename(self.folder)
        self.moved=True
        return self.folder

    def install(self,db,plan,checksum):
        trial,root=self.trial,self.root
        case,=plan['cases']
        profile=case['variable_profile']
        require(profile['calibration']==self.saved['checksum'] and profile['model']==case['model_sha256']
                ==trial['files']['model.epJSON'] and profile['reference_sql']==trial['files']['run/eplusout.sql']
                and plan['probe_derivation']['source']==self.ref and digest(plan['code_hashes'])==trial['executor'],
                '原模型、程序或试跑记录已变，请重新核对。')
        _directory(self.held,trial['files'])
        if self.progress:self.progress('source',scope=profile['estimate'])
        dest=output_storage.capture('local',root,probe=True)
        require(not self.folder.exists() and self.folder.parent==Path(dest['path']),'本地结果位置冲突。')
        require(trial['files'].get('wb_warmup.py')==(
            ex.observer_checksum(plan['code_hashes']) if case.get('warmup_observer') else None),
            '实际预热程序与当前冻结条件不符。')
        execution=read_json(self.held/'execution.json')
        result=execution_results.verify(self.held,case,execution['returncode'],execution['elapsed_seconds'],
                                         progress=self.progress,before_index=self._move_verified)
        require(result['status']=='passed' and not result['pending_warnings'],
                '试跑需要复核，无法直接登记为通过。原文件已保留。')
        if self.compress_sql:
            if self.progress:self.progress('compress')
            from retained_sql import compress_trial
            result['retained_sql_storage'] = compress_trial(self.folder, trial['files']['run/eplusout.sql'])
        _evidence(self.folder,trial['files'])
        require(result['artifacts'][str(self.folder/'run/eplusout.sql')]==profile['reference_sql'],
                '核验期间原始结果库发生变化。')
        if self.progress:self.progress('register')
        require(ex.load_review(root,plan['id'],checksum)==plan, '登记前冻结条件发生变化。')
        attempt='attempt_'+trial['key']
        result.update(identity=case['identity'],attempt=attempt,peak_gib=execution['peak_gib'],
                      retained_trial=dict(source=self.ref,calibration=profile['calibration']),
                      execution_revision=ex.execution_revision(plan['code_hashes'],root))
        result['artifacts'][str(self.folder/'execution.json')]=trial['files']['execution.json']
        result['artifacts'][str(self.folder/'receipt.json')]=trial['files']['receipt.json']
        path=self.folder/'result.json'
        write_json(path,result,root)
        batch='batch_'+uuid.uuid4().hex
        # The draft, review and already terminal job commit together. No pending
        # row can be claimed, even by a worker already running in another window.
        when=now()
        db.execute('INSERT INTO outcomes.batches VALUES(?,?,?,?,?,?)',
                   (batch,plan['id'],canonical(plan),checksum,'run',when))
        db.execute('INSERT INTO outcomes.batch_storage VALUES(?,?,?)',(batch,canonical(dest),digest(dest)))
        db.execute('INSERT INTO outcomes.attempt_storage VALUES(?,?,?,?)',
                   (attempt,batch,canonical(dest),digest(dest)))
        db.execute("""INSERT INTO outcomes.jobs(batch,idx,status,identity,attempt,result,result_sha256,updated)
                      VALUES(?,0,'passed',?,?,?,?,?)""",(batch,case['identity'],attempt,str(path),sha(path),when))
        db.execute('INSERT INTO outcomes.events(created,batch,action,details) VALUES(?,?,?,?)',
                   (when,batch,'retain_calibration',canonical(dict(attempt=attempt,review=plan['id'],
                              source=self.ref,calibration=profile['calibration'],new_cases=0))))


def decision_source(body):
    require(set(body)-{'compress_sql'}=={'source','calibration','choice','confirmed'} and body['confirmed'] is True
            and type(body.get('compress_sql',False)) is bool
            and ('compress_sql' not in body or body['choice']=='keep')
            and body['choice'] in ('keep','discard'), '请明确选择保留结果或仅留样本。')
    ref,_,_=probe_planning.request(dict(source=body['source'],tier='variables'))
    require(isinstance(body['calibration'],str) and re.fullmatch('[0-9a-f]{64}',body['calibration']),
            '校准记录标识有误。')
    return ref


def decide(root,store,body,*,progress=None):
    """Call inside the same preparation lock as ordinary budget confirmation."""
    ref=decision_source(body)
    req=dict(source=ref,tier='variables')
    if progress:progress('source')
    saved=read_json(samples._path(root,ref))
    require(body['calibration']==saved['checksum'], '校准样本已变化，请重新核对。')
    current=describe(root,ref,saved,for_decision=body['choice']=='keep')
    require(current,'这份校准没有可直接登记的试跑结果。')
    if current['state']=='saved':
        require(body['choice']=='keep','结果已登记，不可从这里清理。')
        return current
    operation=Registration(root,ref,saved,compress_sql=body.get('compress_sql',False),progress=progress)
    if body['choice']=='discard':
        _discard(operation.held,operation.trial['files'])
        write_json(operation.held.with_suffix('.sample-only.json'),dict(calibration=saved['checksum']),root)
        return dict(state='sample_only')
    try:
        probe_planning.resolve(root,store,req,retention=operation)
    except Exception:
        if operation.moved and not _registered(root,operation.trial,ref,saved['checksum']):
            for name in ('variable-index.json','result.json'):
                (operation.folder/name).unlink(missing_ok=True)
            operation.folder.rename(operation.held)
        raise
    if progress:progress('confirm')
    current=describe(root,ref,saved)
    require(current and current['state']=='saved', '存在其他同条件记录，未重复登记。请重新核对。')
    return current


def check_source(body):
    require(set(body)=={'source','calibration','registered'} and
            isinstance(body['calibration'],str) and re.fullmatch('[0-9a-f]{64}',body['calibration']),
            '请从已登记全量结果重新打开核验。')
    for key in ('source','registered'):
        probe_planning.request(dict(source=body[key],tier='variables'))
    require(body['registered']['index']==0 and body['source']['batch']!=body['registered']['batch'],
            '请确认原批次和已登记批次。')
    return body['source']


def recheck(root,body,*,progress):
    """Re-read one registered trial. Never stage, replace its index, or apply a decision."""
    ref=check_source(body)
    progress('source')
    saved=read_json(samples._path(root,ref))
    require(body['calibration']==saved['checksum'],'校准样本已变化，请重新核对。')
    receipt=describe(root,ref,saved)
    target=body['registered']
    require(receipt and receipt['state']=='saved' and all(receipt[k]==v for k,v in target.items()),
            '已登记结果已变化，请从原批次重新核对。')
    trial=saved['payload']['trial']
    folder=_path(root,trial['key'],True)
    sql=folder/'run/eplusout.sql'
    samples.ensure_closed_sql(sql)
    with closing(sqlite3.connect((root/'data/execution/queue.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute("""SELECT b.review,b.checksum,b.plan,j.result FROM batches b JOIN jobs j ON j.batch=b.id
            WHERE b.id=? AND j.idx=0 AND j.attempt=? AND j.result_sha256=? AND j.status='passed'""",
            (receipt['batch'],'attempt_'+trial['key'],receipt['sha256'])).fetchone()
    require(row and output_storage.checked_path(row[3],root)==folder/'result.json',
            '未找到本端的原始全量结果。')
    plan=ex.load_review(root,row[0],row[1],historical=True,only_index=0)
    case,=plan['cases']
    raw=read_json(folder/'result.json')
    profile=case['variable_profile']
    require(canonical(plan)==row[2] and plan['probe_derivation']['source']==ref and
            case['identity']==raw['identity'] and profile['calibration']==body['calibration'] and
            profile['reference_sql']==trial['files']['run/eplusout.sql'] and
            profile['model']==case['model_sha256']==trial['files']['model.epJSON'],
            '全量结果与登记时的来源、模型或校准记录不符。')
    progress('source',scope=profile['estimate'])
    # Rebuild the profile from the actual original batch. This also checks
    # the original SQL, physical model, weather, schedules and output request.
    base,original,_,parent,job,summary,_=probe_planning.registered_input(root,ref)
    model=probe_planning.frozen_model(base,original)
    require(job['status'] in ('passed','reused') and not summary.get('scientific_review') and
            samples.prepare(root,ref,model,original,parent,summary)['variable_profile']==profile,
            '原算例与已登记的全量条件不一致。')
    execution=read_json(folder/'execution.json')
    checked=execution_results.verify(folder,case,execution['returncode'],execution['elapsed_seconds'],
                                     compare_index=True,progress=progress)
    # Creation time and directory size include post-registration files.
    for key,value in checked.items():
        if key not in ('created','artifacts','output_bytes'):
            require(key in raw and digest(raw[key])==digest(value),'重新核验与已登记的汇总或读数不一致。')
    progress('confirm')
    require(all(raw['artifacts'].get(k)==v for k,v in checked['artifacts'].items()),
            '已登记的结果文件在核验期间发生变化。')
    samples.ensure_closed_sql(sql)
    _evidence(folder,trial['files'])
    require(sha(folder/'result.json')==receipt['sha256'] and read_json(samples._path(root,ref))==saved,
            '核验期间登记或校准记录已改变。')
    return receipt
