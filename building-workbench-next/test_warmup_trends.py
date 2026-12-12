import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from execution_failure_view import describe
from warmup_trends import case_view, classify, difference, screen
from execution_inputs import configure_warmup_record, stage_observer
from foundation import sha


class WarmupTrendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.trace = self.folder/'warmup.jsonl'
        case = dict(step_minutes=5, warmup_observer=dict(tolerance=.4, environment='Annual'))
        (self.folder/'launch.json').write_text(json.dumps(dict(case=case)))
        self.check = dict(zone='Room', measure='Min Temp', value=.7, tolerance=.4,
                          environment_kind='RunPeriod', environment='ANNUAL', days=24)

    def record(self, sequence, ended=True):
        with self.trace.open('w') as f:
            for i, v in enumerate(sequence, 1):
                row = dict(env=1, day=i, steps=12, rooms={'ROOM':[v,22],'OTHER':[16,20]})
                f.write(json.dumps(row)+'\n')
            if ended:
                f.write('{"ended":1}\n')

    def test_period_two_and_missing_or_non_temperature_evidence(self):
        self.record([15.2,14.5]*12)
        view = screen(self.folder,[self.check])
        r, = view['rows']
        self.assertEqual((view['first'],view['last'],view['ended']),(5,24,True))
        self.assertEqual((r['zone'],r['label'],r['kind']),('Room','最低温','period_two'))
        self.assertAlmostEqual(r['delta'],.7)
        self.assertEqual(r['max_two_day_delta'],0)
        for changed in (dict(value=.8),dict(days=22),dict(environment='Other'),
                        dict(environment_kind='SizingPeriod'),dict(measure='Max Heat Load'),
                        dict(zone='UNKNOWN'),dict(tolerance=.2)):
            self.assertFalse(screen(self.folder,[dict(self.check,**changed)])['rows'])

    def test_shrinking_damped_irregular_and_short_histories(self):
        for values in ([100*.95**i for i in range(20)],
                       [20+(-1)**i*2*.95**i for i in range(20)]):
            self.assertEqual(classify(values,.4)['kind'],'shrinking')
        for values in ([15,14]*4, [15,14,15,13]*5, list(range(20)), [15,14.9]*10):
            self.assertEqual(classify(values,.4)['kind'],'unclear')

    def test_live_skips_unfinished_day_and_requires_contiguous_days(self):
        self.record([15.2,14.5]*12,ended=False)
        with self.trace.open('a') as f:
            f.write('{"day":25')
        t=screen(self.folder)
        self.assertFalse(t['ended'])
        self.assertEqual(len(t['rows']),1)
        self.assertEqual(t['rows'][0]['kind'],'period_two')
        text=self.trace.read_text().replace('"day": 23,','"day": 20,')
        self.trace.write_text(text)
        self.assertFalse(screen(self.folder)['rows'])

    def test_old_attempt_and_bad_trace_leave_failure_unchanged(self):
        self.assertFalse(screen(self.folder,[self.check])['rows'])
        self.trace.write_text('this is not a trace\n')
        self.assertFalse(screen(self.folder,[self.check])['rows'])

    def test_live_series_survives_return_to_tolerance_and_completion(self):
        values = [16., 15.] * 6
        self.record(values, ended=False)
        t = screen(self.folder)
        self.assertEqual(len(t['rows']), 1)
        self.record(values + [15.1] * 13)
        t = screen(self.folder)
        self.assertFalse(t['rows'])
        self.assertEqual((t['first'], t['last'], t['ended']), (6,25,True))
        curves = {(s['zone'],s['label']):s['values'] for s in t['series']}
        self.assertEqual(len(curves), 4)
        self.assertEqual(curves['ROOM','最低温'], (values + [15.1] * 13)[-20:])
        self.assertNotIn('series', screen(self.folder,[self.check]))
        for status in ('running','passed','review'):
            job = dict(status=status, attempt='attempt_'+'b'*32)
            with patch('warmup_review.source',return_value=({},job)), patch('output_storage.attempt_folder',return_value=self.folder):
                view = case_view(self.folder,'batch_'+'a'*32,0)
                self.assertEqual(view['series'], t['series'])
                self.assertEqual(view['live'], status=='running')

    def test_four_metrics_and_small_load_rule(self):
        self.assertEqual(difference(400,0.0001,True),0)
        self.assertEqual(difference(20,80,True),0)
        self.assertAlmostEqual(difference(50,125,True),.2)
        self.assertAlmostEqual(difference(125,50,True),-.25)
        self.assertAlmostEqual(difference(960,1000,True),.04)
        model={'Building':{'b':{'loads_convergence_tolerance_value':.05}},'RunPeriod':{'Annual':{}}}
        settings=configure_warmup_record(model)
        self.assertEqual(len(model['Output:Variable']),3)
        self.assertEqual(settings,configure_warmup_record(model))
        self.assertEqual(len(model['Output:Variable']),3)
        (self.folder/'launch.json').write_text(json.dumps({'case':dict(step_minutes=5,warmup_observer=settings)}))
        rows=[dict(schema=2,env=1,day=i+1,steps=12,rooms={'ROOM':[18.,22.,125. if i%2 else 100.,0.]})
              for i in range(24)]
        def save():
            self.trace.write_text(''.join(json.dumps(row)+'\n' for row in rows)+'{"ended":1}\n')
        save()
        c=dict(self.check,measure='Max Heat Load',value=.2,tolerance=.05)
        r,=screen(self.folder,[c])['rows']
        self.assertEqual((r['kind'],r['previous'],r['latest'],r['means'],r['verified']),
                         ('period_two',100.,125.,[112.5,112.5],True))
        self.assertFalse(screen(self.folder,[dict(c,value=.21)])['rows'])
        self.assertFalse(screen(self.folder,[dict(c,tolerance=.04)])['rows'])
        rows[-4]['rooms']['ROOM'][2]=None
        save()
        self.assertFalse(screen(self.folder,[c])['rows'])

    def test_historical_temperature_record_and_pinned_plugin(self):
        self.record([15.2,14.5]*12)
        view=screen(self.folder,[dict(self.check,measure='Max Heat Load',tolerance=.04,value=.11)])
        self.assertFalse(view['rows'])
        self.assertIn('未保存逐日负荷峰值',view['note'])
        self.assertEqual(len(view['temperature_context']['ROOM']),20)
        pinned=self.folder/'wb_warmup.py'
        pinned.write_bytes(b'# original observer')
        codes={str(pinned):sha(pinned)}
        target=self.folder/'attempt'
        target.mkdir()
        stage_observer(target,codes,frozen_folder=self.folder)
        self.assertEqual((target/pinned.name).read_bytes(),pinned.read_bytes())
        pinned.write_bytes(b'# modified')
        with self.assertRaises(ValueError):
            stage_observer(target,codes,frozen_folder=self.folder)

    def test_engine_log_and_warmup_only_criterion(self):
        self.record([15.2,14.5]*12)
        run=self.folder/'run'
        run.mkdir()
        err=run/'eplusout.err'
        err.write_text('   ** Severe  ** CheckWarmupConvergence: Loads Initialization, Zone="Room" did not converge after 24 warmup days.\n'
                       '   **   ~~~   ** ...Environment(RunPeriod)="ANNUAL"\n'
                       '   **   ~~~   ** ..Min Temp Comparison = 0.7 vs Temperature Convergence Tolerance=0.4 - Fail Convergence\n')
        with patch('output_storage.attempt_folder',return_value=self.folder):
            job=dict(status='failed',attempt='attempt_'+'b'*32)
            view=describe(job,self.folder)
            self.assertEqual(view['warmup_trend']['rows'][0]['kind'],'period_two')
            self.assertFalse(view['acceptance_changed'])
            for status in ('running','failed'):
                with patch('warmup_review.source',return_value=({},dict(job,status=status))):
                    trend=case_view(self.folder,'batch_'+'a'*32,0)
                self.assertEqual(trend['job_status'],status)
                self.assertEqual(len(trend['engineChecks']),1)
                self.assertEqual(trend['scope_windows']['last'],24)
                self.assertFalse(trend['scope_windows']['complete'])
                self.assertNotIn('日平均室温',[r['label'] for r in trend['scope_windows']['rows']])
            with err.open('a') as f:
                f.write('   ** Fatal ** Additional error\n')
            view=describe(job,self.folder)
            self.assertEqual(view['kind'],'engine_error')
            self.assertTrue(view['warmup_trend']['rows'])
            err.write_text('  ** Warning ** Temperature out of range [-100. to 200.] (PsyPsatFnTemp)\n')
            self.assertIsNone(describe(job,self.folder)['warmup_trend'])
