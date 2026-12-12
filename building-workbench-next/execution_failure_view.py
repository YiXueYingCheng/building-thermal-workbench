"""Bounded, read-only explanations for failed attempts; no scientific acceptance."""
from pathlib import Path
from contextlib import closing
from functools import lru_cache
import sqlite3
import time
import hashlib,re,math
from foundation import owned
import output_storage


def explain_old_step_error(root, job):
    if job.get('error') != '求解步长不符。' or not job.get('step_minutes') or not job.get('attempt'):
        return job.get('error')
    return _old_step_error(root, job['attempt'], job['step_minutes'], int(time.monotonic()//120)) or job['error']


@lru_cache(maxsize=128)
def _old_step_error(root, attempt, minutes, interval):
    from execution_results import timestep_mismatch
    try:
        folder = output_storage.attempt_folder(root, attempt)
        sql = owned(folder/'run/eplusout.sql',folder)
        with closing(sqlite3.connect(sql.as_uri()+'?mode=ro',uri=True,timeout=.1)) as db:
            rows = db.execute('SELECT NumTimestepsPerHour FROM Simulations LIMIT 2').fetchall()
        if len(rows)!=1 or rows[0][0]==60/minutes:
            return None
        log = ''
        try:
            with owned(folder/'run/eplusout.err',folder).open('rb') as stream:
                log = stream.read(8192).decode('utf8',errors='replace')
        except OSError:
            pass
        return timestep_mismatch(minutes,rows[0][0],log)
    except (OSError,ValueError,sqlite3.Error):
        return None


def describe(job,root,*,during_run=False):
    status=job.get('status')
    if status!='failed' and not (during_run and status=='running'):return None
    if not re.fullmatch(r'attempt_[a-f0-9]{32}',str(job.get('attempt',''))):return None
    try:
        path=output_storage.attempt_folder(root,job['attempt'])/'run/eplusout.err'
        if not path.is_file():return None
        with path.open('rb') as f:raw=f.read(2*1024*1024+1)
    except (OSError,ValueError):
        # Keep the queue's original error visible even when its result disk is
        # unavailable. Missing evidence never becomes a diagnosis or acceptance.
        return None
    truncated=len(raw)>2*1024*1024
    text=raw[:2*1024*1024].decode('utf-8',errors='replace')
    severe=[s.strip() for s in re.findall(r'^\s*\*\*\s+Severe\s+\*\*\s*(.*)$',text,re.M)]
    fatal=[s.strip() for s in re.findall(r'^\s*\*\*\s+Fatal\s+\*\*\s*(.*)$',text,re.M)]
    warmup=[re.fullmatch(r'CheckWarmupConvergence: Loads Initialization, Zone="([^"]+)" did not converge after (\d+) warmup days\.',s) for s in severe]
    known=not truncated and bool(severe) and not fatal and all(warmup)
    zones=[dict(zone=m[1],warmup_days=int(m[2])) for m in warmup if m]
    if during_run and not zones:return None
    end_text=''
    try:
        with path.with_suffix('.end').open('rb') as end_file:
            end_text=end_file.read(4096).decode('utf-8',errors='replace')
    except OSError:
        pass
    if fatal or 'Terminated' in end_text:
        engine_finish='引擎中止'
    elif 'EnergyPlus Completed Successfully' in end_text:
        engine_finish='引擎已完成模拟'
    else:
        engine_finish='结束状态待核实'
    comparisons=[]
    labels={'Max Temp':'最高温度','Min Temp':'最低温度','Max Heat Load':'供暖负荷','Max Cool Load':'制冷负荷'}
    if zones:
        for block in re.split(r'^\s*\*\*\s+(?:Severe|Warning|Fatal)\s+\*\*\s*',text,flags=re.M)[1:]:
            header=re.match(r'CheckWarmupConvergence: Loads Initialization, Zone="([^"]+)" did not converge after (\d+) warmup days\.',block)
            if not header:continue
            env=re.search(r'Environment\((RunPeriod|SizingPeriod)\)="([^"]+)"',block)
            for measure,value,kind,tolerance,decision in re.findall(r'\.\.(Max Temp|Min Temp|Max Heat Load|Max Cool Load) Comparison = ([-+\d.eE]+) vs (Temperature|Loads) Convergence Tolerance=([-+\d.eE]+) - (Pass|Fail) Convergence',block):
                try:value,tolerance=float(value),float(tolerance)
                except ValueError:continue
                if not (math.isfinite(value) and math.isfinite(tolerance)):continue
                if (kind=='Temperature')!=measure.endswith('Temp'):continue
                comparisons.append(dict(zone=header[1],days=int(header[2]),environment_kind=env[1] if env else '',
                    environment=env[2] if env else '',measure=measure,label=labels[measure],
                    value=value,tolerance=tolerance,passed=decision=='Pass',unit='°C' if kind=='Temperature' else '比值'))
    checks=[row for row in comparisons if not row['passed']]
    temperature_rooms={c['zone'] for c in checks if c['unit']=='°C'}
    heating_rooms={c['zone'] for c in checks if c['measure']=='Max Heat Load'}
    cooling_rooms={c['zone'] for c in checks if c['measure']=='Max Cool Load'}
    summary='、'.join(f'{label} {len(rooms)} 间' for label,rooms in [('温度',temperature_rooms),('供暖负荷',heating_rooms),('制冷负荷',cooling_rooms)] if rooms)
    from warmup_trends import registered_replay, screen
    trend=screen(path.parent.parent,checks) if zones else None
    log_hash=None if truncated else hashlib.sha256(raw).hexdigest()
    if trend and known:
        replay=registered_replay(root,job['attempt'],path.parent.parent,checks,log_hash)
        if replay:
            trend['diagnostic_replay']=replay
    return dict(kind='warmup_convergence' if known else 'engine_error',
        title=f'预热未收敛：{len({z["zone"] for z in zones})} 间房' if known else '引擎报告错误，需要核查',
        explanation=engine_finish+'。'+('预热重复计算时段首日。达到预热上限时仍有房间超出收敛限值，工作台将此算例标为未通过。' if known else '请结合原始日志核查具体原因。'),
        next_step='先核对原因，再决定是否修正输入或进行隔离验证。此项不纳入汇总；已通过的其他项保留。',
        severe_records=len(severe),fatal_records=len(fatal),zones=zones[:100],
        failed_checks=checks[:400],failed_checks_summary=summary,engine_checks=comparisons[:400],
        log_excerpt=(severe+fatal)[:40],truncated=truncated,
        log_path=str(path),log_sha256=log_hash,
        warmup_trend=trend,log_only=not bool(trend and trend['rows']),acceptance_changed=False)
