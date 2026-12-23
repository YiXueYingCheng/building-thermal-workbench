"""Purpose restrictions must be visible before any expensive series or review reads."""
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlsplit

import research_flow as flow
import result_purpose as use


class ResultPurpose(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root/'data/execution/queue.sqlite'
        self.db.parent.mkdir(parents=True)
        self.file = self.root/'summary.json'
        self.batch = 'batch_' + 'a' * 32
        self.attempt = 'attempt_' + 'b'*32
        self.id = 'review_' + 'c'*32
        self.ref = self.root/'verification/calendar-references'/self.attempt
        self.ref.mkdir(parents=True)
        self.job = dict(batch=self.batch, idx=0, result=str(self.file), identity='x',
                        status='passed', updated=1, attempt=self.attempt, error=None)
        self.raw = dict(identity='x', status='passed', attempt=self.attempt, pending_warnings=[],
                        checks=dict(process_exit_zero=True,err_end_success=True,full_period=True,
                                    monthly_reconciliation=True,sqlite_quick_check='ok'))
        self.rewrite()
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        db.execute('CREATE TABLE batches(id,plan)')
        db.execute('CREATE TABLE jobs(batch,idx,result,identity,status,updated,attempt,error,result_sha256)')
        db.execute('INSERT INTO batches VALUES(?,?)', (self.batch,
                   json.dumps(dict(cases=[dict(city='甲地',period=[7,19,7,21],step_minutes=5)]))))
        db.execute('INSERT INTO jobs VALUES(:batch,:idx,:result,:identity,:status,:updated,:attempt,:error,:result_sha256)',self.job)
        db.commit()
        self.conn = db

    def rewrite(self):
        data = json.dumps(self.raw).encode()
        self.file.write_bytes(data)
        self.job['result_sha256'] = hashlib.sha256(data).hexdigest()
        if hasattr(self, 'conn'):
            self.conn.execute('UPDATE jobs SET result_sha256=?',(self.job['result_sha256'],))
            self.conn.commit()

    def rows(self):
        return use.handle(self.root, {'batch':[self.batch]})['choices']

    def test_automatic_is_not_a_claim_about_saved_series(self):
        p = self.rows()[0]['purpose']
        self.assertEqual((p['state'],p['roof']),('automatic','check_series'))
        self.assertIsNone(p['evidence_url'])
        self.assertNotIn(str(self.root),json.dumps(p,ensure_ascii=False))

    def test_a_passed_label_alone_cannot_make_a_result_eligible(self):
        valid = self.raw['checks']
        for checks in [None, {}, {**valid, 'monthly_reconciliation':1},
                       {**valid,'warmup_converged':False}, {**valid,'sqlite_quick_check':'error'},
                       *({k:v for k,v in valid.items() if k!=m} for m in valid)]:
            with self.subTest(checks=checks):
                self.raw['checks'] = checks
                self.rewrite()
                entry = self.rows()[0]['purpose']
                self.assertEqual((entry['state'],entry['roof']),('unverified','restricted'))
                self.assertIn('完成依据',entry['label'])
                self.assertEqual(flow.resolve(self.root,None,dict(city='甲地'))['status'],'unavailable')
        self.raw['checks'] = valid
        self.rewrite()
        self.assertEqual(self.rows()[0]['purpose']['state'],'automatic')

    def test_annual_and_calendar_preview_never_opens_sql_or_report(self):
        self.raw.update(scientific_review={'id':self.id},acceptance_scope='annual_sensible_loads_only')
        self.rewrite()
        (self.ref/'accepted.json').write_bytes(b'{}')
        with mock.patch.object(flow, 'handle') as read, mock.patch.object(use,'_calendar') as calendar, \
             mock.patch.object(use,'_scientific') as proof:
            data = flow.resolve(self.root,None,{'city':'甲地'})
            read.assert_not_called()
            calendar.assert_not_called()
            proof.assert_not_called()
        p = data['choices'][0]['purpose']
        self.assertEqual(p['scopes'],['当地切换日历','整栋全年显热'])
        self.assertEqual(data['status'],'unavailable')
        self.assertNotIn('link',data['choices'][0])
        self.assertNotIn('plan',data)
        self.assertIsNone(data['new_cases'])
        evidence = use.handle(self.root,parse_qs(urlsplit(p['evidence_url']).query))
        self.assertEqual([r['state'] for r in evidence['records']],['outdated','outdated'])
        self.assertNotIn(str(self.root),json.dumps(evidence,ensure_ascii=False))

    def test_wrong_source_or_identity_never_offers_selection(self):
        for k,v in [('attempt','attempt_'+'e'*32),('identity','different'),('status','review')]:
            with self.subTest(k=k):
                self.assertEqual(use.preview(self.root,dict(self.job,**{k:v}))['state'],'unverified')
        self.file.write_bytes(self.file.read_bytes().replace(b'"x"',b'"y"'))
        self.assertEqual(self.rows()[0]['purpose']['state'],'unverified')
        with mock.patch.object(flow,'handle') as read:
            self.assertEqual(flow.resolve(self.root,None,dict(city='甲地'))['status'],'unavailable')
            read.assert_not_called()

    def test_unverified_warnings_and_incomplete_jobs(self):
        self.raw['reviewed_warnings'] = ['保留']
        self.rewrite()
        self.assertEqual(self.rows()[0]['purpose']['state'],'unverified')
        for state in ['pending','running','cancelled','failed','interrupted']:
            p = use.preview(self.root,dict(self.job,status=state))
            self.assertEqual(p['state'],'pending')
            self.assertEqual(p['roof'],'restricted')

    def test_failed_calendar_only_cannot_become_annual(self):
        self.conn.execute("UPDATE jobs SET status='failed',result=NULL,result_sha256=NULL")
        self.conn.commit()
        receipt = self.ref/'accepted.json'
        receipt.write_text('{}', encoding='utf8')
        row = self.rows()[0]
        self.assertIsNone(row['sha'])
        self.assertEqual(row['purpose']['state'],'calendar_only')
        self.assertEqual(row['purpose']['roof'],'restricted')
        args = parse_qs(urlsplit(row['purpose']['evidence_url']).query)
        self.assertNotIn('sha',args)
        data = use.handle(self.root,args)
        self.assertEqual([(r['kind'],r['state']) for r in data['records']],[('calendar','outdated')])
        receipt.write_text('{"id":"changed"}',encoding='utf8')
        with self.assertRaises(ValueError):
            use.handle(self.root,args)

    def test_no_promotion_of_large_or_old_unsigned_records(self):
        self.raw['other'] = 'x' * (257*1024)
        self.rewrite()
        self.assertEqual(self.rows()[0]['purpose']['state'],'unexamined')
        p = use.preview(self.root,self.job,selected=True)
        self.assertEqual(p['state'],'automatic')
        self.raw.update(status='review')
        self.rewrite()
        (self.ref/'latest.json').write_bytes(b'{}')
        p = use.preview(self.root,dict(self.job,status='review'),selected=True)
        self.assertEqual(p['state'],'review')
        self.assertEqual(p['roof'],'restricted')

    def test_distinct_reviews_do_not_select_another_automatically(self):
        rows = self.rows()
        held = dict(rows[0],batch='batch_'+'d'*32,purpose=dict(state='scoped'))
        with mock.patch.object(flow,'find_sources',return_value=rows+[held]),mock.patch.object(flow,'handle') as read:
            r = flow.resolve(self.root,None,dict(city='甲地'))
            self.assertEqual(r['status'],'choose')
            self.assertNotIn('link',held)
            read.assert_not_called()

    def test_different_or_duplicate_pins_are_rejected(self):
        valid = dict(batch=self.batch,index='0',sha=self.job['result_sha256'])
        for a in [dict(force='1'),dict(index=['0','0']),dict(sha='d'*64),dict(sha=''),
                  dict(index='-1'),dict(index=0),dict(batch='../')]:
            with self.subTest(a=a),self.assertRaises(ValueError):
                use.handle(self.root,dict(valid,**a))

    def test_changed_while_reading(self):
        before = ({},self.job)
        after = ({},dict(self.job,updated=2))
        with mock.patch.object(use,'source',side_effect=[before,after]),self.assertRaises(ValueError):
            use.inspect(self.root,self.batch,0,self.job['result_sha256'])

