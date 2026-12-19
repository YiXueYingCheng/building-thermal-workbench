"""One-time preservation of evidence bound to saved queue calendars.

Only registered path/hash pairs are eligible. No executable is loaded from the
evidence folder. Frozen input manifests and strict submit checks stay unchanged.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile

from foundation import ROOT, digest, read_json, write_json
from source_locations import key


def _folder(root):
    folder = root / 'data/calendar-evidence'
    if folder.resolve() != folder or folder.is_symlink():
        raise ValueError('日历凭据目录不可重定向。')
    return folder


def _checked(path, checksum):
    if path.resolve() != path or not path.is_file() or path.is_symlink():
        raise ValueError('日历依据缺失或被重定向。')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != checksum:
            raise ValueError('日历依据内容不符。')


def _auxiliary(root, origin):
    """Only follow pinned sources from accepted reports and hashed snapshots."""
    for report in (root / 'verification/result-reviews').glob('review_*/acceptance.json'):
        folder = report.parent
        outcome = folder / 'outcome.json'
        if not outcome.is_file():
            continue
        evidence = read_json(outcome)
        selected = [item for item in evidence.get('verified_sources', [])
                    if Path(item['path']).is_relative_to(origin)]
        if not selected:
            continue
        accepted = read_json(report)
        job = read_json(folder / 'job.json')
        if (folder.resolve() != folder or job['id'] != folder.name
                or job['batch'] != accepted['batch'] or job['index'] != accepted['index']
                or accepted['status'] != 'accepted_with_notes' or evidence.get('passed') is not True):
            raise ValueError('日历关联的复核记录不完整。')
        _checked(outcome, read_json(folder / 'report.json')['evidence_sha256'])
        yield from selected
    for path in (root / 'data/coverage-results').glob('observed_*.json'):
        data = read_json(path)
        if path.resolve() != path or digest(data) != path.stem.removeprefix('observed_'):
            raise ValueError('对照快照内容与编号不符。')
        for case in data['cases'].values():
            proof = case.get('evidence') or {}
            review = proof.get('scientific_review') or {}
            for info, name, checksum in [(proof, 'result_path', 'result_sha256'),
                                         (review, 'evidence', 'evidence_sha256')]:
                if info.get(name) and Path(info[name]).is_relative_to(origin):
                    yield dict(path=info[name], sha256=info[checksum])


def _mapping(root):
    from history_locations import locations
    if not os.path.lexists(_folder(root)) and not locations(root):
        return {}
    from manage import current
    return current(root)


def check_manifest(reader, root, record, sources):
    """Only consult alternate locations for exact active calendar evidence.

    Keep all unrelated inputs, engine files and runtime dependencies strict.
    """
    from calendar_library import active_references, verify_reference
    from source_locations import resolve
    from history_locations import locations
    if not os.path.lexists(_folder(root)) and not locations(root):
        for src in sources:
            reader.check(src)
        return set()
    allowed = set()
    for ref in active_references(record):
        if ref['snapshot']['content'].get('schema_version') != 2:
            continue
        for row in verify_reference(ref)['content']['sites']:
            for item in [*row['evidence'], row['daily'], row['result']]:
                allowed.add((item['path'], item['sha256']))
    view = _mapping(root) if allowed else {}
    changed = set()
    for src in sources:
        if view and (src['path'], src['sha256']) in allowed:
            target, loc = resolve(src, view)
            if loc and (loc.get('kind') in ('verified_calendar_evidence', 'verified_workspace_copy')
                        or loc.get('action') == 'register'):
                if target['path'] != src['path']:
                    changed.add(src['path'])
                reader.check(target)
                continue
        reader.check(src)
    return changed


def reviewed_sources(root, refs, already_accepted):
    """A previous acceptance can recheck archived proof. No new decision uses it."""
    from history_locations import input_path
    view = _mapping(root) if already_accepted and os.path.lexists(_folder(root)) else {}
    for ref in refs:
        p = input_path(root, ref['path'], ref['sha256'])
        if view and p == Path(ref['path']):
            row = view.get('_source_locations', {}).get(key(ref))
            if row and row.get('kind') == 'verified_calendar_evidence':
                p = Path(row['candidate']['path'])
        yield p, ref['sha256']



def _collect(root, origin):
    from component_library import Library
    from calendar_library import verify_reference, snapshot_reference
    from legacy_evidence import _snapshot
    _, fingerprint = _snapshot(root)
    if not origin.is_dir() or origin in root.parents or root == origin or root in origin.parents:
        raise ValueError('请指定独立的原工作区。')
    pairs, versions = {}, []
    for cal in Library(root).all('calendar'):
        if cal['content'].get('schema_version') != 2:
            continue
        verify_reference(snapshot_reference(cal))
        selected = False
        for site in cal['content']['sites']:
            refs = [*site['evidence'], site['daily'], site['result']]
            if site.get('rule_source'):
                refs.append(site['rule_source'])
            for ref in refs:
                path = Path(ref['path'])
                if not path.is_relative_to(origin):
                    continue
                h = ref['sha256']
                if ('..' in path.parts or path.resolve() != path or str(path.resolve()) != str(path)
                        or not re.fullmatch('[0-9a-f]{64}', h)
                        or ref.get('expected_sha256', h) != h
                        or pairs.setdefault(str(path), h) != h):
                    raise ValueError('日历凭据路径或版本不唯一，停止迁移。')
                selected = True
        if selected:
            versions.append(cal['sha256'])
    if not pairs:
        raise ValueError('原工作区内未找到已绑定的队列日历依据。')
    for ref in _auxiliary(root, origin):
        path, h = Path(ref['path']), ref['sha256']
        if ('..' in path.parts or str(path.resolve()) != str(path) or not re.fullmatch('[0-9a-f]{64}', h)
                or pairs.setdefault(str(path), h) != h):
            raise ValueError('复核依据路径或摘要不一致。')
    return dict(schema=1, catalog=fingerprint, origin=str(origin),
                versions=sorted(versions), records=pairs)


def _paths(root, folder, catalog_sha):
    index = folder / 'index.json'
    if not index.is_file() or index.is_symlink() or index.resolve() != index:
        raise ValueError('日历凭据索引缺失或被重定向。')
    box = read_json(index)
    data = box['data']
    origin = Path(data['origin'])
    if (digest(data) != box['sha256'] or data['schema'] != 1 or data['catalog'] != catalog_sha
            or not origin.is_absolute() or not data['records'] or not data['versions']):
        raise ValueError('日历凭据索引与当前工作区不匹配。')
    local = {}
    for name, h in data['records'].items():
        if ('..' in Path(name).parts or not Path(name).is_relative_to(origin)
                or not re.fullmatch('[0-9a-f]{64}', h)):
            raise ValueError('日历凭据登记无效。')
        if h not in local:
            path = folder / (h + '.bin')
            # The containing folder has already been checked. Reject leaf
            # redirections without resolving the whole path hundreds of times.
            try:
                entry = path.lstat()
            except FileNotFoundError as exc:
                raise ValueError('日历依据缺失。') from exc
            if not stat.S_ISREG(entry.st_mode) or getattr(entry, 'st_file_attributes', 0) & 0x400:
                raise ValueError('日历依据被重定向。')
            local[h] = path
    return data, local


def _additional(folder):
    extra = folder / 'additional'
    if extra.resolve() != extra or extra.is_symlink():
        raise ValueError('补充日历凭据目录不可重定向。')
    return extra


def _independent(primary, extra):
    first, second = Path(primary['origin']), Path(extra['origin'])
    if first.is_relative_to(second) or second.is_relative_to(first):
        raise ValueError('补充来源须在原凭据目录范围之外。')


def install(root, origin, *, additional=False):
    """Read original bytes once, recheck staged bytes, publish only on success."""
    root, origin = Path(root).resolve(), Path(origin).resolve()
    primary = _folder(root)
    folder = _additional(primary) if additional else primary
    if os.path.lexists(folder):
        raise ValueError('已存在日历凭据，禁止覆盖。')
    data = _collect(root, origin)
    if additional:
        initial, _ = _paths(root, primary, data['catalog'])
        _independent(initial, data)
    stored = set()
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix='cal-') as tmp:
        stage = Path(tmp) / 'sealed'
        stage.mkdir()
        for name, h in data['records'].items():
            path = Path(name)
            if h in stored:
                _checked(path, h)
                continue
            if path.resolve() != path or path.is_symlink() or not path.is_file():
                raise ValueError('原日历依据已被重定向。')
            with path.open('rb') as src, (stage / (h + '.bin')).open('xb') as dest:
                shutil.copyfileobj(src, dest, length=1024*1024)
            stored.add(h)
        write_json(stage / 'index.json', dict(data=data, sha256=digest(data)), stage)
        actual, local = _paths(root, stage, data['catalog'])
        if actual != data:
            raise ValueError('暂存的日历凭据清单有变化。')
        for h, path in local.items():
            _checked(path, h)
        if (_collect(root, origin) != data or os.path.lexists(folder) or _folder(root) != primary
                or (additional and (_additional(primary) != folder
                                     or _paths(root, primary, data['catalog'])[0] != initial))):
            raise ValueError('迁移过程中登记有变化。')
        stage.rename(folder)
    return dict(versions=len(data['versions']), records=len(data['records']), unique=len(stored))


def attach(catalog, root, catalog_sha):
    """Supply exact read locations to VerifiedReader, preserving explicit choices."""
    root = Path(root).resolve()
    folder = _folder(root)
    if not os.path.lexists(folder):
        return catalog
    groups = [_paths(root, folder, catalog_sha)]
    extra = _additional(folder)
    if os.path.lexists(extra):
        other = _paths(root, extra, catalog_sha)
        _independent(groups[0][0], other[0])
        groups.append(other)
    active = catalog.setdefault('_source_locations', {})
    for data, local in groups:
        for name, h in data['records'].items():
            # Do not revisit a retired disk or override an explicit selection.
            ident = digest(dict(path=name, sha256=h))
            active.setdefault(ident, dict(key=ident, kind='verified_calendar_evidence',
                                          candidate=dict(path=str(local[h]), sha256=h)))
    return catalog


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('origin', type=Path)
    parser.add_argument('--additional', action='store_true', help='为已登记的外部运行目录补充日历凭据')
    args = parser.parse_args()
    print(install(ROOT, args.origin, additional=args.additional))

