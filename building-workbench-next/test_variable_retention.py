"""Local file-boundary and confirmation checks. No engine or real queue."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import os
import retained_sql

from foundation import digest, read_json, sha, write_json
import variable_retention as vr


class RetentionTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.ref=dict(batch='batch_'+'1'*32,index=0,sha256='2'*64)
        self.held=vr._path(self.root,'2'*32)
        (self.held/'run').mkdir(parents=True)
        for f in vr.REQUIRED:
            (self.held/f).write_bytes(b'placeholder')
        self.files={p:sha(self.held/p) for p in vr.REQUIRED}
        self.item=dict(binding=dict(source=self.ref),trial=dict(key='2'*32,files=self.files,
                       bytes=100,finished='test'))
        self.record=dict(payload=self.item,checksum=digest(self.item))
        self.sample=vr.samples._path(self.root,self.ref)
        write_json(self.sample,self.record,self.root)
        self.body=dict(source=self.ref,calibration=self.record['checksum'],choice='discard',confirmed=True)
        self.start=patch.object(vr,'_registered',return_value=None)
        self.existing=self.start.start()
        self.addCleanup(self.start.stop)

    def test_legacy_sample_does_not_claim_a_result(self):
        self.assertIsNone(vr.describe(self.root,self.ref,dict(payload={})))

    def test_no_implicit_confirmation_or_path(self):
        for fields in (dict(confirmed=1),dict(confirmed=False),dict(path='../a'),
                       dict(choice='other'),dict(calibration='0'*64)):
            with self.assertRaises(ValueError):
                vr.decide(self.root,None,dict(self.body,**fields))
        self.assertTrue(self.held.exists())

    def test_no_unlisted_files(self):
        (self.held/'other').write_bytes(b'x')
        with self.assertRaises(ValueError):
            vr.decide(self.root,None,self.body)
        self.assertTrue(all((self.held/p).exists() for p in self.files))

    def test_changed_sql_stops_both_actions(self):
        (self.held/'run/eplusout.sql').write_bytes(b'changedfile')
        for choice in ('keep','discard'):
            with self.assertRaises(ValueError):
                vr.decide(self.root,None,dict(self.body,choice=choice))
        self.assertTrue(self.held.exists())

    def test_sample_only_preserves_original(self):
        self.assertEqual(vr.decide(self.root,None,self.body)['state'],'sample_only')
        self.assertFalse(self.held.exists())
        self.assertEqual(read_json(self.sample),self.record)
        self.assertIsNone(vr.describe(self.root,self.ref,self.record))

    def test_keep_twice_and_no_stale_deletion(self):
        self.existing.return_value=dict(state='saved',batch='batch_example')
        for _ in range(2):
            self.assertEqual(vr.decide(self.root,None,dict(self.body,choice='keep')),self.existing.return_value)
        with self.assertRaises(ValueError):
            vr.decide(self.root,None,self.body)

    def test_refuse_cross_workspace_path(self):
        for key in ('../runs','a'*33,'9'*32+'/..',''):
            with self.assertRaises(ValueError):
                vr._path(self.root,key)

    def test_explicit_compression_for_keep_only(self):
        for extra in (dict(compress_sql=True), dict(choice='keep',compress_sql='true'),
                      dict(choice='keep',compress_sql=1), dict(choice='keep',compress_sql=None)):
            with self.assertRaises(ValueError):
                vr.decide(self.root,None,dict(self.body,**extra))
        self.assertTrue(self.held.is_dir())

    def test_compression_retries_never_touch_a_registered_result(self):
        receipt = dict(state='saved',batch='batch_example',sql_storage=dict(status='compressed'))
        self.existing.return_value=receipt
        with patch.object(retained_sql,'compress_trial',side_effect=AssertionError):
            for asked in (False,True):
                self.assertEqual(vr.decide(self.root,None,dict(self.body,choice='keep',compress_sql=asked)),receipt)

    def test_default_does_not_compress_or_change_the_sample(self):
        trial = vr.Registration(self.root,self.ref,self.record)
        self.assertFalse(trial.compress_sql)
        self.assertEqual(read_json(self.sample),self.record)

    def test_hardlinked_database_is_untouched(self):
        sql = self.held/'run/eplusout.sql'
        try:
            os.link(sql,self.root/'other.sql')
        except OSError:
            self.skipTest('Hard links unavailable here')
        with patch.object(retained_sql,'_compress_file',side_effect=AssertionError):
            result=retained_sql.compress_trial(self.held,sha(sql))
        self.assertIn(result['status'],('unsupported','skipped'))
        self.assertEqual(sha(sql),self.files['run/eplusout.sql'])

    @unittest.skipUnless(os.name=='nt','Windows only')
    def test_unsupported_volume_and_changed_bytes(self):
        with patch.object(retained_sql,'_bytes',side_effect=OSError):
            self.assertEqual(retained_sql.compress_trial(self.held,'bad')['status'],'unavailable')
        with self.assertRaisesRegex(ValueError,'不符'):
            retained_sql._compress_file(self.held/'run/eplusout.sql','bad')

    def test_missing_held_result_cannot_suggest_recalculation(self):
        self.held.rename(self.held.parent/'outside')
        with self.assertRaises(ValueError):
            vr.describe(self.root,self.ref,self.record)
