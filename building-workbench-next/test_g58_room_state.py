"""Synthetic room state checks. No workspace, engine or site data required."""
from contextlib import contextmanager
from unittest import TestCase, mock

from component_library import payload_hash
import g58_contrast as contrast
import g58_room_state as state
import g58_saved as saved
import test_g58_difference as fixture


def room_record(rooms):
    usage = dict(kind='usage', id='component_'+'1'*32, revision=1, name='demo', created='fixture',
                 content=dict(building_id='box', rooms=rooms))
    usage['sha256'] = payload_hash(usage)
    return dict(factors=dict(building=dict(id='box',usage_profile=usage)))


class Equipment(TestCase):
    def setUp(self):
        self.model = {
            'Zone': {'A': {}, 'B': {}}, 'BuildingSurface:Detailed': {},
            'ZoneControl:Thermostat': {'sensor':dict(zone_or_zonelist_name='a')},
            'ZoneHVAC:EquipmentConnections': {'line':dict(zone_name='A',zone_conditioning_equipment_list_name='list')},
            'ZoneHVAC:EquipmentList': {'LIST':dict(equipment=[dict(
                zone_equipment_object_type=state._IDEAL,zone_equipment_name='Unit')])},
            state._IDEAL: {'unit': {}},
        }
        self.rows = [dict(zone='a',conditioned=True),dict(zone='B',conditioned=False)]
        self.profile = state.profile(room_record(self.rows))

    def states(self, config=None, mode='controlled', observed=()):
        return {k:v[0] for k,v in state.classify(self.model,dict(mode=mode),config,observed).items()}

    def test_no_load_output_does_not_mean_unconditioned(self):
        for flags in (None, self.profile):
            rooms = saved._sources([],self.model,dict(mode='controlled'),flags)
            a,b = rooms
            self.assertEqual(a['conditioning'],'conditioned')
            self.assertEqual(a['systems'],['unit'])
            self.assertEqual(a['series']['zc'],{})
            self.assertEqual(b['conditioning'],'unconditioned')
            self.assertEqual(b['systems'],[])
            self.assertTrue(a['conditioning_reason'] and b['conditioning_reason'])
        # A thermostat on a zone list must not go unnoticed.
        self.model['ZoneList'] = {'FLOOR':dict(zones=[dict(zone_name='a'),dict(zone_name='b')])}
        self.model['ZoneControl:Thermostat']['sensor']['zone_or_zonelist_name'] = 'floor'
        self.assertEqual(self.states(self.profile), {'A':'conditioned','B':'unknown'})

    def test_no_room_identity_inferred_from_names_or_partial_evidence(self):
        self.assertEqual(self.states(self.profile,observed=['unbound'])['B'],'unknown')
        self.model[state._IDEAL]['B'] = {}
        self.assertEqual(self.states(self.profile)['B'],'unknown')
        del self.model[state._IDEAL]['B']
        self.model['HVACTemplate:Zone:IdealLoadsAirSystem'] = {'B':dict(zone_name='B')}
        self.assertEqual(self.states(self.profile)['B'],'unknown')
        self.model = {'Zone':{'A':{}, 'B':{}}}
        self.assertEqual(self.states(), {'A':'unknown','B':'unknown'})
        self.assertEqual(self.states(self.profile), {'A':'unknown','B':'unconditioned'})
        self.assertEqual(self.states(self.profile,'natural'), {'A':'unconditioned','B':'unconditioned'})

    def test_frozen_profile_must_be_identifiable_and_consistent(self):
        for entries in (self.rows[:1],self.rows+[dict(zone='b',conditioned=True)],
                        [self.rows[0],dict(zone='B',conditioned=0)],
                        [self.rows[0],dict(zone='B',conditioned=False,hvac={})]):
            self.assertEqual(self.states(state.profile(room_record(entries)))['B'],'unknown')
        record = room_record(self.rows)
        record['factors']['building']['usage_profile']['name'] = 'edited'
        self.assertEqual(self.states(state.profile(record)),{'A':'unknown','B':'unknown'})
        self.assertEqual(self.states({'a':False,'b':True}),{'A':'unknown','B':'unknown'})

    def test_broken_or_duplicate_connections_are_not_an_absence(self):
        links = self.model['ZoneHVAC:EquipmentConnections']
        links['extra'] = dict(links['line'])
        self.assertEqual(self.states(self.profile)['A'],'unknown')
        links['extra']['zone_name'] = 'B'
        self.assertEqual(self.states(self.profile), {'A':'unknown','B':'unknown'})
        del links['extra']
        del self.model['ZoneHVAC:EquipmentList']['LIST']
        self.assertEqual(self.states(self.profile)['A'],'unknown')
        links.clear()
        self.assertEqual(self.states(self.profile)['A'],'unknown')


class Status(TestCase):
    """Keep the existing difference fixture's real SQLite, grid and inventory readers."""
    def setUp(self):
        self.pair = fixture.RoomDifferences()
        self.addCleanup(self.pair.doCleanups)
        self.pair.setUp()
        self.grid = self.pair.grid
        self.enterContext(mock.patch.object(contrast.g, '_source', self.source))
        self.enterContext(mock.patch.object(contrast, '_info', self.info))

    def info(self, root, ref, raw, meta, model):
        info = self.pair.info(root,ref,raw,meta,model)
        info['_profile'] = self.grid.opts(ref).get('profile')
        return info

    @contextmanager
    def source(self, root, **ref):
        opts = self.grid.opts(ref)
        with self.pair.source(root, **ref) as opened:
            db, _, _, _, model, _, rows = opened
            model['ZoneControl:Thermostat'] = {z:dict(zone_or_zonelist_name=z) for z in 'AB'}
            if opts.get('unconditioned'):
                for k in ('ZoneControl:Thermostat','ZoneHVAC:EquipmentConnections','ZoneHVAC:EquipmentList'):
                    del model[k]['B']
                del model[state._IDEAL]['SYS B']
                rows[:] = [r for r in rows if r['KeyValue']!='SYS B']
            if opts.get('bad_dictionary'):
                row = next(r for r in rows if r['KeyValue']=='SYS B' and r['Name']==contrast.g.COOL)
                if opts['bad_dictionary']=='duplicate':
                    rows.append(dict(row))
                else:
                    row['ScheduleName']='partial'
            if opts.get('bad_clock'):
                db.execute('INSERT INTO Time SELECT * FROM Time WHERE TimeIndex=1')
            yield opened

    def check(self, status, metric='zc', grain='hour', **kwargs):
        row = self.pair.read(metric,grain,zones=('B',),**kwargs)['rooms'][0]
        self.assertEqual(row['status'],status,row)
        if status=='available':
            self.assertTrue(row['available'])
            self.assertEqual(row['reason'],'')
        else:
            self.pair.assert_gap(row)
        return row

    def test_both_sides_reported_without_inventing_zeros(self):
        self.grid.left = dict(unconditioned=True)
        row = self.check('not_applicable')
        self.assertIn('参考侧',row['reason'])
        self.assertIn('对照侧',row['reason'])
        self.assertIn('已登记',row['reason'])
        self.assertEqual(row['sources']['left']['conditioning'],'unconditioned')
        self.assertEqual(row['sources']['right']['conditioning'],'conditioned')
        self.grid.right = dict(omit_b='zc')
        reverse = self.check('not_applicable',reverse=True)
        self.assertIn('未保存',reverse['reason'])
        self.assertIn('未配置空调',reverse['reason'])
        self.assertEqual(reverse['sources']['right']['conditioning'],'unconditioned')
        self.grid.right = dict(unconditioned=True)
        self.check('not_applicable')
        self.grid.right.update(shape=dict(elevation=5))
        self.check('conflict')

    def test_zero_gap_missing_coarse_and_broken_columns_are_distinct(self):
        self.assertEqual(self.check('available','zh')['delta'],[0.]*72)
        self.assertIn('逐时',self.check('coarse',grain='step')['reason'])
        self.grid.right = dict(omit_b='zc')
        self.check('missing')
        self.check('missing','zt')
        for error in (dict(orphan=True),dict(gap='zc'),dict(duplicate='zc'),dict(avg='zc'),
                      dict(bad_unit='zc'),dict(bad_dictionary='duplicate'),dict(bad_dictionary='scheduled'),
                      dict(profile={'a':True,'b':False}),dict(bad_clock=True),
                      dict(review=dict(eligible=True,reason='仅整栋全年')),dict(building='another')):
            with self.subTest(error=error):
                self.grid.right = error
                self.check('conflict')
        self.grid.right = dict(mismatch=True)
        self.check('conflict','st')
        self.check('available','sl')

    def test_unresolved_controller_and_displaced_time_or_space_are_conflicts(self):
        for opts in (dict(unconditioned=True,profile={'a':True,'b':True}),
                     dict(unconditioned=True,building='another'),dict(start=(4,1)),
                     dict(shape=dict(envelope_key='changed')),dict(shape=dict(envelope_key=None))):
            with self.subTest(opts=opts):
                self.grid.right = opts
                self.check('conflict')
        self.grid.right = dict(step=2)
        self.check('conflict',grain='step')

    def test_invalid_columns_do_not_hide_valid_neighbors(self):
        self.grid.right = dict(bad_dictionary='duplicate')
        b,a = self.pair.read()['rooms']
        self.assertEqual((b['status'],a['status']),('conflict','available'))
        self.assertEqual(a['delta'],[0.]*72)
