"""Date-limited reads must match the general scan, including clock checks."""
import sqlite3
import unittest
from unittest.mock import patch
import result_timeline as rt


class StepReads(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript('''
            CREATE TABLE Time(TimeIndex INTEGER PRIMARY KEY, Year, Month, Day, Hour,
              Minute, Interval, SimulationDays, EnvironmentPeriodIndex, IntervalType, WarmupFlag);
            CREATE TABLE ReportData(ReportDataIndex INTEGER PRIMARY KEY, TimeIndex,
              ReportDataDictionaryIndex, Value);
        ''')
        for t in range(1,49):
            day = (t-1)//24
            db.execute('INSERT INTO Time VALUES(?,?,?,?,?,?,?,?,1,-1,0)',
                       (t,2025,1+day,1 if day else 31,1+(t-1)%24,0,60,1+day))
            db.executemany('INSERT INTO ReportData VALUES(?,?,?,?)',
                           [(3*(t-1)+i,t,code,t*100+code) for i,code in enumerate([43,8,5],1)])
        self.sha = '1'*64
        self.raw = dict(period=[1,31,2,1],step_minutes=60,checks=dict(full_period=True),
                        artifacts={'run/eplusout.sql':self.sha},
                        variable_outputs=dict(series=3,points=48,readings=144))

    def get(self, verified=True, start='02-01'):
        return rt.interval_records(self.db,1,self.raw,[5,43],'Zone Timestep',start,'02-01',
                                   verified_sql=self.sha if verified else None)

    def test_requested_ids_dates_and_midnight(self):
        with patch.object(rt,'_seek_steps',wraps=rt._seek_steps) as seek:
            normal = self.get(False)
            self.assertEqual(self.get(),normal)
            self.assertEqual(seek.call_count,1)
        self.assertEqual(list(normal),[5,43])
        self.assertEqual(normal[5][0]['Value'],2505)
        self.assertEqual(normal[43][-1]['label'],'02-01 24:00')
        self.assertEqual(self.get(start='01-31'), self.get(False,'01-31'))

    def test_offset_change_across_month_falls_back(self):
        self.db.execute('UPDATE ReportData SET ReportDataIndex=ReportDataIndex+100 WHERE TimeIndex>24')
        result = self.get(start='01-31')
        self.assertEqual(result,self.get(False,'01-31'))
        self.assertEqual(len(result[43]),48)

    def test_reordering_must_not_substitute_another_code(self):
        self.db.execute('UPDATE ReportData SET ReportDataDictionaryIndex=48-ReportDataDictionaryIndex '
                        'WHERE TimeIndex=25 AND ReportDataDictionaryIndex IN (5,43)')
        self.assertEqual(self.get(),self.get(False))
        self.assertEqual(self.get()[5][0]['Value'],2543)

    def test_missing_slot_is_never_zero(self):
        self.db.execute('DELETE FROM ReportData WHERE ReportDataIndex=144')
        with self.assertRaisesRegex(ValueError,'缺失或重复'):
            self.get()

    def test_missing_metadata_or_wrong_artifact_does_not_seek(self):
        with patch.object(rt,'_seek_steps',side_effect=AssertionError):
            normal=self.get(False)
            self.raw['checks']['full_period']=False
            self.assertEqual(normal,self.get())
            self.raw['checks']['full_period']=True
            self.raw['artifacts']['run/eplusout.sql']='2'*64
            self.assertEqual(normal,self.get())
            self.raw.pop('variable_outputs')
            self.assertEqual(normal,self.get())

    def test_bad_clock_on_fast_path(self):
        self.db.execute('UPDATE Time SET Hour=23 WHERE TimeIndex=48')
        with self.assertRaisesRegex(ValueError,'重复'):
            self.get()

    def test_nonstandard_table_without_primary_key(self):
        self.db.executescript('ALTER TABLE ReportData RENAME TO Original;'
                              'CREATE TABLE ReportData AS SELECT * FROM Original;')
        with patch.object(rt,'_seek_steps',side_effect=AssertionError):
            self.assertEqual(self.get(),self.get(False))
