import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import calendar_warmup_review as warm
import daily_weather_calendar as weather
from calendar_adoption import receipt_for
from calendar_rule_snapshots import calendar_artifacts, freeze
from daily_reference import CONTRACT
from execution_results import verify_artifacts
from foundation import read_json, sha, write_json
from result_review import folder, status
from warmup_review import failure_binding


class CalendarRules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.rule = self.root/'calendar_warmup_review.py'
        self.other = self.root/'runs'/'calendar_warmup_review.py'
        self.epw = self.root/'site.epw'
        self.other.parent.mkdir()
        for path in (self.rule, self.other, self.epw):
            path.write_bytes(b'original')
        self.batch = dict(id='batch_'+'1'*32, plan=json.dumps(dict(output_contract=CONTRACT)))
        self.job = dict(batch=self.batch['id'], idx=0, attempt='attempt_'+'2'*32,
                        identity='one', status='failed', result=None, result_sha256=None, error='err', updated='then')
        self.decision = dict(scope=warm.WORKFLOW, acknowledged=True)

    def prepare(self, n=1, module=warm):
        j = self.job
        if module is weather:
            j.update(status='review', result=str(self.epw), result_sha256=sha(self.epw))
        ident = 'review_'+str(n)*32
        p = folder(self.root, ident)
        task = dict(id=ident, batch=j['batch'], index=j['idx'], state='ready',
                    workflow=warm.WORKFLOW, failure=failure_binding(j))
        write_json(p/'job.json', task, self.root)
        write_json(warm.location(self.root, j)/'latest.json', dict(id=ident), self.root)
        refs = {str(f):sha(f) for f in (self.rule, self.other, self.epw)}
        daily = [dict(heating_kWh=1, cooling_kWh=0)]*365
        raw = dict(attempt=j['attempt'], identity=j['identity'], artifacts=refs,
                   daily_reference=dict(daily=daily), acceptance_scope=warm.WORKFLOW)
        write_json(p/'daily-source.json', raw, self.root)
        refs[str(p/'daily-source.json')] = sha(p/'daily-source.json')
        report = dict(verified_sources=refs, title='OK', issues=[], weather_load_check={'checked':True},
                      calendar=warm.changes([1]*365,[0]*365), contract=warm.WORKFLOW,
                      recommendation='calendar_decision')
        write_json(p/'report.json', report, self.root)
        expected = sha(p/'report.json')
        write_json(p/'validity.json', dict(report=expected, files=warm.signature(refs)), self.root)
        return p, task, expected

    def sign(self, module=warm, n=1):
        p, task, expected = self.prepare(n, module)
        with patch.object(module, 'source', return_value=(self.batch, self.job)):
            receipt = module.accept(self.root, p, task, expected, self.decision)
        return p, receipt

    def test_signed_only_and_strict_data_checks(self):
        p, receipt = self.sign()
        self.rule.write_bytes(b'new version')
        self.assertFalse(warm.current_report(p, self.root))
        self.assertEqual(status(self.root, p.name)['acceptance'],receipt)
        self.assertEqual(receipt_for(self.root,self.job),receipt)
        result = read_json(p/'calendar-result.json')
        resolved = calendar_artifacts(self.root,result,p/'calendar-result.json')
        self.assertIn(str(self.other),resolved)
        self.assertNotIn(str(self.rule),resolved)
        verify_artifacts(dict(artifacts=resolved),self.root)
        with self.assertRaises(ValueError):
            verify_artifacts(result,self.root)
        for f in (self.epw,self.other,p/'rules'/(self.rule.name+'.bin')):
            st=f.stat()
            f.write_bytes(b'tampered')
            os.utime(f,ns=(st.st_atime_ns,st.st_mtime_ns))
            self.assertIsNone(receipt_for(self.root,self.job))
            self.assertEqual(status(self.root,p.name)['state'],'error')
            f.write_bytes(b'original')
            os.utime(f,ns=(st.st_atime_ns,st.st_mtime_ns))
            self.assertEqual(receipt_for(self.root,self.job),receipt)

    def test_weather_and_new_review_are_separate(self):
        p, receipt = self.sign(weather)
        self.rule.write_bytes(b'new version')
        other, task, expected = self.prepare(2, weather)
        self.assertEqual(status(self.root,p.name)['acceptance'],receipt)
        self.rule.write_bytes(b'changed again')
        with patch.object(weather,'source',return_value=(self.batch,self.job)), self.assertRaises(ValueError):
            weather.accept(self.root,other,task,expected,self.decision)
        self.assertFalse((other/'rules').exists())
        self.assertEqual(receipt_for(self.root,self.job),receipt)

    def test_only_exact_original_bytes_can_backfill(self):
        p, receipt = self.sign()
        original = p/'rules'/(self.rule.name+'.bin')
        original.unlink()
        (p/'rules').rmdir()
        self.rule.write_bytes(b'new')
        self.assertIsNone(receipt_for(self.root,self.job))
        with self.assertRaises(ValueError):
            freeze(self.root,p,receipt['report_sha256'],self.root)
        self.assertFalse((p/'rules').exists())
        archive=self.root/'former'
        archive.mkdir()
        (archive/self.rule.name).write_bytes(b'original')
        freeze(self.root,p,receipt['report_sha256'],archive)
        self.assertEqual(receipt_for(self.root,self.job),receipt)
        original.write_bytes(b'corrupt')
        with self.assertRaises(ValueError):
            freeze(self.root,p,receipt['report_sha256'],archive)
        self.assertEqual(original.read_bytes(),b'corrupt')

    def test_changed_calendar_blocks_reuse_but_keeps_receipt(self):
        p, receipt = self.sign()
        result = read_json(p/'calendar-result.json')
        with patch('calendar_preview.calculate',return_value=dict(calendar_sha256='other')):
            with self.assertRaisesRegex(ValueError,'全年朝向'):
                calendar_artifacts(self.root,result,p/'calendar-result.json')
            self.assertEqual(receipt_for(self.root,self.job),receipt)

    def test_shortened_file_list_and_wrong_result_are_rejected(self):
        p, _ = self.sign()
        meta = read_json(p/'validity.json')
        (p/'calendar-result.json').write_bytes(b'other')
        self.assertEqual(status(self.root,p.name)['state'],'error')
        del meta['files'][str(self.epw)]
        write_json(p/'validity.json',meta,self.root)
        self.assertFalse(warm.current_report(p,self.root))
