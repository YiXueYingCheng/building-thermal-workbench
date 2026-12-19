"""Keep exact, inert evidence of the rules used for one signed local calendar.

Never import these copies or redirect workspace paths. The original signed
report pins both the original filenames and SHA-256 values.
"""
from pathlib import Path
from tempfile import TemporaryDirectory

from foundation import owned, read_json, sha
from history_locations import locations, workspace_path


_RULES = frozenset({
    'calendar_warmup_review.py', 'calendar_weather.py', 'calendar_preview.py',
    'calendar_meridian.py', 'solar_timing.py', 'weather_quality.py',
    'daily_weather_calendar.py', 'weather_function_review.py', 'daily_reference.py',
    'legacy_daily.py',
})


def _rules(root, sources):
    # Only top-level application modules, never an engine, input or run plugin.
    bases = {Path(__file__).resolve().parent, Path(root).resolve()}
    bases.update(Path(origin) for origin in locations(root).get('origins', []))
    return {path: h for path, h in sources.items()
            if Path(path).name in _RULES and Path(path).parent in bases}


def _snapshot(p):
    path = p / 'rules'
    if path.resolve() != path.absolute():
        raise ValueError('日历规则存档位置无效。')
    return path


def _checked(directory, rules):
    paths = {}
    for key, expected in rules.items():
        file = directory / (Path(key).name + '.bin')
        if file.resolve() != file.absolute() or sha(file) != expected:
            raise ValueError('日历规则存档与原报告不符：' + Path(key).name)
        paths[key] = file
    return paths


def freeze(root, p, report_sha256, program=None):
    """Publish one complete set. Backfill only from an exact prior installation."""
    from result_review import folder
    from calendar_warmup_review import WORKFLOW, location
    if p != folder(root, p.name) or sha(p/'report.json') != report_sha256:
        raise ValueError('日历复核位置或报告已变化。')
    report = read_json(p/'report.json')
    if report['contract'] != WORKFLOW or report['recommendation'] != 'calendar_decision' or report['issues']:
        raise ValueError('日历仍有待核对项。')
    sources = report['verified_sources']
    rules = _rules(root, sources)
    if not rules:
        raise ValueError('缺少本次复核的日历程序依据。')
    if program is not None:
        task = read_json(p/'job.json')
        receipt = read_json(location(root, task['failure'])/'accepted.json')
        meta = read_json(p/'validity.json')
        if (task['failure'] != receipt['binding'] or task['id'] != p.name
                or meta['report'] != report_sha256 or meta['files'].keys() != sources.keys()):
            raise ValueError('原日历签收依据不完整。')
        signed_paths(root, p, receipt, report)
        for key, expected in sources.items():
            if key not in rules and sha(workspace_path(root, key)) != expected:
                raise ValueError('原日历资料已变化：' + Path(key).name)
    dest = _snapshot(p)
    if not dest.exists():
        with TemporaryDirectory(dir=p, prefix='.rules-') as tmp:
            stage = Path(tmp) / 'files'
            stage.mkdir()
            for key in rules:
                name = Path(key).name
                source = owned(program/name, program) if program is not None else Path(key)
                (stage / (name + '.bin')).write_bytes(source.read_bytes())
            _checked(stage, rules)
            if sha(p/'report.json') != report_sha256:
                raise ValueError('存档期间日历报告已变化。')
            try:
                stage.rename(dest)
            except OSError:
                if not dest.is_dir():
                    raise
    return _checked(dest, rules)


def signed_paths(root, p, receipt, report):
    """A snapshot is valid only for this exact report and accepted result."""
    from calendar_warmup_review import SCOPE, WORKFLOW
    result = p/'calendar-result.json'
    if (receipt['id'] != p.name or receipt['status'] != 'calendar_only' or receipt['scope'] != SCOPE
            or workspace_path(root, receipt['result']) != result or sha(result) != receipt['result_sha256']
            or receipt['report_sha256'] != sha(p/'report.json')):
        raise ValueError('日历采用记录与原报告或原结果不符。')
    directory = _snapshot(p)
    if not directory.exists():
        return {}  # Older workspaces still require the original live files.
    if report['contract'] != WORKFLOW:
        raise ValueError('复核用途不符。')
    return _checked(directory, _rules(root, report['verified_sources']))


def calendar_artifacts(root, result, path):
    """Resolve evidence for daily validation and calendar derivation, never for execution."""
    from calendar_warmup_review import WORKFLOW, location
    from result_review import folder
    if result.get('acceptance_scope') != WORKFLOW:
        return result['artifacts']
    review = result['scientific_review']
    p = folder(root, review['id'])
    receipt = read_json(location(root, result)/'accepted.json')
    if (Path(path) != p/'calendar-result.json' or receipt['binding']['attempt'] != result['attempt']
            or receipt['binding']['identity'] != result['identity']
            or review['id'] != receipt['id']
            or review['evidence_sha256'] != receipt['report_sha256']
            or workspace_path(root, review['evidence']) != p/'report.json'):
        raise ValueError('当地日历与原运行不匹配。')
    report = read_json(p/'report.json')
    paths = signed_paths(root, p, receipt, report)
    daily = result['daily_reference']['daily']
    from calendar_preview import calculate
    actual = calculate([d['heating_kWh'] for d in daily], [d['cooling_kWh'] for d in daily])
    if len(daily) != 365 or actual['calendar_sha256'] != report['calendar']['calendar_sha256']:
        raise ValueError('现行规则推导的全年朝向与签收日历不同，请重新复核。')
    resolved = {}
    for key, expected in result['artifacts'].items():
        name = str(paths.get(key, key))
        if name in resolved or (key in paths and expected != report['verified_sources'][key]):
            raise ValueError('日历依据重复或与原报告不符。')
        resolved[name] = expected
    return resolved
