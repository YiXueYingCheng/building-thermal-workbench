"""Verify a registered DeST construction against its material rows, without running a solver."""
import copy
import hashlib
import math
import threading
from collections import Counter, OrderedDict
from pathlib import Path

from foundation import digest, loads
from ordinary_envelope import inventory

RULE = 'dest26-exterior-physical-v1'
TABLES = ('MAIN_ENCLOSURE', 'SURFACE', 'SYS_MATERIAL', 'SYS_OUTWALL_MATERIAL', 'SYS_ROOF_MATERIAL')
PHYSICAL = ('thickness', 'conductivity', 'density', 'specific_heat')
OPTICAL = ('solar_absorptance', 'visible_absorptance', 'thermal_absorptance')
_CACHE, _LOCK = OrderedDict(), threading.RLock()


def require(ok, explanation):
    if not ok:
        raise ValueError(explanation)


def _index(rows, field):
    out = {row[field]: row for row in rows}
    require(len(out) == len(rows), '源表中存在重复的编号，无法逐面对应。')
    return out


def _close(a, b):
    return (type(a) in (float, int) and type(b) in (float, int)
            and math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-12))


def _source_layers(rows, materials):
    rows = sorted(rows, key=lambda p: p['LAYER_NO'])
    ids = [row['LAYER_NO'] for row in rows]
    require(0 < len(ids) <= 10 and all(type(i) is int for i in ids)
            and ids == list(range(ids[0], ids[0]+len(ids))), '材料层号不连续或重复，需核对源构造。')
    result = []
    for row in rows:
        material = materials[row['MATERIAL_ID']]
        props = dict(name=material['CNAME'], material_id=row['MATERIAL_ID'], layer=row['LAYER_NO'],
                     thickness=row['LENGTH']/1000, conductivity=material['CONDUCTIVITY'],
                     density=material['DENSITY'], specific_heat=material['SPECIFIC_HEAT'])
        require(all(_close(props[k], props[k]) and props[k] > 0 for k in PHYSICAL),
                '材料厚度或热物性无效。')
        result.append(props)
    return result


def matches(actual, expected):
    return len(actual) == len(expected) and all(
        all(_close(a.get(k), b[k]) for k in PHYSICAL) for a, b in zip(actual, expected))


def _inspect(models, tables, audit):
    enclosures = _index(tables['MAIN_ENCLOSURE'], 'ID')
    surfaces = _index(tables['SURFACE'], 'SURFACE_ID')
    materials = _index(tables['SYS_MATERIAL'], 'MATERIAL_ID')
    mappings = _index(audit['surfaces'], 'name')
    constructions = _index(audit['constructions'], 'name')
    env = inventory(models['controlled'])
    require(env == inventory(models['natural']) and models['controlled']['Zone'] == models['natural']['Zone'],
            '温控模型与自然室温模型的构造或房间不一致，请核对两份模型。')
    ext = {k for k, v in env.items() if v['kind'] == 'BuildingSurface:Detailed'
           and v['type'] in ('Wall', 'Roof') and v['boundary'] == 'Outdoors'}
    uses = Counter(row['construction'] for row in env.values())
    footings = Counter(v.get('footing_wall_construction_name') for v in models['controlled'].get('Foundation:Kiva', {}).values())
    require(models['controlled'].get('Foundation:Kiva') == models['natural'].get('Foundation:Kiva'),
            '温控模型与自然室温模型的地基引用不一致。')
    details = []
    covered = set()
    kinds = {1: ('Wall', 'SYS_OUTWALL_MATERIAL'), 3: ('Roof', 'SYS_ROOF_MATERIAL')}
    for eid, e in enclosures.items():
        if e['KIND'] not in kinds:
            continue
        first, second = surfaces[e['SIDE1']], surfaces[e['SIDE2']]
        if first['TYPE'] != 1 and second['TYPE'] != 1:
            continue
        require((first['TYPE'] == 1) != (second['TYPE'] == 1), '构件两面均标为室外，无法确认朝向。')
        side, room, outside = (2, second, first) if first['TYPE'] == 1 else (1, first, second)
        name = 'S_' + str(room['SURFACE_ID'])
        kind, table = kinds[e['KIND']]
        require(name in ext and name not in covered, name + ' 与已登记的室外面无法一一对应。')
        covered.add(name)
        entry, mapping = env[name], mappings[name]
        cid = entry['construction']
        con = constructions[cid]
        require(entry['type'] == kind == mapping['type'] and mapping['boundary'] == 'Outdoors'
                and entry['zone'] == mapping['zone'] and mapping['enclosure_id'] == eid
                and mapping['source_id'] == room['SURFACE_ID'] and mapping['peer_source_id'] == outside['SURFACE_ID']
                and con['side'] == side and con['source_enclosure'] == eid,
                name + ' 的房间、构件或朝向与导入记录不符。')
        expected = _source_layers([v for v in tables[table] if v['STRUCT_ID'] == e['CONSTRUCTION']], materials)
        actual = [p['values'] for p in entry['layers']]
        history = con['layers_outside_to_inside']
        require(len(actual) == len(expected) and all(p['kind'] == 'Material' for p in entry['layers'])
                and matches(actual, history), name + ' 的实际构造与导入记录不符，需核对自定义材料。')
        for i, v in enumerate(actual):
            face = outside if i == 0 else room
            require(_close(v['thermal_absorptance'], face['BLACKNESS'])
                    and all(_close(v[k], face['ABSORB_COEF']) for k in OPTICAL[:2]),
                    name + ' 的内外表面参数与源表不符，需单独核对。')
        forward, backward = matches(actual, expected), matches(actual, expected[::-1])
        old_ids = [(v['source_layer'], v['source_material_id']) for v in history]
        ids = [(v['layer'], v['material_id']) for v in expected]
        require((forward and old_ids == ids) or (backward and old_ids == ids[::-1] and side == 1),
                name + ' 无法按原材料与层号唯一核对，不能自动改写。')
        # Identical physical sequences are unaffected even when drawn in reverse.
        changed = not forward
        if changed:
            require(uses[cid] == 1, name + ' 与其他面共用构造，需先确认其他面的方向。')
        details.append(dict(id=name, type=kind, zone=entry['zone'], changed=changed,
                            before=expected if old_ids == ids else expected[::-1], after=expected,
                            construction=cid, side=side, enclosure=eid, footing=footings[cid]))
    require(covered == ext, '实际室外面与原始构件表的范围不一致。')
    require(covered or not any(m['boundary'] == 'Outdoors' and m['type'] in ('Wall','Roof')
                               for m in mappings.values()), '无法核对任何室外面。')
    details.sort(key=lambda v: (not v['changed'], v['type'] != 'Wall', int(v['id'][2:])))
    changed = [v for v in details if v['changed']]
    return dict(status='legacy' if changed else 'corrected', rule=RULE, reason='',
                walls=sum(i['type'] == 'Wall' for i in details), roofs=sum(i['type'] == 'Roof' for i in details),
                changed_walls=sum(i['type'] == 'Wall' for i in changed),
                changed_roofs=sum(i['type'] == 'Roof' for i in changed),
                footings=sum(i['footing'] for i in changed), details=details)


def inspect_models(models, tables, audit):
    try:
        return _inspect(models, tables, audit)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError('导入记录缺少可核对的材料、层号或表面映射。') from exc


def _references(source):
    refs = {Path(ref['path']).name: ref for ref in source['source_refs']}
    required = [n + '.json' for n in TABLES] + ['conversion-audit.json', 'inspection.json']
    if source.get('layer_revision'):
        required.append('layer-order-audit.json')
    for name in required:
        require(name in refs, '缺少 ' + name + '，请找回该建筑的导入资料。')
        require(sum(Path(p['path']).name == name for p in source['source_refs']) == 1,
                '导入资料存在重名记录，需先核对来源。')
    return {**{k: refs[k] for k in required}, **{k: source['models'][k] for k in ('controlled', 'natural')}}


def _read(ref):
    p = Path(ref['path'])
    require(p.is_file(), '缺少 ' + p.name + '，请恢复对应的建筑资料。')
    require(p.stat().st_size <= 32*1024*1024, '该文件超出工作台的单份资料读取范围。')
    data = p.read_bytes()
    require(hashlib.sha256(data).hexdigest() == ref['sha256'], p.name + ' 与登记的文件指纹不一致。')
    return loads(data.decode('utf-8-sig'))


def verified(source):
    refs = _references(source)
    evidence = _read(refs['inspection.json'])
    table_hashes = {Path(t['path']).name: t['sha256'] for t in evidence['table_refs']}
    require(evidence['passed'] is True and source['evidence']['source_sha256'] == evidence['snapshot']['sha256']
            and all(table_hashes.get(n+'.json') == refs[n+'.json']['sha256'] for n in TABLES),
            '提取表与这栋建筑的原始导入凭证不一致。')
    require(source['building']['model_snapshot'] == refs['controlled']
            and source['snapshot_id'] == digest({k:v for k,v in source.items() if k not in ('snapshot_id','record')}),
            '建筑快照与登记不符，请重新核对来源。')
    tables = {n: _read(refs[n+'.json']) for n in TABLES}
    audit = _read(refs['conversion-audit.json'])
    if source.get('layer_revision'):
        proof = _read(refs['layer-order-audit.json'])
        require(proof['rule'] == RULE and proof['parent_snapshot'] == source['layer_revision']['parent_snapshot']
                and proof['models'] == {k: refs[k]['sha256'] for k in ('controlled', 'natural')},
                '修正记录与实际模型不符。')
        changes = proof['constructions']
        audit['constructions'] = [changes.get(c['name'], c) for c in audit['constructions']]
    models = {k: _read(refs[k]) for k in ('controlled', 'natural')}
    result = inspect_models(models, tables, audit)
    require(source['envelope'] == inventory(models['controlled']), '编辑器构造清单与实际模型不一致。')
    if source.get('layer_revision') or source.get('evidence', {}).get('layer_order_rule') == RULE:
        require(result['status'] == 'corrected', '模型标记已修正，但实际材料仍为旧层序。')
    return result, models, tables, audit


def _blank(status, reason=''):
    return dict(status=status, reason=reason, walls=0, roofs=0, changed_walls=0, changed_roofs=0, footings=0, details=[])


def assess(source, *, fresh=False):
    """Return a small failure instead of breaking history if source files went offline."""
    if not source or source.get('building', {}).get('definition_status') != 'checked_accdb_import':
        return _blank('native' if source and source.get('native_import') else 'unknown', '非 DeST 导入，未套用层序规则。')
    try:
        refs = _references(source)
        stamps = []
        for name, ref in refs.items():
            p = Path(ref['path'])
            if not p.is_file():
                return _blank('unknown', '缺少 ' + p.name + '，请恢复对应的导入资料。')
            st = p.stat()
            stamps.append((str(p), ref['sha256'], st.st_mtime_ns, st.st_size, st.st_ino))
        key = (source['snapshot_id'], tuple(stamps))
        with _LOCK:
            if not fresh and key in _CACHE:
                return copy.deepcopy(_CACHE[key])
            result = verified(source)[0]
            _CACHE[key] = result
            while len(_CACHE) > 24:
                _CACHE.popitem(last=False)
            return copy.deepcopy(result)
    except ValueError as exc:
        return _blank('unknown', str(exc))
    except (KeyError, IndexError, AttributeError, TypeError, OSError, ArithmeticError):
        return _blank('unknown', '缺少可核验的导入表或模型文件，保留原有结果。')
