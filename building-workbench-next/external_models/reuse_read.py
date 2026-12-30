"""One raw output from an already verified, pinned external source.

The service opens the package and verifies the SQL bytes before calling this
function. Read a single dictionary entry once; do not rescan the full archive,
reconstruct missing values, or aggregate to a different reporting frequency.
"""
from __future__ import annotations

from array import array
import hashlib
import re
import sys

from . import g59b_history as history
from .reuse_series import _NAMES


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _check_identity(result, proof, row):
    env = result['environment']
    item = result['series']
    source = result['source']
    sim = result['simulation']
    _require(env['id'] == proof['environment'] and env['days'] == proof['days']
             and env['step_minutes'] == proof['step_minutes']
             and all(proof[k] in (env[k], env[k+'_date']) for k in ('start', 'end'))
             and ('year' not in proof or proof['year'] == result['points'][0]['start_year'])
             and ('environment_name' not in proof or env['name'] == proof['environment_name']),
             '原库实际天气期、日历或求解步长与复用登记不一致。')
    if 'engine' in proof:
        eng = source['engine'].removeprefix('EnergyPlus, Version ').partition(', YMD=')[0]
        _require(eng == proof['engine'], '原结果的引擎版本与复用登记不一致。')
    _require(all(proof[k] == sim[field] for k,field in (
        ('simulation','id'), ('completed','Completed'),
        ('completed_successfully','CompletedSuccessfully')) if k in proof),
        '结果库的原始执行记录与复用登记不一致。')
    _require(not (sim['completed'] is True and sim['completed_successfully'] is False),
             '结果库记载原计算未成功，已停止复用。')
    _require(item['dictionary_id'] == row['id'] and item['name'] == row['name']
             and item['object'] == row['key'] and item['is_meter'] is row['meter']
             and item['stat'] == row['aggregation'] and item['unit'] == row['unit']
             and item['frequency'] == source['frequency'] == row['source_frequency']
             and _NAMES[item['grain']] == row['frequency'],
             '所选指标的对象、单位、统计方式或原始保存频率与复用登记不一致。')


def _check_values(result, proof, row):
    points = result['points']
    summary = result['summary']
    _require(type(row['count']) is int and row['expected'] == row['count'] ==
             len(points) == summary['count'] and summary['minutes'] == proof['days']*1440
             and points[-1]['simulation_day'] == proof['days'],
             '原始读数数量或时段不再完整，请重新核对来源。')
    values = array('d', (p['raw'] for p in points))
    if sys.byteorder != 'little':
        values.byteswap()
    _require(hashlib.sha256(values).hexdigest() == row['value_sha256'],
             '原始读数与核对时的逐值指纹不符，已停止复用。')
    _require(all(row['summary'].get(k) == v for k,v in summary.items()),
             '原始记录的全期汇总与复用登记不一致。')


def read_verified(db, proof, row):
    """Return native full-period points from a verified path or single-use memory DB."""
    try:
        _require(row.get('ok') is True, '该原始序列未通过可复用性核对。')
        _require(re.fullmatch('[0-9a-f]{64}', proof['sql_sha256']), '缺少原结果库指纹。')
        result = history.read_series(db, proof['environment'], row['id'], proof['start'], proof['end'])
        _check_identity(result, proof, row)
        _check_values(result, proof, row)

        # The verified-source view supplies the separate run-completion evidence.
        # Keep the original point metadata, calendar caveats and missing units.
        generic = {history._WARNING, history.completion_note([result['simulation']])}
        warnings = [w for w in result['warnings'] if w not in generic]
        if row['summary'].get('basis'):
            warnings.append(row['summary']['basis'])
        result['source'].update(sql_sha256=proof['sql_sha256'], value_sha256=row['value_sha256'])
        result.update(status='verified', history_only=False, same_source_verified=True,
                      eligible_for_reuse=True, warnings=warnings)
        return result
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError('原始数据或复用登记有缺项，请重新核对。') from exc
