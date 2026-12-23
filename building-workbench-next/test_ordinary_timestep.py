"""Ordinary main-output checks on synthetic SQL only. No engine, jobs or user data."""
import sqlite3
import unittest

import output_resolution as detail
import output_tiers as tiers
from execution_results import HEAT, COOL
from test_output_tiers import populate, sample


class OrdinaryTimestepTests(unittest.TestCase):
    def setUp(self):
        model, self.case = sample()
        self.case['output_contract'] = 'timeseries_timestep_v1'
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        model['Zone'].update({f'R{i}': {} for i in range(6)})
        wall = model['BuildingSurface:Detailed']['W']
        model['BuildingSurface:Detailed'] = {f'S{i}':wall for i in range(46)}
        self.inside = 'Surface Inside Face Temperature'
        surfaces = [self.inside, 'Surface Outside Face Temperature',
                    'Surface Inside Face Convection Heat Transfer Rate',
                    'Surface Outside Face Convection Heat Transfer Rate',
                    'Surface Inside Face Conduction Heat Transfer Rate']
        model['Output:Variable'] = {n:dict(key_value='*',variable_name=n,reporting_frequency='Monthly')
                                    for n in surfaces}
        self.model = detail.prepare(model,self.case['output_contract'])
        # 8 zones x 2, one system x 2, 46 surfaces x 5 = 248 main series.
        pairs = [(k,n) for k in model['BuildingSurface:Detailed'] for n in surfaces]
        pairs += [(k,n) for k in model['Zone'] for n in ('Zone Mean Air Temperature','Zone Operative Temperature')]
        pairs += [('System',HEAT),('System',COOL)]
        rows = [dict(key=k,name=n,frequency=tiers.FREQUENCY,
                     unit='J' if n in (HEAT,COOL) else 'C' if n.endswith('Temperature') else 'W',
                     statistic='Sum' if n in (HEAT,COOL) else 'Avg') for k,n in pairs]
        populate(self.db,rows)
        self.db.executescript("""
            INSERT INTO Time VALUES(49,1,1,31,24,0,44640,3,1,0),(50,2,2,1,24,0,40320,3,1,0),
                                   (51,2,2,1,24,0,2880,4,1,0);
            INSERT INTO ReportDataDictionary SELECT ReportDataDictionaryIndex+1000,0,KeyValue,Name,Units,Type,'Monthly',NULL
                FROM ReportDataDictionary WHERE ReportingFrequency='Zone Timestep';
            INSERT INTO ReportDataDictionary SELECT ReportDataDictionaryIndex+2000,0,KeyValue,Name,Units,Type,'Run Period',NULL
                FROM ReportDataDictionary WHERE ReportingFrequency='Zone Timestep';
            INSERT INTO ReportData SELECT ReportDataDictionaryIndex,TimeIndex,0.0 FROM ReportDataDictionary,Time
                WHERE (ReportingFrequency='Monthly' AND IntervalType=3) OR (ReportingFrequency='Run Period' AND IntervalType=4);
        """)

    def read(self):
        return detail.verify(self.db,self.case,self.model)

    def drop(self,*ids):
        for table in ('ReportData','ReportDataDictionary'):
            self.db.executemany('DELETE FROM '+table+' WHERE ReportDataDictionaryIndex=?',[(i,) for i in ids])

    def add(self,code,freq,times):
        self.db.execute("INSERT INTO ReportDataDictionary VALUES(?,0,'S0',?,'W/m2','Avg',?,NULL)",
                        (code,tiers.FIELDS['inward'][0],freq))
        self.db.executemany('INSERT INTO ReportData VALUES(?,?,0.0)',[(code,t) for t in times])

    def test_whole_series_missing_with_either_summary(self):
        self.assertEqual(self.read()['series_count'],248)
        for ids in ((1,), (1,1001), (1,2001), (1001,), (2001,)):
            with self.subTest(ids=ids):
                self.db.execute('SAVEPOINT one')
                self.drop(*ids)
                with self.assertRaisesRegex(ValueError,'对象或指标不齐'):
                    self.read()
                self.db.execute('ROLLBACK TO one')
                self.db.execute('RELEASE one')

    def test_explicit_wall_missing_at_all_frequencies(self):
        requests=self.model['Output:Variable']
        for code,row in list(requests.items()):
            if row['variable_name']==self.inside:
                del requests[code]
                for key in self.model['BuildingSurface:Detailed']:
                    requests[code+key]=dict(row,key_value=key.lower())
        self.assertEqual(self.read()['series_count'],248)
        self.db.execute("UPDATE ReportDataDictionary SET KeyValue='S99' WHERE ReportDataDictionaryIndex IN (1,1001,2001)")
        with self.assertRaisesRegex(ValueError,'s0'):
            self.read()
        self.drop(1,1001,2001)
        with self.assertRaisesRegex(ValueError,'s0'):
            self.read()

    def test_existing_grid_and_unit_guards_still_apply(self):
        for sql in ("DELETE FROM ReportData WHERE ReportDataDictionaryIndex=1 AND TimeIndex=24",
                    "UPDATE ReportDataDictionary SET Units='K' WHERE ReportDataDictionaryIndex=2001",
                    "UPDATE Time SET WarmupFlag=1 WHERE TimeIndex=48"):
            with self.subTest(sql=sql):
                self.db.execute('SAVEPOINT one')
                self.db.execute(sql)
                with self.assertRaises(ValueError):
                    self.read()
                self.db.execute('ROLLBACK TO one')
                self.db.execute('RELEASE one')

    def test_wildcard_needs_independent_evidence(self):
        before=self.read()
        self.drop(1,1001,2001)
        after=self.read()
        self.assertEqual(after['series_count'],247)
        for receipt in (None,{},dict(points_per_series=48),after):
            detail.check_timestep_receipt(after,receipt)
        for receipt in (before,dict(series_count=248),dict(points_per_series=49),dict(frequency='Hourly'),
                        dict(monthly_reconciliation=False)):
            with self.assertRaisesRegex(ValueError,'登记不符'):
                detail.check_timestep_receipt(after,receipt)

    def test_supplement_is_checked_but_cannot_replace_missing_main(self):
        before=self.read()
        spec=tiers.prepare(self.model,self.case,'selected',points=[dict(wall='S0',fields=['inside','inward'])])
        self.assertEqual(len(spec['added']),1)
        self.model=spec['model']
        self.case['probe_requirements']=spec['requirements']
        self.add(3001,tiers.FREQUENCY,range(1,49))
        self.assertEqual(tiers.verify(self.db,1,self.case,spec['requirements'])['readings'],96)
        self.assertEqual(self.read(),before)
        self.db.execute('DELETE FROM ReportData WHERE ReportDataDictionaryIndex=3001 AND TimeIndex=48')
        with self.assertRaisesRegex(ValueError,'时间覆盖'):
            self.read()
        self.db.execute('INSERT INTO ReportData VALUES(3001,48,0)')
        self.drop(1,1001,2001)
        with self.assertRaisesRegex(ValueError,'登记不符'):
            detail.check_timestep_receipt(self.read(),before)

    def test_mixed_wall_and_warmup_do_not_hide_original(self):
        import wall_observations as walls
        from execution_inputs import configure_warmup_record
        before=self.read()
        self.model['Building']={'b':{}}
        configure_warmup_record(self.model)
        self.db.execute("""INSERT INTO ReportDataDictionary VALUES(
            4001,0,'Z','Zone Air System Sensible Heating Rate','W','Avg','Run Period',NULL)""")
        self.db.execute('INSERT INTO ReportData VALUES(4001,51,0)')
        record=dict(factors=dict(building=dict(id='b'),scope=dict(period=self.case['period'])),
                    execution=dict(wall_observations=dict(building_id='b',frequency='Hourly',
                       points=[dict(wall='S0',fields=['inside','inward'])])))
        config=walls.attach(self.model,record,self.case['output_contract'])
        self.db.execute("""INSERT INTO Time SELECT TimeIndex+100,SimulationDays,Month,Day,Hour,Minute,Interval,
                           1,1,0 FROM Time WHERE IntervalType=-1 AND WarmupFlag=0""")
        self.add(3001,'Hourly',range(101,149))
        self.add(3002,'Monthly',[49,50])
        self.add(3003,'Run Period',[51])
        self.db.execute("INSERT INTO ReportDataDictionary VALUES(3004,0,'S0',?,'C','Avg','Hourly',NULL)",(self.inside,))
        self.db.executemany('INSERT INTO ReportData VALUES(3004,?,0)',[(t,) for t in range(101,149)])
        walls.verify(self.db,config,60,2)
        self.assertEqual(self.read(),before)
        self.drop(1)
        with self.assertRaisesRegex(ValueError,'对象或指标不齐'):
            self.read()

    def test_followup_without_requested_period_still_checks_each_month(self):
        from observation_followup import add_outputs
        add_outputs(self.model,['inward'],{'inward':(['S0'],tiers.FIELDS['inward'][0],None,None)})
        self.add(3001,tiers.FREQUENCY,range(1,49))
        self.add(3002,'Monthly',[49,50])
        self.assertEqual(self.read()['series_count'],249)
        self.db.execute('UPDATE ReportData SET Value=1 WHERE ReportDataDictionaryIndex=3002 AND TimeIndex=49')
        with self.assertRaisesRegex(ValueError,'月度汇总不一致'):
            self.read()

    def test_review_checks_prior_count_after_fresh_sql_read(self):
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from foundation import sha, write_json
        import execution_results
        import result_review
        import user_result_review

        # Synthetic artifacts only. Substitute the queue and plan, not the SQL reader.
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        folder=root/'runs'/('a'*32)
        out=folder/'run'
        out.mkdir(parents=True)
        write_json(folder/'model.epJSON',self.model,root)
        write_json(folder/'execution.json',dict(returncode=0),root)
        for suffix in ('err','end'):
            (out/('eplusout.'+suffix)).write_text('** Warning ** synthetic\nEnergyPlus Completed Successfully',encoding='utf8')
        self.db.executescript("""
            ALTER TABLE Simulations ADD COLUMN Completed INTEGER DEFAULT 1;
            ALTER TABLE Simulations ADD COLUMN CompletedSuccessfully INTEGER DEFAULT 1;
            ALTER TABLE ReportData ADD COLUMN ReportDataIndex INTEGER;
            UPDATE ReportData SET ReportDataIndex=rowid;
            CREATE TABLE ReportExtendedData AS SELECT ReportDataIndex,0.0 AS MinValue,0.0 AS MaxValue
                FROM ReportData WHERE TimeIndex=51;
        """)
        with closing(sqlite3.connect(out/'eplusout.sql')) as db:
            self.db.backup(db)
        self.case.update(identity='sample',site_id='test',city='test',model_sha256=sha(folder/'model.epJSON'))
        raw=execution_results.verify(folder,self.case,0,1)
        raw['attempt']='attempt_'+'a'*32
        job=dict(batch='sample',idx=0,attempt=raw['attempt'],identity='sample',status='review',
                 result='synthetic',result_sha256='fixture')
        request=dict(batch='sample',index=0,binding=result_review.binding(job))
        with (patch.object(result_review,'target',return_value=(dict(review='x',checksum='x'),job,raw)),
              patch.object(result_review,'load_review',return_value=dict(cases=[self.case]))):
            self.assertEqual(raw.pop('time_detail')['series_count'],248)
            user_result_review.inspect(root,request)
            raw['time_detail']=dict(series_count=248)
            user_result_review.inspect(root,request)
            raw['time_detail']=dict(series_count=249)
            with self.assertRaisesRegex(ValueError,'登记不符'):
                user_result_review.inspect(root,request)
            raw['time_detail']=dict(series_count=248)
            raw['loads']['total_kWh']=1
            with self.assertRaisesRegex(ValueError,'原汇总一致'):
                user_result_review.inspect(root,request)
