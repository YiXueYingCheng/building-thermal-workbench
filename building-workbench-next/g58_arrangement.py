"""One version for solver settings, physical controls and fixed points.

The extra natural-temperature case and optional series belong to this run only.
Reviews must never edit a record, a frozen job, or a result.
"""
from copy import deepcopy

from foundation import digest
import g58_planning as plan
from g58_planning import require
from record_store import Conflict
import wall_observations


def run_modes(record, include_natural=None):
    """Expand one site without changing the saved recipe or any model fingerprints."""
    mode = record['factors']['condition']['operation']['mode']
    require(include_natural is None or type(include_natural) is bool, '请明确是否另算一份自然室温。')
    if mode in ('controlled', 'both'):
        paired = mode == 'both' if include_natural is None else include_natural
        return ['controlled', 'natural'] if paired else ['controlled']
    if mode == 'natural':
        require(not include_natural, '当前已选择自然室温，不能再追加相同的算例。')
    else:
        require(mode == 'inherited' and not include_natural, '沿用来源的工况无法再追加自然室温。')
    return [mode]


def _run_request(body):
    return 'include_natural' in body or 'step_minutes' in body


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


def _edits(store, catalog, body):
    rev = body['revision']
    require(type(rev) is int, '请核对原方案版本。')
    base = store.get(body['id'], rev)
    require(digest(base) == body.get('source'), '原方案已变化，请重新打开。')
    if 'include_natural' in body:
        require(type(body['include_natural']) is bool, '请明确是否另算一份自然室温。')
    changes = {}
    if 'step_minutes' in body:
        step = body['step_minutes']
        require(type(step) is int and step > 0, '求解步长需要正整数分钟。')
        if step != base['numerics']['step_minutes']:
            # The store validates the supported intervals and the complete record.
            changes['numerics'] = dict(base['numerics'], step_minutes=step)
    if body.get('probes') is not None:
        changes['execution'] = _fixed(base, body['probes'])
    selection = body.get('selection')
    if selection is not None:
        require(isinstance(selection, dict), '请核对本次温控选择。')
        if 'include_natural' in body and selection.get('mode') in ('controlled', 'both'):
            # A legacy paired recipe must keep its default even when this one
            # request opts out. New controlled recipes never acquire a saved pair.
            saved_mode = base['factors']['condition']['operation']['mode']
            selection = dict(selection, mode='both' if saved_mode == 'both' else 'controlled')
        changes['factors'] = plan.changed(base, catalog, selection)
    proposed = store.update_payload(base, changes) if changes else base
    modes = run_modes(proposed, body.get('include_natural'))
    return base, changes, proposed, modes


def _different(base, changes, proposed):
    return any(base[k] != proposed[k] for k in changes)


def _review(base, changes, proposed, modes, catalog, body):
    # Use the same final output writer for fixed probes, stack layers and the
    # optional second case. Compiling a fake 'both' record would alter its recipe.
    from g58_output_list import review
    from execution_inputs import OUTPUT_CONTRACT
    result = review(base, proposed, catalog, {'contract': OUTPUT_CONTRACT, **body}, modes=modes)
    if body.get('inventory') is not True:
        for case in result['cases']:
            case.pop('inventory')
    if _run_request(body):
        result.update(step_minutes=proposed['numerics']['step_minutes'], modes=modes,
                      include_natural=len(modes) == 2, version_required=_different(base, changes, proposed))
    return result


def review_use(store, catalog, body):
    if not _run_request(body) and body.get('inventory') is not True and body.get('probes') is None:
        return plan.review_use(store, catalog, body)
    return _review(*_edits(store, catalog, body), catalog, body)


def _saved_reply(head, proposed):
    require(all(head[k] == proposed[k] for k in ('execution', 'factors', 'numerics', 'name', 'provenance')),
            '本方案已有其他修改，请先核对最新版本。')
    return dict(id=head['id'], revision=head['revision'], changed=True, reused=True)


def save_version(store, catalog, body):
    if not _run_request(body) and body.get('probes') is None:
        return plan.save_version(store, catalog, body)
    from model_adapter import capability
    base, changes, proposed, modes = _edits(store, catalog, body)
    ident, rev = base['id'], base['revision']
    if not _different(base, changes, proposed):
        return dict(id=ident, revision=rev, changed=False)
    head = store.get(ident)
    if head['revision'] != rev:
        return _saved_reply(head, proposed)
    cap = capability(proposed, catalog)
    require(cap.get('supported'), '；'.join(cap.get('reasons') or ['当前方案不能生成模型输入。']))
    _review(base, changes, proposed, modes, catalog, body)
    try:
        # The head is checked again inside the single write transaction.
        saved = store.save(ident, rev, changes)
    except Conflict:
        # An identical concurrent submission may have won the race.
        head = store.get(ident)
        if head['revision'] == rev:
            raise
        return _saved_reply(head, proposed)
    return dict(id=ident, revision=saved['revision'], changed=True)
