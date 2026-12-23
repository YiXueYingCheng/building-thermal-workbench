"""Two serial local measurements. Only a frozen result reference crosses HTTP."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path
from threading import RLock
import secrets
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time

import output_storage
import resources
import shared_dispatch
import variable_samples as samples
from foundation import digest, owned, read_json, sha, write_json, now
from input_pipeline import compact_write
from output_tiers import require
from preparation_gate import slot
from probe_planning import request

GIB = 2**30
TIME_LIMIT = 180
COST_KEYS = ('elapsed_seconds','run_bytes','sql_bytes','peak_gib','peak_commit_gib','peak_run_bytes')


def _limits(data):
    case = data['case']
    window = samples.vo.check_window(data['points'],case['step_minutes'],case.get('period'))
    if window == 'month':
        return dict(window=window, seconds=samples.vo.MONTH_SECONDS,
                    disk_gib=samples.vo.MONTH_TEMP_GIB, memory_gib=samples.vo.MONTH_MEMORY_GIB)
    return dict(window=window,seconds=TIME_LIMIT,disk_gib=1,memory_gib=1)


def _guard_run(limits,elapsed,size,peak):
    require(elapsed<=limits['seconds'], '引擎运行超过本次校准时限，已停止。请缩短原算例或改用指定补测。')
    require(size<=limits['disk_gib']*GIB, '两次试跑临时文件合计超出本次限额，已停止校准。')
    require(peak<=limits['memory_gib'], '试跑进程内存超出本次限额，已停止校准。')


def _read(root, ref):
    folder, case, _, plan, job, raw, token = samples.registered_input(root, ref)
    require(job['status'] in ('passed','reused') and raw['status']=='passed'
            and not raw.get('scientific_review') and not raw.get('pending_warnings'),
            '请从自动核验通过、没有用途限制的原结果进入。')
    model = samples.frozen_model(folder, case)
    points = samples.vo.scope(model, case)
    require(not case.get('variable_profile'), '本次已是全变量记录，请查看原结果。')
    samples.load_review(root, plan['id'], sha(folder/'plan.json'), historical=True, only_index=case['index'])
    with samples.source(root,ref['batch'],ref['index'],budget=120) as (db,_,env,info):
        require(info['view_token']==token and not info['review_info'], '原结果已变化或有用途限制。')
        original = samples.inspect_original(db,env,case,model,raw)
        binding = samples._binding(model,case,plan,ref,info['sql_sha256'])
    engine, files = samples.engine_location(root,plan)
    require(Path(engine).name.lower()=='energyplus.exe' and sha(Path(engine))==files[str(engine)],
            '未找到匹配的 EnergyPlus，请先核对原引擎。')
    observer = folder/'wb_warmup.py' if binding['observer'] else None
    require(not any(k.lower().startswith(('externalinterface','pythonplugin:')) and
                    k!='PythonPlugin:Instance' for k in model), '校准不支持额外插件或外部接口。')
    plugins = list(model.get('PythonPlugin:Instance',{}).values())
    require((not observer and not plugins) or (observer and len(plugins)==1 and
            plugins[0].get('python_module_name')=='wb_warmup' and
            plugins[0].get('plugin_class_name')=='DailyRoomTemperatures' and
            sha(observer)==binding['observer']),
            '仅支持已核对的工作台预热观察程序，请选用当前版本的短例。')
    installed = samples.trial_observer(binding['observer'],plan['code_hashes'])
    if observer:
        observer = Path(__file__).with_name('wb_warmup.py')
    for path in {case['weather'],*(v['file_name'] for v in model.get('Schedule:File',{}).values())}:
        require(Path(path).is_absolute() and path in case['dependencies'] and
                sha(Path(path))==case['dependencies'][path], '气象或作息与原条件不一致，请先核对原件。')
    return dict(case=case,model=model,version=original['version'],observer=observer,engine=engine,
                files=files,points=points,name=plan['record_name'],revision=plan['revision'],
                stamp=digest([binding,files,plan['id'],case['index'],installed]))


def _gate(root, queue, limits, *, own_slot=False):
    from execution_worker import engine_pids
    policy = queue.policy()
    machine = resources.snapshot(root)
    budget = resources.dispatch_budget(policy, machine, [], per_job_gib=limits['memory_gib'],
                                       per_job_disk_gib=limits['disk_gib'])
    reason = budget['reason']
    if engine_pids() or queue.next_pending() or any(b['counts'].get('running') for b in queue.state()['batches']):
        reason = '已有计算运行或等待派发，请在空闲后重新核对。'
    group = shared_dispatch.status(root)
    if group['enabled'] and group['used'] > int(own_slot):
        reason = '共享组已有任务占用，请等空闲后重新核对。'
    gate = dict(allowed=not reason,reason=reason,available=machine['available_gib'],
                commit=machine['commit_available_gib'],disk=machine['disk_free_gib'],
                 ram_needed=budget['required_available_gib'],
                 disk_needed=policy['disk_reserve_gib']+limits['disk_gib'])
    return gate, policy, budget


@contextmanager
def _exclusive(root, queue, limits):
    """Cooperate with other workspaces and with the local non-shared worker."""
    from execution_worker import engine_pids
    location = shared_dispatch.directory(root)
    if location:
        admission = shared_dispatch.Admission(root, location)
        gate, policy, budget = _gate(root, queue, limits)
        require(gate['allowed'],gate['reason'])
        workspace = limits['disk_gib']*GIB
        storage = output_storage.capacity(output_storage.capture('local',root),0,workspace,policy['disk_reserve_gib'],root)
        storage['variable_allowance'] = dict(target_bytes=0,workspace_bytes=workspace)
        token, reason, _ = admission.acquire(True,engine_pids,set(),budget,storage,policy)
        require(token,reason)
        try:
            yield lambda pid: admission.bind(token,pid)
        finally:
            admission.release(token)
    else:
        import msvcrt
        with (queue.folder/'worker.lock').open('a+b') as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                raise ValueError('本端计算后台仍占用运行位置，请等后台空闲退出后重新核对。') from exc
            yield lambda pid: None


def _size(directory):
    return sum(p.stat().st_size for p in directory.rglob('*') if p.is_file())


def _run(root, lab, tier, data, model, bind, policy):
    from execution_worker import ProcessGroup
    limits = _limits(data)
    dest = lab/tier
    dest.mkdir()
    (dest/'run').mkdir()
    compact_write(dest/'model.epJSON',model,root)
    if data['observer']:
        shutil.copyfile(data['observer'],dest/'wb_warmup.py')
        require(sha(dest/'wb_warmup.py')==sha(Path(__file__).with_name('wb_warmup.py')), '预热程序已改变。')
    size = peak = commit = 0
    start = time.monotonic()
    with closing(ProcessGroup()) as group, (dest/'engine.log').open('wb') as log:
        proc = subprocess.Popen([data['engine'],'-w',data['case']['weather'],'-d','run','model.epJSON'],
                                cwd=dest,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                env=dict(os.environ,OMP_NUM_THREADS='1'),
                                creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        try:
            group.add(proc)
            bind(proc.pid)
            while proc.poll() is None:
                size = max(size,_size(dest))
                mem = resources.process_memory(proc._handle)
                peak = max(peak,mem['peak_gib'])
                commit = max(commit,mem['peak_commit_gib'])
                machine = resources.snapshot(root)
                _guard_run(limits,time.monotonic()-start,_size(lab),max(peak,commit))
                require(min(machine['available_gib'],machine['commit_available_gib'])>=policy['reserve_gib']
                        and machine['disk_free_gib']>=policy['disk_reserve_gib'],
                        '可用资源已低于用户预留，已停止本次校准，请空闲后重试。')
                time.sleep(.08)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
    elapsed = time.monotonic()-start
    _guard_run(limits,elapsed,_size(lab),max(peak,commit))
    require(proc.returncode==0 and 'EnergyPlus Completed Successfully' in
            (dest/'run/eplusout.end').read_text(encoding='utf8',errors='replace'),
            '试跑未正常结束，请检查引擎、气象与作息文件。')
    sql = dest/'run/eplusout.sql'
    if tier=='variables':
        write_json(dest/'execution.json',dict(returncode=proc.returncode,pid=proc.pid,elapsed_seconds=elapsed,
                   peak_gib=peak,peak_working_gib=peak,peak_commit_gib=commit,exclusive=True,
                   resources=policy,finished=now(),origin='variable_calibration'),root)
    used = _size(dest)
    with closing(sqlite3.connect(sql.as_uri()+'?mode=ro',uri=True)) as db:
        env, = db.execute('SELECT EnvironmentPeriodIndex FROM EnvironmentPeriods').fetchone()
        version = db.execute('SELECT EnergyPlusVersion FROM Simulations').fetchone()[0].split(', YMD=')[0]
        cost = samples.costs.measure(db,model,data['case'],data['files'],machine=samples.vo.device(),
                   run_bytes=used,elapsed_seconds=elapsed,peak_gib=peak,peak_commit_gib=commit,
                   peak_run_bytes=max(size,used))
    samples.vo.allowance(cost)
    row = dict(tier=tier,sql=sha(sql),model=sha(dest/'model.epJSON'),cost=cost,env=env,version=version)
    write_json(dest/'receipt.json',row,root)
    return row


def _calibrate(root, queue, ref, stamp, update):
    parent = owned(root/'data',root)
    with tempfile.TemporaryDirectory(dir=parent,prefix='vtrial-') as tmp:
        lab = Path(tmp)
        rows = []
        for tier in ('base','variables'):
            data = _read(root,ref)
            require(data['stamp']==stamp and not samples._path(root,ref).exists(),
                    '原条件或本机样本已变化，请重新核对。')
            case = data['case']
            if tier=='base':
                model = deepcopy(data['model'])
                model['Output:VariableDictionary'] = {'Research':dict(key_field='IDF',sort_option='Name')}
                for row in model.get('OutputControl:Files',{}).values():
                    row.update(output_rdd='Yes',output_mdd='Yes',output_mtd='Yes')
            else:
                dictionary = lab/'base/run/eplusout.rdd'
                # Use exactly the derived output request on run two. Only the
                # dictionary run has diagnostic file switches.
                spec = samples._preview(data['model'],case,dictionary.read_bytes(),data['version'])
                samples._exclude_unavailable(spec,data['model'])
                require(spec['added'], '没有可新增的逐步变量。')
                model = spec['model']
            limits = _limits(data)
            with _exclusive(root,queue,limits) as bind:
                gate, policy, _ = _gate(root,queue,limits,own_slot=True)
                require(gate['allowed'],gate['reason'])
                update(tier)
                row = _run(root,lab,tier,data,model,bind,policy)
            require(row['version']==data['version'], '本次引擎与原版本不符。')
            rows.append(row)
            update('checking',rows)
        report = dict(original=ref,case_id=case['identity'],samples=rows,
                      dictionary=dict(identity=case['identity'],model_digest=rows[0]['cost']['model_digest'],
                                      engine_version=data['version'],rdd_sha256=sha(dictionary)))
        write_json(lab/'results.json',report,root)
        update('verifying',rows)
        samples.register(root,lab,results_sha256=sha(lab/'results.json'),machine_label=samples.vo.device(),
                         exact_trial=True,progress=lambda stage,n,total:update('verifying',counts=(n,total)))


def _costs(rows):
    return [{k:row[k] for k in COST_KEYS} for row in rows]


class Calibration:
    """Confirmation is single-use, source-bound and never resumed by a read."""
    def __init__(self,root,queue,enabled,guard):
        self.root,self.queue,self.enabled,self.guard = root,queue,enabled,guard
        self.pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix='calibration')
        self.lock = RLock()
        self.offers = {}
        self.job = None

    @property
    def active(self):
        with self.lock:
            return bool(self.job and self.job['state']=='running')

    def close(self):
        self.pool.shutdown(wait=True)

    def plan(self,body,resolve):
        ref, tier, _ = request(body)
        require(tier=='variables' and set(body)=={'source','tier'}, '请选择全变量试验。')
        with self.lock:
            if self.active and self.job['source']==ref:
                return dict(calibration=dict(self.job))
        path = samples._path(self.root,ref)
        if path.exists():
            result = resolve()
            from variable_retention import describe
            saved = read_json(path)
            item = saved['payload']
            result['measurements'] = _costs([item['baseline'],item['sample']])
            result['retention'] = describe(self.root,ref,saved)
            if result['retention']:
                result['new_cases'] = 0
            return result
        try:
            data = _read(self.root,ref)
            limits = _limits(data)
            gate, _, _ = _gate(self.root,self.queue,limits)
        except (OSError,sqlite3.Error) as exc:
            raise ValueError('无法核对本机文件或资源。请检查气象、作息、引擎及工作区权限。') from exc
        with self.lock:
            if self.active:
                if self.job['source']==ref:
                    return dict(calibration=dict(self.job))
                gate.update(allowed=False,reason='本端正在校准其他算例，请稍后重新核对。')
            if not self.enabled:
                gate.update(allowed=False,reason='当前服务仅供查看，请在允许运行的工作区核对。')
            ticket = None
            if gate['allowed']:
                if len(self.offers)>=32:
                    self.offers.pop(next(iter(self.offers)))
                ticket = secrets.token_hex(16)
                self.offers[ticket] = (ref,data['stamp'],time.monotonic()+600)
        return dict(calibration=dict(state='preview',ticket=ticket,gate=gate,name=data['name'],
                    city=data['case']['city'],revision=data['revision'],points=data['points'],
                    minutes=data['case']['step_minutes'],**limits))

    def action(self,body,start):
        ref, _, _ = request(dict(source=body.get('source'),tier='variables'))
        ticket = body.get('ticket')
        require(isinstance(ticket,str) and set(body)==({'source','ticket','confirmed'} if start else {'source','ticket'}),
                '请从刚核对过的校准页操作。')
        if start:
            require(self.enabled and body.get('confirmed') is True, '请明确确认在本机串行试跑两次。')
        with self.lock:
            job = self.job
            if job and job['source']==ref and (job['ticket']==ticket or (start and self.active)):
                return dict(job)
            offer = self.offers.get(ticket)
            require(start and offer and offer[0]==ref and time.monotonic()<offer[2],
                    '校准预览已过期或条件已改变，请重新核对。')
            require(not self.active, '另一项校准正在进行，请稍后重新核对。')
            self.offers.clear()
            self.job = dict(state='running',stage='checking',source=ref,ticket=ticket,measurements=[])
            self.pool.submit(self._work,ref,offer[1])
            return dict(self.job)

    def _work(self,ref,stamp):
        def update(stage, rows=None, *, counts=None):
            with self.lock:
                self.job.update(stage=stage)
                if rows:
                    self.job['measurements'] = _costs([v['cost'] for v in rows])
                if counts:
                    self.job.update(checked=counts[0],total=counts[1])
        try:
            with self.guard(),slot(self.root):
                _calibrate(self.root,self.queue,ref,stamp,update)
        except Exception as error:
            reason = str(error) if isinstance(error,ValueError) else '未能完成校准，请核对引擎、文件权限和可用空间。'
            with self.lock:
                self.job.update(state='failed',reason=reason)
        else:
            with self.lock:
                self.job.update(state='ready')
