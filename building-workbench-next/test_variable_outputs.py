"""G23 non-meter guardrails. In-memory SQL only; never run an engine."""
from copy import deepcopy
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory

from execution_inputs import ROOT, code_hashes, execution_revision
from foundation import digest, read_json
from output_reuse import _compatible_codes
from test_output_tiers import sample, populate
import variable_samples as vs
import variable_outputs as vo
import probe_planning


REF = dict(batch='batch_'+'2'*32,index=0,sha256='a'*64)
AMPLE = dict(available_gib=4,commit_available_gib=4)
TELEMETRY = dict(sql_bytes=800,run_bytes=900,peak_run_bytes=1000,elapsed_seconds=.3,
                 peak_gib=.35,peak_commit_gib=.39)
CARBON = 'Environmental Impact Total CO2 Emissions Carbon Equivalent Mass'


def profile():
    return dict(schema=2,device=vo.device(),sample=TELEMETRY,allowance=vo.allowance(TELEMETRY))


def fixture():
    model,case=sample()
    case.update(identity='b'*64,site_id='one',weather='w',dependencies={'w':'a'*64})
    model['Output:Variable'].pop('hour')
    return model,case


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.m,self.c=fixture()
        self.data=('! Program Version,EnergyPlus, Version Test, YMD=1\n'
                   'Output:Variable,*,Zone Mean Air Temperature,hourly; !- Zone Average [C]\n'
                   'Output:Variable,*,Surface Outside Face Temperature,hourly; !- Zone Average [C]\n'
                   f'Output:Variable,*,{CARBON},hourly; !- HVAC Sum [kg]\n').encode()

    def plan(self):
        return vs._preview(self.m,self.c,self.data,'EnergyPlus, Version Test')

    def test_only_add_verified_requests(self):
        baseline=deepcopy(self.m)
        spec=self.plan()
        self.assertEqual(vs._exclude_unavailable(spec,self.m),[CARBON])
        self.assertEqual(len(spec['added']),1)
        self.assertEqual(self.m,baseline)
        for k,v in baseline['Output:Variable'].items():
            self.assertEqual(spec['model']['Output:Variable'][k],v)
        self.assertFalse(any(k.startswith('Output:Meter') for k in spec['model']))

    def test_explicit_factors_and_no_implicit_deletion(self):
        self.m['Output:Variable']['original']['variable_name']=CARBON
        with self.assertRaisesRegex(ValueError,'原模型'):
            vs._exclude_unavailable(self.plan(),self.m)
        self.m.update(FuelFactors={'f':{}},EnvironmentalImpactFactors={'e':{}})
        self.assertEqual(vs._exclude_unavailable(self.plan(),self.m),[])

    def test_limits_and_boundary(self):
        self.c['period'][-1]=2
        self.m['RunPeriod']['Period']['end_day_of_month']=2
        self.m['Timestep']['t']['number_of_timesteps_per_hour']=30
        self.c['step_minutes']=2
        self.m['Zone'].update({str(n):{} for n in range(6)})
        self.assertEqual(vo.scope(self.m,self.c),2160)
        self.m['Zone']['extra']={}
        with self.assertRaises(ValueError): self.plan()
        del self.m['Zone']['extra']
        self.m['Timestep']['t']['number_of_timesteps_per_hour']=60
        self.c['step_minutes']=1
        self.assertEqual(self.plan()['estimate']['points_per_series'],4320)
        self.c['period'][-1]=3
        self.m['RunPeriod']['Period']['end_day_of_month']=3
        with self.assertRaisesRegex(ValueError,'最多 3 天'): self.plan()
        self.m['Timestep']['t']['number_of_timesteps_per_hour']=1
        self.c['step_minutes']=60
        self.c['period'][-1]=7
        self.m['RunPeriod']['Period']['end_day_of_month']=7
        with self.assertRaisesRegex(ValueError,'最多 7 天'): self.plan()

    def test_window_is_bounded_by_days_and_steps(self):
        for minutes,days,allowed in ((1,3,True),(1,4,False),(2,6,True),(2,7,False),
                                     (3,7,True),(5,7,True),(5,8,False),(60,8,False)):
            with self.subTest(minutes=minutes,days=days):
                self.c.update(period=[7,19,7,18+days],step_minutes=minutes)
                self.m['RunPeriod']['Period'].update(begin_month=7,begin_day_of_month=19,
                                                     end_month=7,end_day_of_month=18+days)
                self.m['Timestep']['t']['number_of_timesteps_per_hour']=60//minutes
                if allowed:
                    self.assertEqual(self.plan()['estimate']['points_per_series'],days*1440//minutes)
                else:
                    with self.assertRaisesRegex(ValueError,'原算例共'):self.plan()

    def test_meter_missing_rdd_and_scope(self):
        for section in ('Output:Meter','Output:Meter:Cumulative','Output:Meter:MeterFileOnly'):
            with self.assertRaises(ValueError): vo.scope(dict(self.m,**{section:{}}),self.c)
        for rdd in (b'',self.data+b'Output:Meter,F,hourly; !- [J]\n',self.data.replace(b'Test',b'Other')):
            with self.assertRaises(ValueError): vs._preview(self.m,self.c,rdd,'EnergyPlus, Version Test')
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,'缺少本机'):
                vs.prepare(Path(tmp),REF,self.m,self.c,{}, {})
            self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_injection_and_confirmation(self):
        for changes in (dict(points=[]),dict(dictionary='mine'),dict(confirmed=1),dict(rdd_sha256='0'*64)):
            with self.assertRaises(ValueError):
                probe_planning.resolve(ROOT,None,dict(tier='variables',source=REF,**changes),prepare=True)

    def test_layout_filter_keeps_duplicate_objects(self):
        labels=[(vo.FREQ,'A','B','C','Avg','Zone')]*2+[(vo.FREQ,CARBON,'Site','kg','Sum','System')]
        got=vs._project(dict(labels=labels,series=3,series_index=[dict(name=k[1]) for k in labels],
                            original={'step':[]},duplicates=[dict(name='A')]),[CARBON])
        self.assertEqual(got,dict(series=2,excluded_series=1,duplicate_groups=1,layout=digest(labels[:2])))


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.m,self.c=fixture()
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        populate(self.db,[dict(name='A',key='Z',statistic='Avg',frequency=vo.FREQ,unit='C')])
        self.db.executescript("""
            ALTER TABLE ReportDataDictionary ADD COLUMN TimestepType TEXT DEFAULT 'Zone';
            INSERT INTO Time VALUES(49,1,1,31,24,0,1440,3,1,0);
            INSERT INTO Time VALUES(50,2,2,1,24,0,1440,3,1,0);
            INSERT INTO Time VALUES(51,2,2,1,24,0,2880,4,1,0);
            INSERT INTO ReportDataDictionary VALUES(2,0,'Z','A','C','Avg','Monthly',NULL,'Zone');
            INSERT INTO ReportDataDictionary VALUES(3,0,'Z','A','C','Avg','Run Period',NULL,'Zone');
            INSERT INTO ReportData VALUES(2,49,10),(2,50,20),(3,51,15);
        """)
        self.old=vo.inspect_sql(self.db,1,self.c)['original']
        for i in (4,5):
            self.db.execute("INSERT INTO ReportDataDictionary VALUES(?,0,'Z','B','W','Avg','Zone Timestep',NULL,'Zone')",(i,))
            self.db.executemany('INSERT INTO ReportData VALUES(?,?,?)',[(i,t,i+t) for t in range(1,49)])
        self.expected=vo.inspect_sql(self.db,1,self.c,original=self.old)
        self.db.commit()

    def read(self):
        return vo.inspect_sql(self.db,1,self.c,original=self.old,expected=self.expected)

    def test_main_months_are_checked_both_ways_after_append(self):
        self.c['output_contract']='timeseries_timestep_v1'
        model = {'Output:Variable': {
            f:dict(variable_name='A', key_value='Z', reporting_frequency=f)
            for f in ('Monthly','Timestep')}}
        self.db.execute('UPDATE ReportData SET Value=0 WHERE ReportDataDictionaryIndex IN (2,3)')
        self.db.execute('DELETE FROM ReportData WHERE ReportDataDictionaryIndex IN (4,5)')
        self.db.execute('DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (4,5)')
        baseline = vo.inspect_sql(self.db,1,self.c,model=model)
        self.assertEqual(baseline['time_detail']['series_count'],1)
        self.db.execute("INSERT INTO ReportDataDictionary VALUES(4,0,'W','B','W','Avg','Zone Timestep',NULL,'Zone')")
        self.db.executemany('INSERT INTO ReportData VALUES(4,?,?)',[(j,j) for j in range(1,49)])
        result=vo.inspect_sql(self.db,1,self.c,model=model,original=baseline['original'])
        self.assertEqual(result['series'],2)
        self.assertEqual(result['time_detail'],baseline['time_detail'])
        self.db.execute('UPDATE ReportData SET Value=CASE WHEN TimeIndex=49 THEN 1 ELSE -1 END WHERE ReportDataDictionaryIndex=2')
        self.db.execute('DELETE FROM ReportData WHERE ReportDataDictionaryIndex=4')
        self.db.execute('DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=4')
        with self.assertRaisesRegex(ValueError,'月度汇总不一致'):
            vo.inspect_sql(self.db,1,self.c,model=model)

    def test_wildcard_check_honours_the_original_summary_before_trial(self):
        self.c['output_contract']='timeseries_timestep_v1'
        self.db.execute('DELETE FROM ReportData WHERE ReportDataDictionaryIndex IN (4,5)')
        self.db.execute('DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (4,5)')
        self.db.execute('UPDATE ReportData SET Value=0 WHERE ReportDataDictionaryIndex IN (2,3)')
        model={'Output:Variable':{f:dict(variable_name='A',key_value='*',reporting_frequency=f)
                                  for f in ('Monthly','Timestep')}}
        receipt=vs.inspect_original(self.db,1,self.c,model,{})['time_detail']
        self.assertEqual(receipt['series_count'],1)
        vs.inspect_original(self.db,1,self.c,model,dict(time_detail=receipt))
        for wrong in (dict(series_count=2),dict(points_per_series=49),dict(frequency='Hourly')):
            with self.assertRaisesRegex(ValueError,'原批次登记不符'):
                vs.inspect_original(self.db,1,self.c,model,dict(time_detail=wrong))

    def test_missing_wall_not_hidden_by_another_object_or_by_total_counts(self):
        self.c['output_contract']='timeseries_timestep_v1'
        self.db.executescript("""
            DELETE FROM ReportData WHERE ReportDataDictionaryIndex IN (4,5);
            DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (4,5);
            INSERT INTO ReportDataDictionary VALUES(6,0,'S2','A','C','Avg','Monthly',NULL,'Zone');
            INSERT INTO ReportDataDictionary VALUES(7,0,'S2','A','C','Avg','Run Period',NULL,'Zone');
            INSERT INTO ReportData VALUES(6,49,0),(6,50,0),(7,51,0);
        """)
        with self.assertRaisesRegex(ValueError,'对象或指标不齐'):
            vo.inspect_sql(self.db,1,self.c)
        self.db.execute('DELETE FROM ReportData WHERE ReportDataDictionaryIndex IN (6,7)')
        self.db.execute('DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (6,7)')
        model={'Output:Variable':{f:dict(variable_name='A',key_value='S2',reporting_frequency=f)
                                 for f in ('Monthly','Timestep')}}
        with self.assertRaisesRegex(ValueError,'逐步对象或指标缺失'):
            vo.inspect_sql(self.db,1,self.c,model=model)

    def test_only_identical_new_series_have_one_query_entry(self):
        self.c['output_contract']='timeseries_timestep_v1'
        self.assertNotIn('identical_series', self.read())
        self.db.execute('UPDATE ReportData SET Value=Value-1 WHERE ReportDataDictionaryIndex=5')
        full=self.read()
        self.assertEqual(full['distinct_series'],2)
        self.assertEqual(full['distinct_readings'],96)
        self.assertEqual(full['readings'],144)
        view=vo.distinct_series(full['series_index'], full)
        self.assertEqual([x['sql_id'] for x in view],[1,4])
        self.assertEqual(view[1]['source_sql_ids'],[4,5])
        self.assertEqual(len(full['series_index']),3)
        self.db.execute('UPDATE ReportData SET Value=Value+0.001 WHERE ReportDataDictionaryIndex=5 AND TimeIndex=48')
        self.assertNotIn('identical_series', self.read())
        self.db.execute('UPDATE ReportData SET Value=Value-0.001 WHERE ReportDataDictionaryIndex=5 AND TimeIndex=48')
        self.db.execute("ALTER TABLE ReportDataDictionary ADD COLUMN IndexGroup TEXT DEFAULT 'Group1'")
        self.db.execute("UPDATE ReportDataDictionary SET IndexGroup='Group2' WHERE ReportDataDictionaryIndex=5")
        self.assertNotIn('identical_series', self.read())
        with self.assertRaises(ValueError):
            vo.distinct_series(full['series_index'],dict(identical_series=[dict(ids=[1,4],sha256='a'*64)]))

    def test_timestep_originals_never_coalesced(self):
        self.c['output_contract']='timeseries_timestep_v1'
        self.db.execute("INSERT INTO ReportDataDictionary VALUES(6,0,'Z','A','C','Avg','Zone Timestep',NULL,'Zone')")
        self.db.execute('INSERT INTO ReportData SELECT 6,TimeIndex,Value FROM ReportData WHERE ReportDataDictionaryIndex=1')
        with self.assertRaisesRegex(ValueError,'原逐步输出缺失或同名'):
            vo.inspect_sql(self.db,1,self.c,original=self.old)

    def test_new_database_ids_and_duplicates(self):
        for table in ('ReportDataDictionary','ReportData'):
            self.db.execute('UPDATE '+table+' SET ReportDataDictionaryIndex=ReportDataDictionaryIndex+15')
        report=self.read()
        self.assertEqual(report['duplicates'],[dict(name='B',key='Z',sql_ids=[19,20])])
        self.assertEqual(report['readings'],144)
        self.assertEqual(report['total_rows'],147)
        self.assertEqual(report['original']['readings'],51)

    def test_missing_duplicate_nonfinite_and_changed_original(self):
        for sql in ('DELETE FROM ReportData WHERE TimeIndex=17 AND ReportDataDictionaryIndex=5',
                    'INSERT INTO ReportData VALUES(5,3,9)',
                    'UPDATE ReportData SET Value=NULL WHERE TimeIndex=13',
                    'UPDATE ReportData SET Value=1e301 WHERE TimeIndex=2',
                    'UPDATE ReportData SET Value=90 WHERE TimeIndex=49',
                    'UPDATE ReportData SET Value=2 WHERE TimeIndex=2 AND ReportDataDictionaryIndex=1',
                    'UPDATE Time SET Day=23 WHERE TimeIndex=21'):
            with self.subTest(sql=sql),self.assertRaises(ValueError):
                self.db.execute(sql)
                self.read()
            self.db.rollback()

    def test_dictionary_drift_or_meter(self):
        for value in ("IsMeter=1","KeyValue='OTHER'","Type='Sum'","Units='kg'","Name='Missing'",
                      "ReportingFrequency='Hourly'","ScheduleName='limited'"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.db.execute('UPDATE ReportDataDictionary SET '+value+' WHERE ReportDataDictionaryIndex=4')
                self.read()
            self.db.rollback()
        self.db.execute("UPDATE Simulations SET EnergyPlusVersion='other'")
        with self.assertRaises(ValueError):self.read()

    def test_bound_model(self):
        p=dict(profile(),model=digest(self.m),estimate=dict(points_per_series=48,total_series=3,total_readings=144))
        c=dict(self.c,variable_profile=p)
        vo.validate(c,self.m)
        with self.assertRaises(ValueError): vo.validate(c,dict(self.m,extra=1))
        with self.assertRaises(ValueError): vo.validate(dict(c,variable_profile=dict(p,schema=1)),self.m)


class RetainedIndexTests(unittest.TestCase):
    def setUp(self):
        from foundation import sha, write_json
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root/'runs'/'trial'/'variable-index.json'
        self.model, self.case = fixture()
        self.sql = 'c'*64
        self.profile = dict(schema=2, model=digest(self.model), reference_sql=self.sql,
                            calibration='d'*64, version='Test', layout='e'*64, original={},
                            estimate=dict(points_per_series=48, total_series=2, total_readings=96, all_rows=98))
        self.case.update(model_sha256=digest(self.model), variable_profile=deepcopy(self.profile))
        self.index = dict(schema=1, identity=self.case['identity'], model_sha256=digest(self.model),
                          sql_sha256=self.sql, environment=1, series=[dict(sql_id=3), dict(sql_id=7)])
        write_json(self.file,self.index,self.root)
        report = {k:self.profile[k] for k in ('layout','version','original','calibration')}
        report.update(index_file=self.file.name,index_sha256=sha(self.file),points=48,series=2,readings=96,total_rows=98)
        self.raw = dict(retained_trial=dict(source=REF,calibration=self.profile['calibration']),
                        variable_outputs=report,artifacts={str(self.file):sha(self.file)})

    def preview(self,sql=None,env=1):
        from output_reuse import _retained_index, VerifiedReader
        return _retained_index(self.root,VerifiedReader(),self.raw,self.case,self.model,
                               REF,env,sql or self.sql,self.profile)

    def test_registered_index_is_specific_to_sql_source_and_environment(self):
        self.assertEqual(self.preview(), dict(series=self.index['series'], readings=96))
        with self.assertRaises(ValueError): self.preview(sql='0'*64)
        with self.assertRaises(ValueError): self.preview(env=2)
        self.raw['retained_trial']['source'] = dict(REF,index=2)
        with self.assertRaises(ValueError): self.preview()

    def test_reject_profile_and_summary_drift(self):
        self.case['variable_profile']['layout'] = 'f'*64
        with self.assertRaises(ValueError): self.preview()
        self.case['variable_profile'] = self.profile
        self.raw['variable_outputs']['readings'] -= 1
        with self.assertRaises(ValueError): self.preview()

    def test_reject_changed_index_and_duplicate_ids(self):
        from foundation import sha, write_json
        self.index['series'][1]['sql_id'] = 3
        write_json(self.file,self.index,self.root)
        with self.assertRaises(ValueError): self.preview()
        self.raw['artifacts'][str(self.file)] = self.raw['variable_outputs']['index_sha256'] = sha(self.file)
        with self.assertRaises(ValueError): self.preview()


class GateTests(unittest.TestCase):
    def check(self,fits=True,**changes):
        with patch.object(vo.output_storage,'capacity',return_value=dict(fits=fits,target_required_bytes=9,workspace_required_bytes=8)):
            return vo.preflight(ROOT,profile(),machine=dict(AMPLE,**changes),destination={'id':'x'},
                                policy=dict(reserve_gib=2,disk_reserve_gib=5))

    def test_insufficient_ram_commit_disk_or_unknown(self):
        self.assertTrue(self.check()['allowed'])
        for options in [dict(available_gib=2.01),dict(commit_available_gib=.2),dict(available_gib=float('nan')),
                        dict(fits=False)]:
            self.assertFalse(self.check(**options)['allowed'])

    def test_invalid_reference(self):
        for bad in (dict(peak_gib=False),dict(peak_commit_gib=-1),dict(run_bytes=1),dict(peak_run_bytes=1),
                    dict(elapsed_seconds=0),dict(sql_bytes=None)):
            with self.assertRaises(ValueError):vo.allowance(dict(TELEMETRY,**bad))

    def test_inflight_storage(self):
        ordinary={'volume':'x'}
        with patch.object(vo.output_storage,'capacity',return_value=dict(fits=False)) as cap, \
             patch.object(vo.output_storage,'identity',return_value='x'),patch.object(vo.output_storage,'volume'):
            data=vo.output_storage.start_capacity(ROOT,ordinary,dict(disk_reserve_gib=5),
                [dict(job=dict(case=dict(variable_profile=profile())),folder=ROOT)],allowance=vo.profile_allowance(profile()))
            self.assertTrue(data['reason'])
            self.assertGreaterEqual(cap.call_args.args[1],320*2**20)
            self.assertGreaterEqual(cap.call_args.args[2],160*2**20)

    def test_signed_bridge(self):
        edge=read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')['variable_outputs_update']
        old={str(ROOT/k):v for k,v in edge['from'].items()}
        self.assertEqual(execution_revision(old,ROOT)['id'],edge['id'])
        a,b=dict(code_hashes=old),dict(code_hashes=code_hashes(),probe_derivation=dict(source=REF))
        self.assertTrue(_compatible_codes(a,b,REF))
        self.assertFalse(_compatible_codes(a,b,dict(REF,index=2)))
        self.assertFalse(_compatible_codes(b,a,REF))
        for key in old:
            wrong=dict(old)
            wrong[key]='0'*64
            with self.assertRaises(ValueError):execution_revision(wrong,ROOT)
            self.assertFalse(_compatible_codes(dict(a,code_hashes=wrong),b,REF))

    def test_window_bridge_only_accepts_exact_prior_and_source(self):
        edge=read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')['variable_window_update']
        old={str(ROOT/k):v for k,v in edge['from'].items()}
        self.assertEqual(execution_revision(old,ROOT)['id'],edge['id'])
        target=dict(code_hashes=code_hashes(),probe_derivation=dict(source=REF))
        self.assertTrue(_compatible_codes(dict(code_hashes=old),target,REF))
        self.assertFalse(_compatible_codes(dict(code_hashes=old),target,dict(REF,index=1)))
        for key in old:
            wrong={**old,key:'0'*64}
            with self.assertRaises(ValueError):execution_revision(wrong,ROOT)
            self.assertFalse(_compatible_codes(dict(code_hashes=wrong),target,REF))
