"""Model-specific associations and lossless row alignment, without a running service."""

import unittest
from copy import deepcopy

from result_vocabulary import describe


OUTSIDE = 'Surface Outside Face Temperature'
AIR = 'Zone Mean Air Temperature'
SUN = 'Surface Outside Face Incident Solar Radiation Rate per Area'


def row(obj, name=OUTSIDE, number=1, stat='Avg', unit='C'):
    return dict(id=number, object=obj, name=name, stat=stat, unit=unit)


def surface(kind='Roof', boundary='Outdoors', zone='North'):
    return dict(surface_type=kind, outside_boundary_condition=boundary, zone_name=zone)


class VocabularyTests(unittest.TestCase):
    def setUp(self):
        self.model = {
            'Zone': {'North': {}, 'West': {}},
            'BuildingSurface:Detailed': {
                'deck': surface(), 'side': surface('Wall'), 'above': surface('Ceiling', 'Surface'),
                'ground': surface('Floor', 'Ground'), 'other': surface('Wall', 'Surface', 'West'),
                'partition': surface('Wall', 'Adiabatic'), 'covered': surface('Roof', 'Surface'),
            },
        }

    def test_alignment_and_independent_aliases(self):
        rows = [row('DECK', number=14), row('deck', number=801), row('DECK', number=14)]
        original = deepcopy((self.model, rows))
        result = describe(self.model, rows)
        self.assertEqual((self.model, rows), original)
        self.assertEqual(len(result), 3)
        self.assertEqual(result, [result[0]] * 3)
        self.assertEqual(set(result[0]), {'label', 'kind', 'zone', 'aliases'})
        result[0]['aliases'].append('changed')
        self.assertNotIn('changed', result[1]['aliases'])
        self.assertNotIn('changed', describe(self.model, rows)[0]['aliases'])
        self.assertEqual(describe({}, []), [])

    def test_orientations_exclude_non_outdoor_roof_and_adiabatic_wall(self):
        r = describe(self.model, [row(k) for k in self.model['BuildingSurface:Detailed']])
        self.assertEqual([x['kind'] for x in r], ['屋面', '外墙', '顶棚', '接地地面', '内墙', '墙', '屋顶构件'])
        self.assertEqual(r[4]['zone'], 'West')

    def test_model_change_never_reuses_old_object(self):
        rows = [row('DECK', ' surface OUTSIDE FACE temperature ')]
        self.assertEqual(describe(self.model, rows)[0]['zone'], 'North')
        self.model['BuildingSurface:Detailed']['deck'] = surface('Wall', 'Outdoors', 'WEST')
        item = describe(self.model, rows)[0]
        self.assertEqual((item['label'], item['kind'], item['zone']), ('外表面温度', '外墙', 'West'))
        self.assertEqual(describe({}, rows)[0]['zone'], '')

    def test_opening_inherits_its_actual_parent_or_stays_unresolved(self):
        self.model['FenestrationSurface:Detailed'] = {
            'A': dict(surface_type='Window', building_surface_name='SIDE'),
            'B': dict(surface_type='Door', building_surface_name='Other'),
            'C': dict(surface_type='GlassDoor', building_surface_name='deleted'),
        }
        result = describe(self.model, [row(k) for k in 'ABC'])
        self.assertEqual([(x['kind'], x['zone']) for x in result],
                         [('外窗', 'North'), ('内门', 'West'), ('玻璃门', '')])

    def test_shared_key_cannot_confuse_a_zone_with_a_surface(self):
        self.model['BuildingSurface:Detailed']['north'] = surface(zone='West')
        rows = [row('North', AIR), row('north'), row('NORTH', 'Vendor Index')]
        self.assertEqual([r['zone'] for r in describe(self.model, rows)], ['North', 'West', ''])

    def test_space_only_and_disagreeing_zone(self):
        self.model['Space'] = {'Desk': dict(zone_name='West')}
        deck = self.model['BuildingSurface:Detailed']['deck']
        deck['space_name'] = 'desk'
        self.assertEqual(describe(self.model, [row('deck')])[0]['zone'], '')
        del deck['zone_name']
        self.assertEqual(describe(self.model, [row('deck')])[0]['zone'], 'West')

    def test_aliases_exclude_weather_dewpoint_operative_and_direct_sun(self):
        names = [AIR, 'Zone Mean Air Dewpoint Temperature', 'Zone Operative Temperature',
                 'Site Outdoor Air Drybulb Temperature', OUTSIDE, SUN,
                 'Surface Outside Face Incident Beam Solar Radiation Rate per Area']
        answers = describe(self.model, [row('North', n) for n in names])
        for term, index in [('室温', 0), ('外温', 4), ('日照', 5), ('室外气温', 3)]:
            self.assertEqual([i for i, a in enumerate(answers) if term in a['aliases']], [index])

    def test_unrecognized_text_and_absent_key(self):
        rows = [row('S_204', 'Proprietary Node Heat (a)'), row('side', 'New PCM Flag'),
                row('North', OUTSIDE), row('deck', AIR)]
        a, b, c, d = describe(self.model, rows)
        self.assertEqual(a, dict(kind='未识别', zone='', label=rows[0]['name'], aliases=[]))
        self.assertEqual((b['label'], b['kind']), ('New PCM Flag', '外墙'))
        self.assertEqual((c['zone'], d['zone']), ('', ''))

    def test_node_number_never_implies_a_layer_or_phase_fraction(self):
        a, b = describe(self.model, [row('side', f'CondFD Surface Temperature Node {n}') for n in [12, '12a']])
        self.assertEqual((a['kind'], a['label']), ('外墙', '有限差分节点 12 温度'))
        self.assertIn('节点温度', a['aliases'])
        self.assertNotIn('相变', str(a))
        self.assertEqual(b['label'], 'CondFD Surface Temperature Node 12a')

    def test_node_list_and_conflict_with_equipment_list(self):
        self.model.update({
            'NodeList': {'rooms': {'nodes': [{'node_name': 'incoming'}]}},
            'ZoneHVAC:EquipmentConnections': {
                'a': dict(zone_name='North', zone_air_inlet_node_or_nodelist_name='Rooms'),
                'b': dict(zone_name='West', zone_conditioning_equipment_list_name='Group')},
            'ZoneHVAC:IdealLoadsAirSystem': {'AC': dict(zone_supply_air_node_name='Incoming')},
        })
        r = [row('incoming', 'System Node Temperature'), row('ac', 'Zone Ideal Loads Zone Sensible Cooling Rate', unit='W')]
        self.assertEqual([x['zone'] for x in describe(self.model, r)], ['North', 'North'])
        self.model['ZoneHVAC:EquipmentList'] = {'group': {'equipment': [
            dict(zone_equipment_object_type='ZoneHVAC:IdealLoadsAirSystem', zone_equipment_name='AC')]}}
        self.assertEqual(describe(self.model, r)[1]['zone'], '')

    def test_power_energy_and_flux_stay_distinct(self):
        base = 'Zone Ideal Loads Zone Sensible Cooling '
        transfer = 'Surface Inside Face Conduction Heat Transfer Rate'
        rows = [row('ac', base + 'Energy', stat='Sum', unit='J'), row('ac', base + 'Rate', unit='W'),
                row('side', transfer, unit='W'), row('side', transfer + ' per Area', unit='W/m2')]
        result = describe(self.model, rows)
        for word, expected in [('冷负荷', 1), ('需冷量', 0), ('入室热流', 3)]:
            self.assertEqual([i for i, v in enumerate(result) if word in v['aliases']], [expected])

    def test_zone_list_shared_schedule_and_collision_with_gains(self):
        self.model['Schedule:Constant'] = {'staff': {}}
        self.model['People'] = {'staff': dict(zone_or_zonelist_or_space_or_spacelist_name='Both',
                                              number_of_people_schedule_name='STAFF')}
        self.model['ZoneList'] = {'both': {'zones': [dict(zone_name=z) for z in ('North', 'West')]}}
        rows = [row('staff', 'Schedule Value'), row('staff', 'People Air Temperature')]
        self.assertEqual([(r['kind'], r['zone']) for r in describe(self.model, rows)],
                         [('人员日程', ''), ('人员', '')])
        self.model['ZoneList']['both']['zones'].pop()
        self.assertEqual([r['zone'] for r in describe(self.model, rows)], ['North', 'North'])
        self.model['Lights'] = {'L': dict(zone_or_zonelist_or_space_or_spacelist_name='West', schedule_name='staff')}
        self.assertEqual(describe(self.model, rows)[0]['zone'], '')

    def test_ems_zone_requires_corresponding_sensor(self):
        rows = [row('EMS', 'North Control Mode')]
        self.assertEqual(describe(self.model, rows)[0]['label'], rows[0]['name'])
        self.model['EnergyManagementSystem:OutputVariable'] = {'North Control Mode': dict(ems_variable_name='ctrl_state')}
        sensor = dict(output_variable_or_output_meter_name=AIR, output_variable_or_output_meter_index_key_name='West')
        self.model['EnergyManagementSystem:Sensor'] = {'ctrl_T': sensor}
        self.assertEqual(describe(self.model, rows)[0]['zone'], '')
        sensor['output_variable_or_output_meter_index_key_name'] = 'north'
        self.assertEqual(describe(self.model, rows)[0]['zone'], 'North')

    def test_no_model_keeps_indicator_but_does_not_invent_membership(self):
        rows = [row('R1', AIR), row('Environment', 'Site Outdoor Air Drybulb Temperature'),
                row('Suspicious', SUN), row('Not_a_zone', 'Zone Mean Air Dewpoint Temperature')]
        result = describe({}, rows)
        self.assertEqual([v['kind'] for v in result], ['未识别', '气象环境', '未识别', '未识别'])
        self.assertEqual([v['zone'] for v in result], [''] * 4)
        self.assertIn('室温', result[0]['aliases'])
        self.assertNotIn('室温', result[-1]['aliases'])

    def test_stack_state_and_count_require_declared_ems_variables(self):
        rows = [row('EMS', 'NX_SC_StackStateOutput', unit=''),
                row('EMS', 'NX_SC_StackChangedOutput', stat='Sum', unit='')]
        self.assertEqual([v['label'] for v in describe(self.model, rows)], [r['name'] for r in rows])
        self.model['EnergyManagementSystem:OutputVariable'] = {
            rows[0]['name']: dict(ems_variable_name='NX_SC_State'),
            rows[1]['name']: dict(ems_variable_name='NX_SC_Changed')}
        result = describe(self.model, rows)
        self.assertEqual([v['label'] for v in result], ['组合材料热阻控制状态', '组合材料热阻切换次数'])
        self.assertEqual([v['zone'] for v in result], ['', ''])

    def test_ground_and_outdoor_roof_do_not_depend_on_identifiers(self):
        self.model['BuildingSurface:Detailed'] = {
            'S_001': surface('Floor', 'Foundation'), '阳台-三': surface('Roof', 'OUTDOORS', 'West')}
        result = describe(self.model, [row('阳台-三', SUN, unit='W/m2'), row('S_001', OUTSIDE)])
        self.assertEqual([(v['kind'], v['zone']) for v in result], [('屋面', 'West'), ('接地地面', 'North')])
        self.assertIn('日照', result[0]['aliases'])


if __name__ == '__main__':
    unittest.main()
