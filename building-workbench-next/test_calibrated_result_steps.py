"""Result-page step choices only. No queue, engine, model files or submissions."""
import json
import unittest
from unittest.mock import patch

import batch_results as results
from site_recalculation import BEIJING_PROFILE, BEIJING_STEP_NOTE


def row(status='passed', *, profile=True, tier='variables', fixed=False,
        contract='monthly_period_v1'):
    period=[7,19,7,19]
    record=dict(factors=dict(condition=dict(controls=[]),scope=dict(period=period)))
    if fixed:
        record['numerics']=dict(heat_transfer_profile=BEIJING_PROFILE)
    case=dict(index=0,mode='natural',period=period,step_minutes=1 if fixed else 5,
              site_id='here',city='test',output_contract=contract)
    plan=dict(cases=[case],record_id='r',record_name='test',revision=1,record_sha256=results.digest(record),
              bundle_id='i',conditioned_area_m2=None,output_contract=contract)
    if profile:
        case['variable_profile']={'calibration':'a'*64}
    if tier:
        plan['probe_derivation']=dict(tier=tier)
    item=dict(status=status,mode=case['mode'],step_minutes=case['step_minutes'],period=period)
    batch=dict(plan=json.dumps(plan),checksum='c')
    job=dict(idx=0,status=status,attempt='attempt',error='synthetic')
    catalog=dict(sites={'here':{}},global_bundle=dict(classes=[]))
    with (patch.object(results,'batch_rows',return_value=[batch]),patch.object(results,'Store') as store,
          patch.object(results,'execution',return_value=dict(cases={'here':item})),
          patch.object(results,'links',return_value=[]),patch('execution_queue.Queue') as queue,
          patch('calendar_adoption.label',return_value=None),patch('execution_failure_view.describe',return_value={}),
          patch('research_input_notes.describe',return_value='')):
        store.return_value.get.return_value=record
        queue.return_value.db.return_value.__enter__.return_value.execute.return_value=[job]
        return results._build('synthetic',catalog)['results'][0]


class CalibratedResultSteps(unittest.TestCase):
    def test_calibrated_result_does_not_offer_other_steps(self):
        for status in ('passed','failed','reused'):
            with self.subTest(status=status):
                r=row(status)
                self.assertEqual(r['original_step_minutes'],5)
                self.assertEqual(r['available_steps'],[])
                self.assertTrue(r['step_calibration_bound'])
                self.assertEqual(r['failed_attempt' if status=='failed' else 'comparison_attempt'],'attempt')

    def test_frozen_markers_apply_even_without_result_inventory(self):
        for profile,tier in ((True,None),(False,'variables')):
            self.assertEqual(row('failed',profile=profile,tier=tier)['available_steps'],[])

    def test_saving_frequency_and_other_tiers_do_not_bind_solver_step(self):
        for contract in ('monthly_period_v1','timeseries_daily_v1','timeseries_hourly_v1','timeseries_timestep_v1'):
            for status in ('passed','failed','reused'):
                r=row(status,profile=False,tier=None,contract=contract)
                self.assertNotIn('step_calibration_bound',r)
                self.assertEqual(r['available_steps'],[1,2,10,15,30,60])
        self.assertNotIn('step_calibration_bound',row(profile=False,tier='envelope'))

    def test_preserve_only_already_permitted_same_step_recovery(self):
        failed=row('failed',fixed=True)
        self.assertEqual(failed['available_steps'],[1])
        self.assertEqual(failed['step_note'],BEIJING_STEP_NOTE)
        self.assertEqual(row(fixed=True)['available_steps'],[])
        self.assertEqual(row('failed',profile=False,tier=None,fixed=True)['available_steps'],[1])


if __name__=='__main__':
    unittest.main()
