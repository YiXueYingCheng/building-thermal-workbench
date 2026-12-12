from contextlib import closing, ExitStack
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import gc
import unittest
from unittest.mock import patch

from control_panel import Panel, panel_rows, queue_caption
from panel_activity import HostActivity, activity_caption, read_reserve, registered_worker
from panel_client import Workspace


def fixture(count=8):
    return dict(phase='online',instance='isolated',version='隔离验收',pending=0,worker={'alive':False},
                operations=[],prepared=[],observed='2026-12-05T10:00:00+08:00',
                shared_dispatch=dict(enabled=True,used=0,limit=3),
                alerts=[dict(source='算例记录',id='case/1',status='review',name='长沙',message='待复核步长')],
                host_activity=dict(available=.98,reserve=2,processes=[
                    dict(owner='unknown',pid=1000+i,born=9000+i,cpu=3+i/10,rss=.324+i/200,workspace='')
                    for i in range(count)]))


class ActivityTests(unittest.TestCase):
    def test_step_summary_retains_full_diagnostic_and_original_status(self):
        from execution_results import timestep_mismatch
        log='Requested number (12) cannot be used when Conduction Finite Difference algorithm is selected. Timestep is set to 20.'
        for steps in (20,24,None):
            message=timestep_mismatch(5,steps,log)
            state=dict(alerts=[dict(source='算例记录',message=message,status='failed',id='batch/0')])
            row=panel_rows(state)['alerts'][0]
            self.assertEqual(row.cells[1],'执行失败')
            self.assertEqual(row.cells[2],f'步长要求 5、实际 {60/steps:g} 分钟' if steps else message)
            self.assertIn(message,row.detail)

    def test_offline_pressure_and_unknown_are_independent_of_slots(self):
        state=fixture()
        host=state['host_activity']
        self.assertIn('同组占用 0/3 路',queue_caption(state))
        for phase in ('offline','online'):
            state['phase']=phase
            text,warn=activity_caption(host,state)
            self.assertTrue(warn)
            self.assertIn('来源未确认 8',text)
            self.assertIn('0.98 GiB',warn)
            self.assertNotIn('预留',text)
        host['available']=host['reserve']
        self.assertFalse(activity_caption(host,state)[1])
        state.update(worker=dict(online=True),pending=1,dispatch_wait=dict(reason='检测到其他 EnergyPlus 计算，等待其完成'))
        self.assertTrue(activity_caption(host,state)[1])
        state['paused_pending']=1
        self.assertFalse(activity_caption(host,state)[1])
        self.assertEqual(activity_caption({},state),('整机 EnergyPlus · 进程数未知 · 可用物理内存未知',''))
        state.pop('shared_dispatch')
        self.assertNotIn('同组占用',queue_caption(state))

    def test_native_process_identity_worker_proof_and_pid_reuse(self):
        with TemporaryDirectory() as temp, ExitStack() as patches:
            local=Path(temp)/'local'
            other=Path(temp)/'other'
            for root,pid in [(local,1),(other,2)]:
                path=root/'data/execution'
                path.mkdir(parents=True)
                (path/'worker.json').write_text(json.dumps(dict(root=str(root),pid=pid,process_created='10')),encoding='utf-8')
                (root/'config.json').write_text(json.dumps(dict(port=8777 if pid==1 else 8796)),encoding='utf-8')
            host=HostActivity(local)
            names={1:'python.exe',2:'pythonw.exe',3:'cmd.exe',4:'python.exe'}
            parents={10:1,11:2,12:3,13:4}
            births={pid:20 for pid in parents}
            ticks=[10]
            patches.enter_context(patch('panel_activity.process_list',return_value=(names,parents)))
            patches.enter_context(patch('panel_activity.process_info',return_value=dict(alive=True,created='10')))
            lookup=patches.enter_context(patch('panel_activity.worker_roots',return_value={2:other,4:other}))
            patches.enter_context(patch('panel_activity.engine_sample',side_effect=lambda pid:dict(
                pid=pid,born=births[pid],ticks=ticks[0],rss=.5)))
            patches.enter_context(patch('panel_activity.cpu_budget.system_times',side_effect=[(0,100),(0,200),(0,300)]))
            patches.enter_context(patch('panel_activity.available_memory',return_value=.98))
            first=host.sample()['processes']
            self.assertEqual([r['owner'] for r in first],['local','other','unknown','unknown'])
            self.assertEqual([r['port'] for r in first],[8777,8796,None,None])
            self.assertTrue(all(r['cpu'] is None for r in first))
            self.assertEqual(lookup.call_args.args[0],{2,4})
            del parents[12]
            births[11]=21
            ticks[0]=15
            second=host.sample()['processes']
            self.assertEqual([r['cpu'] for r in second],[5,None,5])
            self.assertEqual(lookup.call_count,1)
            births[10]=9
            self.assertEqual(host.sample()['processes'][0]['owner'],'unknown')
            self.assertFalse(registered_worker(local,1,'99'))

    def test_missing_queue_and_unreadable_process_list(self):
        with TemporaryDirectory() as folder, patch('panel_activity.process_list',side_effect=OSError), patch(
                'panel_activity.available_memory',return_value=4.75):
            root=Path(folder)
            self.assertEqual(HostActivity(root).sample(),dict(processes=None,available=4.75,reserve=None))
            self.assertFalse(list(root.rglob('*')))
            path=root/'data/execution'
            path.mkdir(parents=True)
            with closing(sqlite3.connect(path/'queue.sqlite')) as db, db:
                db.execute('CREATE TABLE settings(key,value)')
                db.execute('INSERT INTO settings VALUES (?,?)',('resources',json.dumps(dict(profile='custom',reserve_gib=1.5))))
            self.assertEqual(read_reserve(root),1.5)


class PanelViewTests(unittest.TestCase):
    def setUp(self):
        # Tk objects must be finalized on the UI thread after window cleanup.
        self.addCleanup(gc.collect)

    def test_worker_poll_caches_disconnects_and_recovers_through_tk(self):
        ready=dict(fixture(0),alerts=[],enabled=True,prepared=[dict(id='one',total=1)])
        recovered=dict(ready,prepared=[],observed='2026-12-05T10:01:00+08:00',pending=1,
                       worker=dict(online=True),dispatch_wait=dict(reason='系统可提交内存不足',
                       required_commit_gib=4,available_commit_gib=3.6))
        snapshots=[OSError('首次读取失败'),ready,OSError('连接中断'),recovered,dict(ready,observed='2026-12-05T10:02:00+08:00')]
        samples=[OSError('采样失败'),dict(available=1.89,reserve=2,processes=[]),OSError('采样失败'),
                 dict(available=4,reserve=2,processes=[]),dict(available=5,reserve=2,processes=[])]
        with TemporaryDirectory() as folder:
            ws=Workspace(folder,port=8777)
            with patch.object(ws,'snapshot',side_effect=snapshots) as reads, patch.object(HostActivity,'sample',side_effect=samples):
                win=tk.Tk()
                panel=Panel(win,ws)
                def wait_for_read(number):
                    deadline=time.monotonic()+6
                    while time.monotonic()<deadline:
                        win.update()
                        if reads.call_count==number and not panel.busy:return
                        time.sleep(.01)
                    self.fail(f'未收到第 {number} 次状态')
                try:
                    panel.show_tab('tasks')
                    wait_for_read(1)
                    self.assertIsNone(panel.counts['tasks'])
                    self.assertEqual(panel.memory_reading.cget('text'),'未知')
                    wait_for_read(2)
                    self.assertEqual(panel.counts['tasks'],0)
                    self.assertTrue(panel.budget_shortcut.winfo_ismapped())
                    self.assertTrue(panel.resource_warning.winfo_ismapped())
                    wait_for_read(3)
                    self.assertEqual(panel.tabs.tab(0,'text'),'上次进行中（0）')
                    self.assertIn('10:00:00',panel.empty_labels['tasks'].cget('text'))
                    self.assertFalse(panel.budget_shortcut.winfo_ismapped())
                    self.assertFalse(panel.resource_warning.winfo_ismapped())
                    self.assertIsNone(panel.counts['host'])
                    wait_for_read(4)
                    self.assertEqual(panel.tabs.tab(0,'text'),'进行中（0）')
                    self.assertEqual(panel.last['observed'],recovered['observed'])
                    self.assertFalse(panel.budget_shortcut.winfo_ismapped())
                    self.assertIn('系统可提交内存尚差约 0.40 GiB',panel.queue_line.cget('text'))
                    self.assertTrue(panel.resource_warning.winfo_ismapped())
                    wait_for_read(5)
                    self.assertTrue(panel.budget_shortcut.winfo_ismapped())
                    self.assertFalse(panel.resource_warning.winfo_ismapped())
                    self.assertEqual(panel.selected()[0],'tasks')
                finally:
                    panel.close()

    def test_stationary_counts_and_width_do_not_redraw_or_remeasure_tabs(self):
        with TemporaryDirectory() as folder:
            win,panel=self.make_panel(folder,'alerts')
            panel.state=fixture(0)
            panel.draw('')
            win.update()
            panel.layout()
            with patch.object(panel.tabs,'tab',wraps=panel.tabs.tab) as tab, \
                    patch.object(panel.tab_font,'measure',wraps=panel.tab_font.measure) as measure:
                panel.state['host_activity']['available']=2.45
                panel.draw('')
                for width in (700,720,740):
                    panel.fit_navigation(width)
                self.assertFalse(any('text' in call.kwargs for call in tab.call_args_list))
                measure.assert_not_called()
                self.assertEqual(panel.memory_reading.cget('text'),'2.45 GiB')
                panel.state['alerts']=[]
                panel.draw('')
                self.assertIn('需要处理（0）',panel.tabs.tab(2,'text'))
                self.assertEqual(panel.selected()[0],'alerts')

    def test_resize_burst_schedules_one_reflow_and_uses_final_size(self):
        with TemporaryDirectory() as folder:
            win,panel=self.make_panel(folder,'alerts')
            panel.state=fixture(0)
            panel.draw('')
            win.update()
            panel.layout()
            with patch.object(win,'after',wraps=win.after) as after:
                for _ in range(30):
                    panel.schedule_layout(None)
                after.assert_called_once()
            win.geometry(f'{round(450*panel.dpi/96)}x{round(550*panel.dpi/96)}')
            win.update()
            panel.layout()
            win.update()
            self.assertEqual(panel.page.winfo_width(),win.winfo_width())
            self.assertEqual(panel.page.winfo_height()+panel.page.winfo_y(),win.winfo_height())
            self.assertTrue(panel.view_picker.winfo_ismapped())
            self.assertEqual(panel.selected()[0],'alerts')

    def test_loading_failure_cached_zero_and_reconnection(self):
        with TemporaryDirectory() as folder:
            win,panel=self.make_panel(folder,'tasks')
            panel.show_tab('tasks')
            tab=lambda key:panel.tabs.tab(panel.view_keys.index(key),'text')
            task_hint=panel.empty_labels['tasks']
            self.assertIn('—',tab('tasks'))
            self.assertIn('正在读取',task_hint.cget('text'))
            for state in ({},dict(phase='offline')):
                panel.state=state
                panel.draw('无法读取')
                self.assertIn('未知',tab('tasks'))
                self.assertIn('未知',tab('budgets'))
                self.assertIn('进行中（未知）',panel.detail)
                self.assertNotIn('当前没有',task_hint.cget('text'))
            online=fixture(0)
            online['alerts']=[]
            panel.state=online
            panel.draw('')
            self.assertEqual(tab('tasks'),'进行中（0）')
            self.assertEqual(task_hint.cget('text'),'当前没有进行中的操作。')
            panel.last=dict(online)
            panel.state=dict(phase='offline')
            panel.draw('')
            self.assertEqual(tab('tasks'),'上次进行中（0）')
            self.assertIn('10:00:00',task_hint.cget('text'))
            self.assertNotIn('当前没有',panel.detail)
            self.assertIn('10:00:00',panel.queue_line.cget('text'))
            panel.last['prepared']=[dict(id='cached',name='旧预算')]
            panel.draw('')
            self.assertEqual(tab('budgets'),'上次待确认预算（1）')
            self.assertFalse(panel.budget_shortcut.winfo_manager())
            panel.state=dict(online,prepared=[dict(id=str(i),name='长沙') for i in range(3)])
            panel.draw('')
            win.update()
            self.assertEqual(tab('budgets'),'待确认预算（3）')
            self.assertIn('3 份预算',task_hint.cget('text'))
            self.assertEqual(panel.selected()[0],'tasks')
            self.assertTrue(panel.budget_shortcut.winfo_ismapped())
            with patch.object(panel,'begin') as operation:
                panel.budget_shortcut.invoke()
                self.assertEqual(panel.selected()[0],'budgets')
                operation.assert_not_called()
            panel.show_tab('tasks')
            panel.state=online
            panel.draw('')
            self.assertFalse(panel.budget_shortcut.winfo_manager())
            self.assertFalse(panel.detail_box.winfo_ismapped())
            panel.state=dict(online)
            del panel.state['prepared']
            panel.draw('')
            self.assertEqual(tab('budgets'),'待确认预算（未知）')
            self.assertEqual(tab('tasks'),'进行中（0）')
            panel.state['prepared']=None
            panel.draw('')
            self.assertEqual(tab('budgets'),'待确认预算（未知）')

    def test_warning_uses_real_dispatch_reason_and_does_not_gate_worker_start(self):
        from control_panel import compute_status
        with TemporaryDirectory() as folder:
            win,panel=self.make_panel(folder,'tasks')
            panel.state=dict(fixture(0),enabled=True)
            panel.draw('')
            win.update()
            self.assertTrue(panel.resource_warning.winfo_ismapped())
            self.assertIn('低于本端预留',panel.resource_warning.cget('text'))
            self.assertNotIn('等待派发',panel.resource_warning.cget('text'))
            self.assertIn('wake',panel.actions)
            panel.state.update(worker=dict(online=True),pending=1,dispatch_wait=dict(
                reason='等待系统可提交内存',required_commit_gib=4,available_commit_gib=3.6))
            panel.state['host_activity']['available']=3
            panel.draw('')
            self.assertIn('等待派发',panel.resource_warning.cget('text'))
            self.assertIn('系统可提交内存尚差约 0.40 GiB',panel.queue_line.cget('text'))
            panel.state['dispatch_wait']=None
            panel.draw('')
            self.assertFalse(panel.resource_warning.winfo_manager())
            self.assertEqual(compute_status(dict(phase='online',worker=dict(alive=False,stale=True))),
                             ('计算后台未运行','idle'))
            self.assertEqual(compute_status(dict(phase='online',worker=dict(alive=True,stale=True))),
                             ('计算后台心跳过期','error'))

    def test_headers_fit_measured_font_and_scrollbar_tracks_overflow(self):
        from tkinter import ttk
        with TemporaryDirectory() as folder:
            win,panel=self.make_panel(folder,'tasks')
            panel.state=dict(fixture(0),operations=[dict(id='job',name='很长的项目名称'*30,source='核验')])
            panel.show_tab('tasks')
            panel.draw('')
            table=panel.tables['tasks']
            scrollbar=next(w for w in table.master.winfo_children() if isinstance(w,ttk.Scrollbar)
                           and str(w.cget('orient'))=='horizontal')
            for dpi in (96,120,144):
                with patch('control_panel.monitor',return_value=(dpi,(0,0,3000,2000))):
                    panel.dpi=dpi
                    panel.update_scale()
                    for width in (450,900):
                        win.geometry(f'{round(width*dpi/96)}x{round(620*dpi/96)}')
                        win.update()
                        for column,title,_ in panel.columns['tasks']:
                            self.assertGreaterEqual(table.column(column,'width'),panel.heading_font.measure(title)+round(20*dpi/96))
                        self.assertEqual(bool(scrollbar.winfo_ismapped()),table.xview()!=(0.,1.))
                    self.assertFalse(scrollbar.winfo_ismapped())
                    table.column('#0',minwidth=win.winfo_width(),width=win.winfo_width())
                    win.update()
                    self.assertTrue(scrollbar.winfo_ismapped())

    def test_close_and_reopen_preserves_process_tab_selection_and_offset(self):
        with TemporaryDirectory() as folder, patch.object(Panel,'poll'):
            workspace=Workspace(root=folder,port=8777)
            window=tk.Tk()
            first=Panel(window,workspace)
            first.state=fixture(70)
            first.draw('')
            first.show_tab('host')
            window.update()
            table=first.tables['host']
            table.selection_set('1040/9040')
            table.yview_moveto(.5)
            window.update()
            offset=table.yview()[0]
            first.close()
            window=tk.Tk()
            try:
                second=Panel(window,workspace)
                second.state=fixture(70)
                second.draw('')
                window.update()
                self.assertEqual(second.selected()[0],'host')
                self.assertEqual(second.tables['host'].selection(),('1040/9040',))
                self.assertLess(abs(second.tables['host'].yview()[0]-offset),.04)
            finally:
                window.destroy()

    def test_narrow_navigation_keeps_all_pages_and_recovers_the_selected_page(self):
        with TemporaryDirectory() as folder:
            window,panel=self.make_panel(folder,'tasks')
            state=fixture(0)
            panel.state=state
            panel.draw('')
            window.geometry(f'{round(450*panel.dpi/96)}x{round(600*panel.dpi/96)}')
            window.update()
            panel.layout()
            window.update()
            self.assertTrue(panel.view_picker.winfo_ismapped())
            self.assertEqual(len(panel.view_picker['values']),len(panel.view_keys))
            panel.view_picker.current(panel.view_keys.index('host'))
            panel.view_picker.event_generate('<<ComboboxSelected>>')
            window.update()
            self.assertEqual(panel.selected()[0],'host')
            self.assertEqual(panel.memory_reading.cget('text'),'0.98 GiB')
            state['host_activity']['available']=None
            panel.draw('')
            self.assertEqual(panel.memory_reading.cget('text'),'未知')
            window.geometry(f'{round(900*panel.dpi/96)}x{round(600*panel.dpi/96)}')
            window.update()
            panel.layout()
            window.update()
            self.assertFalse(panel.view_picker.winfo_ismapped())
            self.assertEqual(panel.selected()[0],'host')

    def make_panel(self, folder, tab):
        window=tk.Tk()
        ws=Workspace(root=folder,port=8777)
        prefs=ws.root/'data/control-panel/desktop.json'
        prefs.parent.mkdir(parents=True,exist_ok=True)
        prefs.write_text(json.dumps(dict(root=str(ws.root),tab=tab)),encoding='utf-8')
        self.addCleanup(window.destroy)
        with patch.object(Panel,'poll'),patch.object(Panel,'receive_link'):
            panel=Panel(window,ws)
        return window,panel

    def test_empty_remembered_tab_falls_back_once_manual_view_sticks(self):
        with TemporaryDirectory() as folder:
            window,panel=self.make_panel(folder,'budgets')
            panel.state=fixture()
            panel.draw('')
            window.update()
            self.assertEqual(panel.selected()[0],'alerts')
            self.assertIn('⚠',panel.tabs.tab(2,'text'))
            panel.show_tab('budgets')
            panel.draw('')
            self.assertEqual(panel.selected()[0],'budgets')
            self.assertEqual(str(panel.status_line.cget('foreground')),'#666666')

    def test_runtime_path_and_process_scroll_survive_refresh(self):
        with TemporaryDirectory() as folder:
            window,panel=self.make_panel(folder,'runtime')
            panel.state=fixture(70)
            panel.draw('')
            window.update()
            self.assertEqual(panel.selected()[0],'runtime')
            self.assertFalse(panel.detail_box.winfo_ismapped())
            self.assertEqual(panel.runtime.cget('wrap'),'none')
            self.assertIn('网页服务  在线',panel.runtime.get('1.0','end'))
            self.assertIn('计算后台  未运行',panel.runtime.get('1.0','end'))
            panel.host_button.invoke()
            window.update()
            table=panel.tables['host']
            table.selection_set('1035/9035')
            table.yview_moveto(.45)
            window.update()
            before=table.yview()[0]
            panel.state['host_activity']['processes'].pop(0)
            panel.draw('')
            window.update()
            self.assertEqual(table.selection(),('1035/9035',))
            self.assertLess(abs(before-table.yview()[0]),.04)
            panel.state['host_activity']['processes'].pop(34)
            panel.draw('')
            window.update()
            self.assertEqual(table.selection(),('1036/9036',))
            self.assertEqual(panel.selected()[0],'host')
            processes=panel.state['host_activity']['processes']
            panel.state['host_activity']['processes']=None
            panel.draw('')
            window.update()
            self.assertIn('未知',panel.tabs.tab(panel.view_keys.index('host'),'text'))
            self.assertFalse(table.get_children())
            panel.state['host_activity']['processes']=processes
            panel.draw('')
            window.update()
            self.assertEqual(table.selection(),('1036/9036',))
            self.assertLess(abs(before-table.yview()[0]),.05)

if __name__=='__main__':
    unittest.main()
