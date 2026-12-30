"""Idempotent preparation around the frozen executor; never submits a batch."""
from pathlib import Path
from contextlib import closing
import re
import sqlite3
import g59e_comparison as pairing
from foundation import ROOT,read_json,sha,digest,canonical,loads,owned,now
from execution_inputs import load_review,public,code_hashes,prior_local_executors,OUTPUT_CONTRACT,validate_output
from input_pipeline import prepare as freeze
from model_adapter import VerifiedReader
from record_store import MissingResource


class InvalidInputBundle(ValueError):
    """A named input bundle is present but its saved metadata cannot be verified."""


def saved_input(root,ident,store,expected=None):
    if not re.fullmatch(r'inputs_[a-f0-9]{32}',str(ident)):raise ValueError('输入包编号不正确。')
    folder=owned(Path(root)/'data/model-inputs'/ident,root)
    try:
        m=read_json(folder/'manifest.json')
        r=read_json(folder/'record.json')
        bound=(m['id'],m['record_id'],m['revision'],m['identity']['record'])
        saved=(ident,r['id'],r['revision'],digest(r))
        checksum=sha(folder/'manifest.json')
    except (FileNotFoundError,NotADirectoryError) as error:
        try:
            folder.stat()
        except FileNotFoundError:
            raise MissingResource('没有该输入包。') from error
        raise InvalidInputBundle('输入包缺少清单或方案快照，请核查或恢复该输入包。') from error
    except (IsADirectoryError,KeyError,TypeError,ValueError) as error:
        raise InvalidInputBundle('输入包清单或方案快照的内容无效，请核查或恢复该输入包。') from error
    if bound!=saved:
        raise InvalidInputBundle('输入包与绑定方案版本不一致。')
    from g59e_scope import verify_bundle
    verify_bundle(r,m)
    if r!=store.get(r['id'],r['revision']):raise ValueError('输入包未对应已保存的方案版本。')
    if expected is not None and expected!=dict(id=r['id'],revision=r['revision']):raise ValueError('所选输入包不属于当前保存版本。')
    return m,r,checksum

def submitted(root,bundle_id):
    path=Path(root)/'data/execution/queue.sqlite'
    if not path.exists():return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5)) as db:
        db.row_factory=sqlite3.Row
        rows=[dict(r) for r in db.execute('SELECT id,review,plan,checksum,mode,created FROM batches ORDER BY created DESC,rowid DESC')]
    from coverage_dispatch import review_binding
    return [review_binding(root,dict(b,plan=loads(b['plan']))) for b in rows if loads(b['plan']).get('bundle_id')==bundle_id]

def checked(root,review,checksum,bundle_id,bundle_sha,record,queue_plan=None,*,historical=False):
    p=load_review(root,review,checksum,historical=historical)
    if (p['bundle_id'],p['bundle_sha256'],p['record_id'],p['revision'],p['record_sha256'])!=(bundle_id,bundle_sha,record['id'],record['revision'],digest(record)):
        raise ValueError('已准备清单与输入包或保存版本不一致，请保留并核查。')
    if p['id']!=review or (queue_plan is not None and p!=queue_plan):raise ValueError('已提交批次与冻结清单不一致。')
    folder=owned(Path(root)/'data/model-inputs'/bundle_id,root);manifest=read_json(folder/'manifest.json');reader=VerifiedReader()
    for c in manifest['cases']:
        reader.check(dict(path=str(owned(folder/c['model_file'],folder)),sha256=c['model_sha256']))
        if c.get('audit'):
            from input_pipeline import read_audit
            read_audit(folder,c)
    reader.unchanged()
    return p

def _registered_preparation(db, root, ident, identity):
    """Find this intent at the current or closest audited local revision."""
    codes = identity['code_hashes']
    row = db.execute('SELECT * FROM preparations WHERE key=?', (digest(identity),)).fetchone()
    if row is not None or not db.execute('SELECT 1 FROM preparations WHERE bundle_id=? LIMIT 1', (ident,)).fetchone():
        return row, codes
    for previous in prior_local_executors(root, codes):
        key = digest(dict(identity, code_hashes=previous))
        row = db.execute('SELECT * FROM preparations WHERE key=?', (key,)).fetchone()
        if row is not None:
            return row, previous
    return None, codes


def prepare(root,ident,store,expected=None,separate_from=None,output_contract=OUTPUT_CONTRACT,*,include_natural=None,restore_review=None):
    root=Path(root).resolve();m,r,bundle_sha=saved_input(root,ident,store,expected)
    if include_natural is not None:
        from g59e_scope import verify_bundle
        verify_bundle(r,m,include_natural)
    if restore_review is not None and (separate_from is not None or m.get('format')=='frozen_probe_v1'):
        raise ValueError('独立重跑和补测需从各自的原清单恢复。')
    if m.get('format')=='frozen_probe_v1':
        if separate_from is not None:
            raise ValueError('请从补测批次选择独立重跑。')
        from probe_planning import _existing, _review
        intent=m['probe_derivation']['intent']
        row=_existing(root,intent)
        if not row:raise ValueError('没有对应补测预算，请从原始结果核对。')
        saved=_review(root,store,row,intent)
        if saved['bundle_id']!=ident or saved['output_contract']!=output_contract:
            raise ValueError('原补测输入或记录频率不一致，请从原批次核对。')
        return dict(saved,preparation_reused=True)
    validate_output(r,output_contract)
    rows=[b for b in submitted(root,ident) if b['plan']['output_contract']==output_contract]
    if separate_from is not None:
        candidates=[b for b in rows if b['id']==separate_from]
        if len(candidates)!=1:raise ValueError('另备清单必须明确引用此输入包的原批次。')
        b=candidates[0];checked(root,b['review'],b['checksum'],ident,bundle_sha,r,b['plan'])
    # A one-row intervention retains the original bundle id. It must never
    # become the full arrangement when a user reopens the original budget.
    rows=[b for b in rows if not any(b['plan'].get(key) for key in
          ('site_recalculation','observation_followup','independent_rerun'))]
    if rows and separate_from is None:
        b=rows[0];p=checked(root,b['review'],b['checksum'],ident,bundle_sha,r,b['plan'])
        return dict(pairing.public(public(p,root),p,root),preparation_reused=True,existing_batch={k:b[k] for k in ('id','mode','created')},existing_batch_count=len(rows))
    codes=code_hashes();identity=dict(bundle_sha256=bundle_sha,code_hashes=codes,separate_from=separate_from)
    if output_contract!=OUTPUT_CONTRACT:identity['output_contract']=output_contract
    key=digest(identity)
    folder=owned(root/'data/execution',root);folder.mkdir(parents=True,exist_ok=True)
    # Independent registry and write lock: repeated threads/processes cannot create duplicate plans.
    with closing(sqlite3.connect(folder/'preparations.sqlite',timeout=30)) as db:
        db.row_factory=sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS preparations(key TEXT PRIMARY KEY,bundle_id TEXT NOT NULL,bundle_sha256 TEXT NOT NULL,review TEXT NOT NULL,checksum TEXT NOT NULL,created TEXT NOT NULL)')
        db.execute('BEGIN IMMEDIATE')
        try:
            if db.execute('SELECT 1 FROM preparations WHERE bundle_id=? AND bundle_sha256<>?',(ident,bundle_sha)).fetchone():
                raise ValueError('已登记输入包的清单内容变化，请保留并核查。')
            row,registered_codes=_registered_preparation(db,root,ident,identity)
            if row:
                if (row['bundle_id'],row['bundle_sha256'])!=(ident,bundle_sha):
                    raise ValueError('原预算登记与本次输入包不一致，请重新核对。')
                p=checked(root,row['review'],row['checksum'],ident,bundle_sha,r)
                if p['code_hashes']!=registered_codes or code_hashes()!=codes:raise ValueError('已准备清单的执行版本不一致。')
                if p['output_contract']!=output_contract:raise ValueError('已准备清单的输出类型不一致。')
                if p.get('comparison'):
                    current=pairing.signature_now(root,p)
                    if current!=p['comparison']['signature']:
                        # Keep the old review addressable; a different set of reusable
                        # sources produces a different immutable budget registration.
                        key=digest(dict(identity,comparison=current))
                        row=db.execute('SELECT * FROM preparations WHERE key=?',(key,)).fetchone()
                        if row:
                            p=checked(root,row['review'],row['checksum'],ident,bundle_sha,r)
                            if (p.get('comparison',{}).get('signature')!=current or p['code_hashes']!=codes
                                    or p['output_contract']!=output_contract):
                                raise ValueError('复用范围或输出约定变化，请重新准备。')
            if row:
                result=pairing.public(public(p,root),p,root);reused=True
            else:
                if restore_review is None:
                    result=freeze(root,ident,output_contract=output_contract,pair_reuse=separate_from is None)
                    p=read_json(root/'data/execution/reviews'/result['id']/'plan.json')
                else:
                    # An internal caller may already have frozen a complete review
                    # before registering it. Require its exact id and digest. No
                    # directory search, implicit fallback or new input generation.
                    review,checksum=restore_review
                    p=checked(root,review,checksum,ident,bundle_sha,r)
                    if (p['output_contract']!=output_contract
                            or any(p.get(k) for k in ('site_recalculation','probe_derivation',
                                                       'independent_rerun','observation_followup'))
                            or len(m['cases'])!=p.get('comparison',{}).get('requested',p['case_count'])
                            or p.get('include_natural')!=m['identity'].get('include_natural')):
                        raise ValueError('已有清单与本次范围、输出或计算安排不一致。')
                    pairing.verify(root,p)
                    result=pairing.public(public(p,root),p,root)
                    if result['plan_sha256']!=checksum:
                        raise ValueError('重新登记前预算原件已变化。')
                if p['bundle_sha256']!=bundle_sha or p['record_sha256']!=digest(r) or p['code_hashes']!=codes or code_hashes()!=codes:
                    raise ValueError('准备期间输入或程序变化，请保留现场并重新核对。')
                if key!=digest(identity) and p.get('comparison',{}).get('signature')!=current:
                    raise ValueError('温控结果在准备期间发生变化，请重新核对。')
                db.execute('INSERT INTO preparations VALUES(?,?,?,?,?,?)',(key,ident,bundle_sha,result['id'],result['plan_sha256'],now()))
                reused=restore_review is not None
            db.commit()
        except BaseException:db.rollback();raise
    # Another request may have submitted this exact review while it was being restored.
    matches=[b for b in submitted(root,ident) if b['review']==result['id']]
    existing={k:matches[0][k] for k in ('id','mode','created')} if matches else None
    return dict(result,preparation_reused=reused,existing_batch=existing,existing_batch_count=len(matches),separate_from=separate_from)
