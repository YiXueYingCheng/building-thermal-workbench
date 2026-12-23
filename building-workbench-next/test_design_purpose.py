"""Keep original readings inspectable without counting a restricted result."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import comparison_designs as designs
from design_purpose import comparison_use
import material_scope_design as material
import material_site_confirmation as confirmation
from test_material_scope_design import record


def sample(letter='a', restricted=False):
    evidence = dict(batch_id='batch_'+letter*32, index=0, kind='execution', result_sha256=letter*64)
    case = dict(status='passed', mode='controlled', period=[7,19,7,21], days=3, step_minutes=2,
                weather_sha256='weather', loads=dict(heating_kWh=0, cooling_kWh=10, total_kWh=10),
                evidence=evidence)
    if restricted:
        review = dict(decision='accepted_with_notes', scope='仅看室温', warnings=['测试警告'],
                      evidence_sha256='c'*64, original_result_sha256='d'*64,
                      evidence='private/example.json', original_result='private/result.json')
        evidence['scientific_review'] = review
        case['scientific_review'] = dict(review, id='review_'+'e'*32)
    return case


class DesignPurpose(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        designs.ensure(self.db)
        self.record = record()
        self.pin = dict(id='r',revision=1)
        self.store = SimpleNamespace(
            connect=lambda:self.db, root=Path('.'), study_record=lambda ref:self.record,
            get=lambda **kw:self.record, catalog={'sites':{s:dict(name=s,eligible=True,
            weather=dict(sha256='weather')) for s in ('s','t')}})
        self.design = dict(id='design', name='example', revision=1, axes=[{},{}], base=self.pin,
                           cells=[self.pin], material_scope=dict(other_material='original'))
        self.db.execute('INSERT INTO comparison_designs VALUES(?,?,?)',
                        ('design', 1, json.dumps(self.design)))

    def read(self, sources, expected=None):
        options = [dict(id=k, modes=['controlled']) for k in sources]
        def read(_record, _options, name, *_):
            return dict(cases=sources[name]), ''
        with patch.object(material.results,'choices',return_value=options),patch.object(material,'source',side_effect=read):
            return material.observations(self.store,self.record,None,expected or {})

    def test_plain_case_and_scope_text_are_not_equivalent(self):
        self.assertIsNone(comparison_use(self.store.root,sample()))
        c = sample(restricted=True)
        c['evidence']['scientific_review']['scope'] = '整栋全年显热均可采用'
        self.assertFalse(comparison_use(self.store.root,c)['eligible'])
        self.assertFalse(comparison_use(self.store.root,dict(c,mode='natural'))['eligible'])
        for field in ('pending_warnings','reviewed_warnings','acceptance_scope'):
            self.assertFalse(comparison_use(self.store.root,dict(sample(),**{field:'test'}))['eligible'])

    def test_undecorated_alias_cannot_cancel_a_restriction(self):
        held, alias = sample(restricted=True), sample()
        options = {held['evidence']['batch_id']:dict(s=held),'alias':dict(s=alias)}
        for choices in (options, dict(reversed(list(options.items())))):
            usable, notes = self.read(choices)
            self.assertEqual(usable, [])
            self.assertEqual(len(notes['restricted']['s']),1)
        # An independent result with equal values retains its own status.
        usable, notes = self.read(dict(options, independent=dict(s=sample('b'))))
        self.assertEqual([item['identity'] for item in usable], ['b'*64])
        self.assertEqual(len(notes['restricted']['s']),1)

    def test_limit_is_local_and_preserves_exact_source(self):
        self.record['factors']['scope']['site_ids'].append('t')
        a = sample(restricted=True)
        options = {a['evidence']['batch_id']:dict(s=a,t=sample('b'))}
        checked, notes = self.read(options)
        self.assertEqual([o['site'] for o in checked], ['t'])
        item, = notes['restricted']['s']
        self.assertNotIn('loads',item)
        self.assertNotIn('private',json.dumps(item))
        self.assertEqual(item['purpose']['warnings'],['测试警告'])
        self.assertEqual(item['purpose']['scope'],'仅看室温')
        self.assertEqual(item['detail']['sha256'],'a'*64)
        self.assertEqual(item['detail']['pin'],self.pin)
        old = designs._pinned_sources(dict(observations=checked,evidence_issues=notes))
        options['batch_'+'f'*32] = dict(s=sample('f'))
        pinned, issues = self.read(options,old)
        self.assertEqual(checked,pinned)
        self.assertEqual(issues,notes)
        self.assertEqual({o['site'] for o in self.read(options)[0]}, {'t','s'})

    def test_only_annual_sensible_verified_with_this_receipt(self):
        c = dict(sample(restricted=True),period=[1,1,12,31],days=365,
                 acceptance_scope='annual_sensible_loads_only')
        annual = dict(kind='annual',state='verified',id=c['scientific_review']['id'],evidence_sha256='c'*64)
        with patch('result_purpose.inspect') as inspect:
            for change in [dict(kind='calendar'),dict(kind='scoped'),dict(state='outdated'),
                           dict(id='other'),dict(evidence_sha256='e'*64)]:
                inspect.return_value = {'records':[dict(annual,**change)]}
                self.assertFalse(comparison_use(self.store.root,c)['eligible'])
            inspect.return_value = {'records':[dict(annual,kind='calendar'),annual]}
            self.assertTrue(comparison_use(self.store.root,c)['eligible'])
            self.assertFalse(comparison_use(self.store.root,dict(c,days=364))['eligible'])
            self.assertFalse(comparison_use(self.store.root,dict(c,period=[1,1,1,31]))['eligible'])
            self.assertFalse(comparison_use(self.store.root,dict(c,mode='natural'))['eligible'])
            inspect.side_effect = ValueError('changed')
            self.assertFalse(comparison_use(self.store.root,c)['eligible'])

    def test_no_estimate_or_budget_on_purpose_hold(self):
        a = sample(restricted=True)
        ready, notes = self.read({a['evidence']['batch_id']:dict(s=a)})
        cell = dict(pin=self.pin,input='a',walls=['w'],evidence_issues=notes,observations=ready)
        r = dict(base=self.pin,token='token',axes=[dict(values=['A']),dict(values=['B'])],step=2,cells=[cell])
        with patch.object(material,'preview',return_value=r),patch.object(confirmation,'registered',return_value={('r',1):[{}]}),patch.object(confirmation,'queue_receipts',return_value={}):
            result = confirmation.read(self.store,'design',1,'s')
            self.assertEqual(result['ready'],0)
            self.assertEqual(result['items'][0]['status'],'用途待核对')
            self.assertNotIn('result',result['items'][0])
            with patch('input_pipeline.build_bundle') as build:
                with self.assertRaisesRegex(ValueError,'没有已绑定版本|用途'):
                    material.prepare_site_budgets(self.store,dict(token='token',site_id='s',id='design',revision=1))
                build.assert_not_called()

    def test_design_coverage_does_not_leak_through_archived_alias(self):
        # Regular designs also inspect imported pair archives. Material designs use
        # their bound preview instead (covered in test_material_source_choice).
        ordinary = dict(self.design)
        del ordinary['material_scope']
        self.db.execute('UPDATE comparison_designs SET payload=? WHERE id=?',
                        (json.dumps(ordinary), ordinary['id']))
        case = sample(restricted=True)
        alias = deepcopy(case)
        del alias['scientific_review']
        del alias['evidence']['scientific_review']
        import pair_archives
        archive = dict(id='export',cases={pair_archives.record_key(self.record):dict(s=alias)})
        option = dict(id=case['evidence']['batch_id'],modes=['controlled'])
        with patch('comparison_results.choice_index',return_value={}),patch('comparison_results.choices',return_value=[option]),patch('pair_archives.for_members',return_value=[archive]),patch('pair_evidence.source',return_value=(dict(cases={'s':case}),'')):
            result = designs.coverage(SimpleNamespace(store=self.store),dict(id='design',revision=1,selected=[0],compare_edges=True))
        self.assertEqual(result['missing_cases'],0)
        self.assertEqual(result['counts'],{'用途待核对':1})
        row = result['items'][0]['sites'][0]
        self.assertNotIn('loads',row)
        self.assertEqual(row['restricted'][0]['purpose']['scope'],'仅看室温')
        self.assertEqual(result['edges'],[])
