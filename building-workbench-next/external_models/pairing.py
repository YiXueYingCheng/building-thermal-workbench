"""Pair by original digests. Never infer provenance just from room names or a calendar."""
from __future__ import annotations
import hashlib, json, os, re, zipfile
from functools import lru_cache
from pathlib import PureWindowsPath
from .catalog import Problem, MIB, normalize, brief, changed, relative, key
from .g59b_history import completion_note

def anchors(c,db):
    directory=db.file.parent
    look=[directory]
    if directory!=c.base and directory.name.casefold() in ("run","output","results","energyplus"):
        look.append(directory.parent)
    return [(p,n,c.byname.get(relative(p/n,c.base).casefold())) for p in look for n in ("result.json","data_point.zip","eplusout.end")]

def listed(c,db):
    out=[]
    for folder,n,e in anchors(c,db):
        if e:
            e.check()
            out.append(e)
        elif os.path.lexists(folder/n):
            raise changed()
    return out

def _join(p):
    return {k:str(v or "") for k,v in p.items()}

@lru_cache(64)
def manifest(e):
    try:
        j=json.loads(e.small(16*MIB))
        arts=j.get("artifacts",{})
        if not isinstance(arts,dict):return None
        files=[(PureWindowsPath(k),v.lower()) for k,v in arts.items()
            if isinstance(v,str) and re.fullmatch("[a-fA-F0-9]{64}",v)]
        ins=[(p,d) for p,d in files if p.suffix.lower() in {".epjson",".idf"}]
        sql=[(p,d) for p,d in files if p.name.casefold()=="eplusout.sql"]
        if len(ins)!=1 or len(sql)!=1:return None
        ip,i=ins[0];sp,s=sql[0]
        if ip.parent not in [sp.parent,sp.parent.parent]:return None
        return dict(model=i,history=s,model_name=ip.name,method="工作台原结果清单",file=e.name,
            city=str(j.get("city",""))[:120],status=str(j.get("status",""))[:80])
    except (TypeError,AttributeError,ValueError,RecursionError,OverflowError):return None

def archive_digest(z,info):
    if info.flag_bits&1 or info.file_size>512*MIB or info.compress_type not in (zipfile.ZIP_DEFLATED,zipfile.ZIP_STORED):return ""
    with z.open(info) as f:
        r=hashlib.sha256()
        length=0
        while True:
            b=f.read(512*1024)
            if not b:break
            length+=len(b)
            if length>info.file_size:return ""
            r.update(b)
        return r.hexdigest() if length==info.file_size else ""

@lru_cache(48)
def package(e):
    # Read just the runtime model and the database into a hash, never extract the archive.
    if e.size>512*MIB:return None
    try:
        with e.opening() as stream,zipfile.ZipFile(stream,"r") as z:
            info=z.infolist()
            ins=[x for x in info if x.filename.casefold() in ("in.idf","in.epjson")]
            sql=[x for x in info if x.filename.casefold()=="eplusout.sql"]
            if len(ins)!=1 or len(sql)!=1:return None
            i=archive_digest(z,ins[0]);s=archive_digest(z,sql[0])
            if not i or not s:return None
            return dict(model=i,history=s,model_name=ins[0].filename,method="原交付包中的运行输入和结果库",file=e.name)
    except (OSError,zipfile.BadZipFile,NotImplementedError,RuntimeError,EOFError,ValueError):return None

def end_text(e):
    if e.size>100000:return ""
    raw=e.small(100000).decode("utf-8","replace")
    m=re.search(r"EnergyPlus (Completed Successfully|Terminated[^-\n]*)--\s*(\d+)\s+Warning[^;]*;\s*(\d+)\s+Severe",raw,re.I)
    return {"ok":m[1].lower()=="completed successfully" and int(m[3])==0,
            "warnings":int(m[2]),"severe":int(m[3]),"file":e.name} if m else None

def history_hint(c,d):
    """Only index sidecar claims on scan. Do not read other SQL databases."""
    for folder,n,e in anchors(c,d):
        if n!="result.json" or e is None:continue
        data=manifest(e.check())
        if not data:continue
        found=[m for m in c.inputs if m.file.parent==folder and m.digest()==data["model"]]
        if len(found)!=1:continue
        b=brief(found[0])
        return dict(model=found[0].short,control=b.get("control") or "",variables=b.get("variables"),
                    location=data["city"],source=data["file"])
    return None

def supporting(c,db):
    proofs=[];end=None;notes=[];files=[]
    for e in listed(c,db):
        name=e.file.name.casefold()
        if name=="eplusout.end":
            if e.file.parent==db.file.parent and db.file.name.casefold()=="eplusout.sql":
                end=end_text(e);files.append(e)
            continue
        if name=="data_point.zip" and e.size>512*MIB:
            notes.append("交付包较大，未在本轮展开核对，仍可单独查阅结果库。")
            continue
        d=manifest(e) if name=="result.json" else package(e)
        if d:
            proofs.append(d)
            files.append(e)
        else:notes.append(e.name+" 未提供能逐一核对的输入与结果摘要。")
    return proofs,end,notes,files

def version(s):
    return re.search(r"(?<!\d)(\d+\.\d+)",str(s or ""))

def compare_structure(model,history):
    mismatches=[]
    zones,rooms=({normalize(z["name"]) for z in j.get("zones",[]) if z.get("name")} for j in (model,history))
    sims=history.get("simulations",[])
    if zones and rooms and not zones.intersection(rooms):
        mismatches.append("热区名称无一对应。")
    mv=version(model.get("version"))
    if sims and mv and all(version(s.get("version")) and version(s.get("version"))[1]!=mv[1] for s in sims):
        mismatches.append("模型与原库的引擎主次版本不一致。")
    minutes=model.get("simulation",{}).get("step_minutes")
    if minutes and sims and all(s.get("step_minutes") and abs(minutes-s["step_minutes"])>.0001 for s in sims):
        mismatches.append("模型与原库的求解步长不同。")
    return {"model_zones":len(zones),"sql_zones":len(rooms),"common":len(zones&rooms),"conflicts":mismatches}

def pair_info(c,inp,db,model,history,force=False):
    im=inp.digest(force) if inp else None
    sq=db.digest(force) if db else None
    notes=[];files=[];links=[];end=None
    if db:
        links,end,notes,files=supporting(c,db)
    proof=[dict(d,model_matches=im==d["model"],sql_matches=sq==d["history"]) for d in links]
    signatures=[{"name":e.name,"sha256":e.digest(force)} for e in files]
    structural=compare_structure(model,history) if (model and history) else None
    alternatives=[]
    for m in c.inputs if db else []:
        if any(l["sql_matches"] and l["model"]==m.digest() for l in proof):
            alternatives.append(dict(id=m.short,name=m.name,control=brief(m).get("control","")))
    status="separate"
    if not inp:status="history"
    elif not db:status="model"
    elif structural["conflicts"] or any(not d["model_matches"] or not d["sql_matches"] for d in proof):
        status="conflict"
    elif proof:status="bound"
    if status=="conflict":
        notes.extend(structural["conflicts"])
        if any(not x["sql_matches"] for x in proof):
            notes.append("所选结果库的内容与原清单不符，不能把它登记在该输入下。")
        if any(x["sql_matches"] and not x["model_matches"] for x in proof):
            notes.append("结果库的文件摘要吻合，但原清单记载的是另一份模型输入。")
    if status=="separate":notes.append("没有同时指向这份输入与结果库的原清单。即使房间、日期相同，也只按独立历史查阅。")
    if history:
        note=completion_note(history.get("simulations",[]),end)
        if note:
            if status=="bound" and end and end.get("ok"):
                note+="这里可查看历史读数。请到「复用结果」核对本次条件和指标。"
            notes.append(note)
        if not history.get("environments"):notes.append("原库中未找到可供读取的气象模拟时段。")
    identity={"model":im,"history":sq,"proofs":signatures}
    return dict(**identity,structure=structural,end=end,proof=proof,notes=notes,mode=status,
        token=key([c.token,inp.name if inp else "",db.name if db else "",identity]),
        suggested=alternatives,can_register=status in ("bound","history","model") and not c.incomplete,
        original=None,history_only=True,can_run=False)
