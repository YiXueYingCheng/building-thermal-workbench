"""Desktop client for exactly one loopback workspace."""
import json
from contextlib import closing
from datetime import date
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

from foundation import ROOT, config, owned, read_json
import output_storage
import worker_runtime
from execution_failure_view import explain_old_step_error


def result_review_progress(root, ident):
    """Read the active review's task header without opening simulation outputs."""
    if not re.fullmatch(r'review_[a-f0-9]{32}', ident):
        return {}
    try:
        header = owned(root/'verification/result-reviews'/ident/'job.json', root)
        task = read_json(header)
        index = task['index']
        if task['id'] != ident or type(index) is not int or index < 0:
            return {}
        with closing(sqlite3.connect((root/'data/execution/queue.sqlite').as_uri()+'?mode=ro',
                                     uri=True, timeout=.1)) as db:
            row = db.execute("""SELECT json_extract(b.plan, '$.cases['||j.idx||'].city')
                                FROM jobs j JOIN batches b ON j.batch=b.id
                                WHERE j.batch=? AND j.idx=?""", (task['batch'], index)).fetchone()
        if not row:
            return {}
        calendar = task.get('workflow') == 'local_calendar_sensitivity'
        stage = task.get('error') or task.get('message') or '读取复核记录'
        if task['state'] == 'queued':
            stage = '排队等待复核'
        elif calendar and task['state'] == 'running':
            stage = '核对逐日冷热量与切换日期'
        return dict(city=row[0], name='当地光学切换日历复核' if calendar else '结果复核',
                    stage=stage, batch=task['batch'], idx=index, started=task['created'],
                    updated=task.get('finished') or header.stat().st_mtime)
    except (OSError, ValueError, KeyError, sqlite3.Error):
        return {}


def calculation_progress(root, job):
    result = {}
    try:
        folder = output_storage.attempt_folder(root,job['id'])
    except (OSError,ValueError):
        return result
    try:
        day_path = owned(folder/'simulation-day.json',folder)
        if day_path.is_file():
            with day_path.open('rb') as stream:
                day = json.loads(stream.read(512))
            observed = date(2000,day['month'],day['day'])
            result.update(stage='正式计算',simulation_date=observed.strftime('%m-%d'),
                          date_source='引擎最近报告',observed_steps=day['steps'])
            return result
        with owned(folder/'warmup.jsonl',folder).open('rb') as src:
            src.seek(max(0,src.seek(0,2)-65536))
            lines = src.read(65536).split(b'\n')[:-1]
        if lines:
            last = json.loads(lines[-1])
            if 'ended' in last:
                result['stage'] = '正式计算 · 预热已结束'
            elif 'missing_slot' in last:
                result.update(stage=f'预热 · 第 {last["day"]} 天记录缺步', observed_steps=last.get('steps'))
            elif type(last.get('day')) is int:
                result.update(stage=f'预热 · 已记录第 {last["day"]} 天',warmup_day=last['day'],
                              observed_steps=last.get('steps'))
    except (OSError,ValueError,KeyError,TypeError,OverflowError):
        pass
    if not result.get('warmup_day'):
        # Frozen observers from older budgets do not report simulation dates.
        # Only inspect a few already committed rows. Monthly dates can be the
        # calendar month end even for a shorter run, so never use them here.
        try:
            path = owned(folder/'run/eplusout.sql',folder)
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=0)) as db:
                rows = db.execute("""SELECT t.Month,t.Day,t.IntervalType,t.WarmupFlag,e.EnvironmentType
                              FROM Time t LEFT JOIN EnvironmentPeriods e USING(EnvironmentPeriodIndex)
                              ORDER BY t.TimeIndex DESC LIMIT 16""").fetchall()
            for month,day,interval,warmup,environment in rows:
                if interval in (-1,0,1,2) and warmup==0 and environment==3:
                    result.update(stage='正式计算', simulation_date=date(2000,month,day).strftime('%m-%d'),
                                  date_source='结果最近写到')
                    break
        except (sqlite3.Error,OSError,ValueError,TypeError):
            pass
        if not result.get('simulation_date'):
            # Some engine builds hold the SQL writer lock during the run.
            # Only accept milestones explicitly naming this weather run.
            try:
                with owned(folder/'engine.log',folder).open('rb') as src:
                    src.seek(max(0,src.seek(0,2)-16384))
                    lines = src.read(16384).split(b'\n')[:-1]
                weather = (job.get('environment') or '').strip().casefold()
                warming = 'stage' not in result
                for raw in reversed(lines):
                    line = raw.decode('utf8',errors='replace').strip()
                    if line=='Initializing New Environment Parameters':
                        break
                    if warming and (warmup := re.fullmatch(r'Warming up \{([1-9]\d*)\}',line)):
                        day = int(warmup[1])
                        result.update(stage=f'引擎预热 · 第 {day} 天',engine_warmup_day=day)
                        break
                    match = re.fullmatch(r'(?:Starting|Continuing) Simulation at (\d{1,2})/(\d{1,2})/\d{4} for (.+)',
                                         line,re.I)
                    if match:
                        warming = False
                    if match and match[3].casefold()==weather:
                        observed = date(2000,int(match[1]),int(match[2]))
                        result.update(stage='正式计算', simulation_date=observed.strftime('%m-%d'),
                                      date_source='引擎日志最近报告')
                        break
            except (OSError,ValueError):
                pass
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Workspace:
    def __init__(self, root=ROOT, port=None):
        self.root = Path(root).resolve()
        self.port = port or config(self.root)['port']
        self.url = f'http://127.0.0.1:{self.port}'
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.checked = 0
        self.disk_issue = ''

    def page_url(self, target):
        params = dict(target)
        if params['panel'] == 'budget':
            review = params['review']
            if not re.fullmatch(r'review_[a-f0-9]{32}', review):
                raise ValueError('无法识别这份预算清单。')
            folder = owned(self.root/'data/execution/reviews'/review,self.root)
            plan = read_json(owned(folder/'plan.json',self.root))
            if plan['id'] != review:
                raise ValueError('所选预算与保存的清单编号不同。')
            with closing(sqlite3.connect((self.root/'data/execution/preparations.sqlite').as_uri()+'?mode=ro',uri=True)) as db:
                row = db.execute('SELECT checksum FROM preparations WHERE review=?',(review,)).fetchone()
            if not row:
                raise ValueError('找不到这份预算的准备记录，请从原方案核对。')
            params.update(record=plan['record_id'],revision=json.dumps(plan['revision']),sha=row[0])
            if plan.get('output_contract')=='daily_sensible_reference_v1':
                from daily_reference import record_key
                params['daily']=record_key(read_json(owned(folder/'record.json',self.root)))
        return self.url+'/?'+urlencode(params)

    def local_details(self, state):
        # These optional disk observations run in the desktop client, away from
        # the request admission lock and the worker's dispatch transaction.
        if time.monotonic()-self.checked >= 8:
            try:
                item = output_storage.entry(root=self.root)
                output_storage.inspect(item,self.root)
                self.disk_issue = ''
            except (OSError,ValueError,KeyError) as exc:
                self.disk_issue = str(exc)
            self.checked = time.monotonic()
        if self.disk_issue:
            state['alerts'].append(dict(source='结果保存位置',message=self.disk_issue+
                ' 请到计算队列核对保存位置。'))
        # A running service can predate the desktop update. Recover typed rows
        # by exact queue identity until that service next restarts.
        legacy=[a for a in state['alerts'] if a.get('source')=='算例记录' and not a.get('status')]
        if legacy:
            path=self.root/'data/execution/queue.sqlite'
            try:
                with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=.1)) as db:
                    for a in legacy:
                        batch,_,idx=a['id'].rpartition('/')
                        hit=db.execute("""SELECT j.status,json_extract(b.plan,'$.cases['||j.idx||'].city')
                               FROM jobs j JOIN batches b ON j.batch=b.id WHERE j.batch=? AND j.idx=?""",
                               (batch,idx)).fetchone()
                        if hit:a.update(status=hit[0],city=hit[1])
            except sqlite3.Error:
                pass
        for alert in state['alerts']:
            if alert.get('message')=='求解步长不符。':
                alert['message'] = explain_old_step_error(self.root,dict(alert,error=alert['message']))
        for job in state['operations']:
            if job['source']=='结果复核':
                job.update(result_review_progress(self.root, job['id']))
            if job['source']=='计算后台' and job.get('pid') and state['worker'].get('online'):
                job.update(calculation_progress(self.root,job))

    def call(self, route, *, headers=None, post=False, timeout=4):
        req = Request(self.url+route, data=b'{}' if post else None, headers=headers or {})
        try:
            with self.opener.open(req, timeout=timeout) as response:
                return json.loads(response.read(2*1024*1024))
        except HTTPError as exc:
            with exc:
                try:
                    message = json.loads(exc.read(8192))['error']
                except (ValueError, KeyError, TypeError):
                    message = f'服务返回 HTTP {exc.code}'
            raise ValueError(message) from exc

    def headers(self):
        session = read_json(self.root/'data/control-panel'/f'session-{self.port}.json')
        if Path(session['root']).resolve() != self.root:
            raise ValueError('控制记录与本工作区不符。')
        return {'X-Panel-Instance':session['instance'], 'X-Panel-Key':session['secret']}

    def snapshot(self):
        try:
            info = self.call('/api/health', timeout=2)
        except URLError as exc:
            # On Windows a closed local port can time out before TCP reports
            # refusal. An exclusive, immediately released bind distinguishes it
            # from an occupied port with an unresponsive service.
            try:
                with socket.socket() as probe:
                    probe.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                    probe.bind(('127.0.0.1',self.port))
            except OSError:
                raise ValueError('网页服务未响应，端口仍在使用。请核对服务日志。') from exc
            worker = worker_runtime.status(self.root) or {}
            return dict(phase='offline', worker=worker, root=str(self.root))
        if not isinstance(info,dict) or not info.get('root') or Path(info['root']).resolve() != self.root:
            raise ValueError(f'端口 {self.port} 正由其他服务使用。请核对配置中的工作区与端口。')
        try:
            snapshot = self.call('/api/control-panel/status', headers=self.headers())
        except FileNotFoundError as exc:
            raise ValueError('当前网页服务尚未启用控制面板。请先按原方式正常关闭旧服务。') from exc
        if Path(snapshot['root']).resolve() != self.root:
            raise ValueError('工作区身份发生变化，请重新打开面板。')
        self.local_details(snapshot)
        return snapshot

    def command(self, action, instance):
        headers = self.headers()
        if headers['X-Panel-Instance'] != instance:
            raise ValueError('平台已重新启动，请按最新状态操作。')
        return self.call('/api/control-panel/'+action, headers=headers, post=True)

    def start(self):
        state = self.snapshot()
        if state['phase'] == 'offline':
            executable = Path(sys.executable)
            if executable.name.lower() == 'pythonw.exe':
                executable = executable.with_name('python.exe')
            result = subprocess.run([str(executable),'-B','-X','utf8',str(self.root/'launch.py'),'--no-browser'],
                                    cwd=self.root, capture_output=True, encoding='utf8', errors='replace',
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if result.returncode:
                raise ValueError((result.stderr or result.stdout or '启动失败，请查看服务日志。')[-2000:])
            state = self.snapshot()
        return self._wake(state)

    def wake(self, instance):
        state = self.snapshot()
        if not instance or state.get('instance') != instance:
            raise ValueError('网页服务状态已变化，请按最新状态操作。')
        if state.get('worker',{}).get('online'):
            return state
        return self._wake(state)

    def _wake(self, state):
        if state['phase'] != 'online' or not state.get('enabled'):
            raise ValueError('当前服务未开放计算，请查看平台状态。')
        token = read_json(self.root/'data/session-token.json')['token']
        reply = self.call('/api/execution/wake',headers={'X-Workbench-Token':token},post=True,timeout=18)
        if not reply.get('ready'):
            raise ValueError(reply.get('error') or '网页已启动，计算后台尚未就绪。')
        return self.snapshot()
