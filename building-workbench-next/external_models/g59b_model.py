"""Read a selected EnergyPlus input in memory. No file lookups, expansion or execution."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date

__all__ = ["parse_model"]

_MAIN = "buildingsurface:detailed"
_OPEN = "fenestrationsurface:detailed"
_IDEAL = "zonehvac:idealloadsairsystem"
_TEMPLATE = "hvactemplate:zone:idealloadsairsystem"
_DAY = "schedule:day:interval"
_WEEK = "schedule:week:daily"
_YEAR = "schedule:year"
_CTRL = "zonecontrol:thermostat"
_EMS = "energymanagementsystem:actuator"
_DUAL = "thermostatsetpoint:dualsetpoint"
_EPS = 1e-6
_MATERIAL = "roughness thickness conductivity density specific_heat thermal_absorptance solar_absorptance visible_absorptance"
# IDF field names excluding the leading name. '-' skips an uninterpreted slot.
_FIELDS = {
    "version": "version_identifier",
    "timestep": "number_of_timesteps_per_hour",
    "building": "north_axis terrain",
    "zone": "direction_of_relative_north x_origin y_origin z_origin - multiplier ceiling_height volume floor_area",
    "space": "zone_name ceiling_height volume floor_area space_type",
    "globalgeometryrules": "starting_vertex_position vertex_entry_direction coordinate_system",
    "material": _MATERIAL,
    "material:nomass": "roughness thermal_resistance thermal_absorptance solar_absorptance visible_absorptance",
    "material:airgap": "thermal_resistance",
    "windowmaterial:gas": "gas_type thickness",
    "windowmaterial:simpleglazingsystem": "u_factor solar_heat_gain_coefficient visible_transmittance",
    "windowmaterial:glazing": ("optical_data_type - thickness solar_transmittance_at_normal_incidence "
        "front_side_solar_reflectance_at_normal_incidence back_side_solar_reflectance_at_normal_incidence "
        "visible_transmittance_at_normal_incidence - - infrared_transmittance_at_normal_incidence "
        "front_side_infrared_hemispherical_emissivity back_side_infrared_hemispherical_emissivity conductivity"),
    "site:location": "latitude longitude time_zone elevation",
    "heatbalancealgorithm": "algorithm",
    "simulationcontrol": "- - - run_simulation_for_sizing_periods run_simulation_for_weather_file_run_periods",
    "runperiod": "begin_month begin_day_of_month begin_year end_month end_day_of_month end_year day_of_week_for_start_day",
    "schedule:constant": "schedule_type_limits_name hourly_value",
    "schedule:file": "schedule_type_limits_name file_name column_number rows_to_skip_at_top number_of_hours_of_data",
    "schedule:file:shading": "file_name",
    "schedule:day:hourly": "schedule_type_limits_name",
    "thermostatsetpoint:singleheating": "setpoint_temperature_schedule_name",
    "thermostatsetpoint:singlecooling": "setpoint_temperature_schedule_name",
    "thermostatsetpoint:singleheatingorcooling": "setpoint_temperature_schedule_name",
    _DUAL: "heating_setpoint_temperature_schedule_name cooling_setpoint_temperature_schedule_name",
    _CTRL: "zone_or_zonelist_name control_type_schedule_name " + " ".join(
        f"control_{n}_object_type control_{n}_name" for n in range(1, 5)),
    "zonecontrol:humidistat": "zone_name humidifying_relative_humidity_setpoint_schedule_name dehumidifying_setpoint_schedule_name",
    "zonehvac:equipmentconnections": "zone_conditioning_equipment_list_name",
    _IDEAL: ("availability_schedule_name zone_supply_air_node_name - - - - - - heating_limit - - "
             "cooling_limit - - heating_availability_schedule_name cooling_availability_schedule_name "
             "dehumidification_control_type cooling_sensible_heat_ratio - humidification_control_type"),
    _TEMPLATE: ("template_thermostat_name system_availability_schedule_name - - - - heating_limit - - "
                "cooling_limit - - heating_availability_schedule_name cooling_availability_schedule_name "
                "dehumidification_control_type cooling_sensible_heat_ratio dehumidification_setpoint "
                "humidification_control_type humidification_setpoint outdoor_air_method"),
    "hvactemplate:thermostat": ("heating_setpoint_schedule_name constant_heating_setpoint "
                               "cooling_setpoint_schedule_name constant_cooling_setpoint"),
    _EMS: "actuated_component_unique_name actuated_component_type actuated_component_control_type",
    "pythonplugin:instance": "- python_module_name plugin_class_name",
}
_UNNAMED = {"version", "timestep", "globalgeometryrules", "simulationcontrol", "heatbalancealgorithm",
            "schedule:file:shading", "pythonplugin:searchpaths"}
_COORDS = "xyz"


def _s(x):
    return x.strip() if isinstance(x, str) else ""


def _num(x, default=None):
    if x is None or x == "":
        return default
    if type(x) not in (int, float, str):
        return None
    try:
        f = float(x)
        return f if math.isfinite(f) else None
    except (OverflowError, ValueError):
        return None


def _int(x):
    v = _num(x)
    return int(v) if v is not None and v.is_integer() else None


def _reject(x):
    raise ValueError("epJSON 包含无效数值")


def _unique(pairs):
    ret = {}
    for k, v in pairs:
        if k in ret:
            raise ValueError("epJSON 存在重复键，无法唯一识别")
        ret[k] = v
    return ret


def _float(s):
    value = float(s)
    if not math.isfinite(value):
        return _reject(s)
    return value


def _text(data, filename):
    if not isinstance(data, bytes) or not isinstance(filename, str):
        raise ValueError("请提供模型字节和文件名")
    ext = filename.rpartition(".")[-1].lower()
    if ext not in ("idf", "epjson") or "." not in filename:
        raise ValueError("仅接收 .idf 或 .epJSON 文件")
    try:
        txt = data.decode("utf-8-sig")
    except UnicodeError as e:
        raise ValueError("模型文件须为 UTF-8 编码") from e
    if not txt.strip() or "\0" in txt:
        raise ValueError("文件为空或包含二进制内容")
    return txt, "IDF" if ext == "idf" else "epJSON"


def _idf_rows(txt, warn):
    # Keep original tokens for optional in-memory edits. Mask comments without
    # shifting any offsets. No macro or include expansion.
    def mask(m):
        return " " * len(m[0]) if m[0].startswith("!") else m[0]
    clean = re.sub(r'!"?[^\r\n]*|"(?:[^"\r\n]|"")*"', mask, txt)
    if re.search(r"^[ \t]*[#$]", clean, re.M):
        warn("发现宏或外部指令，未展开。受其影响的内容不确定。")
        clean = re.sub(r"^[ \t]*[#$][^\r\n]*", mask_macro, clean, flags=re.M)
    if clean.lstrip().startswith(("{", "[")):
        raise ValueError("内容与 IDF 扩展名不符")
    fields, spans, start = [], [], 0
    for m in re.finditer(r'"(?:[^"\r\n]|"")*"|[";,]', clean):
        if m[0] == '"':
            raise ValueError("IDF 引号未闭合")
        if m[0].startswith('"'):
            continue
        token = clean[start:m.start()]
        v = token.strip()
        a = start + len(token)-len(token.lstrip())
        spans.append((a, a+len(v)))
        fields.append(v[1:-1].replace('""', '"') if v.startswith('"') and v.endswith('"') else v)
        if m[0] == ";":
            if len(fields) < 2 or not fields[0]:
                warn("跳过没有对象类型或字段的片段。")
            else:
                yield fields, spans
            fields, spans = [], []
        start = m.end()
    if fields or clean[start:].strip():
        warn("末尾 IDF 对象未结束，已跳过该对象。")


def mask_macro(m):
    return " " * len(m[0])


def _idf_props(k, fields, old):
    args = fields[1:] if k in _UNNAMED else fields[2:]
    spec = _FIELDS.get(k, "")
    obj = {}
    if k in (_MAIN, _OPEN):
        if k == _MAIN:
            # Older detailed surfaces lack the Space field. When the version is
            # absent, only infer a layout if a single vertex layout is possible.
            if old is None:
                old = len(args) >= 18 and (len(args)-9)%3 == 0
            space = "" if old else "space_name "
            spec = ("surface_type construction_name zone_name " + space +
                    "outside_boundary_condition outside_boundary_condition_object sun_exposure wind_exposure - number_of_vertices")
        else:
            spec = "surface_type construction_name building_surface_name outside_boundary_condition_object - frame_and_divider_name multiplier number_of_vertices"
        obj["_xyz"] = args[len(spec.split()):]
    elif k == "construction":
        obj.update({("outside_layer" if i == 1 else f"layer_{i}"): x for i, x in enumerate(args, 1)})
    elif k == "zonelist":
        obj["zones"] = [{"zone_name": x} for x in args]
    elif k == _YEAR:
        obj["_periods"] = [args[i:i+5] for i in range(1, len(args), 5)]
    elif k == _WEEK:
        obj["_days"] = args
    elif k == _DAY or k == "schedule:compact":
        obj["_values"] = args[2:] if k == _DAY else args[1:]
    elif k == "schedule:day:hourly":
        obj.update({f"hour_{i}": x for i,x in enumerate(args[1:],1)})
    elif k == "zonehvac:equipmentlist":
        obj["equipment"] = [dict(zone_equipment_object_type=t, zone_equipment_name=args[i+1])
                            for i, t in enumerate(args[:-1]) if t.lower() == _IDEAL]
    elif k in ("zonehvac:equipmentconnections", _TEMPLATE):
        obj["zone_name"] = fields[1]
    elif k == "pythonplugin:searchpaths":
        obj["_search_paths"] = args[3:]
    elif k in ("externalinterface:functionalmockupunitimport", "externalinterface:functionalmockupunitexport"):
        obj["file_name"] = fields[1]
    if k == "runperiod" and old and len(args) < 12:
        # 9.x can also carry begin/end years, so only use pre-9 layout
        # when the day-of-week position is unambiguous.
        if len(args) >= 5 and args[4].lower() in ("sunday","monday","tuesday","wednesday","thursday","friday","saturday","useweatherfile"):
            spec = "begin_month begin_day_of_month end_month end_day_of_month day_of_week_for_start_day"
    obj.update((key, x) for key, x in zip(spec.split(), args) if key != "-" and x)
    return obj


class _Model:
    def __init__(self, data, filename):
        self.txt, self.fmt = _text(data, filename)
        self.warnings = []
        self.records = defaultdict(dict)
        self.types = {}
        self.ids = {}
        self.rows = []
        if self.fmt == "IDF":
            self.rows = list(_idf_rows(self.txt, self.warn))
            version = next((f[1] for f, _ in self.rows if f[0].lower() == "version"), "")
            v = re.match(r"^(\d+)\.(\d+)", version)
            old = (int(v[1]), int(v[2])) < (9, 6) if v else None
            for idx, (fields, _) in enumerate(self.rows):
                typ, name = fields[:2]
                k = typ.lower()
                if k not in _FIELDS and k not in (_MAIN, _OPEN, _DAY, _WEEK, _YEAR, "construction", "zonelist",
                        "zonehvac:equipmentlist", "schedule:compact", "sizingperiod:designday") and not k.startswith(
                        ("material:", "windowmaterial:", "construction:", "thermostatsetpoint:", "hvac",
                         "externalinterface", "pythonplugin:", "schedule:", "zonecontrol:", "surfaceproperty:", "energymanagementsystem:",
                         "materialproperty:", "surfacecontrol:", "fenestration", "shading:", "buildingsurface:", "zonehvac:")):
                    continue
                self.add(typ, "" if k in _UNNAMED else name, _idf_props(k, fields, old), idx)
        else:
            try:
                raw = json.loads(self.txt, object_pairs_hook=_unique, parse_constant=_reject, parse_float=_float)
            except (json.JSONDecodeError, RecursionError) as exc:
                raise ValueError("epJSON 结构无效或嵌套过深") from exc
            if not isinstance(raw, dict):
                raise ValueError("epJSON 顶层必须是对象")
            self.raw = raw
            for typ, group in raw.items():
                if typ.casefold() in self.types:
                    raise ValueError("epJSON 对象类型名称仅大小写不同，无法唯一识别")
                if not isinstance(group, dict):
                    self.warn(f"{typ[:70]} 对象集合格式无效，已跳过。")
                    continue
                for name, obj in group.items():
                    if not isinstance(obj, dict):
                        self.warn(f"{typ[:70]} 中有非对象记录，已跳过。")
                        continue
                    if any(k in obj for k in ("_xyz", "_values", "_periods", "_days", "_search_paths")):
                        raise ValueError("epJSON 含非标准的内部字段")
                    self.add(typ, name, obj, None)
        if not any(k in _FIELDS or k in (_MAIN,_OPEN,"construction") or k.startswith(("windowmaterial:","material:"))
                   for k in self.records):
            raise ValueError("未识别到 EnergyPlus 模型对象")

    def add(self, typ, name, obj, idx):
        k = typ.casefold()
        self.types.setdefault(k, typ)
        ident = name.strip().casefold()
        # Non-geometric repeated unkeyed objects are for counts only.
        if ident in self.records[k]:
            if k in ("surfaceproperty:convectioncoefficients", "pythonplugin:searchpaths", "energymanagementsystem:globalvariable",
                     "surfaceproperty:heattransferalgorithm") or not ident and k not in _UNNAMED:
                ident = f"\0{idx}"
            else:
                raise ValueError(f"{typ[:64]} 存在同名或仅大小写不同的对象，无法唯一引用")
        self.records[k][ident] = (name, obj)
        self.ids[k, name] = idx

    def warn(self, message):
        if len(self.warnings) < 80 and message not in self.warnings:
            self.warnings.append(message)

    def group(self, k):
        return self.records.get(k, {}).values()

    def find(self, k, name):
        return self.records.get(k, {}).get(_s(name).casefold(), (None, {})) if _s(name) else (None, {})

    def one(self, k):
        rows = self.records.get(k, {})
        if len(rows) != 1:
            if rows:
                self.warn(f"{k} 有多个声明，未取其中一个替代。")
            return None, {}
        return next(iter(rows.values()))


def _vertices(obj):
    n = obj.get("number_of_vertices")
    if "_xyz" in obj:
        raw = obj["_xyz"]
        if len(raw) % 3:
            return []
        points = [raw[i:i+3] for i in range(0, len(raw), 3)]
    elif isinstance(obj.get("vertices"), list):
        points = [[v.get(f"vertex_{a}_coordinate") for a in _COORDS]
                  if isinstance(v, dict) else [] for v in obj["vertices"]]
    else:
        indexes = {int(m[1]) for k in obj if (m := re.fullmatch(r"vertex_(\d{1,6})_[xyz]_coordinate", k))}
        if not indexes or len(indexes) != max(indexes) or 0 in indexes:
            return []
        points = [[obj.get(f"vertex_{i}_{a}_coordinate") for a in _COORDS]
                  for i in range(1, len(indexes)+1)]
    if (n not in (None, "") and _s(n).lower() != "autocalculate" and _int(n) != len(points)):
        return []
    xyz = [[_num(t) for t in pt] for pt in points]
    if len(xyz) < 3 or any(len(pt) != 3 or any(t is None or abs(t) > 1e12 for t in pt) for pt in xyz):
        return []
    return xyz


def _rotate(p, angle):
    # Positive EnergyPlus axes are clockwise from north.
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    x, y, z = p
    return [x*c + y*s, y*c - x*s, z]


def _world(raw, basis, bn, zone):
    if basis in ("world", "absolute"):
        return raw
    if not zone or bn is None or zone["north_deg"] is None or None in zone["origin"]:
        return []
    zn, origin = zone["north_deg"], zone["origin"]
    if any(abs(x) > 1e12 for x in origin):
        return []
    if basis != "relative":
        return raw if not any([bn, zn, *origin]) and not basis else []
    return [_rotate([v+t for v, t in zip(_rotate(p, zn), origin)], bn) for p in raw]


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _sub(a, b):
    return [x-y for x, y in zip(a, b)]


def _normal(v):
    # Area vector with local translation for large world offsets.
    if not v:
        return None, None
    p = [_sub(q, v[0]) for q in v]
    n = [0., 0., 0.]
    for a, b in zip(p, p[1:]+p[:1]):
        if math.dist(a, b) < 1e-10:
            return None, None
        for i in range(3):
            n[i] += a[i-2]*b[i-1] - a[i-1]*b[i-2]
    length = math.hypot(*n)
    if length < 1e-10:
        return None, None
    n = [x/length for x in n]
    if any(abs(_dot(q, n)) > 1e-5 for q in p):
        return None, None
    return n, length/2


def _inside(p, poly):
    x, y = p
    inside = False
    for (a, b), (c, d) in zip(poly, poly[1:]+poly[:1]):
        if min(a,c)-1e-5 <= x <= max(a,c)+1e-5 and min(b,d)-1e-5 <= y <= max(b,d)+1e-5:
            if abs((x-a)*(d-b)-(y-b)*(c-a)) <= 1e-5*math.hypot(c-a, d-b):
                return True
        if (b > y) != (d > y) and x < a + (y-b)*(c-a)/(d-b):
            inside = not inside
    return inside


def _fits(v, parent):
    wall = parent["vertices"]
    n, _ = _normal(wall)
    if not n or any(abs(_dot(_sub(p, wall[0]), n)) > 1e-5 for p in v):
        return False
    drop = max(range(3), key=lambda i: abs(n[i]))
    def flat(p):
        return p[:drop]+p[drop+1:]
    poly = list(map(flat, wall))
    return all(_inside(flat(p), poly) for p in v)


def _geometry(m, building):
    zones, spaces, surfaces = {}, [], []
    bn = building["north_deg"]
    basis = _s(building["coordinate_system"]).lower()
    order = _s(building["vertex_order"]).lower()
    if basis not in ("relative", "world", "absolute"):
        m.warn("坐标系未明确，仅在两种坐标解释完全相同时保留可定位顶点。")
    if order not in ("clockwise", "counterclockwise"):
        m.warn("未确认顶点顺序，不判断外法向及朝向。")
    for name, obj in m.group("zone"):
        z = dict(name=name, origin=[_num(obj.get(f"{a}_origin"), 0.) for a in _COORDS],
                 north_deg=_num(obj.get("direction_of_relative_north"), 0.),
                 floor=None, elevation_m=None, spaces=[], polygons=[], floor_surfaces=[],
                 multiplier=_num(obj.get("multiplier"), 1), floor_area_m2=_num(obj.get("floor_area")),
                 height_m=_num(obj.get("ceiling_height")), volume_m3=_num(obj.get("volume")),
                 projected_area_m2=None)
        zones[name] = z
        if z["multiplier"] != 1:
            m.warn("有热区倍数，几何仅按实际顶点展示，未复制房间。")
    if not zones:
        m.warn("没有可识别的热区。")
    for name, obj in m.group("space"):
        zone = m.find("zone", obj.get("zone_name"))[0]
        if zone:
            zones[zone]["spaces"].append(name)
        else:
            m.warn("部分空间缺少可确认的热区。")
        spaces.append(dict(name=name, zone=zone, space_type=_s(obj.get("space_type")) or None))
    walls, holes, floors, bad = {}, defaultdict(list), defaultdict(list), Counter()
    names = set()
    for typ in (_MAIN, _OPEN):
        opening = typ == _OPEN
        for name, obj in m.group(typ):
            if not name or name.casefold() in names:
                raise ValueError("主体面或开口为空名、重名，不能可靠关联")
            names.add(name.casefold())
            parent_name = _s(obj.get("building_surface_name")) if opening else ""
            parent = walls.get(parent_name.casefold())
            kind = _s(obj.get("surface_type"))
            if opening:
                zone = parent["zone"] if parent else None
                space = parent["space"] if parent else None
                boundary = parent["boundary"] if parent else None
            else:
                zone = m.find("zone", obj.get("zone_name"))[0]
                space_name = _s(obj.get("space_name"))
                space, ref = m.find("space", space_name)
                if space_name and (not space or m.find("zone", ref.get("zone_name"))[0] != zone):
                    space = None
                    bad["空间与热区引用不一致"] += 1
                boundary = _s(obj.get("outside_boundary_condition")) or None
            cn = _s(obj.get("construction_name"))
            cons = m.find("construction", cn)[0] or cn or None
            raw = _vertices(obj)
            v = _world(raw, basis, bn, zones.get(zone))
            n, area = _normal(v)
            problem = None
            if opening and not parent:
                problem = "父面缺失"
            elif not zone:
                problem = "热区缺失"
            elif not n:
                problem = "顶点无效、无法定位或不共面"
            elif opening and not _fits(v, parent):
                problem = "开口不在父面内或父面无法核实"
            if problem:
                bad[problem] += 1
                v, n, area = [], None, None
            if order == "clockwise" and n:
                n = [-x for x in n]
            if order not in ("clockwise", "counterclockwise"):
                n = None
            az = None
            if n and math.hypot(*n[:2]) > _EPS:
                az = round(math.degrees(math.atan2(n[0], n[1])), 8) % 360
            tilt = math.degrees(math.acos(max(-1., min(n[2], 1.)))) if n else None
            mult = _num(obj.get("multiplier"), 1) if opening else 1
            s = dict(name=name, kind=kind or None, is_opening=opening, zone=zone, space=space,
                     construction=cons, boundary=boundary, parent=parent["name"] if parent else None,
                     parent_reference=parent_name or None,
                     boundary_object=_s(obj.get("outside_boundary_condition_object")) or None,
                     sun=_s(obj.get("sun_exposure")) or None, wind=_s(obj.get("wind_exposure")) or None,
                     multiplier=mult, vertices=v, local_vertices=raw, area_m2=area, net_area_m2=area,
                     normal=n, azimuth_deg=az, tilt_deg=tilt, openings=[], issue=problem)
            surfaces.append(s)
            if not opening:
                walls[name.casefold()] = s
                if kind.lower() == "floor" and zone:
                    floors[zone].append(s)
            elif parent:
                parent["openings"].append(name)
                holes[parent["name"]].append(s)
                if mult != 1:
                    m.warn("开口有倍数，净面积按倍数扣除，图中不推断重复位置。")
    for parent in walls.values():
        if parent["area_m2"] is None:
            continue
        cuts = holes[parent["name"]]
        if any(c["area_m2"] is None or not c["multiplier"] or c["multiplier"] < 0 for c in cuts):
            parent["net_area_m2"] = None
        else:
            net = parent["area_m2"] - sum(c["area_m2"]*c["multiplier"] for c in cuts)
            parent["net_area_m2"] = max(0., net) if net >= -_EPS else None
            if net < -_EPS:
                bad["开口面积大于父面面积"] += 1
    for s in surfaces:
        if (s["boundary"] or "").lower() == "surface":
            link = (s["boundary_object"] or "").casefold()
            kind = _OPEN if s["is_opening"] else _MAIN
            target, info = m.find(kind, link)
            if not target or _s(info.get("outside_boundary_condition_object")).casefold() != s["name"].casefold():
                bad["相邻面未双向对应"] += 1
    for z in zones.values():
        rows = floors[z["name"]]
        z["floor_surfaces"] = [s["name"] for s in rows]
        levels = [p[2] for s in rows for p in s["vertices"]]
        if not levels or any(not s["vertices"] for s in rows) or max(levels)-min(levels) > _EPS:
            bad["热区地面缺失、倾斜或跨层，未推断楼层"] += 1
            continue
        z["elevation_m"] = round(min(levels), 7)
        z["polygons"] = [[p[:2] for p in s["vertices"]] for s in rows]
        z["projected_area_m2"] = sum(s["area_m2"] for s in rows)
    levels = []
    for z in sorted((x for x in zones.values() if x["elevation_m"] is not None), key=lambda x: x["elevation_m"]):
        if not levels or z["elevation_m"] - levels[-1]["elevation_m"] > _EPS:
            levels.append(dict(index=len(levels)+1, elevation_m=z["elevation_m"], zones=[]))
        z["floor"] = levels[-1]["index"]
        levels[-1]["zones"].append(z["name"])
    for s in surfaces:
        s["floor"] = zones.get(s["zone"], {}).get("floor")
    for why, count in bad.items():
        m.warn(f"{why}（{count} 项）。")
    if not walls:
        m.warn("缺少可识别的 BuildingSurface:Detailed 主体面。")
    kinds = (set(m.records) if m.fmt=="epJSON" else {f[0].casefold() for f,_ in m.rows})
    if any(t.startswith(("wall:", "floor:", "roofceiling:", "ceiling:", "window:", "door:", "glazeddoor:", "shading:"))
           or t in ("window", "door", "glazeddoor") for t in kinds):
        m.warn("另有简化面、旧式几何或遮阳声明，未纳入详细传热面图。")
    return dict(zones=list(zones.values()), spaces=spaces, floors=levels, surfaces=surfaces)


def _envelope(m, surfaces):
    materials, constructions = [], []
    lookup, cons = {}, {}
    keys = {"thickness_m": "thickness", "conductivity_w_mk": "conductivity",
            "density_kg_m3": "density", "specific_heat_j_kgk": "specific_heat",
            "resistance_m2k_w": "thermal_resistance", "u_factor_w_m2k": "u_factor",
            "solar_absorptance": "solar_absorptance", "thermal_absorptance": "thermal_absorptance",
            "visible_absorptance": "visible_absorptance", "shgc": "solar_heat_gain_coefficient",
            "visible_transmittance": "visible_transmittance",
            "solar_transmittance_normal": "solar_transmittance_at_normal_incidence"}
    for k in m.records:
        if k != "material" and not k.startswith(("material:", "windowmaterial:")):
            continue
        for name, obj in m.group(k):
            key = name.strip().casefold()
            if key in lookup:
                raise ValueError("不同材料类型存在同名，不能唯一确定构造层")
            lookup[key] = name
            materials.append(dict(name=name, type=m.types[k], roughness=_s(obj.get("roughness")) or None,
                                  **{label: _num(obj.get(key)) for label, key in keys.items()}))
    for k in m.records:
        if k != "construction" and not k.startswith("construction:"):
            continue
        for name, obj in m.group(k):
            key = name.strip().casefold()
            if key in cons:
                raise ValueError("不同构造类型存在同名，无法确定面构造")
            cons[key] = name
            layers = []
            if k == "construction":
                numbered = {int(x[1]): _s(val) for key, val in obj.items()
                            if (x := re.fullmatch(r"layer_([2-9]|10)", key)) and _s(val)}
                numbered[1] = _s(obj.get("outside_layer"))
                if any(re.fullmatch(r"layer_[0-9]+", key) and not re.fullmatch(r"layer_([2-9]|10)", key)
                       and _s(val) for key, val in obj.items()):
                    m.warn("常规构造中存在未识别的层号。")
                for i in range(1, max(numbered)+1):
                    ref = numbered.get(i, "")
                    actual = lookup.get(ref.casefold())
                    if not actual:
                        m.warn("部分构造层缺失或材料未找到，保留原层序及引用。")
                    layers.append(actual or ref or None)
            elif k != "construction:airboundary":
                m.warn("特殊构造仅保留名称和类型，未推断材料层。")
            constructions.append(dict(name=name, type=m.types[k], layers=layers))
    for surface in surfaces:
        name = cons.get(_s(surface["construction"]).casefold())
        if name:
            surface["construction"] = name
        else:
            m.warn("部分面的构造引用未确认。")
    return dict(constructions=constructions, materials=materials)


def _list(x):
    return x if isinstance(x, list) else []


def _flag(x):
    return {"yes": True, "no": False}.get(_s(x).lower())


def _run(m):
    site, loc = m.one("site:location")
    weather = {k: _num(loc.get(k)) for k in ("latitude", "longitude", "time_zone", "elevation")}
    weather.update(name=site, epw=None)
    _, sc = m.one("simulationcontrol")
    _, ts = m.one("timestep")
    n = _int(ts.get("number_of_timesteps_per_hour"))
    if not n or n < 1 or n > 60 or 60 % n:
        m.warn("未确认有效求解步长。")
        n = None
    periods = []
    for name, obj in m.group("runperiod"):
        row = {k: _int(obj.get(k)) for k in _FIELDS["runperiod"].split()[:-1]}
        for prefix in ("begin", "end"):
            try:
                date(row[prefix+"_year"] if row[prefix+"_year"] is not None else 2000,
                     row[prefix+"_month"], row[prefix+"_day_of_month"])
            except (TypeError, OverflowError, ValueError):
                m.warn("运行时段存在不完整或无效的日期，未补足。")
        periods.append(dict(name=name, **row, day_of_week_for_start_day=_s(obj.get("day_of_week_for_start_day")) or None))
    run = _flag(sc.get("run_simulation_for_weather_file_run_periods"))
    if run is None:
        m.warn("未明确声明是否启用气象文件运行期。")
    elif not run:
        m.warn("SimulationControl 已关闭气象文件运行期。")
    elif not periods:
        m.warn("气象文件运行期开关已打开，但未找到 RunPeriod。")
    simulation = dict(periods=periods, step_minutes=60//n if n else None, steps_per_hour=n,
                      design_days=len(m.records.get("sizingperiod:designday", {})),
                      heat_balance=_s(m.one("heatbalancealgorithm")[1].get("algorithm")) or None,
                      weather_run=run, sizing_run=_flag(sc.get("run_simulation_for_sizing_periods")))
    return dict(simulation=simulation, weather=weather)


def _external(m):
    result = []
    if m.fmt=="IDF" and re.search(r"^[ \t]*[#$]",m.txt,re.M):
        result.append(dict(type="IDF macro", name=None, field="unresolved", target=None,
                           reference_sha256=None, verified=False))
    for k in m.records:
        for name, obj in m.group(k):
            fields = [(key, x) for key, x in obj.items() if key.endswith(("file_name","file_path","file_name_with_extension"))
                      or key in ("python_module_name", "csv_file_path")]
            if k == "pythonplugin:searchpaths":
                fields += [("search_path", s) for s in _list(obj.get("_search_paths"))]
                fields += [("search_path", s.get("search_path")) for s in _list(obj.get("search_paths")) if isinstance(s, dict)]
            if not fields and k.startswith(("externalinterface", "pythonplugin:instance", "schedule:file")):
                fields = [("unresolved", "")]
            for field, val in fields:
                v = _s(val)
                leaf = re.split(r"[\\/]", re.split(r"[?#]", v, 1)[0])[-1]
                result.append(dict(type=m.types[k], name=name, field=field, target=leaf[:160] or None,
                                   reference_sha256=hashlib.sha256(v.encode()).hexdigest() if v else None,
                                   verified=False))
    if result:
        m.warn("存在外部依赖，未打开文件、加载插件或验证其内容。")
    if any(k.startswith("energymanagementsystem:") for k in m.records):
        m.warn("模型含 EMS 控制，声明值可能在运行时被覆盖。")
    return result


def _constant(vals):
    vals = [_num(x) for x in vals]
    return vals[0] if vals and len(set(vals)) == 1 else None


def _schedules(m):
    # Only claim a single value for verifiably constant declarations.
    acts = {_s(o.get("actuated_component_unique_name")).casefold()
            for _, o in m.group(_EMS) if "schedule" in _s(o.get("actuated_component_type")).lower()}
    days, weeks, sched = {}, {}, {}
    def put(store, name, k, value):
        key = name.strip().casefold()
        if key in store:
            m.warn("有重名日程，未推断其设定值。")
            store[key] = dict(name=name, type=None, value=None, actuated=None)
        else:
            store[key] = dict(name=name, type=m.types[k], value=None if key in acts else value, actuated=key in acts)
    def val(store, name):
        return store.get(_s(name).casefold(), {}).get("value")
    for k in (_DAY, "schedule:day:hourly"):
        for name, o in m.group(k):
            if k == _DAY:
                raw = o.get("_values")
                if raw is None:
                    raw = [x for v in _list(o.get("data")) if isinstance(v, dict) for x in (v.get("time"),v.get("value_until_time"))]
                raw = _list(raw)
                v = _constant(raw[1::2]) if len(raw)>=2 and len(raw)%2 == 0 and raw[-2]=="24:00" else None
            else:
                v = _constant([o.get(f"hour_{i}") for i in range(1,25)])
            put(days, name, k, v)
    for name, o in m.group(_WEEK):
        refs = _list(o.get("_days")) if "_days" in o else [v for key,v in o.items() if key.endswith("_schedule_day_name")]
        v = _constant(val(days,x) for x in refs) if len(refs)==12 else None
        put(weeks, name, _WEEK, v)
    for k in m.records:
        if not k.startswith("schedule:") or k.startswith(("schedule:day:", "schedule:week:")):
            continue
        for name, o in m.group(k):
            v = None
            if k == "schedule:constant":
                v = _num(o.get("hourly_value"))
            elif k == "schedule:compact":
                data = _list(o.get("_values")) or [row.get("field") for row in _list(o.get("data")) if isinstance(row, dict)]
                if len(data)==4 and [re.sub(r"\s", "", _s(x).lower()) for x in data[:3]] == ["through:12/31","for:alldays","until:24:00"]:
                    v = _num(data[3])
            elif k == _YEAR:
                periods = _list(o.get("_periods")) or [[r.get(x) for x in ("schedule_week_name","start_month","start_day","end_month","end_day")]
                                                       for r in _list(o.get("schedule_weeks")) if isinstance(r,dict)]
                if len(periods)==1 and isinstance(periods[0], list) and [_int(x) for x in periods[0][1:]]==[1,1,12,31]:
                    v = val(weeks,periods[0][0])
            put(sched, name, k, v)
    return sched


def _controls(m, zones):
    sched = _schedules(m)
    def link(o, key):
        ref = _s(o.get(key))
        a = sched.get(ref.casefold())
        if ref and not a:
            m.warn("部分控制日程未找到，未补设定值。")
        return (a["name"], a["value"]) if a else (ref or None, None)
    def zone_of(ref):
        return m.find("zone", ref)[0]
    systems, hums = defaultdict(list), defaultdict(list)
    def system(z, k, name, obj):
        if not z:
            m.warn("部分空调设备未能对应到热区。")
            return
        available, value = link(obj,"system_availability_schedule_name" if k==_TEMPLATE else "availability_schedule_name")
        systems[z].append(dict(name=name, type=m.types[k], availability_schedule=available,
                               availability_value=value, dehumidification=_s(obj.get("dehumidification_control_type")) or None,
                               humidification=_s(obj.get("humidification_control_type")) or None,
                               dehumidification_setpoint=_num(obj.get("dehumidification_setpoint")),
                               heating_availability_schedule=link(obj,"heating_availability_schedule_name")[0],
                               cooling_availability_schedule=link(obj,"cooling_availability_schedule_name")[0]))
    for _, o in m.group("zonehvac:equipmentconnections"):
        z = zone_of(o.get("zone_name"))
        eq, lst = m.find("zonehvac:equipmentlist", o.get("zone_conditioning_equipment_list_name"))
        if not eq:
            m.warn("热区设备清单缺失。")
        for e in _list(lst.get("equipment")):
            if not isinstance(e,dict) or _s(e.get("zone_equipment_object_type")).lower()!=_IDEAL:
                continue
            name, obj = m.find(_IDEAL,e.get("zone_equipment_name"))
            if name:
                system(z,_IDEAL,name,obj)
            else:
                m.warn("部分理想空调设备未找到。")
    for name, o in m.group(_TEMPLATE):
        system(zone_of(o.get("zone_name")), _TEMPLATE, name, o)
    for name, o in m.group("zonecontrol:humidistat"):
        z = zone_of(o.get("zone_name"))
        if z is None:
            m.warn("湿度控制器的热区未找到。")
            continue
        deh, value = link(o,"dehumidifying_setpoint_schedule_name")
        variable = _s(o.get("control_variable")) or "RelativeHumidity"
        if variable.lower()=="relativehumidity" and value is not None and not 0 <= value <= 100:
            value = None
            m.warn("相对湿度目标超出百分比范围，未采用。")
        hums[z].append(dict(name=name, variable=variable, schedule=deh,
                            rh_max_pct=value if variable.lower()=="relativehumidity" else None))
    by_zone = {}
    for z in zones:
        key = z["name"]
        h = hums[key]
        sys = systems[key]
        linked = any(_s(s["dehumidification"]).lower()=="humidistat" for s in sys)
        if len(h)>1 or linked and not h:
            m.warn("有热区除湿控制器缺失或不唯一，未推断目标。")
        z.update(controls=[], systems=sys, humidistats=h, humidistat_linked=linked and len(h)==1,
                 rh_max_pct=h[0]["rh_max_pct"] if len(h)==1 and linked else None)
        by_zone[key] = z
    rows = []
    def add(name, z, mode, mode_value, pts, dynamic):
        if z not in by_zone:
            m.warn("温控器缺少可确认的热区。")
            return
        target = by_zone[z]
        row = dict(name=name, zone=z, control_schedule=mode, control_value=mode_value,
                   setpoints=pts, dynamic=dynamic, systems=systems[z], humidistats=hums[z],
                   humidistat_linked=target["humidistat_linked"], rh_max_pct=target["rh_max_pct"])
        for kind in ("heating","cooling"):
            for suffix in ("_schedule","_c"):
                key = kind+suffix
                vals = {p.get(key) for p in pts if p.get(kind+"_declared")}
                row[key] = vals.pop() if len(vals)==1 else None
        target["controls"].append(name)
        rows.append(row)
    for name,o in m.group(_CTRL):
        ref = o.get("zone_or_zonelist_name")
        z = zone_of(ref)
        group, members = m.find("zonelist",ref)
        if group and z:
            m.warn("热区和热区组同名，未推断温控范围。")
            continue
        targets = [z] if not group else [zone_of(x.get("zone_name")) for x in _list(members.get("zones")) if isinstance(x,dict)]
        mode, mode_value = link(o,"control_type_schedule_name")
        dynamic = mode_value is None
        if not mode or not targets:
            m.warn("温控范围或控制类型日程不完整。")
        pts = []
        for i in range(1,5):
            typ = _s(o.get(f"control_{i}_object_type"))
            t = typ.lower()
            ref = _s(o.get(f"control_{i}_name"))
            if not typ and not ref:
                continue
            actual, obj = m.find(t,ref)
            pt = dict(type=typ, name=actual or ref, resolved=bool(actual))
            if not actual or not t.startswith("thermostatsetpoint:") or t not in _FIELDS:
                m.warn("温控设定对象缺失或类型未支持。")
                dynamic = True
            else:
                for kind in ("heating","cooling"):
                    if t==_DUAL or t.endswith("single"+kind) or t.endswith("singleheatingorcooling"):
                        k = (kind+"_" if t==_DUAL else "")+"setpoint_temperature_schedule_name"
                        pt[kind+"_declared"] = True
                        pt[kind+"_schedule"],pt[kind+"_c"] = link(obj,k)
                        dynamic |= pt[kind+"_c"] is None
            pts.append(pt)
        if not pts:
            m.warn("温控器缺少可识别的设定点。")
        for zone in dict.fromkeys(targets):
            add(name,zone,mode,mode_value,pts,dynamic)
    for _, o in m.group(_TEMPLATE):
        if not _s(o.get("template_thermostat_name")):
            continue
        name, obj = m.find("hvactemplate:thermostat",o.get("template_thermostat_name"))
        if not name:
            m.warn("模板引用的温控器未找到。")
            continue
        pt = dict(name=name, type=m.types["hvactemplate:thermostat"], resolved=True)
        dynamic=False
        for kind in ("heating","cooling"):
            ref,value = link(obj,kind+"_setpoint_schedule_name")
            if not ref:
                value=_num(obj.get("constant_"+kind+"_setpoint"))
            pt[kind+"_declared"]=bool(ref or value is not None)
            pt[kind+"_schedule"],pt[kind+"_c"]=ref,value
            dynamic |= bool(ref and value is None)
        add(name,zone_of(o.get("zone_name")),None,None,[pt],dynamic)
    if any(len(z["controls"])>1 for z in zones):
        m.warn("部分热区对应多个温控声明，未选定优先级。")
    return dict(controls=rows, schedules=list(sched.values()))


def parse_model(data: bytes, filename: str) -> dict:
    """Read declarations. No execution, file resolution, inferred EPW or simulated values."""
    m = _Model(data,filename)
    version = _s(m.one("version")[1].get("version_identifier")) or None
    name, obj = m.one("building")
    _, rules = m.one("globalgeometryrules")
    building = dict(name=name, north_deg=_num(obj.get("north_axis"),0.),
                    coordinate_system=_s(rules.get("coordinate_system")) or None,
                    vertex_order=_s(rules.get("vertex_entry_direction")) or None,
                    starting_vertex=_s(rules.get("starting_vertex_position")) or None)
    if not version or not name:
        m.warn("版本或建筑名不完整。")
    geom = _geometry(m,building)
    env = _envelope(m,geom["surfaces"])
    ctrl = _controls(m,geom["zones"])
    run = _run(m)
    refs = _external(m)
    counts = {key:len(rows) for key,rows in {**geom, **env, **ctrl}.items()}
    counts.update(openings=len(m.group(_OPEN)), main_surfaces=len(m.group(_MAIN)),
                  external_references=len(refs), humidistats=len(m.group("zonecontrol:humidistat")))
    return dict(format=m.fmt, version=version, name=name, sha256=hashlib.sha256(data).hexdigest(),
                building=building, counts=counts, warnings=m.warnings, external_references=refs,
                limitations=["仅识别详细传热面和详细开口。楼层按热区水平地面标高分组，未核实建筑楼层命名或几何闭合。",
                             "温湿度为输入声明。日程未完全展开，未模拟实际启停、设备能力或目标达成情况。",
                             "地点名称及坐标来自模型，无法据此确认使用的气象文件。"],
                **geom, **env, **ctrl, **run)
