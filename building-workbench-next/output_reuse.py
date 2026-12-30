"""Look up explicitly requested observation subsets. No cache/queue writes.

A positive answer is an attribution to an existing result, never permission to
execute, promote a warning, or manufacture a new passed job.
"""
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from execution_inputs import observer_checksum, OUTPUT_CONTRACT, reviewed_executor
from foundation import digest, owned
from history_locations import engine_location
from model_adapter import VerifiedReader
from output_tiers import prepare, verify, grid
from probe_preview import _targets
from result_availability import path_checked, safe_child
from result_timeline import require, source
from spectral_response import registered_input


def _hash(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def _ref(ref, kind):
    require(isinstance(ref, dict) and set(ref) == {kind, 'index', 'sha256'}
            and isinstance(ref[kind], str) and re.fullmatch(kind + '_[a-f0-9]{32}', ref[kind])
            and type(ref['index']) is int and ref['index'] >= 0 and _hash(ref['sha256']),
            '请提供原工作区的批次或预算、算例序号和校验值。')


def _read(reader, path, checksum, *, as_json=False):
    require(_hash(checksum), '缺少可核对的文件校验值。')
    method = reader.json if as_json else reader.check
    return method(dict(path=str(path), sha256=checksum))


def _frozen(root, ref, reader):
    """Resolve against this workspace. This is not the submission preflight."""
    _ref(ref, 'review')
    folder = owned(root/'data/execution/reviews'/ref['review'], root)
    plan = _read(reader, folder/'plan.json', ref['sha256'], as_json=True)
    require(plan['id'] == ref['review'] and plan['case_count'] == len(plan['cases']),
            '预算身份或算例数量不符。')
    cases = [c for c in plan['cases'] if c['index'] == ref['index']]
    require(len(cases) == 1, '没有唯一对应的冻结算例。')
    case = cases[0]
    record_path = owned(folder/'record.json', folder)
    from foundation import read_json, sha
    record_hash = sha(record_path)
    record = read_json(record_path)
    require(digest(record) == plan['record_sha256'] and record['id'] == plan['record_id']
            and record['revision'] == plan['revision'], '冻结方案版本已变化。')
    _read(reader, record_path, record_hash)
    require(re.fullmatch('inputs_[a-f0-9]{32}', plan['bundle_id']), '输入清单编号无效。')
    manifest = owned(root/'data/model-inputs'/plan['bundle_id']/'manifest.json', root)
    _read(reader, manifest, plan['bundle_sha256'])
    model = _read(reader, owned(folder/case['model_file'], folder), case['model_sha256'], as_json=True)
    require(case.get('output_contract', OUTPUT_CONTRACT) == plan['output_contract']
            and _hash(case['identity']) and _hash(case['physical_digest']), '原算例输出或身份不完整。')
    grid(case, model)
    require(case['site_id'] and case['weather'] in case['dependencies']
            and all(str(Path(f['file_name']).resolve()) in case['dependencies']
                    for f in model.get('Schedule:File', {}).values()), '天气或作息文件没有冻结依据。')
    require(plan['engine'] in plan['engine_files'] and plan['code_hashes'], '引擎或执行依据缺失。')
    if model.get('PythonPlugin:Instance') or case.get('warmup_observer'):
        require(case.get('warmup_observer') and set(model['PythonPlugin:Instance']) == {'WB Daily Warmup'}
                and model['PythonPlugin:Instance']['WB Daily Warmup']['python_module_name'] == 'wb_warmup',
                '存在不能核对的模型插件。')
        _read(reader, folder/'wb_warmup.py', observer_checksum(plan['code_hashes']))
    return plan, case, model


def _registered(root, ref, reader):
    _ref(ref, 'batch')
    folder, case, _, plan, job, raw, token = registered_input(root, ref)
    require(job['status'] in ('passed', 'reused') and raw['status'] == 'passed'
            and not any(raw.get(k) for k in ('pending_warnings', 'scientific_review',
                                            'reviewed_warnings', 'acceptance_scope', 'calendar_adoption')),
            '仅自动核验通过的观测可复用。待复核或限定用途须另行核对。')
    from execution_queue import completion_verified
    require(completion_verified(raw),
            '原正式期、预热或输出完整性核验不通过。')
    require(raw.get('output_contract', OUTPUT_CONTRACT) == plan['output_contract']
            and (job['status'] != 'passed' or job['attempt'] == raw.get('attempt')),
            '结果所属的执行或输出档位不符。')
    from foundation import sha
    frozen = _frozen(root, dict(review=plan['id'], index=ref['index'],
                                 sha256=sha(folder/'plan.json')), reader)
    require(frozen[0] == plan and frozen[1] == case, '读取期间冻结清单发生变化。')
    # SQL is checked by source(). Verify the actual model, observer and end/err files too.
    seen = set()
    for path, checksum in raw['artifacts'].items():
        name = Path(path).name
        require(name not in seen, '结果资料文件重名。')
        seen.add(name)
        if name == 'eplusout.sql':
            continue
        file = path_checked(root, path)
        if name == 'model.epJSON':
            require(_read(reader, file, checksum, as_json=True) == frozen[2], '实际运行模型与冻结模型不符。')
        else:
            _read(reader, file, checksum)
            if name == 'wb_warmup.py':
                require(checksum == observer_checksum(plan['code_hashes']), '实际预热程序与冻结程序不符。')
    require({'model.epJSON', 'eplusout.err', 'eplusout.end', 'eplusout.sql'} <= seen
            and (not case.get('warmup_observer') or 'wb_warmup.py' in seen), '缺少执行依据。')
    return frozen, token


def _codes(plan):
    codes = plan.get('code_hashes')
    require(isinstance(codes, dict) and codes, '缺少执行程序登记。')
    simple = {Path(k).name: v for k, v in codes.items()}
    require(len(simple) == len(codes) and all(_hash(h) for h in simple.values()), '执行程序登记不唯一。')
    return simple


def _compatible_codes(a, b, original=None, *, root=None):
    # Only audited additions to output handling are allowed. This is
    # directional and requires the candidate to cite this precise source.
    before, after = _codes(a), _codes(b)
    derivation = b.get('probe_derivation', {})
    if not isinstance(derivation, dict):
        return False
    # JSON false and 0 compare equal in Python. No implicit case-index conversion.
    source_ref = derivation.get('source')
    for ref in (original, source_ref):
        if ref is not None and (not isinstance(ref, dict) or type(ref.get('index')) is not int
                                or ref['index'] < 0):
            return False
    timestep = a.get('output_contract')=='timeseries_timestep_v1'
    cases = b.get('cases', [])
    full = derivation.get('tier')=='variables' or any('variable_profile' in c for c in cases)
    full_step = full and (timestep or b.get('output_contract')=='timeseries_timestep_v1')
    if full_step or (before != after and 'cases' in a):
        if (type(b.get('case_count')) is not int or b['case_count'] != 1 or len(cases) != 1
                or type(cases[0].get('index')) is not int or cases[0]['index'] != 0
                or b.get('site_recalculation')):
            return False
    if full_step:
        # Validate the source and the measured single-case profile before
        # trying either upgrade path (some historical versions match both).
        if (derivation.get('tier')!='variables' or not timestep
                or b.get('output_contract')!=a['output_contract'] or not original
                or source_ref!=original):
            return False
        profile = cases[0].get('variable_profile', {})
        if (profile.get('schema')!=2 or not profile.get('original',{}).get('step')
                or not _hash(profile.get('calibration')) or profile['calibration']!=derivation.get('calibration')):
            return False
    if original and source_ref == original and 'cases' in a:
        parent = [c for c in a['cases'] if c.get('index') == original['index']]
        if (len(parent) != 1 or type(parent[0]['index']) is not int
                or not _hash(parent[0].get('model_sha256'))
                or derivation.get('model_sha256') != parent[0]['model_sha256']):
            return False
    if before == after:
        return reviewed_executor(before)
    if not original or source_ref != original:
        return False
    from foundation import ROOT, read_json
    from execution_inputs import code_hashes, verified_output_updates, output_versions
    contract = read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')
    running = {Path(k).name: v for k, v in code_hashes().items()}
    updates = verified_output_updates(contract, running)
    if not updates:
        return False

    # For real plans bind a derived observation to the original case, not
    # just a recognized pair of executors. Keep program-only checks separate.
    if 'cases' in a:
        if 'batch' not in original or b.get('output_contract') != a.get('output_contract'):
            return False
        tier = derivation.get('tier')
        if tier == 'variables':
            profile = cases[0].get('variable_profile') or {}
            if not _hash(profile.get('calibration')) or profile['calibration'] != derivation.get('calibration'):
                return False
        elif tier not in ('selected', 'envelope') or full or not cases[0].get('probe_requirements'):
            return False
        thermal = output_versions(updates, 'thermal_recording_update')
        for plan, codes in ((a, before), (b, after)):
            if (codes not in thermal
                    and (plan.get('thermal_plan') or any(c.get('thermal_recording') for c in plan['cases']))):
                return False

    # A release may be both a historical read baseline and a chain member.
    # For such a release the directional check wins, even for full records.
    edges = list(updates.values())
    retained = list(updates).index('variable_timestep_update')
    if full_step and not any(after == edge['to'] for edge in edges[retained:]):
        return False
    for i, edge in enumerate(edges):
        if before == edge['from']:
            return any(after == later['to'] for later in edges[i:])
    return full_step and before in contract['historical_baselines'].values()


def _same(target, candidate, original=None, *, root=None):
    a, x, m = target
    b, y, n = candidate
    for key, title in (('site_id', '地点'), ('period', '时段'), ('mode', '运行模式'),
                       ('step_minutes', '求解步长'), ('physical_digest', '物理模型')):
        require(x[key] == y[key], title + '不一致。')
    # Only the request list may differ. The legacy physical digest excludes
    # all Output* keys; keep SQL settings, controls, diagnostics, meters etc.
    require(digest({k:v for k,v in m.items() if k != 'Output:Variable'}) ==
            digest({k:v for k,v in n.items() if k != 'Output:Variable'}), '除观测请求外还有模型差异。')
    require(x['weather'] == y['weather'] and x['dependencies'] == y['dependencies'], '气象或作息依赖不一致。')
    require(a['engine'] == b['engine'] and a['engine_files'] == b['engine_files'], '冻结引擎不一致。')
    require(_compatible_codes(a, b, original, root=root) and x.get('warmup_observer') == y.get('warmup_observer'),
            '执行程序或预热记录条件不一致。')


def _retained_index(root, reader, raw, case, model, target, env, sql_sha, profile):
    """Read-only preview of the very SQL checked at calibration and again at registration.

    Call only inside source() after _registered(). Those checks hash the full SQL,
    summary and all artifacts and monitor them for changes. Never use a path,
    file time or series count as a substitute for the registered bytes.
    """
    report = raw['variable_outputs']
    estimate = profile['estimate']
    require(profile == case['variable_profile'] and profile['schema'] == 2
            and raw['retained_trial'] == dict(source=target, calibration=profile['calibration'])
            and profile['reference_sql'] == sql_sha and profile['model'] == digest(model)
            and all(report[k] == profile[k] for k in ('layout', 'version', 'original', 'calibration'))
            and report['points'] == estimate['points_per_series'] == grid(case, model)[2]
            and report['series'] == estimate['total_series']
            and report['readings'] == estimate['total_readings'] == report['points'] * report['series']
            and report['total_rows'] == estimate['all_rows'],
            '留存记录与同条件校准依据不符，请重新核对原件。')
    files = [p for p,h in raw['artifacts'].items()
             if Path(p).name == report['index_file'] == 'variable-index.json' and h == report['index_sha256']]
    require(len(files) == 1, '缺少已核验的全变量目录。')
    index = _read(reader, path_checked(root,files[0]), report['index_sha256'], as_json=True)
    series = index['series']
    require(index['schema'] == 1 and index['identity'] == case['identity']
            and index['model_sha256'] == case['model_sha256'] and index['sql_sha256'] == sql_sha
            and index['environment'] == env and len(series) == report['series']
            and len({row['sql_id'] for row in series}) == len(series),
            '全变量目录与核验结果不符。')
    return _observation_index(series, report)


def _observation_index(series, report):
    from variable_outputs import distinct_series
    visible = distinct_series(series, report)
    if visible is series:
        return dict(series=series, readings=report['readings'])
    require(len(visible)==report['distinct_series']
            and len(visible)*report['points']==report['distinct_readings'],
            '等值输出与核验目录不一致。')
    return dict(series=visible, readings=report['distinct_readings'],
                raw_series=len(series), raw_readings=report['readings'])


def reuse(root, target, candidate, tier, *, points=None, purpose='observation', preview_profile=None):
    """Check a single proposed attribution. Never use the flag as a job cache key."""
    try:
        require(purpose == 'observation', '仅支持当前指定观测，不替代全年、日历、正式重跑或整项核验。')
        root = Path(root).resolve()
        reader = VerifiedReader()
        desired = (_frozen(root, target, reader) if isinstance(target, dict) and 'review' in target
                   else _registered(root, target, reader)[0])
        actual, token = _registered(root, candidate, reader)
        _same(desired, actual, target, root=root)
        plan, case, model = actual
        # Keep ordinary workspace checks for frozen files. Relocation only
        # applies to the engine and dependency list, never to SQL identity.
        deps = VerifiedReader(history_root=root)
        _, engine = engine_location(root, plan)
        for files in (case['dependencies'], engine):
            for path, checksum in files.items():
                _read(deps, path, checksum)
        if tier=='variables':
            require(points is None and 'variable_profile' in case and
                    plan.get('probe_derivation',{}).get('source')==target,
                    '缺少同源全变量逐步记录。')
        else:
            required = prepare(desired[2], desired[1], tier, points=points)['requirements']
        with source(root, candidate['batch'], candidate['index'], budget=120) as (db, raw, env, info):
            require(info['view_token'] == token and info['summary_sha256'] == candidate['sha256']
                    and info['identity'] == case['identity'] and not info['review_info'],
                    '原结果已更新或采用用途受限。')
            _targets(db, model, case['mode'])
            if (tier == 'variables' and preview_profile is not None and raw.get('retained_trial')
                    and case['variable_profile'] == preview_profile):
                result = _retained_index(root, reader, raw, case, model, target, env,
                                         info['sql_sha256'], preview_profile)
            elif tier=='variables':
                from variable_outputs import verify as verify_variables
                report=verify_variables(db,env,case,model)
                require(raw.get('variable_outputs',{}).get('layout')==report['layout'],
                        '全变量实际记录与核验清单不符。')
                result=_observation_index(report['series_index'],report)
            else:
                result = verify(db, env, case, required)
            deps.unchanged()
            reader.unchanged()
        return dict(result, reusable=True, reason='指定逐步观测已完整核对，仅引用原结果。', purpose=purpose,
                    target=target, source=candidate, sql_sha256=info['sql_sha256'],
                    identity=case['identity'], physical_digest=case['physical_digest'],
                    record_id=plan['record_id'], revision=plan['revision'], site_id=case['site_id'],
                    view_token=token, environment=env)
    except ValueError as exc:
        return dict(reusable=False, reason=str(exc), series=[])
    except (KeyError, OSError, sqlite3.Error, TypeError, IndexError, AttributeError):
        return dict(reusable=False, reason='原工作区的登记、冻结输入或结果资料不完整。', series=[])


def candidates(root, target, *, offset=0, limit=20, include_review=False):
    """Cheap page of possible references, not a reuse decision. Check each with reuse."""
    require(type(offset) is int and offset >= 0 and type(limit) is int and 1 <= limit <= 100, '分页范围无效。')
    root = Path(root).resolve()
    reader = VerifiedReader()
    desired = (_frozen(root, target, reader) if isinstance(target, dict) and 'review' in target
               else _registered(root, target, reader)[0])
    case = desired[1]
    queue = safe_child(root, root/'data/execution/queue.sqlite')
    with closing(sqlite3.connect(queue.as_uri()+'?mode=ro', uri=True)) as db:
        rows = db.execute("""SELECT j.batch,j.idx,j.result_sha256 FROM jobs j
            JOIN batches b ON j.batch=b.id, json_each(b.plan, '$.cases') c
            WHERE (j.status IN ('passed','reused') OR (? AND j.status='review')) AND j.result IS NOT NULL
              AND json_extract(c.value,'$.index')=j.idx AND json_extract(c.value,'$.site_id')=?
              AND json_extract(c.value,'$.physical_digest')=?
            ORDER BY j.updated DESC,j.batch,j.idx LIMIT ? OFFSET ?""",
            (include_review, case['site_id'], case['physical_digest'], limit+1, offset)).fetchall()
    reader.unchanged()
    return dict(items=[dict(batch=b,index=i,sha256=h) for b,i,h in rows[:limit]],
                next_offset=offset+limit if len(rows)>limit else None)
