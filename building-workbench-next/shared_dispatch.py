"""Same-host optional admission for workers sharing an explicitly configured local directory."""
import csv
import ctypes
from ctypes import wintypes
import json
import os
import shutil
import sqlite3
import subprocess
import time
import uuid
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path

import output_storage
import cpu_budget
import resources
from worker_runtime import process_info


def directory(root):
    config = Path(root) / 'config.json'
    if not config.is_file():
        return None
    raw = json.loads(config.read_text(encoding='utf-8-sig')).get('shared_dispatch_directory')
    if raw is None or raw == '':
        return None
    folder = output_storage.safe_path(raw)
    output_storage.volume(folder.anchor)
    return folder


@lru_cache(maxsize=1)
def host_user():
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography') as key:
        host = winreg.QueryValueEx(key,'MachineGuid')[0]
    whoami = Path(os.environ['SystemRoot'])/'System32/whoami.exe'
    row = next(csv.reader(subprocess.check_output([str(whoami),'/user','/fo','csv','/nh'],
        creationflags=subprocess.CREATE_NO_WINDOW).decode('ascii','replace').splitlines()))
    if not row[-1].startswith('S-1-'):
        raise ValueError('无法核对本机用户身份。')
    return host + '/' + row[-1]


def alive(pid, birth):
    info = process_info(pid)
    if info['alive'] is False:
        return False
    if info['created'] and birth:
        return info['created'] == birth if info['alive'] is True else None
    return None


def resident(row):
    """Measure working set and commitment on the same handle whose birth we check."""
    if not row['engine'] or not row['engine_born']:
        return {}
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    k.OpenProcess.restype=wintypes.HANDLE
    k.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)]
    k.CloseHandle.argtypes=[wintypes.HANDLE]
    h=k.OpenProcess(0x1000|0x10,False,row['engine'])
    if not h:
        return {}
    try:
        times=[wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h,*map(ctypes.byref,times)):
            return {}
        created=str((times[0].dwHighDateTime<<32)|times[0].dwLowDateTime)
        if created!=row['engine_born'] or times[1].dwLowDateTime or times[1].dwHighDateTime:
            return {}
        return resources.process_memory(h)
    finally:
        k.CloseHandle(h)


def remaining(row):
    sample=resident(row)
    def growth(reservation,current,peak):
        measured=sample.get(peak,0)
        forecast=max(row[reservation],measured*1.25+.05 if measured else 0)
        return max(0.,forecast-sample.get(current,0))
    return growth('ram','working_gib','peak_gib'),growth('committed','commit_gib','peak_commit_gib')


@contextmanager
def transaction(folder):
    folder.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(folder/'dispatch.sqlite', timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT NOT NULL, slots INTEGER NOT NULL CHECK(slots BETWEEN 1 AND 8))')
        db.execute('INSERT OR IGNORE INTO settings VALUES (1,?,1)',(host_user(),))
        if db.execute('SELECT owner FROM settings').fetchone()[0] != host_user():
            raise ValueError('共享计算目录登记在其他主机或用户下。')
        db.execute('CREATE TABLE IF NOT EXISTS leases (token TEXT PRIMARY KEY, pid INTEGER, born TEXT, engine INTEGER, engine_born TEXT, exclusive INTEGER, ram REAL, committed REAL, disks TEXT, floor_ram REAL, floor_disk REAL, unseen INTEGER, started REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS waiting (turn INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, born TEXT, UNIQUE(pid,born))')
        for row in db.execute('SELECT * FROM leases').fetchall():
            if alive(row['pid'],row['born']) is False and (not row['engine'] or alive(row['engine'],row['engine_born']) is False):
                db.execute('DELETE FROM leases WHERE token=?',(row['token'],))
        for row in db.execute('SELECT * FROM waiting').fetchall():
            if alive(row['pid'],row['born']) is False:
                db.execute('DELETE FROM waiting WHERE turn=?',(row['turn'],))
        yield db


def snapshot(db):
    return dict(enabled=True,limit=db.execute('SELECT slots FROM settings').fetchone()[0],
                used=db.execute('SELECT COUNT(*) FROM leases').fetchone()[0])


def status(root):
    folder = directory(root)
    if folder is None:
        return dict(enabled=False,limit=None,used=0)
    with transaction(folder) as db:
        return snapshot(db)


def set_limit(root,limit,*,expected=None):
    if type(limit) is not int or not 1<=limit<=8 or (expected is not None and type(expected) is not int):
        raise ValueError('请选择 1 至 8 的整数上限。')
    folder = directory(root)
    if folder is None:
        raise ValueError('请先配置本机共享计算目录。')
    with transaction(folder) as db:
        if expected is not None and snapshot(db)['limit'] != expected:
            raise ValueError('共享上限已经变更，请重新读取。')
        db.execute('UPDATE settings SET slots=?',(limit,))
        return snapshot(db)


class Admission:
    """One coordinator per worker. A lease covers input staging through engine completion."""
    def __init__(self,root,folder):
        self.root = Path(root)
        self.folder = folder
        self.pid = os.getpid()
        self.birth = process_info(self.pid)['created']
        if not self.birth:
            raise OSError('无法核对本端进程的创建时间。')

    def sync(self,tokens,exclusive):
        with transaction(self.folder) as db:
            # Clean up after a transient DB write failure. A live child still occupies its slot.
            for row in db.execute('SELECT token,engine,engine_born FROM leases WHERE pid=? AND born=?',(self.pid,self.birth)).fetchall():
                if row['token'] not in tokens and (not row['engine'] or alive(row['engine'],row['engine_born']) is False):
                    db.execute('DELETE FROM leases WHERE token=?',(row['token'],))
            if exclusive:
                db.execute('INSERT OR IGNORE INTO waiting(pid,born) VALUES(?,?)',(self.pid,self.birth))
            else:
                db.execute('DELETE FROM waiting WHERE pid=? AND born=?',(self.pid,self.birth))

    def acquire(self,exclusive,engine_pids,local_pids,budget,storage,policy,*,unseen=False):
        with transaction(self.folder) as db:
            leases = db.execute('SELECT * FROM leases').fetchall()
            known = {r['engine'] for r in leases if r['engine'] and alive(r['engine'],r['engine_born']) is True
                     and alive(r['pid'],r['born']) is True}
            external = set(engine_pids())-known-set(local_pids)
            if external:
                return None,'检测到未纳入共享组的 EnergyPlus，等待其完成',sorted(external)
            head = db.execute('SELECT pid,born FROM waiting ORDER BY turn LIMIT 1').fetchone()
            if head and (not exclusive or tuple(head)!=(self.pid,self.birth)):
                return None,'等待已申请的跨端独占算例',[]
            if (exclusive and leases) or any(r['exclusive'] for r in leases):
                return None,'等待跨端独占运行',[]
            if len(leases) >= snapshot(db)['limit']:
                return None,'共享并行上限已满，等待其他算例结束',[]
            peers = [r for r in leases if (r['pid'],r['born'])!=(self.pid,self.birth)]
            growth = [remaining(peer) for peer in peers]
            machine = resources.snapshot(self.root)
            for peer in peers:
                settle = 60 if peer['unseen'] else 0
                if policy.get('cpu_limit_enabled'):
                    settle = max(settle,cpu_budget.SETTLE_SECONDS)
                if settle and (peer['started'] is None or time.monotonic()-peer['started'] < settle):
                    return None,'等待其他端新启动算例的资源采样稳定',[]
            ram = max([policy['reserve_gib']]+[r['floor_ram'] for r in peers])
            delta = ram-policy['reserve_gib']
            extra=storage.get('variable_allowance') or {}
            if exclusive and not extra:
                if min(machine['available_gib'],machine['commit_available_gib'])<=ram:
                    return None,'等待共享内存保留量',[]
            elif (machine['available_gib'] < budget['required_available_gib']+delta+sum(ram for ram,_ in growth)
                  or machine['commit_available_gib'] < budget['required_commit_gib']+delta+sum(committed for _,committed in growth)):
                return None,'等待可用内存和提交额度满足各端启动预算',[]
            target = storage['destination']['path']
            disks = {}
            floor = max([policy['disk_reserve_gib']]+[r['floor_disk'] for r in peers])
            checks = {}
            for path,amount,role in ((self.root,output_storage.WORK_START_GIB,'workspace'),
                                     (target,output_storage.RESULT_START_GIB,'target')):
                volume = output_storage.volume(path)
                identity = output_storage.identity(volume)
                expected = storage.get('workspace_volume') if role=='workspace' else storage['destination'].get('volume')
                if expected and identity!=expected:
                    return None,'启动前磁盘身份已变化，请核对原工作盘与结果盘',[]
                key = json.dumps(identity,sort_keys=True)
                growth = sum(json.loads(r['disks']).get(key,0) for r in peers)
                free = shutil.disk_usage(path).free
                if key in checks:
                    free = min(free,checks[key]['free_bytes'])
                if 'target_extra_bytes' in storage:
                    local=(storage['target_extra_bytes']+storage['workspace_extra_bytes']
                           if storage['same_volume'] else storage[role+'_extra_bytes'])
                else:
                    local = storage[role+'_required_bytes']-policy['disk_reserve_gib']*2**30
                checks[key] = output_storage.drive_check('both' if key in checks else role,volume['root'],
                    free,floor*2**30,max(0,local),peers=growth*2**30)
                if extra:amount=extra[role+'_bytes']/2**30
                disks[key] = disks.get(key,0)+amount
            storage['checks']=list(checks.values())
            storage['reserve_bytes']=floor*2**30
            for role,check in (('workspace',storage['checks'][0]),('target',storage['checks'][-1])):
                storage[role+'_free_bytes']=check['free_bytes']
                storage[role+'_required_bytes']=check['required_bytes']
            storage['reason']=output_storage.disk_reason(storage['checks'])
            storage['fits']=not storage['reason']
            if storage['reason']:
                return None,'等待共享磁盘 · '+storage['reason'],[]
            token = uuid.uuid4().hex
            db.execute('INSERT INTO leases VALUES(?,?,?,NULL,NULL,?,?,?,?,?,?,?,NULL)',
                       (token,self.pid,self.birth,exclusive,budget['next_job_gib'],budget.get('reserved_commit_gib') or budget['next_job_gib'],
                        json.dumps(disks),policy['reserve_gib'],policy['disk_reserve_gib'],unseen))
            db.execute('DELETE FROM waiting WHERE pid=? AND born=?',(self.pid,self.birth))
            return token,None,[]

    def bind(self,token,pid):
        born = process_info(pid)['created']
        if not born:
            raise OSError('无法登记计算进程的创建时间。')
        with transaction(self.folder) as db:
            changed=db.execute('UPDATE leases SET engine=?,engine_born=?,started=? WHERE token=? AND pid=? AND born=?',
                               (pid,born,time.monotonic(),token,self.pid,self.birth)).rowcount
            if changed!=1:raise OSError('共享运行名额发生变化。')

    def release(self,token):
        if token:
            with transaction(self.folder) as db:
                db.execute('DELETE FROM leases WHERE token=? AND pid=? AND born=?',(token,self.pid,self.birth))
