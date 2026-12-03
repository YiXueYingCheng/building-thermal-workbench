from contextlib import closing, ExitStack
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import patch

from control_panel import Panel, queue_caption
from panel_activity import HostActivity, activity_caption, read_reserve, registered_worker
from panel_client import Workspace


def fixture(count=8):
    return dict(phase='online',instance='isolated',version='隔离验收',pending=0,worker={'alive':False},
                shared_dispatch=dict(enabled=True,used=0,limit=3),
                alerts=[dict(source='算例记录',id='case/1',status='review',name='长沙',message='待复核步长')],
                host_activity=dict(available=.98,reserve=2,processes=[
                    dict(owner='unknown',pid=1000+i,born=9000+i,cpu=3+i/10,rss=.324+i/200,workspace='')
                    for i in range(count)]))


class ActivityTests(unittest.TestCase):
    def test_offline_pressure_and_unknown_are_independent_of_slots(self):
        state=fixture()
        host=state['host_activity']
        self.assertIn('同组占用 0/3 路',queue_caption(state))
        for phase in ('offline','online'):
            state['phase']=phase
            text,warn=activity_caption(host,state)
            self.assertTrue(warn)
            self.assertIn('来源未确认 8',text)
            self.assertIn('0.98 GiB',text)
        host['available']=host['reserve']
        self.assertFalse(activity_caption(host,state)[1])
        state.update(worker=dict(online=True),pending=1,dispatch_wait=dict(reason='检测到其他 EnergyPlus 计算，等待其完成'))
        self.assertTrue(activity_caption(host,state)[1])
        state['paused_pending']=1
        self.assertFalse(activity_caption(host,state)[1])
        self.assertEqual(activity_caption({},state),('整机 EnergyPlus · 进程数未知 · 可用内存未知',False))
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
