"""Offline OneFlow tests. Use real dictionary, SQL join and interval guards."""
from contextlib import contextmanager
from unittest import TestCase, mock
import sqlite3
from urllib.parse import urlsplit, parse_qs

import research_questions as rq

BATCH = 'batch_' + 'f' * 32
QUERY = dict(batch=BATCH, index='0', sha='a' * 64, surface='TestRoof')


class ResearchQuestions(TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
        CREATE TABLE Zones(ZoneIndex,ZoneName);
        INSERT INTO Zones VALUES(1,'Room'),(2,'Other');
        CREATE TABLE Surfaces(SurfaceName,ClassName,ZoneIndex,ExtBoundCond);
        INSERT INTO Surfaces VALUES('TestRoof','Roof',1,0),('RoofB','Roof',2,0),
            ('NotRoof','Wall',1,0),('Ceiling','Roof',1,2);
        CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex,KeyValue,Name,Type,Units,ReportingFrequency,IsMeter);
        INSERT INTO ReportDataDictionary VALUES
            (7,'TESTROOF','Surface Outside Face Temperature','Avg','C','Hourly',0),
            (8,'ROOM','Zone Mean Air Temperature','Avg','C','Hourly',0),
            (9,'Other','Zone Mean Air Temperature','Avg','C','Hourly',0),
            (10,'TESTROOF','Surface Inside Face Temperature','Avg','C','Hourly',0),
            (11,'ROOM','Zone Operative Temperature','Avg','C','Hourly',0),
            (12,'TESTROOF','Surface Inside Face Conduction Heat Transfer Rate per Area','Avg','W/m2','Hourly',0);
        CREATE TABLE Time(TimeIndex,Year,Month,Day,Hour,Minute,Interval,SimulationDays,EnvironmentPeriodIndex,IntervalType,WarmupFlag);
        CREATE TABLE ReportData(ReportDataDictionaryIndex,TimeIndex,Value);
        """)
        for i in range(1, 25):
            db.execute('INSERT INTO Time VALUES(?,2020,6,1,?,0,60,1,1,1,0)', (i, i))
            for v, peak in ((7, 15), (8, 13), (9, 16), (10, 22), (11, 14), (12, 21)):
                db.execute('INSERT INTO ReportData VALUES(?,?,?)', (v, i, (0 if v == 12 else 28)-abs(peak-i)))
        self.meta = dict(batch=BATCH, index=0, registered_status='passed', review_info=None, step_minutes=5,
                         period=[6, 1, 6, 1], city='测试地点', acceptance_note='ok', sql_sha256='b'*64,
                         view_token='unchanged', summary_sha256=QUERY['sha'])
        self.calls = 0
        self.observations = None
        self.children = {}

        @contextmanager
        def fake_source(root, batch, index):
            self.calls += 1
            sql, meta = self.children.get((batch,index), (db,self.meta))
            yield sql, dict(period=meta['period'], step_minutes=meta['step_minutes'], mode='controlled',
                            wall_observations=self.observations), 1, dict(meta)
        patch = mock.patch.object(rq.timeline, 'source', fake_source)
        patch.start()
        self.addCleanup(patch.stop)

    def read(self, **kw):
        return rq.handle(None, dict(QUERY, **kw))

    def add_steps(self, db):
        step = self.meta['step_minutes']
        n = self.meta['period'][3]*1440//step
        db.execute("""INSERT INTO ReportDataDictionary
            SELECT ReportDataDictionaryIndex+10,KeyValue,Name,Type,Units,'Zone Timestep',0
            FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (7,8)""")
        db.executemany("INSERT INTO Time VALUES(?,2020,6,?,?,?,?,?,1,-1,0)",
                       ((1000+i, i*step//1440+1, (i*step%1440+step)//60, (i*step+step)%60,
                         step, i*step//1440+1) for i in range(n)))
        db.executemany("INSERT INTO ReportData VALUES(?,?,?)",
                       ((v,1000+i,42+v-i%12) for v in (17,18) for i in range(n)))

    def test_auto_respects_dictionary_ids_even_when_both_frequencies_exist(self):
        self.add_steps(self.db)
        self.assertEqual(self.read()['saved_minutes'],5)
        for params in (dict(surface_id=7),dict(air_id=8),dict(surface_id=7,air_id=8)):
            with self.subTest(params=params):
                self.assertEqual(self.read(**params)['saved_minutes'],60)
        for params in (dict(surface_id=7,air_id=18),dict(frequency='Timestep',air_id=8)):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.read(**params)

    def test_auto_uses_the_complete_hourly_window_when_steps_exceed_limit(self):
        self.meta.update(step_minutes=1,period=[6,1,6,9])
        self.db.executemany('INSERT INTO Time VALUES(?,2020,6,?,?,0,60,?,1,1,0)',
                            ((i+1,i//24+1,i%24+1,i//24+1) for i in range(24,216)))
        self.db.executemany('INSERT INTO ReportData VALUES(?,?,?)',
                            ((v,i,v+i) for i in range(25,217) for v in (7,8)))
        self.add_steps(self.db)
        x = self.read()
        self.assertEqual((x['status'],x['frequency'],x['saved_minutes'],len(x['series'])),
                         ('ready','Hourly',60,216))
        self.assertEqual((x['series'][-1]['date'],x['series'][-1]['outside']),('06-09',223))
        self.assertIn('12,000',x['frequency_note'])
        self.assertIn('逐时',x['frequency_note'])
        self.assertEqual(self.read(end='06-08',start='06-01')['saved_minutes'],1)
        for params in (dict(frequency='Timestep'),dict(air_id=18)):
            with self.subTest(params=params), self.assertRaisesRegex(ValueError,'缩短'):
                self.read(**params)
        self.db.execute('DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=7')
        with self.assertRaisesRegex(ValueError,'缩短'):
            self.read()
        self.assertEqual(self.read(frequency='Hourly')['missing'],['outside'])

    def test_partial_hourly_only_reuses_a_verified_child_without_a_budget(self):
        import research_flow as flow
        parent = dict(batch=BATCH,index=0,sha=QUERY['sha'],parent=None,status='passed',
                      period=self.meta['period'],purpose=dict(state='automatic'))
        ref = dict(batch=BATCH,index=0,sha256=QUERY['sha'])
        child = dict(parent,batch='batch_'+'d'*32,parent=ref,sha='c'*64)
        other = dict(batch=child['batch'],index=0,sha256=child['sha'])
        sql = sqlite3.connect(':memory:')
        self.addCleanup(sql.close)
        sql.row_factory = sqlite3.Row
        self.db.commit()
        self.db.backup(sql)
        self.add_steps(sql)
        self.children[child['batch'],0] = (sql,dict(self.meta,batch=child['batch'],
            summary_sha256=child['sha'],sql_sha256='d'*64))
        self.db.execute("DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=7")
        lookup = dict(city='测试地点',surface='TestRoof')
        hit = dict(reusable=True,source=other,target=ref,sql_sha256='d'*64,
                   reason='verified',physical_digest='e'*64)
        with mock.patch.object(flow,'find_sources',return_value=[parent,child]), \
                mock.patch('output_reuse.reuse',return_value=hit) as reuse, \
                mock.patch('probe_planning.resolve') as plan, mock.patch('output_footprint.footprint'):
            explicit = flow.resolve(None,None,dict(lookup,frequency='Hourly'))
            self.assertEqual(explicit['status'],'missing')
            reuse.assert_not_called()
            x = flow.resolve(None,None,lookup)
            reuse.assert_called_once_with(None,ref,other,'selected',
                points=[dict(wall='TestRoof',zone='Room',fields=['outside','air'])])
            self.assertEqual((x['status'],x['new_cases'],x['original']['batch']),('ready',0,BATCH))
            a = x['answer']
            self.assertEqual((a['source']['batch'],a['saved_minutes'],len(a['series'])),(child['batch'],5,288))
            self.assertEqual((a['series'][0]['outside'],a['series'][0]['air']),(59,60))
            self.assertEqual(parse_qs(urlsplit(x['query_url']).query)['batch'],[BATCH])
            for field in ('surface_peak','air_peak'):
                for key in ('chart_url','reading_url','catalog_url'):
                    pin=parse_qs(urlsplit(a['days'][0][field][key]).query)
                    self.assertEqual((pin['batch'],pin['sha']),([child['batch']],[child['sha']]))
            self.assertEqual(parse_qs(urlsplit(x['link']).query)['sha'],[child['sha']])
            self.assertEqual(parse_qs(urlsplit(a['links']['explorer']).query)['variables'],['17,18'])
            self.assertEqual(rq.handle(None,parse_qs(urlsplit(x['link']).query))['series'],a['series'])
            reuse.return_value = dict(hit,sql_sha256='0'*64)
            with self.assertRaisesRegex(ValueError,'复用依据'):
                flow.resolve(None,None,lookup)
            reuse.return_value = dict(reusable=False,reason='需复核')
            miss = flow.resolve(None,None,lookup)
            self.assertEqual((miss['status'],miss['answer']['missing']),('missing',['outside']))
            self.assertNotIn('plan',miss)
            self.assertNotIn('reuse',miss)
            child['purpose'] = dict(state='unexamined')
            reuse.reset_mock()
            self.assertEqual(flow.resolve(None,None,lookup)['status'],'missing')
            child['purpose'] = dict(state='automatic')
            self.observations = dict(frequency='Timestep',points=[dict(zone='Room',fields=['air'])])
            self.assertEqual(flow.resolve(None,None,lookup)['status'],'missing')
            reuse.assert_not_called()
            plan.assert_not_called()

    def test_catalog_without_case(self):
        x = rq.handle(None, {'catalog': ['1']})
        self.assertEqual(x['focus']['outside'], ['outside', 'air'])
        self.assertEqual(x['quantities']['inward']['sql_unit'], 'W/m2')
        self.assertEqual(self.calls, 0)

    def test_hours_not_step_signed_first_and_last_interval(self):
        x = rq.handle(None, {k: [v] for k,v in QUERY.items()})
        self.assertEqual(x['status'], 'ready')
        self.assertIsNone(x['requested_minutes'])
        self.assertEqual([d['saved_minutes'] for d in x['required']], [60, 60])
        self.assertEqual((x['frequency'], x['saved_minutes'], x['expected']), ('Hourly', 60, 24))
        self.assertEqual((x['series'][0]['start'], x['series'][-1]['end']), ('00:00', '24:00'))
        self.assertEqual(x['days'][0]['delta_minutes'], -120)
        self.assertEqual(x['days'][0]['air_peak']['point'], 12)
        self.assertEqual(parse_qs(urlsplit(x['links']['explorer']).query)['variables'], ['7,8'])

    def test_brief_peak_positions_follow_saved_intervals(self):
        import research_flow as flow
        row=dict(status='passed',sha=QUERY['sha'],batch=BATCH,index=0,period=self.meta['period'],
                 step_minutes=5,parent=None,purpose=dict(state='automatic'))
        with mock.patch.object(flow,'find_sources',return_value=[row]), mock.patch('output_footprint.footprint'):
            data=flow.resolve(None,None,dict(city='测试地点',surface='TestRoof',minutes='60',brief='1'))
            p=lambda url: parse_qs(urlsplit(url).query)
            answer=data['answer']
            self.assertNotIn('series',answer)
            self.assertEqual(answer['intervals_returned_in_full'],24)
            self.assertEqual(p(data['query_url'])['sha'],[QUERY['sha']])
            self.assertNotIn('brief',p(data['full_url']))
            full=flow.resolve(None,None,p(data['full_url']))
            self.assertEqual(len(full['answer']['series']),24)
            self.assertEqual(full['answer']['days'],answer['days'])
            for name,variable in [('surface_peak',7),('air_peak',8)]:
                peak=answer['days'][0][name]
                lookup=p(peak['reading_url'])
                for link in [lookup,p(peak['catalog_url'])]:
                    self.assertEqual(link['variable'],[str(variable)])
                    self.assertEqual(link['time'],[peak['start']])
                    self.assertEqual(link['sha'],[QUERY['sha']])
                self.assertEqual(p(peak['chart_url'])['point'],[str(peak['point'])])
                self.assertEqual(lookup['start'],['06-01'])

    def test_requested_step_is_not_saved_frequency(self):
        x = self.read(frequency='Timestep')
        self.assertEqual((x['status'], x['requested_minutes'], x['target_minutes']), ('missing', 5, 5))
        self.assertIsNone(x['saved_minutes'])
        self.assertEqual(x['series'], [])
        self.assertIn('逐时', x['frequency_note'])
        alt = x['alternative']
        self.assertEqual((alt['frequency'],alt['count'],alt['variables']), ('Hourly',24,[7,8]))
        q = parse_qs(urlsplit(alt['link']).query)
        for k,v in QUERY.items():
            self.assertEqual(q[k], [v])
        self.assertEqual(q['frequency'], ['Hourly'])
        self.assertEqual(x['days'], [])
        for d in x['required']:
            self.assertEqual(d['registered_frequencies'], ['Hourly'])
            self.assertIsNone(d['saved_minutes'])

    def test_flow_prefers_a_real_pair_without_requesting_a_budget(self):
        import research_flow as flow
        row = dict(status='passed',sha=QUERY['sha'],batch=BATCH,index=0,period=self.meta['period'],
                   parent=None,purpose=dict(state='automatic'))
        with mock.patch.object(flow,'find_sources',return_value=[row]), \
                mock.patch('probe_planning.resolve') as plan, mock.patch('output_footprint.footprint'):
            ready = flow.resolve(None,None,dict(QUERY))
            self.assertEqual((ready['status'],ready['new_cases']),('ready',0))
            self.assertEqual(ready['scope']['frequency'],'auto')
            self.assertEqual(ready['answer']['saved_minutes'],60)
            self.assertIn('逐时区间均值', ready['frequency_note'])
            self.assertEqual(ready['answer']['days'][0]['delta_minutes'],-120)
            plan.assert_not_called()
            plan.return_value = dict(checked=0,rejected=[],reused=None,derivation={},new_cases=1,review=None)
            missing = flow.resolve(None,None,dict(QUERY,frequency='Timestep'))
            self.assertEqual(missing['status'],'missing')
            self.assertEqual(missing['answer']['alternative']['frequency'],'Hourly')
            self.assertEqual(missing['answer']['series'],[])
            self.assertIn('逐时区间均值',missing['message'])
            self.assertNotIn('建议只补',missing['message'])
            plan.assert_called_once()
            self.assertNotIn('prepare',plan.call_args.kwargs)

    def test_alternate_pair_must_exist_and_be_continuous(self):
        self.db.execute('DELETE FROM ReportData WHERE TimeIndex=3 AND ReportDataDictionaryIndex=8')
        with self.assertRaises(ValueError):
            self.read(frequency='Timestep')
        self.db.execute("UPDATE ReportDataDictionary SET ReportingFrequency='Monthly' WHERE ReportDataDictionaryIndex=8")
        self.assertNotIn('alternative',self.read(frequency='Timestep'))

    def test_alternate_must_not_resolve_duplicate_records_by_order(self):
        self.db.execute("INSERT INTO ReportDataDictionary VALUES(14,'ROOM','Zone Mean Air Temperature','Avg','C','Hourly',0)")
        self.assertNotIn('alternative',self.read(frequency='Timestep'))
        self.assertEqual(self.read()['status'],'choose')

    def test_one_verified_series_does_not_establish_a_pair(self):
        self.db.execute("UPDATE ReportDataDictionary SET ReportingFrequency='Monthly' WHERE ReportDataDictionaryIndex=8")
        x = self.read(frequency='Hourly')
        self.assertEqual(x['status'], 'missing')
        self.assertIsNone(x['saved_minutes'])
        self.assertEqual([d['saved_minutes'] for d in x['required']], [60, None])
        self.assertEqual(len(x['series']), 24)
        self.assertIn('逐月', x['frequency_note'])

    def test_unknown_surface_cannot_assert_saved_minutes(self):
        x = self.read(surface='S_204', frequency='Timestep')
        self.assertIsNone(x['saved_minutes'])
        self.assertEqual(x['requested_frequency'], 'Timestep')
        self.assertFalse(x['required'])
        self.assertIn('无法确认', x['frequency_note'])

    def test_inward_uses_signed_maximum_and_distinct_units(self):
        x = self.read(focus='inward')
        self.assertEqual(x['days'][0]['surface_peak']['value'], 0)
        self.assertEqual(x['days'][0]['delta_minutes'], -480)
        self.assertEqual([m['unit'] for m in x['required']], ['W/m²', '°C'])

    def test_missing_and_wrong_objects(self):
        q = dict(QUERY)
        del q['surface']
        x = rq.handle(None, q)
        self.assertEqual([r['surface'] for r in x['surfaces']], ['RoofB', 'TestRoof'])
        for name in ['NotRoof','Ceiling','S_204','Unknown']:
            x = self.read(surface=name)
            self.assertEqual((x['status'], x['series'], x['suggestion']), ('choose', [], None))
        self.assertEqual(self.read(surface='RoofB')['missing'], ['outside'])

    def test_failure_or_review_is_not_adoption(self):
        self.meta['registered_status'] = 'review'
        with self.assertRaises(ValueError):self.read()
        self.meta.update(registered_status='passed', review_info={'accepted': True})
        with self.assertRaises(ValueError):self.read()

    def test_stale_or_bad_parameters(self):
        for kw in [dict(sha='b'*64),dict(start='06-01'),dict(start='06-02',end='06-02'),
                   dict(batch=[BATCH,BATCH]),dict(focus='other'),dict(air_id=9),dict(index=True),
                   dict(action='run'),dict(surface=''),dict(surface_id='-1'),dict(frequency='Daily')]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):self.read(**kw)

    def test_duplicate_variable_requires_explicit_id(self):
        self.db.executescript("""
        INSERT INTO ReportDataDictionary SELECT 15,KeyValue,Name,Type,Units,ReportingFrequency,0
            FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=7;
        INSERT INTO ReportData SELECT 15,TimeIndex,Value FROM ReportData WHERE ReportDataDictionaryIndex=7;
        """)
        x = self.read()
        self.assertEqual(x['status'], 'choose')
        self.assertEqual(x['required'][0]['choices'], [7,15])
        self.assertIsNone(x['suggestion'])
        self.assertEqual(self.read(surface_id=15)['status'], 'ready')

    def test_verified_equivalent_id_keeps_originals_and_reads_one_series(self):
        self.db.executescript("""
        INSERT INTO ReportDataDictionary SELECT 15,KeyValue,Name,Type,Units,ReportingFrequency,0
            FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=7;
        INSERT INTO ReportData SELECT 15,TimeIndex,Value FROM ReportData WHERE ReportDataDictionaryIndex=7;
        """)
        report = dict(identical_series=[dict(ids=[7,15],sha256='a'*64)])
        read_dictionary = rq.timeline.dictionary
        def verified(db, raw):
            return read_dictionary(db,dict(raw,variable_outputs=report))
        with mock.patch.object(rq.timeline, 'dictionary', verified):
            x = self.read(frequency='Hourly',surface_id=15)
            self.assertEqual(x['status'],'ready')
            self.assertEqual(x['required'][0]['variable'],7)
            self.assertEqual(x['required'][0]['records'][0]['source_sql_ids'],[7,15])
            self.assertEqual(x['series'],self.read(frequency='Hourly',surface_id=7)['series'])
            self.assertEqual(parse_qs(urlsplit(x['links']['explorer']).query)['variables'],['7,8'])
            for invalid in [dict(air_id=15),dict(surface_id=15,frequency='Timestep')]:
                with self.assertRaisesRegex(ValueError,'字典编号'):
                    self.read(**invalid)

    def test_tied_and_boundary_peaks(self):
        self.db.execute('UPDATE ReportData SET Value=28 WHERE ReportDataDictionaryIndex=8 AND TimeIndex=24')
        d = self.read()['days'][0]
        self.assertIsNone(d['delta_minutes'])
        self.assertEqual(d['air_peak']['ties'], 2)
        self.assertTrue(d['air_peak']['boundary'])
        self.db.execute('UPDATE ReportData SET Value=32 WHERE ReportDataDictionaryIndex=8 AND TimeIndex=24')
        d = self.read()['days'][0]
        self.assertEqual(d['delta_minutes'], 540)
        self.assertEqual(d['air_peak']['end'], '24:00')
        self.assertIn('日界', d['note'])

    def test_no_substitution_or_fabrication(self):
        self.db.execute("UPDATE ReportDataDictionary SET ReportingFrequency='Monthly' WHERE ReportDataDictionaryIndex=8")
        x = self.read()
        self.assertEqual(x['status'], 'missing')
        self.assertEqual(x['missing'], ['air'])
        self.assertEqual(x['days'], [])
        self.assertNotIn('air', x['series'][0])
        self.assertEqual(x['suggestion']['fields'], ['outside','air'])
        self.assertNotIn('probe', x['links'])
        y = self.read(frequency='Timestep')
        self.assertEqual(y['missing'], ['outside','air'])
        self.assertIn('probe=1', y['links']['probe'])
        self.assertEqual(y['expected'], 288)

    def test_wrong_statistics_or_unit_are_not_missing_outputs(self):
        for column,value in [('Units','K'),('Type','Sum')]:
            self.db.execute("UPDATE ReportDataDictionary SET "+column+"=? WHERE ReportDataDictionaryIndex=8",(value,))
            r = self.read()
            self.assertEqual(r['required'][1]['state'],'invalid')
            self.assertIsNone(r['suggestion'])
            self.assertFalse(r['days'])
            self.db.execute("UPDATE ReportDataDictionary SET Units='C',Type='Avg' WHERE ReportDataDictionaryIndex=8")

    def test_incomplete_and_duplicate_timestamps_fail_closed(self):
        for statement in ['UPDATE Time SET WarmupFlag=1 WHERE TimeIndex=1',
                          'UPDATE Time SET Hour=1 WHERE TimeIndex=2',
                          'UPDATE ReportData SET Value=NULL WHERE TimeIndex=5',
                          'DELETE FROM ReportData WHERE ReportDataDictionaryIndex=7 AND TimeIndex=12']:
            self.db.execute('SAVEPOINT test')
            self.db.execute(statement)
            with self.subTest(statement=statement),self.assertRaises(ValueError):self.read()
            self.db.execute('ROLLBACK TO test')

    def test_source_changed_between_reads(self):
        original = rq.timeline.linked_series
        def altered(*args):
            return dict(original(*args),view_token='changed')
        with mock.patch.object(rq.timeline, 'linked_series', altered), self.assertRaises(ValueError):
            self.read()

    def test_ambiguous_zone(self):
        self.db.execute("INSERT INTO Zones VALUES(5,'ROOM')")
        with self.assertRaises(ValueError):self.read()

    def test_requested_sensor_absent_cannot_trigger_budget_suggestion(self):
        self.observations = dict(frequency='Timestep', points=[dict(wall='other', zone='ROOM', fields=['air'])])
        r = self.read(frequency='Timestep')
        self.assertEqual(r['required'][1]['state'], 'invalid')
        self.assertNotIn('probe', r['links'])
        self.assertIsNone(r['suggestion'])
