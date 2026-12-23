"""用限定的中文问句读取本机已有结果。仅依赖 Python 3.10+ 标准库。"""
import argparse
import datetime as dt
import http.client
import json
import math
import re
import sys
import unicodedata
from urllib.parse import urlencode

BATCH = r'batch_[a-f0-9]{32}'
PAIR = r'comparison_[a-f0-9]{32}'
SIDES = ('left', 'right')
GET = re.compile(rf'/api/(?:health|bootstrap|result-index|execution/{BATCH}/summary|'
                 rf'comparisons/{PAIR}/sources|result-timeline/(?:inventory|series))')
# 这些 POST 仅读已有数据。参数在程序内构造，问句不作为请求正文。
POST = {'/api/material-response', '/api/material-response/spectral', '/api/comparison-results'}
FIELDS = {
    '外表面温度': ('Surface Outside Face Temperature', 'C'),
    '内表面温度': ('Surface Inside Face Temperature', 'C'),
    '入室热流': ('Surface Inside Face Conduction Heat Transfer Rate per Area', 'W/m2'),
}
FREQ = {'Zone Timestep': '逐步', 'Hourly': '逐时', 'Daily': '逐日',
        'Monthly': '逐月', 'Run Period': '整个计算时段'}
STATUS = {'passed': '已通过', 'failed': '失败', 'missing': '缺结果或不在范围内',
          'review': '待复核', 'pending': '排队中', 'reused': '已复用',
          'running': '计算中', 'interrupted': '已中断', 'cancelled': '已取消'}


class Stop(Exception):
    def __init__(self, message, status='unavailable', **details):
        super().__init__(message)
        self.answer = dict(status=status, message=message, **details)


def check(ok, message='读取期间来源或数据结构发生变化。请重新核对批次、地点和原始结果。'):
    if not ok:
        raise Stop(message)


class Local:
    """Only loopback, no proxy, redirect, remote model or arbitrary requester."""
    def __init__(self, port):
        check(1 <= port <= 65535, '请指定本机端口。')
        self.port = port
        self.base = f'http://127.0.0.1:{port}'
        self._token = None

    def read(self, path, query=None, body=None):
        check((body is None and GET.fullmatch(path)) or
              (body is not None and path in POST and not query), '入口超出只读范围。')
        headers = {}
        payload = None
        if body is not None:
            if not self._token:
                self._token = self.read('/api/bootstrap')['token']
                check(isinstance(self._token, str) and re.fullmatch(r'[A-Za-z0-9_-]{32,128}', self._token))
            headers = {'X-Workbench-Token': self._token, 'Content-Type': 'application/json', 'Origin': self.base}
            payload = json.dumps(body, allow_nan=False).encode()
        if query:
            path += '?' + urlencode(query)
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=90)
        try:
            conn.request('POST' if body is not None else 'GET', path, payload, headers)
            res = conn.getresponse()
            if res.status != 200:
                reason = {403: '会话已变化，请核对端口后重问。',
                          404: '指定结果、必要文件或入口不存在。',
                          409: '来源发生变化或正在占用，请核对原记录后重问。',
                          400: '结果、原始 SQL 或所选范围未通过核对，请在原批次查看原因。'}
                raise Stop(f'HTTP {res.status} · '+reason.get(res.status, '服务未返回可核验的结果。'), 'error')
            obj = json.load(res)
            check(isinstance(obj, dict))
            return obj
        finally:
            conn.close()

    def link(self, **params):
        return self.base + '/?' + urlencode(params, safe=',')


def norm(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s)).casefold()


def matches(item, key):
    return not key or (item == key or (re.fullmatch(r'[a-f0-9]{8,32}', key) and item.endswith(key)))


def choose(rows, description, display, missing, **context):
    if not rows:
        raise Stop(missing, **context)
    if len(rows) != 1:
        raise Stop(f'{description}有 {len(rows)} 个候选。请补充条件后重问，未自动选择。',
                   'ambiguous', choices=[display(r) for r in rows], **context)
    return rows[0]


def period(p):
    return '%02d-%02d 至 %02d-%02d' % tuple(p)


def clock(m):
    return f'{m//60:02d}:{m%60:02d}'


def case_label(b):
    v = b['record']
    return (f"{b['name']} v{v['revision']} · {period(v['period'])} · {b['step_label']} · "
            f"{b['status']} · {b['created']} · --batch {b['id']}")


def pair_label(c):
    a, b = (c['sides'][k] for k in SIDES)
    return (f"{c['name']} · {a['name']} v{a['revision']} → {b['name']} v{b['revision']}"
            f" · --comparison {c['id']}")


def calendar(text):
    days = re.findall(r'(?<!\d)(\d{1,2})(?:月|-)(\d{1,2})(?!\d)日?', text)
    check(len(days) == 1, '请指定一天，例如 7月20日 或 07-20。')
    month, day = map(int, days[0])
    try:
        date = dt.date(2025, month, day).strftime('%m-%d')
    except ValueError:
        raise Stop('请使用有效的模拟月日。') from None
    times = re.findall(r'(?<!\d)(\d{1,2}):(\d{2})(?!\d)', text)
    check(len(times) <= 1 and len(times) == text.count(':'), '仅支持一个当地时刻，例如 19:05。')
    minute = None
    if times:
        h, m = map(int, times[0])
        check(h < 24 and m < 60, '请输入 00:00 至 23:59 的时刻。')
        minute = h*60 + m
    return date, minute


def parse(question):
    q = unicodedata.normalize('NFKC', question).strip().rstrip('？?。')
    check(0 < len(q) <= 300, '请输入 1 至 300 字的查询。')
    q = q.replace('“', '「').replace('”', '」')
    names = re.findall('「([^「」]+)」', q)
    q = re.sub('「[^「」]+」', '', q)
    check(not re.search(r'[「」]|删除|提交|准备|补算|重算|复算|采用|重试|恢复|派发|修改|生成|下载|上传|保存|执行|导出|https?://', q),
          '仅支持读取本地已有结果。不会执行操作或打开网址。')
    check(all(norm(n) for n in names), '名称不能为空。')
    q = re.sub(r'^(请|帮我|请帮我)\s*(?=查|看|比较|对比)', '', q)
    q = re.sub(r'(是多少|为多少|是多少呢)$', '', q)
    if q in ('有哪些批次', '有哪些对照') and not names:
        return q, names, {}
    if q.startswith(('比较', '对比')):
        check(len(names) <= 2 and re.fullmatch(r'(?:比较|对比)[\s与和跟、的]*(?:供暖|制冷|合计|冷热需求|显热需求|节省|差值)?(?:差多少)?', q),
              '请用 比较「参考方案」和「研究方案」，或 比较「已保存对照名」。仅比较完整时段的整栋显热需求。')
        return 'compare', names, {}
    check(len(names) <= 1 and q.startswith(('查', '看')), '请用 查「方案名」S_2052 7月20日 19:05 入室热流。')
    date, minute = calendar(q)
    steps = re.findall(r'每\s*(\d+)\s*分钟', q)
    check(len(steps) <= 1, '请一次指定一种保存频率。')
    q = re.sub(r'每\s*\d+\s*分钟', '', q)
    walls = re.findall(r'(?i)S_\d+', q)
    check(len(walls) == 1, '一次请指定一个表面编号，例如 S_2052。')
    layers = re.findall(r'第\s*(\d+)\s*层', q)
    check(len(layers) <= 1, '请一次选择一层。')
    q = re.sub(r'(?:查询?|看)|S_\d+|\d{1,2}(?:月|-)\d{1,2}日?|\d{1,2}:\d{2}|第\s*\d+\s*层', '', q, flags=re.I)
    check('节点' not in q or not re.search(r'\d[\s的在,]+\d', q), '一次请指定一个节点编号，或用“节点温度”查同频节点。')
    q = re.sub(r'[\s的在,]', '', q)
    q = q.replace('内表面导热', '入室热流').replace('热流密度', '热流')
    surface = '屋面' if q.startswith('屋面') else '外墙' if q.startswith(('外墙', '墙')) else None
    q = re.sub(r'^(?:屋面|墙面|外墙|墙)', '', q)
    q = q.replace('室外侧温度', '外表面温度').replace('室内侧温度', '内表面温度')
    number = None
    node = re.fullmatch(r'(?:原始)?(?:节点([1-9]\d*)?|第([1-9]\d*)个?节点)温度', q)
    if node:
        check(not layers, '请分别查询原始节点温度或某层两侧温度。')
        if node.group(1) or node.group(2):
            number = int(node.group(1) or node.group(2))
        field = '节点温度'
    elif q in ('两侧温度', '层两侧温度', '材料层温度') or (layers and q == '温度'):
        field = '两侧温度'
    elif q in ('温度', '表面温度'):
        raise Stop('请指定表面、原始节点或材料层。', 'ambiguous',
                   choices=['外表面温度', '内表面温度', '节点温度', '第2层两侧温度'])
    elif q in ('热流', '入室热流'):
        field = '入室热流'
    else:
        field = q
    check(node or field == '两侧温度' or (not layers and field in FIELDS),
          '请选择外表面温度、内表面温度、入室热流、节点温度、节点 N 温度或第 N 层两侧温度。')
    return 'case', names, dict(wall=walls[0].upper(), layer=int(layers[0]) if layers else None,
                               requested_minutes=int(steps[0]) if steps else None, kind=surface,
                               field=field, date=date, minute=minute, node=number)


def valid_sha(s):
    return isinstance(s, str) and bool(re.fullmatch('[a-f0-9]{64}', s))


def check_read(data, inv):
    check(all(data[k] == inv[k] for k in ('batch', 'index', 'summary_sha256', 'sql_sha256',
                                         'period', 'step_minutes', 'city')))


def layer_gap(point):
    name = f"第{point['layer']}层" if point['layer'] is not None else '材料层'
    return f"{point['wall']} 未登记{name}的两侧映射。"


def node_data(api, inv, case, point, source, variable, *, missing_layer=''):
    """Read actual CondFD points of a single surface, never infer layer boundaries."""
    wall = point['wall']
    candidates = []
    for field in inv['dictionary']:
        if field['KeyValue'].upper() != wall:
            continue
        match = re.fullmatch(r'CondFD Surface Temperature Node ([1-9]\d*)', field['Name'], re.I)
        if match:
            candidates.append((int(match[1]), field))
    if not candidates:
        raise Stop(missing_layer+f'本批字典未登记 {wall} 的原始节点温度。请核对表面编号与输出项。',
                   source=source)

    minutes = {'Zone Timestep': inv['step_minutes'], 'Hourly': 60}
    if point['minute'] is None:
        minutes['Daily'] = 1440
    fields, choices = [], []
    for number, field in sorted(candidates, key=lambda pair: pair[0]):
        code = field['ReportDataDictionaryIndex']
        freq = field['ReportingFrequency']
        check(type(code) is int and 0 < code <= 999999999 and field.get('SourceDictionaryIndex', code) == code,
              '原节点字典编号无效或属于派生变量。')
        if (field['Units'] != 'C' or field['Type'] != 'Avg' or field.get('IsMeter') != 0
                or field.get('ScheduleName')):
            continue
        if freq in minutes:
            choices.append(f"节点 {number} · {FREQ[freq]} · 每 {minutes[freq]} 分钟 · --variable {code}")
            if (point.get('node') in (None, number) and variable in (None, code)
                    and point['requested_minutes'] in (None, minutes[freq])):
                fields.append((number, field))
    if not fields:
        frequencies = '、'.join(sorted({FREQ.get(f['ReportingFrequency'], f['ReportingFrequency']) for _, f in candidates}))
        raise Stop(missing_layer+f'{wall} 的节点记录有{frequencies}。没有匹配该编号、频率和时刻的可核验温度。'
                   '不插值或用汇总还原。', source=source, choices=choices)

    numbers = [n for n, _ in fields]
    codes = [f['ReportDataDictionaryIndex'] for _, f in fields]
    freqs = {f['ReportingFrequency'] for _, f in fields}
    check(len(set(codes)) == len(codes), '原节点字典编号重复。')
    if len(freqs) != 1 or len(set(numbers)) != len(fields) or len(fields) > 4:
        raise Stop(missing_layer+'一次可联动 1 至 4 个同频节点。请查“节点温度”并指定保存频率或用 --variable 选择一条原记录。',
                   'ambiguous', source=source, choices=choices)
    freq = next(iter(freqs))
    step, day = minutes[freq], point['date']
    data = api.read('/api/result-timeline/series',
                    dict(case, variables=','.join(map(str, codes)), start=day, end=day))
    check_read(data, inv)
    check(inv['city'] == source['city'] and data['start'] == data['end'] == day
          and len(data['series']) == len(fields) and not data.get('review_info')
          and inv['registered_status'] in ('passed', 'reused')
          and all(data[k] == inv[k] for k in ('identity', 'view_token', 'registered_status')))
    columns = []
    for (_, field), curve in zip(fields, data['series']):
        # Only the inventory is enriched with translated labels.
        check({k:v for k,v in field.items() if k != 'display'} ==
              {k:v for k,v in curve['variable'].items() if k != 'display'})
        values = []
        for i, row in enumerate(curve['rows']):
            check(f"{row['Month']:02d}-{row['Day']:02d}" == day and row['Interval'] == step
                  and (step == 1440 or row['Hour']*60+row['Minute'] == (i+1)*step)
                  and type(row['Value']) in (int, float) and math.isfinite(row['Value']),
                  '节点日期、时间轴或数值未通过核对。')
            values.append(row['Value'])
        check(len(values)*step == 1440, '节点时间轴不完整。未插值或补零。')
        columns.append(values)
    source.update(frequency=freq, nodes=numbers)
    rows = [(i*step, values) for i, values in enumerate(zip(*columns))]
    return rows, step, codes, [f'原始节点 {n}' for n in numbers], '°C'


def layer_data(api, inv, case, point, source):
    wall = point['wall']
    items = [x for x in inv['stack_selections'] if x['wall'].upper() == wall
             and (point['layer'] is None or x['layer'] == point['layer'])]
    def label(x):
        return f"{x['wall']} 第{x['layer']}层 · {x['name']}"
    if not items:
        return node_data(api, inv, case, point, source, None, missing_layer=layer_gap(point))
    layer = choose(items, '材料层', label, '', source=source)
    if point['requested_minutes'] not in (None, inv['step_minutes']):
        raise Stop(f"本层仅按 {inv['step_minutes']} 分钟求解步保存。未做插值或重采样。", source=source)
    data = api.read('/api/material-response', body=dict(case, wall=layer['wall'], layer=layer['layer'],
                                                        date=point['date']))
    check_read(data, inv)
    check(data['selection'] == layer and data['date'] == point['date'])
    step = inv['step_minutes']
    # 前一日最后一个时刻只供连续曲线使用。
    rows = [(t, (a, b)) for t, a, b, *_ in data['points'] if t >= 0]
    ids = []
    for face in ('outside', 'inside'):
        node = f"CondFD Surface Temperature Node {layer[face]}"
        hits = [x for x in inv['dictionary'] if x['Name'] == node and x['KeyValue'].upper() == wall
                and x['ReportingFrequency'] == 'Zone Timestep' and x['Units'] == 'C']
        check(len(hits) == 1, '层节点与原始字典未能一一对应。')
        ids.append(hits[0]['ReportDataDictionaryIndex'])
    source.update(layer=layer['layer'], material=layer['name'])
    return rows, step, ids, ['该层室外侧', '该层室内侧'], '°C'


def surface_data(api, inv, case, point, source, variable):
    name, unit = FIELDS[point['field']]
    hits = [v for v in inv['dictionary'] if v['KeyValue'].upper() == point['wall'] and v['Name'] == name]
    minutes = {'Zone Timestep': inv['step_minutes'], 'Hourly': 60, 'Daily': 1440}
    def label(v):
        freq = v['ReportingFrequency']
        period_label = FREQ.get(freq, freq)
        if freq not in minutes or (freq == 'Daily' and point['minute'] is not None):
            return period_label + ' · 不能按所选时间读取'
        return f"{period_label} · 每 {minutes[freq]} 分钟 · --variable {v['ReportDataDictionaryIndex']}"
    allowed = ['Zone Timestep', 'Hourly'] + (['Daily'] if point['minute'] is None else [])
    rows = [v for v in hits if v['ReportingFrequency'] in allowed and
            point['requested_minutes'] in (None, minutes[v['ReportingFrequency']]) and
            (variable is None or v['ReportDataDictionaryIndex'] == variable)]
    missing = '没有匹配的保存记录。' + ('已存频率如下。' if hits else '该表面未登记此量，或表面编号不匹配。')
    if not rows:
        raise Stop(missing+'汇总无法还原逐步值。请核对表面编号、观测量和保存频率。', source=source,
                   choices=[label(v) for v in hits])
    field = choose(rows, '保存频率或变量', label, missing, source=source)
    check(field['Units'] == unit and field['Type'] == 'Avg', '单位或统计方式不符。')
    code = field['ReportDataDictionaryIndex']
    check(field.get('SourceDictionaryIndex', code) == code and type(code) is int and code > 0,
          '不能将派生编号作为原 SQL 字典编号。')
    data = api.read('/api/result-timeline/series', dict(case, variable=code, start=point['date'], end=point['date']))
    check_read(data, inv)
    check(data['variable'] == field and data['start'] == data['end'] == point['date'])
    freq = field['ReportingFrequency']
    step = minutes[freq]
    vals = []
    for row in data['rows']:
        check(f"{row['Month']:02d}-{row['Day']:02d}" == point['date'] and row['Interval'] == step)
        vals.append((0 if step == 1440 else row['Hour']*60+row['Minute']-step, (row['Value'],)))
    source.update(frequency=freq)
    return vals, step, [code], [point['field']], '°C' if unit == 'C' else 'W/m²'


def one_case(api, idx, args, names, point):
    options = [b for b in idx['batches'] if matches(b['id'], args.batch)
               and (not names or norm(names[0]) in norm(b['name']))]
    batch = choose(options, '批次', case_label, '未找到匹配的已登记批次，请核对方案名称和批次编号。')
    ident = batch['id']
    summary = api.read('/api/execution/'+ident+'/summary')
    rec = batch['record']
    check(summary['id'] == ident and summary['record_id'] == rec['id']
          and summary['revision'] == rec['revision'])
    rows = [r for r in summary['results'] if (args.index is None or r['index'] == args.index)
            and (not args.site or norm(args.site) in norm(r['city']) or args.site == r['site_id'])]
    row = choose(rows, '地点或运行模式',
                 lambda x: f"{x['city']} · {x['mode']} · {x['status_label']} · --index {x['index']}",
                 '此批没有对应的地点或算例序号。')
    case = dict(batch=ident, index=row['index'])
    link = api.link(panel='case', section='result', **case)
    src = dict(**case, name=rec['name'], record_id=rec['id'], revision=rec['revision'],
               city=row['city'], site_id=row['site_id'], mode=row['mode'], period=row['period'],
               step_minutes=row['step_minutes'], surface=point['wall'], date=point['date'], url=link)
    if not row['accepted'] or row.get('review_info'):
        raise Stop('当前状态为'+row['status_label']+'。请先查看核验记录及适用范围。', source=src)
    ev = row.get('evidence') or {}
    if ev.get('batch_id') != ident or ev.get('index') != case['index']:
        raise Stop('该项引用其他批次或补算。请从实际执行批次查询。', source=src)
    inv = api.read('/api/result-timeline/inventory', case)
    check(valid_sha(inv['summary_sha256']) and valid_sha(inv['sql_sha256'])
          and inv['summary_sha256'] == ev['result_sha256'] and not inv.get('review_info')
          and all(inv[k] == src[k] for k in ('batch', 'index', 'step_minutes', 'period')))
    src.update(summary_sha256=inv['summary_sha256'], sql_sha256=inv['sql_sha256'])
    if point['kind']:
        ref = dict(**case, sha256=inv['summary_sha256'])
        geometry = api.read('/api/material-response/spectral', body=dict(results=[ref], general=True))
        check(all(geometry['sides'][0][k] == v for k, v in ref.items()))
        if point['wall'] not in geometry['walls']:
            raise Stop('原模型没有这个外墙或屋面编号。', source=src)
        actual = '屋面' if point['wall'] in geometry['roofs'] else '外墙'
        if actual != point['kind']:
            raise Stop(f"{point['wall']} 在原模型中属于{actual}。请核对所选表面。", source=src)
        src['surface_type'] = actual
    month, day = map(int, point['date'].split('-'))
    p = inv['period']
    if not p[:2] <= [month, day] <= p[2:]:
        raise Stop('所选日期不在原计算时段内。', source=src)
    if point['field'] == '两侧温度':
        check(args.variable is None, '材料层由原模型确定两侧节点，无需指定单个变量。')
        series = layer_data(api, inv, case, point, src)
    elif point['field'] == '节点温度':
        series = node_data(api, inv, case, point, src, args.variable)
    else:
        series = surface_data(api, inv, case, point, src, args.variable)
    rows, step, codes, labels, unit = series
    check(0 < step <= 1440 and 1440 % step == 0 and [t for t, _ in rows] == list(range(0, 1440, step))
          and all(math.isfinite(v) for _, vals in rows for v in vals), '时间轴缺项、重复或值无效。')
    selected = [(t, v) for t, v in rows if point['minute'] is None or t <= point['minute'] < t+step]
    first = selected[0][0]
    last = selected[-1][0]+step
    # The link spans exactly one day. Never pin a raw point for a full-day mean.
    pin = {'point': first // step} if point['minute'] is not None else ({'bin':'day'} if step < 1440 else {})
    src.update(saved_minutes=step, variables=codes, **pin, url=api.link(panel='case', section='result',
               **case, explorer=1, variables=','.join(map(str, codes)), start=point['date'],
               end=point['date'], sha=inv['summary_sha256'], **pin))
    averages = {key: math.fsum(values)/len(selected) for key, values in zip(labels, zip(*(v for _, v in selected)))}
    msg = f"{point['wall']} " + (f"第{src['layer']}层 {src['material']} " if 'layer' in src else '')
    interval = f'{clock(first)}–{clock(last)}'
    msg += f"{point['date']} {interval} 均值 · " + '，'.join(
        f'{k} {v:.4f} {unit}' for k, v in averages.items())
    note = f"原模拟当地时间，按每 {step} 分钟保存的 {len(selected)} 条记录统计。"
    if unit == 'W/m²':
        note += '内表面导热以向室内为正、向墙内为负。'
    if 'nodes' in src:
        note += '仅为原始节点温度，不能据此认定材料层界、液相率或潜热。'
        note += ' 数据探索编号 ' + '、'.join(f'节点 {n} → #{v}' for n, v in zip(src['nodes'], codes)) + '。'
    answer = dict(status='ok', message=msg, interval=interval, values=averages, unit=unit,
                  samples=len(selected), source=src, limits=note)
    if point['field'] == '两侧温度' and 'nodes' in src:
        raise Stop(layer_gap(point)+'以下另列本批原始节点温度。', alternative=answer)
    return answer


def compare(api, idx, args, names):
    def match(c):
        if not matches(c['id'], args.comparison):
            return False
        if len(names) == 2:
            return all(norm(name) in norm(c['sides'][k]['name']) for k, name in zip(SIDES, names))
        return not names or norm(names[0]) in norm(c['name'])
    rel = choose([c for c in idx['comparisons'] if match(c)], '已保存对照', pair_label,
                 '未找到该方向的已保存对照。请核对参考、研究的顺序及保存版本，或查询“有哪些对照”。')
    ident = rel['id']
    available = api.read('/api/comparisons/'+ident+'/sources')
    check(available['comparison']['id'] == ident)
    check(rel['metric'] != 'temperature', '所选对照是室温对照，无法据此计算整栋冷热需求。')
    req = dict(id=ident, mode='controlled')
    choices, missing = [], []
    for k, title in zip(SIDES, ('参考', '研究')):
        name = rel['sides'][k]['name']
        results = [v for v in available[k] if 'controlled' in v['modes']
                   and matches(v['id'], getattr(args, k+'_source'))]
        if not results:
            missing.append(f'{title}侧 {name} 缺少匹配的温控来源')
        elif len(results) > 1:
            choices.extend(f"{title}侧 {x['name']} · {x.get('display', {}).get('status', '')} · "
                           f"--{k}-source {x['id']}" for x in results)
        else:
            req[k+'_source'] = results[0]['id']
    if missing or choices:
        raise Stop('。'.join(missing + (['请明确双方批次，未按时间自动选取。'] if choices else [])),
                   'unavailable' if missing else 'ambiguous', choices=choices,
                   url=api.link(panel='compare', comparison=ident))
    link = api.link(panel='compare', comparison=ident, left_source=req['left_source'],
                    right_source=req['right_source'], mode=req['mode'])
    data = api.read('/api/comparison-results', body=req)
    check(data['comparison']['id'] == ident and data['mode'] == 'controlled')
    src = dict(comparison=ident, name=rel['name'], mode=req['mode'], url=link,
               dataset_sha256=data['dataset_sha256'])
    for k in SIDES:
        rec = data['records'][k]
        check(all(rec[key] == rel['sides'][k][key] for key in ('revision', 'id'))
              and data[k]['id'] == req[k+'_source'] and rec['sha256'] == data[k]['record_sha256'])
        src[k] = dict(name=rec['name'], revision=rec['revision'], record_id=rec['id'],
                      record_sha256=rec['sha256'], source=req[k+'_source'],
                      period=rel['sides'][k]['period'])
    if data.get('blocked'):
        raise Stop('无法整段比较。'+'，'.join(data['blocked'])+'。未改用共同月份。', source=src)
    sites = [x for x in data['sites'] if not args.site or norm(args.site) in norm(x['city'])
             or args.site == x['site_id']]
    site = choose(sites, '地点', lambda x: f"{x['city']} · {x['pairing_basis']} · --site {x['site_id']}",
                  '双方来源中找不到所选地点。', source=src)
    src.update(city=site['city'], site_id=site['site_id'], pairing=site['pairing_basis'])
    for k in SIDES:
        ev = site.get(k+'_evidence') or {}
        src[k].update(status=site[k+'_status'], step_minutes=site[k+'_step_minutes'],
                      batch=ev.get('batch_id'), index=ev.get('index'), summary_sha256=ev.get('result_sha256'))
    if site['status'] != 'paired' or site['pairing_basis'] != '严格配对' or site.get('step_waiver'):
        states = [title+'侧'+STATUS.get(site[k+'_status'],'需核查')
                  for k, title in zip(SIDES, ('参考', '研究'))]
        reason = site.get('reason') or site['pairing_basis']
        if reason not in states and reason != '缺少一侧结果或未在该侧范围内':
            states.insert(0, reason)
        raise Stop(f"{site['city']} 无严格配对。" + '，'.join(states) + '。未采用豁免。', source=src)
    evidence = [site[k+'_evidence'] for k in SIDES]
    if any(not e or e.get('kind') != 'execution' or not valid_sha(e.get('result_sha256'))
           or e.get('scientific_review') or site.get(k+'_pending_warnings')
           for e, k in zip(evidence, SIDES)):
        raise Stop('本助手只报来源完整、无附说明采用的执行批次。请在原对照核对历史来源或复核用途。', source=src)
    if any(evidence[0].get(k) and evidence[0][k] == evidence[1].get(k)
           for k in ('result_sha256', 'attempt')):
        raise Stop('共用 1 份结果，无法估计范围效应。', source=src)
    if evidence[0].get('identity') and evidence[0]['identity'] == evidence[1].get('identity'):
        raise Stop('两侧计算条件相同，无法估计范围效应。', source=src)
    check(src['left']['period'] == src['right']['period'] == data['period']
          and site['left_step_minutes'] == site['right_step_minutes'] and site['left_step_minutes']
          and all(site[k+'_status'] in ('passed','reused') for k in SIDES))
    parts = {}
    for field in ('heating', 'cooling', 'total'):
        left, right = [site[k+'_'+field+'_kWh'] for k in SIDES]
        saved = site[field+'_saved_kWh']
        check(all(math.isfinite(x) for x in (left, right, saved)) and
              math.isclose(left-right, saved, abs_tol=1e-8), '分项与平台差值不符。')
        parts[field] = dict(reference=left, study=right, difference=saved)
    check(all(math.isclose(parts['heating'][k]+parts['cooling'][k], parts['total'][k], abs_tol=1e-8)
              for k in parts['total']), '合计与分项不符。')
    msg = f"{site['city']} · {period(data['period'])} · 参考减研究，正值为需求减少。"
    return dict(status='ok', message=msg, unit='kWh', loads=parts, source=src,
                limits='仅限所选地点、时段和版本的整栋温控显热需求，不能直接推算耗电或归因于单个因素。')


def ask(api, args):
    kind, names, point = parse(args.question)
    if kind != 'case':
        check(args.batch is None and args.index is None and args.variable is None, '本问句不适用批次、序号或变量参数。')
    if kind != 'compare':
        check(not (args.comparison or args.left_source or args.right_source), '本问句不适用对照来源参数。')
    health = api.read('/api/health')
    check(health.get('api_version') == 1 and health.get('version'), '请核对本机端口和接口版本。')
    idx = api.read('/api/result-index')
    if kind in ('有哪些批次', '有哪些对照'):
        check(not args.site, '清单不按地点筛选，请在查数时指定地点。')
        items, label = (idx['batches'], case_label) if kind == '有哪些批次' else (idx['comparisons'], pair_label)
        return dict(status='ok', message=f"已登记 {len(items)} 项。索引另有 {len(idx.get('issues', []))} 条问题。",
                    choices=[label(x) for x in items])
    if idx.get('issues') and not (args.comparison if kind == 'compare' else args.batch):
        raise Stop('结果索引有未通过核对的条目，不能按名称推断唯一来源。请明确编号后重问。')
    if kind == 'compare':
        return compare(api, idx, args, names)
    return one_case(api, idx, args, names, point)


def render(answer):
    lines = [answer['message']]
    if 'alternative' in answer:
        return answer['message']+'\n'+render(answer['alternative'])
    src = answer.get('source', {})
    if 'batch' in src:
        lines.append(f"{src['name']} v{src['revision']} · {src['city']} · {period(src['period'])} · "
                     f"求解 {src['step_minutes']} min · {src['batch']} / {src['index']}")
        if src.get('summary_sha256'):
            lines.append(f"结果 {src['summary_sha256']} · SQL {src['sql_sha256']}")
    if 'comparison' in src:
        for k, title in zip(SIDES, ('参考', '研究')):
            r = src[k]
            lines.append(f"{title} · {r['name']} v{r['revision']} · {period(r['period'])} · {r['source']}")
            if r.get('summary_sha256'):
                lines.append(f"  {r['step_minutes']} min · {r['batch']} / {r['index']} · {r['summary_sha256']}")
    if 'loads' in answer:
        lines.append('分项    参考 / kWh    研究 / kWh    参考减研究 / kWh')
        for field, title in zip(('heating','cooling','total'), ('供暖','制冷','合计')):
            row = answer['loads'][field]
            lines.append(f"{title}    {row['reference']:10.4f}    {row['study']:10.4f}    {row['difference']:+10.4f}")
    lines.extend(answer.get('choices', []))
    lines.extend([answer.get('limits'), src.get('url', answer.get('url'))])
    return '\n'.join(s for s in lines if s)


def main(argv=None):
    parser = argparse.ArgumentParser(description='只读本机工作台。例：查「方案名」S_2052 7月20日 19:05 入室热流')
    parser.add_argument('question', help='查、比较、有哪些批次、有哪些对照')
    parser.add_argument('--port', type=int, required=True, help='本机工作台端口')
    for flag in ('batch', 'comparison', 'left-source', 'right-source'):
        parser.add_argument('--'+flag, help='完整编号或不少于 8 位的唯一十六进制尾号')
    parser.add_argument('--site', help='地点名称或原始编号')
    parser.add_argument('--index', type=int, help='地点算例原序号，从 0 开始')
    parser.add_argument('--variable', type=int, help='原 SQL 字典编号')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出')
    args = parser.parse_args(argv)
    try:
        result = ask(Local(args.port), args)
    except Stop as exc:
        result = exc.answer
    except (OSError, http.client.HTTPException):
        result = dict(status='error', message='连接中断或超时。核对本机端口后用原条件重问，不会启动后台或提交计算。')
    except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError):
        result = dict(status='error', message='响应缺项或格式异常，未能核实来源。请检查本机工作台版本。')
    text = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) if args.json else render(result)
    if not sys.stdout.isatty() and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    print(text)
    return 0 if result['status'] == 'ok' else 2 if result['status'] == 'ambiguous' else 1


if __name__ == '__main__':
    sys.exit(main())
