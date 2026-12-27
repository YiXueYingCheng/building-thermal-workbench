"""Frozen selection vs. actual output, for one verified result. No use/queue decisions."""
from collections import Counter, defaultdict
from contextlib import closing
import math
from pathlib import Path
import sqlite3

import g58_check as check
import g58_outputs as outputs
import g58_results as results
import daily_load_derivation as daily
import stack_response
import wall_observations
from execution_queue import bound_case
from g58_outputs import _norm
from reference_readiness import frozen_batch
from result_timeline import require


# Request and SQL frequencies are not interchangeable strings.
_FREQ = dict(check._FREQUENCY)
_INTERVAL = {sql: it for sql, it in _FREQ.values()}
_ORDER = ('Zone Timestep', 'Hourly', 'Daily', 'Monthly', 'Run Period')
_REQUEST = dict(zip(_ORDER, ('Timestep', 'Hourly', 'Daily', 'Monthly', 'RunPeriod')))
_ENERGY_FIELDS = {_norm(name): metric for metric, name in results._ENERGY.items()}
_STATES = ('direct', 'derived', 'partial', 'missing', 'na')
_FIELDS = {_norm(name): (field, label, unit)
           for field, label, name, unit in (*outputs._SENSIBLE, *outputs._SUPPLY,
                                           *outputs._COMFORT, *outputs._FACES,
                                           ('drybulb', '室外干球温度', 'Site Outdoor Air Drybulb Temperature', 'C'))}
_LAYER = dict(inside='层内侧节点温度', outside='层外侧节点温度', face='表面朝向状态', state='热阻状态')


def _frozen(root, source):
    """The selected batch owns the requests. _source separately binds the execution owner."""
    path = Path(root).resolve() / 'data/execution/queue.sqlite'
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        batch = db.execute('SELECT * FROM batches WHERE id=?', (source['batch'],)).fetchone()
        require(batch and batch['checksum'] == source['plan_sha256'], '冻结清单已变化，请重新读取。')
        plan, _, _ = frozen_batch(batch, Path(root).resolve())
    case = bound_case(plan, dict(idx=source['index'], identity=source['identity']))
    require(all(case[k] == source[k] for k in ('model_sha256', 'site_id', 'period', 'step_minutes')),
            '所选算例与运行模型、地点或时段不相符。')
    return case


def _owners(model):
    zones = outputs._names(model, 'Zone')
    systems, errors = outputs._systems(model, zones)
    equipment = {_norm(key): zones[z] for z in zones if z not in errors for key in systems[z]}
    spaces = {_norm(k): _norm(v.get('zone_name')) for k, v in model.get('Space', {}).items()}
    surfaces = {}
    for name, face in model.get('BuildingSurface:Detailed', {}).items():
        z, space = _norm(face.get('zone_name')), _norm(face.get('space_name'))
        if space:
            if space not in spaces or z and spaces[space] != z:
                continue
            z = spaces[space]
        if z in zones:
            surfaces[_norm(name)] = zones[z]
    commands = {_norm(v): zones[z] for z, v in outputs._commands(model).items() if z in zones}

    def owner(key, name):
        if name.startswith('zone ideal loads '):
            return equipment.get(key, '')
        if key == 'ems':
            return commands.get(name, '')
        if name.startswith(('surface ', 'condfd surface ')):
            return surfaces.get(key, '')
        return zones.get(key, '') if name.startswith('zone ') else ''
    return owner


def _signature(key, name, frequency):
    return _norm(key), _norm(name), frequency


def _targets(case, model, owner, sizes):
    """Fold overlapping point selections only by physical object, quantity AND frequency."""
    selected = {}
    info = case.get('thermal_recording')
    research = []
    if info is not None:
        research = info['requests']
        require(isinstance(research, list) and info.get('count', len(research)) == len(research),
                '冻结研究项数不一致，请核对原清单。')
    wanted = check._requirements(model, research) if research else {}
    require(len(wanted) == len(research), '研究项必须逐个指定对象。')

    def add(section, key, name, rate, zone, field, label, unit, stat, group='', wall=''):
        sql = _FREQ[_norm(rate)][0]
        sig = _signature(key, name, sql)
        key0, name0, _ = sig
        resolved = owner(key0, name0)
        if section != 'layer' and zone:
            require(_norm(resolved) == _norm(zone), '房间与原模型对象归属不符。' + key)
        row = selected.setdefault(sig, dict(section=section, sections=[], group=group or section,
                                  field=field, zone=resolved or zone, key_value=key, variable_name=name,
                                  label=label, unit=unit, statistic=stat, requested_frequency=rate,
                                  expected=sizes[sql], surfaces=[]))
        require(row['unit'] == unit and row['statistic'] == stat, '同一条记录的单位或统计方式冲突。')
        if section not in row['sections']:
            row['sections'].append(section)
        if wall and wall not in row['surfaces']:
            row['surfaces'].append(wall)
        return row

    roof = defaultdict(list)
    for r in research:
        key, name, rate = r['key_value'], r['variable_name'], r['reporting_frequency']
        sql = _FREQ[_norm(rate)][0]
        stat, units, _ = wanted[_norm(name), _norm(key), sql]
        area = key if r['group'] == 'roof' and r['field'] != 't' else ''
        item = add('research', key, name, rate, r.get('zone', ''), r['field'], r['label'],
                   r.get('unit', units[0]), stat, r['group'], area)
        if area:
            roof[_norm(item['zone']), sql].append(area)
    points = sum(r['expected'] for r in selected.values())
    require(info is None or info.get('points', points) == points, '冻结研究读数与时段、步长不一致。')
    for (key, name, sql), row in selected.items():
        if name == 'zone mean air temperature':
            row['surfaces'] = list(dict.fromkeys(roof[key, sql]))

    fixed = case.get('wall_observations') or {}
    for point in fixed.get('points', []):
        wall, zone = point['wall'], point['zone']
        require(_norm(owner(_norm(wall), 'surface ')) == _norm(zone), '固定测点与房间不相符。')
        for field in point['fields']:
            name, unit = wall_observations.METRICS[field]
            add('fixed', zone if field == 'air' else wall, name, fixed['frequency'], zone,
                field, _FIELDS[_norm(name)][1], unit, 'Avg', wall=wall)
    for point in case.get('stack_response') or []:
        wall = point['wall']
        for field, key, name in stack_response.signals(point):
            add('layer', key, name, 'Timestep', owner(_norm(wall), 'surface '), field,
                _LAYER[field], 'C' if name.startswith(stack_response.NODE) else '', 'Avg', wall=wall)
    adjacent = defaultdict(list)
    for probe in case.get('probe_requirements') or []:
        key, name = probe['key'], probe['name']
        freq = probe['frequency']
        rate = _REQUEST.get(freq, freq)
        wall = key if _norm(name).startswith('surface ') else ''
        observed = add('envelope', key, name, rate, '', probe['field'], _FIELDS.get(_norm(name), ('', name))[1],
                       probe['unit'], probe['statistic'], wall=wall)
        if wall and observed['zone']:
            adjacent[_norm(observed['zone']), _FREQ[_norm(rate)][0]].append(wall)
    # An envelope request has one temperature per zone, even when several
    # observed walls lead to it. Never attach their fluxes to the room key.
    for (key, name, sql), row in selected.items():
        if name == 'zone mean air temperature' and 'envelope' in row['sections']:
            row['surfaces'] = list(dict.fromkeys(row['surfaces'] + adjacent[key, sql]))
    return selected


def _coverage(db, case, dictionary, sizes, *, proof=None, raw=None):
    """One scan, one bit per formal interval. A duplicate cannot fill a gap."""
    if proof is not None and proof['method'] != 'verified_index':
        empty = {d['ReportDataDictionaryIndex']: None for d in dictionary}
        return empty, dict.fromkeys(empty, proof['reason'])
    frequencies = {r['ReportingFrequency'] for r in dictionary}
    valid = {f: _INTERVAL[f] for f in frequencies if f in _INTERVAL}
    clocks, failed, warm = {}, {}, set()
    try:
        clocks, warm = check._clock(db, case, valid.values())
    except ValueError:
        # One malformed clock should not hide unrelated, independently checked ones.
        for freq, interval in valid.items():
            try:
                slots, warm = check._clock(db, case, [interval])
                clocks.update(slots)
            except ValueError as exc:
                failed[freq] = str(exc)

    lookup, counts, issues, mask, metrics = {}, {}, {}, {}, {}
    for d in dictionary:
        code, f = d['ReportDataDictionaryIndex'], d['ReportingFrequency']
        require(type(code) is int and code > 0 and code not in counts, 'SQL 字典编号无效或重复。')
        if f not in valid or f in failed:
            issues[code] = failed.get(f, '此频率没有可核准的固定时标。')
            counts[code] = None
            continue
        slot = clocks[valid[f]]
        require(len(slot) == sizes[f], '依据原始日期和步长推算的时标数不符。')
        lookup[code], counts[code] = slot, 0
        name = _norm(d['Name'])
        if name in _ENERGY_FIELDS:
            metrics[code] = _ENERGY_FIELDS[name]
        elif name in ('zone air relative humidity', 'zone mean air humidity ratio'):
            metrics[code] = 'RH' if name == 'zone air relative humidity' else 'W'
        elif _norm(d['KeyValue']) == 'ems' and name.endswith(' control mode') and f == 'Zone Timestep':
            metrics[code] = 'mode'
    if proof is None:
        cur = db.cursor()
        cur.row_factory = None
        readings = cur.execute('SELECT ReportDataDictionaryIndex,TimeIndex,Value FROM ReportData')
    else:
        from g58_full_coverage import metric_rows
        for code in lookup.keys() - metrics.keys():
            counts[code] = len(lookup[code])
        readings = metric_rows(db, raw, proof, sizes['Daily'], lookup, metrics,
                               proof['total_rows'] - proof['readings'])
    for code, tid, value in readings:
        if code not in lookup or tid in warm:
            continue
        pos = lookup[code].get(tid)
        if pos is None or type(value) not in (float, int) or not math.isfinite(value) or abs(value) > 1e300:
            issues[code] = '出现错位时标或无效数值。'
            continue
        if code in metrics:
            try:
                results._convert(metrics[code], [value])
            except ValueError as exc:
                issues[code] = str(exc)
                continue
        if code not in mask:
            mask[code] = bytearray((len(lookup[code]) + 7) // 8)
        buf, byte, bit = mask[code], pos >> 3, 1 << (pos & 7)
        if buf[byte] & bit:
            issues[code] = '同一时刻重复，不能抵消缺步。'
            continue
        buf[byte] |= bit
        counts[code] += 1
    if proof is not None:
        for code in metrics:
            if counts[code] != len(lookup[code]) and code not in issues:
                counts[code] = None
                issues[code] = '原库定位未覆盖全部区间，数值范围待核实。'
    return counts, issues


def _observed(db, dictionary, case, sizes, owner, *, proof=None, raw=None):
    rows = [r for r in dictionary if r['IsMeter'] == 0]
    counts, issues = _coverage(db, case, rows, sizes, proof=proof, raw=raw)
    grouped = defaultdict(list)
    for d in rows:
        grouped[_signature(d['KeyValue'], d['Name'], d['ReportingFrequency'])].append(d)
    observed = {}
    for sig, group in grouped.items():
        key, name, f = sig
        d = group[0]
        ids = [i for r in group for i in r.get('source_sql_ids', [r['ReportDataDictionaryIndex']])]
        code, n = d['ReportDataDictionaryIndex'], sizes.get(f)
        count = counts[code]
        field, label, unit = _FIELDS.get(name, ('', d['Name'], d['Units']))
        problem = issues.get(code)
        if len(group) != 1:
            problem, count = '同对象同频率有多份未核实等值的字典，无法唯一定位。', None
        elif _norm(d.get('ScheduleName')):
            problem = '按作息筛选的记录不能代表完整时段。'
        elif field and (unit != d['Units'] or d['Type'] != ('Sum' if unit == 'J' else 'Avg')):
            problem = '原始单位或统计方式与该指标不符。'
        elif count != n and not problem:
            problem = '正式期读数不全。'
        if key == 'ems' and name.endswith(' control mode'):
            field = 'command' if f == 'Zone Timestep' else 'mean_mode'
            label = '温控模式指令' if field == 'command' else '温控模式平均值（不能还原启停）'
            if field == 'command' and (not owner(key, name) or d['Units'] != '' or d['Type'] != 'Avg'):
                problem = '未核实控制日程与指令的对应关系或数据类型。'
        observed[sig] = dict(section='main', sections=['main'], group='main', field=field,
            zone=owner(key, name), key_value=d['KeyValue'], variable_name=d['Name'], label=label,
            requested_frequency=None, expected=None, surfaces=[d['KeyValue']] if name.startswith('surface ') else [],
            unit=d['Units'], statistic=d['Type'], actual_frequency=f, actual=count,
            source_expected=n, dictionary_ids=ids, actual_unit=d['Units'], actual_statistic=d['Type'],
            status='partial' if problem else 'direct',
            reason=problem or ('原 SQL 与全量逐项核验凭据一致，已复核字典及正式时标。' if proof
                               else '已核对原始字典、正式时标与读数。'))
    return observed


def _merge(target, source):
    row = {**source, **target}
    if (target['unit'], target['statistic']) != (source['actual_unit'], source['actual_statistic']):
        row.update(status='partial', reason='SQL 单位或统计方式与请求不一致。')
    return row


def _aggregation(row, block_daily):
    if row['status'] != 'direct' or row['field'] in ('command', 'mean_mode', 'face', 'state'):
        return []
    f = row['actual_frequency']
    if f not in _ORDER or row['statistic'] not in ('Avg', 'Sum') or not row['field']:
        return []
    if f in _ORDER[:2] and block_daily and row['variable_name'] in (results.HEAT, results.COOL):
        # Do not bridge a restricted / missing native daily contract with a finer record.
        return ['Hourly'] if f == _ORDER[0] else []
    return list(_ORDER[_ORDER.index(f)+1:])


def _match(sig, target, observed):
    if sig in observed:
        return _merge(target, observed[sig])
    key, name, dest = sig
    for f in reversed(_ORDER[:_ORDER.index(dest)]):
        src = observed.get((key, name, f))
        if src:
            if dest not in src['aggregate_to']:
                break
            row = _merge(target, src)
            if row['status'] == 'direct':
                op = '求和' if row['statistic'] == 'Sum' else '按时长加权平均'
                row.update(status='derived', aggregate_to=[], reason=f'没有该频率原值，可按完整细记录{op}。')
                return row
            break
    return dict(target, actual_frequency=None, source_expected=None, actual=0, actual_unit=None,
                actual_statistic=None, dictionary_ids=[], status='missing', aggregate_to=[],
                reason='该对象和指标缺少所请求的频率，其他对象或较粗记录不能代替。')


def _na(zone):
    return dict(section='na', sections=['na'], group='actions', field='command', zone=zone,
                key_value='EMS', variable_name=zone + ' Control Mode', label='旧启停指令', unit='',
                requested_frequency=None, actual_frequency=None, expected=None, actual=None,
                source_expected=None, statistic=None, actual_statistic=None, actual_unit=None,
                dictionary_ids=[], surfaces=[], status='na', aggregate_to=[],
                reason='该房间已由双设定点温控，旧 EMS 启停指令不适用。')


def _counts(rows):
    c = Counter(r['status'] for r in rows)
    return {k: c[k] for k in _STATES}


def _report(db, case, source, model, dates, dictionary, raw, *, root=None, env=None):
    days, step = len(dates), case['step_minutes']
    require(type(step) is int and step > 0 and 60 % step == 0, '求解步长无效。')
    sizes = dict(zip(_ORDER, (days * 1440 // step, days * 24, days, len({d.month for d in dates}), 1)))
    owner = _owners(model)
    info = case.get('thermal_recording')
    has_plan = info is not None
    targets = _targets(case, model, owner, sizes)
    proof = None
    if ('variable_profile' in case or 'variable_outputs' in raw or
            any(Path(k).name.lower() == 'variable-index.json' for k in raw.get('artifacts', {}))):
        import g58_full_coverage as full
        proof, watch = full.evidence(root, db, env, case, raw, source, model, sizes)
    observed = _observed(db, dictionary, case, sizes, owner, proof=proof, raw=raw)
    if proof is not None:
        full.check_watch(watch)
        source['coverage'] = proof
    block_daily = (not daily.eligible(raw, source) or daily.has_loads(dictionary, 'Daily')
                   or (raw.get('time_detail') or {}).get('frequency') == 'Daily'
                   or raw.get('output_contract') in ('timeseries_daily_v1', 'daily_sensible_reference_v1'))
    for row in observed.values():
        row['aggregate_to'] = _aggregation(row, block_daily)
    rows, warnings = [], []
    if proof is not None and proof['method'] == 'pending':
        warnings.append(proof['reason'])
    if not has_plan:
        warnings.append('此批次没有冻结的热湿研究清单，仅列实存记录。未列出不表示申请后漏存。')
    for sig, target in targets.items():
        if has_plan or sig in observed:
            rows.append(_match(sig, target, observed))
    rows.extend(row for sig, row in observed.items() if sig not in targets)
    for row in rows:
        if row['status'] != 'direct':
            row['aggregate_to'] = []
    if proof is not None:
        unknown = [r for r in rows if r['actual'] is None and r['status'] == 'partial']
        proof['unconfirmed'] = len(unknown)
        for row in unknown:
            row['pending'] = True
        if unknown and proof['method'] == 'verified_index':
            warnings.append(f'{len(unknown)} 条记录待核实，请查看逐项原因，不能据此判断漏存。')
    research = [r for r in rows if r['section'] == 'research']
    if has_plan:
        dual = results.dual_rooms(model, source)
        rows.extend(_na(z) for z in sorted(dual))
        if info.get('missing', 0) > len(dual):
            warnings.append('部分原启停指令在算前未能核实，未作为已申请序列。')
        if case.get('mode') == 'natural':
            warnings.append('自然室温算例不含主动空调出力。')
    return dict(source=source, has_plan=has_plan, rows=rows, counts=_counts(rows), warnings=warnings,
                research_counts=_counts(research), research_count=len(research) if has_plan else None,
                research_expected=sum(r['expected'] for r in research) if has_plan else None,
                research_actual=(sum(r['actual'] for r in research if r['status'] != 'derived')
                                 if has_plan and all(r['actual'] is not None for r in research) else None))


def actual(root, batch, index, sha=None):
    """Read one registered result. A source failure must be retried, never displayed as absence."""
    require(type(index) is int and index >= 0, '请选择有效算例。')
    with results._source(root, batch, index, sha) as (db, env, raw, source, model, dates, dictionary):
        return _report(db, _frozen(root, source), source, model, dates, dictionary, raw,
                       root=Path(root).resolve(), env=env)
