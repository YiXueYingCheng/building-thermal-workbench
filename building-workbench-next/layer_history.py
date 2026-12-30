"""Display-only layer provenance for an already bound historical model.

Use the executed input, never the editable recipe.  No SQL queries, plan changes
or persistent cache.  Directory views verify each distinct model file at most once per request.
"""
from functools import lru_cache
from contextlib import closing
from pathlib import Path
import hashlib
import math
import re
import sqlite3

from foundation import digest, loads, owned, read_json
import layer_audit

_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError)
_LIMIT = 32 * 1024**2
_KINDS = ('BuildingSurface:Detailed', 'FenestrationSurface:Detailed')


def _tag(sha, status, detail):
    return dict(status=status, model_sha256=sha, detail=detail)


def unknown(sha, reason='缺少可核对的历史运行模型。'):
    return _tag(sha, 'unknown', reason)


def _mark(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _registrations(root):
    folder = root / 'data'
    pointer = folder / 'current.json'
    catalog = owned(root / read_json(pointer)['catalog'], root)
    files = [pointer, catalog, *sorted((folder / 'imported-buildings').glob('import_*.json'))]
    # Corrected sources are registered transactionally in the drafts store.
    for name in ('ordinary-buildings.json', 'drafts.sqlite', 'drafts.sqlite-wal'):
        if (folder / name).exists():
            files.append(folder / name)
    return _sources(root, tuple((p, _mark(p)) for p in files))


@lru_cache(maxsize=3)
def _sources(root, marks):
    # Reuse the normal digest-checked registrations. Expiry follows their files,
    # not a draft revision or the last building opened in the editor.
    from manage import current
    sources = current(root).get('ordinary_buildings', {})
    if any(_mark(p) != stamp for p, stamp in marks):
        raise ValueError('读取期间建筑来源登记有变化。')
    return tuple(sources.values())


def _geometry(model):
    # Construction names change with optical edits and outer insulation.
    # Include rooms, complete polygons, openings, adjacency and orientation.
    building, = model['Building'].values()
    faces = {kind: {name: {k:v for k,v in item.items() if k != 'construction_name'}
                    for name,item in model.get(kind, {}).items()} for kind in _KINDS}
    return dict(north=building.get('north_axis', 0), rules=model.get('GlobalGeometryRules'),
                zones=model['Zone'], spaces=model.get('Space'), surfaces=faces)


@lru_cache(maxsize=12)
def _reference(path, checksum, stamp):
    if stamp[2] > _LIMIT:
        raise ValueError('来源模型超出核对范围。')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum or _mark(path) != stamp:
        raise ValueError('来源模型与已登记指纹不符。')
    return _geometry(loads(raw.decode('utf-8-sig')))


def _native(source):
    native = source.get('native_import') or {}
    sha = native.get('source_sha256')
    return (source['building'].get('definition_status') == 'checked_energyplus_import'
            and sha and source.get('evidence', {}).get('source_sha256') == sha
            and any(r['sha256'] == sha for r in source['source_refs'])
            and source['snapshot_id'] == digest({k:v for k,v in source.items() if k not in ('record','snapshot_id')}))


def _compare(sha, model, source):
    audit = layer_audit.assess(source)
    if audit['status'] not in ('legacy','corrected') or not audit['details']:
        return unknown(sha, audit['reason'] or '来源层号与原始材料记录尚未核实。')
    env = layer_audit.inventory(model)
    old = new = True
    extra = 0
    for face in audit['details']:
        entry = env[face['id']]
        layers = entry['layers']
        construction = model['Construction'][entry['construction']]
        if set(construction) != {'outside_layer', *('layer_' + str(i) for i in range(2, len(layers)+1))}:
            return unknown(sha, '历史构造层号不连续，需核对原模型。')
        # An added massless resistance is distinct from the original massive
        # layers. Only allow one, outside the complete original construction.
        if len(layers) == len(face['after']) + 1 and layers[0]['kind'] == 'Material:NoMass':
            resistance = layers[0]['values'].get('thermal_resistance')
            if type(resistance) not in (int,float) or not math.isfinite(resistance) or resistance <= 0:
                return unknown(sha, '附加外层热阻未能核实。')
            layers = layers[1:]
            extra += 1
        if any(row['kind'] != 'Material' for row in layers):
            return unknown(sha, '历史构造含无法按原始层号核对的材料。')
        props = [row['values'] for row in layers]
        old = old and layer_audit.matches(props, face['before'])
        new = new and layer_audit.matches(props, face['after'])
        if not old and not new:
            return unknown(sha, '历史模型的层序或热物性与整栋旧版和修正版均不完全相符。')
    note = f"已按几何和逐层热物性核对 {audit['walls']} 面外墙、{audit['roofs']} 面屋面。"
    if extra:
        note += f'{extra} 个面另有外侧无质量热阻层，按原构造部分核对。'
    if new:
        return _tag(sha, 'corrected', note + '原构造层序与源表一致。')
    return _tag(sha, 'legacy', note + f"其中 {audit['changed_walls']} 面外墙、{audit['changed_roofs']} 面屋面沿用旧层序。")


def verified(root, sha, model):
    """The caller has already verified the selected model bytes against sha."""
    if not root or not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{64}',sha):
        return unknown(sha)
    try:
        sources = _registrations(Path(root))
    except (*_ERRORS,sqlite3.Error):
        return unknown(sha, '无法核实本工作区的来源登记，原结果仍可查看。')
    matches = []
    native = False
    try:
        shape = _geometry(model) if model is not None else None
        for source in sources:
            if sha == (source.get('native_import') or {}).get('source_sha256') and _native(source):
                native = True
            if shape is None or source['building'].get('zones') != len(shape['zones']):
                continue
            if source['building'].get('definition_status') not in ('checked_accdb_import','checked_energyplus_import'):
                continue
            if set(source['envelope']) != set().union(*shape['surfaces'].values()):
                continue
            ref = source['models']['controlled']
            path = Path(ref['path'])
            if _reference(path, ref['sha256'], _mark(path)) != shape:
                continue
            if _native(source):
                if source['envelope'] == layer_audit.inventory(model):
                    native = True
            else:
                matches.append(_compare(sha, model, source))
    except OSError:
        return unknown(sha, '登记的来源模型暂不可读，请核对保存位置。')
    except _ERRORS:
        return unknown(sha, '无法核对历史几何、来源文件或材料层，请检查原始模型和导入记录。')
    # A corrected copy and its parent can share the same geometry. The parent
    # may still explain the exact old sequence when the new copy cannot.
    confirmed = {r['status']:r for r in matches if r['status'] != 'unknown'}
    if len(confirmed) > 1:
        return unknown(sha, '同一几何存在相互矛盾的层序凭据。')
    if confirmed:
        return next(iter(confirmed.values()))
    if matches:
        return matches[0]
    if native:
        return _tag(sha, 'native', '已与登记的原生 EnergyPlus 输入核对，未套用 DeST 层序规则。')
    return unknown(sha, '尚未找到可对应这份运行输入的已核来源。')


def from_bytes(root, sha, raw, filename, *, study=False):
    if hashlib.sha256(raw).hexdigest() != sha:
        return unknown(sha, '历史运行输入与登记指纹不一致。')
    if study:
        return _tag(sha, 'native', '已核对原生研究档案中的 IDF 与对应结果，未套用 DeST 层序规则。')
    try:
        model = loads(raw.decode('utf-8-sig')) if Path(filename).suffix.lower() == '.epjson' else None
    except (ValueError, RecursionError):
        return unknown(sha, '历史运行模型无法解析。')
    return verified(root, sha, model)


class Directory:
    """Verify the explicitly listed inputs. Never enumerate an entire run tree."""
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.seen = {}

    def read(self, path, sha):
        if not path or not sha:
            return unknown(sha)
        try:
            before = _mark(path)
            key = (path, before, sha)
            if key in self.seen:
                return dict(self.seen[key])
            if before[2] > _LIMIT:
                return unknown(sha, '冻结模型超过工作台单份模型的读取上限，请核对原始文件。')
            raw = path.read_bytes()
            if _mark(path) != before:
                return unknown(sha, '核对期间历史模型发生变化。')
            row = from_bytes(self.root, sha, raw, path.name)
            self.seen[key] = row
            return dict(row)
        except _ERRORS:
            return unknown(sha, '历史模型文件暂时无法核对。')

    def frozen(self, folder, case):
        checksum = case.get('model_sha256')
        if not folder:
            return unknown(checksum, '请打开这项结果核对其冻结输入。')
        try:
            return self.read(owned(folder / case['model_file'],folder), checksum)
        except _ERRORS:
            return unknown(checksum, '无法核实冻结模型的位置。')

    def evidence(self, row, evidence):
        from result_timeline import model_binding
        ref = evidence.get('model')
        sha = evidence.get('model_sha256') or (ref.get('sha256') if isinstance(ref,dict) else None)
        if not sha or not row or not row.get('artifacts'):
            return unknown(sha)
        path, _, registered = model_binding(self.root, row)
        if registered != sha:
            return unknown(sha, '汇总与冻结模型的指纹缺失或不一致。')
        return self.read(path, sha)

    def pinned(self, pin):
        """The caller chooses the owning workspace. A browser cannot pass paths."""
        from execution_queue import bound_case
        from reference_readiness import frozen_batch
        from result_availability import path_checked
        sha = pin.get('model_sha256')
        try:
            if type(pin['index']) is not int or pin['index'] < 0:
                return unknown(sha, '原算例序号无效。')
            path = owned(self.root / 'data/execution/queue.sqlite', self.root)
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=1)) as db:
                db.row_factory = sqlite3.Row
                db.execute('BEGIN')
                job = db.execute('SELECT * FROM jobs WHERE batch=? AND idx=?',
                                 (pin['batch'],pin['index'])).fetchone()
                batch = db.execute('SELECT * FROM batches WHERE id=?', (pin['batch'],)).fetchone()
                if (not job or not batch or job['status'] != 'passed' or not job['result_sha256']
                        or pin.get('result_sha256',pin.get('sha256')) != job['result_sha256']
                        or pin.get('sha256',job['result_sha256']) != job['result_sha256']
                        or pin.get('plan_sha256',batch['checksum']) != batch['checksum']
                        or pin.get('review',batch['review']) != batch['review']
                        or pin.get('identity',job['identity']) != job['identity']
                        or pin.get('attempt',job['attempt']) != job['attempt']):
                    return unknown(sha, '复用来源与原始任务或批次登记不一致。')
                plan, _, _ = frozen_batch(batch,self.root)
                case = bound_case(plan,job)
            if sha and sha != case['model_sha256']:
                return unknown(sha, '复用来源与冻结模型的指纹不符。')
            sha = case['model_sha256']
            summary = path_checked(self.root,job['result'])
            if summary.stat().st_size > _LIMIT:
                return unknown(sha, '原结果汇总超过工作台单份资料的读取上限，请核对原始文件。')
            raw = summary.read_bytes()
            if hashlib.sha256(raw).hexdigest() != job['result_sha256']:
                return unknown(sha, '原结果汇总与登记指纹不一致。')
            record = loads(raw.decode('utf-8-sig'))
            if record['identity'] != case['identity'] or record['attempt'] != job['attempt'] or record['status']!='passed':
                return unknown(sha, '原结果与这次复用所选的执行记录不一致。')
            return self.evidence(record,case)
        except (*_ERRORS, sqlite3.Error):
            return unknown(sha, '暂时无法从原批次确认所复用的模型。')


def annotate_reuse(root, out):
    """Enrich a public response only, never signed sources or the submitted plan."""
    from coverage_dispatch import _owner
    directories = {}
    for name in ('reuse_review','native_reuse'):
        for check in (out.get(name) or {}).get('checks',()):
            pin = check.get('source')
            if not check.get('reusable') or not pin:
                continue
            try:
                owner = _owner(root,pin)
                if owner not in directories:
                    directories[owner] = Directory(owner)
                check['layer_history'] = directories[owner].pinned(pin)
            except (ValueError, KeyError, OSError, TypeError):
                check['layer_history'] = unknown(pin.get('model_sha256'),'原批次未在本工作区挂载。')
    return out


def matching_draft(root, meta):
    """Look up the actual saved plan, never a newer version or a same-name copy."""
    ident, rev = meta.get('record_id'), meta.get('revision')
    if (not isinstance(ident,str) or not re.fullmatch('draft_[a-f0-9]{32}',ident)
            or type(rev) is not int or rev < 1 or not meta.get('record_sha256')):
        return None
    try:
        root=Path(root).resolve()
        path=owned(root/'data/drafts.sqlite',root)
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            row=db.execute('SELECT payload FROM versions WHERE id=? AND revision=?',(ident, rev)).fetchone()
        if not row:
            return None
        original=loads(row[0])
        if (digest(original)!=meta['record_sha256'] or original.get('status')!='draft'
                or original['id']!=ident or original['revision']!=rev
                or original['factors']['building'].get('definition_status')!='checked_accdb_import'):
            return None
        return dict(record=ident, revision=rev)
    except (*_ERRORS,sqlite3.Error):
        return None


def visible_review(root, response):
    """Enrich only the outgoing review. Never tag a signed plan or a saved job in place."""
    from copy import deepcopy
    if not isinstance(response, dict):
        return response
    prepared = response.get('result', response)
    if not isinstance(prepared, dict) or not any(prepared.get(k) for k in ('reuse_review','native_reuse')):
        return response
    result = annotate_reuse(root, deepcopy(prepared))
    return result if prepared is response else dict(response, result=result)
