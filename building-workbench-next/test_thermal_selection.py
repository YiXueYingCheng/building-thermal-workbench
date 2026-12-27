"""Room selection is checked against the actual ideal-loads connections."""
import unittest
import g58_planning as plan


def fixture():
    return {
        'Zone': {'Office': {}, 'Stairs': {}, 'Lab': {}},
        'ZoneHVAC:IdealLoadsAirSystem': {'system-1': {}, 'system-2': {}},
        'ZoneHVAC:EquipmentList': {
            f'equipment-{i}': {'equipment': [{
                'zone_equipment_object_type': 'ZoneHVAC:IdealLoadsAirSystem',
                'zone_equipment_name': f'system-{i}',
            }]} for i in (1, 2)},
        'ZoneHVAC:EquipmentConnections': {
            f'connection-{i}': {'zone_name': zone,
                                'zone_conditioning_equipment_list_name': f'equipment-{i}'}
            for i, zone in enumerate(('Office', 'Lab'), 1)},
    }


def outputs(rooms, groups=None, model=None):
    selection = plan.params(dict(frequencies=groups or {'comfort':'Hourly','actions':'Timestep'},
                                    zones=rooms, surfaces=[]))
    return plan.requests(model if model is not None else fixture(), selection,
                         'controlled', [7, 19, 7, 21], 5)


class MixedScope(unittest.TestCase):
    def test_subset_does_not_expand_or_hide_unconditioned_temperatures(self):
        result = outputs(['Office', 'Stairs'])
        groups = {k:{r['zone'] for r in result['requests'] if r['group']==k and r['zone']}
                  for k in ('comfort','actions')}
        self.assertEqual(groups, dict(comfort={'Stairs','Office'}, actions={'Office'}))
        self.assertTrue(any('2 间' in text and '1 间' in text for text in result['warnings']))

    def test_checking_all_and_default_select_the_same_columns(self):
        signatures = lambda r: {(s['key_value'], s['variable_name'], s['reporting_frequency'])
                                for s in r['requests']}
        default = outputs([])
        selection = outputs(['Office','Lab','Stairs'])
        self.assertEqual(signatures(default), signatures(selection))
        self.assertEqual(selection['count'], len(signatures(selection)))
        self.assertEqual(default['points'], selection['points'])

    def test_explicit_empty_equipment_intersection_never_becomes_all_rooms(self):
        with self.assertRaisesRegex(ValueError, '所选房间均未连接'):
            outputs(['Stairs'], {'actions':'Timestep'})
        with self.assertRaisesRegex(ValueError, '找不到指定热区'):
            outputs(['Office','unknown'], {'actions':'Timestep'})
        rows = outputs(['Stairs'], {'comfort':'Timestep'})['requests']
        self.assertEqual({item['zone'] for item in rows if item['zone']}, {'Stairs'})

    def test_damaged_equipment_is_not_a_room_without_air_conditioning(self):
        model = fixture()
        del model['ZoneHVAC:EquipmentList']['equipment-1']
        with self.assertRaisesRegex(ValueError, '无法与房间逐一对应'):
            outputs(['Office','Stairs'], model=model)
