import copy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from comparison_results import assemble, common_month_results
from foundation import ROOT, read_json
from output_resolution import days


class CommonMonthTests(unittest.TestCase):
    def setUp(self):
        self.annual = [1, 1, 12, 31]
        self.winter = [1, 15, 3, 10]

    def row(self, period, amount):
        monthly = [dict(month=m, heating_kWh=amount, cooling_kWh=0, total_kWh=amount)
                   for m in range(period[0], period[2] + 1)]
        return dict(status='passed', mode='controlled', step_minutes=5, weather_sha256='w',
                    period=period, days=days(period), monthly=monthly, loads=dict(total_kWh=99999))

    def compare(self, left, right, eligible=True):
        return common_month_results([left['period'], right['period']],
            [dict(cases={'s':row}) for row in (left,right)], [dict(id='s',name='站点',eligible=eligible)], 25)['months']

    def test_only_complete_month_and_no_period_totals(self):
        a, b = self.row(self.annual, 12), self.row(self.winter, 11)
        b['status'] = 'reused'
        for left,right,sign in ((a,b,1),(b,a,-1)):
            months = self.compare(left,right)
            self.assertEqual([(m['month'],m['days'],m['paired_sites']) for m in months], [(2,28,1)])
            site = months[0]['sites'][0]
            self.assertEqual(site['total_saved_kWh'],sign)
            self.assertAlmostEqual(site['total_saved_MJ_m2'],sign*3.6/25)
            self.assertIsNone(site['cooling_saved_percent'])
        self.assertEqual(self.compare(a,self.row([1,2,1,31],2)), [])

    def test_other_pairing_requirements(self):
        a, b = self.row(self.annual, 12), self.row(self.winter, 11)
        month = b['monthly'][1]
        for change in (dict(days=1),dict(mode='natural'),dict(weather_sha256='other'),
                       dict(status='review'),dict(status='failed'),dict(step_minutes=1),dict(choice_error='已变化'),
                       dict(monthly=[]),dict(monthly=[month,month]),dict(monthly=[dict(month,heating_kWh=None)]),
                       dict(monthly=[dict(month,cooling_kWh=float('nan'))])):
            with self.subTest(change=change):
                m, = self.compare(a,dict(b,**change))
                self.assertEqual(m['paired_sites'],0)
                self.assertTrue(m['sites'][0]['reason'])
                self.assertNotIn('total_saved_kWh',m['sites'][0])
        self.assertEqual(self.compare(a,b,False)[0]['paired_sites'],0)

    def test_month_comparison_keeps_original_pair_blocked(self):
        a = read_json(ROOT.parent/'examples/drawing26/template/records.json')['global_w00']
        a['factors']['scope'].update(period=self.annual,site_ids=['s'])
        b = copy.deepcopy(a)
        b['factors']['scope']['period'] = self.winter
        catalog = dict(sites={'s':dict(id='s',name='站点')},global_bundle={'classes':[]})
        def report():
            sources = [dict(id=side, cases={'s':self.row(record['factors']['scope']['period'], amount)})
                       for side,record,amount in [('left',a,12),('right',b,11)]]
            return assemble(dict(metric='total'),a,b,*sources,catalog,'controlled')
        result = report()
        self.assertEqual(result['common_months']['months'][0]['paired_sites'],1)
        self.assertEqual((result['paired_sites'],result['monthly']), (0,[]))
        with TemporaryDirectory() as folder:
            epw=Path(folder)/'station.epw'
            raw=b'LOCATION,Honiara,,SLB,TMY,91517,-9.435,159.954,11,9\n'
            epw.write_bytes(raw)
            checksum=hashlib.sha256(raw).hexdigest()
            sources=[dict(id=side,cases={'s':dict(self.row(record['factors']['scope']['period'],n),
                                                  weather_sha256=checksum)})
                     for side,record,n in [('left',a,12),('right',b,11)]]
            def mapped():
                return assemble(dict(metric='total'),a,b,*sources,catalog,'controlled',weather_paths={checksum:epw})
            located=mapped()
            site,=located['sites']
            self.assertEqual((site['latitude'],site['longitude'],site['country']),(-9.435,159.954,'SLB'))
            self.assertEqual((site['status'],located['paired_sites']),('excluded',0))
            self.assertEqual(located['common_months'],result['common_months'])
            self.assertEqual(located['estimate_settings_sha256'],result['dataset_sha256'])
            self.assertNotEqual(located['dataset_sha256'],result['dataset_sha256'])
            from estimate_maps import map_inputs
            scope=dict(month=2,site='s',basis='strict')
            view=dict(metric='total',style='standard',division='country',load_scope=scope)
            snapshot, options=map_inputs(view,located,None,catalog)
            self.assertEqual(options,dict(metric='total',style='standard',division='country'))
            self.assertEqual((snapshot['period'],snapshot['paired_sites']),([2,1,2,28],1))
            self.assertEqual(snapshot['sites'][0]['total_saved_kWh'],1)
            self.assertEqual(snapshot['sites'][0]['country'],'SLB')
            self.assertIsNone(snapshot['sites'][0]['cooling_saved_percent'])
            self.assertEqual(snapshot['source_dataset_sha256'],located['dataset_sha256'])
            self.assertEqual((located['paired_sites'],located['sites'][0]['status']),(0,'excluded'))
            catalog['global_bundle']['classes']=[dict(id=1, climate='Af', name='热带雨林', expected_sites=1)]
            catalog['sites']['documented']=dict(id='documented',name='Station',weather={'sha256':checksum},
                                                climate='Af',climate_basis='Verified at EPW coordinates')
            enriched=mapped()
            self.assertEqual(enriched['sites'][0]['map_climate_source']['site_id'],'documented')
            self.assertEqual(enriched['strict_classes'][0]['valid_sites'],0)
            snapshot,_=map_inputs(view,enriched,None,catalog)
            self.assertEqual(snapshot['sites'][0]['climate'],'Af')
            self.assertEqual(snapshot['sites'][0]['total_saved_kWh'],1)
            for invalid in [dict(month=0),dict(month=3),dict(site='unknown')]:
                with self.assertRaises(ValueError):
                    map_inputs(dict(view,load_scope=dict(scope,**invalid)),located,None,catalog)
            epw.write_bytes(raw+b'changed')
            self.assertIsNone(mapped()['sites'][0]['country'])
            sources[1]['cases']['s']['weather_sha256']='other'
            self.assertEqual(mapped()['common_months']['months'][0]['paired_sites'],0)
            self.assertNotIn('map_climate_source',mapped()['sites'][0])
        b['numerics']['engine'] = 'other'
        self.assertNotIn('common_months',report())


if __name__ == '__main__':
    unittest.main()
