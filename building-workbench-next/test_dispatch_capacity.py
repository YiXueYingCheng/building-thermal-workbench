"""Simulated disk snapshots. No drive, user queue or external coordinator is altered."""
from contextlib import ExitStack, nullcontext
import json
import math
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import output_storage as disk
import resources
import shared_dispatch as shared
import variable_outputs as outputs
from test_variable_month import POLICY, profile as monthly
from test_variable_outputs import profile as short

MiB=2**20
GiB=2**30
FLOOR=5*GiB


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.work,self.target,self.third=map(Path,('workspace','results','other'))
        self.free={p:10*GiB for p in (self.work,self.target,self.third)}
        self.machine=dict(available_gib=20,commit_available_gib=20,disk_free_gib=5.01)
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(disk,'volume',side_effect=self.vol))
        self.stack.enter_context(patch.object(disk,'batch_destination',side_effect=lambda root,batch:self.snap(batch)))
        self.stack.enter_context(patch.object(disk,'verify',side_effect=lambda snap,root:dict(current_volume=self.vol(snap['path']))))

    def vol(self,p):
        p=Path(p)
        return dict(root=p.name,serial=p.name,filesystem='NTFS' if p==self.work else 'exFAT',free_gib=self.free[p]/GiB)

    def snap(self,p):
        return dict(path=str(p),volume=disk.identity(self.vol(p)))

    def active(self,dest,pr=None):
        return dict(folder=dest,job=dict(case=dict(variable_profile=pr)),result_volume=self.snap(dest)['volume'])

    def measure(self,work,target,profile=None,active=(),same=False):
        dest=self.work if same else self.target
        self.free[self.work]=FLOOR+int(work)
        self.free[self.target]=FLOOR+int(target)
        actual=disk.dispatch_capacity(self.work,dest,POLICY,active,profile=profile)
        workload=[dict(reserved_gib=0,working_gib=0,commit_gib=0) for run in active]
        decision=resources.dispatch_budget(POLICY,self.machine,workload,storage=actual)
        self.assertEqual(decision['allowed'],actual['fits'])
        if profile and not active:
            estimate=outputs.preflight(self.work,profile,destination=self.snap(dest),policy=POLICY,machine=self.machine)
            self.assertEqual(estimate['capacity']['checks'],actual['checks'])
            self.assertEqual(estimate['allowed'],decision['allowed'])
        return actual

    def test_after_reserve_exact_boundaries(self):
        for profile,w,t in [(None,.02*GiB,.1*GiB),(short(),80*MiB,160*MiB),(monthly(),80*MiB,3*GiB)]:
            work,target=map(math.ceil,(w,t))
            with self.subTest(target=target):
                self.assertTrue(self.measure(work,target,profile)['fits'])
                for dw,dt in ((1,0),(0,1),(1,1)):
                    d=self.measure(work-dw,target-dt,profile)
                    self.assertFalse(d['fits'])
                    self.assertEqual([r['shortage_bytes'] for r in d['checks']],[dw,dt])
                    self.assertIn('还差 1 B',d['reason'])
                same=math.ceil(w+t)
                self.assertTrue(self.measure(same,0,profile,same=True)['fits'])
                detail=self.measure(same-1,0,profile,same=True)
                self.assertEqual(len(detail['checks']),1)
                self.assertEqual(detail['checks'][0]['shortage_bytes'],1)
                self.assertEqual(detail['checks'][0]['role'],'both')

    def test_workspace_90_is_enough_for_full_short_and_month(self):
        for profile,t in [(short(),160),(monthly(),3072)]:
            self.assertTrue(self.measure(90*MiB,t*MiB,profile)['fits'])
            d=self.measure(79*MiB,t*MiB,profile)
            self.assertEqual(d['checks'][0]['shortage_bytes'],MiB)
            self.assertIn('工作盘',d['reason'])

    def test_inflight_output_charged_only_to_its_real_drive(self):
        for prev,inc in [(None,.12*GiB),(short(),240*MiB),(monthly(),3152*MiB)]:
            w=math.ceil(inc+.02*GiB)
            self.assertTrue(self.measure(w,110*MiB,active=[self.active(self.work,prev)])['fits'])
            self.assertFalse(self.measure(w-1,110*MiB,active=[self.active(self.work,prev)])['fits'])
        self.assertFalse(self.measure(210*MiB,110*MiB,active=[self.active(self.work,short())])['fits'])
        self.assertTrue(self.measure(110*MiB,110*MiB,active=[self.active(self.third,monthly())])['fits'])
        self.assertFalse(self.measure(210*MiB,200*MiB,active=[self.active(self.target)])['fits'])
        self.assertTrue(self.measure(330*MiB,0,short(),[self.active(self.third,short())],True)['fits'])
        self.assertFalse(self.measure(330*MiB,0,short(),[self.active(self.work,short())],True)['fits'])

    def test_wrong_active_disk_and_bad_budget_fail(self):
        old=self.active(self.work)
        old['result_volume']['serial']='unplugged'
        with self.assertRaisesRegex(ValueError,'结果盘已变化'):
            self.measure(GiB,GiB,active=[old])
        for v in [-1,True,None,float('inf'),float('nan')]:
            with self.assertRaises(ValueError):disk.drive_check('target','D',v,0,0)

    def test_standalone_and_nondisk_guards_unchanged(self):
        ok=self.measure(90*MiB,200*MiB,short())
        for changes in (dict(available_gib=2),dict(commit_available_gib=1)):
            self.assertFalse(resources.dispatch_budget(POLICY,dict(self.machine,**changes),[],storage=ok)['allowed'])
        self.assertFalse(resources.dispatch_budget(POLICY,self.machine,[])['allowed'])
        self.assertFalse(resources.dispatch_budget(POLICY,self.machine,[{},{}],storage=ok)['allowed'])

    def peer(self,storage,p,amount,reserve=5,own=False):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.executescript("""CREATE TABLE leases(token,pid,born,engine,engine_born,exclusive,ram,committed,disks,floor_ram,floor_disk,unseen,started);
            CREATE TABLE settings(slots); INSERT INTO settings VALUES(6);CREATE TABLE waiting(turn,pid,born);""")
        key=json.dumps(disk.identity(self.vol(p)),sort_keys=True)
        db.execute("INSERT INTO leases VALUES('peer',?,'born',NULL,NULL,0,1,1,?,1,?,0,0)",
                   (1 if own else 2,json.dumps({key:amount/GiB}),reserve))
        adm=shared.Admission.__new__(shared.Admission)
        adm.root,adm.folder,adm.pid,adm.birth=self.work,None,1,'born'
        budget=resources.dispatch_budget(POLICY,self.machine,[],storage=storage)
        with patch.object(shared,'transaction',return_value=nullcontext(db)), \
             patch.object(shared.resources,'snapshot',return_value=self.machine), \
             patch.object(shared,'remaining',return_value=(0,0)), \
             patch.object(shared.shutil,'disk_usage',side_effect=lambda p:SimpleNamespace(free=self.free[Path(p)])):
            receipt,reason,_=adm.acquire(False,lambda:[],set(),budget,storage,POLICY)
        self.assertEqual(bool(receipt),reason is None)
        if receipt:
            self.assertEqual(storage['target_required_bytes'],storage['checks'][-1]['required_bytes'])
            self.assertEqual(storage['workspace_required_bytes'],storage['checks'][0]['required_bytes'])
            return json.loads(db.execute('SELECT disks FROM leases WHERE token=?',(receipt,)).fetchone()[0])
        self.assertEqual(db.execute('SELECT COUNT(*) FROM leases').fetchone()[0],1)
        return None

    def test_shared_drive_amounts_floors_and_identity_are_rechecked(self):
        for p,w,t,expected in [(self.work,89,200,False),(self.work,90,200,True),
                                (self.target,90,169,False),(self.target,90,170,True),(self.third,80,160,True)]:
            d=self.measure(w*MiB,t*MiB,short())
            self.assertEqual(bool(self.peer(d,p,10*MiB)),expected)
            if not expected:
                self.assertEqual(sum(x['shortage_bytes'] for x in d['checks']),MiB)
                self.assertIn('还差',d['reason'])
        d=self.measure(90*MiB,200*MiB,short())
        self.assertIsNone(self.peer(d,self.target,0,6))
        self.assertEqual(d['reserve_bytes'],6*GiB)
        self.assertEqual(d['target_required_bytes'],6*GiB+160*MiB)
        d=self.measure(90*MiB,200*MiB,short())
        d['destination']['volume']['serial']='different'
        self.assertIsNone(self.peer(d,self.target,0))
        d=self.measure(90*MiB,200*MiB,short())
        self.free[self.target]=FLOOR+159*MiB
        self.assertIsNone(self.peer(d,self.target,0))
        self.assertEqual(d['target_free_bytes'],self.free[self.target])

    def test_no_double_charge_same_disk_or_this_worker(self):
        cap=self.measure(250*MiB,0,short(),same=True)
        amounts=self.peer(cap,self.work,10*MiB)
        self.assertEqual(list(amounts.values()),[240/1024])
        self.assertEqual(cap['checks'][0]['required_bytes'],FLOOR+250*MiB)
        cap=self.measure(240*MiB,0,short(),same=True)
        self.assertTrue(self.peer(cap,self.work,10*MiB,own=True))
        self.assertEqual(cap['checks'][0]['peer_bytes'],0)
