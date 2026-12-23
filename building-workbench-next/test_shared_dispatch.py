import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import shared_dispatch as shared
from worker_runtime import process_info


def acquire(adm, exclusive=False, pids=(), memory=16):
    disk=dict(destination=dict(path=str(adm.root)),workspace_required_bytes=.12*2**30,
              target_required_bytes=.12*2**30)
    with patch.object(shared.resources,'snapshot',return_value=dict(available_gib=memory,commit_available_gib=memory)):
        return adm.acquire(exclusive,lambda:list(pids),[],dict(required_available_gib=3,required_commit_gib=3,
                next_job_gib=2,reserved_commit_gib=2),disk,dict(reserve_gib=1,disk_reserve_gib=0))


def attempt(site,start,stop,results):
    root=Path(site);adm=shared.Admission(root,shared.directory(root))
    start.wait(15)
    token,reason,_=acquire(adm)
    results.put(bool(token))
    stop.wait(15)
    if token:adm.release(token)


class SharedTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.group=self.root/'group'
        self.a=self.site('a');self.b=self.site('b')

    def site(self,name):
        site=self.root/name;site.mkdir()
        (site/'config.json').write_text(json.dumps(dict(shared_dispatch_directory=str(self.group))))
        return site

    def test_configuration_and_compare_and_set(self):
        self.assertEqual(shared.status(self.root),dict(enabled=False,limit=None,used=0))
        self.assertFalse(self.group.exists())
        self.assertEqual(shared.status(self.a)['limit'],1)
        self.assertEqual(shared.set_limit(self.a,4,expected=1),shared.status(self.b))
        with self.assertRaises(ValueError):shared.set_limit(self.b,2,expected=1)
        for bad in (True,0,9,1.5):
            with self.assertRaises(ValueError):shared.set_limit(self.a,bad)
        (self.a/'config.json').write_text(json.dumps(dict(shared_dispatch_directory='relative')))
        with self.assertRaises(ValueError):shared.status(self.a)

    def test_three_workers_atomically_take_two_slots(self):
        shared.set_limit(self.a,2)
        start,stop=multiprocessing.Event(),multiprocessing.Event();results=multiprocessing.Queue()
        processes=[multiprocessing.Process(target=attempt,args=(root,start,stop,results)) for root in (self.a,self.b,self.site('c'))]
        try:
            for p in processes:p.start()
            start.set();self.assertEqual(sum(results.get(timeout=20) for _ in processes),2)
            self.assertEqual(shared.set_limit(self.b,1,expected=2)['used'],2)
            self.assertFalse(acquire(shared.Admission(self.a,self.group))[0])
        finally:
            stop.set()
            for p in processes:
                if p.pid:p.join(20)
            results.close()
        self.assertTrue(all(p.exitcode==0 for p in processes))
        self.assertEqual(shared.status(self.a)['used'],0)

    def test_waiter_drain_withdraw_and_exclusive(self):
        adm=shared.Admission(self.a,self.group)
        other=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
        self.addCleanup(other.wait);self.addCleanup(other.terminate)
        peer=shared.Admission(self.b,self.group)
        peer.pid=other.pid;peer.birth=process_info(other.pid)['created']
        shared.set_limit(self.a,4)
        held=acquire(adm)[0];self.assertTrue(held)
        peer.sync(set(),True)
        self.assertFalse(acquire(adm)[0]);self.assertFalse(acquire(peer,True)[0])
        peer.sync(set(),False)
        self.assertFalse(acquire(peer,memory=4)[0])
        second=acquire(peer)[0];self.assertTrue(second);peer.release(second)
        peer.sync(set(),True);adm.release(held)
        sole=acquire(peer,True)[0];self.assertTrue(sole)
        self.assertFalse(acquire(adm)[0]);peer.release(sole)
        self.assertEqual(shared.status(self.a)['used'],0)

    def test_process_identity_unknown_engine_and_crash_recovery(self):
        shared.set_limit(self.a,3)
        adm=shared.Admission(self.a,self.group)
        self.assertIsNone(acquire(adm,pids=[os.getpid()])[0])
        owner=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
        engine=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
        try:
            peer=shared.Admission(self.b,self.group);peer.pid=owner.pid;peer.birth=process_info(owner.pid)['created']
            token=acquire(peer)[0];peer.bind(token,engine.pid)
            with shared.transaction(self.group) as db:
                row=dict(db.execute('SELECT * FROM leases WHERE token=?',(token,)).fetchone())
            self.assertGreater(shared.resident(row)['working_gib'],0)
            self.assertEqual(shared.resident(dict(row,engine_born='old')), {})
            samples=dict(working_gib=1.5,peak_gib=1.5,commit_gib=1.25,peak_commit_gib=1.25)
            with patch.object(shared,'resident',return_value=samples):
                self.assertEqual(shared.remaining(row),(.5,.75))
                self.assertFalse(acquire(adm,memory=3.7)[0])
                allowed=acquire(adm,memory=3.8)[0];self.assertTrue(allowed);adm.release(allowed)
            claimed=acquire(adm,pids=[engine.pid])[0];self.assertTrue(claimed);adm.release(claimed)
            with shared.transaction(self.group) as db:
                db.execute("UPDATE leases SET engine_born='old-identity' WHERE token=?",(token,))
            self.assertFalse(acquire(adm,pids=[engine.pid])[0])
            peer.bind(token,engine.pid)
            owner.terminate();owner.wait()
            self.assertEqual(shared.status(self.a)['used'],1)
            self.assertFalse(acquire(adm,pids=[engine.pid])[0])
            engine.terminate();engine.wait()
            self.assertEqual(shared.status(self.a)['used'],0)
        finally:
            for p in (engine,owner):
                if p.poll() is None:p.terminate()
                p.wait()

    def test_full_group_keeps_normal_worker_job_unclaimed(self):
        import execution_worker as worker
        from execution_queue import Queue
        q=Queue(self.a)
        with patch('execution_queue.load_review',return_value=dict(case_count=1,cases=[dict(index=0,identity='probe',mode='controlled')])):
            batch=q.submit('probe','checksum')['id']
        peer=shared.Admission(self.b,self.group)
        other=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
        self.addCleanup(other.wait);self.addCleanup(other.terminate)
        peer.pid=other.pid;peer.birth=process_info(other.pid)['created']
        lease=acquire(peer)[0]
        self.assertTrue(lease)
        estimate=dict(reserved_gib=1,reserved_commit_gib=1,unseen_configuration=False,
                      configuration_samples=1,family_samples=1,basis='fixture',observed_family_peak_gib=1)
        machine=dict(available_gib=15,commit_available_gib=15,disk_free_gib=15)
        class EndProbe(Exception):pass
        with patch.object(worker,'ResourceHistory') as hist, patch.object(worker,'ProcessGroup'), \
             patch.object(worker,'engine_pids',return_value=[]),patch.object(worker.resources,'snapshot',return_value=machine), \
             patch.object(worker,'publish_status') as notices,patch.object(worker.time,'sleep',side_effect=EndProbe), \
             patch.object(worker.subprocess,'Popen') as launch:
            hist.return_value.estimate.return_value=estimate
            with self.assertRaises(EndProbe):worker.run(self.a)
            launch.assert_not_called()
            self.assertIn('共享并行上限',notices.call_args.args[-1]['reason'])
        with q.db() as db:
            self.assertEqual(db.execute('select status,attempt from jobs where batch=?',(batch,)).fetchone()['status'],'pending')
            self.assertEqual(db.execute("select count(*) from events where action='claim'").fetchone()[0],0)
        peer.release(lease)


if __name__=='__main__':unittest.main()
