"""Read-only attribution of a controlled or natural case to an existing, verified run.

Only a server-supplied result root is eligible. Never insert an alias job, edit a
queue or borrow columns from another run. Changing which other cases accompany
this case does not change its physics. Output coverage is tested on the SQL.
"""
from collections import defaultdict
from contextlib import closing
from datetime import date
from pathlib import Path
import re
import sqlite3
import time

import execution_inputs as ex
import g58_check as check
from foundation import digest, loads, owned, read_json
from history_locations import engine_location, input_path
from input_pipeline import verify_case
from inspection_io import current, reading
from model_adapter import VerifiedReader
from output_reuse import _codes
from reference_readiness import frozen_batch
from result_availability import file_state, path_checked, safe_child
import result_timeline as timeline


_ERRORS = (ValueError, KeyError, TypeError, IndexError, OSError, sqlite3.Error,
           AttributeError, OverflowError, StopIteration)


class _Miss(ValueError):
    def __init__(self, reason, state='incomplete', rank=6):
        super().__init__(reason)
        self.state, self.rank = state, rank


def _need(ok, message):
    if not ok:
        raise _Miss(message)


def _same(ok, message, rank=3):
    if not ok:
        raise _Miss(message, 'incompatible', rank)


def _index(root, sites, mode='controlled'):
    """One lightweight projection per workspace. Check only passed owners."""
    path = safe_child(root, root/'data/execution/queue.sqlite')
    if not path.is_file():
        return []
    result = []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        query = """SELECT b.id,b.review,b.checksum,j.idx,j.identity,j.attempt,j.result_sha256,
                   j.status,json_extract(b.plan,'$.cases['||j.idx||'].site_id') AS site,
                   json_extract(b.plan,'$.cases['||j.idx||'].step_minutes') AS step,
                   json_extract(b.plan,'$.cases['||j.idx||'].period') AS period,
                   json_extract(b.plan,'$.cases['||j.idx||'].native_output_scope') AS native_scope,
                   json_extract(b.plan,'$.cases['||j.idx||'].physical_digest') AS physical
                   FROM batches b JOIN jobs j ON b.id=j.batch
                   WHERE j.status IN ('passed','review')
                   AND typeof(j.idx)='integer' AND j.idx>=0 AND json_valid(b.plan)
                   AND json_extract(b.plan,'$.cases['||j.idx||'].mode')=?
                   ORDER BY b.created DESC, b.id, j.idx"""
        _need(mode in ('controlled', 'natural'), '结果运行方式不明确。')
        for row in db.execute(query, (mode,)):
            if row['site'] in sites:
                result.append(dict(row, mode=mode))
    return result


def _same_record_version(plan, record, manifest=None):
    """Catalog revisions are opaque strings. Saved drafts use integer revisions."""
    version = plan.get('revision')
    if not ((type(version) is int and version > 0)
            or (isinstance(version,str) and version.strip())):
        return False
    if (not plan.get('record_id') or plan['record_id'] != record.get('id')
            or type(record.get('revision')) is not type(version) or record['revision'] != version):
        return False
    return (manifest is None or (manifest.get('record_id') == plan['record_id']
            and type(manifest.get('revision')) is type(version) and manifest['revision'] == version))


def _source_plan(root, ref):
    path = safe_child(root, root/'data/execution/queue.sqlite')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        row = db.execute('SELECT plan FROM batches WHERE id=? AND review=? AND checksum=?',
                         (ref['id'], ref['review'], ref['checksum'])).fetchone()
    _need(row is not None, '原批次登记已变化。')
    plan, record, folder = frozen_batch(dict(ref, plan=row[0]), root)
    if 'dispatch_basis' in plan:
        from coverage_dispatch import original
        original(root,plan)
    case = ex.indexed_case(plan, ref['idx'])
    _need(case['identity'] == ref['identity'] and case['site_id'] == ref['site']
          and case['mode'] == ref.get('mode','controlled') and case['mode'] in ('controlled','natural'),
          '批次内的地点、模式或算例登记不一致。')
    _need(_same_record_version(plan,record), '原方案版本未核实。')
    return plan, case, folder


def _frozen_input(root, plan, case, model, reader):
    """Bind the submitted execution model to its pre-resolution model and record."""
    name = plan['bundle_id']
    _need(re.fullmatch(r'inputs_[0-9a-f]{32}', name), '输入包编号无效。')
    package = owned(root/'data/model-inputs'/name, root/'data/model-inputs')
    manifest = reader.json(dict(path=str(package/'manifest.json'), sha256=plan['bundle_sha256']))
    record = read_json(package/'record.json')
    _need(manifest['id'] == name and _same_record_version(plan,record,manifest)
          and manifest['identity']['record'] == plan['record_sha256']
          and digest(record) == plan['record_sha256'],
          '输入、方案或版本依据已变化。')
    from resource_history import check_building
    def verify_snapshot(path, expected):
        reader.check(dict(path=str(input_path(root, path, expected)), sha256=expected))
    check_building(record, model, verify_snapshot)
    follow = plan.get('site_recalculation') or {}
    original_step = follow.get('original_step', case['step_minutes'])
    entries = [row for row in manifest['cases'] if row.get('step_minutes') == original_step
               and all(row.get(k) == case[k] for k in ('site_id','mode','period'))]
    _need(len(entries) == 1 and manifest['case_count'] == len(manifest['cases']),
          '原输入没有唯一对应的地点和工况。')
    row = entries[0]
    if 'bundle_index' in case:
        from g59e_scope import input_row
        _need(input_row(manifest, case, site_recalculation=plan.get('site_recalculation')) == row,
              '清单中的算例和原输入序号不一致。')
    verify_case(package, row)
    reader.check(dict(path=str(owned(package/row['model_file'], package)), sha256=row['model_sha256']))
    if row.get('audit'):
        audit = row['audit']
        reader.check(dict(path=str(owned(package/audit['file'], package)), sha256=audit['sha256']))
    ex.check_input_weather(root,manifest,case,row=row)
    if plan.get('probe_derivation'):
        _need(manifest['probe_derivation'] == plan['probe_derivation']
              and row['model_sha256'] == follow.get('original_model_sha256', case['model_sha256']),
              '原补测登记或输入不一致。')
    else:
        source = row['source_model']
        _need(source['status'] == 'verified' and any(
                  ref['path'] == source['path'] and ref['sha256'] == source['sha256']
                  for ref in manifest['verified_sources']), '原始模型缺少核验登记。')
        reader.check(dict(path=str(input_path(root, source['path'], source['sha256'])),
                          sha256=source['sha256']))
        _need(manifest['engine_files'] == plan['engine_files']
              and set(case['dependencies'].values()) <= {v['sha256'] for v in manifest['verified_sources']},
              '原输入未登记对应的引擎、气象或作息。')
    return record['factors']['building']


def _derived_identity(root, plan, case, base):
    """Probe and step-recovery jobs have distinct, parent-bound identities."""
    follow = plan.get('site_recalculation')
    probe = plan.get('probe_derivation')
    if follow:
        batch, idx = follow['parent'], follow['idx']
    else:
        batch, idx = probe['source']['batch'], probe['source']['index']
    _need(type(idx) is int and idx >= 0 and re.fullmatch(r'batch_[a-f0-9]{32}', batch),
          '补算原始批次登记无效。')
    dbfile = safe_child(root, root/'data/execution/queue.sqlite')
    with closing(sqlite3.connect(dbfile.as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("""SELECT j.identity,j.attempt,j.result_sha256,b.review,b.checksum,b.plan
                            FROM batches b JOIN jobs j ON j.batch=b.id
                            WHERE j.batch=? AND j.idx=?""", (batch,idx)).fetchone()
    _need(row, '原始算例的批次登记缺失。')
    parent, record, _ = frozen_batch(row, root)
    _need(_same_record_version(parent,record), '原方案版本未核实。')
    original = ex.indexed_case(parent, idx)
    if (row['identity'] != original['identity']
            or any(original[k] != case[k] for k in ('site_id','mode','period'))):
        return False
    if follow:
        inputs = digest(dict(**base, site_id=case['site_id'], mode=case['mode'], period=case['period']))
        bound = dict(inputs=inputs, executor=plan['code_hashes'])
        if case.get('schedule_sharing'):
            bound['schedule_sharing'] = case['schedule_sharing']
        return (follow['parent_checksum'] == row['checksum'] and follow['original_attempt'] == row['attempt']
                and follow['original_identity'] == original['identity']
                and follow['original_model_sha256'] == original['model_sha256']
                and follow['original_step'] == original['step_minutes'] and follow['step'] == case['step_minutes']
                and digest(bound) == case['identity'])
    requested = case.get('variable_profile') or case.get('probe_requirements')
    return (bool(requested) and probe['source']['sha256'] == row['result_sha256']
            and probe['model_sha256'] == original['model_sha256']
            and original['step_minutes'] == case['step_minutes']
            and digest(dict(original=original['identity'], model=case['model_sha256'],
                            dependencies=case['dependencies'], executor=plan['code_hashes'],
                            engine=plan['engine_files'], requirements=requested)) == case['identity'])


def _identity_ok(root, plan, case, model, folder):
    """Accept the two documented workbench producers, never a missing fingerprint."""
    base = dict(model=digest(model), dependencies=case['dependencies'],
                engine_files=plan['engine_files'], output_contract=plan['output_contract'])
    if plan.get('site_recalculation') or plan.get('probe_derivation'):
        return _derived_identity(root, plan, case, base)
    fields = ('stack_response', 'wall_observations')
    extras = {k: case[k] for k in ('schedule_sharing', *fields) if case.get(k)}
    codes = plan['code_hashes']
    if digest(dict(inputs=digest({**base, **extras}), executor=codes)) == case['identity']:
        return True
    # The old input_pipeline nested the layer and surface requests in this
    # order. It never added schedule_sharing. Restrict this compatibility to
    # already frozen workbench files, not a new or caller-supplied draft.
    if (not extras or 'schedule_sharing' in extras
            or not re.fullmatch(r'review_[0-9a-f]{32}', plan['id'])
            or folder != root/'data/execution/reviews'/plan['id']):
        return False
    nested = digest(base)
    for name in fields:
        if name in extras:
            nested = digest({'inputs':nested, name:extras[name]})
    return (digest(dict(inputs=nested, executor=codes)) == case['identity']
            and read_json(folder/'plan.json') == plan
            and digest(read_json(folder/'record.json')) == plan['record_sha256'])


def _model(root, plan, case, folder, reader):
    """Read the actual execution model, not the source drawing or original IDF."""
    _need(case.get('output_contract', ex.OUTPUT_CONTRACT) == plan['output_contract']
          and type(case['step_minutes']) is int and case['step_minutes'] > 0
          and 60 % case['step_minutes'] == 0, '求解步长或输出登记不一致。')
    model = reader.json(dict(path=str(owned(folder/case['model_file'], folder)),
                             sha256=case['model_sha256']))
    _need(_identity_ok(root, plan, case, model, folder),
          '原始模型、作息、气象或执行程序与算例身份不一致。')
    period, = model['RunPeriod'].values()
    timestep, = model['Timestep'].values()
    _need([period.get(k) for k in ('begin_month', 'begin_day_of_month', 'end_month', 'end_day_of_month')]
          == case['period'] and timestep['number_of_timesteps_per_hour'] == 60 // case['step_minutes']
          and digest({k:v for k,v in model.items() if not k.startswith('Output')}) == case['physical_digest'],
          '冻结模型的时段、步长或物理内容不符。')
    if case.get('warmup_observer') or model.get('PythonPlugin:Instance'):
        _need(case.get('warmup_observer') and model.get('PythonPlugin:Instance') == ex.OBSERVER,
              '预热程序或其他执行插件未核实。')
        reader.check(dict(path=str(folder/'wb_warmup.py'), sha256=ex.observer_checksum(plan['code_hashes'])))
        probe = dict(model, **{'Output:Variable':dict(model['Output:Variable'])})
        _need(ex.configure_warmup_record(probe) == case['warmup_observer'], '预热设置与冻结模型不一致。')
    return model


def _physics(model, case):
    # Path aliases are allowed only for a verified file with the same contents.
    # All other fields, including the schedule column and interpolation, survive.
    value = {k:v for k,v in model.items() if k != 'Output:Variable'}
    if 'Schedule:File' in value:
        value['Schedule:File'] = {
            k:dict(v, file_name=case['dependencies'][v['file_name']])
            for k,v in value['Schedule:File'].items()}
    return digest(value)


def _environment(root, plan, case, reader):
    executable, files = engine_location(root, plan)
    _need(executable in files and case['weather'] in case['dependencies'], '缺少引擎或气象登记。')
    for name, checksum in files.items():
        reader.check(dict(path=name, sha256=checksum))
    for name, checksum in case['dependencies'].items():
        reader.check(dict(path=str(input_path(root, name, checksum)), sha256=checksum))


def _installation(plan):
    """A moved installation may retain the same executable and all side files."""
    executable = Path(plan['engine'])
    files = plan['engine_files']
    _need(executable.is_absolute() and str(executable) in files
          and all('..' not in Path(f).parts and Path(f).is_relative_to(executable.parent) for f in files),
          '引擎文件登记不完整。')
    relative = {Path(f).relative_to(executable.parent): checksum for f, checksum in files.items()}
    _need(len(relative) == len(files), '引擎文件重复登记。')
    return executable.name, relative


def _same_runtime(target, tc, plan, case):
    new, old = _codes(target), _codes(plan)
    if tc.get('native_output_scope') != case.get('native_output_scope'):
        return False
    if new == old:
        return ex.reviewed_executor(old)
    # Retain verified intermediate budgets as well as the current destination.
    # For native models both ends must already distinguish design days. Keep
    # direction, the exact audited revisions, and the output checks below.
    running = ex._named_files(ex.code_hashes())
    edges = ex.verified_output_updates(read_json(ex.ROOT.parent/'EXECUTOR_COMPATIBILITY.json'),running)
    if not edges:
        return False
    first = 'native_weather_update' if tc.get('native_output_scope') else 'thermal_recording_update'
    versions = ex.output_versions(edges, first)
    return new in versions and old in versions[:versions.index(new)]


def _execution_ok(plan,case,revision):
    # Executing a frozen budget after an audited scheduling upgrade records
    # the actual executor. Require its exact edge ID as well as both endpoints.
    old,actual=_codes(plan),_codes(revision)
    if actual==old:
        return True
    if revision.get('kind')!='audited_scheduling_update' or not _same_runtime(revision,case,plan,case):
        return False
    edges=ex.verified_output_updates(read_json(ex.ROOT.parent/'EXECUTOR_COMPATIBILITY.json'),
                                     ex._named_files(ex.code_hashes()))
    return any(edge['from']==old and edge['id']==revision.get('id') for edge in edges.values())


def _compatible(target, tc, plan, case):
    _same((tc['site_id'], tc['period'], tc['step_minutes'], tc['mode']) ==
          (case['site_id'], case['period'], case['step_minutes'], case['mode']),
          '地点、时段、求解步长或运行方式不同。')
    _same(tc['dependencies'][tc['weather']] == case['dependencies'][case['weather']],
          '同地点的气象文件不同。')
    _same(_installation(target) == _installation(plan),
          '运行引擎或配套文件不同。')
    # Different buildings may share a weather station. In that case the
    # environment name is often the first discrepancy in the warm-up receipt.
    a, b = target.get('conditioned_area_m2'), plan.get('conditioned_area_m2')
    other = a is not None and b is not None and a != b
    _same(tc.get('warmup_observer') == case.get('warmup_observer') and
          (not tc.get('warmup_observer') or ex.observer_checksum(target['code_hashes']) ==
           ex.observer_checksum(plan['code_hashes'])),
          '同地点有温控结果，但建筑的空调面积和预热记录不同。' if other
          else '温控原例的预热设置或记录程序不同。', 2 if other else 4)
    _same(_same_runtime(target, tc, plan, case), '原例使用的执行或校验程序不同。', 5)


_FREQ_LABEL = {'timestep':'逐步', 'hourly':'逐时', 'daily':'逐日', 'monthly':'逐月', 'runperiod':'全期'}


def _requested(model):
    from native_weather import requested
    return requested(model, _need, _same)


def _covered_requests(case, wanted):
    """Only a typed measurement can discharge a new request against a superset."""
    nodes = set()
    if case.get('stack_response'):
        from stack_response import signals
        nodes = {(check._norm(name), check._norm(key)) for item in case['stack_response']
                 for field, key, name in signals(item) if field in ('outside','inside')}
    for label, (stat, units, interval) in wanted.items():
        if not label[0] and label[1:3] in nodes:
            # Node bounds and the grid are checked separately against the EIO.
            wanted[label] = 'Avg', ('C',), interval
        else:
            _same(stat and units, '本次有指标的统计方式或单位尚未核实。', 7)


def _building_key(building, case):
    # Match the building, not the draft or its revision. The latter may differ
    # when just the city list or the extra requested measurements changed.
    kind = building.get('definition_status')
    key = building.get('id')
    if kind == 'checked_energyplus_import':
        scope = case.get('native_output_scope')
        _need(type(scope) is int and scope == 1, '原生模型未登记正式气象时段核验范围。')
    else:
        _need('native_output_scope' not in case, '建筑来源与原生输出的核验范围不一致。')
    _need(key, '缺少冻结的建筑编号。')
    return key, kind, (building.get('model_snapshot') or {}).get('sha256')


def _special_outputs(target, tc, plan, case, slot):
    if tc.get('validation_trace'):
        _same(tc['validation_trace'] == case.get('validation_trace'), '原结果缺少相同的验证轨迹。', 7)
    if tc.get('native_output_scope'):
        _same(not slot and tc['model_sha256'] == case['model_sha256']
              and target['output_contract'] == plan['output_contract'],
              '原生模型须使用本地已核实的相同输入和相同输出。', 7)
    if target['output_contract'] == ex.DAILY_CONTRACT:
        _same(plan['output_contract'] == ex.DAILY_CONTRACT,
              '原结果缺少逐日参考的全年闭合核验和明细文件。', 7)
    if target['output_contract'] == ex.ENVELOPE:
        _need(tc.get('probe_requirements'), '整栋详细记录缺少冻结的测点清单。')
    if tc.get('variable_profile'):
        _same(tc['variable_profile'] == case.get('variable_profile')
              and tc['model_sha256'] == case['model_sha256'],
              '全量记录的字典依据或实际输入不同。', 7)


def _declarations(model, wanted):
    # Never satisfy a direct hourly request using a mean derived from Timestep.
    eligible, partial = set(), set()
    for row in model['Output:Variable'].values():
        name, key, freq = check._label(row)
        if freq in check._FREQUENCY:
            bucket = partial if row.get('schedule_name') else eligible
            bucket.add((name, key, check._FREQUENCY[freq][0]))
    for meter, name, key, freq in wanted:
        if meter:
            continue  # The meter definitions already matched in _physics.
        choices = {(name, key, freq), (name, '*', freq)}
        if not choices.intersection(eligible) or choices.intersection(partial):
            rate = next(_FREQ_LABEL[k] for k,v in check._FREQUENCY.items() if v[0] == freq)
            raise _Miss(f'本次要求{rate}原始记录，已有结果未完整保存这一频率的指标。', 'incompatible', 8)


def _coverage(db, tc, tm, wanted, env, sql_path, raw):
    from native_weather import applicable, verify_readings
    gas = raw.get('native_outputs',{}).get('gas',{})
    if gas.get('gas_absent') is True:
        # Recheck against this source. Never apply a different case's negative finding.
        from native_meter_check import verify_gas
        original = loads((sql_path.parent.parent/'model.epJSON').read_text(encoding='utf-8-sig'))
        with closing(sqlite3.connect(sql_path.as_uri()+'?mode=ro',uri=True)) as full:
            full.row_factory = sqlite3.Row
            checked = verify_gas(original,full,sql_path.parent)
        _need(checked == gas and checked['gas_absent'] is True and
              not any('naturalgas' in check._norm(row[0]) for row in db.execute('SELECT Name FROM ReportDataDictionary')),
              '原例天然气表的适用依据已变化。')
        wanted = applicable(wanted,True)
    checked_output = verify_readings(db,tc,tm,wanted,raw,_need)
    if tc.get('wall_observations'):
        from wall_observations import verify
        verify(db, tc['wall_observations'], tc['step_minutes'], raw['days'])
    if tc.get('probe_requirements'):
        from output_tiers import verify
        verify(db, env, tc, tc['probe_requirements'])
    if tc.get('stack_response'):
        from stack_response import verify
        checked = verify(db, sql_path.parent, tc['stack_response'], raw['days']*1440//tc['step_minutes'])
        _need(checked['grid_sha256'] == raw.get('stack_response', {}).get('grid_sha256'),
              '原有材料网格的证据不完整。')
    return checked_output['series'], checked_output['readings']


def _evidence(root, ref, plan, case, reader):
    from execution_queue import completion_verified
    from output_storage import result_folder
    registered = timeline.registered_source(root, ref['id'], ref['idx'], time.monotonic()+120)
    job, raw, review, summary, sql, _, _, _ = registered
    period = case['period']
    days = (date(2025, *period[2:]) - date(2025, *period[:2])).days + 1
    _need(job['status'] == raw['status'] == 'passed' and job['attempt'] == raw['attempt'] == ref['attempt']
          and job['result_sha256'] == ref['result_sha256'] and job['identity'] == case['identity']
          and all(raw[k] == case[k] for k in ('identity','site_id','mode','period','step_minutes'))
          and type(raw.get('days')) is int and raw['days'] == days
          and raw.get('output_contract', ex.OUTPUT_CONTRACT) == plan['output_contract'],
          '原算例和执行登记不一致。')
    native = None
    if case.get('native_output_scope') or 'native_outputs' in raw:
        from native_adoption import require_reusable, ViewOnlyReview
        try:
            native = require_reusable(root,case,raw,review,batch=ref['id'],index=ref['idx'],plan=plan)
        except ViewOnlyReview as err:
            raise _Miss(str(err)) from err
    _need(not any(raw.get(k) for k in ('pending_warnings','calendar_adoption','warmup_diagnostic'))
          and completion_verified(raw) and (native and review or
          not review and not any(raw.get(k) for k in ('scientific_review','reviewed_warnings','acceptance_scope'))),
          '原温控结果需要复核或不满足自动核验要求。')
    _need(_execution_ok(plan,case,raw['execution_revision']), '原算例实际执行程序与清单不符。')
    folder = result_folder(raw, root)
    expected = (Path(root)/'data/execution/scientific-reviews'/raw['scientific_review']['id']
                if review else folder)
    _need((summary[0].parent == expected if review else summary[0] == folder/'result.json')
          and sql == folder/'run/eplusout.sql',
          '结果摘要与明细不在同一次执行中。')
    files = {}
    for name, checksum in raw['artifacts'].items():
        path = path_checked(root, name)
        _need(path.is_relative_to(folder) and path not in files, '结果原件位置重复或改变。')
        files[path] = checksum
        if path != sql:  # result_timeline.source verifies the SQL exactly once.
            reader.check(dict(path=str(path), sha256=checksum))
    _need(files.get(folder/'model.epJSON') == case['model_sha256'] and
          {folder/'run/eplusout.err', folder/'run/eplusout.end', sql} <= files.keys(),
          '原始运行模型、计算结束或日志文件不完整。')
    if case.get('warmup_observer'):
        _need(files.get(folder/'wb_warmup.py') == ex.observer_checksum(plan['code_hashes']),
              '原始预热记录程序不一致。')
    if case.get('variable_profile'):
        _need(folder/'variable-index.json' in files
              and files[folder/'variable-index.json'] == raw['variable_outputs']['index_sha256'],
              '全量结果目录与登记不一致。')
    if plan['output_contract'] == ex.DAILY_CONTRACT:
        _need(raw.get('daily_reference') and folder/'daily-loads.csv' in files, '缺少原始逐日参考记录。')
    return registered, native


def _native_owner(root, case, source):
    """Check the local owner before selecting it, so a stale attempt cannot mask a valid one."""
    from execution_queue import _source_check, _source_rows
    path = owned(Path(root)/'data/execution/queue.sqlite', root)
    def registered():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            return _source_rows(db, source['identity'])
    rows = registered()
    if not any(r['batch']==source['batch'] and r['idx']==source['index'] and r['source_review']==source['review'] and
               r['attempt']==source['attempt'] and r['checksum']==source['result_sha256'] for r in rows):
        raise _Miss('原结果未在本地登记为相同输入和输出的可复用结果。', rank=9)
    binding = _source_check(root, case, rows)
    _need(all(source.get(key)==value for key,value in binding.items()) and registered()==rows,
          '原结果登记、复核说明或原件无法完整核对，请重新核对。')
    return binding


def _confirm(root, slot, ref, target, tc, model, wanted, *, building_key):
    _need(ref.get('mode','controlled') == tc['mode'], '运行方式不同。')
    _need(ref['status'] == 'passed', '原温控结果尚待复核。' if tc['mode']=='controlled' else '自然室温结果尚待复核。')
    _same(ref['step'] == tc['step_minutes'], '原结果的求解步长不同。', 1)
    _same(loads(ref['period']) == tc['period'], '原结果的统计时段不同。', 2)
    plan, case, folder = _source_plan(root, ref)
    _compatible(target, tc, plan, case)
    _special_outputs(target, tc, plan, case, slot)
    reader = VerifiedReader()
    candidate = _model(root, plan, case, folder, reader)
    _same(_physics(model, tc) == _physics(candidate, case)
          and set(tc['dependencies'].values()) == set(case['dependencies'].values()),
          '原结果与本次模型、温控、除湿或作息不同。')
    _declarations(candidate, wanted)
    building = _frozen_input(root, plan, case, candidate, reader)
    _same(building_key == _building_key(building, case), '原结果和本次计算的建筑来源不同。')
    _environment(root, plan, case, reader)
    reg, native = _evidence(root, ref, plan, case, reader)
    if reg[2]:
        _same(tc['model_sha256']==case['model_sha256'] and target['output_contract']==plan['output_contract']
              and digest(candidate)==digest(model), '这份采用说明只适用于原工况和相同输出。', 6)
    if current():
        for path, stamp in (reg[3], (reg[4],reg[6])):
            current().watch_value((tc['mode'],str(path)), lambda p=path: file_state(p), stamp,
                                  '已核对的原始结果发生变化。')
        # The main file may remain byte-identical while a writer starts a
        # transaction after the SQL connection closes. Guard the entire read
        # scope, including the dispatcher's final evidence recheck.
        current().watch_value(('result-sql-closed',str(reg[4])),
                              lambda p=reg[4]: timeline.ensure_closed_sql(p), None,
                              '原始结果库出现写入日志，请重新核对。')
    with timeline.source(root, ref['id'], ref['idx'], budget=120, registered=reg) as (db, raw, env, info):
        _need(info['summary_sha256'] == ref['result_sha256'] and info['identity'] == case['identity']
              and info['review_info']==reg[2], '原结果登记已变化。')
        checked = dict(raw,native_outputs=native) if native else raw
        series, readings = _coverage(db, tc, model, wanted, env, reg[4], checked)
        if tc.get('variable_profile'):
            from variable_outputs import verify
            full = verify(db, env, tc, model)
            _need(all(full[k] == raw['variable_outputs'][k] for k in ('series','readings')),
                  '原有全量索引与所需序列数量或读数不一致。')
        if reg[2]:
            _need((series,readings)==(native['series'],native['readings']),
                  '采用说明与实际读数不一致。')
        reader.unchanged()
        _need(_source_plan(root, ref)[0] == plan, '读取期间原计算清单已改变。')
    same = digest(candidate) == digest(model)
    source = dict(source_origin='history' if slot else 'local', source_slot=slot,
                  batch=ref['id'], index=ref['idx'], attempt=ref['attempt'],
                  review=plan['id'], plan_sha256=ref['checksum'], record_id=plan['record_id'],
                  revision=plan['revision'], record_sha256=plan['record_sha256'],
                  identity=case['identity'], model_sha256=case['model_sha256'],
                  physical_digest=case['physical_digest'], sha256=info['summary_sha256'],
                  result_sha256=info['summary_sha256'], sql_sha256=info['sql_sha256'],
                  weather_sha256=case['dependencies'][case['weather']], environment=env,
                  mode=case['mode'], step_minutes=case['step_minutes'], period=case['period'],
                  city=case['city'], site_id=case['site_id'], output_contract=plan['output_contract'],
                  coverage='exact' if same else 'covered', series_count=series, readings=readings)
    reason = '已有温控结果和本次输入一致，所需读数已核实。' if same else '已有温控结果完整覆盖本次所需读数。'
    if reg[2]:
        source.update(review_id=raw['scientific_review']['id'],scope=reg[2]['scope'],
                      display_scope=reg[2]['display_scope'],original_result_sha256=reg[2]['original_result_sha256'],
                      **{k:native[k] for k in ('requested','not_applicable','unverified')})
        reason='已附说明采用。与本次输入一致，保留原警告和适用范围。'
    result = dict(reusable=True, state='reusable', reason=reason, source=source)
    if tc.get('native_output_scope'):
        _same(same, '原生模型须使用本地已核实的相同输入和相同输出。', 7)
        # Do not add cache-only keys to an old comparison's frozen source.
        result['native_binding'] = _native_owner(root,case,source)
    return result


def _miss(error):
    return dict(reusable=False, state=error.state, source=None, reason=str(error))


def _find(root, plan, case, rows, folder, failed):
    if case.get('mode') not in ('controlled','natural'):
        return _miss(_Miss('结果运行方式不明确。', 'incompatible'))
    mode = '自然室温' if case['mode']=='natural' else '温控'
    try:
        _need(ex.indexed_case(plan, case['index']) == case, '目标算例编号不一致。')
        target = VerifiedReader()
        model = _model(root, plan, case, folder, target)
        wanted = _requested(model)
        building = _frozen_input(root,plan,case,model,target)
        building_key = _building_key(building,case)
        _covered_requests(case,wanted)
    except _Miss as exc:
        return _miss(exc)
    except _ERRORS:
        return _miss(_Miss(f'本次{mode}输入不完整，请重新生成并核对。'))
    best = (_Miss('原工作区暂时无法核对。', rank=0) if failed else
            _Miss(f'未找到该地点已通过核验的{mode}结果。', 'missing', 0))
    # Exact identity first, then same physics, then other matching site rows.
    # A failed or incompatible older attempt never disqualifies a valid owner.
    order = sorted(rows, key=lambda row: (row[2]['identity'] != case['identity'],
                                         row[2]['physical'] != case['physical_digest']))
    for source, slot, ref in order:
        # A shared weather station does not give an imported model any
        # bearing on a DeST budget or its previous no-match decision.
        if ref.get('native_scope') != case.get('native_output_scope'):
            if ref['status']=='passed' and best.state=='missing':
                best=_Miss('同一气象站有其他来源的建筑结果，不能用于这份模型。','incompatible',1)
            continue
        if ref['status'] != 'passed' and ref['physical'] != case['physical_digest']:
            continue
        try:
            out = _confirm(source, slot, ref, plan, case, model, wanted, building_key=building_key)
            _environment(root, plan, case, target)
            target.unchanged()
            if case['mode']=='natural' and not out['source'].get('review_id'):
                out['reason']='已有自然室温结果覆盖本次所需的原始读数。'
            out['requests']=sum(len(entries) for k,entries in model.items()
                                if k=='Output:Variable' or k.startswith('Output:Meter'))
            return out
        except _Miss as exc:
            if exc.rank > best.rank:
                best = exc
        except _ERRORS:
            if best.rank < 6:
                best = _Miss(f'已有{mode}结果的输入、原件或读数未通过完整核对。')
    return _miss(best)


def _lookup(root, plan, cases, source_roots, source_pins, target_dir, *, sparse=False):
    source_roots = tuple(source_roots)
    if source_pins is not None:
        source_pins = tuple(frozenset(pins) for pins in source_pins)
        if len(source_pins) != len(source_roots) or any(
                type(i) is not int or i < 0 for pins in source_pins for _,i,_ in pins):
            raise ValueError('历史批次与已核验资料的登记不一致。')
    if not cases:
        return {}
    root = Path(root).resolve()
    folder = (Path(target_dir).resolve() if target_dir is not None else
              owned(root/'data/execution/reviews'/plan['id'], root/'data/execution/reviews'))
    sites = {c['site_id'] for c in cases}
    mode, = {c['mode'] for c in cases}
    rows, failed = defaultdict(list), set()
    for slot, source in enumerate((root, *source_roots)):
        try:
            source = Path(source).resolve()
            for ref in _index(source, sites, mode):
                if slot and source_pins is not None:
                    key = ref['id'], ref['idx'], ref['result_sha256']
                    pins = source_pins[slot-1]
                    if key not in pins:
                        if any(p[:2] == key[:2] for p in pins):
                            failed.add(ref['site'])
                        continue
                rows[ref['site']].append((source, slot, ref))
        except _ERRORS:
            failed.update(sites)
    if sparse:
        # Supplemental readback only needs hits. Avoid opening the target
        # model at every site when no run exists for that site.
        cases=[c for c in cases if rows.get(c['site_id']) or c['site_id'] in failed]
    # Share only request-local reads of engine files and schedules across sites.
    # The workbench re-hashes all watched files before releasing the evidence.
    try:
        with reading():
            return {c['index']: _find(root, plan, c, rows[c['site_id']], folder, c['site_id'] in failed)
                    for c in cases}
    except _ERRORS:
        return {c['index']: _miss(_Miss('核对期间原始资料已变化，请重新核对。')) for c in cases}


def find_all(root, plan, *, source_roots=(), source_pins=None, target_dir=None):
    """Return {controlled_index: attribution}; all indices belong to the full plan.

    The caller supplies a trusted plan and roots. Optional per-root source_pins
    restrict history to (batch, index, result_sha256) triples before selecting
    the best owner. While freezing, target_dir points to the staged model files.
    """
    cases = [c for c in plan['cases'] if c.get('mode') == 'controlled']
    return _lookup(root, plan, cases, source_roots, source_pins, target_dir)


def find_covered(root, plan, indexes, *, source_roots=(), source_pins=None):
    """Attribute selected rows of an existing, unmodified review to real owners.

    Indices address the pending rows, even if comparison binding already moved
    some controlled cases to references. Never create an alias in the cache.
    The caller decides whether to use a match and rechecks it before use.
    """
    selected = [ex.indexed_case(plan, i) for i in indexes]
    if not selected or plan.get('independent_rerun'):
        return {}
    root = Path(root).resolve()
    roots = tuple(source_roots)
    pins = None if source_pins is None else tuple(tuple(p) for p in source_pins)
    try:
        with reading():
            _need(re.fullmatch(r'review_[0-9a-f]{32}',plan['id']), '目标计算清单编号无效。')
            folder = owned(root/'data/execution/reviews'/plan['id'],root/'data/execution/reviews')
            record = read_json(owned(folder/'record.json',folder))
            _need(digest(read_json(owned(folder/'plan.json',folder))) == digest(plan)
                  and digest(record) == plan['record_sha256']
                  and _same_record_version(plan,record),
                  '目标清单或方案与冻结记录不一致。')
            matches = {}
            for mode in ('controlled','natural'):
                cases = [c for c in selected if c['mode']==mode]
                if cases:
                    matches.update(_lookup(root,plan,cases,roots,pins,folder,sparse=True))
            return matches
    except _ERRORS as error:
        miss = error if isinstance(error,_Miss) else _Miss('冻结清单、来源或核对依据发生变化，请重新核对。')
        return {c['index']: _miss(miss) for c in selected}


def find_controlled(root, plan, case, *, source_roots=(), source_pins=None, target_dir=None):
    """Check a single controlled row. Prefer find_all for a multi-site review."""
    i = case.get('index')
    if (case.get('mode') != 'controlled' or type(i) is not int or not 0 <= i < len(plan['cases'])
            or plan['cases'][i] != case):
        return _miss(_Miss('请选择清单中实际的温控算例。', 'incompatible'))
    return _lookup(root, plan, [case], source_roots, source_pins, target_dir)[i]
