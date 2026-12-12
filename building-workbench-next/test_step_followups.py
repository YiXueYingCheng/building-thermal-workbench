"""Navigation links never change scientific status or transfer results across inputs."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from foundation import digest, sha
from step_followups import verified_links


class StepFollowups(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE jobs(batch,idx,status,error,identity,result,result_sha256);
            CREATE TABLE batches(id,review,checksum,created,plan);
            CREATE TABLE site_recalculations(parent,idx);
        """)

    def record(self,rev,step,status,material='layer A',wall='original',site='station',error=None):
        batch = 'batch'+str(rev)
        review = 'review_'+f'{rev:032x}'
        folder = self.root/'data/execution/reviews'/review
        folder.mkdir(parents=True)
        saved = dict(id='one',revision=rev,numerics={'step_minutes':step},material=material)
        def write(name,data):
            path=folder/name
            path.write_text(json.dumps(data),encoding='utf8')
            return path
        write('record.json',saved)
        model=write('model.epJSON',{'Timestep':{'time':{'number_of_timesteps_per_hour':60//step}},'wall':wall})
        case=dict(index=0,identity='case'+str(rev),step_minutes=step,site_id=site,mode='controlled',
                  period=[7,19,7,21],weather='site.epw',dependencies={'site.epw':'weather hash'},
                  model_file=model.name,model_sha256=sha(model))
        plan=dict(record_id=saved['id'],revision=rev,record_sha256=digest(saved),cases=[case],
                  engine_files={'engine':'hash'},code_hashes={'solver':'hash'},conditioned_area_m2=120)
        receipt=write('result.json',dict(identity=case['identity'],step_minutes=step,status=status))
        self.db.execute('INSERT INTO batches VALUES(?,?,?,?,?)',(batch,review,sha(write('plan.json',plan)),str(rev),json.dumps(plan)))
        self.db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)',(batch,0,status,error,case['identity'],str(receipt),sha(receipt)))
        return receipt

    def test_only_equivalent_verified_finer_version_closes_alert(self):
        self.record(1,5,'failed',error='求解步长不符。')
        self.record(2,2,'passed',material='different')
        self.record(3,2,'passed',wall='different')
        self.record(4,2,'passed',site='elsewhere')
        self.record(5,5,'passed')
        self.record(6,2,'review')
        self.assertEqual(verified_links(self.db,self.root),{})
        result=self.record(7,2,'passed')
        expected={('batch1',0):dict(batch='batch7',index=0,revision=7,step_minutes=2)}
        self.assertEqual(verified_links(self.db,self.root),expected)
        self.db.execute("INSERT INTO site_recalculations VALUES('batch1',0)")
        self.assertEqual(verified_links(self.db,self.root),{})
        self.db.execute("DELETE FROM site_recalculations")
        result.write_text('{}',encoding='utf8')
        self.assertEqual(verified_links(self.db,self.root),{})
        self.assertEqual(self.db.execute("SELECT status FROM jobs WHERE batch='batch1'").fetchone()[0],'failed')

    def test_unrelated_failure_and_review_remain_actionable(self):
        self.record(1,5,'failed',error='Engine error')
        self.record(2,2,'passed')
        self.assertEqual(verified_links(self.db,self.root),{})

