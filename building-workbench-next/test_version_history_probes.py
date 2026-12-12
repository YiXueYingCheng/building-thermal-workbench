import unittest
from copy import deepcopy

from version_history import changes


def record():
    return dict(id='draft_a', name='试用', revision=2, status='draft',
                factors=dict(building=dict(id='house')), numerics=dict(step_minutes=5),
                execution=dict(profile='balanced'))


def with_probes(old):
    new = deepcopy(old)
    new['revision'] += 1
    new['execution']['wall_observations'] = dict(building_id='house', frequency='Timestep', points=[
        dict(wall='W2', zone='R2', fields=['inward']), dict(wall='W1', zone='R1', fields=['outside','air'])])
    return new


class VersionProbeChanges(unittest.TestCase):
    def test_group_ids_do_not_depend_on_the_number_of_edits(self):
        old = record()
        old['factors']['scope'] = dict(period=[1,1,12,31])
        new = with_probes(old)
        new['name'] = '短期试用'
        new['factors']['scope']['period'] = [1,1,1,3]
        new['execution']['wall_observations']['points'].extend(
            dict(wall=f'W{n}', zone='R3', fields=['inside']) for n in range(3,18))
        diff = changes(old,new)
        self.assertEqual(diff['groups'],[dict(key='name',label='名称'),dict(key='scope',label='范围'),dict(key='probes',label='测点')])
        self.assertEqual(len(diff['details']),17)
        self.assertEqual(changes(old,deepcopy(old))['groups'],[])
        self.assertEqual(changes(None,old)['groups'],[])

    def test_add_and_remove(self):
        old = record()
        new = with_probes(old)
        added = changes(old, new)
        self.assertEqual(added['summary'], '新增 2 个墙面测点')
        self.assertEqual(added['details'], ['新增 W1（R1） · 墙外表面温度、所属房间室温 · 每 5 分钟',
                                            '新增 W2（R2） · 入室热流（内表面导热） · 每 5 分钟'])
        self.assertEqual(changes(new, old)['summary'], '移除 2 个墙面测点')

    def test_order_is_unimportant(self):
        old = with_probes(record())
        new = deepcopy(old)
        points = new['execution']['wall_observations']['points']
        points.reverse()
        points[0]['fields'].reverse()
        self.assertFalse(changes(old, new)['fields'])

    def test_metric_frequency_and_other_preferences(self):
        old = with_probes(record())
        new = deepcopy(old)
        new['execution']['wall_observations']['frequency'] = 'Hourly'
        new['execution']['wall_observations']['points'][0]['fields'] = ['inside']
        new['execution']['max_parallel'] = 2
        diff = changes(old, new)
        self.assertIn('执行偏好记录', diff['fields'])
        self.assertIn('调整 2 个墙面测点', diff['summary'])
        self.assertTrue(all('每 5 分钟 → 逐时' in row for row in diff['details']))
        self.assertIn('入室热流（内表面导热） → 墙内表面温度', diff['details'][1])

    def test_material_layer_and_solver_interval(self):
        old = with_probes(record())
        old['execution']['stack_response'] = [dict(wall='W1', layer=2, sha256='a'*64)]
        new = deepcopy(old)
        new['execution']['stack_response'][0]['sha256'] = 'b'*64
        self.assertIn('调整 1 个材料层测点', changes(old,new)['summary'])
        self.assertIn('第 2 层', changes(old,new)['details'][0])
        new['numerics']['step_minutes'] = 1
        self.assertTrue(all('每 5 分钟 → 每 1 分钟' in row for row in changes(old,new)['details']))

    def test_building_identity_and_empty_legacy_config(self):
        old = record()
        empty = deepcopy(old)
        empty['execution']['wall_observations'] = dict(points=[],frequency='Hourly')
        self.assertFalse(changes(old, empty)['fields'])
        new = with_probes(old)
        other = deepcopy(new)
        other['execution']['wall_observations']['building_id'] = 'house2'
        diff = changes(new, other)
        self.assertEqual(len(diff['details']),4)
        self.assertIn('新增 2 个墙面测点',diff['summary'])
        self.assertIn('移除 2 个墙面测点',diff['summary'])
