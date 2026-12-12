"""Read-only links from a step mismatch to a verified finer-step saved version."""
from functools import lru_cache
import json
import re

from foundation import digest, owned, read_json, sha
from output_storage import checked_path


def stamp(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino


@lru_cache(maxsize=128)
def _scopes(folder, checksum, stamps):
    plan_path = folder / 'plan.json'
    if sha(plan_path) != checksum:
        return ()
    plan = read_json(plan_path)
    record = read_json(folder / 'record.json')
    if (digest(record) != plan['record_sha256'] or record['id'] != plan['record_id']
            or record['revision'] != plan['revision'] or plan.get('site_recalculation')):
        return ()
    settings = record['numerics'].copy()
    step = settings.pop('step_minutes')
    saved = {k:v for k,v in record.items() if k not in ('saved_at', 'revision', 'record_sha256')}
    saved['numerics'] = settings
    common = digest([saved, plan['engine_files'], plan['code_hashes'], plan['conditioned_area_m2']])
    cases = []
    for i, case in enumerate(plan['cases']):
        if (case['index'] != i or case['step_minutes'] != step or not case['dependencies'].get(case['weather'])
                or not case.get('site_id') or not case.get('period')):
            return ()
        # Paths and identities of the generated models change with the timestep.
        # Keep all other frozen case inputs, including their weather and schedule hashes.
        inputs = {k:v for k,v in case.items() if k not in
                  ('index', 'step_minutes', 'identity', 'physical_digest', 'model_sha256', 'model_file')}
        cases.append((case['identity'], digest([common, plan.get('output_contract'), inputs]),
                      record['revision'], step, case['model_file'], case['model_sha256']))
    return tuple(cases)


def scope(root, row):
    if not re.fullmatch(r'review_[a-f0-9]{32}', row['review'] or ''):
        return None
    try:
        folder = owned(root/'data/execution/reviews'/row['review'], root)
        marks = tuple(stamp(folder/name) for name in ('record.json','plan.json'))
        cases = _scopes(folder, row['checksum'], marks)
        idx = row['idx']
        if 0 <= idx < len(cases) and cases[idx][0] == row['identity']:
            _, signature, revision, step, model_name, model_sha = cases[idx]
            model = owned(folder/model_name, folder)
            return signature, revision, step, model, model_sha
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


@lru_cache(maxsize=128)
def _verified_result(path, checksum, identity, step, mark):
    if sha(path) != checksum:
        return False
    result = read_json(path)
    return (result.get('identity') == identity and result.get('step_minutes') == step
            and result.get('status') in ('passed','reused'))


@lru_cache(maxsize=128)
def _model_key(path, checksum, step, mark):
    if sha(path) != checksum:
        return None
    model = read_json(path)
    timesteps = model['Timestep']
    if len(timesteps) != 1 or step <= 0:
        return None
    obj = next(iter(timesteps.values()))
    if obj.get('number_of_timesteps_per_hour') != 60 / step:
        return None
    # Keep all other properties and object names, including the control programs.
    normalized = dict(model, Timestep={name:{k:v for k,v in obj.items() if k != 'number_of_timesteps_per_hour'}
                                       for name,obj in timesteps.items()})
    return digest(normalized)


def verified_links(db, root):
    """Use one live queue snapshot. A missing source leaves the original alert actionable."""
    failed = db.execute("""SELECT j.batch,j.idx,j.identity,b.review,b.checksum,b.created,
                 json_extract(b.plan,'$.record_id') record_id
             FROM jobs j JOIN batches b ON b.id=j.batch
             WHERE j.status='failed' AND (j.error='求解步长不符。' OR
                   (j.error LIKE '方案要求%分钟（每小时%步）%引擎实际使用%分钟（每小时%步）。%'))
               AND NOT EXISTS (SELECT 1 FROM site_recalculations s WHERE s.parent=j.batch AND s.idx=j.idx)""")
    sources = {}
    records = set()
    for row in failed:
        source = scope(root, row)
        if source:
            signature, rev, step, model, checksum = source
            sources.setdefault(signature, []).append((row['batch'],row['idx'],rev,step,row['created'],model,checksum))
            records.add(row['record_id'])
    if not sources:
        return {}
    targets = db.execute("""SELECT j.batch,j.idx,j.identity,j.result,j.result_sha256,
                       b.review,b.checksum,b.created
                   FROM jobs j JOIN batches b ON b.id=j.batch
                   WHERE j.status IN ('passed','reused') AND j.result_sha256 IS NOT NULL
                     AND json_extract(b.plan,'$.record_id') IN (SELECT value FROM json_each(?))
                   ORDER BY json_extract(b.plan,'$.revision') DESC, b.created DESC, j.batch, j.idx""",
                         (json.dumps(sorted(records)),))
    links = {}
    for row in targets:
        target = scope(root,row)
        if not target:
            continue
        signature, rev, step, model, checksum = target
        matches = [(batch,idx,old_step,path,key) for batch,idx,old_rev,old_step,created,path,key in sources.get(signature, ())
                   if (batch,idx) not in links and rev > old_rev and step < old_step and row['created'] >= created]
        if not matches:
            continue
        try:
            equivalent = _model_key(model,checksum,step,stamp(model))
            if not equivalent:
                continue
            path = checked_path(row['result'],root)
            if not _verified_result(path,row['result_sha256'],row['identity'],step,stamp(path)):
                continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for batch,idx,old_step,original,key in matches:
            try:
                if _model_key(original,key,old_step,stamp(original)) == equivalent:
                    links[batch,idx] = dict(batch=row['batch'],index=row['idx'],revision=rev,step_minutes=step)
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return links

