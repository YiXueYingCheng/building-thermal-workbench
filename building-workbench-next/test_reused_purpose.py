"""Cross-batch reads of a signed result. No live DB, worker or simulation."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from calendar_warmup_review import SCOPE, WORKFLOW, location
from design_purpose import comparison_use
from execution_queue import reuse_source
from foundation import canonical, digest, read_json, sha, write_json
import result_purpose as use
from result_review import folder
from review_evidence import reviewed
from warmup_review import failure_binding


class ReusedPurpose(TestCase):
    def put(self, path, value):
        write_json(path, value, self.root)
        return sha(path)

    def plan(self, job, letter):
        ident = 'review_' + letter*32
        d = self.root/'data/execution/reviews'/ident
        rec = dict(id='record_'+letter, revision=1)
        self.put(d/'record.json', rec)
        case = dict(self.case, index=job['idx'], model_sha256=self.model_sha, dependencies={})
        cases = ([dict(case, index=0, identity='other', site_id='other')] if job['idx'] else []) + [case]
        plan = dict(id=ident, record_sha256=digest(rec), record_id=rec['id'], revision=1,
                    case_count=len(cases), cases=cases, output_contract=self.contract)
        checksum = self.put(d/'plan.json', plan)
        self.db.execute('INSERT INTO batches VALUES(?,?,?,?)', (job['batch'],ident,canonical(plan),checksum))
        self.db.execute('INSERT INTO jobs VALUES(:batch,:idx,:attempt,:status,:result,:result_sha256,'
                        ':identity,:updated,:error)',job)
        return checksum

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        path = self.root/'data/execution/queue.sqlite'
        path.parent.mkdir(parents=True)
        self.db = sqlite3.connect(path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE batches(id PRIMARY KEY,review,plan,checksum);
            CREATE TABLE jobs(batch,idx,attempt,status,result,result_sha256,identity,updated,error);
            CREATE TABLE events(batch,action,details);
        """)
        self.case = dict(identity='x'*64, site_id='site', period=[1,1,12,31], step_minutes=1, mode='controlled')
        self.contract = 'daily_sensible_reference_v1'
        self.model = self.root/'run/model.epJSON'
        self.model_sha = self.put(self.model, {'model':1})
        self.owner = dict(batch='batch_'+'1'*32,idx=1,attempt='attempt_'+'2'*32,identity=self.case['identity'],
                          status='passed',updated='now',error=None)
        annual = 'review_'+'3'*32
        self.d = folder(self.root,annual)
        self.cal = folder(self.root,'review_'+'4'*32)
        self.file = self.root/'accepted.json'
        original = self.root/'original.json'
        raw = dict(self.case, status='review',days=365,pending_warnings=['warmup'],output_contract=self.contract,
                   checks=dict(process_exit_zero=True,err_end_success=True,full_period=True,
                               monthly_reconciliation=True,sqlite_quick_check='ok'),
                   attempt=self.owner['attempt'],artifacts={str(self.model):self.model_sha})
        bind = failure_binding(dict(self.owner,status='review',result=str(original),result_sha256=self.put(original,raw)))
        decision = dict(original_result=bind['result'],original_result_sha256=bind['result_sha256'],
                        decision='accepted_with_notes',evidence_kind='annual_warmup_sensitivity_assessment')
        link = dict(batch=self.owner['batch'],index=self.owner['idx'])
        scope = '仅整栋全年显热'
        row = dict(decision,**link,identity=raw['identity'],site_id=raw['site_id'],scientific_scope=scope)
        outcome = self.d/'outcome.json'
        self.annual_file = self.root/'annual-proof.json'
        ref = dict(path=str(self.annual_file),sha256=self.put(self.annual_file, {'value':1}))
        evidence = self.put(outcome,dict(passed=True,review_conclusions=[row],verified_sources=[ref]))
        self.put(self.d/'job.json',dict(link,id=annual,state='ready',workflow='warmup_annual',binding=bind))
        self.put(self.d/'report.json',dict(scope=scope,evidence_sha256=evidence,recommendation='eligible'))
        info = dict(decision,scope=scope,id=annual,reviewed_at='then',evidence=str(outcome),evidence_sha256=evidence)
        self.raw = dict(raw,status='passed',pending_warnings=[],reviewed_warnings=raw['pending_warnings'],
                        scientific_review=info,acceptance_scope='annual_sensible_loads_only')
        self.owner.update(result=str(self.file),result_sha256=self.put(self.file,self.raw))
        self.put(self.d/'acceptance.json',dict(link,status='accepted_with_notes',result_sha256=self.owner['result_sha256']))
        self.put(self.cal/'job.json',dict(link,id=self.cal.name,workflow=WORKFLOW,failure=bind))
        report = self.put(self.cal/'report.json',dict(contract=WORKFLOW,verified_sources={},issues=[]))
        self.put(self.cal/'validity.json',dict(report=report,files={}))
        result = self.cal/'calendar-result.json'
        self.receipt = location(self.root,self.owner)/'accepted.json'
        self.put(self.receipt,dict(id=self.cal.name,status='calendar_only',scope=SCOPE,binding=bind,created='then',
                                   result=str(result),result_sha256=self.put(result,{}),report_sha256=report))
        self.alias = dict(self.owner,batch='batch_'+'5'*32,idx=0,status='reused',attempt='attempt_'+'6'*32)
        pin = self.plan(self.owner,'7')
        self.plan(self.alias,'8')
        entry = dict(path=self.owner['result'],checksum=self.owner['result_sha256'])
        key = (self.owner['identity'],entry['path'],entry['checksum'],self.owner['attempt'])
        src = reuse_source(self.case,entry,{key:dict(self.owner,source_hash=pin)},self.raw)
        self.event = dict(index=0,attempt=self.alias['attempt'],result=str(self.file),source=src)
        self.register(self.event)

    def register(self, event):
        self.db.execute("INSERT INTO events VALUES(?,'reused',?)",(self.alias['batch'],canonical(event)))
        self.db.commit()

    def inspect(self, job=None):
        job = job or self.alias
        return use.handle(self.root,dict(batch=job['batch'],index=str(job['idx']),sha=job['result_sha256']))

    def design(self, **override):
        a = self.alias
        ev = dict(batch_id=a['batch'],index=a['idx'],attempt=a['attempt'],result_sha256=a['result_sha256'],
                  scientific_review=reviewed(self.raw,self.root))
        return comparison_use(self.root,dict(dict(self.raw,status='reused',evidence=ev),**override))

    def held(self):
        data = self.inspect()
        self.assertEqual(data['purpose']['state'],'unverified')
        self.assertIn('原批次',data['purpose']['message'])
        self.assertEqual(data['records'],[])
        self.assertFalse(self.design()['eligible'])

    def test_reuse_keeps_selected_reference_and_checks_two_original_receipts(self):
        with patch('reference_readiness.frozen_batch',side_effect=AssertionError), patch.object(use,'_calendar',side_effect=AssertionError):
            preview = use.preview(self.root,self.alias)
        self.assertEqual(preview['scopes'],['当地切换日历','整栋全年显热'])
        self.assertIn(self.alias['batch'],preview['evidence_url'])
        self.assertEqual(preview['roof'],'restricted')
        answer = self.inspect()
        self.assertEqual(answer['batch'],self.alias['batch'])
        self.assertEqual(answer['index'],0)
        self.assertEqual(answer['records'],self.inspect(self.owner)['records'])
        self.assertEqual([(r['kind'],r['state']) for r in answer['records']],
                         [('calendar','verified'),('annual','verified')])
        origin = answer['purpose']['origin']
        self.assertEqual((origin['batch'],origin['index'],origin['attempt']),
                         (self.owner['batch'],1,self.owner['attempt']))
        self.assertNotIn(str(self.root),str(answer))
        self.assertEqual(self.design()['origin'],origin)
        self.assertTrue(self.design()['eligible'])
        for change in (dict(days=364),dict(period=[1,1,1,31]),dict(mode='natural'),dict(attempt=self.alias['attempt'])):
            self.assertFalse(self.design(**change)['eligible'])

    def test_unverified_calendar_does_not_grant_or_revoke_annual(self):
        self.put(self.cal/'report.json',{})
        self.assertEqual([r['state'] for r in self.inspect()['records']],['outdated','verified'])
        self.assertTrue(self.design()['eligible'])

    def test_calendar_cannot_authorize_annual(self):
        self.put(self.annual_file,{'value':2})
        self.assertEqual([r['state'] for r in self.inspect()['records']],['verified','outdated'])
        self.assertFalse(self.design()['eligible'])

    def test_annual_never_implies_calendar(self):
        self.receipt.rename(self.receipt.with_name('absent.json'))
        result = self.inspect()
        self.assertEqual(result['purpose']['scopes'],['整栋全年显热'])
        self.assertEqual([(r['kind'],r['state']) for r in result['records']],[('annual','verified')])
        self.assertTrue(self.design()['eligible'])

    def test_has_no_private_paths_or_untrusted_event_labels(self):
        self.db.execute('DELETE FROM events')
        self.register(dict(self.event,source=dict(self.event['source'],display_scope='允许房间峰值')))
        answer = self.inspect()
        self.assertNotIn('允许房间峰值',canonical(answer))
        self.assertNotIn(str(self.root),str(answer))
        self.assertEqual(answer['purpose']['roof'],'restricted')
        self.assertIn(self.owner['attempt'],answer['purpose']['message'])
        self.assertIn(self.owner['batch'],answer['purpose']['message'])

    def test_legacy_event_without_source_or_table(self):
        self.db.execute("UPDATE events SET details='{}'")
        self.db.commit()
        self.held()
        self.db.execute('DROP TABLE events')
        self.held()
        self.assertEqual([r['state'] for r in self.inspect(self.owner)['records']],['verified','verified'])

    def test_duplicate_or_conflicting_event(self):
        self.register(self.event)
        self.held()
        self.db.execute('DELETE FROM events')
        self.register(self.event)
        self.register(dict(self.event,index=2))
        self.held()

    def test_another_item_with_no_source_is_not_this_reference(self):
        self.register(dict(index=2,attempt='attempt_'+'e'*32))
        self.register(dict(index=3))
        self.assertTrue(self.design()['eligible'])

    def test_missing_documents_are_not_expired_receipts(self):
        (self.d/'acceptance.json').rename(self.d/'missing.json')
        answer = self.inspect()
        self.assertEqual([r['state'] for r in answer['records']],['verified','record_only'])
        self.assertIn('原批次',answer['records'][1]['note'])
        self.assertFalse(self.design()['eligible'])
        (self.cal/'validity.json').rename(self.cal/'missing.json')
        self.assertEqual([r['state'] for r in self.inspect()['records']],['record_only','record_only'])

    def test_missing_event_retains_direct_lookup(self):
        self.db.execute('DELETE FROM events')
        self.db.commit()
        self.held()
        self.assertEqual([r['state'] for r in self.inspect(self.owner)['records']],['verified','verified'])

    def test_same_identity_cannot_override_changed_site_in_new_frozen_plan(self):
        f = self.root/'data/execution/reviews'/('review_'+'8'*32)/'plan.json'
        plan = read_json(f)
        plan['cases'][0]['site_id'] = 'other'
        self.db.execute('UPDATE batches SET plan=?,checksum=? WHERE id=?',
                        (canonical(plan),self.put(f,plan),self.alias['batch']))
        self.db.commit()
        self.held()

    def test_changed_actual_model_is_rejected(self):
        self.put(self.model,{'model':2})
        self.held()

    def test_bad_attempt_or_different_summary_location_is_rejected(self):
        for key,value in [('attempt','attempt_'+'e'*32),('result',str(self.root/'other.json')),('index',False)]:
            with self.subTest(key=key):
                self.db.execute('DELETE FROM events')
                self.register(dict(self.event,**{key:value}))
                self.held()

    def test_wrong_binding_and_self_reference(self):
        for change in (dict(index=-1),dict(index=True),dict(batch=self.alias['batch']),dict(scope='other'),
                       dict(attempt=self.alias['attempt']),dict(plan_sha256='0'*64),
                       dict(review_id=self.cal.name),dict(result_sha256='0'*64)):
            with self.subTest(change=change):
                self.db.execute('DELETE FROM events')
                self.register(dict(self.event,source=dict(self.event['source'],**change)))
                self.held()

    def test_reused_parent_even_with_cycle_cannot_be_owner(self):
        self.db.execute("UPDATE jobs SET status='reused' WHERE batch=?",(self.owner['batch'],))
        cycle=dict(index=1,attempt=self.owner['attempt'],result=str(self.file),
                   source=dict(self.event['source'],batch=self.alias['batch'],index=0,attempt=self.alias['attempt']))
        self.db.execute("INSERT INTO events VALUES(?,'reused',?)",(self.owner['batch'],canonical(cycle)))
        self.db.commit()
        self.held()

    def test_duplicate_origin_attempt(self):
        self.db.execute("INSERT INTO jobs SELECT 'batch_'||?,idx,attempt,status,result,result_sha256,"
                        "identity,updated,error FROM jobs WHERE status='passed'",('9'*32,))
        self.db.commit()
        self.held()

    def test_changed_frozen_case_or_summary(self):
        plan_file = self.root/'data/execution/reviews'/('review_'+'8'*32)/'plan.json'
        old = plan_file.read_bytes()
        self.put(plan_file,{})
        self.held()
        plan_file.write_bytes(old)
        self.put(self.file,dict(self.raw,days=2))
        self.held()

    def test_race_during_inspection(self):
        verify = use._scientific
        def drift(*args,**kw):
            result = verify(*args,**kw)
            self.db.execute('DELETE FROM events')
            self.db.commit()
            return result
        with patch.object(use,'_scientific',side_effect=drift):
            self.held()
