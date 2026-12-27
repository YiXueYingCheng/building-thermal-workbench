"""G58: change controls on a generated Workbench epJSON model, entirely in memory.

Only the room-scoped R<n> EMS + single IdealLoads template is converted.
No files are read, no calculation is started, and Output:* requests are left to
the output planner. Run on a fresh generated model before schedule sharing.
"""
from copy import deepcopy
from hashlib import sha256
import json
import math
import re

THERM = "ZoneControl:Thermostat"
HUM = "ZoneControl:Humidistat"
IDEAL = "ZoneHVAC:IdealLoadsAirSystem"
CONN = "ZoneHVAC:EquipmentConnections"
EQUIP = "ZoneHVAC:EquipmentList"
DUAL = "ThermostatSetpoint:DualSetpoint"
SINGLE = ("ThermostatSetpoint:SingleHeating", "ThermostatSetpoint:SingleCooling")
CONST = "Schedule:Constant"
EMS = "EnergyManagementSystem:"
SENSOR, ACT, PROGRAM, MANAGER, MEMORY, DIAG = (
    EMS + k for k in ("Sensor", "Actuator", "Program", "ProgramCallingManager",
                      "GlobalVariable", "OutputVariable"))
SKEY = "output_variable_or_output_meter_index_key_name"
SNAME = "output_variable_or_output_meter_name"
TARGET = "actuated_component_unique_name"
EDIT = (THERM, HUM, IDEAL, DUAL, *SINGLE, CONST, SENSOR, ACT, PROGRAM, MANAGER, MEMORY, DIAG)
SCHEDULES = (CONST, "Schedule:File", "Schedule:Compact")
ZKEY = "zone_or_zonelist_name"
INIT = "InitializeControllers"
# Accept only the known EMS program. An extra assignment could control material,
# ventilation, etc. Never delete a program solely by its name.
_LOGIC = """SET @ref = @T
SET @previous = @state
IF @available <= 0
SET @state = 0
ELSEIF (@state == 1) && (@T < (@heat - 0.01))
SET @state = 1
ELSEIF (@state == 2) && (@T > (@cool + 0.01))
SET @state = 2
ELSEIF @T < @low
SET @state = 1
ELSEIF @T > @high
SET @state = 2
ELSE
SET @state = 0
ENDIF
SET @control_act = @state
SET @enable_act = 0
IF @state > 0
SET @enable_act = 1
ENDIF"""


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _key(s):
    _check(isinstance(s, str) and s.strip(), "对象名或引用为空。")
    return s.strip().casefold()


def _hash(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def _options(opts):
    _check(isinstance(opts, dict), "控制选项须为字典。")
    extra = set(opts) - {"mode", "heating", "cooling", "humidity", "availability",
                         "zones", "conditioned_zones"}
    _check(not extra, "未知控制选项 " + str(sorted(extra)))
    mode = opts.get("mode", "legacy")
    gate = opts.get("availability", "inherit")
    heat, cool, rh = opts.get("heating", 16), opts.get("cooling", 26), opts.get("humidity")
    _check(mode in ("legacy", "dual", "natural"), "未知控制模式。")
    _check(gate in ("inherit", "always"), "可用时段必须为 inherit 或 always。")
    if mode == "dual":
        _check(_num(heat) and _num(cool) and heat < cool, "供暖下限须低于制冷上限。")
        _check(rh is None or (_num(rh) and 0 < rh <= 100), "相对湿度上限须大于 0 且不超过 100%。")
    else:
        _check(rh is None and heat in (16, None) and cool in (26, None),
               "自定义设定点或主动控湿请选 dual，原启停沿用原阈值。")
        heat = cool = None
    if mode == "natural":
        _check(gate == "inherit" and opts.get("zones", []) == [], "自然室温请从原流程整栋生成。")
    return dict(mode=mode, availability=gate, heating=heat, cooling=cool, humidity=rh)


def _index(objects):
    result = {_key(x): x for x in objects}
    _check(len(result) == len(objects), "同名对象无法唯一匹配。")
    return result


def _names(values, index):
    _check(isinstance(values, list), "房间范围须是 EnergyPlus 热区名称列表。")
    result = []
    for x in values:
        name = index.get(_key(x))
        _check(name and name not in result, "未知或重复的热区 " + str(x))
        result.append(name)
    return result


def _schedule(m, name):
    hits = [(kind, m[kind][name]) for kind in SCHEDULES if name in m.get(kind, {})]
    _check(len(hits) == 1, "日程缺失、重名或类型不支持 " + name)
    return hits[0]


def _off(kind, obj):
    # A disabled room can retain an IdealLoads object. Never turn an embedded
    # all-off availability schedule into an always-on room by accident.
    if kind == CONST:
        _check(obj.get("hourly_value") in (0, 1), "可用日程须为明确的 0/1。")
        return obj["hourly_value"] == 0
    if kind == "Schedule:Compact":
        values = [r["field"] for r in obj["data"] if ":" not in str(r["field"])]
        _check(values and all(float(x) in (0, 1) for x in values), "可用日程需要明确的 0/1 时段。")
        return all(float(x) == 0 for x in values)
    _check(obj.get("file_name"), "原可用日程缺少文件名。")
    return False  # File contents are owned by the verified source reader.


def _availability(m, p, name):
    kind, obj = _schedule(m, name)
    original = "Input_" + p + "_available"
    if name != original:
        # Schedule deduplication retains the original named object. Accept a
        # file alias only if the data source and decoding options match.
        _check(kind == "Schedule:File" and m[kind].get(original) == obj,
               p + " 可用时段未指向本房原日程或等价文件。")
    return kind, obj


def _scope(m, opts, mode):
    zones = _index(m["Zone"])
    _check(zones, "模型没有热区。")
    requested = _names(opts.get("zones", []), zones)
    if mode == "natural":
        _check(not any(m.get(k) for k in (THERM, HUM, IDEAL, CONN, EQUIP)) and
               not any(v for k, v in m.items() if k.startswith(("ZoneHVAC:", "ZoneControl:", "AirLoopHVAC"))),
               "请先按原流程生成自然室温模型，不能把温控模型直接标为自然室温。")
        return [], [], sorted(zones.values()), []
    enabled = None
    if "conditioned_zones" in opts:
        enabled = set(_names(opts["conditioned_zones"], zones))
    tmap = {}
    for name, t in m.get(THERM, {}).items():
        z = zones.get(_key(t[ZKEY]))
        _check(z and z not in tmap, "热区列表、重复温控器或热区引用不明确 " + name)
        tmap[z] = name
    connected = [zones.get(_key(c["zone_name"])) for c in m.get(CONN, {}).values()]
    _check(len(connected) == len(set(connected)) and set(connected) == set(tmap),
           "温控房与设备连接不一一对应。")
    _check(enabled is None or enabled <= set(tmap), "方案标为有空调的房间缺少温控器。")
    live = set(tmap) if enabled is None else enabled
    off = []
    for z in sorted(live):
        t = m[THERM][tmap[z]]
        prefix = t["control_type_schedule_name"].removesuffix("_control")
        s = m.get(SENSOR, {}).get(prefix + "_available")
        if s and _off(*_availability(m, prefix, s[SKEY])):
            off.append(z)
    eligible = sorted(live - set(off))
    selected = requested or eligible
    _check(selected, "没有可用的温控房间。")
    for z in selected:
        _check(z in eligible, z + " 无温控设备、已停用或日程全关，不能自动启用。")
    return [(z, tmap[z]) for z in sorted(selected)], eligible, sorted(set(zones.values()) - live), off


def _equipment(m, z):
    conn = [(k, v) for k, v in m[CONN].items() if _key(v["zone_name"]) == _key(z)]
    _check(len(conn) == 1, z + " 没有唯一设备连接。")
    cn, c = conn[0]
    name = c["zone_conditioning_equipment_list_name"]
    _check(sum(_key(v["zone_conditioning_equipment_list_name"]) == _key(name)
               for v in m[CONN].values()) == 1, z + " 与其他热区共用设备表。")
    rows = m[EQUIP][name]["equipment"]
    _check(len(rows) == 1 and rows[0]["zone_equipment_object_type"] == IDEAL,
           z + " 仅支持单一 IdealLoads 设备。")
    device = rows[0]["zone_equipment_name"]
    _check(sum(_key(r["zone_equipment_name"]) == _key(device)
               for v in m[EQUIP].values() for r in v["equipment"]
               if r["zone_equipment_object_type"] == IDEAL) == 1, z + " 设备被重复引用。")
    obj = m[IDEAL][device]
    _check(_key(obj["zone_supply_air_node_name"]) == _key(c["zone_air_inlet_node_or_nodelist_name"]),
           z + " 送风节点与设备连接不符。")
    return cn, name, device


def _normal(line):
    return " ".join(line.casefold().split())


def _calls(m, prog):
    return [manager["energyplus_model_calling_point"] for manager in m.get(MANAGER, {}).values()
            for r in manager["programs"] if _key(r["program_name"]) == _key(prog)]


def _base(m, zone, thermostat):
    cn, el, device = _equipment(m, zone)
    t, eq = m[THERM][thermostat], m[IDEAL][device]
    ctl = t["control_type_schedule_name"]
    p = ctl.removesuffix("_control")
    _check(re.fullmatch(r"R[0-9]+", p) and ctl == p + "_control" and
           eq["availability_schedule_name"] == p + "_enable", zone + " 原启停控制连接未识别。")
    _check(set(t) == {ZKEY, "control_type_schedule_name", "control_1_name", "control_2_name",
                      "control_1_object_type", "control_2_object_type"},
           zone + " 有额外温控设置，需先核对。")
    for i, kind in enumerate(SINGLE, 1):
        _check(t[f"control_{i}_object_type"] == kind, zone + " 不是原供暖和制冷单设定点。")
        sp = m[kind][t[f"control_{i}_name"]]["setpoint_temperature_schedule_name"]
        _schedule(m, sp)
    for suffix in ("control", "enable"):
        key = p + "_" + suffix
        act = m[ACT][key + "_act"]
        _check(act[TARGET] == key and act["actuated_component_type"] == CONST and
               act["actuated_component_control_type"] == "Schedule Value" and
               _schedule(m, key)[0] == CONST, zone + " 原控制执行器不匹配。")
    prog = p + "_controller"
    code = [_normal(r["program_line"]) for r in m[PROGRAM][prog]["lines"]]
    _check(code == [_normal(l.replace("@", p + "_")) for l in _LOGIC.splitlines()] and
           _calls(m, prog) == ["BeginTimestepBeforePredictor"] and
           _calls(m, INIT) == ["BeginNewEnvironment"], zone + " EMS 原启停程序或调用点有变化。")
    sensors = m[SENSOR]
    temp = sensors[p + "_T"]
    _check(_key(temp[SKEY]) == _key(zone) and temp[SNAME] == "Zone Mean Air Temperature",
           zone + " 室温传感器不匹配。")
    for role in ("heat", "cool", "high", "low", "available"):
        s = sensors[p + "_" + role]
        _check(s[SNAME] == "Schedule Value", zone + " 原控制传感器类型不匹配。")
        _schedule(m, s[SKEY])
    avail = sensors[p + "_available"][SKEY]
    kind, obj = _schedule(m, avail)
    _check(avail not in (ctl, eq["availability_schedule_name"]), zone + " 原可用时段误接启停开关。")
    return dict(zone=zone, thermostat=thermostat, connection=cn, equipment_list=el,
                system=device, prefix=p, original_program=prog, original_control=ctl,
                original_enable=eq["availability_schedule_name"], original_availability=avail,
                original_availability_type=kind, original_availability_sha256=_hash(obj),
                original_setpoints=[t["control_1_name"], t["control_2_name"]])


def _guard(m, r, old=False):
    z, p = r["zone"], r["prefix"]
    sys = m[IDEAL][r["system"]]
    targets = {_key(x) for x in (z, r["thermostat"], r["system"], sys["zone_supply_air_node_name"],
                                 r["original_control"], r["original_enable"], r["original_availability"],
                                 *r["original_setpoints"])}
    targets.update(_key(x) for k, x in r.items() if x and
                   (k.endswith("_schedule") or k in ("humidistat", "dual_setpoint")))
    skip = {p + "_control_act", p + "_enable_act"} if old else set()
    for name, obj in m.get(ACT, {}).items():
        _check(name in skip or _key(obj[TARGET]) not in targets, z + " 另有 EMS 执行器 " + name)
    for name, obj in m.get(HUM, {}).items():
        _check(_key(obj["zone_name"]) != _key(z) or name == r.get("humidistat"),
               z + " 已有湿控器。")
    for k, objs in m.items():
        if k.startswith("ZoneControl:") and k not in (THERM, HUM):
            for v in objs.values():
                _check(not any(isinstance(s, str) and _key(s) in targets for s in v.values() if s),
                       z + " 有其他区间控制 " + k)
    _check(not any(sys.get(f) for f in ("heating_availability_schedule_name",
                                         "cooling_availability_schedule_name",
                                         "availability_manager_list_name")),
           z + " 存在独立设备可用限制，不能自动覆盖。")
    if old:
        _check(sys.get("dehumidification_control_type") == "None" and
               sys.get("humidification_control_type", "None") == "None", z + " 已有湿度策略。")


def _tokens(lines):
    return {x.casefold() for row in lines
            for x in re.findall(r"[a-zA-Z][a-zA-Z0-9_]*", row["program_line"])}


def _drop_calls(m, remove):
    for name, manager in list(m[MANAGER].items()):
        keep = [row for row in manager["programs"] if row["program_name"] not in remove]
        if len(keep) != len(manager["programs"]):
            if keep:
                manager["programs"] = keep
            else:
                del m[MANAGER][name]
    for name in remove:
        del m[PROGRAM][name]


def _retire(m, rooms):
    progs = {r["original_program"] for r in rooms}
    states, acts, sensors, init, diagnostics = set(), set(), set(), set(), {}
    for r in rooms:
        p, z = r["prefix"] + "_", r["zone"]
        for role, label, x in (("state", "Mode", 0), ("previous", "Previous Mode", 0),
                               ("ref", "Reference Temperature", 20)):
            states.add(p + role)
            init.add(_normal(f"SET {p}{role} = {x}"))
            diagnostics[z + " Control " + label] = p + role
        acts.update((p + "control_act", p + "enable_act"))
        sensors.update(p + x for x in ("available", "T", "heat", "cool", "low", "high"))
    forbidden = {_key(x) for x in states | acts | progs}
    diagnostic_keys = {_key(x) for x in diagnostics}
    for name, row in m[SENSOR].items():
        _check(row.get(SNAME, "").casefold() not in diagnostic_keys,
               "其他传感器读取原启停诊断 " + name)
    lines = m[PROGRAM][INIT]["lines"]
    kept = [row for row in lines if _normal(row["program_line"]) not in init]
    _check(len(lines) - len(kept) == len(init) and
           init <= {_normal(row["program_line"]) for row in lines}, "原 EMS 初始化内容不匹配。")
    if kept:
        m[PROGRAM][INIT]["lines"] = kept
    else:
        progs.add(INIT)
        forbidden.add(_key(INIT))
    _drop_calls(m, progs)
    used = set()
    for kind in (PROGRAM, EMS + "Subroutine"):
        for name, body in m.get(kind, {}).items():
            tokens = _tokens(body["lines"])
            _check(not tokens.intersection(forbidden), "其他 EMS 程序仍依赖旧启停 " + name)
            used.update(tokens)
    for name, obj in list(m.get(DIAG, {}).items()):
        if name in diagnostics:
            _check(obj["ems_variable_name"] == diagnostics[name], "诊断量与控制变量不符 " + name)
            del m[DIAG][name]
    for kind, objs in m.items():
        if kind.startswith(EMS) and kind not in (ACT, MEMORY, SENSOR, PROGRAM, EMS+"Subroutine"):
            for name, obj in objs.items():
                refs = {_key(v) for v in obj.values() if isinstance(v, str) and v.strip()}
                if kind == MANAGER:
                    refs.update(_key(x["program_name"]) for x in obj["programs"])
                _check(not refs.intersection(forbidden), "其他 EMS 对象仍依赖旧启停 " + name)
                used.update(refs)
    retired = []
    for name, block in list(m[MEMORY].items()):
        variables = block["variables"]
        retired.extend(x["erl_variable_name"] for x in variables if x["erl_variable_name"] in states)
        block["variables"] = [x for x in variables if x["erl_variable_name"] not in states]
        if variables and not block["variables"]:
            del m[MEMORY][name]
    _check(sorted(retired) == sorted(states), "原 EMS 记忆量不完整或重复。")
    for name in acts:
        del m[ACT][name]
    for name in sensors:
        if _key(name) not in used:
            del m[SENSOR][name]
    return sorted(diagnostics)


def _constant(m, name, value):
    for k, group in m.items():
        if k.startswith("Schedule:"):
            _check(not any(_key(key) == _key(name) for key in group), "已有同名日程 " + name)
    obj = {"hourly_value": value}
    if m.get("ScheduleTypeLimits", {}).get("Any Number") == {}:
        obj["schedule_type_limits_name"] = "Any Number"
    m.setdefault(CONST, {})[name] = obj
    return name


def _insert(m, kind, name, obj):
    group = m.setdefault(kind, {})
    _check(_key(name) not in _index(group), "已有同名控制对象 " + name)
    group[name] = obj
    return name


def _wire(m, r, plan):
    p = "G58_" + r["prefix"] + "_"
    avail = r["original_availability"]
    if plan["availability"] == "always":
        avail = _constant(m, p + "Available", 1)
    r["availability_schedule"] = avail
    if plan["mode"] == "legacy":
        key = r["prefix"] + "_available"
        for kind in (PROGRAM, EMS + "Subroutine"):
            for name, obj in m.get(kind, {}).items():
                _check(name == r["original_program"] or _key(key) not in _tokens(obj["lines"]),
                       "其他程序依赖原可用时段传感器 " + name)
        m[SENSOR][key][SKEY] = avail
        return
    t, eq = m[THERM][r["thermostat"]], m[IDEAL][r["system"]]
    r["control_schedule"] = _constant(m, p + "Mode", 4)
    r["heating_schedule"] = _constant(m, p + "Lower", plan["heating"])
    r["cooling_schedule"] = _constant(m, p + "Upper", plan["cooling"])
    r["dual_setpoint"] = _insert(m, DUAL, p + "Band", dict(
        heating_setpoint_temperature_schedule_name=r["heating_schedule"],
        cooling_setpoint_temperature_schedule_name=r["cooling_schedule"]))
    t.pop("control_2_name")
    t.pop("control_2_object_type")
    t.update(control_type_schedule_name=r["control_schedule"],
             control_1_object_type=DUAL, control_1_name=r["dual_setpoint"])
    eq["availability_schedule_name"] = avail
    eq["humidification_control_type"] = "None"
    eq["dehumidification_control_type"] = "None"
    r["humidistat"] = None
    if plan["humidity"] is not None:
        r["rh_lower_schedule"] = _constant(m, p + "NoHumidification", 0)
        r["rh_upper_schedule"] = _constant(m, p + "MaxRH", plan["humidity"])
        r["humidistat"] = _insert(m, HUM, p + "Humidity", dict(
            zone_name=r["zone"], control_variable="RelativeHumidity",
            humidifying_setpoint_schedule_name=r["rh_lower_schedule"],
            dehumidifying_setpoint_schedule_name=r["rh_upper_schedule"]))
        eq["dehumidification_control_type"] = "Humidistat"


def _values(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _values(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _values(v)
    elif isinstance(obj, str):
        yield obj.strip().casefold()


def _detach(m, rooms):
    old = {r[k] for r in rooms for k in ("original_control", "original_enable")}
    for r in rooms:
        for kind, sp in zip(SINGLE, r["original_setpoints"]):
            if not any(_key(sp) in set(_values(t)) for t in m[THERM].values()):
                m[kind].pop(sp, None)
    # Neither a second controller nor an unrelated subscriber may silently
    # lose its schedule. The output planner owns explicit Schedule Value requests.
    keys = {_key(x) for x in old}
    for k, group in m.items():
        if not k.startswith("Output"):
            _check(keys.isdisjoint(_values(group)), "另有对象读取原启停日程 " + k)
    for name in old:
        del m[CONST][name]
    return sorted(old)


def obsolete_requests(model, receipt):
    """Find requests again by content after reordering; never delete by stale ID."""
    retired = {_key(n) for n in receipt["retired_output_names"]}
    gates = {_key(n) for n in receipt["retired_schedule_names"]}
    result = []
    for key, req in model.get("Output:Variable", {}).items():
        var = _key(req["variable_name"])
        if var in retired or (var == "schedule value" and
                              str(req.get("key_value", "")).strip().casefold() in gates):
            result.append(key)
    return sorted(result)


def _constant_is(m, name, value):
    k, v = _schedule(m, name)
    _check(k == CONST and _num(v.get("hourly_value")) and v["hourly_value"] == value,
           name + " 常数日程已变化。")


def _verify_room(m, r, plan):
    z, p = r["zone"], r["prefix"]
    _check(_equipment(m, z) == (r["connection"], r["equipment_list"], r["system"]),
           z + " 设备连接发生变化。")
    t, eq = m[THERM][r["thermostat"]], m[IDEAL][r["system"]]
    _check(_key(t[ZKEY]) == _key(z), z + " 温控器指向了其他热区。")
    orig = _schedule(m, r["original_availability"])
    _check(orig[0] == r["original_availability_type"] and _hash(orig[1]) == r["original_availability_sha256"],
           z + " 原可用日程已变化。")
    if plan["availability"] == "inherit":
        _check(r["original_availability"] == r["availability_schedule"], z + " 未继承原可用日程。")
    else:
        _constant_is(m, r["availability_schedule"], 1)
    legacy = plan["mode"] == "legacy"
    _guard(m, r, old=legacy)
    if legacy:
        current = _base(m, z, r["thermostat"])
        _check(current["original_availability"] == r["availability_schedule"] and
               current["original_program"] == r["original_program"], z + " 启停传感器未接入。")
        return
    _check(t == {ZKEY: z, "control_type_schedule_name": r["control_schedule"],
                 "control_1_object_type": DUAL, "control_1_name": r["dual_setpoint"]},
           z + " 双设定点未独立接入。")
    _constant_is(m, r["control_schedule"], 4)
    band = m[DUAL][r["dual_setpoint"]]
    for side in ("heating", "cooling"):
        name = band[side + "_setpoint_temperature_schedule_name"]
        _check(name == r[side + "_schedule"], z + " 设定点接错。")
        _constant_is(m, name, plan[side])
    _check(eq["availability_schedule_name"] == r["availability_schedule"],
           z + " 设备可用时段接错。")
    _check(not _calls(m, r["original_program"]) and r["original_program"] not in m.get(PROGRAM, {})
           and all(p + suffix not in m.get(ACT, {}) for suffix in ("_control_act", "_enable_act"))
           and all(r[key] not in m.get(CONST, {}) for key in ("original_control", "original_enable")),
           z + " 原启停没有完全脱离。")
    humid = plan["humidity"] is not None
    _check(eq["dehumidification_control_type"] == ("Humidistat" if humid else "None") and
           eq["humidification_control_type"] == "None", z + " 湿控方式与方案不符。")
    if humid:
        h = m[HUM][r["humidistat"]]
        _check(h["zone_name"] == z and h["control_variable"] == "RelativeHumidity" and
               h["humidifying_setpoint_schedule_name"] == r["rh_lower_schedule"] and
               h["dehumidifying_setpoint_schedule_name"] == r["rh_upper_schedule"],
               z + " 湿控器未接入对应热区和上下限。")
        _constant_is(m, r["rh_lower_schedule"], 0)
        _constant_is(m, r["rh_upper_schedule"], plan["humidity"])


def _control_hash(m):
    return _hash({k: v for k, v in m.items() if v and
                  (k == "Zone" or k in EDIT or k.startswith(("ZoneControl:", EMS, "ExternalInterface")))})


def verify_control(model, receipt):
    """Read back the control graph. Does not attest to engine behaviour or file contents."""
    try:
        _check(receipt["schema"] == 1, "未知的控制核对格式。")
        _check([r["zone"] for r in receipt["rooms"]] == receipt["zones"], "温控范围与对象不符。")
        if receipt["mode"] == "natural":
            _scope(model, {}, "natural")
        for r in receipt["rooms"]:
            _verify_room(model, r, receipt)
        _check(_control_hash(model) == receipt["control_sha256"], "控制对象或调用关系在转换后有变化。")
        return True
    except (TypeError, KeyError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError("控制链或核对记录不完整 " + str(exc)) from exc


def _convert(model, opts):
    plan = _options(opts)
    _check(isinstance(model, dict), "需要 epJSON 字典。")
    _index([key for typ in SCHEDULES for key in model.get(typ, {})])
    selected, eligible, unconditioned, off = _scope(model, opts, plan["mode"])
    dual = plan["mode"] == "dual"
    changed = dual or plan["availability"] == "always"
    if changed:
        _check(not any(v for k, v in model.items() if k.startswith("ExternalInterface")),
               "存在外部执行器或接口，须先核对。")
        for inst in model.get("PythonPlugin:Instance", {}).values():
            _check((inst["python_module_name"], inst["plugin_class_name"]) ==
                   ("wb_warmup", "DailyRoomTemperatures"), "存在未核对的 Python 控制插件。")
    for kind in (*EDIT, CONN, EQUIP):
        _index(model.get(kind, {}))
    rooms = [_base(model, z, key) for z, key in selected]
    _check(len({r["prefix"] for r in rooms}) == len(rooms), "多间房引用同一启停逻辑。")
    for r in rooms:
        _guard(model, r, old=True)
    m = model.copy()
    if changed:
        # Copy only the small, editable control groups. Never deep-copy geometry,
        # large schedule files, materials, or requested output arrays.
        for k in EDIT:
            if k in m:
                m[k] = deepcopy(m[k])
    retired = _retire(m, rooms) if dual else []
    for r in rooms:
        if changed:
            _wire(m, r, plan)
        else:
            r["availability_schedule"] = r["original_availability"]
    gates = _detach(m, rooms) if dual else []
    if changed:
        for k in EDIT:
            if k in m and not m[k] and model.get(k):
                del m[k]
    plan.update(schema=1, zones=[r["zone"] for r in rooms], rooms=rooms, eligible_zones=eligible,
                unconditioned_zones=unconditioned, disabled_by_schedule=off,
                untouched_zones=sorted(set(m["Zone"]) - {r["zone"] for r in rooms}),
                eligibility_source="configuration" if "conditioned_zones" in opts else "model",
                retired_output_names=retired, retired_schedule_names=gates,
                control_sha256=_control_hash(m))
    plan["obsolete_output_requests"] = obsolete_requests(m, plan)
    plan["output_cleanup_required"] = bool(plan["obsolete_output_requests"])
    verify_control(m, plan)
    if changed:
        for k in EDIT:
            if k in m:
                if model.get(k) != m[k]:
                    model[k] = m[k]
            else:
                model.pop(k, None)
    return plan


def apply_control(model, options):
    """Update a generated model atomically; return a JSON-safe control receipt.

    options: mode=legacy|dual|natural, heating=16, cooling=26, humidity=None
    or an RH percent, availability=inherit|always, zones=[] for all eligible.
    Pass conditioned_zones from the effective room configuration when available;
    file-backed schedules are never opened here. Natural uses the upstream model.
    """
    try:
        return _convert(model, options)
    except (TypeError, KeyError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError("模型连接或选项不完整 " + str(exc)) from exc
