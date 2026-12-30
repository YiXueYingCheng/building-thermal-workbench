"""Append-only repair of a saved DeST base. A plan and its new model become visible together."""
import copy
import hashlib
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from contracts import record_digest, recipe_digest, validate
from foundation import canonical, digest, loads, owned, sha, write_json
from layer_audit import RULE, PHYSICAL, OPTICAL, assess, verified, require, matches
from ordinary_envelope import inventory, validate_overrides, LABELS
from record_store import Conflict

MODES = ('controlled', 'natural')


def _put(catalog, value):
    bid, site, ref = value['building']['id'], value['site'], value['record']
    require(bid not in catalog['ordinary_buildings'] and ref['id'] not in catalog['records'],
            '修正建筑的编号已被占用，原建筑保持不变。')
    require(ref['provenance']['snapshot_id'] == value['snapshot_id'] and ref['factors']['building'] == value['building'],
            '修正建筑与其来源记录不一致。')
    require(site == catalog['sites'].get(site['id'], site), '修正建筑的气象来源与原件不一致。')
    catalog['sites'].setdefault(site['id'], site)
    catalog['ordinary_buildings'][bid] = value
    catalog['records'][ref['id']] = ref


def merge(catalog, root):
    """One small row per distinct repaired model, shared by all its derived plans."""
    path = Path(root).resolve()/'data/drafts.sqlite'
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='layer_sources'").fetchone():
            for payload, expected in db.execute('SELECT payload, sha FROM layer_sources'):
                require(hashlib.sha256(payload.encode('utf8')).hexdigest() == expected, '修正建筑登记校验失败。')
                _put(catalog, loads(payload))


def summary(source):
    report = assess(source)
    return {**{key: v for key,v in report.items() if key != 'details'},
            'snapshot':source['snapshot_id'], 'derived':bool(source.get('layer_revision'))}


def summaries(catalog):
    return {bid:summary(s) for bid,s in catalog.get('ordinary_buildings',{}).items()
            if s['building'].get('definition_status') == 'checked_accdb_import'}


def _proof(assessment):
    return {k:v for k,v in assessment.items() if k != 'details'}


def _generate(source, models, audit, assessment):
    """Replace the four physical properties only. Keep the original optical slots and Kiva references."""
    changed = {d['construction']:d for d in assessment['details'] if d['changed']}
    revised = {}
    original = {c['name']:c for c in audit['constructions']}
    for mode in MODES:
        model = models[mode]
        # Reuse a material only when all properties agree. Existing materials may also serve other faces.
        pool = {digest(v):k for k,v in model['Material'].items()}
        for cid, row in changed.items():
            con = model['Construction'][cid]
            ordered = []
            for i, layer in enumerate(row['after']):
                slot = 'outside_layer' if not i else 'layer_'+str(i+1)
                props = dict(model['Material'][con[slot]], **{k:layer[k] for k in PHYSICAL})
                key = digest(props)
                name = pool.get(key)
                if name is None:
                    name = 'DeST_order_' + key[:20]
                    require(name not in model['Material'], '修正时发现同名异材，未覆盖已有材料。')
                    pool[key] = name
                    model['Material'][name] = props
                con[slot] = name
                ordered.append(dict(props, source_layer=layer['layer'], source_material_id=layer['material_id'],
                                    source_name=layer['name']))
            revised[cid] = dict(original[cid], layers_outside_to_inside=ordered, direction='outdoor_to_room')
    return revised


def _immutable(root, directory, name, value):
    path = owned(directory/name, root)
    require(path == directory/name and not (directory/name).is_symlink(), '修正文件位置不正确。')
    if path.exists():
        require(loads(path.read_text(encoding='utf8')) == value, '已有修正资料不同，未覆盖原件，请核对登记。')
    else:
        write_json(path, value, root)
    return dict(path=str(path), sha256=sha(path), status='verified')


def _corrected_source(root, old, inspection):
    assessment, models, tables, audit = inspection
    require(assessment['status']=='legacy', '这栋建筑没有确认需要修正的旧层序。')
    parent = old['snapshot_id']
    serial = digest([RULE, parent])[:16]
    bid = 'accdb_' + serial
    folder = Path(root)/'data/layer-models'/serial
    require(owned(folder,root) == folder, '修正资料的文件夹不能重定向。')
    changes = _generate(old, models, audit, assessment)
    from layer_audit import inspect_models
    after = inspect_models(models, tables, dict(audit, constructions=[
        changes.get(c['name'],c) for c in audit['constructions']]))
    require(after['status']=='corrected', '修正后的材料层序仍有差异。')
    envelope = inventory(models['controlled'])
    ids = {d['id'] for d in assessment['details'] if d['changed']}
    require(set(envelope) == set(old['envelope']) and {
        k for k in envelope if envelope[k]!=old['envelope'][k]} == ids, '构造改动范围超出确认清单。')
    for item in ids:
        for original, revised in zip(old['envelope'][item]['layers'], envelope[item]['layers']):
            require(all(original['values'][k] == revised['values'][k] for k in OPTICAL),
                    item + ' 的光学参数意外变化。')
    model_refs = {mode:_immutable(root,folder,'configured-'+mode+'.epJSON',m) for mode,m in models.items()}
    proof = dict(rule=RULE, parent_snapshot=parent, parent_models={k:v['sha256'] for k,v in old['models'].items()},
                 models={k:v['sha256'] for k,v in model_refs.items()}, before=_proof(assessment), after=_proof(after),
                 constructions=changes)
    trace = _immutable(root, folder, 'layer-order-audit.json', proof)
    name = old['building']['name'][:86]+' · 层序修正'
    building = dict(old['building'], id=bid, name=name, source_project_id=bid, model_snapshot=model_refs['controlled'])
    usage = dict(old['usage'], building_id=bid)
    usage['baseline_sha256'] = digest({k:v for k,v in usage.items() if k!='baseline_sha256'})
    notes = ['此建筑另存自原 DeST 建筑。室外墙和屋顶按源表从室外向室内排列，保留原表面光学与房间设置。',
             '旧方案、预算和结果仍按原模型解释。此修正未启动计算。'] + old['notes']
    refs = [*old['source_refs'], trace]
    evidence = dict(old['evidence'], layer_order_rule=RULE, exterior_order=dict(rule=RULE,walls=after['walls'],roofs=after['roofs']))
    value = {k:v for k,v in old.items() if k not in ('record','snapshot_id')}
    value.update(building=building, usage=usage, envelope=envelope, models=model_refs, notes=notes, evidence=evidence,
                 source_refs=refs, layer_revision=dict(rule=RULE, parent_snapshot=parent, parent_id=old['building']['id'],
                                                      changed=sorted(ids), audit=trace))
    value['snapshot_id'] = digest(value)
    reference = copy.deepcopy(old['record'])
    reference.update(id=bid+'_reference', revision='source_'+value['snapshot_id'][:16], name=name+' · 原配置')
    reference['factors']['building'] = building
    reference['provenance'].update(snapshot_id=value['snapshot_id'], source_refs=refs, notes=notes)
    value['record'] = reference
    require(assess(value, fresh=True)['status']=='corrected', '修正版写入后未通过逐面核对。')
    return value


def _edits(record, source, inspection):
    """Compute a delta against the OLD baseline. Full editor forms also contain unchanged fields."""
    old = source['envelope']
    b = record['factors']['building']
    overrides = b.get('envelope_overrides',{})
    validate_overrides(overrides, old)
    affected = {row['id']:row for row in inspection['details'] if row['changed']}
    custom = {s for item in b.get('library_constructions',[]) for s in item['target_ids']}
    rows = []
    for sid, entry in overrides.items():
        if sid not in affected:
            continue
        row = affected[sid]
        values = [p['values'] for p in entry['layers']]
        indices = {(p['layer'],p['material_id']):i for i,p in enumerate(row['after'])}
        changes = []
        for i, (before,user) in enumerate(zip(old[sid]['layers'], values)):
            identity = row['before'][i]
            j = indices[(identity['layer'],identity['material_id'])]
            for k, v in user.items():
                if v == before['values'][k]:
                    continue
                face = k in OPTICAL and i in (0,len(values)-1)
                changes.append(dict(key=k, field=LABELS.get(k,k), name=identity['name'], pos=i, dest=i if face else j,
                                    slot=face, was=before['values'][k], value=v))
        if changes:
            as_corrected = matches(values,row['after'])
            rows.append(dict(id=sid, deltas=changes, already=as_corrected, library=sid in custom,
                             needs_choice=not as_corrected and any(not x['slot'] for x in changes)))
    return rows


def _rebind(record, source, new, edits, choices):
    from building_configuration import validate_content
    from component_library import payload_hash, verify
    original = record['factors']['building']
    building = copy.deepcopy(new['building'])
    if 'library_constructions' in original:
        building['library_constructions'] = copy.deepcopy(original['library_constructions'])
    if 'usage_profile' in original:
        profile = copy.deepcopy(verify(original['usage_profile'],'usage'))
        validate_content(profile['content'],source['usage'])
        # A separate embedded snapshot, never a rewrite of the shared component.
        profile.update(id='component_'+digest([profile['sha256'],new['snapshot_id']])[:32],
                       revision=1, name=profile['name'][:88]+' · 层序修正')
        profile['content'].update(building_id=building['id'],baseline_sha256=new['usage']['baseline_sha256'])
        validate_content(profile['content'],new['usage'])
        profile['sha256']=payload_hash(profile)
        building['usage_profile'] = verify(profile,'usage')
    if 'envelope_overrides' in original:
        overrides = copy.deepcopy(original['envelope_overrides'])
        touched = {e['id']:e for e in edits}
        for sid in set(new['layer_revision']['changed']) & set(overrides):
            entry = touched.get(sid)
            if not entry or choices.get(sid)=='reset':
                overrides.pop(sid)
                continue
            if choices.get(sid)=='keep' or entry['already']:
                continue
            fresh = [dict(kind=v['kind'], values=copy.deepcopy(v['values'])) for v in new['envelope'][sid]['layers']]
            for change in entry['deltas']:
                fresh[change['dest']]['values'][change['key']] = change['value']
            overrides[sid] = dict(layers=fresh)
        if overrides:
            building['envelope_overrides'] = validate_overrides(overrides,new['envelope'])
    out = copy.deepcopy(record)
    out['name'] = record['name'][:90]+' · 层序修正'
    out['factors']['building'] = building
    out['provenance'].update(snapshot_id=new['snapshot_id'],source_refs=new['source_refs'],notes=new['notes'],
                             layer_revision=dict(rule=RULE, parent_snapshot=source['snapshot_id'],
                                parent_id=record['id'], parent_revision=record['revision'], parent_record=record_digest(record),
                                parent_name=record['name'], choices=choices, edits=edits))
    return out


def _pair(db, key):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='layer_copies'").fetchone():
        return None
    row = db.execute("""SELECT v.payload FROM layer_copies c JOIN versions v
                        ON c.child=v.id AND v.revision=c.revision WHERE c.parent=?""", (key,)).fetchone()
    if row:
        record = loads(row[0])
        require(record['record_sha256']==record_digest(record),'已生成的修正版与原登记不一致。')
        return dict(id=record['id'],revision=record['revision'],name=record['name'],sha256=record['record_sha256'],
                    choices=record['provenance'].get('layer_revision',{}).get('choices',{}))


def _link(record):
    return dict(id=record['id'], revision=record['revision'], name=record['name'])


def _identity(record):
    return digest([RULE,record['id'],record['revision'],record_digest(record)])


def _pin(store, body):
    ident, revision = body.get('id'),body.get('revision')
    require(isinstance(ident,str) and type(revision) in (str,int),'请选择一个保存版本。')
    record = store.get(ident,revision)
    require(record['revision']==revision and record.get('record_sha256',record_digest(record)) == record_digest(record),
            '保存版本已变化，请重新打开核对。')
    source = store.catalog.get('ordinary_buildings',{}).get(record['factors']['building']['id'])
    require(source and source['building'].get('definition_status')=='checked_accdb_import','仅适用于已登记的 DeST 建筑。')
    return record,source


def review(store, body, *, fresh=False, include_map=True):
    record,source = _pin(store,body)
    result = assess(source,fresh=fresh)
    b = record['factors']['building']
    extra_keys = set(b)-{'usage_profile','library_constructions','envelope_overrides'}
    if (record['provenance']['snapshot_id']!=source['snapshot_id']
        or {k:b[k] for k in extra_keys}!=source['building']):
        result = dict(status='unknown', reason='此保存版本与已登记建筑不匹配，请核对原建筑资料。',
                      details=[],walls=0,roofs=0,changed_walls=0,changed_roofs=0,footings=0)
    key = _identity(record)
    with store.connect() as db:
        previous = _pair(db,key)
    sites = [store.catalog['sites'].get(k,{}).get('name',k) for k in record['factors']['scope']['site_ids']]
    library = [sid for x in b.get('library_constructions',[]) for sid in x['target_ids']]
    manual,barrier = [],''
    if result['status']=='legacy':
        try:
            manual = _edits(record, source, result)
        except (ValueError,KeyError,TypeError,IndexError):
            barrier = '方案里的手工改层与原模型无法对应。请从原建筑核对层序，再核对自定义构造。'
        if record['factors']['condition'].get('reference_runs'):
            barrier = '当前翻面日历绑定了旧原墙的参考计算。请先另存修正后的原建筑，再用修正后的参考数据绑定日历。'
        if any(x['library'] for x in manual):
            barrier = '同一面既选了整套构造，又改了原材料参数。请先核对构造采用范围。'
    prev = record['provenance'].get('layer_revision')
    if prev and (not source.get('layer_revision') or prev.get('parent_snapshot')!=source['layer_revision']['parent_snapshot']):
        prev = None
    reference = source['record']
    recorded = source.get('layer_revision',{}).get('changed',[])
    geometry = None
    if result['details'] and include_map:
        from building_geometry import build
        from layer_audit import _read
        try:
            shape = build(_read(source['models']['controlled']),source['usage']['rooms'])
            geometry = dict(floors=shape['floors'], rooms=[
                {k:r[k] for k in ('zone','floor','polygons','label')} for r in shape['rooms']],
                walls=[w for w in shape['walls'] if w['exterior']], roofs=shape['roof_planes'])
        except (ValueError,KeyError,IndexError,TypeError,OSError,ArithmeticError):
            # Missing drawing support must not suppress verified material evidence.
            geometry = None
    return dict(result, geometry=geometry, source=_link(record), source_building=_link(reference), building=b['name'],
                parent=dict(id=prev['parent_id'], revision=prev['parent_revision'], name=prev['parent_name']) if prev else None,
                inherited=prev.get('edits',[]) if prev else [], decisions=prev.get('choices',{}) if prev else {}, repaired=recorded,
                original_sha=source.get('evidence',{}).get('source_sha256'), snapshot=source['snapshot_id'],
                model_sha=source.get('models',{}).get('controlled',{}).get('sha256',''), sites=sites,
                base_snapshot=source.get('layer_revision',{}).get('parent_snapshot',source['snapshot_id']),
                period=record['factors']['scope']['period'], step=record['numerics']['step_minutes'],
                rooms=b['zones'], manual=manual, library=library, overrides=sorted(b.get('envelope_overrides', {})),
                barrier=barrier, existing=previous,
                review_key=digest([key,result,manual,barrier,source['snapshot_id']]),
                simulation_count=0)


def _save_locked(store, body, db):
    from model_adapter import capability, VerifiedReader
    root = store.root
    record,source = _pin(store,body)
    plan = review(store,body,fresh=True,include_map=False)
    if plan['review_key'] != body.get('review_key'):
        raise Conflict('层序凭据已变化。请重新核对，本次没有另存。')
    require(plan['status']=='legacy',plan.get('reason') or '此版本没有需要修正的旧层序。')
    require(not plan['barrier'],plan['barrier'])
    choices = body.get('choices',{})
    expected = {x['id'] for x in plan['manual'] if x['needs_choice']}
    require(isinstance(choices,dict) and set(choices)==expected and all(v in ('material','keep','reset') for v in choices.values()),
            '请逐面确认手工修改是跟随原材料、保留既有整套设置，还是采用源表。')
    key = _identity(record)
    existing = _pair(db,key)
    if existing:
        if existing['choices'] != choices:
            raise Conflict('已有修正版采用了不同的手工改层设置。请重新核对后打开该版本。')
        return dict(existing,reused=True,simulation_count=0)
    db.execute('CREATE TABLE IF NOT EXISTS layer_sources(parent TEXT PRIMARY KEY, payload TEXT NOT NULL, sha TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS layer_copies(parent TEXT PRIMARY KEY, child TEXT NOT NULL, revision INTEGER NOT NULL)')
    row = db.execute('SELECT payload,sha FROM layer_sources WHERE parent=?',(source['snapshot_id'],)).fetchone()
    if row:
        require(hashlib.sha256(row[0].encode('utf8')).hexdigest()==row[1],'修正建筑登记有变化，无法继续。')
        new = loads(row[0])
        require(new['layer_revision']['parent_snapshot']==source['snapshot_id']
                and assess(new,fresh=True)['status']=='corrected','已另存的模型资料需要重新核对。')
    else:
        model_size = sum(Path(x['path']).stat().st_size for x in source['models'].values())
        require(shutil.disk_usage(root).free > 10*model_size + 16*1024**2,'当前可用空间不足以另存两份输入和写入记录。')
        new = _corrected_source(root, source, verified(source))
    candidate = dict(store.catalog, ordinary_buildings=dict(store.catalog['ordinary_buildings']),
                     sites=dict(store.catalog['sites']), records=dict(store.catalog['records']))
    if new['building']['id'] not in candidate['ordinary_buildings']:
        _put(candidate,new)
    else:
        require(candidate['ordinary_buildings'][new['building']['id']]==new,'修正来源与当前目录不一致。')
    out = _rebind(record,source,new,plan['manual'],choices)
    errors = validate(out,candidate['sites'])
    require(not errors,'。'.join(errors))
    require(recipe_digest(record)!=recipe_digest(out), '修正后的物理模型未改变。')
    cap = capability(out,candidate)
    require(cap['supported'],'。'.join(cap.get('reasons',[])) or '请核对现有方案上的自定义设置。')
    # A repair never borrows original results or copies their signed budgets.
    reader = VerifiedReader(candidate)
    for ref in [*new['models'].values(),*new['source_refs'],*new['dependencies'],
                *(candidate['sites'][k]['weather'] for k in record['factors']['scope']['site_ids'])]:
        reader.check(ref)
    if not row:
        payload = canonical(new)
        db.execute('INSERT INTO layer_sources VALUES (?,?,?)',
                   (source['snapshot_id'],payload,hashlib.sha256(payload.encode('utf8')).hexdigest()))
    draft = store.insert_draft(db,record,out)
    db.execute('INSERT OR REPLACE INTO layer_copies VALUES (?,?,?)',(key,draft['id'],draft['revision']))
    return dict(_link(draft),sha256=draft['record_sha256'],choices=choices,reused=False,simulation_count=0)


def save(store, body):
    require(body.get('confirmed') is True and not set(body)-{'id','revision','review_key','confirmed','choices'},
            '请核对改动范围，确认后另存修正版。')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        return _save_locked(store,body,db)
