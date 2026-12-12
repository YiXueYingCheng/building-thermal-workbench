"""Regression checks for strict material/scope matching and result reuse."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from material_scope_design import fingerprint, observations, target


def record():
    return dict(id='r',revision=1,provenance=dict(snapshot_id='model'),numerics=dict(step_minutes=2),
                factors=dict(building=dict(id='home'),scope=dict(period=[7,19,7,21],site_ids=['s']),
                            materials=dict(definitions=[dict(id='m',model='solid_layer_v1',states=[])],
                                           applications=[dict(material_id='m',target_ids=['a','b'])]),
                            condition=dict(reference_runs=[], operation=dict(mode='controlled'),controls=[
                                dict(application_id='layer',channel='thermal',mode='fixed',state_id='R',target_ids=['a','b'])])))


class MaterialScopeTests(unittest.TestCase):
    def test_conflicting_sources_only_block_their_own_site(self):
        r=record()
        r['factors']['scope']['site_ids']=['a','b']
        store=SimpleNamespace(catalog={'sites':{sid:{'name':sid,'weather':{'sha256':'w'}} for sid in ('a','b')}},root=Path('.'))
        case=dict(status='passed',mode='controlled',period=[7,19,7,21],step_minutes=2,
                  weather_sha256='w',loads=dict(heating_kWh=1,cooling_kWh=2,total_kWh=3))
        options=[dict(id=k,modes=['controlled']) for k in ('one','two','bad')]
        def read(_r,_options,chosen,*_):
            if chosen=='bad':return dict(cases={}), '整批来源无法读取'
            return dict(cases={'a':dict(case,identity=chosen)}),''
        with patch('material_scope_design.results.choices',return_value=options),patch('material_scope_design.source',side_effect=read):
            ready,issues=observations(store,r,None,{})
        self.assertEqual(ready,[])
        self.assertIn('同一地点有多份不同结果，须先核对来源',issues['sites']['a'])
        self.assertNotIn('b',issues['sites'])
        self.assertEqual(issues['common'],['整批来源无法读取'])

    def test_only_target_order_is_irrelevant(self):
        r=record();other=copy.deepcopy(r);other['factors']['materials']['applications'][0]['target_ids'].reverse()
        self.assertEqual(fingerprint(r),fingerprint(other))
        other['factors']['condition']['controls'][0]['state_id']='C'
        self.assertNotEqual(fingerprint(r),fingerprint(other))
        other=copy.deepcopy(r);other['numerics']['step_minutes']=5
        self.assertNotEqual(fingerprint(r),fingerprint(other))
        self.assertEqual(fingerprint(r,omit_step=True),fingerprint(other,omit_step=True))

    def test_independent_run_needs_exact_parent_evidence_and_agreeing_loads(self):
        r=record()
        store=SimpleNamespace(catalog={'sites':{'s':{'name':'地点','weather':{'sha256':'w'}}}},root=Path('.'))
        parent=dict(id='original',modes=['controlled'])
        rerun=dict(id='repeat',modes=['controlled'],rerun_source=dict(parent='original',index=0,result_sha256='original-sha'))
        for index,load,pinned,expected in [(0,3,{},'original'),(1,3,{},None),(0,4,{},None),
                (0,3,{'s':dict(source='repeat',identity='repeat-sha')},'repeat')]:
            rerun['rerun_source']['index']=index
            def read(_r,_options,chosen,*_):
                cooling=3 if chosen=='original' else load
                case=dict(status='passed',mode='controlled',period=[7,19,7,21],step_minutes=2,weather_sha256='w',
                          loads=dict(heating_kWh=0,cooling_kWh=cooling,total_kWh=cooling),
                          evidence=dict(batch_id=chosen,index=0,result_sha256=chosen+'-sha'))
                return dict(cases={'s':case}),''
            with self.subTest(index=index,load=load,pinned=pinned),patch('material_scope_design.results.choices',return_value=[rerun,parent]),patch('material_scope_design.source',side_effect=read):
                ready,issues=observations(store,r,None,pinned)
                self.assertEqual([o['source'] for o in ready],[expected] if expected else [])
                self.assertEqual(bool(issues['sites']),expected is None)

    def test_original_wall_is_independent_of_coverage(self):
        r=record()
        self.assertEqual(target(r,None,['a'],['a','b']),target(r,None,['a','b'],['a','b']))
        self.assertTrue(r['factors']['materials']['applications'])

    def test_accepted_result_needs_matching_weather_outputs_and_step(self):
        r=record()
        store=SimpleNamespace(catalog={'sites':{'s':{'name':'地点','weather':{'sha256':'weather'}}}},root=Path('.'))
        case=dict(status='passed',mode='controlled',period=[7,19,7,21],step_minutes=2,
                  weather_sha256='weather',loads=dict(heating_kWh=0,cooling_kWh=3,total_kWh=3),identity='a')
        options=[dict(id='batch_a',modes=['controlled'])]
        with patch('material_scope_design.results.choices', return_value=options):
            for changes,expected,n in [({}, {},1),({'weather_sha256':'other'},{},0),({'loads':{}},{},0),
                                       ({'step_minutes':5},{},0),({'status':'review'},{},0),
                                       ({},{'s':dict(source='batch_b',identity='a')},0),
                                       ({},{'s':dict(source='batch_a',identity='old')},0)]:
                with self.subTest(changes=changes,expected=expected),patch('material_scope_design.source',
                        return_value=(dict(cases={'s':dict(case,**changes)}),'')):
                    ready,_=observations(store,r,None,expected)
                    self.assertEqual(len(ready),n)


if __name__=='__main__':
    unittest.main()
