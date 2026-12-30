"""Corroborate missing native NaturalGas:Facility requests on a local run.

The caller checks the frozen model, process and result files. This supplementary
check neither accepts the run nor supplies zeros, and only classifies the exact
gas warnings. It must run on the unfiltered, original SQL connection.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
import sqlite3
import stat

from external_models import reuse_applicability as evidence


_need = evidence._need
_SYS = 'ZoneHVAC:IdealLoadsAirSystem'
_LINK = 'ZoneHVAC:EquipmentConnections'
_LIST = 'ZoneHVAC:EquipmentList'
_ALLOWED = (evidence._PASSIVE - {'hvactemplate:zone:idealloadsairsystem'}) | {
    _SYS.casefold(), _LINK.casefold(), _LIST.casefold(), 'zonecontrol:humidistat',
    'outputcontrol:files', 'pythonplugin:instance'}
_GAS = 'naturalgas:facility'
_UNSUPPORTED_EQUIPMENT = {'NominalGasEquipment', 'NominalOtherEquipment',
                          'NominalHotWaterEquipment', 'NominalSteamEquipment', 'NominalBaseboardHeaters'}
_TABLES = {'Simulations', 'Errors', 'Zones', 'EnvironmentPeriods', 'ReportDataDictionary'} | _UNSUPPORTED_EQUIPMENT


def _norm(value):
    _need(isinstance(value, str) and value.strip(), '模型或原库中的对象名称不完整。')
    return value.strip().casefold()


def _named(model, kind):
    items = model.get(kind, {})
    by_name = {_norm(k): v for k, v in items.items()}
    _need(len(items) == len(by_name), '设备或房间的名称不唯一。')
    return by_name


def _equipment(model):
    zones = _named(model, 'Zone')
    units, groups, links = (_named(model, k) for k in (_SYS, _LIST, _LINK))
    reason = '房间与理想负荷设备无法一一对应。'
    _need(zones, reason)
    if not (units or groups or links):
        _need(not any(model.get(k) for k in ('ZoneControl:Thermostat', 'ZoneControl:Humidistat')),
              '模型保留了温湿度控制，但缺少对应的设备。')
        return zones, units
    remaining = set(zones)
    for link in links.values():
        zone = _norm(link['zone_name'])
        group = groups[_norm(link['zone_conditioning_equipment_list_name'])]
        entries = group['equipment']
        _need(zone in remaining and len(entries) == 1 and
              _norm(entries[0]['zone_equipment_object_type']) == _SYS.casefold(), reason)
        system = units[_norm(entries[0]['zone_equipment_name'])]
        _need(_norm(system['zone_supply_air_node_name']) == _norm(link['zone_air_inlet_node_or_nodelist_name']), reason)
        remaining.remove(zone)
    _need(not remaining and len(groups) == len(units) == len(links)
          and {_norm(v['equipment'][0]['zone_equipment_name']) for v in groups.values()} == units.keys()
          and {_norm(v['zone_conditioning_equipment_list_name']) for v in links.values()} == groups.keys(), reason)
    return zones, units


def _requests(model):
    from execution_inputs import OBSERVER
    expected = Counter()
    _need(len({_norm(k) for k in model}) == len(model), '模型对象类型不唯一。')
    for kind, objects in model.items():
        key = kind.casefold()
        _need(key in _ALLOWED and isinstance(objects, dict),
              '模型含有尚未核实的设备、燃料或外部程序。')
        if key.startswith(('zonehvac:', 'zonecontrol:')):
            _need(kind in (_SYS, _LIST, _LINK, 'ZoneControl:Thermostat', 'ZoneControl:Humidistat'),
                  '设备类型的拼写与工作台输入不一致。')
        if key == 'pythonplugin:instance':
            _need(objects == OBSERVER, '存在工作台预热记录之外的附加程序。')
        if key in ('lifecyclecost:usepriceescalation', 'output:table:monthly'):
            continue  # Tariffs and table headings do not consume fuel.
        if key in evidence._MISSING:
            for row in objects.values():
                label = _norm(row['key_name'])
                if label == _GAS:
                    _need(row.keys() <= {'key_name', 'reporting_frequency'}
                          and _norm(row.get('reporting_frequency') or 'Hourly') in evidence._RATES,
                          '天然气表请求的频率或字段不明确。')
                    expected[evidence._MISSING[key]] += 1
                else:
                    _need(not evidence._FUEL.search(label), '存在其他燃料表计，需另行核实。')
        else:
            _need(not evidence._FUEL.search(str(objects)), '模型中存在其他燃料或用气设置。')
    _need(expected, '没有整栋天然气表请求。')
    return expected


def _files(out):
    files = {}
    for name in ('eplusout.mtd', 'eplusout.err', 'eplusout.end'):
        path = out / name
        before = path.lstat()
        _need(stat.S_ISREG(before.st_mode) and not getattr(before, 'st_file_attributes', 0) & 0x441400,
              '运行目录中的表计明细或日志不是本地普通文件。')
        files[name] = path.read_bytes()
        after = path.lstat()
        _need((before.st_ino, before.st_size, before.st_mtime_ns) ==
              (after.st_ino, len(files[name]), after.st_mtime_ns), '核对时附属文件有变化。')
    return files


def _schema(db, out, model):
    main = [p for _, name, p in db.execute('PRAGMA database_list') if name == 'main']
    _need(len(main) == 1 and (not main[0] or Path(main[0]).resolve() == (out/'eplusout.sql').resolve()),
          '结果库和运行日志不在同一算例目录。')
    rows = list(db.execute('PRAGMA table_list'))
    _need(not any(schema == 'temp' and name.casefold() in ('errors','reportdatadictionary')
                  for schema, name, *_ in rows), '须用未筛选的原库核查表计。')
    tables = {name: kind for schema, name, kind, *_ in rows if schema == 'main'}
    tabular = 'TabularData' in tables or any(_norm(row.get('option_type', 'SimpleAndTabular')) == 'simpleandtabular'
                                             for row in model.get('Output:SQLite', {}).values())
    relevant = _TABLES | ({'Strings', 'TabularData'} if tabular else set())
    for name in relevant:
        _need(tables.get(name) == 'table' and not any(f[6] for f in db.execute(f'PRAGMA main.table_xinfo("{name}")')),
              '原库缺少可核实的设备、表计或警告记录。')
    for name in _UNSUPPORTED_EQUIPMENT:
        _need(db.execute(f'SELECT 1 FROM main."{name}" LIMIT 1').fetchone() is None,
              '原库登记了用气设备或与输入不符的其他设备。')
    return tabular


def _run(model, db, zones):
    simulation, = db.execute('SELECT SimulationIndex, EnergyPlusVersion, NumTimestepsPerHour FROM main.Simulations')
    sid, version, steps = simulation
    spec, = model['Version'].values()
    clock, = model['Timestep'].values()
    _need(version.startswith('EnergyPlus, Version ' + spec['version_identifier'] + '.')
          and steps == clock['number_of_timesteps_per_hour'], '模型版本或步长与实际计算不符。')
    rooms = [_norm(r[0]) for r in db.execute('SELECT ZoneName FROM main.Zones')]
    _need(sorted(rooms) == sorted(zones), '模型和结果库的热区不一致。')
    weather = [_norm(r[0]) for r in db.execute('SELECT EnvironmentName FROM main.EnvironmentPeriods '
                                             'WHERE SimulationIndex=? AND EnvironmentType=3', (sid,))]
    _need(len(weather) == 1 and weather == [_norm(k) for k in model['RunPeriod']],
          '原库正式气象期与运行输入不对应。')
    return sid, version


def _tabular(db):
    # An aggregate of 0.00 may be rounded. Use tabular reports exclusively as
    # a veto, never as affirmative evidence that no meter belongs to this run.
    for table, row, col, units, value in db.execute("""
            SELECT t.Value,r.Value,c.Value,u.Value,d.Value FROM main.TabularData d
            LEFT JOIN main.Strings t ON t.StringIndex=d.TableNameIndex
            LEFT JOIN main.Strings r ON r.StringIndex=d.RowNameIndex
            LEFT JOIN main.Strings c ON c.StringIndex=d.ColumnNameIndex
            LEFT JOIN main.Strings u ON u.StringIndex=d.UnitsIndex"""):
        _need(None not in (table, row, col, units), '原库汇总表的名称或单位登记不完整。')
        if not units or units == '$' or not re.search(r'natural\s*gas', f'{table} {row} {col}', re.I):
            continue
        if str(value).strip() not in ('', '-'):
            _need(float(value) == 0, '汇总表存在天然气记录，需复核表计。')


def _log_warnings(db, lines, expected):
    # EnergyPlus appends continuation lines to the SQL message, but its first
    # line must still match the corresponding warning in the original file.
    messages = [m[1] for line in lines if (m := re.fullmatch(r'\s*\*\* Warning \*\* (.*)', line))]
    reason = '运行日志与原库中的警告不一致。'
    _need(int(re.search(r'--\s*(\d+) Warnings?;', lines[-1])[1]) == len(messages), reason)
    pos = 0
    for text, count in db.execute('SELECT ErrorMessage, Count FROM main.Errors WHERE ErrorType=0 ORDER BY rowid'):
        _need(type(count) is int and 0 < count <= len(messages) - pos, reason)
        for line in messages[pos:pos + count]:
            _need(line.strip() and text.startswith(line.rstrip()), reason)
        pos += count
    _need(pos == len(messages), reason)
    warnings = [line for line in messages if line in expected]
    _need(Counter(warnings) == expected, '天然气表警告未逐条对应。')
    return warnings


def verify_gas(model, db, out):
    """Report only confirmed warnings and additional files to bind as artifacts."""
    result = dict(gas_absent=False, gas_reason='', warnings=[], files=[])
    try:
        out = Path(out)
        expected = _requests(model)
        zones, systems = _equipment(model)
        tabular = _schema(db, out, model)
        sid, version = _run(model, db, zones)
        files = _files(out)
        err = files['eplusout.err']
        lines = evidence._lines(err)
        _need(lines[-1].strip(' *') == files['eplusout.end'].decode('utf-8-sig').strip(),
              '错误日志与结束记录不对应。')
        expected = evidence._warnings(db, sid, err, version, expected)
        warnings = _log_warnings(db, lines, expected)
        meters = evidence._mtd(files['eplusout.mtd'], zones, systems=systems)
        evidence._dictionary(db, meters, required=evidence._FACILITY if systems else {'Electricity:Facility'})
        if tabular:
            _tabular(db)
    except evidence._Unknown as exc:
        result['gas_reason'] = str(exc)
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, OSError, sqlite3.Error):
        result['gas_reason'] = '未能完整核实原模型、运行日志和表计明细，保留警告待复核。'
    else:
        result.update(gas_absent=True, warnings=warnings, files=['eplusout.mtd'],
                      gas_reason='模型没有用气设备。引擎逐项报告未找到天然气表，表计明细和原库一致。没有读数，不能填零。')
    return result
