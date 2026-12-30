"""Evidence for adopting and reading an existing native EnergyPlus run.

A changed interpretation of a missing gas meter must never replace the record
made at execution. Keep both readings and bind the new one to this exact run.
No creation of jobs or execution of models.
"""
from pathlib import Path
from contextlib import closing
import sqlite3

from foundation import digest, read_json, sha, owned
from result_availability import path_checked


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def _unique_file(root, original, name, expected):
    matches = [path_checked(root,k) for k in original['artifacts'] if Path(k).name == name]
    _require(matches == [expected], '原件与本次运行的文件登记不符。')
    return expected


def _extra_files(root, run, case, reviewed):
    needed = ['execution.json']
    if case.get('warmup_observer'):
        needed += ['warmup.jsonl', 'run/eplusout.eio']
    if reviewed.get('gas',{}).get('gas_absent'):
        needed.append('run/eplusout.mtd')
    result = {}
    for name in needed:
        path = path_checked(root,run/name)
        _require(path == run/name and path.is_file(), '补充核对文件不在原运行目录。')
        result[name] = sha(path)
    return result


def _warmup(run, cfg, case, native):
    from warmup_coverage import history, coverage
    # Retain the engine's own assessment. The observer only proves coverage.
    rows, ended, count, reason = history(run/'warmup.jsonl', 1)
    _require(rows and rows[-1]['env']==native['scope']['environment']
             and rows[-1]['steps']*case['step_minutes']==60,
             '正式期的预热环境或步长与输入不符。')
    w = coverage(run,cfg,None,ended,count,reason,True,observed_env=rows[-1]['env'])
    _require(w['state']=='complete' and w['engine_days']==count and count>0,
             '预热逐日记录与引擎的正式期记录不完整。')
    return w


def inspect_native(root, job, case, raw, fresh, run):
    """Allow a narrowly explained reclassification, never a changed number."""
    from native_result_details import _recheck
    from result_timeline import ensure_closed_sql
    before = raw['native_outputs']
    updated = fresh['native_outputs']
    _require(type(case.get('native_output_scope')) is int and case['native_output_scope']==1
             and job['identity']==case['identity']==raw['identity'] and job['attempt']==raw['attempt']
             and raw['status']=='review' and not raw.get('scientific_review'),
             '本次复核与原生输入或执行记录不同。')
    sql = _unique_file(root,raw,'eplusout.sql',run/'run/eplusout.sql')
    ensure_closed_sql(sql)
    _require(sha(run/'result.json') == job['result_sha256'] and
             path_checked(root,job['result']) == run/'result.json',
             '首次结果与提交复核的文件不同。')
    expected = dict(before)
    check = None
    pending = list(raw['pending_warnings'])
    if before != updated:
        proof = dict(summary_sha256=job['result_sha256'], sql_sha256=sha(sql))
        check = _recheck(root,sql,raw,proof)
        _require(check and before.get('gas',{}).get('gas_absent') is False
                 and not before['gas'].get('warnings') and not before['gas'].get('files'),
                 '原生输出核对结果发生变化，无法仅用天然气表的适用性解释。')
        expected.pop('absent')
        expected.update(gas=check['gas'], not_applicable=check['not_applicable'], unverified=0)
        pending = check['pending_warnings']
    _require(expected==updated and fresh['pending_warnings']==pending
             and fresh['warnings']==raw['warnings'], '重新读取的警告或适用范围与原件不符。')
    additional = _extra_files(root,run,case,updated)
    actual = {path_checked(root,k):v for k,v in fresh['artifacts'].items()}
    retained = {path_checked(root,k):v for k,v in raw['artifacts'].items()}
    if check:
        _require(check['mtd_sha256']==additional['run/eplusout.mtd'], '表计明细在核对中发生变化。')
        retained[run/'run/eplusout.mtd'] = check['mtd_sha256']
    _require(retained == actual and sha(sql)==actual[sql], '重新核验的文件与原始资料不同。')
    warmup = _warmup(run,case['warmup_observer'],case,updated) if case.get('warmup_observer') else None
    _require(additional == _extra_files(root,run,case,updated), '复核期间预热或表计文件发生变化。')
    ensure_closed_sql(sql)
    return dict(schema=1, batch=job['batch'], index=job['idx'], attempt=job['attempt'],
                identity=job['identity'], original_result_sha256=job['result_sha256'],
                sql_sha256=actual[sql], model_sha256=case['model_sha256'],
                raw_outputs_sha256=digest(before), original_pending_sha256=digest(raw['pending_warnings']),
                native_outputs=updated, reclassification=check, warmup=warmup, files=additional)


def original_record(raw, notes, root):
    """Return only a bound original. An accepted summary is a separate file."""
    if not notes:
        return raw
    path = path_checked(root,notes['original_result'])
    _require(sha(path)==notes['original_result_sha256'], '采用前原摘要发生变化。')
    return read_json(path)


def audited_receipt(root, raw, notes):
    """Verify the acceptance, scope, report and additional files as one unit."""
    from history_locations import workspace_path
    from output_storage import result_folder
    review = raw['scientific_review']
    where = owned(Path(root)/'verification/result-reviews'/review['id'],root)
    evidence_file = owned(workspace_path(root,review['evidence']),where)
    _require(evidence_file==where/'outcome.json' and sha(evidence_file)==review['evidence_sha256'],
             '采用说明与核对记录不对应。')
    evidence = read_json(evidence_file)
    item = evidence.get('native_audit')
    _require(isinstance(item,dict) and item.get('schema')==1 and
             notes['evidence_kind']=='user_review_with_notes_v1' and
             not notes['user_decision'].get('acceptance_mode'),
             '缺少针对这份原件的逐项复核与采用说明。')
    history = original_record(raw,notes,root)
    run = result_folder(raw,root)
    report_path = where/'report.json'
    _require(sha(report_path)==item['report_sha256'], '复核报告已变化。')
    report = read_json(report_path)
    receipt = item['receipt']
    _require(report.get('native_audit')==receipt and report['recommendation']=='user_decision'
             and evidence['original_warnings']==history['pending_warnings']
             and report['checks']==evidence['checks'] and report['checks']
             and all(c['passed'] is True for c in report['checks']), '复核报告和采用依据不一致。')
    conclusion, = evidence['review_conclusions']
    _require(receipt['schema']==1 and receipt['index']==conclusion['index']
             and receipt['batch']==conclusion['batch'] and receipt['attempt']==conclusion['attempt']==raw['attempt']
             and receipt['identity']==raw['identity']
             and receipt['original_result_sha256']==review['original_result_sha256']
             and path_checked(root,notes['original_result'])==run/'result.json'
             and receipt['raw_outputs_sha256']==digest(history['native_outputs'])
             and receipt['original_pending_sha256']==digest(history['pending_warnings']),
             '采用说明不属于该批次的首次结果。')
    proof = receipt.get('reclassification')
    if proof:
        _require(proof['summary_sha256']==review['original_result_sha256']
                 and proof['sql_sha256']==receipt['sql_sha256']
                 and proof['mtd_sha256']==receipt['files']['run/eplusout.mtd']
                 and proof['pending_warnings']==report['pending_warnings']
                 and receipt['native_outputs']['gas']==proof['gas'], '表计复核与首次结果不一致。')
    else:
        _require(receipt['native_outputs']==history['native_outputs']
                 and report['pending_warnings']==history['pending_warnings'], '原生结果与采用记录不一致。')
    return receipt


class ViewOnlyReview(ValueError):
    """An accepted result may be useful for reading without authorizing reuse."""


def reuse_confirmation(root, raw, notes, receipt, confirmed_by):
    """Bind a later explicit permission to an old, unchanged review.

    Only for decisions recorded before the checkbox existed. The local
    custodian writes this one supplemental receipt separately, never by a
    budget lookup or by guessing the intent of free text.
    """
    decision = notes['user_decision']
    _require('reuse_same_input' not in decision and not decision.get('acceptance_mode')
             and isinstance(confirmed_by,str) and 0<len(confirmed_by.strip())<=80,
             '这条复核已有明确的使用选择，或缺少补充确认。')
    review = raw['scientific_review']
    where = owned(Path(root)/'verification/result-reviews'/review['id'],root)
    done = read_json(owned(where/'acceptance.json',where))
    _require(done['status']=='accepted_with_notes' and done['batch']==receipt['batch']
             and done['index']==receipt['index'] and done['raw_preserved'] is True,
             '补充确认与已采用的算例不一致。')
    return dict(schema=1, reuse_same_input=True, confirmed_by=confirmed_by,
                review_id=review['id'],evidence_sha256=review['evidence_sha256'],
                result_sha256=done['result_sha256'], batch=receipt['batch'],index=receipt['index'],
                identity=receipt['identity'], model_sha256=receipt['model_sha256'],
                sql_sha256=receipt['sql_sha256'],scope=notes['scope'])


def allow_same_input(root,raw,notes,receipt):
    decision=notes['user_decision']
    if decision.get('reuse_same_input') is True:
        return
    if 'reuse_same_input' not in decision:
        where=owned(Path(root)/'verification/result-reviews'/raw['scientific_review']['id'],root)
        path=owned(where/'same-input.json',where)
        if path.is_file():
            grant=read_json(path)
            if isinstance(grant,dict) and grant==reuse_confirmation(root,raw,notes,receipt,grant.get('confirmed_by')):
                return
    raise ViewOnlyReview('已采用供查阅，尚未确认相同输入可以直接复用。')


def require_reusable(root, case, raw, notes, *, batch, index, plan):
    """A review can be read for its stated purpose even if it cannot be reused."""
    from output_storage import result_folder
    from result_timeline import ensure_closed_sql
    from native_meter_check import verify_gas
    from native_weather import requested
    from execution_inputs import observer_checksum
    run = result_folder(raw,root)
    sql = _unique_file(root,raw,'eplusout.sql',run/'run/eplusout.sql')
    ensure_closed_sql(sql)
    native = raw['native_outputs']
    _require(case.get('native_output_scope')==1 and not raw.get('warmup_diagnostic')
             and raw['checks'].get('warmup_converged',True) is True
             and not raw.get('pending_warnings') and raw['status']=='passed',
             '原生结果的预热或待核状态不能用于直接复用。')
    if notes:
        receipt = audited_receipt(root,raw,notes)
        allow_same_input(root,raw,notes,receipt)
        native = receipt['native_outputs']
        _require(receipt['batch']==batch and receipt['index']==index
                 and receipt['identity']==case['identity']
                 and receipt['model_sha256']==case['model_sha256']
                 and receipt['sql_sha256']==sha(sql)
                 and receipt['files']==_extra_files(root,run,case,native),
                 '复核绑定的原件、预热或用途依据发生变化。')
        if case.get('warmup_observer'):
            _require(receipt['warmup']==_warmup(run,case['warmup_observer'],case,native)
                     and sha(run/'wb_warmup.py')==observer_checksum(plan['code_hashes']),
                     '预热记录或程序与采用时不同。')
    model_path = _unique_file(root,raw,'model.epJSON',run/'model.epJSON')
    _require(sha(model_path)==case['model_sha256'],'实际模型已变化。')
    model = read_json(model_path)
    wanted = requested(model)
    _require(native.get('unverified')==0 and not native.get('absent')
             and native['requested']==len(wanted)==native['series']+native['not_applicable']
             and native['series']>0 and native['readings']>0, '还有输出要求未核实，不能整份复用。')
    if native['not_applicable']:
        gas_count = sum(k[:3]==(1,'naturalgas:facility','') for k in wanted)
        _require(gas_count==native['not_applicable'] and native['gas']['gas_absent'] is True,
                 '不适用项与原表计请求不一致。')
        try:
            with closing(sqlite3.connect(sql.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
                db.row_factory=sqlite3.Row
                db.execute('PRAGMA query_only=ON')
                db.execute('BEGIN')
                _require(verify_gas(model,db,sql.parent)==native['gas'], '天然气设备与表计依据发生变化。')
        except sqlite3.Error as err:
            raise ValueError('无法重新读取表计原件。') from err
    ensure_closed_sql(sql)
    return native

