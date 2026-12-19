"""Local measurement lifecycle. No EnergyPlus and no queue mutation."""
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from threading import Event

import variable_calibration as vc

REF = dict(batch='batch_'+'a'*32,index=0,sha256='f'*64)
PLAN = dict(source=REF,tier='variables')
DATA = dict(stamp='one',name='短例',revision=1,points=864,case=dict(city='长沙',step_minutes=5))


class SampleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root/'data').mkdir()
        self.queue = Mock()
        self.c = vc.Calibration(self.root,self.queue,True,nullcontext)
        self.addCleanup(self.c.close)
        self.read = self.enter(vc,'_read',return_value=DATA)
        self.gate = self.enter(vc,'_gate',return_value=(dict(allowed=True,reason=None),{},{}))

    def enter(self,obj,key,**kwargs):
        p = patch.object(obj,key,**kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def offer(self):
        v = self.c.plan(PLAN,None)['calibration']
        return dict(source=REF,ticket=v['ticket'],confirmed=True)

    def test_no_implicit_run_or_path(self):
        with patch.object(vc,'_calibrate') as run:
            offer = self.offer()
            for bad in (dict(offer,confirmed=False),dict(offer,confirmed=1),dict(offer,engine='other'),
                        dict(offer,source=dict(REF,index=1)),dict(offer,ticket='unknown')):
                with self.assertRaises(ValueError):
                    self.c.action(bad,True)
            with self.assertRaises(ValueError):
                self.c.plan(dict(PLAN,lab='elsewhere'),None)
            run.assert_not_called()

    def test_no_permission(self):
        self.c.enabled=False
        with patch.object(vc,'_calibrate') as run:
            offer = self.offer()
            self.assertIsNone(offer['ticket'])
            with self.assertRaises(ValueError):
                self.c.action(dict(offer,ticket='x'),True)
            run.assert_not_called()

    def test_offer_expires(self):
        offer = self.offer()
        with patch.object(vc.time,'monotonic',return_value=10**14):
            with self.assertRaises(ValueError):
                self.c.action(offer,True)

    def test_close_reopen_and_two_confirmations(self):
        pause = Event()
        with patch.object(vc,'_calibrate',side_effect=lambda *args:pause.wait(4)) as run:
            a,b = self.offer(),self.offer()
            try:
                first = self.c.action(a,True)
                self.assertEqual(first,self.c.action(b,True))
                self.assertEqual(first,self.c.plan(PLAN,None)['calibration'])
                self.assertEqual(first,self.c.action(dict(source=REF,ticket=first['ticket']),False))
            finally:
                pause.set()
                self.c.close()
            self.assertEqual(self.c.action(a,True)['state'],'ready')
            run.assert_called_once()

    def test_changed_after_preview(self):
        offer = self.offer()
        self.read.return_value = dict(DATA,stamp='changed')
        with patch.object(vc,'_run') as run:
            self.c.action(offer,True)
            self.c.close()
            self.assertEqual(self.c.job['state'],'failed')
            run.assert_not_called()

    def test_failure_needs_fresh_confirmation(self):
        offer = self.offer()
        with patch.object(vc,'_calibrate',side_effect=[ValueError('请重试'),None]) as run:
            self.c.action(offer,True)
            self.c.pool.submit(lambda:None).result(3)
            self.assertEqual(self.c.action(offer,True)['state'],'failed')
            retry = self.offer()
            self.assertNotEqual(retry['ticket'],offer['ticket'])
            self.assertEqual(run.call_count,1)
            self.c.action(retry,True)
            self.c.close()
            self.assertEqual(self.c.job['state'],'ready')
            self.assertEqual(run.call_count,2)

    def test_resources_rechecked_after_confirmation(self):
        offer = self.offer()
        self.read.return_value=dict(DATA,model={})
        self.gate.return_value=(dict(allowed=False,reason='内存不足'),{}, {})
        with patch.object(vc,'_exclusive',return_value=nullcontext()),patch.object(vc,'_run') as run:
            self.c.action(offer,True)
            self.c.close()
            self.assertEqual(self.c.job['reason'],'内存不足')
            run.assert_not_called()

    def test_ambiguous_or_insufficient_source(self):
        self.read.side_effect=ValueError('请重新核对')
        with self.assertRaises(ValueError):
            self.offer()
        self.assertFalse(self.c.offers)

    def test_two_step_gate_never_auto_retries(self):
        offer = self.offer()
        self.read.return_value=dict(DATA,model={},version='v')
        self.gate.side_effect=[(dict(allowed=True,reason=None),{},{}),(dict(allowed=False,reason='有其他引擎'),{}, {})]
        def first(root,lab,tier,*args):
            self.assertEqual(tier,'base')
            directory = lab/'base/run'
            directory.mkdir(parents=True)
            (directory/'eplusout.rdd').write_bytes(b'RDD')
            return dict(cost=dict.fromkeys(vc.COST_KEYS,1),version='v')
        with patch.object(vc,'_exclusive',return_value=nullcontext()),patch.object(vc,'_run',side_effect=first) as run, \
             patch.object(vc.samples,'_preview',return_value=dict(requests=[dict(name='temperature')],
                          added=[dict(variable_name='temperature')],model={})),patch.object(vc.samples,'register') as register:
            self.c.action(offer,True)
            self.c.close()
            self.assertEqual(self.c.job['reason'],'有其他引擎')
            run.assert_called_once()
            register.assert_not_called()
            self.assertFalse(list((self.root/'data').glob('vtrial-*')))
