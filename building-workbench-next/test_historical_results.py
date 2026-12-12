import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import execution_inputs as e

class HistoricalResultsTests(unittest.TestCase):
    def test_condfd_preflight_uses_model_selection_and_frozen_content(self):
        scope='SurfaceProperty:HeatTransferAlgorithm'
        fd={'algorithm':'ConductionFiniteDifference'}
        ctf={'algorithm':'ConductionTransferFunction'}
        case={'city':'长沙','step_minutes':5}
        for kind in [scope,scope+':Construction',scope+':MultipleSurface',scope+':SurfaceList']:
            with self.subTest(kind=kind):
                model={'HeatBalanceAlgorithm':{'default':ctf},kind:{'Envelope':fd}}
                use=e.condfd_step_scope(model)
                with self.assertRaisesRegex(ValueError,'长沙.*5 分钟.*3 分钟'):
                    e.check_condfd_step(case,use)
                for minutes in (1,2,3):
                    e.check_condfd_step(dict(case,step_minutes=minutes),use)
        e.check_condfd_step(case,e.condfd_step_scope({'HeatBalanceAlgorithm':{'default':ctf},
            'HeatBalanceSettings:ConductionFiniteDifference':{'settings':{}}}))
        self.assertTrue(e.condfd_step_scope({'HeatBalanceAlgorithm':{'default':{'algorithm':'CondFD'}}}))
        # In v26.2 the individual-surface check visits every entry; the grouped checks read entry 1.
        self.assertTrue(e.condfd_step_scope({scope:{'A':ctf,'B':fd}}))
        self.assertIsNone(e.condfd_step_scope({scope+':Construction':{'B':fd,'A':ctf}}))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'model.epJSON'
            path.write_text(json.dumps({scope:{'A':fd}}))
            self.assertIsNotNone(e.frozen_condfd_scope(path,e.sha(path)))
            path.write_text(json.dumps({scope:{'A':ctf}}))
            self.assertIsNone(e.frozen_condfd_scope(path,e.sha(path)))
            with self.assertRaisesRegex(ValueError,'发生变化'):
                e.frozen_condfd_scope(path,'0'*64)

    def test_public_07317_upgrade_matches_the_audited_execution_transition(self):
        contract = json.loads((e.ROOT.parent / 'EXECUTOR_COMPATIBILITY.json').read_bytes())
        self.assertEqual(contract['historical_baselines']['0.73.17'],
                         contract['roof_observation_update']['from'])

    def test_release_read_baselines_are_exact_and_read_only(self):
        contract = json.loads((e.ROOT.parent / 'EXECUTOR_COMPATIBILITY.json').read_bytes())
        actual = {Path(name).name: checksum for name, checksum in e.code_hashes().items()}
        self.assertEqual(contract['to_code_hashes'], actual)
        with tempfile.TemporaryDirectory() as folder:
            for version in ('0.72.2', '0.73.15', '0.73.15-integrated'):
                with self.subTest(version=version):
                    baseline = contract['historical_baselines'][version]
                    frozen = {str(e.ROOT / name): value for name, value in baseline.items()}
                    self.assertEqual(e.execution_revision(frozen, folder, historical=True)['kind'],
                                     'audited_historical_result_read')
                    with self.assertRaises(ValueError):
                        e.execution_revision(frozen, folder)
                    first = next(iter(frozen))
                    for invalid in ({**frozen, first: '0' * 64},
                                    {k: v for k, v in frozen.items() if k != first}):
                        with self.assertRaises(ValueError):
                            e.execution_revision(invalid, folder, historical=True)

    def test_integrated_parents_keep_exact_local_submission_checks(self):
        contract = json.loads((e.ROOT.parent / 'EXECUTOR_COMPATIBILITY.json').read_bytes())
        with tempfile.TemporaryDirectory() as folder:
            for name in ('integrated_panel_update', 'integrated_warmup_update'):
                with self.subTest(parent=name):
                    parent = contract[name]
                    frozen = {str(e.ROOT / n): h for n, h in parent['from'].items()}
                    self.assertEqual(e.execution_revision(frozen, folder)['id'], parent['id'])
                    changed = {**frozen, next(iter(frozen)): '0' * 64}
                    moved = {str(Path(folder) / Path(p).name): h for p, h in frozen.items()}
                    for invalid in (changed, moved):
                        with self.assertRaises(ValueError):
                            e.execution_revision(invalid, folder)
                    self.assertEqual(e.execution_revision(moved, folder, historical=True)['id'], parent['id'])

    def test_read_only_compatibility_never_allows_submission(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);p=root/'data/execution/runtime-compatibility.json';p.parent.mkdir(parents=True)
            old={'old.py':'a'};new={'new.py':'b'}
            p.write_text(json.dumps({'upgrades':[dict(id='fixture',historical_only=True,from_code_hashes=old,to_code_hashes=new)]}))
            with patch.object(e,'code_hashes',return_value=new):
                self.assertEqual(e.execution_revision(old,root,historical=True)['id'],'fixture')
                with self.assertRaisesRegex(ValueError,'重新准备'):e.execution_revision(old,root)
                with self.assertRaises(ValueError):e.execution_revision({'old.py':'changed'},root,historical=True)
                self.assertEqual(e.execution_revision(new,root)['kind'],'frozen')
            with patch.object(e,'code_hashes',return_value={'new.py':'changed'}):
                with self.assertRaises(ValueError):e.execution_revision(old,root,historical=True)

if __name__=='__main__':unittest.main()
