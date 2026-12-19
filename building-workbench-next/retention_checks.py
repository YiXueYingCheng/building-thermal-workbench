"""Process-local, source-bound progress. No executable request is persisted.

A window can drop its HTTP connection without cancelling the original check.
Completed snapshots are for display only. Every new decision rereads its evidence.
"""
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
import re
from threading import RLock
from time import monotonic
from uuid import uuid4

from foundation import digest, now
from output_tiers import require
from preparation_gate import slot
from probe_planning import request
import variable_retention as retention


class RetentionChecks:
    def __init__(self,root,guard):
        self.root,self.guard=root,guard
        self.lock=RLock()
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='retention')
        self.jobs=OrderedDict()
        self.running=None
        self.previews={}

    @property
    def active(self):
        with self.lock:
            return self.running is not None

    def close(self):
        self.pool.shutdown(wait=True)

    def _snapshot(self,key):
        job=self.jobs.get(key)
        if job is None:
            return dict(state='idle')
        public=deepcopy(job['view'])
        if public['state']=='running':
            public['elapsed_seconds']=int(monotonic()-job['start'])
        return public

    def status(self,body):
        require('source' in body and set(body)<={'source','id','calibration'},
                '请按原算例查询核验进度。')
        ref,_,_=request(dict(source=body['source'],tier='variables'))
        for k,n in (('id',32),('calibration',64)):
            if k in body:
                require(isinstance(body[k],str) and re.fullmatch('[0-9a-f]{'+str(n)+'}',body[k]),
                        '请重新打开本次核验。')
        with self.lock:
            view=self._snapshot(digest(ref))
            if any(body[k]!=view.get(k) for k in ('id','calibration') if k in body):
                return dict(state='idle')
            return view

    def preview(self,body,load):
        ref,tier,_=request(body)
        require(tier=='variables' and set(body)=={'source','tier'},'请选择全量记录。')
        key=digest(ref)
        # Join only simultaneous reads. After this request finishes, a new
        # read must see a replacement SQL even with the same size and mtime.
        with self.lock:
            if self.running==key:
                return dict(retention_job=self._snapshot(key))
            existing=self.previews.get(key)
            if not existing:
                reader=self.previews[key]=Future()
        if existing:
            return existing.result()
        try:
            result=load()
            with self.lock:
                view=self._snapshot(key)
                if view['state']=='running':
                    result=dict(retention_job=view)
                elif view['state']!='idle':
                    held=result.get('retention') or {}
                    current=held.get('calibration') or result.get('derivation',{}).get('calibration')
                    receipt=view.get('receipt',{})
                    if current==view['calibration'] and (view['state']=='failed' or
                            (held.get('state')=='saved' and held.get('sha256')==receipt.get('sha256'))):
                        result=dict(result,retention_job=view)
            reader.set_result(result)
            return result
        except Exception as exc:
            reader.set_exception(exc)
            raise
        finally:
            with self.lock:
                self.previews.pop(key,None)

    def begin(self,body,store=None,*,kind,wait=False):
        if kind=='keep':
            ref=retention.decision_source(body)
            require(body['choice']=='keep','本入口仅支持明确保留本次结果。')
        else:
            require(kind=='check','未知的核验请求。')
            ref=retention.check_source(body)
        key=digest(ref)
        intent=digest([kind,body])
        with self.lock:
            if self.running is not None:
                require(key==self.running and self.jobs[key]['intent']==intent,
                        '已有另一份核验进行中，请等它结束后按当前选择重新核对。')
                future=self.jobs[key]['future']
            else:
                self.jobs.pop(key,None)
                if len(self.jobs)>=24:
                    self.jobs.popitem(last=False)
                view=dict(id=uuid4().hex,state='running',kind=kind,source=deepcopy(ref),
                          calibration=body['calibration'],stage='waiting',started=now())
                start=monotonic()
                job=self.jobs[key]=dict(intent=intent,start=start,phase=start,view=view)
                self.running=key
                try:
                    future=job['future']=self.pool.submit(self._work,key,deepcopy(body),store)
                except Exception:
                    self.running=None
                    self.jobs.pop(key,None)
                    raise
            if not wait:
                return self._snapshot(key)
        return future.result()

    def _work(self,key,body,store):
        job=self.jobs[key]
        view=job['view']
        def mark():
            instant=monotonic()
            view.setdefault('durations',{})[view['stage']]=round(instant-job['phase'],3)
            job['phase']=instant
        def progress(stage,n=None,total=None,*,scope=None):
            with self.lock:
                if stage!=view['stage']:
                    mark()
                view.update(stage=stage)
                if scope:
                    view['scope']={k:scope[k] for k in ('total_series','points_per_series',
                                                       'total_readings','all_rows')}
                if n is not None:
                    view.update(checked=n,total=total)
        def finish(state,**fields):
            with self.lock:
                mark()
                view.update(state=state,finished=now(),elapsed_seconds=round(monotonic()-job['start'],2),**fields)
                # An exception traceback may still own all of the per-series
                # validation buffers. Keep only a small display snapshot.
                job.pop('future',None)
                self.running=None
        try:
            with self.guard():
                if view['kind']=='check':
                    receipt=retention.recheck(self.root,body,progress=progress)
                else:
                    with slot(self.root):
                        receipt=retention.decide(self.root,store,body,progress=progress)
        except Exception as exc:
            reason=str(exc) if isinstance(exc,ValueError) else '未能完成核验，请检查原件、磁盘和工作台服务。'
            if '/' in reason or chr(92) in reason:
                reason='核验所需文件缺失或发生变化，请核对原件。'
            finish('failed',reason=reason)
            raise
        else:
            finish('ready',receipt=receipt)
            return receipt
