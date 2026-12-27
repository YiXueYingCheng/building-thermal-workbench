"""Classify room HVAC from the executed model, never from the amount of energy."""
from collections import Counter
from component_library import verify
from g58_outputs import _IDEAL, _names, _norm, _systems


def profile(record):
    """None means this historical plan has no per-zone declaration.

    A malformed or incomplete declaration is different: do not infer that
    a room omitted from it was unconditioned.
    """
    building = record['factors']['building']
    usage = building.get('usage_profile')
    if usage is None:
        return None
    try:
        content = verify(usage, 'usage')['content']
    except (ValueError, TypeError):
        return {}
    if not isinstance(content, dict) or not isinstance(content.get('rooms'), list):
        return {}
    if content.get('building_id', building.get('id')) != building.get('id'):
        return {}
    result = {}
    for row in content['rooms']:
        if not isinstance(row, dict) or not _norm(row.get('zone')):
            return {}
        z = _norm(row['zone'])
        flag = row.get('conditioned')
        if z in result or ('hvac' in row and flag != (row['hvac'] is not None)):
            flag = None
        result[z] = flag
    return result


def _thermostats(model, zones):
    """Count thermostats without inferring an owner from an object name."""
    controls = Counter()
    lists = {_norm(k):v for k,v in model.get('ZoneList', {}).items()}
    complete = len(lists) == len(model.get('ZoneList', {}))
    for row in model.get('ZoneControl:Thermostat', {}).values():
        key = _norm(row.get('zone_or_zonelist_name'))
        if key in zones and key not in lists:
            controls[key] += 1
        elif key in lists and key not in zones:
            members = lists[key].get('zones') or []
            names = [_norm(m.get('zone_name')) for m in members if isinstance(m, dict)]
            if not names or len(names) != len(members) or not set(names) <= zones.keys():
                complete = False
            controls.update(names)
        else:
            complete = False
    return controls, complete


def classify(model, raw, configured=None, observed=()):
    """Use the same verified IdealLoads connections as the result reader.

    A missing dictionary column, a turned-off schedule and zero loads give
    no evidence that equipment is absent. A dangling link is not an absence.
    """
    zones = _names(model, 'Zone')
    units, errors = _systems(model, zones)
    declared = set(_names(model, _IDEAL))
    links = list(model.get('ZoneHVAC:EquipmentConnections', {}).values())
    connected = {_norm(x.get('zone_name')) for x in links}
    assigned = {_norm(x.get('zone_conditioning_equipment_list_name')) for x in links}
    controls, resolved = _thermostats(model, zones)
    linked = {_norm(u) for z in connected for u in units[z]}
    reported = {_norm(r.get('system')) for r in (raw.get('rooms') or []) if isinstance(r, dict)}
    reported.update(_norm(v) for v in observed)
    # An orphan system, unsupported template or unbound output could belong
    # to an otherwise bare zone. Never guess its owner.
    recognized = {'ZoneHVAC:EquipmentConnections', 'ZoneHVAC:EquipmentList', _IDEAL}
    unsupported = any(value for key,value in model.items() if key not in recognized and
                      key.startswith(('ZoneHVAC:', 'HVACTemplate:Zone:', 'ZoneControl:Thermostat:ThermalComfort',
                                      'ZoneControl:Thermostat:StagedDualSetpoint')))
    unbound = (not resolved or not connected <= zones.keys() or linked != declared or not reported <= linked
               or not set(_names(model,'ZoneHVAC:EquipmentList')) <= assigned or unsupported)
    complete = (not unbound and bool(connected) and set(controls) == connected
                and not connected.intersection(errors) and all(n == 1 for n in controls.values()))

    def state(z):
        if raw.get('mode') == 'natural':
            if z in connected or z in controls or unbound:
                return 'unknown', '自然室温算例中仍有温控器或设备连接，请核对原模型。'
            return 'unconditioned', '本次采用自然室温，空调冷热需求不适用。'
        flag = configured.get(z) if configured is not None else None
        if configured is not None and type(flag) is not bool:
            return 'unknown', '冻结方案的房间空调归属缺失或不唯一。'
        if controls[z] > 1:
            return 'unknown', '该房间绑定了多个温控器，请核对原模型。'
        if z in connected:
            if z in errors:
                return 'unknown', errors[z]
            if flag is False:
                return 'unknown', '冻结方案标为非空调房，运行模型仍连接空调设备。'
            if not controls[z] and (controls or not resolved):
                return 'unknown', '有设备连接，未能核实该房间对应的温控器。'
            if len(units[z]) > 1:
                return 'conditioned', '该房间已连接多套理想负荷系统。'
            return 'conditioned', '已核对温控器和空调设备连接。' if controls[z] else '已核对空调设备连接。'
        if controls[z] or flag is True:
            return 'unknown', '有温控器或方案标为空调房，未核到完整设备连接。'
        if unbound:
            return 'unknown', '存在未能确认归属的温控器、设备或冷热记录。'
        if flag is False:
            return 'unconditioned', '冻结方案标为非空调房，运行模型未配置温控器或空调设备。'
        if complete:
            return 'unconditioned', '已核对模型全部温控器与设备连接，该房间未配置空调。'
        return 'unknown', '缺少可核实的空调归属，不能仅凭没有读数判为非空调房。'

    return {name:state(z) for z,name in zones.items()}
