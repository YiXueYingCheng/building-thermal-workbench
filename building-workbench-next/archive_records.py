"""Browse locally registered archived files and explicitly verify one registered original."""
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import threading

from foundation import digest, now, read_json, write_json

_LOCK = threading.Lock()


def location(root, filename):
    return Path(root) / 'data' / 'storage-management' / filename


def register(root):
    try:
        box = read_json(location(root, 'archive-register.json'))
    except FileNotFoundError:
        return None, {}
    data = box['data']
    if data['schema'] != 1 or digest(data) != box['sha256']:
        raise ValueError('归档登记的校验值有变化，请核对工作区清理回执。')
    return box['sha256'], data


def checks(root, revision):
    try:
        saved = read_json(location(root, 'archive-checks.json'))
    except FileNotFoundError:
        return {}
    return saved['items'] if saved['revision'] == revision else {}


def listing(root):
    revision, data = register(root)
    if not revision:
        return dict(revision=None, files=[], batches={}, checks={})
    with _LOCK:
        return dict(**data, revision=revision, checks=checks(root, revision))


def original(base, relative):
    base = Path(base)
    name = PureWindowsPath(relative)
    if (not base.is_absolute() or '..' in base.parts or str(base).startswith('\\\\')
            or name.drive or name.root or not name.parts or '..' in name.parts
            or any(':' in part or part.endswith((' ', '.')) or PureWindowsPath(part).is_reserved() for part in name.parts)):
        raise ValueError('归档原件路径超出登记范围。')
    return base.joinpath(*name.parts)


def _inspect(base, entry):
    path = original(base, entry['source'])
    try:
        if base.resolve(strict=True) != base:
            return dict(status='redirected')
    except FileNotFoundError:
        return dict(status='unavailable')
    # Walk only the registered tree; its parents can have separate permissions.
    for part in [p for p in reversed(path.parents) if p.is_relative_to(base)] + [path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            return dict(status='unavailable' if part == base or part in base.parents else 'missing')
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            return dict(status='redirected')
        if part != path and not stat.S_ISDIR(info.st_mode):
            return dict(status='unavailable')
    if not stat.S_ISREG(info.st_mode):
        return dict(status='not_file')
    if info.st_size != entry['bytes']:
        return dict(status='mismatch', actual_bytes=info.st_size)
    def identity(s):
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns
    with path.open('rb') as stream:
        if identity(os.fstat(stream.fileno())) != identity(info):
            return dict(status='changed')
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if identity(os.fstat(stream.fileno())) != identity(info) or identity(path.lstat()) != identity(info):
            return dict(status='changed')
    return dict(status='match' if actual == entry['sha256'] else 'mismatch',
                actual_sha256=actual, actual_bytes=info.st_size)


def verify(root, revision, file_id):
    current, data = register(root)
    if not current or revision != current:
        raise ValueError('归档登记已更新，请重新打开归档记录。')
    if not isinstance(file_id, str) or not re.fullmatch('[a-f0-9]{64}', file_id):
        raise ValueError('请选择已登记的归档文件。')
    entry = next((f for f in data['files'] if f['sha256'] == file_id), None)
    if not entry:
        raise ValueError('当前归档登记中没有这个文件。')
    try:
        result = _inspect(Path(data['archive_root']), entry)
    except PermissionError:
        result = dict(status='denied')
    except OSError as exc:
        result = dict(status='unavailable' if getattr(exc, 'winerror', None) in (15, 21, 53, 55, 67, 1117, 1167) else 'unreadable')
    result['checked_at'] = now()
    with _LOCK:
        if register(root)[0] != revision:
            raise ValueError('核对期间归档登记发生变化，请重新打开归档记录。')
        items = checks(root, revision)
        result['last_match'] = result['checked_at'] if result['status'] == 'match' else items.get(file_id, {}).get('last_match')
        items[file_id] = result
        write_json(location(root, 'archive-checks.json'), dict(revision=revision, items=items), root)
    return result
