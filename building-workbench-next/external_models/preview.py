"""Validate a single in-memory export and compare the enclosing model once more."""
from __future__ import annotations
import math
from .catalog import Problem, changed, sha
from .g59b_model import parse_model
from .g59b_draft import preview_roof,export_roof

def preview(entry,model,q):
    try:
        alpha=float(q["solar"])
        if not math.isfinite(alpha) or not 0<=alpha<=1:raise ValueError
    except (TypeError,KeyError,ValueError,OverflowError):
        raise Problem("太阳吸收率应为 0 至 1 之间的数。")
    roof=q.get("roof","")
    if not roof:raise Problem("请选择模型中实际存在的室外屋面。")
    original=entry.small()
    if sha(original)!=entry.digest():raise changed()
    out=preview_roof(original,entry.file.name,roof,alpha)
    draft=export_roof(original,entry.file.name,roof,alpha,expected_sha256=out["sha256"])
    if sha(draft)!=out["sha256"] or out["source_sha256"]!=entry.digest():raise changed()
    rebuilt=parse_model(draft,out["filename"])
    unchanged=[]
    for k in ("zones","spaces","floors","controls","weather","simulation","external_references","schedules"):
        if model.get(k)!=rebuilt.get(k):
            raise Problem("预览中有额外的输入变化，已阻止导出。")
        unchanged.append(k)
    for k in ("materials","constructions"):
        after={m["name"]:m for m in rebuilt[k]}
        if any(m!=after.get(m["name"]) for m in model[k]):
            raise Problem("原构造或材料被修改，已阻止导出。")
    faces={f["name"]:f for f in rebuilt["surfaces"]}
    others=[f for f in model["surfaces"] if f["name"]!=roof]
    if any(f!=faces.get(f["name"]) for f in others):
        raise Problem("其他构件发生变动，已阻止导出。")
    out.update(unchanged=unchanged,other_surfaces=len(others),others_verified=True,
               history_of_draft=False,executed=False)
    return {"bytes":draft,"filename":out["filename"],"summary":out}
