"""Recording choices must not change solver settings or promote incidental outputs."""
import sqlite3
import json
import tempfile
from pathlib import Path
import unittest
from contextlib import closing
from recording_reference import (detail_readings, development_timings, digest, frequencies,
                                 full_block, history_key, reference)


class RecordingReferenceTests(unittest.TestCase):
    def setUp(self):
        self.requests = [dict(variable_name='Air',key_value='*')]
        self.month = [('Monthly','AIR',room,'C','Avg','Zone','') for room in ('A','B')]

    def test_supplemental_monthly_probe_is_not_a_main_request(self):
        rows = self.month + [('Monthly','Roof','S_1','C','Avg','Zone',None),
                             ('Zone Timestep','Roof','S_1','C','Avg','Zone',None)]
        self.assertEqual(frequencies(rows,self.requests),{'Daily':2,'Hourly':2,'Zone Timestep':2})

    def test_overlap_only_deducts_same_frequency_and_statistic(self):
        rows = self.month + [('Hourly','Air','A','C','Avg','Zone',''),
                             ('Daily','Air','B','C','Sum','Zone','')]
        requests = self.requests + [dict(variable_name='air',key_value='a')]
        self.assertEqual(frequencies(rows,requests),{'Daily':2,'Hourly':1,'Zone Timestep':2})

    def test_unknown_if_monthly_mapping_ambiguous_incomplete_or_scheduled(self):
        for rows in ([],self.month*2, [(*self.month[0][:-1], 'Schedule')]):
            self.assertEqual(frequencies(rows,self.requests),{})
        self.assertEqual(frequencies(self.month,[dict(variable_name='Air',key_value='C')]),{})

    def test_detail_preserves_distinct_sql_rows_excludes_rollups_and_meters(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE ReportDataDictionary(ReportingFrequency,ScheduleName,IsMeter)')
            db.executemany('INSERT INTO ReportDataDictionary VALUES(?,NULL,0)',
                           [(k,) for k in ('Monthly','Run Period','Zone Timestep','Zone Timestep','Hourly','Daily')])
            db.execute("INSERT INTO ReportDataDictionary VALUES('Hourly',NULL,1)")
            case=dict(step_minutes=5,period=[7,19,7,21])
            self.assertEqual(detail_readings(db,case),2*864+72+3)
            db.execute("INSERT INTO ReportDataDictionary VALUES('Hourly','Scheduled',0)")
            self.assertIsNone(detail_readings(db,case))

    def test_reject_unsupported_original_before_full_check(self):
        self.assertFalse(full_block([(f,0,'','Avg') for f in ('Monthly','Run Period','Zone Timestep')]))
        for row in [('Daily',0,None,'Sum'),('Hourly',0,'','Avg'),('Monthly',1,None,'Sum'),
                    ('Zone Timestep',0,'Schedule','Sum'),('Zone Timestep',0,'','Unknown')]:
            self.assertTrue(full_block([row]))

    def test_reject_invalid_reference_before_reading_files(self):
        for batch,index in [('batch_'+'0'*32,'-1'),('batch_'+'0'*32,'01'),('../else','0')]:
            with self.assertRaises(ValueError):
                reference(None,{},batch,index)


class TimingEvidenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.case = dict(weather='w',dependencies={'w':'met','schedule':'abc'},site_id='demo',
                         period=[7,19,7,21],step_minutes=5,mode='controlled',warmup_observer={'days':3})
        self.model = {'Zone':{'a':{}}}
        self.files = {'ep':'engine'}
        key = history_key(self.model,self.case,self.files)
        self.path = self.root/'data/observation-samples/recording-history'/(key+'.json')
        self.path.parent.mkdir(parents=True)
        def timed(n): return dict(id=digest([n]),seconds=n)
        self.data = dict(schema=1,key=key,clock='process_wall_seconds',readings=[10,30],
                         compact=[timed(2),timed(4)],envelope=[timed(3),timed(5)])
        self.write()

    def write(self):
        self.path.write_text(json.dumps(dict(payload=self.data,checksum=digest(self.data))),encoding='utf8')

    def history(self,**changes):
        return development_timings(self.root,self.model,{**self.case,**changes},self.files,10,30)

    def test_history_is_separate_from_budget_and_no_local_identifiers(self):
        self.assertEqual(self.history(),dict(compact=dict(n=2,low=2,high=4,median=3),
                                             envelope=dict(n=2,low=3,high=5,median=4)))

    def test_same_city_does_not_match_changed_conditions(self):
        for change in [dict(period=[7,20,7,22]),dict(step_minutes=1),dict(mode='natural'),
                       dict(dependencies={'w':'changed','schedule':'abc'}),dict(warmup_observer=None)]:
            self.assertIsNone(self.history(**change))
        self.files['ep']='other'
        self.assertIsNone(self.history())
        self.files['ep']='engine'
        self.model['Zone']['b']={}
        self.assertIsNone(self.history())

    def test_no_estimate_on_duplicates_damage_or_wrong_scope(self):
        self.path.write_text('{}',encoding='utf8')
        self.assertIsNone(self.history())
        self.write()
        self.assertIsNone(development_timings(self.root,self.model,self.case,self.files,10,31))
        self.path.write_text(self.path.read_text(encoding='utf8').replace('"seconds": 2','"seconds": 7'),encoding='utf8')
        self.assertIsNone(self.history())
        self.data['compact'][1]['id']=self.data['envelope'][0]['id']
        self.write()
        self.assertIsNone(self.history())

    def test_missing_or_zero_is_not_a_timed_run(self):
        for t in [0,-1,None,True,'2.3']:
            self.data['compact'][0]['seconds']=t
            self.write()
            self.assertIsNone(self.history())
        self.data['compact']=self.data['compact'][1:]
        self.write()
        self.assertIsNone(self.history())
