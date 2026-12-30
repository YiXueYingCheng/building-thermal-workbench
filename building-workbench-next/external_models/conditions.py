"""Read-only preflight for a selected input and optional EPW. No model path is opened."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from . import g59b_model
from .catalog import registered_file

__all__ = ["check_conditions"]

_CORE = {"energyplus.exe": "主程序", "energyplusapi.dll": "核心运行库",
         "energy+.idd": "输入字典", "energy+.schema.epjson": "epJSON 格式文件"}


def _registered(path):
    record = json.loads(registered_file(path).small())
    data = record["data"]
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if hashlib.sha256(payload.encode()).hexdigest() != record["sha256"]:
        raise ValueError
    exe = Path(data["executable"])
    match = re.fullmatch(r"EnergyPlus, Version (\d+\.\d+\.\d+-[a-fA-F0-9]+)", data["version"])
    if not match or exe.name.casefold() != "energyplus.exe":
        raise ValueError
    manifest = {}
    for key, digest in data["engine_files"].items():
        p = Path(key)
        if p.parent != exe.parent or p.name.casefold() in manifest:
            raise ValueError
        manifest[p.name.casefold()] = digest
    return exe.parent, match[1], manifest


def _engine(version, expand, registration):
    match = re.fullmatch(r"(\d+\.\d+)(?:\.(\d+))?", version or "")
    required = match[1] if match else None
    item = dict(required=required, version=None, found=False, verified=False,
                status="请核对模型中的 EnergyPlus 版本声明。", evidence=[])
    if not required:
        return item
    item["status"] = f"未找到可核实的 EnergyPlus {required} 本机记录。"
    try:
        root, build, manifest = _registered(registration)
        item["version"] = build
        item["evidence"].append(f"工作台引擎登记记录标注为 {build}。")
        if not build.startswith(required + ".") or (match[2] and build.split("-")[0] != version):
            item["status"] = f"模型声明 {version}，当前记录为 {build}，版本不匹配。"
            return item
        item["status"] = f"未找到能读取的 EnergyPlus {required} 主程序，请核对安装。"
        registered_file(root / "energyplus.exe")
        item["found"] = True
        needed = {k: "运行库" for k in manifest if k.endswith(".dll")} | _CORE
        if expand:
            needed["expandobjects.exe"] = "模板展开程序 ExpandObjects"
        for name, component in needed.items():
            item["status"] = f"无法核实 EnergyPlus {required} 的{component}，请核对安装。"
            if not re.fullmatch(r"[a-z0-9+_.-]+", name) or Path(name).is_reserved():
                raise ValueError
            with registered_file(root / name).opening() as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if manifest.get(name) != digest:
                    item["status"] = f"EnergyPlus {required} 的{component}与清单不符，请重新核对。"
                    return item
                if name == "energy+.idd":
                    stream.seek(0)
                    head = stream.read(256).decode("ascii", errors="replace").splitlines()
                    number, revision = build.split("-")
                    if head[:2] != [f"!IDD_Version {number}", f"!IDD_BUILD {revision}"]:
                        raise ValueError
        item.update(verified=True, status=f"本机运行文件与 EnergyPlus {required} 记录相符。")
        item["evidence"].append(f"已核对输入字典版本和 {len(needed)} 份文件的 SHA-256，未启动引擎。")
        if expand:
            item["evidence"].append("已核对展开模板所需的 ExpandObjects。")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        item["evidence"].append("所需文件或登记信息缺失、无法读取或校验未通过。")
    return item


# IDF field positions count from object type = 0 in the applicable 24.1 / 26.2 dictionaries.
_FILE_FIELDS = {
    "construction:windowdatafile": (2, "file_name"),
    "chiller:electric:ashrae205": (2, "representation_file_name"),
    "coil:dx:ashrae205:performance": (2, "representation_file_name"),
    "table:independentvariable": (8, "external_file_name"),
    "table:lookup": (8, "external_file_name"),
}


def _field(obj, index, key):
    if isinstance(obj, list):
        return obj[index] if len(obj) > index else ""
    return obj.get(key, "")


def _declarations(data, filename, model, blockers, notes):
    # G59B's summary omits some external files and Treat Weather as Actual.
    text, fmt = g59b_model._text(data, filename)
    if model["format"] != fmt or model["sha256"] != hashlib.sha256(data).hexdigest():
        raise ValueError("模型与上次读取的内容不一致，请重新选择。")
    warnings = []
    if fmt == "IDF":
        objects = ((row[0].casefold(), row[1], row)
                   for row, _ in g59b_model._idf_rows(text, warnings.append))
    else:
        raw = json.loads(text)
        if any(not isinstance(group, dict) or any(not isinstance(obj, dict) for obj in group.values())
               for group in raw.values()):
            blockers.append("epJSON 中有格式异常的对象，需先核实缺失内容。")
        objects = ((typ.casefold(), name, obj)
                   for typ, group in raw.items() if isinstance(group, dict)
                   for name, obj in group.items() if isinstance(obj, dict))

    counts, actual = Counter(), {}
    for key, name, obj in objects:
        counts[key] += 1
        if key == "runperiod":
            years = (_field(obj, 4, "begin_year"), _field(obj, 7, "end_year"))
            if any(year != "" and g59b_model._int(year) is None for year in years):
                blockers.append("运行期年份不是有效整数，请核对模拟日历。")
            value = str(_field(obj, 14, "treat_weather_as_actual")).strip().casefold()
            if value not in ("", "yes", "no"):
                blockers.append("请核对运行期中是否按实际气象年份计算。")
            actual[name] = value == "yes"
        elif key == "simulationcontrol":
            value = _field(obj, 5, "run_simulation_for_weather_file_run_periods")
            if str(value).strip().casefold() not in ("", "yes", "no"):
                blockers.append("请核对模拟设置中的气象文件运行开关。")
        elif key in _FILE_FIELDS:
            if not key.startswith("table:") or _field(obj, *_FILE_FIELDS[key]):
                counts["other_file"] += 1

    if counts["simulationcontrol"] > 1:
        blockers.append("模型中有多个模拟设置，无法确定启用的运行期。")
    if any("跳过" in warning for warning in warnings):
        blockers.append("模型中有未能读取的对象，请先补齐或修正。")
    deps = []
    if n := counts["schedule:file"] + counts["schedule:file:shading"]:
        deps.append(f"模型声明 {n} 条日程或遮阳文件引用，正式计算前需绑定并核对本次使用的文件。")
    if n := counts["other_file"]:
        deps.append(f"发现 {n} 条外部数据引用，需核对窗、设备或查表数据文件。")
    if n := counts["pythonplugin:instance"]:
        deps.append(f"发现 {n} 个 Python 插件实例，需核对源码、依赖与运行环境，未加载插件。")
    elif counts["pythonplugin:searchpaths"]:
        notes.append("模型声明了 Python 插件搜索目录，未访问这些目录。")
    if any(k.startswith("externalinterface") for k in counts):
        deps.append("模型含外部接口，需提供并审查配套文件和联算环境。")
    references = {r["type"].casefold() for r in model["external_references"]}
    if "idf macro" in references:
        deps.append("模型含宏指令，需核对引用文件和展开后的模型。")
    known = {"idf macro", "schedule:file", "schedule:file:shading", "pythonplugin:instance",
             "pythonplugin:searchpaths", *_FILE_FIELDS}
    if any(not key.startswith("externalinterface") for key in references - known):
        deps.append("模型另有未核实的外部引用，请补齐并核对相关文件。")
    if any(k.startswith("groundheattransfer:") for k in counts):
        deps.append("模型含地面传热预处理对象，需核对配套工具和展开结果。")
    if any(k.startswith("energymanagementsystem:") for k in counts):
        notes.append("模型含 EMS 控制，实际运行时可能改写日程或设定值。")
    expand = any(k.startswith(("hvactemplate:", "groundheattransfer:")) for k in counts)
    if expand:
        notes.append("模型含需展开的对象，正式计算前要核对展开结果。")
    if deps:
        blockers.extend(deps)
        notes.append("未沿模型中的路径查找文件，也未按同名文件自动配对。")
    return expand, actual, deps, any(k.startswith("sizingperiod:weatherfile") for k in counts)


_HEADERS = ("LOCATION", "DESIGN CONDITIONS", "TYPICAL/EXTREME PERIODS", "GROUND TEMPERATURES",
            "HOLIDAYS/DAYLIGHT SAVINGS", "COMMENTS 1", "COMMENTS 2", "DATA PERIODS")
_DAY = timedelta(days=1)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _check_calendar(periods, blockers):
    for i, period in enumerate(periods, start=1):
        try:
            dates = []
            for side in ("begin", "end"):
                year = period[side + "_year"]
                dates.append(date(2000 if year is None else year, period[side + "_month"],
                                  period[side + "_day_of_month"]))
        except (OverflowError, TypeError, ValueError):
            blockers.append(f"第 {i} 个运行期的起止日期无效或不完整，请核对模拟日历。")
            continue
        if period["begin_year"] and period["end_year"] and dates[1] < dates[0]:
            blockers.append(f"第 {i} 个运行期的结束日期早于开始日期。")
        weekday = (period["day_of_week_for_start_day"] or "").casefold()
        if weekday and (weekday not in _WEEKDAYS
                        or (period["begin_year"] and weekday != _WEEKDAYS[dates[0].weekday()])):
            blockers.append(f"第 {i} 个运行期的起始星期无效或与起始日期不符，请核对模拟日历。")


class _WeatherError(ValueError):
    """Messages are local, never constructed from file contents."""


def _header_date(value):
    parts = [int(part) for part in value.split("/")]
    if len(parts) not in (2, 3):
        raise _WeatherError("EPW 数据段日期格式无法确认。")
    month, day = parts[:2]
    year = parts[2] if len(parts) == 3 else None
    date(year if year is not None else 2000, month, day)
    return year, month, day


def _station_text(value):
    value = value.strip()
    if re.search(r"\\|://|^[a-z]:/|^/|(?:token|password|api_key)\s*=", value, flags=re.I):
        return None
    return " ".join(value.split())[:160] or None


def _read_epw(raw, result, blockers):
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    heads = [next(reader) for _ in _HEADERS]
    for row, label in zip(heads, _HEADERS):
        accepted = (label, "HOLIDAYS/DAYLIGHT SAVING") if label == _HEADERS[4] else (label,)
        if not row or row[0].strip().upper() not in accepted:
            raise _WeatherError("EPW 的八行表头不完整或顺序不正确。")
    loc = heads[0]
    if len(loc) != 10:
        raise _WeatherError("EPW 地点表头不完整。")
    lat, lon, zone, elev = map(float, loc[6:])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180 and -12 <= zone <= 14 and math.isfinite(elev)):
        raise _WeatherError("请核对 EPW 的经纬度、时区和海拔。")
    result.update(city=_station_text(loc[1]), country=_station_text(loc[3]),
                  source=_station_text(loc[4]), station=_station_text(loc[5]),
                  latitude=lat, longitude=lon, time_zone=zone, elevation=elev)
    periods = heads[-1]
    count, freq = map(int, periods[1:3])
    if count < 1 or len(periods) != 3 + 4 * count or freq <= 0 or 60 % freq:
        raise _WeatherError("EPW 数据段数量或每小时记录数无法确认。")
    result["records_per_hour"] = freq
    bounds = [(_header_date(periods[i]), _header_date(periods[i+1])) for i in range(5, len(periods), 4)]
    minutes = 60 // freq
    days, years, minute_start, invalid = [], set(), None, 0
    for row in reader:
        if not row:
            continue
        i = result["rows"]
        result["rows"] += 1
        if len(row) != 35:
            raise _WeatherError(f"EPW 第 {i+1} 条记录列数有误，请核对原文件。")
        try:
            if not all(math.isfinite(float(row[j])) for j in (6, 7, 8, 9, 14, 15, 20, 21)):
                invalid += 1
        except ValueError:
            invalid += 1
        year, month, day, hour, minute = map(int, row[:5])
        date(2000, month, day)
        if year < 0 or year > 9999:
            raise _WeatherError("EPW 记录年份无效。")
        years.add(year)
        if minute_start is None:
            minute_start = minute
        if i % (24 * freq) == 0:
            days.append((year, month, day))
        if (minute_start not in (0, minutes) or minute != minute_start + minutes * (i % freq)
                or hour != (i // freq) % 24 + 1 or (year, month, day) != days[-1]):
            raise _WeatherError(f"EPW 第 {i+1} 条附近有时刻缺失、重复或顺序异常。")
    result["years"] = sorted(years)
    if invalid:
        blockers.append(f"EPW 有 {invalid} 条记录的主要气象字段无法读取，请核对原文件。")
    if not days or result["rows"] % (24 * freq):
        raise _WeatherError("EPW 缺少记录或末日数据不完整。")
    if heads[4][1].strip().casefold() == "no" and any(stamp[1:] == (2, 29) for stamp in days):
        blockers.append("EPW 含 2 月 29 日，但表头标注不使用闰日，请核对气象日历。")

    segments = []
    pos = 0
    for start, end in bounds:
        if pos == len(days) or days[pos][1:] != start[1:] or (start[0] and days[pos][0] != start[0]):
            raise _WeatherError("EPW 数据段起点与记录不符。")
        begin = pos
        while pos < len(days):
            year, month, day = days[pos]
            if pos > begin:
                previous = days[pos-1][1:]
                tomorrow = date(2000, *previous) + _DAY
                if (month, day) != (tomorrow.month, tomorrow.day) and (previous, month, day) != ((2, 28), 3, 1):
                    raise _WeatherError("EPW 存在缺日、重复日期或日期乱序。")
            pos += 1
            if (month, day) == end[1:] and (not end[0] or year == end[0]):
                break
        else:
            raise _WeatherError("EPW 数据段未覆盖表头标注的结束日期。")
        segments.append(days[begin:pos])
    if pos != len(days):
        raise _WeatherError("EPW 记录超出表头标注的数据段。")
    return segments


def _covers(segment, period, actual):
    # A typical year may be assembled from different years. In actual-weather
    # mode the complete timeline must instead identify consecutive real dates.
    start_year, end_year = period["begin_year"], period["end_year"]
    first = period["begin_month"], period["begin_day_of_month"]
    last = period["end_month"], period["end_day_of_month"]
    if actual:
        if start_year is None or end_year is None:
            raise _WeatherError("模型要求按实际气象年份计算，请核实运行期的起止年份。")
        begin, end = date(start_year, *first), date(end_year, *last)
        if end < begin:
            raise _WeatherError("运行期结束日期早于开始日期。")
        try:
            left = date(*segment[0])
            return (left <= begin <= end <= date(*segment[-1]) and
                    all(date(*stamp).toordinal() == left.toordinal() + i for i, stamp in enumerate(segment)))
        except ValueError:
            return False
    present = {(month, day) for _, month, day in segment}
    if start_year is None and end_year is None:
        # Anchor at a leap year only if the selected weather contains Feb 29.
        year = 2000 if (2, 29) in present or (2, 29) in (first, last) else 2001
        start_year = year - int(last < first and first > (2, 29))
    if start_year is None:
        raise _WeatherError("运行期只给出了结束年份，请核对开始年份。")
    if end_year is None:
        end_year = start_year + int(last < first)
    begin, end = date(start_year, *first), date(end_year, *last)
    if end < begin:
        raise _WeatherError("运行期结束日期早于开始日期。")
    # Month/day membership repeats after a year. Bound the work even for long spans.
    for i in range(min(366, (end - begin).days + 1)):
        day = begin + timedelta(days=i)
        if (day.month, day.day) not in present:
            return False
    if (2, 29) not in present and (end - begin).days >= 366:
        for year in range(start_year, min(end_year, start_year+8) + 1):
            try:
                if begin <= date(year, 2, 29) <= end:
                    return False
            except ValueError:
                continue
    return True


def _weather(raw, model, periods, actual, blockers, notes):
    result = dict(city=None, country=None, station=None, source=None, latitude=None, longitude=None,
                  time_zone=None, elevation=None, rows=0, records_per_hour=None, years=[],
                  sha256=hashlib.sha256(raw).hexdigest(), covered=None, coverage="")
    try:
        segments = _read_epw(raw, result, blockers)
        site = model["weather"]
        differences = [label for key, label in (("latitude", "纬度"), ("longitude", "经度"),
                                                 ("time_zone", "时区"), ("elevation", "海拔"))
                       if site.get(key) is not None and site[key] != result[key]]
        if differences:
            notes.append("所选气象站与模型地点的" + "、".join(differences) + "不同，请确认站点选择。")
        elif site.get("latitude") is None or site.get("longitude") is None:
            notes.append("模型地点坐标不完整，无法确认与所选气象站是否一致。")
        n, steps = result["records_per_hour"], model["simulation"]["steps_per_hour"]
        label = f"{sum(map(len, segments))} 天，共 {result['rows']} 条记录。"
        if not periods:
            result["coverage"] = label + "没有已启用的气象运行期可供核对。"
            return result
        if n > 1 and n != steps:
            blockers.append("EPW 每小时有多条记录，请核对记录数与模型每小时步数。")
        if not any(actual.values()):
            source = "EPW 含多个来源年份。" if len(result["years"]) > 1 else ""
            notes.append(source + "本次按月日核对运行期，气象记录年份与模拟日历分开处理。")
        elif not all(actual.values()):
            notes.append("各运行期的年份要求不同，已按各自设置核对。")
        else:
            notes.append("模型要求使用实际气象年份，本次按年月日核对。")
        for i, period in enumerate(periods, start=1):
            precise = actual.get(period["name"], False)
            if not any(_covers(segment, period, precise) for segment in segments):
                mode = "按实际年月日" if precise else "按月日"
                raise _WeatherError(f"EPW {mode}未覆盖第 {i} 个运行期，请核对气象与日历。")
        result.update(covered=True, coverage=label + f"已覆盖 {len(periods)} 个运行期。")
    except _WeatherError as e:
        result.update(covered=False, coverage=str(e))
        blockers.append(result["coverage"])
    except (StopIteration, ValueError, TypeError, IndexError, OverflowError, csv.Error):
        result.update(covered=False, coverage="无法核实 EPW 的表头、时刻或模型运行期日期，请检查原文件。")
        blockers.append(result["coverage"])
    return result


def check_conditions(data: bytes, filename: str, model: dict, weather: bytes | None,
                     *, base: Path, registration: Path | None = None) -> dict:
    """Use only trusted, server-selected engine records and in-memory model/weather bytes."""
    blockers, notes = [], []
    expand, actual, deps, weather_sizing = _declarations(data, filename, model, blockers, notes)
    registration = registration or Path(base).absolute() / "data/runtime-registration.json"
    engine = _engine(model["version"], expand, Path(registration))
    if not engine["verified"]:
        blockers.insert(0, engine["status"])
    sim = model["simulation"]
    periods = sim["periods"] if sim["weather_run"] is not False else []
    _check_calendar(periods, blockers)
    sizing = sim["sizing_run"] is not False
    if sim["weather_run"] is False:
        notes.append("模型关闭了气象文件运行期。")
    elif periods and sim["weather_run"] is None:
        notes.append("模型未明确气象运行开关，本次按已声明的运行期检查。")
    if weather_sizing and sizing:
        notes.append("模型还引用气象文件中的设计时段，其覆盖范围需要另行核对。")
    elif not periods and not (sizing and sim["design_days"]):
        blockers.append("未找到已启用的运行期或设计日，请核对模拟设置。")
    if weather is None:
        met = None
        if periods or (sizing and weather_sizing):
            blockers.append("请手动选择本次计算使用的 EPW 气象文件。")
    else:
        met = _weather(weather, model, periods, actual, blockers, notes)
        notes.append("尚未评估气象数据质量，也无法据此确认历史计算使用过这份 EPW。")
    notes.append("本次只检查输入条件，未执行模拟，无法据此保证计算成功。")
    return dict(engine=engine, weather=met, dependencies=deps,
                blockers=list(dict.fromkeys(blockers)), notes=notes)

