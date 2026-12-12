"""Local control panel observations. Never verify result folders on a polling request."""
from contextlib import closing
from pathlib import Path
import sqlite3
import json

import accdb_import
import weather_downloads
import worker_runtime


def job_rows(manager, label):
    rows = []
    alerts = []
    prepared = []
    latest = {}
    with manager.lock:
        for job in manager.jobs.values():
            key = (job.get('record_id', job['id']), job.get('revision'), job.get('kind'))
            if key not in latest or job.get('started_epoch', 0) >= latest[key].get('started_epoch', 0):
                latest[key] = job
            if job['state'] not in ('queued', 'running'):
                continue
            progress = job.get('progress', job)
            rows.append(dict(source=label, id=job['id'], name=job.get('record_name', ''),
                             stage=progress.get('stage', '等待开始'), city=progress.get('city', ''),
                             completed=progress.get('completed'), total=progress.get('total'),
                             started=job.get('created'), updated=job.get('updated_epoch')))
        for job in latest.values():
            if job.get('kind') in ('prepare','daily') and job['state']=='ready' and job.get('result', {}).get('plan_sha256'):
                prepared.append(dict(id=job['result']['id'], name=job.get('record_name'), total=job.get('total'),
                                     updated=job.get('updated_epoch', 0)))
            if job['state'] in ('failed', 'interrupted', 'error'):
                alerts.append(dict(source=label, id=job['id'], name=job.get('record_name', ''),
                                   message=job.get('error') or '任务中断，请在原操作中查看记录。',
                                   updated=job.get('updated_epoch', 0)))
    return rows, alerts, prepared


class Observations:
    def __init__(self, root, queue, inputs, calendar, daily, reviews, bulk, runs):
        self.root = root
        self.queue = queue
        self.preparations = ((inputs, '算例与模型准备'), (calendar, '日历核对'), (daily, '逐日输入核对'))
        self.reviews = ((reviews, '结果复核'), (bulk, '批量结果复核'))
        self.runs = runs

    def read(self):
        activities = []
        alerts = []
        prepared = []
        for manager, label in self.preparations:
            rows, issues, ready = job_rows(manager, label)
            activities.extend(rows)
            alerts.extend(issues)
            prepared.extend(ready)
        for manager, label in self.reviews:
            with manager.lock:
                activities.extend(dict(source=label, id=i, stage='正在处理') for i in manager.active)
        with self.runs.lock:
            activities.extend(dict(source='对比集准备', id=i, stage='正在准备算例')
                              for i, f in self.runs.futures.items() if not f.done())
        with accdb_import.LOCK:
            activities.extend(dict(source='建筑导入', id=Path(path).name, stage='检查或转换建筑')
                              for path, t in accdb_import.JOBS.items()
                              if Path(path).is_relative_to(self.root) and t.is_alive())
        with weather_downloads.LOCK:
            download = weather_downloads.ACTIVE.get(str(self.root))
            if download and download['thread'].is_alive():
                activities.append(dict(source='气象下载', id=download['id'], stage='正在下载或核查文件'))
        worker = worker_runtime.status(self.root) or {}
        budget = worker.get('budget') if worker.get('online') else None
        waiting = None
        with closing(sqlite3.connect(self.queue.path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            pending, paused = db.execute("""SELECT count(*),
                    count(CASE WHEN b.mode='pause' AND j.manual_start IS NULL THEN 1 END)
                    FROM jobs j JOIN batches b ON b.id=j.batch WHERE j.status='pending'""").fetchone()
            if pending and budget and budget.get('allowed') is False:
                # The worker selected this case. A newer claim, pause or manual
                # start can invalidate its sample before the next heartbeat.
                case = db.execute("""SELECT json_extract(b.plan,'$.record_name') name,
                            json_extract(b.plan,'$.cases['||j.idx||'].city') city
                        FROM jobs j JOIN batches b ON b.id=j.batch
                        WHERE j.batch=? AND j.idx=? AND j.status='pending'
                          AND (b.mode='run' OR j.manual_start IS NOT NULL)
                          AND (coalesce(j.manual_start,'')='exclusive')=?""",
                        (budget.get('batch'),budget.get('index'),bool(budget.get('exclusive')))).fetchone()
                if case and budget.get('reason'):
                    waiting = dict(case)
                    waiting['reason'] = budget['reason']
                    # An exclusive start uses the reserve line instead of the
                    # usual per-job estimate. Keep its own admission message.
                    if not budget.get('exclusive'):
                        for key in ('required_available_gib','available_gib','required_commit_gib','available_commit_gib'):
                            if key in budget:
                                waiting[key] = budget[key]
            submitted = {r[0] for r in db.execute('SELECT review FROM batches')} if prepared else set()
            prepared = sorted({p['id']:p for p in prepared if p['id'] not in submitted}.values(),
                              key=lambda p: p['updated'], reverse=True)
            for j in db.execute("""SELECT j.attempt id, j.updated started, j.pid, j.idx, j.batch,
                       json_extract(b.plan,'$.record_name') name,
                       json_extract(b.plan,'$.revision') revision,
                       json_extract(b.plan,'$.cases['||j.idx||'].period') period,
                       json_extract(b.plan,'$.cases['||j.idx||'].warmup_observer.environment') environment,
                       json_extract(b.plan,'$.cases['||j.idx||'].mode') mode,
                       json_extract(b.plan,'$.cases['||j.idx||'].step_minutes') step_minutes,
                       json_extract(b.plan,'$.cases['||j.idx||'].city') city
                       FROM jobs j JOIN batches b ON b.id=j.batch WHERE j.status='running'"""):
                activities.append(dict(dict(j), period=json.loads(j['period']) if j['period'] else None,
                                       source='计算后台', stage='正在计算' if j['pid'] else '正在启动算例'))
            from step_followups import verified_links
            resolved = [f"{batch}/{idx}" for batch,idx in verified_links(db,self.root)]
            case_alert_count = 0
            for j in db.execute("""SELECT j.batch||'/'||j.idx id, j.status, j.attempt, j.updated, j.error,
                       count(*) OVER () case_alert_count,
                       json_extract(b.plan,'$.revision') revision,
                       json_extract(b.plan,'$.cases['||j.idx||'].step_minutes') step_minutes,
                       json_extract(b.plan,'$.record_name') name,
                       json_extract(b.plan,'$.cases['||j.idx||'].city') city
                       FROM jobs j JOIN batches b ON b.id=j.batch
                       WHERE j.status IN ('failed','review','interrupted') AND NOT EXISTS
                       (SELECT 1 FROM site_recalculations s WHERE s.parent=j.batch AND s.idx=j.idx AND s.adopted IS NOT NULL)
                         AND (j.batch||'/'||j.idx) NOT IN (SELECT value FROM json_each(?))
                       ORDER BY j.updated DESC, j.batch, j.idx LIMIT 100""", (json.dumps(resolved),)):
                case_alert_count = j['case_alert_count']
                label = f"{j['name']} v{j['revision']}" if j['revision'] else j['name']
                alerts.append(dict(source='算例记录', id=j['id'], name=' · '.join(filter(None,(label,j['city']))),
                                   status=j['status'], city=j['city'], record=label,
                                   attempt=j['attempt'], step_minutes=j['step_minutes'],
                                   message=j['error'] or '请在计算队列查看复核记录。', updated=j['updated']))
        fields = ('pid','heartbeat','alive','online','stale','cooperative_stop','reason','diagnostic','active')
        observed = {k: worker[k] for k in fields if k in worker}
        if budget and budget.get('allowed') is False and not waiting:
            observed.pop('reason',None)
        if worker.get('online'):
            samples = {(s.get('attempt'),s.get('pid')):s for s in worker.get('cpu_jobs',[])}
            for activity in activities:
                sample = samples.get((activity['id'],activity.get('pid')))
                if activity['source']=='计算后台' and sample:
                    activity['sample'] = sample
                    activity['updated'] = worker.get('heartbeat')
        if not worker.get('online'):
            for activity in activities:
                if activity['source'] == '计算后台':
                    activity['stage'] = '运行状态待核对'
                    alerts.append(dict(source='计算后台',id=activity['id'],name=activity.get('name'),
                                       message='队列仍有运行记录，尚未收到就绪心跳。请核对后台状态。'))
        reason = observed.get('reason') or ''
        if pending and worker.get('online') and (reason.startswith('暂停派发') or '磁盘' in reason):
            alerts.append(dict(source='计算调度', id='dispatch', message=reason))
        if worker.get('diagnostic') and (worker.get('alive') is not False or pending):
            alerts.append(dict(source='计算后台', id='worker', message=worker['diagnostic']))
        return dict(operations=activities, alerts=alerts, pending=pending, paused_pending=paused, case_alert_count=case_alert_count,
                    dispatch_wait=waiting, worker=observed, prepared=prepared)
