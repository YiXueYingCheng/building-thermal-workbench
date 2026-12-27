"""The ordinary exterior material preview must retain dual-control identity."""
import copy
import unittest
from unittest.mock import patch

from foundation import digest
from g58_planning import base_record
from server import ordinary_material_preview
from test_material_scope_thermal import fixture


class OrdinaryPreviewTest(unittest.TestCase):
    def setUp(self):
        base, store, (_, model, _) = fixture(True)
        base.update(name='test', schema_version=1, execution=dict(max_parallel=1))
        f = base['factors']
        f['building']['name'] = 'fixture'
        f['materials'] = dict(definitions=[], applications=[])
        f['condition']['controls'] = []
        model.update(Building={'B':{}}, Zone={'A':{},'B':{}},
                     GlobalGeometryRules={'rules':dict(coordinate_system='World', vertex_entry_direction='Counterclockwise')})
        envelope = {}
        for key, surf in model['BuildingSurface:Detailed'].items():
            surf['construction_name'] = 'Wall'
            envelope[key] = dict(kind='BuildingSurface:Detailed', type='Wall', boundary='Outdoors', layers=[])
        src = store.catalog['ordinary_buildings'][f['building']['id']]
        src.update(snapshot_id='model', numerics=base['numerics'], models=dict(controlled={}), envelope=envelope,
                   usage_sources={z:dict(use='test') for z in model['Zone']}, site=dict(id='s'))
        store.catalog['sites'] = dict(s=dict(source_kind='verified_building_project',eligible=True,weather=dict(sha256='a'*64)))
        self.record, self.catalog = base, store.catalog
        source = patch('ordinary_building.model', return_value=model)
        source.start()
        self.addCleanup(source.stop)

    def test_preview_and_material_changes_use_full_identity(self):
        for action, state in [('inspect','R'),('adopt','R'),('adopt','C'),('remove','R')]:
            before = copy.deepcopy(self.record)
            result = ordinary_material_preview(self.record, self.catalog, action, state)
            self.assertTrue(result['generation']['supported'], result['generation'])
            self.assertEqual(result['record_sha256'], digest(before))
            self.assertEqual(result['preview_sha256'], digest({k:v for k,v in result.items()
                                                               if k not in ('preview_sha256','checked_at')}))
            self.assertEqual(self.record, before)
            if action=='adopt':
                self.assertEqual(result['planned']['state'], state)
                self.record['factors']['materials'] = result['materials']
                self.record['factors']['condition']['controls'] = result['controls']
            if action=='remove':
                self.assertIsNone(result['planned'])

    def test_preview_rejects_wrong_thermal_settings_without_conflating_sources(self):
        humidity = copy.deepcopy(self.record)
        humidity['factors']['condition']['operation']['thermal_control']['humidity'] = None
        records = [self.record, humidity, base_record(self.record)]
        previews = [ordinary_material_preview(r, self.catalog, 'inspect', 'R') for r in records]
        self.assertEqual(len({p['preview_sha256'] for p in previews}), 3)
        self.assertEqual([p['record_sha256'] for p in previews], [digest(r) for r in records])
        for bad in ({'humidity':101}, {'zones':['B']}, {'cooling':16}):
            r = copy.deepcopy(self.record)
            r['factors']['condition']['operation']['thermal_control'].update(bad)
            with self.assertRaises(ValueError):
                ordinary_material_preview(r, self.catalog, 'adopt', 'R')
