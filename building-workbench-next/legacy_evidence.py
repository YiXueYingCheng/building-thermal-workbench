"""Opt-in evidence for an imported catalogue. No execution of archived code."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile
from foundation import ROOT, digest, owned, read_json, sha, write_json
from history_locations import locations
from source_locations import key

_HEX = re.compile('[0-9a-f]{64}')


def _snapshot(root):
    pointer = read_json(root / 'data/current.json')
    value = read_json(owned(root / pointer['catalog'], root))
    if digest(value) != pointer['sha256']:
        raise ValueError('当前来源目录的登记摘要不匹配。')
    return value, pointer['sha256']


def _bindings(catalog):
    old = Path(catalog['legacy_root'])
    entries = {}
    for name, item in catalog['protection'].items():
        if not Path(name).is_relative_to(old):
            continue
        if (not old.is_absolute() or '..' in Path(name).parts or item.get('path') != name
                or item.get('status') != 'verified' or not _HEX.fullmatch(item.get('sha256') or '')
                or type(item.get('bytes')) is not int or item['bytes'] < 0):
            raise ValueError('旧程序目录下的来源登记不完整。')
        entries[name] = item
    if not entries:
        raise ValueError('当前目录没有需要迁移的旧来源。')
    return dict(schema=1, root=str(old), records=entries)


def _folder(root):
    p = root / 'data/legacy-evidence'
    if p.resolve() != p or p.is_symlink():
        raise ValueError('旧来源凭据目录不可重定向。')
    return p


def _local(root, inputs, checksum):
    item = inputs.get(checksum, {})
    if item.get('kind') != 'local':
        return None
    folder = root / 'data/history-locations/files'
    p = root / item['path']
    if (not p.is_relative_to(folder) or p.stem != checksum or p.resolve() != p
            or '..' in Path(item['path']).parts):
        raise ValueError('本地历史来源路径与登记不一致。')
    return p


def _paths(root, bindings, index, catalog_sha, folder):
    data = index['data']
    if (digest(data) != index['sha256'] or data['schema'] != 1
            or data['catalog'] != catalog_sha or data['bindings'] != digest(bindings)):
        raise ValueError('旧来源凭据与当前目录不匹配，请核查原登记。')
    local = set(data['local'])
    needed = {v['sha256'] for v in bindings['records'].values()}
    if not local <= needed or len(local) != len(data['local']):
        raise ValueError('本地凭据范围异常。')
    inputs = locations(root).get('inputs', {}) if local else {}
    found = {}
    for h in needed:
        p = _local(root, inputs, h) if h in local else folder / (h + '.bin')
        if p is None or p.is_symlink() or not p.is_file():
            raise ValueError('旧来源凭据缺失，请在独立目录复核并恢复。')
        found[h] = p
    return found


def _verify(root, folder, bindings, catalog_sha):
    paths = _paths(root, bindings, read_json(folder / 'index.json'), catalog_sha, folder)
    for h, path in paths.items():
        if sha(path) != h:
            raise ValueError('旧来源凭据内容不符，已停止核对。')
    return paths


def install(root, package):
    """Install only bytes already pinned by this workspace. Never overwrite a store."""
    root = Path(root).resolve()
    catalog, fingerprint = _snapshot(root)
    bindings = _bindings(catalog)
    sizes = {}
    for entry in bindings['records'].values():
        h = entry['sha256']
        if sizes.setdefault(h, entry['bytes']) != entry['bytes']:
            raise ValueError('相同来源摘要的登记字节数不一致。')
    folder = _folder(root)
    if os.path.lexists(folder):
        raise ValueError('该工作区已有凭据目录。请先核对，禁止覆盖。')
    local = []
    members = {'sha256/' + h + '.bin' for h in sizes} | {'evidence.json'}
    inputs = locations(root).get('inputs', {})
    with zipfile.ZipFile(package) as z, tempfile.TemporaryDirectory(dir=folder.parent, prefix='evidence-') as temp:
        stage = Path(temp) / 'sealed'
        stage.mkdir()
        if (set(z.namelist()) != members or len(z.namelist()) != len(members)
                or z.getinfo('evidence.json').file_size > 32*1024*1024
                or json.loads(z.read('evidence.json')) != bindings):
            raise ValueError('来源包未精确覆盖该工作区的旧登记。')
        for h, length in sizes.items():
            member = z.getinfo('sha256/' + h + '.bin')
            if member.file_size != length:
                raise ValueError('归档成员大小不符。')
            path = _local(root, inputs, h)
            if path is not None:
                if sha(path) != h:
                    raise ValueError('已有本地副本变化，不自动切换来源。')
                with z.open(member) as src:
                    if hashlib.file_digest(src, 'sha256').hexdigest() != h:
                        raise ValueError('归档成员摘要不符。')
                local.append(h)
            else:
                with z.open(member) as src, (stage / (h + '.bin')).open('xb') as dest:
                    shutil.copyfileobj(src, dest)
        data = dict(schema=1, catalog=fingerprint, bindings=digest(bindings), local=sorted(local))
        write_json(stage / 'index.json', dict(data=data, sha256=digest(data)), stage)
        _verify(root, stage, bindings, fingerprint)
        if _snapshot(root)[1] != fingerprint or os.path.lexists(folder):
            raise ValueError('核对期间来源目录已变化，请重试。')
        stage.rename(folder)
    return dict(records=len(bindings['records']), unique=len(sizes),
                reused=len(local), stored=len(sizes)-len(local))


def attach(catalog, root, catalog_sha):
    """Only overlay the read view. Keep registered relocations and frozen plans intact."""
    root = Path(root).resolve()
    catalog.pop('_archived_sources', None)
    folder = _folder(root)
    if not os.path.lexists(folder):
        return catalog
    index = folder / 'index.json'
    if not index.is_file() or index.is_symlink():
        raise ValueError('旧来源凭据索引缺失或无效。')
    bindings = _bindings(catalog)
    paths = _paths(root, bindings, read_json(index), catalog_sha, folder)
    sources = catalog['_archived_sources'] = {}
    active = catalog.setdefault('_source_locations', {})
    for name, ref in bindings['records'].items():
        h = ref['sha256']
        p = str(paths[h])
        sources[name] = (p, h)
        ident = key(ref)
        active.setdefault(ident, dict(key=ident, kind='verified_legacy_evidence',
                                      candidate=dict(path=p, sha256=h)))
    return catalog


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    print(install(ROOT, parser.parse_args().package))

