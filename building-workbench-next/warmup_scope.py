"""Evidence for a person's scoped decision on a completed annual warmup case."""
import math
from pathlib import Path
from statistics import fmean

from foundation import read_json, sha
from history_locations import input_path
from warmup_trends import tail

CONTRACT = 'annual_warmup_scope_v1'
SCOPE = '本地点、本次冻结输入的整栋全年显热供暖、制冷与合计需求'
METRICS = (
    ('日平均室温', '°C', 4), ('日供暖量', 'kWh', 5), ('日制冷量', 'kWh', 6),
)
LEGACY = (
    ('日最低室温', '°C', 0), ('日最高室温', '°C', 1),
    ('日供暖峰值', 'W', 2), ('日制冷峰值', 'W', 3),
)


def windows(values):
    # Three equal six-day windows let the user see drift as well as growth.
    parts = [values[start:start+6] for start in (0, 6, 12)]
    means = [fmean(part) for part in parts]
    spans = [max(part)-min(part) for part in parts]
    growth = max(0., *(later-earlier for i, earlier in enumerate(spans) for later in spans[i+1:]))
    return dict(values=values, means=means, spans=spans, drift=max(means)-min(means), growth=growth)


def summary(root, folder, info, attempt):
    trend = info.get('warmup_trend') or {}
    replay = trend.get('diagnostic_replay')
    if replay and not (trend.get('loads') and trend.get('rows') and trend.get('daily_means')):
        folder = Path(root)/'verification/warmup-replays'/attempt
        trend = replay
    out = dict(rows=[], complete=False, source='预热回放' if trend is replay else '原计算',
               note='缺少连续 18 个完整预热日或记录未与本次日志核对。')
    checks = {(r['zone'].upper(), r['measure']) for r in info['failed_checks']}
    zones = {r['zone'].upper() for r in info['zones']}
    matched = {(r['zone'].upper(), r['label']) for r in trend.get('rows', []) if r.get('verified')}
    from warmup_trends import MEASURES
    aligned = (checks and zones == {z for z, _ in checks}
               and all((z, MEASURES[m][1]) in matched for z, m in checks if m in MEASURES)
               and all(m in MEASURES for _, m in checks) and len(info['zones']) == info['severe_records'])
    if not trend.get('ended') or not zones or trend.get('coverage',{}).get('state')=='incomplete':
        return out
    try:
        days, ended = tail(folder/'warmup.jsonl')
        days = days[-18:]
        if not ended or len(days) != 18 or days[-1]['day'] != trend['last']:
            return out
        out.update(first=days[0]['day'], last=days[-1]['day'])
        out['period_two_zones'] = sorted({r['zone'] for r in trend.get('rows', []) if r.get('verified') and r['kind']=='period_two'})
        daily = trend.get('daily_means', False) and all(r.get('schema') == 3 for r in days)
        metrics = METRICS if daily else LEGACY
        for zone in sorted(zones):
            for name, unit, index in metrics:
                room = [r['rooms'].get(zone, []) for r in days]
                if any(len(v) <= index or type(v[index]) not in (float, int)
                       or not math.isfinite(v[index]) or (unit != '°C' and v[index] < 0) for v in room):
                    continue
                out['rows'].append(dict(zone=zone, label=name, unit=unit, **windows([v[index] for v in room])))
        out['complete'] = bool(daily and aligned and len(out['rows']) == len(zones)*len(METRICS))
        out['note'] = ('每日均温及供暖量、制冷量均已记录。' if out['complete'] else
                       '记录仅含每日极值或峰值，无法还原全天均温与冷热量。' if not daily else
                       '部分房间的数据不完整，或末两天与引擎日志未对齐。')
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        out.update(rows=[], complete=False, note='预热记录无法完整读取。')
    return out


def historical_windows(root, job):
    from execution_failure_view import describe
    from output_storage import attempt_folder
    failure = job.get('original_failure')
    if not failure:
        return None
    try:
        info = describe(failure, root)
        if info and info['kind'] == 'warmup_convergence':
            return summary(root, attempt_folder(root, failure['attempt']), info, failure['attempt'])
    except (OSError, ValueError, KeyError):
        pass
    return None


def inspect(root, batch, failed_job, info):
    from execution_inputs import load_review
    from execution_results import inspect_annual_warmup
    from output_storage import attempt_folder
    from warmup_review import require
    index = failed_job['idx']
    plan = load_review(root, batch['review'], batch['checksum'], historical=True, only_index=index)
    case = plan['cases'][index]
    folder = attempt_folder(root, failed_job['attempt'])
    launch = read_json(folder/'launch.json')
    require(case['identity'] == failed_job['identity'] and launch['batch'] == batch['id'] and
            all(launch['case'].get(k) == case.get(k) for k in ('identity','index','site_id','model_sha256','weather',
                'dependencies','mode','period','step_minutes','warmup_observer','output_contract')),
            '实际运行、冻结版本或地点不一致。')
    run = read_json(folder/'execution.json')
    require(run['pid'] == launch['pid'], '启动和结束记录不属于同一次执行。')
    if case.get('output_contract')=='daily_sensible_reference_v1':
        from daily_annual_review import inspect as inspect_daily
        raw=inspect_daily(root,failed_job,folder,case,run)
    else:
        raw = inspect_annual_warmup(folder, case, run['returncode'], run['elapsed_seconds'])
    raw.update(identity=case['identity'], attempt=failed_job['attempt'], peak_gib=run.get('peak_gib'),
               execution_revision=launch.get('execution_revision'))
    require(all(math.isfinite(value) and value >= 0 for value in raw['loads'].values()) and
            all(math.isfinite(row[key]) and row[key] >= 0 for row in raw['monthly'] for key in raw['loads']),
            '全年或月度输出含无效数值。')
    diagnosis = raw.get('warmup_diagnostic') or {}
    require(diagnosis.get('severe_records') and info and info['kind'] == 'warmup_convergence'
            and raw['artifacts'][str(folder/'run/eplusout.err')] == info['log_sha256'],
            '原始预热错误或日志无法核对。')
    refs = dict(raw['artifacts'])
    for path, checksum in case['dependencies'].items():
        require(sha(input_path(root, path, checksum)) == checksum, '冻结输入依赖发生变化。')
        refs[path] = checksum
    if case.get('warmup_observer'):
        from execution_inputs import observer_checksum
        require(refs[str(folder/'wb_warmup.py')] == observer_checksum(plan['code_hashes']), '实际预热记录程序与冻结版本不符。')
    for path in [folder/'execution.json', folder/'launch.json', folder/'warmup.jsonl']:
        if path.exists():
            refs[str(path)] = sha(path)
    if (info.get('warmup_trend') or {}).get('diagnostic_replay'):
        replay = Path(root)/'verification/warmup-replays'/failed_job['attempt']
        for name in ('receipt.json','launch.json','warmup.jsonl'):
            refs[str(replay/name)] = sha(replay/name)
    serious = {r['message'] for r in diagnosis['severe_records']}
    other = [w for w in raw['pending_warnings'] if w not in serious]
    report = dict(contract=CONTRACT, recommendation='user_decision', title='按研究用途核对预热波动',
                  explanation='本地点冻结输入、引擎结束记录、各系统全年及月度显热需求已核对。',
                  scope=SCOPE, checks=[dict(label='全年覆盖、输出完整、分月与全年闭合', passed=True)],
                  warmup_windows=summary(root, folder, info, failed_job['attempt']), pending_warnings=raw['pending_warnings'],
                  other_warnings=other, warning_excerpt='\n'.join(info['log_excerpt']),
                  next_step='查看分段变化和原警告，再决定本次全年需求是否可用。',
                  limits=['该用途只覆盖整栋全年显热需求。房间峰值、逐时响应和光学切换日历需分别核对。'])
    return raw, report, refs


def decision_basis(report, decision):
    """Limits are chosen for this use, never taken from EP's consecutive-day limits."""
    from warmup_review import require
    require(isinstance(decision, dict) and decision.get('acceptance_mode') != 'bulk_force',
            '预热算例请逐项确认用途。')
    summary = report['warmup_windows']
    limits = {}
    for key in ('temperature', 'energy'):
        supplied = decision.get('limits', {})
        require(isinstance(supplied, dict), '请核对本次用途容差。')
        value = supplied.get(key)
        if value not in (None, ''):
            require(type(value) in (float, int) and math.isfinite(value) and value >= 0, '容差须为有限的非负数。')
            limits[key] = value
    stable = summary['complete'] and not report['other_warnings'] and len(limits) == 2 and all(
        max(row['drift'], row['growth']) <= limits['temperature' if row['unit'] == '°C' else 'energy']
        for row in summary['rows'])
    return dict(route='within_limits' if stable else 'additional_basis', limits=limits)
