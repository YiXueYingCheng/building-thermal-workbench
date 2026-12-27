"""In-memory regression tests for room differences. Run python -B -m unittest test_g58_difference."""
from contextlib import contextmanager
import unittest
from unittest.mock import patch

import g58_contrast as c
import test_g58_contrast as fixtures


class DifferenceInputs(unittest.TestCase):
    def test_expired_reference_is_rejected_before_reading_a_model(self):
        ref = dict(batch='batch_'+'a'*32, index=0, sha='a'*64)
        registered = ({'result_sha256': 'b'*64}, {})
        with patch.object(c.g.tl, 'registered_source', return_value=registered), \
             patch.object(c.g.tl, 'model_binding') as model:
            with self.assertRaisesRegex(ValueError, '摘要'):
                c.difference('.', ref, '.', ref, 'zc', ['A'])
            model.assert_not_called()

    def test_invalid_requests_stop_before_opening_results(self):
        ref = dict(batch='batch_'+'a'*32, index=0, sha='a'*64)
        with patch.object(c, '_sources') as source:
            for metric, rooms, offset in [('T', ['A'], 0), ('zc', ['building'], 0),
                                          ('zc', [], 0), ('zc', ['A', 'A'], 0),
                                          ('zc', list(map(str, range(65))), 0),
                                          ('zc', ['A'], -1), ('zc', ['A'], True)]:
                with self.subTest(metric=metric, rooms=rooms, offset=offset), self.assertRaises(ValueError):
                    c.difference('.', ref, '.', ref, metric, rooms, offset=offset)
            source.assert_not_called()

    def test_page_boundaries_partition_a_dense_clock(self):
        dates = fixtures._days((1, 31), 7)
        count, first = c._page(dates, 'step', 5, 64, 0)
        self.assertEqual(count, 7*288)
        self.assertLessEqual(64*len(first), 120000)
        self.assertLess(len(first), count)
        _, last = c._page(dates, 'step', 5, 64, len(first))
        self.assertEqual(first+last, list(c._intervals(dates, 'step', 5)))
        self.assertEqual(last[-1]['label'], '02-06 24:00')


class RoomDifferences(unittest.TestCase):
    """Share the two-room SQLite fixture, not its tests. Keep the real inventory and reads."""
    def setUp(self):
        self.grid = fixtures.SyntheticGrid()
        self.addCleanup(self.grid.doCleanups)
        self.grid.setUp()
        self.enterContext(patch.object(c.g, '_source', self.source))
        self.enterContext(patch.object(c, '_info', self.info))
        self.enterContext(patch('g58_saved.plan_geometry', lambda model: model['test_geometry']))

    def info(self, root, ref, raw, meta, model):
        return dict(self.grid.info(root, ref, raw, meta, model), source_ref=ref,
                    sql_sha256=meta['sql_sha256'], model_sha256='c'*64)

    @contextmanager
    def source(self, root, **ref):
        opts = self.grid.opts(ref)
        with self.grid.source(root, **ref) as opened:
            db, _, _, _, model, _, rows = opened
            rooms = [dict(zone=z, elevation=0, envelope_key='shell-'+z) for z in ('A','B')]
            rooms[1].update(opts.get('shape', {}))
            model['test_geometry'] = {'rooms': rooms}
            for zone, key, slot, kwh in opts.get('changes', []):
                col, = [r['ReportDataDictionaryIndex'] for r in rows
                        if r['KeyValue']=='SYS '+zone and r['Name']==c.g._ENERGY[key]]
                db.execute('UPDATE ReportData SET Value=? WHERE ReportDataDictionaryIndex=? AND TimeIndex=?',
                           (None if kwh is None else kwh*3.6e6, col, slot))
            yield opened

    def read(self, metric='zc', grain='hour', *, zones=('B','A'), reverse=False, **kwargs):
        a, b = self.grid.a, self.grid.b
        if reverse:
            a, b = b, a
        return c.difference('.', a, '.', b, metric, list(zones), grain, **kwargs)

    def assert_gap(self, row):
        self.assertFalse(row['available'])
        self.assertTrue(row['reason'])
        self.assertEqual((row['left'],row['right'],row['delta']), ([],[],[]))
        self.assertIsNone(row['total'])
        self.assertIsNone(row['extent'])

    def test_room_order_midnight_direction_and_full_extent_on_later_pages(self):
        self.grid.right['changes'] = [('A','zc',0,19.5), ('A','zc',23,16.75), ('A','zc',24,17.5)]
        d = self.read(offset=23)
        self.assertEqual((d['direction'],d['unit'],d['count'],d['offset']), ('right-left','kWh',72,23))
        self.assertEqual([p['label'] for p in d['slots'][:2]], ['01-31 24:00','02-01 01:00'])
        self.assertEqual([r['zone'] for r in d['rooms']], ['B','A'])
        b, a = d['rooms']
        self.assertEqual(b['delta'], [0.]*49)
        self.assertEqual(a['left'][:2], [17.,17.])
        self.assertEqual(a['right'][:2], [16.75,17.5])
        self.assertEqual(a['delta'][:2], [-.25,.5])
        self.assertEqual(a['extent'], 2.5)
        self.assertEqual(a['total']['delta'], 2.75)
        self.assertEqual(d['left']['ref'], self.grid.a)
        self.assertEqual(d['right']['ref'], self.grid.b)
        self.assertAlmostEqual(a['total']['percent'], 275/(17*72))
        rev = self.read(reverse=True, offset=23)['rooms'][1]
        self.assertEqual(rev['delta'], [-v for v in a['delta']])
        self.assertAlmostEqual(rev['total']['percent'], -275/(17*72+2.75))
        last = self.read(offset=71)
        self.assertEqual(len(last['slots']), 1)
        self.assertEqual(last['slots'][0]['label'], '02-02 24:00')
        self.assertEqual(last['rooms'][1]['total'], a['total'])
        with self.assertRaises(ValueError):
            self.read(offset=72)

    def test_zero_is_readable_and_small_nonzero_keeps_its_sign(self):
        self.grid.left['changes'] = [('A','zh',0,1e-16)]
        b, a = self.read('zh')['rooms']
        self.assertTrue(b['available'])
        self.assertEqual(b['delta'], [0.]*72)
        self.assertEqual(b['extent'], 0.)
        self.assertIsNone(b['total']['percent'])
        self.assertLess(a['delta'][0], 0.)
        self.assertAlmostEqual(a['extent'], 1e-16, delta=1e-30)
        self.assertIsNone(a['total']['percent'])
        self.assertGreater(self.read('zh', reverse=True)['rooms'][1]['delta'][0], 0.)

    def test_missing_room_or_column_cannot_hide_or_supply_a_neighbor(self):
        for issue in ({'omit_b':'sl'}, {'changes':[('B','sl',3,None)]}):
            with self.subTest(issue=issue):
                self.grid.right = issue
                unknown, b, a = self.read('sl', zones=('X','B','A'))['rooms']
                self.assert_gap(unknown)
                self.assert_gap(b)
                self.assertEqual(a['left'], [2.]*72)
                self.assertEqual(a['right'], a['left'])
        self.grid.right = {'omit':['sl']}
        for row in self.read('sl')['rooms']:
            self.assert_gap(row)
            self.assertTrue(row['sources']['right']['reason'])

    def test_unmatched_location_is_local_to_that_room(self):
        for shape in ({'elevation':3}, {'envelope_key':'changed'}, {'envelope_key':None}):
            with self.subTest(shape=shape):
                self.grid.right['shape'] = shape
                b, a = self.read()['rooms']
                self.assert_gap(b)
                self.assertTrue(a['available'])
                self.assertEqual(a['envelope_key'], 'shell-A')

    def test_only_common_dates_and_compatible_intervals(self):
        self.grid.right.update(start=(2,1), step=2)
        d = self.read(grain='month')
        self.assertEqual([p['label'] for p in d['slots']], ['02-01 至 02-02'])
        self.assertEqual(d['rooms'][0]['left'], [17*48])
        one = self.read(grain='year', start='02-02', end='02-02')
        self.assertEqual(one['rooms'][0]['left'], [17*24])
        self.assertEqual(one['rooms'][0]['total']['left'], 17*24)
        for row in self.read(grain='step')['rooms']:
            self.assert_gap(row)
        with self.assertRaises(ValueError):
            self.read(start='01-31')
        self.grid.right.update(start=(3,1))
        d = self.read()
        self.assertEqual((d['count'], d['slots']), (0, []))
        for row in d['rooms']:
            self.assert_gap(row)

    def test_supply_total_checks_companions_even_when_showing_one_metric(self):
        self.grid.right['mismatch'] = True
        for row in self.read('st')['rooms']:
            self.assert_gap(row)
        for row in self.read('sl')['rooms']:
            self.assertTrue(row['available'])


if __name__=='__main__':
    unittest.main()
