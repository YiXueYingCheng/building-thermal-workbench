"""Read-only comparison tests. No server, real identifiers or private files."""
import contextlib
import io
import json
import unittest
from copy import deepcopy
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import ask_results as tool
from test_ask_results import BATCH, OTHER, PAIR, Fake

ACTUAL = 'batch_'+'d'*32
QUESTION = '海岛 1 月哪个方案制冷需求更低，少多少？'


class MonthApi(Fake):
    def __init__(self):
        super().__init__()
        self.rec.update(period=[1, 1, 12, 31], site_names=['海岛'])
        self.right.update(period=[1, 1, 1, 31], site_names=['海岛'])
        self.paired.update(city='海岛', status='excluded', pairing_basis='未配对', reason='计算时段不同')
        self.row = dict(month=1, site_id='x', city='海岛', reason=None, left_step_minutes=1, right_step_minutes=1)
        self.month = dict(month=1, days=31, sites=[self.row])
        self.compared.update(metric='total', blocked=['计算时段不同'], period=self.rec['period'],
                             common_months=dict(months=[self.month], left_period=self.rec['period'],
                                                right_period=self.right['period']))
        self.inventory, self.daily = {}, {}
        for k, batch, load in [('left', ACTUAL, 10), ('right', OTHER, 8)]:
            ev = self.paired[k+'_evidence']
            ev.update(batch_id=batch, attempt='attempt_'+batch[-32:], identity=batch[-1]*64)
            self.paired[k+'_step_minutes'] = 1
            inv = dict(batch=batch, index=0, period=self.pair['sides'][k]['period'], city='海岛',
                       registered_status='passed', step_minutes=1, view_token='t', summary_sha256=ev['result_sha256'],
                       sql_sha256='a'*64, identity=ev['identity'], coverage=[dict(signal='显热需求', frequency='Daily')])
            self.inventory[batch] = inv
            sums = dict(heating_kWh=0, cooling_kWh=load*31, total_kWh=load*31)
            self.row.update({k+'_'+field: value for field, value in sums.items()})
            self.daily[batch] = dict(inv, scope='building', start='01-01', end='01-31', units='kWh',
                                     frequency='Daily', aggregation='Sum', sums=sums,
                                     daily_source=dict(kind='native', label='原生逐日记录'),
                                     rows=[dict(date=f'01-{i:02}', heating_kWh=0, cooling_kWh=load,
                                                total_kWh=load) for i in range(1, 32)])
        self.paired['left_evidence']['original_failure'] = dict(
            batch_id=BATCH, index=7, status='failed', step_minutes=5, adopted='confirmed')
        self.row.update(heating_saved_kWh=0, cooling_saved_kWh=62, total_saved_kWh=62)

    def read(self, path, query=None, body=None):
        if path.startswith('/api/result-timeline/'):
            self.calls.append(path)
            assert body is None and query['index'] == 0
            if path.endswith('/inventory'):
                return self.inventory[query['batch']]
            assert path.endswith('/daily') and query['scope'] == 'building'
            assert query['start'] == '01-01' and query['end'] == '01-31'
            return self.daily[query['batch']]
        if body is not None:
            assert path == '/api/comparison-results'
            assert body == dict(id=PAIR, mode='controlled', left_source=BATCH, right_source=OTHER)
        return super().read(path, query, body)


class AskMonth(unittest.TestCase):
    def setUp(self):
        self.api = MonthApi()

    def cli(self, question=QUESTION, *flags, code=0):
        with patch.object(tool, 'Local', return_value=self.api), contextlib.redirect_stdout(io.StringIO()) as out:
            actual = tool.main([question, '--port', '8765', '--json', *flags])
        answer = json.loads(out.getvalue())
        self.assertEqual(actual, code, answer['message'])
        if code:
            self.assertNotIn('loads', answer)
            self.assertNotIn('daily_cooling_kWh', answer)
        return answer

    def test_explicit_month_keeps_failed_parent_and_uses_adopted_attempt(self):
        answer = self.cli(QUESTION, '--day', '17')
        self.assertEqual(answer['lower'], 'right')
        self.assertEqual(answer['selected_day'], dict(date='01-17', reference=10, study=8, difference=2))
        self.assertEqual(len(answer['daily_cooling_kWh']), 31)
        self.assertEqual(answer['loads']['cooling']['difference'], 62)
        self.assertNotIn('未配对', answer['source']['pairing'])
        left = answer['source']['left']
        self.assertEqual((left['source'], left['original_failure']['index'], left['batch'], left['index']),
                         (BATCH, 7, ACTUAL, 0))
        self.assertIn('失败', tool.render(answer))
        q = parse_qs(urlsplit(answer['source']['url']).query)
        self.assertEqual([q[k][0] for k in ('comparison', 'left_source', 'right_source', 'month', 'day',
                        'site', 'metric', 'dataset')], [PAIR, BATCH, OTHER, '1', '17', 'x', 'cooling', 'f'*64])

    def test_no_fallback_or_mutating_instructions(self):
        self.assertIn('未改用', self.cli('比较「节能」', code=1)['message'])
        self.api.calls.clear()
        for q in (QUESTION+'并提交', '比较 1 月和 2 月制冷', '比较 1 月制冷耗电', '比较 1 月17日制冷差多少',
                  '帮我补算 1 月制冷', '海岛一月制冷并采用'):
            self.cli(q, code=1)
        self.assertEqual(self.api.calls, [])
        self.cli('比较', '--day', '17', code=1)
        self.cli(QUESTION, '--day', '32', code=1)

    def test_ambiguity_at_each_level(self):
        second = deepcopy(self.api.pair)
        second['id'] = 'comparison_'+'0'*32
        self.api.idx['comparisons'].append(second)
        ans = self.cli('比较 一月制冷差多少', '--site', '海岛', code=2)
        self.assertEqual(len(ans['choices']), 2)
        self.assertNotIn('/api/comparison-results', self.api.calls)
        self.api.sources['left'].append(dict(id=OTHER, name='其他', modes=['controlled']))
        self.api.sources['left'][0]['name'] = '原批次'
        self.cli(QUESTION, '--comparison', PAIR, code=2)
        self.api.compared['sites'].append(dict(self.api.paired, site_id='y'))
        self.cli(QUESTION, '--comparison', PAIR, '--left-source', BATCH, code=2)
        self.cli(QUESTION, '--comparison', PAIR, '--left-source', BATCH, '--site', 'x')

    def test_month_missing_annual_only_duplicate_and_ineligible(self):
        self.cli('海岛二月制冷差多少', code=1)
        self.api.row['reason'] = '研究侧缺少唯一的 1 月负荷记录'
        self.assertIn('缺少唯一', self.cli(code=1)['message'])
        self.api.row['reason'] = None
        self.api.month['sites'].append(self.api.row)
        self.cli(code=1)
        self.api.month['sites'].clear()
        self.api.compared['common_months']['months'] = []
        self.api.compared['annual'] = True
        self.cli(code=1)
        self.assertNotIn('/api/result-timeline/daily', self.api.calls)

    def test_monthly_totals_are_not_a_daily_curve(self):
        self.api.inventory[ACTUAL]['coverage'] = [dict(signal='显热需求', frequency='Monthly')]
        ans = self.cli('比较「节能」一月制冷差多少')
        self.assertFalse(ans['daily_verified'])
        self.assertNotIn('daily_cooling_kWh', ans)
        self.assertNotIn('day=', ans['source']['url'])
        self.cli(QUESTION, '--day', '17', code=1)

    def test_reject_wrong_scope_review_waiver_duplicate_or_changed_source(self):
        for change in (
            lambda a: a.paired.update(step_waiver={'at': 'x'}),
            lambda a: a.paired.update(right_pending_warnings=['待复核']),
            lambda a: a.paired.update(right_status='review'),
            lambda a: a.paired['left_evidence'].update(scientific_review={'scope': '仅室温'}),
            lambda a: a.paired['right_evidence'].update(attempt=a.paired['left_evidence']['attempt']),
            lambda a: a.paired['left_evidence']['original_failure'].update(batch_id=OTHER),
            lambda a: a.paired['left_evidence'].pop('original_failure'),
            lambda a: a.inventory[ACTUAL].update(review_info={'scope': '仅日历'}),
            lambda a: a.inventory[ACTUAL].update(summary_sha256='e'*64),
            lambda a: a.row.update(right_step_minutes=5),
            lambda a: a.row.update(cooling_saved_kWh=-62),
            lambda a: a.compared['blocked'].append('气象不一致'),
            lambda a: a.compared['common_months'].update(right_period=[1, 2, 1, 31]),
        ):
            with self.subTest(line=change.__code__.co_firstlineno):
                self.api = MonthApi()
                change(self.api)
                self.cli(code=1)

    def test_reject_gap_wrong_total_or_stale_inventory(self):
        for change in (
            lambda d: d.update(view_token='different'), lambda d: d.update(sql_sha256='f'*64),
            lambda d: d.update(scope='system'), lambda d: d.update(units='J'),
            lambda d: d.update(aggregation='Avg'), lambda d: d.update(batch=BATCH),
            lambda d: d['rows'].pop(), lambda d: d['rows'][1].update(date='01-01'),
            lambda d: d['rows'][2].update(total_kWh=11, cooling_kWh=11),
            lambda d: d['rows'][2].update(cooling_kWh=float('nan')),
            lambda d: d['sums'].update(cooling_kWh=311),
        ):
            with self.subTest(line=change.__code__.co_firstlineno):
                self.api = MonthApi()
                change(self.api.daily[ACTUAL])
                self.cli(code=1)

    def test_equal_values_different_sources_and_original_chart_metric(self):
        self.api.daily[OTHER]['rows'] = deepcopy(self.api.daily[ACTUAL]['rows'])
        self.api.daily[OTHER]['sums'] = deepcopy(self.api.daily[ACTUAL]['sums'])
        self.api.row.update(right_total_kWh=310, right_cooling_kWh=310, total_saved_kWh=0, cooling_saved_kWh=0)
        self.api.compared['metric'] = 'heating'
        ans = self.cli()
        self.assertIsNone(ans['lower'])
        self.assertEqual(ans['source']['chart_metric'], 'heating')
        self.assertIn('制冷', ans['export'])

    def test_original_selection_is_not_a_failure_and_cannot_be_swapped(self):
        a = self.api
        ev = a.paired['left_evidence']
        del ev['original_failure']
        ev['comparison_selection'] = dict(original=dict(batch_id=BATCH, index=2, step=5), confirmed_at='confirmed')
        a.paired['left_selected_batch'] = ACTUAL
        ans = self.cli('海岛一月，哪个方案的制冷需求更低、少多少？')
        self.assertNotIn('original_failure', ans['source']['left'])
        self.assertEqual(ans['source']['left']['original_selection']['index'], 2)
        a.paired['left_selected_batch'] = OTHER
        self.cli(code=1)

    def test_site_name_month_word_and_wrong_month(self):
        self.cli('比较「试验」和「改造」1月制冷', '--site', '海岛')
        self.cli('海岛十二月制冷', code=1)
        self.cli('海岛十三月制冷', code=1)
        self.cli(QUESTION, '--site', '异地', code=1)
        self.api.pair['metric'] = 'temperature'
        self.cli(code=1)

    def test_same_period_requires_full_pair_and_month_in_period(self):
        a = self.api
        a.rec['period'] = a.right['period']
        a.inventory[ACTUAL]['period'] = a.daily[ACTUAL]['period'] = a.rec['period']
        del a.compared['common_months']
        a.compared.update(period=a.rec['period'], blocked=[], monthly=[dict(a.row, pairing_basis='严格配对')])
        self.cli(code=1)
        a.paired.update(status='paired', pairing_basis='严格配对', reason=None)
        ans = self.cli()
        self.assertTrue(ans['daily_verified'])
        self.assertNotIn('dataset=', ans['source']['url'])
        a.rec['period'][1] = 2
        self.cli(code=1)

    def test_derived_origin_and_native_cross_check_note(self):
        a = self.api
        a.inventory[ACTUAL].update(coverage=[], building_daily_candidate=True)
        a.daily[ACTUAL]['daily_source'].update(kind='derived', label='逐步汇总', step_minutes=1)
        a.daily[OTHER]['daily_source'].update(warning='核对原日值')
        ans = self.cli()
        self.assertIn('核对原日值', tool.render(ans))
        self.assertEqual(ans['source']['left']['daily_source']['kind'], 'derived')


if __name__ == '__main__':
    unittest.main()
