import tempfile
import unittest
from pathlib import Path

from calendar_warmup_review import SCOPE, calendar_binding, changes, location
from foundation import write_json
from warmup_review import failure_binding


class CalendarSensitivityTests(unittest.TestCase):
    def test_weather_stress_adds_observed_peak_even_on_a_zero_cooling_day(self):
        from daily_weather_calendar import annual_scenarios
        daily=[dict(heating_kWh=10,cooling_kWh=0) for _ in range(365)]
        daily[100]['cooling_kWh']=4
        report,original,stress=annual_scenarios(daily,{'01-01','12-31'})
        self.assertEqual((original['heating_kWh'], original['cooling_kWh']),(3650,4))
        self.assertEqual((stress['heating_kWh'], stress['cooling_kWh']),(3630,12))
        self.assertEqual(len(report['rows']),3)
        self.assertTrue(all(r['changed_days']==[] for r in report['rows']))
        report,original,stress=annual_scenarios(daily,set())
        self.assertEqual(report['rows'],[])
        self.assertEqual(original,stress)

    def test_cooling_failure_checks_cooling_on_both_windows(self):
        heat, cool = [2.0] * 365, [0.0] * 365
        for i in range(30, 150):
            heat[i], cool[i] = 0.0, 1.0
        report = changes(heat, cool, {'02-01', '02-02'}, loads=['制冷'])
        self.assertEqual(len(report['rows']), 6)
        self.assertTrue(all('制冷量' in r['label'] for r in report['rows'][:4]))
        self.assertEqual(report['warning_dates'], ['02-01', '02-02'])

    def test_counts_actual_daily_faces_including_single_face_years(self):
        heat, cool = [1.0] * 365, [0.0] * 365
        self.assertEqual(changes(heat, cool)['original'], [])
        for i in range(30, 150):
            heat[i], cool[i] = 0.0, 1.0
        report = changes(heat, cool, {f'02-{i:02}' for i in range(1,15)})
        self.assertTrue(any(r['changed_days'] for r in report['rows']))
        self.assertEqual(2, len(report['original']))
        with self.assertRaises(ValueError):
            changes(heat[:-1], cool)

    def test_only_the_original_attempt_and_binding_receive_the_calendar_reference(self):
        job = dict(batch='b', idx=1, status='failed', identity='original',
                   attempt='attempt_'+'1'*32, result=None, result_sha256=None,
                   error='warmup', updated='t')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(calendar_binding(root,job),job)
            receipt = dict(status='calendar_only', scope=SCOPE, binding=failure_binding(job),
                           result='calendar-result.json', result_sha256='result',report_sha256='report')
            write_json(location(root,job)/'accepted.json',receipt,root)
            reference = calendar_binding(root,job)
            self.assertTrue(reference['calendar_only'])
            self.assertEqual(reference['status'],'failed')
            self.assertIsNone(job['result'])
            for key in ('identity','attempt','updated','status'):
                other = dict(job, **{key:'different'})
                self.assertEqual(calendar_binding(root,other),other)
