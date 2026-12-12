"""Share verified immutable files when publishing a new model-input bundle."""
import hashlib
import os
import re
import stat
import uuid
from collections import defaultdict

from foundation import read_json, replace_with_retry


def regular_file(path):
    info = path.lstat()
    if (stat.S_ISREG(info.st_mode) and path.resolve() == path
            and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        return info
    return None


def published_files(directory):
    index = defaultdict(list)
    for folder in directory.glob('inputs_*'):
        if not re.fullmatch(r'inputs_[0-9a-f]{32}', folder.name):
            continue
        try:
            path = folder / 'manifest.json'
            if not regular_file(path):
                continue
            manifest = read_json(path)
            if manifest['id'] != folder.name:
                continue
            for name, checksum in artifacts(manifest['cases'], manifest['identity']['record']):
                index[checksum].append(folder / name)
        except (OSError, KeyError, TypeError, ValueError, RuntimeError):
            # An unavailable old bundle must not prevent a new one from publishing.
            continue
    return index


def artifacts(cases, record_checksum):
    yield 'record.json', record_checksum
    for row in cases:
        if re.fullmatch(r'[0-9]+\.epJSON',row['model_file']):
            yield row['model_file'], row['model_sha256']
        if row.get('audit') and re.fullmatch(r'audit-[0-9]+\.json',row['audit']['file']):
            yield row['audit']['file'], row['audit']['sha256']


def file_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def share_verified_file(source, target, checksum):
    """Link under a new name first. Keep the generated copy if linking fails."""
    temporary = target.with_name('.share-' + uuid.uuid4().hex)
    try:
        src, dst = regular_file(source), regular_file(target)
        if not src or not dst or src.st_size != dst.st_size:
            return False
        if os.path.samestat(src, dst):
            return file_hash(target) == checksum
        if any(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY for info in (src, dst)):
            return False
        os.link(source, temporary)
    except OSError:
        return False
    try:
        if file_hash(temporary) != checksum or file_hash(target) != checksum:
            return False
        replace_with_retry(temporary, target)
        return True
    except OSError:
        return False
    finally:
        temporary.unlink(missing_ok=True)


def share_bundle_files(staging, cases, record_checksum):
    # A process may have stopped between linking and replacing. Such names are
    # private to the unpublished staging bundle and never belong in its manifest.
    for leftover in staging.glob('.share-*'):
        if re.fullmatch(r'\.share-[0-9a-f]{32}', leftover.name):
            leftover.unlink(missing_ok=True)
    index = published_files(staging.parent)
    for name, checksum in artifacts(cases, record_checksum):
        for source in index.get(checksum, ()):
            if share_verified_file(source, staging / name, checksum):
                break
