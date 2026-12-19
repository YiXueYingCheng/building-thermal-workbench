"""Offline checks for dictionary provenance, estimator limits and meter anomalies."""
import hashlib
import sqlite3
import unittest

import output_costs as costs
import output_experiment as experiment
from output_tiers import digest, prepare
from test_output_tiers import sample, populate


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.m, self.c = sample()
        self.c.update(identity='f'*64, site_id='test', weather='test.epw', dependencies={'test.epw':'e'*64})
        self.head = b'! Program Version,EnergyPlus, Version Test, YMD=1\n'
        self.rdd = self.head+b'Output:Variable,*,Surface Inside Face Temperature,hourly; !- Zone Average [C]\n'
        self.mdd = (self.head+b'Output:Meter,F,hourly; !- [J]\nOutput:Meter:Cumulative,F,hourly; !- [J]\n')
        self.evidence=dict(identity=self.c['identity'],model_digest=digest(self.m),
                           engine_version='EnergyPlus, Version Test',
                           rdd_sha256=hashlib.sha256(self.rdd).hexdigest(),
                           mdd_sha256=hashlib.sha256(self.mdd).hexdigest())
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        spec=prepare(self.m,self.c,'selected',points=[dict(wall='W',fields=['inside'])])
        populate(self.db,spec['requirements'])

    def preview(self, **changes):
        return experiment.preview(self.m,self.c,rdd=self.rdd,evidence=dict(self.evidence,**changes),mdd=self.mdd)

    def test_frozen_evidence_and_eligibility(self):
        for change in [dict(identity='0'*64),dict(model_digest='e'*64),dict(engine_version='other'),
                       dict(rdd_sha256='0'*64),dict(mdd_sha256=None)]:
            with self.assertRaises(ValueError):
                self.preview(**change)
        with self.assertRaises(ValueError):
            experiment.preview(self.m,self.c,rdd=b'broken;',evidence=dict(self.evidence,
                               rdd_sha256=hashlib.sha256(b'broken;').hexdigest()))
        self.m['RunPeriod']['Period']['end_day_of_month']=3
        self.c['period'][-1]=3
        with self.assertRaisesRegex(ValueError,'三日'):
            self.preview(model_digest=digest(self.m))

    def test_variable_only_and_data_loss(self):
        spec=experiment.preview(self.m,self.c,rdd=self.rdd,evidence=self.evidence)
        self.assertNotIn('Output:Meter',spec['model'])
        self.assertIsNone(spec['estimate']['added_readings'])
        self.assertEqual(len(spec['added']),1)
        self.db.execute('DELETE FROM ReportData WHERE TimeIndex=2')
        r=experiment.audit(self.db,1,self.c,spec)
        self.assertEqual(r['incomplete_ids'],[1])
        self.assertFalse(r['automatic_acceptance'])
        self.db.execute('INSERT INTO ReportData VALUES(1,3,4)')
        with self.assertRaises(ValueError):
            experiment.audit(self.db,1,self.c,spec)

    def test_inspect_meter_without_promotion(self):
        spec=self.preview()
        self.assertEqual(len(spec['added']),3)
        self.assertNotIn('Output:Meter',self.m)
        self.assertEqual(len(experiment.audit(self.db,1,self.c,spec)['missing']),2)
        for i,key in [(2,None),(3,'Cumulative ')]:
            self.db.execute("INSERT INTO ReportDataDictionary VALUES(?,1,?,'F','J','Sum','Zone Timestep',NULL)",(i,key))
            self.db.executemany('INSERT INTO ReportData VALUES(?,?,10)',[(i,t+1) for t in range(48)])
        self.db.execute("""INSERT INTO ReportDataDictionary
              SELECT 4,0,KeyValue,Name,Units,Type,ReportingFrequency,NULL FROM ReportDataDictionary
              WHERE ReportDataDictionaryIndex=1""")
        self.db.execute('INSERT INTO ReportData SELECT 4,TimeIndex,Value FROM ReportData WHERE ReportDataDictionaryIndex=1')
        report=experiment.audit(self.db,1,self.c,spec)
        self.assertEqual(report['duplicates'][0]['sql_ids'],[1,4])
        self.assertTrue(report['meters'][0]['repeats_step'])
        self.assertFalse(report['meters'][0]['running_sum_matches'])
        self.assertEqual(report['meters'][0]['sum_steps'],480)
        self.assertFalse(report['automatic_acceptance'])

    def test_budget_is_local_and_bounded(self):
        engine={'engine':'0'*64}
        low=costs.measure(self.db,self.m,self.c,engine,machine='test',run_bytes=2000000,elapsed_seconds=3,peak_gib=.2)
        high=dict(low,rows=low['rows']+100,sql_bytes=low['sql_bytes']+2100,
                  peak_gib=.3,model_digest=digest(self.preview()['model']),elapsed_seconds=4)
        def calc(n, **kwargs):
            return costs.forecast(self.m,self.c,engine,**dict(dict(machine='test',base=low,
                                  high=high,added_readings=n),**kwargs))
        self.assertEqual(calc(50)['elapsed_seconds'],3.5)
        self.assertEqual(calc(50)['sql_bytes'],low['sql_bytes']+1050)
        self.assertEqual(calc(50)['observed_peak_gib'],.3)
        self.assertIsNone(calc(50)['observed_peak_commit_gib'])
        self.assertIsNone(calc(50,high=dict(high,elapsed_seconds=2))['elapsed_seconds'])
        self.assertIsNone(calc(None)['sql_bytes'])
        self.assertIsNone(calc(120)['sql_bytes'])
        for args in [dict(machine='other'),dict(high=low),dict(high=dict(high,elapsed_seconds=float('inf')))]:
            with self.assertRaises(ValueError):
                calc(1,**args)
        self.c['dependencies']['test.epw']='a'*64
        with self.assertRaises(ValueError):
            calc(1)


if __name__ == '__main__':
    unittest.main()
