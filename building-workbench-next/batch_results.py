"""Version-bound batch views and immutable exports; never dispatches jobs."""
from pathlib import Path
import math
import statistics
import tempfile
import zipfile
import json
import re
from foundation import ROOT, read_json, write_json, sha, digest, owned, loads, now
from record_store import Store
from comparison_results import batch_rows, execution
from result_exports import csv_bytes
from research_input_notes import export_text
from site_recalculation import BEIJING_STEP_NOTE, allowed_steps, beijing_profile, links, step_label

STATUS = dict(passed='核验通过',reused='已复用',review='待复核',pending='排队',running='计算中',
              failed='失败',interrupted='中断',cancelled='已取消',excluded='来源待核对')
NOTE = '负荷为所选时段的显热冷热需求，不是设备耗电量。气候汇总仅纳入通过核验的温控结果，类内代表地点等权，范围为地点最小/最大值；不表示置信区间或全球建筑总量。'


def aggregate(rows, classes, area):
    output=[]
    for c in classes:
        selected=[r for r in rows if r['climate']==c['climate'] and r['mode']=='controlled']
        valid=[r for r in selected if r['accepted'] and r.get('loads') is not None]
        row=dict(climate=c['climate'],name=c['name'],selected_sites=len(selected),valid_sites=len(valid),
                 status='no_data' if not valid else 'partial' if len(valid)<len(selected) else 'available')
        for metric in ('heating','cooling','total'):
            values=[r['loads'][metric+'_kWh'] for r in valid]
            for stat,fn in [('mean',statistics.fmean),('min',min),('max',max)]:
                row[metric+'_kWh_'+stat]=fn(values) if values else None
                row[metric+'_MJ_m2_'+stat]=row[metric+'_kWh_'+stat]*3.6/area if values and area else None
        row['step_label']=step_label(r['step_minutes'] for r in valid if 'step_minutes' in r)
        output.append(row)
    return output


def _historical_sensors(saved, frozen, plan):
    """Accept extra output requests only in the read-only view of this very batch."""
    original = saved.get('execution', {})
    points = frozen.get('execution', {}).get('wall_observations')
    if (not isinstance(points, dict) or 'wall_observations' in original
            or set(points) != {'building_id','frequency','points'}
            or points['building_id'] != saved['factors']['building']['id']
            or not isinstance(points['points'], list) or not points['points']
            or points['frequency'] not in ('Hourly','Timestep')
            or digest(frozen) != plan['record_sha256']
            or digest(dict(saved, execution=dict(original,wall_observations=points))) != plan['record_sha256']):
        raise ValueError('所选批次与方案存档不同，不能替换为当前版本。')
    evidence = dict(frequency=points['frequency'], points=points['points'])
    if not plan['cases'] or any(c.get('wall_observations') != evidence for c in plan['cases']):
        raise ValueError('冻结测点与算例清单不同，请核对原批次。')
    return frozen


def build(ident, catalog, root=ROOT):
    from execution_queue import Queue
    q=Queue(root)
    def jobs():
        with q.db() as db:return ([dict(j) for j in db.execute('SELECT * FROM jobs WHERE batch=? ORDER BY idx',(ident,))],links(db,ident))
    for _ in range(3):
        before=jobs();result=_build(ident,catalog,root)
        if jobs()==before:return result
    raise ValueError('计算状态正在变化，请稍后刷新本批结果。')


def _build(ident, catalog, root=ROOT):
    batches=batch_rows(root,ident)
    if len(batches)!=1:raise ValueError('未找到批次。')
    b=batches[0];plan=loads(b['plan'])
    record=Store(catalog,root).get(plan['record_id'],plan['revision'])
    if not plan.get('record_sha256'):
        raise ValueError('原批次缺少冻结方案摘要，无法确认方案版本。请核对原清单。')
    if digest(record) != plan['record_sha256']:
        from reference_readiness import frozen_batch
        _,snapshot,_=frozen_batch(b,root)
        record=_historical_sensors(record,snapshot,plan)
    modes=sorted({c['mode'] for c in plan['cases']})
    sources={mode:execution(record,ident,mode,root) for mode in modes}
    area=plan['conditioned_area_m2']
    if area is not None and (isinstance(area,bool) or not isinstance(area,(int,float)) or not math.isfinite(area) or area<=0):
        raise ValueError('温控面积记录无效。')
    rows=[]
    for c in plan['cases']:
        r=sources[c['mode']]['cases'][c['site_id']];site=catalog['sites'][c['site_id']]
        review=r.get('evidence',{}).get('scientific_review')
        accepted=r['status'] in ('passed','reused')
        rows.append(dict(r,index=c['index'],site_id=c['site_id'],city=c['city'],
            climate=site.get('climate') or '',site_kind=site.get('site_kind') or '地点',
            country=site.get('country') or '',latitude=site.get('latitude'),longitude=site.get('longitude'),
            accepted=accepted,acceptance='reviewed' if review else 'passed' if accepted else r['status'],
            status_label=review['label'] if review else STATUS.get(r['status'],r['status']),review_info=review,
            pending_warnings=r.get('pending_warnings',[]),error=None,
            loads_MJ_m2={k.replace('_kWh','_MJ_m2'):v*3.6/area for k,v in r['loads'].items()} if area and r.get('loads') else None))
    # Failure and interruption explanations are queue metadata, not zero loads.
    from execution_queue import Queue
    q=Queue(root)
    with q.db() as db:
        candidates=links(db,ident)
        jobs={j['idx']:dict(j) for j in db.execute('SELECT * FROM jobs WHERE batch=?',(ident,))}
    from execution_failure_view import describe
    from calendar_adoption import label
    for r in rows:
        if r['status']=='excluded' and r.get('choice_error'):
            r.update(error=r['choice_error'], recalculations=[], original_step_minutes=r['step_minutes'])
            continue
        job=jobs.get(r['index'])
        if job is None:raise ValueError('任务登记发生变化，请刷新本批结果。')
        case=plan['cases'][r['index']]
        step=case['step_minutes']
        adoption=label(root,job)
        if adoption:r['calendar_adoption']=adoption
        r['error']=job['error'] if r['status']=='failed' else None
        r['recalculations']=[s for s in candidates if s['idx']==r['index']]
        if job['status']=='failed' and not plan.get('site_recalculation'):
            r['failed_attempt']=job['attempt']
            r['available_steps']=allowed_steps(record,step) if r['status']=='failed' else []
        if job['status'] in ('passed','reused') and not plan.get('site_recalculation'):
            r['comparison_attempt']=job['attempt']
            r['available_steps']=allowed_steps(record,step,'comparison')
        # Local retries inherit the frozen profile. A failed job may have no output inventory.
        if 'available_steps' in r and ('variable_profile' in case or
                                       (plan.get('probe_derivation') or {}).get('tier')=='variables'):
            r['step_calibration_bound']=True
            r['available_steps']=[s for s in r['available_steps'] if s==step]
        if beijing_profile(record):
            r['step_note']=BEIJING_STEP_NOTE
        r['original_step_minutes']=step
        if r['status']=='failed':r['failure_info']=describe(jobs[r['index']],root)
    counts=dict(total=len(rows),completed=sum(bool(r.get('artifacts')) for r in rows),
        accepted=sum(r['accepted'] for r in rows),reviewed=sum(r['acceptance']=='reviewed' for r in rows),
        routine_passed=sum(r['acceptance']=='passed' for r in rows),
        pending_review=sum(r['status']=='review' for r in rows),
        unfinished=sum(r['status'] in ('pending','running','interrupted') for r in rows),
        failed=sum(r['status']=='failed' for r in rows),cancelled=sum(r['status']=='cancelled' for r in rows))
    result=dict(id=ident,record_name=plan['record_name'],record_id=plan['record_id'],revision=plan['revision'],
        bundle_id=plan['bundle_id'],plan_sha256=b['checksum'],record_sha256=digest(record),
        period=record['factors']['scope']['period'],step_minutes=rows[0]['step_minutes'] if rows and len({r['step_minutes'] for r in rows})==1 else None,
        step_label=step_label(r['step_minutes'] for r in rows),site_recalculation=plan.get('site_recalculation'),
        annual=record['factors']['scope']['period']==[1,1,12,31],conditioned_area_m2=area,
        counts=counts,modes=modes,results=rows,
        classes=aggregate(rows,(catalog['global_bundle'].get('historical') or {'dataset':{'classes':catalog['global_bundle']['classes']}})['dataset']['classes'],area),
        energy_basis='显热冷热需求 / kWh',note=NOTE)
    from research_input_notes import describe
    result['research_input_note']=describe(record,catalog)
    result['dataset_sha256']=digest(result)
    return result


def tables(data, daily_by_case=None):
    from research_input_notes import export_text
    note=data.get('research_input_note')
    sites=[];monthly=[];daily=[];temperatures=[];systems=[];reviews=[]
    for r in data['results']:
        common={k:r[k] for k in ('index','site_id','city','climate','site_kind','mode','status','acceptance','accepted')}
        from review_annotations import summary
        original=r.get('evidence',{}).get('original_failure',{})
        common.update(step_minutes=r['step_minutes'],original_step_minutes=r.get('original_step_minutes',r['step_minutes']),
                      adopted_from_batch=r['evidence']['batch_id'] if original else '',
                      original_failed_attempt=original.get('attempt',''),confirmed_at=original.get('adopted',''))
        common.update(review_note=summary(r.get('review_info')),review_status=r['status_label'])
        common.update(data_retention=r.get('data_retention',{}).get('mode','full_evidence'))
        common.update(research_input_status=note['status'] if note else '',research_input_note=export_text(note))
        sites.append(dict(common,period='-'.join(map(str,r['period'])),step_minutes=r['step_minutes'],days=r.get('days'),
            **{k:r.get('loads',{}).get(k) if r.get('loads') is not None else None for k in ('heating_kWh','cooling_kWh','total_kWh')},
            **{k:r.get('loads_MJ_m2',{}).get(k) if r.get('loads_MJ_m2') is not None else None for k in ('heating_MJ_m2','cooling_MJ_m2','total_MJ_m2')},
            pending_warnings='；'.join(r['pending_warnings']),excluded_reason='' if r['accepted'] else r['error'] or r['status_label']))
        for m in r.get('monthly',[]):monthly.append(dict(common,**m))
        if daily_by_case:
            daily.extend(dict(common,**day) for day in daily_by_case.get(r['index'],()))
        for t in r.get('temperatures',[]):temperatures.append(dict(common,**t))
        for s in r.get('rooms',[]):systems.append(dict(common,**s))
        if r['review_info']:reviews.append(dict(common,**r['review_info']))
    # Keep all existing columns in place. Any per-case table can be read outside its ZIP.
    origins = {}
    for case in data['results']:
        evidence = case.get('evidence') or {}
        available = bool(evidence.get('result_sha256'))
        origins[case['index']] = dict(selected_batch=data['id'],
            source_batch=evidence.get('batch_id', '') if available else '',
            source_index=evidence.get('index', '') if available else '',
            summary_sha256=evidence.get('result_sha256') or '')
    for sheet in (sites, monthly, daily, temperatures, systems):
        for row in sheet:
            row.update(origins[row['index']])
    return dict(sites=sites,monthly=monthly,daily=daily,room_temperatures=temperatures,system_loads=systems,climates=data['classes']),reviews


def load_export(ident, root=ROOT):
    if not re.fullmatch(r'batch_export_[a-f0-9]{32}',str(ident)):raise ValueError('批次导出编号不正确。')
    folder=owned(Path(root)/'data/batch-exports'/ident,root);receipt=read_json(folder/'receipt.json')
    for name,h in receipt['files'].items():
        if sha(owned(folder/name,folder))!=h:raise ValueError('批次导出文件内容发生变化。')
    return folder,receipt


def export(data, root=ROOT, selection=None, inventory_sha256=None):
    from batch_timeseries import inspect, selected_pairs
    if not data['counts']['completed']:raise ValueError('本批尚无已完成结果。')
    pairs=selected_pairs([] if selection is None else selection)
    parent=owned(Path(root)/'data/batch-exports',root)
    parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='prep-',dir=parent) as temp:
        stage=Path(temp)/'package'
        stage.mkdir()
        daily_by_case={}
        warnings=[]
        if pairs:
            inventory=inspect(data,root,pairs,stage,daily_by_case)
            if inventory_sha256!=inventory['inventory_sha256']:
                raise ValueError('可导出的时序资料已变化，请重新打开导出选项。')
            available={(r['group'],r['frequency']) for r in inventory['choices']}
            if not set(pairs)<=available:raise ValueError('所选指标缺少对应频率的原始数据。')
            warnings=[dict(index=c['index'],city=c['city'],warning=c['daily_source']['warning'])
                      for c in inventory['cases'] if c.get('daily_source',{}).get('warning')]
            write_json(stage/'series-index.json',dict(selection=pairs,**inventory),root)
        return _publish(data,root,stage,pairs,inventory_sha256 if pairs else None,daily_by_case,warnings)


def _publish(data,root,stage,pairs,inventory_sha256,daily_by_case,warnings):
    key=digest(dict(annotations=sha(ROOT/'review_annotations.py'),dataset=data['dataset_sha256'],exporter=sha(ROOT/'batch_results.py'),reviewer=sha(ROOT/'review_evidence.py'),csv_writer=sha(ROOT/'result_exports.py'),
                    selection=pairs,inventory=inventory_sha256,daily_warnings=warnings,series=sha(ROOT/'batch_timeseries.py'),reader=sha(ROOT/'result_timeline.py')))
    ident='batch_export_'+key[:32];folder=owned(Path(root)/'data/batch-exports'/ident,root)
    if folder.exists():return load_export(ident,root)[1]
    write_json(stage/'dataset.json',data,root)
    outputs,reviews=tables(data,daily_by_case)
    from review_annotations import annotate,export_notes
    export_notes(stage,data,root)
    for name,rows in outputs.items():
        if rows:(stage/(name+'.csv')).write_bytes(csv_bytes(annotate(rows,data)))
    write_json(stage/'review-notes.json',reviews,root)
    # Small original/evidence documents travel with the export. Raw SQL and
    # weather remain linked by identity and hash rather than being duplicated.
    documents={}
    for r in data['results']:
        v=r['review_info']
        if not v:continue
        for key in ('original_result','evidence'):
            p=Path(v[key]);h=v[key+'_sha256']
            if sha(p)!=h:raise ValueError('导出期间复核依据发生变化，请重新读取。')
            name='review-evidence/'+h+'.json'
            if name not in documents:
                target=stage/name;target.parent.mkdir(exist_ok=True);target.write_bytes(p.read_bytes())
                if sha(target)!=h:raise ValueError('导出期间复核依据发生变化，请重新读取。')
                documents[name]=h
    write_json(stage/'review-evidence-index.json',documents,root)
    descriptions={
        'monthly':'时段内各月的显热需求，首尾月可能只有部分日期。',
        'room_temperatures':'房间时段均温与极值（°C）。',
        'system_loads':'各 IdealLoads 系统的显热需求（kWh），系统名未映射为房间名。',
        'climates':'仅汇总已接受的温控算例，无有效地点的气候类型保留空值。'}
    summaries='\n'.join(f'{name}.csv {note}' for name,note in descriptions.items() if outputs[name])
    evidence_note='review-evidence/ 保存原汇总与接受依据。' if documents else ''
    text=f'''批次：{data['record_name']}，版本 {data['revision']}
时段：{data['period']}；各算例实际步长：{data.get('step_label',data['step_minutes'])}；核实温控面积：{data['conditioned_area_m2']} m²。
已接受 {data['counts']['accepted']}/{data['counts']['total']} 项，其中附说明接受 {data['counts']['reviewed']} 项；待复核 {data['counts']['pending_review']} 项。
{data['note']}
{export_text(data.get('research_input_note'))}

sites.csv 保留全批次各算例的时段显热需求（kWh）和状态。空白表示缺项。index 与来源索引从 0 起，case-*.csv 文件编号和“算例”列从 1 起。
按算例的表格中，selected_batch 与 index 标识所选批次和算例，source_batch 与 source_index 标识实际取值位置，summary_sha256 为结果摘要。补算被采用时两处可能不同。缺少结果时取值信息留空。
{summaries}
{detail_note(pairs,daily_by_case,warnings)}
没有核实面积时，MJ/m² 留空。Csc 等无有效地点的类型保留无数据；零负荷与缺失有区别。

可在 Origin 导入上述 CSV，按列名识别指标与单位。类内 min/max 是地点范围，不是统计误差。
这是单方案的负荷结果，不是材料节能量；比较材料效果需使用共同建筑、运行设置、气象和求解设置的配对结果。

review-notes.json 保存已接受警告及适用范围。{evidence_note}
dataset.json 保存任务身份、来源路径及摘要；原始模型、气象和 SQL 保持原位置，未打包复制。
本包固定导出时的快照，后续计算或复核完成后需刷新并重新导出。筛选页面只影响显示，导出包含完整批次。
数据标识：{data['dataset_sha256']}
'''
    (stage/'阅读说明.txt').write_text(text,'utf-8-sig')
    from summary_retention import export_notice
    export_notice(stage,data)
    files={str(p.relative_to(stage)).replace('\\','/'):sha(p) for p in stage.rglob('*') if p.is_file()}
    with zipfile.ZipFile(stage/'batch.zip','w',zipfile.ZIP_DEFLATED) as z:
        for name in files:z.write(stage/name,name)
        z.writestr('receipt.json',json.dumps(dict(dataset_sha256=data['dataset_sha256'],selection=pairs,files=files,new_simulations=0),ensure_ascii=False,indent=2))
    files['batch.zip']=sha(stage/'batch.zip')
    receipt=dict(id=ident,created=now(),dataset_sha256=data['dataset_sha256'],batch_id=data['id'],counts=data['counts'],selection=pairs,files=files,new_simulations=0,daily_warnings=warnings)
    write_json(stage/'receipt.json',receipt,root)
    try:stage.rename(folder)
    except FileExistsError:return load_export(ident,root)[1]
    return receipt


def detail_note(pairs,daily_by_case,warnings):
    from batch_timeseries import GROUPS
    if not pairs:
        return '本次只选基础汇总，不含时序明细。'
    chosen='、'.join(GROUPS[g]+' / '+f for g,f in pairs)
    lines=[f'本次标准明细为 {chosen}。case-*.csv 按算例保存所选类别中实际记录的对象和原频率读数。',
           'series-index.json 列出可用频率、文件、行数、结果与 SQL 摘要、缺项原因。case-*.csv 末列记录所选批次及实际读取的 SQL 变量编号。时间为模拟当地的区间结束时刻。']
    if ('loads','Daily') in pairs:
        if daily_by_case:
            lines.append(f'daily.csv 仅含 {len(daily_by_case)} 个算例的整栋原生逐日显热需求。每算例每天一行，供暖、制冷及合计单位 kWh。')
            lines.extend(f"算例 {w['index']+1} · {w['city']} · {w['warning']}" for w in warnings)
        else:
            lines.append('只有系统逐日明细。没有算例具备完整的整栋原生日表，本包不含 daily.csv。')
    groups={g for g,_ in pairs}
    if 'loads' in groups:
        lines.append('系统显热原单位 J，除以 3600000 得 kWh。本包不从逐步记录另算日表。整栋逐日汇总请到地点冷热图核对来源。')
    if 'schedules' in groups:
        lines.append('共享作息的读数保存一次。有共用名称时可从 *-schedule-names.csv 查找对应关系。')
    if groups.intersection(('thermal','optical')):
        lines.append('热阻状态为 C 态占比，光学状态为 A 面朝外占比。原值 0.5 表示 50%。仅原记录含切换次数时列出次数。')
    return '\n'.join(lines)
