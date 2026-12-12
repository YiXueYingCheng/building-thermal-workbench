"""Recalculate envelope scenarios from verified loads before drawing a map."""
import math
import re

from foundation import digest

METRICS = ('electricity', 'carbon')
LABELS = {'electricity': '估算节电', 'carbon': '估算运行减排'}
UNITS = {'electricity': 'kWh', 'carbon': 'kg CO₂'}


def has_material_contrast(envelopes):
    return any(material.get('applications') for material, _, _ in envelopes) and envelopes[0] != envelopes[1]


def map_inputs(raw, data, store, catalog):
    if not isinstance(raw, dict) or 'load_scope' not in raw:
        return data, map_view(raw, data, store)
    from comparison_results import aggregate, PERIOD_MISMATCH
    scope = raw['load_scope']
    view = {k: raw.get(k) for k in ('division', 'style', 'metric')}
    if (not isinstance(scope, dict) or scope.get('basis') not in ('strict', 'inclusive')
            or view['metric'] not in ('heating', 'cooling', 'total') or data['mode'] != 'controlled'):
        raise ValueError('请选择温控负荷指标和配对口径。')
    month, site = scope.get('month'), scope.get('site')
    if type(month) is not int or not 0 <= month <= 12 or (site is not None and not isinstance(site, str)):
        raise ValueError('负荷图月份或地点无效。')
    common = data.get('common_months') or {}
    rows = {s['site_id']: s for s in data['sites']}
    if month:
        selected = next((m for m in common.get('months', []) if m['month'] == month), None)
        if data['blocked'] != [PERIOD_MISMATCH] or not selected:
            raise ValueError('请选择已核验的完整共同月份。')
        period = [month, 1, month, selected['days']]
        sites = [dict(rows[r['site_id']], **r, status='excluded' if r['reason'] else 'paired',
                      pairing_basis='未配对' if r['reason'] else '共同月份同步长配对',
                      step_waiver=None, waiver_confirmed_at='') for r in selected['sites']]
    else:
        if data['blocked']:
            raise ValueError('全时段未配对，请选择已核验的共同月份。')
        period, sites = data['period'], data['sites']
    sites = [s for s in sites if site is None or s['site_id'] == site]
    if scope['basis'] == 'strict':
        sites = [dict(s, status='excluded', reason='仅纳入严格配对') if s['pairing_basis']=='跨步长豁免' else s for s in sites]
    paired = {s['site_id'] for s in sites if s['status'] == 'paired'}
    if not paired:
        raise ValueError('所选地点、时段和口径没有已核验的负荷配对。')
    fields = ('schema','created','comparison','mode','left','right','records','step_minutes','step_label','conditioned_area_m2',
              'normalized','difference','energy_basis','research_input_notes')
    result = {k: data[k] for k in fields if k in data}
    if month:
        monthly = [dict(r, month=month) for r in selected['sites'] if r['site_id'] in paired]
    else:
        monthly = [r for r in data['monthly'] if r['site_id'] in paired]
    result.update(period=period, annual=period==[1,1,12,31], metric=view['metric'], blocked=[], sites=sites,
                  selected_sites=len(sites), paired_sites=len(paired), monthly=monthly, rooms=[],
                  classes=aggregate(sites, catalog['global_bundle']['classes']), note=data['note'],
                  source_dataset_sha256=data['dataset_sha256'], load_scope=dict(month=month, site=site, basis=scope['basis']))
    if month:
        result['source_periods'] = {k: common[k] for k in ('left_period','right_period')}
        result['note'] = '仅统计双方完整覆盖且步长相同的共同月份。' + result['note']
    result['dataset_sha256'] = digest({k:v for k,v in result.items() if k != 'created'})
    return result, view


def map_view(raw, data, store):
    if not isinstance(raw, dict):
        return raw
    if raw.get('metric') not in METRICS:
        return {k: v for k, v in raw.items() if k != '_estimate'}
    envelopes = []
    for side in ('left', 'right'):
        record, _ = store.comparison_input(data['comparison'], side)
        f = record['factors']
        envelopes.append((f['materials'], f['condition'].get('controls', []), f['condition'].get('reference_runs', [])))
    if data['mode'] != 'controlled' or data['metric'] == 'temperature' or not has_material_contrast(envelopes):
        raise ValueError('节电与运行减排地图需要围护材料有变化的温控负荷对照。')
    view = {k: raw.get(k) for k in ('division', 'style', 'metric')}
    view['_estimate'] = scenario(data, raw.get('scenario'), view)
    return view


def decimal(value):
    if re.fullmatch(r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)', value):
        n = float(value)
        if math.isfinite(n):
            return n


def scenario(data, settings, view):
    if not isinstance(settings, dict) or settings.get('basis') not in ('strict', 'inclusive'):
        raise ValueError('请选择配对口径。')
    month = settings.get('month', 0)
    if type(month) is not int or not 0 <= month <= 12:
        raise ValueError('估算月份无效。')
    scope = next((m for m in (data.get('common_months') or {}).get('months', []) if m['month'] == month), None)
    if month and not scope:
        raise ValueError('该月没有共同月份结果。')
    if not month and data['blocked']:
        raise ValueError('请选择已核验的共同月份。')
    rows = scope['sites'] if scope else data['sites']
    selected = settings.get('site') or None
    if selected is not None:
        rows = [s for s in rows if s['site_id'] == selected]
    if not rows:
        raise ValueError('没有对应地点的配对数据。')
    assumptions = settings.get('settings')
    if not isinstance(assumptions, dict) or set(assumptions).difference(s['site_id'] for s in rows):
        raise ValueError('估算参数与当前地点范围不一致。')
    points = []
    for s in rows:
        supplied = assumptions.get(s['site_id'], {})
        if not isinstance(supplied, dict):
            raise ValueError('地点参数格式无效。')
        row = {k: supplied.get(k, '') for k in ('heating', 'cooling', 'source', 'efficiency_scope', 'factor', 'region', 'year', 'factorSource')}
        if any(not isinstance(v, str) or len(v) > 240 for v in row.values()):
            raise ValueError('请核对设备系数与排放因子说明。')
        row = {k: v.strip() for k, v in row.items()}
        reason = s.get('reason') or ''
        if not month and s.get('status') != 'paired':
            reason = reason or '未配对'
        basis = '共同月份同步长配对' if month else s.get('pairing_basis')
        if settings['basis'] == 'strict' and basis == '跨步长豁免':
            reason = reason or '仅纳入严格配对'
        row.update(site_id=s['site_id'], city=s['city'], basis=basis, left_step_minutes=s.get('left_step_minutes'),
                   right_step_minutes=s.get('right_step_minutes'), electricity=None, carbon=None)
        powers = []
        for key in ('heating', 'cooling'):
            left, right = (s.get(side+'_'+key+'_kWh') for side in ('left', 'right'))
            row['left_'+key+'_kWh'], row['right_'+key+'_kWh'] = left, right
            if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in (left, right)):
                reason = reason or '缺少有效显热负荷'
                continue
            cop = decimal(row[key])
            if left == right == 0 and not row[key]:
                powers.append(0.)
            elif cop and cop > 0:
                powers.append((left-right)/cop)
            else:
                reason = reason or '需填写有效设备系数'
        if not reason and math.isfinite(sum(powers)):
            row['electricity'] = sum(powers)
        row['energy_note'] = reason or ('' if row['electricity'] is not None else '超出数值范围')
        factor = decimal(row['factor'])
        documented = row['region'] and re.fullmatch(r'[0-9]{4}', row['year']) and row['factorSource']
        if row['electricity'] is not None and factor is not None and documented:
            value = row['electricity'] * factor
            if math.isfinite(value):
                row['carbon'] = value
        row['carbon_note'] = '' if row['carbon'] is not None else row['energy_note'] or (
            '请填写有效电力排放因子' if factor is None else '请补全因子地区、年份和出处' if not documented else '超出数值范围')
        points.append(row)
    fields = METRICS if view['style'] == 'pair' else [view['metric']]
    if not any(row[f] is not None for row in points for f in fields):
        raise ValueError('没有可入图的估算值。请核对配对口径、设备系数，以及减排所需的电力因子、地区、年份和出处。')
    result = dict(dataset_sha256=data['dataset_sha256'], period=[month, 1, month, scope['days']] if month else data['period'],
                  month=month, site=selected, basis=settings['basis'], rows=points)
    result['sha256'] = digest(result)
    return result
