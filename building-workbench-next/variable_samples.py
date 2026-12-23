"""Import an explicitly trusted local short-run calibration, never a web path.

The planning side can derive requests only from a pair of actual, matched,
non-meter SQLs. All data needed to validate a completed run are frozen separately.
"""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sqlite3

from execution_inputs import load_review, observer_checksum
from foundation import digest, owned, read_json, sha, write_json
from history_locations import engine_location
import output_costs as costs
import output_experiment as experiment
from output_tiers import require
from result_timeline import source, ensure_closed_sql
from spectral_response import frozen_model, registered_input
import variable_outputs as vo


def _path(root, ref):
    return owned(root/'data/observation-samples'/('variables-v2-'+digest(ref)+'.json'),root)


def inspect_original(db,env,case,model,raw):
    """Check the observed grid against the source receipt, when available."""
    actual = vo.inspect_sql(db,env,case,model=model)
    if case.get('output_contract')=='timeseries_timestep_v1' and raw.get('time_detail'):
        receipt = raw['time_detail']
        for key in ('series_count','points_per_series','frequency'):
            require(key not in receipt or receipt[key]==actual['time_detail'][key],
                    '原库逐步清单与原批次登记不符，请先核对原件。')
    return actual


def _binding(model,case,plan,ref,sql):
    return dict(source=ref,identity=case['identity'],sql=sql,model=digest(model),device=vo.device(),
                basis=costs.basis(model,case,plan['engine_files'],vo.device()),
                engine=plan['engine'],observer=observer_checksum(plan['code_hashes']) if case.get('warmup_observer') else None)


def trial_observer(frozen, codes=None):
    """Only the installed observer may run. Keep the parent's checksum in binding."""
    if not frozen:
        return None
    current = Path(__file__).with_name('wb_warmup.py')
    actual = sha(current)
    if actual != frozen:
        contract = read_json(current.parents[1]/'EXECUTOR_COMPATIBILITY.json')
        latest = contract['warmup_zone_step_update']
        # Older observers are evidence only. Require a whole registered
        # executor, not merely one familiar plugin hash, and an unbroken
        # chain of the reviewed observer revisions up to the installed file.
        if frozen != latest['from']['wb_warmup.py']:
            named = {Path(k).name:v for k,v in (codes or {}).items()}
            require(codes and len(named)==len(codes) and named.get('wb_warmup.py')==frozen
                    and named in contract.get('historical_baselines',{}).values(),
                    '原预热程序与已登记的执行版本不一致。')
            for key in ('case_monitor_update','integrated_panel_update'):
                edge = contract[key]
                require(edge['from']['wb_warmup.py']==frozen, '预热记录升级链不完整。')
                frozen = edge['to']['wb_warmup.py']
        require(latest['from']['wb_warmup.py']==frozen and latest['to']['wb_warmup.py']==actual,
                '预热观察程序没有已核对的升级记录。')
    return actual


def _preview(model,case,rdd,version):
    vo.scope(model,case)
    require(isinstance(rdd,bytes) and rdd, '同条件字典为空。')
    evidence = dict(identity=case['identity'],model_digest=digest(model),engine_version=version,
                    rdd_sha256=sha256(rdd).hexdigest())
    return experiment.preview(model,case,rdd=rdd,evidence=evidence)


def _exclude_unavailable(spec,model):
    # EnergyPlus can list these three without either input. Such zeroes
    # do not measure emissions. Never silently drop a pre-existing request.
    if model.get('FuelFactors') and model.get('EnvironmentalImpactFactors'):
        return []
    carbon = {f'Environmental Impact Total {gas} Emissions Carbon Equivalent Mass'.casefold()
              for gas in ('CO2','CH4','N2O')}
    excluded = sorted(r['name'] for r in spec['requests'] if r['name'].casefold() in carbon)
    require(not any(v['variable_name'].casefold() in carbon for v in model.get('Output:Variable',{}).values()),
            '原模型已请求碳当量但缺少排放因子。请核实原模型，不会删除原请求。')
    for row in list(spec['added']):
        if row['variable_name'] in excluded:
            del spec['model']['Output:Variable'][row['id']]
            spec['added'].remove(row)
    return excluded


def _project(actual,excluded):
    retained = [r for r in actual['series_index'] if r['name'] not in excluded]
    require(all(label[1] not in excluded for label in actual['original']['step']),
            '不能从原观测中删去缺因子的碳当量。')
    layout = [k for k in actual['labels'] if k[0]!=vo.FREQ or k[1] not in excluded]
    return dict(layout=digest(sorted(layout)),series=len(retained),
                excluded_series=actual['series']-len(retained),
                duplicate_groups=sum(r['name'] not in excluded for r in actual['duplicates']))


def _correspond(spec,actual,excluded=()):
    # One RDD name can produce many objects, including duplicate labels.
    names = {(r['name'].casefold(),r['unit'],r['statistic']) for r in spec['requests'] if r['name'] not in excluded}
    found = {(r['name'].casefold(),r['unit'],r['statistic']) for r in actual['series_index']}
    require(names==found and len(names)+len(excluded)==len(spec['requests']), '同条件字典与逐步变量名、单位或统计方式不一致。')


def _read_sample(directory, summary, model, case, engine, machine, original, progress=None):
    require(sha(directory/'model.epJSON')==summary['model'] and
            read_json(directory/'model.epJSON')==model,'试验模型与原条件或已登记请求不一致。')
    path = directory/'run/eplusout.sql'
    ensure_closed_sql(path)
    require(sha(path)==summary['sql'] and 'EnergyPlus Completed Successfully' in
            (directory/'run/eplusout.end').read_text(encoding='utf8',errors='replace'),
            '实测 SQL 或结束记录不符。')
    receipt = read_json(directory/'receipt.json')
    require(all(summary[k]==receipt[k] for k in ('model','sql','version','cost','tier','env')), '实测回执已改变。')
    measured = summary['cost']
    size = sum(f.stat().st_size for f in directory.rglob('*') if f.is_file() and f!=directory/'receipt.json')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        envs = list(db.execute('SELECT EnvironmentPeriodIndex, EnvironmentType FROM EnvironmentPeriods'))
        require(envs==[(summary['env'],3)] and db.execute('PRAGMA quick_check').fetchone()[0]=='ok',
                '试验期或 SQL 不完整。')
        check = costs.measure(db,model,case,engine,machine=machine,run_bytes=size,
                              **{k:measured[k] for k in ('elapsed_seconds','peak_gib','peak_commit_gib','peak_run_bytes')})
        require(check==measured,'实测设备、气象、作息、引擎或开销不符。')
        actual = vo.inspect_sql(db,summary['env'],case,original=original,progress=progress,model=model)
        actual['labels'] = list(db.execute("""SELECT ReportingFrequency,Name,COALESCE(KeyValue,''),Units,
                                                    Type,TimestepType FROM ReportDataDictionary"""))
    require(sha(path)==summary['sql'] and actual['version']==summary['version'], '核对期间试验来源已变化。')
    return actual


def register(root, lab, *, results_sha256, machine_label, exact_trial=False, progress=None):
    """Operator-only. Pin an explicitly attested same-device experiment pair.

    machine_label is the experiment's recorded basis label, not a device ID
    supplied by the browser. Never expose this importer as a request handler.
    """
    root, lab = Path(root).resolve(),Path(lab).resolve()
    require(sha(lab/'results.json')==results_sha256, '外部试验登记文件指纹不符。')
    evidence = read_json(lab/'results.json')
    ref = evidence['original']
    folder,case,_,plan,job,raw,token = registered_input(root,ref)
    require(job['status'] in ('passed','reused') and raw['status']=='passed', '校准要求原结果已核验。')
    load_review(root,plan['id'],sha(folder/'plan.json'),historical=True,only_index=case['index'])
    model = frozen_model(folder,case)
    vo.scope(model,case)
    with source(root,ref['batch'],ref['index'],budget=120) as (db,_,env,info):
        require(info['view_token']==token and not info['review_info'], '原结果已变化或有用途限制。')
        base = inspect_original(db,env,case,model,raw)
        binding = _binding(model,case,plan,ref,info['sql_sha256'])
    # The original may not have requested an RDD. Allow only the three
    # diagnostic file switches and IDF dictionary generation on the test pair.
    instrumented = read_json(lab/'base/model.epJSON')
    allowed = deepcopy(model)
    allowed['Output:VariableDictionary'] = instrumented.get('Output:VariableDictionary',{})
    require(len(allowed['Output:VariableDictionary'])==1 and
            next(iter(allowed['Output:VariableDictionary'].values())).get('key_field')=='IDF',
            '需要 IDF 格式的模型变量字典。')
    for k,row in allowed.get('OutputControl:Files',{}).items():
        for name in ('output_rdd','output_mdd','output_mtd'):
            if instrumented['OutputControl:Files'][k].get(name)=='Yes':
                row[name]='Yes'
    require(instrumented==allowed, '试验除字典开关外改变了原模型。')
    dictionary = evidence['dictionary']
    rdd = (lab/'base/run/eplusout.rdd').read_bytes()
    require(dictionary['identity']==case['identity']==evidence['case_id'] and
            dictionary['model_digest']==digest(instrumented) and
            dictionary['engine_version']==base['version'] and
            dictionary['rdd_sha256']==sha256(rdd).hexdigest(), '字典没有绑定原算例、模型或版本。')
    trial = _preview(instrumented,case,rdd,base['version'])
    spec = _preview(model,case,rdd,base['version'])
    require(spec['added']==trial['added'] and spec['added'], '没有可安全追加的逐步请求。')
    omitted = _exclude_unavailable(spec,model) if exact_trial else []
    if exact_trial:
        require(machine_label==vo.device() and spec['added'], '校准设备不符或没有新增逐步变量。')
        trial = spec
    files = engine_location(root,plan)[1]
    observer = trial_observer(binding['observer'],plan['code_hashes']) if exact_trial else binding['observer']
    for tier,expected in (('base',instrumented),('variables',trial['model'])):
        items = [r for r in evidence['samples'] if r['tier']==tier]
        require(len(items)==1, '请提供唯一的字典基准和全变量实测。')
        run = lab/tier
        if observer:
            require(sha(run/'wb_warmup.py')==observer, '预热观察程序不一致。')
        actual = _read_sample(run,items[0],expected,case,files,machine_label,base['original'],
                              progress=progress if exact_trial and tier=='variables' else None)
        if tier=='base':
            require(actual['layout']==base['layout'], '字典试验遗漏了原输出。')
            low = items[0]
        else:
            _correspond(spec,actual,omitted)
            high = items[0]
    sample = high['cost']
    vo.allowance(sample)
    require(sample['rows']-low['cost']['rows']==actual['readings']-base['readings']>0, '新增读数与实测不符。')
    excluded = omitted if exact_trial else _exclude_unavailable(spec,model)
    projection = _project(actual,excluded)
    if actual.get('identical_series') and not projection['excluded_series']:
        projection['distinct_series'] = actual['distinct_series']
    payload = dict(schema=2,binding=binding,rdd=rdd.decode('utf8'),rdd_sha256=dictionary['rdd_sha256'],
                   model=digest(spec['model']),version=base['version'],excluded=excluded,
                   original=base['original'],**projection,
                   sample=sample,baseline=low['cost'],trial_sha256=results_sha256,
                   reference_sql=high['sql'],baseline_sql=low['sql'])
    require(sha(lab/'results.json')==results_sha256,'校准期间试验登记已变。')
    path = _path(root,ref)
    if exact_trial:
        from variable_retention import stage
        if observer != binding['observer']:
            payload['trial_observer'] = observer
        require(not path.exists(), '本机已有校准样本，未覆盖。')
        require(sample['basis']==binding['basis'] and sample['model_digest']==payload['model']
                and not projection['excluded_series'], '实跑范围与正式观测要求不符。')
        payload['trial'] = stage(root,lab/'variables',payload)
    record = dict(payload=payload,checksum=digest(payload))
    if path.exists():
        require(read_json(path)==record, '工作区已有不同的全变量依据，未覆盖。')
    else:
        write_json(path,record,root)
    return dict(source=ref,calibration=record['checksum'],path=str(path),series=payload['series'],
                readings=payload['series']*actual['points'],excluded=excluded,
                original=base['original'],duplicates=payload['duplicate_groups'])


def prepare(root,ref,model,case,plan,raw):
    points = vo.scope(model,case)
    require(not case.get('variable_profile'), '本次已是全变量记录，请直接查看已核验结果。')
    path = _path(root,ref)
    require(path.is_file(), '缺少本机同模型、同条件的变量字典和实测预算。请先核对短例样本。')
    try:
        data = read_json(path)
        item = data['payload']
        sql, = [v for f,v in raw['artifacts'].items() if Path(f).name=='eplusout.sql']
        require(raw['status']=='passed' and not raw.get('pending_warnings') and
                item['schema']==2 and digest(item)==data['checksum'] and
                item['binding']==_binding(model,case,plan,ref,sql), '全变量样本或原输出依据已变化，请重新核对。')
        rdd = item['rdd'].encode('utf8')
        require(sha256(rdd).hexdigest()==item['rdd_sha256'], '变量字典已变化。')
        spec = _preview(model,case,rdd,item['version'])
        excluded = _exclude_unavailable(spec,model)
        require(excluded==item['excluded'] and digest(spec['model'])==item['model'] and spec['added'], '生成请求与校准模型不一致。')
        sample = item['sample']
        low = item['baseline']
        for row in (low,sample):
            costs._check(row)
        total = item['series']
        added = total-len(item['original']['step'])
        # The exact run omits the baseline-only RDD switches. Both measured
        # models were independently checked against the frozen source above.
        if 'trial' in item:
            observer = item.get('trial_observer',item['binding']['observer'])
            require(item['trial']['files'].get('wb_warmup.py')==observer and
                    (observer==item['binding']['observer'] or
                     observer==trial_observer(item['binding']['observer'],plan['code_hashes'])),
                    '试跑预热记录程序与来源不符。')
            require(sample['basis']==item['binding']['basis'] and sample['model_digest']==item['model']
                    and item['excluded_series']==0 and low['basis']==item['trial']['dictionary_basis'],
                    '留存试跑和字典基准不匹配。')
        else:
            require(sample['basis']==low['basis'],'校准的两次测量依据不匹配。')
        require(type(total) is int and 0 < added <= total <= vo.MAX_DICTIONARY and
                sample['rows']-low['rows']==(added+item['excluded_series'])*points and
                item['original']['readings']==low['rows'], '全变量样本缺少可核对的新增量。')
        estimate = dict(added_requests=len(spec['added']),points_per_series=points,added_series=added,
                        added_readings=added*points,total_series=total,total_readings=total*points,
                        required_series=total,required_readings=total*points,step_minutes=case['step_minutes'],
                        variable_names=len(spec['requests'])-len(excluded),dictionary_names=len(spec['requests']),
                        excluded=excluded,excluded_reason='缺排放因子，碳当量零值不可解释。' if excluded else None,
                        duplicate_groups=item['duplicate_groups'],original_rows=low['rows'],all_rows=low['rows']+added*points,
                        note='逐步非表计，按同条件实测目录估计。同名编号分列。原月度和时段汇总另保留。')
        if 'distinct_series' in item:
            distinct = item['distinct_series']
            require(type(distinct) is int and total-added < distinct < total,
                    '等值输出的核对数量与校准范围不符。')
            estimate.update(distinct_series=distinct, distinct_readings=distinct*points,
                            distinct_added_series=distinct-(total-added),
                            distinct_added_readings=(distinct-(total-added))*points,
                            note='同一对象、指标和时段逐值相同的记录合并展示，保留原始编号。空间按实际写入估算。')
        profile = {k:item[k] for k in ('version','layout','model','original','sample','rdd_sha256','reference_sql')}
        profile.update(schema=2,calibration=data['checksum'],device=vo.device(),estimate=estimate,
                       allowance=vo.allowance(sample,estimate['points_per_series']))
        cost = reference(profile)
        if 'trial' in item:
            cost.update(exact_trial=True,note='同机同条件试跑实测，已按正式输出范围排除无效项。引擎用时不含核验和排队。')
        return dict(model=spec['model'],added=spec['added'],requirements=profile,estimate=estimate,
                    variable_profile=profile,cost=cost)
    except (KeyError,TypeError,AttributeError,IndexError,OverflowError,UnicodeError) as exc:
        raise ValueError('全变量样本不完整或格式不符。') from exc


def reference(profile):
    sample = profile['sample']
    return dict(method='reference',added_readings=profile['estimate']['added_readings'],
                **{k:sample[k] for k in ('sql_bytes','run_bytes','elapsed_seconds')},
                observed_peak_gib=sample['peak_gib'],observed_peak_commit_gib=sample['peak_commit_gib'],
                observed_peak_run_bytes=sample['peak_run_bytes'],
                reference_rows=sample['rows'],
                note='同机同条件试验档单次参考，含字典和本次排除项。引擎用时不含核验和排队。不能当作上限或启动许可。')
