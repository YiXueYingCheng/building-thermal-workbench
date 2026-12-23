"""Small, synthetic formal-period records. Exercise the real ZIP writer, no service."""
import csv
import io
import json
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import batch_results as packages
import batch_timeseries as detail
import result_timeline as timeline
import test_daily_load_derivation as fixtures
from foundation import digest, sha


class StandardPackage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.record = record = {'factors': {'condition': {'controls': []}}}
        self.data = dict(id='batch-demo', record_id='scheme', revision=1, record_name='demo',
                         record_sha256=digest(record), dataset_sha256='d'*64, step_minutes=30,
                         conditioned_area_m2=None, note='', classes=[], results=[],
                         counts=dict(total=0, accepted=0, completed=0, reviewed=0, pending_review=0))
        self.samples = {}
        self.enterContext(patch.object(detail, 'current'))
        self.enterContext(patch.object(detail, 'Store')).return_value.get.return_value = record
        self.enterContext(patch.object(detail, 'source', self.source))

    def add(self):
        sample = fixtures.BuildingDays()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        index = len(self.samples)
        self.samples[index] = sample
        self.data['period'] = sample.raw['period']
        self.data['results'].append(dict(
            index=index, city='Town', site_id=str(index), site_kind='fixture', climate='test',
            mode='controlled', status='passed', status_label='通过', acceptance='passed', accepted=True,
            step_minutes=30, review_info=None, pending_warnings=[], period=sample.raw['period'],
            loads=sample.raw['loads'], evidence=dict(batch_id='source-'+str(index), index=0,
                                                    result_sha256='r', identity='i')))
        for key in ('total', 'accepted', 'completed'):
            self.data['counts'][key] += 1
        return sample

    @contextmanager
    def source(self,root,batch,index,budget):
        self.assertEqual(index, 0)
        sample = self.samples[int(batch.split('-')[1])]
        model = root/(batch+'.marker')
        model.write_text(json.dumps(sample.model), encoding='utf8')
        with patch.object(timeline, 'model_binding', return_value=(model,timeline.stamp(model),sha(model))):
            yield sample.db,sample.raw,1,dict(sample.meta,summary_sha256='r',identity='i',sql_sha256='sql')

    def package(self, freq=None, group='loads'):
        opts = detail.inspect(self.data,self.root)
        receipt = packages.export(self.data,self.root,[[group,freq]] if freq else [],opts['inventory_sha256'])
        path,_ = packages.load_export(receipt['id'],self.root)
        with zipfile.ZipFile(path/'batch.zip') as z:
            self.assertEqual(set(z.namelist()),(set(receipt['files'])-{'batch.zip'})|{'receipt.json'})
            files={name:z.read(name).decode('utf-8-sig') for name in z.namelist()}
        return files, receipt

    def test_stack_control_percentages_and_counts_are_distinct(self):
        s=self.add()
        s.native()
        self.record['factors']['condition']['controls'].append(
            dict(channel='thermal',mode='feedback',target_ids=['S_10'],layer_number=2))
        self.data['record_sha256']=digest(self.record)
        s.db.executescript("""
          INSERT INTO ReportDataDictionary VALUES(51,0,'Avg','EMS','NX_SC_StackStateOutput','Daily','',NULL);
          INSERT INTO ReportDataDictionary VALUES(52,0,'Sum','EMS','NX_SC_StackChangedOutput','Daily','',NULL);
          INSERT INTO ReportData VALUES(49,51,0.25),(99,51,1),(49,52,2),(99,52,0);
        """)
        files,_=self.package('Daily','thermal')
        rows=list(csv.DictReader(io.StringIO(files['case-001.csv'])))
        states=[r for r in rows if r['原变量']=='NX_SC_StackStateOutput']
        counts=[r for r in rows if r['原变量']=='NX_SC_StackChangedOutput']
        self.assertEqual([float(r['原始数值']) for r in states],[0.25,1])
        self.assertEqual([float(r['状态占比_%']) for r in states],[25,100])
        self.assertTrue(all('受控层' in r['数值含义'] and '压缩' not in r['数值含义'] for r in states))
        self.assertEqual([float(r['原始数值']) for r in counts],[2,0])
        self.assertTrue(all(not r['状态占比_%'] and '切换次数' in r['数值含义'] for r in counts))
        for bad in (-0.01,1.01):
            with self.subTest(value=bad),self.assertRaisesRegex(ValueError,'材料状态占比超出范围'):
                s.db.execute('UPDATE ReportData SET Value=? WHERE ReportDataDictionaryIndex=51 AND TimeIndex=49',(bad,))
                self.package('Daily','thermal')

    def test_base_and_step_only_never_invent_daily(self):
        self.add()
        base,_=self.package()
        self.assertIn('sites.csv',base)
        self.assertNotIn('monthly.csv',base['阅读说明.txt'])
        self.assertNotIn('series-index.json',base)
        self.assertNotIn('daily.csv',base)
        files,_=self.package('Zone Timestep')
        self.assertNotIn('daily.csv',files)
        self.assertIn('地点冷热图',files['阅读说明.txt'])
        rows=list(csv.DictReader(io.StringIO(files['case-001.csv'])))
        self.assertEqual(len(rows),2*48*4)
        self.assertEqual({r['原单位'] for r in rows},{'J'})
        self.assertEqual(rows[-1]['区间结束时刻'],'24:00')
        self.assertEqual(sum(float(r['原始数值']) for r in rows),16*3600000)

    def test_partial_systems_can_export_just_their_native_detail(self):
        s=self.add()
        s.native()
        s.db.execute('DELETE FROM ReportData WHERE ReportDataDictionaryIndex IN (33,34)')
        # System B still has dictionary rows but no readings in the formal period.
        files,_=self.package('Daily')
        self.assertNotIn('daily.csv',files)
        self.assertIn('不含 daily.csv',files['阅读说明.txt'])
        self.assertNotIn('请先打开',files['阅读说明.txt'])
        item=json.loads(files['series-index.json'])['cases'][0]
        self.assertEqual(item['rows'],4)
        self.assertIn('没有读数',item['building_daily_issue'])
        self.assertNotIn('daily_source',item)

    def test_mixed_coverage_and_verified_alias(self):
        a=self.add()
        a.native()
        b=self.add()
        b.native()
        b.db.execute('DELETE FROM ReportDataDictionary WHERE ReportDataDictionaryIndex IN (33,34)')
        a.db.execute("INSERT INTO ReportDataDictionary SELECT 55,IsMeter,Type,KeyValue,Name,ReportingFrequency,Units,ScheduleName FROM ReportDataDictionary WHERE ReportDataDictionaryIndex=32")
        a.db.execute("INSERT INTO ReportData SELECT TimeIndex,55,Value FROM ReportData WHERE ReportDataDictionaryIndex=32")
        a.raw['variable_outputs']={'identical_series':[dict(ids=[32,55],sha256='e'*64)]}
        files,receipt=self.package('Daily')
        self.assertEqual(receipt['daily_warnings'],[])
        entries=json.loads(files['series-index.json'])['cases']
        self.assertEqual([c['rows'] for c in entries],[8,4])
        self.assertIn(['loads','Daily',4],entries[0]['series_counts'])
        self.assertEqual(entries[0]['daily_source']['kind'],'native')
        self.assertIn('完整覆盖',entries[1]['building_daily_issue'])
        self.assertIn('仅含 1 个算例',files['阅读说明.txt'])
        days=list(csv.DictReader(io.StringIO(files['daily.csv'])))
        self.assertEqual([r['index'] for r in days],['0','0'])
        self.assertEqual([float(r['cooling_kWh']) for r in days],[7,3])
        self.assertEqual([r['daily_warning'] for r in days],['',''])

    def test_detached_csv_keeps_parent_and_actual_case_even_for_nonzero_selected_index(self):
        sample=self.add()
        sample.native()
        case=self.data['results'][0]
        case['index']=6
        case['evidence']['original_failure']=dict(batch_id='batch-demo',index=6,attempt='old',adopted='now')
        files,_=self.package('Daily')
        for name in ['sites.csv','daily.csv']:
            rows=list(csv.DictReader(io.StringIO(files[name])))
            self.assertTrue(rows)
            for row in rows:
                self.assertEqual([row[k] for k in ('selected_batch','index','source_batch','source_index','summary_sha256')],
                                 ['batch-demo','6','source-0','0','r'])
        lines=list(csv.DictReader(io.StringIO(files['case-007.csv'])))
        self.assertEqual({r['SQL变量编号'] for r in lines},{'31','32','33','34'})
        for row in lines:
            self.assertEqual([row[k] for k in ('所选批次','算例','结果来源批次','来源索引_从0起')],
                             ['batch-demo','7','source-0','0'])
        meta=json.loads(files['series-index.json'])['cases'][0]
        self.assertEqual([meta[k] for k in ('selected_batch','index','source_batch','source_index','summary_sha256','sql_sha256')],
                         ['batch-demo',6,'source-0',0,'r','sql'])
        case.update(status='failed',accepted=False,evidence={'batch_id':'batch-demo','index':6},
                    loads=None,error='no readings')
        tables,_=packages.tables(self.data)
        failure=tables['sites'][0]
        self.assertEqual(failure['selected_batch'],'batch-demo')
        self.assertEqual([failure[k] for k in ('source_batch','source_index','summary_sha256')],['','',''])

    def test_present_but_truncated_native_series_stops_export(self):
        s=self.add()
        s.native()
        s.db.execute('DELETE FROM ReportData WHERE TimeIndex=99 AND ReportDataDictionaryIndex=32')
        with self.assertRaisesRegex(ValueError,'明细导出未完成'):
            self.package('Daily')
        self.assertFalse(list(self.root.rglob('batch.zip')))

    def test_conflict_preserves_native_and_attaches_warning(self):
        s=self.add()
        s.native()
        # Two days in one month. Keep totals and swap 1 kWh between native days.
        s.db.executescript("""
          UPDATE Time SET Month=1,Day=30 WHERE Month=1 AND Day=31 AND IntervalType<>3;
          UPDATE Time SET Month=1,Day=31 WHERE Month=2 AND IntervalType<>3;
          DELETE FROM ReportData WHERE TimeIndex=100;
          DELETE FROM Time WHERE TimeIndex=100;
          UPDATE Time SET SimulationDays=2 WHERE TimeIndex=50;
          UPDATE ReportData SET Value=Value+CASE ReportDataDictionaryIndex
            WHEN 12 THEN 7200000 WHEN 13 THEN 14400000 WHEN 14 THEN 3600000 ELSE 0 END WHERE TimeIndex=50;
          UPDATE ReportData SET Value=Value+3600000 WHERE TimeIndex=49 AND ReportDataDictionaryIndex=32;
          UPDATE ReportData SET Value=Value-3600000 WHERE TimeIndex=99 AND ReportDataDictionaryIndex=32;
        """)
        s.model['RunPeriod']['a'].update(begin_day_of_month=30,end_month=1,end_day_of_month=31)
        s.raw['period'][:]=[1,30,1,31]
        s.raw['monthly']=[dict(month=1,**s.raw['loads'])]
        files,receipt=self.package('Daily')
        days=list(csv.DictReader(io.StringIO(files['daily.csv'])))
        self.assertEqual([float(r['cooling_kWh']) for r in days],[8,2])
        note=json.loads(files['series-index.json'])['cases'][0]['daily_source']['warning']
        self.assertIn('冲突',note)
        self.assertIn(note,files['阅读说明.txt'])
        self.assertEqual(receipt['daily_warnings'][0]['warning'],note)
        self.assertTrue(all(r['daily_warning']==note for r in days))
