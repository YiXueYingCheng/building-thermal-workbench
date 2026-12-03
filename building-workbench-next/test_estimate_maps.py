import unittest

from estimate_maps import scenario


class EstimateMapTest(unittest.TestCase):
    def setUp(self):
        sample = dict(status='paired', pairing_basis='严格配对', left_heating_kWh=0, right_heating_kWh=0,
                      left_cooling_kWh=30, right_cooling_kWh=50)
        self.sites = [dict(sample, site_id='x', city='X'), dict(sample, site_id='y', city='Y', pairing_basis='跨步长豁免')]
        self.data = dict(dataset_sha256='snapshot', period=[1,1,12,31], blocked=[], sites=self.sites)
        self.param = dict(month=0, basis='strict', settings={s['site_id']:dict(cooling='4') for s in self.sites})
        self.view = dict(style='standard', metric='electricity')

    def calculate(self):
        return scenario(self.data, self.param, self.view)

    def test_separate_samples_missing_zero_negative_and_waiver(self):
        first = self.calculate()
        self.assertEqual([p['electricity'] for p in first['rows']], [-5,None])
        self.assertIsNone(first['rows'][0]['carbon'])
        self.param['basis']='inclusive'
        self.param['settings']['y'].update(factor='0', region='地区', year='2024', factorSource='验证')
        changed = self.calculate()
        self.assertNotEqual(first['sha256'],changed['sha256'])
        self.assertEqual([p['carbon'] for p in changed['rows']],[None,0])
        self.view['metric']='carbon'
        self.param['settings']['y']['year']=''
        with self.assertRaisesRegex(ValueError,'没有可入图'):self.calculate()

    def test_verified_common_month_and_scoped_site(self):
        self.data.update(blocked=['时段不同'],common_months={'months':[dict(month=1,days=31,sites=self.sites)]})
        self.param.update(site='x',settings={'x':dict(cooling='2')})
        with self.assertRaisesRegex(ValueError,'共同月份'):self.calculate()
        self.param['month']=1
        result=self.calculate()
        self.assertEqual(result['period'],[1,1,1,31])
        self.assertEqual([p['electricity'] for p in result['rows']],[-10])
        self.param['settings']['y']={}
        with self.assertRaisesRegex(ValueError,'范围不一致'):self.calculate()
