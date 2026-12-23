"""Small, shared dictionary for original SQL readings and wall_observations requests."""
from wall_observations import METRICS

# Public keys are also the engine adapter's fields. Do not translate by substring.
_LABELS = {
    'outside': ('屋面外表面温度', 'surface', '°C', '屋面与室外接触的一侧，不能用室外气温或内表面温度替代。'),
    'inside': ('屋面内表面温度', 'surface', '°C', '屋面朝向热区的一侧，不能代替热区空气温度。'),
    'inward': ('屋面内表面导热流密度', 'surface', 'W/m²', '正值向相邻热区，负值向屋面内部。峰值取有符号的最大值。'),
    'air': ('热区平均空气温度', 'zone', '°C', '只取该屋面相邻热区的空气均温，不能代替操作温度、舒适度或整层室温。'),
}
FREQUENCIES = {'Timestep': 'Zone Timestep', 'Hourly': 'Hourly'}


def catalog():
    """Return a fresh JSON-compatible description, also used by the human view."""
    quantities = {}
    for key, (label, obj, unit, use) in _LABELS.items():
        name, sql_unit = METRICS[key]
        quantities[key] = dict(key=key, label=label, object_type=obj, sql_name=name,
                               sql_unit=sql_unit, unit=unit, statistic='Avg', meaning=use)
    return dict(schema=1, quantities=quantities, frequencies=dict(FREQUENCIES),
                focus={k: [k, 'air'] for k in quantities if k != 'air'},
                clock='模拟当地时间。每个值是左闭右开区间的均值，SQL 标记区间结束时刻。',
                difference='同日热区空气峰值区间结束时刻减去屋面指标峰值区间结束时刻，单位为分钟。')


def candidates(rows, spec, target):
    """Different objects, meters and statistics cannot stand in for a measurement."""
    records = []
    for row in rows:
        if (row['IsMeter'] or row['Name'] != spec['sql_name']
                or (row['KeyValue'] or '').casefold() != target.casefold()):
            continue
        valid = row['Type'] == spec['statistic'] and row['Units'] == spec['sql_unit']
        records.append(dict(variable=row['ReportDataDictionaryIndex'], frequency=row['ReportingFrequency'],
                            statistic=row['Type'], unit=row['Units'], valid=valid))
        if row.get('source_sql_ids'):
            records[-1]['source_sql_ids'] = row['source_sql_ids']
    return records
