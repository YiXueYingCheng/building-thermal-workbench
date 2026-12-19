"""Small local, read-only assistant for one roof and its adjacent thermal zone."""
import argparse
import csv
import hashlib
import http.client
import json
import math
import re
import sys
from html import escape
from pathlib import Path
from urllib.parse import urlencode


def interpret(question, *, city=None, surface=None, focus=None, start=None, end=None):
    """Bounded template, never send free text or instructions to a service."""
    text = re.sub(r'\s+', '', question)
    if not ('屋面' in text or '屋顶' in text) or not re.search('室温|房间|热区|室内', text):
        raise ValueError('本例只比较屋面与相邻房间空气温度，请明确研究对象。')
    if re.search(r'舒适度|开窗|逐时|小时平均|逐秒|全年|冬季|春季|秋季|夏天以外|外墙|能耗|操作温度|湿度|多个房间|所有房间|全部屋面|全楼|特定房间|房间编号|R\d+-\d+', text):
        raise ValueError('超出单面屋面与其相邻热区的逐步研究范围，不自动改换问题。')
    if not city:
        if '长沙' not in text:
            raise ValueError('请用 --city 指定地点。')
        city = '长沙'
    if ('长沙' in text and city != '长沙') or re.search('北京|上海|广州|杭州|澳门|深圳',text.replace(city,'')):
        raise ValueError('地点不一致或不唯一，请按单一地点查询。')
    objects = set(re.findall(r'S_[A-Za-z0-9_-]+', text, re.I))
    if surface:
        objects.add(surface)
    if len({o.casefold() for o in objects}) > 1:
        raise ValueError('请一次指定一面屋面。')
    if not objects and re.search('S_|编号|指定屋面', text):
        raise ValueError('请用 --surface 明确屋面编号。')
    requested = {k for k, pat in [('inside',r'内表面温度|内温|内侧温度'),
                                   ('outside',r'外表面温度|外温|外侧温度'),
                                   ('inward',r'导热|热流')] if re.search(pat,text)}
    if focus:
        requested.add(focus)
    if len(requested)>1:
        raise ValueError('请逐一指定屋面指标，以便分别核对频率与单位。')
    p = dict(city=city, frequency='Timestep', focus=next(iter(requested),'outside'))
    if objects:
        p['surface'] = sorted(objects)[0]
    if re.search('夏季|夏天',text):
        p['season']='summer'
    if re.search('三天|3天|三日|3日',text):
        p['days']='3'
    dates = re.findall(r'(?<!\d)\d\d-\d\d(?!\d)',text)
    if dates:
        if len(dates)!=2 or (start and start!=dates[0]) or (end and end!=dates[1]):
            raise ValueError('请提供唯一的起止日期，例如 07-19 至 07-21。')
        start,end=dates
    if re.search(r'\d+月|(?:[一二四五六七八九十]|(?<!\d)[0-24-9]|\d\d+)天|:\d\d',text):
        raise ValueError('本例需要完整模拟日，请用 MM-DD 至 MM-DD 或“夏季三天”。')
    if start or end:
        if not (start and end):
            raise ValueError('请同时指定起日和止日。')
        p.update(start=start,end=end)
    elif 'days' not in p:
        raise ValueError('请指定三天或明确的月日范围。')
    return p


def query(port, params):
    if not 1 <= port <= 65535:
        raise ValueError('请检查工作台端口。')
    host='http://127.0.0.1:%d' % port
    path='/api/research-flow?'+urlencode(params)
    con=http.client.HTTPConnection('127.0.0.1',port,timeout=60)
    try:
        con.request('GET', path, headers={'Accept':'application/json'})
        resp=con.getresponse()
        if resp.status!=200:
            raise ValueError('工作台未能核对本题（HTTP %d），请核对来源、时间范围及指纹。'%resp.status)
        data=json.loads(resp.read(16000000))
    finally:
        con.close()
    if data.get('schema')!=1 or data.get('readonly') is not True:
        raise ValueError('工作台响应版本不符。')
    a=data.get('answer') or {}
    links=dict(api=host+path, task=host+'/research-flow.html?'+urlencode(params))
    for key,v in {'chart' if data['status']=='ready' else 'details':data.get('link'),
                  **a.get('links',{})}.items():
        if v and v.startswith('/') and not v.startswith('//'):
            links[key]=host+v
    data['local_links']=links
    data['interpretation']='单一屋面与相邻热区，按求解步长核对区间均值及同日峰值。未指定内外时先核对外表面。仅描述先后，不判定因果。'
    return data


def chart(a):
    rows=a['series']
    ds=a['days']
    fmt=lambda v: escape(str(v))
    parts=['<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="700" viewBox="0 0 1120 700" role="img">',
           '<title>屋面与相邻热区 · 逐步区间均值</title><rect width="1120" height="700" fill="#ffffff"/>',
           '<g font-family="Microsoft YaHei UI, sans-serif" fill="#173a38">']
    def label(x,y,t,size=15,bold=400,anchor='start'):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{bold}" font-size="{size}">{fmt(t)}</text>')
    label(42,46,'屋面与相邻热区的逐步变化',26,700)
    label(42,79,f"{a['source']['city']}　{a['start']} 至 {a['end']}　每 {a['saved_minutes']} 分钟区间均值　·　圆点为日峰值")
    def x(i):return 104+(i+.5)*965/len(rows)
    for top,d,color in zip((145,397),a['required'],('#246d59','#9a521e')):
        key=d['key']
        values=[r[key] for r in rows]
        lo,hi=math.floor(min(values)),math.ceil(max(values))
        if hi==lo:
            hi+=1
        def y(v):return top+169-(v-lo)*169/(hi-lo)
        label(42,top-17,f"{d['label']} / {d['unit']}　 {d['object']}",17,600)
        for j in range(5):
            v=lo+(hi-lo)*j/4
            label(86,y(v)+5,f'{v:.2f}',13,anchor='end')
            parts.append(f'<path d="M104 {y(v)}h965" stroke="#d6e0da"/>')
        step=max(1,math.ceil(len(ds)/9))
        for i,day in enumerate(ds):
            if i%step==0:
                label(104+i*965/len(ds),top+193,day['date'],14)
        label(1069,top+193,'24:00',14,anchor='end')
        line=' '.join(f'{x(i):.2f},{y(v):.2f}' for i,v in enumerate(values))
        parts.append(f'<polyline points="{line}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>')
        for day in ds:
            peak=day['air_peak' if key=='air' else 'surface_peak']
            parts.append(f'<circle cx="{x(peak["point"])}" cy="{y(peak["value"])}" fill="{color}" stroke="white" stroke-width="1.5" r="5"/>')
    warn='　含日界峰值，请核对相邻日期。' if any(d['surface_peak']['boundary'] or d['air_peak']['boundary'] for d in ds) else ''
    label(42,636,'分图纵轴范围不同。峰值先后不证明因果或构件传热延迟。'+warn,15)
    label(42,669,f"{a['source']['batch']} / {a['source']['index']}　SQL SHA-256  {a['source']['sql_sha256']}",12)
    return ''.join(parts)+'</g></svg>'


def export(data, path):
    if data['status']!='ready':
        return []
    a=data['answer']
    if not a['series'] or len(a['series'])!=a['expected'] or not a['days']:
        raise ValueError('没有完整的配对序列。')
    path.mkdir(exist_ok=False)
    def table(name, headers, rows):
        with (path/name).open('x', encoding='utf-8-sig',newline='') as f:
            w=csv.writer(f)
            w.writerow(headers)
            w.writerows(rows)
    cols=['date','start','end',a['focus'],'air','time_index']
    names=[d['key']+' ('+d['unit']+')' for d in a['required']]
    table('intervals.csv',cols[:3]+names+cols[5:],([r[k] for k in cols] for r in a['series']))
    table('peaks.csv',['date','surface_start','surface_end',names[0],'surface_ties','air_start','air_end',names[1],'air_ties','air_minus_surface_min','note'],
          ([d['date']]+[d[k][f] for k in ('surface_peak','air_peak') for f in ('start','end','value','ties')]+
           [d['delta_minutes'],d['note']] for d in a['days']))
    (path/'curves.svg').write_text(chart(a),encoding='utf8')
    (path/'evidence.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    names=['intervals.csv','peaks.csv','curves.svg','evidence.json']
    (path/'SHA256.txt').write_text(''.join(hashlib.sha256((path/name).read_bytes()).hexdigest()+'  '+name+'\n' for name in names),encoding='ascii')
    return names+['SHA256.txt']


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('question')
    parser.add_argument('--port',type=int,required=True)
    for key in ('city','surface','start','end','batch','index','sha'):
        parser.add_argument('--'+key)
    parser.add_argument('--focus',choices=('inside','outside','inward'))
    parser.add_argument('--output',type=Path,help='仅有完整答案时写入新的本地文件夹')
    args=parser.parse_args()
    try:
        params=interpret(args.question, **{k:getattr(args,k) for k in ('city','surface','focus','start','end')})
        for k in ('batch','index','sha'):
            if getattr(args,k) is not None:
                params[k]=getattr(args,k)
        data=query(args.port,params)
        if args.output:
            data['saved']=export(data,args.output)
        a=data.get('answer',{})
        a.pop('series',None)
        print(json.dumps(data,ensure_ascii=False,indent=2))
    except (OSError,ValueError,KeyError,TypeError,http.client.HTTPException) as exc:
        print(json.dumps({'status':'unavailable','reason':str(exc)},ensure_ascii=False))
        return 2
    return 0


if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf8')
    raise SystemExit(main())
