"""Interpret auxiliary evidence from an already authenticated EnergyPlus run.

The caller binds these bytes to the model, SQL and execution evidence. None of
these conclusions create a series or change the saved execution receipt.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import re
import sqlite3

from . import g59b_history as history
from .g59b_model import _idf_rows, _text


_VARIABLES = {
    'zone mean air temperature': ('Zone', 'Average', 'C'),
    'zone operative temperature': ('Zone', 'Average', 'C'),
    'zone air system sensible heating rate': ('HVAC', 'Average', 'W'),
    'zone air system sensible cooling rate': ('HVAC', 'Average', 'W'),
}
_MISSING = {kind.casefold(): f'{kind}: invalid Key Name="NATURALGAS:FACILITY" - not found.'
            for kind in ('Output:Meter', 'Output:Meter:MeterFileOnly')}
_RATES = {'timestep', 'hourly', 'daily', 'monthly', 'runperiod', 'environment', 'detailed'}
_FUEL = re.compile(r'natural[\s_-]*gas|(?:^|[^a-z])(?:gas|propane|gasoline|coal|diesel|'
                   r'fueloil\w*|otherfuel\w*|butane|lpg|lng)(?![a-z])', re.I)
# Only reviewed object families without fuel-burning equipment. A new object
# type, external program, custom meter, or a new equipment family is unknown.
# Gas prices and tabular reports describe costs/requests, not equipment.
_PASSIVE = frozenset("""
    Building BuildingSurface:Detailed Construction Construction:AirBoundary ConvergenceLimits
    DesignSpecification:OutdoorAir DesignSpecification:OutdoorAir:SpaceList ElectricEquipment
    FenestrationSurface:Detailed GlobalGeometryRules HVACTemplate:Zone:IdealLoadsAirSystem
    HeatBalanceAlgorithm LifeCycleCost:NonrecurringCost LifeCycleCost:Parameters
    LifeCycleCost:UsePriceEscalation Lights Material Material:AirGap Material:NoMass
    OutdoorAir:Node Output:JSON Output:Meter Output:Meter:MeterFileOnly Output:SQLite
    Output:Table:Monthly Output:Table:SummaryReports Output:Variable Output:VariableDictionary
    OutputControl:ReportingTolerances OutputControl:Table:Style People RunPeriod
    Schedule:Compact Schedule:Constant Schedule:Day:Interval Schedule:Week:Daily Schedule:Year
    ScheduleTypeLimits ShadowCalculation SimulationControl Site:Location Sizing:Parameters
    Sizing:Zone SizingPeriod:DesignDay Space SpaceList SurfaceConvectionAlgorithm:Inside
    SurfaceConvectionAlgorithm:Outside ThermostatSetpoint:DualSetpoint Timestep Version
    WindowMaterial:Blind WindowMaterial:Glazing WindowProperty:FrameAndDivider Zone
    ZoneAirContaminantBalance ZoneAirHeatBalanceAlgorithm ZoneCapacitanceMultiplier:ResearchSpecial
    ZoneControl:Thermostat ZoneInfiltration:DesignFlowRate ZoneVentilation:DesignFlowRate
""".casefold().split())
_RESOURCES = {'Electricity', 'EnergyTransfer', 'DistrictHeatingWater', 'DistrictCooling',
              'ElectricityPurchased', 'ElectricitySurplusSold', 'ElectricityNet', 'Carbon Equivalent'}
_FACILITY = {'Electricity:Facility', 'DistrictHeatingWater:Facility', 'DistrictCooling:Facility'}


class _Unknown(ValueError):
    pass


def _need(ok, reason):
    if not ok:
        raise _Unknown(reason)


def _lines(data):
    _need(isinstance(data, bytes) and data and b'\0' not in data, '附属文件为空或损坏。')
    return data.decode('utf-8-sig').splitlines()


def _rdd(data, version):
    """Positive evidence of an available variable only. No room or frequency inferred."""
    lines = _lines(data)
    _need(len(lines) > 2 and lines[:2] == ['! Program Version,' + version + ',',
          '! Output:Variable Objects (applicable to this run)'], '变量字典的版本或时间不对应。')
    entries = {}
    for line in lines[2:]:
        match = re.fullmatch(r'Output:Variable,\*,([^,]+),hourly; !- (Zone|HVAC) (Average|Sum) \[([^\]]*)\]', line)
        _need(match, '变量字典有无法核对的条目。')
        name = match[1].strip().casefold()
        _need(name and name not in entries, '变量字典有同名或空白条目。')
        entries[name] = match.groups()[1:]
    return entries


def _model(raw, filename, version):
    def unsupported(_):
        raise _Unknown('模型中有未识别的指令或不完整对象。')
    text, fmt = _text(raw, filename)
    _need(fmt == 'IDF', '未核对该输入格式的设备及燃料。')
    requests = Counter()
    zones, systems, versions = [], [], []
    for fields, _ in _idf_rows(text, unsupported):
        row = tuple(x.strip().casefold() for x in fields)
        kind = row[0]
        _need(kind in _PASSIVE, '存在尚未核实燃料的设备、外部程序或其他模型对象。')
        if kind in ('lifecyclecost:usepriceescalation', 'output:table:monthly'):
            continue
        if kind in _MISSING and row[1] == 'naturalgas:facility':
            _need(len(row) <= 3 and (len(row) == 2 or not row[2] or row[2] in _RATES),
                  '天然气表请求的字段或保存频率尚未核实。')
            # The warning names the request type, not the reporting frequency.
            # Require exactly one occurrence per declaration of that type.
            requests[_MISSING[kind]] += 1
            continue
        _need(not any(_FUEL.search(v) for v in row), '模型含有其他燃料或疑似用气设置。')
        if kind == 'zone':
            zones.append(row[1])
        elif kind == 'hvactemplate:zone:idealloadsairsystem':
            systems.append(row[1])
        elif kind == 'version':
            versions.append(row[1])
    _need(len(versions) == 1 and versions[0] and version.startswith('EnergyPlus, Version ' + versions[0] + '.'),
          '原模型与计算引擎版本不对应。')
    _need(zones and all(zones) and len(zones) == len(set(zones)) and sorted(systems) == sorted(zones),
          '无法逐房确认原模型只使用理想负荷系统。')
    _need(requests, '原模型未请求整栋天然气表。')
    return zones, requests


def _mtd(data, zones, *, systems=None):
    """Cross-check both directions, including every contributing variable."""
    lines = _lines(data)
    source_ids, meters, forward, reverse = set(), {}, set(), set()
    reason = '表计明细缺失、损坏或与设备的对应关系不完整。'
    for block in '\n'.join(lines).strip().split('\n\n'):
        head, *items = [x.strip() for x in block.splitlines()]
        _need(items and not _FUEL.search(block), '表计明细中有燃料疑点或缺少来源。')
        src = re.fullmatch(r'Meters for ([1-9]\d*),(.+) \[([^\]]+)\]', head)
        if src:
            _need(not meters and src[1] not in source_ids, reason)
            source_ids.add(src[1])
            for item in items:
                m = re.fullmatch(r'OnMeter=(.+) \[([^\]]+)\]', item)
                _need(m and m[2] == src[3] and (m[1], m[2], src[2]) not in forward, reason)
                forward.add((m[1], m[2], src[2]))
        else:
            m = re.fullmatch(r'For Meter=(.+) \[([^\]]+)\], ResourceType=([^,]+), .*?contents are:', head)
            _need(m and m[1] not in meters and m[3] in _RESOURCES, reason)
            meters[m[1]] = m[2], m[3]
            for item in items:
                _need(item and (m[1], m[2], item) not in reverse, reason)
                reverse.add((m[1], m[2], item))
    # The IDF template uses generated system names. An already expanded native
    # model supplies its independently checked equipment names instead.
    if systems is None:
        systems = [z + ' ideal loads air system' for z in zones]
    required = _FACILITY if systems else {'Electricity:Facility'}
    _need(forward == reverse and all(meters.get(name) == ('J', name.split(':')[0]) for name in required), reason)
    if not systems:
        _need(not any(resource.startswith('District') for _, resource in meters.values())
              and not any('ideal loads' in v.casefold() for _, _, v in forward),
              '自然室温模型仍有区域供能或理想负荷表计。')
    # 26.2 labels these variables "Fuel Energy". The actual meter identifies
    # their resource, which must still be district heating water / cooling.
    for action, meter in [('Heating', 'DistrictHeatingWater:Facility'), ('Cooling', 'DistrictCooling:Facility')]:
        expected = {name + ':zone ideal loads supply air total ' + action.lower() + ' energy' for name in systems}
        sources = [v.casefold().replace(' fuel energy', ' energy') for k, _, v in forward if k == meter]
        _need(sorted(sources) == sorted(expected), '理想负荷系统的供热或供冷表与房间不对应。')
    return meters


def _warnings(db, sid, err, version, expected):
    lines = _lines(err)
    reason = '运行日志与原库未能逐项确认所有天然气表请求均未找到。'
    _need(lines[0] == 'Program Version,' + version + ',' and
          re.fullmatch(r'EnergyPlus Completed Successfully--\s*\d+ Warnings?; 0 Severe Errors?;.*',
                       lines[-1].strip(' *')), '运行日志的版本、时间或结束状态不对应。')
    observed = Counter(line.strip() for line in lines if 'naturalgas' in line.casefold())
    # IDF and epJSON spell the field differently. Accept a complete spelling
    # for the same request set. The SQL must still match the exact log bytes.
    if observed != Counter('** Warning ** ' + msg for msg in expected.elements()):
        expected = Counter(msg.replace('invalid Key Name=', 'invalid key_name=')
                           for msg in expected.elements())
        _need(observed == Counter('** Warning ** ' + msg for msg in expected.elements()), reason)
    matched = Counter()
    for run, kind, message, count in db.execute('SELECT SimulationIndex,ErrorType,ErrorMessage,Count FROM Errors'):
        _need(run == sid and kind in (-1, 0) and isinstance(message, str), reason)
        if 'naturalgas' in message.casefold():
            _need(kind == 0 and type(count) is int and count > 0, reason)
            matched[message] += count
    _need(matched == expected, reason)
    return expected


def _dictionary(db, meters, *, required=_FACILITY):
    verified = set()
    for flag, name, key, group, stat, unit in db.execute(
            'SELECT IsMeter,Name,KeyValue,IndexGroup,Type,Units FROM ReportDataDictionary'):
        _need(flag in (0, 1) and name and not any(_FUEL.search(x or '') for x in (name, key, group)),
              '原库中有燃气、其他燃料或无法核实的记录。')
        if flag:
            _need(name in meters and stat == 'Sum' and unit == meters[name][0], '原库表计与表计明细不一致。')
            verified.add(name)
    _need(verified >= required, '未能从原库核实应有的用电或区域供能表。')


@contextmanager
def _open(source):
    # Borrow the caller's authorized connection without changing any settings.
    if isinstance(source, sqlite3.Connection):
        yield source
        return
    with history._open(source) as (db, _, _):
        def authorize(action, table, field, database, origin):
            if action == sqlite3.SQLITE_PRAGMA and table in ('table_list', 'table_xinfo'):
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ and database == 'main' and table == 'Errors' and not origin:
                return sqlite3.SQLITE_OK
            return history._authorize(action, table, field, database, origin)
        db.set_authorizer(authorize)
        try:
            _need(any(r[:3] == ('main', 'Errors', 'table') for r in db.execute('PRAGMA table_list'))
                  and not any(r[6] for r in db.execute('PRAGMA table_xinfo("Errors")')), '未能核实原库警告表。')
            yield db
        finally:
            db.set_authorizer(history._authorize)


def inspect(raw, filename, db, *, mtd=b'', rdd=b'', err=b''):
    """Return only data availability hints. Missing evidence always remains unknown."""
    out = dict(gas_absent=False, gas_reason='', variables=[])
    try:
        with _open(db) as conn:
            runs = conn.execute('SELECT SimulationIndex,EnergyPlusVersion FROM Simulations').fetchmany(2)
            _need(len(runs) == 1, '无法确认唯一的原计算。')
            sid, version = runs[0]
            if rdd:
                entries = _rdd(rdd, version)
                out['variables'] = [k for k, spec in _VARIABLES.items() if entries.get(k) == spec]
                _need(not any(_FUEL.search(k) for k in entries), '原计算的变量字典涉及燃料，需另核对。')
            zones, expected = _model(raw, filename, version)
            _warnings(conn, sid, err, version, expected)
            _dictionary(conn, _mtd(mtd, zones))
    except _Unknown as exc:
        out['gas_reason'] = str(exc)
    except (OSError, ValueError, TypeError, IndexError, AttributeError, sqlite3.Error):
        out['gas_reason'] = '未能完整核对原模型、运行警告和表计字典。'
    else:
        out.update(gas_absent=True, gas_reason='本模型采用理想负荷系统，供热和供冷计入区域供能表。'
                   '引擎对每项天然气表请求均报告未找到，原库与表计明细一致。没有天然气读数，不能填零。')
    return out
