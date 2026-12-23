"""Read registered, frozen single-site budgets for a saved material design."""
from collections import defaultdict
from contextlib import closing
import sqlite3

from calculation_budget import estimate
from execution_inputs import OUTPUT_CONTRACT, execution_revision
from foundation import loads, owned, read_json, sha
from preparation_recovery import checked, saved_input
from research_sets import require


def registered(root, site, bindings):
    registry = root / 'data/execution/preparations.sqlite'
    matches = defaultdict(list)
    if not registry.is_file():
        return matches
    with closing(sqlite3.connect(registry.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute('SELECT bundle_id,bundle_sha256,review,checksum FROM preparations').fetchall()
    for row in rows:
        folder = owned(root/'data/model-inputs'/row['bundle_id'], root)
        try:
            manifest = read_json(folder/'manifest.json')
        except (OSError, ValueError):
            continue
        key = (manifest.get('record_id'), manifest.get('revision'))
        if key in bindings and manifest.get('identity', {}).get('selected_site_ids') == [site]:
            matches[key].append(row)
    return matches


def queue_receipts(root, site, matches):
    found = {}
    if not matches:
        return found
    expected = {entry['review']:(key,entry) for key,rows in matches.items() for entry in rows}
    path=root/'data/execution/queue.sqlite'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=db.execute("""SELECT b.id,b.review,b.plan,b.checksum,j.idx,j.status,j.identity
                           FROM batches b JOIN jobs j ON b.id=j.batch
                           WHERE j.idx=0 AND json_extract(b.plan,'$.cases[0].site_id')=?""",(site,))
        for row in rows:
            if row['review'] not in expected:continue
            key,entry=expected[row['review']]
            plan=loads(row['plan'])
            if ((plan['record_id'],plan['revision'])==key and row['checksum']==entry['checksum']
                and plan['id']==row['review'] and plan['case_count']==len(plan['cases'])==1
                and plan['bundle_id']==entry['bundle_id'] and plan['bundle_sha256']==entry['bundle_sha256']
                and plan['cases'][0]['mode']=='controlled' and plan['cases'][0]['identity']==row['identity']):
                found[row['review']]=dict(batch=row['id'],index=row['idx'],status=row['status'])
    return found


def read(store, ident, revision, site, *, inventory=False, known_token=None):
    from material_scope_design import preview, site_reading
    with store.connect() as db:
        row = db.execute('SELECT payload FROM comparison_designs WHERE id=? AND revision=?',
                         (ident, revision)).fetchone()
    require(row, '找不到这个保存的设计版本。')
    design = loads(row[0])
    require('material_scope' in design, '请选择材料版本与铺设范围设计。')
    base = store.study_record(design['base'])
    scope = base['factors']['scope']
    require(site in scope['site_ids'], '该地点不在本设计保存的范围内。')
    report = preview(store, dict(base=design['base'], other_material=design['material_scope']['other_material']), saved=design)
    weather = store.catalog['sites'][site]
    groups = {}
    for i, cell in enumerate(report['cells']):
        ref = design['cells'][i]
        if ref:
            groups.setdefault((ref['id'], ref['revision']), []).append(i)
    matches = registered(store.root, site, groups)
    queued = queue_receipts(store.root,site,matches)
    items = []
    for key, cells in groups.items():
        cell = report['cells'][cells[0]]
        ref = design['cells'][cells[0]]
        item = dict(pin=ref, cells=cells, name=cell.get('name', key[0]), walls=cell['walls'],
                    scope=report['axes'][1]['values'][cells[0]%2],
                    material=report['axes'][0]['values'][cells[0]//2], status='待核对')
        items.append(item)
        try:
            hit, restricted, problems = site_reading(cell, site)
            for index in cells:
                c = report['cells'][index]
                require(c.get('pin') == ref and c.get('input') == cell.get('input'), '当前逐墙输入或绑定版本与原设计不符。')
                if index != cells[0]:
                    problems.extend(site_reading(c, site)[2])
            sources = cell.get('source_candidates', {}).get(site, [])
            if sources:
                item['source_candidates'] = sources
            # A choice or a broken pin is not a missing budget. Keep ordinary queue links intact.
            if problems and (any(o['eligible'] for o in sources)
                             or not any(r['review'] in queued for r in matches[key])):
                item.update(status='来源待核对', reason='；'.join(sorted(set(problems))))
                continue
            if restricted:
                item['restricted'] = restricted
                if not hit:
                    item.update(status='用途待核对')
                    continue
            if hit and not problems:
                item.update(status='已有可复用结果', result=hit)
                continue
            candidates, submitted, outdated = [], [], []
            for receipt in matches[key]:
                path = owned(store.root/'data/execution/reviews'/receipt['review']/'plan.json', store.root)
                require(sha(path) == receipt['checksum'], '冻结预算文件与登记的校验值不一致。')
                plan = read_json(path)
                if plan.get('output_contract') != OUTPUT_CONTRACT or len(plan['cases']) != 1 or plan['cases'][0]['mode'] != 'controlled':
                    continue
                if receipt['review'] in queued:
                    submitted.append(receipt)
                    continue
                try:
                    execution_revision(plan['code_hashes'], store.root)
                except ValueError as exc:
                    outdated.append(str(exc))
                else:
                    candidates.append(receipt)
            candidates = submitted or candidates
            if not candidates and outdated and not problems:
                item.update(status='需重新准备预算', reason=outdated[0])
                continue
            require(candidates, '尚无可对应本地点及保存版本的冻结预算。')
            require(len(candidates) == 1, '有多份可用的同范围冻结预算，请先在方案的计算安排中核对。')
            receipt = candidates[0]
            if receipt['review'] not in queued:
                require(not problems, '；'.join(sorted(set(problems))))
            manifest, record, checksum = saved_input(store.root, receipt['bundle_id'], store, ref)
            require(checksum == receipt['bundle_sha256'], '登记的输入清单校验值已变化。')
            plan = checked(store.root, receipt['review'], receipt['checksum'], receipt['bundle_id'], checksum, record)
            source = manifest['cases'][0]
            case = plan['cases'][0]
            all_sites = record['factors']['scope']['site_ids']
            if all_sites != [site]:
                require(manifest.get('partial_scope') is True and manifest.get('scope_site_count')==len(all_sites)
                        and manifest.get('selected_site_ids') == [site], '多地点原方案缺少准确的单地点范围记录。')
            require(plan['case_count'] == manifest['case_count'] == len(manifest['cases']) == 1 and
                    manifest['identity']['selected_site_ids'] == manifest.get('selected_site_ids',[site]) == [site] and
                    case['site_id'] == source['site_id'] == site and
                    case['mode'] == (source.get('mode') or record['factors']['condition']['operation']['mode']) == 'controlled' and
                    case['period'] == source['period'] == scope['period'] and
                    case['step_minutes'] == source['step_minutes'] == report['step'], '冻结算例的范围与当前设计不符。')
            require(weather.get('eligible') and case['dependencies'][case['weather']] == source['weather']['sha256'] == weather['weather']['sha256'],
                    '冻结气象与所选地点的当前来源不一致。')
            budget = estimate(store.root, plan, receipt['checksum'])
            status = '预算就绪'
            if receipt['review'] in queued:
                status = '已有批次'
            elif any(o['site'] == site for o in cell['observations']) or budget['reusable']:
                status = '已有可复用结果'
            elif not budget['storage']['capacity']['fits']:
                status = '存储空间待核对'
            item.update(status=status, queue=queued.get(receipt['review']), review=receipt['review'], checksum=receipt['checksum'], bundle=receipt['bundle_id'],
                        bundle_sha256=checksum, record_sha256=plan['record_sha256'], model_sha256=case['model_sha256'],
                        weather_sha256=source['weather']['sha256'], prepared_bytes=budget['storage']['prepared_bytes'])
        except (OSError, KeyError, IndexError, TypeError, ValueError) as exc:
            item['reason'] = str(exc)
    if inventory:
        return dict(updated_report=report if known_token is not None and known_token!=report['token'] else None,
                    available=any(i.get('review') for i in items),
                    cell_jobs={c:i['queue'] for i in items if i.get('queue') for c in i['cells']},
                    cell_budgets={c:i['review'] for i in items if i['status']=='预算就绪' for c in i['cells']},
                    cell_issues={c:i['reason'] for i in items if i.get('reason') and i['status']!='需重新准备预算' and matches[(i['pin']['id'],i['pin']['revision'])]
                                 for c in i['cells']})
    return dict(design=ident, revision=revision, name=design['name'], site_id=site, city=weather['name'],
                period=scope['period'], step=report['step'], scope_sites=len(scope['site_ids']), items=items,
                count=len(items), ready=sum(item['status']=='预算就绪' for item in items))
