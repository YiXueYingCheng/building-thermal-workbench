"""Local-only library controller. Registrations contain paths, hashes and small labels only."""
from __future__ import annotations
from collections import OrderedDict
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
import datetime, hmac, json, os, threading, uuid, tempfile, re, math
from .catalog import (Catalog, Problem, ROOT, changed, choose_root, brief,
                     normalize, sha, key, root_ok)
from .pairing import pair_info, listed, history_hint
from .g59b_history import inspect_history, read_series

class Once:
    """Concurrent requests for the same immutable file share one calculation; failures are retryable."""
    def __init__(self,capacity,weight=0):
        self.lock=threading.Lock()
        self.done=OrderedDict()
        self.pending={}
        self.capacity=capacity
        self.maxweight=weight
        self.weight=0
    def __call__(self,k,func):
        from concurrent.futures import Future
        with self.lock:
            if k in self.done:
                self.done.move_to_end(k)
                return self.done[k][0]
            mine=k not in self.pending
            ticket=self.pending.setdefault(k,Future())
        if not mine:return ticket.result()
        try:
            out=func()
            n=len(out.get("points",[])) if self.maxweight else 0
            with self.lock:
                if not self.maxweight or n<=self.maxweight:
                    self.done[k]=(out,n)
                    self.weight+=n
                    while len(self.done)>self.capacity or (self.maxweight and self.weight>self.maxweight):
                        _,(_,size)=self.done.popitem(last=False)
                        self.weight-=size
            ticket.set_result(out)
            return out
        except BaseException as err:
            ticket.set_exception(err)
            raise
        finally:
            with self.lock:self.pending.pop(k,None)

def verify(s,expected):
    if not isinstance(s,str) or not s.isascii() or not hmac.compare_digest(s,expected):
        raise changed()

def number(x):
    if not re.fullmatch("[0-9]{1,12}",str(x)):raise Problem("请选择实际记录中的编号。")
    return int(x)

class Registry:
    """Only an explicit save writes to this private location. Existing rows are immutable."""
    def __init__(self,directory):
        self.directory=Path(directory)
        self.file=self.directory/"registry.json"
        self.lock=threading.RLock()
    def rows(self):
        with self.lock:
            if not self.file.exists():return {}
            try:
                data=json.loads(self.file.read_bytes())
                if data.get("schema")!=1:raise ValueError()
                result=data["registrations"]
                if not isinstance(result,dict) or any(k!=key(v["identity"]) for k,v in result.items()):
                    raise ValueError()
                return result
            except Exception as err:
                raise Problem("登记簿校验未通过，已保留原文件。仍可重新选目录查阅。","registry",409) from err
    def public(self):
        return [dict(id=k,created=r["created"],title=r["title"],mode=r["mode"],
            model=r["identity"]["model"],history=r["identity"]["history"])
            for k,r in reversed(list(self.rows().items()))]
    def add(self,row):
        with self.lock:
            k=key(row["identity"])
            data=self.rows()
            if k in data:return k,False
            data[k]=row
            self.directory.mkdir(exist_ok=True,parents=True)
            root_ok(self.directory)
            buf=json.dumps(dict(schema=1,registrations=data),ensure_ascii=False,indent=1,allow_nan=False)
            # TEMP is inside the private registry, never inside the original folder.
            part=self.directory/(uuid.uuid4().hex+".pending")
            with part.open("x",encoding="utf-8",newline="\n") as f:
                f.write(buf+"\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(part,self.file)
            if self.rows().get(k)!=row:raise Problem("本地登记后回读失败。")
            return k,True

def registration(c,m,d,p):
    identity={"folder":str(c.base),"model":m.name if m else None,"history":d.name if d else None,
        "input_sha":p["model"],"history_sha":p["history"],"evidence":p["proofs"]}
    label=c.title
    if m:label+=" · "+(brief(m).get("control") or m.file.name)
    if d:label+=" · "+p["history"][:8]
    return dict(identity=identity,title=label,mode=p["mode"],created=datetime.datetime.now().astimezone().isoformat(timespec="seconds"))

class Desk:
    def __init__(self,folder=ROOT/"local",picker=choose_root):
        self.store=Registry(folder)
        self.picker=picker
        self.folders={}
        self.case_names={}
        self.scans={}
        self.catalog_lock=threading.RLock()
        self.picker_lock=threading.Lock()
        self.inputs=Once(6)
        self.dbs=Once(5)
        self.series_cache=Once(12,85000)
        self.drafts=Once(3)
        self.work=threading.BoundedSemaphore(3)
    def _scan(self,slug,folder,refresh=True):
        with self.catalog_lock:
            if not refresh and slug in self.scans:return self.scans[slug]
            c=Catalog(slug,folder,title=self.folders[slug][1] if slug in self.folders else None)
            previous=self.scans.get(slug)
            if previous and c.revision==previous.revision and c.base==previous.base:return previous
            self.scans[slug]=c
            # Only user-selected roots live in this process. No saved locations until registration.
            return c
    def pick(self):
        if not self.picker_lock.acquire(blocking=False):raise Problem("已打开选目录窗口，请完成现有选择。","busy",409)
        try:
            root=self.picker()
            if not root:return {"cancelled":True}
            scope=self.folder_id(root)
            if not scope:
                scope=next((s for s,p in list(self.scans.items()) if p.base==root),None)
            return self._scan(scope or uuid.uuid4().hex,root).view()
        finally:self.picker_lock.release()
    def folder_id(self,root):
        return next((s for s,(path,_) in self.folders.items() if Path(root)==path),None)
    def catalog(self,q):
        slug=q.get("scope")
        if slug in self.folders:root=self.folders[slug][0]
        elif slug in self.scans:root=self.scans[slug].base
        else:raise Problem("该目录还没有在本次会话中打开，请重新选择，或从登记簿打开。","scope",404)
        c=self._scan(slug,root,refresh=q.get("refresh")=="1")
        view=c.view()
        for item in view["histories"]:
            item["hint"]=history_hint(c,c.entries[item["id"]])
        if q.get("example"):
            scope,im,sq=self.case_names.get(q["example"],(None,None,None))
            if scope!=slug:raise Problem("该示例与当前目录不一致。")
            ids=[i.short for i in c.inputs if i.digest()==im]
            sqls=[d.short for d in c.list("result") if d.digest()==sq]
            if len(ids)!=1 or (sq and len(sqls)!=1):raise changed()
            view["preset"]={"model":ids[0],"db":sqls[0] if sq else ""}
        return view
    def only(self,q):
        c=self.scans.get(q.get("scope"))
        if c is None:raise Problem("当前会话尚未扫描该目录，请重新选择。","scope",404)
        verify(q.get("rev"),c.revision)
        m=c.get(q.get("model"),"input")
        d=c.get(q.get("db"),"result")
        if not m and not d:raise Problem("请先选择一份模型或结果库。")
        return c,m,d
    def _model(self,c,m):
        from .g59b_model import parse_model
        def build():
            b=m.small()
            verify(sha(b),m.digest())
            v=parse_model(b,m.file.name)
            from .weekly import enrich
            enrich(v,b,m.file.name)
            if v.get("sha256") and v["sha256"]!=m.digest():raise changed()
            return v
        out=self.inputs(m,build)
        refs=[]
        for ref in out.get("external_references",[]):
            name=(ref.get("file_name") or ref.get("file") or ref.get("path") or ref.get("filename") or ref.get("target") or "") if isinstance(ref,dict) else str(ref)
            digest=ref.get("reference_sha256") if isinstance(ref,dict) else None
            found=c.supplied_hash(m,digest) if digest else bool(name and c.supplied(m,name))
            refs.append({"name":name,"found":found,"source":ref})
        m.check()
        return dict(out,dependencies=refs,source=brief(m))
    def _history(self,d):
        db=self.dbs(d,lambda:inspect_history(d.check().file))
        d.check()
        return db
    def state(self,q,*,force=False):
        c,m,d=self.only(q)
        model=self._model(c,m) if m else None
        history=self._history(d) if d else None
        p=pair_info(c,m,d,model,history,force=force)
        if p['mode']=='bound' and (c.token,p['model'],p['history']) in self.case_names.values():
            p['original']=c.token
        if "proof" in q:verify(q["proof"],p["token"])
        if c is not self.scans.get(c.token):raise changed()
        if m:m.check()
        if d:d.check()
        return c,m,d,model,history,p
    def view(self,q,force=False):
        c,m,d,model,history,p=self.state(q,force=force)
        row=registration(c,m,d,p)
        try:rid=key(row["identity"]) if key(row["identity"]) in self.store.rows() else None
        except Problem:rid=None
        import layer_history
        provenance=layer_history.unknown(p['model'],'结果库尚未与唯一运行模型核实配对。')
        if p['mode']=='bound':
            provenance=layer_history.from_bytes(getattr(self,'workspace',None),p['model'],m.small(),m.file.name)
            m.check()
            d.check()
        return {"model":model,"history":history,"pair":p,"registration":rid,"layer_history":provenance,
                "selection":dict(scope=c.token,rev=c.revision,model=m.short if m else "",db=d.short if d else "",proof=p["token"])}
    def register(self,q):
        c,m,d,model,history,p=self.state(q,force=True)
        verify(q.get("proof"),p["token"])
        if not p["can_register"]:raise Problem("当前输入与结果不能合并登记。可改选或仅登记其中一项。","conflict",409)
        k,created=self.store.add(registration(c,m,d,p))
        return {"id":k,"created":created,"bytes":self.store.file.stat().st_size,"files_copied":0}
    def reopen(self,q):
        row=self.store.rows().get(q.get("id"))
        if not row:raise Problem("找不到该条本机登记。","unknown",404)
        x=row["identity"]
        path=Path(x["folder"])
        slug=self.folder_id(path) or ("reg-"+key(str(path))[:20])
        try:
            c=self._scan(slug,path)
            v=self.catalog({"scope":slug})
            args={"scope":slug,"rev":c.revision}
            for field,arg in (("model","model"),("history","db")):
                if x[field]:
                    e=c.byname.get(x[field].casefold())
                    if not e or e.name!=x[field]:raise changed()
                    args[arg]=e.short
            result=self.view(args,force=True)
            if result["registration"]!=q["id"] or result["pair"]["mode"]!=row["mode"]:raise changed()
            return {"catalog":v,"case":result}
        except (OSError,ValueError,KeyError) as err:
            raise Problem("原件暂时离线、文件已变或核对依据不再一致。登记仍在，请接回原位置或重新选择目录。","changed",409) from err
    def records(self,q):
        c,m,d,model,history,p=self.state(q)
        verify(q.get("proof"),p["token"])
        if not d or p["mode"] not in ("bound","history"):
            raise Problem("请切换为单独查库，或先核实与结果相符的模型。","conflict",409)
        env=number(q.get("env"));var=number(q.get("series"))
        start,end=str(q.get("start","")),str(q.get("end",""))
        if not all(re.fullmatch(r"(?:\d{4}-)?\d\d-\d\d",s) for s in (start,end)):raise Problem("请给出起止日期。")
        result=self.series_cache((d,env,var,start,end),lambda:read_series(d.check().file,env,var,start,end))
        d.check()
        if m:m.check()
        listed(c,d)
        return dict(result,identity={"input_sha":p["model"],"history_sha":p["history"],"mode":p["mode"]})
    def draft(self,q,download=False):
        c,m,d,model,history,p=self.state(q)
        verify(q.get("proof"),p["token"])
        if m is None or p["mode"] not in ("bound","model"):raise Problem("请先选定一份原始模型。")
        from .preview import preview
        result=self.drafts((m,q.get("roof"),q.get("solar")),lambda:preview(m,model,q))
        m.check()
        if download:
            verify(q.get("draft"),result["summary"]["sha256"])
            return result["bytes"],result["filename"]
        return result["summary"]
