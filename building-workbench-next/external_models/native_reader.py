"""Bridge self-contained IDF/epJSON buildings to the ordinary workbench model.

convert() operates on bytes already selected by the caller. Only the registered
local dictionary is read. No file handles or runtime objects are retained.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import date
import hashlib
import json
import math
import re

from . import g59b_model as model
from . import g59c_prepare as prepare
from . import native_idf as idf

# Explicitly limit the conversion to declarative objects whose roles we preserve.
# No model-selected path, code, or external dependency is dereferenced.
_TYPES = frozenset(k.casefold() for k in """
Version Building Timestep RunPeriod RunPeriodControl:SpecialDays RunPeriodControl:DaylightSavingTime
SimulationControl HeatBalanceAlgorithm ShadowCalculation ConvergenceLimits GlobalGeometryRules
SurfaceConvectionAlgorithm:Inside SurfaceConvectionAlgorithm:Outside
ZoneAirContaminantBalance ZoneAirHeatBalanceAlgorithm ZoneCapacitanceMultiplier:ResearchSpecial
Site:Location Site:GroundReflectance Site:GroundTemperature:BuildingSurface Site:GroundTemperature:Shallow
Site:GroundTemperature:Deep Site:WaterMainsTemperature
Sizing:Parameters Sizing:Zone SizingPeriod:DesignDay
Zone ZoneList Space SpaceList BuildingSurface:Detailed FenestrationSurface:Detailed
Construction Construction:AirBoundary Material Material:NoMass Material:AirGap
WindowMaterial:Glazing WindowMaterial:SimpleGlazingSystem WindowMaterial:Gas
WindowMaterial:Blind WindowMaterial:Shade WindowProperty:FrameAndDivider
MaterialProperty:PhaseChange MaterialProperty:PhaseChangeHysteresis
MaterialProperty:VariableThermalConductivity HeatBalanceSettings:ConductionFiniteDifference
Foundation:Kiva Foundation:Kiva:Settings SurfaceProperty:ExposedFoundationPerimeter
SurfaceProperty:ConvectionCoefficients SurfaceProperty:HeatTransferAlgorithm
ScheduleTypeLimits Schedule:Constant Schedule:Day:Hourly Schedule:Day:Interval Schedule:Day:List
Schedule:Week:Daily Schedule:Week:Compact Schedule:Year Schedule:Compact
People Lights ElectricEquipment GasEquipment OtherEquipment HotWaterEquipment SteamEquipment
ZoneInfiltration:DesignFlowRate ZoneInfiltration:EffectiveLeakageArea ZoneInfiltration:FlowCoefficient
ZoneVentilation:DesignFlowRate ZoneVentilation:WindandStackOpenArea ZoneMixing ZoneCrossMixing
ZoneControl:Thermostat ZoneControl:Humidistat ThermostatSetpoint:DualSetpoint
ThermostatSetpoint:SingleHeating ThermostatSetpoint:SingleCooling ThermostatSetpoint:SingleHeatingOrCooling
HVACTemplate:Zone:IdealLoadsAirSystem HVACTemplate:Thermostat ZoneHVAC:IdealLoadsAirSystem
ZoneHVAC:EquipmentConnections ZoneHVAC:EquipmentList OutdoorAir:Node OutdoorAir:NodeList NodeList
DesignSpecification:OutdoorAir DesignSpecification:OutdoorAir:SpaceList
LifeCycleCost:Parameters LifeCycleCost:NonrecurringCost LifeCycleCost:UsePriceEscalation
LifeCycleCost:RecurringCosts LifeCycleCost:UseAdjustment
Output:JSON Output:SQLite Output:Table:Monthly Output:Table:SummaryReports
Output:Variable Output:Meter Output:Meter:MeterFileOnly Output:Meter:Cumulative Output:Meter:Cumulative:MeterFileOnly
Output:VariableDictionary Output:Constructions Output:Diagnostics Output:Surfaces:Drawing Output:Surfaces:List
OutputControl:ReportingTolerances OutputControl:Table:Style OutputControl:Files OutputControl:Timestamp
""".split())
_TPL = 'HVACTemplate:Zone:IdealLoadsAirSystem'
_SYS = 'ZoneHVAC:IdealLoadsAirSystem'
_CON = 'ZoneHVAC:EquipmentConnections'
_LST = 'ZoneHVAC:EquipmentList'
_HUM = 'ZoneControl:Humidistat'
_MAIN = 'BuildingSurface:Detailed'
_OPEN = 'FenestrationSurface:Detailed'



class ImportIssue(ValueError):
    """A readable decline with a safe dependency manifest; no absolute source paths."""
    def __init__(self, message, dependencies):
        super().__init__(message)
        self.dependencies = dependencies


def _safe_leaf(v):
    if not isinstance(v, str):
        return ''
    tail = re.split(r'[\\/]', re.split(r'[?#]',v,1)[0])[-1]
    return re.sub(r'[^\w.()+ \-]', '_', tail, flags=re.UNICODE)[:72]


def _allowed(keys, fmt, source):
    names = {k.casefold():k for k in keys if k.casefold() not in _TYPES}
    if not names:
        return
    # Inspect only field values supplied in memory. Never construct a Path from these.
    fields = {'schedule:file':(3,'file_name'), 'schedule:file:shading':(1,'file_name'),
              'pythonplugin:instance':(3,'python_module_name'),
              'construction:windowdatafile':(2,'file_name'),
              'externalinterface:functionalmockupunitimport':(1,'fmu_file_name')}
    def order(k):
        return (k not in fields, not k.startswith(('pythonplugin:', 'externalinterface')), k)
    # One pass even for a file with many distinct, unsupported object classes.
    idf_rows = defaultdict(list)
    if fmt == 'IDF':
        for row in source:
            kind = row[0].casefold()
            if kind in names:
                index = fields.get(kind, (None, None))[0]
                idf_rows[kind].append(row[index] if index and len(row) > index else '')
    summary = []
    for kind in sorted(names, key=order):
        name = names[kind]
        if fmt == 'IDF':
            values = idf_rows[kind]
        else:
            field = fields.get(kind, (None, None))[1]
            group = source[name]
            values = [obj.get(field,'') if isinstance(obj,dict) else ''
                      for obj in group.values()] if isinstance(group,dict) else []
        unique = sorted(set(filter(None, map(_safe_leaf, values))))
        summary.append(dict(type=re.sub('[^A-Za-z0-9:_-]', '_', name[:64]), count=len(values),
            unique_targets=len(unique), examples=unique[:3], opened=False))
    msg=[]
    if any(k.startswith(('pythonplugin:', 'externalinterface', 'energymanagementsystem:')) for k in names):
        msg.append('存在插件、外部接口或动态控制，不能直接移除')
    if any('file' in k for k in names):
        msg.append('依赖另附文件，当前只读取选定的模型')
    labels = [f"{row['type']} × {row['count']}" +
              (f"（如 {row['examples'][0]}）" if row['examples'] else '') for row in summary[:4]]
    msg.append('暂无法等价导入 ' + '、'.join(labels) +
               (f' 等 {len(summary)} 类对象' if len(summary)>4 else ''))
    raise ImportIssue('。'.join(msg) + '。可在外部研究库中查看原件。', summary)


def _one(m, kind):
    if len(m.get(kind, {})) != 1:
        raise ValueError(f'本次导入需要唯一的 {kind}，不会自动猜测或合并多个设置。')
    return next(iter(m[kind].values()))


def _resolve_references(m, defs):
    """Canonicalize IDF case-insensitive object references before the editor uses them."""
    refs = defaultdict(lambda: defaultdict(list))
    for k, group in m.items():
        for field in defs[k].get('name', {}).get('reference', []):
            for label in group:
                refs[field][label.casefold()].append((k, label))
    def walk(kind, values, descriptions):
        for key, value in values.items():
            spec = descriptions[key]
            if isinstance(value, list):
                for item in value:
                    walk(kind, item, spec['items']['properties'])
            options = spec.get('object_list', [])
            if not value or not options:
                continue
            if not isinstance(value, str):
                raise ValueError(kind + ' 的引用名称格式无效。')
            matches = {x for ref in options for x in refs[ref].get(value.casefold(), [])}
            if len(matches) != 1:
                raise ValueError(kind+' 的 '+key+' 无法唯一对应到已声明的对象 '+value[:55]+'。')
            values[key] = next(iter(matches))[1]
    for kind, group in m.items():
        attr = idf.props(defs[kind])
        for obj in group.values():
            walk(kind, obj, attr)



def _new(m, kind, key, value):
    group = m.setdefault(kind, {})
    if key.casefold() in {k.casefold() for k in group}:
        raise ValueError('模板展开与已有对象重名，请核对 ' + key[:56])
    group[key] = value
    return key


def _setpoint(m, name, t, side):
    schedule = t.get(side+'_setpoint_schedule_name')
    if schedule:
        return schedule
    if 'constant_'+side+'_setpoint' not in t:
        raise ValueError('温控模板缺少完整的供暖和制冷日程，未自动补值。')
    return _new(m, 'Schedule:Constant', name+' '+side, dict(hourly_value=t['constant_'+side+'_setpoint']))


def _expand_thermostat(m, zone, name, used):
    if not name:
        return
    if name not in m.get('HVACTemplate:Thermostat',{}):
        raise ValueError('找不到理想系统引用的温控模板。')
    if name not in used:
        t = m['HVACTemplate:Thermostat'][name]
        heat = _setpoint(m,name,t,'heating')
        cool = _setpoint(m,name,t,'cooling')
        mode = _new(m, 'Schedule:Constant', name+' Control Type',dict(hourly_value=4))
        setpoint = _new(m, 'ThermostatSetpoint:DualSetpoint', name+' Dual Setpoint',
            dict(heating_setpoint_temperature_schedule_name=heat,cooling_setpoint_temperature_schedule_name=cool))
        used[name] = (mode, setpoint)
    mode, setpoint = used[name]
    _new(m, 'ZoneControl:Thermostat', zone+' Thermostat', dict(zone_or_zonelist_name=zone,
         control_type_schedule_name=mode,control_1_object_type='ThermostatSetpoint:DualSetpoint',control_1_name=setpoint))


def _expand_humidity(m, zone, template, args):
    dry = template.get('dehumidification_control_type') == 'Humidistat'
    wet = template.get('humidification_control_type') == 'Humidistat'
    if not (dry or wet):
        return
    low = template.get('humidification_setpoint',args['humidification_setpoint']['default']) if wet else 0
    high = template.get('dehumidification_setpoint',args['dehumidification_setpoint']['default']) if dry else 100
    if low>high:
        raise ValueError(zone+' 的加湿目标高于除湿目标。')
    key = zone+' Humidistat'
    lo = _new(m,'Schedule:Constant',key+' Lower',dict(hourly_value=low))
    hi = _new(m,'Schedule:Constant',key+' Upper',dict(hourly_value=high))
    _new(m,_HUM,key,dict(zone_name=zone, humidifying_setpoint_schedule_name=lo,
                         dehumidifying_setpoint_schedule_name=hi, control_variable='RelativeHumidity'))


def _expand(m, defs):
    """Expand the ideal-loads template into the same three native object groups."""
    templates = m.get(_TPL)
    if not templates:
        if m.get('HVACTemplate:Thermostat'):
            raise ValueError('存在未连接的温控模板，未擅自移除。')
        return False
    if any(m.get(k) for k in (_SYS, _CON, _LST)):
        raise ValueError('理想空调模板与已有设备连接并存，需先核对各热区归属。')
    args = idf.props(defs[_TPL])
    default_fields = ('maximum_heating_supply_air_temperature','minimum_cooling_supply_air_temperature',
                      'maximum_heating_supply_air_humidity_ratio','minimum_cooling_supply_air_humidity_ratio',
                      'heating_limit','cooling_limit','dehumidification_control_type','cooling_sensible_heat_ratio',
                      'humidification_control_type','demand_controlled_ventilation_type','outdoor_air_economizer_type',
                      'heat_recovery_type','sensible_heat_recovery_effectiveness','latent_heat_recovery_effectiveness')
    defaults = {key: args[key]['default'] for key in default_fields}
    m[_CON], m[_LST], m[_SYS] = {}, {}, {}
    used = {}
    for i, template in enumerate(templates.values(), 1):
        z = template['zone_name']
        _expand_thermostat(m, z, template.get('template_thermostat_name'), used)
        if (template.get('outdoor_air_method') or 'None') != 'None' or template.get('design_specification_outdoor_air_object_name'):
            raise ValueError(z + ' 的新风量由模板计算，需提供带新风节点的展开模型。')
        _expand_humidity(m, z, template, args)
        eq = defaults.copy()
        for key, value in template.items():
            if key == 'system_availability_schedule_name':
                eq['availability_schedule_name'] = value
            elif key in idf.props(defs[_SYS]) and value != '':
                eq[key] = value
            elif key in ('dehumidification_setpoint', 'humidification_setpoint') and template.get(key[:-9]+'_control_type') == 'Humidistat':
                continue
            elif key not in ('zone_name', 'template_thermostat_name', 'outdoor_air_method',
                              'design_specification_outdoor_air_object_name') and value != '' and value != args[key].get('default'):
                raise ValueError(f'{z} 模板含有需保留的 {key}，请提供展开后的模型。')
        room, supply, device = z+' Equipment', z+' Ideal Loads Supply Inlet', z+' Ideal Loads Air System'
        if device in m[_SYS]:
            raise ValueError(z + ' 重复设置理想空调模板。')
        m[_CON][f'{_CON} {i}'] = dict(zone_name=z, zone_conditioning_equipment_list_name=room,
            zone_air_inlet_node_or_nodelist_name=supply, zone_air_node_name=z+' Zone Air Node',
            zone_return_air_node_or_nodelist_name=z+' Return Outlet')
        m[_LST][room] = dict(load_distribution_scheme='SequentialLoad',
            equipment=[dict(zone_equipment_object_type=_SYS,zone_equipment_name=device,
                zone_equipment_cooling_sequence=1,zone_equipment_heating_or_no_load_sequence=1)])
        m[_SYS][device] = dict(zone_supply_air_node_name=supply, **eq)
    if set(used)!=set(m.get('HVACTemplate:Thermostat', {})):
        raise ValueError('文件包含未被引用的温控模板，无法判断应绑定的房间。')
    m.pop('HVACTemplate:Thermostat', None)
    del m[_TPL]
    return True


def _to_world(m, info):
    """Use exactly the room and surface transforms used by the source viewer."""
    b = info['building']
    clockwise = b['vertex_order'] == 'Clockwise'
    changed = b['coordinate_system'] != 'World' or clockwise or bool(b['north_deg'])
    for surf in info['surfaces']:
        name = surf['name']
        if surf['issue'] or surf['net_area_m2'] is None:
            raise ValueError(name + ' 无法可靠定位。' + (surf['issue'] or '请核对开口和面积。'))
        points = surf['vertices']
        if clockwise:
            points = points[:1] + points[:0:-1]
        if surf['is_opening']:
            row = m[_OPEN][name]
            for i, xyz in enumerate(points, 1):
                for axis, x in zip('xyz', xyz):
                    row[f'vertex_{i}_{axis}_coordinate'] = x
        else:
            row = m[_MAIN][name]
            row['vertices'] = [{f'vertex_{axis}_coordinate': x for axis, x in zip('xyz', p)} for p in points]
        if row.get('number_of_vertices') != len(points):
            row['number_of_vertices'] = len(points)
            changed = True
    for zone in m['Zone'].values():
        for f in ('x_origin','y_origin','z_origin','direction_of_relative_north'):
            if zone.get(f):
                zone[f] = 0
                changed = True
    if b['north_deg']:
        _one(m,'Building')['north_axis'] = 0
    rules = _one(m, 'GlobalGeometryRules')
    rules.update(coordinate_system='World', vertex_entry_direction='Counterclockwise')
    return changed


def _calendar(m, defs, warnings):
    rp = _one(m, 'RunPeriod')
    y = rp.get('begin_year')
    end_year = rp.get('end_year', y)
    if y != end_year:
        raise ValueError('原时段涉及多个日历年，先保留原始时段供核对。')
    period = [rp[k] for k in ('begin_month','begin_day_of_month','end_month','end_day_of_month')]
    try:
        first = date(y or 2001,*period[:2])
        last = date(y or 2001,*period[2:])
    except ValueError as err:
        raise ValueError('原气象运行期日期与日历年不符。') from err
    if last < first:
        raise ValueError('原计算跨年，必须保留完整日历才能生成可比的输入。')
    if y:
        label = ('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday')[first.weekday()]
        if rp.get('day_of_week_for_start_day') not in (None, '', label):
            raise ValueError('起始日期和原文件指定的星期不一致。')
    if 'Timestep' not in m:
        m['Timestep'] = {'Timestep 1': {}}
    n = _one(m, 'Timestep').setdefault('number_of_timesteps_per_hour', idf.props(defs['Timestep'])['number_of_timesteps_per_hour']['default'])
    if type(n) is not int or n < 1 or 60 % n:
        raise ValueError('原求解步长不能表示为整数分钟。')
    sc = next(iter(m.get('SimulationControl', {}).values()), {})
    if sc.get('run_simulation_for_weather_file_run_periods') == 'No':
        raise ValueError('原模型关闭了气象期求解。请先确认要采用的运行时段。')
    count = len(m.get('SizingPeriod:DesignDay', {}))
    if count and sc.get('run_simulation_for_sizing_periods') != 'No':
        warnings.append(f'原文件还启用 {count} 个设计日，设计日与气象运行期应分开核对。')
    return period, 60//n, y



def _info(m):
    body = json.dumps(m, ensure_ascii=False, allow_nan=False, separators=(',',':')).encode()
    name = 'model.epJSON'
    return model.parse_model(body, name), model._Model(body, name)


def _rooms(m, info, warnings):
    if not info['zones'] or not m.get(_MAIN):
        raise ValueError('没有可登记的热区或详细围护表面。')
    rooms, systems, conditioned = [], set(), []
    for z in info['zones']:
        name = z['name']
        if not z['projected_area_m2'] or not z['floor']:
            raise ValueError(name + ' 缺少可核对的水平地面或楼层。')
        size = z['floor_area_m2'] if z['floor_area_m2'] is not None else z['projected_area_m2']
        if size <= 0:
            raise ValueError(name + ' 的楼面面积不是正值。')
        if not math.isclose(size, z['projected_area_m2'], rel_tol=.001, abs_tol=.01):
            warnings.append(name + ' 的填写面积与地面投影存在差异，保留原填写面积与楼面顶点。')
        if z['multiplier'] != 1:
            warnings.append(name + ' 设有热区倍数，模型保留该倍数，平面图按单个热区显示。')
        if len(z['humidistats']) > 1 or len(z['controls'])>1:
            raise ValueError(name + ' 的温控器或湿控器有重复设置。')
        if z['systems']:
            if len(z['systems']) != 1 or z['systems'][0]['name'] in systems:
                raise ValueError(name + ' 的空调热区与设备不是一一对应，需先核对设备清单。')
            if len(z['controls']) != 1:
                raise ValueError(name + ' 的温控器归属缺失或重复。')
            if (z['systems'][0]['dehumidification'] == 'Humidistat' and not z['humidistat_linked']) or (z['systems'][0]['humidification']=='Humidistat' and not z['humidistats']):
                raise ValueError(name + ' 的湿度控制器无法唯一对应。')
            systems.add(z['systems'][0]['name'])
            conditioned.append(name)
        rooms.append(dict(zone=name, area_m2=size, floor=z['floor'], conditioned=bool(z['systems'])))
    if systems != set(m.get(_SYS, {})):
        raise ValueError('存在未能与房间对应的理想空调设备，未将其视为无空调房。')
    return rooms, conditioned


def _convert(data, filename, runtime):
    if not isinstance(data, bytes) or not isinstance(filename, str):
        raise ValueError('请选择本机的 IDF 或 epJSON 模型。')
    if len(data) > 96*1024**2:
        raise ValueError('所选模型超过当前外部库的 96 MiB 读取范围。')
    defs = idf.schema_for(runtime)
    m, fmt, edits = idf.parse(data, filename, defs, _allowed)
    version = _one(m, 'Version')['version_identifier']
    if not re.fullmatch(r'(?:24\.1|26\.2)(?:\.0)?',version):
        raise ValueError('当前已核对 24.1 和 26.2 输入，其他版本请先在原环境转换。')
    notes, warnings = [], []
    if not version.startswith('26.2'):
        notes.append(f'按 {version} 的已识别字段映射到本机 26.2，尚未实算核对跨版本结果。')
    _one(m, 'Version')['version_identifier'] = '26.2'
    _one(m, 'GlobalGeometryRules')
    _one(m, 'Building')
    period, minutes, year = _calendar(m, defs, warnings)
    _resolve_references(m, defs)
    custom = any(set(t) - {'zone_name'} for t in m.get(_TPL, {}).values())
    expanded = _expand(m, defs)
    if expanded:
        if custom:
            warnings.append('已映射自定义理想空调模板，需在实算前核对设备参数和控制目标。')
        notes.append('将理想空调模板展开为房间设备、设备清单和连接，保留原温控与除湿设置。')
        _resolve_references(m, defs)
    original, _ = _info(m)
    if original['external_references']:
        raise ValueError('原文件有未核实的外部依赖，未打开所引用的文件。')
    changed = _to_world(m, original)
    if changed:
        notes.append('按输入的原点、北向和顶点规则转为工作台使用的世界坐标。')
    idf.validate(m, defs)
    info, parsed = _info(m)
    for src, dst in zip(original['surfaces'], info['surfaces'], strict=True):
        if (src['name'] != dst['name'] or dst['issue'] or
                not math.isclose(src['area_m2'], dst['area_m2'], rel_tol=1e-7, abs_tol=1e-7) or
                not all(math.isclose(a, b, abs_tol=1e-7) for a,b in zip(src['normal'],dst['normal']))):
            raise ValueError('坐标转换后朝向或面积不一致，请核对 ' + src['name'])
    rooms, conditioned = _rooms(m, info, warnings)
    thermostat = prepare._thermostat(parsed, info)
    if not thermostat['supported']:
        warnings.append('保留原温控，不统一改写上下限。' + str(thermostat['reason'] or ''))
    notes.append('保留原文件中的日历、人员、照明、设备、通风、渗透和输出请求。')
    report = dict(source_sha256=hashlib.sha256(data).hexdigest(), format=fmt, version=version,
        target_version='26.2', name=info['name'], notes=notes, warnings=list(dict.fromkeys(warnings+info['warnings'])),
        normalized_enum_case=edits, template_expanded=expanded, geometry_changed=changed,
        thermostat=thermostat, period=period, step_minutes=minutes, conditioned_zones=conditioned,
        annual_calendar_year=year, rooms=rooms, storeys=len({r['floor'] for r in rooms}),
        design_days=info['simulation']['design_days'])
    return m, report


def convert(data: bytes, filename: str, runtime: dict) -> tuple[dict, dict]:
    """Return a new model and an import report. Raise ValueError on partial conversion."""
    try:
        return _convert(data, filename, runtime)
    except (KeyError, ArithmeticError, IndexError, TypeError, RecursionError, UnicodeError, AttributeError) as err:
        raise ValueError('模型字段、引用或几何不完整，未改动原文件。') from err

