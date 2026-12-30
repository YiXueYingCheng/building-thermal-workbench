"""Result selection, geometry from the executed model and single-column reads.

The list is a directory, not a claim that a result can be used.  Every read goes
through the original registered job, immutable plan, model and SQL checks.
"""
from collections import defaultdict
from contextlib import closing
from itertools import groupby
from pathlib import Path
import json
import math
import re
import sqlite3

import building_geometry as geometry
from foundation import digest
import g58_results as gr
import g58_room_state as room_state
from g58_outputs import _FACES, _COMFORT, _SUPPLY, _SENSIBLE, _norm, _names
from reference_readiness import frozen_batch
import daily_load_derivation as daily
import result_timeline as tl
from result_timeline import require


def ref(body):
    require(isinstance(body, dict) and isinstance(body.get('batch'), str)
            and re.fullmatch('batch_[a-f0-9]{32}', body['batch'])
            and type(body.get('index')) is int and body['index'] >= 0
            and isinstance(body.get('sha'), str) and re.fullmatch('[a-f0-9]{64}', body['sha']),
            '请指定原批次、算例序号和结果摘要。')
    return {k:body[k] for k in ('batch', 'index', 'sha')}


def _list(root, include=None):
    from layer_history import Directory, unknown
    directory = Directory(root)
    path = Path(root).resolve() / 'data/execution/queue.sqlite'
    if not path.is_file():
        return [], 0
    out, skipped = [], 0
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        parents = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='site_recalculations'").fetchone():
            for a in db.execute('SELECT parent,idx,child,original_attempt,selected_hash FROM site_recalculations WHERE adopted IS NOT NULL'):
                parents[a['child']] = dict(batch=a['parent'], index=a['idx'],
                                              attempt=a['original_attempt'], sha=a['selected_hash'])
        jobs = defaultdict(list)
        identity = 'identity' if any(c['name']=='identity' for c in db.execute('PRAGMA table_info(jobs)')) else 'NULL'
        for job in db.execute(f"SELECT batch,idx,status,{identity} AS identity,result_sha256 FROM jobs WHERE status IN ('passed','reused') ORDER BY idx"):
            if include is None or (job['batch'],job['idx'],job['result_sha256']) in include:
                jobs[job['batch']].append(job)
        for entry in db.execute('SELECT id,review,plan,checksum,created FROM batches ORDER BY created DESC,rowid DESC'):
            batch = entry['id']
            if batch not in jobs:
                continue
            try:
                plan = json.loads(entry['plan'])
                folder = None
                control = None
                # A dual thermostat belongs to the revision even when no
                # additional research channels were selected. Do not infer it
                # from the output tier or apply it to the natural partner.
                has_control = any(v.get('mode') == 'controlled' for v in plan['cases'])
                if has_control or plan.get('comparison') or plan.get('dispatch_basis'):
                    plan, frozen, folder = frozen_batch(entry, root)
                    if plan.get('dispatch_basis'):
                        from coverage_dispatch import original
                        original(root,plan)
                if has_control:
                    from g58_planning import effective_control
                    control = effective_control(frozen)
                cases = {item['index']:item for item in plan['cases']}
                for job in jobs[batch]:
                    item = cases[job['idx']]
                    if not job['result_sha256']:
                        skipped += 1
                        continue
                    origin = parents.get(batch)
                    pair = {}
                    if item['mode']=='natural' and item.get('site_id') and (plan.get('comparison') or plan.get('dispatch_basis') or has_control):
                        from g59_room_contrast import partner
                        held = partner(plan,item,batch,jobs[batch])
                        if held:
                            pair['paired_control'] = held
                    checksum = item.get('model_sha256')
                    if not job['identity']:
                        label = unknown(checksum,'缺少可独立核对的任务身份，请核对原批次。')
                    elif job['identity'] != item.get('identity'):
                        label = unknown(checksum,'任务与冻结输入的身份不一致，请核对原批次。')
                    elif folder:
                        label = directory.frozen(folder,item)
                    else:
                        label = directory.pinned(dict(batch=batch,index=job['idx'],model_sha256=checksum,
                                                     result_sha256=job['result_sha256'],plan_sha256=entry['checksum']))
                    out.append(dict(**pair, ref=ref(dict(batch=batch, index=job['idx'], sha=job['result_sha256'])),
                                    model_sha256=checksum,layer_history=label,
                                    name=plan['record_name'], revision=plan['revision'], city=item['city'],
                                    mode=item['mode'], period=item['period'], step=item['step_minutes'],
                                    control=control if item['mode']=='controlled' else None,
                                    contract=plan.get('output_contract'), created=entry['created'],
                                    state=job['status'], external=include is not None,
                                    replacement=origin if origin and origin['sha']==job['result_sha256'] else None))
            except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError):
                skipped += 1
    return out, skipped


def choices(root, extra=()):
    """A deployment may mount extra results, by server-side exact reference only."""
    rows, skipped = _list(root)
    pinned = defaultdict(set)
    for folder, source in extra:
        r = ref(source)
        pinned[Path(folder)].add((r['batch'], r['index'], r['sha']))
    for folder, allowed in pinned.items():
        try:
            more, _ = _list(folder, allowed)
            rows.extend(more)
            skipped += len(allowed)-len(more)
        except (OSError, sqlite3.Error):
            skipped += len(allowed)
    return dict(rows=rows, skipped=skipped)


def _sources(rows, model, raw, configured=None):
    fields = gr._fields(rows, model)[0]
    _, systems = gr._objects(model, raw, fields)
    air = {zone:ids for name,zone,ids in systems if name!='building'}
    conditioning = room_state.classify(model, raw, configured,
                                       (obj for k,obj,_ in fields if k in gr._ENERGY))
    names = {k:(_norm(label),unit) for k,_,label,unit in (*_FACES,*_COMFORT,*_SENSIBLE,*_SUPPLY)}
    index = defaultdict(list)
    for row in rows:
        if not row['IsMeter']:
            index[_norm(row['KeyValue']),_norm(row['Name']),row['ReportingFrequency']].append(row)
    def signals(key, metrics):
        found = {}
        for code in metrics:
            var, unit = names[code]
            column = {}
            for freq in gr._FREQ.values():
                matches = index.get((_norm(key),var,freq), [])
                if not matches:
                    continue
                r = matches[0]
                valid = (len(matches)==1 and not r.get('ScheduleName') and r['Units']==unit
                         and r['Type']==('Sum' if unit=='J' else 'Avg'))
                column[freq] = r['ReportDataDictionaryIndex'] if valid else None
            found[code] = column
        return found
    rooms = []
    zones = _names(model, 'Zone')
    spaces = {_norm(k):_norm(v.get('zone_name')) for k,v in model.get('Space', {}).items()}
    for room in zones.values():
        signal = signals(room, (r[0] for r in _COMFORT))
        if len(air.get(room,[]))==1:
            signal.update(signals(air[room][0], (r[0] for r in (*_SENSIBLE,*_SUPPLY))))
        state, reason = conditioning[room]
        rooms.append(dict(id=room, zone=room, kind='room', series=signal, systems=air.get(room,[]),
                          conditioning=state, conditioning_reason=reason))
    surfaces = []
    for name, obj in model['BuildingSurface:Detailed'].items():
        kind = _norm(obj.get('surface_type'))
        if kind not in ('roof','wall') or _norm(obj.get('outside_boundary_condition'))!='outdoors':
            continue
        declared = _norm(obj.get('zone_name'))
        space = _norm(obj.get('space_name'))
        owner = spaces.get(space) if space else declared
        zone = zones.get(owner) if not declared or owner == declared else None
        series = signals(name, (r[0] for r in _FACES))
        series['air'] = signals(zone, ['t'])['t'] if zone else {}
        surfaces.append(dict(id=name, zone=zone, kind=kind, series=series))
    return rooms + surfaces


def _can_roll_up_sensible(raw, meta, rows):
    """Use the same rule for the map and for reading daily or longer sensible loads."""
    return bool(daily.eligible(raw, meta) and not daily.has_loads(rows, 'Daily') and
                (raw.get('time_detail') or {}).get('frequency') != 'Daily' and
                raw.get('output_contract') not in ('timeseries_daily_v1', 'daily_sensible_reference_v1'))


def _room_positions(model, drawing):
    """Identify the 3-D boundary of each plotted room independently of finishes.

    geometry.build already checks world coordinates and north. Cyclic shifts
    of the starting vertex leave each oriented polygon unchanged.
    """
    shells = defaultdict(list)
    invalid = set()
    def oriented(face):
        points = [tuple(float(v) if v else 0.0 for v in xyz) for xyz in geometry.vertices(face)]
        first = min(range(len(points)), key=points.__getitem__)
        return _norm(face['surface_type']), points[first:] + points[:first]

    # EnergyPlus resolves references without regard to case. Never ignore an
    # unbound opening: it could be part of either room being compared.
    try:
        hosts = _names(model, 'BuildingSurface:Detailed')
        zones = _names(model, 'Zone')
        spaces = _names(model, 'Space')
        _names(model, 'FenestrationSurface:Detailed')
    except ValueError:
        return
    openings = defaultdict(list)
    for window in model.get('FenestrationSurface:Detailed', {}).values():
        host = hosts.get(_norm(window.get('building_surface_name')))
        if host is None:
            return
        openings[host].append(window)
    for face_id, face in model.get('BuildingSurface:Detailed', {}).items():
        zid, sid = _norm(face.get('zone_name')), _norm(face.get('space_name'))
        zone = zones.get(zid)
        space = model.get('Space', {}).get(spaces.get(sid), {})
        via_space = zones.get(_norm(space.get('zone_name')))
        if (zid and not zone) or (sid and not via_space) or not (zone or via_space):
            return
        if zone and via_space and zone != via_space:
            invalid.update((zone, via_space))
            continue
        zone = zone or via_space
        try:
            shells[zone].append((oriented(face), sorted(oriented(w) for w in openings[face_id])))
        except (ValueError, TypeError, IndexError, KeyError, ArithmeticError):
            invalid.add(zone)
    for room in drawing.get('rooms', []):
        zone = room['zone']
        if zone not in invalid and shells[zone]:
            room['envelope_key'] = digest(sorted(shells[zone]))


def plan_geometry(model):
    """Use the executed coordinates, openings and orientation for all result maps."""
    try:
        g = geometry.build(model)
        _room_positions(model, g)
        return g
    except (ValueError, TypeError, IndexError, KeyError, ArithmeticError) as exc:
        return dict(floors=[], rooms=[], walls=[], roof_planes=[],
                    warnings=['原模型没有可核实的平面位置，请按编号选择。'+str(exc)])


def _room_profile(root, meta):
    """Read only the frozen revision already verified by the active source."""
    if not meta.get('plan_sha256'):
        return None
    path = Path(root).resolve()/'data/execution/queue.sqlite'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute('SELECT * FROM batches WHERE id=?', (meta['batch'],)).fetchone()
        require(row and row['checksum'] == meta['plan_sha256'], '原批次已变化，请重新核对房间设置。')
        _, record, _ = frozen_batch(row, root)
    return room_state.profile(record)


def drawing(root, source):
    with gr._source(root, **ref(source)) as (_, _, raw, meta, model, dates, rows):
        g = plan_geometry(model)
        objects = _sources(rows, model, raw, _room_profile(root, meta))
        fields = (*_COMFORT,*_SENSIBLE,*_SUPPLY,*_FACES)
        labels = {k:label for k,label,_,_ in fields}
        labels['air'] = '相邻房间室温'
        definitions = {k:dict(variable=v, unit=u, statistic='Sum' if u=='J' else 'Avg')
                       for k,_,v,u in fields}
        definitions['air'] = definitions['t']
        meta.update(geometry=g, objects=objects, calendar=[d.strftime('%m-%d') for d in dates],
                    fields=labels, definitions=definitions,
                    sensible_rollup_allowed=_can_roll_up_sensible(raw, meta, rows))
    return meta


def _curve(db, env, dates, raw, meta, row, begin, finish):
    key = row['ReportDataDictionaryIndex']
    freq = row['ReportingFrequency']
    if freq in ('Run Period', 'Monthly'):
        saved = tl.period_points(db, env, raw, row, begin, finish)
        for p in saved:
            lo, hi = p['label'].split(' 至 ')
            yield lo,hi,1440,p['Value']
        return
    require(freq in ('Zone Timestep','Hourly','Daily'), '请使用原始输出清单查看此类保存频率。')
    minutes = {'Zone Timestep':raw['step_minutes'], 'Hourly':60, 'Daily':1440}[freq]
    chunk = min(tl.MAX_DAYS, max(1,12000//(1440//minutes)))
    for pos in range(0,len(dates),chunk):
        piece = dates[pos:pos+chunk]
        saved = tl.interval_records(db,env,raw,[key],freq,piece[0],piece[-1],verified_sql=meta['sql_sha256'])[key]
        yield from _intervals(saved, freq)


def _intervals(records, freq):
    for r in records:
        yield r['label'][:5], r['label'][:5], (r['Hour']*60+r['Minute'] if freq!='Daily' else 1440),r['Value']


def _check_binding(row, binding):
    """A dictionary index is scoped to one SQL, never an identity across runs."""
    require(isinstance(binding, dict)
            and 'object' in binding
            and _norm(binding['object']) == _norm(row['KeyValue'])
            and _norm(binding.get('variable')) == _norm(row['Name'])
            and binding.get('unit') == row['Units']
            and binding.get('statistic') == row['Type']
            and binding.get('saved') == row['ReportingFrequency'],
            '该编号与所选对象、指标、单位、统计方式或原始频率不符。请重新核对当前批次。')


def _field_requests(body):
    items = body.get('columns')
    # Internal page size matches timeline's indexed group read. The viewer
    # automatically separates larger drawings into pages.
    require(isinstance(items, list) and 1 <= len(items) <= 64,
            '请按每页最多 64 列读取分布。')
    seen = set()
    for item in items:
        require(isinstance(item, dict) and isinstance(item.get('binding'), dict)
                and type(item.get('column')) is int and item['column'] > 0 and item['column'] not in seen,
                '分布图需逐一指定不重复的原始变量。')
        seen.add(item['column'])
    return items


def field(root, body):
    """One registered snapshot per group. Never let one bad column stand in for another."""
    items = _field_requests(body)
    rate = body.get('frequency')
    require(rate in gr._FREQ.values(), '请选择分布图的时间频率。')
    with gr._source(root, **ref(body)) as snapshot:
        db,env,raw,meta,model,calendar,rows = snapshot
        dates = [d.strftime('%m-%d') for d in calendar]
        begin,finish = body.get('start') or dates[0],body.get('end') or dates[-1]
        require(begin in dates and finish in dates and dates.index(begin)<=dates.index(finish),
                '分布图范围不在该结果内。')
        selected = dates[dates.index(begin):dates.index(finish)+1]
        per_day = {'Zone Timestep':1440 // raw['step_minutes'],'Hourly':24,'Daily':1}.get(rate,1)
        require(len(selected)*per_day<=12000 and len(selected)*per_day*len(items)<=120000,
                '所选范围较大，请按日期分段读取。')
        selected_rows = {r['ReportDataDictionaryIndex']:r for r in rows}
        columns = defaultdict(list)
        allowed = {(_norm(v),u) for _,_,v,u in (*_COMFORT,*_SENSIBLE,*_SUPPLY,*_FACES)}
        for item in items:
            row = selected_rows.get(item['column'])
            require(row and (_norm(row['Name']),row['Units']) in allowed and not row['IsMeter']
                    and not row.get('ScheduleName'), '所选列无法确认为连续的分布指标。')
            _check_binding(row, item['binding'])
            columns[row['ReportingFrequency']].append(item['column'])
        # Read short continuous windows together. For longer windows _curve
        # chunks each column. If one column has a gap, check each separately.
        grouped = {}
        for frequency,ids in columns.items():
            minutes = {'Zone Timestep':raw['step_minutes'],'Hourly':60,'Daily':1440}.get(frequency)
            if not minutes or len(ids)<2 or len(selected)>tl.MAX_DAYS:
                continue
            count = len(selected)*1440//minutes
            if count>12000 or count*len(ids)>120000:
                continue
            try:
                grouped.update(tl.interval_records(db,env,raw,ids,frequency,begin,finish,verified_sql=meta['sql_sha256']))
            except ValueError:
                continue
        out=[]
        for item in items:
            query = dict(item,start=begin,end=finish,frequency=rate)
            try:
                record = _read_curve(snapshot,query,grouped)
                out.append(record)
            except ValueError as exc:
                out.append(dict(column=item['column'],error=str(exc)))
        return dict(meta,columns=out,start=begin,end=finish,frequency=rate)


def curve(root, body):
    """Read one original variable. Optional rollups use complete, uniform intervals only."""
    require(type(body.get('column')) is int and body['column']>0, '请从本批次选择一个原始变量。')
    with gr._source(root,**ref(body)) as snapshot:
        return dict(snapshot[3],**_read_curve(snapshot,body))


def _read_curve(snapshot,body,grouped=None):
    db,env,raw,meta,model,dates,rows = snapshot
    code = body['column']
    row = next((r for r in rows if r['ReportDataDictionaryIndex']==code), None)
    require(row and not row['IsMeter'] and not row.get('ScheduleName') and row['Type'] in ('Avg','Sum'),
            '这个原始变量无法按完整连续记录读取。')
    if 'binding' in body:
        _check_binding(row, body['binding'])
    source = row['ReportingFrequency']
    grain = body.get('frequency') or source
    clock = list(gr._FREQ.values())
    require(grain in clock and source in clock and clock.index(grain)>=clock.index(source),
            '不能由较粗的保存频率还原细记录。')
    dates = [d.strftime('%m-%d') for d in dates]
    begin, finish = body.get('start') or dates[0], body.get('end') or dates[-1]
    require(begin in dates and finish in dates and dates.index(begin)<=dates.index(finish), '所选日期不在原计算时段内。')
    selected = dates[dates.index(begin):dates.index(finish)+1]
    if grouped is not None and code in grouped:
        pieces = _intervals(grouped[code], source)
    else:
        pieces = _curve(db,env,selected,raw,meta,row,begin,finish)
    minutes = {'Zone Timestep':raw['step_minutes'],'Hourly':60,'Daily':1440}.get(source)
    unit = row['Units']
    scale = {'J':1/3600000,'kgWater/kgDryAir':1000}.get(unit,1)
    label = {'C':'℃','W/m2':'W/m²','J':'kWh','kgWater/kgDryAir':'g/kg 干空气'}.get(unit,unit)
    if source!=grain:
        if row['Name'] in (gr.HEAT, gr.COOL) and source in ('Zone Timestep','Hourly') and grain!='Hourly':
            require(_can_roll_up_sensible(raw, meta, rows),
                    '该结果需要核对原生逐日冷热量，不能由细时序代替。')
        require((minutes or source=='Monthly') and grain in ('Hourly','Daily','Monthly','Run Period')
                and not (_norm(row['KeyValue'])=='ems' and _norm(row['Name']).endswith(' control mode')),
                '控制状态或非均匀时段不能用普通均值代替。')
        if grain=='Monthly':
            require(begin==dates[0] or begin.endswith('-01'), '请从完整的已保存月份起点开始。')
            require(finish==dates[-1] or dates[dates.index(finish)+1].endswith('-01'), '请选择完整保存的月份。')
        if grain=='Run Period':
            require(selected==dates,'全期汇总需要覆盖完整的模拟时段。')
    def group(p):
        if source==grain: return p[:3]
        if grain=='Hourly': return (p[0],(p[2]-1)//60)
        if grain=='Daily': return p[0]
        if grain=='Monthly': return p[0][:2]
        return 'all'
    points = []
    count = 0
    for _, captured in groupby(pieces, group):
        group_points = list(captured)
        first,last = group_points[0], group_points[-1]
        value = math.fsum(p[3] for p in group_points)
        if row['Type']=='Avg':
            if source=='Monthly' and grain=='Run Period':
                # The first and last calendar months can be partial.
                spans=[dates.index(p[1])-dates.index(p[0])+1 for p in group_points]
                require(sum(spans)==len(selected),'逐月实际覆盖与所选范围不一致。')
                value=math.fsum(v[3]*w for v,w in zip(group_points,spans))/sum(spans)
            else:
                value /= len(group_points)
        require(math.isfinite(value*scale),'汇总数值无效。')
        count += len(group_points)
        points.append([first[0],last[1],last[2],value*scale])
    require(points,'没有找到所选范围的原始读数。')
    return dict(points=points, column=code, variable=row['Name'], key=row['KeyValue'],
                aggregation=row['Type'], frequency=grain, saved=source,
                original_unit=unit, unit=label, source_count=count, start=begin, end=finish)
