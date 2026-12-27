"""Small local, read-only assistant for one roof and its adjacent thermal zone."""
import argparse
import csv
import hashlib
import http.client
import json
import math
import re
import sys
from datetime import date, timedelta
from html import escape
from pathlib import Path
from unicodedata import normalize
from urllib.parse import urlencode

_SURFACE = re.compile(r'S_[A-Za-z0-9_-]+', re.I)
_MINUTES = re.compile(r'(\d+)分钟')
_SPAN = re.compile(r'(?<!\d)(\d{1,2})[月/-](\d{1,2})[日号]?'
                   r'(?:(?:起|开始)(?:连续)?[三3][天日]|(?:至|到|~|–|—|-)(?:(\d{1,2})[月/-])?(\d{1,2})[日号]?)(?!\d)')


def observation_text(question):
    # A sentence can specify both "每 5 分钟求解" and "只看逐时".
    text = re.sub(r'\s+', '', _SURFACE.sub('', normalize('NFKC', question)))
    def number(match):
        token = match[0].translate(str.maketrans('一二两三四五六七八九', '1223456789'))
        tens, ten, ones = token.partition('十')
        return (tens or '1') + (ones or '0') if ten else token
    text = re.sub(r'(?:[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])(?=分钟)', number, text)
    text = re.sub(r'(?<=\d)min(?:utes?)?', '分钟', text.replace('每分钟', '每1分钟'), flags=re.I)
    return re.sub(r'(?:每)?(?:\d+分钟|小时)(?:求解|计算)|(?:求解|计算)步长(?:为)?\d+分钟', '', text)


def requested_frequency(text, option=None):
    """Do not treat solver cadence as proof of a saved observation."""
    text = observation_text(text)
    if re.search(r'(?:不要|不看|不用|排除|不查)(?:逐|每|按小时|\d)', text):
        raise ValueError('请直接指定要查看的保存频率，例如“只看逐时”。')
    if re.search(r'半小时|(?:[两二三四五六七八九十]|[2-9]|\d\d)小时|\d+\.\d+分|每秒|逐[日天]保存|逐月|每月', text):
        raise ValueError('请指定逐步或逐时保存的记录。')
    cadence = set()
    if re.search('逐步|每步|每个求解步|按求解步长', text):
        cadence.add('Timestep')
    if re.search('逐时|逐小时|按小时|每[一1]?小时|小时平均|小时均值', text):
        cadence.add('Hourly')
    intervals = {int(v) for v in _MINUTES.findall(text)}
    if intervals:
        if len(intervals)!=1 or not 1 <= min(intervals) <= 60:
            raise ValueError('请指定唯一的保存间隔。')
        cadence.add('Hourly' if 60 in intervals else 'Timestep')
    if option:
        cadence.add(option)
    if len(cadence)>1 or not cadence <= {'auto','Hourly','Timestep'}:
        raise ValueError('请只选逐步或逐时。未指定时优先用已有共同频率。')
    return next(iter(cadence), 'auto')


def interpret(question, *, city=None, surface=None, focus=None, start=None, end=None, frequency=None):
    """Bounded template, never send free text or instructions to a service."""
    # Extract the identifier before compacting text, so S_3105 07-19 stays two tokens.
    raw = normalize('NFKC', question)
    objects = set(_SURFACE.findall(raw))
    text = re.sub(r'\s+', '', _SURFACE.sub('', raw))
    if not ('屋面' in text or '屋顶' in text) or not re.search('室温|房间|热区|室内', text):
        raise ValueError('本例只比较屋面与相邻房间空气温度，请明确研究对象。')
    if re.search(r'舒适度|开窗|逐秒|全年|冬季|春季|秋季|夏天以外|外墙|能耗|操作温度|湿度|多个房间|所有房间|全部屋面|全楼|特定房间|房间编号|R\d+-\d+', text):
        raise ValueError('超出单面屋面与相邻热区的研究范围，不自动改换问题。')
    if not city:
        if '长沙' not in text:
            raise ValueError('请用 --city 指定地点。')
        city = '长沙'
    if ('长沙' in text and city != '长沙') or re.search('北京|上海|广州|杭州|澳门|深圳',text.replace(city,'')):
        raise ValueError('地点不一致或不唯一，请按单一地点查询。')
    if surface:
        objects.add(surface)
    if len({o.casefold() for o in objects}) > 1:
        raise ValueError('请一次指定一面屋面。')
    if not objects and re.search('S_|编号|指定屋面', text):
        raise ValueError('请用 --surface 明确屋面编号。')
    requested = {k for k, pat in [('inside',r'内侧?表面?温|(?<!室)内温|内侧温度'),
                                   ('outside',r'外侧?表面?温|外温|外侧温度'),
                                   ('inward',r'导热|热流')] if re.search(pat,text)}
    if focus:
        requested.add(focus)
    if (re.search('对流|辐射|导热系数|导热率|内外表面|外内表面|室外气温|室外空气', text) or
            'inward' in requested and re.search('外侧|外表|外界侧|室外|朝外', text)):
        raise ValueError('只支持内外表面温度或内表面导热流密度。')
    if 'inward' not in requested and re.search('内侧?表面', text):
        requested.add('inside')
    if len(requested)>1:
        raise ValueError('请逐一指定屋面指标，以便分别核对频率与单位。')
    p = dict(city=city, frequency=requested_frequency(text,frequency), focus=next(iter(requested),'outside'))
    interval = _MINUTES.search(observation_text(text))
    if interval:
        p['minutes'] = str(int(interval[1]))
    if objects:
        p['surface'] = sorted(objects)[0]
    if re.search('夏季|夏天',text):
        p['season']='summer'
    span = _SPAN.search(text)
    if span:
        first = date(2025, int(span[1]), int(span[2]))
        last = (date(2025, int(span[3] or span[1]), int(span[4])) if span[4] else first + timedelta(days=2))
        dates = first.strftime('%m-%d'), last.strftime('%m-%d')
        if last.year != first.year or last < first or (start and start!=dates[0]) or (end and end!=dates[1]):
            raise ValueError('请提供唯一的起止日期，例如 07-19 至 07-21。')
        start,end=dates
        text = text[:span.start()] + text[span.end():]
    if re.search(r'\d+月|\d+[-/]\d+|(?:[一二两四五六七八九十]|(?<!\d)[0-24-9]|\d\d+)[天日]|:\d\d'
                 r'|[\d一二两三四五六七八九十][点时]|凌晨|清晨|上午|中午|下午|傍晚|晚上|夜间|白天', text):
        raise ValueError('本例需要完整模拟日，请用 MM-DD 至 MM-DD 或“夏季三天”。')
    if re.search('[三3][天日]',text):
        p['days']='3'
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
                  'alternative':(a.get('alternative') or {}).get('link'),
                  **a.get('links',{})}.items():
        if v and v.startswith('/') and not v.startswith('//'):
            links[key]=host+v
    data['local_links']=links
    data['interpretation']='单一屋面与相邻热区，按实际共同保存频率核对区间均值及同日峰值。未指定内外时先核对外表面。仅描述先后，不判定因果。'
    return data


def check_interval(question, params, data):
    answer = data.get('answer') or {}
    if data.get('status')=='ready' and params['frequency'] not in ('auto',answer.get('frequency')):
        raise ValueError('返回记录与指定保存频率不符。')
    match = _MINUTES.search(observation_text(question))
    requested = params.get('minutes') or (match[1] if match else None)
    minutes = answer.get('saved_minutes') or answer.get('target_minutes')
    if requested and data.get('status')=='ready' and not answer.get('saved_minutes'):
        raise ValueError('未能确认返回记录的实际保存间隔。')
    if requested and minutes and int(requested)!=minutes:
        raise ValueError(f'指定每 {requested} 分钟，当前核对间隔为 {minutes} 分钟。未替换频率或导出数据。')


def chart(a):
    rows=a['series']
    ds=a['days']
    cadence={'Timestep':'逐步','Hourly':'逐时'}[a['frequency']]
    fmt=lambda v: escape(str(v))
    parts=['<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="700" viewBox="0 0 1120 700" role="img">',
           f'<title>屋面与相邻热区 · {cadence}区间均值</title><rect width="1120" height="700" fill="#ffffff"/>',
           '<g font-family="Microsoft YaHei UI, sans-serif" fill="#173a38">']
    def label(x,y,t,size=15,bold=400,anchor='start'):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{bold}" font-size="{size}">{fmt(t)}</text>')
    label(42,46,f'屋面与相邻热区的{cadence}变化',26,700)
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
    parser.add_argument('--frequency',choices=('auto','Timestep','Hourly'),help='未指定时优先取两项都已保存的记录')
    parser.add_argument('--output',type=Path,help='仅有完整答案时写入新的本地文件夹')
    args=parser.parse_args()
    try:
        params=interpret(args.question, **{k:getattr(args,k) for k in ('city','surface','focus','start','end','frequency')})
        for k in ('batch','index','sha'):
            if getattr(args,k) is not None:
                params[k]=getattr(args,k)
        data=query(args.port,params)
        check_interval(args.question,params,data)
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
