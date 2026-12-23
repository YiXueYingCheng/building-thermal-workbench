"""Selected-source explanations. No file-backed workbench, model generation or solver."""
from contextlib import closing, nullcontext
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock, patch

import recording_reference as rr

BATCH = 'batch_'+'1'*32
MONTHLY = 'monthly_period_v1'
TEMPLATES = ('W00', 'FIXED_COOL_LOW7')
GEOMETRY = ('Zone', 'BuildingSurface:Detailed', 'FenestrationSurface:Detailed')


def scenario(template=None, period=(7, 1, 7, 1), step=5, contract=MONTHLY):
    if template:
        path = Path(__file__).resolve().parents[1]/'examples'/'drawing26'/'template'/(template+'.epJSON')
        # Read actual counts from unchanged templates. Only time metadata is hypothetical.
        model = json.loads(path.read_bytes())
    else:
        model = {'Zone': {'Z': {}}, 'BuildingSurface:Detailed': {'W': {'surface_type': 'Wall'}},
                 'RunPeriod': {'R': {}}, 'Timestep': {'T': {}}}
    next(iter(model['Timestep'].values()))['number_of_timesteps_per_hour'] = 60//step
    next(iter(model['RunPeriod'].values())).update(zip(
        ('begin_month','begin_day_of_month','end_month','end_day_of_month'),period))
    case = dict(mode='controlled', period=list(period), step_minutes=step, city='示例地点',
                output_contract=contract)
    return model, case


def selected(model, case, freqs=('Monthly',), sample=None, review=False, index=0):
    """Use the production handler and SQL projection. Stub private files and cost evidence."""
    record = dict(id='fixture', revision=1)
    plan = dict(record_id='fixture', revision=1, output_contract=case['output_contract'],engine_files={})
    raw = dict(status='passed', elapsed_seconds=1.5)
    info = dict(view_token='token', summary_sha256='b'*64, review_info=review)
    frozen = (None,case,record,plan,dict(status='passed'),None,'token')
    path = Mock()
    path.is_file.return_value = bool(sample)
    trial = dict(estimate=dict(total_readings=864), variable_profile=dict(calibration='good'),
                 cost=dict(exact_trial=True, elapsed_seconds=3.25,run_bytes=524288,peak_gib=.1))
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE ReportDataDictionary(ReportingFrequency, IsMeter, ScheduleName, '
                   'Type, Name, KeyValue, Units, TimestepType)')
        db.executemany("INSERT INTO ReportDataDictionary VALUES(?,0,NULL,'Avg','Air','Z','C','Zone')",
                       [(f,) for f in freqs])
        with (patch.object(rr,'source',return_value=nullcontext((db,raw,None,info))) as src,
              patch.object(rr,'registered_input',return_value=frozen),
              patch.object(rr,'frozen_model',return_value=model),
              patch.object(rr,'main_requests',return_value=[dict(variable_name='Air')]),
              patch.object(rr,'prepare',side_effect=ValueError),
              patch.object(rr.samples,'_path',return_value=path) as lookup,
              patch.object(rr.samples,'prepare',return_value=trial) as calibrate,
              patch.object(rr,'read_json',return_value=dict(checksum='bad' if sample=='bad' else 'good')),
              patch.object(rr.variable_retention,'describe',
                           return_value=None if sample=='sample_only' else dict(state=sample))):
            result = rr.reference(Path('.'), record, BATCH, str(index))
            src.assert_called_once_with(Path('.'),BATCH,index)
            if result.get('blocked') or result.get('derived'):
                lookup.assert_not_called()
            if not sample:
                calibrate.assert_not_called()
            return result


def examples():
    data = {}
    for t in TEMPLATES:
        for n in (1,2):
            data[t+str(n)] = selected(*scenario(t,(7,1,7,n),15))
    for name, start, step in [('july',1,5),('partial',2,5),('ten',1,10)]:
        data[name] = selected(*scenario(period=(7,start,7,31),step=step))
    for freq in ('Daily','Hourly','Zone Timestep'):
        model, case = scenario()
        if freq=='Hourly':
            case['wall_observations'] = dict(frequency='Hourly',points=[dict(wall='W')])
        data[freq] = selected(model, case, ('Monthly',freq))
    for name in ('saved','held','bad','sample_only'):
        data[name] = selected(*scenario(), sample=name)
    data['hourly-main'] = selected(*scenario(contract='timeseries_hourly_v1'), ('Hourly',))
    data['daily-main'] = selected(*scenario(contract='timeseries_daily_v1'), ('Daily',))
    data['multi'] = selected(*scenario(), index=1, sample='saved')
    return data


class ScopeTests(unittest.TestCase):
    def test_templates_independent_of_duration(self):
        for t in TEMPLATES:
            for n in (1,2):
                with self.subTest(model=t,days=n):
                    model, case = scenario(t,(7,1,7,n),15)
                    result = selected(model,case)
                    check = result['full_check']
                    self.assertEqual(check['window'],'short')
                    self.assertIn('缩短时段也无效', result['blocked'])
                    self.assertNotIn('另选短例',result['blocked'])
                    self.assertEqual(check['geometry'], {
                        'zones':dict(count=11,limit=8,ok=False),
                        'surfaces':dict(count=82,limit=60,ok=False),
                        'windows':dict(count=29,limit=60,ok=True)})

    def test_geometry_parity_with_executor(self):
        for i, limit in enumerate((8,60,60)):
            for n in (0,limit,limit+1):
                model, case = scenario()
                model[GEOMETRY[i]] = {str(x): {} for x in range(n)}
                if n>limit or (i==0 and n==0):
                    with self.assertRaises(ValueError):
                        rr.samples.vo.scope(model,case)
                else:
                    self.assertGreater(rr.samples.vo.scope(model,case),0)
                result = selected(model,case)
                self.assertEqual('blocked' in result, n>limit or (i==0 and n==0))

    def test_calendars_and_points(self):
        for step,period,window in [(5,(7,1,7,31),'month'),(10,(7,1,7,31),'blocked'),
                                   (5,(7,2,7,31),'blocked'),(5,(7,2,8,1),'blocked'),
                                   (1,(7,1,7,3),'short'),(1,(7,1,7,4),'blocked'),
                                   (5,(7,1,7,7),'short'),(5,(7,1,7,8),'blocked')]:
            with self.subTest(step=step,period=period):
                result = selected(*scenario(period=period,step=step))
                self.assertEqual(result['full_check']['window'],window)
                self.assertEqual('blocked' in result,window=='blocked')

    def test_main_and_hourly_probe_preserved(self):
        model, case = scenario()
        case['wall_observations'] = dict(frequency='Hourly',points=[dict(wall='W')])
        before = deepcopy((model,case))
        r = selected(model,case,('Monthly','Hourly'))
        self.assertTrue(r['full_check']['hourly_probe'])
        self.assertIn('逐时',r['blocked'])
        self.assertEqual(r['contract'],MONTHLY)
        self.assertEqual(r['detail'],24)
        self.assertEqual(r['additional']['Hourly'],0)
        self.assertEqual((model,case),before)
        for f,kind in [('Daily','daily'),('Hourly','hourly')]:
            r = selected(*scenario(contract='timeseries_'+kind+'_v1'),(f,))
            self.assertTrue(r['blocked'])
            self.assertFalse(r['full_check']['hourly_probe'])
        for kind in ('timeseries_timestep_v1', 'envelope_probes_v1'):
            original = scenario(contract=kind)
            self.assertNotIn('blocked',selected(*original,('Zone Timestep','Monthly','Run Period')))
            self.assertIn('逐时',selected(*original,('Zone Timestep','Hourly'))['blocked'])
            self.assertIn('逐日',selected(*original,('Zone Timestep','Daily'))['blocked'])

    def test_combined_failures_and_meters(self):
        r = selected(*scenario('W00',(7,2,7,31)), ('Daily','Hourly'))
        for word in ('规模','时段','逐日','逐时'):
            self.assertIn(word,r['blocked'])
        model, case = scenario()
        model['Output:Meter'] = {'meter':{}}
        self.assertIn('表计',selected(model,case)['blocked'])

    def test_unknown_is_not_success(self):
        model, case = scenario()
        self.assertIn('note',selected(model,case,()))
        with self.assertRaises(ValueError):
            selected(model,case,review=True)
        self.assertNotIn('variables', selected(model,case)['resources'])
        self.assertIn('note',selected(model,case,sample='bad'))
        for kind in ('saved','held'):
            result = selected(model,case,sample=kind)
            self.assertEqual(result['retention']['state'],kind)
            self.assertEqual(result['resources']['variables']['method'],'measured')
        case['variable_profile']={'schema':2}
        self.assertTrue(selected(model,case)['derived'])

    def test_frozen_identity_stays_mandatory(self):
        model,case = scenario()
        model['Timestep']['T']['number_of_timesteps_per_hour'] = 6
        self.assertIn('不一致',selected(model,case)['blocked'])
        model,case = scenario()
        case['physical_digest'] = 'wrong'
        self.assertIn('物理内容不一致',selected(model,case)['blocked'])
