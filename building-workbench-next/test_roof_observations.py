import unittest
from wall_observations import attach, walls, METRICS


class RoofObservationTests(unittest.TestCase):
    def setUp(self):
        self.model = {'BuildingSurface:Detailed': {
            'Roof-1': dict(surface_type='Roof', zone_name='Attic', outside_boundary_condition='Outdoors'),
            'Wall-1': dict(surface_type='Wall', zone_name='Bedroom', outside_boundary_condition='Outdoors'),
            'Ceiling': dict(surface_type='Roof', zone_name='Bedroom', outside_boundary_condition='Surface'),
        }}
        self.point = dict(wall='Roof-1', zone='Attic', fields=['inside', 'inward', 'air'])
        self.record = dict(factors=dict(building=dict(id='home'), scope=dict(period=[7,19,7,21])),
                           execution=dict(wall_observations=dict(building_id='home', frequency='Timestep',
                                                                 points=[self.point])))

    def test_roof_records_surface_and_its_own_zone(self):
        saved = attach(self.model, self.record, 'monthly_period_v1')
        self.assertEqual(saved['points'], [self.point])
        pairs = {(o['key_value'], o['variable_name'], o['reporting_frequency'])
                 for o in self.model['Output:Variable'].values()}
        self.assertEqual(pairs, {(key, METRICS[field][0], freq)
                                 for key,field in [('Roof-1','inside'),('Roof-1','inward'),('Attic','air')]
                                 for freq in ['Timestep','Monthly','RunPeriod']})
        self.assertEqual(walls(self.model), {'Wall-1': 'Bedroom'})

    def test_interior_ceiling_and_wrong_zone_are_rejected(self):
        for name,zone in [('Ceiling','Bedroom'),('Roof-1','Bedroom')]:
            with self.subTest(name=name, zone=zone), self.assertRaises(ValueError):
                self.point.update(wall=name, zone=zone)
                attach(self.model, self.record, 'monthly_period_v1')
        self.assertNotIn('Output:Variable', self.model)
