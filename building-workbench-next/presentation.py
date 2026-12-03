"""Labels for the library and result choices; no pairing or numerical changes."""
from pathlib import Path
from contextlib import closing
import sqlite3
from foundation import loads,digest

STATUSES=('pending','running','passed','reused','review','failed','interrupted','cancelled')

def batch_index(root,compact=False):
 path=Path(root)/'data/execution/queue.sqlite'
 if not path.exists():return {}
 with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
  db.row_factory=sqlite3.Row;db.execute('BEGIN')
  rows=[dict(r) for r in db.execute("SELECT id,json_object('record_id',json_extract(plan,'$.record_id'),'revision',json_extract(plan,'$.revision'),'record_sha256',json_extract(plan,'$.record_sha256'),'case_count',json_extract(plan,'$.case_count'),'record_name',json_extract(plan,'$.record_name')) AS plan,mode,created FROM batches" if compact else 'SELECT id,plan,mode,created FROM batches')]
  adopted={}
  if not compact and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='site_recalculations'").fetchone():
   for link in db.execute('SELECT parent,idx,step FROM site_recalculations WHERE adopted IS NOT NULL'):
    adopted.setdefault(link['parent'],{})[link['idx']]=link['step']
  counts={}
  for r in db.execute('SELECT batch,status,COUNT(*) n FROM jobs GROUP BY batch,status'):counts.setdefault(r['batch'],{})[r['status']]=r['n']
 return {b['id']:{**b,'plan':loads(b['plan']),'counts':counts.get(b['id'],{}),'adopted':adopted.get(b['id'],{})} for b in rows}

def batch_status(counts,total,mode):
 if total<=0 or set(counts)-set(STATUSES) or sum(counts.values())!=total:return '状态待核对'
 c={s:counts.get(s,0) for s in STATUSES}
 if c['passed']+c['reused']==total:return '已完成'
 if c['running']:return '计算中，完成当前后暂停' if mode=='pause' else '计算中'
 if c['pending']:return '已暂停，仍有待算项' if mode=='pause' else '排队中'
 if c['failed'] or c['interrupted']:return '有失败或中断项'
 if c['review']:return '计算结束，待复核'
 if c['cancelled']:return '批次结束，含取消项'
 return '状态待核对'

def library_metadata(records,index):
 result={}
 for r in records:
  checksum=digest(r)
  matches=[b for b in index.values() if (b['plan']['record_id'],b['plan']['revision'],b['plan']['record_sha256'])==(r['id'],r['revision'],checksum)]
  result[r['id']]=dict(period=r['factors']['scope']['period'],batch_count=len(matches),latest_batch_created=max((b['created'] for b in matches),default=''))
 return result

def describe_sources(data,store,catalog,index):
 data['record_details']={}
 envelopes=[]
 for side in ('left','right'):
  r,_=store.comparison_input(data['comparison'],side);f=r['factors']
  condition=f['condition']
  envelopes.append((f['materials'],condition.get('controls',[]),condition.get('reference_runs',[])))
  data['record_details'][side]=dict(id=r['id'],name=r['name'],revision=r['revision'],period=f['scope']['period'],step_minutes=r['numerics']['step_minutes'],site_count=len(f['scope']['site_ids']))
  data['record_details'][side]['original_envelope']=f['materials'].get('applications')==[] and f['materials'].get('definitions')==[]
  for choice in data[side]:
   if choice['id']=='historical':
    jobs=[j for j in catalog['global_bundle']['jobs'].values() if j['case']==r['provenance']['case'] and j['site_id'] in f['scope']['site_ids']]
    passed=sum(j['review_status'].startswith('accepted') and catalog['sites'][j['site_id']]['eligible'] for j in jobs)
    meta=dict(kind='historical',status='原正式历史结果',case_count=len(jobs),site_count=len({j['site_id'] for j in jobs}),counts={'passed':passed,'review':len(jobs)-passed},created=None)
   else:
    b=index.get(choice['id'])
    if b is None:continue
    from site_recalculation import step_label
    p=b['plan'];adopted=b.get('adopted',{});counts=b['counts'].copy()
    if adopted:counts.update(failed=counts.get('failed',0)-len(adopted),passed=counts.get('passed',0)+len(adopted))
    meta=dict(kind='execution',step_label=step_label(adopted.get(i,c.get('step_minutes',r['numerics']['step_minutes'])) for i,c in enumerate(p['cases'])),status=batch_status(counts,p['case_count'],b['mode']),case_count=p['case_count'],site_count=len({c['site_id'] for c in p['cases']}),counts=counts,created=b['created'])
    meta['output_contract']=p.get('output_contract','monthly_period_v1')
    meta['extra_probes']=any(c.get('wall_observations') or c.get('stack_response') for c in p['cases'])
   choice['display']=dict(**meta,period=f['scope']['period'],step_minutes=r['numerics']['step_minutes'])
 from estimate_maps import has_material_contrast
 data['material_estimate_available']=has_material_contrast(envelopes)
 return data
