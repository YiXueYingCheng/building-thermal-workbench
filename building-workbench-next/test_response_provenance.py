"""Small synthetic summaries, review evidence and SQL. No solver or running service."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from openpyxl import load_workbook

from foundation import sha, digest
import spectral_response as wall
import stack_response as layers
from response_workbook import workbook


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf8')
    return sha(path)


class ResponseProvenance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name).resolve()
        self.batch = 'batch_'+'1'*32
        folder = root/'data/execution/reviews/synthetic'
        folder.mkdir(parents=True)
        (root/'verification').mkdir()
        sql = root/'eplusout.sql'
        with closing(sqlite3.connect(sql)) as db:
            db.executescript("""
                CREATE TABLE EnvironmentPeriods(EnvironmentPeriodIndex,EnvironmentType);
                INSERT INTO EnvironmentPeriods VALUES(1,3);
                CREATE TABLE Time(TimeIndex,Month,Day,Hour,Minute,Interval,EnvironmentPeriodIndex,IntervalType,WarmupFlag);
                CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex,ReportingFrequency,KeyValue,Name,Units);
                CREATE TABLE ReportData(ReportDataDictionaryIndex,TimeIndex,Value);
            """)
            db.executemany('INSERT INTO Time VALUES(?,7,19,?,?,5,1,-1,0)',
                           [(i,*divmod(i*5,60)) for i in range(1,289)])
            for k,(obj,name,unit,value) in enumerate([
                    ('W',wall.TEMP,'C',25),('EMS','WB Window Sky Loss W','W/m2',14),
                    ('W',wall.INSIDE,'W/m2',-3),('W',wall.SOLAR,'W/m2',150),
                    ('EMS','WB Incident Solar W','W/m2',150),
                    ('W',layers.NODE+'2','C',24),('W',layers.NODE+'3','C',22)]):
                db.execute("INSERT INTO ReportDataDictionary VALUES(?,'Zone Timestep',?,?,?)",(k,obj,name,unit))
                db.execute('INSERT INTO ReportData SELECT ?,TimeIndex,? FROM Time',(k,value))
            db.commit()
        self.sql_sha = sha(sql)
        record = dict(name='模拟材料',factors=dict(materials=dict(
            definitions=[dict(id='m',model='spectral_exterior_v1',spectral=dict(variant='bare'))],
            applications=[dict(material_id='m',target_ids=['W'])])))
        write(folder/'record.json',record)
        case = dict(identity='test',period=[7,19,7,19],step_minutes=5,site_id='site',mode='controlled')
        plan = dict(id=folder.name,record_sha256=digest(record),
                    cases=[dict(case,index=0,weather='test',dependencies={'test':'a'*64})])
        plan_hash = write(folder/'plan.json',plan)
        item = dict(wall='W',layer=2,name='C18',revision=1,outside=2,inside=3,
                    switched=False,feedback=False,face='A',fixed_state='R')
        self.raw = dict(case,city='模拟',output_contract='timeseries_timestep_v1',
                        stack_response=dict(selections=[item]),artifacts={str(sql):self.sql_sha})
        self.queue = root/'data/execution/queue.sqlite'
        with closing(sqlite3.connect(self.queue)) as db:
            db.executescript("CREATE TABLE batches(id,plan,checksum); CREATE TABLE jobs(batch,idx,status,result,result_sha256,identity);")
            db.execute('INSERT INTO batches VALUES(?,?,?)',(self.batch,json.dumps(plan),plan_hash))
            db.commit()

    def register(self, status, scope=None):
        root = self.root
        raw = dict(self.raw,status='passed' if status=='reused' else status,
                   pending_warnings=['test warning'] if status=='review' else [])
        if scope:
            old, report = root/'original.json', root/'verification/evidence.json'
            raw['reviewed_warnings'] = ['test warning']
            key = dict(original_result=str(old),original_result_sha256=write(old,dict(
                self.raw,status='review',pending_warnings=['test warning'])),
                decision='accepted_with_notes',evidence_kind='user_review_with_notes_v1')
            decision = dict(reviewer='private',reason='private',scope=scope,acknowledged=True)
            proof = dict(passed=True,automatic_warning_clearance=False,technical_checks_passed=True,
                         review_conclusions=[dict(key,identity='test',site_id='site',scientific_scope=scope,user_decision=decision)])
            raw['scientific_review'] = dict(key,reviewed_at='test',scope=scope,evidence=str(report),evidence_sha256=write(report,proof))
        summary = root/'result.json'
        checksum = write(summary,raw)
        with closing(sqlite3.connect(self.queue)) as db:
            db.execute('INSERT INTO jobs VALUES(?,0,?,?,?,?)',(self.batch,status,str(summary),checksum,'test'))
            db.commit()
        return dict(batch=self.batch,index=0,sha256=checksum)

    def read_both(self, ref):
        self.assertEqual(len(wall.registered_input(self.root,ref)),7)
        meta = wall.response(self.root,dict(results=[ref]))
        detail = wall.response(self.root,dict(results=[ref],view_token=meta['view_token'],wall='W',date='all'))
        layer = layers.read(self.root,self.batch,0,'W',2,'07-19')
        side = detail['sides'][0]
        self.assertEqual(side['values']['inward'],[-3]*288)
        self.assertEqual(layer['points'][0],[0,24,22,'A','R'])
        self.assertEqual(layer['summary_sha256'],side['sha256'])
        self.assertEqual(side['sql_sha256'],self.sql_sha)
        self.assertEqual(layer['sql_sha256'],self.sql_sha)
        self.assertEqual(side['status'],layer['registered_status'])
        self.assertEqual(meta['sides'][0]['review_info'],side['review_info'])
        return side,layer

    def test_reviewed_reuse_keeps_scope_without_private_fields(self):
        ref = self.register('reused','仅限室温')
        side,layer = self.read_both(ref)
        self.assertEqual(side['status'],'reused')
        for key in ('decision','scope','label','original_result_sha256','evidence_sha256'):
            self.assertEqual(side['review_info'][key],layer['review_info'][key])
        self.assertEqual(side['review_info']['scope'],'仅限室温')
        self.assertNotIn('private',str(side))
        self.assertNotIn('original_result',side['review_info'])
        (self.root/'verification/evidence.json').write_text('{}',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'复核'):
            wall.response(self.root,dict(results=[ref]))
        with self.assertRaisesRegex(ValueError,'复核'):
            layers.read(self.root,self.batch,0,'W',2,'07-19')

    def test_pending_is_readable(self):
        side,layer = self.read_both(self.register('review'))
        self.assertEqual(side['status'],'review')
        self.assertIsNone(layer['review_info'])

    def test_automatic_and_stale_identity(self):
        ref = self.register('passed')
        side,_ = self.read_both(ref)
        self.assertIsNone(side['review_info'])
        with self.assertRaisesRegex(ValueError,'登记已更新'):
            wall.response(self.root,dict(results=[dict(ref,sha256='0'*64)]))

    def test_workbook_notice_and_text_only_scope(self):
        scope = '=1+2'
        payload = dict(headers=['时刻','温度'],rows=[['00:00',22]],sources=[['用途',scope]],
                       charts=[dict(title='温度',unit='°C',columns=[1])])
        for messages in ([],['待复核','附说明采用 · 仅限室温']):
            doc = load_workbook(BytesIO(workbook(dict(payload,notices=messages))))
            self.assertEqual(doc['测点与来源']['B2'].data_type,'s')
            self.assertEqual(doc['时序数据']['B2'].value,22)
            self.assertEqual(len(doc['曲线']._charts),1)
            if messages:
                self.assertEqual(doc['曲线']['A4'].value,messages[1])
                self.assertGreater(doc['曲线']._charts[0].anchor._from.row,3)
            doc.close()
