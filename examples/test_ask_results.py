"""Run with python -m unittest discover -s examples -p test_ask_results.py."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import ask_results as tool

BATCH = 'batch_' + 'a'*32
OTHER = 'batch_' + 'b'*32
PAIR = 'comparison_' + 'c'*32
H = 'd'*64
DAY = [1, 1, 1, 1]


class Fake(tool.Local):
    def __init__(self):
        super().__init__(8765)
        self.calls = []
        self.rec = dict(name='试验', id='left', revision='source_1', period=DAY)
        self.batch = dict(id=BATCH, name='试验', record=self.rec, step_label='5 min',
                          status='已完成', created='2025-01-01')
        self.right = dict(self.rec, id='right', name='改造', revision=2)
        self.pair = dict(id=PAIR, name='节能', metric='total', sides=dict(left=self.rec, right=self.right))
        self.idx = dict(batches=[self.batch], comparisons=[self.pair])
        self.item = dict(city='甲', site_id='x', index=0, period=DAY, accepted=True, mode='controlled',
                         step_minutes=5, evidence=dict(batch_id=BATCH, index=0, result_sha256=H))
        self.field = dict(Name=tool.FIELDS['入室热流'][0], KeyValue='S_1', Type='Avg', Units='W/m2',
                          ReportingFrequency='Hourly', ReportDataDictionaryIndex=84)
        self.inv = dict(batch=BATCH, index=0, dictionary=[self.field], summary_sha256=H, city='甲',
                        step_minutes=5, sql_sha256='e'*64, period=DAY, stack_selections=[])
        self.series = dict(self.inv, variable=self.field, start='01-01', end='01-01',
                           rows=[dict(Month=1, Day=1, Hour=i+1, Minute=0, Interval=60, Value=i) for i in range(24)])
        self.paired = dict(city='甲', site_id='x', pairing_basis='严格配对', status='paired')
        self.sources = dict(comparison=self.pair)
        self.compared = dict(comparison=self.pair, sites=[self.paired], records={}, mode='controlled',
                             dataset_sha256='f'*64, period=DAY)
        for i, (k, b) in enumerate(zip(tool.SIDES, (BATCH, OTHER))):
            self.sources[k] = [dict(id=b, modes=['controlled'])]
            self.compared[k] = dict(id=b, record_sha256=H)
            self.compared['records'][k] = dict(self.pair['sides'][k], sha256=H)
            self.paired[k+'_evidence'] = dict(kind='execution', batch_id=b, index=0, result_sha256=str(i)*64)
            self.paired[k+'_step_minutes'] = 5
            self.paired[k+'_status'] = 'passed'
        for k, a, b in [('heating', 1, 4), ('cooling', 10, 5), ('total', 11, 9)]:
            self.paired['left_'+k+'_kWh'] = a
            self.paired['right_'+k+'_kWh'] = b
            self.paired[k+'_saved_kWh'] = a-b

    def read(self, path, query=None, body=None):
        self.calls.append(path)
        return {
            '/api/health': dict(api_version=1, version='test'),
            '/api/result-index': self.idx,
            '/api/execution/'+BATCH+'/summary': dict(id=BATCH, record_id='left', revision='source_1',
                                                    results=[self.item]),
            '/api/result-timeline/inventory': self.inv,
            '/api/result-timeline/series': self.series,
            '/api/material-response/spectral': dict(sides=[dict(batch=BATCH, index=0, sha256=H)],
                                                   walls=['S_1'], roofs={'S_1': 'R1'}),
            '/api/comparisons/'+PAIR+'/sources': self.sources,
            '/api/comparison-results': self.compared
        }[path]


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.api = Fake()

    def cli(self, question, *flags, code=0):
        buf = io.StringIO()
        with patch.object(tool, 'Local', return_value=self.api), contextlib.redirect_stdout(buf):
            self.assertEqual(tool.main([question, '--port', '8765', '--json', *flags]), code)
        return json.loads(buf.getvalue())

    def test_saved_not_solver_minutes_and_opaque_revision(self):
        r = self.cli('请查「试验」S_1 1月1日 18:05 入室热流是多少？')
        self.assertEqual(r['interval'], '18:00–19:00')
        self.assertEqual(r['source']['revision'], 'source_1')
        self.assertEqual(r['values']['入室热流'], 18)
        self.assertEqual(parse_qs(urlsplit(r['source']['url']).query)['sha'], [H])
        self.assertEqual(parse_qs(urlsplit(r['source']['url']).query)['point'], ['18'])
        self.cli('查 S_1 1月1日 每5分钟入室热流', code=1)

    def test_ambiguous_variable_and_time_gap(self):
        self.api.inv['dictionary'].append(dict(self.api.field, ReportDataDictionaryIndex=85))
        self.cli('查 S_1 01-01 入室热流', code=2)
        r = self.cli('查 S_1 01-01 入室热流', '--variable', '84')
        self.assertEqual(r['values']['入室热流'], 11.5)
        self.assertNotIn('point', parse_qs(urlsplit(r['source']['url']).query))
        self.assertEqual(parse_qs(urlsplit(r['source']['url']).query)['bin'], ['day'])
        self.api.series['rows'].pop()
        self.cli('查 S_1 01-01 入室热流', '--variable', '84', code=1)

    def test_no_substitution_or_interpolation(self):
        self.api.field['ReportingFrequency'] = 'Monthly'
        self.cli('查 S_1 01-01 19:30 入室热流', code=1)
        self.cli('查 S_1 01-01 屋面外表面温度', code=1)
        self.assertNotIn('/api/result-timeline/series', self.api.calls)

    def test_source_changed(self):
        for field in ('summary_sha256', 'sql_sha256'):
            with self.subTest(field):
                self.api.series[field] = 'c'*64
                self.cli('查 S_1 01-01 入室热流', code=1)
                self.api.series[field] = self.api.inv[field]

    def test_wrong_surface_kind(self):
        self.assertIn('屋面', self.cli('查 S_1 01-01 墙面入室热流', code=1)['message'])
        self.assertNotIn('/api/result-timeline/series', self.api.calls)

    def test_net_load_and_opposite_components(self):
        r = self.cli('比较「试验」和「改造」')
        self.assertEqual([r['loads'][k]['difference'] for k in ('heating','cooling','total')], [-3, 5, 2])
        self.assertEqual(parse_qs(urlsplit(r['source']['url']).query)['left_source'], [BATCH])
        self.api.paired['total_saved_kWh'] = 0
        self.cli('比较「节能」', code=1)

    def test_cannot_change_direction_or_accept_waiver(self):
        self.cli('比较「改造」和「试验」', code=1)
        self.assertNotIn('/api/comparison-results', self.api.calls)
        self.api.paired['step_waiver'] = {'accepted': True}
        self.assertNotIn('loads', self.cli('比较「节能」', code=1))
        self.api.paired.pop('step_waiver')
        self.api.paired['left_evidence']['scientific_review'] = {'purpose': 'calendar'}
        self.cli('比较「节能」', code=1)

    def test_shared_evidence_and_mismatched_period(self):
        self.api.paired['right_evidence']['result_sha256'] = '0'*64
        self.assertIn('共用', self.cli('比较「节能」', code=1)['message'])
        self.api.compared['blocked'] = ['时段不同']
        self.assertIn('时段不同', self.cli('比较「节能」', code=1)['message'])

    def test_ambiguous_site_and_source(self):
        self.api.item['status_label'] = '已通过'
        self.api.sources['left'] += [dict(id=OTHER, name='第二批', modes=['controlled'])]
        self.api.sources['left'][0]['name'] = '第一批'
        self.cli('比较「节能」', code=2)
        self.assertNotIn('/api/comparison-results', self.api.calls)
        self.api.compared['sites'].append(dict(self.api.paired, city='乙', site_id='y'))
        self.cli('比较「节能」', '--left-source', BATCH, code=2)
        self.cli('比较「节能」', '--left-source', BATCH, '--site', '乙')

    def test_refuse_actions_and_invalid_dates_before_network(self):
        for q in ('查 S_1 02-30 入室热流', '查 S_1 01-01 25:12 入室热流', '查 S_1 01-01 入室热流然后提交',
                  '比较「甲」和「乙」并采用', '查 S_1 S_2 01-01 入室热流', '重试', '查 https://example.org'):
            self.cli(q, code=1)
        self.assertEqual(self.api.calls, [])

    def test_deny_unlisted_paths_and_redirects(self):
        with patch.object(tool.http.client, 'HTTPConnection') as connection:
            api = tool.Local(8777)
            for path in ('/api/execution/submit', '/api/execution/wake', '/api/verify', '//example.org/'):
                with self.assertRaises(tool.Stop):
                    api.read(path, body={})
            connection.assert_not_called()
            connection.return_value.getresponse.return_value.status = 302
            with self.assertRaises(tool.Stop):
                api.read('/api/health')
            connection.assert_called_once_with('127.0.0.1', 8777, timeout=90)

    def test_timeout_reports_no_write(self):
        with patch.object(self.api, 'read', side_effect=TimeoutError('secret')):
            r = self.cli('有哪些批次', code=1)
            self.assertNotIn('secret', r['message'])
            self.assertIn('重问', r['message'])


if __name__ == '__main__':
    unittest.main()
