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

        @contextmanager
        def fake_source(root, batch, index):
            self.calls += 1
            yield db, dict(period=self.meta['period'], step_minutes=5, mode='controlled',
                           wall_observations=self.observations), 1, dict(self.meta)
        patch = mock.patch.object(rq.timeline, 'source', fake_source)
        patch.start()
        self.addCleanup(patch.stop)

    def read(self, **kw):
        return rq.handle(None, dict(QUERY, **kw))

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

    def test_requested_step_is_not_saved_frequency(self):
        x = self.read(frequency='Timestep')
        self.assertEqual((x['status'], x['requested_minutes'], x['target_minutes']), ('missing', 5, 5))
        self.assertIsNone(x['saved_minutes'])
        self.assertEqual(x['series'], [])
        self.assertIn('逐时', x['frequency_note'])
        for d in x['required']:
            self.assertEqual(d['registered_frequencies'], ['Hourly'])
            self.assertIsNone(d['saved_minutes'])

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
