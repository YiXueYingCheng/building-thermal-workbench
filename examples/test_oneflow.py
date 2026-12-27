import tempfile
import unittest
from pathlib import Path
import oneflow


class OneFlow(unittest.TestCase):
    def test_bounded_question(self):
        q='帮我研究长沙夏季三天，屋面温度变化对顶层房间热环境的影响。'
        self.assertEqual(oneflow.interpret(q),dict(city='长沙',season='summer',days='3',focus='outside',frequency='auto'))
        self.assertEqual(oneflow.interpret(q,surface='S_204')['surface'],'S_204')

    def test_explicit_dates(self):
        f=oneflow.interpret('长沙 07-19 至 07-21 屋面 S_3105 导热与相邻热区')
        self.assertEqual((f['surface'],f['focus'],f['start'],f['end']),('S_3105','inward','07-19','07-21'))

    def test_roof_id_and_dates_are_separate(self):
        for span in ('07-19 到 07-21', '7 月 19 日起连续三天', '7月19日至21日'):
            with self.subTest(span=span):
                p = oneflow.interpret(f'长沙屋面 S_3105 {span} 内侧表面温度与室温逐时')
                self.assertEqual((p['surface'], p['start'], p['end']), ('S_3105', '07-19', '07-21'))
                self.assertEqual((p['focus'], p['frequency']), ('inside', 'Hourly'))
        q = '长沙屋面 S_3105 的外表面温度与室内温度，7月30日起连续三天'
        p = oneflow.interpret(q)
        self.assertEqual((p['focus'], p['end']), ('outside', '08-01'))
        with self.assertRaises(ValueError):
            oneflow.interpret(q, start='07-30', end='07-31')

    def test_unsupported_side_and_subday_window_are_not_substituted(self):
        q = '长沙夏季三天屋面 S_3105 与相邻房间'
        for extra in ('外侧导热流密度', '室外侧热流', '外表面热流', '热流密度（外侧）',
                      '室外一侧导热流密度', '对流热流', '19点至21点',
                      '19时05分', '下午三点', '夜间', '19:00–22:00'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                oneflow.interpret(q + extra)
        self.assertEqual(oneflow.interpret(q + '内表面导热流密度')['focus'], 'inward')
        self.assertEqual(oneflow.interpret(q + '内表面')['focus'], 'inside')

    def test_chinese_intervals_and_conflicts(self):
        q = '长沙夏季三天屋面与室温'
        for extra, expected in (('每两分钟', '2'), ('每分钟', '1'), ('每十五分钟', '15')):
            p = oneflow.interpret(q + extra)
            self.assertEqual((p['frequency'], p['minutes']), ('Timestep', expected))
            with self.assertRaises(ValueError):
                oneflow.check_interval(q + extra, p, dict(status='ready', answer=dict(frequency='Timestep', saved_minutes=5)))
        for extra in ('按小时保存', '每两分钟求解，只看逐时', '求解步长为5分钟，按小时保存', '每 5 min 求解，按小时保存'):
            p = oneflow.interpret(q + extra)
            self.assertEqual(p['frequency'], 'Hourly')
            self.assertNotIn('minutes', p)
        for extra in ('每两分钟和逐时', '每分钟和每两分钟', '按小时保存并逐步', '每2小时', '每75分钟'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                oneflow.interpret(q + extra)

    def test_unsupported(self):
        q='长沙夏季三天，屋顶与房间'
        for extra in ['上海','舒适度','湿度','全年','S_204 和 S_3105','逐时和逐步','内温和外温','07-20','所有房间']:
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                oneflow.interpret(q+extra)

    def test_preserve_requested_frequency(self):
        q = '长沙夏季三天屋面与相邻房间'
        for tail in ('逐时','每小时平均','每 60 分钟','每5分钟求解，只看逐时'):
            self.assertEqual(oneflow.interpret(q+tail)['frequency'],'Hourly')
        for tail in ('逐步','每 5 分钟','按求解步长'):
            self.assertEqual(oneflow.interpret(q+tail)['frequency'],'Timestep')
        self.assertEqual(oneflow.interpret(q+'每 5 分钟求解')['frequency'],'auto')
        self.assertNotIn('minutes',oneflow.interpret(q+'每 5 分钟求解'))
        self.assertEqual(oneflow.interpret(q+'每 5 分钟')['minutes'],'5')
        with self.assertRaises(ValueError):
            oneflow.interpret(q+'逐时',frequency='Timestep')

    def test_frequency_and_actual_interval_both_matter(self):
        q='长沙夏季三天屋面与房间每5分钟'
        p=oneflow.interpret(q)
        correct=dict(status='ready',answer=dict(frequency='Timestep',saved_minutes=5))
        oneflow.check_interval(q,p,correct)
        for data in (dict(frequency='Hourly',saved_minutes=60),dict(frequency='Timestep',saved_minutes=2),
                     dict(frequency='Timestep',target_minutes=5)):
            with self.assertRaises(ValueError):
                oneflow.check_interval(q,p,dict(status='ready',answer=data))
        oneflow.check_interval(q+'求解，只看逐时',dict(frequency='Hourly'),
                               dict(status='ready',answer=dict(frequency='Hourly',saved_minutes=60)))

    def test_no_export_for_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub=Path(tmp)/'results'
            self.assertEqual(oneflow.export(dict(status='missing'),sub),[])
            self.assertFalse(sub.exists())

