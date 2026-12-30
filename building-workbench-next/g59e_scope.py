"""Calculation scope is independent of a scheme revision.

The saved record and its digest never include a run-only choice. An explicit
override is part of the model bundle and the preparation key instead.
"""
from g58_arrangement import run_modes


def supplied(body):
    if 'include_natural' not in body:
        return None
    if type(body['include_natural']) is not bool:
        raise ValueError('请明确是否另算自然室温。')
    return body['include_natural']


def effective(record, flag):
    """Canonical requests with and without a redundant default have the same identity."""
    if flag is None:
        return None
    modes = run_modes(record, flag)
    return flag if modes != run_modes(record) else None


def scope(record, flag=None, selected_mode=None):
    saved = record['factors']['condition']['operation']['mode']
    choice = effective(record, flag)
    if choice is not None and selected_mode is not None:
        raise ValueError('不能同时指定单一工况与本次自然室温对照。')
    # Preserve the old adapter dispatch for every existing single-case source.
    modes = run_modes(record, choice) if choice is not None or saved == 'both' else [None]
    narrow = selected_mode is not None and len(modes) > 1
    if selected_mode is not None:
        if selected_mode not in ('controlled', 'natural') or (not narrow and selected_mode != saved):
            raise ValueError('选定运行模式不在保存方案范围内。')
        if narrow:
            modes = [selected_mode]
    return modes, choice, narrow


def verify_bundle(record, manifest, expected=None):
    """Never silently prepare a different arrangement from the requested one."""
    identity = manifest['identity']
    flag = supplied(identity)
    if expected is not None and (effective(record, expected) is not flag or identity.get('selected_mode')):
        raise ValueError('本次自然室温选择与已生成输入不一致，请按新安排生成输入。')
    if flag is not None:
        modes, canonical, _ = scope(record, flag, identity.get('selected_mode'))
        sites = identity['selected_site_ids']
        actual = [(row['site_id'], row.get('mode')) for row in manifest['cases']]
        if (canonical is not flag or not sites or len(set(sites)) != len(sites)
                or not set(sites) <= set(record['factors']['scope']['site_ids'])
                or len(actual) != manifest['case_count']
                or actual != [(site, mode) for site in sites for mode in modes]):
            raise ValueError('输入包中的地点、工况或顺序与本次计算安排不符。')
    return flag


def input_row(manifest, case, *, site_recalculation=None):
    """A pending-job position is distinct from its position in a paired input."""
    index = case.get('bundle_index', case['index'])
    if type(index) is not int or not 0 <= index < len(manifest['cases']):
        raise ValueError('算例序号与输入包不一致。')
    row = manifest['cases'][index]
    original = case
    if site_recalculation:
        if (site_recalculation.get('step')!=case['step_minutes']
                or type(site_recalculation.get('original_step')) is not int):
            raise ValueError('地点补算的步长依据不完整。')
        original = dict(case, step_minutes=site_recalculation['original_step'])
    if (('bundle_index' in case or site_recalculation)
            and any(row.get(k)!=original[k] for k in ('site_id','mode','period','step_minutes'))):
        raise ValueError('补算项与输入包中的地点、工况、时段或求解步长不一致。')
    return row

