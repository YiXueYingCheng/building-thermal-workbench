"""Check an OpenStudio delivery before admitting any of its existing data.

Paths and SHA-256 pins are supplied by the server's own pairing registry. Read
only ordinary local files, and never follow a path mentioned by an input or
log. This verifies *the old run*. The caller still has to match the requested
physical case, verify each series and reconcile its reported totals.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import re
import sqlite3
import stat
import zipfile
import zlib
from pathlib import PureWindowsPath

from . import g59b_history as history
from .catalog import MIB, Problem, coerce_entry, key, root_ok, sha
from .g59b_model import _idf_rows
from .pairing import archive_digest


class _Issue(ValueError):
    """Failure with a safe message for the workbench."""


def _require(ok, message):
    if not ok:
        raise _Issue(message)


def _one(rows, label):
    rows = list(rows)
    _require(len(rows) == 1, label + ('缺失。' if not rows else '有多份，无法确定本次来源。'))
    return rows[0]


def _entry(path, kind='evidence'):
    path = history._path(path)
    return coerce_entry(root_ok(path.parent), path.name, kind).check()


def _optional(path, watched):
    try:
        entry = _entry(path)
    except FileNotFoundError:
        return None
    watched.append(entry)
    return entry


def _read_package(folder, model, sql, watched, *, dictionaries=False):
    """Hash the SQL in the stream. No extraction or second database on disk."""
    package = _optional(folder / 'data_point.zip', watched)
    _require(package, '缺少同一份运行输入、结果库和日志的 OpenStudio 原交付包 data_point.zip。')
    _require(package.size <= 512 * MIB, '交付包超过当前原件核对的读取预算。')
    names = {'in.idf', 'eplusout.sql', 'in.osm', 'eplusout.err', 'eplusout.end',
             'eplusout.eio', 'run.log', 'stdout-energyplus', 'sqlite.err'}
    # Optional output dictionaries must be members of this very package.
    # Do not infer applicability from loose files or add members to the frozen proof.
    optional = {'stdout-energyplus', 'sqlite.err'}
    if dictionaries:
        optional.update({'eplusout.mtd', 'eplusout.rdd'})
        names.update(optional)
    result = {}
    with package.opening() as stream, zipfile.ZipFile(stream) as z:
        info = {}
        for item in z.infolist():
            name = item.filename.casefold()
            if name not in names:
                continue
            _require(name not in info and item.orig_filename == item.filename,
                     '交付包内的 ' + name + ' 重名或文件名有歧义。')
            _require(not item.flag_bits & 1 and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                     and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                     '交付包中的 ' + name + ' 不是可直接核对的普通文件。')
            info[name] = item
        for name in sorted(names - optional):
            _require(name in info, '交付包缺少 ' + name + '，无法核对原计算。')
        for name, pin in [('in.idf', model), ('eplusout.sql', sql)]:
            _require(info[name].file_size <= 512 * MIB, name + ' 超出原交付包的配对读取预算。')
            _require(archive_digest(z, info[name]) == pin, '所选' + ('模型' if name == 'in.idf' else '结果库')
                     + '与原交付包中的 ' + name + ' 不同，请核对是否来自同一次计算。')
        for name, item in info.items():
            if name in ('in.idf', 'eplusout.sql'):
                continue
            _require(item.file_size <= (96 if name == 'in.osm' else 16) * MIB,
                     name + ' 超出当前运行凭据的读取预算。')
            data = z.read(item)
            sibling = _optional(folder / name, watched)
            if sibling:
                _require(sibling.digest(True) == sha(data), name + ' 与交付包不一致，需核对原件。')
            result[name] = data
    return result, package.digest(True)


def _text(raw):
    return raw.decode('utf-8-sig').replace('\r\n', '\n')


def _objects(text, wanted):
    def unresolved(message):
        raise _Issue('原输入无法完整识别。' + message)
    return [fields for fields, _ in _idf_rows(text, unresolved) if fields[0].casefold().startswith(wanted)]


def _field(rows, kind):
    return _one((r for r in rows if r[0].casefold() == kind.casefold()), kind + ' 记录')


def _weather(epw, contents, site):
    """The archived OSM has a line-normalized checksum, not a SHA-256 pin."""
    osm = _field(_objects(_text(contents['in.osm']), 'os:weatherfile'), 'OS:WeatherFile')
    head = next(csv.reader([_text(epw.split(b'\n', 1)[0])]))
    _require(len(osm) >= 13 and len(head) >= 10 and head[0].strip().upper() == 'LOCATION',
             '缺少可核实的原气象文件登记或 EPW 地点表头。')
    normalized = epw.replace(b'\r\n', b'\n')
    checksum = f'{zlib.crc32(normalized):08X}'
    _require(osm[12].upper() == checksum, '所选 EPW 与原交付包的气象校验码不同，不能沿用原结果。')
    station = head[5].strip()
    _require(station and station == osm[6] and len(site) >= 6
             and re.search(r'WMO#\s*=\s*' + re.escape(station) + r'(?:\s|$)', site[1], re.I)
             and all(math.isfinite(float(a)) and math.isclose(float(a), float(b), abs_tol=1e-6)
                     and math.isclose(float(a), float(c), abs_tol=.0051)
                     for a, b, c in zip(head[6:10], osm[7:11], site[2:6])),
             '原模型、气象文件和实际运行记录中的气象站或位置不同。')
    # Compare the name only. The original computer's filesystem is not available.
    filename = PureWindowsPath(osm[11]).name.casefold()
    selected = re.findall(r'Search for weather file (?:defined by osw )?([^\n]+\.epw)\s*$',
                          _text(contents['run.log']), re.I | re.M)
    _require(filename and selected and all(PureWindowsPath(s).name.casefold() == filename for s in selected),
             '运行日志中的气象文件与原模型没有唯一对应。')
    return dict(station=station, weather_checksum=checksum)


def _logs(contents, version):
    log = _text(contents['run.log'])
    err = _text(contents['eplusout.err']).strip()
    end = _text(contents['eplusout.end']).strip()
    exits = re.findall(r"\[openstudio\.workflow\.OSWorkflow\]\s+EnergyPlus returned (.*)$", log, re.M | re.I)
    exit_match = re.fullmatch(r"'(-?\d{1,10})'", _one(exits, '原计算进程退出记录').strip())
    _require(exit_match, '无法识别原计算进程的退出码。')
    code = exit_match[1]
    _require(code == '0', '原计算退出码为 ' + code + '，没有正常结束。')
    result = re.fullmatch(r'EnergyPlus Completed Successfully--\s*(\d+) Warnings?;\s*(\d+) Severe Errors?;.*', end)
    _require(result and int(result[2]) == 0 and err.startswith('Program Version,' + version + ',')
             and err.splitlines()[-1].strip(' *') == end
             and not re.search(r'\*\*\s*(Fatal|Severe)\s*\*\*|EnergyPlus Terminated', err, re.I),
             '原计算的结束记录或错误日志未确认成功，或日志与结果库版本、时间不一致。')
    _require(re.findall(r'EnergyPlus finished with (\d+) warnings? and (\d+) severe errors?', log,
                        re.I) == [(result[1], result[2])], '进程日志与引擎结束记录的警告或错误数不同。')
    warm, severe = _one(re.findall(r'During Warmup:\s*(\d+) Warnings?;\s*(\d+) Severe Errors?', err),
                        '预热错误汇总')
    _require(int(severe) == 0 and int(warm) <= int(result[1])
             and not re.search(r'CheckWarmupConvergence|did not converge after \d+ warmup days', err, re.I),
             '预热记录存在收敛问题或错误数矛盾，请先复核。')
    if 'stdout-energyplus' in contents:
        out = _text(contents['stdout-energyplus']).strip()
        _require(version in out and out.endswith('EnergyPlus Completed Successfully.'),
                 '原运行输出与引擎版本或成功结束记录不一致。')
    if 'sqlite.err' in contents:
        _require(_text(contents['sqlite.err']).strip() in ('', 'SQLite3 message, sqlite.err open for processing!'),
                 '原计算留下了数据库写入异常，请先复核 sqlite.err。')
    return int(result[1]), int(warm)


def _flags(sim):
    # Only the exact text pair is EnergyPlus's known default. In particular
    # a recorded numeric failure may not be reinterpreted as a missing write.
    done, good = sim['Completed'], sim['CompletedSuccessfully']
    blank = (done, good) == ('FALSE', 'FALSE')
    _require(blank or (sim['completed'] is True and sim['completed_successfully'] is True),
             '结果库记录了失败或无法解释的完成状态，不能用结束日志覆盖。')
    return done, good, blank


def inspect_outputs(result, model, db, logs):
    """Optional diagnostics kept outside the immutable v1 proof and its digest."""
    if result is not None:
        from .reuse_applicability import inspect
        result.update(inspect(model, 'input.idf', db, mtd=logs.get('eplusout.mtd', b''),
                              rdd=logs.get('eplusout.rdd', b''), err=logs['eplusout.err']))
        if result.get('variables'):
            # The RDD establishes a name and unit, not a particular room or any
            # saved value. Bind the object and the mixing model independently.
            excluded=('roomair','airflownetwork:','energymanagementsystem:','pythonplugin:',
                      'externalinterface:', 'zoneairbalance:outdoorair')
            fields=_objects(_text(model), ('zone','output:variable') + excluded)
            result['zones']=[r[1].strip().casefold() for r in fields if r[0].casefold()=='zone' and len(r)>1]
            result['declared']=sorted({r[2].strip().casefold() for r in fields if r[0].casefold()=='output:variable' and len(r)>2})
            result['well_mixed']=not any(r[0].casefold().startswith(excluded) for r in fields)


def _sql_checks(db, sid, warnings, *, applicability=None, model=None, logs=None):
    # history._open uses a read-only URI, disables trusted schema and enforces
    # normal tables. Extend its allowlist only for these two static checks.
    def authorize(action, table, field, database, origin):
        if action == sqlite3.SQLITE_PRAGMA and table in ('quick_check', 'table_list', 'table_xinfo'):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and database == 'main' and table == 'Errors' and not origin:
            return sqlite3.SQLITE_OK
        return history._authorize(action, table, field, database, origin)
    db.set_authorizer(authorize)
    try:
        _require([r[0] for r in db.execute('PRAGMA quick_check(1)')] == ['ok'], '原结果库完整性检查没有通过。')
        _require(any(r[0:3] == ('main', 'Errors', 'table') for r in db.execute('PRAGMA table_list'))
                 and not any(r[6] for r in db.execute('PRAGMA table_xinfo("Errors")')),
                 '原结果库缺少可核对的错误记录。')
        count = 0
        for run, kind, n in db.execute('SELECT SimulationIndex, ErrorType, Count FROM Errors'):
            _require(run == sid and kind in (-1, 0) and type(n) is int and n >= 0,
                     '结果库中存在严重错误或来源不明的错误记录。')
            if kind == 0:
                count += n
        _require(count == warnings, '结果库与结束记录中的警告次数不一致。')
        inspect_outputs(applicability, model, db, logs)
    finally:
        db.set_authorizer(history._authorize)


def _eio(contents, env, version, zones):
    text = _text(contents['eplusout.eio'])
    _require(text.splitlines()[0].rstrip(',') == 'Program Version,' + version,
             '计算过程记录与数据库的版本或时间不同。')
    rows = [[x.strip() for x in r] for r in csv.reader(text.splitlines()) if r and not r[0].startswith('!')]
    weather = _one((row for row in rows if row[:1] == ['Environment'] and row[2] == 'WeatherFileRunPeriod'),
                   '原运行的气象时段')
    _require(weather[1].casefold() == env['name'].casefold(), '气象模拟时段名称与原结果库不同。')
    start, end = (dt.datetime.strptime(x, '%m/%d/%Y').date() for x in weather[3:5])
    _require((end - start).days + 1 == int(weather[6]) > 0, '原运行的气象时段起止日期与天数不符。')
    passed = []
    warmup = []
    active = False
    for row in rows:
        if row[0] == 'Environment':
            active = row == weather
        elif row[0] == 'Environment:WarmupDays' and active:
            warmup.append(int(row[1]))
        elif row[0] == 'Warmup Convergence Information':
            _require(all(row[i] == 'Pass' for i in (5, 6, 9, 10)), '原计算有房间未通过预热收敛核对。')
            if active:
                _require(row[2].casefold() == 'runperiod: ' + env['name'].casefold(),
                         '房间预热记录与气象时段不符。')
                passed.append(row[1].casefold())
    days = _one(warmup, '气象期预热天数')
    _require(days > 0 and zones and len(passed) == len(set(passed)) and sorted(passed) == sorted(zones),
             '天气期没有为每个实际房间提供完整的预热收敛记录。')
    return start, end, days, _field(rows, 'Site:Location')


def _verify(model_path, sql_path, weather_path, *, model_sha, sql_sha, weather_sha, applicability=None):
    model, sql, weather = (_entry(path, kind) for path, kind in
                           [(model_path, 'input'), (sql_path, 'result'), (weather_path, 'weather')])
    watched = [model, sql, weather]
    raw = model.small()
    epw = weather.small(limit=20 * MIB)
    _require(sha(raw) == model_sha, '原模型内容已变化，请重新核对模型。')
    _require(sql.digest(True) == sql_sha, '原结果库内容已变化，请重新核对来源。')
    _require(sha(epw) == weather_sha, '气象文件内容已变化，请重新核对原气象。')
    contents, archive = _read_package(sql.file.parent, model_sha, sql_sha, watched,
                                      dictionaries=applicability is not None)
    external = ('externalinterface', 'pythonplugin', 'schedule:file', 'construction:windowdatafile')
    fields = _objects(_text(raw), ('version', 'timestep', 'runperiod', 'zone') + external)
    _require(not any(row[0].lower().startswith(external) for row in fields),
             '原模型还引用了外部日程、文件或程序，交付包未能核实这些依赖。')
    with history._open(sql.file) as (db, schema, _):
        sims = history._simulations(db, schema)
        sim = _one(sims.values(), '原结果库的计算登记')
        done, good, blank = _flags(sim)
        version = sim['version']
        match = re.fullmatch(r'EnergyPlus, Version ((\d+\.\d+)\.\d+-[a-zA-Z0-9]+), YMD=.+', version)
        _require(match and _field(fields, 'Version')[1] in (match[2], match[1].split('-')[0]),
                 '原模型与结果库的引擎版本不同或不明确。')
        _require(sim['step_minutes'] and int(_field(fields, 'Timestep')[1]) == sim['steps_per_hour'],
                 '原模型与结果库的求解步长不同。')
        warnings, warm_warnings = _logs(contents, version)
        _sql_checks(db, sim['id'], warnings, applicability=applicability, model=raw, logs=contents)
        weather_envs, excluded = history._environments(db, sims)
        env = _one(weather_envs.values(), '结果库的正式气象模拟时段')
        zones = [r[0].strip().casefold() for r in db.execute('SELECT ZoneName FROM Zones')]
        _require(sorted(row[1].casefold() for row in fields if row[0].casefold() == 'zone') == sorted(zones),
                 '原模型与结果库的房间清单不同。')
        start, end, warmup, site = _eio(contents, env, version, zones)
        met = _weather(epw, contents, site)
        period = _field(fields, 'RunPeriod')
        _require(period[1].casefold() == env['name'].casefold()
                 and all([int(period[i]), int(period[i+1]), int(period[i+2] or day.year)] ==
                         [day.month, day.day, day.year] for i, day in [(2, start), (5, end)]),
                 '原模型与实际气象模拟的起止日期或时段名称不同。')
        dates, _ = history._calendar(db, schema, env['id'])
        _require(len(dates) == (end - start).days + 1 and dt.date(*dates[0]) == start
                 and dt.date(*dates[-1]) == end, '结果库的正式气象期未完整覆盖原模型日期。')
    for item in watched:
        item.check()
    return dict(engine=match[1], warnings=warnings, severe=0, completed=done, completed_successfully=good,
                flags_unfilled=blank, environment=env['id'], environment_name=env['name'],
                excluded_environments=sum(excluded.values()), year=start.year,
                start=start.strftime('%m-%d'), end=end.strftime('%m-%d'), days=len(dates),
                step_minutes=sim['step_minutes'], process_exit_zero=True, err_end_success=True,
                sqlite_quick_check='ok', warmup_passed=True, warmup_days=warmup,
                warmup_warnings=warm_warnings, **met,
                archive_sha256=archive,
                evidence_sha256=key([archive, model_sha, sql_sha, weather_sha]))


def verify_package(model_path, sql_path, weather_path, *, model_sha, sql_sha, weather_sha, applicability=None):
    """Return public execution evidence (no local paths) or an actionable ValueError."""
    try:
        return _verify(model_path, sql_path, weather_path, model_sha=model_sha, sql_sha=sql_sha,
                       weather_sha=weather_sha, applicability=applicability)
    except (_Issue, Problem):
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as exc:
        raise ValueError('OpenStudio 原交付包损坏或压缩格式无法核对。') from exc
    except (OSError, sqlite3.Error, UnicodeError, TypeError, KeyError, IndexError, OverflowError,
            AttributeError, StopIteration, csv.Error) as exc:
        raise ValueError('原模型、结果库、气象或交付包无法完整读取，请检查文件是否齐全且未变动。') from exc
    except ValueError as exc:
        # Low-level date and numeric parse errors may contain arbitrary file text.
        if re.match(r'[\u4e00-\u9fff]', str(exc)):
            raise
        raise ValueError('原始运行记录中存在无法辨认的日期、数值或标记。') from exc
