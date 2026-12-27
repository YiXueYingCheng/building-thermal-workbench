"""Scope, attribution and confirmation boundaries; no simulator required."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import sqlite3

import probe_planning as planning
import probe_costs as costs
import json
import research_flow as flow
from output_reuse import _compatible_codes
from foundation import ROOT,read_json


REF = dict(batch='batch_'+'b'*32,index=0,sha256='a'*64)
CASE = dict(batch=REF['batch'],index='0',sha=REF['sha256'])


class ResearchFlow(TestCase):
    def test_read_only_missing_queue(self):
        with TemporaryDirectory() as d:
            result=flow.resolve(Path(d),None,{'city':'长沙'})
            self.assertEqual(result['status'],'unavailable')
            self.assertEqual(list(Path(d).iterdir()),[])

    def test_disallowed_fields(self):
        for bad in [dict(batch=CASE['batch']),dict(index='0'),dict(force='1'),dict(days='32'),
                    dict(frequency='Detailed'),dict(focus='operative'),dict(season='winter'),
                    dict(city=['长沙','长沙']),dict(city=''),dict(start='07-22',end='07-20'),
                    dict(start='07-19',end='07-20',days='3'),dict(start='07-19')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                flow.filters({'city':'长沙',**bad})

    def test_explicit_interval_is_not_a_guess(self):
        self.assertEqual(flow.filters(dict(city='示例',minutes='5'))['frequency'],'Timestep')
        self.assertEqual(flow.filters(dict(city='示例',minutes='60'))['frequency'],'Hourly')
        for bad in (dict(minutes='5',frequency='Hourly'), dict(minutes='0'), dict(minutes='60', frequency='Timestep'),
                    dict(minutes='1.5'),dict(minutes='61'),dict(brief='0'),dict(minutes=['5','5'])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                flow.filters(dict(city='示例',**bad))
        row=dict(status='passed',parent=None,step_minutes=2,period=[7,19,7,21],
                 purpose=dict(state='automatic'),**dict(CASE,index=0))
        with patch.object(flow,'find_sources',return_value=[row]),patch.object(flow,'handle') as handle:
            result=flow.resolve(None,None,dict(city='示例',minutes='5'))
            self.assertEqual((result['status'],result['reason'],result['new_cases']), ('unavailable','frequency_mismatch',None))
            self.assertNotIn('answer',result)
            self.assertNotIn('link',result['original'])
            handle.assert_not_called()

    def test_dates_and_pin(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            path=root/'data/execution'
            path.mkdir(parents=True)
            with sqlite3.connect(path/'queue.sqlite') as db:
                db.execute('create table jobs(batch,idx,updated,status,result_sha256)')
                db.execute('create table batches(id,plan)')
                for n in (-1,0,1):
                    db.execute('insert into jobs values(?,?,1,"passed",?)',(REF['batch'],n,REF['sha256']))
                db.execute('insert into batches values(?,?)',(REF['batch'],'{"cases":[{"city":"长沙","period":[7,19,7,21]}]}'))
            db.close()
            lookup=lambda **kw:flow.find_sources(root,flow.filters({'city':'长沙',**kw}))
            self.assertEqual([v['index'] for v in lookup(season='summer',days='3')],[0])
            self.assertEqual(len(lookup(**CASE,season='summer',days='3')),1)
            self.assertFalse(lookup(start='07-18',end='07-20'))
            self.assertFalse(lookup(city='北京'))
            with self.assertRaises(ValueError):
                lookup(**dict(CASE,sha='c'*64))

    def test_unrelated_sources_must_choose(self):
        def row(n,parent=None):
            return dict(batch='batch_'+n*32,index=0,sha=REF['sha256'],status='passed',parent=parent)
        with patch.object(flow,'find_sources',return_value=[row('a'),row('b'),row('c',REF)]),patch.object(flow,'handle') as read:
            self.assertEqual(flow.resolve(None,None,dict(city='长沙'))['status'],'choose')
            read.assert_not_called()

    def test_pinned_supplements_require_the_exact_parent_reference(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            path=root/'data/execution'
            path.mkdir(parents=True)
            db=sqlite3.connect(path/'queue.sqlite')
            try:
                db.execute('create table jobs(batch,idx,updated,status,result_sha256)')
                db.execute('create table batches(id,plan)')
                for n,parent in enumerate((REF,dict(REF,index=1),dict(REF,sha256='c'*64),
                                           dict(REF,batch='batch_'+'d'*32))):
                    batch='batch_'+str(n)*32
                    plan=dict(cases=[dict(city='长沙',period=[7,19,7,21])],probe_derivation=dict(source=parent))
                    db.execute('insert into jobs values(?,0,1,"passed",?)',(batch,'e'*64))
                    db.execute('insert into batches values(?,?)',(batch,json.dumps(plan)))
                db.commit()
            finally:
                db.close()
            rows=flow.find_sources(root,{},parent=REF)
            self.assertEqual([r['parent'] for r in rows],[REF])
            self.assertEqual(rows[0]['purpose']['state'],'unverified')

    def test_human_review_not_promoted(self):
        with patch.object(flow,'find_sources',return_value=[dict(status='review',sha=CASE['sha'])]),patch.object(flow,'handle') as read:
            self.assertEqual(flow.resolve(None,None,dict(city='长沙'))['status'],'unavailable')
            read.assert_not_called()

    def test_exact_executor_transition(self):
        edge=read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')['probe_outputs_update']
        old={'code_hashes':edge['from']}
        new={'code_hashes':edge['to'],'probe_derivation':dict(source=REF)}
        self.assertTrue(_compatible_codes(old,new,REF))
        self.assertFalse(_compatible_codes(old,new))
        self.assertFalse(_compatible_codes(old,new,dict(REF,index=1)))
        self.assertFalse(_compatible_codes(new,old,REF))
        self.assertFalse(_compatible_codes(old,dict(new,code_hashes=dict(edge['to'],other='b'*64)),REF))


class CostEvidence(TestCase):
    def test_invalid_midpoint_not_displayed_as_measured(self):
        model={'test':'base'}
        detail={'test':'selected'}
        base=dict(rows=2144,model_digest=costs.digest(model),basis='same')
        selected=dict(rows=3872,basis='same',sql_bytes=1208320,run_bytes=1974905,
                      elapsed_seconds=2.12,peak_gib=.32,model_digest=costs.digest(detail))
        with TemporaryDirectory() as d, patch.object(costs,'forecast',side_effect=lambda *args,**kw:dict(within_sample=True,run_bytes=2000000)):
            path=Path(d)/'data/observation-samples'/(costs.digest(model)+'.json')
            path.parent.mkdir(parents=True)
            def price(**changes):
                path.write_text(json.dumps(dict(original=base,envelope={},selected=dict(selected,**changes))),encoding='utf8')
                return costs.preview(Path(d),model,{}, {},1728,detail)
            data=price()
            self.assertEqual(data['method'],'measured')
            self.assertEqual(data['measured']['run_bytes'],1974905)
            self.assertEqual(data['run_bytes'],1974905)
            self.assertEqual(data['elapsed_seconds'],2.12)
            for bad in [dict(run_bytes=1),dict(sql_bytes=0),dict(peak_gib=-1),
                        dict(elapsed_seconds=-10),dict(peak_run_bytes=11),dict(basis='different')]:
                with self.subTest(bad=bad):
                    estimate=price(**bad)
                    self.assertNotIn('measured',estimate)
                    self.assertEqual(estimate['method'],'interpolated')
                    self.assertEqual(estimate['run_bytes'],2000000)


class ProbeIntent(TestCase):
    def test_normal_form(self):
        point=dict(wall='s_1',zone='room',fields=['outside','air'])
        ref,tier,items=planning.request(dict(source=REF,tier='selected',points=[point]))
        self.assertEqual(items,[dict(wall='S_1',zone='ROOM',fields=['air','outside'])])
        self.assertEqual(planning.request(dict(source=REF,tier='variables')),(REF,'variables',None))
        for change in [dict(source=dict(REF,index=True)),dict(confirmed=True,cost=0),dict(tier='full'),
                       dict(tier='variables',points=[point]),dict(tier='variables',rdd='custom'),
                       dict(points=[point,point],tier='selected'),dict(points=[dict(point,fields=['air','air'])],tier='selected')]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                planning.request(dict(dict(source=REF,tier='envelope'),**change))

    def test_no_implicit_prepare(self):
        with patch.object(planning,'preview') as read:
            for value in [None,1,False,'true']:
                with self.assertRaises(ValueError):
                    planning.resolve(ROOT,None,dict(source=REF,tier='envelope',confirmed=value),prepare=True)
            read.assert_not_called()

    def test_stale_intent(self):
        with patch.object(planning,'preview',return_value={'view_token':'v'}), \
            patch.object(planning,'registered_input',return_value=(None,dict(physical_digest='h',model_sha256='h',
                    step_minutes=5,period=[7,19,7,21],mode='controlled',city='长沙'),dict(name='测试',revision=1),{},None,None,'v')), \
            patch.object(planning,'frozen_model',return_value={}), \
            patch.object(planning,'outputs',return_value=dict(model={},requirements=[],estimate={})), \
            patch.object(planning,'_publish') as publish:
            with self.assertRaisesRegex(ValueError,'重新核对'):
                planning.resolve(ROOT,None,dict(source=REF,tier='envelope',confirmed=True,intent='stale'),prepare=True)
            publish.assert_not_called()

