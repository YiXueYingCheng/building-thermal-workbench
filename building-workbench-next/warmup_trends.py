"""Screen complete consecutive weather warmup days without changing engine decisions."""
import json
import math
from pathlib import Path
from statistics import fmean, median

import output_storage
from foundation import digest, read_json, owned, sha
from warmup_coverage import history, coverage

WINDOW = 20
MIN_DAYS = 10
MEASURES = {'Min Temp': (0, '最低温'), 'Max Temp': (1, '最高温'),
            'Max Heat Load': (2, '峰值供暖负荷'), 'Max Cool Load': (3, '峰值制冷负荷')}


def difference(previous, current, load=False):
    if not load:
        return current - previous
    if current <= 1.e-4:
        return 0.
    base = max(100., current)
    return (base - max(100., previous)) / base


def classify(values, tolerance, load=False):
    changes = [difference(a, b, load) for a, b in zip(values, values[1:])]
    magnitudes = list(map(abs, changes))
    two_days = [abs(difference(a, b, load)) for a, b in zip(values, values[2:])]
    kind = 'unclear'
    if len(values) >= MIN_DAYS and magnitudes[-1] > tolerance:
        alternating = all(a*b < 0 for a, b in zip(changes, changes[1:]))
        typical = median(magnitudes)
        # Compare amplitudes in physical units; the load ratio uses a
        # different denominator on alternate days even for an exact cycle.
        amplitudes = [abs(b-a) for a,b in zip(values,values[1:])]
        if (alternating and min(magnitudes) > tolerance and
                max(amplitudes) - min(amplitudes) <= .1 * median(amplitudes) and
                max(two_days) <= .1 * min(tolerance, typical)):
            kind = 'period_two'
        else:
            # Require a sustained reduction across three equal-sized segments.
            third = len(changes) // 3
            early = median(magnitudes[:third])
            middle = median(magnitudes[third:-third])
            late = median(magnitudes[-third:])
            consistent = alternating or all(x > 0 for x in changes) or all(x < 0 for x in changes)
            if consistent and late < middle < early and late <= .8 * early and magnitudes[-1] < magnitudes[0]:
                kind = 'shrinking'
    return dict(kind=kind, previous=values[-2], latest=values[-1], delta=magnitudes[-1],
                max_two_day_delta=max(two_days) if two_days else None,
                direction=('持续上升' if all(v>0 for v in changes) else '持续下降'
                           if all(v<0 for v in changes) else None) if len(values)>=MIN_DAYS else None,
                values=values, low=min(values), high=max(values),
                means=[fmean(values[:10]), fmean(values[10:])] if len(values)==20 else None)


def tail(path):
    days, ended, _, reason = history(path, WINDOW)
    return days, ended and not reason


def screen(folder, checks=None, *, retained=None, finished=False):
    """With checks, only diagnose the exact failed metric reported by the engine."""
    result = dict(rows=[], note='', live=checks is None)
    missing = '缺少可核对的逐预热日室温记录，无法判断趋势。可用本版按原条件为该地点重新生成输入、计算。'
    try:
        case = retained or read_json(owned(folder/'launch.json', folder))['case']
        settings = case.get('warmup_observer')
        if not settings:
            return dict(result, note=missing)
        days, ended, count, reason = history(owned(folder/'warmup.jsonl', folder), WINDOW)
        status = coverage(folder, settings, checks, ended, count, reason, finished,
                          observed_env=days[-1]['env'] if days else None)
        result.update(coverage=status, ended=ended)
        blocked = status['state']=='incomplete'
        if blocked:
            detail = status['reason']
            if (not reason and days and len(days)==count and days[0]['day']==1
                    and status['engine_days'] and status['engine_days']>count):
                missing_days = str(count+1) if count+1==status['engine_days'] else f'{count+1}–{status["engine_days"]}'
                detail = f'附件缺少第 {missing_days} 天的记录。'
            result['note'] = detail+' 无法据此判断预热末两天的趋势。'
        if not days or status.get('unbound') or (blocked and checks is not None):
            return result if blocked else dict(result, note='尚无完整预热日记录。')
        first, last = days[0], days[-1]
        step = 60 / last['steps']
        tolerance = float(settings['tolerance'])
        if not (step == case['step_minutes'] and math.isfinite(tolerance) and tolerance > 0):
            status['state'] = 'incomplete'
            return dict(result, note='记录的步长或温度限值与算例不符，无法判断趋势。')
        has_loads = settings.get('schema') in (2, 3)
        load_tolerance = float(settings['load_tolerance']) if has_loads else None
        if has_loads and not (math.isfinite(load_tolerance) and load_tolerance>0):
            raise ValueError('无效的负荷限值')
        result.update(first=first['day'], last=last['day'], step=step, ended=ended, loads=has_loads, daily_means=settings.get('schema') == 3,
                      minimum_days=settings.get('minimum_days', 1), maximum_days=settings.get('maximum_days'))
        if checks is None:
            result['series'] = []
        candidates = checks if checks is not None else (
            dict(zone=z, measure=m) for z in last['rooms'] for m, (i, _) in MEASURES.items()
            if i<2 or has_loads)
        unavailable = 0
        legacy_loads = set()
        for check in candidates:
            measure = check['measure']
            if measure not in MEASURES:
                continue
            zone = check['zone'].upper()
            column, label = MEASURES[measure]
            load = column >= 2
            if load and not has_loads:
                legacy_loads.add(zone)
                if (ended and check.get('environment_kind')=='RunPeriod'
                        and check.get('environment', '').upper()==settings['environment'].upper()
                        and check['days']==last['day']):
                    context = result.setdefault('temperature_context', {})
                    values = [day['rooms'].get(zone, [None])[0] for day in days]
                    if all(type(v) in (float,int) and math.isfinite(v) for v in values):
                        context[zone] = values
                continue
            limit = load_tolerance if load else tolerance
            values = []
            for day in days:
                room = day['rooms'].get(zone, [])
                v = room[column] if len(room)>column and (not load or day.get('schema') in (2, 3)) else None
                if type(v) not in (float,int) or not math.isfinite(v) or (load and v<0):
                    break
                values.append(v)
            if len(values)!=len(days):
                unavailable += 1
                continue
            if len(days)<2 or blocked:
                if checks is None:
                    result['series'].append(dict(zone=check['zone'], label=label, values=values,
                                                 delta=None, tolerance=limit, unit='W' if load else '°C'))
                continue
            stats = classify(values, limit, load)
            if checks is None:
                result['series'].append(dict(zone=check['zone'], label=label, values=values,
                                             delta=stats['delta'], tolerance=limit, unit='W' if load else '°C'))
                if stats['delta'] <= limit:
                    continue
            elif not (check.get('environment_kind') == 'RunPeriod' and
                    check.get('environment', '').upper() == settings['environment'].upper() and
                    ended and check['days'] == last['day'] and math.isclose(check['tolerance'], limit, rel_tol=1e-5) and
                    math.isclose(check['value'], stats['delta'], rel_tol=1e-5, abs_tol=1e-6)):
                unavailable += 1
                continue
            result['rows'].append(dict(stats, zone=check['zone'], label=label, tolerance=limit,
                                       unit='W' if load else '°C', verified=checks is not None))
        result['rows'].sort(key=lambda r: (('period_two','shrinking','unclear').index(r['kind']), -r['delta']))
        if blocked:
            return result
        if len(days)<2:
            result['note'] = '目前不足两个完整预热日，尚不能计算相邻日温差。'
        elif legacy_loads or unavailable:
            notes = []
            if legacy_loads:
                notes.append('本次只记录了逐日室温，未保存逐日负荷峰值。原日志可查看末两天的负荷比较值。')
            if unavailable:
                notes.append(f'{unavailable} 项缺少完整记录或与原日志不符，趋势待定。')
            result['note'] = ' '.join(notes)
        elif not result['rows']:
            result['note'] = (('最近两天已记录的四项比较值均在限值内。' if has_loads else
                               '最近两天的室温比较值均在限值内。本次只记录了逐日室温。') if checks is None else
                              '请查看引擎原日志中的检查项。')
        return result
    except FileNotFoundError:
        return dict(result, note=missing if checks is not None else '尚无完整预热日记录。')
    except (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError):
        note = '逐预热日记录无法完整读取，趋势待定。'
        return dict(rows=[], live=checks is None, note=note)


def retained_case(root, batch, job, raw, index, folder):
    """Retained calibration trials have no launch.json. Only use the bound plan."""
    if not raw.get('retained_trial'):
        return None
    from variable_samples import _path
    plan = json.loads(batch['plan'])
    frozen = owned(root/'data/execution/reviews'/batch['review']/'plan.json',root)
    case = plan['cases'][index]
    if (sha(frozen)!=batch['checksum'] or read_json(frozen)!=plan or plan['id']!=batch['review']
            or case['index']!=index or case['identity']!=job['identity'] or raw['identity']!=job['identity']
            or raw['attempt']!=job['attempt'] or sha(output_storage.checked_path(job['result'],root))!=job['result_sha256']):
        raise ValueError('留存试跑的预热资料与本次冻结记录不符。')
    ref = raw['retained_trial']
    saved = read_json(_path(root,ref['source']))
    trial = saved['payload']['trial']
    if (digest(saved['payload'])!=saved['checksum'] or saved['checksum']!=ref['calibration']
            or saved['payload']['binding']['source']!=ref['source']
            or 'attempt_'+trial['key']!=job['attempt']):
        raise ValueError('留存试跑与原校准记录不符。')
    for name in ('warmup.jsonl','wb_warmup.py','engine.log'):
        path = owned(folder/name,folder)
        if (sha(path) if path.is_file() else None)!=trial['files'].get(name):
            raise ValueError('留存试跑的预热文件与登记不符。')
    return case


def case_view(root, batch, index):
    from warmup_review import source
    from execution_failure_view import describe
    from warmup_scope import summary
    record, job = source(root, batch, index)
    status, attempt = job['status'], job.get('attempt')
    if not attempt or status not in ('running', 'passed', 'review', 'failed'):
        return dict(rows=[], note='本次计算已结束，可在结果明细查看核验状态。')
    try:
        folder = output_storage.attempt_folder(root, attempt)
    except (OSError, ValueError) as error:
        return dict(rows=[], note='预热记录暂时无法读取。'+str(error), attempt=attempt, live=status=='running')
    failure = job if status == 'failed' else None
    review = {}
    observed = None
    retained = None
    info = None
    if status == 'running':
        observed = screen(folder)
        if observed.get('ended'):
            info = describe(job, root, during_run=True)
    if status in ('passed','review') and job.get('result'):
        # The registered candidate and the later accepted result both retain
        # the original diagnostic. Resolve the review against this exact job.
        try:
            raw = read_json(output_storage.checked_path(job['result'], root))
            if raw.get('retained_trial'):
                try:
                    retained = retained_case(root, record, job, raw, index, folder)
                except (OSError, ValueError, KeyError, TypeError, IndexError):
                    return dict(rows=[], live=False, attempt=attempt, job_status=status,
                                note='留存试跑的预热附件或校准记录无法核对，请检查本次试跑的原始文件。')
            if raw.get('warmup_diagnostic'):
                from result_review import latest
                review = latest(root, batch, index) or {}
                original = review.get('original_failure') or {}
                if original.get('attempt') == attempt and original.get('identity') == job['identity']:
                    failure = original
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            review = {}
    if failure or info:
        info = info or describe(failure, root) or {}
        trend = info.get('warmup_trend') or dict(rows=[], note='请查看本次引擎错误记录。')
        trend['engineChecks'] = info.get('engine_checks', [])
        if info.get('failed_checks'):
            windows = summary(root, folder, info, attempt)
            trend['scope_windows'] = windows
            # Use a recorded tolerance only with the windows the user reviewed.
            if (review.get('report') or {}).get('warmup_windows') == windows:
                decision = review.get('user_decision') or {}
                trend['scope_limits'] = (decision.get('warmup_basis') or {}).get('limits') or {}
                trend['scope_report_hash'] = review.get('report_sha256')
            if status != 'failed':
                observed = observed or screen(folder)
                if observed.get('series'):
                    trend['series'] = observed['series']
    else:
        trend = observed or screen(folder, retained=retained, finished=status!='running')
    trend.update(live=status=='running', attempt=attempt, job_status=status)
    return trend


def registered_replay(root, attempt, original_folder, checks, log_sha256):
    """A replay is separate evidence. Bind it to this attempt and its frozen input."""
    if not checks or not log_sha256:
        return None
    try:
        folder=owned(Path(root)/'verification/warmup-replays'/attempt,root)
        if not (folder/'receipt.json').is_file():
            return None
        proof=read_json(owned(folder/'receipt.json',folder))
        original=read_json(owned(original_folder/'launch.json',original_folder))['case']
        if (proof['attempt']!=attempt or proof['original_log_sha256']!=log_sha256
                or proof['identity']!=original['identity'] or proof['original_model_sha256']!=original['model_sha256']):
            return None
        for filename in ('launch.json','warmup.jsonl'):
            if sha(owned(folder/filename,folder))!=proof['files'][filename]:
                return None
        result=screen(folder,checks)
        if len(result['rows'])==len(checks) and all(r['verified'] for r in result['rows']):
            result['replay']=True
            return result
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None
