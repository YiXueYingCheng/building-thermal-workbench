import os
import tempfile
import unittest
from pathlib import Path

from calendar_adoption import label, calendar_reference
from calendar_warmup_review import SCOPE, location
from foundation import digest, sha, write_json
from result_review import folder
from warmup_review import failure_binding


class CalendarAdoptionTests(unittest.TestCase):
    def test_read_views_keep_both_purposes_and_recheck_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            job=dict(batch='the-batch',idx=1,status='failed',attempt='attempt_'+'1'*32,
                     identity='site-and-model',result=None,result_sha256=None,error='warmup',updated='t')
            self.assertIsNone(label(root,job))
            ident='review_'+'2'*32
            review=folder(root,ident)
            report=review/'report.json'
            result=review/'calendar-result.json'
            write_json(report,{},root)
            write_json(result,{'status':'passed','acceptance_scope':'local_calendar_sensitivity'},root)
            write_json(review/'validity.json',dict(report=sha(report),files={}),root)
            receipt=dict(id=ident,status='calendar_only',scope=SCOPE,created='decision-time',
                         binding=failure_binding(job),result=str(result),result_sha256=sha(result),report_sha256=sha(report))
            write_json(location(root,job)/'accepted.json',receipt,root)
            self.assertEqual(label(root,job)['id'],ident)
            self.assertIsNone(job['result'])
            for state in ('review','passed'):
                annual=dict(job,status=state,result='annual',result_sha256='new',error=None,updated='later')
                self.assertEqual(label(root,annual)['id'],ident)
                self.assertEqual(calendar_reference(root,annual)['result'],str(result))
                self.assertEqual(annual['result'],'annual')
            for change in ({'idx':2},{'identity':'other'},{'attempt':'attempt_'+'3'*32},{'updated':'changed'}):
                self.assertIsNone(label(root,dict(job,**change)))
            report.write_bytes(b'changed')
            self.assertIsNone(label(root,job))

    def test_relocated_receipt_checks_local_evidence_by_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'candidate'
            old = Path(tmp) / 'original'
            mapping = dict(schema=1, origins=[str(old)], inputs={})
            write_json(root / 'data/history-locations/index.json',
                       dict(data=mapping, sha256=digest(mapping)), root)
            job = dict(batch='b', idx=0, status='review', identity='city-and-model',
                       attempt='attempt_'+'1'*32, error=None, updated='now')
            ident = 'review_'+'2'*32
            review = folder(root, ident)
            result = review / 'calendar-result.json'
            source = review / 'daily-source.json'
            annual = root / 'verification/annual.json'
            for file in (result, source, annual):
                write_json(file, {'day': 1}, root)
            job.update(result=str(annual), result_sha256=sha(annual))
            def original(path):
                return str(old / path.relative_to(root))
            report = review / 'report.json'
            write_json(report, dict(verified_sources={original(source): sha(source)}), root)
            stamp = source.stat()
            write_json(review / 'validity.json', dict(report=sha(report), files={
                original(source): [stamp.st_size, stamp.st_mtime_ns]}), root)
            binding = failure_binding(dict(job, result=original(annual)))
            receipt = dict(id=ident, status='calendar_only', scope=SCOPE, created='then',
                           binding=binding, result=original(result), result_sha256=sha(result),
                           report_sha256=sha(report))
            write_json(location(root,job) / 'accepted.json', receipt, root)
            self.assertEqual(calendar_reference(root, job)['result'], str(result))
            self.assertFalse(old.exists())
            source.write_bytes(source.read_bytes().replace(b'1', b'2'))
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertIsNone(label(root, job))
