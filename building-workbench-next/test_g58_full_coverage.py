"""Use the real full-variable verifier on synthetic SQLite memory, no service or files."""
from contextlib import ExitStack
from datetime import date
from hashlib import sha256
from pathlib import Path
import json
import sqlite3
import unittest
from unittest.mock import patch

from foundation import digest
import g58_actual as inventory
import g58_full_coverage as full
import variable_outputs as vo


class FullCoverageTests(unittest.TestCase):
    def setUp(self):
        self.db = db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE Simulations(NumTimestepsPerHour,EnergyPlusVersion);
        INSERT INTO Simulations VALUES(2,'EnergyPlus, Version Test, YMD=1');
        CREATE TABLE EnvironmentPeriods(EnvironmentPeriodIndex,EnvironmentType);
        INSERT INTO EnvironmentPeriods VALUES(5,3);
        CREATE TABLE Time(TimeIndex INTEGER PRIMARY KEY,IntervalType,EnvironmentPeriodIndex,WarmupFlag,
                          SimulationDays,Month,Day,Hour,Minute,Interval,Year);
        INSERT INTO Time VALUES(49,3,5,0,1,1,31,24,0,44640,2025),(50,4,5,0,1,1,1,24,0,1440,2025);
        CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex INTEGER PRIMARY KEY,
                IsMeter,ReportingFrequency,Name,KeyValue,Units,Type,TimestepType,ScheduleName);
        INSERT INTO ReportDataDictionary VALUES
        (11,0,'Zone Timestep','Zone Mean Air Temperature','Z','C','Avg','Zone',NULL),
        (15,0,'Zone Timestep','Zone Air Relative Humidity','Z','%','Avg','Zone',NULL),
        (21,0,'Zone Timestep','Zone Ideal Loads Supply Air Sensible Heating Energy','I','J','Sum','HVAC',NULL),
        (27,0,'Monthly','Zone Ideal Loads Supply Air Sensible Heating Energy','I','J','Sum','HVAC',NULL),
        (33,0,'Run Period','Zone Mean Air Temperature','Z','C','Avg','Zone',NULL);
        CREATE TABLE ReportData(ReportDataIndex INTEGER PRIMARY KEY,ReportDataDictionaryIndex,TimeIndex,Value);
        """)
        db.executemany("INSERT INTO Time VALUES(?,-1,5,0,1,1,1,?,?,30,2025)",
                       [(i, *divmod(30*i, 60)) for i in range(1,49)])
        db.executemany("INSERT INTO ReportData VALUES(NULL,?,?,?)",
                       [(k,t,v) for t in range(1,49) for k,v in [(11,19.),(15,68.),(21,3.)]]
                       + [(27,49,144.),(33,50,19.)])
        self.model = {'Zone': {'Z': {}}, 'Timestep': {'t': {'number_of_timesteps_per_hour': 2}},
                      'RunPeriod': {'r': dict(begin_month=1,begin_day_of_month=1,end_month=1,end_day_of_month=1)}}
        self.case = dict(mode='controlled', identity='b'*64, model_sha256=digest(self.model), site_id='site',
                         period=[1,1,1,1], step_minutes=30)
        self.folder = Path.cwd()/'runs'/('e'*32)
        self.index_path = self.folder/'variable-index.json'
        self.sql_path = self.folder/'run/eplusout.sql'
        self.freeze()

    def freeze(self):
        # Exercise the same slot checks and serialised index fields as execution_results.verify.
        db = self.db
        base = vo.inspect_sql(db,5,self.case)
        profile = dict(model=digest(self.model), calibration='c'*64, layout=base['layout'],
                       version=base['version'], original=base['original'],
                       estimate=dict(total_series=3,total_readings=144,all_rows=146,points_per_series=48,step_minutes=30))
        self.case['variable_profile'] = profile
        report = vo.verify(db,5,self.case,self.model)
        checksum = sha256(db.serialize()).hexdigest()
        self.source = dict(registered_status='passed',source_attempt='attempt_'+'e'*32,sql_sha256=checksum,
                           **{k:self.case[k] for k in ('period','step_minutes','identity','site_id','model_sha256')})
        self.index = dict(schema=1, identity=self.case['identity'], model_sha256=self.case['model_sha256'],
                          sql_sha256=checksum, environment=5, series=report.pop('series_index'))
        self.raw = dict(mode='controlled', status='passed', variable_outputs=report, attempt=self.source['source_attempt'],
                        identity=self.case['identity'],site_id='site',period=[1,1,1,1],step_minutes=30,
                        artifacts={str(self.sql_path):checksum},
                        checks=dict(sqlite_quick_check='ok',process_exit_zero=True,err_end_success=True,
                                    full_period=True,monthly_reconciliation=True))
        self.sign_index()

    def sign_index(self):
        self.data = json.dumps(self.index,ensure_ascii=False,indent=2).encode()
        h = sha256(self.data).hexdigest()
        self.raw['artifacts'][str(self.index_path)] = h
        self.raw['variable_outputs'].update(index_file=self.index_path.name,index_sha256=h,calibration='c'*64)

    def read(self, *, moving=False):
        queries = []
        stamp = (len(self.data), 5)
        with ExitStack() as stack:
            # Simulate only read-only storage paths. The original outer _source verifies SQL bytes.
            stack.enter_context(patch.object(full.output_storage,'result_folder',return_value=self.folder))
            stack.enter_context(patch.object(full.tl,'path_checked',side_effect=lambda root,p: Path(p)))
            stack.enter_context(patch.object(full.tl,'stamp',side_effect=[stamp,stamp,None if moving else stamp]))
            stack.enter_context(patch.object(Path, 'read_bytes', return_value=self.data))
            self.db.set_trace_callback(queries.append)
            stack.callback(self.db.set_trace_callback, None)
            rows = inventory.results._canonical_rows(full.tl.dictionary(self.db,self.raw))
            result = inventory._report(self.db, self.case, self.source.copy(), self.model, [date(2025,1,1)],
                                       rows,self.raw,root=self.folder.parent.parent,env=5)
        self.assertFalse(any(q.strip().lower().endswith(' from reportdata') for q in queries))
        self.queries = queries
        json.dumps(result,allow_nan=False)
        return result

    def pending(self):
        result = self.read()
        self.assertEqual(result['source']['coverage']['method'],'pending')
        self.assertTrue(result['warnings'])
        self.assertEqual(result['counts']['direct'],0)
        self.assertEqual(result['source']['coverage']['unconfirmed'], len(result['rows']))
        self.assertTrue(all(r['actual'] is None and r['status']=='partial' and r['pending'] and not r['aggregate_to']
                            for r in result['rows']))
        self.assertFalse(any(' from reportdata ' in q.lower() for q in self.queries))

    def test_reuse_only_proven_slots_still_seek_physical_metrics(self):
        result = self.read()
        self.assertEqual(result['source']['coverage']['method'],'verified_index')
        self.assertEqual(result['counts']['direct'],5)
        self.assertEqual([r['actual'] for r in result['rows']],[48,48,48,1,1])
        self.assertTrue(any('r.ReportDataIndex=' in q for q in self.queries))
        self.assertTrue(any('ReportDataIndex DESC LIMIT 2' in q for q in self.queries))

    def test_bad_index_digest_or_missing_file(self):
        self.data += b' '
        self.pending()
        with patch.object(full,'_index',side_effect=FileNotFoundError()):
            self.pending()

    def test_no_receipts_no_automatic_scan(self):
        for target, key in [(self.case,'variable_profile'),(self.raw,'variable_outputs'),
                            (self.raw['variable_outputs'],'index_sha256'), (self.raw['checks'],'full_period')]:
            with self.subTest(key=key), patch.dict(target):
                target.pop(key)
                self.pending()

    def test_changed_identity_environment_or_raw_id_even_with_resigned_index(self):
        for k, v in [('identity','X'),('model_sha256','X'),('sql_sha256','X'),('environment',7),('schema',2)]:
            with self.subTest(k=k), patch.dict(self.index,{k:v}):
                self.sign_index()
                self.pending()
        self.index['series'][0]['sql_id'] = 12
        self.sign_index()
        self.pending()

    def test_changed_plan_counts_layout_and_result(self):
        profile = self.case['variable_profile']
        report = self.raw['variable_outputs']
        for target, key, value in [(report,'layout','wrong'), (report,'version','old'),(report,'points',47),
                (report,'readings',143),(report,'total_rows',144),(report,'series',2),
                (profile['estimate'],'total_series',4),(profile['estimate'],'all_rows',144),
                (profile,'calibration','x'), (profile,'model','x'), (profile,'original',{}),
                (self.raw,'step_minutes',5),(self.raw,'attempt','other'),(self.raw,'period',[1,2,1,2]),
                (self.source,'sql_sha256','z'*64),(self.raw['artifacts'],str(self.index_path),'y'*64)]:
            with self.subTest(key=key), patch.dict(target,{key:value}):
                self.pending()

    def test_physical_limits_not_covered_by_finite_proof(self):
        self.db.execute('UPDATE ReportData SET Value=104 WHERE TimeIndex=1 AND ReportDataDictionaryIndex=15')
        self.db.execute('UPDATE ReportData SET Value=-3 WHERE TimeIndex=2 AND ReportDataDictionaryIndex=21')
        self.db.execute('UPDATE ReportData SET Value=-2 WHERE ReportDataDictionaryIndex=27')
        self.freeze()  # finite, slot-complete; still invalid for G58
        rows = self.read()['rows']
        self.assertEqual([(r['dictionary_ids'][0],r['actual']) for r in rows if r['status']=='partial'],
                         [(15,47),(21,47),(27,0)])

    def test_reordering_cannot_misread_another_variable(self):
        self.db.execute('UPDATE ReportData SET ReportDataIndex=999 WHERE ReportDataIndex=5')
        self.freeze()
        rows = self.read()['rows']
        self.assertEqual((rows[1]['dictionary_ids'],rows[1]['status'],rows[1]['actual']),([15],'partial',None))
        self.assertEqual(rows[0]['status'],'direct')
        self.assertIsNone(rows[3]['actual'])  # monthly row no longer in the suffix

    def test_index_changes_during_snapshot(self):
        with self.assertRaisesRegex(ValueError,'变化'):
            self.read(moving=True)

    def test_time_errors_are_not_hidden_by_receipt(self):
        with patch.object(inventory.check, '_clock', side_effect=ValueError('错位')):
            result = self.read()
            self.assertTrue(all(r['status']=='partial' and r['actual'] is None for r in result['rows']))

    def test_dictionary_changed_outside_step_index(self):
        self.db.execute("UPDATE ReportDataDictionary SET Units='K' WHERE ReportingFrequency='Run Period'")
        self.pending()

    def test_orphan_index_no_scan_or_pass(self):
        del self.raw['variable_outputs']
        del self.case['variable_profile']
        self.pending()

    def test_same_number_of_rows_does_not_prove_clock(self):
        self.db.execute('UPDATE Time SET Hour=1 WHERE TimeIndex=48')
        result = self.read()
        self.assertEqual(result['source']['coverage']['unconfirmed'], 3)
        self.assertEqual(result['counts']['direct'], 2)
        self.assertTrue(all(r['actual'] is None for r in result['rows'][:3]))

    def test_discontinuous_offsets_do_not_replace_ids(self):
        with patch.object(full.tl, '_step_offsets', return_value=None):
            result = self.read()
            self.assertEqual(result['source']['coverage']['unconfirmed'], 2)
            self.assertEqual(result['counts']['direct'], 3)
            self.assertEqual([r['actual'] for r in result['rows']], [48,None,None,1,1])

    def test_retained_trial_requires_the_calibration_sql(self):
        self.raw['retained_trial'] = dict(calibration='c'*64)
        self.case['variable_profile']['reference_sql'] = 'f'*64
        self.pending()
        self.case['variable_profile']['reference_sql'] = self.source['sql_sha256']
        self.assertEqual(self.read()['counts']['direct'],5)


if __name__ == '__main__':
    unittest.main()
