"""Resolve the meridian warning for the calendar of a frozen, source-verified EPW."""
import csv
import math
import re
from pathlib import Path
from urllib.parse import urlparse

import solar_timing
import weather_quality
from calendar_warmup_review import current_report, signature
from foundation import read_json, sha, write_json
from history_locations import input_path
from output_storage import attempt_folder


WARNING = re.compile(r'Standard Time Meridian and Time Zone differ by more than 1, Difference="[-+]?\d+(?:\.\d+)?"')


def check(root, run, refs):
    case = read_json(run/'launch.json')['case']
    expected = case['dependencies'][case['weather']]
    epw = input_path(root, case['weather'], expected)
    source_file = root/'verification/weather-sources'/(expected+'.json')
    if not source_file.is_file() or refs.get(str(epw)) != expected:
        raise ValueError('尚缺与冻结气象文件逐字节一致的公开来源记录。')
    source_hash = sha(source_file)
    source = read_json(source_file)
    url = urlparse(source['url'])
    if (url.scheme, url.netloc) != ('https', 'energyplus-weather.s3.amazonaws.com') or (
            source['download_sha256'] != expected or source['local_sha256'] != expected):
        raise ValueError('来源回执与当前冻结气象不符。')
    _, raw = weather_quality.read_snapshot(epw, expected)
    if raw is None:
        raise ValueError('冻结气象文件已变化。')
    basic = weather_quality.inspect(raw)
    header = basic['header']
    if basic['status']=='issues' or not basic['timeline']['complete']:
        raise ValueError('逐时气象完整性核对未通过。')
    eio = run/'run/eplusout.eio'
    eio_hash = sha(eio)
    with eio.open(encoding='utf8', errors='replace', newline='') as stream:
        sites = [row for row in csv.reader(stream) if row and row[0].strip()=='Site:Location']
    model_sites = list(read_json(run/'model.epJSON')['Site:Location'].values())
    if len(sites)!=1 or len(sites[0])<6 or len(model_sites)!=1:
        raise ValueError('缺少唯一的模型和引擎实际地点。')
    coords = [float(header[k]) for k in ('latitude','longitude','timezone','elevation')]
    model = [float(model_sites[0][k]) for k in ('latitude','longitude','time_zone','elevation')]
    actual = list(map(float, sites[0][2:6]))
    if (not all(math.isclose(a,b,rel_tol=0,abs_tol=0.00001) and math.isclose(a,c,rel_tol=0,abs_tol=.0051)
                for a,b,c in zip(coords,model,actual)) or abs(coords[1]/15-coords[2])<=1):
        raise ValueError('气象、模型与引擎地点或警告成因不一致。')
    solar = solar_timing.inspect(raw,basic)
    if (solar['status'] not in ('no_strong_clue','component_convention') or solar['night']['clue']
            or solar['valid_solar_hours'] != 8760):
        raise ValueError('太阳辐射时序仍有偏移线索或有效数据不足。')
    evidence = dict(source=source['url'], station=header['station'], latitude=coords[0],
                    longitude=coords[1], timezone=coords[2], solar=solar)
    files = {str(source_file):source_hash, str(eio):eio_hash}
    for path in (__file__, solar_timing.__file__, weather_quality.__file__):
        files[str(Path(path).resolve())] = sha(path)
    return evidence,files


def supplement(root, folder):
    report = read_json(folder/'report.json')
    warnings = [w for w in report['warnings'] if WARNING.fullmatch(w)]
    if len(warnings)!=1 or report['issues']!=['另有未核对的引擎警告：'+warnings[0]]:
        return
    root = Path(root)
    task = read_json(folder/'job.json')
    run = attempt_folder(root,task['failure']['attempt'])
    refs = report['verified_sources']
    try:
        evidence,files = check(root,run,refs)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        # The original blocking issue remains in force when evidence is missing.
        report['meridian_pending'] = str(exc)
        files = {}
    else:
        report.update(meridian_check=evidence, issues=[], recommendation='calendar_decision',
                      title='原版气象与地点一致，切换日期稳定，可附说明采用当地日历')
        report['limits'].append('按原版 EPW 的当地标准时推导日历。小时内太阳辐射的计时仍有不确定性；本次核查限于该气象下的日历用途。')
    if not current_report(folder) or any(sha(path)!=expected for path,expected in files.items()):
        raise ValueError('核对期间原文件发生变化，请重新试算。')
    valid = read_json(folder/'validity.json')
    valid['files'].update(signature(files))
    refs.update(files)
    write_json(folder/'report.json', report, root)
    valid['report'] = sha(folder/'report.json')
    write_json(folder/'validity.json', valid, root)
