import sqlite3
import unittest
from unittest.mock import patch

import probe_preview as pp


class ProbePreviewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE Zones(ZoneIndex, ZoneName);
            INSERT INTO Zones VALUES(1,'R1');
            CREATE TABLE Surfaces(SurfaceName,ClassName,ZoneIndex,ExtBoundCond);
            INSERT INTO Surfaces VALUES('R','Roof',1,0),('W','Wall',1,0),('X','Window',1,0);
            CREATE TABLE Time(TimeIndex,SimulationDays,Month,Day,Hour,Minute,Interval,IntervalType,EnvironmentPeriodIndex,WarmupFlag);
            CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex, IsMeter, KeyValue, Name, Units, Type, ReportingFrequency);
            CREATE TABLE ReportData(ReportDataDictionaryIndex, TimeIndex, Value);
            INSERT INTO ReportDataDictionary VALUES(1,0,'R','Surface Inside Face Temperature','C','Avg','Zone Timestep'),
            (2,0,'R','Surface Outside Face Temperature','C','Avg','Monthly'),
            (3,0,'R1','Zone Mean Air Temperature','C','Avg','Zone Timestep'),
            (4,1,'R','Surface Outside Face Temperature','C','Avg','Zone Timestep');
            INSERT INTO Time VALUES(99,1,7,19,1,0,60,-1,1,1);
            INSERT INTO ReportData VALUES(1,99,-20);
        """)
        for i in range(1,25):
            self.db.execute('INSERT INTO Time VALUES(?,1,7,19,?,0,60,-1,1,0)',(i,i))
            self.db.executemany('INSERT INTO ReportData VALUES(?,?,0.0)', [(1,i),(3,i)])
        def outside(kind):
            return dict(surface_type=kind, zone_name='R1', outside_boundary_condition='Outdoors')
        self.model = {'Zone': {'R1': {}}, 'BuildingSurface:Detailed': {'r':outside('Roof'),'W':outside('Wall')},
                      'ZoneHVAC:IdealLoadsAirSystem': {'system': {}}}
        self.case = dict(step_minutes=60, period=[7,19,7,19], mode='controlled')

    def counts(self):
        return pp._scope(self.db, 1, self.model, self.case)

    def test_room_counted_once_and_month_meter_and_warmup_do_not_qualify(self):
        value = self.counts()
        self.assertEqual(value['points'],24)
        self.assertEqual(value['totals']['air'],dict(target=1,saved=1))
        self.assertEqual(value['surfaces']['R']['fields'],dict(outside=None,inside=1,inward=None,air=3))
        self.assertEqual(value['surfaces']['W']['fields']['air'],3)
        self.assertEqual(sum(item['target']-item['saved'] for item in value['totals'].values()),7)
        self.assertEqual(set(value['surfaces']),{'W','R'})

    def test_natural_does_not_claim_controlled_energy(self):
        self.case['mode']='natural'
        self.assertNotIn('cooling',self.counts()['totals'])

    def test_wrong_zone_or_incomplete_map_blocks(self):
        self.db.execute("UPDATE Surfaces SET ZoneIndex=888 WHERE SurfaceName='R'")
        with self.assertRaises(ValueError):
            self.counts()

    def test_rejected_time_series(self):
        for sql in ("UPDATE Time SET Day=20 WHERE TimeIndex=7",
                    "DELETE FROM ReportData WHERE TimeIndex=7",
                    "UPDATE ReportData SET TimeIndex=5 WHERE TimeIndex=7",
                    "UPDATE ReportData SET Value=NULL WHERE TimeIndex=7",
                    "UPDATE ReportDataDictionary SET Units='K' WHERE ReportDataDictionaryIndex=1",
                    "INSERT INTO ReportDataDictionary SELECT * FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=1"):
            with self.subTest(sql=sql):
                self.db.execute('SAVEPOINT broken')
                self.db.execute(sql)
                with self.assertRaises(ValueError):
                    self.counts()
                self.db.execute('ROLLBACK TO broken')
                self.db.execute('RELEASE broken')

    def test_missing_requested_item_is_not_an_ordinary_gap(self):
        self.model['Output:Variable'] = {'p':dict(key_value='*',variable_name='Surface Outside Face Temperature',reporting_frequency='Timestep')}
        with self.assertRaisesRegex(ValueError,'已经请求'):
            self.counts()

    def test_long_period_does_not_silently_shorten(self):
        self.case['period']=[1,1,12,31]
        with self.assertRaisesRegex(ValueError,'31 天'):
            self.counts()

    def test_no_arbitrary_paths(self):
        with patch.object(pp,'registered_input') as opener:
            with self.assertRaises(ValueError):
                pp.preview(None,'../../other','0','a'*64)
            opener.assert_not_called()

