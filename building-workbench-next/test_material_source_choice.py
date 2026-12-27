"""Exercise preview -> save -> read -> site confirmation with synthetic results only."""
import copy
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import comparison_designs as designs
import material_scope_design as scope
import material_site_confirmation as confirmation
from batch_results import build as batch_view, tables
from comparison_results import choice_index, execution
from foundation import canonical, digest
from test_material_scope_design import record
from test_site_recalculation import fixture


def case(batch, value=3, *, status='passed', sha=None, **changes):
    row = dict(mode='controlled', period=[7,19,7,21], step_minutes=2, status=status,
               weather_sha256='weather', loads=dict(heating_kWh=1,cooling_kWh=value,total_kWh=1+value),
               evidence=dict(kind='execution',batch_id=batch,index=0,result_sha256=sha or digest(batch)))
    row.update(changes)
    return row


def pick(batch, cell=0, site='s', **changes):
    return dict(dict(source=batch,identity=digest(batch),cell=cell,site=site),**changes)


class MaterialSourceChoice(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        designs.ensure(self.db)
        self.db.execute('CREATE TABLE versions (id,revision,created,payload)')
        self.base = record()
        self.base.update(name='测试材料', revision='source_1')
        self.base['provenance']['adapter'] = 'global_frozen_v011'
        m = self.base['factors']['materials']
        m['applications'][0].update(id='layer',placement_basis='legacy_outer_equivalent_model')
        ref = dict(kind='material',name='测试材料',revision=1,created='test',
                   id='component_'+'a'*32,content=m['definitions'][0])
        ref['sha256'] = digest(ref)
        m['definition_reference'] = ref
        self.walls = [['a','b'],['a']]
        self.inside = dict(scope.target(self.base,ref,['a'],['a','b']),id='inside',name='仅空调房')
        self.bare = dict(scope.target(self.base,None,[],[]),id='bare',name='原墙',revision=1)
        records = {r['id']:r for r in (self.base,self.inside,self.bare)}
        self.store = SimpleNamespace(root=Path(tmp.name), connect=lambda:self.db,
            study_record=lambda p:records[p['id']], catalog=dict(records=records,
                sites={sid:dict(name=sid,weather={'sha256':'weather'},eligible=True) for sid in ('s','t')}))
        self.params = dict(id='design_'+'f'*32,name='合成对照',expected_revision=0,base=scope.pin(self.base),
                           other_material='original')
        self.batches = {'r':{'ok':{'s':case('ok')}, 'old':{'s':case('old',status='failed')}},
                        'inside':{'seven':{'s':case('seven')}},
                        'bare':{'bare1':{'s':case('bare1')},'bare2':{'s':case('bare2')}}}

        self.reruns = {}
        def index(*args):
            return {},{(r['id'],r['revision'],digest(r)):
                      [dict(id=b,name='测试 '+b,modes=['controlled'],rerun_source=self.reruns.get(b))
                       for b in self.batches[r['id']]]
                      for r in records.values()}

        def read(r, key, mode, root):
            data = self.batches[r['id']][key]
            if isinstance(data,Exception):
                raise data
            return dict(cases=copy.deepcopy(data))

        for mock in (patch.object(scope,'inventory',return_value=self.walls),
                     patch.object(scope.results,'choice_index',side_effect=index),
                     patch.object(scope.results,'execution',side_effect=read)):
            mock.start()
            self.addCleanup(mock.stop)

    def preview(self, choices=()):
        return scope.handle(self.store,dict(self.params,action='preview-material-scope',source_choices=list(choices)))

    def save(self, choices=(), report=None):
        report = report or self.preview(choices)
        design = scope.handle(self.store,dict(self.params,action='confirm-material-scope',
                                               source_choices=list(choices),token=report['token']))
        self.params['expected_revision'] = design['revision']
        return design

    def reopen(self, revision=None):
        return scope.handle(self.store,dict(action='read-material-scope',id=self.params['id'],
                                            revision=revision or self.params['expected_revision']))

    def site(self, site='s', **extra):
        return confirmation.read(self.store,self.params['id'],self.params['expected_revision'],site,**extra)

    def no_budget(self, site='s'):
        report = self.reopen()
        with patch('input_pipeline.build_bundle') as build:
            with self.assertRaisesRegex(ValueError,'没有已绑定版本'):
                scope.prepare_site_budgets(self.store,dict(id=self.params['id'],revision=self.params['expected_revision'],
                                                         token=report['token'],site_id=site))
            build.assert_not_called()

    def coverage(self, selected=(0,1,2,3), **fields):
        req = dict(id=self.params['id'], revision=self.params['expected_revision'], selected=list(selected))
        return designs.coverage(SimpleNamespace(store=self.store), dict(req, **fields))

    def test_inspection_never_replaces_a_pin_or_counts_a_lost_source_as_missing(self):
        self.save()
        self.assertEqual(self.coverage([0])['counts'], {'来源待核对':1})
        self.batches['r']['other'] = {'s':case('other',value=8)}
        self.save([pick('other'), pick('bare1',2)])
        with patch('pair_archives.for_members', side_effect=AssertionError('no unbound archive')):
            report = self.coverage()
        self.assertEqual(report['counts'], {'已有核验结果':4})
        hits = [item['sites'][0] for item in report['items']]
        self.assertEqual([hit['source'] for hit in hits], ['other','seven','bare1','bare1'])
        self.assertEqual(hits[0]['loads']['total_kWh'], 9)
        self.assertEqual(hits[0]['identity'], digest('other'))
        self.assertEqual(self.site()['items'][0]['result']['source'], hits[0]['source'])
        for visible in ({'ok':self.batches['r']['ok']}, {}):
            self.batches['r'] = visible
            report = self.coverage([0])
            self.assertEqual(report['missing_cases'], 0)
            self.assertEqual(report['counts'], {'来源待核对':1})
            self.assertNotIn('loads',report['items'][0]['sites'][0])
            self.assertNotIn('result',self.site()['items'][0])
            self.no_budget()

    def test_misindexed_job_only_blocks_its_frozen_case(self):
        root = self.store.root
        q, record, catalog, batch, _ = fixture(root, 3, step=2, frozen_record=self.base)
        original = execution(record, batch, 'controlled', root)['cases']
        for sid, site in catalog['sites'].items():
            site['weather'] = dict(sha256=original[sid]['weather_sha256'])
        self.store.catalog = catalog
        self.params['base'] = scope.pin(record)
        # Restore the two production readers for this synthetic SQLite batch.
        with patch.object(scope.results, 'choice_index', choice_index), patch.object(scope.results, 'execution', execution):
            self.save()
            initial = self.coverage([0])['items'][0]['sites']
            self.assertEqual(initial[0]['status'], '已有核验结果')
            with q.db() as db:
                db.execute('UPDATE jobs SET idx=3 WHERE batch=? AND idx=0', (batch,))
                before = [tuple(j) for j in db.execute('SELECT * FROM jobs ORDER BY idx')]
            with self.subTest(action='read-material-scope'):
                cell = self.reopen()['cells'][0]
                entry, = cell['source_candidates']['s0']
                self.assertEqual((entry['source'], entry['index']), (batch, 0))
                self.assertIn('任务登记', entry['reason'])
                self.assertFalse(entry['eligible'] or entry['selected'])
                self.assertNotIn('loads', entry)
                self.assertEqual([o['site'] for o in cell['observations']], ['s1'])
            with self.subTest(action='inspect-design'):
                report = self.coverage([0])
                sites = report['items'][0]['sites']
                self.assertEqual(sites[0]['status'], '来源待核对')
                self.assertIn('任务登记', sites[0]['reason'])
                self.assertNotIn('loads', sites[0])
                self.assertEqual(sites[1:], initial[1:])
                self.assertEqual(report['missing_cases'], 0)
            with self.subTest(action='batch-results'):
                result = batch_view(batch, catalog, root)
                lost, valid, failed = result['results']
                self.assertFalse(lost['accepted'])
                self.assertIn('任务登记', lost['error'])
                self.assertNotIn('available_steps', lost)
                self.assertTrue(valid['accepted'])
                self.assertEqual(failed['error'], '隔离测试原失败记录')
                self.assertEqual(result['classes'][0]['valid_sites'], 1)
                exported, _ = tables(result)
                self.assertIsNone(exported['sites'][0]['total_kWh'])
                self.assertIn('任务登记', exported['sites'][0]['excluded_reason'])
            with q.db() as db:
                self.assertEqual([tuple(j) for j in db.execute('SELECT * FROM jobs ORDER BY idx')], before)
                db.execute('UPDATE jobs SET idx=0 WHERE batch=? AND idx=3', (batch,))
            self.assertEqual(self.coverage([0])['items'][0]['sites'], initial)

    def test_inspection_has_one_missing_original_wall_and_preserves_holds(self):
        self.batches['bare'].clear()
        self.save([pick('ok')])
        self.batches['r']['ok']['s']['pending_warnings'] = ['仅核对室温']
        report = self.coverage([2,3,0,0])
        self.assertEqual(report['missing_cases'], 1)
        self.assertEqual(report['counts'], {'已有方案，缺结果':2, '用途待核对':1})
        cell = report['items'][-1]['sites'][0]
        self.assertEqual(cell['restricted'][0]['source'], 'ok')
        self.assertNotIn('loads',canonical(cell))
        self.assertEqual(self.site()['items'][0]['status'], '用途待核对')

    def test_inspection_checks_coverage_on_the_selected_pair_only(self):
        for r in self.store.catalog['records'].values():
            r['factors']['scope']['aggregation'] = {}
        self.batches['r']['other'] = {'s':case('other',value=8,monthly=[{'month':6}])}
        for where, name in [('r','ok'), ('inside','seven')]:
            self.batches[where][name]['s']['monthly'] = [{'month':7}]
        self.save([pick('other'),pick('bare1',2)])
        result = self.coverage([0,1], compare_edges=True)
        self.assertEqual(result['edges'][0]['sites'],{'s':'双方月度覆盖不一致'})
        self.assertEqual(result['items'][0]['sites'][0]['loads']['total_kWh'],9)
        self.assertNotIn('monthly',canonical(result))
        self.batches['r'].pop('other')
        self.assertEqual(self.coverage([0,1],compare_edges=True)['edges'][0]['sites'],{})

    def test_failed_history_is_visible_before_and_after_explicit_choice(self):
        self.batches['r']['old']['s']['evidence'].update(index=8,result_sha256=None,result_path='private/sql')
        report = self.preview()
        left, right, bare, shared = report['cells']
        self.assertEqual(left['status'],'来源待核对')
        self.assertEqual(left['observations'],[])
        good, old = left['source_candidates']['s']
        self.assertTrue(good['eligible'])
        self.assertFalse(good['selected'])
        self.assertEqual(old['status'],'failed')
        self.assertEqual(old['index'],8)
        self.assertNotIn('private',canonical(old))
        self.assertFalse(old['eligible'])
        self.assertIn('失败',old['reason'])
        self.assertNotIn('loads',old)
        self.assertEqual(right['observations'][0]['source'],'seven')
        self.assertEqual(shared['shared'],2)
        self.assertEqual(bare['observations'],[])
        d1 = self.save(report=report)
        self.assertEqual(d1['material_scope']['sources'][0],{})
        self.no_budget()
        pending = self.site()['items'][0]
        self.assertNotIn('result',pending)
        self.assertIn('选择',pending['reason'])
        self.assertEqual(pending['source_candidates'],left['source_candidates']['s'])
        d2 = self.save([pick('ok'),pick('bare2',2)])
        self.assertEqual(d2['revision'],2)
        self.assertEqual(d2['material_scope']['sources'][2],d2['material_scope']['sources'][3])
        self.assertEqual(self.reopen(1)['cells'][0]['observations'],[])
        active = self.reopen()
        self.assertEqual([c['observations'][0]['source'] for c in active['cells']],['ok','seven','bare2','bare2'])
        self.assertEqual(active['cells'][0]['source_candidates']['s'][1]['status'],'failed')
        self.assertTrue(active['cells'][0]['source_candidates']['s'][0]['selected'])
        self.assertEqual(active['cells'][0]['evidence_issues']['sites'],{})
        self.assertEqual(active['cells'][0]['observations'][0]['detail']['pin'],self.params['base'])
        summary = self.site()
        self.assertEqual((summary['count'],summary['ready']),(3,0))
        self.assertEqual([r['result']['source'] for r in summary['items']], ['ok','seven','bare2'])
        self.assertEqual(summary['items'][2]['cells'],[2,3])
        self.no_budget()

    def test_equal_values_still_need_an_explicit_source_and_reopen_is_stable(self):
        self.batches['r']['old'] = {'s':case('old')}
        self.assertEqual(self.preview()['cells'][0]['observations'],[])
        self.save([pick('old')])
        self.batches['r']['third'] = {'s':case('third',8)}
        cell = self.reopen()['cells'][0]
        self.assertEqual([r['source'] for r in cell['observations']],['old'])
        self.assertEqual(len(cell['source_candidates']['s']),3)
        self.assertEqual(cell['observations'][0]['loads']['total_kWh'],4)
        with self.assertRaisesRegex(ValueError,'已绑定'):
            self.preview([pick('third')])
        self.save([pick('bare1',2)])
        self.assertEqual(self.reopen()['cells'][0]['observations'][0]['source'],'old')

    def test_proven_alias_and_verified_rerun_are_not_extra_choices(self):
        self.batches['r']['old'] = {'s':case('old',status='reused',sha=digest('ok'))}
        self.batches['r']['repeat'] = {'s':case('repeat')}
        self.reruns['repeat'] = dict(parent='ok',index=0,result_sha256=digest('ok'))
        cell = self.preview()['cells'][0]
        self.assertEqual(cell['status'],'已有核验结果')
        self.assertEqual([r['source'] for r in cell['observations']],['ok'])
        self.assertEqual([o['selected'] for o in cell['source_candidates']['s']],[True,False,False])
        self.batches['r']['fail'] = {'s':case('fail',status='failed')}
        self.assertEqual(self.preview()['cells'][0]['observations'],[])
        del self.batches['r']['fail']
        self.reruns['repeat']['index'] = 1
        self.assertEqual(self.preview()['cells'][0]['observations'],[])

    def test_same_fingerprint_with_conflicting_readings_is_not_an_alias(self):
        self.batches['r']['old'] = {'s':case('old',7,status='reused',sha=digest('ok'))}
        cell = self.preview()['cells'][0]
        self.assertEqual(cell['observations'],[])
        self.assertTrue(all(not row['eligible'] for row in cell['source_candidates']['s']))
        with self.assertRaises(ValueError):
            self.preview([pick('ok')])

    def test_choice_cannot_skip_unreadable_whole_source_or_changed_history(self):
        preview = self.preview([pick('ok')])
        self.batches['r']['old']['s']['status'] = 'review'
        with self.assertRaisesRegex(ValueError, '重新预览'):
            self.save([pick('ok')],preview)
        self.batches['r']['old'] = ValueError('来源未核验')
        self.assertTrue(self.preview()['cells'][0]['evidence_issues']['common'])
        with self.assertRaises(ValueError):
            self.preview([pick('ok')])
        self.assertEqual(designs.drafts(self.store),[])

    def test_pick_preserves_empty_cell_and_original_wall_provenance(self):
        records = self.store.catalog['records']
        later = records.pop('inside')
        self.batches['bare'].pop('bare2')
        self.batches['bare']['bare1']['s']['pending_warnings'] = ['仅核对日历']
        old = self.save()
        self.assertIsNone(old['cells'][1])
        self.assertIn('s',old['material_scope']['sources'][2])
        origin = dict(kind='existing',bound=old['cells'][2],source='测试原案')
        old['cell_origins'] = {'2':origin,'3':origin}
        old['original_wall_action'] = dict(token='wall',bound=origin['bound'])
        with self.db:
            self.db.execute('UPDATE comparison_designs SET payload=?',(canonical(old),))
        records['inside'] = later
        selected = self.save([pick('ok')])
        self.assertEqual(selected['revision'],2)
        self.assertEqual(selected['cells'],old['cells'])
        self.assertEqual(selected['cell_origins'],old['cell_origins'])
        self.assertEqual(selected['original_wall_action'],old['original_wall_action'])
        self.assertEqual(selected['material_scope']['sources'][1:],old['material_scope']['sources'][1:])
        self.assertEqual(self.site()['items'][1]['status'],'用途待核对')

    def test_no_implicit_pins_for_unrelated_new_results(self):
        self.batches['inside'].clear()
        self.save()
        self.batches['inside']['late'] = {'s':case('late')}
        saved = self.save([pick('ok')])
        self.assertEqual(saved['material_scope']['sources'][1],{})
        self.assertEqual(self.reopen()['cells'][1]['observations'][0]['source'],'late')

    def test_old_revision_and_stale_preview_cannot_replace_current_pins(self):
        self.save()
        report = self.preview([pick('ok')])
        self.save([pick('bare2',2)])
        self.params['expected_revision'] = 1
        with self.assertRaises(ValueError):
            self.save([pick('ok')],report)
        self.assertEqual(designs.drafts(self.store)[0]['revision'],2)

    def test_sites_independent_even_when_the_same_batch_fails_at_another_site(self):
        for r in self.store.catalog['records'].values():
            r['factors']['scope']['site_ids'] = ['s','t']
        self.batches['r']['ok']['t'] = case('ok',status='review')
        self.batches['r']['old']['t'] = case('old',9)
        self.save([pick('ok')])
        self.assertIn('t',self.reopen()['cells'][0]['evidence_issues']['sites'])
        self.assertEqual(self.site('s')['items'][0]['result']['source'],'ok')
        self.assertNotIn('result',self.site('t')['items'][0])
        self.save([pick('old',site='t')])
        self.assertEqual(self.site('t')['items'][0]['result']['loads']['cooling_kWh'],9)
        self.assertEqual(self.site('s')['items'][0]['result']['source'],'ok')

    def test_stale_bound_source_never_falls_back_or_becomes_a_missing_case(self):
        self.save([pick('ok'),pick('bare1',2)])
        self.batches['r']['old'] = {'s':case('old')}
        for invalid in ({},{'s':case('ok',sha=digest('changed'))},{'s':case('ok',status='failed')},
                        {'s':case('ok',weather_sha256='changed')},{'s':case('ok',step_minutes=5)},
                        {'s':case('ok',period=[1,1,12,31])},{'s':case('ok',loads={})},
                        {'s':case('ok',pending_warnings=['仅看日历'])},ValueError('原批次损坏')):
            with self.subTest(invalid=invalid):
                self.batches['r']['ok'] = invalid
                report = self.reopen()
                self.assertEqual(report['cells'][0]['observations'],[])
                self.assertNotIn('result',self.site()['items'][0])
                self.no_budget()
                with self.assertRaises(ValueError):
                    self.save([pick('old')])

    def test_recheck_at_confirmation_and_no_erasure_on_edit(self):
        report = self.preview([pick('ok')])
        self.batches['r']['ok']['s'] = case('ok',sha=digest('changed'))
        with self.assertRaises(ValueError):
            self.save([pick('ok')],report)
        self.assertEqual(designs.drafts(self.store),[])
        self.batches['r']['ok']['s'] = case('ok')
        self.save([pick('ok')])
        del self.batches['r']['ok']
        with self.assertRaisesRegex(ValueError,'原绑定'):
            self.save([pick('bare2',2)])
        self.assertEqual(designs.drafts(self.store)[0]['revision'],1)

    def test_invalid_requests_cannot_select_by_position_or_spoof_a_choice(self):
        for choices in ([pick('ok',1)], [pick('old')], [pick('ok',site='t')], [pick('ok',True)],
                        [pick('ok',identity='wrong')],[pick('bare1',2),pick('bare2',3)],
                        [pick('bare2',3)], [pick('ok'),pick('ok')], [pick('old',eligible=True)]):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                self.preview(choices)
        self.assertEqual(designs.drafts(self.store),[])

    def test_restricted_alias_cannot_be_forced_with_a_clean_label(self):
        self.batches['r']['old'] = {'s':case('old',sha=digest('ok'),reviewed_warnings=['仅看日历'])}
        rows = self.preview()['cells'][0]['source_candidates']['s']
        self.assertFalse(any(row['eligible'] or 'loads' in row for row in rows))
        with self.assertRaises(ValueError):
            self.preview([pick('ok')])

    def test_same_scope_mirrors_choice_and_mismatched_saved_pair_is_rejected(self):
        self.walls[1] = self.walls[0]
        saved = self.save([pick('ok'),pick('bare1',2)])
        self.assertEqual(self.reopen()['cells'][1]['shared'],0)
        self.assertEqual(self.site()['count'],2)
        for field in ('sources','inputs','cells','cell_origins'):
            bad = copy.deepcopy(saved)
            if field=='cell_origins':
                bad[field] = {'2':{'bound':bad['cells'][2]}}
            elif field=='cells':
                bad['cells'][3] = None
            else:
                bad['material_scope'][field][3] = bad['material_scope'][field][0]
            with self.subTest(field=field), self.assertRaises(ValueError):
                scope.preview(self.store,self.params,saved=bad)

    def test_inventory_updates_when_candidate_history_changes(self):
        self.save()
        token = self.reopen()['token']
        self.assertIsNone(self.site(inventory=True,known_token=token)['updated_report'])
        self.batches['r']['old']['s'] = case('old',status='review')
        changed = self.site(inventory=True,known_token=token)['updated_report']
        self.assertEqual(changed['cells'][0]['source_candidates']['s'][1]['status'],'review')
        self.assertEqual(changed['cells'][0]['observations'],[])
