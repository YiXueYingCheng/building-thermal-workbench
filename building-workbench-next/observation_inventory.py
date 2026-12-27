"""Read-only answers about selected averages, never a run or a reuse ticket."""
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
import math
from pathlib import Path
import sqlite3

import output_reuse as reuse
from output_tiers import _requirements, geometry, grid, verify
from result_timeline import dictionary, interval_records, require, source


RATES = ('Zone Timestep', 'Hourly', 'Daily')
FIELDS = ('outside', 'inside', 'inward', 'air')
READABLE = ('native', 'aggregate')
PAGE_SIZE = 12
ERRORS = (ValueError, KeyError, IndexError, AttributeError, TypeError, OSError, sqlite3.Error, OverflowError)


def choices(model, case):
    """Only list the frozen exterior surfaces with unambiguous adjacent zones."""
    try:
        grid(case, model)
        return [dict(wall=name, zone=zone, kind=kind)
                for name, zone, kind in sorted(geometry(model, case)[0].values())]
    except ERRORS:
        return []


def _minutes(rate, step):
    return {'Zone Timestep': step, 'Hourly': 60, 'Daily': 1440}[rate]


def _read_values(db, env, raw, code, rate, sql_hash):
    # Page on whole simulation days. Each day ends at its own 24:00.
    first, step, length = grid(raw)
    days = length * step // 1440
    per_day = 1440 // _minutes(rate, step)
    chunk = 12000 // per_day
    values = []
    axis = sha256()
    for i in range(0, days, chunk):
        start = first + timedelta(days=i)
        end = first + timedelta(days=min(days, i + chunk) - 1)
        data = interval_records(db, env, raw, [code], rate, start.strftime('%m-%d'),
                                end.strftime('%m-%d'), verified_sql=sql_hash)
        values.extend(p['Value'] for p in data[code])
        for p in data[code]:
            axis.update(f"{p['TimeIndex']}\n".encode('ascii'))
    require(len(values) == per_day * days and all(abs(v) <= 1e300 for v in values),
            '原读数缺失或超出核对范围。')
    if rate != RATES[0]:
        total = db.execute("""SELECT COUNT(*) FROM ReportData r LEFT JOIN Time t USING(TimeIndex)
                WHERE r.ReportDataDictionaryIndex=? AND COALESCE(t.WarmupFlag,0)=0""", (code,)).fetchone()[0]
        require(total == len(values), '正式期外另有记录，需核对时间范围。')
    return values, axis.hexdigest()


def _declared(model, spec, rate):
    freq = 'timestep' if rate == RATES[0] else rate.casefold()
    return any(v.get('variable_name', '').casefold() == spec['name'].casefold()
               and v.get('reporting_frequency', 'Hourly').casefold() == freq
               and (v.get('key_value') or '*').casefold() in ('*', spec['key'].casefold())
               for v in model.get('Output:Variable', {}).values())


def _series(db, env, raw, model, rows, spec, wanted, sql_hash):
    key, name = spec['key'].casefold(), spec['name'].casefold()
    matches = [r for r in rows if (r['KeyValue'] or '').casefold() == key
               and r['Name'].casefold() == name]
    # Prefer direct readings. A declared but broken finer source is not a missing measurement.
    for rate in reversed(RATES[:RATES.index(wanted)+1]):
        found = [r for r in matches if r['ReportingFrequency'] == rate]
        if not found:
            require(not _declared(model, spec, rate), '模型已要求记录，但原库缺少对应序列。')
            continue
        require(len(found) == 1, '同一对象有多个同名序列，不能任选其一。')
        row = found[0]
        code = row['ReportDataDictionaryIndex']
        require(type(code) is int and code > 0 and row['IsMeter'] == 0
                and row['TimestepType'] == 'Zone' and row['Units'] == spec['unit']
                and row['Type'] == spec['statistic'] == 'Avg' and not row['ScheduleName'],
                '编号、对象类型、单位、统计方式或记录作息不符。')
        if rate == RATES[0]:
            report = verify(db, env, raw, [spec])
            require(report['series'][0]['sql_id'] == code, '逐步序列身份不符。')
        values, axis = _read_values(db, env, raw, code, rate, sql_hash)
        step = raw['step_minutes']
        width = _minutes(wanted, step) // _minutes(rate, step)
        reduced = [math.fsum(values[i:i+width])/width for i in range(0, len(values), width)]
        return dict(state='native' if rate == wanted else 'aggregate',
                    original_frequency=rate, sql_id=code, original_count=len(values), time_axis=axis,
                    count=len(reduced), first=reduced[0], last=reduced[-1],
                    minimum=min(reduced), maximum=max(reduced))
    if any(r['ReportingFrequency'] not in (*RATES, 'Monthly', 'Run Period', 'Annual') for r in matches):
        return dict(state='unverified', reason='另有未核对的保存频率。')
    return dict(state='missing', reason='只有更粗的记录，无法还原。' if matches else '未记录该量。')


def _guard(root, ref):
    from execution_queue import bound_case
    _, case, _, plan, job, raw, _ = reuse.registered_input(root, ref)
    require(bound_case(plan, job) == case, '登记算例与冻结依据不符。')
    if job['status'] == 'reused':
        from result_purpose import _reuse_owner
        _reuse_owner(root, job, raw, verify_plans=True)
    return job['status'] not in ('passed', 'reused') or raw.get('status') != 'passed' or any(
        raw.get(k) for k in ('pending_warnings', 'scientific_review', 'reviewed_warnings',
                             'acceptance_scope', 'calendar_adoption'))


def _lineage(plan, target):
    # Never silently substitute a derivative of an unrelated original result.
    if 'probe_derivation' in plan:
        require(plan['probe_derivation'].get('source') == target, '补测结果引用了其他来源。')


def _inspect(root, ref, frozen, token, specs, rate):
    plan, case, model = frozen
    deps = reuse.VerifiedReader(history_root=root)
    _, engine = reuse.engine_location(root, plan)
    for files in (case['dependencies'], engine):
        for path, checksum in files.items():
            reuse._read(deps, path, checksum)
    results = []
    with source(root, ref['batch'], ref['index'], budget=120) as (db, raw, env, info):
        require(info['view_token'] == token and info['summary_sha256'] == ref['sha256']
                and info['identity'] == case['identity'] and not info['review_info'],
                '登记或用途已变，请重新核对。')
        reuse._targets(db, model, case['mode'])
        rows = dictionary(db, raw)
        for spec in specs:
            try:
                row = _series(db, env, raw, model, rows, spec, rate, info['sql_sha256'])
            except ValueError as exc:
                row = dict(state='unverified', reason=str(exc))
            if row['state'] in READABLE:
                row.update(source=ref, sql_sha256=info['sql_sha256'], identity=case['identity'])
            results.append(row)
        for rate_seen in RATES:
            at_rate = [r for r in results if r.get('original_frequency') == rate_seen]
            if len({r['time_axis'] for r in at_rate}) > 1:
                for row in at_rate:
                    row.clear()
                    row.update(state='unverified', reason='各列时间编号不一致，不能联动。')
        deps.unchanged()
    return results


def _collect(groups, points, partial, reason=None):
    # A joint observation must come from a single validated source, even if two
    # separate records both appear individually adequate.
    complete = [g for g in groups if all(r['state'] in READABLE for r in g)]
    if complete:
        rows = max(complete, key=lambda g: sum(r['state'] == 'native' for r in g))
        return dict(rows=rows, same_source=True, missing_series=0, new_readings=0, new_cases=0)
    rank = ['native', 'aggregate', 'unverified', 'restricted', 'missing']
    rows = [min(column, key=lambda r: rank.index(r['state'])) for column in zip(*groups)]
    if partial:
        rows = [dict(state='unverified', reason=reason or '还有候选未核对。') if r['state'] == 'missing'
                else r for r in rows]
    gaps = sum(r['state'] == 'missing' for r in rows)
    uncertain = any(r['state'] in ('restricted', 'unverified') for r in rows)
    split = not gaps and not uncertain
    n = None if uncertain or split else gaps
    return dict(rows=rows, same_source=False, split=split, missing_series=n,
                new_readings=None if n is None else n*points, new_cases=None if n is None else 1)


def _reason(exc):
    return str(exc) if isinstance(exc, ValueError) else '原件、登记或读取依据不完整。'


def _others(root, target):
    """Offset pages are separate reads. Never infer absence across a changing list."""
    path = reuse.safe_child(root, root/'data/execution/queue.sqlite')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as watch:
        # This connection holds no transaction or read lock between page reads.
        def version():
            return path.stat().st_ino, watch.execute('PRAGMA data_version').fetchone()[0]

        initial = version()
        seen = set()
        origin = (target['batch'], target['index'])
        offset = 0
        while True:
            page = reuse.candidates(root, target, offset=offset, limit=PAGE_SIZE, include_review=True)
            items, following = page['items'], page['next_offset']
            require(isinstance(items, list) and 0 < len(items) <= PAGE_SIZE and
                    (following is None or (type(following) is int and following == offset + len(items))),
                    '候选分页不连续，请重新核对。')
            require(initial == version(), '分页期间结果登记有变，请重新核对。')
            for item in items:
                key = (item['batch'], item['index'])
                require(key not in seen, '候选来源重复或顺序已变，请重新核对。')
                seen.add(key)
                if key == origin:
                    require(item == target, '原批次的登记已变化，请重新选择。')
                else:
                    yield item
            require(initial == version(), '分页期间结果登记有变，请重新核对。')
            if following is None:
                require(origin in seen, '候选中缺少原批次，请重新核对。')
                return
            offset = following


def inspect_request(root, body):
    """A diagnostic only. Never substitute for output_reuse.reuse or plan validation."""
    root = Path(root).resolve()
    require(isinstance(body, dict) and not set(body) - {
        'source', 'point', 'frequency', 'purpose', 'scope', 'view_token'}, '请核对本次范围。')
    ref, point, rate = body.get('source'), body.get('point'), body.get('frequency')
    reuse._ref(ref, 'batch')
    require(rate in RATES and isinstance(point, dict) and set(point) == {'wall','zone','fields'}
            and isinstance(point['zone'], str) and isinstance(point['wall'], str)
            and isinstance(point['fields'], list) and 1 <= len(point['fields']) <= len(FIELDS)
            and all(f in FIELDS for f in point['fields'])
            and len(set(point['fields'])) == len(point['fields']), '请选一个表面、相邻热区与不重复的观测量。')
    fields = point['fields']
    checked = 0

    def issue(state, why):
        return [dict(state=state, reason=why) for _ in fields]

    def finish(groups, points=None, search_issue=None):
        result = _collect(groups, points, search_issue is not None, search_issue)
        if search_issue is not None:
            result['search_issue'] = search_issue
        for field, row in zip(fields, result['rows']):
            row.update(field=field, key=point['zone'] if field == 'air' else point['wall'])
        return dict(result, target=ref, frequency=rate, points=points, sources_checked=checked,
                    partial=search_issue is not None, purpose='observation')

    def check_other(candidate):
        try:
            reuse._ref(candidate, 'batch')
            if _guard(root, candidate):
                return issue('restricted', '另有待复核或仅限特定用途的结果。')
            other, key = reuse._registered(root, candidate, reader)
            _lineage(other[0], ref)
            reuse._same(desired, other, ref, root=root)
            return _inspect(root, candidate, other, key, ordered, rate)
        except ERRORS as exc:
            return issue('unverified', _reason(exc))

    try:
        if body.get('purpose', 'observation') != 'observation':
            return finish([issue('restricted', '仅核对指定观测，不扩大其他用途。')])
        checked = 1
        if _guard(root, ref):
            return finish([issue('restricted', '本次仅核对自动通过的指定观测，请回原批次核对用途。')])
        reader = reuse.VerifiedReader()
        desired, token = reuse._registered(root, ref, reader)
        _, case, model = desired
        scope = {k: case[k] for k in ('step_minutes', 'period', 'mode')}
        require(body.get('scope', scope) == scope and body.get('view_token', token) == token,
                '来源、时段、步长或运行模式已变，请重新选择。')
        _, step, length = grid(case, model)
        points = length * step // _minutes(rate, step)
        specs = {r['field']: r for r in _requirements(model, case, 'selected', [point])}
        ordered = [specs[f] for f in fields]
        groups = [_inspect(root, ref, desired, token, ordered, rate)]
        search_issue = None
        # A complete native source already has the best possible coverage.
        # Otherwise keep looking for a native alternative to a derived mean.
        try:
            with closing(_others(root, ref)) as others:
                while not all(r['state'] == 'native' for r in groups[-1]):
                    candidate = next(others, None)
                    if candidate is None:
                        break
                    checked += 1
                    groups.append(check_other(candidate))
        except ERRORS as exc:
            search_issue = _reason(exc)
        reader.unchanged()
        result = finish(groups, points, search_issue)
        for row, spec in zip(result['rows'], ordered):
            row.update(unit=spec['unit'], key=spec['key'])
        n = result['missing_series']
        return dict(result, scope=scope, site_id=case['site_id'], physical_digest=case['physical_digest'],
                    step_readings=n * length if n is not None else None)
    except ERRORS as exc:
        return finish([issue('unverified', _reason(exc))])
