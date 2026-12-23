"""Daily maxima of zone-step means. Only rank roofs with a complete comparison set."""
import hashlib
import json
from collections import defaultdict

import result_timeline as rt
from result_timeline import require
from wall_observations import exterior_zones

METRICS = {
    'outside': ('Surface Outside Face Temperature', 'C'),
    'solar': ('Surface Outside Face Incident Solar Radiation Rate per Area', 'W/m2'),
    'air': ('Zone Mean Air Temperature', 'C'),
}
NOTE = ('按各日室外屋面的外表面温度最高区间均值排序。日照为表面入射太阳辐射强度。'
        '同日比较，不跨日配峰。首末区间的峰值可能被日界截断。相邻热区均温只代表该热区，峰值先后不能说明因果或传热延迟。')


def clock(t):
    return f'{t//60:02}:{t%60:02}'


def peak(series, offset, step, variable):
    if not series:
        return None
    points = series[offset:offset+1440//step]
    value = max(p['Value'] for p in points)
    times = [i for i, p in enumerate(points) if p['Value'] == value]
    # Compact adjacent equal maxima without losing disjoint ties.
    blocks = []
    for i in times:
        if blocks and blocks[-1][1] == i:
            blocks[-1][1] += 1
        else:
            blocks.append([i, i+1])
    return dict(value=value, variable=variable, point=offset+times[0], ties=len(times),
                boundary=times[0] == 0 or times[-1] == len(points)-1,
                intervals=[clock(i*step)+'–'+clock(j*step) for i,j in blocks])


def daily(roofs, ids, series, step, n_days, single):
    result = []
    for i in range(n_days):
        offset = i * (1440//step)
        rows = []
        for roof, zone in roofs.items():
            parts = {m: peak(series.get(v), offset, step, v) for m,v in ids[roof].items()}
            rows.append(dict(surface=roof, zone=zone, **parts, selected=False))
        available = [r for r in rows if r['outside']]
        if len(available)==len(rows):
            top = max(r['outside']['value'] for r in rows)
            for r in rows:
                r['selected'] = r['outside']['value']==top
        date = next(iter(series.values()))[offset]['label'][:5]
        ranked = not single and len(available)==len(rows)
        tie = len(rows)>1 and all(r['solar'] for r in rows) and len({r['solar']['value'] for r in rows})==1
        gap = None
        if ranked and len(rows)>1:
            tops = sorted((r['outside']['value'] for r in rows), reverse=True)
            gap = tops[0]-tops[1]
        for row in rows:
            for field, x, y in [('warming_minutes','solar','outside'), ('air_minutes','outside','air')]:
                row[field] = None
                if row[x] and row[y] and row[x]['ties']==row[y]['ties']==1:
                    row[field] = (row[y]['point']-row[x]['point'])*step
        result.append(dict(date=date, scope='single' if single else 'all', rows=rows,
                           ranked=ranked,solar_tied=tie,margin=gap))
    return result


def compare(root, batch, index, sha, start, end, surface=''):
    require(str(index).isdecimal(), '算例序号无效。')
    with rt.source(root, batch, int(index)) as (db, raw, env, out):
        require(out['summary_sha256']==sha, '来源已变化，请重新打开原批次。')
        step = raw['step_minutes']
        count = rt.day_number(end,raw['period']) - rt.day_number(start,raw['period']) + 1
        require(0<count<=31 and step>0 and 1440%step==0 and count*1440//step<=12000,
                '日期超出单次读取范围，请缩短时段。')
        path, before, checksum = rt.model_binding(root, raw)
        require(path and before[0]<=64*1024**2, '未找到可核实的原模型，无法确认室外屋面范围。')
        content = path.read_bytes()
        require(hashlib.sha256(content).hexdigest()==checksum and rt.stamp(path)==before, '原模型核验失败。')
        model = json.loads(content)
        from probe_preview import _targets
        _targets(db, model, None)
        targets = exterior_zones(model, 'roof')
        roofs = {s['name']:s['zone'] for s in rt.saved_objects(db)['surfaces']
                 if s['outdoors'] and s['kind'].lower()=='roof'}
        require(len(roofs) == len(targets), '无法确认屋面总数。')
        require(roofs and (not surface or surface in roofs), '未找到指定的室外屋面，未替换测点。')
        if surface:
            roofs = {surface:roofs[surface]}
        require(len(roofs)<=64 and len(roofs)*count*1440//step<=80000, '屋面或区间过多，请选单面或缩短时段。')
        lookup = defaultdict(list)
        for row in rt.dictionary(db, raw):
            if not row['IsMeter'] and row['ReportingFrequency']=='Zone Timestep':
                lookup[row['KeyValue'].casefold(),row['Name']].append(row)
        ids, missing = {}, []
        for roof, zone in roofs.items():
            ids[roof] = {}
            for key, (name, unit) in METRICS.items():
                obj = zone if key=='air' else roof
                matches = lookup[obj.casefold(), name]
                ok = len(matches)==1 and matches[0]['Type']=='Avg' and matches[0]['Units']==unit
                ids[roof][key] = matches[0]['ReportDataDictionaryIndex'] if ok else None
                if not ok:
                    missing.append(dict(surface=roof,object=obj,metric=key,
                                       reason='未保存逐步记录' if not matches else '记录不唯一或单位、统计方式不符'))
        variables = sorted({v for group in ids.values() for v in group.values() if v is not None})
        series = rt.interval_records(db,env,raw,variables,'Zone Timestep',start,end,
                                     verified_sql=out.get('sql_sha256')) if variables else {}
        days = daily(roofs,ids,series,step,count,bool(surface)) if series else []
        out.update(start=start,end=end,surface=surface,roofs=roofs,missing=missing,days=days,
                   status='missing' if not days else 'partial' if missing else 'ready',
                   metrics=METRICS,note=NOTE)
    return out
