"""Keep read-only, proven controlled outputs outside the pending simulation list.

One immutable input bundle has all requested models. A review uses dense job
indices and retains each input row's original bundle index. The reference
record stays bound to the actual old batch; it is not a synthetic queue job.
"""
from copy import deepcopy
from pathlib import Path
from foundation import digest, owned, read_json, sha

# Only the serving process can mount additional read-only result stores. HTTP
# clients never pass filesystem locations or choose unverified result ids.
_MOUNTS = {}


def register_history(root, mounts):
    entries = []
    for path, pins in mounts:
        refs = frozenset((r['batch'],r['index'],r['sha']) for r in pins)
        if not refs:
            raise ValueError('历史资料需要明确指定原批次和结果摘要。')
        entries.append((Path(path).resolve(),refs))
    _MOUNTS[Path(root).resolve()] = tuple(entries)


def _sources(root):
    return _MOUNTS.get(Path(root).resolve(), ())


def _require(ok, message='温控结果与本次核对清单不一致，请重新核对。'):
    if not ok:
        raise ValueError(message)


def _checked_rows(root, plan, folder):
    import g59e_reuse
    mounts = _sources(root)
    found = g59e_reuse.find_all(root, plan, source_roots=tuple(m[0] for m in mounts),
                                 source_pins=tuple(m[1] for m in mounts), target_dir=folder)
    checks = []
    for case in plan['cases']:
        if case['mode'] != 'controlled':
            continue
        match = found[case['index']]
        source = match.get('source') if match['reusable'] else None
        if source is not None:
            _require(source.get('mode') == 'controlled')
            if source.get('source_origin') == 'history':
                slot = source['source_slot']
                if (type(slot) is not int or not 1 <= slot <= len(mounts)
                        or (source['batch'],source['index'],source['sha256']) not in mounts[slot-1][1]):
                    source = None
                    match = dict(state='incomplete',reason='原件与登记的历史资料不一致，温控需要重新核对。')
            else:
                _require(source.get('source_origin') == 'local')
        checks.append(dict(index=case['index'], site_id=case['site_id'], city=case['city'], mode='controlled',
                           state=match['state'], reason=match['reason'], reusable=source is not None,
                           source=deepcopy(source)))
    return checks


def _key(rows):
    # Exclude UI text from evidence identity. Changes of source, even with
    # numerically equal output, are distinct preparation decisions.
    return digest([(r['index'], r['site_id'], r['state'], r['source']) for r in rows])


def bind(root, plan, staging, *, record=None):
    """Run before publishing the immutable review, after staging both models."""
    rows = plan['cases']
    count = len(rows)
    _require(count == len({(c['site_id'], c['mode']) for c in rows})
             and count == 2 * len({c['site_id'] for c in rows})
             and all(c['index']==i and c['mode'] in ('controlled','natural') for i,c in enumerate(rows)),
             '本次每个地点应有一份温控和一份自然室温输入。')
    checks = _checked_rows(root, plan, staging)
    used = {r['index'] for r in checks if r['reusable']}
    refs = [c for c in rows if c['index'] in used]
    keep = [c for c in rows if c['index'] not in used]
    plan['comparison'] = dict(requested=count, checks=checks, references=refs, signature=_key(checks))
    if refs:
        plan['cases'] = [dict(c, bundle_index=c['index'], index=i) for i,c in enumerate(keep)]
        plan['case_count'] = len(keep)


def _full_plan(root, plan):
    # Form a temporary view for re-verification only. Never change a frozen file.
    info = plan['comparison']
    folder = owned(Path(root)/'data/execution/reviews'/plan['id'],root)
    rows = []
    for i,case in enumerate(plan['cases']):
        _require(case['index'] == i)
        row = dict(case)
        row['index'] = row.pop('bundle_index', i)
        rows.append(row)
    for case in info['references']:
        _require(case['mode']=='controlled' and
                 sha(owned(folder/case['model_file'],folder)) == case['model_sha256'],
                 '用于核对温控的模型已改变，请重新准备输入。')
        rows.append(case)
    rows.sort(key=lambda c:c['index'])
    _require(len(rows)==info['requested'] and all(c['index']==i for i,c in enumerate(rows)))
    controlled = [row for row in rows if row['mode']=='controlled']
    _require(len(controlled)==len(info['checks'])==len(rows)//2
             and info['signature']==_key(info['checks'])
             and all((c['index'],c['site_id'],c['mode'])==(r['index'],r['site_id'],r['mode'])
                     and r['reusable'] is (r['source'] is not None) for c,r in zip(controlled,info['checks'])))
    _require({c['index'] for c in info['references']} == {r['index'] for r in info['checks'] if r['reusable']})
    manifest = read_json(owned(Path(root)/'data/model-inputs'/plan['bundle_id']/'manifest.json',root))
    _require(len(rows)==manifest['case_count']==len(manifest['cases'])
             and all(all(r[k]==c[k] for k in ('site_id','mode','period','step_minutes'))
                     for r,c in zip(rows,manifest['cases'])))
    return dict(plan, cases=rows, case_count=len(rows)), folder


def signature_now(root, plan):
    from coverage_dispatch import pinned_match
    from inspection_io import reading
    full,folder = _full_plan(root, plan)
    # Recheck only the bound owners. Discovery for the other sites belongs
    # to the current budget and must not supersede a valid earlier reference.
    checks=deepcopy(plan['comparison']['checks'])
    with reading():
        indexes={}
        for row in checks:
            if not row['reusable']:continue
            case=full['cases'][row['index']]
            hit=pinned_match(root,full,case,row['source'],folder,indexes=indexes)
            row.update(state=hit['state'],source=hit['source'])
        return _key(checks)


def verify(root,plan):
    if plan.get('comparison'):
        _require(plan['comparison']['signature']==signature_now(root,plan),
                 '可复用的温控结果已变化。请返回计算安排，重新查复用并准备预算。')



def _native_target(plan):
    return (len(plan.get('cases', ())) == plan.get('case_count') == 1
            and plan['cases'][0].get('native_output_scope') == 1
            and plan['cases'][0].get('mode') == 'controlled'
            and not any(plan.get(key) for key in ('comparison','independent_rerun','site_recalculation',
                                                 'probe_derivation','observation_followup','include_natural')))


def native_decision(root,plan):
    """Describe a complete local result. Never promote an imported SQL or an unreviewed attempt."""
    if not _native_target(plan):
        return None
    import sqlite3
    import g59e_reuse as gr
    from inspection_io import reading
    case = plan['cases'][0]
    row = dict(index=case['index'], site_id=case['site_id'], city=case['city'], mode=case['mode'])
    def answer(state,reason,source=None):
        hit = source is not None
        check = dict(row, state=state, reusable=hit, reason=reason, source=source)
        return dict(requested=1, reused=int(hit), checks=[check])
    try:
        with reading():
            match = gr.find_controlled(root,plan,case)
            if not match['reusable']:
                return answer(match['state'],match['reason'])
            source = match['source']
            if source['source_origin'] != 'local' or source['coverage'] != 'exact':
                return answer('incompatible','现有结果可供查阅，整份复用还需核对相同输入和输出。')
            _require(source['model_sha256']==case['model_sha256']
                     and source['output_contract']==plan['output_contract'])
            # Paired and standalone requests now verify the same local owner
            # while selecting it. Preserve the standalone budget's public keys.
            return answer('reusable',match['reason'],dict(source,**match['native_binding']))
    except (ValueError, KeyError, TypeError, IndexError, OSError, sqlite3.Error, AttributeError, OverflowError, StopIteration):
        return answer('incomplete','原结果登记、复核说明或原件无法完整核对，请重新核对。')


def reject_unbound_direct(root,plan):
    match = native_decision(root,plan)
    _require(not match or not match['reused'],
             '已有相同输入的完整结果，请重新核对预算后直接查看。若确需重算，请明确选择独立重跑。')


def verified_direct(root,plan,supplied):
    """A reference is read-only. A changed reference must never dispatch a fallback job."""
    match = native_decision(root,plan)
    message='采用依据或本次输入已变化，请重新核对预算。未提交计算。'
    _require(match and match['reused']==1,message)
    source=match['checks'][0]['source']
    _require(supplied==[dict(source,direct_reference=True)],message)
    return dict(id=source['batch'],reused_submission=True,direct_reference=True,pending=0)


def export(plan,root=None):
    """Public summary excludes model paths, raw variables and old record payloads."""
    out = {}
    if 'include_natural' in plan:
        out['include_natural'] = plan['include_natural']
    info = plan.get('comparison')
    if info:
        out['reuse_review'] = dict(requested=info['requested'], controlled=len(info['checks']),
            natural=sum(c['mode']=='natural' for c in plan['cases']), reused=len(info['references']),
            pending=plan['case_count'], checks=deepcopy(info['checks']), signature=info['signature'])
    if root is not None:
        native=native_decision(root,plan)
        if native:
            out['native_reuse']=native
        from external_models.reuse import reviews
        records=reviews(root,plan)
        if records:
            out['external_reuse']=records
            for check in out.get('reuse_review',{}).get('checks',[]):
                if not check['reusable'] and check['state']=='missing':
                    check['reason']='本地批次中没有可整份复用的温控结果。已另核对外部原件。'
    return out


def refresh_explanation(root,result):
    """Only project present-day guidance. Historical job receipts stay immutable."""
    try:
        from external_models.reuse import imported, service
        service(root)
        folder=owned(Path(root)/'data/execution/reviews'/result['id'],root)
        if not imported(read_json(owned(folder/'record.json',folder))):return
    except (ValueError,KeyError,TypeError,OSError,AttributeError):return
    for item in result.get('reuse_review',{}).get('checks',[]):
        if not item['reusable'] and item['state']=='missing':
            item['reason']='本地批次没有可整份复用的温控结果。外部结果可按所需指标复用。'
    # Don't do a full archive read while returning a stored preparation under
    # the jobs lock. The user can reopen the pinned review or request a budget.
    if not result.get('external_reuse'):
        result['external_reuse']=[
            dict(site=site,city=city,note='按这份已保存输入核对原件、条件和逐项记录。',
                 request=dict(review_id=result['id'],plan_sha256=result['plan_sha256'],site=site))
            for site,city in dict((x['site_id'],x['city']) for x in result['cases']).items()
        ]


def public(prepared,plan,root=None):
    return dict(prepared,**export(plan,root))


def verify_before_submit(root,ident,checksum):
    """Do not accept a stale reference when a reviewed plan later enters the queue."""
    import re
    _require(isinstance(ident,str) and re.fullmatch('review_[a-f0-9]{32}',ident), '清单编号无效。')
    path = owned(Path(root)/'data/execution/reviews'/ident/'plan.json',root)
    _require(sha(path)==checksum, '计算清单已变化，请重新核对。')
    plan = read_json(path)
    if plan.get('comparison'):
        from execution_inputs import load_review
        verify(root,load_review(root,ident,checksum))

