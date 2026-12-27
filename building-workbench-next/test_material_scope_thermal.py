"""Dual control affects four-cell matching, but not the building's wall inventory."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import building_configuration
import g58_planning
import material_scope_design as scope
from test_material_scope_design import record


def fixture(ordinary):
    base = record()
    base['provenance']['adapter'] = 'ordinary_building_v1' if ordinary else 'global_frozen_v011'
    building = base['factors']['building']
    if not ordinary:
        building['id'] = 'drawing26_global_frozen'
    op = base['factors']['condition']['operation']
    op.update(settings='ordinary_usage' if ordinary else 'drawing26_usage', load_basis='sensible_demand')
    control = dict(mode='dual', heating=16, cooling=26, humidity=60, availability='always', zones=['A'])

    def pair(v):
        return dict(weekday=[v]*24, weekend=[v]*24)

    hvac = dict(low=16, heat=18, cool=26, high=29, available=pair(1))
    rooms = [dict(id=z, zone=z, area_m2=10, conditioned=z=='A', hvac=hvac if z=='A' else None,
                  loads={k:pair(0) for k in building_configuration.CHANNELS}) for z in ('A', 'B')]
    usage = dict(schema_version=1, rooms=rooms, building_id=building['id'], calendar_basis='test',
                 baseline_sha256='a'*64)
    walls = {z.lower():dict(surface_type='Wall', outside_boundary_condition='Outdoors', zone_name=z,
                            vertices=[dict(vertex_x_coordinate=x, vertex_y_coordinate=0, vertex_z_coordinate=y)
                                      for x,y in ((0,0),(0,2),(1,2),(1,0))]) for z in ('A','B')}
    if ordinary:
        catalog = dict(ordinary_buildings={building['id']:dict(building=building, usage=usage)})
    else:
        catalog = dict(global_bundle=dict(building_source=dict(building=building, operation=dict(op))))
    op['thermal_control'] = control
    return base, SimpleNamespace(catalog=catalog), (usage, {'BuildingSurface:Detailed':walls}, {})


class ThermalScopeTest(unittest.TestCase):
    def test_wall_selection_keeps_actual_control_and_matching(self):
        for ordinary in (True, False):
            base, store, source = fixture(ordinary)
            original = copy.deepcopy(base)
            without = g58_planning.base_record(base)
            dry = copy.deepcopy(base)
            dry['factors']['condition']['operation']['thermal_control']['humidity'] = None
            with self.subTest(ordinary=ordinary), patch.object(building_configuration, 'baseline', return_value=source):
                for candidate in (base, dry, without):
                    self.assertEqual(scope.inventory(store, candidate), [['a','b'],['a']])
                for omit in (True, False):
                    self.assertEqual(len({scope.fingerprint(r, omit_step=omit) for r in (base,dry,without)}), 3)
                bare = scope.target(base, None, ['a'], ['a','b'])
                self.assertEqual(bare['factors']['condition']['operation'], original['factors']['condition']['operation'])
                self.assertEqual(base, original)

    def test_invalid_controls_and_unknown_fields_still_blocked(self):
        for ordinary in (True, False):
            for edit in ({'cooling':16}, {'humidity':101}, {'zones':['B']}, {'zones':['A','A']}, {'mode':'bogus'}, {}):
                base, store, source = fixture(ordinary)
                op = base['factors']['condition']['operation']
                if edit:
                    op['thermal_control'].update(edit)
                else:
                    op['unexpected'] = 1
                with self.subTest(ordinary=ordinary, edit=edit), patch.object(building_configuration, 'baseline', return_value=source):
                    with self.assertRaises(ValueError):
                        scope.inventory(store, base)
