"""Compare the effective constant controls of two otherwise frozen inputs.

No IDF edits. Fold only closed, uniquely reachable thermostat subgraphs.
All occupancy, equipment availability, control type, loads, design conditions,
and non-controller references are left in the ordinary input comparison.
"""
from copy import deepcopy
import math
from foundation import digest
from .native_operations import _day, _DAY_KEYS

_BAND = 'ThermostatSetpoint:DualSetpoint'
_TEMP = 'ZoneControl:Thermostat'
_RH = 'ZoneControl:Humidistat'
_C = 'Schedule:Constant'
_Y = 'Schedule:Year'
_W = 'Schedule:Week:Daily'
_D = 'Schedule:Day:Interval'
_LOW = 'heating_setpoint_temperature_schedule_name'
_HIGH = 'cooling_setpoint_temperature_schedule_name'
_WET = 'humidifying_setpoint_schedule_name'
_DRY = 'dehumidifying_setpoint_schedule_name'


def _check(condition):
    if not condition:
        raise ValueError('无法核实全部温控时段或日程另有用途。')


def _refs(node):
    if isinstance(node, str):
        yield node.strip().casefold()
    elif isinstance(node, (list, dict)):
        for value in (node.values() if isinstance(node, dict) else node):
            yield from _refs(value)


def _resolve(model, active):
    _check(not any(k.startswith(('EnergyManagementSystem:', 'PythonPlugin:', 'ExternalInterface',
                                 'Coil:UserDefined', 'PlantComponent:UserDefined')) for k in model))
    folded = deepcopy(model)
    consumed = set()

    def take(group, name):
        _check(isinstance(name, str) and name.strip())
        # Exact references, and reject ambiguous case-folded names.
        rows = model[group]
        _check(name in rows and sum(n.strip().casefold() == name.strip().casefold() for n in rows) == 1)
        consumed.add((group, name))
        return rows[name]

    def temperature(name):
        _check(sum(1 for k, values in model.items()
                   if k.startswith('Schedule:') and not k.startswith(('Schedule:Day:', 'Schedule:Week:'))
                   for n in values if n.casefold().strip() == name.casefold().strip()) == 1)
        if name in model.get(_C, {}):
            entry = take(_C, name)
            _check(set(entry) <= {'hourly_value', 'schedule_type_limits_name'})
            value = entry['hourly_value']
            _check(type(value) in (int, float) and math.isfinite(value))
            return float(value)
        year = take(_Y, name)
        span, = year['schedule_weeks']
        _check([span[x] for x in ('start_month','start_day','end_month','end_day')] == [1,1,12,31])
        week = take(_W, span['schedule_week_name'])
        _check(set(week) == set(_DAY_KEYS.values()))
        values = set()
        for ref in set(week.values()):
            take(_D, ref)
            day = _day(model, ref)
            _check(day and len(day) == 24 and all(type(x) in (int,float) and math.isfinite(x) for x in day))
            values.update(day)
        _check(len(values) == 1)
        return float(values.pop())

    bands = {}
    for name in active.intersection(model[_BAND]):
        row = take(_BAND, name)
        _check(set(row) == {_LOW, _HIGH})
        bands[name] = (temperature(row[_LOW]), temperature(row[_HIGH]))
    for row in folded[_TEMP].values():
        _check(row['control_1_object_type'] == _BAND and not row.get('control_2_name'))
        row['control_1_name'] = bands[row['control_1_name']]

    # The controller name may change. Zone, control variable, both humidity
    # bounds and all other fields must still agree exactly.
    humidifiers = {}
    for name, row in model.get(_RH, {}).items():
        take(_RH, name)
        zone = row['zone_name']
        _check(zone not in humidifiers)
        copy = humidifiers[zone] = dict(row)
        for key in (_WET, _DRY):
            _check(row[key] in model[_C])
            copy[key] = temperature(row[key])

    for group, name in consumed:
        del folded[group][name]
        if not folded[group]:
            del folded[group]
    if humidifiers:
        folded[_RH] = humidifiers
    removed = {name.strip().casefold() for group, name in consumed}
    _check(not removed.intersection(_refs(folded)))
    return folded


def equivalents(current, historical):
    """Return True only if both full input trees agree after control resolution."""
    try:
        active = {v['control_1_name'] for m in (current, historical) for v in m[_TEMP].values()}
        return bool(active) and digest(_resolve(current, active)) == digest(_resolve(historical, active))
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        return False


# The editor isolates a face by cloning its whole construction. The archived
# IDF may instead have edited a shared material in place. Compare *all* faces
# which might use those layers, retaining the full ordered stack and type.
_SURFACE = 'BuildingSurface:Detailed'
_CON = 'Construction'
_MAT = 'Material'


def _expand_layers(m, changed):
    _check(not any(k.startswith(('EnergyManagementSystem:', 'PythonPlugin:', 'ExternalInterface',
                                 'MaterialProperty:', 'ConstructionProperty:', 'SurfaceProperty:')) for k in m))
    out = deepcopy(m)
    affected = {}
    for name, row in m[_CON].items():
        if not changed.intersection(row.values()):
            continue
        fields = ['outside_layer'] + ['layer_' + str(i + 1) for i in range(1, len(row))]
        _check(set(row) == set(fields))
        # Only simple homogeneous Material layers. A referenced material
        # modifier, complex construction, or secondary name use fails closed.
        affected[name] = [(key, _MAT, m[_MAT][row[key]]) for key in fields]
        del out[_CON][name]
    _check(affected)
    for name in changed.intersection(out[_MAT]):
        del out[_MAT][name]
    for face in out[_SURFACE].values():
        name = face['construction_name']
        if name in affected:
            face['construction_name'] = affected[name]
    # Any orphan consumer (e.g. dynamic construction, door, shading control,
    # alternate-case reference) would make removing the name ambiguous.
    removed = {k.casefold().strip() for k in changed.union(affected)}
    _check(not removed.intersection(_refs(out)))
    return out


def layers(current, historical):
    """Use only for generated layer copies. Always fall back to strict matching."""
    if not any(k.startswith('NX_Envelope_') for k in current.get(_CON, {})):
        return None
    try:
        a, b = current[_MAT], historical[_MAT]
        changed = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
        if changed:
            return _expand_layers(current, changed), _expand_layers(historical, changed)
    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
        pass
    return None

