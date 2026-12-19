"""Warmup observations must agree with an independent run-period day count."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from warmup_trends import screen


class Clock:
    def __init__(self, steps, skew):
        self.steps, self.skew = steps, skew

    def warmup_flag(self, _): return True
    def kind_of_sim(self, _): return 3
    def current_environment_num(self, _): return 1
    def api_data_fully_ready(self, _): return True
    def num_time_steps_in_hour(self, _): return self.steps
    def hour(self, _): return (self.slot - 1) // self.steps
    def zone_time_step_number(self, _): return 1 + (self.slot - 1) % self.steps
    def current_time(self, _):
        return (self.slot - (.6 if self.day >= self.skew and self.slot == 6 else 0)) / self.steps

    def get_object_names(self, *_): return ['Room']
    def get_variable_handle(self, _, name, zone):
        return ['Zone Mean Air Temperature', 'Zone Air System Sensible Heating Rate',
                'Zone Air System Sensible Cooling Rate'].index(name)
    def get_variable_value(self, _, handle): return (26., 0., 1000.)[handle]


def simulate(folder, *, steps=12, skew=26, skip=(), duplicate=(), plugin=None):
    package = types.ModuleType('pyenergyplus.plugin')
    package.EnergyPlusPlugin = object
    path = plugin or Path(__file__).with_name('wb_warmup.py')
    spec = importlib.util.spec_from_file_location('observer_test', path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'pyenergyplus.plugin': package}):
        spec.loader.exec_module(module)
    observer = module.DailyRoomTemperatures()
    clock = Clock(steps, skew)
    observer.api = types.SimpleNamespace(exchange=clock)
    settings = dict(schema=3, environment='Annual', minimum_days=6, tolerance=.4, load_tolerance=.04)
    case = dict(step_minutes=60 // steps, warmup_observer=settings)
    (folder/'launch.json').write_text(json.dumps(dict(case=case)))
    (folder/'engine.log').write_bytes(b'Warming up {99}\nStarting Simulation at 01/01 for WINTER\n'
                                      b'Initializing New Environment Parameters\nWarming up {25}\n'
                                      b'Starting Simulation at 07/19 for ANNUAL\n')
    with patch.object(module, 'Path', lambda name: folder/name):
        observer.on_begin_new_environment(None)
        for clock.day in range(1, 26):
            for clock.slot in range(1, 24 * steps + 1):
                key = clock.day, clock.slot
                if key in skip:
                    continue
                for _ in range(2 if key in duplicate else 1):
                    observer.on_end_of_zone_timestep_after_zone_reporting(None)
        observer.on_after_new_environment_warmup_is_complete(None)
    return [json.loads(line) for line in (folder/'warmup.jsonl').read_bytes().splitlines()]


class CoverageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder/'warmup.jsonl'

    def write_rows(self, rows):
        self.path.write_bytes(b''.join((json.dumps(r)+'\n').encode() for r in rows))

    def test_duplicate_and_skew(self):
        rows = simulate(self.folder, skew=2, duplicate={(3, 1), (4, 6), (4, 288)})
        self.assertEqual([row['day'] for row in rows[:-1]], list(range(1,26)))
        for row in rows[:-1]:
            self.assertEqual(row['slots'], 288)
            self.assertEqual(row['rooms']['ROOM'], [26.,26.,0.,1000.,26.,0.,24.])
        self.assertEqual(rows[-1], dict(ended=1, days_seen=25, complete_days=25))
        view = screen(self.folder, finished=True)
        self.assertEqual(view['coverage'], dict(state='complete', observed_days=25, engine_days=25, reason=''))
        self.assertEqual((view['first'], view['last']), (6,25))

    def test_one_minute(self):
        rows = simulate(self.folder, steps=60)
        self.assertTrue(all(row['slots']==1440 for row in rows[:-1]))
        self.assertEqual(screen(self.folder)['coverage']['state'], 'complete')

    def test_gap_not_hidden_before_chart_window(self):
        rows = simulate(self.folder, skip={(2,6)})
        self.assertEqual(rows[1]['missing_slot'], 6)
        self.assertNotIn('rooms', rows[1])
        view = screen(self.folder)
        self.assertEqual(view['coverage']['observed_days'], 24)
        self.assertEqual(view['coverage']['state'], 'incomplete')
        self.assertEqual((view['first'], view['last']), (6,25))
        self.assertTrue(view['series'])
        self.assertTrue(all(r['delta'] is None for r in view['series']))
        self.assertFalse(view['rows'])
        self.assertFalse(screen(self.folder, [dict(measure='Min Temp', zone='Room', environment='Annual',
                         environment_kind='RunPeriod', days=25, tolerance=.4, value=0)])['rows'])

    def test_missing_boundaries_keep_true_day_numbers(self):
        rows = simulate(self.folder, skip={(2,1), (3,288), (25,288)})
        self.assertEqual([(r['day'], r['missing_slot']) for r in rows if 'missing_slot' in r],
                         [(2,1), (3,288), (25,288)])
        view = screen(self.folder)
        self.assertEqual((view['first'], view['last']), (5,24))
        self.assertEqual(view['coverage']['observed_days'], 22)
        self.assertEqual(view['coverage']['state'], 'incomplete')

    def test_entire_day_missing(self):
        simulate(self.folder, skip={(3, i) for i in range(1,289)})
        self.assertEqual(screen(self.folder)['coverage']['state'], 'incomplete')

    def test_missing_room_measure_is_not_a_zero(self):
        with patch.object(Clock, 'get_variable_handle', return_value=-1):
            rows = simulate(self.folder)
        self.assertEqual(rows[-1]['complete_days'], 0)
        view = screen(self.folder, finished=True)
        self.assertEqual(view['coverage']['state'], 'incomplete')
        self.assertFalse(view.get('series'))

    def test_legacy_ended_is_not_proof(self):
        rows = simulate(self.folder)
        for row in rows[:-1]:
            row.pop('slots')
        for n in [1, 2, 25]:
            self.write_rows(rows[:n]+[dict(ended=1)])
            view = screen(self.folder, finished=True)
            self.assertEqual(view['coverage']['state'], 'complete' if n==25 else 'incomplete')
            self.assertEqual(len(view['series'][0]['values']), min(20,n))
            if n < 25:
                self.assertIsNone(view['series'][0]['delta'])
        (self.folder/'engine.log').write_bytes(b'Warming up {25}\n')
        self.assertEqual(screen(self.folder)['coverage']['state'], 'unconfirmed')

    def test_sql_and_log_must_agree(self):
        simulate(self.folder)
        (self.folder/'run').mkdir()
        with closing(sqlite3.connect(self.folder/'run/eplusout.sql')) as db:
            db.execute('create table TabularDataWithStrings (TableName, Value)')
            db.execute("insert into TabularDataWithStrings values ('Environment:WarmupDays',' 24')")
            db.commit()
        status = screen(self.folder)['coverage']
        self.assertEqual(status['state'], 'incomplete')
        self.assertIsNone(status['engine_days'])
        (self.folder/'engine.log').write_bytes(b'')
        self.assertEqual(screen(self.folder)['coverage']['engine_days'], 24)

    def test_live_partial_and_missing_end(self):
        rows = simulate(self.folder)
        self.write_rows(rows[:-1])
        with self.path.open('ab') as stream:
            stream.write(b'{"ended":')
        self.assertEqual(screen(self.folder)['coverage']['state'], 'incomplete')
        (self.folder/'engine.log').write_bytes(b'Warming up {25}\n')
        self.assertEqual(screen(self.folder)['coverage']['state'], 'recording')
        self.assertEqual(screen(self.folder, finished=True)['coverage']['state'], 'incomplete')

    def test_corrupt_sequence_or_metrics(self):
        rows = simulate(self.folder)
        for replacement in [dict(day=1), dict(rooms={'ROOM':[0,1]}), dict(slots=287)]:
            self.write_rows([rows[0], dict(rows[1],**replacement), *rows[2:]])
            self.assertEqual(screen(self.folder)['coverage']['state'], 'incomplete')
        self.write_rows([*rows[:-1], dict(rows[-1], days_seen=24)])
        self.assertEqual(screen(self.folder)['coverage']['state'], 'incomplete')
        rows[0].pop('slots')
        self.write_rows(rows)
        self.assertEqual(screen(self.folder)['coverage']['state'], 'incomplete')

    def test_observer_upgrade_is_exact(self):
        from foundation import read_json
        from variable_samples import trial_observer
        edge = read_json(Path(__file__).resolve().parents[1]/'EXECUTOR_COMPATIBILITY.json')['warmup_zone_step_update']
        self.assertNotEqual(edge['from']['wb_warmup.py'], edge['to']['wb_warmup.py'])
        self.assertEqual(trial_observer(edge['from']['wb_warmup.py']), edge['to']['wb_warmup.py'])
        self.assertIsNone(trial_observer(None))
        with self.assertRaises(ValueError):
            trial_observer('0'*64)

    def test_old_executor_only_for_exact_named_files(self):
        from foundation import ROOT, read_json
        from execution_inputs import execution_revision, code_hashes
        from output_reuse import _compatible_codes
        edge = read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')['warmup_zone_step_update']
        before = {str(ROOT/name):h for name,h in edge['from'].items()}
        original = dict(batch='example', index=0)
        child = dict(code_hashes=code_hashes(), probe_derivation=dict(source=original))
        self.assertEqual(execution_revision(before,self.folder)['id'], edge['id'])
        self.assertTrue(_compatible_codes(dict(code_hashes=before), child, original))
        self.assertFalse(_compatible_codes(dict(code_hashes=before), child, dict(original,index=1)))
        before[str(ROOT/'wb_warmup.py')] = '0'*64
        with self.assertRaises(ValueError):
            execution_revision(before,self.folder)
        self.assertFalse(_compatible_codes(dict(code_hashes=before), child, original))

    def test_live_missing_step_is_not_reported_as_a_complete_day(self):
        from panel_client import calculation_progress
        self.write_rows([dict(day=3, steps=12, env=1, slots=287, missing_slot=6)])
        with patch('output_storage.attempt_folder', return_value=self.folder):
            progress = calculation_progress(self.folder,dict(id='test'))
        self.assertNotIn('warmup_day',progress)
        self.assertIn('记录缺步',progress['stage'])

    def test_retained_trial_matches_its_own_observations(self):
        from foundation import digest, sha
        from warmup_trends import retained_case
        from variable_samples import _path
        root = self.folder
        review = root/'data/execution/reviews/review_test'
        review.mkdir(parents=True)
        plan = dict(id=review.name, cases=[dict(index=0,identity='original')])
        frozen = review/'plan.json'
        frozen.write_text(json.dumps(plan))
        self.write_rows([dict(ended=1)])
        ref = dict(batch='test',index=0)
        saved = _path(root,ref)
        saved.parent.mkdir(parents=True)
        trial = dict(key='test',files={'warmup.jsonl':sha(self.path)})
        payload = dict(trial=trial, binding=dict(source=ref))
        saved.write_text(json.dumps(dict(payload=payload,checksum=digest(payload))))
        raw = dict(identity='original', attempt='attempt_test',
                   retained_trial=dict(source=ref,calibration=digest(payload)))
        result = root/'result.json'
        result.write_text(json.dumps(raw))
        job = dict(result=str(result), result_sha256=sha(result), identity=raw['identity'], attempt=raw['attempt'])
        batch = dict(plan=json.dumps(plan),review=review.name,checksum=sha(frozen))
        with patch('output_storage.checked_path', return_value=result):
            self.assertEqual(retained_case(root,batch,job,raw,0,root), plan['cases'][0])
            self.write_rows([dict(ended=2)])
            with self.assertRaises(ValueError):
                retained_case(root,batch,job,raw,0,root)
