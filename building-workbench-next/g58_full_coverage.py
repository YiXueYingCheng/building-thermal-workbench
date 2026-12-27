"""Reuse only the registered, exact full-variable coverage proof inside g58_results._source.

variable_outputs.inspect_sql already visited every dictionary/time pair, including
monthly and run-period values.  Its proof does not cover G58 physical value ranges.
"""
from hashlib import sha256
from pathlib import Path

import output_storage
import result_timeline as tl
from execution_queue import completion_verified
from foundation import digest, loads
from result_timeline import require


_STEP = 'Zone Timestep'
_INDEX = 'variable-index.json'


def _index(root, raw, report, source):
    folder = output_storage.result_folder(raw, root)
    paths = {}
    for name, checksum in raw['artifacts'].items():
        leaf = Path(name).name.lower()
        if leaf in (_INDEX, 'eplusout.sql'):
            require(leaf not in paths, '全量清单或 SQL 登记重复。')
            paths[leaf] = tl.path_checked(root, name), checksum
    require(paths.get('eplusout.sql') == (folder/'run/eplusout.sql', source['sql_sha256']),
            '原执行的 SQL 与核对来源不符。')
    require(report['index_file'] == _INDEX and
            paths.get(_INDEX) == (folder/_INDEX, report['index_sha256']), '全量清单与原执行不符。')
    path = paths[_INDEX][0]
    before = tl.stamp(path)
    require(0 < before[0] <= 32 * 1024**2, '全量清单超出原读取范围。')
    data = path.read_bytes()
    require(tl.stamp(path) == before and sha256(data).hexdigest() == report['index_sha256'],
            '全量清单已变化。')
    return loads(data.decode('utf-8-sig')), (path, before)


def _verify(db, env, case, raw, source, sizes, index):
    profile, report = case['variable_profile'], raw['variable_outputs']
    require(completion_verified(raw, reviewed_warmup=bool(raw.get('scientific_review')))
            and raw['status'] == 'passed' and not raw.get('pending_warnings')
            and raw['attempt'] == source['source_attempt'], '原执行的完成核对不完整。')
    require(type(index['schema']) is int and index['schema'] == 1
            and type(index['environment']) is int and index['environment'] == env
            and index['identity'] == raw['identity'] == source['identity'] == case['identity']
            and index['model_sha256'] == case['model_sha256'] == source['model_sha256']
            and index['sql_sha256'] == source['sql_sha256'], '全量清单与当前模型、算例、环境或 SQL 不符。')
    require(all(raw[k] == source[k] == case[k] for k in ('step_minutes', 'period', 'site_id'))
            and report['calibration'] and report['original']['sha256']
            and report['calibration'] == profile['calibration']
            and report['original'] == profile['original'], '全量输出与冻结条件或原有记录不符。')
    # For a separately executed run reference_sql belongs to the calibration, not this run.
    if raw.get('retained_trial'):
        require(profile['reference_sql'] == source['sql_sha256']
                and raw['retained_trial']['calibration'] == report['calibration'], '留用试跑来源不符。')
    version, = db.execute('SELECT EnergyPlusVersion FROM Simulations')
    require(version[0].split(', YMD=')[0] == report['version'] == profile['version'], '引擎版本不符。')

    # Use the exact, unnormalised dictionary, before equal-series folding.
    columns, step, total = [], [], 0
    for code, meter, freq, name, key, unit, stat, kind, schedule in db.execute("""
            SELECT ReportDataDictionaryIndex,IsMeter,ReportingFrequency,Name,
                   KeyValue,Units,Type,TimestepType,ScheduleName
            FROM ReportDataDictionary ORDER BY ReportDataDictionaryIndex LIMIT ?""", (tl.MAX_DICTIONARY+1,)):
        require(type(code) is int and code > 0 and meter == 0 and not schedule
                and freq in (_STEP, 'Monthly', 'Run Period') and stat in ('Avg', 'Sum')
                and name and len(columns) < tl.MAX_DICTIONARY, '原库字典超出全量核对范围。')
        columns.append((freq, name, key or '', unit, stat, kind))
        total += sizes[freq]
        if freq == _STEP:
            step.append(dict(sql_id=code, frequency=freq, name=name, key=key or '', unit=unit,
                             statistic=stat, timestep=kind))
    require(step and step == index['series'] and all(type(s['sql_id']) is int for s in index['series'])
            and digest(sorted(columns)) == report['layout'] == profile['layout'],
            '全量字典编号、对象、指标、单位或频率不符。')
    n = sizes[_STEP]
    original = report['original']
    require(original['readings'] == total - n*len(step) + n*len(original['step']),
            '原有逐步与汇总记录数量不符。')
    proof = dict(points=n, series=len(step), readings=n*len(step), total_rows=total)
    estimate = dict(points_per_series=n, total_series=len(step), total_readings=n*len(step),
                    all_rows=total, step_minutes=case['step_minutes'])
    for saved, expected in ((report, proof), (profile['estimate'], estimate)):
        require(all(type(saved[k]) is int and saved[k] == v for k, v in expected.items()),
                '逐步或汇总覆盖与冻结清单不符。')
    return dict(method='verified_index', index_sha256=report['index_sha256'],
                sql_sha256=source['sql_sha256'], environment=env, **proof)


def evidence(root, db, env, case, raw, source, model, sizes):
    """Caller has already checked the registered result, SQL bytes, model and frozen job."""
    try:
        report = raw['variable_outputs']
        require(case['variable_profile']['model'] == digest(model), '全量模型与冻结请求不符。')
        index, watch = _index(root, raw, report, source)
        return _verify(db, env, case, raw, source, sizes, index), watch
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        # Never turn a missing side file into missing measurements or automatically
        # fall back to a many-million-row scan. SQL read/timeout errors still propagate.
        why = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError) else ''
        issue = why if why.endswith('。') else '缺少可核实的全量凭据。'
        return dict(method='pending', reason=issue + '仅列字典，覆盖待核实。请恢复原凭据后重试。'), None


def check_watch(watch):
    if watch:
        path, before = watch
        require(tl.stamp(path) == before, '读取期间全量清单变化，请重试。')


def metric_rows(db, raw, proof, days, lookup, metrics, summary_size):
    """Seek only quantities with extra G58 range checks. Unlocated slots stay unconfirmed."""
    ids = [i for i in metrics if len(lookup[i]) == proof['points']]
    env = proof['environment']
    for start in range(0, len(ids), 64):
        offsets = tl._step_offsets(db, raw, ids[start:start+64], proof['sql_sha256'])
        if not offsets:
            continue
        for day in range(1, days + 1):
            hits = tl._seek_steps(db, offsets, env, day, day, proof['points']//days)
            if hits is None:
                continue
            for r in hits:
                yield r[0], r[1], r[-1]
    # This is only a hint: month boundaries can put some summaries in the middle.
    # Restrict to a primary-key suffix. The caller checks each ID and actual TimeIndex.
    summary_ids = metrics.keys() - set(ids)
    if summary_ids and any(r[1] == 'ReportDataIndex' and r[2].upper() == 'INTEGER' and r[5] == 1
                           for r in db.execute('PRAGMA table_info(ReportData)')):
        for code, tid, value in db.execute("""SELECT ReportDataDictionaryIndex,TimeIndex,Value
                FROM ReportData ORDER BY ReportDataIndex DESC LIMIT ?""", (summary_size,)):
            if code in summary_ids:
                yield code, tid, value
