"""Use a reviewed case only for a matching design comparison.

Ordinary verified outputs keep their existing numerical/source checks.
Never derive permissions from the wording of an imported or manual note.
"""
import sqlite3


def comparison_use(root, case):
    """Return portable scope evidence, or None for a normal automatic result."""
    evidence = case.get('evidence') or {}
    raw = case.get('scientific_review') or {}
    review = evidence.get('scientific_review') or raw
    scope_key = case.get('acceptance_scope')
    if not (review or scope_key or case.get('reviewed_warnings') or case.get('pending_warnings')):
        return None

    decision = review.get('user_decision') or {}
    purpose = dict(eligible=False, label='用途待核对',
                   scope=review.get('display_scope') or review.get('scope') or '未找到可核对的用途说明',
                   warnings=review.get('warnings') or case.get('reviewed_warnings') or case.get('pending_warnings') or [],
                   reason='原签收未明确涵盖本次整栋显热比较，仅供查阅。')
    for key in ('reviewed_at', 'evidence_sha256', 'original_result_sha256', 'method', 'decision'):
        if review.get(key):
            purpose[key] = review[key]
    if decision.get('reviewer'):
        purpose['reviewer'] = decision['reviewer']
    if raw.get('id'):
        purpose['id'] = raw['id']
    if case.get('mode') != 'controlled':
        purpose['reason'] = '原签收未明确涵盖本次自然室温比较，仅供查阅。'
        return purpose

    manual = decision.get('acceptance_mode') == 'scoped_warmup'
    annual = scope_key == 'annual_sensible_loads_only'
    if not annual and not (manual and not scope_key):
        return purpose
    if case.get('period') != [1, 1, 12, 31] or case.get('days') != 365:
        purpose['reason'] = '整栋全年显热签收不适用于截取时段或不完整的全年记录。'
        return purpose

    reused = case.get('status') == 'reused'
    purpose['reason'] = ('复用来源或年度签收尚未核实，请回原批次核对。' if reused else
                         '未能复核与本次结果对应的全年显热签收，请查看原记录。')
    if not (review.get('decision') == 'accepted_with_notes' and review.get('evidence_sha256')
            and raw.get('id') and case.get('status') in ('passed', 'reused')):
        return purpose
    from result_purpose import inspect
    try:
        detail = inspect(root, evidence['batch_id'], evidence['index'], evidence['result_sha256'])
        receipts = detail['records']
        if reused:
            origin = detail['purpose'].get('origin')
            if not origin or origin['sha'] != evidence['result_sha256'] or origin['attempt'] != case.get('attempt'):
                return purpose
            purpose['origin'] = origin
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return purpose
    for receipt in receipts:
        if (receipt['kind'] == 'annual' and receipt['state'] == 'verified'
                and receipt.get('id') == raw['id']
                and receipt.get('evidence_sha256') == review['evidence_sha256']):
            purpose.update(eligible=True, label='仅整栋全年显热',
                           reason='本地点、原冻结条件下的全年供暖、制冷和合计显热需求。')
            if reused:
                purpose['reason'] += f" 复用原批次尾号 {origin['batch'][-8:]} 第 {origin['index']+1} 个算例。"
            break
    return purpose


def reference(case, purpose):
    """Never pass the filesystem paths or restricted load values into a design."""
    evidence = case.get('evidence') or {}
    return dict(purpose=purpose, **{k:evidence[k] for k in ('batch_id','index','result_sha256')
                                   if k in evidence})
