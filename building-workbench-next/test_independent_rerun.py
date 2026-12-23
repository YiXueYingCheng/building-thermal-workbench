"""Regression coverage for explicit, independent executions of a passed case."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from execution_inputs import code_hashes
from foundation import write_json
from independent_rerun import batch_links, preview, submit
from navigation_cache import queue_state
from test_site_recalculation import fixture


class IndependentRerunTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.q, _, _, self.batch, _ = fixture(Path(temp.name), size=1, step=1, pending=True)
        self.job = self.q.claim()
        case = self.job['case']
        self.result = self.q.root/'runs'/self.job['attempt'][8:]/'result.json'
        artifact = self.q.folder/'reviews'/self.job['plan']['id']/case['model_file']
        write_json(self.result, dict(status='passed', attempt=self.job['attempt'], identity=case['identity'],
                   step_minutes=case['step_minutes'], period=case['period'],
                   execution_revision=dict(code_hashes=code_hashes()),
                   artifacts={str(artifact):case['model_sha256']}), self.q.root)
        self.q.finish(self.job, 'passed', str(self.result))

    def test_two_confirmations_and_lost_receipt_have_one_distinct_execution(self):
        p = preview(self.q, self.batch, 0)
        self.assertEqual((p['additional_cases'], p['cache_hits']), (1, 0))
        args = (self.q, self.batch, 0, p['after'], p['confirmation'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            one, two = [f.result() for f in (pool.submit(submit,*args),pool.submit(submit,*args))]
        self.assertEqual(one['id'], two['id'])
        self.assertEqual({one['reused_submission'], two['reused_submission']}, {False, True})
        job = self.q.claim()
        self.assertNotEqual(self.job['attempt'], job['attempt'])
        with self.q.read_db() as db:
            cached=dict(db.execute('SELECT identity,path FROM cache'))
        self.assertNotIn(job['identity'],cached)
        self.assertEqual(Path(cached[self.job['identity']]), self.result)
        self.assertEqual(job['case']['model_sha256'], self.job['case']['model_sha256'])
        self.assertEqual(submit(*args), dict(id=job['batch'], reused_submission=True))
        self.assertIsNone(self.q.claim())
        self.assertEqual(batch_links(self.q,self.batch)['children'][0]['id'],job['batch'])
        self.assertEqual(batch_links(self.q,job['batch'])['parent']['attempt'],self.job['attempt'])

    def test_changed_runtime_or_weather_blocks_confirmation(self):
        p = preview(self.q, self.batch, 0)
        args = (self.q, self.batch, 0, p['after'], p['confirmation'])
        with patch('independent_rerun.code_hashes', return_value={}):
            with self.assertRaisesRegex(ValueError,'执行程序'):
                submit(*args)
        Path(self.job['case']['weather']).write_bytes(b'changed EPW')
        with self.assertRaises(ValueError):
            submit(*args)
        self.assertIsNone(self.q.claim())
        self.assertEqual(batch_links(self.q,self.batch)['children'],[])

    def test_queue_labels_follow_the_recorded_parent_and_frozen_version(self):
        q=self.q
        before=queue_state(q,q.root)['batches']
        self.assertNotIn('rerun_role',before[0])
        p=preview(q,self.batch,0)
        child=submit(q,self.batch,0,p['after'],p['confirmation'])['id']
        for _ in range(2):
            batches={b['id']:b for b in queue_state(q,q.root)['batches']}
            self.assertEqual(batches[self.batch]['rerun_role'],'original')
            self.assertEqual(batches[child]['rerun_role'],'independent')
            self.assertEqual(batches[child]['version_name'],before[0]['record_name'])
            self.assertEqual(batches[child]['revision'],before[0]['revision'])
