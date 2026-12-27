"""Whole-building heat and moisture components for two strictly matched results."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from comparison_results import compatible, pair_reason
from design_purpose import comparison_use
from execution_queue import bound_case
from reference_readiness import frozen_batch
from result_timeline import require
from storage_management import safe_child
from g58_check import _ABS_TOL_J
import g58_results as results


_FIELDS = ('zt', 'zc', 'ss', 'hl', 'sl', 'st')
_HEX = re.compile('[0-9a-f]{64}')


def _selection(ref):
    require(isinstance(ref, dict) and set(ref) == {'batch', 'index', 'sha'}
            and isinstance(ref['batch'], str) and re.fullmatch('batch_[0-9a-f]{32}', ref['batch'])
            and type(ref['index']) is int and ref['index'] >= 0
            and isinstance(ref['sha'], str) and _HEX.fullmatch(ref['sha']),
            '每侧须指定原批次、算例序号和结果摘要。')
    return dict(ref)


def _frozen(root, db, ref, site):
    """Check metadata before touching either large SQL. No live draft lookup."""
    batch, index = ref['batch'], ref['index']
    row = db.execute('SELECT * FROM batches WHERE id=?', (batch,)).fetchone()
    job = db.execute('SELECT * FROM jobs WHERE batch=? AND idx=?', (batch, index)).fetchone()
    require(row and job and job['status'] in ('passed', 'reused'), '算例缺失、未通过或待签收，不能用于全期分项。')
    require(job['result_sha256'] == ref['sha'], '结果摘要已变化，请重新打开对照。')
    plan, record, _ = frozen_batch(row, root)
    case = bound_case(plan, job)
    require(case['site_id'] == site and case['mode'] == 'controlled', '地点不符或并非温控结果。')
    require(sum(c['site_id'] == site and c['mode'] == 'controlled' for c in plan['cases']) == 1,
            '同一批次的地点和运行模式未能唯一定位。')
    weather = case['dependencies'].get(case['weather'])
    require(isinstance(weather, str) and _HEX.fullmatch(weather), '冻结算例缺少可核对的气象指纹。')
    step = record['numerics']['step_minutes']
    followup = plan.get('site_recalculation')
    if followup:
        require(len(plan['cases']) == 1 and followup['original_step'] == step, '地点补算未绑定原方案步长。')
        step = followup['step']
    require(type(step) is int and step == case['step_minutes'] and step > 0
            and case['period'] == record['factors']['scope']['period']
            and plan['conditioned_area_m2'] == record['factors']['building'].get('conditioned_area_m2'),
            '冻结方案与算例的时段、步长或温控面积不符。')
    return dict(ref=ref, record=record, status=job['status'], plan_sha256=row['checksum'],
                identity=job['identity'], site_id=site, mode=case['mode'], weather_sha256=weather,
                period=case['period'], step_minutes=step, physical_digest=case.get('physical_digest'))


def _strict_pair(left, right):
    require(left['site_id'] == right['site_id'], '两侧地点不一致。')
    reason = pair_reason(left, right)
    require(not reason, reason)
    a, b = left['record'], right['record']
    origins = [r.get('provenance') or {} for r in (a, b)]
    require(all(origins[0].get(k) == origins[1].get(k) for k in ('adapter', 'snapshot_id')),
            '建筑来源或基底快照不同，气象相同也不能据此严格配对。')
    issues = compatible(a, b, 'controlled', 'total')
    require(not issues, '；'.join(issues))


def _scope(root, ref, raw, meta):
    case = dict(raw, status=meta['registered_status'],
                evidence=dict(batch_id=ref['batch'], index=ref['index'], result_sha256=ref['sha'],
                              scientific_review=meta.get('review_info')))
    scope = comparison_use(root, case)
    if scope is not None:
        require(scope['eligible'], scope['reason'])
        return '原签收仅覆盖整栋全年显热，未扩大到送风显热或潜热。'
    return ''


def _side(root, frozen):
    ref, record = frozen['ref'], frozen['record']
    values, sources, missing = {}, {}, {}
    with results._source(root, **ref) as (db, env, raw, meta, model, dates, rows):
        require(meta['plan_sha256'] == frozen['plan_sha256'] and meta['identity'] == frozen['identity']
                and meta['registered_status'] == frozen['status']
                and all(raw[k] == frozen[k] for k in ('site_id', 'mode', 'period', 'step_minutes')),
                '核对期间批次或算例登记发生变化。')
        limitation = _scope(root, ref, raw, meta)
        metrics, choices = results._inventory(raw, meta, model, rows)
        reasons = {m['key']: m['reason'] for m in metrics}
        chosen = {k: choices.get((k, 'building', 'year')) for k in _FIELDS
                  if not limitation or k in ('zt', 'zc')}
        for key in _FIELDS:
            evidence = dict(frequency=None, derived=None, source_label='', formula='',
                            dictionary_ids=[], check_ids=[], reason='')
            values[key] = None
            sources[key] = evidence
            if key not in chosen:
                evidence['reason'] = limitation
            elif not chosen[key]:
                evidence['reason'] = reasons[key] or '记录未完整覆盖整栋系统和同频分项，不能汇总。'
        selected = results._selected_rows(db, env, dates, raw, meta, chosen.values())
        for key, choice in chosen.items():
            if not choice:
                continue
            evidence = sources[key]
            evidence.update({k: choice[k] for k in evidence if k in choice})
            try:
                readings = results._read(db, env, raw, meta, dates, key, choice, '', selected=selected)
                points = results._rollup(readings, 'year', key)
                require(len(points) == 1, '全期值无法唯一定位。')
                if key in ('zt', 'zc'):
                    results._checked_totals(raw, key, 'year', points)
                values[key] = points[0]['value']
            except ValueError as exc:
                evidence['reason'] = str(exc)
        missing.update({k: v['reason'] for k, v in sources.items() if v['reason']})
        owner = dict(batch=meta['source_batch'], index=meta['source_index'], sha=meta['summary_sha256'])
        return dict(name=record['name'], ref=ref, source_ref=owner, record_id=record['id'], revision=record['revision'],
                    site_id=raw['site_id'], city=raw['city'], mode=raw['mode'], period=raw['period'], days=raw['days'],
                    step_minutes=raw['step_minutes'], weather_sha256=frozen['weather_sha256'],
                    sql_sha256=meta['sql_sha256'], model_sha256=meta['model_sha256'], acceptance_note=meta['acceptance_note'],
                    unit='kWh', values=values, sources=sources, missing=missing)


def ledger(root, store, catalog, body):
    """Read the frozen versions referenced by the row, never the current mutable store."""
    require(isinstance(body, dict) and set(body) == {'left', 'right', 'site_id'}
            and isinstance(body['site_id'], str) and body['site_id'].strip(),
            '全期分项仅支持同一地点严格配对的左右两侧，不接受共同月份或步长豁免。')
    site = body['site_id']
    left, right = (_selection(body[k]) for k in ('left', 'right'))
    root = Path(root).resolve()
    try:
        queue = safe_child(root, root / 'data/execution/queue.sqlite')
        with closing(sqlite3.connect(queue.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            a, b = (_frozen(root, db, ref, site) for ref in (left, right))
        _strict_pair(a, b)
        l, r = _side(root, a), _side(root, b)
        require(l['days'] == r['days'], '实际覆盖天数不同。')
        return dict(site_id=site, unit='kWh', pairing_basis='严格配对', left=l, right=r,
                    zero_tolerance_J=_ABS_TOL_J,
                    same_physics=bool(a['physical_digest'] and a['physical_digest'] == b['physical_digest']))
    except (OSError, sqlite3.Error, KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError('无法核对全期分项的原执行、气象指纹或冻结方案。') from exc
