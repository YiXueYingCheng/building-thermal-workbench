"""Output-only budget evidence. Never an execution permit or a disk reservation.

Call measure on an already verified SQL and its actual run telemetry. Use one
machine, engine, model, site, time axis and measurement convention per pair.
"""
from math import ceil, isfinite

from output_tiers import digest, grid, require

REPORTS = ('Output:Variable', 'Output:Meter', 'Output:Meter:Cumulative')


def basis(model, case, engine_files, machine):
    grid(case, model)
    require(isinstance(machine, str) and machine.strip() and engine_files and case.get('site_id')
            and case.get('dependencies') and case.get('weather') in case['dependencies'],
            '预算缺少设备、引擎、地点或气象依赖。')
    return digest(dict(machine=machine, engine=engine_files,
                       physical={k:v for k,v in model.items() if k not in REPORTS},
                       case={k:case[k] for k in ('site_id','period','step_minutes','mode','weather','dependencies')},
                       observer=case.get('warmup_observer')))


def _positive(number):
    return type(number) in (int, float) and isfinite(number) and number > 0


def _check(sample):
    for field in ('rows', 'sql_bytes', 'run_bytes'):
        require(type(sample.get(field)) is int and sample[field] > 0, '缺少有效的输出记录数或字节数。')
    require(sample['run_bytes'] >= sample['sql_bytes'], '输出目录小于 SQL 文件。')
    for field in ('elapsed_seconds','peak_gib','peak_commit_gib','peak_run_bytes'):
        if sample.get(field) is not None:
            require(_positive(sample[field]), '实测时间或峰值无效。')
    if sample.get('peak_run_bytes') is not None:
        require(sample['peak_run_bytes'] >= sample['run_bytes'], '磁盘峰值小于终值。')


def measure(db, model, case, engine_files, *, machine, run_bytes, elapsed_seconds=None,
            peak_gib=None, peak_commit_gib=None, peak_run_bytes=None):
    """Logical SQL pages and ReportData rows; peak fields are observed, never inferred."""
    key = basis(model, case, engine_files, machine)
    pages = db.execute('PRAGMA page_count').fetchone()[0]
    page_size = db.execute('PRAGMA page_size').fetchone()[0]
    sample = dict(basis=key, model_digest=digest(model),
                  rows=db.execute('SELECT COUNT(*) FROM ReportData').fetchone()[0],
                  sql_bytes=pages * page_size, run_bytes=run_bytes, elapsed_seconds=elapsed_seconds,
                  peak_gib=peak_gib, peak_commit_gib=peak_commit_gib, peak_run_bytes=peak_run_bytes)
    _check(sample)
    return sample


def forecast(model, case, engine_files, *, machine, base, high, added_readings):
    """Two observed endpoints; interpolate only. New wildcard requests alone give no row count."""
    key = basis(model, case, engine_files, machine)
    for sample in (base, high):
        _check(sample)
        require(sample['basis'] == key, '实测条件不同，不能借用其他模型、气象、引擎、时段或设备的预算。')
    require(base['model_digest'] == digest(model) and base['model_digest'] != high['model_digest'],
            '基准请求不符或两次模型完全相同。')
    delta = high['rows'] - base['rows']
    require(delta > 0 and high['sql_bytes'] > base['sql_bytes'], '需要读数和 SQL 均增加的同条件实测。')
    require(added_readings is None or (type(added_readings) is int and added_readings >= 0),
            '新增读数必须为非负整数或未知。')
    bounded = added_readings is not None and added_readings <= delta

    def maximum(field):
        values = [r.get(field) for r in (base, high)]
        return max(values) if None not in values else None

    per_row = (high['sql_bytes'] - base['sql_bytes']) / delta
    seconds = None
    if maximum('elapsed_seconds') and high['elapsed_seconds'] > base['elapsed_seconds'] and bounded:
        seconds = base['elapsed_seconds'] + (high['elapsed_seconds']-base['elapsed_seconds'])*added_readings/delta
    sql = base['sql_bytes'] + ceil(per_row * added_readings) if bounded else None
    overhead = max(r['run_bytes'] - r['sql_bytes'] for r in (base, high))
    return dict(added_readings=added_readings, within_sample=bounded, calibration_readings=delta,
                observed_bytes_per_reading=per_row, sql_bytes=sql, run_bytes=sql+overhead if bounded else None,
                elapsed_seconds=seconds, observed_peak_gib=maximum('peak_gib'),
                observed_peak_commit_gib=maximum('peak_commit_gib'),
                observed_peak_run_bytes=maximum('peak_run_bytes'),
                note='仅在同条件的实测读数范围内插值。耗时无正增长不推算。峰值为样本观测，不能当作上限或启动许可。')
