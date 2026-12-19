import unittest
from roof_peaks import peak, daily


class RoofPeakTests(unittest.TestCase):
    def series(self, *values):
        return [dict(Value=v, label='01-01') for v in values]

    def test_ties_join_only_adjacent_equal_maxima(self):
        result=peak(self.series(2,2,1,2),0,360,5)
        self.assertEqual(result['intervals'], ['00:00–12:00','18:00–24:00'])
        self.assertEqual(result['ties'],3)
        self.assertTrue(result['boundary'])

    def test_missing_roof_does_not_win_or_rank(self):
        r=daily({'r1':'z','r2':'z'}, {'r1':dict(outside=1,solar=None,air=2),
                'r2':dict(outside=None,solar=None,air=2)},
                {1:self.series(12,13),2:self.series(3,4)},720,1,False)[0]
        self.assertFalse(r['ranked'])
        self.assertFalse(any(row['selected'] for row in r['rows']))
        self.assertIsNone(r['rows'][1]['outside'])

    def test_single_scope_only_and_ties_no_invented_delay(self):
        a=daily({'r':'z'},{'r':dict(outside=1,solar=2,air=3)},
                {1:self.series(1,3),2:self.series(5,5),3:self.series(3,1)},720,1,True)[0]
        self.assertFalse(a['ranked'])
        self.assertIsNone(a['rows'][0]['warming_minutes'])
        self.assertEqual(a['rows'][0]['air_minutes'],-720)

    def test_same_day_ranking_keeps_both_winners(self):
        d=daily({'a':'z','b':'z'},{'a':dict(outside=1,solar=3,air=None),
                'b':dict(outside=2,solar=3,air=None)},
                {1:self.series(1,2,1,4),2:self.series(2,0,4.00001,0),3:self.series(0,1,2,3)},720,2,False)
        self.assertTrue(d[0]['solar_tied'])
        self.assertEqual([[r['surface'] for r in day['rows'] if r['selected']] for day in d],[['a','b'],['b']])
        self.assertEqual(d[1]['rows'][1]['outside']['point'],2)
