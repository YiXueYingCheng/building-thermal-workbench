"""One version for the physical settings and fixed points, one bundle for optional series.

The review uses the same in-memory model inspection as a saved version. Never alter
the execution store, a frozen job, or any output file while previewing a selection.
"""
from copy import deepcopy

from foundation import digest
import g58_planning as plan
from g58_planning import require
import wall_observations


def _fixed(base, probes):
    require(isinstance(probes, dict) and set(probes) == {'wall_observations', 'stack_response'},
            '只能在这里调整表面和材料层测点。')
    ex = deepcopy(base['execution'])
    cfg, layers = probes['wall_observations'], probes['stack_response']
    if cfg is None:
        ex.pop('wall_observations', None)
    else:
        require(isinstance(cfg, dict) and set(cfg) == {'building_id', 'frequency', 'points'}
                and cfg['building_id'] == base['factors']['building']['id']
                and isinstance(cfg['frequency'], str) and cfg['frequency'] in wall_observations.FREQUENCIES
                and isinstance(cfg['points'], list) and cfg['points'], '请核对测点建筑、保存频率和表面。')
        for point in cfg['points']:
            require(isinstance(point, dict) and set(point) in ({'wall','fields'}, {'wall','zone','fields'})
                    and isinstance(point['wall'], str) and point['wall']
                    and ('zone' not in point or isinstance(point['zone'], str) and point['zone'])
                    and isinstance(point['fields'], list) and point['fields']
                    and all(isinstance(f, str) and f in wall_observations.METRICS for f in point['fields']),
                    '请核对所选表面、相邻房间与测量项目。')
        ex['wall_observations'] = deepcopy(cfg)
    require(isinstance(layers, list) and all(isinstance(item, dict)
            and set(item) == {'wall','layer','sha256'} and isinstance(item['wall'], str)
            and type(item['layer']) is int and item['layer'] > 0
            and isinstance(item['sha256'], str) and len(item['sha256']) == 64 for item in layers),
            '请核对材料层及其版本。')
    if layers:
        ex['stack_response'] = deepcopy(layers)
    else:
        ex.pop('stack_response', None)
    return ex


class _Preview:
    """Expose only the selected, verified record to the existing read-only inspector."""
    def __init__(self, record):
        self.record = record

    def get(self, ident, revision):
        require((ident, revision) == (self.record['id'], self.record['revision']), '方案已变化。')
        return self.record


def _edits(store, catalog, body):
    rev = body['revision']
    base = store.get(body['id'], rev)
    require(type(rev) is int and digest(base) == body.get('source'), '原方案已变化，请重新打开。')
    changes = dict(execution=_fixed(base, body['probes']))
    if body.get('selection') is not None:
        changes['factors'] = plan.changed(base, catalog, body['selection'])
    return base, changes, store.update_payload(base, changes)


def _candidate(store, catalog, body):
    base, changes, proposed = _edits(store, catalog, body)
    rev = base['revision']
    layers = proposed['execution'].get('stack_response')
    if layers:
        from model_adapter import compile_case, VerifiedReader
        from stack_response import configure
        mode = proposed['factors']['condition']['operation']['mode']
        for side in (['controlled','natural'] if mode == 'both' else [mode]):
            reader = VerifiedReader(catalog)
            model, report = compile_case(proposed, proposed['factors']['scope']['site_ids'][0],
                                         catalog, reader, operation_mode=side)
            configure(model, report.get('material_application') or {}, layers, body['contract'])
            reader.unchanged()
    # The immutable base was checked above. No client-supplied digest is reused for the proposed record.
    review = plan.review_use(_Preview(proposed), catalog, dict(
        id=base['id'], revision=rev, source=digest(proposed), thermal=body.get('thermal'), contract=body['contract']))
    return base, changes, proposed, review


def review_use(store, catalog, body):
    if body.get('inventory') is True:
        from g58_output_list import review
        if body.get('probes') is not None:
            base, _, proposed = _edits(store, catalog, body)
        else:
            base = store.get(body['id'], body['revision'])
            require(digest(base) == body.get('source'), '方案已变化，请重新打开。')
            proposed = base
            if body.get('selection') is not None:
                proposed = store.update_payload(base, dict(factors=plan.changed(base, catalog, body['selection'])))
        return review(base, proposed, catalog, body)
    if body.get('probes') is None:
        return plan.review_use(store, catalog, body)
    return _candidate(store, catalog, body)[-1]


def save_version(store, catalog, body):
    if body.get('probes') is None:
        return plan.save_version(store, catalog, body)
    from model_adapter import capability
    base, changes, proposed, _ = _candidate(store, catalog, body)
    ident, rev = base['id'], base['revision']
    if all(base[k] == proposed[k] for k in changes):
        return dict(id=ident, revision=rev, changed=False)
    head = store.get(ident)
    if head['revision'] != rev:
        require(all(head[k] == proposed[k] for k in ('execution','factors','numerics','name','provenance')),
                '本方案已有其他修改，请先核对最新版本。')
        return dict(id=ident, revision=head['revision'], changed=True, reused=True)
    cap = capability(proposed, catalog)
    require(cap.get('supported'), '；'.join(cap.get('reasons') or ['当前方案不能生成模型输入。']))
    # Store.save also rechecks the head revision inside its write transaction.
    saved = store.save(ident, rev, changes)
    return dict(id=ident, revision=saved['revision'], changed=True)
