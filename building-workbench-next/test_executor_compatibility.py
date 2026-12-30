"""Offline compatibility checks for the installed version and its audited predecessors."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import batch_results
import execution_inputs as ex
import g59e_reuse
from foundation import digest, read_json
from output_reuse import _compatible_codes
from preparation_recovery import _registered_preparation
from probe_planning import _existing_intent


SOURCE = dict(batch='batch_'+'1'*32, index=0, sha256='2'*64)
MODEL = '3'*64
CALIBRATION = '4'*64


def local(codes, root=ex.ROOT):
    paths = {Path(name).name:name for name in ex.CODE_FILES}
    return {str(root / paths.get(name,name)): checksum for name, checksum in codes.items()}


def observation(before, after, *, full=False):
    output = 'timeseries_timestep_v1' if full else ex.OUTPUT_CONTRACT
    origin = dict(output_contract=output, code_hashes=before,
                  cases=[dict(index=0, model_sha256=MODEL)])
    case = dict(index=0)
    derived = dict(source=SOURCE.copy(), model_sha256=MODEL)
    if full:
        derived.update(tier='variables', calibration=CALIBRATION)
        case.update(variable_profile=dict(schema=2, calibration=CALIBRATION, original={'step': ['old']}))
    else:
        derived.update(tier='envelope')
        case.update(probe_requirements=['temperature'])
    return origin, dict(output_contract=output, code_hashes=after, case_count=1,
                        cases=[case], probe_derivation=derived)


class Compatibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = read_json(ex.ROOT.parent/'EXECUTOR_COMPATIBILITY.json')
        cls.running = {Path(k).name: v for k, v in ex.code_hashes().items()}
        cls.releases = cls.contract['historical_baselines']
        cls.v20 = cls.releases['0.73.20']
        cls.recording = cls.contract['thermal_recording_update']['to']

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root/'data/execution'
        self.folder.mkdir(parents=True)
        self.path = self.folder/'runtime-compatibility.json'

    def write(self, *rows):
        self.path.write_text(json.dumps(dict(upgrades=rows)), encoding='utf-8')

    def test_all_adjacent_and_skipped_versions_are_directional(self):
        edges = ex.verified_output_updates(self.contract, self.running)
        self.assertEqual(tuple(edges), tuple(k for k, _ in ex.OUTPUT_UPDATES))
        self.assertEqual(list(edges).index('thermal_compatibility_update'), 10)
        nodes = [edges['probe_outputs_update']['from']] + [s['to'] for s in edges.values()]
        for i, old in enumerate(nodes):
            for j, newer in enumerate(nodes[i+1:], i+1):
                with self.subTest(i=i, j=j):
                    a, b = observation(old, newer)
                    self.assertTrue(_compatible_codes(a, b, SOURCE))
                    self.assertFalse(_compatible_codes(a, b, dict(SOURCE, index=1)))
                    self.assertFalse(_compatible_codes(*observation(newer, old), SOURCE))

    def test_mixed_selection_step_is_pinned(self):
        self.assertEqual(self.contract['thermal_room_scope_update']['from'],
                         self.contract['thermal_compatibility_update']['to'])
        for key in ('id', 'before', 'unexpected_change'):
            with self.subTest(key=key):
                c = deepcopy(self.contract)
                edge = c['thermal_room_scope_update']
                if key == 'id':
                    edge['id'] = 'unreviewed'
                elif key == 'before':
                    edge['from']['execution_inputs.py'] = 'f'*64
                    c['thermal_compatibility_update']['to']['execution_inputs.py'] = 'f'*64
                else:
                    edge['to']['worker_runtime.py'] = '0'*64
                    c['to_code_hashes'] = edge['to']
                self.assertFalse(ex.verified_output_updates(c, c['to_code_hashes']))

    def test_prior_registry_and_recording_are_anchored(self):
        for case in ('read', 'receipt', 'early', 'v20', 'recording', 'rename', 'partial', 'running'):
            with self.subTest(case=case):
                c = deepcopy(self.contract)
                if case == 'read':
                    c['historical_baselines']['0.73.17']['extra.py'] = '0'*64
                if case == 'receipt':
                    c['local_scheduling_receipts'][0] = '0'*64
                if case == 'early':
                    c['control_panel_update']['from']['extra.py'] = '0'*64
                if case in ('v20', 'recording'):
                    left, right = (('dispatch_capacity_update', 'thermal_recording_update')
                                   if case == 'v20' else
                                   ('thermal_recording_update', 'thermal_compatibility_update'))
                    c[left]['to']['execution_inputs.py'] = '0'*64
                    c[right]['from']['execution_inputs.py'] = '0'*64
                    if case == 'v20':
                        c['historical_baselines']['0.73.20'] = c[left]['to']
                if case == 'rename':
                    c['thermal_compatibility_update']['id'] = 'unreviewed'
                if case == 'partial':
                    del c['thermal_recording_update']['from']['execution_inputs.py']
                if case == 'running':
                    c['to_code_hashes'] = self.v20
                self.assertFalse(ex.verified_output_updates(c, self.running))

    def test_same_path_budget_vs_history_read(self):
        for previous in (self.v20, self.recording, self.releases['0.73.21'],
                         self.contract['weather_binding_update']['to']):
            with self.subTest(files=len(previous)):
                same, moved = local(previous), local(previous, self.root)
                self.assertEqual(ex.execution_revision(same, self.root)['kind'], 'audited_scheduling_update')
                self.assertTrue(ex.execution_revision(moved, self.root, historical=True))
                with self.assertRaises(ValueError):
                    ex.execution_revision(moved, self.root)
                for bad in (dict(moved, **{next(iter(moved)): '0'*64}), {**moved, **same}):
                    with self.assertRaises(ValueError):
                        ex.execution_revision(bad, self.root, historical=True)

    def test_previous_public_and_nested_executors(self):
        for version, previous in self.releases.items():
            with self.subTest(version=version):
                frozen = local(previous)
                self.assertTrue(ex.execution_revision(frozen, self.root, historical=True))
                self.assertTrue(ex.reviewed_executor(previous))
                if version in {'0.73.16','0.73.17','0.73.18','0.73.19','0.73.20','0.73.21'}:
                    result = ex.execution_revision(frozen, self.root)
                    self.assertEqual(result['kind'],'audited_scheduling_update')
                    if version == '0.73.21':
                        self.assertEqual(result['id'],'native-input-v1')
                else:
                    with self.assertRaises(ValueError):
                        ex.execution_revision(frozen, self.root)
        self.assertEqual(local(self.running),ex.code_hashes())
        nested = local(self.contract['weather_binding_update']['to'])
        self.assertEqual(next(ex.prior_local_executors(self.root,ex.code_hashes())),nested)
        nested[str(ex.ROOT/'reuse_applicability.py')] = nested.pop(str(ex.ROOT/'external_models/reuse_applicability.py'))
        self.assertTrue(ex.execution_revision(nested,self.root,historical=True))
        with self.assertRaises(ValueError):
            ex.execution_revision(nested,self.root)

    def test_every_intermediate_signature_is_required(self):
        keys = [key for key,_ in ex.OUTPUT_UPDATES]
        for i in range(keys.index('native_input_update'),len(keys)):
            key = keys[i]
            with self.subTest(update=key):
                c = deepcopy(self.contract)
                c[key]['id'] = 'unreviewed'
                self.assertFalse(ex.verified_output_updates(c,self.running))
                c = deepcopy(self.contract)
                c[key]['from']['execution_inputs.py'] = '9'*64
                c[keys[i-1]]['to']['execution_inputs.py'] = '9'*64
                self.assertFalse(ex.verified_output_updates(c,self.running))
        self.assertFalse(ex.verified_output_updates(dict(self.contract,to_version='0.73.21'),self.running))
        c = deepcopy(self.contract)
        del c['historical_baselines']['0.73.21']
        self.assertFalse(ex.verified_output_updates(c,self.running))

    def test_cross_output_reuse_needs_verified_direction_and_execution_record(self):
        old = dict(code_hashes=local(self.releases['0.73.21']))
        current = dict(code_hashes=ex.code_hashes())
        native = dict(native_output_scope='local')
        runtime = g59e_reuse._same_runtime
        revision = ex.execution_revision(old['code_hashes'],self.root)
        self.assertTrue(runtime(current,{},old,{}))
        self.assertTrue(g59e_reuse._execution_ok(old,{},revision))
        self.assertFalse(g59e_reuse._execution_ok(old,{},dict(revision,id='wrong')))
        self.assertFalse(g59e_reuse._execution_ok(old,{},dict(revision,kind='audited_historical_result_read')))
        self.assertFalse(runtime(old,{},current,{}))
        self.assertFalse(runtime(current,native,old,native))
        modern = dict(code_hashes=local(self.contract['native_weather_update']['to']))
        self.assertTrue(runtime(current,native,modern,native))
        self.assertFalse(runtime(current,native,modern,{}))
        self.assertTrue(runtime(current,{},current,{}))
        self.assertTrue(runtime(old,{},old,{}))
        bogus = dict(self.running)
        bogus['execution_inputs.py'] = '0'*64
        self.assertFalse(_compatible_codes(*observation(bogus,bogus),SOURCE))
        unknown = dict(code_hashes=local(bogus))
        self.assertFalse(runtime(unknown,{},unknown,{}))
        self.assertFalse(runtime(current,{},unknown,{}))
        for malformed in ({},dict(code_hashes={}),dict(code_hashes=None)):
            with self.assertRaises(ValueError):
                runtime(malformed,{},malformed,{})
            with self.assertRaises(ValueError):
                _compatible_codes(malformed,malformed,SOURCE)

    def test_released_thermal_coverage_stays_source_bound(self):
        a,b = observation(self.releases['0.73.21'],self.running)
        a['cases'][0]['thermal_recording'] = dict(enabled=True)
        b['thermal_plan'] = dict(enabled=True)
        self.assertTrue(_compatible_codes(a,b,SOURCE))
        self.assertFalse(_compatible_codes(a,b,dict(SOURCE,index=1)))
        b['probe_derivation']['model_sha256'] = '0'*64
        self.assertFalse(_compatible_codes(a,b,SOURCE))

    def test_frozen_record_versions_keep_their_original_type(self):
        same = g59e_reuse._same_record_version
        for revision in (1,2,'source_example_v1','002','2'):
            plan = dict(record_id='fixture',revision=revision)
            record = dict(id='fixture',revision=revision)
            self.assertTrue(same(plan,record))
            self.assertTrue(same(plan,record,dict(plan)))
            self.assertFalse(same(plan,dict(record,id='other')))
            self.assertFalse(same(plan,record,dict(plan,record_id='other')))
            for bad in (False,True,None,1.0,2.0,'','  ',0,-1,[],{},'002',2,'2'):
                if type(revision) is type(bad) and revision == bad:
                    continue
                self.assertFalse(same(plan,dict(record,revision=bad)))
                self.assertFalse(same(plan,record,dict(plan,revision=bad)))
        for invalid in (None,'','  ',True,False,1.0,0,-1,{},[]):
            self.assertFalse(same(dict(record_id='a',revision=invalid),dict(id='a',revision=invalid)))

    def test_read_only_record_cannot_be_promoted_or_chained(self):
        old = local({'old.py': 'a'*64})
        row = dict(id='direct', kind='audited_historical_result_read', exact_historical=True,
                   historical_only=True, from_code_hashes=old, to_code_hashes=local(self.running))
        self.write(row)
        self.assertEqual(ex.execution_revision(old, self.root, historical=True)['id'], 'direct')
        with self.assertRaises(ValueError):
            ex.execution_revision(old, self.root)
        self.write(dict(row, to_code_hashes=local(self.v20)))
        with self.assertRaises(ValueError):
            ex.execution_revision(old, self.root, historical=True)

    def test_broken_local_record_does_not_grant_access(self):
        old = local({'missing.py': 'a'*64})
        base = dict(id='fixture', kind='audited_historical_result_read',
                    from_code_hashes=old, to_code_hashes=local(self.running))
        self.write(None, base, dict(base, kind=None), dict(base, historical_only='false'),
                   dict(base, historical_only=True, exact_historical=False),
                   dict(base, id=' ', historical_only=True), dict(base, historical_only=1))
        for historical in (False, True):
            with self.assertRaises(ValueError):
                ex.execution_revision(old, self.root, historical=historical)

    def test_copying_an_installer_kind_or_id_does_not_grant_permission(self):
        old = local(self.releases['0.73.15-integrated'])
        row = dict(id='public-0.73.11-to-0.73.12', kind='audited_reference_path_update',
                   from_code_hashes=old, to_code_hashes=local(self.running))
        self.write(row, dict(row, kind='audited_scheduling_update', id='reuse-verified-result-directory'))
        with self.assertRaises(ValueError):
            ex.execution_revision(old, self.root)
        self.assertEqual(ex.execution_revision(old, self.root, historical=True)['kind'],
                         'audited_historical_result_read')

    def test_reference_path_update_requires_both_versions_and_its_original_location(self):
        row = dict(id='public-0.73.11-to-0.73.12', kind='audited_reference_path_update',
                   from_code_hashes=local(self.releases['0.73.11']),
                   to_code_hashes=local(self.releases['0.73.12']))
        self.write(row, dict(row, id='other'), dict(row, to_code_hashes=local(self.v20)),
                   dict(row, from_code_hashes=local(self.releases['0.73.11'], self.root)))
        self.assertEqual(list(ex._local_updates(self.path, False, self.contract)),
                         [(self.releases['0.73.11'], self.releases['0.73.12'], row['id'], False, False)])

    def test_step_recording_must_exist_at_the_destination(self):
        first = self.contract['variable_timestep_update']
        for version in ('0.73.18', '0.73.19', '0.73.20'):
            old = self.releases[version]
            with self.subTest(version=version):
                for target in (self.contract['variable_window_update']['to'],
                               self.contract['variable_verification_update']['from']):
                    self.assertFalse(_compatible_codes(*observation(old, target, full=True), SOURCE))
                self.assertTrue(_compatible_codes(*observation(old, self.running, full=True), SOURCE))
                self.assertEqual(_compatible_codes(*observation(old, first['to'], full=True), SOURCE),
                                 version != '0.73.20')

    def test_wrong_model_or_calibration_even_at_same_version(self):
        a, b = observation(self.running, self.running, full=True)
        self.assertTrue(_compatible_codes(a, b, SOURCE))
        for marker, value in [('model_sha256', '5'*64), ('calibration', '6'*64),
                              ('source', dict(SOURCE, batch='batch_'+'7'*32))]:
            bad = dict(b, probe_derivation={**b['probe_derivation'], marker: value})
            self.assertFalse(_compatible_codes(a, bad, SOURCE))
        b['cases'][0]['variable_profile']['original']['step'] = []
        self.assertFalse(_compatible_codes(a, b, SOURCE))

    def test_never_mix_legacy_and_new_thermal_fields_or_recalculated_cases(self):
        a, b = observation(self.v20, self.recording)
        self.assertTrue(_compatible_codes(a, b, SOURCE))
        self.assertFalse(_compatible_codes(dict(a, thermal_plan={'enabled': True}), b, SOURCE))
        self.assertFalse(_compatible_codes(a, dict(b, site_recalculation={'parent': 'other'}), SOURCE))
        self.assertFalse(_compatible_codes(a, dict(b, case_count=2, cases=b['cases']*2), SOURCE))
        self.assertFalse(_compatible_codes(a, dict(b, output_contract=ex.ENVELOPE), SOURCE))

    def test_case_zero_does_not_accept_bool_or_float(self):
        for full in (False, True):
            a, b = observation(self.v20, self.running, full=full)
            self.assertTrue(_compatible_codes(a, b, SOURCE))
            for invalid in (False, 0.0, -1, '0'):
                ref = dict(SOURCE, index=invalid)
                self.assertFalse(_compatible_codes(a, b, ref))
                child = dict(b, probe_derivation=dict(b['probe_derivation'], source=ref))
                self.assertFalse(_compatible_codes(a, child, SOURCE))
                child = dict(b, cases=[dict(b['cases'][0], index=invalid)])
                self.assertFalse(_compatible_codes(a, child, SOURCE))

    def test_prepare_recovers_only_the_nearest_matching_local_budget(self):
        identity = dict(code_hashes=local(self.running), bundle_sha256='7'*64, separate_from=None)
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE preparations(key TEXT PRIMARY KEY, bundle_id TEXT, review TEXT)')
            def add(codes, review):
                key = digest(dict(identity, code_hashes=codes))
                db.execute('INSERT INTO preparations VALUES (?,?,?)', (key, 'same', review))
            def lookup(**changes):
                return _registered_preparation(db, self.root, 'same', {**identity, **changes})
            add(local(self.v20, self.root), 'relocated')
            add(local(self.releases['0.73.15-integrated']), 'read-only')
            self.assertIsNone(lookup()[0])
            add(local(self.v20), 'old')
            self.assertEqual(lookup()[0][2], 'old')
            add(local(self.recording), 'recording')
            self.assertEqual(lookup()[0][2], 'recording')
            for change in (dict(bundle_sha256='8'*64), dict(separate_from='new-run'),
                           dict(output_contract=ex.ENVELOPE)):
                self.assertIsNone(lookup(**change)[0])
            add(local(self.running), 'current')
            self.assertEqual(lookup()[0][2], 'current')

    def test_probe_intent_preserves_scope_and_source(self):
        identity = dict(source=SOURCE, requirements=['outside'], token='original', executor=local(self.running))
        def register(db, codes):
            key = digest(dict(identity, executor=local(codes)))
            db.execute('INSERT INTO preparations VALUES (?, ?, ?)', (key, 'review', '9'*64))
            db.commit()
            return key
        with closing(sqlite3.connect(self.folder/'preparations.sqlite')) as db:
            db.execute('CREATE TABLE preparations(key TEXT PRIMARY KEY, review TEXT, checksum TEXT)')
            old = register(db, self.v20)
            self.assertEqual(_existing_intent(self.root, identity, False), old)
            nearer = register(db, self.recording)
            self.assertEqual(_existing_intent(self.root, identity, False), nearer)
            nearer = register(db,self.contract['weather_binding_update']['to'])
            self.assertEqual(_existing_intent(self.root,identity,False),nearer)
            for change in (dict(source=dict(SOURCE, index=1)), dict(requirements=['air']), dict(token='new')):
                other = {**identity, **change}
                self.assertEqual(_existing_intent(self.root, other, False), digest(other))
            self.assertEqual(_existing_intent(self.root, identity, False), nearer)
            self.assertEqual(register(db, self.running), digest(identity))
            self.assertEqual(_existing_intent(self.root, identity, False), digest(identity))

    def test_missing_record_fingerprint_is_a_controlled_failure(self):
        plan = dict(record_id='old', revision=1)
        with patch.object(batch_results, 'batch_rows', return_value=[dict(plan=json.dumps(plan))]), \
                patch.object(batch_results, 'Store') as store:
            store.return_value.get.return_value = {}
            with self.assertRaisesRegex(ValueError, '冻结方案摘要'):
                batch_results._build('batch', {}, self.root)


if __name__ == '__main__':
    unittest.main()
