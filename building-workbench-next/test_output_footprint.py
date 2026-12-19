"""No solver. Distinguish repeated references, same content, and hard links."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest

from foundation import sha
from output_footprint import footprint


class FootprintTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.work=self.root/'data/execution'
        self.work.mkdir(parents=True)
        self.db=self.work/'queue.sqlite'
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                CREATE TABLE jobs(batch,idx,status,identity,result,result_sha256,attempt);
                CREATE TABLE batches(id, plan, checksum);
            """)
        self.a,self.sql,self.report=self.create('a')

    def create(self, code, same_file=False):
        batch='batch_'+code*32
        review='review_'+code*32
        directory=self.root/'runs'/(code*32)
        directory.mkdir(parents=True)
        original=directory/'eplusout.sql'
        if same_file:
            original.hardlink_to(self.sql)
        else:
            original.write_bytes(b'same SQL bytes')
        case=dict(index=0,site_id='example',mode='controlled',period=[7,19,7,21],step_minutes=5,
                  identity=code*64,wall_observations=dict(frequency='Hourly'))
        plan=dict(id=review,cases=[case],output_contract='monthly_period_v1')
        f=self.work/'reviews'/review/'plan.json'
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps(plan),encoding='utf8')
        summary=directory/'result.json'
        raw=dict(case,status='passed',artifacts={str(original):sha(original)})
        summary.write_text(json.dumps(raw),encoding='utf8')
        h=sha(summary)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('INSERT INTO batches VALUES(?,?,?)',(batch,json.dumps(plan),sha(f)))
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)',
                       (batch,0,'passed',case['identity'],str(summary),h,'attempt_'+code*32))
            db.commit()
        return dict(batch=batch,index=0,sha256=h),original,summary

    def test_repeated_ref_and_different_files(self):
        b,sql,summary=self.create('b')
        before=sha(self.db)
        r=footprint(self.root,[self.a,self.a,b])
        self.assertEqual(r['distinct_refs'],2)
        self.assertEqual(r['registered_distinct_bytes'],sum(f.stat().st_size for f in
                                                           (self.report,self.sql,summary,sql)))
        self.assertEqual(r['rows'][0]['tier']['label'],'逐月与全期＋逐时表面测点')
        self.assertEqual(r['rows'][0]['tier']['step_minutes'],5)
        self.assertEqual(sha(self.db),before)

    def test_two_names_for_one_file(self):
        try:
            b,sql,summary=self.create('b',True)
        except OSError:
            self.skipTest('File system cannot create test hard links')
        self.assertTrue(self.sql.samefile(sql))
        r=footprint(self.root,[self.a,b])
        self.assertEqual(r['registered_distinct_bytes'],sum(f.stat().st_size for f in
                                                            (self.report,self.sql,summary)))

    def test_changed_and_missing_unknown(self):
        self.sql.write_bytes(b'damaged')
        for expected in ['changed','missing']:
            if expected=='missing':
                self.sql.rename(self.sql.with_suffix('.missing'))
            r=footprint(self.root,[self.a])
            self.assertIsNone(r['registered_distinct_bytes'])
            self.assertEqual(r['rows'][0]['sql_state'],expected)
            self.assertIsNone(r['rows'][0]['sql_bytes'])
            self.assertEqual(r['verified_distinct_bytes'],self.report.stat().st_size)

    def test_reject_changed_registration_and_scope(self):
        for refs in [[],[dict(self.a,sha256='f'*64)],[dict(self.a,batch='../other')]]:
            with self.assertRaises(ValueError):
                footprint(self.root, refs)
        f=next((self.work/'reviews').glob('*/plan.json'))
        f.write_text('{}',encoding='utf8')
        with self.assertRaises(ValueError):
            footprint(self.root,[self.a])


if __name__=='__main__':
    unittest.main()
