"""Additional read-only evidence for native runs.

Never write a result, change a queue status or make a case reusable. The
ordinary summary / export keeps its original dataset hash. These display
fields have their own source references and are added to read views only.
"""
from contextlib import closing
import calendar
import math
from pathlib import Path
import sqlite3
import time

from foundation import digest, read_json, sha
import inspection_io
import result_timeline as rt
from result_availability import file_state, path_checked, stamp
from native_meter_check import verify_gas


_FIELDS = {
    'operative_monthly': ('Zone Operative Temperature', 'Monthly', 'C'),
    'operative_c': ('Zone Operative Temperature', 'Run Period', 'C'),
    'air_c': ('Zone Mean Air Temperature', 'Run Period', 'C'),
    'heat_w': ('Zone Air System Sensible Heating Rate', 'Run Period', 'W'),
    'cool_w': ('Zone Air System Sensible Cooling Rate', 'Run Period', 'W'),
}
_UNAVAILABLE = (ValueError, TypeError, OSError, LookupError, OverflowError, sqlite3.Error)


def annual_readings(db, env, raw):
    """A whole-room headline requires a unique room. Never sum or average zones."""
    if raw.get('period') != [1,1,12,31] or raw.get('days') != 365:
        return {}
    zones = [r[0] for r in db.execute('SELECT ZoneName FROM Zones LIMIT 2')]
    if len(zones) != 1 or not isinstance(zones[0],str) or not zones[0].strip():
        return {}
    zone = zones[0].strip()
    result = dict(zone=zone,ids={})
    candidates = [dict(r) for r in db.execute(
        "SELECT * FROM ReportDataDictionary WHERE IsMeter=0 AND ReportingFrequency IN ('Monthly','Run Period')")]
    for key,(name,frequency,unit) in _FIELDS.items():
        matches = [v for v in candidates if v['Name']==name and v['ReportingFrequency']==frequency
                   and (v['KeyValue'] or '').strip().casefold()==zone.casefold()]
        if len(matches)!=1:
            continue
        v = matches[0]
        if v['Units']!=unit or v['Type']!='Avg' or (v['ScheduleName'] or '').strip():
            continue
        try:
            values = rt.period_points(db,env,raw,v,'01-01','12-31')
        except ValueError:
            continue
        if frequency=='Monthly':
            if len(values)!=12 or any(r['Month']!=i or r['Interval']!=1440*calendar.monthrange(2025,i)[1]
                                      for i,r in enumerate(values,1)):
                continue
            result[key] = [dict(month=r['Month'],value=r['Value']) for r in values]
        else:
            if len(values)!=1 or values[0]['Interval']!=365*1440:
                continue
            result[key] = values[0]['Value']
        result['ids'][key]=v['ReportDataDictionaryIndex']
    if 'operative_monthly' in result and 'operative_c' in result:
        mean = math.fsum(v['value']*calendar.monthrange(2025,v['month'])[1] for v in result['operative_monthly'])/365
        if not math.isclose(mean,result['operative_c'],abs_tol=1e-7,rel_tol=1e-9):
            return {}
    return result if result['ids'] else {}


def _recheck(root, sql, raw, proof):
    """Re-evaluate only a prior unverified pair that has fresh, consistent evidence."""
    n = raw['native_outputs']
    absent = n.get('absent',[])
    if (raw['status']!='review' or n.get('not_applicable')!=0 or n.get('unverified')!=len(absent)
        or n['requested']!=n['series']+len(absent) or not absent
        or any(tuple(k[:3])!=(1,'naturalgas:facility','') or len(k)!=4 for k in absent)):
        return None
    expected = {path_checked(root,k):v for k,v in raw['artifacts'].items()}
    model_path = sql.parent.parent/'model.epJSON'
    required = [model_path,sql.parent/'eplusout.err',sql.parent/'eplusout.end']
    mtd = path_checked(root,sql.parent/'eplusout.mtd')
    if not all(p in expected for p in required):
        return None
    before = {p:stamp(p) for p in [*required,mtd]}
    if any(sha(p)!=expected[p] for p in required):
        return None
    mtd_hash = sha(mtd)
    if mtd in expected and expected[mtd]!=mtd_hash:
        return None
    model = read_json(model_path)
    from native_weather import requested
    requested_gas = {k for k in requested(model) if k[:3]==(1,'naturalgas:facility','')}
    if requested_gas!={tuple(k) for k in absent} or len(requested_gas)!=len(absent):
        return None
    with closing(sqlite3.connect(sql.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        gas = verify_gas(model,db,sql.parent)
    if not gas['gas_absent'] or any(stamp(p)!=s for p,s in before.items()):
        return None
    pending = list(raw['pending_warnings'])
    for warning in gas['warnings']:
        if warning not in raw['warnings'] or warning not in pending:
            return None
        pending.remove(warning)
    prior = '原模型有 '+str(len(absent))+' 项输出要求未在结果中核实。'
    if pending.count(prior)!=1:
        return None
    pending.remove(prior)
    return dict(schema=1,not_applicable=len(absent),unverified=0,gas=gas,pending_warnings=pending,
                mtd_sha256=mtd_hash,summary_sha256=proof['summary_sha256'],sql_sha256=proof['sql_sha256'],
                original_unverified=n['unverified'],original_pending=len(raw['pending_warnings']))


def _watch(p):
    reads = inspection_io.current()
    if reads:
        reads.watch_value(('native-output-file',str(p)),lambda: file_state(p),file_state(p))


def _supplement(root,ident,row):
    registered = rt.registered_source(root,ident,row['index'],time.monotonic()+30)
    sql = registered[4]
    _watch(sql)
    _watch(Path(str(sql)+'-wal'))
    _watch(Path(str(sql)+'-journal'))
    extra = {}
    with rt.source(root,ident,row['index'],registered=registered) as (db,raw,env,proof):
        if (proof['summary_sha256']!=row['evidence']['result_sha256']
                or raw['identity']!=row['identity'] or raw['native_outputs']!=row['native_outputs']):
            return {}
        new = annual_readings(db,env,raw)
        if new:
            new.update(summary_sha256=proof['summary_sha256'],sql_sha256=proof['sql_sha256'])
            extra['native_measurements']=new
        if raw['native_outputs'].get('unverified'):
            for p in [sql.parent.parent/'model.epJSON',*(sql.parent/f'eplusout.{ext}' for ext in ('mtd','err','end'))]:
                _watch(p)
            try:
                if raw.get('scientific_review'):
                    from native_adoption import audited_receipt, original_record
                    notes = proof['review_info']
                    receipt = audited_receipt(root,raw,notes)
                    original = original_record(raw,notes,root)
                    review = _recheck(root,sql,original,dict(proof,summary_sha256=notes['original_result_sha256']))
                    if (not review or review!=receipt.get('reclassification')
                            or receipt['sql_sha256']!=proof['sql_sha256']):
                        review = None
                    else:
                        review = dict(review,original_result_sha256=review['summary_sha256'],
                                      summary_sha256=proof['summary_sha256'],accepted=True)
                else:
                    review = _recheck(root,sql,raw,proof)
            except _UNAVAILABLE:
                review = None
            if review:
                extra['native_verification']=review
    if extra:
        extra['native_details_sha256']=digest(extra)
    return extra


def present(summary,root):
    """Keep the frozen API payload available even if a detail disk is offline."""
    from layer_history import Directory, matching_draft
    directory = Directory(root)
    saved = None
    tried = False
    rows = []
    for r in summary.get('results',()):
        extra = {}
        if r.get('native_outputs') and r.get('status') in ('passed','reused','review'):
            try:
                extra = _supplement(root,summary['id'],r)
            except _UNAVAILABLE:
                extra = {}
        if r.get('evidence'):
            evidence = r['evidence']
            tag = directory.evidence(r,evidence)
            extra['evidence'] = dict(evidence,layer_history=tag)
            if (tag['status']=='legacy' and r.get('status')=='passed'
                    and summary.get('id') and evidence.get('batch_id')==summary['id']
                    and type(r.get('index')) is int and evidence.get('index')==r['index']):
                if not tried:
                    saved=matching_draft(root,summary)
                    tried=True
                if saved:
                    extra['layer_editor'] = saved
        rows.append({**r,**extra} if extra else r)
    return {**summary,'results':rows}
