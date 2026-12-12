"""Saved-version changes and validated activity links, without rebinding any results."""
from pathlib import Path
import sqlite3
from foundation import ROOT,canonical,now
import plan_activity
import navigation_cache
from presentation import batch_status

GROUPS=(('building','建筑'),('materials','材料'),('condition','工况'),('scope','范围'))
WALL_FIELDS = {'outside':'墙外表面温度', 'inside':'墙内表面温度',
               'inward':'入室热流（内表面导热）', 'air':'所属房间室温'}
PROBE_KEYS = {'wall_observations', 'stack_response'}


def saved_probes(record):
    execution = record.get('execution') or {}
    wall_config = execution.get('wall_observations') or {}
    building = record['factors'].get('building', {}).get('id', '')
    step = record.get('numerics', {}).get('step_minutes')
    timestep = f'每 {step} 分钟' if step else '每个求解步'
    frequency = wall_config.get('frequency')
    interval = {'Hourly':'逐时', 'Timestep':timestep}.get(frequency, frequency or '保存频率未登记')
    probes = {}
    for point in wall_config.get('points', []):
        key = (wall_config.get('building_id', building), point['wall'], 0)
        fields = set(point['fields'])
        names = [label for field, label in WALL_FIELDS.items() if field in fields]
        names.extend(sorted(fields - WALL_FIELDS.keys()))
        probes[key] = (point.get('zone', ''), '、'.join(names), interval)
    for layer in execution.get('stack_response', []):
        key = (building, layer['wall'], layer['layer'])
        probes[key] = ('', '两侧温度', timestep, layer['sha256'])
    return probes


def probe_changes(previous, record):
    before, after = saved_probes(previous), saved_probes(record)
    actions = {'新增':0, '移除':0, '调整':0}
    kinds, details = set(), []
    multiple_buildings = len({key[0] for key in before.keys() | after.keys()}) > 1
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        building, wall, layer = key
        kinds.add('材料层测点' if layer else '墙面测点')
        action = '新增' if old is None else '移除' if new is None else '调整'
        actions[action] += 1
        zone, fields, rate, *material = new or old
        label = wall + (f'（{zone}）' if zone else '') + (f' · 第 {layer} 层' if layer else '')
        if multiple_buildings:
            label = f'{building} / {label}'
        if action == '调整':
            parts = []
            if old[0] != new[0]:
                parts.append(f'所属房间 {old[0] or "未登记"} → {zone or "未登记"}')
            if old[1] != new[1]:
                parts.append(f'观测量 {old[1]} → {fields}')
            if old[2] != new[2]:
                parts.append(f'保存频率 {old[2]} → {rate}')
            if material and old[3] != new[3]:
                parts.append(f'材料版本摘要 {old[3][:12]} → {new[3][:12]}')
        else:
            parts = [fields, rate]
        details.append(' · '.join([action+' '+label, *parts]))
    kind = next(iter(kinds)) if len(kinds)==1 else '测点'
    summary = '、'.join(f'{action} {count} 个{kind}' for action,count in actions.items() if count)
    return summary, details

def changes(previous,record):
    if previous is None:return dict(first=True,fields=[],groups=[],summary='导入来源快照' if record['status']=='imported' else '首次保存')
    fields=[]
    groups=[]
    def changed(key,label,field=None):
        groups.append(dict(key=key,label=label))
        fields.append(field or label)
    details=[]
    equal=lambda a,b:canonical(a)==canonical(b)
    if not equal(previous.get('name'),record.get('name')):changed('name','名称')
    for key,label in GROUPS:
        if not equal(previous['factors'].get(key),record['factors'].get(key)):changed(key,label)
    extra=lambda r:{k:v for k,v in r['factors'].items() if k not in dict(GROUPS)}
    if not equal(extra(previous),extra(record)):changed('other_factors','其他因素字段')
    for key,label in (('numerics','计算设置'),('provenance','来源记录')):
        if not equal(previous.get(key),record.get(key)):changed(key,label)
    before, after = previous.get('execution') or {}, record.get('execution') or {}
    other_execution = lambda settings:{k:v for k,v in settings.items() if k not in PROBE_KEYS}
    if not equal(other_execution(before),other_execution(after)):changed('execution','执行偏好记录')
    try:
        probe_summary,details=probe_changes(previous,record)
    except (AttributeError,KeyError,TypeError,ValueError):
        # An incomplete legacy probe must not prevent reading the rest of this version.
        probe_summary='测点配置有变更' if any(not equal(before.get(k),after.get(k)) for k in PROBE_KEYS) else ''
    if probe_summary:changed('probes','测点',probe_summary)
    ignored={'id','revision','saved_at','record_sha256','name','factors','numerics','execution','provenance'}
    rest=lambda r:{k:v for k,v in r.items() if k not in ignored}
    if not equal(rest(previous),rest(record)):changed('other_record','其他记录字段')
    text='仅修改名称' if fields==['名称'] else '与上一版保存内容相同' if not fields else '修改：'+'、'.join(fields)
    if fields == [probe_summary]:text=probe_summary
    return dict(first=False,fields=fields,groups=groups,previous_revision=previous['revision'],summary=text,details=details)

def build(ident,catalog,store,root=ROOT):
    history=store.history(ident)
    if not history:raise KeyError('没有该方案的保存版本。')
    records=[store.get(ident,h['revision']) for h in history]
    rows=[]
    for i,(h,r) in enumerate(zip(history,records)):
        previous=records[i+1] if i+1<len(records) else None
        row=dict(id=r['id'],revision=r['revision'],name=r['name'],saved_at=h['saved_at'],latest=i==0,
            period=r['factors']['scope']['period'],site_count=len(r['factors']['scope']['site_ids']),step_minutes=r['numerics']['step_minutes'],
            changes=changes(previous,r),input_count=None,batches=None,comparison_count=None,historical=False,issues=[])
        try:
            d=navigation_cache.activity(r,catalog,store,Path(root))
            row.update(input_count=len(d['inputs']),batches=[dict(**b,status=batch_status(b['counts'],b['case_count'],b['mode'])) for b in d['batches']],
                comparison_count=len(d['comparisons']),historical=d['historical'],issues=d['issues'])
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as error:
            row['issues']=['该版本的计算记录暂未能读取：'+str(error)]
        rows.append(row)
    deleted=[]
    with store.connect() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plan_deleted_versions'").fetchone():
            deleted=[r[0] for r in db.execute('SELECT revision FROM plan_deleted_versions WHERE record_id=? ORDER BY revision',(ident,))]
    if deleted and rows[-1]['revision']!=1:
        rows[-1]['changes']['summary']='最早保留版本；更早版本已删除，内容不再用于此处对照'
    return dict(record_id=ident,latest_revision=rows[0]['revision'],created=now(),versions=rows,deleted_revisions=deleted,
        note='变更相对同方案上一保留的保存版本；已删版本不参与内容对照，版本号不重排或复用。计算和比较仍归属各自绑定版本。计数复用已核对清单的查看索引，记录变化后更新；查看结果时继续核验结果文件。设备投入以计算队列当前设置为准。')
