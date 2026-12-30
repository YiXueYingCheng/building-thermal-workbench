"""G59 — bounded local folder and signature registry. Source files are never opened for writing."""
from __future__ import annotations
import datetime, hashlib, json, os, re, stat, subprocess, sys, threading, zipfile
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from collections import defaultdict
from contextlib import contextmanager
from functools import lru_cache
from dataclasses import dataclass
from uuid import uuid4

ROOT=Path(__file__).resolve().parent
TYPES={".idf":"input",".epjson":"input",".sql":"result",".sqlite":"result",".sqlite3":"result",".epw":"weather",".osm":"origin",".osw":"origin",".ddy":"design"}
META={"result.json","eplusout.end","eplusout.err","data_point.zip","manifest.json","workflow.osw","out.osw"}
# Offline or recall-on-access cloud files and junctions can escape the selection or fetch data.
UNSAFE=0x400|0x1000|0x40000|0x400000
MIB=1024*1024
class Problem(ValueError):
    def __init__(self,msg,code="invalid",status=422):
        super().__init__(msg)
        self.code=code
        self.status=status

def changed():
    return Problem("原文件或配对依据已变动。请重新扫描核对，原登记不会自动改指向。","changed",409)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def key(data):
    return sha(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode())

def stamp(st):
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)

def safe(st):
    return not (getattr(st,"st_file_attributes",0)&UNSAFE or stat.S_ISLNK(st.st_mode))

def root_ok(p):
    p=Path(p)
    if not p.is_absolute() or (".." in p.parts) or (os.name=="nt" and (not re.fullmatch("[a-zA-Z]:",p.drive) or ":" in str(p)[2:])):
        raise Problem("请选择本机磁盘上的普通文件夹。网络共享和设备路径暂不读取。")
    if p==p.parent:
        raise Problem("请选择具体项目文件夹，避免扫描整个磁盘。")
    if os.name=="nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor))==4:
            raise Problem("此位置在网络盘上。请选择本机磁盘上的文件夹。")
    for item in (*reversed(p.parents),p):
        st=item.lstat()
        if not safe(st) or not stat.S_ISDIR(st.st_mode):
            raise Problem("目录中有链接或未下载的文件夹。请直接选原件所在的本机目录。")
    return p

def choose_root():
    cp=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(ROOT/"choose.py")],
        cwd=str(ROOT),capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),check=False)
    if cp.returncode!=0:
        raise Problem("本机没有打开选目录窗口。请确认运行工作台的是当前桌面用户，且 Python 已安装 Tk。","picker")
    picked=json.loads(cp.stdout.decode("ascii"))
    return root_ok(picked) if picked else None

def relative(p,base):
    return p.relative_to(base).as_posix()

def normalize(value):
    return str(value or "").strip().casefold()

def keep_entry(path,base):
    suf=path.suffix.lower()
    typ=TYPES.get(suf)
    if not typ and path.name.lower() in META:
        typ="evidence"
    if typ and typ in ("origin","weather") and any(normalize(q) in ("test","tests","fixtures") for q in path.relative_to(base).parts[:-1]):
        typ="fixture"
    return typ

@dataclass(frozen=True)
class Entry:
    base: Path
    name: str
    typ: str
    signature: tuple
    @property
    def file(self): return self.base/self.name
    @property
    def short(self): return key([self.name,self.signature])[:24]
    @property
    def size(self): return self.signature[2]
    def check(self):
        try:
            root_ok(self.file.parent)
            st=self.file.lstat()
            if not safe(st) or not stat.S_ISREG(st.st_mode) or stamp(st)!=self.signature: raise changed()
            if self.typ=="result":
                for suf in ("-wal","-journal","-shm"):
                    if os.path.lexists(str(self.file)+suf):
                        raise Problem("结果库旁还有写入或共享文件。请等原程序关闭并确认文件齐全，再重新扫描。","busy",409)
        except OSError as e:
            raise changed() from e
        return self
    @contextmanager
    def opening(self):
        self.check()
        with self.file.open("rb") as f:
            if stamp(os.fstat(f.fileno()))[:4]!=self.signature[:4]:raise changed()
            yield f
        self.check()
    def digest(self,force=False):
        self.check()
        if force:
            with self.opening() as f:return hashlib.file_digest(f,"sha256").hexdigest()
        return cache_hash(self)
    def small(self,limit=96*MIB):
        if self.size>limit:
            raise Problem("该文本超出本次读取的内存预算。请使用较小的原输入。结果库不受这项文本限制。","large")
        with self.opening() as f:
            return f.read()
    def public(self):
        return {"id":self.short,"name":self.name,"size":self.size,"type":self.typ}

@lru_cache(1024)
def cache_hash(entry):
    return entry.digest(True)

def coerce_entry(base,fname,typ):
    f=base/fname
    st=f.lstat()
    if safe(st) and stat.S_ISREG(st.st_mode):
        return Entry(base,relative(f,base),typ,stamp(st))
    raise changed()

def registered_file(path):
    """A file taken from this workspace's registrations, never from model text."""
    path=Path(path)
    if not path.name or ":" in path.name or path.is_reserved():
        raise Problem("登记的文件位置不正确，请核对工作区设置。")
    return coerce_entry(root_ok(path.parent),path.name,"evidence").check()

class Catalog:
    def __init__(self,token,base,subset=None,*,title=None):
        self.token=token
        self.base=root_ok(base)
        self.title=title or self.base.name
        self.entries={}
        self.byname={}
        self.ignored=0
        self.incomplete=False
        self.seen=0
        self.names=set()
        self.actual_names=[]
        self.refmap={}
        search=[self.base]
        while search:
            folder=search.pop()
            try:
                root_ok(folder)
                with os.scandir(folder) as files:
                    for item in files:
                        self.seen+=1
                        if self.seen>60000:
                            self.incomplete=True
                            search.clear()
                            break
                        if item.name.lower() in (".git",".hg",".svn","node_modules","__pycache__"):
                            self.ignored+=1
                            continue
                        path=Path(item.path)
                        try:
                            st=item.stat(follow_symlinks=False)
                            if not safe(st):
                                self.ignored+=1
                                continue
                            if stat.S_ISDIR(st.st_mode):
                                if subset is None:search.append(path)
                                continue
                            if not stat.S_ISREG(st.st_mode):continue
                            name=relative(path,self.base)
                            if subset is not None and name not in subset:continue
                            self.names.add(name.casefold())
                            self.actual_names.append(name)
                            typ=keep_entry(path,self.base)
                            if typ:
                                e=coerce_entry(self.base,name,typ)
                                self.entries[e.short]=e
                                self.byname[name.casefold()]=e
                        except OSError:
                            self.ignored+=1
            except (OSError,Problem):
                if folder==self.base:raise Problem("文件夹暂时读不到，请检查本机目录是否在线。")
                self.ignored+=1
        self.revision=key([self.token,sorted(self.entries),sorted(self.names)])[:22]
        self.aliases={}
        self.inputs=[]
        seen={}
        # Collapse duplicates only within the same original run directory.
        for e in sorted(self.list("input"),key=lambda x:(x.file.name.lower()!="in.idf",x.name.casefold())):
            k=(e.file.parent,e.file.suffix.lower(),e.size)
            if e.size<96*MIB:
                k=k+(e.digest(),)
            else:
                k=k+(e.short,)
            if k in seen:
                self.aliases.setdefault(seen[k].short,[]).append(e.name)
            else:
                seen[k]=e
                self.inputs.append(e)
        self.inputs.sort(key=lambda x:(x.file.name.lower().startswith("pre-"),x.name.casefold()))
    def list(self,kind):
        return sorted((e for e in self.entries.values() if e.typ==kind),key=lambda e:e.name.casefold())
    def get(self,i,kind):
        if not i:return None
        e=self.entries.get(i)
        if not e or e.typ!=kind:raise changed()
        return e.check()
    def neighbor(self,entry,name):
        return self.byname.get(relative(entry.file.parent/name,self.base).casefold())
    def supplied_hash(self,model,ref):
        base=model.file.parent
        if base not in self.refmap:
            candidates=set()
            for name in self.actual_names:
                p=self.base/name
                if p.is_relative_to(base):
                    local=p.relative_to(base).as_posix()
                    for v in (local,local.replace("/","\\")):
                        candidates.add(sha(v.encode("utf-8")))
            self.refmap[base]=candidates
        return ref in self.refmap[base]
    def supplied(self,model,ref):
        # Compare literal file names only within the selected tree. Never follow embedded paths.
        part=PureWindowsPath(str(ref).strip())
        if part.is_absolute() or part.drive or not part.parts or ".." in part.parts:return False
        return any(relative(f.joinpath(*part.parts),self.base).casefold() in self.names for f in (model.file.parent,self.base))
    def view(self):
        files=[]
        for e in self.inputs:
            role="输入文件"
            if e.file.name.lower()=="in.idf":role="运行输入"
            elif e.file.name.lower().startswith("pre-"):role="预处理文件"
            files.append(dict(e.public(),role=role,aliases=self.aliases.get(e.short,[]),
                digest=e.digest() if e.size<96*MIB else None,**brief(e)))
        weather=[]
        for e in self.list("weather"):
            with e.opening() as f:
                row=f.readline(1500).decode("utf-8-sig","replace").strip().split(",")
            weather.append(dict(e.public(),location=row[1] if len(row)>6 and row[0].upper()=="LOCATION" else None))
        return dict(id=self.token,rev=self.revision,title=self.title,folder=self.base.name,
            scanned=self.seen,ignored=self.ignored,incomplete=self.incomplete,models=files,
            histories=[e.public() for e in self.list("result")],weather=weather,
            origin=[e.name for e in self.list("origin")],fixtures=len(self.list("fixture")),design=len(self.list("design")))

@lru_cache(96)
def brief(item):
    if item.size>16*MIB:return {}
    d=item.small(16*MIB)
    try:
        if item.name.lower().endswith(".epjson"):
            j=json.loads(d)
            if not isinstance(j,dict):return {}
            humid=j.get("ZoneControl:Humidistat",{})
            ideal=j.get("ZoneHVAC:IdealLoadsAirSystem",{})
            method={str(v.get("dehumidification_control_type","")).lower() for v in ideal.values()}
            kind="{} 个控湿器".format(len(humid)) if humid else ("未启用主动控湿" if method=={"none"} else "")
            if humid:
                names=[str(t.get("dehumidifying_setpoint_schedule_name",t.get("dehumidifying_relative_humidity_setpoint_schedule_name",""))) for t in humid.values()]
                values=[j.get("Schedule:Constant",{}).get(k,{}).get("hourly_value") for k in names]
                if len(set(values))==1 and isinstance(values[0],(float,int)) and 0<=values[0]<=100:
                    kind="相对湿度上限 {:g}%".format(values[0])
            return dict(control=kind,zones=len(j.get("Zone",{})),variables=len(j.get("Output:Variable",{})),
                       version=str(next(iter(j.get("Version",{}).values()),{}).get("version_identifier","")))
        m=re.search(rb"(?im)^\s*Version\s*,\s*(?:!.*?\n\s*)?([\d.]+)",d)
        return {"version":m.group(1).decode() if m else ""}
    except (ValueError,TypeError,IndexError,AttributeError,RecursionError,OverflowError):
        return {}
