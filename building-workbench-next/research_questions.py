"""OneFlow: resolve a bounded roof question against one registered SQL result.

Called with GET parameters from urllib.parse.parse_qs. No free text, inference
service, solver, review, preparation or write is needed. Keep source hashes in
every link that can display a number.
"""
from collections import Counter
from datetime import date
import re
from urllib.parse import urlencode

import physical_quantities as pq
import result_timeline as timeline
from result_timeline import require

_KEYS = {'batch', 'index', 'sha', 'surface', 'focus', 'start', 'end', 'frequency',
         'surface_id', 'air_id', 'catalog'}
_MAX_INTERVALS = 12000
_LIMITS = [
    '只描述相邻热区在所选模拟日的空气均温变化。相邻关系按原 SQL 核对，不能据此代表整层或全部房间。',
    '同日峰值先后不证明因果或构件传热滞后。气象、日照、空调控制和内热源都可能改变峰值。',
    '峰值取已存区间均值的最大值。日界附近可能截断连续过程，跨日不配峰，不插值。',
]


def _params(query):
    require(isinstance(query, dict) and not set(query).difference(_KEYS), '只接受目录或结构化的来源、屋面、时段及指标参数。')
    params = {}
    for k, v in query.items():
        if isinstance(v, (list, tuple)):
            require(len(v) == 1, '请为每个参数仅选择一项。')
            v = v[0]
        if type(v) is int and k in ('index', 'surface_id', 'air_id'):
            v = str(v)
        require(isinstance(v, str) and 0 < len(v) <= 200 and v.strip() == v and v.isprintable(), '参数无效或为空。')
        params[k] = v
    if 'catalog' in params:
        require(params == {'catalog': '1'}, '目录请单独使用 catalog=1。')
        return params
    require(re.fullmatch('batch_[a-f0-9]{32}', params.get('batch', ''))
            and re.fullmatch('[0-9]{1,9}', params.get('index', ''))
            and re.fullmatch('[a-f0-9]{64}', params.get('sha', '')), '请选择原批次、算例和结果指纹。')
    params['index'] = int(params['index'])
    require(params.setdefault('focus', 'outside') in pq.catalog()['focus'], '请选择屋面外温、内温或内表面导热。')
    require(params.setdefault('frequency', 'auto') in ('auto', *pq.FREQUENCIES), '请选择已有共同频率、逐步或逐时。')
    require(('start' in params) == ('end' in params), '请同时指定开始和结束日期。')
    for key in ('start', 'end'):
        if key in params:
            require(re.fullmatch('[0-9]{2}-[0-9]{2}', params[key]), '日期请使用 MM-DD。')
    for key in ('surface_id', 'air_id'):
        if key in params:
            require('surface' in params and re.fullmatch('[1-9][0-9]{0,8}', params[key]), '字典编号须与所选屋面一同指定。')
            params[key] = int(params[key])
    return params


def _roofs(objects):
    require(not objects['partial'], '原结果的对象目录不完整，请核对原模型。')
    zones = Counter(z.casefold() for z in objects['zones'] if z)
    names = Counter(s['name'].casefold() for s in objects['surfaces'] if s['name'])
    roofs = []
    for s in objects['surfaces']:
        if s['outdoors'] and (s['kind'] or '').casefold() == 'roof':
            require(s['name'] and names[s['name'].casefold()] == 1 and s['zone']
                    and zones[s['zone'].casefold()] == 1, '不能唯一确认室外屋面与相邻热区，请核对原 SQL。')
            roofs.append(dict(surface=s['name'], zone=s['zone']))
    return roofs


def _clock(minute):
    return '%02d:%02d' % divmod(minute, 60)


def _peak(rows, field):
    high = max(r[field] for r in rows)
    tied = [r for r in rows if r[field] == high]
    a = tied[0]
    return dict(value=high, start=a['start'], end=a['end'], point=a['point'], ties=len(tied),
                boundary=any(r['start'] == '00:00' or r['end'] == '24:00' for r in tied))


def _days(series, focus, minutes):
    size = 1440 // minutes
    days = []
    for start in range(0, len(series), size):
        rows = series[start:start+size]
        require(len(rows) == size and rows[0]['date'] == rows[-1]['date'], '当日时序不完整。')
        left, right = _peak(rows, focus), _peak(rows, 'air')
        delta = (right['point']-left['point'])*minutes
        notes = []
        if left['ties'] > 1 or right['ties'] > 1:
            notes.append('峰值并列，列出首次区间，不给唯一时差。')
            delta = None
        if left['boundary'] or right['boundary']:
            notes.append('峰值位于日界区间，请核查相邻日期。')
        days.append(dict(date=rows[0]['date'], count=size, surface_peak=left, air_peak=right,
                         delta_minutes=delta, note=''.join(notes)))
    return days


def _frequency(need, params, step_count):
    if params['frequency'] != 'auto':
        return params['frequency']
    # A chosen dictionary ID pins its frequency. _bind still checks both IDs.
    for d in need:
        selected = params.get('air_id' if d['key'] == 'air' else 'surface_id')
        if selected is not None:
            for freq, label in pq.FREQUENCIES.items():
                if any(r['valid'] and r['frequency'] == label
                       and selected in r.get('source_sql_ids', [r['variable']])
                       for r in d['records']):
                    return freq
            raise ValueError('所选 SQL 字典编号与对象、物理量、单位或频率不符。')
    # Prefer a complete common pair. Otherwise recommend the fewest additions.
    def available(freq):
        return sum(any(r['valid'] and r['frequency'] == pq.FREQUENCIES[freq]
                       for r in d['records']) for d in need)
    if step_count > _MAX_INTERVALS:
        require(available('Hourly') == len(need),
                '逐步读取超过 12,000 个区间，未找到完整的逐时配对，请缩短所选时段。')
        return 'Hourly'
    return max(pq.FREQUENCIES, key=available)


def _bind(need, frequency, params):
    """Pick the exact type, frequency and object; never resolve a duplicate by order."""
    for d in need:
        sql_freq = pq.FREQUENCIES[frequency]
        matches = [r for r in d['records'] if r['frequency'] == sql_freq]
        valid = [r['variable'] for r in matches if r['valid']]
        selected = params.get('air_id' if d['key'] == 'air' else 'surface_id')
        if selected is not None:
            # Resolve only the IDs verified equivalent by this result's own dictionary.
            valid = [r['variable'] for r in matches if r['valid']
                     and selected in r.get('source_sql_ids', [r['variable']])]
            require(len(valid) == 1, '所选 SQL 字典编号与对象、物理量、单位或频率不符。')
        if len(valid) == 1:
            d.update(variable=valid[0], state='registered')
        elif len(valid) > 1:
            d.update(state='choose', choices=valid, reason='有多项同口径记录，请明确选择 SQL 字典编号。')
        elif matches:
            d.update(state='invalid', reason='已有记录的单位或统计方式不符，请先核对原结果。')
        else:
            d.update(state='missing', reason='未保存所选频率。' if d['records'] else '该对象未登记此量。')


def _check_requested(need, frequency, observations):
    """A declared but absent measurement needs investigation before any supplement."""
    if not observations or observations.get('frequency') != frequency:
        return
    for item in need:
        if item['state'] != 'missing':
            continue
        key = 'zone' if item['key'] == 'air' else 'wall'
        if any((p.get(key) or '').casefold() == item['object'].casefold()
               and item['key'] in p.get('fields', []) for p in observations.get('points', [])):
            item.update(state='invalid', reason='原测点已要求该项，结果未找到。请先核对输入和输出。')


def _read(root, answer, token):
    known = [d for d in answer['required'] if d['state'] == 'registered']
    if not known:
        return
    ref = answer['source']
    ids = [d['variable'] for d in known]
    start, end = answer['start'], answer['end']
    minutes = answer['target_minutes']
    data = timeline.linked_series(root, ref['batch'], ref['index'], ids, start, end)
    require(data['view_token'] == token and data['summary_sha256'] == ref['summary_sha256']
            and data['sql_sha256'] == ref['sql_sha256'] and not data['review_info']
            and data['registered_status'] in ('passed', 'reused'), '读取期间原结果或复核状态发生变化，请重新核对。')
    records = data['series']
    require(len(records) == len(ids), '原始时序数量不符。')
    for item, group in zip(known, records):
        v = group['variable']
        require(v['ReportDataDictionaryIndex'] == v.get('SourceDictionaryIndex', item['variable']) == item['variable']
                and v['Name'] == item['sql_name'] and v['KeyValue'].casefold() == item['object'].casefold()
                and not v['IsMeter'] and v['Type'] == 'Avg' and v['Units'] == item['sql_unit']
                and v['ReportingFrequency'] == pq.FREQUENCIES[answer['frequency']]
                and len(group['rows']) == answer['expected'], '原始字典、对象或时序覆盖不一致。')
        item.update(state='available', count=len(group['rows']))
    points = []
    for j, group in enumerate(zip(*(s['rows'] for s in records))):
        a = group[0]
        stop = a['Hour'] * 60 + a['Minute']
        require(all(r['TimeIndex'] == a['TimeIndex'] and r['Interval'] == minutes for r in group)
                and (j % (1440 // minutes)+1)*minutes == stop and 0 <= a['Minute'] < 60,
                '两条原时序未按同一时间轴连续保存。')
        points.append(dict(point=j, time_index=a['TimeIndex'], date='%02d-%02d' % (a['Month'], a['Day']),
                           start=_clock(stop-minutes), end=_clock(stop),
                           **{d['key']: r['Value'] for d, r in zip(known, group)}))
    answer['series'] = points
    params = dict(explorer=1, variables=','.join(map(str, ids)), start=start, end=end, sha=ref['summary_sha256'])
    answer['links']['explorer'] = answer['links']['case'] + '&' + urlencode(params)


def _window(q, period):
    origin, finish = date(2025, *period[:2]), date(2025, *period[2:])
    start = q.get('start', origin.strftime('%m-%d'))
    end = q.get('end', finish.strftime('%m-%d'))
    count = timeline.day_number(end, period) - timeline.day_number(start, period) + 1
    require(1 <= count <= timeline.MAX_DAYS, '请选取原时段内连续 1 至 31 天。')
    return start, end, count


def handle(root, query):
    """GET /api/research-questions. Errors use the workbench ValueError contract."""
    q = _params(query)
    if 'catalog' in q:
        return pq.catalog()
    answer = _query(root, q)
    _describe_frequency(answer, q['frequency'])
    if (answer['status'] == 'missing' and answer.get('suggestion') and
            q['frequency'] != 'auto' and not {'surface_id','air_id'}.intersection(q)):
        _alternative(root, q, answer)
    return answer


def _alternative(root, q, answer):
    """Offer a different interval only after checking both series on this source.

    Keep the requested result missing. Never fill a gap with the alternate data.
    """
    other = 'Hourly' if q['frequency']=='Timestep' else 'Timestep'
    if not all(sum(r['valid'] and r['frequency']==pq.FREQUENCIES[other] for r in d['records'])==1
               for d in answer['required']):
        return
    params = dict(q, frequency=other)
    if other=='Timestep' and answer['expected']*60//answer['source']['step_minutes']>_MAX_INTERVALS:
        return
    candidate = _query(root, params)
    require(all(candidate['source'][k] == answer['source'][k]
                for k in ('batch','index','summary_sha256','sql_sha256')) and
            candidate.get('surface')==answer['surface'] and candidate.get('zone')==answer['zone'],
            '核对另一种保存频率时来源发生变化，请重新查询。')
    if candidate['status']!='ready':
        return
    label = '逐时' if other=='Hourly' else '逐步'
    answer['alternative'] = dict(frequency=other, label=label, minutes=candidate['target_minutes'],
                                 count=candidate['expected'], variables=[d['variable'] for d in candidate['required']],
                                 link='/research-questions.html?'+urlencode(params))
    answer['frequency_note'] += f"同一算例已有 {candidate['expected']:,} 对{label}均值，可另行查看。未替代本次请求。"


def _describe_frequency(answer, requested):
    """Only verified, continuous pairs have a shared saved interval."""
    step = answer['source']['step_minutes']
    labels = {'Zone Timestep': '逐步', 'Hourly': '逐时', 'Daily': '逐日',
              'Monthly': '逐月', 'Run Period': '全期'}
    request = {'Timestep': '逐步', 'Hourly': '逐时', 'auto': '自动匹配'}[requested]
    answer.update(requested_frequency=requested,
                  requested_minutes={'Timestep': step, 'Hourly': 60}.get(requested),
                  saved_minutes=None)
    notes = [f'模型求解步长 {step} 分钟，请求频率为{request}']
    if (requested == 'auto' and answer.get('frequency') == 'Hourly'
            and answer['expected']*60//step > _MAX_INTERVALS):
        notes.append('所选时段按求解步长读取会超过 12,000 个区间，本次核对原逐时记录。需要逐步读数请缩短时段')
    for item in answer['required']:
        registered = list(dict.fromkeys(r['frequency'] for r in item['records'] if r['valid']))
        item['registered_frequencies'] = registered
        item['saved_minutes'] = answer['target_minutes'] if item['state'] == 'available' else None
        if answer['status'] != 'ready':
            record = '、'.join(labels.get(f, f) for f in registered)
            evidence = '已登记' + record if record else ('登记口径不符' if item['records'] else '未登记')
            notes.append(f"{item['object']} {item['label']}{evidence}")
    if answer['status'] == 'ready':
        answer['saved_minutes'] = answer['target_minutes']
        kind = '逐时' if answer['frequency']=='Hourly' else '逐步'
        notes.append(f"已核对两项每 {answer['saved_minutes']} 分钟一对，共 {answer['expected']:,} 对，峰值按{kind}区间均值比较")
    elif not answer['required']:
        notes.append('尚未确定屋面及相邻热区，无法确认实际保存频率')
    else:
        target = labels[pq.FREQUENCIES[answer['frequency']]]
        notes.append(f'尚无核实完整的{target}配对记录')
    answer['frequency_note'] = '。'.join(notes) + '。'


def _query(root, q):
    batch, index, focus = q['batch'], q['index'], q['focus']
    with timeline.source(root, batch, index) as (db, raw, _, meta):
        require(meta['summary_sha256'] == q['sha'], '原结果标识不符，已停止读取。')
        require(meta['registered_status'] in ('passed', 'reused') and not meta['review_info'],
                '请先核对复核用途，本页仅分析自动核验通过的原结果。')
        step = meta['step_minutes']
        require(type(step) is int and step > 0 and 60 % step == 0, '无法确认原求解步长。')
        start, end, count = _window(q, meta['period'])
        roofs = _roofs(timeline.saved_objects(db))
        catalog = pq.catalog()
        ref = {k: meta[k] for k in ('batch', 'index', 'summary_sha256', 'sql_sha256', 'city', 'period',
                                    'step_minutes', 'registered_status', 'acceptance_note')}
        ref.update(mode=raw.get('mode'), site_id=raw.get('site_id'), attempt=raw.get('attempt'))
        case = '/?' + urlencode(dict(panel='case', section='result', batch=batch, index=index))
        result = dict(schema=1, status='choose', source=ref, surfaces=roofs, focus=focus,
                      start=start, end=end, limits=list(_LIMITS), links={'case': case},
                      series=[], days=[], missing=[], required=[], suggestion=None)
        selected = next((r for r in roofs if r['surface'].casefold() == q.get('surface', '').casefold()), None)
        if not selected:
            if not roofs:
                result.update(status='missing', message='原结果没有能核实相邻热区的室外屋面。')
            elif 'surface' in q:
                result['message'] = '所选对象不在该算例的室外屋面清单中。请重新选择，未改用其他表面。'
            else:
                result['message'] = '请选择一面室外屋面，逐一核对其相邻热区。'
            return result
        result.update(selected)
        rows = timeline.dictionary(db, raw)
        for key in catalog['focus'][focus]:
            target = selected['zone' if key == 'air' else 'surface']
            spec = catalog['quantities'][key]
            result['required'].append(dict(spec, object=target, records=pq.candidates(rows, spec, target)))
        frequency = _frequency(result['required'], q, count * (1440 // step))
        minutes = step if frequency == 'Timestep' else 60
        expected = count * (1440 // minutes)
        require(expected <= _MAX_INTERVALS, '本次超过 12,000 个区间，请缩短所选时段。')
        result.update(frequency=frequency, target_minutes=minutes, expected=expected)
        _bind(result['required'], frequency, q)
        _check_requested(result['required'], frequency, raw.get('wall_observations'))
    if any(r['state'] == 'choose' for r in result['required']):
        result['message'] = '同一对象有多项匹配，请选定原 SQL 字典编号。'
        return result
    _read(root, result, meta['view_token'])
    result['missing'] = [d['key'] for d in result['required'] if d['state'] != 'available']
    if result['missing']:
        result.update(status='missing', message='所选频率下缺少可配对的原记录，不能判断每日峰值时差。')
        if all(d['state'] in ('available', 'missing') for d in result['required']):
            ref = dict(batch=batch, index=index, sha=q['sha'])
            result['suggestion'] = dict(**ref, **selected, focus=focus, frequency=frequency,
                                        fields=catalog['focus'][focus], missing=result['missing'],
                                        start=start, end=end)
            period = meta['period']
            short = (timeline.day_number('%02d-%02d' % tuple(period[2:]), period) <= 31
                     and raw.get('mode') in ('controlled', 'natural')
                     and raw.get('output_contract') != 'daily_sensible_reference_v1')
            if short and frequency == 'Timestep':
                result['links']['probe'] = '/?' + urlencode(dict(panel='case', section='result', **ref,
                    probe=1, question='roof', surface=selected['surface'], focus=focus,
                    frequency=frequency, start=start, end=end))
            elif short and q['frequency'] == 'auto' and not {'surface_id','air_id'}.intersection(q):
                # A partial hourly record can hide a verified Timestep supplement.
                # Invalid or already requested probes require investigation instead.
                steps = [dict(d) for d in result['required']]
                _bind(steps, 'Timestep', q)
                _check_requested(steps, 'Timestep', raw.get('wall_observations'))
                if all(d['state'] == 'missing' for d in steps):
                    result['check_timestep_reuse'] = True
        return result
    days = _days(result['series'], focus, minutes)
    result.update(status='ready', days=days, message=f'两条原记录完整覆盖 {count} 天，每条 {expected:,} 个区间。')
    return result
