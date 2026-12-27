"""Small synthetic SQLite cases only. Never start a service, queue or solver."""
from contextlib import closing
import json
import sqlite3
import unittest
from unittest.mock import patch

import observation_inventory as inventory
from foundation import sha
import test_output_reuse as fixture


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ReuseTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.sql = self.f.folder/'eplusout.sql'
        self.body = dict(source=self.f.ref, point=dict(wall='W', zone='Z', fields=['inside', 'air']),
                         frequency='Zone Timestep')
        self.change("""
            ALTER TABLE Time ADD COLUMN Year DEFAULT 2025;
            ALTER TABLE ReportDataDictionary ADD COLUMN TimestepType DEFAULT 'Zone';
            UPDATE ReportData SET Value=TimeIndex WHERE TimeIndex>0;
        """)

    def change(self, sql='', **update):
        # Re-sign only the synthetic fixture to exercise the SQL checks independently.
        if sql:
            with closing(sqlite3.connect(self.sql)) as db:
                db.executescript(sql)
        raw = json.loads(self.f.result.read_bytes())
        raw.update(update)
        raw['artifacts'][str(self.sql)] = sha(self.sql)
        h = fixture.save(self.f.result, raw)
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute('UPDATE jobs SET result_sha256=?', (h,))
            db.commit()
        self.f.ref['sha256'] = h

    def read(self, **kwargs):
        before = list(map(sha, (self.f.queue, self.f.result, self.sql)))
        result = inventory.inspect_request(self.f.root, {**self.body, **kwargs})
        self.assertEqual(before, list(map(sha, (self.f.queue, self.f.result, self.sql))))
        self.assertNotIn('reusable', result)
        return result

    def test_native_and_day_end_without_warmup(self):
        r = self.read()
        self.assertEqual([row['state'] for row in r['rows']], ['native', 'native'], r)
        self.assertEqual((r['points'], r['new_cases'], r['new_readings']), (48, 0, 0))
        r = self.read(frequency='Daily')
        self.assertTrue(r['same_source'])
        for row in r['rows']:
            self.assertEqual((row['state'], row['count'], row['first'], row['last']),
                             ('aggregate', 2, 12.5, 36.5))

    def test_missing_step_not_missing_request(self):
        self.change("""DELETE FROM ReportData WHERE TimeIndex=24 AND ReportDataDictionaryIndex IN
            (SELECT ReportDataDictionaryIndex FROM ReportDataDictionary WHERE KeyValue='Z')""")
        for rate in inventory.RATES:
            r = self.read(frequency=rate)
            self.assertEqual(r['rows'][1]['state'], 'unverified')
            self.assertIn(r['rows'][0]['state'], inventory.READABLE)
            self.assertIsNone(r['new_cases'])

    def test_wrong_attributes_and_duplicate(self):
        for sql in ("UPDATE ReportDataDictionary SET Units='K'",
                    "UPDATE ReportDataDictionary SET Type='Sum'",
                    "UPDATE ReportDataDictionary SET ScheduleName='Office'",
                    "UPDATE ReportDataDictionary SET TimestepType='HVAC'",
                    "UPDATE ReportDataDictionary SET IsMeter=1",
                    "INSERT INTO ReportDataDictionary SELECT * FROM ReportDataDictionary",
                    "UPDATE Time SET Minute=2 WHERE TimeIndex=24",
                    "DELETE FROM ReportDataDictionary"):
            with self.subTest(sql=sql):
                saved = self.sql.read_bytes()
                self.change(sql)
                r = self.read()
                self.assertEqual([x['state'] for x in r['rows']], ['unverified']*2)
                self.assertIsNone(r['missing_series'])
                self.sql.write_bytes(saved)

    def test_no_authority_and_no_upgrade(self):
        for purpose in ('calendar', 'annual', 'rerun', 'submit'):
            r = self.read(purpose=purpose)
            self.assertEqual(r['rows'][0]['state'], 'restricted')
            self.assertIsNone(r['new_cases'])
        self.change(acceptance_scope='annual')
        self.assertEqual(self.read()['rows'][0]['state'], 'restricted')

    def test_scope_identity_and_dependency(self):
        for params in [dict(view_token='wrong'), dict(scope=dict(step_minutes=30, mode='controlled',
                             period=[1,31,2,1])), dict(source=dict(self.f.ref, sha256='0'*64)),
                       dict(point=dict(self.body['point'], zone='Other'))]:
            self.assertEqual(self.read(**params)['rows'][0]['state'], 'unverified')
        (self.f.root/'weather').write_text('changed', encoding='utf8')
        self.assertIsNone(self.read()['new_cases'])

    def test_foreign_and_split_sources(self):
        with self.assertRaises(ValueError):
            inventory._lineage({'probe_derivation': {'source':dict(self.f.ref,index=1)}}, self.f.ref)
        one, two = dict(state='native'), dict(state='missing')
        r = inventory._collect([[one, two], [two, one]], 864, False)
        self.assertTrue(r['split'])
        self.assertIsNone(r['new_cases'])
        self.assertEqual(inventory._collect([[one,two]], 864, False)['new_readings'], 864)
        self.assertIsNone(inventory._collect([[one,two]], 864, True)['new_cases'])

    def test_native_hourly_and_no_reverse_fill(self):
        self.change("""
            UPDATE Time SET IntervalType=1 WHERE WarmupFlag=0;
            UPDATE ReportDataDictionary SET ReportingFrequency='Hourly';
        """)
        self.assertEqual(self.read(frequency='Hourly')['rows'][0]['state'], 'native')
        self.assertEqual(self.read(frequency='Daily')['rows'][0]['first'], 12.5)
        self.assertIsNone(self.read()['new_cases'])  # frozen step request absent in SQL

    def test_refuse_invalid_body(self):
        for params in [dict(source=dict(self.f.ref,index=-1)),dict(frequency='Monthly'),
                       dict(point=dict(self.body['point'],fields=['air','air'])),
                       dict(approved=True),dict(point=dict(self.body['point'],fields=['heating']))]:
            with self.assertRaises(ValueError):
                self.read(**params)

    def test_wrong_sql_digest_or_unproven_execution_owner(self):
        old = self.sql.read_bytes()
        self.sql.write_bytes(old+b'!')
        self.assertIsNone(self.read()['new_cases'])
        self.sql.write_bytes(old)
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute("UPDATE jobs SET status='reused'")
            db.commit()
        self.assertIsNone(self.read()['new_cases'])

    def test_pending_results_do_not_enter_reuse_list(self):
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute("UPDATE jobs SET status='review'")
            db.commit()
        self.assertEqual(inventory.reuse.candidates(self.f.root, self.f.target)['items'], [])
        self.assertEqual(inventory.reuse.candidates(self.f.root, self.f.target,
                                                   include_review=True)['items'], [self.f.ref])

    def test_native_daily_without_steps_never_fills_finer_readings(self):
        self.change("""
            DELETE FROM ReportData WHERE TimeIndex NOT IN (24,48);
            UPDATE Time SET IntervalType=2, Interval=1440 WHERE TimeIndex IN (24,48);
            UPDATE ReportDataDictionary SET ReportingFrequency='Daily';
        """)
        daily = self.read(frequency='Daily')
        self.assertEqual(daily['rows'][0]['state'], 'native')
        self.assertEqual((daily['rows'][0]['first'],daily['rows'][0]['last']), (24,48))
        self.assertIsNone(self.read(frequency='Hourly')['new_cases'])
        self.assertIsNone(self.read()['new_cases'])

    def add_sparse(self, count):
        """Place count recent, valid but sparse results ahead of the only detailed one."""
        root = self.f.root
        folder = root/'data/execution/reviews'/self.f.target['review']
        plan = json.loads((folder/'plan.json').read_bytes())
        case = plan['cases'][0]
        model = json.loads((folder/case['model_file']).read_bytes())
        checks = json.loads(self.f.result.read_bytes())['checks']
        self.body['point'] = dict(wall='R', zone='Z', fields=['inside','outside'])
        with closing(sqlite3.connect(self.f.queue)) as queue:
            for i in range(count):
                batch = 'batch_'+format(i, '032x')
                run = root/'runs'/batch[6:]
                artifacts = {str(run/name):fixture.save(run/name, value)
                             for name, value in [('model.epJSON', model), ('eplusout.err','ok'),
                                                 ('eplusout.end','ok')]}
                sql = run/'eplusout.sql'
                with closing(sqlite3.connect(sql)) as db:
                    fixture.populate(db, [])
                artifacts[str(sql)] = sha(sql)
                raw = dict(case, status='passed', artifacts=artifacts, checks=checks, attempt='trial_'+str(i))
                result = run/'result.json'
                h = fixture.save(result, raw)
                queue.execute('INSERT INTO batches VALUES(?,?,?)',
                              (batch, json.dumps(plan), self.f.target['sha256']))
                queue.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',
                              (batch,0,'passed',case['identity'],str(result),h,raw['attempt'],count+1-i))
                if not i:
                    self.body['source'] = dict(batch=batch,index=0,sha256=h)
            queue.commit()

    def test_only_thirteenth_has_both(self):
        self.add_sparse(12)
        r = self.read()
        self.assertEqual((r['sources_checked'],r['partial'],r['new_cases']), (13,False,0))
        self.assertTrue(r['same_source'])
        self.assertEqual([x['source'] for x in r['rows']], [self.f.ref]*2)
        self.assertEqual([x['count'] for x in r['rows']], [48,48])

    def test_final_short_page_and_counts(self):
        self.add_sparse(5)
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute("UPDATE jobs SET status='pending' WHERE batch=?", (self.f.ref['batch'],))
            db.commit()
        with patch.object(inventory, 'PAGE_SIZE', 2), patch.object(
                inventory.reuse, 'candidates', wraps=inventory.reuse.candidates) as calls:
            r = self.read()
        self.assertEqual([call.kwargs['offset'] for call in calls.call_args_list], [0,2,4])
        self.assertEqual((r['sources_checked'],r['partial'],r['new_cases'],r['new_readings']),
                         (5,False,1,96))

    def test_only_unique_sources_counted_and_stop_on_native(self):
        self.add_sparse(3)
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute("UPDATE jobs SET updated=99 WHERE batch=?", (self.f.ref['batch'],))
            db.commit()
        with patch.object(inventory, 'PAGE_SIZE', 1), patch.object(
                inventory.reuse, 'candidates', wraps=inventory.reuse.candidates) as calls:
            r = self.read()
        self.assertEqual(calls.call_count, 1)
        self.assertEqual((r['sources_checked'],r['partial'],r['new_cases']), (2,False,0))
        self.assertEqual(self.read(purpose='annual')['sources_checked'], 0)

    def test_deleted_slot_before_next_page_must_not_skip_the_hit(self):
        self.add_sparse(3)
        # Order [target, sparse, hit, sparse]. Between pages the second slot
        # leaves the result list. OFFSET 2 now returns only the last sparse row.
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute("UPDATE jobs SET updated=0 WHERE updated=2")
            db.commit()
        original = inventory.reuse.candidates

        def changing(*args, **kwargs):
            if kwargs['offset'] == 2:
                with closing(sqlite3.connect(self.f.queue)) as db:
                    db.execute("UPDATE jobs SET status='pending' WHERE updated=3")
                    db.commit()
            return original(*args, **kwargs)

        with patch.object(inventory, 'PAGE_SIZE', 2), patch.object(
                inventory.reuse, 'candidates', side_effect=changing):
            r = inventory.inspect_request(self.f.root, self.body)
        self.assertEqual((r['sources_checked'],r['partial'],r['new_cases']), (2,True,None))
        self.assertTrue(all(x['state']=='unverified' for x in r['rows']))
        self.assertIn('登记', r['search_issue'])
        self.assertEqual(self.read()['new_cases'], 0)

    def test_cycles_gaps_and_read_failures_are_not_negatives(self):
        self.add_sparse(2)
        first = inventory.reuse.candidates(self.f.root,self.body['source'],limit=2)
        for other in [dict(items=first['items'], next_offset=4),
                      dict(items=[self.f.ref],next_offset=2),
                      dict(items=[self.f.ref],next_offset=9),
                      dict(items=[],next_offset=None), sqlite3.OperationalError('busy')]:
            with self.subTest(other=other), patch.object(
                    inventory.reuse, 'candidates', side_effect=[first,other]) as calls:
                r = self.read()
                self.assertEqual(calls.call_count, 2)
                self.assertEqual((r['sources_checked'],r['partial'],r['new_cases']), (2,True,None))
                self.assertIsNone(r['new_readings'])

    def test_late_restricted_and_unreadable(self):
        self.add_sparse(2)
        with patch.object(inventory, 'PAGE_SIZE', 2):
            with closing(sqlite3.connect(self.f.queue)) as db:
                raw = json.loads(self.f.result.read_bytes())
                raw['acceptance_scope'] = 'annual'
                db.execute('UPDATE jobs SET result_sha256=? WHERE batch=?',
                           (fixture.save(self.f.result,raw), self.f.ref['batch']))
                db.commit()
            r = self.read()
            self.assertEqual((r['sources_checked'],r['rows'][0]['state'],r['new_cases']),
                             (3,'restricted',None))
            self.f.result.write_bytes(b'{}')
            r = self.read()
            self.assertEqual((r['sources_checked'],r['rows'][0]['state'],r['new_cases']),
                             (3,'unverified',None))

    def test_split_across_pages_still_cannot_make_one_pair(self):
        self.add_sparse(1)
        missing = dict(state='missing')
        native = dict(state='native')
        with patch.object(inventory, 'PAGE_SIZE', 1), patch.object(
                inventory, '_inspect', side_effect=[[native.copy(),missing.copy()],
                                                    [missing.copy(),native.copy()]]):
            r = self.read()
        self.assertEqual((r['sources_checked'],r['same_source'],r['split'],r['new_cases']),
                         (2,False,True,None))

    def test_bad_intermediate_record_does_not_hide_later_complete_one(self):
        self.add_sparse(2)
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute("UPDATE jobs SET result_sha256='bad' WHERE updated=2")
            db.commit()
        with patch.object(inventory, 'PAGE_SIZE', 1):
            r = self.read()
        self.assertEqual((r['sources_checked'],r['partial'],r['new_cases']), (3,False,0))
        self.assertTrue(all(row['source']==self.f.ref for row in r['rows']))

    def test_hourly_and_half_hour_same_source_daily(self):
        # A single two-day result, with different time indices for the two rates.
        plan, case, _ = self.f.sample
        model, _ = fixture.sample()
        model['Timestep']['t']['number_of_timesteps_per_hour'] = 2
        folder = self.f.queue.parent/'reviews'/plan['id']
        case.update(step_minutes=30,identity=fixture.digest(model),
                    physical_digest=fixture.digest({k:v for k,v in model.items() if not k.startswith('Output')}),
                    model_sha256=fixture.save(folder/case['model_file'],model))
        raw = json.loads(self.f.result.read_bytes())
        path = self.f.folder/'model.epJSON'
        raw['artifacts'][str(path)] = fixture.save(path,model)
        with closing(sqlite3.connect(self.f.queue)) as db:
            db.execute('UPDATE batches SET plan=?,checksum=?',
                       (json.dumps(plan),fixture.save(folder/'plan.json',plan)))
            db.execute('UPDATE jobs SET identity=?',(case['identity'],))
            db.commit()
        self.body['point']['fields'] = ['outside','air']
        self.change("""
            UPDATE Simulations SET NumTimestepsPerHour=2;
            DELETE FROM ReportData;
            DELETE FROM ReportDataDictionary WHERE NOT (
                (Name='Surface Outside Face Temperature' AND KeyValue='W') OR
                (Name='Zone Mean Air Temperature' AND KeyValue='Z'));
            UPDATE ReportDataDictionary SET ReportingFrequency='Hourly' WHERE KeyValue='W';
            UPDATE Time SET TimeIndex=TimeIndex+1000,IntervalType=1 WHERE WarmupFlag=0;
            INSERT INTO Time SELECT (TimeIndex-1000)*2-1,SimulationDays,Month,Day,Hour-1,30,30,-1,1,0,Year
                FROM Time WHERE IntervalType=1;
            INSERT INTO Time SELECT (TimeIndex-1000)*2,SimulationDays,Month,Day,Hour,0,30,-1,1,0,Year
                FROM Time WHERE IntervalType=1;
            INSERT INTO ReportData SELECT ReportDataDictionaryIndex,TimeIndex,(TimeIndex-1000)*10
                FROM Time,ReportDataDictionary WHERE IntervalType=1 AND KeyValue='W';
            INSERT INTO ReportData SELECT ReportDataDictionaryIndex,TimeIndex,TimeIndex
                FROM Time,ReportDataDictionary WHERE IntervalType=-1 AND KeyValue='Z';
        """, artifacts=raw['artifacts'], **case)
        hour = self.read(frequency='Hourly')
        self.assertEqual([r['state'] for r in hour['rows']], ['native','aggregate'],hour)
        daily = self.read(frequency='Daily')
        self.assertEqual((daily['same_source'], daily['new_cases'], daily['points']), (True,0,2))
        self.assertEqual([(r['original_frequency'],r['state'],r['original_count'],r['first'],r['last'])
                          for r in daily['rows']], [('Hourly','aggregate',48,125,365),
                                                  ('Zone Timestep','aggregate',96,24.5,72.5)])
        self.change('DELETE FROM ReportData WHERE TimeIndex=48')
        broken = self.read(frequency='Daily')
        self.assertEqual([r['state'] for r in broken['rows']], ['aggregate','unverified'])
        self.assertIsNone(broken['new_cases'])
