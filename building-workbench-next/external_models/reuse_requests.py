"""Expand a frozen output contract independently of the surviving SQL rows."""
from __future__ import annotations

import g58_check as check
from native_weather import _ZONE_PRIMARY
from .reuse_series import _FACILITY_METERS, _NATIVE_AVG


# Time.IntervalType alone cannot distinguish an HVAC substep from a zone step.
# Keep their different dictionary frequencies even when the time grids coincide.
# Output:Variable and Output:Meter both default to Hourly. The EnergyPlus
# schema explicitly identifies Environment as the same period as RunPeriod.
_RATES = {**check._FREQUENCY, 'detailed': ('HVAC System Timestep', -1),
          'environment': check._FREQUENCY['runperiod']}
_DISPLAY = {'Zone Timestep': 'Timestep', 'HVAC System Timestep': 'Detailed',
            'Run Period': 'RunPeriod'}
# Object domains are explicit. A new "Zone ..." variable may be keyed by
# equipment rather than rooms, even when its engineering units are already known.
_ROOM = {
    **_ZONE_PRIMARY,
    **{k: ('Avg', _NATIVE_AVG[k]) for k in (
        'zone predicted sensible load to setpoint heat transfer rate',
        'zone thermostat heating setpoint temperature',
        'zone thermostat cooling setpoint temperature')},
    'zone thermostat air temperature': ('Avg', 'C'),
    'zone predicted sensible load to heating setpoint heat transfer rate': ('Avg', 'W'),
    'zone predicted sensible load to cooling setpoint heat transfer rate': ('Avg', 'W'),
    'zone people latent gain energy': ('Sum', 'J'),
    'zone total internal latent gain energy': ('Sum', 'J'),
    **{f'zone {flow} mass': ('Sum', 'kg') for flow in ('ventilation', 'infiltration')},
    **{f'zone {flow} latent heat {direction} energy': ('Sum', 'J')
       for flow in ('ventilation', 'infiltration') for direction in ('gain', 'loss')},
}
_SITE = {'site outdoor air relative humidity': '%',
         'site outdoor air humidity ratio': 'kgWater/kgDryAir',
         'site outdoor air barometric pressure': 'Pa'}
_EXPLICIT_SOLAR = {'surface outside face incident solar radiation rate per area',
                   'surface outside face solar radiation heat gain rate per area'}
# A room air state and an air-system state are different measurements even
# for a building with a single room and a single ideal loads system.
_SYSTEM = {
    **{f'zone ideal loads {air} air mass flow rate': 'kg/s' for air in ('outdoor', 'supply')},
    **{f'zone ideal loads {air} air humidity ratio': 'kgWater/kgDryAir' for air in ('mixed', 'supply')},
    **{f'zone ideal loads {air} air temperature': 'C' for air in ('mixed', 'supply')},
}
_METERS = _FACILITY_METERS


def _objects(model, name):
    """Return independent object names and the required native statistic/units."""
    ems = [k for k in model.get('EnergyManagementSystem:OutputVariable', {})
           if check._norm(k) == name]
    if len(ems) > 1:
        raise ValueError('模型中有同名的 EMS 输出，无法唯一定位。')
    if name in _ROOM:
        stat, unit = _ROOM[name]
        keys, units = model.get('Zone', {}), (unit,)
    elif name in _SYSTEM:
        keys = model.get('ZoneHVAC:IdealLoadsAirSystem', {})
        stat, units = 'Avg', (_SYSTEM[name],)
    elif name in _SITE:
        keys, stat, units = ['Environment'], 'Avg', (_SITE[name],)
    elif name in _EXPLICIT_SOLAR:
        keys, stat, units = model.get('BuildingSurface:Detailed', {}), 'Avg', (_NATIVE_AVG[name],)
    else:
        try:
            keys, stat, units = check._spec(model, name)
        except ValueError:
            if ems or name == 'zone thermostat control type':
                raise
            return None  # Explicit object names alone do not establish units.
    if ems and keys != ['EMS']:
        raise ValueError('模型中的 EMS 输出与原生指标同名，无法唯一定位。')
    names = {check._norm(key) for key in keys}
    if len(names) != len(keys) or names.intersection(('', '*')):
        raise ValueError('模型中的输出对象同名或名称为空，无法唯一定位。')
    if not names:
        raise ValueError('模型中没有可独立核实的适用对象。')
    if not units or not all(isinstance(unit, str) for unit in units) or (
            ems and not any(unit.strip() for unit in units)):
        raise ValueError('未核实该指标的原始单位。')
    return names, stat, units


def requests(model):
    """Return (_requested-compatible dict, individual unresolved requests).

    Duplicate declarations and MeterFileOnly refer to one output. A schedule or
    cumulative meter with the same identity cannot prove a full interval series.
    """
    wanted, unsupported, specs = {}, {}, {}
    for group, rows in model.items():
        meter = group.startswith('Output:Meter')
        if not meter and group != 'Output:Variable':
            continue
        if not isinstance(rows, dict):
            raise ValueError('模型的输出清单不是可核对的对象表。')
        for row in rows.values():
            if not isinstance(row, dict):
                raise ValueError('模型的输出请求字段不完整。')
            label = (row.get('key_name' if meter else 'variable_name') or '').strip()
            name = check._norm(label)
            key = '' if meter else check._norm(row.get('key_value')) or '*'
            rate = check._norm(row.get('reporting_frequency')) or 'hourly'
            freq, interval = _RATES.get(rate, (rate.capitalize(), None))
            targets, reason = [key], ''
            if not name:
                reason = '输出请求缺少指标名称。'
            elif interval is None:
                reason = '未识别该请求的保存频率，不能用其他频率代替。'
            elif meter:
                if 'Cumulative' in group:
                    reason = '累计表计给出截至该时刻的总量，不能当作各区间的用量。'
                elif group not in ('Output:Meter', 'Output:Meter:MeterFileOnly') or name not in _METERS:
                    reason = '未核实该表计的原始单位或统计方式。'
                else:
                    stat, units = 'Sum', ('J',)
            elif key == '*' and name in _EXPLICIT_SOLAR:
                reason = '无法从通配请求独立确认全部适用表面，请指定表面名称。'
            else:
                if name not in specs:
                    try:
                        specs[name] = _objects(model, name)
                    except ValueError as exc:
                        specs[name] = str(exc)
                spec = specs[name]
                if spec is None:
                    reason = ('通配请求的适用对象和单位无法独立核实，不能按原库现有条目推断。'
                              if key == '*' else '未核实该指标的原始单位和统计方式。')
                elif isinstance(spec, str):
                    reason = spec
                else:
                    keys, stat, units = spec
                    if key == '*':
                        targets = sorted(keys)
                    elif key not in keys:
                        reason = '输入指定的对象不在模型的对应对象清单内。'
                    if check._norm(row.get('schedule_name')):
                        reason = '该指标按作息筛选，不能确认覆盖完整时段。'
            for obj in targets:
                token = (int(meter), name, obj, freq)
                if reason:
                    wanted.pop(token, None)
                    unsupported[token] = dict(label=label, name=name, object=obj,
                                              meter=meter, frequency=_DISPLAY.get(freq, freq),
                                              kind='missing', reason=reason)
                elif token not in unsupported:
                    wanted[token] = stat, units, interval
    return wanted, list(unsupported.values())
