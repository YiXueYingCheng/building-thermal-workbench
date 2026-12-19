"""Experimental, isolated, short-case RDD/MDD planning and streaming audit.

These functions are not execution contracts. The caller must verify the source
run and pin its dictionary bytes alongside the model, case and engine version.
No automatic acceptance, no dispatch, no SQL writes. Meter reads are diagnostic.
"""
from array import array
from collections import defaultdict
from hashlib import sha256
import math
import re
from itertools import accumulate

from output_tiers import _clock, _requests, append_requests, digest, grid, require, MAX_DICTIONARY
from variable_outputs import check_window

VARIABLE = 'Output:Variable'
METER = 'Output:Meter'
CUMULATIVE = 'Output:Meter:Cumulative'


def _parse(data, pinned, version, meters):
    require(isinstance(data, bytes) and 0 < len(data) <= 8*1024**2 and
            sha256(data).hexdigest() == pinned, '字典缺失、过大或与原登记不符。')
    lines = data.decode('utf-8-sig').splitlines()
    require(version and lines[0].startswith('! Program Version,' + version + ','), '字典引擎版本不匹配。')
    result = {}
    for line in lines[1:]:
        text, _, suffix = line.partition('!-')
        if not text.strip() or text.lstrip().startswith('!'):
            continue
        fields = [s.strip() for s in text.strip().removesuffix(';').split(',')]
        require(text.strip().endswith(';') and fields[-1].casefold() == 'hourly'
                and ((meters and len(fields) == 3 and fields[0] in (METER, CUMULATIVE)) or
                     (not meters and len(fields) == 4 and fields[:2] == [VARIABLE, '*'])),
                '仅支持原引擎的 IDF 格式逐时 RDD/MDD 字典。')
        name = fields[-2]
        match = re.fullmatch(r'(?:(Zone|HVAC) (Sum|Average) )?\[(.*)\]', suffix.strip())
        require(name and match and bool(match[1]) != meters, '字典条目缺少变量名、统计方式或单位。')
        tag = fields[0], name.casefold()
        row = dict(kind=fields[0], name=name, unit=match[3],
                   statistic='Avg' if match[2] == 'Average' else 'Sum')
        require(tag not in result or result[tag] == row, '同名字典给出冲突定义。')
        result[tag] = row
    require(result and len(result) <= MAX_DICTIONARY, '没有可用字典或条目过多。')
    return list(result.values())


def preview(model, case, *, rdd, evidence, mdd=None):
    """Pass trusted evidence and raw bytes, never a user-provided file path."""
    _, step, count = grid(case, model)
    check_window(count, step, case['period'])
    if mdd is not None:
        require(count*step <= 3*1440 and count <= 2160, '表计实验仍限三日以内、2160 个正式步。')
    require(0 < len(model.get('Zone', {})) <= 8
            and len(model.get('BuildingSurface:Detailed', {})) <= 60
            and len(model.get('FenestrationSurface:Detailed', {})) <= 60,
            '实验限 8 个热区以内，建筑面和窗面各至多 60 面。')
    require(re.fullmatch('[a-f0-9]{64}', case.get('identity', ''))
            and evidence.get('identity') == case['identity']
            and evidence.get('model_digest') == digest(model)
            and evidence.get('engine_version'), '字典未绑定到当前模型、算例或引擎。')
    version = evidence['engine_version']
    requests = _parse(rdd, evidence.get('rdd_sha256'), version, False)
    if mdd is not None:
        requests.extend(_parse(mdd, evidence.get('mdd_sha256'), version, True))
    existing = _requests(model)
    extra = []
    for row in requests:
        if row['kind'] == VARIABLE:
            present = existing[row['name'].casefold()]
            require(not any(scheduled for _, scheduled in present), '有作息限制的原请求需先单独核对。')
            if not any(key == '*' for key, _ in present):
                extra.append(('*', row['name']))
    result, added = append_requests(model, extra)
    for i, req in enumerate(requests, 1):
        kind, name = req['kind'], req['name']
        if kind == VARIABLE:
            continue
        section = result.setdefault(kind, {})
        if any(v['key_name'].casefold() == name.casefold()
               and v.get('reporting_frequency','Hourly').casefold() == 'timestep'
               for v in section.values()):
            continue
        code = f'WB_Meter_{i}'
        while code in section:
            code += '_'
        section[code] = dict(key_name=name, reporting_frequency='Timestep')
        added.append(dict(id=code, kind=kind, **section[code]))
    return dict(tier='full' if mdd is not None else 'variables', experimental=True,
                model=result, added=added, requests=requests, engine_version=version,
                estimate=dict(added_requests=len(added), points_per_series=count,
                              added_series=None, added_readings=None, sql_bytes=None,
                              elapsed_seconds=None, peak_gib=None),
                note='字典只给出名称，实际对象数和连续覆盖须在运行后逐一核对。表计不作正式累计量。')


def audit(db, env, case, previewed):
    """Check each saved time slot once, keeping the separate meter limit."""
    count = _clock(db, env, case)
    check_window(count, case['step_minutes'], case['period'])
    meters = previewed.get('tier')=='full' or any(r['kind']!=VARIABLE for r in previewed.get('requests',[]))
    require(previewed.get('experimental') and (not meters or (count <= 2160 and count*case['step_minutes'] <= 4320))
            and previewed['estimate']['points_per_series'] == count, '不适用本实验的时间范围。')
    version = db.execute('SELECT EnergyPlusVersion FROM Simulations').fetchone()[0]
    require(version.split(', YMD=')[0] == previewed['engine_version'], '本次 SQL 与字典版本不一致。')
    slots = {r[0]: i for i, r in enumerate(db.execute("""
        SELECT TimeIndex FROM Time WHERE EnvironmentPeriodIndex=? AND IntervalType=-1
        AND COALESCE(WarmupFlag,0)=0 ORDER BY SimulationDays,Hour,Minute""", (env,)))}
    expected = {(r['kind'], r['name'].casefold()): r for r in previewed['requests']}
    names, objects, seen, counters, meters = set(), defaultdict(list), {}, {}, {}
    for code, is_meter, key, name, units, stat, schedule in db.execute("""
            SELECT ReportDataDictionaryIndex, IsMeter, KeyValue, Name, Units, Type, ScheduleName
            FROM ReportDataDictionary WHERE ReportingFrequency='Zone Timestep'"""):
        kind = VARIABLE
        if is_meter:
            label = (key or '').strip()
            require(label in ('', 'Cumulative'), '表计类型不明确。')
            kind = CUMULATIVE if label else METER
        tag = kind, name.casefold()
        if tag not in expected:
            continue
        spec = expected[tag]
        require(spec['unit'] == units and spec['statistic'] == stat and not schedule,
                name + ' 的单位、统计方式或作息不符。')
        require(code not in seen and len(seen) < MAX_DICTIONARY, '编号重复或超过单次字典核对范围。')
        names.add(tag)
        objects[kind, name, (key or '').casefold()].append(code)
        seen[code] = bytearray(count)
        counters[code] = 0
        if is_meter:
            require(len(meters) < 512, '表计数量超过当前实验范围。')
            meters[code] = array('d', [0.0])*count
    warmup = {row[0] for row in db.execute('SELECT TimeIndex FROM Time WHERE WarmupFlag=1')}
    for code, tid, value in db.execute('SELECT ReportDataDictionaryIndex, TimeIndex, Value FROM ReportData'):
        if code not in seen or tid in warmup:
            continue
        pos = slots.get(tid)
        if (pos is None or seen[code][pos] or type(value) not in (int, float)
                or not math.isfinite(value) or abs(value) > 1e300):
            raise ValueError(f'逐步数据时间重复或值无效，SQL 编号 {code}。')
        seen[code][pos] = 1
        counters[code] += 1
        if code in meters:
            meters[code][pos] = value
    duplicates, by_meter = [], defaultdict(dict)
    for (kind, name, key), codes in objects.items():
        if len(codes) != 1:
            duplicates.append(dict(kind=kind, name=name, key=key, sql_ids=codes))
        elif kind != VARIABLE:
            by_meter[name][kind] = codes[0]
    incomplete = [code for code, n in counters.items() if n != count]
    missing = [expected[tag] for tag in sorted(expected.keys()-names)]
    alerts = []
    for name, pair in by_meter.items():
        if METER not in pair or CUMULATIVE not in pair or set(pair.values()).intersection(incomplete):
            alerts.append(dict(name=name, issue='缺少同名完整普通或累计表计'))
            continue
        regular, cumulative = meters[pair[METER]], meters[pair[CUMULATIVE]]
        alerts.append(dict(name=name, repeats_step=regular == cumulative,
                           running_sum_matches=all(math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-6)
                                                   for a,b in zip(accumulate(regular), cumulative)),
                           sum_steps=sum(regular), last_reported=cumulative[-1],
                           all_zero=not any(regular)))
    return dict(experimental=True, automatic_acceptance=False, matched_names=len(names),
                series=len(seen), readings=sum(counters.values()), missing=missing,
                incomplete_ids=incomplete, duplicates=duplicates, meters=alerts,
                note='仅核对实际写出的逐步序列。同名项不合并。表计须另核期间总量，排放因子缺失时零值不能证明零排放。')
