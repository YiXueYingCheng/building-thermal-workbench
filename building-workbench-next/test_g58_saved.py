"""Test the read-only result browser without simulation or site data."""
from contextlib import nullcontext
from datetime import date
from unittest import TestCase, mock

import g58_saved as saved

REF = dict(batch='batch_' + '1'*32, index=0, sha='d'*64)


class PairedRoomGeometry(TestCase):
    """Two synthetic boxes with the same plan at different possible heights."""
    def model(self, *, elevation=0, height=3, sill=1, door_x=.25, shift=0):
        faces, openings = {}, {}
        for zone, x, z, h in [('A', 0, elevation, height), ('B', 6, 0, 3)]:
            corners = [(x, 0), (x+4, 0), (x+4, 3), (x, 3)]
            points = [(a, b, c) for c in (z, z+h) for a, b in corners]
            for name, kind, order in [('floor', 'Floor', '0321'), ('roof', 'Roof', '4567'),
                                      ('south', 'Wall', '0154'), ('east', 'Wall', '1265'),
                                      ('north', 'Wall', '2376'), ('west', 'Wall', '3047')]:
                vertices = [dict(zip(('vertex_x_coordinate', 'vertex_y_coordinate',
                                     'vertex_z_coordinate'), points[int(i)])) for i in order]
                faces[zone+name] = dict(surface_type=kind, zone_name=zone, construction_name='base',
                                        outside_boundary_condition='Ground' if kind=='Floor' else 'Outdoors',
                                        vertices=vertices[shift:]+vertices[:shift])
        # epJSON openings use numbered coordinates, unlike the parent surfaces.
        for kind, left, low, width, high in [('Window', 2, sill, 1, sill+1),
                                              ('Door', door_x, 0, 1, 2)]:
            hole = dict(surface_type=kind, building_surface_name='Asouth',
                        construction_name='base', number_of_vertices=4)
            points = [(x, 0, elevation+z) for x,z in
                      [(left, low), (left+width, low), (left+width, high), (left, high)]]
            for i, point in enumerate(points[shift:]+points[:shift], 1):
                for axis, value in zip('xyz', point):
                    hole[f'vertex_{i}_{axis}_coordinate'] = value
            openings[kind] = hole
        return {'GlobalGeometryRules':{'rules':dict(coordinate_system='World',
                                                   vertex_entry_direction='Counterclockwise')},
                'Building':{'box':dict(north_axis=0)}, 'Zone':{'A':{}, 'B':{}},
                'BuildingSurface:Detailed':faces, 'FenestrationSurface:Detailed':openings}

    def rooms(self, model):
        source = nullcontext((None, 1, {}, {}, model, [], []))
        with mock.patch.object(saved.gr, '_source', return_value=source):
            rooms = saved.drawing(None, REF)['geometry']['rooms']
        return {room['zone']:room for room in rooms}

    def test_same_footprint_does_not_prove_same_envelope(self):
        baseline = self.rooms(self.model())
        reversed_wall = self.model()
        reversed_wall['BuildingSurface:Detailed']['Awest']['vertices'].reverse()
        for change, model in [('floor elevation', self.model(elevation=4)),
                              ('ceiling height', self.model(height=3.5)),
                              ('window elevation', self.model(sill=1.25)),
                              ('door position', self.model(door_x=.5)),
                              ('wall normal', reversed_wall)]:
            with self.subTest(change=change):
                other = self.rooms(model)
                self.assertEqual(other['A']['polygons'], baseline['A']['polygons'])
                self.assertNotEqual(other['A']['envelope_key'], baseline['A']['envelope_key'])
                self.assertEqual(other['B']['envelope_key'], baseline['B']['envelope_key'])

    def test_materials_order_and_cyclic_start_do_not_change_positions(self):
        baseline = self.rooms(self.model())
        for shift in range(4):
            model = self.model(shift=shift)
            for group in ('BuildingSurface:Detailed', 'FenestrationSurface:Detailed'):
                for item in model[group].values():
                    item['construction_name'] = 'different'
                model[group] = {k:dict(reversed(v.items())) for k,v in reversed(model[group].items())}
            with self.subTest(shift=shift):
                other = self.rooms(model)
                for zone in ('A', 'B'):
                    self.assertRegex(baseline[zone]['envelope_key'], r'^[a-f0-9]{64}$')
                    self.assertEqual(other[zone]['envelope_key'], baseline[zone]['envelope_key'])

    def test_mixed_case_references_still_include_openings_and_roof(self):
        model = self.model()
        baseline = self.rooms(model)['A']['envelope_key']
        model['FenestrationSurface:Detailed']['Door']['building_surface_name'] = 'ASOUTH'
        model['BuildingSurface:Detailed']['Aroof']['zone_name'] = 'a'
        self.assertEqual(self.rooms(model)['A']['envelope_key'], baseline)
        roof = model['BuildingSurface:Detailed']['Aroof']['vertices'][0]
        roof['vertex_z_coordinate'] += .2
        self.assertNotEqual(self.rooms(model)['A']['envelope_key'], baseline)
        roof['vertex_z_coordinate'] = 3
        door = model['FenestrationSurface:Detailed']['Door']
        for i in range(1, 5):
            door[f'vertex_{i}_x_coordinate'] += .25
        self.assertNotEqual(self.rooms(model)['A']['envelope_key'], baseline)

    def test_optional_space_and_resolved_space_keep_the_original_room(self):
        model = self.model()
        roof = model['BuildingSurface:Detailed']['Aroof']
        baseline = self.rooms(model)['A']['envelope_key']
        roof['space_name'] = ''
        self.assertEqual(self.rooms(model)['A']['envelope_key'], baseline)
        model['Space'] = {'Loft':dict(zone_name='a')}
        roof['space_name'] = 'LOFT'
        self.assertEqual(self.rooms(model)['A']['envelope_key'], baseline)
        # This face is part of the shell, but not a selectable outdoor roof.
        roof['outside_boundary_condition'] = 'Adiabatic'
        del roof['zone_name']
        self.assertEqual(self.rooms(model)['A']['envelope_key'], baseline)

    def test_bad_references_cannot_silently_remove_part_of_the_envelope(self):
        for issue in ('unknown host', 'duplicate opening', 'unknown zone', 'unknown space', 'conflict'):
            with self.subTest(issue=issue):
                model = self.model()
                holes = model['FenestrationSurface:Detailed']
                roof = model['BuildingSurface:Detailed']['Aroof']
                if issue == 'unknown host':
                    holes['Door']['building_surface_name'] = 'absent'
                elif issue == 'duplicate opening':
                    holes['DOOR'] = dict(holes['Door'])
                elif issue == 'unknown zone':
                    roof['zone_name'] = 'absent'
                else:
                    roof['space_name'] = 'Loft'
                    if issue == 'conflict':
                        model['Space'] = {'Loft':dict(zone_name='B')}
                rooms = self.rooms(model)
                self.assertEqual(set(rooms), {'A', 'B'})
                self.assertNotIn('envelope_key', rooms['A'])
                self.assertNotIn('envelope_key', rooms['B'])

    def test_unknown_orientation_or_invalid_boundary_cannot_confirm_a_match(self):
        model = self.model()
        model['Building']['box']['north_axis'] = 90
        self.assertEqual(self.rooms(model), {})
        model = self.model()
        del model['BuildingSurface:Detailed']['Aroof']['vertices'][0]['vertex_z_coordinate']
        rooms = self.rooms(model)
        self.assertNotIn('envelope_key', rooms['A'])
        self.assertEqual(rooms['B']['envelope_key'], self.rooms(self.model())['B']['envelope_key'])


class SpatialColumns(TestCase):
    """Two rooms, one verified source. No engine, file or network access."""
    def setUp(self):
        self.raw = dict(step_minutes=60)
        self.days = [date(2025, 7, 19)]
        self.rows = [dict(ReportDataDictionaryIndex=i, KeyValue='R'+str(i),
                          Name='Zone Mean Air Temperature', Units='C', Type='Avg',
                          IsMeter=0, ReportingFrequency='Hourly') for i in (13, 17)]
        self.columns = [dict(column=r['ReportDataDictionaryIndex'],
                             binding=dict(object=r['KeyValue'], variable=r['Name'], unit=r['Units'],
                                          statistic=r['Type'], saved=r['ReportingFrequency'])) for r in self.rows]
        self.payload = dict(REF, frequency='Hourly', columns=self.columns)

    def ask(self, **changes):
        source = nullcontext((None, 1, self.raw, dict(sql_sha256='e'*64), {}, self.days, self.rows))
        with mock.patch.object(saved.gr, '_source', return_value=source):
            return saved.field(None, dict(self.payload, **changes))

    def test_one_read_keeps_matching_slots_and_zero(self):
        data = {i:[dict(label='07-19', Hour=h, Minute=0, Value=(i-13)*h)
                   for h in range(1,25)] for i in (13,17)}
        with mock.patch.object(saved.tl,'interval_records',return_value=data) as points:
            out = self.ask(columns=self.columns[::-1])
            points.assert_called_once()
            self.assertEqual(points.call_args[0][3], [17,13])
            first, second = out['columns']
            self.assertEqual(first['points'][-1], ['07-19','07-19',1440,96.0])
            self.assertEqual(second['points'][0], ['07-19','07-19',60,0.0])
            self.assertEqual(first['key'], 'R17')
            self.assertEqual(second['key'], 'R13')
            self.assertEqual(self.ask(frequency='Daily')['columns'][1]['points'],
                             [['07-19','07-19',1440,50.0]])

    def test_a_gap_does_not_remove_valid_rooms_or_supply_synthetic_zeros(self):
        def read(*args, **kwargs):
            if 17 in args[3]:
                raise ValueError('incomplete')
            return {13:[dict(label='07-19',Hour=h,Minute=0,Value=24.5) for h in range(1,25)]}
        with mock.patch.object(saved.tl, 'interval_records',side_effect=read):
            healthy, gap = self.ask()['columns']
        self.assertEqual(len(healthy['points']), 24)
        self.assertEqual(gap, dict(column=17, error='incomplete'))

    def test_rejects_duplicate_unknown_displaced_and_unbound_columns(self):
        a,b=self.columns
        bad=[[a,a],[],[a,dict(b,column=999)],[a,dict(b,column=True)],
             [a,dict(column=17)],[a,dict(b,binding=a['binding'])]]
        with mock.patch.object(saved.tl,'interval_records') as read:
            for items in bad:
                with self.subTest(items=items), self.assertRaises(ValueError):
                    self.ask(columns=items)
            for kw in [dict(frequency='unknown'),dict(start='07-20'),dict(end='07-18')]:
                with self.subTest(kw=kw), self.assertRaises(ValueError):
                    self.ask(**kw)
            read.assert_not_called()

    def test_monthly_energy_cannot_fill_in_an_hour(self):
        for row, col in zip(self.rows, self.columns):
            row.update(Units='J',Type='Sum',ReportingFrequency='Monthly',Name=saved.gr.COOL)
            col['binding'].update(unit='J',statistic='Sum',saved='Monthly',variable=saved.gr.COOL)
        with mock.patch.object(saved.tl,'period_points') as read:
            out=self.ask()
            self.assertTrue(all('error' in r and 'points' not in r for r in out['columns']))
            read.assert_not_called()


class SavedRecords(TestCase):
    def setUp(self):
        self.column = dict(ReportDataDictionaryIndex=613, Name='Room temperature', KeyValue='R1',
                           Units='C', Type='Avg', IsMeter=0, ReportingFrequency='Zone Timestep')
        self.match = dict(object='R1', variable='Room temperature', unit='C',
                          saved='Zone Timestep', statistic='Avg')
        self.days = [date(2025, 7, 19)]

    def query(self, rows=(), **fields):
        raw = dict(step_minutes=5)
        source = nullcontext((None, 1, raw, {}, {}, self.days, [self.column]))
        with mock.patch.object(saved.gr, '_source', return_value=source), \
             mock.patch.object(saved, '_curve', return_value=iter(rows)):
            return saved.curve(None, dict(REF, **dict({'column':613}, **fields)))

    def test_identity_requires_an_explicit_index_and_fingerprint(self):
        self.assertEqual(saved.ref(dict(REF, ignored='x')), REF)
        for diff in (dict(batch='batch'), dict(sha=''), dict(index=-1), dict(index=False)):
            with self.assertRaises(ValueError):
                saved.ref(dict(REF, **diff))

    def test_column_number_is_not_an_identity(self):
        saved._check_binding(self.column, self.match)
        for diff in (dict(variable='Wind'), dict(unit='F'), dict(object='R2'), dict(statistic='Sum'),
                     dict(saved='Monthly')):
            with self.assertRaisesRegex(ValueError, '编号与所选'):
                self.query(binding=dict(self.match, **diff))

    def test_no_unsolicited_columns_or_schedules(self):
        for request in (dict(column=True), dict(column=40)):
            with self.assertRaises(ValueError):
                self.query(**request)
        self.column['ScheduleName'] = 'Not continuous'
        with self.assertRaisesRegex(ValueError, '连续记录'):
            self.query()

    def test_no_expansion_or_out_of_period(self):
        self.column['ReportingFrequency'] = 'Monthly'
        with self.assertRaisesRegex(ValueError, '较粗'):
            self.query(frequency='Hourly')
        with self.assertRaisesRegex(ValueError, '日期'):
            self.query(start='07-18')

    def test_midnight_and_hourly_averages(self):
        data = [('07-19','07-19',m, m/5) for m in range(5,1441,5)]
        result = self.query(data, binding=self.match, frequency='Hourly')
        self.assertEqual(result['source_count'],288)
        self.assertEqual(len(result['points']),24)
        self.assertEqual(result['points'][0],['07-19','07-19',60,6.5])
        self.assertEqual(result['points'][-1],['07-19','07-19',1440,282.5])

    def test_energies_are_summed_then_converted(self):
        self.column.update(Type='Sum', Units='J', Name='Latent energy')
        data = [('07-19','07-19',m, 18000.0) for m in range(5,1441,5)]
        result = self.query(data,frequency='Daily')
        self.assertEqual(result['unit'], 'kWh')
        self.assertAlmostEqual(result['points'][0][3],1.44)

    def test_map_sensible_rollup_agrees_with_reader(self):
        fine = dict(self.column, Name=saved.gr.COOL, Type='Sum', Units='J')
        native = dict(fine, ReportDataDictionaryIndex=614, ReportingFrequency='Daily')
        readings = [('07-19','07-19',m,18000.0) for m in range(5,1441,5)]
        for allowed, changes, extra in (
                (True, {}, []),
                (False, {'time_detail':{'frequency':'Daily'}}, []),
                (False, {'output_contract':'daily_sensible_reference_v1'}, []),
                (False, {'output_contract':'timeseries_daily_v1'}, []),
                (False, {'pending_warnings':['check']}, []),
                (False, {}, [native])):
            raw = dict(step_minutes=5, mode='controlled', status='passed', **changes)
            def fixture(*args, **kwargs):
                return nullcontext((None, 1, raw, {'registered_status':'passed'}, {},
                                    self.days, [fine] + extra))
            with self.subTest(changes=changes, native=bool(extra)), \
                 mock.patch.object(saved.gr, '_source', side_effect=fixture), \
                 mock.patch.object(saved.geometry, 'build', return_value={}), \
                 mock.patch.object(saved, '_sources', return_value=[]), \
                 mock.patch.object(saved, '_curve', return_value=readings) as read:
                self.assertIs(saved.drawing(None, REF)['sensible_rollup_allowed'], allowed)
                read.assert_not_called()
                hourly = saved.curve(None, dict(REF, column=613, frequency='Hourly'))
                self.assertEqual(len(hourly['points']), 24)
                for freq in ('Daily', 'Monthly', 'Run Period'):
                    query = dict(REF, column=613, frequency=freq)
                    if allowed:
                        self.assertAlmostEqual(saved.curve(None, query)['points'][0][-1], 1.44)
                    else:
                        with self.assertRaisesRegex(ValueError, '原生逐日'):
                            saved.curve(None, query)

    def test_required_daily_sensible_record_is_still_readable(self):
        self.column.update(Name=saved.gr.HEAT, Type='Sum', Units='J', ReportingFrequency='Daily')
        native = [('07-19','07-19',1440,3600000.0)]
        for freq in ('Daily', 'Monthly', 'Run Period'):
            with self.subTest(freq=freq):
                self.assertAlmostEqual(self.query(native,frequency=freq)['points'][0][-1], 1.0)

    def test_state_is_not_an_average(self):
        self.column.update(KeyValue='EMS', Name='R1 Control Mode')
        with self.assertRaisesRegex(ValueError, '控制状态'):
            self.query(frequency='Daily')

    def test_partial_month_weights_match_actual_coverage(self):
        self.days = [date(2025,7,30), date(2025,7,31),date(2025,8,1)]
        self.column['ReportingFrequency'] = 'Monthly'
        data = [('07-30','07-31',1440,20),('08-01','08-01',1440,23)]
        self.assertAlmostEqual(self.query(data,frequency='Run Period')['points'][0][-1],21)
        with self.assertRaisesRegex(ValueError, '全期'):
            self.query(data,frequency='Run Period',start='07-31')

    def test_unverified_position_still_has_an_inventory(self):
        model = {'BuildingSurface:Detailed':{'S1':dict(surface_type='Wall', zone_name='R1',
                  outside_boundary_condition='Outdoors')}, 'Zone':{'R1':{}}}
        source = nullcontext((None, 1, {}, {}, model, self.days, []))
        with mock.patch.object(saved.gr, '_source', return_value=source), \
             mock.patch.object(saved.geometry,'build',side_effect=ValueError('no geometry')), \
             mock.patch.object(saved.gr,'_fields',return_value=([],None)), \
             mock.patch.object(saved.gr,'_objects',return_value=([],[])):
            answer = saved.drawing(None,REF)
        self.assertEqual(answer['geometry']['floors'],[])
        self.assertEqual([o['id'] for o in answer['objects']],['R1','S1'])
        self.assertEqual(answer['objects'][-1]['zone'],'R1')

    def test_spaces_must_agree_with_explicit_room(self):
        face = dict(surface_type='Wall', outside_boundary_condition='Outdoors', space_name='a')
        model = {'BuildingSurface:Detailed':{'S1':face, 'S2':dict(face,zone_name='R2')},
                 'Zone':{'R1':{},'R2':{}}, 'Space':{'a':{'zone_name':'R1'}}}
        with mock.patch.object(saved.gr,'_fields',return_value=([],None)), \
             mock.patch.object(saved.gr,'_objects',return_value=([],[])):
            rows = saved._sources([],model,{})
        self.assertEqual(rows[-2]['zone'],'R1')
        self.assertIsNone(rows[-1]['zone'])
        self.assertFalse(rows[-1]['series']['air'])


class ResultControlSelection(TestCase):
    """Reading the thermostat is independent of additional result channels."""

    def samples(self, root):
        import json
        import sqlite3
        from contextlib import closing
        from foundation import digest, sha
        parent = root / 'data' / 'execution'
        review = 'review_' + '5'*32
        folder = parent / 'reviews' / review
        folder.mkdir(parents=True)
        operation = dict(thermal_control=dict(mode='dual', heating=16, cooling=26, humidity=60))
        record = dict(id='draft_'+'7'*32, revision=2,
                      factors=dict(condition=dict(operation=operation)))
        (folder/'record.json').write_text(json.dumps(record), encoding='utf8')
        cases = [dict(index=i, city='Demo', step_minutes=5, mode=mode, period=[7,19,7,21])
                 for i, mode in enumerate(('controlled', 'natural'))]
        plan = dict(id=review, record_sha256=digest(record), record_id=record['id'],
                    revision=2, record_name='Example', cases=cases)
        (folder/'plan.json').write_text(json.dumps(plan), encoding='utf8')
        with closing(sqlite3.connect(parent/'queue.sqlite')) as db:
            db.execute('CREATE TABLE batches (id TEXT, review TEXT, plan TEXT, checksum TEXT, created TEXT)')
            db.execute('CREATE TABLE jobs (batch TEXT, idx INTEGER, status TEXT, result_sha256 TEXT)')
            for tag in ('a','b'):
                batch = 'batch_'+tag*32
                db.execute('INSERT INTO batches VALUES(?,?,?,?,?)',
                           (batch, review, json.dumps(plan), sha(folder/'plan.json'), '2026-01-01'))
                for i in range(2):
                    db.execute('INSERT INTO jobs VALUES(?,?,?,?)',(batch,i,'passed',tag*64))
            db.commit()
        return folder, operation['thermal_control']

    def test_no_additional_meter_selected(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder, control = self.samples(root)
            options = saved.choices(root)
            self.assertEqual(options['skipped'], 0)
            self.assertEqual([r['control'] for r in options['rows']], [control, None, control, None])
            self.assertTrue(all(r['layer_history']['status']=='unknown' and 'paired_control' not in r
                                for r in options['rows']))

    def test_changed_frozen_record_is_not_presented_as_an_ordinary_thermostat(self):
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder, _ = self.samples(root)
            (folder/'record.json').write_text('{}', encoding='utf8')
            options = saved.choices(root)
            self.assertEqual(options['rows'], [])
            self.assertEqual(options['skipped'], 2)
            (folder/'record.json').unlink()
            self.assertEqual(saved.choices(root), options)
