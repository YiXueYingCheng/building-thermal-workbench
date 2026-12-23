"""Read-only purpose labels for roof enquiries. A label never grants adoption.

The list reads the selected jobs' small registered summaries, never SQL or a
directory of review reports. Only an explicit request verifies a receipt.
"""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlencode

from foundation import read_json, sha
from output_storage import checked_path
from result_timeline import require
from warmup_review import source

_HEX = re.compile('[a-f0-9]{64}')
_BATCH = re.compile('batch_[a-f0-9]{32}')
_REVIEW = re.compile('review_[a-f0-9]{32}')
_ATTEMPT = re.compile('attempt_[a-f0-9]{32}')
_PROBLEMS = (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError)
_PENDING = {'cancelled': '已取消', 'failed': '计算失败', 'running': '计算中',
            'pending': '等待计算', 'interrupted': '已中断', 'preparing': '准备中'}


def _summary(root, job, limit):
    """Check the bytes we parse and the registered identity, without opening artifacts."""
    path = checked_path(job['result'], root)
    with path.open('rb') as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        return None
    require(hashlib.sha256(data).hexdigest() == job['result_sha256'], '汇总指纹已变化。')
    raw = json.loads(data)
    required = 'review' if job['status'] == 'review' else 'passed'
    require(job.get('identity') and raw.get('identity') == job['identity'] and
            raw.get('status') == required, '登记身份或状态不符。')
    if job['status'] != 'reused' and job.get('attempt'):
        require(job['attempt'] == raw.get('attempt'), '执行记录不符。')
    return raw


def _label(state, label, text, *, url=None, scopes=()):
    return dict(state=state, label=label, message=text, scopes=list(scopes),
                roof='check_series' if state == 'automatic' else 'restricted',
                evidence_url=url)


def _blocked():
    return _label('unverified', '来源待核', '汇总缺失、指纹或状态不符。请核对原批次，暂不用于屋面问答。')


def _ref(job):
    return dict(batch=job['batch'], index=job['idx'], sha=job.get('result_sha256'))


def _reuse_hold():
    return _label('unverified', '复用来源待核', '复用登记与原执行尚未核对一致。请回原批次核对签收用途。')


def _reuse_owner(root, job, raw, *, verify_plans=False):
    """Follow the one direct passed owner recorded by Queue._reference, never the current cache."""
    path = Path(root)/'data/execution/queue.sqlite'
    attempt = raw['attempt']
    require(_ATTEMPT.fullmatch(attempt) and _ATTEMPT.fullmatch(job['attempt'])
            and attempt != job['attempt'], '复用执行编号不符。')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        event = None
        for row in db.execute("SELECT details FROM events WHERE batch=? AND action='reused'", (job['batch'],)):
            item = json.loads(row['details'])
            if item.get('attempt') != job['attempt'] and item.get('index') != job['idx']:
                continue
            require(event is None and type(item['index']) is int and item['index'] == job['idx']
                    and item['attempt'] == job['attempt'] and item['result'] == job['result'],
                    '复用事件重复或与任务不符。')
            event = item
        require(event is not None, '缺少原复用事件。')
        src = event['source']
        review = raw.get('scientific_review') or {}
        # Display labels may have been translated since registration. Use the signed scope.
        require(_BATCH.fullmatch(src['batch']) and type(src['index']) is int and src['index'] >= 0
                and src['attempt'] == attempt and src['result_sha256'] == job['result_sha256']
                and src['review_id'] == review.get('id') and src['scope'] == review.get('scope'),
                '复用事件与原结果或用途不一致。')
        rows = db.execute('SELECT * FROM jobs WHERE attempt IN (?,?) LIMIT 3',
                          (attempt, job['attempt'])).fetchall()
        owners = {r['attempt']:dict(r) for r in rows}
        require(len(rows) == len(owners) == 2, '原执行缺失或重复。')
        owner, alias = owners[attempt], owners[job['attempt']]
        require(all(job[k] == alias[k] for k in alias) and alias['status'] == 'reused'
                and owner['status'] == 'passed' and owner['batch'] == src['batch'] and owner['idx'] == src['index']
                and all(owner[k] == job[k] for k in ('identity','result','result_sha256')),
                '复用只能追溯到唯一的原核验任务。')
        pin = db.execute('SELECT checksum FROM batches WHERE id=?', (owner['batch'],)).fetchone()
        require(pin and pin['checksum'] == src['plan_sha256'], '原清单登记不一致。')
        if verify_plans:
            from execution_queue import bound_case
            from reference_readiness import frozen_batch
            cases = []
            for task in (owner, alias):
                batch = db.execute('SELECT * FROM batches WHERE id=?', (task['batch'],)).fetchone()
                require(batch, '缺少冻结批次。')
                plan, _, _ = frozen_batch(batch, root)
                case = bound_case(plan, task)
                require(all(case[k] == raw[k] for k in ('site_id','mode','period','step_minutes'))
                        and plan['output_contract'] == raw.get('output_contract', 'monthly_period_v1'),
                        '结果与冻结条件不一致。')
                cases.append(case)
            models = [k for k in raw['artifacts'] if Path(k).name == 'model.epJSON']
            require(len(models) == 1 and raw['artifacts'][models[0]] == cases[0]['model_sha256']
                    and all(cases[0][k] == cases[1][k] for k in ('model_sha256','dependencies')),
                    '复用前后的模型或依赖不符。')
    if verify_plans:
        require(sha(checked_path(models[0], root)) == cases[0]['model_sha256'], '原执行模型不符。')
    return owner


def _calendar_files(root, job):
    if not _ATTEMPT.fullmatch(job.get('attempt') or ''):
        return None, None
    from calendar_warmup_review import location
    d = location(root, job)
    return d/'accepted.json', d/'latest.json'


def _calendar_hint(root, job):
    accepted, latest = _calendar_files(root, job)
    if accepted and accepted.is_file():
        return '当地切换日历'
    if latest and latest.is_file():
        return '日历试算未签收'
    return None


def preview(root, job, *, selected=False):
    """Show restrictions before choosing. Pointers alone are not valid receipts."""
    status = job['status']
    if status == 'failed':
        # A W00 attempt can have a signed calendar and no annual result at all.
        # Keep the receipt fingerprint distinct from the (absent) job result.
        try:
            accepted, _ = _calendar_files(root, job)
            if accepted and accepted.is_file():
                key = sha(accepted)
                url = '/api/result-purpose?' + urlencode(dict(batch=job['batch'], index=job['idx'],
                                                             calendar_sha=key))
                item = _label('calendar_only', '仅日历有登记', '全年计算未通过。仅可核对当地切换日历的签收范围。',
                              url=url, scopes=['当地切换日历'])
                item['calendar_sha'] = key
                return item
        except _PROBLEMS:
            return _blocked()
    if status not in ('review', 'reused', 'passed'):
        return _label('pending', _PENDING.get(status, '未完成'), '没有可用于屋面问答的完成结果。')
    if not job.get('result') or not _HEX.fullmatch(job.get('result_sha256') or ''):
        return _blocked()
    url = '/api/result-purpose?' + urlencode(_ref(job))
    try:
        raw = _summary(root, job, 8*1024**2 if selected else 256*1024)
        if raw is None:
            if selected:
                return _blocked()
            return _label('unexamined', '待核对汇总', '汇总较大，选定后单独核对用途。', url=url)
        info = raw.get('scientific_review')
        owner = None
        if status == 'reused' and (info or _calendar_hint(root, raw)):
            try:
                owner = _reuse_owner(root, job, raw)
            except _PROBLEMS + (sqlite3.Error,):
                return _reuse_hold()
        hint = _calendar_hint(root, owner or job)
        scopes = [hint] if hint else []
        if status == 'review':
            return _label('review', '待复核', '这次计算仍有警告待核。试算记录不能代替签收。',
                          url=url, scopes=scopes)
        from execution_queue import completion_verified
        if not completion_verified(raw, reviewed_warmup=bool(info)):
            return _label('unverified', '完成依据待核',
                          '计算完成、覆盖或预热证据未核对通过。原结果仍可查阅，暂不自动复用。', scopes=scopes)
        if info:
            annual = raw.get('acceptance_scope') == 'annual_sensible_loads_only'
            scopes.append('整栋全年显热' if annual else '限定研究用途')
            text = ('屋面问答受限。日历与全年显热的签收都不涵盖房间峰值。' if hint == '当地切换日历' and annual
                    else '这份签收只适用于整栋全年显热，不能据此分析房间峰值。' if annual
                    else '保留原警告和用途说明，不用于屋面问答。')
            label = _label('scoped', '附说明采用', text, url=url, scopes=scopes)
            if owner:
                label['origin'] = dict(_ref(owner), attempt=owner['attempt'])
                if not selected:
                    label['message'] = f"复用原批次尾号 {owner['batch'][-8:]} 第 {owner['idx']+1} 个算例。"+text
            return label
        if raw.get('reviewed_warnings') or raw.get('pending_warnings') or raw.get('acceptance_scope'):
            return _blocked()
        return _label('automatic', '自动核验通过', '可继续核对屋面和相邻房间的实际记录。尚未确认曲线齐全。',
                      url=url if hint else None, scopes=scopes)
    except _PROBLEMS:
        return _blocked()


def _entry(kind, state, title, note, *, ident=None, **more):
    row = dict(kind=kind, state=state, title=title, note=note, **more)
    if ident and _REVIEW.fullmatch(ident):
        row['id'] = ident
        row['url'] = '/api/result-reviews/' + ident
    return row


def _calendar(root, job, *, reused=False):
    """Signed rules can only be used for the original bound attempt and report."""
    from calendar_adoption import receipt_for
    from calendar_rule_snapshots import signed_paths
    from calendar_warmup_review import WORKFLOW
    from result_review import folder
    from warmup_review import failure_binding
    accepted, latest = _calendar_files(root, job)
    if not accepted or not (accepted.is_file() or latest.is_file()):
        return None, {}
    name = '当地切换日历'
    ident = None
    try:
        signed = accepted.is_file()
        key = read_json(accepted if signed else latest)['id']
        d = folder(root, key)
        task = read_json(d/'job.json')
        bind = task['failure']
        require(task['workflow'] == WORKFLOW and task['id'] == key and
                task['batch'] == job['batch'] and task['index'] == job['idx'] and
                all(bind[k] == job[k] for k in ('batch', 'idx', 'attempt', 'identity')), '日历对象不符。')
        if not signed:
            from calendar_warmup_review import current_report
            require(bind == failure_binding(job), '试算对应的状态已发生变化。')
            ident = key
            if not (d/'validity.json').is_file():
                return _entry('calendar', 'unsigned', name, '有试算登记，尚无可核对的签收。', ident=key), {}
            require(current_report(d, root), '日历依据变化。')
            return _entry('calendar', 'unsigned', name, '仅有试算，尚未签收。', ident=key), {}
        require(read_json(accepted)['binding'] == bind, '日历签收对象不符。')
        ident = key
        if reused and not all((d/f).is_file() for f in ('validity.json','report.json','calendar-result.json')):
            return _entry('calendar', 'record_only', name, '日历签收依据不全，请回原批次核对。', ident=key), {}
        receipt = receipt_for(root, job)
        require(receipt and receipt['id'] == key and receipt['binding'] == bind, '日历签收未通过核对。')
        report = read_json(d/'report.json')
        rules = signed_paths(root, d, receipt, report)
        require(report.get('contract') == WORKFLOW and not report.get('issues'), '试算结论需要复核。')
        return _entry('calendar', 'verified', name, receipt['scope'], ident=key,
                      signed_at=receipt['created'], report_sha256=receipt['report_sha256'],
                      sources=len(report['verified_sources'])), rules
    except _PROBLEMS as exc:
        if reused and isinstance(exc, (FileNotFoundError, KeyError)):
            return _entry('calendar', 'record_only', name, '日历签收依据不全，请回原批次核对。', ident=ident), {}
        return _entry('calendar', 'outdated', name,
                      '原数据或规则已变化，或签收依据不完整。旧试算不能作为有效签收。', ident=ident), {}


def _scientific(root, job, raw, rules, *, reused=False):
    """Read the accepted source, its exact conclusion and matching evidence only."""
    from calendar_evidence import reviewed_sources
    from history_locations import workspace_path
    from result_review import folder
    from review_evidence import reviewed
    annual = raw.get('acceptance_scope') == 'annual_sensible_loads_only'
    kind, name = ('annual', '整栋全年显热') if annual else ('scoped', '限定研究用途')
    ident = None
    try:
        info = reviewed(raw, root)
        data = raw['scientific_review']
        key = data.get('id')
        # Some imported decisions only retain a scoped conclusion, not a local receipt.
        if not key:
            return _entry(kind, 'record_only', name, '保留原用途说明，缺少可定位的独立签收。')
        d = folder(root, key)
        task = read_json(d/'job.json')
        receipt = read_json(d/'acceptance.json')
        bind = task['binding']
        require(task['id'] == key and task['state'] == 'ready' and
                task['batch'] == receipt['batch'] == job['batch'] and
                task['index'] == receipt['index'] == job['idx'] and
                all(bind[k] == job[k] for k in ('batch','idx','attempt','identity')) and
                receipt['status'] == 'accepted_with_notes' and
                receipt['result_sha256'] == job['result_sha256'] and
                bind['result_sha256'] == info['original_result_sha256'] and
                workspace_path(root, bind['result']) == Path(info['original_result']) and
                Path(info['evidence']) == d/'outcome.json', '签收与原结果不符。')
        ident = key
        outcome = read_json(d/'outcome.json')
        require(sha(d/'outcome.json') == info['evidence_sha256'], '依据已变化。')
        rows = outcome['review_conclusions']
        require(len(rows) == 1 and rows[0]['batch'] == job['batch'] and
                rows[0]['index'] == job['idx'], '复核未绑定本算例。')
        report = read_json(d/'report.json')
        proof = read_json(d/'decision.json') if report['recommendation'] == 'user_decision' else report
        require(proof['evidence_sha256'] == info['evidence_sha256'], '报告和依据不一致。')
        if (info.get('user_decision') or {}).get('acceptance_mode') == 'scoped_warmup':
            from warmup_scope import CONTRACT, SCOPE
            require(task.get('scoped_manual') is True and report.get('contract') == CONTRACT and
                    report.get('scope') == info['scope'] == SCOPE, '预热复核的研究用途不一致。')
            annual = True
            kind, name = 'annual', '整栋全年显热'
        if annual:
            require(report['scope'] == info['scope'] and task.get('workflow') == 'warmup_annual',
                    '年度显热用途不一致。')
        refs = outcome['verified_sources']
        require(isinstance(refs, list) and refs, '缺少原始依据。')
        # Each byte must match this decision's own fingerprint. A matching archived
        # rule is a source of bytes only; the calendar never authorizes annual use.
        for ref, (path, expected) in zip(refs, reviewed_sources(root, refs, True), strict=True):
            actual = rules.get(ref['path'], path)
            require(sha(actual) == expected, '签收引用的原件有变。')
        return _entry(kind, 'verified', name, info['display_scope'], ident=key,
                      signed_at=info['reviewed_at'], evidence_sha256=info['evidence_sha256'],
                      sources=len(refs))
    except _PROBLEMS as exc:
        if reused and isinstance(exc.__cause__ or exc, (FileNotFoundError, KeyError)):
            return _entry(kind, 'record_only', name, '签收依据不全，请回原批次核对。', ident=ident)
        return _entry(kind, 'outdated', name, '签收与原结果或引用资料未能一致核对。暂不沿用。', ident=ident)


def inspect(root, batch, index, checksum):
    _, job = source(root, batch, index)
    require(job['result_sha256'] == checksum, '结果指纹已改变，请重新选择。')
    label = preview(root, job, selected=True)
    entries = []
    if label['state'] in ('scoped', 'review', 'automatic'):
        try:
            raw = _summary(root, job, 8*1024**2)
            require(raw is not None, '汇总过大。')
            reused = job['status'] == 'reused' and bool(raw.get('scientific_review') or _calendar_hint(root, raw))
            owner = _reuse_owner(root, job, raw, verify_plans=True) if reused else job
            calendar, rules = _calendar(root, owner, reused=reused)
            if calendar:
                entries.append(calendar)
            if raw.get('scientific_review'):
                entries.append(_scientific(root, owner, raw, rules, reused=reused))
            if reused:
                require(_reuse_owner(root, job, raw, verify_plans=True) == owner, '核对期间复用来源变化。')
                label['origin'] = dict(_ref(owner), attempt=owner['attempt'])
                label['message'] = (f"取自 {owner['batch']} 的第 {owner['idx']+1} 个算例，"
                                    f"原执行 {owner['attempt']}。" + label['message'])
            require(_summary(root, job, 8*1024**2) is not None, '汇总有变。')
        except _PROBLEMS + (sqlite3.Error,):
            label, entries = (_reuse_hold() if job['status']=='reused' else _blocked()), []
    _, current = source(root, batch, index)
    require(job == current, '核对期间登记已变化，请重新选择。')
    return dict(schema=1, readonly=True, **_ref(job), purpose=label, records=entries)


def handle(root, query):
    args = {}
    for key, val in query.items():
        if isinstance(val, list):
            require(len(val) == 1, '不能重复指定用途查询条件。')
            val = val[0]
        require(isinstance(val, str), '用途查询条件无效。')
        args[key] = val
    require(_BATCH.fullmatch(args.get('batch', '')), '批次编号无效。')
    if set(args) == {'batch'}:
        from research_flow import find_sources
        return dict(schema=1, readonly=True, batch=args['batch'], choices=find_sources(root, args))
    if set(args) == {'batch', 'index', 'calendar_sha'}:
        require(re.fullmatch('[0-9]{1,9}', args['index']) and _HEX.fullmatch(args['calendar_sha']),
                '请核对日历签收标识。')
        _, job = source(root, args['batch'], int(args['index']))
        p = preview(root, job)
        require(p.get('calendar_sha') == args['calendar_sha'], '日历登记已改变，请重新选择。')
        entry, _ = _calendar(root, job)
        require(entry and preview(root, job) == p and source(root, args['batch'], job['idx'])[1] == job,
                '核对期间日历登记已变化，请重新选择。')
        return dict(schema=1, readonly=True, **_ref(job), purpose=p, records=[entry])
    require(set(args) == {'batch', 'index', 'sha'} and
            re.fullmatch('[0-9]{1,9}', args['index']) and _HEX.fullmatch(args['sha']),
            '请用批次、算例序号和汇总指纹核对用途。')
    return inspect(root, args['batch'], int(args['index']), args['sha'])

