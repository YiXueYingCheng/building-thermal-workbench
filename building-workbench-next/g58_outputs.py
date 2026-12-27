"""Append or check G58 Output:Variable requests on a generated epJSON dict.

No file access or execution. A complete declaration still needs post-run SQL checks.
"""
from collections import defaultdict
import re

_OUTPUT = "Output:Variable"
_IDEAL = "ZoneHVAC:IdealLoadsAirSystem"
_RATES = {s.lower(): s for s in ("Monthly", "Daily", "Hourly", "Timestep")}
_GROUPS = ("sensible", "supply", "comfort", "actions", "roof")

# field, Chinese label, EnergyPlus name, native unit
_SENSIBLE = (
    ("zh", "房间供暖显热", "Zone Ideal Loads Zone Sensible Heating Energy", "J"),
    ("zc", "房间制冷显热", "Zone Ideal Loads Zone Sensible Cooling Energy", "J"),
)
_COMPONENTS = (
    ("sh", "送风供暖显热", "Zone Ideal Loads Supply Air Sensible Heating Energy", "J"),
    ("sc", "送风制冷显热", "Zone Ideal Loads Supply Air Sensible Cooling Energy", "J"),
    ("lh", "送风供暖潜热", "Zone Ideal Loads Supply Air Latent Heating Energy", "J"),
    ("lc", "送风制冷潜热", "Zone Ideal Loads Supply Air Latent Cooling Energy", "J"),
)
_SUPPLY = _COMPONENTS + (
    ("th", "送风总热量", "Zone Ideal Loads Supply Air Total Heating Energy", "J"),
    ("tc", "送风总冷量", "Zone Ideal Loads Supply Air Total Cooling Energy", "J"),
)
_TEMP = ("t", "室内空气温度", "Zone Mean Air Temperature", "C")
_COMFORT = (
    _TEMP,
    ("rh", "室内相对湿度", "Zone Air Relative Humidity", "%"),
    ("w", "空气含湿量", "Zone Mean Air Humidity Ratio", "kgWater/kgDryAir"),
)
_FACES = (
    ("outside", "外表面温度", "Surface Outside Face Temperature", "C"),
    ("inside", "内表面温度", "Surface Inside Face Temperature", "C"),
    ("inward", "内表面导热流密度", "Surface Inside Face Conduction Heat Transfer Rate per Area", "W/m2"),
)


def _norm(value):
    return value.strip().casefold() if isinstance(value, str) else ""


def _objects(model, kind):
    rows = model.get(kind, {})
    if not isinstance(rows, dict) or not all(isinstance(r, dict) for r in rows.values()):
        raise ValueError(f"{kind} 应为具名对象表。")
    return rows


def _names(model, kind):
    lookup = {}
    for name in _objects(model, kind):
        token = _norm(name)
        if not token or token == "*" or token in lookup:
            raise ValueError(f"{kind} 对象名为空、为通配符或忽略大小写后重复。")
        lookup[token] = name
    return lookup


def _options(options):
    if not isinstance(options, dict) or options.keys() - {"frequencies", "zones", "surfaces"}:
        raise ValueError("请只传入 frequencies、zones 和 surfaces。")
    freqs = options.get("frequencies")
    if not isinstance(freqs, dict) or freqs.keys() - set(_GROUPS):
        raise ValueError("frequencies 只接受 " + "、".join(_GROUPS) + "。")
    rates = {}
    for k, v in freqs.items():
        if _norm(v) not in _RATES:
            raise ValueError(f"{k} 请选 Monthly、Daily、Hourly 或 Timestep。")
        rates[k] = _RATES[_norm(v)]

    def selection(key):
        values = options.get(key, [])
        if not isinstance(values, list) or any(_norm(v) in ("", "*") for v in values):
            raise ValueError(f"{key} 应为名称数组，不能含空名或通配符。")
        return list({_norm(v): v.strip() for v in values}.values())

    return rates, selection("zones"), selection("surfaces")


def _systems(model, zones):
    """Resolve units via the zone equipment list, never from name similarity."""
    lists = _names(model, "ZoneHVAC:EquipmentList")
    systems = _names(model, _IDEAL)
    owners, units, errors = defaultdict(list), defaultdict(list), {}
    links = set()
    for row in _objects(model, "ZoneHVAC:EquipmentConnections").values():
        z = _norm(row.get("zone_name"))
        if z in links:
            errors[z] = "同一热区有多条设备连接，须核清归属。"
        links.add(z)
        name = lists.get(_norm(row.get("zone_conditioning_equipment_list_name")))
        if not name:
            errors[z] = "热区引用的设备清单不存在。"
            continue
        for eq in model["ZoneHVAC:EquipmentList"][name].get("equipment", []):
            if _norm(eq.get("zone_equipment_object_type")) != _IDEAL.casefold():
                continue
            unit = systems.get(_norm(eq.get("zone_equipment_name")))
            if not unit:
                errors[z] = "设备清单引用的理想负荷系统不存在。"
                continue
            owners[unit].append(z)
            units[z].append(unit)
    for group in owners.values():
        if len(group) > 1:
            for z in group:
                errors[z] = "理想负荷系统重复挂接，无法唯一归属。"
    for z in zones:
        if not units[z]:
            errors.setdefault(z, "未找到已连接的理想负荷系统。模板须展开才能核对设备键。")
    return units, errors


def _commands(model):
    """Recognize the workbench's explicit EMS mode, not a guessed on/off value.

    Follow a called program's direct assignment to the thermostat control schedule.
    Nonstandard controllers can still record their delivered outputs.
    """
    exports = _names(model, "EnergyManagementSystem:OutputVariable")
    if not exports:
        return {}
    programs = _names(model, "EnergyManagementSystem:Program")
    controls = defaultdict(list)
    for stat in _objects(model, "ZoneControl:Thermostat").values():
        controls[_norm(stat.get("zone_or_zonelist_name"))].append(
            _norm(stat.get("control_type_schedule_name")))
    schedules = {_norm(k): _names(model, k) for k in model if k.startswith("Schedule:")}
    actuators = defaultdict(list)
    for name, a in _objects(model, "EnergyManagementSystem:Actuator").items():
        target = _norm(a.get("actuated_component_unique_name"))
        kind = _norm(a.get("actuated_component_type"))
        if (_norm(a.get("actuated_component_control_type")) == "schedule value"
                and target in schedules.get(kind, {})):
            actuators[target].append(_norm(name))
    assignments = defaultdict(list)
    for mgr in _objects(model, "EnergyManagementSystem:ProgramCallingManager").values():
        before = _norm(mgr.get("energyplus_model_calling_point")) == "begintimestepbeforepredictor"
        for ref in mgr.get("programs", []):
            key = programs.get(_norm(ref.get("program_name")))
            if not key:
                continue
            written = defaultdict(list)
            for line in model["EnergyManagementSystem:Program"][key].get("lines", []):
                stmt = _norm(line.get("program_line")).split("!", 1)[0].strip()
                match = re.fullmatch(r"set\s+(\w+)\s*=\s*(.+)", stmt)
                if match:
                    written[match[1]].append(match[2])
            for target, values in written.items():
                for value in values:
                    assignments[target].append(value if before and value in written else None)
    result = {}
    for zone, targets in controls.items():
        name = exports.get(zone + " control mode")
        if not name or len(targets) != 1 or not targets[0]:
            continue
        linked = actuators[targets[0]]
        output = model["EnergyManagementSystem:OutputVariable"][name]
        state = _norm(output.get("ems_variable_name"))
        if (state and len(linked) == 1 and assignments[linked[0]] == [state]
                and _norm(output.get("type_of_data_in_variable")) == "averaged"
                and _norm(output.get("update_frequency")) == "zonetimestep"
                and not _norm(output.get("ems_program_or_subroutine_name"))):
            result[zone] = name
    return result


def _signature(key, variable, frequency):
    return _norm(key) or "*", _norm(variable), _norm(frequency) or "hourly"


def _configure(model, options, *, write, linked=False):
    if not isinstance(model, dict):
        raise ValueError("model 应为 epJSON 对象。")
    rates, selected, surfaces = _options(options)
    existing = _objects(model, _OUTPUT)
    names = {_norm(k) for k in existing}
    index = defaultdict(list)
    for uid, row in existing.items():
        key = _signature(row.get("key_value"), row.get("variable_name"), row.get("reporting_frequency"))
        index[key].append(uid)
    additions, seen = {}, {}
    items, missing, warnings = [], [], []
    seq = 0

    def gap(group, reason, **fields):
        missing.append(dict(group=group, reporting_frequency=rates[group], reason=reason, **fields))

    def request(group, spec, key, zone, surface=None, problem=None):
        nonlocal seq
        field, label, variable, unit = spec
        frequency = rates[group]
        detail = dict(field=field, label=label, zone=zone, surface=surface, key_value=key,
                      variable_name=variable, unit=unit, statistic="Sum" if unit == "J" else "Avg")
        if problem:
            gap(group, problem, **detail)
            return
        sig = _signature(key, variable, frequency)
        if sig in seen:
            uid, row = seen[sig]
            status = "shared"
        else:
            matches = index.get(sig, []) + index.get(("*", *sig[1:]), [])
            if matches:
                if any(_norm(existing[x].get("schedule_name")) for x in matches):
                    gap(group, "已有同频请求按日程筛选，无法确认全时段覆盖。", **detail,
                        existing_ids=matches)
                    return
                if len(matches) > 1:
                    warnings.append(f"{key} · {variable} · {frequency} 已有多个覆盖请求，原样保留，须核对结果字典。")
                uid, status = matches[0], "reused"
                row = existing[uid]
            elif not write:
                gap(group, "未找到覆盖此对象和频率的输出请求。", **detail)
                return
            else:
                while True:
                    seq += 1
                    uid = f"G58_Output_{seq}"
                    if _norm(uid) not in names:
                        break
                status = "added"
                row = dict(key_value=key, variable_name=variable, reporting_frequency=frequency)
                additions[uid] = row
            seen[sig] = uid, row
        items.append(dict(group=group, reporting_frequency=frequency, **detail,
                          status=status, output_id=uid, request=dict(row)))

    zones = _names(model, "Zone") if rates else {}
    targets = selected or list(zones.values())
    units, errors = _systems(model, zones) if rates.keys() & {"sensible", "supply", "actions"} else ({}, {})
    commands = _commands(model) if rates.get("actions") == "Timestep" else {}
    for group in ("sensible", "supply", "comfort", "actions"):
        if group not in rates:
            continue
        if linked and group in ('comfort','actions'):
            request(group, ('drybulb','室外干球温度','Site Outdoor Air Drybulb Temperature','C'), 'Environment', '')
        if not targets:
            gap(group, "模型未声明热区。")
        for label in targets:
            z = _norm(label)
            zone = zones.get(z)
            if not zone:
                gap(group, "找不到指定热区。", zone=label)
                continue
            if group == "comfort":
                for spec in _COMFORT:
                    request(group, spec, zone, zone)
                continue
            if group == "actions":
                if linked:request(group, _TEMP, zone, zone)
                mode = commands.get(z)
                if mode:
                    request(group, ("command", "温控模式指令", mode, ""), "EMS", zone)
                else:
                    reason = ("模式平均值无法还原启停，请改用 Timestep 核对控制指令。"
                              if rates[group] != "Timestep" else
                              "未核实此热区的逐步 EMS 控制指令，不能用冷热出力推断启停。")
                    gap(group, reason, zone=zone, field="command", label="温控模式指令")
            specs = {"sensible": _SENSIBLE, "supply": _SUPPLY, "actions": _COMPONENTS}[group]
            for unit in ([None] if z in errors else units[z]):
                for spec in specs:
                    request(group, spec, unit, zone, problem=errors.get(z))

    if "roof" in rates:
        if not surfaces:
            gap("roof", "请指定室外屋面或外墙，未自动展开为所有表面。")
        faces = _names(model, "BuildingSurface:Detailed")
        spaces = _names(model, "Space")
        for label in surfaces:
            name = faces.get(_norm(label))
            if not name:
                gap("roof", "找不到指定建筑表面。", surface=label)
                continue
            obj = model["BuildingSurface:Detailed"][name]
            if (_norm(obj.get("surface_type")) not in ("wall", "roof")
                    or _norm(obj.get("outside_boundary_condition")) != "outdoors"):
                gap("roof", "所选表面不是室外屋面或外墙。", surface=name)
                continue
            zone_key = _norm(obj.get("zone_name"))
            space_key = _norm(obj.get("space_name"))
            if space_key:
                space = spaces.get(space_key)
                owner = _norm(model["Space"][space].get("zone_name")) if space else ""
                if not owner or (zone_key and zone_key != owner):
                    gap("roof", "空间与表面无法对应同一热区。", surface=name)
                    continue
                zone_key = owner
            zone = zones.get(zone_key)
            if not zone:
                gap("roof", "无法核实表面的相邻热区。", surface=name)
                continue
            for spec in _FACES:
                request("roof", spec, name, zone, name)
            request("roof", _TEMP, zone, zone, name)

    if "actions" in rates:
        warnings.append("控制指令与实际送风出力分别核对。模式平均值不能还原逐次启停，显热为零也可能有潜热。")
    if rates.keys() & {"supply", "actions"}:
        warnings.append("送风侧总量包含显热和潜热，勿再叠加房间显热。能量单位 J，转 kWh 除以 3600000。")
    if additions:
        model.setdefault(_OUTPUT, {}).update(additions)
    return dict(complete=not missing, added=len(additions),
                reused=sum(x["status"] == "reused" for x in items),
                shared=sum(x["status"] == "shared" for x in items),
                items=items, missing=missing, warnings=warnings,
                note="仅核对模型输出声明。运行后仍须按实际结果字典、对象、频率和时段覆盖核验。")


def apply_outputs(model, options, *, linked=False):
    """Append configured requests, reporting missing evidence without fabricating series."""
    return _configure(model, options, write=True,linked=linked)


def verify_outputs(model, options, *, linked=False):
    """Check the same coverage without writing even one declaration."""
    return _configure(model, options, write=False,linked=linked)
