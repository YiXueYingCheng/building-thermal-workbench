"""Synthetic contrasts only. Run under Python -B with the G58 modules on sys.path."""
from contextlib import contextmanager
from datetime import date, timedelta
import sqlite3
import json
import unittest
from unittest.mock import patch

import g58_contrast as c


def _days(start, count):
    return [date(2025, *start) + timedelta(days=n) for n in range(count)]


class ContrastTests(unittest.TestCase):
    def test_range_alignment(self):
        jan = _days((1,1), 31)
        year = _days((1,1), 365)
        span, days = c._calendar(year, jan, '', '')
        self.assertEqual(span['days'], 31)
        self.assertEqual(c._read_grain('year', year, days), 'month')
        self.assertEqual(c._read_grain('year', jan, days), 'year')
        self.assertEqual(c._read_grain('month', year, days[1:]), 'day')
        self.assertEqual(c._read_grain('month', jan[1:], days[1:]), 'month')
        self.assertEqual(c._calendar(jan, year[31:], '', '')[1], [])
        for a, b in [('01-31','01-30'),('02-01',''),('','02-30')]:
            with self.assertRaises(ValueError):
                c._calendar(jan, year, a, b)

    def test_partial_month_and_midnight(self):
        d = _days((1,31), 3)
        slots = list(c._intervals(d,'month',5))
        self.assertEqual([(p['start'],p['end']) for p in slots], [('01-31','01-31'),('02-01','02-02')])
        ticks = list(c._intervals(d,'step',5))
        self.assertEqual(ticks[287]['label'], '01-31 24:00')
        self.assertEqual(ticks[288]['label'], '02-01 00:05')
        self.assertEqual(ticks[288]['start_minute'], 0)

    def test_direction_and_numerical_zero(self):
        self.assertEqual(c._pair(10., 8.)['percent'], -20.)
        self.assertEqual(c._pair(8., 10.)['percent'], 25.)
        self.assertIsNone(c._pair(0., 1.)['percent'])
        self.assertIsNone(c._pair(1e-16, 2e-16)['percent'])
        self.assertEqual(c._pair(1e-16, 2e-16)['delta'], 1e-16)

    def test_annual_scope_is_not_consent_for_any_other_metric(self):
        info = dict(mode='controlled', review={'eligible':True})
        self.assertFalse(c._restriction(info,'zt','building','year',True))
        for q in [('zc','building','year',False), ('zc','building','day',True),
                  ('zh','A','year',True), ('st','building','year',True)]:
            self.assertTrue(c._restriction(info,*q))
        info['review'] = dict(eligible=False, reason='用途待核')
        self.assertEqual(c._restriction(info,'zt','building','year',True),'用途待核')

    def test_conflict_does_not_cancel_across_days(self):
        table = dict(sh=[0,0],sc=[1,3],ss=[2,2],zt=[12,15])
        notes = {'ss': {}}
        c._check_sums(table,notes)
        self.assertNotIn('ss',table)
        self.assertIn('不一致',notes['ss']['reason'])
        self.assertEqual(table['zt'],[12,15])

    def test_bad_source_syntax(self):
        for ref in [{},dict(batch='batch_'+'b'*32,index=-1,sha='a'*64),
                    dict(batch='batch_'+'b'*32,index=True,sha='a'*64)]:
            with self.assertRaises(ValueError):
                c.contrast('.',ref,'.',ref)

    def test_recalculation_needs_both_parent_and_adoption(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.executescript("""
            CREATE TABLE site_recalculations(parent,idx,original_attempt,child,step,predecessor,adopted,selected_attempt,selected_hash);
            INSERT INTO site_recalculations VALUES('old',0,'runA','new',2,'','accepted','runB','newsha');
            CREATE TABLE jobs(batch,idx,attempt,status,identity);
            INSERT INTO jobs VALUES('old',0,'runA','failed','base');
            CREATE TABLE batches(id,review,checksum,plan);
            INSERT INTO batches VALUES('old','review','pinhash','{}');
        """)
        case=dict(index=0,site_id='site',mode='controlled',step_minutes=2,period=[7,19,7,21],
                  dependencies={'weather':'hash'},identity='child')
        old=dict(case,step_minutes=5,model_sha256='oldmodel',identity='base')
        job=dict(batch='new',attempt='runB',result_sha256='newsha')
        plan=dict(site_recalculation=dict(parent='old',idx=0,original_attempt='runA',
                  original_identity='base',original_step=5,step=2,original_model_sha256='oldmodel',
                  parent_checksum='pinhash'))
        db.execute('UPDATE batches SET plan=?',(json.dumps(dict(cases=[old])),))
        def read():
            with patch.object(c,'frozen_batch',return_value=(dict(cases=[old],case_count=1),{},None)):
                return c._lineage(db,None,plan,job,case)
        self.assertEqual(read()['label'],'已采用补算')
        db.execute("UPDATE site_recalculations SET selected_hash='other'")
        with self.assertRaises(ValueError):read()
        db.execute('UPDATE site_recalculations SET adopted=NULL')
        self.assertIsNone(read()['adopted'])
        db.execute("UPDATE jobs SET status='passed'")
        with self.assertRaises(ValueError):read()
        db.execute("UPDATE jobs SET status='failed'")
        case['dependencies']={'weather':'changed'}
        with self.assertRaises(ValueError):read()


class SyntheticGrid(unittest.TestCase):
    """Mock only the outer archive, exercise real dictionary and calendar readers."""
    def setUp(self):
        self.a = dict(batch='batch_'+'a'*32,index=0,sha='a'*64)
        self.b = dict(batch='batch_'+'b'*32,index=0,sha='b'*64)
        self.left = {}
        self.right = {}
        self.enterContext(patch.object(c.g,'_source',self.source))
        self.enterContext(patch.object(c,'_info',self.info))

    def opts(self,ref):
        return self.left if ref==self.a else self.right

    def info(self,root,ref,raw,meta,model):
        x=self.opts(ref)
        return dict(ref=ref, source_attempt=ref['batch'], physical_digest=None,
                    building_id=x.get('building','same'),snapshot_id='s',conditioned_area_m2=10,
                    site_id='site',weather_sha256=x.get('weather','weather'),engine_sha256='engine',
                    period=raw['period'],step_minutes=raw['step_minutes'],start_weekday='Monday',
                    thermal_control=None,mode=raw['mode'],review=x.get('review'),recalculation=None)

    @contextmanager
    def source(self,root,**ref):
        x=self.opts(ref)
        db=sqlite3.connect(':memory:')
        try:
            db.row_factory=sqlite3.Row
            db.execute('CREATE TABLE Time(TimeIndex,Month,Day,Hour,Minute,Interval,SimulationDays,IntervalType,Year,EnvironmentPeriodIndex,WarmupFlag)')
            db.execute('CREATE TABLE ReportData(TimeIndex,ReportDataDictionaryIndex,Value)')
            dates=_days(x.get('start',(1,31)),x.get('n',3))
            rows=[]
            fields=dict(zh=0,zc=17,sh=0,sc=5,hl=0,sl=2,qh=0,qc=7)
            model={'Zone':{},'ZoneHVAC:IdealLoadsAirSystem':{},'ZoneHVAC:EquipmentConnections':{},
                   'ZoneHVAC:EquipmentList':{}}
            for z in ('A','B'):
                unit='SYS '+z
                model['Zone'][z]={}
                model['ZoneHVAC:IdealLoadsAirSystem'][unit]={}
                model['ZoneHVAC:EquipmentConnections'][z]=dict(zone_name=z,zone_conditioning_equipment_list_name=z)
                if not (z=='B' and x.get('orphan')):
                    model['ZoneHVAC:EquipmentList'][z]=dict(equipment=[dict(
                        zone_equipment_object_type='ZoneHVAC:IdealLoadsAirSystem',zone_equipment_name=unit)])
                for key,v in fields.items():
                    if (key in x.get('omit',[]) or (z=='B' and key==x.get('omit_b'))):
                        continue
                    i=len(rows)+1
                    rows.append(dict(IsMeter=0,Name=c.g._ENERGY[key],KeyValue=unit,ReportingFrequency='Hourly',
                                     ReportDataDictionaryIndex=i,Type='Avg' if key==x.get('avg') else 'Sum',
                                     Units='W' if key==x.get('bad_unit') else 'J'))
                    for n in range(len(dates)*24):
                        if n==2 and key==x.get('gap'):
                            continue
                        amount = v + (2 if key=='qc' and x.get('mismatch') and n==5 else 0)
                        for _ in range(2 if n==2 and key==x.get('duplicate') else 1):
                            db.execute('INSERT INTO ReportData VALUES(?,?,?)',(n,i,amount*3.6e6))
            for n in range(len(dates)*24):
                d=dates[n//24]
                db.execute('INSERT INTO Time VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           (n,d.month,d.day,n%24+1,0,60,n//24+1,1,2025,1,0))
            def loads(days):
                return dict(heating_kWh=0,cooling_kWh=34*24*days,total_kWh=34*24*days)
            raw=dict(days=len(dates),status='passed',mode=x.get('mode','controlled'),step_minutes=x.get('step',5),
                     period=[dates[0].month,dates[0].day,dates[-1].month,dates[-1].day],
                     loads=loads(len(dates)),monthly=[dict(month=m,**loads(sum(d.month==m for d in dates)))
                                                   for m in sorted({d.month for d in dates})])
            if x.get('wrong_month'):
                raw['monthly'][0]['cooling_kWh']+=1
            yield db,1,raw,dict(registered_status='passed',sql_sha256=ref['sha']),model,dates,rows
        finally:
            db.close()

    def run_pair(self,*args,**kwargs):
        return c.contrast('.',self.a,'.',self.b,*args,**kwargs)

    def test_no_mixing_whole_and_room(self):
        m=self.run_pair()['metrics']
        self.assertEqual(m['zt']['total']['left'],34*72)
        self.assertEqual(m['st']['total']['left'],14*72)
        r=self.run_pair(zone='A')['metrics']
        self.assertEqual(r['st']['total']['left'],7*72)
        self.assertNotEqual(r['st']['total']['left'],r['zt']['total']['left']+r['lt']['total']['left'])
        self.assertFalse(self.run_pair(zone='missing')['available'])

    def test_common_window(self):
        self.right.update(start=(2,1),n=3,weather='other',step=2)
        q=self.run_pair('month')
        self.assertEqual(q['calendar']['days'],2)
        self.assertEqual(q['metrics']['st']['total']['right'],14*48)
        self.assertEqual(q['metrics']['st']['points'][0]['label'],'02-01 至 02-02')
        self.assertIn('气象',''.join(q['warnings']))
        self.assertIn('步长',self.run_pair('step')['metrics']['st']['reason'])
        self.right.update(start=(7,19))
        self.assertFalse(self.run_pair()['available'])

    def test_missing_companions_and_independent_totals(self):
        self.left['omit']=['hl','sl','qh','qc']
        q=self.run_pair()['metrics']
        self.assertTrue(q['zt']['available'] and q['ss']['available'])
        self.assertIsNone(q['st']['total'])
        self.assertEqual(q['sl']['points'],[])
        self.left['omit']=['sl','hl']
        q=self.run_pair()['metrics']
        self.assertEqual(q['st']['total']['left'],14*72)
        self.assertEqual(q['st']['sources']['left']['formula'],'qh + qc')
        self.assertFalse(q['lt']['available'])
        self.left['omit']=['qh','qc']
        self.assertEqual(self.run_pair()['metrics']['qc']['total']['left'],14*72)

    def test_ambiguous_or_missing(self):
        for failure in ('gap','duplicate','bad_unit','avg','omit_b'):
            with self.subTest(failure):
                self.right={failure:'sl'}
                m=self.run_pair()['metrics']
                self.assertFalse(m['sl']['available'])
                self.assertTrue(m['ss']['available'])
                self.assertTrue(m['zt']['available'])
        self.right={'orphan':True}
        self.assertFalse(self.run_pair()['available'])
        self.assertTrue(self.run_pair(zone='A')['available'])

    def test_direct_totals_reconciled(self):
        self.right['mismatch']=True
        m=self.run_pair()['metrics']
        self.assertFalse(m['st']['available'])
        self.assertFalse(m['qc']['available'])
        self.assertTrue(m['sl']['available'])
        self.assertTrue(m['qh']['available'])

    def test_month_reconciliation(self):
        self.right['wrong_month']=True
        m=self.run_pair()['metrics']
        self.assertFalse(m['zc']['available'])
        self.assertTrue(m['st']['available'])

    def test_no_ambient_loads_or_cross_building_alias(self):
        self.right['mode']='natural'
        m=self.run_pair()['metrics']['zt']
        self.assertIn('自然室温',m['reason'])
        self.assertIsNone(m['total'])
        self.right={'building':'elsewhere'}
        self.assertFalse(self.run_pair(zone='A')['available'])
        self.assertEqual(self.run_pair()['zones'],['building'])

    def test_read_only_under_restricted_scope(self):
        self.left['review']=dict(eligible=False,reason='仅核对日历')
        self.assertIn('仅核对日历',self.run_pair()['metrics']['zc']['reason'])
        self.assertFalse(self.run_pair()['available'])


if __name__=='__main__':
    unittest.main()
