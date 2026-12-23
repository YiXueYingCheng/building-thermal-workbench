"""In-memory fixtures for the read-only building chart. No queue or simulation."""
import contextlib
import copy
import hashlib
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

import result_timeline as rt


class BuildingDays(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex INTEGER PRIMARY KEY,IsMeter INTEGER,
            Type TEXT,KeyValue TEXT,Name TEXT,ReportingFrequency TEXT,Units TEXT,ScheduleName TEXT);
        CREATE TABLE Time(TimeIndex INTEGER PRIMARY KEY,Year INTEGER,Month INTEGER,Day INTEGER,
            Hour INTEGER,Minute INTEGER,Dst INTEGER,Interval INTEGER,IntervalType INTEGER,
            SimulationDays INTEGER,EnvironmentPeriodIndex INTEGER,WarmupFlag INTEGER);
        CREATE TABLE ReportData(TimeIndex INTEGER,ReportDataDictionaryIndex INTEGER,Value REAL);
        """)
        self.model = {'Timestep': {'a': dict(number_of_timesteps_per_hour=2)},
                      'RunPeriod': {'a': dict(begin_month=1, begin_day_of_month=31, end_month=2, end_day_of_month=1)},
                      'ZoneHVAC:IdealLoadsAirSystem': {'a': {}, 'B': {}}}
        self.raw = dict(period=[1, 31, 2, 1], days=2, step_minutes=30, mode='controlled', status='passed',
                        loads=self.totals(6, 10), monthly=[dict(month=1, **self.totals(2, 7)),
                                                         dict(month=2, **self.totals(4, 3))],
                        rooms=[dict(system=system, kind=kind, kWh=v)
                               for (system,kind),v in zip(self.keys(), (1, 6, 5, 4))])
        self.meta = dict(registered_status='passed', review_info=None)
        self.add_ids(0, 'Zone Timestep')
        self.add_ids(10, 'Monthly')
        self.add_ids(20, 'Run Period')
        self.time(0, 1, 31, 30, -1, 1, 1)
        self.data(0, 0, [999]*4)  # warmup
        for day, (m, d, values) in enumerate([(1, 31, [1, 4, 1, 3]), (2, 1, [0, 2, 4, 1])], 1):
            for i in range(1, 49):
                tick = (day-1)*50+i
                self.time(tick, m, d, i*30, -1, day)
                # All load at 24:00, making any date shift observable.
                self.data(tick, 0, values if i == 48 else [0]*4)
            self.time(day*50, m, [31, 28][day-1], 1440, 3, day)
            self.data(day*50, 10, values)
        self.time(101, None, None, 1440, 4, 2)
        self.data(101, 20, [1, 6, 5, 4])

    @staticmethod
    def totals(h, c):
        return dict(heating_kWh=h, cooling_kWh=c, total_kWh=h+c)

    @staticmethod
    def keys():
        return [(s, k) for s in ('A', 'B') for k in ('heating', 'cooling')]

    def add_ids(self, off, freq):
        for i,(system,field) in enumerate(self.keys(),1):
            var = rt.HEAT if field == 'heating' else rt.COOL
            self.db.execute("INSERT INTO ReportDataDictionary VALUES(?,0,'Sum',?,?,?,'J',NULL)",
                            (off+i,system,var,freq))

    def time(self, t, m, d, minute, kind, ordinal, warm=0):
        self.db.execute('INSERT INTO Time VALUES(?,2007,?,?,?,?,0,?,?,?,1,?)',
                        (t,m,d,*divmod(minute,60),30 if kind == -1 else 1440,kind,ordinal,warm))

    def data(self, t, off, values):
        self.db.executemany('INSERT INTO ReportData VALUES(?,?,?)',
                            [(t,off+i,v*3600000) for i,v in enumerate(values,1)])

    def native(self):
        self.add_ids(30, 'Daily')
        self.time(49, 1, 31, 1440, 2, 1)
        self.data(49, 30, [1, 4, 1, 3])
        self.time(99, 2, 1, 1440, 2, 2)
        self.data(99, 30, [0, 2, 4, 1])

    def read(self, first='01-31', last='02-01', scope='building', bad_hash=False):
        @contextlib.contextmanager
        def snapshot(*args):
            yield self.db,self.raw,1,copy.deepcopy(self.meta)
        data = json.dumps(self.model).encode()
        path = Mock()
        path.read_bytes.return_value = data
        sha = 'bad' if bad_hash else hashlib.sha256(data).hexdigest()
        with patch.object(rt, 'source', snapshot), patch.object(rt, 'stamp', return_value=(len(data),)), \
             patch.object(rt, 'model_binding', return_value=(path, (len(data),), sha)):
            return rt.daily(None, 'sample', 0, 'A', first, last, scope)

    def reject_changes(self, *queries):
        for q in queries:
            with self.subTest(q=q):
                self.db.execute('SAVEPOINT fixture')
                try:
                    self.db.execute(q)
                    with self.assertRaises(ValueError):
                        self.read()
                finally:
                    self.db.execute('ROLLBACK TO fixture')
                    self.db.execute('RELEASE fixture')

    def test_inventory_distinguishes_derivable_totals_from_missing_native_output(self):
        @contextlib.contextmanager
        def snapshot(*args):
            yield self.db, self.raw, 1, copy.deepcopy(self.meta)

        with patch.object(rt, 'source', snapshot), patch.object(rt, 'label_dictionary', return_value=''), \
                patch.object(rt, 'saved_objects', return_value={}), patch.object(rt, 'monthly_controls', return_value=[]):
            inv = rt.inventory(None, 'sample', 0)
            self.assertTrue(inv['building_daily_candidate'])
            self.assertEqual(inv['building_daily_issue'], '')
            self.assertFalse(inv['systems'])
            self.raw['output_contract'] = 'timeseries_daily_v1'
            bad = rt.inventory(None, 'sample', 0)
            self.assertFalse(bad['building_daily_candidate'])
            self.assertIn('原生逐日记录缺失', bad['building_daily_issue'])

    def test_two_systems_across_months_midnight_and_warmup(self):
        before = self.db.total_changes
        result = self.read()
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(result['sums'], self.totals(6, 10))
        self.assertEqual([p['date'] for p in result['rows']], ['01-31','02-01'])
        self.assertEqual([p['cooling_kWh'] for p in result['rows']], [7, 3])
        self.assertEqual(result['daily_source']['label'], '由 30 分钟记录汇总')
        self.assertEqual(result['daily_source']['intervals_per_day'], 48)
        self.assertEqual(result['daily_source']['dictionary_ids'], [1,2,3,4])
        self.assertEqual(self.read('02-01')['sums'], self.totals(4, 3))
        self.assertEqual(result['system_count'], 2)
        self.assertEqual(result['units'], 'kWh')
        with self.assertRaises(ValueError):
            self.read(scope='system')

    def test_incomplete_system_or_extra_key(self):
        self.reject_changes(
            "DELETE FROM ReportDataDictionary WHERE KeyValue='B'",
            "DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (3,4)",
            "DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (11,21)",
            "UPDATE ReportDataDictionary SET KeyValue='C' WHERE ReportDataDictionaryIndex=2",
            "UPDATE ReportDataDictionary SET KeyValue='A' WHERE ReportDataDictionaryIndex=4")
        self.raw['rooms'].pop()
        with self.assertRaisesRegex(ValueError, '系统清单'):
            self.read()

    def test_missing_duplicate_or_shifted_even_if_equal_count(self):
        self.reject_changes(
            'DELETE FROM ReportData WHERE TimeIndex=2',
            'DELETE FROM ReportData WHERE TimeIndex=25 AND ReportDataDictionaryIndex=1',
            'INSERT INTO ReportData VALUES(2,1,0)',
            'UPDATE ReportData SET TimeIndex=2 WHERE TimeIndex=3 AND ReportDataDictionaryIndex=2',
            'UPDATE Time SET Minute=30,Hour=0 WHERE TimeIndex=2',
            'UPDATE Time SET Interval=60 WHERE TimeIndex=1',
            'UPDATE Time SET Day=1 WHERE TimeIndex=48',
            'UPDATE Time SET SimulationDays=1 WHERE TimeIndex=52',
            'UPDATE Time SET WarmupFlag=1 WHERE TimeIndex=2',
            'UPDATE ReportData SET TimeIndex=51 WHERE TimeIndex=100',
            'INSERT INTO ReportData VALUES(777,1,0)')

    def test_no_estimation_for_invalid_statistics_or_partial_output(self):
        self.reject_changes(*["UPDATE ReportDataDictionary SET "+x+" WHERE ReportDataDictionaryIndex=1"
                              for x in ("Units='W'", "Type='Avg'", "IsMeter=1", "ScheduleName='weekday'",
                                        "ReportingFrequency='Hourly'", "ReportingFrequency='HVAC System Timestep'")],
                            "UPDATE ReportData SET Value=NULL WHERE TimeIndex=1",
                            "UPDATE ReportData SET Value=-1 WHERE TimeIndex=1",
                            "UPDATE ReportData SET Value=1e999 WHERE TimeIndex=1",
                            "DELETE FROM ReportDataDictionary WHERE ReportingFrequency='Zone Timestep'")

    def test_monthly_period_and_per_system_reconciliation(self):
        self.reject_changes(
            'UPDATE ReportData SET Value=0 WHERE TimeIndex=50',
            'UPDATE ReportData SET Value=0 WHERE TimeIndex=101',
            'UPDATE ReportData SET Value=Value+CASE ReportDataDictionaryIndex WHEN 2 THEN 10 WHEN 4 THEN -10 ELSE 0 END WHERE TimeIndex=48')
        for group, key in ((self.raw['loads'],'total_kWh'),(self.raw['monthly'][1],'cooling_kWh'),
                           (self.raw['rooms'][1],'kWh')):
            with self.subTest(key=key):
                group[key] += 0.2
                with self.assertRaises(ValueError):
                    self.read(last='01-31')  # still check the unselected second month
                group[key] -= 0.2

    def test_registered_model_and_clock_required(self):
        with self.assertRaisesRegex(ValueError,'指纹'):
            self.read(bad_hash=True)
        self.model['ZoneHVAC:IdealLoadsAirSystem']['C'] = {}
        with self.assertRaisesRegex(ValueError, '系统清单'):
            self.read()
        self.raw['step_minutes'] = 5
        del self.model['ZoneHVAC:IdealLoadsAirSystem']['C']
        with self.assertRaisesRegex(ValueError, '步长'):
            self.read()

    def test_natural_review_or_pending_are_not_derivable(self):
        for target, key, value in [(self.raw,'mode','natural'),(self.raw,'status','review'),
                                   (self.meta,'registered_status','review'),(self.meta,'review_info',{'label':'附说明'}),
                                   (self.raw,'pending_warnings',['warning'])]:
            with self.subTest(key=key),patch.dict(target,{key:value}),self.assertRaises(ValueError):
                self.read()
        self.meta['registered_status']='reused'
        self.assertEqual(self.read()['daily_source']['kind'],'derived')

    def test_declared_daily_missing_whole_dictionary_cannot_fall_back(self):
        self.native()
        # A daily clock or an unrelated daily sensor does not prove daily loads are present.
        self.db.execute("DELETE FROM ReportDataDictionary WHERE ReportingFrequency='Daily'")
        self.db.execute("INSERT INTO ReportDataDictionary VALUES(39,0,'Avg','A','Zone Mean Air Temperature','Daily','C',NULL)")
        rows = rt.dictionary(self.db)
        for registration in (dict(output_contract='timeseries_daily_v1'),
                             dict(time_detail=dict(frequency='Daily')),
                             dict(output_contract='daily_sensible_reference_v1')):
            with self.subTest(registration=registration), patch.dict(self.raw, registration):
                flag, reason = rt._building_source(self.raw, self.meta, rows, rt.systems(rows))
                self.assertFalse(flag)
                self.assertIn('原生逐日记录缺失', reason)
                with self.assertRaisesRegex(ValueError, '未用逐步汇总替换'):
                    self.read()
        self.assertEqual(self.read()['daily_source']['kind'], 'derived')

    def test_native_schedule_never_used_as_whole_day(self):
        self.native()
        self.db.execute("UPDATE ReportDataDictionary SET ScheduleName='occupied' WHERE ReportDataDictionaryIndex=32")
        with self.assertRaisesRegex(ValueError, '作息筛选'):
            self.read()

    def test_consistent_year_within_a_day_only(self):
        self.db.execute('UPDATE Time SET Year=2011 WHERE SimulationDays=2')
        self.assertEqual(self.read()['sums'], self.totals(6, 10))
        self.db.execute('UPDATE Time SET Year=2011 WHERE TimeIndex=48')
        with self.assertRaisesRegex(ValueError, '年份不一致'):
            self.read('02-01')

    def test_native_first_or_refuse_if_partial(self):
        self.native()
        result = self.read()
        self.assertEqual(result['daily_source']['kind'],'native')
        self.assertNotIn('warning',result['daily_source'])
        self.assertEqual(self.read(scope='system')['sums'],self.totals(1,6))
        self.reject_changes('DELETE FROM ReportData WHERE TimeIndex=49',
                            "DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=32")
        self.db.execute('DELETE FROM ReportData WHERE TimeIndex=2')
        result = self.read()
        self.assertIn('未通过',result['daily_source']['warning'])
        self.assertEqual(result['sums'], self.totals(6,10))

    def test_native_day_conflict_never_replaced(self):
        self.native()
        # Swap one kWh between days in the same calendar month, preserving both totals.
        self.db.execute('UPDATE Time SET Month=1,Day=30 WHERE Day=31 AND Month=1 AND IntervalType<>3')
        self.db.execute('UPDATE Time SET Month=1,Day=31 WHERE Month=2 AND IntervalType<>3')
        self.db.execute('DELETE FROM ReportData WHERE TimeIndex=100')
        self.db.execute('DELETE FROM Time WHERE TimeIndex=100')
        self.db.execute('UPDATE Time SET SimulationDays=2 WHERE TimeIndex=50')
        self.db.execute('UPDATE ReportData SET Value=Value+CASE ReportDataDictionaryIndex WHEN 12 THEN 7200000 WHEN 13 THEN 14400000 WHEN 14 THEN 3600000 ELSE 0 END WHERE TimeIndex=50')
        self.db.execute('UPDATE ReportData SET Value=Value+3600000 WHERE TimeIndex=49 AND ReportDataDictionaryIndex=32')
        self.db.execute('UPDATE ReportData SET Value=Value-3600000 WHERE TimeIndex=99 AND ReportDataDictionaryIndex=32')
        self.model['RunPeriod']['a'].update(begin_day_of_month=30, end_month=1, end_day_of_month=31)
        self.raw.update(period=[1,30,1,31], monthly=[dict(month=1, **self.raw['loads'])])
        result = self.read('01-30','01-31')
        self.assertIn('冲突',result['daily_source']['warning'])
        self.assertEqual([p['cooling_kWh'] for p in result['rows']], [8,2])
