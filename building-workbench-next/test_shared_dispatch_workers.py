"""Three isolated worker loops with short Python children in place of EnergyPlus."""
from contextlib import ExitStack
import json
import multiprocessing
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import execution_worker as worker
from execution_queue import Queue
from execution_inputs import code_hashes
from foundation import sha
import shared_dispatch as shared
from worker_runtime import process_info


def exercise(root,barrier,fault):
    root=Path(root)
    plan=json.loads((root/'probe-plan.json').read_text())
    def event(action,**kw):
        with (root/'events.jsonl').open('a') as f:
            f.write(json.dumps(dict(site=root.name,action=action,at=time.monotonic_ns(),**kw))+'\n')
    def load(*args,**kwargs):
        if fault=='input':raise ValueError('injected frozen-input failure')
        return plan
    original_claim=Queue.claim
    def claimed(q,*args,**kwargs):
        row=original_claim(q,*args,**kwargs)
        if row:event('claim',attempt=row['attempt'])
        return row
    original_launch=subprocess.Popen
    def launch(command,**kwargs):
        if command[0]!='shared-worker-test-child':return original_launch(command,**kwargs)
        child=original_launch([sys.executable,'-c','import time;time.sleep(1.2)'],**kwargs)
        event('start',pid=child.pid)
        return child
    def verified(folder,case,rc,elapsed):
        assert rc==0
        event('exit',elapsed=elapsed)
        return dict(status='passed')
    with ExitStack() as ctx:
        def mock(obj,name,**kw):return ctx.enter_context(patch.object(obj,name,**kw))
        mock(worker,'load_review',side_effect=load);mock(Queue,'claim',new=claimed)
        mock(worker,'verify',side_effect=verified);mock(worker.subprocess,'Popen',side_effect=launch)
        # Unknown physical EP processes are deliberately isolated from this simulated machine.
        mock(worker,'engine_pids',return_value=[])
        mock(worker.resources,'snapshot',return_value=dict(available_gib=16,commit_available_gib=16,disk_free_gib=15))
        history=mock(worker,'ResourceHistory').return_value
        estimate=dict(key='test',reserved_gib=.2,reserved_commit_gib=.3,observed_family_peak_gib=.1,unseen_configuration=False,
                      configuration_samples=1,family_samples=1,basis='test')
        history.estimate.return_value=estimate;history.budget_for.return_value=estimate
        history.context.return_value=dict(case=plan['cases'][0])
        if fault=='bind':mock(shared.Admission,'bind',side_effect=OSError('injected bind failure'))
        event('ready');barrier.wait(timeout=20)
        worker.run(root,idle_exit=True)
        event('returned')


def run_workers(parent,faults):
    parent=Path(parent);folder=parent/'group';workers=[]
    barrier=multiprocessing.Barrier(len(faults))
    for i,fault in enumerate(faults):
        root=parent/f'workspace-{i+1}';root.mkdir()
        (root/'config.json').write_text(json.dumps(dict(shared_dispatch_directory=str(folder))))
        q=Queue(root);review=q.folder/'reviews/probe';review.mkdir(parents=True)
        model=review/'0.epJSON';model.write_text('{}')
        case=dict(index=0,identity='test-'+str(i),mode='controlled',city='fixture',site_id='site',step_minutes=1,
                  period=[1,1,1,1],weather='unused',model_file=model.name,model_sha256=sha(model))
        plan=dict(id='probe',revision=1,record_name='fixture',engine='shared-worker-test-child',code_hashes=code_hashes(),case_count=1,cases=[case])
        (root/'probe-plan.json').write_text(json.dumps(plan))
        with patch('execution_queue.load_review',return_value=plan):q.submit('probe','fixture')
        workers.append((root,multiprocessing.Process(target=exercise,args=(root,barrier,fault))))
    try:
        for root,proc in workers:proc.start()
        for _,proc in workers:proc.join(35)
        assert all(proc.exitcode==0 for _,proc in workers)
        events=[];states=[]
        for root,_ in workers:
            events.extend(json.loads(line) for line in (root/'events.jsonl').read_text().splitlines())
            states.append(Queue(root).state()['batches'][0]['jobs'][0]['status'])
            assert shared.status(root)['used']==0
        events.sort(key=lambda v:v['at'])
        assert all(process_info(e['pid'])['alive'] is False for e in events if e['action']=='start')
        return events,states
    finally:
        for _,proc in workers:
            if proc.is_alive():proc.terminate();proc.join(10)


class WorkerIntegration(unittest.TestCase):
    def test_three_real_workers_claim_one_at_a_time(self):
        with tempfile.TemporaryDirectory() as d:
            events,states=run_workers(d,['','',''])
        self.assertEqual(states,['passed']*3)
        self.assertEqual([v['action'] for v in events if v['action'] in ('claim','start','exit')],['claim','start','exit']*3)

    def test_bind_and_input_failure_release_every_slot_and_child(self):
        with tempfile.TemporaryDirectory() as d:
            events,states=run_workers(d,['bind','input',''])
        self.assertEqual(states,['failed','failed','passed'])
        self.assertEqual(len([e for e in events if e['action']=='start']),2)
        self.assertEqual(len([e for e in events if e['action']=='exit']),1)
