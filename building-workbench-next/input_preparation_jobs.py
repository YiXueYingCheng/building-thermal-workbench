"""Persistent progress receipts for bounded input jobs; never launch a simulator."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import RLock
import copy,time,uuid
from foundation import read_json,write_json,digest,now
import input_pipeline as pipeline
from preparation_gate import slot

class PreparationBusy(ValueError):
 def __init__(self,message,job_id):
  super().__init__(message)
  self.job_id=job_id

class Jobs:
 def __init__(self,root,source_bindings=None):
  self.source_bindings=source_bindings
  self.root=Path(root);self.folder=self.root/'data/input-preparations';self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='input-preparation');self.lock=RLock();self.jobs={}
  for path in self.folder.glob('job_*.json'):
   try:
    j=read_json(path)
    if j['state'] in ('running','queued'):j.update(state='interrupted',finished_epoch=j.get('updated_epoch',time.time()),error='服务已重启；完成项仍保留，点击重试可核对后续接。' if j['kind'] in ('generate','daily') else '服务已重启；原输入仍完整保留，可重新准备预算清单。')
    self.jobs[j['id']]=j
   except (ValueError,KeyError,OSError):continue
 def public(self,j):
  out=copy.deepcopy(j);out.pop('key',None);out.pop('_case_started',None)
  out['elapsed_seconds']=round((time.time() if j['state'] in ('queued','running') else j.get('finished_epoch',time.time()))-j['started_epoch'],1)
  values=j.get('case_seconds',[]);left=max(0,j.get('total',0)-j.get('completed',0))
  if values and left:out['remaining_range_seconds']=[round(sum(values)/len(values)*left*.65),round(sum(values)/len(values)*left*1.65)]
  if j['state']=='ready' and j['kind'] in ('prepare','daily') and j.get('result',{}).get('plan_sha256'):
   from preparation_status import Submissions
   result=out['result']
   if j['kind']=='prepare':
    from g59e_comparison import refresh_explanation
    refresh_explanation(self.root,result)
   try:
    bindings=self.source_bindings(j['record_id'],j['revision']) if self.source_bindings else []
    life=Submissions(self.root).review(result['id'],result['plan_sha256'],bindings=bindings)
   except (OSError,ValueError,KeyError,TypeError) as exc:
    life=dict(kind='unknown',label='准备关联待核对',batches=[],counts={},covered=0,total=0,note=str(exc))
   out['lifecycle']=life
   out['stage']=life['label']
   if life['kind']=='partial':
    result.pop('existing_batch',None)
    result['existing_batch_count']=0
   elif life['kind'] in ('submitted','finished') and life['batches']:
    result['existing_batch']={k:life['batches'][0][k] for k in ('id','mode','created')}
    result['existing_batch_count']=len(life['batches'])
  return out
 def update(self,j,**values):
  with self.lock:
   if j['kind']=='prepare' or (j['kind']=='daily' and values.get('phase',j.get('phase'))=='prepare'):
    if values.get('stage')=='逐地点准备预算清单':j['_case_started']=time.monotonic()
    if values.get('stage')=='算例清单已保存' and j.get('_case_started') is not None:
     j.setdefault('case_seconds',[]).append(round(time.monotonic()-j.pop('_case_started'),3))
   j.update(values,updated_epoch=time.time());write_json(self.folder/(j['id']+'.json'),j,self.root)
 def latest(self,ident,revision,kind=None,prefer_active=False):
  if kind is not None and kind not in ('generate','prepare','daily'):raise ValueError('准备记录类型无效。')
  with self.lock:
   rows=[j for j in self.jobs.values() if (j['record_id'],j['revision'])==(ident,revision)]
   if prefer_active:
    active=next((j for j in rows if j['state'] in ('queued','running')),None)
    if active:return self.public(active)
   rows=[j for j in rows if (j['kind']==kind if kind else j['kind'] in ('generate','prepare'))]
   return self.public(max(rows,key=lambda j:j['started_epoch'])) if rows else None
 def get(self,ident):
  with self.lock:
   if ident not in self.jobs:raise ValueError('输入准备记录不存在，请重新打开计算安排。')
   return self.public(self.jobs[ident])
 def start(self,record,catalog,kind='generate',bundle_id=None,expected_record_sha256=None,output_contract='monthly_period_v1',thermal=None,*,include_natural=None):
  from g58_planning import params
  import g59e_scope
  thermal=params(thermal)
  choice=g59e_scope.effective(record,include_natural)
  if thermal and kind!='generate':raise ValueError('附加记录在生成时冻结，准备清单需沿用输入包。')
  if kind not in ('generate','prepare','daily'):raise ValueError('输入准备类型无效。')
  if kind=='daily':
   if choice is not None:raise ValueError('逐日参考按原温控单独准备。')
   from daily_reference import require_baseline,record_key
   require_baseline(record)
   if record_key(record)!=expected_record_sha256:raise ValueError('逐日准备内容与保存版本不同，请重新核对。')
  if kind=='prepare':
   from preparation_recovery import saved_input
   from record_store import Store
   manifest,_,_=saved_input(self.root,bundle_id,Store(catalog,self.root),dict(id=record['id'],revision=record['revision']))
   choice=g59e_scope.verify_bundle(record,manifest,include_natural)
  if kind=='prepare':
   from execution_inputs import validate_output
   validate_output(record,output_contract)
  stamp=pipeline.code_identity(record) if record['factors']['building'].get('definition_status')=='checked_energyplus_import' else pipeline.code_identity()
  key=digest([kind,digest(record),bundle_id,stamp,output_contract,thermal,choice])
  with self.lock:
   for j in self.jobs.values():
    if j['state'] not in ('queued','running'):continue
    if j['key']==key:return self.public(j)
    if (j['record_id'],j['revision'])==(record['id'],record['revision']):
     message='此版本正在准备'+('逐日参考' if j['kind']=='daily' else '常规计算输入')+'，请重新打开计算安排查看进度。'
    else:
     message='已有输入准备正在进行；完成后再开始下一份，避免叠加内存。'
    raise PreparationBusy(message,j['id'])
   total=(manifest['case_count'] if kind=='prepare' else
          len(record['factors']['scope']['site_ids'])*len(g59e_scope.scope(record,choice)[0]))
   j=dict(id='job_'+uuid.uuid4().hex,key=key,kind=kind,record_id=record['id'],revision=record['revision'],record_name=record['name'],bundle_id=bundle_id,
       output_contract=output_contract,state='queued',phase='prepare' if kind=='prepare' else 'generate',stage='等待开始',completed=0,total=total,started_epoch=time.time(),created=now(),case_seconds=[],new_simulations=0)
   if choice is not None:j['include_natural']=choice
   if thermal:j['thermal']=thermal
   self.jobs[j['id']]=j;self.update(j);self.pool.submit(self.run,j,record,catalog);return self.public(j)
 def run(self,j,record,catalog):
  self.update(j,state='running');token=pipeline.EVENTS.set(lambda **v:self.update(j,**v))
  try:
   with slot(self.root,lambda **v:self.update(j,**v)):
    if j['kind']=='generate':result=pipeline.build_bundle(record,catalog,self.root,progress=lambda **v:self.update(j,**v),thermal=j.get('thermal'),include_natural=j.get('include_natural'))
    elif j['kind']=='daily':
     from record_store import Store
     from daily_reference import record_key
     from daily_execution import freeze
     result=freeze(self.root,Store(catalog,self.root),catalog,record['id'],record['revision'],record_key(record),progress=lambda **v:self.update(j,**v))
    else:
     from record_store import Store
     from preparation_recovery import prepare
     result=prepare(self.root,j['bundle_id'],Store(catalog,self.root),dict(id=record['id'],revision=record['revision']),output_contract=j.get('output_contract','monthly_period_v1'))
   self.update(j,state='ready',stage='准备完成，尚未提交计算',completed=j['total'],result=result,finished_epoch=time.time())
  except Exception as error:self.update(j,state='failed',error=str(error),stage='准备未完成，完成项保留' if j['kind'] in ('generate','daily') else '清单准备未完成，原输入保留',finished_epoch=time.time())
  finally:pipeline.EVENTS.reset(token)
 def close(self):self.pool.shutdown(wait=False,cancel_futures=True)
