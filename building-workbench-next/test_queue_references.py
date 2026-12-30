"""Local-only queue simulations. All 'engine' and output files are test fixtures."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import time
import threading
import unittest
from unittest.mock import patch

import calculation_budget as budget
import execution_queue as queue
import execution_worker as worker
from execution_inputs import prepare
from foundation import read_json, sha, write_json
import output_storage as storage
import test_agent_contract as http
from test_site_recalculation import fixture


def complete(q,job):
    case=job['case']
    folder=storage.attempt_folder(q.root,job['attempt'])
    (folder/'run').mkdir(parents=True)
    (folder/'model.epJSON').write_bytes((q.folder/'reviews'/job['plan']['id']/case['model_file']).read_bytes())
    for ext in ('sql','end','err'):
        (folder/'run'/('eplusout.'+ext)).write_bytes(b'synthetic output')
    if case.get('warmup_observer'):
        from execution_inputs import observer_source
        (folder/'wb_warmup.py').write_bytes(observer_source().read_bytes())
    files={str(p):sha(p) for p in folder.rglob('*') if p.is_file()}
    fields={k:case[k] for k in ('identity','mode','site_id','city','period','step_minutes')}
    result=folder/'result.json'
    write_json(result,dict(fields,status='passed',attempt=job['attempt'],pending_warnings=[],
                           checks=dict(process_exit_zero=True,err_end_success=True,sqlite_quick_check='ok',
                                       full_period=True,monthly_reconciliation=True),
                           artifacts=files,output_contract=job['plan']['output_contract']),q.root)
    q.finish(job,'passed',str(result))
    return result


class ReferenceTests(unittest.TestCase):
    setUp=http.AgentContractTests.setUp
    start=http.AgentContractTests.start
    call=http.AgentContractTests.call

    def start_origin(self,size=1):
        self.q,_,_,self.batch,_=fixture(self.root,size=size,pending=True)
        self.first=self.q.claim()

    def finish_origin(self):
        self.result=complete(self.q,self.first)
        self.sql=self.result.parent/'run/eplusout.sql'

    def origin(self,size=1):
        self.start_origin(size)
        self.finish_origin()
        self.new()

    def late_hit(self):
        # A genuinely late reference is absent during both preview and confirmation.
        self.start_origin()
        self.new()
        self.assertEqual(self.refs,[None])
        self.assertIsNone(self.view.get('coverage_decision'))
        pending=self.q.submit(*self.review)['id']  # old client, no new keys
        self.finish_origin()
        return pending

    def new(self):
        p=prepare(self.root,self.first['plan']['bundle_id'])
        self.review=p['id'],p['plan_sha256']
        self.view=budget.build(self.root,*self.review)
        self.refs=[r['reuse_source'] for r in self.view['cases']]

    def submit(self):
        return self.q.submit(*self.review,self.view['storage']['destination'],reuse_sources=self.refs,
                             coverage_decision=self.view.get('coverage_decision'))

    def rows(self,query,params=()):
        with self.q.read_db() as db:
            return [dict(r) for r in db.execute(query,params)]

    def hit(self,batch):
        return next(m for m in self.q.matching_pending() if m[0]==batch)

    def linked(self,batch,*actions):
        row,=self.rows("SELECT * FROM jobs WHERE batch=? AND idx=0",(batch,))
        self.assertEqual((row['status'],row['result'],row['result_sha256'],row['pid']),
                         ('reused',str(self.result),sha(self.result),None))
        self.assertRegex(row['attempt'],r'^attempt_[0-9a-f]{32}$')
        self.assertNotEqual(row['attempt'],self.first['attempt'])
        self.assertFalse((self.root/'runs'/row['attempt'][8:]).exists())
        self.assertFalse(self.rows('SELECT * FROM attempt_storage WHERE batch=?',(batch,)))
        self.assertEqual([x['action'] for x in self.rows('SELECT * FROM events WHERE batch=? ORDER BY seq',(batch,))],
                         ['submit',*actions,'reused'])
        self.assertEqual(self.q.results(batch)['results'][0]['attempt'],self.first['attempt'])
        from navigation_cache import live_queue
        _,jobs,_=live_queue(self.root,with_recalculations=True)
        j=next(item for item in jobs if item['batch']==batch and item['idx']==0)
        self.assertEqual((j['reuse_source']['batch'],j['reuse_source']['result_sha256']),(self.batch,sha(self.result)))

    def test_binding_produces_one_reference_no_start_even_with_two_windows(self):
        self.origin()
        self.assertEqual(self.refs[0]['batch'],self.batch)
        self.assertTrue(self.view['storage']['reference_only'])
        self.assertIsNone(self.view['storage']['startup'])
        self.start(True)
        request=dict(review_id=self.review[0],plan_sha256=self.review[1],reuse_sources=self.refs,
                     destination=self.view['storage']['destination'])
        with patch('server.ensure_worker') as start,patch.object(storage,'writable',side_effect=AssertionError):
            with ThreadPoolExecutor(max_workers=2) as pool:
                a,b=[r.result() for r in [pool.submit(self.call,'execution/submit',request) for _ in range(2)]]
            self.assertEqual([a[0],b[0]],[201,201])
            first,second=sorted((a[1],b[1]),key=lambda x:x['reused_submission'])
            self.assertEqual({first['reused_submission'],second['reused_submission']},{False,True})
            self.assertEqual((first['pending'],first['referenced']),(0,1))
            self.assertEqual(first['id'],second['id'])
            self.assertNotIn('startup',first)
            self.assertEqual(self.call('execution/submit',request)[1]['id'],first['id'])
            start.assert_not_called()
        self.linked(first['id'])

    def test_only_unmatched_cases_wait(self):
        self.origin(2)
        self.q.control(self.batch,'pause')
        self.assertEqual(self.view['needs_compute'],1)
        self.assertIsNotNone(self.refs[0])
        self.assertIsNone(self.refs[1]) # same model bytes, different site
        self.assertTrue(self.view['storage']['startup']['checks'])
        answer=self.submit()
        self.assertEqual((answer['referenced'],answer['pending']),(1,1))
        self.linked(answer['id'])
        self.assertEqual(self.q.next_pending()['idx'],1)

    def test_same_size_same_timestamp_change_no_silent_recompute(self):
        self.origin()
        old=self.sql.stat()
        self.sql.write_bytes(b'x'*old.st_size)
        os.utime(self.sql,ns=(old.st_atime_ns,old.st_mtime_ns))
        with self.assertRaisesRegex(ValueError,'未转为实算'):self.submit()
        self.assertEqual(budget.build(self.root,*self.review)['invalid_cache'],1)
        self.assertEqual(len(self.rows('SELECT id FROM batches')),1)

    def test_missing_journal_or_missing_owner_cannot_pass(self):
        self.origin()
        for suffix in ('-wal','-journal'):
            p=Path(str(self.sql)+suffix)
            p.write_bytes(b'open')
            self.assertEqual(budget.build(self.root,*self.review)['reusable'],0)
            with self.assertRaises(ValueError):self.submit()
            p.unlink()
        with self.q.db() as db:db.execute("UPDATE jobs SET status='reused' WHERE batch=?",(self.batch,))
        self.assertEqual(budget.build(self.root,*self.review)['reusable'],0)
        with self.assertRaises(ValueError):self.submit()

    def test_ambiguous_source_and_spoofed_scope(self):
        self.origin()
        self.refs[0]['scope']='unlimited'
        with self.assertRaises(ValueError):self.submit()
        self.refs[0]['scope']=None
        with self.q.db() as db:
            db.execute("""INSERT INTO jobs(batch,idx,status,identity,attempt,result,result_sha256,updated)
                SELECT batch,1,status,identity,attempt,result,result_sha256,updated FROM jobs WHERE batch=?""",(self.batch,))
        with self.assertRaises(ValueError):self.submit()
        self.assertIsNone(self.q.next_pending())

    def test_required_result_files_are_not_optional(self):
        self.origin()
        data=read_json(self.result)
        for field,new in [('step_minutes',1),('site_id','wrong'),('mode','natural'),('period',[1,1,1,1]),
                          ('checks',{'full_period':False}),('acceptance_scope','annual_only'),
                          ('attempt','attempt_'+'f'*32),('output_contract','wrong'),('reviewed_warnings',['orphan']),
                          ('artifacts',{}),('pending_warnings',['not accepted'])]:
            with self.subTest(field=field):
                write_json(self.result,dict(data,**{field:new}),self.root)
                with self.q.db() as db:
                    db.execute('UPDATE jobs SET result_sha256=?',(sha(self.result),))
                    db.execute('UPDATE cache SET checksum=?',(sha(self.result),))
                self.assertEqual(budget.build(self.root,*self.review)['reusable'],0)

    def test_absent_completion_evidence_cannot_authorize_a_reference(self):
        self.origin()
        original = read_json(self.result)
        flags = original['checks']
        self.assertTrue(queue.completion_verified(original))
        self.assertNotIn('warmup_converged', flags)
        for checks in [None, {}, *(dict((k,v) for k,v in flags.items() if k!=omit) for omit in flags)]:
            with self.subTest(checks=checks):
                row = dict(original, checks=checks)
                if checks is None: del row['checks']
                write_json(self.result,row,self.root)
                with self.q.db() as db:
                    db.execute('UPDATE jobs SET result_sha256=?',(sha(self.result),))
                    db.execute('UPDATE cache SET checksum=?',(sha(self.result),))
                view=budget.build(self.root,*self.review)
                self.assertEqual((view['reusable'],view['invalid_cache']),(0,1))
                with self.assertRaisesRegex(ValueError,'未转为实算'):
                    self.submit()
                self.assertEqual(len(self.rows('SELECT * FROM jobs')),1)

    def test_invalid_pending_index_never_selects_the_last_case(self):
        target = self.late_hit()
        plan = read_json(self.q.folder/'reviews'/self.review[0]/'plan.json')
        from navigation_cache import queue_state
        def check_views(held):
            for view in (self.q.state(),queue_state(self.q,self.root)):
                batches={b['id']:b for b in view['batches']}
                self.assertNotIn('registration_issue',batches[self.batch]['jobs'][0])
                j=batches[target]['jobs'][0]
                self.assertNotIn('identity',j)
                self.assertNotIn('result',j)
                self.assertNotIn('_cases',batches[target])
                self.assertEqual(bool(j.get('registration_issue')),held)
                self.assertEqual(j['period'] is None,held)
                if held:self.assertEqual(j['city'],'算例登记待核')
        check_views(False)
        for index in (-1,1,False,True):
            with self.subTest(index=index):
                with self.assertRaisesRegex(ValueError,'序号'):
                    queue.load_review(self.root,*self.review,only_index=index)
                with self.assertRaisesRegex(ValueError,'序号'):
                    queue.bound_case(plan,dict(idx=index,identity=plan['cases'][0]['identity']))
                if type(index) is not int:continue
                with self.q.db() as db:
                    db.execute('UPDATE jobs SET idx=? WHERE batch=?',(index,target))
                check_views(True)
                self.assertEqual(self.q.matching_pending(),[])
                for operation in (self.q.next_pending,self.q.claim):
                    with self.assertRaisesRegex(ValueError,'序号'):
                        operation()
                self.assertEqual(self.rows('SELECT status,attempt FROM jobs WHERE batch=?',(target,)),
                                 [dict(status='pending',attempt=None)])
        with self.q.db() as db:
            db.execute('UPDATE jobs SET idx=0,identity=? WHERE batch=?',('different',target))
        check_views(True)
        with self.assertRaisesRegex(ValueError,'不一致'):
            self.q.claim()
        with self.q.db() as db:
            db.execute('UPDATE jobs SET identity=? WHERE batch=?',(plan['cases'][0]['identity'],target))
        check_views(False)

    def test_independent_intent_and_changed_building_do_not_bypass_checks(self):
        self.origin()
        with self.assertRaises(ValueError):
            self.q._confirmed_sources(dict(self.first['plan'],independent_rerun={'parent':self.batch}),self.refs)
        f=read_json(self.q.folder/'reviews'/self.review[0]/'record.json')['factors']['building']['model_snapshot']
        Path(f['path']).write_bytes(b'changed')
        self.assertEqual(budget.build(self.root,*self.review)['reusable'],0)
        with self.assertRaises(ValueError):self.submit()
        self.assertEqual(len(self.rows('SELECT id FROM batches')),1)

    def test_original_can_stay_on_a_different_drive_than_current_destination(self):
        self.origin()
        item=dict(id='unconnected',path=str(self.root/'not-connected'),volume=dict(serial='test'),marker={},label='测试')
        write_json(self.root/'data/output-storage.json',dict(default=item['id'],roots=[item]),self.root)
        with patch.object(storage,'verify',wraps=storage.verify) as verify:
            self.new()
            self.assertEqual(self.view['needs_compute'],0)
            self.linked(self.submit()['id'])
        self.assertNotIn(item['id'],[call.args[0]['id'] for call in verify.call_args_list])
        self.assertFalse(Path(item['path']).exists())

    def test_late_hit_respects_pause_cancel_and_shutdown(self):
        late=self.late_hit()
        before=self.hit(late)
        self.q.control(late,'pause')
        self.assertFalse(self.q.matching_pending())
        self.assertFalse(self.q.reuse_pending(before))
        self.q.control(late,'resume')
        self.q.control(late,'cancel_pending')
        self.assertFalse(self.q.reuse_pending(before))
        self.q.control_job(late,0,'requeue_cancelled')
        new=self.hit(late)
        with self.q.db() as db:db.execute("INSERT INTO settings VALUES('panel_shutdown','closing')")
        self.assertFalse(self.q.matching_pending())
        self.assertFalse(self.q.reuse_pending(new))
        with self.q.db() as db:db.execute("DELETE FROM settings WHERE key='panel_shutdown'")
        self.assertTrue(self.q.reuse_pending(new))
        self.assertFalse(self.q.reuse_pending(new))
        self.linked(late,'pause','resume','cancel_pending','requeue_cancelled')

    def test_pause_during_file_read_does_not_require_writer_lock(self):
        late=self.late_hit()
        match=self.hit(late)
        reading=threading.Event()
        release=threading.Event()
        check=queue.verify_artifacts
        def slow(*args):
            reading.set()
            self.assertTrue(release.wait(6))
            return check(*args)
        with patch.object(queue,'verify_artifacts',side_effect=slow),ThreadPoolExecutor(max_workers=1) as pool:
            result=pool.submit(self.q.reuse_pending,match)
            try:
                self.assertTrue(reading.wait(5))
                self.q.control(late,'pause')
            finally:release.set()
            self.assertFalse(result.result())
        self.assertEqual(self.rows('SELECT status FROM jobs WHERE batch=?',(late,))[0]['status'],'pending')

    def test_damaged_source_plan_and_dangling_batch_are_not_clickable(self):
        self.origin()
        earlier=self.q.folder/'reviews'/self.first['plan']['id']/'plan.json'
        data=earlier.read_bytes()
        earlier.write_bytes(data+b' ')
        self.assertEqual(budget.build(self.root,*self.review)['reusable'],0)
        with self.assertRaises(ValueError):self.submit()
        earlier.write_bytes(data)
        self.assertEqual(budget.build(self.root,*self.review)['reusable'],1)
        with self.q.db() as db:db.execute('DELETE FROM batches WHERE id=?',(self.batch,))
        self.assertEqual(budget.build(self.root,*self.review)['reusable'],0)
        with self.assertRaises(ValueError):self.submit()

    def test_equivalent_input_packages_require_readable_original_manifest(self):
        self.origin()
        # Two different budgets may have exactly the same executable case.
        source=self.first['plan']
        base=self.root/'data/model-inputs'
        original=base/source['bundle_id']/'manifest.json'
        alt='inputs_'+'2'*32
        other=base/alt/'manifest.json'
        other.parent.mkdir()
        write_json(other,dict(read_json(original),id=alt),self.root)
        plan=dict(source,bundle_id=alt,bundle_sha256=sha(other))
        path=self.q.folder/'reviews'/source['id']/'plan.json'
        write_json(path,plan,self.root)
        with self.q.db() as db:
            db.execute('UPDATE batches SET plan=?,checksum=? WHERE id=?',(queue.canonical(plan),sha(path),self.batch))
        view=budget.build(self.root,*self.review)
        self.assertEqual(view['reusable'],1)
        self.refs=[view['cases'][0]['reuse_source']]
        valid=other.read_bytes()
        other.write_bytes(b' ' * len(valid))
        self.assertEqual(budget.build(self.root,*self.review)['reusable'],0)
        with self.assertRaisesRegex(ValueError,'未转为实算'):self.submit()
        self.assertFalse(self.rows('SELECT id FROM batches WHERE review=?',(self.review[0],)))
        with self.assertRaises(ValueError):
            self.q.submit(*self.review)
        self.view=budget.build(self.root,*self.review)
        self.refs=[row['reuse_source'] for row in self.view['cases']]
        self.assertEqual(self.refs,[None])
        self.assertTrue(self.view.get('coverage_decision'))
        late=self.submit()['id']
        key=self.hit(late)
        with self.assertRaises(queue.CacheMiss) as cm:self.q.reuse_pending(key)
        candidate=dict(self.q.next_pending(),miss=cm.exception)
        st=other.stat()
        other.write_bytes(valid)
        os.utime(other,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.assertIsNone(self.q.claim(candidate))
        self.assertTrue(self.q.reuse_pending(key))
        self.linked(late)
        self.new()
        self.linked(self.submit()['id'])

    def test_invalid_history_isolated_from_other_budget_estimates(self):
        self.origin()
        with self.q.read_db() as db:
            previous=db.execute('SELECT plan FROM batches WHERE id=?',(self.batch,)).fetchone()[0]
        empty=queue.canonical(dict(self.first['plan'],cases=[]))
        from copy import deepcopy
        unrelated=deepcopy(read_json(self.q.folder/'reviews'/self.review[0]/'plan.json'))
        unrelated['cases'][0]['identity']='another-configuration'
        for index,text in [(1,previous),(-1,previous),(0,empty)]:
            with self.subTest(idx=index,empty=text==empty):
                with self.q.db() as db:
                    db.execute('UPDATE jobs SET idx=? WHERE batch=?',(index,self.batch))
                    db.execute('UPDATE batches SET plan=? WHERE id=?',(text,self.batch))
                view=budget.build(self.root,*self.review)
                self.assertEqual((view['reusable'],view['invalid_cache'],view['excluded_history']),(0,1,1))
                self.assertEqual(budget.estimate(self.root,unrelated,self.review[1])['needs_compute'],1)
                with self.assertRaises(ValueError):self.submit()
        with self.q.db() as db:
            db.execute('UPDATE jobs SET idx=0 WHERE batch=?',(self.batch,))
            db.execute('UPDATE batches SET plan=? WHERE id=?',(previous,self.batch))
        self.linked(self.submit()['id'])

    def test_do_not_open_unrelated_history_to_estimate_time(self):
        self.origin()
        plan=read_json(self.q.folder/'reviews'/self.review[0]/'plan.json')
        plan['cases'][0].update(identity='unrelated',mode='natural')
        with patch.object(budget,'verified_result',side_effect=AssertionError('unrelated files opened')):
            self.assertEqual(budget.estimate(self.root,plan,self.review[1])['needs_compute'],1)

    def test_paused_during_scan_and_resumed_before_poll_is_not_a_miss(self):
        late=self.late_hit()
        scan=worker.ReuseScan(self.q)
        self.addCleanup(scan.close)
        release=threading.Event()
        check=self.q.reuse_pending
        def pause(match):
            self.assertTrue(release.wait(6))
            return check(match)
        with patch.object(self.q,'reuse_pending',side_effect=pause):
            self.assertEqual(scan.poll(),(None,True))
            try:self.q.control(late,'pause')
            finally:release.set()
            self.assertFalse(scan.future.result(6))
        self.q.control(late,'resume')
        self.assertIsNone(scan.poll()[0])
        self.assertTrue(scan.future.result(6))
        self.linked(late,'pause','resume')

    def test_restored_result_before_launch_invalidates_a_previous_miss(self):
        late=self.late_hit()
        scan=worker.ReuseScan(self.q)
        self.addCleanup(scan.close)
        old=self.sql.read_bytes()
        self.sql.write_bytes(b'x'*len(old))
        self.assertEqual(scan.poll(),(None,True))
        with self.assertRaises(queue.CacheMiss):scan.future.result(6)
        candidate,checking=scan.poll()
        self.assertFalse(checking)
        st=self.sql.stat()
        self.sql.write_bytes(old)
        os.utime(self.sql,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.assertIsNone(self.q.claim(candidate))
        self.assertIsNone(scan.poll()[0])
        self.assertTrue(scan.future.result(6))
        self.linked(late)

    def test_still_invalid_does_not_block_authorized_new_run(self):
        self.origin()
        self.sql.write_bytes(b'changed')
        self.new()
        self.assertEqual(self.refs,[None])
        self.assertTrue(self.view.get('coverage_decision'))
        for decision in (None, '0'*64):
            with self.assertRaises(ValueError):
                self.q.submit(*self.review,coverage_decision=decision)
            self.assertEqual(len(self.rows('SELECT id FROM batches')),1)
        late=self.submit()['id']
        scan=worker.ReuseScan(self.q)
        self.addCleanup(scan.close)
        self.assertEqual(scan.poll(),(None,True))
        with self.assertRaises(queue.CacheMiss):scan.future.result(6)
        decision,_=scan.poll()
        self.assertEqual(self.q.claim(decision)['batch'],late)

    def test_changed_link_during_confirmation_rolls_back(self):
        self.origin()
        actual=queue._proof_unchanged
        def replaced(scope,stamp):
            actual(scope,stamp)
            self.sql.write_bytes(b'longer file')
            actual(scope,stamp)
        with patch.object(queue,'_proof_unchanged',side_effect=replaced),self.assertRaises(ValueError):self.submit()
        self.assertEqual(len(self.rows('SELECT id FROM batches')),1)

    def test_late_hit_before_foreign_engine_or_disk_wait_no_launch(self):
        late=self.late_hit()
        with patch.object(worker,'ProcessGroup'),patch.object(worker,'engine_pids',return_value=[121]), \
             patch.object(worker,'publish_status'),patch.object(worker,'subprocess') as processes, \
             patch.object(worker.resources,'snapshot',return_value={'available_gib':0,'disk_free_gib':0}), \
             patch.object(worker.shared_dispatch,'directory',return_value=None), \
             patch.object(worker.shared_dispatch,'Admission') as slots,patch.object(worker.resources,'dispatch_budget') as gate:
            sleep=time.sleep
            count=iter(range(200))
            def tick(_):
                if next(count,None) is None:raise AssertionError('worker did not stop')
                sleep(.02)
            with patch.object(worker.time,'sleep',side_effect=tick):
                worker.run(self.root,idle_exit=True)
            processes.Popen.assert_not_called()
            slots.assert_not_called()
            gate.assert_not_called()
        self.linked(late)
