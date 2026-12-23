"""Result destinations are operational records, separate from physical inputs."""
from pathlib import Path
from contextlib import contextmanager,closing
import ctypes,hashlib,json,math,msvcrt,os,re,shutil,sqlite3,uuid
from foundation import ROOT,now,read_json,write_json,owned,canonical,loads,digest,sha

def volume(path):
    root = Path(path).anchor
    if os.name != 'nt':
        usage = shutil.disk_usage(root)
        return dict(root=root, serial=str(os.stat(root).st_dev), filesystem='local', drive_type='本地卷', free_gib=usage.free/2**30)
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.GetVolumeInformationW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32), ctypes.c_wchar_p, ctypes.c_uint32]
    k.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    serial = ctypes.c_uint32();maximum = ctypes.c_uint32();flags = ctypes.c_uint32()
    label = ctypes.create_unicode_buffer(261);fs = ctypes.create_unicode_buffer(261)
    if not k.GetVolumeInformationW(root, label, len(label), ctypes.byref(serial), ctypes.byref(maximum), ctypes.byref(flags), fs, len(fs)):
        raise OSError('保存位置所在磁盘离线或无法读取。')
    drive = k.GetDriveTypeW(root)
    if drive not in (2, 3):
        raise ValueError('当前仅支持本机磁盘或外置磁盘，不支持网络盘。')
    if fs.value.upper() not in ('NTFS', 'EXFAT', 'REFS'):
        raise ValueError('请使用NTFS、exFAT或ReFS；FAT32等格式无法可靠保存大型结果文件。')
    return dict(root=root, serial=f'{serial.value:08x}', filesystem=fs.value, label=label.value,
                drive_type='可移动卷' if drive == 2 else '本地卷（也可能是外置盘）', free_gib=shutil.disk_usage(root).free/2**30)

def identity(info):
    return {key: info[key] for key in ['root', 'serial', 'filesystem']}

def reserved_roots():
    """OS/application folders are never workbench output locations."""
    if os.name!='nt':return []
    system_drive=os.environ.get('SystemDrive','C:')
    defaults=[Path(system_drive+'/')/name for name in ('Windows','Program Files','Program Files (x86)','ProgramData')]
    configured=[Path(os.environ[key]) for key in ('SystemRoot','WINDIR','ProgramFiles','ProgramFiles(x86)','ProgramW6432','ProgramData') if os.environ.get(key)]
    return [p.resolve() for p in defaults+configured]

def safe_path(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('请填写完整的结果文件夹路径。')
    raw = raw.strip().strip('"')
    path = Path(raw)
    if not path.is_absolute() or raw.startswith(('\\\\', '//')) or path == Path(path.anchor) or '..' in path.parts:
        raise ValueError('请选用本机磁盘下的专用文件夹，不能使用盘符根目录、网络路径或相对路径。')
    resolved=path.resolve()
    reserved=reserved_roots()+[Path(path.anchor)/name for name in ('$RECYCLE.BIN','System Volume Information')]
    if any(resolved==root or resolved.is_relative_to(root) for root in reserved):
        raise ValueError('不能将结果保存在系统、程序安装或磁盘保留目录中，请选择自己的专用文件夹。')
    for part in path.parts[1:]:
        if any(ch in part for ch in '<>:"|?*') or any(ord(ch) < 32 for ch in part) or part.endswith((' ', '.')):
            raise ValueError('文件夹名称含有不支持的字符。')
    for parent in [path, *path.parents]:
        if parent.is_symlink() or (parent.exists() and getattr(parent.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('结果位置暂不支持符号链接、目录联接或其他重定向文件夹。')
    return resolved

def writable(folder):
    """Only create and remove our unique, tiny probe file."""
    path = Path(folder)/('.write-check-'+uuid.uuid4().hex+'.tmp')
    payload = uuid.uuid4().bytes
    try:
        with path.open('xb') as f:
            f.write(payload);f.flush();os.fsync(f.fileno())
        if path.read_bytes() != payload:
            raise OSError('写入回读不一致。')
    finally:
        if path.is_file():
            try:path.unlink()
            except OSError as error:
                import warnings
                warnings.warn('结果目录写入回读检查已结束，但检查临时文件未能清理：'+str(path)+'；'+str(error),RuntimeWarning)

MARKER='.building-workbench-next-output.json'

def workspace_key(root):
    return hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()

def prior_marker(path):
    file=path/MARKER
    safe_path(str(file))
    if not file.exists():return None
    if not file.is_file() or file.stat().st_size>4096:
        raise ValueError('结果目录标识无效，请核对所选文件夹。')
    marker=read_json(file)
    if not (isinstance(marker,dict) and type(marker.get('schema')) is int and marker['schema']==1
            and isinstance(marker.get('id'),str) and re.fullmatch('[0-9a-f]{32}',marker['id'])
            and isinstance(marker.get('workspace'),str) and re.fullmatch('[0-9a-f]{64}',marker['workspace'])):
        raise ValueError('无法识别此结果目录标识，请选择原工作台登记的文件夹。')
    return marker

def check_existing_folder(path):
    if not path.is_dir():raise ValueError('请选中以前存放结果的文件夹。')
    marker=prior_marker(path)
    sampled=0
    for child in path.iterdir():
        if child.name==MARKER:continue
        if not re.fullmatch('[0-9a-f]{32}',child.name) or not child.is_dir() or child.is_symlink() or getattr(child.lstat(),'st_file_attributes',0)&0x400:
            raise ValueError('此文件夹含有其他内容（'+child.name+'）。请选择直接存放算例的专用结果目录。')
        # A registered directory can contain failed, interrupted or cache-only attempts.
        if sampled>=3:continue
        result=safe_path(str(child/'result.json'))
        if not result.is_file():continue
        data=read_json(result)
        if not (isinstance(data,dict) and data.get('attempt')=='attempt_'+child.name
                and re.fullmatch('[a-f0-9]{64}',str(data.get('identity'))) and isinstance(data.get('artifacts'),dict)):
            raise ValueError('算例结果记录与目录不符：'+child.name)
        if marker is None:
            model=safe_path(str(child/'model.epJSON'))
            checks=[value for name,value in data['artifacts'].items() if Path(name).name=='model.epJSON']
            if not model.is_file() or checks!=[sha(model)]:
                raise ValueError('缺少目录标识，抽查的模型与结果记录无法核对：'+child.name)
        sampled+=1
    if marker is None and not sampled:
        raise ValueError('没有找到工作台目录标识或可核对的算例结果。新目录请使用“登记新目录”。')
    return marker,sampled

def historical_binding(root,path):
    dbpath=Path(root)/'data/execution/queue.sqlite'
    if not dbpath.is_file():return None
    found=None
    with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
        for table in ('batch_storage','attempt_storage'):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():continue
            for row in db.execute('SELECT DISTINCT snapshot,sha256 FROM '+table):
                snap=decode(row)
                if Path(snap['path'])!=path:continue
                if found and any(found[k]!=snap[k] for k in ('id','marker','volume')):
                    raise ValueError('此路径对应多份不同的历史登记，请核对原磁盘及登记。')
                found=snap
    return found

@contextmanager
def locked(root):
    path=owned(Path(root)/'data/output-storage.lock',root);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as f:
        if f.seek(0,2)==0:f.write(b'0');f.flush()
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise ValueError('保存位置正在更新，请稍后重试。')
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

def config(root=ROOT):
    p=Path(root)/'data/output-storage.json'
    return read_json(p) if p.exists() else dict(schema=1,default='local',roots=[])

def local(root=ROOT):
    return dict(id='local',label='工作区结果目录',path=str(Path(root).resolve()/'runs'),marker=None,volume=None)

def entries(root=ROOT):return [local(root),*config(root)['roots']]

def entry(ident=None,root=ROOT):
    ident=ident or config(root)['default']
    row=next((r for r in entries(root) if r['id']==ident),None)
    if row is None:raise ValueError('保存位置未登记，请重新选择。')
    return row

def inspect(item,root=ROOT,probe=False):
    path=safe_path(item['path']);info=volume(path)
    from inspection_io import current
    reads=current()
    if reads:reads.watch_value('output-volume:'+str(path.anchor),lambda:identity(volume(path)),identity(info))
    if item.get('volume') and identity(info)!=item['volume']:raise ValueError('磁盘身份与登记不同，请接回原磁盘；不会改存其他位置。')
    if item['id']=='local' and not path.exists():
        if probe:path.mkdir(parents=True,exist_ok=True)
        else:return dict(item,online=True,current_volume=info,free_gib=info['free_gib'],error=None,directory_pending=True)
    if not path.is_dir():raise ValueError('保存文件夹不可用，请检查连接；不会自动改存其他位置。')
    if item.get('marker'):
        if prior_marker(path)!=item['marker']:raise ValueError('保存目录标识不匹配，请检查原磁盘及文件夹。')
        if workspace_key(root) not in (item['marker'].get('workspace'),item.get('confirmed_workspace')):
            raise ValueError('工作区路径已变化，请使用“续用已有结果目录”重新核对。')
    if probe:writable(path)
    return dict(item,online=True,current_volume=info,free_gib=info['free_gib'],error=None)

def status(root=ROOT):
    rows=[]
    for item in entries(root):
        try:rows.append(inspect(item,root))
        except (OSError,ValueError) as e:rows.append(dict(item,online=False,free_gib=None,error=str(e)))
    return dict(default=config(root)['default'],items=rows,workspace_path=str(Path(root).resolve()),workspace_free_gib=volume(root)['free_gib'])

def register(raw,label,root=ROOT,*,reuse=False):
    if (Path(root)/'.recovery-copy.json').exists():raise ValueError('恢复副本不能登记新的计算位置。')
    if not isinstance(label,str) or not 1<=len(label.strip())<=60:raise ValueError('请输入 1 至 60 字的位置名称。')
    path=safe_path(raw);workspace=Path(root).resolve()
    if path==workspace or path.is_relative_to(workspace) or workspace.is_relative_to(path):raise ValueError('工作区已有默认结果目录；新增位置请选择工作区之外的独立文件夹。')
    if len(str(path))+1+32+35>=260:raise ValueError('保存路径过长，请选择较短的文件夹，给算例和结果文件留出空间。')
    with locked(root):
        info=volume(path)
        cfg=config(root)
        existing=None
        for known in [local(root),*cfg['roots']]:
            kp=Path(known['path']).resolve()
            if path==kp:
                if not reuse:return inspect(known,root,True)
                existing=known
                continue
            if path.is_relative_to(kp) or kp.is_relative_to(path):raise ValueError('保存位置不能互相包含，请选独立文件夹。')
        marker=None
        binding=existing
        if reuse:
            marker,sampled=check_existing_folder(path)
            history=historical_binding(workspace,path)
            if existing and history and any(existing[k]!=history[k] for k in ('id','marker','volume')):
                raise ValueError('此目录的登记与历史批次不一致，请核对原登记。')
            binding=existing or history
            if binding and (binding['marker']!=marker or binding['volume']!=identity(info)):
                raise ValueError('与原登记的目录标识或磁盘不符，请接回原结果目录。')
            if binding and any(r['id']==binding['id'] and r is not existing for r in cfg['roots']):
                raise ValueError('原保存位置编号已登记到其他路径，请检查磁盘路径。')
        elif path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError('此目录已有内容。如为工作台结果，请点击“续用已有结果目录”。')
        path.mkdir(parents=True,exist_ok=True);writable(path)
        if marker is None:
            marker=dict(schema=1,id=uuid.uuid4().hex,workspace=workspace_key(workspace))
            with (path/MARKER).open('x',encoding='utf8') as f:json.dump(marker,f);f.flush();os.fsync(f.fileno())
        item=existing or dict(id=binding['id'] if binding else 'storage_'+uuid.uuid4().hex[:16],
                              label=label.strip(),path=binding['path'] if binding else str(path),
                              marker=marker,volume=identity(info),created=now())
        if reuse:item['confirmed_workspace']=workspace_key(workspace)
        result=inspect(item,root)
        if existing is None:cfg['roots'].append(item)
        write_json(workspace/'data/output-storage.json',cfg,workspace)
        if reuse:result.update(sampled=sampled,is_default=cfg['default']==item['id'])
        return result

def capture(ident=None,root=ROOT,probe=False):
    r=inspect(entry(ident,root),root,probe)
    return dict(id=r['id'],label=r['label'],path=r['path'],marker=r.get('marker'),volume=identity(r['current_volume']))

def reference_destination(root,ident=None):
    """Keep the registered destination for provenance without touching an unused drive."""
    item=entry(ident,root)
    if item['id']=='local':return capture('local',root)
    return {k:item[k] for k in ('id','label','path','marker','volume')}

def verify(snapshot,root=ROOT,probe=False):
    if not isinstance(snapshot,dict):raise ValueError('缺少保存位置快照，请重新核对预算。')
    item=entry(snapshot.get('id'),root)
    if item['path']!=snapshot.get('path') or item.get('marker')!=snapshot.get('marker'):raise ValueError('保存位置登记改变，请重新核对。')
    if not isinstance(snapshot.get('volume'),dict):raise ValueError('保存位置缺少磁盘身份。')
    return inspect(dict(item,volume=snapshot['volume']),root,probe)

def select(ident,root=ROOT):
    if (Path(root)/'.recovery-copy.json').exists():raise ValueError('恢复副本不能更改后续计算位置。')
    with locked(root):
        snap=capture(ident,root,True);cfg=config(root);cfg['default']=ident;write_json(Path(root)/'data/output-storage.json',cfg,root)
    return snap

GIB = 2**30
RESULT_START_GIB = .1
WORK_START_GIB = .02

def drive_check(role, drive, free, reserve, extra, *, peers=0):
    """A volume has one floor, even when workspace and results share it."""
    amounts=(free,reserve,extra,peers)
    if not all(type(v) in (int,float) and math.isfinite(v) and v>=0 for v in amounts):
        raise ValueError('磁盘余量或启动预算无效，请重新核对。')
    required=math.ceil(reserve+extra+peers)
    return dict(role=role,drive=drive,free_bytes=int(free),reserve_bytes=math.ceil(reserve),
                extra_bytes=math.ceil(extra),peer_bytes=math.ceil(peers),
                available_bytes=max(0,int(free-reserve)),required_bytes=required,
                shortage_bytes=max(0,required-int(free)))

def disk_reason(checks):
    names={'workspace':'工作盘','target':'结果盘','both':'工作与结果同盘'}
    def amount(n):
        if n<1024:return f'{n:,} B'
        if n<1024**2:return f'{n/1024:,.2f} KiB'
        return f'{n/1024**2:,.2f} MiB'
    return '；'.join(f"{names[d['role']]} {d['drive']} 还差 {amount(d['shortage_bytes'])}，"
                    f"可用 {amount(d['free_bytes'])}，含预留需 {amount(d['required_bytes'])}"
                    for d in checks if d['shortage_bytes']) or None

def capacity(snapshot,target_extra_bytes,workspace_extra_bytes,reserve_gib,root=ROOT):
    r=verify(snapshot,root);workspace=volume(root);same=identity(workspace)==identity(r['current_volume'])
    for number in (target_extra_bytes,workspace_extra_bytes,reserve_gib):
        if type(number) not in (int,float) or not math.isfinite(number) or number<0:raise ValueError('磁盘预算数值无效。')
    reserve=reserve_gib*GIB
    target=r['current_volume']
    target_free,work_free=target['free_gib']*GIB,workspace['free_gib']*GIB
    if same:
        checks=[drive_check('both',workspace['root'],min(target_free,work_free),reserve,
                            target_extra_bytes+workspace_extra_bytes)]
    else:
        checks=[drive_check('workspace',workspace['root'],work_free,reserve,workspace_extra_bytes),
                drive_check('target',target['root'],target_free,reserve,target_extra_bytes)]
    return dict(destination=snapshot,same_volume=same,workspace_path=str(Path(root).resolve()),workspace_volume=identity(workspace),
        target_free_bytes=checks[-1]['free_bytes'],workspace_free_bytes=checks[0]['free_bytes'],
        target_required_bytes=checks[-1]['required_bytes'],workspace_required_bytes=checks[0]['required_bytes'],
        target_extra_bytes=target_extra_bytes,workspace_extra_bytes=workspace_extra_bytes,reserve_bytes=reserve,
        checks=checks,fits=not any(d['shortage_bytes'] for d in checks))

def schema(db):
    db.execute('CREATE TABLE IF NOT EXISTS batch_storage(batch TEXT PRIMARY KEY,snapshot TEXT NOT NULL,sha256 TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS attempt_storage(attempt TEXT PRIMARY KEY,batch TEXT NOT NULL,snapshot TEXT NOT NULL,sha256 TEXT NOT NULL)')

def _read_row(root,table,column,value):
    path=Path(root)/'data/execution/queue.sqlite'
    if not path.exists():return None
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        if not db.execute("select 1 from sqlite_master where type='table' and name=?",(table,)).fetchone():return None
        return db.execute('SELECT snapshot,sha256 FROM '+table+' WHERE '+column+'=?',(value,)).fetchone()

def _row(root,table,column,value):
    row=_read_row(root,table,column,value)
    from inspection_io import current
    reads=current()
    if reads:reads.watch_value('output-binding:'+str(root)+':'+table+':'+str(value),lambda:_read_row(root,table,column,value),row)
    return row

def decode(row):
    data=loads(row[0])
    if digest(data)!=row[1]:raise ValueError('任务保存位置记录发生变化，请核查。')
    return data

def batch_destination(root,batch):
    row=_row(root,'batch_storage','batch',batch)
    # Existing batches always retain their historical workspace destination.
    return local_destination(decode(row),root) if row else capture('local',root)


def local_destination(snapshot,root):
    from history_locations import workspace_path
    if snapshot.get('id')=='local' and Path(snapshot['path'])!=Path(root)/'runs' and workspace_path(root,snapshot['path'])==Path(root)/'runs':
        return capture('local',root)
    return snapshot

def attempt_folder(root,attempt,probe=False):
    if not re.fullmatch('attempt_[a-f0-9]{32}',str(attempt)):raise ValueError('计算尝试编号无效。')
    row=_row(root,'attempt_storage','attempt',attempt)
    if not row:return owned(Path(root)/'runs'/attempt[8:],root)
    snapshot=local_destination(decode(row),root);verify(snapshot,root,probe)
    return owned(safe_path(str(Path(snapshot['path'])/attempt[8:])),snapshot['path'])

def checked_path(path,root=ROOT):
    """Workspace files or paths tied to a registered, pinned external attempt."""
    from history_locations import workspace_path
    raw=workspace_path(root,path);p=raw.resolve();workspace=Path(root).resolve()
    if p.is_relative_to(workspace):return owned(p,workspace)
    safe_path(str(raw))
    for item in entries(root):
        base=Path(item['path']).resolve()
        if not p.is_relative_to(base):continue
        rel=p.relative_to(base)
        if len(rel.parts)<2 or not re.fullmatch('[a-f0-9]{32}',rel.parts[0]):raise ValueError('文件不在已登记算例目录内。')
        folder=attempt_folder(root,'attempt_'+rel.parts[0])
        if folder.parent!=base:raise ValueError('结果位置与原执行登记不一致。')
        return owned(p,folder)
    raise ValueError('结果文件不属于工作区或已登记的计算位置。')

def result_folder(result,root=ROOT):
    folder=attempt_folder(root,result['attempt'])
    models=[checked_path(p,root) for p in result['artifacts'] if Path(p).name=='model.epJSON']
    if len(models)!=1 or models[0].parent!=folder:raise ValueError('结果模型与原执行位置不一致。')
    return folder

def write_run(path,value,root=ROOT):
    path=checked_path(path,root)
    write_json(path,value,path.parent)

def start_capacity(root,snapshot,policy,running=(),*,allowance=None):
    """Single source for the next launch. Exclude results growing on unrelated volumes."""
    ordinary=dict(target_bytes=RESULT_START_GIB*GIB,workspace_bytes=WORK_START_GIB*GIB)
    new=allowance or ordinary
    work=new['workspace_bytes']
    target=new['target_bytes']
    if running:
        from variable_outputs import profile_allowance
        work_id=identity(volume(root))
        for run in running:
            profile=run['job']['case'].get('variable_profile')
            usage=profile_allowance(profile) if profile else ordinary
            work+=usage['workspace_bytes']
            disk=identity(volume(run['folder']))
            if run.get('result_volume') and run['result_volume']!=disk:
                raise ValueError('在算任务的结果盘已变化，请核对原磁盘。')
            if disk==snapshot['volume']:
                target+=usage['target_bytes']
            elif disk==work_id:
                work+=usage['target_bytes']
    out=capacity(snapshot,target,work,policy['disk_reserve_gib'],root)
    out.update(active_jobs=len(running),next_target_bytes=new['target_bytes'],next_workspace_bytes=new['workspace_bytes'])
    if allowance:
        out['variable_allowance']=allowance
    out['reason']=None if out['fits'] else disk_reason(out.get('checks',[])) or '工作盘或结果盘未达到启动所需余量'
    return out

def dispatch_capacity(root,batch,policy,running,*,profile=None):
    from variable_outputs import profile_allowance
    return start_capacity(root,batch_destination(root,batch),policy,running,
                          allowance=profile_allowance(profile) if profile else None)

def bind_attempt(db,batch,attempt,root):
    row=db.execute('SELECT snapshot,sha256 FROM batch_storage WHERE batch=?',(batch,)).fetchone()
    snapshot=decode(row) if row else capture('local',root)
    db.execute('INSERT INTO attempt_storage VALUES(?,?,?,?)',(attempt,batch,canonical(snapshot),digest(snapshot)))
    return snapshot

def planning(root,snapshot,cases,reserve_gib):
    # Preserve the existing 160 MiB/case planning allowance, now separated by
    # destination. This is a coarse preparation allowance, not a measured peak.
    out=capacity(snapshot,cases*80*1024**2,cases*80*1024**2,reserve_gib,root)
    out.update(available_bytes=out['target_free_bytes'],planning_allowance_bytes=cases*160*1024**2,
        note='暂按每项工作区 80 MiB、结果位置 80 MiB 留量；同盘合计 160 MiB/项，不是峰值保证。实际派发继续检查两处空间。')
    return out
