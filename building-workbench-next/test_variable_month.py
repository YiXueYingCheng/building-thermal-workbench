"""Boundaries and resource contracts for non-meter calendar months. No engine."""
import calendar
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import execution_inputs as ex
import execution_worker as worker
from foundation import ROOT, digest, read_json
import output_experiment as experiment
from output_reuse import _compatible_codes
from test_variable_outputs import TELEMETRY, REF, fixture
import variable_calibration as vc
import variable_outputs as vo
import variable_samples as vs


def month(m=7):
    model, case = fixture()
    end = calendar.monthrange(2025,m)[1]
    case.update(step_minutes=5,period=[m,1,m,end])
    model['Timestep']['t']['number_of_timesteps_per_hour']=12
    model['RunPeriod']['Period'].update(begin_month=m,begin_day_of_month=1,end_month=m,end_day_of_month=end)
    return model, case


def profile():
    return dict(schema=2,device=vo.device(),sample=TELEMETRY,estimate=dict(points_per_series=8928,
                total_series=8641,total_readings=77146848),allowance=vo.allowance(TELEMETRY,8928))


POLICY=dict(reserve_gib=2,disk_reserve_gib=5,max_parallel=2,cpu_limit_enabled=False)
MACHINE=dict(available_gib=3,commit_available_gib=3,disk_free_gib=8)
GIB=2**30


class Windows(TestCase):
    def test_all_nonleap_months(self):
        for m in range(1,13):
            with self.subTest(m=m):
                model,case=month(m)
                count=vo.scope(model,case)
                self.assertEqual(count,case['period'][-1]*288)
                self.assertEqual(vo.check_window(count,5,case['period']),'month')

    def test_short_limit_and_cross_month_short_are_unchanged(self):
        for step,days in ((1,3),(2,6),(3,7),(5,7),(60,7)):
            self.assertEqual(vo.check_window(days*1440//step,step),'short')
            with self.assertRaises(ValueError):vo.check_window((days+1)*1440//step,step)
        self.assertEqual(vo.check_window(576,5,[1,31,2,1]),'short')

    def test_calendar_cannot_be_approximated_by_step_count(self):
        for period,steps,step in (([7,1,7,30],8640,5),([6,1,6,30],8928,5),([7,2,8,1],8928,5),
                                  ([7,1,7,31],8927,5),([2,1,2,29],8352,5),([7,1,7,31],44640,1),
                                  ([7,1,7,31],4464,10),([7,1,7,31],5.0,5),(None,8928,5),
                                  ([7,True,7,31],8928,5),([7,1,7,31],8928,True)):
            with self.subTest(period=period,steps=steps,step=step),self.assertRaises(ValueError):
                vo.check_window(steps,step,period)

    def test_frozen_calendar_and_model_must_agree(self):
        model,case=month()
        model['RunPeriod']['Period']['begin_day_of_month']=2
        with self.assertRaises(ValueError):vo.scope(model,case)
        model,case=month()
        model['Timestep']['t']['number_of_timesteps_per_hour']=60
        with self.assertRaises(ValueError):vo.scope(model,case)

    def test_no_waiver_of_zone_surface_or_contract_limits(self):
        for key,n in (('Zone',9),('BuildingSurface:Detailed',61),('FenestrationSurface:Detailed',61)):
            model,case=month()
            model[key]={str(i):{} for i in range(n)}
            with self.assertRaises(ValueError):vo.scope(model,case)
        for key,val in (('validation_trace',True),('output_contract','timeseries_daily_v1')):
            model,case=month()
            with self.assertRaises(ValueError):vo.scope(model,dict(case,**{key:val}))

    def test_meter_and_empty_dictionary_still_blocked(self):
        model,case=month()
        with self.assertRaisesRegex(ValueError,'表计'):experiment.preview(model,case,rdd=b'',mdd=b'',evidence={})
        with self.assertRaisesRegex(ValueError,'字典'):vs._preview(model,case,b'','x')
        model['Output:Meter']={}
        with self.assertRaisesRegex(ValueError,'表计'):vo.scope(model,case)

    def test_monthly_rdd_can_only_append(self):
        model,case=month()
        original=deepcopy(model)
        rdd=(b'! Program Version,EnergyPlus, Version Test, YMD=1\n'
             b'Output:Variable,*,Surface Outside Face Temperature,hourly; !- Zone Average [C]\n')
        spec=vs._preview(model,case,rdd,'EnergyPlus, Version Test')
        self.assertEqual(spec['estimate']['points_per_series'],8928)
        self.assertEqual(model,original)
        self.assertEqual([k for k in model if model[k]!=spec['model'][k]],['Output:Variable'])
        self.assertTrue(all(spec['model']['Output:Variable'][k]==v for k,v in model['Output:Variable'].items()))

    def test_only_exact_prior_and_source_for_reuse(self):
        edge=read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')['variable_month_update']
        frozen={str(ROOT/k):v for k,v in edge['from'].items()}
        old=dict(code_hashes=frozen)
        new=dict(code_hashes=ex.code_hashes(),probe_derivation=dict(source=REF))
        self.assertEqual(ex.execution_revision(frozen,ROOT)['id'],edge['id'])
        self.assertTrue(_compatible_codes(old,new,REF))
        self.assertFalse(_compatible_codes(old,new,dict(REF,index=1)))
        self.assertFalse(_compatible_codes(new,old,REF))
        for k in frozen:
            wrong={**frozen,k:'0'*64}
            with self.assertRaises(ValueError):ex.execution_revision(wrong,ROOT)
            self.assertFalse(_compatible_codes(dict(code_hashes=wrong),new,REF))
        elsewhere={str(ROOT.parent/Path(n).name):h for n,h in frozen.items()}
        self.assertEqual(ex.execution_revision(elsewhere,ROOT,historical=True)['id'],edge['id'])
        with self.assertRaises(ValueError):ex.execution_revision(elsewhere,ROOT)


class Resources(TestCase):
    def test_calibration_is_not_a_global_limit_increase(self):
        self.assertEqual(vc._limits(dict(points=864,case={'step_minutes':5})),
                         dict(window='short',seconds=180,disk_gib=1,memory_gib=1))
        self.assertEqual(vc._limits(dict(points=8928,case=month()[1])),
                         dict(window='month',seconds=600,disk_gib=3,memory_gib=1))
        self.assertIsNone(vo.month_limits(dict(estimate=dict(points_per_series=4320))))

    def test_calibration_guard_bounds(self):
        limits=vc._limits(dict(points=8928,case=month()[1]))
        vc._guard_run(limits,600,3*GIB,1)
        for v in ((601,0,0),(0,3*GIB+1,0),(0,0,1.01)):
            with self.assertRaises(ValueError):vc._guard_run(limits,*v)

    def test_calibration_gate_includes_user_reserves(self):
        queue=Mock()
        queue.policy.return_value=POLICY
        queue.next_pending.return_value=None
        queue.state.return_value={'batches':[]}
        limits=vc._limits(dict(points=8928,case=month()[1]))
        with patch.object(worker,'engine_pids',return_value=[]),patch.object(vc.shared_dispatch,'status',return_value=dict(enabled=False)), \
             patch.object(vc.resources,'snapshot') as snap,patch.object(vc.resources.cpu_budget,'admission',return_value={'reason':None}):
            snap.return_value=MACHINE
            gate=vc._gate(ROOT,queue,limits)[0]
            self.assertTrue(gate['allowed'])
            self.assertEqual((gate['disk_needed'],gate['ram_needed']),(8,3))
            for k in MACHINE:
                snap.return_value={**MACHINE,k:MACHINE[k]-.01}
                self.assertFalse(vc._gate(ROOT,queue,limits)[0]['allowed'])

    def test_budget_minimum_and_observed_growth(self):
        self.assertEqual(vo.profile_allowance(profile())['target_bytes'],3*GIB)
        self.assertEqual(vo.allowance(TELEMETRY)['target_bytes'],160*vo.MIB)
        high=dict(TELEMETRY,peak_run_bytes=2*GIB,peak_gib=.7)
        self.assertGreater(vo.allowance(high,8928)['target_bytes'],4*GIB)
        self.assertGreater(vo.allowance(high,8928)['memory_gib'],1)
        self.assertEqual(vo.month_limits(dict(profile(),sample=dict(TELEMETRY,elapsed_seconds=380)))['seconds'],760)

    def test_tampered_budget_or_machine_not_eligible(self):
        model,case=month()
        p=dict(profile(),model=digest(model))
        vo.validate(dict(case,variable_profile=p),model)
        for change in ({'device':'other'},{'allowance':vo.allowance(TELEMETRY)},
                       {'estimate':dict(p['estimate'],points_per_series=864)}):
            with self.assertRaises(ValueError):vo.validate(dict(case,variable_profile=dict(p,**change)),model)

    def test_preflight_same_decision_for_valid_and_insufficient_resources(self):
        with patch.object(vo.output_storage,'capacity') as cap:
            cap.return_value=dict(fits=True,target_required_bytes=9,workspace_required_bytes=8)
            def check(**kw):return vo.preflight(ROOT,profile(),machine=dict(MACHINE,**kw),destination={'id':'x'},policy=POLICY)
            self.assertEqual(check()['month_limits']['seconds'],600)
            self.assertTrue(check()['allowed'])
            self.assertEqual(cap.call_args.args[1:4],(3*GIB,80*vo.MIB,5))
            self.assertFalse(check(available_gib=2.99)['allowed'])
            self.assertFalse(check(commit_available_gib=2.99)['allowed'])
            cap.return_value['fits']=False
            self.assertFalse(check()['allowed'])

    def test_disk_allowance_covers_a_second_identical_job(self):
        data=dict(target_extra_bytes=.2*GIB,workspace_extra_bytes=.04*GIB,destination={'volume':'local'})
        active=[dict(job=dict(case=dict(variable_profile=profile())),folder=ROOT)]
        with patch.object(vo.output_storage,'capacity',return_value={'fits':False}) as cap, \
             patch.object(vo.output_storage,'volume'),patch.object(vo.output_storage,'identity',return_value='local'):
            actual=vo.dispatch_disk(ROOT,data,profile(),active,POLICY)
            self.assertTrue(actual['reason'])
            self.assertGreaterEqual(cap.call_args.args[1],6*GIB)
            self.assertGreaterEqual(cap.call_args.args[2],160*vo.MIB)

    def test_runtime_protection_only_applies_to_monthly_full(self):
        limits=vo.month_limits(profile())
        self.assertIsNone(worker.month_stop_reason(ROOT,{}))
        vo.check_running(limits,600,1,3*GIB,MACHINE,5,POLICY)
        for args in ((601,0,0,MACHINE,6),(0,1.1,0,MACHINE,6),(0,0,3*GIB+1,MACHINE,6),
                     (0,0,0,MACHINE,4),(0,0,0,dict(MACHINE,disk_free_gib=4),6),
                     (0,0,0,dict(MACHINE,commit_available_gib=1),6)):
            with self.assertRaises(ValueError):vo.check_running(limits,*args,POLICY)

    def test_worker_fails_closed_if_result_drive_changes(self):
        with TemporaryDirectory() as tmp, patch.object(worker.output_storage,'volume',return_value={'free_gib':8}), \
             patch.object(worker.output_storage,'identity',return_value='other'):
            reason=worker.month_stop_reason(ROOT,dict(month_limits=vo.month_limits(profile()),folder=Path(tmp),result_volume='source'))
        self.assertIn('结果盘',reason)

