"""Read-only preview of additional zone-step outputs for a frozen short case.

Only count a saved series after verifying its statistical type, unit and full
time axis. Never change a plan or predict cost from an unrelated building.
"""
from collections import defaultdict
import datetime as dt
import re

from execution_results import HEAT, COOL
from output_resolution import days
from result_timeline import dictionary, require, saved_objects, source
from spectral_response import frozen_model, registered_input
from wall_observations import METRICS, exterior_zones


def _unique(labels):
    lookup = {s.casefold(): s for s in labels}
    require(len(lookup) == len(labels), '模型中有重名对象，请先核实对象身份。')
    return lookup


def _targets(db, model, mode):
    """Cross-check geometry before grouping room outputs or counting surfaces."""
    objects = saved_objects(db)
    require(not objects['partial'], '表面或房间目录不完整，无法核对整栋的记录范围。')
    zones = _unique(model.get('Zone', {}))
    require(zones and set(zones) == set(_unique(objects['zones'])), '房间清单与原模型不一致。')
    surfaces = {}
    for kind in ('wall', 'roof'):
        for name, zone in exterior_zones(model, kind).items():
            key = name.casefold()
            require(key not in surfaces and zone.casefold() in zones, '室外表面或相邻房间不唯一。')
            surfaces[key] = (kind, zone.casefold())
    mapped = {}
    for s in objects['surfaces']:
        kind = s['kind'].casefold()
        if s['outdoors'] and kind in ('wall', 'roof'):
            key = s['name'].casefold()
            require(key not in mapped and s['zone'], '原结果中的表面或相邻房间不明确。')
            mapped[key] = (kind, s['zone'].casefold())
    require(mapped and mapped == surfaces, '室外墙面、屋面或房间与原模型不一致，无法预览。')
    systems = _unique(model.get('ZoneHVAC:IdealLoadsAirSystem', {})) if mode == 'controlled' else {}
    return surfaces, zones, systems


def _coverage(db, env, period, step, count):
    """Check the common clock once. Reject duplicate intervals and gaps."""
    origin = dt.date(2025, *period[:2])
    times = db.execute('''SELECT SimulationDays,Month,Day,Hour,Minute,Interval
        FROM Time WHERE EnvironmentPeriodIndex=? AND COALESCE(WarmupFlag,0)=0 AND IntervalType=-1
        ORDER BY SimulationDays,Hour,Minute LIMIT ?''', (env, count+1))
    n = 0
    for n, row in enumerate(times, 1):
        day, pos = divmod(n-1, 1440//step)
        date = origin + dt.timedelta(days=day)
        hour, minute = divmod((pos+1)*step, 60)
        require(tuple(row) == (day+1, date.month, date.day, hour, minute, step),
                '原结果的逐步日期或区间不连续，无法确认已有读数。')
    require(n == count, '原结果的逐步时段覆盖不完整。')
    # No data copied to the client. The unique TimeIndex count uses the verified clock.
    return {i for i, total, distinct, valid in db.execute('''
        SELECT r.ReportDataDictionaryIndex,COUNT(*),COUNT(DISTINCT r.TimeIndex),
            SUM(CASE WHEN typeof(r.Value) IN ('integer','real') AND abs(r.Value)<=1e300 THEN 1 ELSE 0 END)
        FROM ReportData r JOIN Time t USING(TimeIndex)
        WHERE t.IntervalType=-1 AND t.EnvironmentPeriodIndex=? AND COALESCE(t.WarmupFlag,0)=0
        GROUP BY r.ReportDataDictionaryIndex''', (env,)) if total == distinct == valid == count}


def _scope(db, env, model, case):
    period, step = case['period'], case['step_minutes']
    duration = days(period)
    require(0 < duration <= 31, '逐步补测仅预览原时段不超过 31 天的算例。不能把全年计算截成短例视作同一结果。')
    require(type(step) is int and step > 0 and 60 % step == 0, '原求解步长无法核实。')
    points = duration * (1440//step)
    surfaces, zones, systems = _targets(db, model, case['mode'])
    groups = {
        field: (surfaces if field != 'air' else zones, name, unit, 'Avg')
        for field, (name, unit) in METRICS.items()
    }
    if systems:
        groups.update(heating=(systems, HEAT, 'J', 'Sum'), cooling=(systems, COOL, 'J', 'Sum'))
    possible = {(key, name.casefold()) for keys, name, _, _ in groups.values() for key in keys}
    rows = defaultdict(list)
    for row in dictionary(db):
        if row['IsMeter'] or row['ReportingFrequency'] != 'Zone Timestep' or not row['KeyValue']:
            continue
        target = (row['KeyValue'].casefold(), row['Name'].casefold())
        if target in possible:
            rows[target].append(row)
    requested = set()
    for item in model.get('Output:Variable', {}).values():
        if item.get('reporting_frequency', 'Hourly').casefold() == 'timestep':
            requested.add((item.get('key_value', '*').casefold(), item['variable_name'].casefold()))
    covered = _coverage(db, env, period, step, points) if rows else set()
    totals, lookup = {}, {}
    for field, (keys, name, unit, kind) in groups.items():
        matched = 0
        for key in keys:
            target = (key, name.casefold())
            found = rows.get(target, [])
            if not found:
                require(target not in requested and ('*', target[1]) not in requested,
                        '原模型已经请求了该指标，但缺少对应逐步数据。请先核对原结果。')
                continue
            entry = found[0]
            code = entry['ReportDataDictionaryIndex']
            require(len(found) == 1 and entry['Units'] == unit and entry['Type'] == kind and code in covered,
                    '存在同名、单位或统计方式不符、区间缺失的逐步记录，请先核对原结果。')
            lookup[key, field] = code
            matched += 1
        totals[field] = dict(target=len(keys), saved=matched)
    details = {key.upper(): dict(zone=zone.upper(), kind=kind, fields={
        field: lookup.get((zone if field == 'air' else key, field)) for field in METRICS
    }) for key, (kind, zone) in surfaces.items()}
    return dict(points=points, surfaces=details, totals=totals, roofs=sum(1 for v in surfaces.values() if v[0]=='roof'),
                walls=sum(1 for v in surfaces.values() if v[0]=='wall'), systems=len(systems), zones=len(zones))


def preview(root, batch, index, sha):
    require(re.fullmatch(r'batch_[a-f0-9]{32}', batch) and re.fullmatch(r'[0-9]{1,9}', index)
            and re.fullmatch(r'[a-f0-9]{64}', sha), '补测预览的来源无效。')
    ref = dict(batch=batch, index=int(index), sha256=sha)
    try:
        folder, case, _, plan, _, _, token = registered_input(root, ref)
        model = frozen_model(folder, case)
        with source(root, batch, int(index)) as (db, raw, env, out):
            require(out['view_token'] == token and out['summary_sha256'] == sha, '原结果已变化，请从原批次重新打开。')
            require(out['registered_status'] in ('passed', 'reused') and not out['review_info'],
                    '预览仅适用于自动核验通过的结果。请先核对用途。')
            require(case['mode'] in ('controlled', 'natural') and plan['output_contract'] != 'daily_sensible_reference_v1',
                    '该计算模式不支持逐步补测预览。')
            data = _scope(db, env, model, case)
            return dict(data, batch=batch, index=int(index), summary_sha256=sha, view_token=token,
                        period=case['period'], step_minutes=case['step_minutes'], city=raw['city'],
                        record_name=plan['record_name'], revision=plan['revision'], mode=case['mode'])
    except (OSError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError('原方案、冻结模型或结果资料不完整。请先在原批次核对文件。') from exc

