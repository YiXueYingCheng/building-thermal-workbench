"""Explicit, one-case reproducibility runs from a verified, frozen result."""
from pathlib import Path
import re
import shutil
import tempfile

from execution_inputs import code_hashes, load_review, stage_observer
from execution_results import verify_artifacts
from foundation import digest, loads, now, owned, read_json, sha, write_json
from site_recalculation import single_case_plan
import output_storage


def history(q, batch, index):
    if type(index) is not int or index < 0:
        raise ValueError('请选择一个有效算例。')
    with q.db() as db:
        source = db.execute(
            'SELECT b.review,b.checksum,b.plan,j.status,j.attempt,j.identity,j.result,j.result_sha256 '
            'FROM jobs j JOIN batches b ON b.id=j.batch WHERE j.batch=? AND j.idx=?',
            (batch, index)).fetchone()
        if source is None:
            raise ValueError('找不到所选算例。')
        rows = db.execute(
            "SELECT b.id,j.status,j.attempt FROM batches b JOIN jobs j ON j.batch=b.id AND j.idx=0 "
            "WHERE json_extract(b.plan,'$.independent_rerun.parent')=? "
            "AND json_extract(b.plan,'$.independent_rerun.index')=? ORDER BY b.rowid DESC",
            (batch, index)).fetchall()
    return source, [dict(row) for row in rows]


def describe(q, batch, index):
    source, children = history(q, batch, index)
    lineage = loads(source['plan']).get('independent_rerun')
    return dict(parent=lineage, children=children, eligible=source['status']=='passed')


def batch_links(q, batch):
    with q.db() as db:
        parent = db.execute("SELECT json_extract(plan,'$.independent_rerun') FROM batches WHERE id=?",
                            (batch,)).fetchone()
        children = db.execute(
            "SELECT b.id,json_extract(b.plan,'$.independent_rerun.index') AS idx,j.status FROM batches b "
            "JOIN jobs j ON j.batch=b.id AND j.idx=0 WHERE json_extract(b.plan,'$.independent_rerun.parent')=? "
            "ORDER BY b.rowid DESC", (batch,)).fetchall()
    return dict(parent=loads(parent[0]) if parent and parent[0] else None, children=[dict(r) for r in children])


def frozen(q, batch, index, row):
    if row['status'] != 'passed' or not row['attempt'] or not row['result_sha256']:
        raise ValueError('需要有原始文件且核验通过的实算记录。')
    path = output_storage.checked_path(row['result'], q.root)
    if sha(path) != row['result_sha256']:
        raise ValueError('原结果摘要与登记不一致。')
    result = read_json(path)
    if (result.get('status'), result.get('identity'), result.get('attempt')) != (
            'passed', row['identity'], row['attempt']):
        raise ValueError('原实算结果与选中记录不一致。')
    verify_artifacts(result, q.root)
    actual = code_hashes()
    original_codes = (result.get('execution_revision') or {}).get('code_hashes')
    if not original_codes:
        raise ValueError('原实算缺少执行程序指纹，无法核实同条件重跑。')
    if actual != original_codes:
        old = {Path(path).name: value for path, value in original_codes.items()}
        new = {Path(path).name: value for path, value in actual.items()}
        changed = sorted(name for name in old.keys() | new.keys() if old.get(name) != new.get(name))
        detail = '文件内容或清单有差异：' + '、'.join(changed) if changed else '文件内容一致，但执行目录已改变'
        raise ValueError(f'当前执行程序与原实算环境不符。{detail}。请先核对运行环境。')
    plan = load_review(q.root, row['review'], row['checksum'], only_index=index)
    case = plan['cases'][index]
    if (plan != loads(row['plan']) or case['index'] != index or case['identity'] != row['identity']
            or result['step_minutes'] != case['step_minutes'] or result['period'] != case['period']):
        raise ValueError('原批次、冻结清单或实际求解条件不一致。')
    destination = output_storage.capture(root=q.root)
    conditions = dict(batch=batch, index=index, attempt=row['attempt'], result_sha256=row['result_sha256'],
                      review=row['review'], plan_sha256=row['checksum'], site=case['city'], period=case['period'],
                      step_minutes=case['step_minutes'], model_sha256=case['model_sha256'], weather=case['weather'],
                      weather_sha256=case['dependencies'][case['weather']], record_name=plan['record_name'],
                      revision=plan['revision'], output_contract=plan['output_contract'], mode=case['mode'],
                      engine=plan['engine'], engine_sha256=plan['engine_files'][plan['engine']],
                      dependency_count=len(case['dependencies']), executor_sha256=digest(actual),
                      output_path=destination['path'], warmup=case.get('warmup_observer'))
    return plan, case, destination, conditions


def preview(q, batch, index):
    source, children = history(q, batch, index)
    plan, case, destination, conditions = frozen(q, batch, index, source)
    previous = children[0]['id'] if children else ''
    return dict(conditions=conditions, additional_cases=1, cache_hits=0, after=previous,
                confirmation=digest([conditions, destination, previous]), children=children)


def submit(q, batch, index, after, confirmation):
    if not isinstance(confirmation, str) or not re.fullmatch('[a-f0-9]{64}', confirmation):
        raise ValueError('请先核对独立重跑的冻结条件。')
    source, children = history(q, batch, index)
    ident = 'review_' + digest(['independent_rerun', batch, index, confirmation])[:32]
    with q.db() as db:
        existing = db.execute('SELECT id FROM batches WHERE review=?', (ident,)).fetchone()
    if existing:
        return dict(id=existing[0], reused_submission=True)
    plan, case, destination, conditions = frozen(q, batch, index, source)
    if after != (children[0]['id'] if children else '') or confirmation != digest([conditions, destination, after]):
        raise ValueError('原算例、结果保存位置或重跑记录已变化，请重新核对。')
    refs = dict(parent=batch, index=index, attempt=source['attempt'], source_identity=case['identity'],
                result_sha256=source['result_sha256'], review=source['review'],
                plan_sha256=source['checksum'], previous=after, confirmation=confirmation)
    reviews = q.folder / 'reviews'
    folder = reviews / ident
    origin = owned(reviews / source['review'], reviews)
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=reviews, prefix='ind-') as temp:
            stage = Path(temp) / 'review'
            stage.mkdir()
            shutil.copyfile(owned(origin / case['model_file'], origin), stage / '000.epJSON')
            shutil.copyfile(origin / 'record.json', stage / 'record.json')
            if case.get('warmup_observer'):
                stage_observer(stage, plan['code_hashes'], frozen_folder=origin)
            # A separate execution identity prevents cache reads/writes against the original.
            child = dict(case, model_file='000.epJSON', identity=digest([case['identity'], ident]))
            child_plan = single_case_plan(plan, child, id=ident, created=now(),
                                          record_name=plan['record_name']+' · 独立重跑', independent_rerun=refs)
            child_plan.pop('site_recalculation', None)
            write_json(stage / 'plan.json', child_plan, q.root)
            try:
                stage.rename(folder)
            except OSError:
                if not folder.is_dir():
                    raise
    if read_json(folder / 'plan.json').get('independent_rerun') != refs:
        raise ValueError('独立重跑清单与本次确认不符。')
    return q.submit(ident, sha(folder / 'plan.json'), destination)
