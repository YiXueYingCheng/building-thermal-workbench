import tempfile
import unittest
from pathlib import Path
import oneflow


class OneFlow(unittest.TestCase):
    def test_bounded_question(self):
        q='帮我研究长沙夏季三天，屋面温度变化对顶层房间热环境的影响。'
        self.assertEqual(oneflow.interpret(q),dict(city='长沙',season='summer',days='3',focus='outside',frequency='Timestep'))
        self.assertEqual(oneflow.interpret(q,surface='S_204')['surface'],'S_204')

    def test_explicit_dates(self):
        f=oneflow.interpret('长沙 07-19 至 07-21 屋面 S_3105 导热与相邻热区')
        self.assertEqual((f['surface'],f['focus'],f['start'],f['end']),('S_3105','inward','07-19','07-21'))

    def test_unsupported(self):
        q='长沙夏季三天，屋顶与房间'
        for extra in ['上海','舒适度','湿度','全年','S_204 和 S_3105','逐时','内温和外温','07-20','所有房间']:
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                oneflow.interpret(q+extra)

    def test_no_export_for_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub=Path(tmp)/'results'
            self.assertEqual(oneflow.export(dict(status='missing'),sub),[])
            self.assertFalse(sub.exists())

