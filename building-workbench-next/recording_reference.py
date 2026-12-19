"""Read-only, version-specific evidence for the four recording choices."""
from pathlib import Path
from math import isfinite
from statistics import median
import re
import sqlite3

from foundation import read_json, sha, owned, digest
from output_costs import basis, _check
from execution_inputs import compact_model
from output_resolution import days
from output_tiers import prepare, require
from probe_costs import preview as probe_cost, device_key
from result_timeline import source
from spectral_response import frozen_model, registered_input
import variable_samples as samples
import variable_retention


def resource(row, method):
    return dict(method=method, run_bytes=row.get('run_bytes'), elapsed_seconds=row.get('elapsed_seconds'),
                peak_gib=row.get('peak_gib', row.get('observed_peak_gib')))


def timing_pair(root, model, case, files, spec):
    """Return two observations for display only. They cannot change a budget or gate."""
    try:
        original = digest(model)
        path = owned(root/'data/observation-samples'/(original+'.json'),root)
        sample = read_json(path)
        key = basis(model,case,files,device_key())
        rows = [sample['original'],sample['envelope']]
        for row,expected in zip(rows,(original,digest(spec['model']))):
            _check(row)
            if row['basis'] != key or row['model_digest'] != expected or not row.get('elapsed_seconds'):
                return None
        a,b = rows
        if (a['model_digest']==b['model_digest'] or b['sql_bytes']<=a['sql_bytes']
                or b['rows']<=a['rows'] or b['rows']-a['rows']!=spec['estimate']['added_readings']):
            return None
        return dict(compact=a['elapsed_seconds'],envelope=b['elapsed_seconds'])
    except (ValueError, KeyError, OSError, TypeError, AttributeError, OverflowError):
        return None


def history_key(model, case, files):
    """Exact source and inputs, excluding the machine. Only for indicative timings."""
    weather = case['dependencies'][case['weather']]
    require(bool(files) and bool(weather), '缺少原引擎或气象信息。')
    return digest(dict(model=digest(model),engine=sorted(files.values()),weather=weather,
                       dependencies=sorted(case['dependencies'].values()),
                       site=case['site_id'],step=case['step_minutes'],period=case['period'],
                       mode=case['mode'],observer=case.get('warmup_observer')))


def development_timings(root, model, case, files, detail, envelope):
    """Optional offline history. Never combine developer observations with local samples."""
    try:
        if not 0 <= detail < envelope:
            return None
        key = history_key(model,case,files)
        path = owned(root/'data/observation-samples/recording-history'/(key+'.json'),root)
        if not path.is_file() or path.stat().st_size > 65536:
            return None
        doc = read_json(path)
        data = doc['payload']
        if (data['schema'] != 1 or data['key'] != key or digest(data)!=doc['checksum']
                or data['clock']!='process_wall_seconds' or data['readings']!=[detail,envelope]):
            return None
        result = {}
        ids = set()
        for kind in ('compact','envelope'):
            runs = data[kind]
            if not isinstance(runs,list) or not 2<=len(runs)<=100:
                return None
            times = []
            for row in runs:
                ident,t = row['id'],row['seconds']
                if (not re.fullmatch(r'[0-9a-f]{64}',ident) or ident in ids or
                        type(t) not in (float,int) or not isfinite(t) or t<=0):
                    return None
                ids.add(ident)
                times.append(t)
            result[kind] = dict(n=len(times),low=min(times),high=max(times),median=median(times))
        return result
    except (ValueError,KeyError,TypeError,OSError,AttributeError,OverflowError):
        return None


def main_requests(root, plan, case, model):
    """Rebuild only the requests made before probes and warm-up observations."""
    bundle = plan['bundle_id']
    require(re.fullmatch(r'inputs_[0-9a-f]{32}', bundle), '原输入包编号无法核对。')
    folder = root / 'data' / 'model-inputs' / bundle
    manifest = folder / 'manifest.json'
    require(sha(manifest) == plan['bundle_sha256'], '原输入清单已改变。')
    row = read_json(manifest)['cases'][case['index']]
    require(all(row[k] == case[k] for k in ('site_id','period','mode','step_minutes')),
            '输入与原例的地点、时段、工况或步长不同。')
    path = (folder / row['model_file']).resolve()
    require(path.is_relative_to(folder.resolve()) and sha(path) == row['model_sha256'], '原输入无法核对。')
    requests = compact_model(read_json(path))['Output:Variable']
    require(all(model['Output:Variable'].get(k) == v for k,v in requests.items()), '主输出请求与原件不同。')
    return [r for r in requests.values() if r['reporting_frequency'] == 'Monthly']


def frequencies(dictionary, requests):
    """Expand only the main requests, using verified monthly variable identities."""
    groups = {key: set() for key in ('Daily', 'Hourly', 'Zone Timestep')}
    monthly = {}
    for frequency, name, key, unit, stat, kind, schedule in dictionary:
        if frequency != 'Monthly' and frequency not in groups:
            continue
        if schedule or not name or stat not in ('Avg', 'Sum'):
            return {}
        label = (name.casefold(), (key or '').casefold(), unit, stat, kind)
        if frequency == 'Monthly':
            monthly.setdefault(label[0], []).append(label)
        elif label in groups[frequency]:
            return {}
        else:
            groups[frequency].add(label)
    selected = set()
    for row in requests:
        key = (row.get('key_value') or '*').casefold()
        hits = [label for label in monthly.get(row['variable_name'].casefold(), ())
                if key in ('*', label[1])]
        if not hits or row.get('schedule_name') or len({h[1] for h in hits}) != len(hits):
            return {}
        selected.update(hits)
    return {freq: len(selected - existing) for freq,existing in groups.items()} if selected else {}


def full_block(entries):
    for freq, meter, schedule, stat in entries:
        if freq in ('Hourly','Daily'):
            label = '逐时' if freq=='Hourly' else '逐日'
            return f'原批次含{label}输出，全量记录暂不兼容。请选择其他原例。'
        if meter != 0 or schedule or freq not in ('Monthly','Run Period',samples.vo.FREQ) or stat not in ('Avg','Sum'):
            return '原例含表计、受作息限制或不支持的输出。请另选兼容的短例。'
    return ''


def detail_readings(db, case):
    """Estimate in-period detail only. Keep duplicate SQL identifiers distinct."""
    spans = {'Zone Timestep': 1440 // case['step_minutes'], 'Hourly': 24, 'Daily': 1}
    count = 0
    for freq, schedule, n in db.execute(
            'SELECT ReportingFrequency, ScheduleName, COUNT(*) FROM ReportDataDictionary '
            'WHERE IsMeter=0 GROUP BY ReportingFrequency, ScheduleName'):
        if freq in ('Monthly','Run Period'):
            continue
        if schedule or freq not in spans:
            return None
        count += n * spans[freq]
    return count * days(case['period'])


def reference(root, record, batch, index):
    require(isinstance(batch,str) and re.fullmatch(r'batch_[0-9a-f]{32}', batch)
            and re.fullmatch(r'0|[1-9][0-9]{0,6}',index), '请选择原批次和算例。')
    index = int(index)
    root = Path(root)
    with source(root, batch, index) as (db, raw, _, info):
        ref = dict(batch=batch, index=index, sha256=info['summary_sha256'])
        folder, case, saved, plan, job, _, token = registered_input(root, ref)
        require(token == info['view_token'] and saved == record and saved['revision'] == record['revision']
                and plan['record_id'] == record['id'] and plan['revision'] == record['revision'],
                '此结果与当前保存版本不一致，请重新选择。')
        require(job['status'] in ('passed','reused') and raw['status']=='passed'
                and not info['review_info'] and not raw.get('pending_warnings') and not raw.get('scientific_review'),
                '请选用没有用途限制且已自动核验通过的结果。')
        model = frozen_model(folder,case)
        contract = plan.get('output_contract','monthly_period_v1')
        result = dict(source=ref, city=case['city'], mode=case['mode'], period=case['period'],
                      step=case['step_minutes'], contract=contract, resources={})
        if case.get('variable_profile') or plan.get('probe_derivation'):
            result['derived'] = True
            return result
        surfaces = model.get('BuildingSurface:Detailed',{})
        result['surface_kinds'] = {
            pt['wall']:surfaces[pt['wall']].get('surface_type')
            for pt in (case.get('wall_observations') or {}).get('points',[])
            if pt.get('wall') in surfaces}
        result['resources'][contract] = resource(dict(run_bytes=raw.get('output_bytes'),
            elapsed_seconds=raw.get('elapsed_seconds'),peak_gib=raw.get('peak_gib')), 'original')
        result['detail'] = detail_readings(db,case)
        block = full_block(db.execute('SELECT DISTINCT ReportingFrequency, IsMeter, ScheduleName, Type '
                                      'FROM ReportDataDictionary'))
        if contract=='monthly_period_v1':
            try:
                requests = main_requests(root,plan,case,model)
                result['additional'] = frequencies(db.execute(
                    'SELECT ReportingFrequency, Name, KeyValue, Units, Type, TimestepType, ScheduleName '
                    'FROM ReportDataDictionary WHERE IsMeter=0'), requests)
            except (KeyError, IndexError, TypeError, ValueError, OSError):
                result['additional'] = {}
    try:
        spec = prepare(model,case,'envelope')
        if contract == 'envelope_probes_v1':
            result['envelope'] = result['detail']
        elif contract == 'monthly_period_v1' and result['detail'] is not None:
            result['envelope'] = result['detail'] + spec['estimate']['added_readings']
            history = development_timings(root,model,case,plan['engine_files'],result['detail'],result['envelope'])
            if history:
                result['development_timings'] = history
        if contract == 'monthly_period_v1':
            cost = probe_cost(root,model,case,plan['engine_files'],spec['estimate']['added_readings'],spec['model'])
            if cost['method'] != 'unknown':
                result['resources']['envelope_probes_v1'] = resource(cost.get('measured',cost),cost['method'])
            if cost['method']=='measured' and result.get('additional'):
                pair = timing_pair(root,model,case,plan['engine_files'],spec)
                if pair:
                    result['related_timings'] = pair
    except (ValueError,KeyError,TypeError,OSError):
        result['envelope_note'] = '缺少可核对的整栋记录样本。'
    try:
        require(not block,block)
        samples.vo.scope(model,dict(case,output_contract=contract))
    except ValueError as error:
        result['blocked'] = str(error)
        return result
    try:
        path = samples._path(root,ref)
        if not path.is_file():
            return result
        full = samples.prepare(root,ref,model,case,plan,raw)
        item = read_json(path)
        require(item['checksum']==full['variable_profile']['calibration'],'校准记录已变化。')
        result['full'] = full['estimate']['total_readings']
        result['resources']['variables'] = resource(full['cost'],
            'measured' if full['cost'].get('exact_trial') else 'sample')
        result['retention'] = variable_retention.describe(root,ref,item)
    except (KeyError,ValueError,OSError,TypeError,sqlite3.Error):
        result['note'] = '校准或留存依据不完整，请重新核对原件。'
    return result
