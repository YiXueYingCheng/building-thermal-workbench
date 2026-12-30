"""G59B. Preview and export one opaque roof change in memory, never run the result."""
from __future__ import annotations

import codecs
import hashlib
import json
import re
from decimal import Decimal

if __package__:
    from . import g59b_model as model
else:
    import g59b_model as model

__all__ = ["preview_roof", "export_roof"]
_MAT_INDEX = {"material": 8, "material:nomass": 5}
_MAIN = model._MAIN


def _sha(blob):
    return hashlib.sha256(blob).hexdigest()


def _plan(m, info, roof):
    if not isinstance(roof, str) or not roof.strip():
        raise ValueError("请指定一个不透明外屋面原名")
    face = next((s for s in info["surfaces"] if s["name"] == roof), None)
    if (not face or face["is_opening"] or model._s(face["kind"]).lower() != "roof"
            or model._s(face["boundary"]).lower() != "outdoors" or not face["vertices"]
            or not face["net_area_m2"]):
        raise ValueError("仅支持可定位、具有不透明净面积的 Outdoors 屋面，请按原名选择")
    name, c = m.find("construction", face["construction"])
    if not name:
        raise ValueError("仅支持按层声明的常规 Construction 屋面")
    layers = next(x["layers"] for x in info["constructions"] if x["name"] == name)
    if not layers or not all(layers) or any(re.fullmatch("layer_[0-9]+", k) and
            not re.fullmatch(r"layer_([2-9]|10)", k) and v for k, v in c.items()):
        raise ValueError("构造层序有缺口或无法确认")
    types = {a["name"]: a["type"].lower() for a in info["materials"]}
    if any(types.get(x) not in (*_MAT_INDEX, "material:airgap") for x in layers) or types.get(layers[0]) not in _MAT_INDEX:
        raise ValueError("仅支持可核实的普通不透明层，外层须为 Material 或 Material:NoMass")
    mat, k = layers[0], types[layers[0]]
    material = m.find(k,mat)[1]
    old = model._num(material.get("solar_absorptance"))
    if old is None or not 0 <= old <= 1:
        raise ValueError("原外层太阳吸收率未明示或无效，不能直接给出修改前后对照")
    # A clone would not inherit a sidecar or runtime override keyed to the old name.
    sensitive = {s.casefold() for s in (mat, name, roof)}
    for typ in m.records:
        if typ.startswith(("materialproperty:", "surfaceproperty:otherside", "surfacecontrol:")):
            for key,o in m.group(typ):
                args = (m.rows[m.ids[typ,key]][0][1:] if m.fmt=="IDF" else [key,*o.values()])
                if any(model._s(a).casefold() in sensitive for a in args):
                    raise ValueError("该面、构造或外层有关联属性，不能保证复制后仍保持作用")
    for _,o in m.group(model._EMS):
        target = model._s(o.get("actuated_component_unique_name")).casefold()
        comp = model._s(o.get("actuated_component_type")).lower()
        action = model._s(o.get("actuated_component_control_type")).lower()
        if target in sensitive and any(x in comp+" "+action for x in ("material","construction","absorpt")):
            raise ValueError("发现影响所选屋面或外层的 EMS 执行器，不能保证独立修改")
    return face, name, mat, k, old, layers


def _idf(m, data, roof, con, mat, kind, new_c, new_m, alpha):
    if re.search(r"^[ \t]*[#$]",m.txt,re.M) or any("末尾 IDF" in x or "片段" in x for x in m.warnings):
        raise ValueError("IDF 有宏指令或未闭合片段，不能导出草案")
    def clone(k, name, idx, value, copy_name):
        _, spans = m.rows[m.ids[k, name]]
        if len(spans) <= idx:
            raise ValueError("无法定位 IDF 修改字段")
        fields = [m.txt[a:b] for a,b in spans]
        fields[1], fields[idx] = copy_name, value
        return ", ".join(fields)+";"
    mat_text = clone(kind, mat, _MAT_INDEX[kind], repr(alpha), new_m)
    con_text = clone("construction", con, 2, new_m, new_c)
    _, spans = m.rows[m.ids[_MAIN, roof]]
    a, b = spans[3]
    nl = "\r\n" if "\r\n" in m.txt else "\n"
    out = m.txt[:a]+new_c+m.txt[b:]+nl+mat_text+nl+con_text+nl
    return (codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b"")+out.encode("utf-8")


def _epjson(m, roof, con, mat, kind, new_c, new_m, alpha):
    db = m.raw
    mats = db[m.types[kind]]
    cons = db[m.types["construction"]]
    mats[new_m] = {**mats[mat], "solar_absorptance": alpha}
    cons[new_c] = {**cons[con], "outside_layer": new_m}
    db[m.types[_MAIN]][roof]["construction_name"] = new_c
    payload = json.dumps(db, ensure_ascii=False, allow_nan=False, separators=(",",":")).encode()
    # Prevent e.g. unrelated high-precision numbers from being rounded in a rewrite.
    before = json.loads(m.txt, parse_float=Decimal)
    after = json.loads(payload, parse_float=Decimal)
    del after[m.types[kind]][new_m], after[m.types["construction"]][new_c]
    after[m.types[_MAIN]][roof]["construction_name"] = before[m.types[_MAIN]][roof]["construction_name"]
    if before != after:
        raise ValueError("格式转换会改变其他字段，请保留原件")
    return payload


def _build(data, filename, roof, alpha):
    if type(alpha) not in (int,float) or model._num(alpha) is None or not 0 <= alpha <= 1:
        raise ValueError("太阳吸收率须为 0 到 1 的有限数值")
    alpha = float(alpha)
    m = model._Model(data,filename)
    info = model.parse_model(data,filename)
    face, con, mat, kind, old, layers = _plan(m,info,roof)
    dependent = [x["name"] for x in info["constructions"] if mat in x["layers"]]
    used = set(dependent)
    consumers = [s["name"] for s in info["surfaces"] if s["construction"] in used]
    siblings = [s["name"] for s in info["surfaces"] if s["construction"] == con]
    warns = ["仅导出模型文本，未校验可运行性，不随附气象、外部日程或插件。"]
    if info["external_references"]:
        warns.append("原外部引用按原文保留，可能含本机路径或代码引用。请勿直接运行或转发未审查的文件。")
    if model._s(face["sun"]).lower() != "sunexposed":
        warns.append("该面未明确标为 SunExposed，不能推断吸收率改变后的受照效果。")
    changed = old != alpha
    if changed:
        suffix = _sha(data)[:12]+"_"+_sha(roof.encode())[:12]
        new_m = "G59B_Outer_"+suffix
        new_c = "G59B_Roof_"+suffix
        if any(new_m.casefold() in group or new_c.casefold() in group for group in m.records.values()):
            raise ValueError("草案对象名冲突，未替换已有对象")
        if len(dependent)>1 or len(consumers)>1:
            warns.append("原外层或构造存在共用，已为所选屋面单独复制构造与外层，其他引用保持原样。")
        if m.fmt == "IDF":
            out = _idf(m,data,roof,con,mat,kind,new_c,new_m,alpha)
        else:
            out = _epjson(m,roof,con,mat,kind,new_c,new_m,alpha)
        rebuilt = model.parse_model(out,filename)
        original_faces = [{**s,"construction":new_c} if s["name"] == roof else s for s in info["surfaces"]]
        new_layers = next((x["layers"] for x in rebuilt["constructions"] if x["name"]==new_c),None)
        new_alpha = next((x["solar_absorptance"] for x in rebuilt["materials"] if x["name"]==new_m),None)
        if (rebuilt["surfaces"]!=original_faces or new_layers != [new_m]+layers[1:] or new_alpha != alpha
                or any(rebuilt[key]!=info[key] for key in ("zones","controls","simulation","external_references"))):
            raise ValueError("复读草案时发现不符合预期的改动，拒绝导出")
    else:
        new_c, new_m, out = con, mat, data
        warns.append("吸收率与原值相同，返回原件字节，不新增对象。")
    digest = _sha(out)
    preview = dict(format=info["format"], source_sha256=info["sha256"], sha256=digest,
                   filename="roof-"+digest[:16]+(".idf" if m.fmt=="IDF" else ".epJSON"),
                   size_bytes=len(out), roof=roof, zone=face["zone"], net_area_m2=face["net_area_m2"],
                   old_alpha=old, alpha=alpha, changed=changed,
                   old_construction=con, old_material=mat, construction=new_c, material=new_m,
                   shared_constructions=dependent, construction_users=siblings, material_users=consumers,
                   changed_surfaces=[roof] if changed else [], external_count=len(info["external_references"]),
                   warnings=warns, source_warnings=info["warnings"])
    return preview, out


def preview_roof(data: bytes, filename: str, roof: str, alpha: float) -> dict:
    """Inspect the proposed change. Alpha is solar absorptance, not reflectance."""
    return _build(data, filename, roof, alpha)[0]


def export_roof(data: bytes, filename: str, roof: str, alpha: float, *, expected_sha256: str) -> bytes:
    """Return exactly the previewed bytes. Caller supplies preview['sha256']."""
    if not isinstance(expected_sha256,str) or not re.fullmatch("[0-9a-f]{64}", expected_sha256):
        raise ValueError("需要先预览并提供草案完整摘要")
    view, out = _build(data, filename, roof, alpha)
    if expected_sha256 != view["sha256"]:
        raise ValueError("草案与预览不一致，请重新预览")
    return out
