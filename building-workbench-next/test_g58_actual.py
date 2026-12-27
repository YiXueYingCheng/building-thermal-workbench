"""In-memory counterexamples for frozen requests. No job, service or solver."""
from datetime import date
import json
import sqlite3
import unittest
from unittest.mock import patch

import g58_actual as inventory


T = 'Zone Mean Air Temperature'
F = 'Zone Timestep'


class ActualTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE Simulations(NumTimestepsPerHour);
        INSERT INTO Simulations VALUES(2);
        CREATE TABLE EnvironmentPeriods(EnvironmentPeriodIndex,EnvironmentType);
        INSERT INTO EnvironmentPeriods VALUES(5,3);
        CREATE TABLE Time(TimeIndex,IntervalType,EnvironmentPeriodIndex,WarmupFlag,
                          SimulationDays,Month,Day,Hour,Minute,Interval);
        INSERT INTO Time VALUES(0,-1,5,1,1,1,1,0,30,30),(101,2,5,0,1,1,1,24,0,1440);
        CREATE TABLE ReportData(ReportDataDictionaryIndex,TimeIndex,Value);
        """)
        db.executemany("INSERT INTO Time VALUES(?,-1,5,0,1,1,1,?,?,30)",
                       [(i, *divmod(30*i, 60)) for i in range(1, 49)])
        self.model = {'Zone': {'A': {}, 'B': {}}, 'Output:Variable': {'r': {
            'key_value': 'A', 'variable_name': T, 'reporting_frequency': 'Timestep'}}}
        self.row = dict(group='comfort', field='t', key_value='A', zone='A', unit='C', label='室温',
                        variable_name=T, reporting_frequency='Timestep')
        self.case = dict(period=[1, 1, 1, 1], step_minutes=30, mode='controlled',
                         thermal_recording=dict(count=1, requests=[self.row]))
        self.source = dict(registered_status='passed')
        self.raw = dict(mode='controlled', status='passed')
        self.dictionary = []

    def saved(self, code=6, times=range(1, 49), **changes):
        d = dict(ReportDataDictionaryIndex=code, KeyValue='a', Name=T, Type='Avg', Units='C',
                 ReportingFrequency=F, IsMeter=0, ScheduleName=None)
        d.update(changes)
        self.dictionary.append(d)
        self.db.executemany("INSERT INTO ReportData VALUES(?,?,?)", [(code, i, 0.) for i in times])

    def report(self):
        result = inventory._report(self.db, self.case, self.source, self.model, [date(2025, 1, 1)],
                                   self.dictionary, self.raw)
        json.dumps(result, allow_nan=False)
        return result

    def test_midnight_valid_zero_and_warmup_ignored(self):
        self.saved(times=range(49))
        r = self.report()
        self.assertEqual((r['research_count'], r['research_actual'], r['counts']['direct']), (1, 48, 1))
        self.assertEqual(r['rows'][0]['dictionary_ids'], [6])

    def test_gap_hidden_by_duplicate_and_warmup(self):
        self.saved(times=[0, 1, *range(1, 48)])
        row = self.report()['rows'][0]
        self.assertEqual((row['status'], row['expected'], row['actual']), ('partial', 48, 47))

    def test_full_slots_with_extra_invalid_slot(self):
        self.saved(times=range(1, 50))
        self.assertEqual(self.report()['rows'][0]['status'], 'partial')

    def test_day_shift_cannot_pass_count_check(self):
        self.saved()
        self.db.execute('UPDATE Time SET Day=2 WHERE TimeIndex=48')
        item = self.report()['rows'][0]
        self.assertEqual(item['status'], 'partial')
        self.assertIsNone(item['actual'])

    def test_invalid_value(self):
        self.saved()
        self.db.execute('UPDATE ReportData SET Value=NULL WHERE TimeIndex=9')
        row = self.report()['rows'][0]
        self.assertEqual((row['actual'], row['status']), (47, 'partial'))

    def test_no_cross_room_frequency_or_meter_substitution(self):
        self.saved(2, KeyValue='B')
        self.saved(3, [101], ReportingFrequency='Daily')
        self.saved(4, IsMeter=1)
        r = self.report()
        self.assertEqual((r['counts']['missing'], r['counts']['direct']), (1, 2))
        self.assertEqual(r['rows'][0]['dictionary_ids'], [])
        self.assertEqual(r['rows'][0]['actual'], 0)

    def test_never_choose_first_ambiguous_native(self):
        self.saved()
        self.saved(7)
        r = self.report()['rows'][0]
        self.assertEqual((r['status'], r['actual'], r['dictionary_ids']), ('partial', None, [6, 7]))

    def test_equivalent_ids_proven_by_registered_result(self):
        self.saved(source_sql_ids=[6, 9])
        r = self.report()
        self.assertEqual((len(r['rows']), r['research_actual'], r['rows'][0]['dictionary_ids']), (1, 48, [6, 9]))

    def test_unit_stat_and_schedule(self):
        self.saved()
        for change in (dict(Units='K'), dict(Type='Sum'), dict(ScheduleName='occupied')):
            with self.subTest(change=change), patch.dict(self.dictionary[0], change):
                row = self.report()['rows'][0]
                self.assertEqual((row['status'], row['aggregate_to']), ('partial', []))

    def test_derived_only_when_complete_and_no_damaged_native(self):
        self.row['reporting_frequency'] = self.model['Output:Variable']['r']['reporting_frequency'] = 'Daily'
        self.saved()
        result = self.report()
        row = result['rows'][0]
        self.assertEqual((row['status'], row['expected'], row['actual'], row['actual_frequency']),
                         ('derived', 1, 48, F))
        self.assertEqual(result['research_actual'], 0)
        self.saved(7, [], ReportingFrequency='Daily')
        self.assertEqual(self.report()['rows'][0]['status'], 'partial')

    def test_no_research_plan_only_actual_no_invented_target(self):
        del self.case['thermal_recording']
        self.saved()
        r = self.report()
        self.assertFalse(r['has_plan'])
        self.assertIsNone(r['research_count'])
        self.assertEqual(len(r['rows']), 1)
        self.assertIsNone(r['rows'][0]['requested_frequency'])
        self.assertEqual(r['rows'][0]['source_expected'], 48)

    def test_two_walls_same_air_but_distinct_faces_and_other_room_rejected(self):
        self.model['BuildingSurface:Detailed'] = {s: dict(zone_name='A') for s in ('W1', 'W2')}
        self.case['wall_observations'] = dict(frequency='Timestep', points=[
            dict(wall=s, fields=['inside', 'air'], zone='A') for s in ('W1', 'W2')])
        self.saved()
        self.saved(8, KeyValue='W1', Name='Surface Inside Face Temperature')
        r = self.report()
        self.assertEqual(r['rows'][0]['sections'], ['research', 'fixed'])
        self.assertEqual(r['rows'][0]['surfaces'], ['W1', 'W2'])
        self.assertEqual([(x['key_value'], x['status']) for x in r['rows'][1:]],
                         [('W1', 'direct'), ('W2', 'missing')])
        self.model['BuildingSurface:Detailed']['W2']['zone_name'] = 'B'
        with self.assertRaises(ValueError):
            self.report()

    def test_only_confirmed_dual_room_is_na(self):
        self.source['thermal_control'] = dict(mode='dual', heating=16, cooling=26, zones=['A'])
        self.model['Schedule:Constant'] = {k: dict(hourly_value=v) for k, v in [('on', 4), ('h', 16), ('c', 26)]}
        self.model['ZoneControl:Thermostat'] = {k: dict(zone_or_zonelist_name=k,
            control_1_object_type='ThermostatSetpoint:DualSetpoint', control_1_name='band',
            control_type_schedule_name='on') for k in ('A', 'B')}
        self.model['ThermostatSetpoint:DualSetpoint'] = {'band': dict(
            heating_setpoint_temperature_schedule_name='h', cooling_setpoint_temperature_schedule_name='c')}
        self.saved()
        items = self.report()['rows']
        self.assertEqual([(r['zone'], r['expected'], r['actual']) for r in items if r['status'] == 'na'],
                         [('A', None, None)])
        self.model['Schedule:Constant']['c']['hourly_value'] = 28
        self.assertEqual(self.report()['counts']['na'], 0)

    def test_inconsistent_plan_fails_closed(self):
        for key, val in (('count', 2), ('points', 49)):
            with self.subTest(key=key), patch.dict(self.case['thermal_recording'], {key: val}):
                with self.assertRaises(ValueError):
                    self.report()
        self.row['zone'] = 'B'
        with self.assertRaises(ValueError):
            self.report()

    def test_same_room_envelope_shared_only_for_air_and_same_frequency(self):
        del self.case['thermal_recording']
        self.model['BuildingSurface:Detailed'] = {s: dict(zone_name=z) for s, z in
                                                   [('W1', 'A'), ('W2', 'A'), ('W3', 'B')]}
        flux = 'Surface Inside Face Conduction Heat Transfer Rate per Area'
        probes = [dict(field='air', frequency=F, key='A', name=T, unit='C', statistic='Avg')]
        self.saved()
        for code, wall in enumerate(('W1', 'W2', 'W3'), 7):
            self.saved(code, KeyValue=wall, Name=flux, Units='W/m2')
            probes.append(dict(field='inward', frequency=F, key=wall, name=flux, unit='W/m2', statistic='Avg'))
        self.case['probe_requirements'] = probes
        rows = self.report()['rows']
        self.assertEqual(rows[0]['surfaces'], ['W1', 'W2'])
        self.assertEqual([(r['zone'], r['surfaces'], r['dictionary_ids']) for r in rows[1:]],
                         [('A', ['W1'], [7]), ('A', ['W2'], [8]), ('B', ['W3'], [9])])

    def test_not_a_daily_substitute_for_signed_or_required_daily_loads(self):
        del self.case['thermal_recording']
        self.saved(KeyValue='system1', Name=inventory.results.COOL, Units='J', Type='Sum')
        self.assertIn('Daily', self.report()['rows'][0]['aggregate_to'])
        for change in (dict(scientific_review=True), dict(output_contract='daily_sensible_reference_v1')):
            with self.subTest(change=change), patch.dict(self.raw, change):
                self.assertNotIn('Daily', self.report()['rows'][0]['aggregate_to'])
        self.db.execute('UPDATE ReportData SET Value=-1 WHERE TimeIndex=3')
        self.assertEqual(self.report()['rows'][0]['status'], 'partial')

    def test_coarse_mode_is_not_a_command_or_a_fine_trace(self):
        del self.case['thermal_recording']
        self.saved(6, [101], Name='A Control Mode', KeyValue='EMS', Units='', ReportingFrequency='Daily')
        self.saved(7, Name='A Control Mode', KeyValue='EMS', Units='')
        rows = self.report()['rows']
        self.assertEqual((rows[0]['field'], rows[0]['aggregate_to']), ('mean_mode', []))
        self.assertEqual(rows[1]['status'], 'partial')

    def test_missing_source_is_not_a_successful_empty_table(self):
        with patch.object(inventory.results, '_source', side_effect=ValueError('原件未核实')) as read:
            for i in (-1, True):
                with self.assertRaises(ValueError):
                    inventory.actual('.', 'b', i)
            read.assert_not_called()
            with self.assertRaisesRegex(ValueError, '原件未核实'):
                inventory.actual('.', 'b', 0, 'hash')
            read.assert_called_once_with('.', 'b', 0, 'hash')


if __name__ == '__main__':
    unittest.main()
