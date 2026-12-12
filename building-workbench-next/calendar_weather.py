"""Weather-function tracing for the EnergyPlus 26.2 calendar sensitivity review.

Iteration follows EnergyPlus Psychrometrics.cc and General.cc, as in the verified
weather-function replay. Only its matching library is supported.
"""
import csv
import datetime as dt
import re
import struct
import sys
from functools import lru_cache
from pathlib import Path

from daily_reference import require
from weather_function_review import weather_values


def quantize(value,bits=20):
    word=struct.unpack('Q',struct.pack('d',float(value)))[0]
    shift=52-bits
    return struct.unpack('d',struct.pack('Q',(word>>shift)<<shift))[0]


def blocks(text):
    lines=text.splitlines();result=[]
    for i,line in enumerate(lines):
        if '** Warning **' not in line:continue
        block=[line.split('** Warning **',1)[1].strip()]
        for nxt in lines[i+1:]:
            if '**   ~~~   **' not in nxt:break
            block.append(nxt.split('**   ~~~   **',1)[1].strip())
        result.append(block)
    return result


def wet_iteration(dry,humidity,pressure,psat,keep=False):
    # Exactly the public cached wet-bulb input quantization and secant update.
    dry,humidity,pressure=[quantize(x) for x in (dry,humidity,pressure)]
    humidity=max(humidity,1e-5) if humidity<0 else humidity
    x=dry;oldx=oldy=None;trace=[];converged=False;boil=boiling(pressure,psat)
    for iteration in range(1,101):
        if x>=boil-.09:x=boil-.1
        sat=psat(x);wstar=.62198*sat/(pressure-sat)
        if x>=0:neww=((2501-2.326*x)*wstar-1.006*(dry-x))/(2501+1.86*dry-4.186*x)
        else:neww=((2830-.24*x)*wstar-1.006*(dry-x))/(2830+1.86*dry-2.1*x)
        error=humidity-neww
        trace.append(dict(iteration=iteration,wet_guess_C=x,psat_input_C=quantize(x,24),error_kg_kg=error,branch='liquid' if x>=0 else 'ice'))
        if iteration!=1 and (abs(x-oldx)<.0001 or error==0):converged=True;break
        if iteration==1:result=x*1.1 if abs(x)>1e-9 else .1
        else:
            dy=error-oldy
            if abs(dy)<1e-9:dy=1e-9
            result=(error*oldx-oldy*x)/dy
        oldx,oldy=x,error;x=result
    extreme=[v['psat_input_C'] for v in trace if v['psat_input_C']<=-100 or v['psat_input_C']>=200]
    output=dict(wet_C=min(x,dry),converged=converged,iterations=iteration,extreme_guesses_C=extreme,
        quantized_inputs=dict(dry_C=dry,humidity_ratio=humidity,pressure_Pa=pressure),
        zero_crossings=sum(trace[i]['branch']!=trace[i-1]['branch'] for i in range(1,len(trace))),final_residual_kg_kg=trace[-1]['error_kg_kg'])
    if keep:output['trace']=trace
    return output


@lru_cache(maxsize=8192)
def boiling(pressure,psat):
    # Default useInterpolationPsychTsatFnPb=false, same secant solver.
    x=100.;oldx=oldy=None
    for i in range(1,51):
        error=pressure-psat(x)
        if i!=1 and (abs(x-oldx)<.0001 or error==0):return x
        if i==1:result=x*1.1
        else:
            dy=error-oldy
            if abs(dy)<1e-9:dy=1e-9
            result=(error*oldx-oldy*x)/dy
        oldx,oldy=x,error;x=result
    raise ValueError('Diagnostic boiling iteration failed')


def branch_roots(dry,w,p,psat):
    def residual(x,ice):
        star=.62198*psat(x)/(p-psat(x))
        num=((2830-.24*x)*star-1.006*(dry-x)) if ice else ((2501-2.326*x)*star-1.006*(dry-x))
        den=(2830+1.86*dry-2.1*x) if ice else (2501+1.86*dry-4.186*x)
        return num/den-w
    roots=[]
    for ice,lo,hi in [(True,-99.,min(dry,-1e-9)),(False,0.,dry)]:
        if lo>hi:continue
        if residual(lo,ice)*residual(hi,ice)>0:continue
        for _ in range(55):
            mid=(lo+hi)/2
            if residual(mid,ice)>0:hi=mid
            else:lo=mid
        roots.append(dict(branch='ice' if ice else 'liquid',wet_C=(lo+hi)/2,residual_kg_kg=residual((lo+hi)/2,ice)))
    return roots


SAT = 'Temperature out of range [-100. to 200.] (PsyPsatFnTemp)'
WET = 'WetBulb not converged after 101 iterations(PsyTwbFnTdbWPb)'
WET_SUMMARY = 'WetBulb not converged after max iterations(PsyTwbFnTdbWPb)'


def scan_events(engine, weather, step, log):
    """Recover all warning dates; compare first event, counts and extremes to the run."""
    from foundation import sha
    require(sha(engine/'energyplusapi.dll') == 'd018859a87c38276ff1cfef49487b32cfa1db0a4aa2d6ec3e7949d1bcd448d83',
            '这个引擎版本的湿球事件回放尚未核验。')
    sys.path.insert(0, str(engine))
    from pyenergyplus.api import EnergyPlusAPI
    with Path(weather).open(encoding='utf-8-sig') as stream:
        rows = list(csv.reader(stream))[8:]
    require(len(rows) == 8760 and 60 % step == 0, '气象年或步长不支持逐步回放。')
    values = weather_values(rows)
    api = EnergyPlusAPI()
    state = api.state_manager.new_state()
    events = []
    try:
        psy = api.functional.psychrometrics(state)
        api.functional.callback_error(state, lambda level, msg: None)
        psat = lambda temperature: psy.saturation_pressure(state, temperature)
        for hour, current in enumerate(values):
            for minute in range(step, 61, step):
                f = minute/60
                dry, rh, pressure = [a*(1-f)+b*f for a,b in zip(values[hour-1],current)]
                w = psy.humidity_ratio_c(state, dry, rh/100, pressure)
                trace = wet_iteration(dry, w, pressure, psat)
                if trace['converged'] and not trace['extreme_guesses_C']:
                    continue
                native = psy.wet_bulb(state, dry, w, pressure)
                roots = branch_roots(quantize(dry), quantize(w), quantize(pressure), psat)
                require(abs(native-trace['wet_C']) < 1e-7 and len(roots)==1
                        and abs(roots[0]['residual_kg_kg']) < 1e-10, '湿球事件与引擎或独立求根未能对齐。')
                if trace['converged']:
                    require(abs(native-roots[0]['wet_C']) < 1e-7, '湿球收敛值与独立求根不符。')
                end = dt.datetime(2001,1,1)+dt.timedelta(minutes=hour*60+minute)
                events.append(dict(date=(end-dt.timedelta(minutes=step)).strftime('%m-%d'),
                                   end=end.strftime('%m/%d %H:%M'),converged=trace['converged'],
                                   trials=trace['extreme_guesses_C'],native_C=native,bounded_C=roots[0]['wet_C']))
    finally:
        api.state_manager.delete_state(state)
        boiling.cache_clear()
    lines = blocks(log)
    for first, recurring, records in [(SAT,SAT,[e for e in events if e['trials']]),
                                     (WET,WET_SUMMARY,[e for e in events if not e['converged']])]:
        logs = [' '.join(b) for b in lines if b[0] in (first,recurring)]
        if not logs and not records:
            continue
        require(len(logs)==2 and records, '湿球回放与原日志的事件类型不一致。')
        count = sum(len(e['trials']) for e in records) if first==SAT else len(records)
        require(f'This error occurred {count} total times;' in logs[1]
                and all(re.search(rf'during {phase} 0 times[.;]',logs[1]) for phase in ('Warmup','Sizing')),
                '湿球警告的次数或发生阶段与原日志不一致。')
        match = re.search(r'Simulation time=(\d+)/(\d+) \d+:\d+ - (\d+):(\d+)', logs[0])
        require(match is not None, '缺少湿球警告的原始时刻。')
        month,day,hour,minute=map(int,match.groups())
        end=dt.datetime(2001,month,day)+dt.timedelta(hours=hour,minutes=minute)
        require(end.strftime('%m/%d %H:%M')==records[0]['end'], '首个湿球警告的时刻不匹配。')
        if first==SAT:
            trials=[v for e in records for v in e['trials']]
            require('Routine=PsyTwbFnTdbWPb' in logs[0]
                    and f"Max={max(trials):.6f} C  Min={min(trials):.6f} C" in logs[1], '越界温度范围或函数不符。')
        else:
            match=re.search(r'Resultant Temperature=\s*([-\d.]+)',logs[0])
            require(match and abs(float(match[1])-records[0]['native_C'])<=.000051, '湿球未收敛时的原值不符。')
    return events
