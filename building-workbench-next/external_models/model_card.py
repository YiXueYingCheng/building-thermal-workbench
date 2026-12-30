"""A projection of an explicit model, without opening a result database."""
from pathlib import Path
from .catalog import Problem,key,changed
from .g59b_model import parse_model

def card(w,q):
    if set(q)=={'project','version'}:
        v=w.versions.read(q['project'],q['version'])
        m=parse_model(w.versions.contents(v),v['input_name'])
    else:
        if set(q)=={'example'} and q['example'] in w.case_names:
            slug,digest,_=w.case_names[q['example']]
            c=w._scan(slug,w.folders[slug][0],False)
            src=next((e for e in c.inputs if e.digest()==digest),None)
        elif set(q)=={'id'}:
            reg=w.store.rows().get(q['id'])
            if not reg or not reg['identity']['model']:raise Problem('此登记没有模型。')
            x=reg['identity']
            path=Path(x['folder'])
            slug=w.folder_id(path) or 'reg-'+key(str(path))[:20]
            c=w._scan(slug,path)
            src=c.byname.get(x['model'].casefold())
            if src and (src.name!=x['model'] or src.digest()!=x['input_sha'] or src not in c.inputs):raise changed()
        elif set(q)=={'scope','rev','model'}:
            c,src,_=w.only(q)
        else:raise Problem('请先选择原始模型或已保存方案。')
        if not src:raise changed()
        m=w._model(c,src)
    names=('name','kind','is_opening','boundary','parent','normal','vertices')
    # Interior surfaces are never projected by the full-building axonometric view.
    faces=[{k:s.get(k) for k in names} for s in m['surfaces'] if s.get('is_opening') or
           str(s.get('boundary','')).lower() not in ('surface','zone')]
    return dict(sha=m['sha256'],format=m['format'],floors=len(m['floors']),zones=len(m['zones']),
                roofs=sum(str(x['kind']).lower()=='roof' and str(x['boundary']).lower()=='outdoors' for x in faces),
                openings=sum(bool(x['is_opening']) for x in faces),surfaces=faces)

