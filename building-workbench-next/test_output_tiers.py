"""Small in-memory fixtures; never start an engine."""
import copy
import json
import sqlite3
import unittest

import output_tiers as tiers
from execution_results import HEAT, COOL
from probe_preview import _scope
from wall_observations import METRICS


def sample():
    def outdoor(kind, zone='Z'):
        return dict(surface_type=kind, zone_name=zone, outside_boundary_condition='Outdoors')
    model = {
        'BuildingSurface:Detailed': {'W': outdoor('Wall'), 'R': outdoor('Roof'),
                                     'Floor': outdoor('Floor'), 'W2':outdoor('Wall', 'Other')},
        'Zone': {'Z': {}, 'Other': {}},
        'ZoneHVAC:IdealLoadsAirSystem': {'System': {}},
        'ZoneHVAC:EquipmentConnections': {'c': dict(zone_name='Z', zone_conditioning_equipment_list_name='L')},
        'ZoneHVAC:EquipmentList': {'L': dict(equipment=[
            dict(zone_equipment_object_type='ZoneHVAC:IdealLoadsAirSystem', zone_equipment_name='system')])},
        'RunPeriod': {'Period': dict(begin_month=1, begin_day_of_month=31, end_month=2, end_day_of_month=1)},
        'Timestep': {'t': {'number_of_timesteps_per_hour': 1}},
        'Output:Variable': {
            'original': dict(key_value='w', variable_name=METRICS['inside'][0], reporting_frequency='Timestep'),
            'WB_Tier_1': dict(key_value='*', variable_name=METRICS['inside'][0], reporting_frequency='Monthly'),
            'hour': dict(key_value='*', variable_name=METRICS['outside'][0], reporting_frequency='Hourly'),
            'air': dict(key_value='*', variable_name=METRICS['air'][0], reporting_frequency='Timestep')}}
    return model, dict(period=[1,31,2,1], step_minutes=60, mode='controlled')


def populate(db, requirements):
    db.executescript("""
        CREATE TABLE EnvironmentPeriods(EnvironmentPeriodIndex, EnvironmentType);
        INSERT INTO EnvironmentPeriods VALUES (1,3);
        CREATE TABLE Simulations(NumTimestepsPerHour, EnergyPlusVersion);
        INSERT INTO Simulations VALUES (1,'EnergyPlus, Version Test, YMD=1');
        CREATE TABLE Zones(ZoneIndex, ZoneName);
        INSERT INTO Zones VALUES(1,'Z'),(2,'Other');
        CREATE TABLE Surfaces(SurfaceName,ClassName,ZoneIndex,ExtBoundCond);
        INSERT INTO Surfaces VALUES('W','Wall',1,0),('R','Roof',1,0),('W2','Wall',2,0);
        CREATE TABLE Time(TimeIndex,SimulationDays,Month,Day,Hour,Minute,Interval,
                          IntervalType,EnvironmentPeriodIndex,WarmupFlag);
        INSERT INTO Time VALUES(0,1,1,31,1,0,60,-1,1,1);
        CREATE TABLE ReportDataDictionary(ReportDataDictionaryIndex, IsMeter, KeyValue,
                 Name, Units, Type, ReportingFrequency, ScheduleName);
        CREATE TABLE ReportData(ReportDataDictionaryIndex, TimeIndex, Value);
    """)
    for tick in range(48):
        day, hour = divmod(tick, 24)
        db.execute('INSERT INTO Time VALUES(?,?,?,?,?,0,60,-1,1,0)',
                   (tick+1, day+1, 1+day, 1 if day else 31, hour+1))
    for i, r in enumerate(requirements, 1):
        db.execute('INSERT INTO ReportDataDictionary VALUES(?,0,?,?,?,?,?,NULL)',
                   (i,r['key'].upper(),r['name'],r['unit'],r['statistic'],r['frequency']))
        db.executemany('INSERT INTO ReportData VALUES(?,?,?)',
                       [(i,t,0.0 if t else -12.0) for t in range(49)])
    db.commit()


class TierTests(unittest.TestCase):
    def setUp(self):
        self.m, self.c = sample()
        self.points = [dict(wall='W', fields=['inside','outside','air','cooling'])]
        self.spec = tiers.prepare(self.m, self.c, 'envelope')
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        populate(self.db, self.spec['requirements'])

    def test_g21_parity(self):
        self.assertEqual(METRICS, {k:v[:2] for k,v in tiers.FIELDS.items() if k in METRICS})
        self.assertEqual([HEAT, COOL], [tiers.FIELDS[f][0] for f in tiers.LOADS])
        preview = _scope(self.db, 1, self.spec['model'], self.c)
        self.assertEqual(sum(i['saved'] for i in preview['totals'].values()), 13)
        actual = tiers.verify(self.db, 1, self.c, self.spec['requirements'])
        self.assertEqual(actual['readings'], 13*48)
        self.assertEqual(self.spec['estimate']['added_readings'], 10*48)
        self.assertEqual(self.spec['estimate']['sql_bytes'], None)

    def test_append_once_and_keep_original(self):
        before = copy.deepcopy(self.m)
        points = self.points + [dict(wall='r', zone='z', fields=['air','cooling'])]
        spec = tiers.prepare(self.m, self.c, 'selected', points=points)
        self.assertEqual(self.m, before)
        self.assertEqual(len(spec['requirements']), 4)
        self.assertEqual(len(spec['added']), 2)
        self.assertTrue(all(spec['model']['Output:Variable'][k] == v for k,v in before['Output:Variable'].items()))
        again = tiers.prepare(spec['model'], self.c, 'selected', points=points)
        self.assertEqual(again['added'], [])
        self.assertEqual(again['model'], spec['model'])
        self.assertEqual(len(tiers.verify(self.db, 1, self.c, spec['requirements'])['series']), 4)

    def test_invalid_targets_and_mode(self):
        for pt in [dict(wall='Floor',fields=['air']), dict(wall='W',zone='Other',fields=['inside']),
                   dict(wall='W2',fields=['heating']),dict(wall='R',fields=['electricity'])]:
            with self.subTest(pt=pt), self.assertRaises(ValueError):
                tiers.prepare(self.m,self.c,'selected',points=[pt])
        natural = dict(self.c, mode='natural')
        self.assertEqual(len(tiers.prepare(self.m,natural,'envelope')['requirements']), 11)
        with self.assertRaises(ValueError):
            tiers.prepare(self.m,natural,'selected',points=self.points)
        for change in [dict(period=[1,1,12,31]),dict(step_minutes=5),dict(period=[1,30,2,1]),
                       dict(output_contract='daily_sensible_reference_v1'),dict(physical_digest='a'*64)]:
            with self.assertRaises(ValueError):
                tiers.prepare(self.m,dict(self.c,**change),'envelope')
        with self.assertRaises(ValueError):
            tiers.prepare(self.m,self.c,'full')
        self.m['Output:Variable']['original']['schedule_name'] = 'sometimes'
        with self.assertRaises(ValueError):
            tiers.prepare(self.m,self.c,'envelope')

    def test_bad_data_or_duplicate_names(self):
        for sql in [
            'DELETE FROM ReportData WHERE TimeIndex=41',
            'DELETE FROM ReportData WHERE ReportDataDictionaryIndex=1',
            'UPDATE ReportData SET Value=NULL WHERE TimeIndex=7',
            'UPDATE ReportData SET Value=1e999 WHERE TimeIndex=7',
            'UPDATE ReportData SET Value=-1 WHERE TimeIndex=7',
            'UPDATE ReportData SET TimeIndex=2 WHERE TimeIndex=1',
            'UPDATE ReportDataDictionary SET IsMeter=1',
            "UPDATE ReportDataDictionary SET ReportingFrequency='Hourly'",
            "UPDATE ReportDataDictionary SET ScheduleName='occupied'",
            "UPDATE ReportDataDictionary SET Units='W'",
            "UPDATE ReportDataDictionary SET Type='Sum'",
            'INSERT INTO ReportDataDictionary SELECT * FROM ReportDataDictionary LIMIT 1',
            'UPDATE Time SET Month=2 WHERE TimeIndex=1',
            'UPDATE Time SET IntervalType=1 WHERE TimeIndex=3',
            'UPDATE Time SET Minute=1 WHERE TimeIndex=18',
            'INSERT INTO EnvironmentPeriods VALUES(2,3)',
            'UPDATE Simulations SET NumTimestepsPerHour=2']:
            with self.subTest(sql=sql):
                self.db.execute('SAVEPOINT broken')
                self.db.execute(sql)
                with self.assertRaises(ValueError):
                    tiers.verify(self.db,1,self.c,self.spec['requirements'])
                self.db.execute('ROLLBACK TO broken')
                self.db.execute('RELEASE broken')

    def test_empty_or_changed_rule(self):
        req = self.spec['requirements'][0]
        for updated in [[], [dict(req,unit='K')], [req,req], [dict(req,key='*')]]:
            with self.assertRaises(ValueError):
                tiers.verify(self.db,1,self.c,updated)
        json.dumps(self.spec, allow_nan=False)


if __name__ == '__main__':
    unittest.main()
