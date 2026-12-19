import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from warmup_scope import decision_basis, summary
from warmup_trends import difference, screen


class ScopedReviewTests(unittest.TestCase):
    def test_daily_sampling_and_integration(self):
        fake = types.ModuleType('pyenergyplus.plugin')
        fake.EnergyPlusPlugin = object
        spec = importlib.util.spec_from_file_location('observer_test', Path(__file__).with_name('wb_warmup.py'))
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'pyenergyplus.plugin': fake}):
            spec.loader.exec_module(module)
        class Exchange:
            def get_object_names(self, *_): return ['ROOM']
            def get_variable_handle(self, _, variable, zone):
                return {'Zone Mean Air Temperature':1,'Zone Air System Sensible Heating Rate':2,
                        'Zone Air System Sensible Cooling Rate':3}[variable]
            def current_environment_num(self, _): return 1
            def num_time_steps_in_hour(self, _): return 2
            def hour(self, _): return (self.slot-1)//2
            def zone_time_step_number(self, _): return 1+(self.slot-1)%2
            def get_variable_value(self, _, handle):
                return {1:16 if self.slot%2 else 24,2:1000 if self.slot%2 else 0,3:500 if self.slot%2==0 else 0}[handle]
        observer=module.DailyRoomTemperatures()
        exchange=Exchange()
        with tempfile.TemporaryDirectory() as name:
            with patch.object(module,'Path',side_effect=lambda f:Path(name)/f):
                for exchange.slot in range(1,49):
                    observer.sample(exchange,None)
            row=json.loads((Path(name)/'warmup.jsonl').read_text())
            self.assertEqual(row['schema'],3)
            self.assertEqual(row['rooms']['ROOM'],[16,24,1000,500,20,12,6])

    def test_stability_does_not_require_periodicity(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            settings=dict(schema=3, environment='Annual', tolerance=.4, load_tolerance=.04)
            (folder/'launch.json').write_text(json.dumps(dict(case=dict(step_minutes=5,warmup_observer=settings))))
            n=24
            vals=[150,132,144,171,140,120,150,170]*3
            check=dict(zone='ROOM',measure='Max Heat Load',environment_kind='RunPeriod',environment='Annual',
                       days=n,value=abs(difference(vals[-2],vals[-1],True)),tolerance=.04)
            def evaluate(drift,amplitude):
                rows=[]
                for i,peak in enumerate(vals):
                    segment=max(0,(i-6)//6)
                    energy=1.+segment*drift+(amplitude*segment if i%2 else 0)
                    rows.append(dict(schema=3,env=1,day=i+1,steps=12,rooms={'ROOM':[18,24,peak,0,20,energy,0]}))
                (folder/'warmup.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows)+'{"ended":1}\n')
                trend=screen(folder,[check])
                self.assertEqual(trend['rows'][0]['kind'],'unclear')
                info=dict(warmup_trend=trend,failed_checks=[check],zones=[dict(zone='ROOM')],severe_records=1)
                w=summary(folder,folder,info,'attempt_test')
                self.assertTrue(w['complete'])
                self.assertEqual(len(w['rows']),3)
                return dict(warmup_windows=w,other_warnings=[])
            choice=dict(limits=dict(temperature=.1,energy=.3))
            stable=evaluate(0,0)
            self.assertEqual(decision_basis(stable,choice)['route'],'within_limits')
            self.assertEqual(decision_basis(evaluate(.4,0),choice)['route'],'additional_basis')
            self.assertEqual(decision_basis(evaluate(0,.4),choice)['route'],'additional_basis')
            self.assertEqual(decision_basis(dict(stable,other_warnings=['unresolved']),choice)['route'],'additional_basis')
            self.assertEqual(decision_basis(stable,{})['route'],'additional_basis')


    def test_stable_decision_binds_scope_and_tolerances(self):
        from foundation import read_json, write_json, sha
        from user_result_review import prepare_decision
        from result_review import binding
        from warmup_scope import CONTRACT, SCOPE
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); ident="review_"+"a"*32
            p=root/"verification/result-reviews"/ident
            j=dict(batch="b",idx=0,attempt="a",identity="i",status="review",result="original",result_sha256="hash")
            job=dict(batch="b",index=0,binding=binding(j),scoped_manual=True)
            raw=dict(artifacts={},loads={},monthly=[],rooms=[],checks={},site_id="s",pending_warnings=["warmup"])
            row=dict(unit="kWh",drift=.03,growth=.01)
            report=dict(contract=CONTRACT,scope=SCOPE,checks=[],warmup_windows=dict(complete=True,rows=[row]),other_warnings=[])
            write_json(p/"original-failure.json",{"status":"failed"},root)
            ref=dict(path=str(p/"original-failure.json"),sha256=sha(p/"original-failure.json"))
            snapshot=dict(report,verified_sources=[ref])
            write_json(p/"report.json",snapshot,root)
            decision=dict(reviewer="用户",acknowledged=True,limits=dict(temperature=.1,energy=.05))
            with patch("result_review.target",return_value=({},j,raw)), patch("warmup_review.source",return_value=({},j)), patch("execution_failure_view.describe",return_value={}), patch("warmup_scope.inspect",return_value=(raw,report,{})):
                prepare_decision(root,ident,snapshot,job,decision)
                saved=read_json(p/"decision.json")["user_decision"]
                self.assertEqual(saved["scope"],SCOPE)
                self.assertEqual(saved["warmup_basis"],dict(route="within_limits",limits=decision["limits"]))
                with self.assertRaisesRegex(ValueError,"采用理由"):
                    prepare_decision(root,ident,snapshot,job,dict(decision,limits=dict(temperature=.1,energy=.02)))
