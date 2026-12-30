"""Two frozen reviews, one real local queue registration, synthetic short SQL."""
import copy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from foundation import sha, digest
from execution_inputs import code_hashes
from output_reuse import reuse, candidates, _same
from output_tiers import prepare
from test_output_tiers import populate, sample


def save(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,sort_keys=True),encoding='utf8')
    return sha(path)


class ReuseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name).resolve()
        work = root/'data/execution'
        bundle = 'inputs_'+'1'*32
        engine, weather = str(root/'dummy.bin'), str(root/'weather')
        record = dict(id='draft',revision=1)
        model, case = sample()
        high = prepare(model, case, 'envelope')
        self.points = [dict(wall='W',fields=['inside','air'])]
        plan = dict(bundle_id=bundle, bundle_sha256=save(root/'data/model-inputs'/bundle/'manifest.json', {}),
                    record_sha256=digest(record),record_id=record['id'],revision=1,
                    engine=engine, engine_files={engine:save(Path(engine),'engine')},
                    code_hashes=code_hashes(), case_count=1)
        case.update(site_id='s', index=0, weather=weather,dependencies={weather:save(Path(weather),'weather')},
                    physical_digest=digest({k:v for k,v in model.items() if not k.startswith('Output')}),
                    model_file='000.epJSON')
        for i, m in enumerate((model,high['model'])):
            review = 'review_'+str(i)*32
            folder = work/'reviews'/review
            save(folder/'record.json',record)
            c = dict(case,identity=digest(m),model_sha256=save(folder/case['model_file'],m))
            if i:
                c['output_contract']='envelope_detail_v1'
            pl = dict(plan,id=review,cases=[c],output_contract=c.get('output_contract','monthly_period_v1'))
            checksum = save(folder/'plan.json', pl)
            if not i:
                self.target = dict(review=review, index=0, sha256=checksum)
        self.sample = (pl,c,m)
        batch = 'batch_'+'a'*32
        self.folder = run = root/'runs'/('a'*32)
        artifacts = {str(run/'model.epJSON'):save(run/'model.epJSON',m)}
        for name in ('eplusout.err', 'eplusout.end'):
            artifacts[str(run/name)]=save(run/name, 'ok')
        sql = run/'eplusout.sql'
        with closing(sqlite3.connect(sql)) as db:
            populate(db, high['requirements'])
        artifacts[str(sql)] = sha(sql)
        self.result = run/'result.json'
        raw = dict(c,status='passed',artifacts=artifacts,attempt='attempt_a',
                   checks=dict(full_period=True, monthly_reconciliation=True,process_exit_zero=True,
                               err_end_success=True,sqlite_quick_check='ok'))
        h = save(self.result, raw)
        self.queue = work/'queue.sqlite'
        with closing(sqlite3.connect(self.queue)) as db:
            db.executescript("""
                CREATE TABLE jobs(batch,idx,status,identity,result,result_sha256,attempt,updated);
                CREATE TABLE batches(id, plan, checksum);
            """)
            db.execute('INSERT INTO batches VALUES(?,?,?)',(batch,json.dumps(pl),checksum))
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',
                       (batch,0,'passed',c['identity'],str(self.result),h,'attempt_a',1))
            db.commit()
        self.ref = dict(batch=batch,index=0,sha256=h)

    def read(self, **kwargs):
        return reuse(self.root,self.target,self.ref,'selected',points=self.points,**kwargs)

    def test_reopens_and_never_writes(self):
        queue_hash = sha(self.queue)
        self.assertEqual(candidates(self.root,self.target),dict(items=[self.ref],next_offset=None))
        for i in range(2):
            d = self.read()
            self.assertTrue(d['reusable'], d['reason'])
            self.assertEqual(d['source'], self.ref)
            self.assertEqual(len(d['series']),2)
            self.assertEqual(d['sql_sha256'],sha(self.folder/'eplusout.sql'))
        self.assertTrue(reuse(self.root,self.ref,self.ref,'envelope')['reusable'])
        self.assertEqual(sha(self.queue),queue_hash)
        self.assertEqual(sha(self.result), self.ref['sha256'])

    def test_wrong_scope_or_identity(self):
        for purpose in ('calendar','annual','rerun'):
            self.assertFalse(self.read(purpose=purpose)['reusable'])
        for field, bad in [('index',1),('batch','../elsewhere'),('sha256','a'*64)]:
            decision = reuse(self.root,self.target,{**self.ref,field:bad},'envelope')
            self.assertFalse(decision['reusable'])
        with tempfile.TemporaryDirectory() as other:
            self.assertFalse(reuse(other,self.target,self.ref,'envelope')['reusable'])

    def test_source_digest(self):
        for name in ['weather','dummy.bin','runs/'+'a'*32+'/eplusout.sql','runs/'+'a'*32+'/result.json',
                     'runs/'+'a'*32+'/model.epJSON','data/execution/reviews/'+self.target['review']+'/000.epJSON']:
            with self.subTest(name=name):
                path = self.root/name
                old = path.read_bytes()
                path.write_bytes(old+b' ')
                self.assertFalse(self.read()['reusable'])
                path.write_bytes(old)

    def test_pending_warning_or_stale_identity(self):
        raw = json.loads(self.result.read_bytes())
        for delta in [dict(pending_warnings=['review']),dict(identity='b'*64),
                      dict(calendar_adoption={'purpose':'calendar'}),dict(checks={})]:
            self.ref['sha256']=save(self.result,dict(raw,**delta))
            with closing(sqlite3.connect(self.queue)) as db:
                db.execute('UPDATE jobs SET result_sha256=?',(self.ref['sha256'],))
                db.commit()
            self.assertFalse(self.read()['reusable'])

    def test_input_differences(self):
        for part,key,value in [(1,'mode','natural'),(1,'site_id','other'),(1,'period',[1,1,1,1]),
                               (1,'step_minutes',5),(1,'physical_digest','a'*64),(1,'dependencies',{}),
                               (0,'engine_files',{}),(0,'code_hashes',{'example.py':'b'*64}),
                               (2,'Output:SQLite',{})]:
            other=copy.deepcopy(self.sample)
            other[part][key]=value
            with self.subTest(key=key), self.assertRaises(ValueError):
                _same(self.sample,other)


if __name__ == '__main__':
    unittest.main()
