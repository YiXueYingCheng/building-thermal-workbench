"""A short frozen case -> research outputs. Planning is read-only.

Preparation creates a new versioned draft, an independently verifiable
single-case bundle and a review, never a queue entry. No browser-supplied
path, model, zone assignment, cost, or approval of data is trusted.
"""
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import tempfile
import uuid

import execution_inputs as ex
from contracts import normalize, recipe_digest
from foundation import digest, loads, now, owned, read_json, sha, write_json
from history_locations import engine_location, input_path
from input_pipeline import compact_write
from output_reuse import candidates, reuse
from output_tiers import prepare as outputs
from preparation_recovery import checked
from probe_preview import preview
from result_timeline import require
from spectral_response import frozen_model, registered_input
from wall_observations import METRICS

PROTOCOL = 'frozen_probe_v1'


def request(body):
    require(isinstance(body, dict) and set(body) <= {'source', 'tier', 'points', 'intent', 'confirmed'},
            '请仅指定原算例、测点和记录档位。')
    ref = body.get('source')
    require(isinstance(ref, dict) and set(ref) == {'batch', 'index', 'sha256'}
            and type(ref['index']) is int and 0 <= ref['index'] < 10**9
            and isinstance(ref['batch'], str) and re.fullmatch('batch_[0-9a-f]{32}', ref['batch'])
            and isinstance(ref['sha256'], str) and re.fullmatch('[0-9a-f]{64}', ref['sha256']),
            '请选择已核验的原批次和算例。')
    tier, points = body.get('tier'), body.get('points')
    require(tier in ('selected', 'envelope', 'variables'), '请选择指定补测、整栋详细或全变量试验。')
    if tier in ('envelope', 'variables'):
        require(points is None, '整栋记录无需单独指定表面。')
    else:
        require(isinstance(points, list) and len(points) == 1 and isinstance(points[0], dict),
                '一次选择一个表面及相邻房间。')
        pt = points[0]
        fields = pt.get('fields')
        require(set(pt) == {'wall', 'zone', 'fields'} and isinstance(pt['wall'], str)
                and isinstance(pt['zone'], str) and isinstance(fields, list) and 1 <= len(fields) <= 4
                and all(isinstance(k, str) and k in METRICS for k in fields)
                and len(fields) == len(set(fields)), '测点或观测量不正确。')
        points = [dict(wall=pt['wall'].upper(), zone=pt['zone'].upper(), fields=sorted(fields))]
    return ref, tier, points


def _record(source, request_info, scope, store):
    # The saved draft describes a new study, the exact requests are frozen
    # with the review. Preserve all previously selected Timestep probes.
    tier, points = request_info['tier'], request_info['points']
    config = source['execution'].copy()
    old = config.get('wall_observations') or {}
    if tier != 'variables' and (not old or old.get('frequency') == 'Timestep'):
        chosen = {p['wall'].upper():set(p['fields']) for p in old.get('points', [])}
        if tier == 'envelope':
            chosen = {k:set(METRICS) for k in scope['surfaces']}
        else:
            for point in points:
                chosen.setdefault(point['wall'], set()).update(point['fields'])
        if chosen:
            config['wall_observations'] = dict(building_id=source['factors']['building']['id'],
                frequency='Timestep', points=[dict(wall=k, zone=scope['surfaces'][k]['zone'], fields=sorted(fields))
                                              for k, fields in sorted(chosen.items())])
    title = {'envelope':'整栋详细记录', 'variables':'全变量试验（不含表计）'}.get(tier)
    if not title:
        title = points[0]['wall'] + ' 补测'
    updated = store.update_payload(source, dict(name=source['name'][:60]+' · '+title[:32], execution=config))
    require(all(updated[k] == source[k] for k in ('numerics', 'factors')), '另存会改变原计算条件，已停止准备。')
    updated['provenance']['probe_source'] = request_info
    return updated


def _existing(root, intent):
    # Recover by stable intent even if a confirmation response was lost.
    path = Path(root)/'data/execution/preparations.sqlite'
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preparations'").fetchone():
            return None
        return db.execute('SELECT review, checksum FROM preparations WHERE key=?', (intent,)).fetchone()


def _existing_intent(root, identity, variables):
    """Recover the newest matching local preparation, never rebind its paths."""
    intent = digest(identity)
    if _existing(root, intent):
        return intent
    path = ex.ROOT.parent/'EXECUTOR_COMPATIBILITY.json'
    if not path.is_file():
        return intent
    current = {Path(k).name: v for k, v in identity['executor'].items()}
    updates = ex.verified_output_updates(read_json(path), current)
    # Each output tier has its own first supported executor. Do not walk
    # back to a time before that tier existed. _review still checks all inputs.
    first = 'variable_outputs_update' if variables else 'probe_outputs_update'
    for key in reversed(updates):
        if key == first:
            break
        codes = ex.installed_paths(updates[key]['from'], identity['executor'])
        previous = digest(dict(identity, executor=codes))
        if _existing(root, previous):
            return previous
    return intent


def _review(root, store, row, intent):
    token, checksum = row
    plan = ex.load_review(root, token, checksum)
    record = store.get(plan['record_id'], plan['revision'])
    require(plan.get('probe_derivation', {}).get('intent') == intent, '补测登记与原问题不一致。')
    checked(root, token, checksum, plan['bundle_id'], plan['bundle_sha256'], record)
    result = ex.public(plan, root)
    with closing(sqlite3.connect((root/'data/execution/queue.sqlite').as_uri()+'?mode=ro', uri=True)) as db:
        batch = db.execute('SELECT id,mode,created,checksum FROM batches WHERE review=?', (token,)).fetchone()
    if batch:
        require(batch[3] == checksum, '批次对应的清单已变化。')
        result['existing_batch'] = dict(id=batch[0], mode=batch[1], created=batch[2])
    result['probe_derivation'] = plan['probe_derivation']
    return result


def _publish(root, store, source, case, old, spec, draft, bookmark, *, retention=None):
    engine, files = engine_location(root, old)
    codes = ex.code_hashes()
    if 'variable_profile' in spec:
        # Keep the exact paths measured by calibration. History mappings
        # are for reading old evidence, not rewriting a verified model.
        rebound = {}
        for path, checksum in case['dependencies'].items():
            p = Path(path)
            require(p.is_absolute() and p.is_file() and sha(p)==checksum,
                    '校准时使用的气象或作息原件已变化，不能沿用本次全量记录。')
            rebound[path] = path
    else:
        rebound = {p:str(input_path(root, p, h)) for p,h in case['dependencies'].items()}
    model = spec['model']
    for item in model.get('Schedule:File', {}).values():
        require(item['file_name'] in rebound, '作息文件未登记。')
        item['file_name'] = rebound[item['file_name']]
    require(digest({k:v for k,v in model.items() if not k.startswith('Output')}) == case['physical_digest'],
            '原作息位置或物理模型已有变化。请先在原条件下核实输入。')
    dependencies = {rebound[k]:v for k,v in case['dependencies'].items()}
    intent = bookmark['intent']
    registry = owned(root/'data/execution/preparations.sqlite', root)
    with store.connect() as db:
        db.execute('ATTACH DATABASE ? AS registration', (str(registry),))
        if retention:
            db.execute('ATTACH DATABASE ? AS outcomes', (str(root/'data/execution/queue.sqlite'),))
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS registration.preparations(key TEXT PRIMARY KEY, bundle_id TEXT NOT NULL, '
                   'bundle_sha256 TEXT NOT NULL, review TEXT NOT NULL, checksum TEXT NOT NULL, created TEXT NOT NULL)')
        row = db.execute('SELECT review,checksum FROM registration.preparations WHERE key=?', (intent,)).fetchone()
        if row:
            return tuple(row)
        require(store.get(source['id'], source['revision']) == source, '原方案已变化。')
        record = store.insert_draft(db, source, draft)
        token = 'review_' + uuid.uuid4().hex
        bundle = 'inputs_' + uuid.uuid4().hex
        review_dir = owned(root/'data/execution/reviews'/token, root)
        bundle_dir = owned(root/'data/model-inputs'/bundle, root)
        with tempfile.TemporaryDirectory(dir=review_dir.parent) as tmp:
            inp, rev = Path(tmp)/'input', Path(tmp)/'review'
            inp.mkdir()
            rev.mkdir()
            created = now()
            for folder in (inp, rev):
                compact_write(folder/'000.epJSON', model, root)
                compact_write(folder/'record.json', record, root)
            h = sha(rev/'000.epJSON')
            require(h == sha(inp/'000.epJSON'), '写入模型时发生变化。')
            identity = digest(dict(original=case['identity'], model=h, dependencies=dependencies,
                                   executor=codes, engine=files, requirements=spec['requirements']))
            child = dict(case, index=0, identity=identity, weather=rebound[case['weather']],
                         dependencies=dependencies, model_file='000.epJSON', model_sha256=h)
            # This derivation writes a new, single-row input bundle.
            child.pop('bundle_index', None)
            if 'variable_profile' in spec:
                child['variable_profile'] = spec['variable_profile']
            else:
                child['probe_requirements'] = spec['requirements']
            if child.get('warmup_observer'):
                ex.stage_observer(rev, codes)
            recipe = recipe_digest(normalize(record))
            manifest = dict(format=PROTOCOL, id=bundle, created=created, record_id=record['id'], revision=1,
                            record_name=record['name'], case_count=1, recipe_sha256=recipe,
                            identity=dict(record=digest(record), recipe=recipe, probe=intent),
                            probe_derivation=bookmark, generated_bytes=(inp/'000.epJSON').stat().st_size,
                            cases=[{k:child[k] for k in ('city','site_id','mode','period','step_minutes',
                                                        'model_file','model_sha256','weather')}])
            write_json(inp/'manifest.json', manifest, root)
            plan = {k:old[k] for k in ('output_contract', 'conditioned_area_m2') if k in old}
            plan.update(id=token, cases=[child], case_count=1, created=created, bundle_id=bundle,
                        bundle_sha256=sha(inp/'manifest.json'), engine=engine, engine_files=files,
                        code_hashes=codes, probe_derivation=bookmark, record_id=record['id'],
                        record_name=record['name'], revision=1, record_sha256=digest(record))
            write_json(rev/'plan.json', plan, root)
            checksum = sha(rev/'plan.json')
            require(codes == ex.code_hashes(), '程序已更新，请重新核对。')
            inp.rename(bundle_dir)
            rev.rename(review_dir)
            try:
                ex.load_review(root, token, checksum)
                if retention:
                    retention.install(db,plan,checksum)
                db.execute('INSERT INTO registration.preparations VALUES(?,?,?,?,?,?)',
                           (intent, bundle, plan['bundle_sha256'], token, checksum, created))
            except Exception:
                if retention:
                    bundle_dir.rename(inp)
                    review_dir.rename(rev)
                raise
    return token, checksum


def resolve(root, store, body, *, prepare=False, retention=None):
    root = Path(root).resolve()
    ref, tier, points = request(body)
    if retention:
        require(not prepare and tier=='variables' and ref==retention.ref, '只能保留本次全变量试跑。')
    if prepare:
        require(body.get('confirmed') is True, '请明确确认另存补测方案并准备预算。此步骤不会提交。')
    scope = preview(root, ref['batch'], str(ref['index']), ref['sha256'])
    folder, case, record, plan, job, raw, token = registered_input(root, ref)
    require(scope['view_token'] == token and case.get('physical_digest'), '原输入或结果有变化，请刷新。')
    model = frozen_model(folder, case)
    variables = tier == 'variables'
    if variables:
        from variable_samples import prepare as calibrated
        from variable_outputs import preflight
        require(job['status'] in ('passed','reused') and not raw.get('scientific_review'),
                '请从自动核验通过的原结果进入全变量试验。')
        spec = calibrated(root,ref,model,case,plan,raw)
        if prepare:
            from variable_samples import _path
            from variable_retention import describe
            held = describe(root,ref,read_json(_path(root,ref)))
            require(not held or held['state']!='held','全变量试跑已暂存。请先选择保留结果或仅留样本。')
    else:
        spec = outputs(model, case, tier, points=points)
    require({k:v for k,v in model.items() if k!='Output:Variable'} ==
            {k:v for k,v in spec['model'].items() if k!='Output:Variable'}, '补测不能改变其他模型字段。')
    bookmark = dict(source=ref, points=points, tier=tier, model_sha256=case['model_sha256'],
                    record_name=record['name'], revision=record['revision'], step_minutes=case['step_minutes'],
                    period=case['period'], city=case['city'], mode=case['mode'])
    if variables:
        bookmark['calibration'] = spec['variable_profile']['calibration']
    identity = dict(schema=PROTOCOL, source=bookmark, token=token, model=digest(spec['model']),
                    requirements=spec['requirements'], executor=ex.code_hashes())
    intent = _existing_intent(root, identity, variables)
    bookmark.update(intent=intent, estimate=spec['estimate'])
    if prepare:
        require(body.get('intent') == intent, '补测选项或来源已变化，请重新核对。')
    result = dict(derivation=bookmark, reused=None, rejected=[], checked=0, review=None, new_cases=0)
    if variables:
        result['cost'] = spec['cost']
    offset = 0
    while offset is not None:
        page = candidates(root, ref, offset=offset)
        for other in page['items']:
            if other == ref and spec['added']:
                continue
            result['checked'] += 1
            if variables and not prepare and retention is None:
                decision = reuse(root, ref, other, tier, preview_profile=spec['variable_profile'])
            else:
                decision = reuse(root, ref, other, tier, points=points)
            if decision['reusable']:
                result['reused'] = decision
                return result
            if len(result['rejected']) < 5:
                result['rejected'].append(dict(batch=other['batch'], reason=decision['reason']))
        offset = page['next_offset']
    require(spec['added'], '原模型已请求这些量，未找到完整记录，请先核对原结果。')
    # A verified existing result can answer even when an old budget cannot
    # be submitted from this location. Validate a budget only if needed.
    row = _existing(root, intent)
    if row:
        result['review'] = _review(root, store, row, intent)
        result['review']['preparation_reused'] = True
        if variables:
            result['preflight'] = preflight(root,spec['variable_profile'])
        else:
            from probe_costs import preview as predict
            result['cost']=predict(root,model,case,plan['engine_files'],spec['estimate']['added_readings'],spec['model'])
        result['new_cases'] = 0 if result['review'].get('existing_batch') else 1
        return result
    ex.load_review(root, plan['id'], sha(folder/'plan.json'), historical=True, only_index=case['index'])
    require(store.get(record['id'], record['revision']) == record, '原保存版本与算例快照不符。')
    draft = _record(record, bookmark, scope, store)
    if variables:
        gate = result['preflight'] = preflight(root,spec['variable_profile'])
        if prepare:
            require(gate['allowed'],gate['reason'])
    else:
        from probe_costs import preview as predict
        result['cost']=predict(root,model,case,plan['engine_files'],spec['estimate']['added_readings'],spec['model'])
    result.update(new_cases=1, draft_name=draft['name'])
    if retention:
        _publish(root,store,record,case,plan,spec,draft,bookmark,retention=retention)
        return
    if prepare:
        row = _publish(root, store, record, case, plan, spec, draft, bookmark)
        result['review'] = _review(root, store, row, intent)
    return result

