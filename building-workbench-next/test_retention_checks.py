"""No engine, network or real storage. Verify evidence and recovery boundaries."""
from contextlib import nullcontext
from pathlib import Path
import sqlite3
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

import execution_inputs as ex
from foundation import read_json, ROOT
from output_reuse import _compatible_codes
import retention_checks as rc
from test_variable_outputs import fixture
from test_output_tiers import populate
import variable_outputs as vo
import wall_observations as walls


REF=dict(batch='batch_'+'a'*32,index=0,sha256='f'*64)
PLAN=dict(source=REF,tier='variables')
SAVED=dict(REF,batch='batch_'+'b'*32,sha256='d'*64)
KEEP=dict(source=REF,calibration='4'*64,choice='keep',confirmed=True)
READ=dict(source=REF,calibration='4'*64,registered=SAVED)
DONE=dict(state='saved',**SAVED)


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.manager=rc.RetentionChecks(Path.cwd(),nullcontext)
        self.addCleanup(self.manager.close)
        self.entered,self.leave=Event(),Event()
        self.addCleanup(self.leave.set)

    def wait(self,job):
        deadline=monotonic()+4
        while self.manager.active and monotonic()<deadline:
            Event().wait(.01)
        self.assertFalse(self.manager.active)
        return self.manager.status(dict(source=REF,id=job['id']))

    def held(self,*args,progress):
        progress('readings',75,100)
        self.entered.set()
        if not self.leave.wait(5):
            raise AssertionError('worker was not released')
        return dict(DONE)

    def test_simultaneous_keep_reopen_lost_reply_and_distinct_scope(self):
        m=self.manager
        with patch.object(rc.retention,'decide',side_effect=self.held) as call:
            first=m.begin(KEEP,kind='keep')
            self.assertTrue(self.entered.wait(3))
            self.assertTrue(m.active)
            second=m.begin(KEEP,kind='keep')
            self.assertEqual(first['id'],second['id'])
            for _ in range(4):
                view=m.status(dict(source=REF,calibration=KEEP['calibration']))
                self.assertEqual(view['checked'],75)
                self.assertEqual(view['id'],first['id'])
                self.assertEqual(m.preview(PLAN,lambda:self.fail('unexpected read'))['retention_job']['id'],view['id'])
                view['source']['index']=999  # No mutable shared state in a response.
            for changes in (dict(source=dict(REF,index=1)),dict(source=dict(REF,sha256='0'*64)),
                            dict(calibration='b'*64),dict(id='c'*32)):
                self.assertEqual(m.status(dict({'source':REF},**changes)),dict(state='idle'))
            self.assertEqual(m.preview(dict(PLAN,source=dict(REF,index=2)),lambda:dict(other=True)),dict(other=True))
            for fields in (dict(compress_sql=True),dict(calibration='0'*64),dict(source=dict(REF,index=2))):
                with self.assertRaises(ValueError):
                    m.begin(dict(KEEP,**fields),kind='keep')
            with self.assertRaises(ValueError):
                m.begin(READ,kind='check')
            self.leave.set()
            self.assertEqual(self.wait(first)['receipt'],DONE)
            self.assertEqual(call.call_count,1)
            self.assertFalse(m.active)

    def test_no_decision_on_status_reload_or_recheck(self):
        m=self.manager
        with patch.object(rc.retention,'decide',side_effect=AssertionError),patch.object(
                rc.retention,'recheck',side_effect=self.held) as checked:
            self.assertEqual(m.status(dict(source=REF)),{'state':'idle'})
            self.leave.set()
            finished=self.wait(m.begin(READ,kind='check'))
            self.assertEqual(finished['kind'],'check')
            def load():
                return dict(retention=DONE,derivation=dict(calibration=READ['calibration']))
            self.assertEqual(m.preview(PLAN,load)['retention_job']['id'],finished['id'])
            self.assertNotIn('retention_job',m.preview(PLAN,lambda:dict(load(),retention=dict(DONE,sha256='1'*64))))
            self.assertNotIn('retention_job',m.preview(PLAN,lambda:dict(load(),derivation=dict(calibration='5'*64))))
            with self.assertRaisesRegex(ValueError,'已变'):
                m.preview(PLAN,lambda:(_ for _ in ()).throw(ValueError('已变')))
            self.assertEqual(checked.call_count,1)
            self.assertEqual(self.wait(m.begin(READ,kind='check'))['state'],'ready')
            self.assertEqual(checked.call_count,2)

    def test_bad_requests_do_not_start_jobs(self):
        m=self.manager
        for change in (dict(confirmed=1),dict(confirmed=False),dict(path='x'),dict(choice='discard'),
                       dict(compress_sql=1),dict(calibration='x'),dict(source=dict(REF,index=False))):
            with self.assertRaises(ValueError):m.begin(dict(KEEP,**change),kind='keep')
        for change in (dict(choice='keep'),dict(registered=REF),dict(registered=dict(SAVED,index=2)),dict(path='x')):
            with self.assertRaises(ValueError):m.begin(dict(READ,**change),kind='check')
        for changes in (dict(id='bad'),dict(calibration='x'),dict(confirmed=True)):
            with self.assertRaises(ValueError):m.status(dict(source=REF,**changes))
        self.assertFalse(m.jobs)

    def test_failure_and_explicit_retry(self):
        m=self.manager
        with patch.object(rc.retention,'decide',side_effect=[ValueError('原件有变化'),DONE]) as op:
            with self.assertRaisesRegex(ValueError,'原件有变化'):
                m.begin(KEEP,kind='keep',wait=True)
            failure=m.status(dict(source=REF))
            self.assertEqual(failure['state'],'failed')
            self.assertFalse(m.active)
            self.assertEqual(m.begin(KEEP,kind='keep',wait=True),DONE)
            self.assertEqual(op.call_count,2)
            self.assertEqual(m.status(dict(source=REF,id=failure['id'])),{'state':'idle'})


class SparseReadTests(unittest.TestCase):
    def setUp(self):
        _,self.case=fixture()
        db=self.db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        self.obs=dict(frequency='Timestep',points=[dict(wall='W',zone='Z',fields=['inside'])])
        populate(db,[dict(name=walls.METRICS['inside'][0],key='W',statistic='Avg',frequency=vo.FREQ,unit='C')])
        db.executescript("""
            ALTER TABLE ReportDataDictionary ADD COLUMN TimestepType TEXT DEFAULT 'Zone';
            DELETE FROM Time WHERE WarmupFlag=1;
            DELETE FROM ReportData WHERE TimeIndex=0;
            INSERT INTO Time VALUES(49,1,1,31,24,0,1440,3,1,0);
            INSERT INTO Time VALUES(50,2,2,1,24,0,1440,3,1,0);
            INSERT INTO Time VALUES(51,2,2,1,24,0,2880,4,1,0);
            INSERT INTO ReportDataDictionary VALUES(2,0,'Z','A','C','Avg','Monthly',NULL,'Zone');
            INSERT INTO ReportDataDictionary VALUES(3,0,'Z','A','C','Avg','Run Period',NULL,'Zone');
            INSERT INTO ReportData VALUES(2,49,10),(2,50,20),(3,51,15);
        """)
        self.original=vo.inspect_sql(db,1,self.case)['original']
        for i in (4,5):
            db.execute("INSERT INTO ReportDataDictionary VALUES(?,0,'Z','B','W','Avg','Zone Timestep',NULL,'Zone')",(i,))
            db.executemany('INSERT INTO ReportData VALUES(?,?,?)',[(i,t,i+t) for t in range(1,49)])
        # Non-unit offset, mixed dictionary order and reversed times.
        db.executescript("""
            ALTER TABLE ReportData RENAME TO SourceData;
            CREATE TABLE ReportData(ReportDataIndex INTEGER PRIMARY KEY,ReportDataDictionaryIndex,TimeIndex,Value);
            INSERT INTO ReportData SELECT 42+ROW_NUMBER() OVER (ORDER BY TimeIndex DESC),* FROM SourceData;
            BEGIN;
        """)
        self.keys={}
        self.log=[]

    def read(self):
        return vo.inspect_sql(self.db,1,self.case,original=self.original,
            row_keys=self.keys,progress=lambda *row:self.log.append(row))

    def test_scan_detects_same_name_variables_and_locates_real_rows(self):
        report=self.read()
        self.assertEqual(report['duplicates'],[dict(name='B',key='Z',sql_ids=[4,5])])
        self.assertEqual(self.log,[('readings',0,147),('readings',147,147)])
        self.assertEqual(set(self.keys),{1,'summary'})
        for key,condition in ((1,'=1'),('summary','IN (2,3)')):
            rows=self.db.execute('SELECT ReportDataIndex FROM ReportData WHERE ReportDataDictionaryIndex '+condition)
            self.assertEqual(self.keys[key],[row[0] for row in rows])
        for keys in (self.keys,None,{}):
            walls.verify(self.db,self.obs,60,2,row_keys=keys)
        with self.assertRaises(ValueError):
            walls.verify(self.db,self.obs,60,2,row_keys={1:[43]*48})

    def test_fallback_for_holes_warmup_and_unpinned_read(self):
        db=self.db
        self.read()
        for sql in ('UPDATE ReportData SET ReportDataIndex=500 WHERE ReportDataIndex=52',
                    'INSERT INTO Time VALUES(0,1,1,31,1,0,60,-1,1,1)'):
            with self.subTest(sql=sql):
                db.execute(sql)
                self.read()
                self.assertEqual(self.keys,{})
                walls.verify(db,self.obs,60,2,row_keys=self.keys)
                db.rollback()
        self.read()
        self.assertEqual(self.keys,{})

    def test_refuse_duplicate_slot_missing_changed_values_and_mismatched_unit(self):
        for sql in ('DELETE FROM ReportData WHERE TimeIndex=40 AND ReportDataDictionaryIndex=4',
                    'UPDATE ReportData SET TimeIndex=41 WHERE TimeIndex=40',
                    'UPDATE ReportData SET Value=NULL WHERE TimeIndex=4',
                    'UPDATE ReportData SET Value=20 WHERE TimeIndex=49',
                    'UPDATE ReportData SET Value=2 WHERE TimeIndex=4 AND ReportDataDictionaryIndex=1',
                    "UPDATE ReportDataDictionary SET Units='K' WHERE ReportDataDictionaryIndex=1"):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                with self.assertRaises(ValueError):self.read()
                self.assertFalse(self.keys)
                self.db.rollback()

    def test_timestep_single_profile_before_either_code_path(self):
        from copy import deepcopy
        from variable_samples import trial_observer
        contract=read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')
        for version in ('0.73.14','0.73.18'):
            old=contract['historical_baselines'][version]
            self.assertEqual(trial_observer(old['wb_warmup.py'],old),contract['to_code_hashes']['wb_warmup.py'])
            if version=='0.73.14':
                with self.assertRaises(ValueError):
                    trial_observer(old['wb_warmup.py'],dict(old,**{'execution_inputs.py':'0'*64}))
            a=dict(code_hashes=old,output_contract='timeseries_timestep_v1')
            cal='2'*64
            profile=dict(schema=2,calibration=cal,original=dict(step=[['Zone Timestep','A','Z','C','Avg','Zone']]))
            b=dict(code_hashes=ex.code_hashes(),output_contract=a['output_contract'],case_count=1,
                   cases=[dict(index=0,variable_profile=profile)],
                   probe_derivation=dict(source=REF,tier='variables',calibration=cal))
            self.assertTrue(_compatible_codes(a,b,REF))
            self.assertFalse(_compatible_codes(a,b,dict(REF,index=4)))
            for extra in (True,False):
                bad=deepcopy(b)
                if extra:
                    bad['case_count']=2
                    bad['cases'].append(dict(index=1,variable_profile=profile))
                    self.assertFalse(_compatible_codes(a,bad,REF))
                for tier in (None,'selected'):
                    disguised=deepcopy(bad)
                    if tier is None:
                        disguised['probe_derivation'].pop('tier')
                    else:
                        disguised['probe_derivation']['tier']=tier
                    self.assertFalse(_compatible_codes(a,disguised,REF))
                    disguised['probe_derivation']['calibration']='3'*64
                    self.assertFalse(_compatible_codes(a,disguised,REF))
                bad['probe_derivation']['calibration']='3'*64
                self.assertFalse(_compatible_codes(a,bad,REF))

    def test_compatibility_is_exact_directional_and_source_bound(self):
        contract=read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')
        edge=contract['dispatch_capacity_update']
        self.assertEqual(edge['from'],contract['ordinary_timestep_update']['to'])
        self.assertEqual(contract['ordinary_timestep_update']['from'],contract['variable_timestep_update']['to'])
        self.assertEqual(contract['variable_timestep_update']['from'],contract['variable_verification_update']['to'])
        old={str(ROOT/k):h for k,h in edge['from'].items()}
        current=ex.code_hashes()
        recording=contract['thermal_recording_update']
        compatibility=contract['thermal_compatibility_update']
        latest=contract[ex.OUTPUT_UPDATES[-1][0]]
        self.assertEqual(edge['to'],contract['historical_baselines']['0.73.20'])
        self.assertEqual(edge['to'],recording['from'])
        self.assertEqual(recording['to'],compatibility['from'])
        for (first,_),(second,_) in zip(ex.OUTPUT_UPDATES,ex.OUTPUT_UPDATES[1:]):
            self.assertEqual(contract[first]['to'],contract[second]['from'])
        self.assertEqual(latest['to'],{Path(k).name:h for k,h in current.items()})
        self.assertEqual(latest['to'],read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')['to_code_hashes'])
        self.assertEqual(ex.execution_revision(old,ROOT)['id'],edge['id'])
        a=dict(code_hashes=old,probe_derivation=dict(source=REF))
        b=dict(code_hashes=current,probe_derivation=dict(source=REF))
        self.assertTrue(_compatible_codes(a,b,REF))
        self.assertFalse(_compatible_codes(b,a,REF))
        self.assertFalse(_compatible_codes(a,b,dict(REF,index=1)))
        for k in old:
            changed={**old,k:'0'*64}
            self.assertFalse(_compatible_codes(dict(code_hashes=changed),b,REF))
            with self.assertRaises(ValueError):ex.execution_revision(changed,ROOT)
