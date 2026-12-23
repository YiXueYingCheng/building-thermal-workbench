import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from foundation import ROOT, now, read_json, write_json
from panel_client import Workspace
from server import make_server


class ControlPanelTests(unittest.TestCase):
    def test_request_origin_and_acknowledgement_follow_the_exact_occurrence(self):
        from control_panel import panel_rows
        from foundation import digest
        w=self.create()
        panel=self.srv.panel
        route='/api/comparison-map-preview'
        fields=dict(id='comparison_abc')
        key=digest([route,fields])
        origin=dict(fields,subject='一月对照')
        panel.notice(key,'预览失败',route,http_status=500,origin=origin)
        rows=panel_rows(w.snapshot())
        row=rows['requests'][0]
        self.assertEqual(row.target,dict(panel='compare',comparison=fields['id']))
        self.assertIn('一月对照',row.detail)
        self.assertEqual(rows['alerts'][0].target,row.target)
        ack='notice-read/'+'/'.join(row.acknowledgement)
        with self.assertRaises(HTTPError) as denied:
            urlopen(Request(w.url+'/api/control-panel/'+ack,data=b'{}'))
        self.assertEqual(denied.exception.code,403)
        self.assertTrue(w.command(ack,panel.instance)['seen'])
        self.assertTrue(read_json(panel.notice_path)[key]['seen'])
        after=panel_rows(w.snapshot())
        self.assertFalse(after['alerts'])
        self.assertIsNone(after['requests'][0].acknowledgement)
        panel.notice(key,'再次失败',route,http_status=500,origin=origin)
        with self.assertRaisesRegex(ValueError,'已更新'):w.command(ack,panel.instance)
        self.assertEqual(len(panel_rows(w.snapshot())['alerts']),1)

    def test_response_write_disconnect_does_not_record_a_service_failure(self):
        from unittest.mock import Mock
        w=self.create()
        panel=self.srv.panel
        handler=object.__new__(self.srv.RequestHandlerClass)
        handler.path='/api/capabilities'
        handler.panel_issue_key='a'*64
        handler.panel_trace='b'*32
        handler.panel_origin=dict(id='a',revision=1)
        handler.send_headers=Mock()
        handler.wfile=Mock()
        handler.wfile.write.side_effect=ConnectionAbortedError()
        handler.send(200,{'supported':True})
        self.assertTrue(handler.close_connection)
        self.assertFalse(panel.notices)
        handler.send(500,dict(error='真实错误',error_code='server_error'))
        self.assertEqual(panel.notices['a'*64]['message'],'真实错误')

    def test_paused_queue_and_prepared_budgets_have_distinct_actions(self):
        from control_panel import compute_status,panel_rows
        state=dict(worker={'online':True},pending=11,paused_pending=11,
                   prepared=[dict(id='selected',name='北京',total=33,updated=0)],
                   alerts=[dict(source='网页',message="缺少有效参数：'id'"),
                           dict(source='算例记录',id='a/0',city='拉萨',record='五层建筑',status='review',message='有待复核的警告')])
        self.assertEqual(compute_status(state),('队列已暂停','wait'))
        rows=panel_rows(state)
        self.assertFalse(rows['tasks'])
        self.assertEqual(rows['budgets'][0].cells[1],33)
        self.assertEqual(rows['budgets'][0].target,dict(panel='budget',review='selected'))
        self.assertEqual(rows['alerts'][0].target,dict(panel='case',batch='a',index='0'))
        self.assertEqual(rows['alerts'][0].cells,('拉萨  ·  五层建筑','待复核','有待复核的警告'))
        self.assertEqual(len(rows['requests']),1)
        self.assertIn('缺少参数 id',rows['requests'][0].detail)
        state['alerts']=[dict(source='网页',http_status=500,message='服务无法处理')]
        self.assertEqual(len(panel_rows(state)['alerts']),1)

    def test_panel_bounds_after_changing_monitors(self):
        from panel_display import window_size
        self.assertEqual(window_size(144,(0,0,2560,1400),'900x630+1+1',96)[1],(1350,945))
        for dpi, width, height in [(96,800,600),(120,1024,728),(144,1280,680),(192,1920,1040)]:
            minimum,size=window_size(dpi,(-width,0,0,height),'2400x1600+10+10',144)
            self.assertTrue(0 < minimum[0] <= size[0] < width)
            self.assertTrue(0 < minimum[1] <= size[1] < height)

    def test_wake_never_starts_an_offline_or_replaced_platform(self):
        w=Workspace(port=8777)
        for state in ({'phase':'offline'},{'phase':'online','instance':'next','enabled':True}):
            with patch.object(w,'snapshot',return_value=state),patch.object(w,'_wake') as wake:
                with self.assertRaises(ValueError):
                    w.wake('previous')
                wake.assert_not_called()

    def test_running_case_identity_progress_and_metrics(self):
        from control_panel import case_fields
        w = self.create()
        q = self.srv.panel.queue
        attempt = 'attempt_'+'a'*32
        case = dict(mode='controlled',city='长沙',period=[7,19,7,21],step_minutes=2)
        plan = dict(cases=[case],record_name='C18',revision=2)
        with q.db() as db:
            db.execute('INSERT INTO batches VALUES (?,?,?,?,?,?)',('batch','review',json.dumps(plan),'hash','run',now()))
            db.execute("""INSERT INTO jobs(batch,idx,status,identity,attempt,pid,updated)
                          VALUES ('batch',0,'running','i',?,123,?)""",(attempt,now()))
        folder=w.root/'runs'/attempt[8:]
        folder.mkdir(parents=True)
        (folder/'warmup.jsonl').write_text('{"day":2,"steps":30}\n{"day":3',encoding='utf8')
        sample=dict(attempt=attempt,pid=123,percent=4.5,working_gib=.33,elapsed_seconds=40)
        worker=dict(online=True,alive=True,heartbeat=now(),cpu_jobs=[sample])
        with patch('panel_status.worker_runtime.status',return_value=worker):
            row=w.snapshot()['operations'][0]
            self.assertEqual(row['period'],case['period'])
            self.assertEqual(row['warmup_day'],2)
            self.assertNotIn('simulation_date',row)
            self.assertEqual(row['sample']['percent'],4.5)
            (folder/'simulation-day.json').write_text('{"day":20,"month":7,"steps":30}',encoding='ascii')
            row=w.snapshot()['operations'][0]
            self.assertEqual(row['simulation_date'],'07-20')
            fields=dict(case_fields(row))
            self.assertEqual(fields['求解步长'],'方案 2 分钟 · 引擎实测 2 分钟')
            self.assertEqual(fields['已用时长'],'0:00:40')
            worker['cpu_jobs']=[dict(sample,attempt='attempt_other')]
            self.assertNotIn('sample',w.snapshot()['operations'][0])
            worker['online']=False
            row=w.snapshot()['operations'][0]
            self.assertNotIn('simulation_date',row)
            self.assertEqual(row['stage'],'运行状态待核对')

    def test_step_diagnostic_uses_this_attempt_and_frozen_observer(self):
        import sqlite3
        from execution_failure_view import explain_old_step_error
        from execution_inputs import stage_observer
        from foundation import sha
        w=self.create()
        attempt='attempt_'+'c'*32
        out=w.root/'runs'/attempt[8:]/'run'
        out.mkdir(parents=True)
        db=sqlite3.connect(out/'eplusout.sql')
        with db:
            db.execute('CREATE TABLE Simulations (NumTimestepsPerHour INTEGER)')
            db.execute('INSERT INTO Simulations VALUES (20)')
        db.close()
        job=dict(error='求解步长不符。',step_minutes=5,attempt=attempt)
        message=explain_old_step_error(w.root,job)
        self.assertIn('方案要求 5 分钟',message)
        self.assertIn('实际使用 3 分钟',message)
        self.assertEqual(explain_old_step_error(w.root,dict(job,attempt='invalid')),job['error'])
        frozen=w.root/'frozen';frozen.mkdir()
        script=frozen/'wb_warmup.py';script.write_bytes(b'# verified older observer')
        codes={str(ROOT/script.name):sha(script)}
        stage_observer(out,codes,frozen_folder=frozen)
        self.assertEqual(sha(out/script.name),sha(script))
        script.write_bytes(b'# changed')
        with self.assertRaisesRegex(ValueError,'冻结版本'):
            stage_observer(out,codes,frozen_folder=frozen)

    def test_old_budget_progress_uses_weather_data_and_ignores_month_end(self):
        import sqlite3
        from contextlib import closing
        from panel_client import calculation_progress
        w = self.create()
        job = {'id':'attempt_'+'d'*32}
        run = w.root/'runs'/job['id'][8:]/'run'
        run.mkdir(parents=True)
        with closing(sqlite3.connect(run/'eplusout.sql')) as db:
            db.execute('CREATE TABLE EnvironmentPeriods (EnvironmentPeriodIndex INTEGER PRIMARY KEY, EnvironmentType INTEGER)')
            db.execute('CREATE TABLE Time (TimeIndex INTEGER PRIMARY KEY,Month,Day,IntervalType,WarmupFlag,EnvironmentPeriodIndex)')
            db.execute('INSERT INTO EnvironmentPeriods VALUES (1,3),(2,1)')
            db.execute('INSERT INTO Time VALUES (1,7,19,0,1,1),(2,1,22,0,0,2)')
            db.commit()
            self.assertNotIn('simulation_date',calculation_progress(w.root,job))
            db.execute('INSERT INTO Time VALUES (3,7,21,-1,0,1),(4,7,31,3,0,1),(5,NULL,NULL,4,0,1)')
            db.commit()
            progress=calculation_progress(w.root,job)
            self.assertEqual((progress['simulation_date'],progress['date_source']),('07-21','结果最近写到'))
            db.execute('BEGIN EXCLUSIVE')
            self.assertNotIn('simulation_date',calculation_progress(w.root,job))
            (run.parent/'engine.log').write_bytes(b'Starting Simulation at 07/19/2007 for Summer Run\r\n'
                b'Continuing Simulation at 07/20/2007 for Other Environment\r\n'
                b'Updating Shadowing Calculations, Start Date=07/21/2007\r\n'
                b'Continuing Simulation at 07/21/2007 for Summer Run')
            progress=calculation_progress(w.root,dict(job,environment='summer run'))
            self.assertEqual((progress['simulation_date'],progress['date_source']),('07-19','引擎日志最近报告'))

    def test_engine_warmup_days_when_room_observations_are_missing(self):
        from control_panel import case_fields
        from panel_client import calculation_progress
        w=self.create()
        job=dict(id='attempt_'+'f'*32,environment='Summer')
        folder=w.root/'runs'/job['id'][8:]
        folder.mkdir(parents=True)
        log=folder/'engine.log'
        log.write_bytes(b'Warming up {23}\nWarming up {24}\nWarming up {25')
        progress=calculation_progress(w.root,job)
        self.assertEqual(progress['engine_warmup_day'],24)
        self.assertIn('预热第 24 天',dict(case_fields(progress))['模拟日期'])
        log.write_bytes(b'Warming up {25}\nInitializing New Environment Parameters\n')
        self.assertNotIn('engine_warmup_day',calculation_progress(w.root,job))
        log.write_bytes(b'Warming up {25}\nStarting Simulation at 07/19/2007 for OTHER\n')
        self.assertNotIn('engine_warmup_day',calculation_progress(w.root,job))
        log.write_bytes(b'Warming up {25}\n')
        (folder/'warmup.jsonl').write_bytes(b'{"ended":1}\n')
        self.assertNotIn('engine_warmup_day',calculation_progress(w.root,job))

    def create(self, name='primary'):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)/name
        root.mkdir()
        cfg = read_json(ROOT/'config.example.json')
        write_json(root/'config.json',cfg,root)
        (root/'VERSION').write_text('test',encoding='utf8')
        service = make_server(root,port=0,start_workers=True)
        thread = threading.Thread(target=service.serve_forever,daemon=True)
        thread.start()
        def close():
            service.shutdown()
            service.disk_observer.stop()
            service.server_close()
            thread.join(5)
        self.addCleanup(close)
        self.srv, self.thread = service, thread
        return Workspace(root,service.server_port)

    def test_two_panels_read_one_limit_and_detect_stale_edits(self):
        from control_panel import queue_caption
        first = self.create('first')
        second = self.create('second')
        self.assertFalse(first.snapshot()['shared_dispatch']['enabled'])
        for workspace in (first, second):
            cfg = read_json(workspace.root/'config.json')
            cfg['shared_dispatch_directory'] = str(first.root.parent/'shared')
            write_json(workspace.root/'config.json',cfg,workspace.root)
        def update(workspace, value, expected):
            token = read_json(workspace.root/'data/session-token.json')['token']
            request = Request(workspace.url+'/api/execution/shared-limit',
                data=json.dumps(dict(limit=value,expected=expected)).encode(),
                headers={'X-Workbench-Token':token,'Content-Type':'application/json','Origin':workspace.url})
            with urlopen(request) as response:
                return json.load(response)
        self.assertEqual(update(first,2,1),dict(enabled=True,used=0,limit=2))
        self.assertIn('同组占用 0/2',queue_caption(second.snapshot()))
        with self.assertRaises(HTTPError):
            update(second,3,1)
        self.assertEqual(first.snapshot()['shared_dispatch']['limit'],2)
        self.assertEqual(update(second,1,2)['limit'],1)
        with patch('shared_dispatch.set_limit',side_effect=OSError('directory offline')):
            with self.assertRaises(HTTPError) as unavailable:
                update(first,2,1)
            self.assertEqual(unavailable.exception.code,503)
            self.assertTrue(json.load(unavailable.exception)['retryable'])

    def test_generation_close_reopen_cancel_and_atomic_queue_claim(self):
        w = self.create()
        service = self.srv
        panel = service.panel
        obs = panel.observations
        manager = obs.preparations[0][0]
        q = panel.queue
        plan = dict(case_count=1,cases=[dict(index=0,identity='test',mode='controlled',city='北京')],record_name='北京 W00')
        with q.db() as db:
            db.execute('INSERT INTO batches VALUES (?,?,?,?,?,?)',('b','r',json.dumps(plan),'h','run',now()))
            db.execute("INSERT INTO jobs(batch,idx,status,identity,updated) VALUES ('b',0,'pending','test',?)",(now(),))
        job = dict(id='job_test',kind='generate',record_name='北京 W00',record_id='d',revision=1,
                   state='running',started_epoch=time.time(),created=now())
        with manager.lock:
            manager.jobs[job['id']] = job
            manager.update(job,phase='generate',stage='生成与核对单地点模型',city='北京',completed=18,total=33)
        instance = w.snapshot()['instance']
        with panel.request('/api/results/export'):
            w.command('stop',instance)
            self.assertIsNone(q.claim())
            self.assertEqual(w.snapshot()['phase'],'waiting')
            # A second client joins the existing server-side operation.
            other = Workspace(w.root,w.port).snapshot()
            self.assertEqual(other['operations'][0]['completed'],18)
            self.assertEqual(other['pending'],1)
            self.assertIn('导出文件',[r.get('name') for r in other['operations']])
            with self.assertRaises(HTTPError) as denied:
                urlopen(w.url+'/api/bootstrap')
            self.assertEqual(denied.exception.code,409)
            self.assertEqual(w.command('cancel',instance)['phase'],'online')
            self.assertIsNotNone(q.next_pending())
        w.command('stop',instance)
        time.sleep(.65)
        self.assertTrue(self.thread.is_alive())
        self.assertEqual(w.snapshot()['phase'],'waiting')
        manager.update(job,state='ready',completed=33)
        self.thread.join(4)
        self.assertFalse(self.thread.is_alive())
        with q.db() as db:
            self.assertEqual(db.execute("SELECT status FROM jobs").fetchone()[0],'pending')

    def test_foreign_service_stale_session_and_browser_origin(self):
        a = self.create()
        b = self.create('secondary')
        self.assertEqual(b.snapshot()['phase'],'online')
        with self.assertRaisesRegex(ValueError,'其他服务'):
            Workspace(a.root,b.port).snapshot()
        with self.assertRaisesRegex(ValueError,'重新启动'):
            a.command('stop','stale')
        req = Request(a.url+'/api/control-panel/stop',data=b'{}',
                      headers={**a.headers(),'Origin':'http://localhost:'+str(a.port)})
        with self.assertRaises(HTTPError) as denied:
            urlopen(req)
        self.assertEqual(denied.exception.code,403)
        a.command('stop',a.snapshot()['instance'])
        time.sleep(1)
        self.assertEqual(b.snapshot()['phase'],'online')

    def test_alerts_reopen_deduplicate_resolve_and_resource_diagnostics(self):
        w = self.create()
        def event(state):
            token = read_json(w.root/'data/session-token.json')['token']
            data = dict(task_id='agent-task',name='长沙模型生成',state=state,message='输入文件无法读取')
            req = Request(w.url+'/api/agent-notices',data=json.dumps(data).encode(),
                          headers={'X-Workbench-Token':token})
            with urlopen(req) as response:
                self.assertEqual(response.status,200)
        event('error')
        event('error')
        self.assertEqual(len([r for r in Workspace(w.root,w.port).snapshot()['alerts'] if r['source']=='Agent']),1)
        self.assertIn('agent/agent-task',read_json(self.srv.panel.notice_path))
        event('resolved')
        self.assertFalse(w.snapshot()['alerts'])
        reason = '等待内存：需要 2.35 GiB，当前可用 1.86 GiB'
        heartbeat = dict(online=True,alive=True,reason=reason,heartbeat=now(),cooperative_stop=True)
        with patch('panel_status.worker_runtime.status',return_value=heartbeat):
            self.assertEqual(w.snapshot()['worker']['reason'],reason)
        w.checked = 0
        with patch('panel_client.output_storage.inspect',side_effect=ValueError('结果磁盘断开')):
            self.assertIn('结果磁盘断开',w.snapshot()['alerts'][0]['message'])
        w.checked = 0
        self.assertFalse(w.snapshot()['alerts'])

    def test_dispatch_wait_matches_live_queue_and_does_not_modify_it(self):
        from control_panel import queue_caption
        w = self.create()
        queue = self.srv.panel.queue
        plan = dict(record_name='长沙三日',cases=[dict(city='长沙'),dict(city='北京')])
        with queue.db() as db:
            db.execute('INSERT INTO batches VALUES (?,?,?,?,?,?)',('b','r',json.dumps(plan),'h','pause',now()))
            for idx, manual in enumerate(('normal',None)):
                db.execute("""INSERT INTO jobs(batch,idx,status,identity,manual_start,updated)
                              VALUES ('b',?,'pending',?,?,?)""",(idx,str(idx),manual,now()))
        budget=dict(batch='b',index=0,allowed=False,exclusive=False,reason='检测到其他 EnergyPlus 计算，等待其完成',
                    required_available_gib=2.75,available_gib=2.35,required_commit_gib=2.75,available_commit_gib=5)
        worker=dict(online=True,alive=True,heartbeat=now(),budget=budget,reason=budget['reason'])
        with patch('panel_status.worker_runtime.status',return_value=worker):
            view=w.snapshot()
            self.assertEqual((view['pending'],view['paused_pending']),(2,1))
            self.assertEqual(view['operations'],[])
            caption=queue_caption(view)
            for part in ('1 项随批次暂停','长沙','其他 EnergyPlus','0.40 GiB'):
                self.assertIn(part,caption)
            self.assertNotIn('可提交内存尚差',caption)
            self.assertEqual(queue_caption(Workspace(w.root,w.port).snapshot()),caption)
            worker['online']=False
            self.assertIsNone(w.snapshot()['dispatch_wait'])
            self.assertNotIn('0.40 GiB',queue_caption(w.snapshot()))
            worker['online']=True
            with queue.db() as db:
                db.execute("UPDATE jobs SET manual_start='exclusive' WHERE idx=0")
            view=w.snapshot()
            self.assertIsNone(view['dispatch_wait'])
            self.assertNotIn('等待计算后台就绪',queue_caption(view))
            budget.update(exclusive=True,reason='等待当前算例结束后独占运行')
            caption=queue_caption(w.snapshot())
            self.assertIn('独占运行',caption)
            self.assertNotIn('0.40 GiB',caption)
            with queue.db() as db:
                db.execute("UPDATE jobs SET manual_start=NULL")
            view=w.snapshot()
            self.assertEqual(view['paused_pending'],2)
            self.assertIsNone(view['dispatch_wait'])
            self.assertNotIn('其他 EnergyPlus',queue_caption(view))
            self.assertNotIn('等待派发',queue_caption(view))
            self.assertIsNone(view['worker'].get('reason'))
            with queue.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE status='pending'").fetchone()[0],2)
                self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0],0)

    def test_unknown_worker_blocks_shutdown_and_wait_is_reversible(self):
        w = self.create()
        state = dict(alive=None,online=False,diagnostic='无法核实计算后台身份')
        with patch('panel_status.worker_runtime.status',return_value=state):
            instance = w.snapshot()['instance']
            w.command('stop',instance)
            time.sleep(.65)
            result = w.snapshot()
            self.assertEqual(result['phase'],'waiting')
            self.assertTrue(result['alerts'])
            self.assertEqual(w.command('cancel',instance)['phase'],'online')


if __name__=='__main__':
    unittest.main()
