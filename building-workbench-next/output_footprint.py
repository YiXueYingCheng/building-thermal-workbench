"""Read-only link between a saved output contract and its checked result files.

Keep this off the list-page hot path: inspect() hashes registered artifacts.
The sum is logical length by file identity, never a forecast of deletion gains.
"""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time

from foundation import owned, read_json, sha
from result_availability import inspect, jobs, path_checked, safe_child, stamp
from result_timeline import require

LABELS = {'monthly_period_v1':'逐月与全期', 'timeseries_daily_v1':'逐日',
          'timeseries_hourly_v1':'逐时', 'timeseries_timestep_v1':'逐步',
          'daily_sensible_reference_v1':'逐日参考', 'envelope_detail_v1':'围护结构详细'}


class _Watches:
    def __init__(self):
        self.items = []

    def watch_value(self, key, check, initial, message):
        self.items.append((check, initial, message))

    def verify(self):
        for check, initial, message in self.items:
            require(check() == initial, message)


def _job(root, ref):
    job = next((r for r in jobs(root, ref['batch']) if r['idx']==ref['index']), None)
    require(job and job.get('result') and job.get('result_sha256') == ref['sha256'],
            '结果登记已变化或尚未生成，请重新读取。')
    return job


def _tier(root, ref, job, summary, watches):
    path = safe_child(root, root/'data/execution/queue.sqlite')
    def registration():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
            return db.execute('SELECT plan,checksum FROM batches WHERE id=?', (ref['batch'],)).fetchone()
    row = registration()
    require(row, '原批次不存在。')
    watches.watch_value(None, registration, row, '原批次已变化。')
    plan = json.loads(row[0])
    require(re.fullmatch('review_[0-9a-f]{32}',plan['id']), '原清单编号无效。')
    f = owned(root/'data/execution/reviews'/plan['id']/'plan.json',root)
    require(sha(f)==row[1] and read_json(f)==plan, '原计算清单不符。')
    watches.watch_value(None,lambda:sha(f),row[1],'原计算清单已变化。')
    cases = [c for c in plan['cases'] if c['index']==ref['index']]
    require(len(cases)==1 and cases[0]['identity']==job['identity'], '清单和结果身份不一致。')
    case = cases[0]
    contract = plan['output_contract']
    require(case.get('output_contract','monthly_period_v1')==contract, '清单保存档位不一致。')
    if summary:
        require((summary.get('output_contract') or 'monthly_period_v1')==contract
                and all(case[k]==summary[k] for k in ('site_id','mode','step_minutes','period')),
                '原结果与档位或时段不符。')
    label = LABELS.get(contract,contract)
    probes = case.get('probe_requirements') or []
    if case.get('variable_profile'):
        label='全变量试验（不含表计）'
    elif contract=='envelope_probes_v1' or plan.get('probe_derivation',{}).get('tier')=='envelope':
        label='整栋详细记录'
    elif plan.get('probe_derivation',{}).get('tier')=='selected':
        label='指定补测'
    elif probes and contract != 'envelope_detail_v1':
        label += '＋逐步观测'
    elif case.get('wall_observations') and contract != 'envelope_detail_v1':
        frequency=case['wall_observations'].get('frequency')
        label += '＋'+{'Timestep':'逐步','Hourly':'逐时'}.get(frequency,'')+'表面测点'
    count=len(probes) if probes else (case.get('envelope_detail') or {}).get('series')
    if case.get('variable_profile'):
        count=case['variable_profile']['estimate']['total_series']
    return dict(contract=contract,label=label,period=case['period'],site_id=case['site_id'],
                step_minutes=case['step_minutes'],requested_probes=count)


def _file(root, item, watches):
    if item.get('status')!='verified':
        return None
    path = path_checked(root,item['path'])
    current = stamp(path)
    require(current[0] == item['bytes'], '核对时文件体积变化。')
    watches.watch_value(None, lambda: stamp(path_checked(root,item['path'])), current, '结果文件已变化。')
    # stamp() is size, mtime, ctime, inode, device. Never deduplicate on size or hash alone.
    require(current[3] and current[4] is not None, '所在卷未提供可靠的文件身份。')
    return (current[4], current[3]), current[0]


def footprint(root, refs, *, budget_seconds=30):
    """Up to 20 registered references, checked on demand. Excludes unregistered files."""
    root = Path(root).resolve()
    require(isinstance(refs,list) and 1 <= len(refs) <= 20, '请按需核对 1 至 20 个结果引用。')
    require(type(budget_seconds) in (float,int) and 0 < budget_seconds <= 300, '文件核对时限无效。')
    deadline=time.monotonic()+budget_seconds
    watches,rows,known,seen = _Watches(),[],{},set()
    for ref in refs:
        require(isinstance(ref,dict) and set(ref)=={'batch','index','sha256'}
                and type(ref['index']) is int and ref['index']>=0
                and isinstance(ref['batch'],str) and re.fullmatch('batch_[a-f0-9]{32}',ref['batch'])
                and isinstance(ref['sha256'],str) and re.fullmatch('[a-f0-9]{64}',ref['sha256']),
                '请选择具有原汇总校验值的已登记结果。')
        key = ref['batch'],ref['index'],ref['sha256']
        if key in seen:
            continue
        seen.add(key)
        job = _job(root,ref)
        watches.watch_value(None,lambda ref=ref:_job(root,ref),job,'任务登记已变化。')
        remaining=deadline-time.monotonic()
        require(remaining>0, '本次核对超时，请缩小范围。')
        report=inspect(root,ref['batch'],ref['index'],budget_seconds=remaining,reads=watches)
        tier=_tier(root,ref,job,report.get('summary'),watches)
        files = [report['summary_file'], *report['files']] if report.get('summary_verified') else []
        statuses = Counter(f['status'] for f in files)
        local = {}
        for item in files:
            hit=_file(root,item,watches)
            if hit is not None:
                physical,size=hit
                require(known.setdefault(physical,size)==size, '同一个文件的大小发生变化。')
                local[physical]=size
        sql = [f for f in files if f['name'].lower()=='eplusout.sql']
        sql_state = sql[0]['status'] if len(sql)==1 else 'unknown'
        sql_bytes = sql[0]['bytes'] if sql_state=='verified' else None
        complete = bool(files) and not (set(statuses)-{'verified','removed'})
        rows.append(dict(ref=dict(ref),tier=tier,registered_status=job['status'],
                         state=report['state'],state_label=report['state_label'],file_states=dict(statuses),
                         verified_bytes=sum(local.values()) if local else None,
                         registered_bytes=sum(local.values()) if complete else None,
                         sql_state=sql_state,sql_bytes=sql_bytes))
    watches.verify()
    require(time.monotonic()<=deadline, '核对超时，不能确认完整体积。')
    complete=all(row['registered_bytes'] is not None for row in rows)
    return dict(rows=rows,requested_refs=len(refs),distinct_refs=len(rows),
                verified_distinct_bytes=sum(known.values()) if known else None,
                registered_distinct_bytes=sum(known.values()) if complete else None,
                note='按已登记的汇总与原始文件核对逻辑字节，同一文件仅计一次。未登记的中间文件不在范围内。'
                     '未知项不当作零。保存档位来自清单，实际可读内容另行核对。此数值不能预测删除可释放空间。')
