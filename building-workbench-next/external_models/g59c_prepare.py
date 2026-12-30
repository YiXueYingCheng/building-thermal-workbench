"""G59C native inputs, Python 3.12. Decode bytes only. Never expand, load or run a model."""
from __future__ import annotations

import codecs
from collections import defaultdict
import hashlib
import json
import re

if __package__:
    from . import g59b_model as M, g59b_draft as D
else:
    import g59b_model as M
    import g59b_draft as D

__all__ = ["describe", "prepare"]
_FREQ = ("Timestep", "Hourly", "Daily", "Monthly", "RunPeriod")
_STEP = (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60)
_OUT = "output:variable"
_SC = "schedule:constant"
_INNER = "solar_absorptance_inside_face"
_TEMP = ("heating_setpoint_temperature_schedule_name", "cooling_setpoint_temperature_schedule_name")
_CATALOG = [
    ("zone","Zone Air Temperature","热区空气温度","°C"),
    ("zone","Zone Mean Air Temperature","热区平均空气温度","°C"),
    ("zone","Zone Operative Temperature","热区操作温度","°C"),
    ("zone","Zone Air Relative Humidity","热区相对湿度","%"),
    ("zone","Zone Mean Air Humidity Ratio","热区平均含湿量","kgWater/kgDryAir"),
    ("surface","Surface Outside Face Temperature","表面外侧温度","°C"),
    ("surface","Surface Inside Face Temperature","表面内侧温度","°C"),
] + [
    ("ideal",f"Zone Ideal Loads {scope} {component} {action} Energy",
     f"{loc}{side}{label}","J")
    for scope,loc in (("Zone","房间"),("Supply Air","送风"))
    for component,label in (("Sensible","显热量"),("Latent","潜热量"),("Total","总量"))
    for action,side in (("Heating","供热"),("Cooling","制冷"))
]


def _sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _finite(value, name):
    if type(value) not in (float,int) or M._num(value) is None:
        raise ValueError(name+"必须是有限数值")
    return float(value)


def _safe_text(key):
    return (isinstance(key,str) and key.strip()==key and bool(key)
            and not re.search(r'[\x00-\x1f\x7f,;!"#]',key))


def _literal(key):
    # Avoid generating IDF injection or keys interpreted as a pattern.
    return _safe_text(key) and not re.search(r"[\\*?+^$|(){}\[\]]",key) and not key.startswith("(?i)")


def _existing(m):
    rows = []
    if m.fmt == "IDF":
        seq = [r[1:] for r,_ in m.rows if r[0].casefold()==_OUT]
    else:
        seq = [[o.get(k) for k in ("key_value","variable_name","reporting_frequency","schedule_name")]
               for _,o in m.group(_OUT)]
    for raw in seq:
        obj, var, freq, sched = [M._s(x) for x in (raw+[None]*4)[:4]]
        freq = freq or "Hourly"
        if freq.casefold()=="environment":
            freq="RunPeriod"
        rows.append(dict(object=obj or "*",variable=var,
                         frequency=next((x for x in _FREQ if x.lower()==freq.lower()),freq),
                         schedule=sched or None))
    return rows


def _versions(m, info):
    version = info["version"] or ""
    if not re.fullmatch(r"(?:24\.1|26\.2)(?:\.0)?",version):
        return "目前只核实了 24.1 与 26.2 的原生字段，其他版本只读。"
    if not info["name"] or not info["zones"]:
        return "缺少唯一建筑或热区声明。"
    if m.fmt=="IDF":
        if any("末尾 IDF" in s or "片段" in s for s in m.warnings) or re.search(r"^[ \t]*[#$]",m.txt,re.M):
            return "IDF 含宏或不完整对象，不能安全追加。"
    elif any(not isinstance(group,dict) or any(not isinstance(o,dict) for o in group.values())
             for group in m.raw.values()):
        return "epJSON 含无效对象。"
    return ""


def _roof(m, info, face):
    name=face["name"]
    row=dict(name=name,zone=face["zone"],construction=face["construction"],
             material=None,solar=None,inside_solar=None,area_m2=face["net_area_m2"],
             supported=False,reason=None)
    try:
        _,con,mat,kind,old,layers=D._plan(m,info,name)
        row.update(material=mat,solar=old)
        if info["version"].startswith("26.2"):
            if m.fmt=="IDF":
                fields=m.rows[m.ids[kind,mat]][0]
                idx=D._MAT_INDEX[kind]+3
                value=fields[idx] if len(fields)>idx else None
            else:
                value=m.find(kind,mat)[1].get(_INNER)
            inside=M._num(value,old)
            if inside is None or not 0 <= inside <= 1:
                raise ValueError("外层材料内侧太阳吸收率无法确定。")
            row.update(inside_solar=inside,inside_explicit=value not in ("",None))
        elif len(layers)==1:
            raise ValueError("该版本的单层构造无法分别指定内外侧太阳吸收率。")
        row.update(supported=True)
    except ValueError as exc:
        row["reason"]=str(exc)
    return row


def _limits(m, source):
    k,name,obj=source
    if m.fmt=="IDF":
        fields=m.rows[m.ids[k,name]][0]
        limit=fields[2] if len(fields)>2 else ""
        hits=[(r+[""]*6)[2:6] for r,_ in m.rows if r[0].lower()=="scheduletypelimits" and
              r[1].casefold()==limit.casefold()]
    else:
        limit=M._s(obj.get("schedule_type_limits_name"))
        key,lim=m.find("scheduletypelimits",limit)
        hits=[[lim.get(x) for x in ("lower_limit_value","upper_limit_value","numeric_type","unit_type")]] if key else []
    if not limit:
        return dict(name="",lower=None,upper=None,discrete=False)
    if not _safe_text(limit) or len(hits)!=1:
        raise ValueError("温度日程类型引用无法唯一确认。")
    lo,hi,num,unit=hits[0]
    if (M._s(unit).lower() not in ("","temperature","dimensionless") or
            M._s(num).lower() not in ("","continuous","discrete") or
            any(t not in (None,"") and M._num(t) is None for t in (lo,hi))):
        raise ValueError("原日程类型不能确认为适用的温度范围。")
    return dict(name=limit,lower=M._num(lo),upper=M._num(hi),discrete=M._s(num).lower()=="discrete")


def _thermostat(m, info):
    rows=info["controls"]
    result=dict(supported=False,reason=None,heat=None,cool=None,zones=[],targets=[])
    try:
        if not rows:
            raise ValueError("未找到可复核的原生双设定点，不会给无温控热区加设备。")
        if any(k.startswith("zonecontrol:") and k not in (M._CTRL,"zonecontrol:humidistat")
               for k in m.records):
            raise ValueError("另有分级、舒适或联动温控，无法保证只替换原生双设定点。")
        if any("温控" in msg or "重名日程" in msg for msg in info["warnings"]):
            raise ValueError("温控或日程引用不完整，不能统一修改。")
        users = set()
        refs = set()
        bands = set()
        for c in rows:
            name=c["name"]
            _,obj=m.find(M._CTRL,name)
            pts=c["setpoints"]
            if (len(pts)!=1 or not pts[0]["resolved"] or pts[0]["type"].lower()!=M._DUAL or
                    M._s(obj.get("control_1_object_type")).lower()!=M._DUAL
                    or c["control_value"]!=4 or c["dynamic"]):
                raise ValueError("需要原生双设定点，控制类型恒为 4 且供暖、制冷日程恒定。原启停、动态日程或模板温控不自动替换。")
            if c["zone"] in result["zones"]:
                raise ValueError("同一热区包含多份温控，不能唯一确定。")
            lo,hi=c["heating_c"],c["cooling_c"]
            if lo is None or hi is None or lo>=hi:
                raise ValueError("无法确认原供暖、制冷设定值及顺序。")
            bands.add((lo,hi))
            result["zones"].append(c["zone"])
            users.add(name)
            sp=pts[0]["name"]
            if sp in refs:
                continue
            refs.add(sp)
            limits=[]
            for schedule in (c["heating_schedule"],c["cooling_schedule"]):
                matches=[(k,n,o) for k in (_SC,"schedule:compact",M._YEAR)
                         for n,o in [m.find(k,schedule)] if n]
                if len(matches)!=1:
                    raise ValueError("原设定点日程不能唯一确认。")
                limits.append(_limits(m,matches[0]))
            result["targets"].append(dict(name=sp,heating_schedule=c["heating_schedule"],
                                          cooling_schedule=c["cooling_schedule"],limits=limits))
        if users!={n for n,_ in m.group(M._CTRL)}:
            raise ValueError("存在未解析的原温控器。")
        if any(M._s(obj.get("template_thermostat_name")) for _,obj in m.group(M._TEMPLATE)):
            raise ValueError("还存在独立模板温控器，无法安全统一设定。")
        if len(bands)!=1:
            raise ValueError("各热区原设定点不同，不能统一覆盖。")
        for _,o in m.group(M._EMS):
            if "thermostat" in M._s(o.get("actuated_component_control_type")).lower() or \
                    "temperature control" in M._s(o.get("actuated_component_type")).lower():
                raise ValueError("存在可覆盖热区设定点的 EMS 执行器。")
        result["heat"],result["cool"]=bands.pop()
        result["supported"]=True
    except ValueError as exc:
        result["reason"]=str(exc)
    return result


def _catalog(m, info):
    zones=[z["name"] for z in info["zones"]]
    surfaces=[s["name"] for s in info["surfaces"] if s["vertices"]]
    maps={"zone":{x:x for x in zones if _literal(x)},
          "surface":{x:x for x in surfaces if _literal(x)}, "ideal":{}}
    ideal=maps["ideal"]
    templates=len(m.group(M._TEMPLATE))
    count=templates+len(m.group(M._IDEAL))
    for z in info["zones"]:
        systems=z["systems"]
        if len(systems)!=1:
            continue
        eq=systems[0]
        if eq["type"].lower()==M._TEMPLATE:
            # The expansion determines a key. Only one equipment object is safe to select via '*'.
            if count==1:
                ideal[z["name"]]="*"
        elif _literal(eq["name"]):
            ideal[z["name"]]=eq["name"]
    if len(set(ideal.values()))!=len(ideal):
        ideal.clear()
    full={"zone":len(zones)==len(maps["zone"]),
          "surface":len(info["surfaces"])==len(maps["surface"]),
          "ideal":count==len(ideal)}
    rows=[dict(variable=var,label=label,unit=unit,source_unit="C" if unit=="°C" else unit,
               scope=scope,objects=list(maps[scope]),
               wildcard=full[scope],frequencies=list(_FREQ))
          for scope,var,label,unit in _CATALOG if maps[scope]]
    return rows,maps


def _context(data, filename):
    m=M._Model(data,filename)
    info=M.parse_model(data,filename)
    reason=_versions(m,info)
    roofs=[_roof(m,info,x) for x in info["surfaces"] if not x["is_opening"] and M._s(x["kind"]).lower()=="roof"]
    controls=_thermostat(m,info)
    minutes=info["simulation"]["step_minutes"]
    why=None
    if minutes is None:
        why="没有可唯一识别的原步长。"
    elif any(k.startswith("energymanagementsystem:program") for k in m.records):
        why="含 EMS 程序，未确认控制逻辑能随步长变化。"
    elif M._s(info["simulation"]["heat_balance"]).lower() not in ("","conductiontransferfunction"):
        why="该传热算法的步长范围未经核实。"
    step=dict(minutes=minutes,choices=list(_STEP) if not why else [],supported=not why,reason=why)
    variables,maps=_catalog(m,info)
    if reason:
        for option in [controls,step,*roofs]:
            option.update(supported=False,reason=reason)
        variables=[]
        step["choices"]=[]
    notes=list(info["limitations"])+["只生成输入。未验证外部依赖、模板展开、实际输出或引擎可运行性。",
             "内侧吸收率指外层材料的背面。整栋与单房间、送风与房间、显热与潜热请分别判读。"]
    if any(k.startswith("pythonplugin:") for k in m.records):
        notes.append("存在插件。未打开插件，不能确认其对步长或控制的影响。")
    if len(m.group(M._TEMPLATE)):
        notes.append("模板中的理想空调实际键要在展开后确认。仅一台时按通配键申请。")
    desc={k:info[k] for k in ("version","format","name","sha256","warnings","external_references")}
    desc.update(external_count=len(info["external_references"]),weather_run=info["simulation"]["weather_run"],
                supported=not reason and bool(variables or controls["supported"] or any(x["supported"] for x in roofs)
                                              or step["supported"]),reason=reason or None,limitations=notes,
                step_minutes=minutes,step=step,thermostat=controls,roofs=roofs,variables=variables,
                zones=[z["name"] for z in info["zones"]],surfaces=[s["name"] for s in info["surfaces"]],
                frequencies=list(_FREQ),existing=_existing(m))
    if not desc["supported"] and not desc["reason"]:
        desc["reason"]="未找到可准备的输入项。"
    return m,info,desc,maps


def describe(data: bytes, filename: str) -> dict:
    """Describe declarations and verified edit options. Never look up an external reference."""
    return _context(data,filename)[2]


def _dump(x):
    return json.dumps(x,ensure_ascii=False,allow_nan=False,separators=(",",":"))


def _changes(text, changes):
    out=[]
    offset=0
    for a,b,s in sorted(changes):
        if a<offset or b<a:
            raise ValueError("修改范围发生重叠")
        out.extend((text[offset:a],s))
        offset=b
    out.append(text[offset:])
    return "".join(out)


def _object_spans(txt, start=0):
    """Offsets for one JSON object only. The input has been decoded and checked for duplicates."""
    decoder=json.JSONDecoder()
    def move(i):
        while i<len(txt) and txt[i].isspace():
            i+=1
        return i
    i=move(start)
    if i>=len(txt) or txt[i]!="{":
        raise ValueError("无法确认 epJSON 修改位置。")
    i=move(i+1)
    spans={}
    while txt[i]!="}":
        key,end=decoder.raw_decode(txt,i)
        i=move(move(end)+1)
        _,end=decoder.raw_decode(txt,i)
        spans[key]=(i,end)
        i=move(end)
        if txt[i]==",":
            i=move(i+1)
    return spans,i


def _object_edits(spans,end,values):
    edits=[]
    append=[]
    for key,encoded in values.items():
        if key in spans:
            edits.append((*spans[key],encoded))
        else:
            append.append(_dump(key)+":"+encoded)
    if append:
        edits.append((end,end,("," if spans else "")+",".join(append)))
    return edits


class _Edits:
    """Use original token positions so unmodified status, precision and whitespace survive."""
    def __init__(self,m,data):
        self.m=m
        self.src=data
        self.idf=m.fmt=="IDF"
        self.edits=[]
        self.rows=[]
        self.new=defaultdict(dict)
        self.used={k for group in m.records.values() for k in group}
        if self.idf:
            self.used.update(row[1].casefold() for row,_ in m.rows)
        self.cache={}

    def mint(self, role):
        index=1
        name="G59C_"+role
        while name.casefold() in self.used:
            index+=1
            name=f"G59C_{role}_{index}"
        self.used.add(name.casefold())
        return name

    def _group(self,k):
        return self.m.types.get(k.lower(),k)

    def spans(self,*keys):
        if keys not in self.cache:
            start=0 if not keys else self.spans(*keys[:-1])[0][keys[-1]][0]
            self.cache[keys]=_object_spans(self.m.txt,start)
        return self.cache[keys]

    def change(self,k,name,field,idx,v):
        if self.idf:
            spans=self.m.rows[self.m.ids[k,name]][1]
            if idx>=len(spans):
                raise ValueError("无法定位 IDF 原字段。")
            self.edits.append((*spans[idx],str(v)))
        else:
            spans=self.spans(self._group(k),name)[0]
            if field not in spans:
                raise ValueError("无法定位 epJSON 原字段。")
            self.edits.append((*spans[field],_dump(v)))

    def add(self,kind,name,fields,attrs):
        if self.idf:
            if any(not _safe_text(str(x)) for x in fields if x!=""):
                raise ValueError("字段不能安全写入 IDF。")
            self.rows.append(", ".join([kind]+[str(x) for x in fields])+";")
        else:
            self.new[self._group(kind)][name]=_dump(attrs)

    def clone(self,kind,name,newname,items):
        if self.idf:
            _,spans=self.m.rows[self.m.ids[kind,name]]
            pieces=[self.m.txt[a:b] for a,b in spans]
            pieces[1]=newname
            for _,i,v in items:
                pieces.extend([""]*max(0,i+1-len(pieces)))
                pieces[i]=str(v)
            self.rows.append(", ".join(pieces)+";")
        else:
            group=self._group(kind)
            a,b=self.spans(group)[0][name]
            orig=self.m.txt[a:b]
            edits=_object_edits(*_object_spans(orig),{key:_dump(v) for key,_,v in items})
            self.new[group][newname]=_changes(orig,edits)

    def finish(self):
        if not self.edits and not self.new and not self.rows:
            return self.src
        if self.idf:
            nl="\r\n" if "\r\n" in self.m.txt else "\n"
            if self.rows:
                end=len(self.m.txt)
                self.edits.append((end,end,nl+nl.join(self.rows)+nl))
        else:
            groups={}
            for group,items in self.new.items():
                if group in self.m.raw:
                    spans,end=self.spans(group)
                    if set(items).intersection(spans):
                        raise ValueError("新增对象名冲突。")
                    self.edits.extend(_object_edits(spans,end,items))
                else:
                    groups[group]="{"+",".join(_dump(k)+":"+v for k,v in items.items())+"}"
            self.edits.extend(_object_edits(*self.spans(),groups))
        bom=codecs.BOM_UTF8 if self.src.startswith(codecs.BOM_UTF8) else b""
        return bom+_changes(self.m.txt,self.edits).encode("utf-8")


def _roof_change(ed,desc,info,roof,alpha):
    alpha=_finite(alpha,"太阳吸收率")
    if not 0<=alpha<=1:
        raise ValueError("太阳吸收率必须在 0–1 之间。")
    row=next((r for r in desc["roofs"] if r["name"]==roof),None)
    if not row or not row["supported"]:
        raise ValueError(row["reason"] if row else "请按原名选择可定位的外屋面。")
    m=ed.m
    face,con,mat,kind,old,layers=D._plan(m,info,roof)
    related={x["name"] for x in info["constructions"] if mat in x["layers"]}
    affected=[s["name"] for s in info["surfaces"] if s["construction"] in related]
    view=dict(name=roof,zone=face["zone"],old_solar=old,solar=alpha,inside_solar=row["inside_solar"],
              inside_pinned=False,changed=old!=alpha,old_material=mat,old_construction=con,
              material=mat,construction=con,material_users=affected,changed_surfaces=[])
    if old==alpha:
        return view
    new_m,new_c=ed.mint("Outer"),ed.mint("Roof")
    idx=D._MAT_INDEX[kind]
    items=[("solar_absorptance",idx,alpha)]
    if row["inside_solar"] is not None and not row["inside_explicit"]:
        # 26.2 inherits the outside value if the reverse-face field is blank.
        items.append((_INNER,idx+3,old))
        view["inside_pinned"]=True
    ed.clone(kind,mat,new_m,items)
    ed.clone("construction",con,new_c,[("outside_layer",2,new_m)])
    ed.change(M._MAIN,roof,"construction_name",3,new_c)
    view.update(material=new_m,construction=new_c,changed_surfaces=[roof])
    return view


def _temperature_change(ed,desc,heat,cool):
    heat,cool=_finite(heat,"供暖设定"),_finite(cool,"制冷设定")
    if heat>=cool:
        raise ValueError("供暖设定必须低于制冷设定。")
    ctrl=desc["thermostat"]
    if not ctrl["supported"]:
        raise ValueError(ctrl["reason"])
    view=dict(old_heat=ctrl["heat"],old_cool=ctrl["cool"],heat=heat,cool=cool,zones=ctrl["zones"],changes=[])
    fresh={}
    for target in ctrl["targets"]:
        for i,(side,v) in enumerate((("heat",heat),("cool",cool))):
            if ctrl[side]==v:
                continue
            limits=target["limits"][i]
            if (limits["lower"] is not None and v<limits["lower"] or
                    limits["upper"] is not None and v>limits["upper"] or limits["discrete"] and not v.is_integer()):
                raise ValueError("设定值超出原 ScheduleTypeLimits 限制。")
            previous=target[side+"ing_schedule"]
            key=(side,previous)
            if key not in fresh:
                name=ed.mint("Heat" if i==0 else "Cool")
                attrs={"hourly_value":v}
                if limits["name"]:
                    attrs["schedule_type_limits_name"]=limits["name"]
                ed.add("Schedule:Constant",name,[name,limits["name"],v],attrs)
                fresh[key]=name
            ed.change(M._DUAL,target["name"],_TEMP[i],i+2,fresh[key])
            view["changes"].append(dict(name=target["name"],field=_TEMP[i],before=previous,after=fresh[key]))
    view["changed"]=bool(view["changes"])
    return view


def _step_change(ed,desc,minutes):
    step=desc["step"]
    if type(minutes) is not int or minutes not in _STEP:
        raise ValueError("请选择能整除 60 的正整数分钟步长。")
    if minutes!=step["minutes"]:
        if not step["supported"]:
            raise ValueError(step["reason"])
        key=ed.m.one("timestep")[0]
        ed.change("timestep",key,"number_of_timesteps_per_hour",1,60//minutes)
    return dict(old_minutes=step["minutes"],minutes=minutes,changed=minutes!=step["minutes"])


def _outputs(ed,desc,maps,extra):
    if not isinstance(extra,list):
        raise ValueError("extra 必须是观测项列表。")
    catalog={r["variable"]:r for r in desc["variables"]}
    grouped=defaultdict(list)
    for row in extra:
        if not isinstance(row,dict) or set(row)!={"object","variable","frequency"} or not all(
                isinstance(x,str) for x in row.values()):
            raise ValueError("每条观测须填写对象、英文变量名和保存频率。")
        var,obj,freq=row["variable"],row["object"],row["frequency"]
        item=catalog.get(var)
        if not item or freq not in item["frequencies"]:
            raise ValueError("不支持该变量或保存频率。")
        keys=maps[item["scope"]]
        if obj=="*" and not item["wildcard"] or obj!="*" and obj not in keys:
            raise ValueError("观测对象须使用与该变量对应的原名，且能确定实际取值键。")
        grouped[var,freq].append(obj)
    prior=defaultdict(list)
    for row in desc["existing"]:
        prior[row["variable"].casefold(),row["frequency"].casefold()].append(row)
    added,skipped=[],[]
    for (var,freq),choices in grouped.items():
        scope=catalog[var]["scope"]
        keys=maps[scope]
        source=prior[var.casefold(),freq.casefold()]
        all_keys={k.casefold() for k in keys.values()}
        old=set()
        conditional=set()
        for s in source:
            key=s["object"]
            if key!="*" and not _literal(key):
                raise ValueError("原输出可能使用正则匹配，无法证明该变量与频率不重叠。")
            (conditional if s["schedule"] else old).add(key.casefold())
        seen=set()

        def report(obj,key,reason):
            return dict(object=obj,key=key,variable=var,frequency=freq,reason=reason)
        def add(obj,key):
            k=key.casefold()
            if "*" in old or k in old:
                skipped.append(report(obj,key,"原件已有同频请求"))
                return
            if "*" in seen or k in seen:
                skipped.append(report(obj,key,"本次其他请求已包含"))
                return
            if "*" in conditional or k in conditional or key=="*" and conditional:
                raise ValueError("原请求带输出日程，与不分时请求重叠，不能当作完整同频记录或重复添加。")
            if key=="*" and old:
                raise ValueError("原件已有部分设备输出，模板键无法唯一核对，未追加通配。")
            ed.add("Output:Variable",ed.mint("Output"),[key,var,freq],
                   dict(key_value=key,variable_name=var,reporting_frequency=freq))
            seen.add(k)
            added.append(report(obj,key,"新增同频请求"))
        if "*" in choices:
            if "*" in old:
                skipped.append(report("*","*","原件已有同频通配"))
            elif all_keys<=old and "*" not in all_keys:
                skipped.append(report("*","*","原件已逐项覆盖全部可选对象"))
            elif old or scope=="surface":
                # Keep original declarations. Limit surface selection to the displayed
                # detailed surfaces, never silently request shading or unlisted keys.
                for key in keys.values():
                    add("*",key)
            else:
                add("*","*")
            consumed=False
            for obj in choices:
                if obj=="*" and not consumed:
                    consumed=True
                else:
                    skipped.append(report(obj,keys.get(obj,"*"),"本次通配已包含"))
        else:
            for obj in choices:
                add(obj,keys[obj])
    return added,skipped


def _verify(ed,out,filename,info,desc,summary):
    """Check only the requested semantic deltas, including retained native controls."""
    if out==ed.src:
        return
    mm,other,new,_=_context(out,filename)
    if other["version"]!=info["version"] or other["format"]!=info["format"]:
        raise ValueError("版本或格式发生意外变化。")
    for k in ("zones","spaces","floors","weather","external_references"):
        if other[k]!=info[k]:
            raise ValueError("复核热区、湿度目标、外部引用或几何失败。")
    sim=dict(info["simulation"])
    step=summary["step"]
    if step:
        sim.update(step_minutes=step["minutes"],steps_per_hour=60//step["minutes"])
    if other["simulation"]!=sim:
        raise ValueError("求解步长或时段复核失败。")
    heat=summary["thermostat"]
    if heat and heat["changed"]:
        orig=desc["thermostat"]
        final=new["thermostat"]
        if (not final["supported"] or final["zones"]!=orig["zones"] or
                (final["heat"],final["cool"])!=(heat["heat"],heat["cool"])):
            raise ValueError("修改后的双设定点或覆盖范围与请求不符。")
    elif other["controls"]!=info["controls"]:
        raise ValueError("未选温控发生改变。")
    roof=summary["roof"]
    if roof and roof["changed"]:
        changed=[{**x,"construction":roof["construction"]} if x["name"]==roof["name"] else x
                 for x in info["surfaces"]]
        r=next((x for x in new["roofs"] if x["name"]==roof["name"]),{})
        if (not r.get("supported") or r["material"]!=roof["material"] or
                r["solar"]!=roof["solar"] or r["inside_solar"]!=roof["inside_solar"] or
                roof["inside_pinned"] and not r["inside_explicit"]):
            raise ValueError("屋面吸收率或背面保护复核失败。")
        before=next(x["layers"] for x in info["constructions"] if x["name"]==roof["old_construction"])
        after=next(x["layers"] for x in other["constructions"] if x["name"]==roof["construction"])
        if after!=[roof["material"]]+before[1:]:
            raise ValueError("屋面层序复核失败。")
    else:
        changed=info["surfaces"]
    if changed!=other["surfaces"]:
        raise ValueError("检测到额外的表面变化。")
    expected=desc["existing"]+[dict(object=r["key"],variable=r["variable"],frequency=r["frequency"],schedule=None)
                                for r in summary["added"]]
    if expected!=new["existing"]:
        raise ValueError("实际输出声明与预期不符。")
    if ed.idf:
        allowed={(ed.m.ids[M._MAIN,roof["name"]],3)} if roof and roof["changed"] else set()
        if step and step["changed"]:
            allowed.add((ed.m.ids["timestep",""],1))
        if heat:
            allowed.update((ed.m.ids[M._DUAL,c["name"]],2+_TEMP.index(c["field"])) for c in heat["changes"])
        if len(mm.rows)!=len(ed.m.rows)+len(ed.rows):
            raise ValueError("IDF 对象数量异常。")
        for i,((row,_),(other_row,_)) in enumerate(zip(ed.m.rows,mm.rows)):
            if len(row)!=len(other_row) or any(a!=b and (i,j) not in allowed for j,(a,b) in enumerate(zip(row,other_row))):
                raise ValueError("IDF 非目标字段发生变化。")
    else:
        # All original values in all groups except the listed references and step
        # must remain equal. The token editor also keeps their original spellings.
        allowed=defaultdict(set)
        if roof and roof["changed"]:
            allowed[ed._group(M._MAIN),roof["name"]].add("construction_name")
        if heat:
            for c in heat["changes"]:
                allowed[ed._group(M._DUAL),c["name"]].add(c["field"])
        if step and step["changed"]:
            allowed[ed._group("timestep"),ed.m.one("timestep")[0]].add("number_of_timesteps_per_hour")
        for k,group in ed.m.raw.items():
            for name,o in group.items():
                ignored=allowed.get((k,name),set())
                now=mm.raw[k][name]
                if o.keys()!=now.keys() or any(o[t]!=now[t] for t in o.keys()-ignored):
                    raise ValueError("epJSON 非目标字段发生变化。")


def prepare(data: bytes, filename: str, options: dict) -> dict:
    """Build and verify an in-memory draft, without submitting or running anything."""
    if not isinstance(options,dict) or options.keys()-{"roof","solar","heat","cool","step_minutes","extra"}:
        raise ValueError("无法识别的输入准备选项。")
    if ("roof" in options)!=("solar" in options) or ("heat" in options)!=("cool" in options):
        raise ValueError("屋面与吸收率、供暖与制冷设定须分别成对提供。")
    m,info,desc,maps=_context(data,filename)
    if not desc["supported"] and (options.keys()-{"extra"} or options.get("extra")):
        raise ValueError(desc["reason"])
    ed=_Edits(m,data)
    roof=_roof_change(ed,desc,info,options["roof"],options["solar"]) if "roof" in options else None
    heat=_temperature_change(ed,desc,options["heat"],options["cool"]) if "heat" in options else None
    step=_step_change(ed,desc,options["step_minutes"]) if "step_minutes" in options else None
    added,skipped=_outputs(ed,desc,maps,options.get("extra",[]))
    out=ed.finish()
    digest=_sha(out)
    warnings=desc["warnings"]+desc["limitations"]
    if roof and roof["inside_pinned"]:
        warnings.append("已将原外层材料背面的默认吸收率写为明确数值，防止其随正面变化。")
    if roof and roof["changed"] and len(roof["material_users"])>1:
        warnings.append("原外层材料有多个面在用。只为所选屋面复制构造与外层。")
    if step and step["changed"]:
        warnings.append("求解步长改变，原有 Timestep 输出将按新步长记录。")
    summary=dict(source_sha256=desc["sha256"],sha256=digest,filename="draft-"+digest[:16]+
                 (".idf" if m.fmt=="IDF" else ".epJSON"),size_bytes=len(out),format=m.fmt,version=desc["version"],
                 changed=out!=data,roof=roof,thermostat=heat,step=step,added=added,skipped=skipped,
                 warnings=warnings,external_count=desc["external_count"])
    _verify(ed,out,filename,info,desc,summary)
    return {"bytes":out,"summary":summary}
