"""Read-only, machine-wide EnergyPlus observations for the desktop panel."""
from contextlib import closing
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time

import cpu_budget
import resources
from worker_runtime import process_info


class ProcessEntry(ctypes.Structure):
    _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
                ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD), ('name', w.WCHAR * 260)]


def available_memory():
    class MemoryStatus(ctypes.Structure):
        _fields_ = [('length', w.DWORD), ('load', w.DWORD)] + [
            (name, ctypes.c_ulonglong) for name in ('total','available','commit','free_commit','virtual','free_virtual','extended')]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError('无法读取可用物理内存')
    return status.available / resources.GiB


def process_list():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = ProcessEntry()
        entry.size = ctypes.sizeof(entry)
        if not kernel.Process32FirstW(handle, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        names, engines = {}, {}
        while True:
            names[entry.pid] = entry.name.lower()
            if names[entry.pid] == 'energyplus.exe':
                engines[entry.pid] = entry.parent
            if not kernel.Process32NextW(handle, ctypes.byref(entry)):
                if ctypes.get_last_error() != 18:
                    raise ctypes.WinError(ctypes.get_last_error())
                return names, engines
    finally:
        kernel.CloseHandle(handle)


def engine_sample(pid):
    """All readings refer to a single process handle. None means it already exited."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    handle = kernel.OpenProcess(0x1000 | 0x10, False, pid) or kernel.OpenProcess(0x1000, False, pid)
    unknown = dict(pid=pid, born=None, ticks=None, rss=None)
    if not handle:
        return None if ctypes.get_last_error() == 87 else unknown
    try:
        name = ctypes.create_unicode_buffer(32768)
        length = w.DWORD(len(name))
        if not kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(length)):
            return unknown
        if Path(name.value).name.lower() != 'energyplus.exe':
            return None
        times = [w.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *map(ctypes.byref, times)):
            return unknown
        birth, exit_time, system, user = map(cpu_budget.filetime, times)
        if exit_time:
            return None
        return dict(pid=pid, born=birth, ticks=system+user, rss=resources.process_memory(handle)['working_gib'] or None)
    finally:
        kernel.CloseHandle(handle)


def read_reserve(root):
    path = root/'data/execution/queue.sqlite'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=.1)) as db:
        row = db.execute("SELECT value FROM settings WHERE key='resources'").fetchone()
    return resources.settings(json.loads(row[0]))['reserve_gib'] if row else None


def registered_worker(root, pid, birth):
    if not root.is_absolute() or root.drive.startswith('\\\\'):
        return False
    path = root/'data/execution/worker.json'
    try:
        record = json.loads(path.read_text(encoding='utf-8-sig'))
        return (record.get('pid') == pid and record.get('process_created') == birth
                and Path(record['root']) == root)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def worker_roots(pids):
    """Discover only Python parents of observed engines that launched a workbench worker."""
    if not pids:
        return {}
    where = ' OR '.join('ProcessId='+str(int(pid)) for pid in pids)
    query = f"({where}) AND CommandLine LIKE '%execution_worker.py%'"
    shell = Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    command = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new();"
               f"Get-CimInstance Win32_Process -Filter \"{query}\" -ErrorAction Stop | "
               "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    output = subprocess.run([str(shell), '-NoProfile', '-NonInteractive', '-Command', command],
                            capture_output=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    records = json.loads(output.stdout.decode('utf-8-sig') or '[]')
    records = records if isinstance(records, list) else [records]
    roots = {}
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parse.restype = ctypes.POINTER(w.LPWSTR)
    release = ctypes.windll.kernel32.LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    for record in records:
        pid = record['ProcessId']
        if pid not in pids or not record.get('CommandLine'):
            continue
        count = ctypes.c_int()
        argv = parse(record['CommandLine'], ctypes.byref(count))
        if not argv:
            continue
        try:
            args = list(argv[:count.value])
            if '--root' in args:
                pos = args.index('--root')
                if pos > 1 and pos+1 < len(args) and Path(args[pos-1]).name.lower() == 'execution_worker.py':
                    roots[pid] = Path(args[pos+1])
        finally:
            release(argv)
    return roots


class HostActivity:
    def __init__(self, root):
        self.root = root
        self.previous = {}
        self.parents = {}

    def owners(self, names, engines, readings):
        parents = {engines[r['pid']] for r in readings if r['born'] is not None}
        result, lookup = {}, set()
        now = time.monotonic()
        for pid in parents:
            if names.get(pid) not in ('python.exe', 'pythonw.exe'):
                continue
            identity = process_info(pid)
            if not identity['alive'] or not identity['created']:
                continue
            birth = identity['created']
            if registered_worker(self.root, pid, birth):
                result[pid] = (birth, self.root)
                continue
            entry = self.parents.get((pid,birth))
            if entry and now < entry[1]:
                result[pid] = (birth,entry[0])
            else:
                result[pid] = (birth,None)
                lookup.add(pid)
        if lookup:
            try:
                found = worker_roots(lookup)
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
                found = {}
            for pid in lookup:
                birth = result[pid][0]
                path = found.get(pid)
                if path and not registered_worker(path, pid, birth):
                    path = None
                result[pid] = (birth,path)
                self.parents[(pid,birth)] = (path, now+(120 if path else 30))
        self.parents = {k:v for k,v in self.parents.items() if k[0] in result and k[1]==result[k[0]][0]}
        return result

    def sample(self):
        data = dict(available=None, reserve=None, processes=None)
        try:
            data['available'] = available_memory()
        except (OSError, ValueError, AttributeError):
            pass
        try:
            data['reserve'] = read_reserve(self.root)
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
            pass
        try:
            names, engines = process_list()
            readings = [r for pid in sorted(engines) if (r := engine_sample(pid)) is not None]
            owners = self.owners(names, engines, readings)
        except (OSError, AttributeError):
            self.previous.clear()
            return data
        try:
            total = cpu_budget.system_times()[1] if readings else None
        except (OSError, AttributeError):
            total = None
        previous = self.previous
        self.previous = {}
        ports = {}
        for row in readings:
            owner_birth, root = owners.get(engines[row['pid']], (None,None))
            if root and (not row['born'] or int(owner_birth) > row['born']):
                root = None
            row['owner'] = ('local' if root == self.root else 'other') if root else 'unknown'
            row['workspace'] = str(root) if root else ''
            if root and root not in ports:
                try:
                    port = json.loads((root/'config.json').read_text(encoding='utf-8-sig'))['port']
                    ports[root] = port if type(port) is int and 0 < port <= 65535 else None
                except (OSError, ValueError, KeyError, TypeError):
                    ports[root] = None
            row['port'] = ports.get(root)
            row['cpu'] = None
            key = (row['pid'], row['born'])
            if total is not None and row['ticks'] is not None and row['born'] is not None:
                self.previous[key] = (total,row['ticks'])
                if key in previous:
                    interval, used = total-previous[key][0], row['ticks']-previous[key][1]
                    if interval > 0 and 0 <= used <= interval:
                        row['cpu'] = 100*used/interval
        data['processes'] = readings
        return data


def activity_caption(data, state, *, include_memory=True):
    rows = data.get('processes')
    available, reserve = data.get('available'), data.get('reserve')
    if rows is None:
        counts = '进程数未知'
    else:
        counts = ' · '.join(f'{label} {sum(r["owner"] == owner for r in rows)}' for owner,label in
                            [('local','本端'),('other','其他工作台'),('unknown','来源未确认')])
    memory = '可用物理内存未知' if available is None else f'可用物理内存 {available:.2f} GiB'
    warning = ''
    if available is not None and reserve is not None and available < reserve:
        warning = f'{memory}，低于本端预留 {reserve:g} GiB。此时不能派发新的计算任务。'
        memory = ''
    if (state.get('phase') == 'online' and state.get('worker',{}).get('online')
          and (state.get('pending') or 0) > (state.get('paused_pending') or 0)):
        reason = (state.get('dispatch_wait') or {}).get('reason','')
        if 'EnergyPlus' in reason or '内存' in reason:
            warning = ' '.join(filter(None,(warning,'本端有任务等待派发，原因见队列状态。')))
    return ' · '.join(filter(None,('整机 EnergyPlus',counts,memory if include_memory else ''))), warning
