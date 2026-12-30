import {esc, num, opt} from './view.js'

// The model supplies world coordinates, opening parents and floor assignments.
// Keep declaration objects untouched. Zone and surface names may coincide.
const norm = x => String(x ?? '').trim().toLowerCase()
const finite = Number.isFinite
const list = x => Array.isArray(x) ? x : []
const valid = (v, n=3) => Array.isArray(v) && v.length>=3 &&
  v.every(p=>Array.isArray(p) && p.length>=n && p.slice(0,n).every(finite))
const fmt = (n, unit='', d=2) => finite(n) ? num(n,d)+(unit?' '+unit:'') : '—'
const label = (title, value) => `<dl><dt>${esc(title)}</dt><dd>${esc(value??'—')}</dd></dl>`
const note = text => `<p class="gv-note">${esc(text)}</p>`
const empty = text => `<div class="gv-empty" role="status">${esc(text)}</div>`
const idMap = rows => new Map(rows.map(row=>[norm(row.name), row]))
const groups = {zone:'热区', wall:'外墙', roof:'屋面', opening:'门窗及开口', floor:'地板', ceiling:'顶棚', other:'内墙及其他面'}
const kinds = new Map(Object.entries({wall:'墙体', floor:'地板', roof:'屋面', ceiling:'顶棚', door:'门',
  glassdoor:'玻璃门', window:'窗', tubulardaylightdome:'采光罩', tubulardaylightdiffuser:'采光散光器'}))
const boundaries = new Map(Object.entries({outdoors:'室外', surface:'相邻表面', zone:'相邻热区',
  adiabatic:'绝热', foundation:'地基', ground:'接地'}))
const views = {iso:'轴测图', plan:'平面图', elevation:'立面图'}
const dirs = ['北','东北','东','东南','南','西南','西','西北']
const direction = az => finite(az) ? dirs[(Math.round(az/45)%8+8)%8] : ''
const levelText = floor => floor==null?'楼层待核实':floor+' 层'
const outdoor = s => norm(s.boundary)==='outdoors'
const isZone = r => r?.group==='zone'
const zoneName = r => isZone(r) ? r.name : r?.zone
const typeName = r => isZone(r) ? '热区' : (kinds.get(norm(r.kind)) || r.kind || '表面')
function faceText(r) {
  const d=direction(r.azimuth_deg)
  if(!d)return typeName(r)
  return norm(r.kind)==='wall'?d+'墙':d+'向'+typeName(r)
}
function category(s) {
  if(s.is_opening) return 'opening'
  const k=norm(s.kind)
  if(k==='floor'||k==='ceiling') return k
  if(outdoor(s) && (k==='wall'||k==='roof')) return k
  return 'other'
}
function indexModel(m) {
  const zones=list(m.zones).map((z,i)=>({...z,id:'z'+i,group:'zone',floor:z.floor??null}))
  const faces=list(m.surfaces).map((s,i)=>({...s,id:'s'+i,group:category(s),floor:s.floor??null}))
  const rows=zones.concat(faces), byId=new Map(rows.map(r=>[r.id,r]))
  const surface=idMap(faces), zone=idMap(zones), openings=new Map()
  for(const s of faces) {
    if(!s.is_opening) continue
    const id=surface.get(norm(s.parent))?.id
    if(!id) continue
    if(!openings.has(id)) openings.set(id,[])
    openings.get(id).push(s)
  }
  const floors=[...new Set(rows.map(r=>r.floor))].sort((a,b)=>(a??Infinity)-(b??Infinity))
  const levels=new Map(list(m.floors).map(f=>[f.index,f.elevation_m]))
  const schedules=list(m.schedules)
  return {m, zones, faces, rows, floors, levels, byId,
    con:idMap(list(m.constructions)), material:idMap(list(m.materials)),
    schedules, schedule:idMap(schedules),
    face:name=>surface.get(norm(name)), zone:name=>zone.get(norm(name)),
    host:r=>r?.is_opening?surface.get(norm(r.parent)):r,
    children:r=>openings.get(r?.id)||[]}
}

// Orthographic projection. Depth increases towards the viewer.
const rad = deg => deg*Math.PI/180
const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
const cross = (a,b,c) => (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
const towards = (a,b,k) => a.map((x,i)=>x+(b[i]-x)*k)
function camera(az,sin) {
  const x=Math.sin(rad(az)), y=Math.cos(rad(az)), cos=Math.sqrt(1-sin*sin)
  const right=[-y,x,0], down=[x*sin,y*sin,-cos], eye=[x*cos,y*cos,sin]
  return {eye,north:[right[1],down[1]],project:p=>[dot(p,right),dot(p,down),dot(p,eye)]}
}
function bounds(points) {
  let l=Infinity,t=Infinity,r=-Infinity,b=-Infinity
  for(const [x,y] of points){l=Math.min(l,x);r=Math.max(r,x);t=Math.min(t,y);b=Math.max(b,y)}
  return {l,t,r,b,w:r-l,h:b-t}
}
function fit(points) {
  const {l,t,w,h}=bounds(points)
  const scale=Math.min(w>1e-8?500/w:Infinity,h>1e-8?306/h:Infinity)
  if(!finite(scale)) return null
  return ([x,y,z])=>[320+(x-l-w/2)*scale,192+(y-t-h/2)*scale,z??0]
}
const f = n => +n.toFixed(3)
const xy = ([x,y]) => f(x)+','+f(y)
const poly = (p,c='gv-shape')=>`<polygon points="${p.map(xy).join(' ')}" class="${c}"/>`
const line = (a,b,c)=>`<path class="${c}" d="M${xy(a)} L${xy(b)}"/>`
const textAt = (x,y,v,c)=>`<text x="${f(x)}" y="${f(y)}" class="${c}">${esc(v)}</text>`
function compass([dx,dy]) {
  const a=f(Math.atan2(dx,-dy)*180/Math.PI)
  return `<g transform="translate(36 40)"><circle r="20" fill="#fff" stroke="#d1ded6"/>
    <g transform="rotate(${a})"><path fill="#245947" d="M0 -15 L7 11 0 6 -7 11Z"/>
    <path fill="#88ae9e" d="M0 -15 L0 6 -7 11Z"/></g>${textAt(0,35,'北','gv-north')}</g>`
}
function dimension(box,width,height) {
  const {l,t,r,b}=box
  return `<g class="gv-dim">
    <path d="M${f(l)} ${f(b+10)}v14m0 -7H${f(r)}m0 -7v14 M${f(r+10)} ${f(t)}h14m-7 0V${f(b)}m-7 0h14"/>
    ${textAt((l+r)/2,b+36,fmt(width,'m',3),'gv-measure')}
    <g transform="translate(${f(r+36)} ${f((t+b)/2)}) rotate(-90)">${textAt(0,0,fmt(height,'m',3),'gv-measure')}</g>
  </g>`
}
function pick(row,active,cl,art) {
  const desc=[levelText(row.floor),faceText(row),row.name,row.zone].filter(Boolean).join(' · ')
  return `<g class="gv-pick ${cl}${active?' gv-on':''}" data-gv-id="${row.id}" role="button" tabindex="${active?0:-1}"
    aria-pressed="${active}" aria-label="${esc(desc)}"><title>${esc(desc)}</title>${art}</g>`
}
function svg(label,body) {
  return `<svg class="gv-drawing" viewBox="0 0 640 410" role="group" aria-label="${esc(label)}">${body}</svg>`
}
function inside(p,polygon) {
  let hit=false
  for(let i=0,j=polygon.length-1;i<polygon.length;j=i++){
    const [x,y]=polygon[i],[a,b]=polygon[j]
    if((y>p[1])!==(b>p[1]) && p[0]<x+(a-x)*(p[1]-y)/(b-y)) hit=!hit
  }
  return hit
}
// Safe text location for L-shaped rooms. Suppress labels when there is no room.
function floorLabel(p,row,on,dense) {
  const {l,t,w,h}=bounds(p)
  const full=String(row.name??''), font=dense?13:16
  const size=Array.from(full).reduce((s,ch)=>s+(ch.charCodeAt(0)>255?1:.58),0)*font
  if(!full||w<size+8||h<font+5)return ''
  const area=isZone(row)?row.floor_area_m2??row.projected_area_m2:row.net_area_m2
  const offsets=[[.5,.5],[.5,.25],[.5,.75],[.25,.5],[.75,.5]]
  for(const extra of [true,false]){
    if(extra && (!finite(area)||h<48||w<87||dense))continue
    const hw=extra?Math.max(size/2,39):size/2,hh=extra?22:font/2+2
    for(const [u,v] of offsets){
      const x=l+w*u,y=t+h*v
      if(![-hw,0,hw].every(a=>[-hh,0,hh].every(b=>inside([x+a,y+b],p))))continue
      const cl='gv-plan-name'+(dense?' gv-small':'')+(on?' gv-bright':'')
      return textAt(x,y+(extra?-5:5),full,cl)+(extra?textAt(x,y+16,fmt(area,'m²'),'gv-area'+(on?' gv-bright':'')):'')
    }
  }
  return ''
}
function pointSpan(p) {
  const {w,h}=bounds(p),i=w>h?0:1
  let a=p[0],b=p[0]
  for(const q of p){if(q[i]<a[i])a=q;if(q[i]>b[i])b=q}
  return [a,b]
}
const openingClass = s => norm(s.kind).includes('door')?'gv-door':'gv-glass'
function plan(model,row) {
  const zones=model.zones.filter(z=>z.floor===row.floor)
  const faces=model.faces.filter(r=>r.floor===row.floor && valid(r.vertices))
  const ground=zones.flatMap(z=>list(z.polygons).filter(p=>valid(p,2)).map(v=>({z,v})))
  const top=([x,y])=>[x,-y]
  const pts=ground.flatMap(a=>a.v).concat(faces.flatMap(r=>r.vertices)).map(top)
  const center=fit(pts)
  if(!center) return {art:empty('本层没有可定位的顶点，仍可按名称查看原声明。')}
  const P=p=>center(top(p))
  let art='',labels='',projected=false
  const host=model.host(row)
  const layer=host?.group, fill=['floor','ceiling','roof'].includes(layer)
  for(const {z,v} of ground){
    const p=v.map(P),on=z.id===row.id
    projected ||= on
    art+=pick(z,on,'gv-room',poly(p))
    if(!fill) labels+=floorLabel(p,z,on,zones.length>8)
  }
  const ordered=faces.slice().sort((a,b)=>Number(a.id===row.id)-Number(b.id===row.id))
  for(const s of ordered) {
    if(s.is_opening || !['ceiling','floor','roof'].includes(s.group) || s.group!==layer)continue
    const on=s.id===row.id
    projected ||= on
    const p=s.vertices.map(P)
    art+=pick(s,on,'gv-cap',poly(p))
    if(!model.children(s).length)labels+=floorLabel(p,s,on,zones.length>8)
  }
  for(const s of ordered.filter(s=>!s.is_opening).concat(ordered.filter(s=>s.is_opening))){
    if(!s.is_opening && ['floor','ceiling','roof'].includes(s.group))continue
    const p=s.vertices.map(P),[a,b]=pointSpan(p)
    if(Math.hypot(a[0]-b[0],a[1]-b[1])<.05)continue
    const sloped=p.some(q=>Math.abs(cross(a,b,q))>Math.hypot(a[0]-b[0],a[1]-b[1])*.5)
    const cl=s.is_opening?openingClass(s):outdoor(s)?'gv-outer':'gv-inner'
    const on=s.id===row.id
    projected ||= on
    art+=pick(s,on,cl,sloped?poly(p):line(a,b,'gv-hit')+line(a,b,'gv-edge'))
  }
  const box=bounds(pts)
  const dims=box.w>0&&box.h>0?dimension(bounds(pts.map(center)),box.w,box.h):''
  return {art:svg('楼层平面图',compass([0,-1])+art+labels+dims), projected,
    hint:'北向上 · '+levelText(row.floor)+(fill?' · '+typeName(host)+'投影':'')+' · 外包尺寸'}
}

// Store each opening with its host. Paint overlapping polygons back to front
// using their planes in (screen x, screen y, depth), then draw the openings
// before moving to the next face. A centroid sort alone fails in recesses.
function depthPlane(p) {
  const a=p[0]
  for(let i=2;i<p.length;i++){
    const b=p[i-1],c=p[i],det=cross(a,b,c)
    if(Math.abs(det)<1e-8)continue
    const u=((b[2]-a[2])*(c[1]-a[1])-(c[2]-a[2])*(b[1]-a[1]))/det
    const v=((c[2]-a[2])*(b[0]-a[0])-(b[2]-a[2])*(c[0]-a[0]))/det
    return ([x,y])=>a[2]+(x-a[0])*u+(y-a[1])*v
  }
}
function compareDepth(a,b) {
  if(a.r<=b.l || b.r<=a.l || a.b<=b.t || b.b<=a.t) return 0
  if(a.max<b.min) return -1
  if(b.max<a.min) return 1
  const diff=p=>a.depth(p)-b.depth(p)
  for(const p of a.p)if(inside(p,b.p) && Math.abs(diff(p))>1e-7)return diff(p)
  for(const p of b.p)if(inside(p,a.p) && Math.abs(diff(p))>1e-7)return diff(p)
  // Crossed strips can overlap without either containing a vertex.
  for(let i=0;i<a.p.length;i++)for(let j=0;j<b.p.length;j++){
    const u=a.p[i],v=a.p[(i+1)%a.p.length],s=b.p[j],t=b.p[(j+1)%b.p.length]
    const m=cross(s,t,u),n=cross(s,t,v)
    if(m*n>=0 || cross(u,v,s)*cross(u,v,t)>=0)continue
    const d=diff(towards(u,v,m/(m-n)))
    if(Math.abs(d)>1e-7)return d
  }
  return 0
}
function paintOrder(faces) {
  const nodes=faces.map(f=>({...f,behind:[],seen:false})).sort((a,b)=>a.min-b.min)
  for(let i=0;i<nodes.length;i++)for(let j=0;j<i;j++){
    const a=nodes[i],b=nodes[j],d=compareDepth(a,b)
    if(d>0)a.behind.push(b)
    if(d<0)b.behind.push(a)
  }
  const result=[]
  function visit(node){
    if(node.seen)return
    node.seen=true
    node.behind.forEach(visit)
    result.push(node)
  }
  nodes.forEach(visit)
  return result
}
// A face may be front-facing yet fully covered by another wing of the building.
// Probe the projected polygon rather than assuming its centre falls inside it.
function exposed(p,nearer) {
  const {l,t,w,h}=bounds(p)
  const covers=nearer.filter(q=>q.r>l&&q.l<l+w&&q.b>t&&q.t<t+h)
  if(!covers.length)return true
  const clear=a=>inside(a,p)&&!covers.some(q=>inside(a,q.p))
  const mid=[l+w/2,t+h/2,0]
  if(clear(mid)||p.some(a=>clear(towards(a,mid,.02))))return true
  for(let i=1;i<6;i++)for(let j=1;j<6;j++)if(clear([l+i*w/6,t+j*h/6]))return true
  return false
}
function isSide(s) {
  return !isZone(s) && !!s && finite(s.azimuth_deg) && Math.abs(s.normal?.[2]??0)<.999
}
// Cards use the same world coordinates, clipping and plane order as the main view.
function previewShell(ordered,P,model,cam) {
  const frame=bounds(ordered.flatMap(r=>r.p))
  const {l,t,w,h}=frame
  if(!w||!h)return {}
  const pad=Math.max(w,h)*.072
  let body=''
  for(const {s,p} of ordered) {
    const shade=s.normal[1]*cam.eye[1]>s.normal[0]*cam.eye[0]
    const tone=s.normal[2]>.6?'mx-roof':shade?'mx-lit':'mx-shade'
    body+=poly(p,tone)
    for(const o of model.children(s)) {
      if(!valid(o.vertices))continue
      const op=o.vertices.map(P)
      if(depthPlane(op))body+=poly(op,norm(o.kind)==='door'?'mx-door':'mx-window')
    }
  }
  return {svg:`<svg class="xs-art" role="img" aria-label="根据模型外表面及实际门窗投影的轴测图" viewBox="${l-pad} ${t-pad} ${w+2*pad} ${h+2*pad}"><g stroke-linejoin="round">${body}</g></svg>`}
}
export function cardProjection(data,az=150){
  const model=indexModel({surfaces:data.surfaces})
  if(!model.faces.length)return ''
  return solid(model,null,{view:'iso',all:true,az,thumbnail:true}).svg||''
}
function solid(model,row,state) {
  const host=model.host(row),iso=state.view==='iso'
  const single=!iso && state.single && isSide(host)
  const az=iso?state.az:single?host.azimuth_deg:state.side
  const cam=camera(az,iso?.47:0)
  const parts=model.faces.filter(s=>!s.is_opening && valid(s.vertices) &&
    (single?s===host:state.all||s.floor===row.floor))
  const pts=parts.flatMap(s=>s.vertices).map(cam.project)
  const center=fit(pts)
  if(!center)return {art:empty('当前范围缺少可投影的主体面。可改看平面或按名称查找。')}
  const P=p=>center(cam.project(p))
  const sameZone=s=>isZone(row)&&norm(s.zone)===norm(row.name)
  const active=s=>s===row||sameZone(s)
  const draw=[]
  let unknown=0
  for(const s of parts){
    if(!single){
      const cutCap=!state.all && s.group==='ceiling'
      if(!cutCap && ['surface','zone'].includes(norm(s.boundary)))continue
      if(!Array.isArray(s.normal)){unknown++;continue}
      if(dot(s.normal,cam.eye)<=1e-5)continue
    }
    const p=s.vertices.map(P),depth=depthPlane(p)
    if(!depth)continue
    const z=p.map(q=>q[2])
    draw.push({s,p,depth,min:Math.min(...z),max:Math.max(...z),...bounds(p)})
  }
  if(!draw.length)return {art:empty(unknown?'外法向未核实，无法判断可见面。请改看平面图。':'这个方向没有可显示的表面，请转向或改看平面图。')}
  let body='',projected=false
  const ordered=paintOrder(draw)
  if(state.thumbnail)return previewShell(ordered,P,model,cam)
  for(const [i,{s,p}] of ordered.entries()){
    const cap=['roof','ceiling'].includes(s.group)
    const tone=!iso||s.normal[1]*cam.eye[1]>s.normal[0]*cam.eye[0]?'gv-lit':'gv-shade'
    const cl=cap?'gv-cap'+(s.group==='ceiling'?' gv-cut':''):tone
    body+=pick(s,active(s),cl,poly(p))
    projected ||= active(s) && exposed(p,ordered.slice(i+1))
    for(const o of model.children(s)){
      if(!valid(o.vertices))continue
      const w=o.vertices.map(P)
      if(!depthPlane(w))continue
      body+=pick(o,o===row,openingClass(o),poly(w))
      projected ||= o===row && exposed(w,ordered.slice(i+1))
    }
  }
  // Hidden sides and horizontal surfaces can still be located by a dashed
  // outline. It cannot receive clicks, so a window in front remains pickable.
  if(!projected){
    const hidden=isZone(row)?parts.filter(s=>sameZone(s)&&s.group==='floor'):[row]
    for(const s of hidden)if(valid(s.vertices)) body+=poly(s.vertices.map(P),'gv-ghost')
  }
  const box=bounds(pts)
  if(!iso)body+=dimension(bounds(pts.map(center)),box.w,box.h)
  const pos=single?'所选单面 · 正投影':(state.all?'整栋':levelText(row.floor))+' · 从'+direction(az)+'侧看'
  return {art:svg(views[state.view],(iso?compass(cam.north):'')+body),projected,
    hint:pos+(unknown?' · 已略去朝向不明的面':'')+(!iso?' · 投影尺寸':'')}
}

const materialFields=[
  ['thickness_m','厚度','mm',1000],['conductivity_w_mk','导热系数','W/(m·K)'],
  ['density_kg_m3','密度','kg/m³'],['specific_heat_j_kgk','比热容','J/(kg·K)'],
  ['resistance_m2k_w','热阻','m²·K/W'],['u_factor_w_m2k','传热系数','W/(m²·K)'],
  ['shgc','太阳得热系数'],['solar_absorptance','太阳吸收率'],
  ['thermal_absorptance','长波吸收率'],['visible_absorptance','可见光吸收率'],
  ['visible_transmittance','可见光透射率'],['solar_transmittance_normal','法向太阳透射率']
]
function detail(key,title,content,state) {
  return `<details data-gv-more="${key}"${state.open.includes(key)?' open':''}>
    <summary>${title}</summary>${content}</details>`
}
function materials(model,row,state) {
  const con=model.con.get(norm(row.construction)), layers=list(con?.layers)
  const head=`<div class="gv-line"><b>构造层序</b><small>${layers.length?'外侧 → 本热区':''}</small></div>
    <p class="gv-raw">${esc(row.construction||'未声明构造')}</p>`
  if(!layers.length)return head+note(con?con.type+' · 未解析成常规材料层。':'未能核实构造与材料层的对应关系。')
  return head+`<div class="gv-layers">${layers.map((name,i)=>{
    const m=model.material.get(norm(name)),d=m?.thickness_m
    const val=finite(d)?fmt(d*1000,'mm',3):finite(m?.resistance_m2k_w)?'R '+fmt(m.resistance_m2k_w,'',4):''
    const title=`<span class="gv-layer"><i>${i+1}</i><span>${esc(name||'未指定材料')}</span><small>${val}</small></span>`
    const values=materialFields.filter(([k])=>finite(m?.[k])).map(([k,t,u,factor])=>label(t,fmt(m[k]*(factor||1),u,6)))
    return detail('mat-'+i,title,m?`<div class="gv-facts">${values.join('')}${m.roughness?label('粗糙度',m.roughness):''}</div>`+note(m.type||'材料类型未识别'):note('没有找到这一层的材料声明。'),state)
  }).join('')}</div>`
}
function selectLink(row,title) {
  return row?`<button type="button" class="gv-link" data-gv-id="${row.id}">${esc(title)}<span aria-hidden="true">↗</span></button>`:''
}
function actionLink(row,options){
  const roof=row.group==='roof' && typeof options.onRoof==='function'
  const history=typeof options.onHistory==='function'
  const measure=typeof options.onMeasure==='function'
  if(!roof&&!history&&!measure)return ''
  return `<div class="gv-actions">${roof?'<button type="button" data-gv-action="roof">试改这面屋面</button>':''}
    ${measure?'<button type="button" data-gv-action="measure">选为测点</button>':''}
    ${history?'<button type="button" data-gv-action="history">查历史记录 ↗</button>':''}</div>`
}
function faceInfo(model,row,state,options) {
  const parent=model.face(row.parent), zone=model.zone(row.zone)
  const linked=norm(row.boundary)==='surface'?model.face(row.boundary_object):null
  const adjacent=linked&&norm(linked.boundary_object)===norm(row.name)?linked:null
  const cuts=model.children(row)
  const area=row.is_opening?row.area_m2:row.net_area_m2
  const facts=label(row.is_opening?'单个开口面积':'净面积',fmt(area,'m²',3))+
    label('边界',boundaries.get(norm(row.boundary))||row.boundary)+
    label('方位角',finite(row.azimuth_deg)?num(row.azimuth_deg,2)+'°':row.normal?'水平面':'—')+
    label('倾角',finite(row.tilt_deg)?num(row.tilt_deg,2)+'°':'—')
  let areaInfo=''
  if(cuts.length && finite(row.area_m2)) areaInfo=note('总面积 '+fmt(row.area_m2,'m²',3)+' · '+
    (finite(area)?'扣除开口 '+fmt(row.area_m2-area,'m²',3):'开口扣除量待核实'))
  if(row.is_opening && row.multiplier!==1 && finite(row.multiplier))areaInfo+=note('开口倍数 '+num(row.multiplier)+'，仅绘制声明位置。')
  if(row.is_opening && valid(row.vertices) && finite(zone?.elevation_m) && isSide(parent)) {
    const z=row.vertices.map(p=>p[2]),base=Math.min(...z)
    areaInfo+=note('开口底距地板 '+fmt(base-zone.elevation_m,'m',3)+' · 竖向高差 '+fmt(Math.max(...z)-base,'m',3))
  }
  const links=selectLink(zone,'热区 '+row.zone)+selectLink(parent,'所属面 '+row.parent)+
    selectLink(adjacent,'相邻面 '+adjacent?.name)+cuts.map(s=>selectLink(s,typeName(s)+' '+s.name)).join('')
  return `<div class="gv-facts">${facts}</div>${areaInfo}
    ${links?`<div class="gv-links">${links}</div>`:''}${actionLink(row,options)}
    <div class="gv-block">${materials(model,row,state)}</div>`
}
function zoneInfo(model,row,state,options){
  const faces=model.faces.filter(s=>norm(s.zone)===norm(row.name))
  const roofs=faces.filter(s=>s.group==='roof')
  const facts=label(row.floor_area_m2!=null?'声明面积':'地板投影面积',fmt(row.floor_area_m2??row.projected_area_m2,'m²'))+
    label('地板标高',fmt(row.elevation_m,'m',3))+label('声明体积',fmt(row.volume_m3,'m³'))+
    label('声明层高',fmt(row.height_m,'m'))
  const hint=[['wall','面外墙'],['roof','面室外屋面'],['opening','个开口']].map(([k,l])=>faces.filter(s=>s.group===k).length+' '+l).join(' · ')
  return `<div class="gv-facts">${facts}</div>${note(hint)}
    ${row.multiplier!==1&&finite(row.multiplier)?note('热区倍数 '+num(row.multiplier)+'，图中不重复绘制。'):''}
    <div class="gv-links">${roofs.map(s=>selectLink(s,'屋面 '+s.name)).join('')}</div>
    ${actionLink(row,options)}
    ${faces.length?detail('surfaces','热区内的构件 · '+faces.length,`<div class="gv-links gv-scroll">${faces.map(s=>selectLink(s,faceText(s)+' '+s.name)).join('')}</div>`,state):''}`
}

function controlInfo(model,z,state) {
  if(!z)return note('未核实该构件所属的热区，无法关联温控。')
  const rows=list(model.m.controls).filter(c=>norm(c.zone)===norm(z.name))
  const target=(r,k)=>finite(r[k+'_c'])?fmt(r[k+'_c'],'°C',3):r[k+'_schedule']?'引用日程':'未确认'
  const values=rows.map(c=>`${rows.length>1?note(c.name):''}<div class="gv-facts">
    ${label('供暖设定',target(c,'heating'))}${label('制冷设定',target(c,'cooling'))}</div>`).join('')
  const humidity=z.humidistat_linked && finite(z.rh_max_pct)?'相对湿度上限目标 '+num(z.rh_max_pct)+'%':
    z.humidistat_linked?'已关联湿控器，目标值待核实':'未核实相对湿度上限'
  const systems=list(z.systems)
  const refs=rows.map(c=>label('温控器',c.name)+label('控制类型日程',c.control_schedule)+
    label('供暖日程',c.heating_schedule)+label('制冷日程',c.cooling_schedule)).join('')+
    systems.map(s=>label('设备',s.name)+label('设备类型',s.type)+label('系统启停日程',s.availability_schedule)+
      (s.heating_availability_schedule?label('供暖启停',s.heating_availability_schedule):'')+
      (s.cooling_availability_schedule?label('制冷启停',s.cooling_availability_schedule):'')+
      label('除湿控制声明',s.dehumidification)).join('')+
    list(z.humidistats).map(s=>label('湿控器',s.name)+label('除湿日程',s.schedule)).join('')
  return `<div class="gv-block"><div class="gv-line"><b>温控设定</b><small>输入声明</small></div>
    ${values||note('未识别这个热区的温控器声明。')}${note(humidity)}
    ${rows.some(r=>r.dynamic)?note('控制可能随日程或运行状态变化。'):''}
    ${refs?detail('controls','设备与控制日程',`<div class="gv-facts">${refs}</div>`,state):''}</div>`
}
const days={mon:'周一',tue:'周二',wed:'周三',thu:'周四',fri:'周五',sat:'周六',sun:'周日'}
function scheduleOrder(model,z) {
  const keys=new Set()
  const refs=[...list(model.m.controls).filter(r=>z && norm(r.zone)===norm(z.name)),...list(z?.systems),...list(z?.humidistats)]
  for(const r of refs)for(const [k,v] of Object.entries(r)){
    if(v && (k==='schedule'||k.endsWith('_schedule'))) keys.add(norm(v))
  }
  const rank=s=>{
    const match=z && list(s.uses).some(u=>norm(u.zone)===norm(z.name))
    return (match?0:keys.has(norm(s.name))?2:4)+(s.days?0:1)
  }
  const occupancy=s=>list(s.uses).some(u=>u.kind==='人员在室')
  return model.schedules.map((s,i)=>({s,i,rank:rank(s)}))
    .sort((a,b)=>a.rank-b.rank||Number(occupancy(b.s))-Number(occupancy(a.s)))
}
function scheduleValue(s,v) {
  if(!finite(v))return '—'
  const l=norm(s.limits)
  if(l==='fraction'||s.units==='比例')return num(100*v,3)+'%'
  if(l==='temperature')return fmt(v,'°C',3)
  if(s.units==='开关')return v===1?'开（1）':v===0?'关（0）':num(v,3)
  return fmt(v,s.unit||s.units||'',5)
}
function periodData(s,day) {
  const segments=list(s.days?.[day])
  let start=0
  const result=[]
  for(const point of segments) {
    if(!Array.isArray(point) || !finite(point[1]) || !/^(?:[01]?\d|2[0-3]):[0-5]\d$|^24:00$/.test(point[0]))return []
    const [h,m]=point[0].split(':').map(Number),end=h*60+m
    if(end<=start)return []
    result.push({start,end,value:point[1],label:(result.at(-1)?.until||'00:00')+'–'+point[0],until:point[0]})
    start=end
  }
  return start===1440?result:[]
}
function ordinaryDay(s,day) {
  const spans=periodData(s,day)
  if(!spans.length)return note('该日没有完整的 24 小时分段，未展开曲线。')
  const values=spans.map(p=>p.value)
  const low=Math.min(0,...values), high=Math.max(norm(s.limits)==='fraction'?1:0,...values)
  const x=t=>f(t/1440*552+14), y=v=>f(110-94*((v-low)/(high-low||1)))
  const line=spans.map(({start,end,value})=>`${x(start)},${y(value)} ${x(end)},${y(value)}`).join(' ')
  const max=esc(scheduleValue(s,Math.max(...values)))
  return `<div class="gv-line"><span>普通周 · ${days[day]}</span><b>最高 ${max}</b></div>
    <svg class="gv-chart" viewBox="0 0 580 129" preserveAspectRatio="none" role="img" aria-label="${days[day]}日程，最高 ${max}。各时段值见下表。">
    ${[0,360,720,1080,1440].map(t=>`<path d="M${x(t)} 8 V116" stroke="#d6e3db"/>`).join('')}
    <path d="M14 ${y(0)} H566" stroke="#9eb6a9"/>
    <polygon points="14,${y(0)} ${line} 566,${y(0)}" fill="#b5d7c9" fill-opacity=".72"/>
    <polyline points="${line}" fill="none" stroke="#24644f" stroke-width="3"/></svg>
    <div class="gv-ticks">${['00','06','12','18','24'].map(h=>'<span>'+h+':00</span>').join('')}</div>
    <div class="gv-periods">${spans.map(p=>label(p.label,scheduleValue(s,p.value))).join('')}</div>
    ${note('按普通周的声明时段显示，不含特殊日、设计日及运行时覆盖。')}`
}
function schedulePanel(model,z,state) {
  if(!model.schedules.length)return empty('未识别可查询的日程声明。')
  const items=scheduleOrder(model,z)
  const selected=items.find(r=>r.s.name===state.schedule) || items[0]
  const s=selected.s,uses=list(s.uses)
  const brief=s.actuated?'运行时可被控制覆盖':finite(s.value)?'声明常量 '+scheduleValue(s,s.value):
    norm(s.type)==='schedule:file'?'外部文件未读取':!s.days?'未核实完整时段或常量':''
  const opts=items.map(r=>{
    const use=list(r.s.uses).find(u=>z && norm(u.zone)===norm(z.name))||list(r.s.uses)[0]
    return opt(r.i,[r.rank<4?'本区':'',use?.kind,r.s.name].filter(Boolean).join(' · '),r===selected)
  }).join('')
  const canDraw=s.days && !s.actuated
  return `<div class="gv-lookup"><label>模型日程 · ${items.length}<select data-gv-field="schedule">${opts}</select></label>
    ${canDraw?`<label>星期<select data-gv-field="day">${Object.entries(days).map(([k,v])=>opt(k,v,k===state.day)).join('')}</select></label>`:''}</div>
    ${note([s.name,s.type,brief].filter(Boolean).join(' · '))}
    ${uses.length?`<div class="gv-scroll">${uses.map(u=>note([u.kind,u.name,u.zone].filter(Boolean).join(' · '))).join('')}</div>`:
      selected.rank<4?note('关联本热区的设备或控制。'):note('未确认与当前热区的关联。')}
    ${canDraw?ordinaryDay(s,state.day):''}`
}
function information(model,row,state,options){
  const z=model.zone(zoneName(row))
  const eyebrow=[levelText(row.floor),isZone(row)?'热区':faceText(row),row.space].filter(Boolean).join(' · ')
  const content=isZone(row)?zoneInfo(model,row,state,options):faceInfo(model,row,state,options)
  return `<div class="gv-identity" aria-live="polite" aria-atomic="true"><span>${esc(eyebrow)}</span>
    <h3>${esc(row.name)}</h3>${row.issue?note(row.issue):''}</div>
    ${content}${controlInfo(model,z,state)}`
}

const icons={
  iso:'<path d="M3 7 12 2l9 5v10l-9 5-9-5Z M3 7l9 5 9-5 M12 12v10"/>',
  plan:'<path d="M4 4h16v16H4Z M4 12h7V4 M14 13h6 M11 16v4"/>',
  elevation:'<path d="M2 20h20 M4 20V5h16v15 M8 20v-7h4v7 M15 9h2 M8 9h2"/>',
  rotate:'<path d="M21 11a9 9 0 1 0-3 8 M21 4v7h-7"/>',
  find:'<circle cx="10" cy="10" r="6.8"/><path d="m15 15 6 6"/>'
}
const icon=k=>`<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${icons[k]}</svg>`
function heading(index) {
  const n=index.faces.filter(s=>s.is_opening).length
  return `<div class="gv-heading"><h2>${esc(index.m.name||'建筑模型')}</h2>
    <span>${index.floors.filter(f=>f!=null).length} 层 · ${index.zones.length} 个热区 · ${index.faces.length-n} 个主体面 · ${n} 个开口</span></div>`
}
function toolbar(model,row,state){
  const mode=state.view,host=model.host(row),elevation=mode==='elevation'
  return `<div class="gv-tool"><div class="gv-views" role="group" aria-label="视图">
    ${Object.entries(views).map(([k,v])=>`<button type="button" data-gv-view="${k}" aria-pressed="${mode===k}">${icon(k)}${v}</button>`).join('')}
    </div>${mode==='plan'?'':`<div class="gv-controls">
    ${elevation&&isSide(host)?`<button type="button" data-gv-action="single" aria-pressed="${state.single}">${state.single?'看整侧':'单面展开'}</button>`:''}
    <button type="button" data-gv-action="rotate" aria-label="转动 90°">${icon('rotate')}90°</button></div>`}</div>`
}
const within=(r,row,state)=>state.all&&state.view!=='plan'||r.floor===row.floor
function selectors(model,row,state){
  const all=state.all&&state.view!=='plan'&&model.floors.length>1
  const floorOptions=model.floors.map((floor,i)=>{
    const height=model.levels.get(floor)
    return opt(i,levelText(floor)+(finite(height)?' · '+fmt(height,'m',3):''),!all&&floor===row.floor)
  }).join('')
  const categories=Object.entries(groups).map(([k,v])=>{
    const total=model.rows.filter(r=>r.group===k).length
    return total?opt(k,v+' · '+total,k===row.group):''
  }).join('')
  const objects=model.rows.filter(r=>r.group===row.group && within(r,row,state))
  const choices=objects.map(r=>opt(r.id,[all?levelText(r.floor):'',r.name,isZone(r)?'':faceText(r),r.zone].filter(Boolean).join(' · '),r===row)).join('')
  return `<div class="gv-selectors">
    <label>查看范围<select data-gv-field="floor"${model.floors.length===1?' disabled':''}>${model.floors.length>1&&state.view!=='plan'?opt('all','整栋',all):''}${floorOptions}</select></label>
    <label>类别 · 全楼<select data-gv-field="group">${categories}</select></label>
    <label>当前范围 · ${objects.length} 项<select data-gv-field="object">${choices}</select></label>
    <button type="button" class="gv-find" data-gv-action="find" aria-label="按名称跨层查找" title="按名称跨层查找" aria-expanded="${state.find}">${icon('find')}<span>查找</span></button></div>`
}
function search(model,query) {
  const key=norm(query)
  if(!key)return ''
  const hits=model.rows.filter(r=>norm(r.name).includes(key)||norm(r.zone).includes(key))
    .sort((a,b)=>Number(norm(b.name)===key)-Number(norm(a.name)===key))
  if(!hits.length)return note('没有匹配的热区或构件。')
  return note('匹配 '+hits.length+' 项'+(hits.length>40?'，显示前 40 项，请继续输入缩小范围。':''))+
    `<div class="gv-results gv-scroll">${hits.slice(0,40).map(r=>selectLink(r,[levelText(r.floor),faceText(r),r.name,r.zone].filter(Boolean).join(' · '))).join('')}</div>`
}
function drawing(model,row,state){
  const result=state.view==='plan'?plan(model,row):solid(model,row,state)
  const host=model.host(row)
  const hidden=result.projected===false
  const unavailable=isZone(row)?!list(row.polygons).some(p=>valid(p,2)):!valid(row.vertices)
  const message=unavailable?'缺少所选对象的可定位顶点。':hidden?
    (state.view==='plan'?'当前平面未绘出所选对象。':'所选对象在背面或内部，虚线仅标示投影。'):
    '点图选构件，重叠处可按名称查找。'
  const focus=hidden&&!unavailable&&isSide(host)
  return `<div class="gv-canvas">${result.art}</div>
    <div class="gv-caption"><span>${esc(result.hint)}</span><span>${esc(message)}
    ${focus?'<button type="button" class="gv-link" data-gv-action="focus">单面展开 ↗</button>':''}</span></div>`
}

const volatile=new Map()
function memory(key){
  const id='external.geometry.'+key
  return {
    get(){try{return JSON.parse(sessionStorage.getItem(id))||volatile.get(id)||{}}catch{return volatile.get(id)||{}}},
    set(data){
      if(!key)return
      const snapshot={...data,open:[...data.open]}
      volatile.set(id,snapshot)
      if(volatile.size>24)volatile.delete(volatile.keys().next().value)
      try{sessionStorage.setItem(id,JSON.stringify(snapshot))}catch{}
    }
  }
}
const quarter=(angle,base)=>((Math.round((angle-base)/90)*90+base)%360+360)%360
function aim(model,row,state) {
  const side=model.host(row)
  if(!isSide(side)) {state.single=false;return}
  if(state.view==='iso'){
    if(Math.cos(rad(state.az-side.azimuth_deg))<.16)state.az=quarter(side.azimuth_deg,45)
  }else if(state.view==='elevation'){
    state.side=quarter(side.azimuth_deg,0)
    if(!outdoor(side))state.single=true
  }
}

// Options: key scopes session state, heading:false omits the model heading.
// onRoof / onHistory receive the original name. select(name, group?) also
// works in read-only hosts. Use "zone" or "surface" to resolve equal names.
export function showGeometry(parent,model,options={}) {
  const index=indexModel(model||{})
  parent.innerHTML=`<section class="gv" aria-label="建筑模型">${options.heading===false?'':heading(index)}
    <div class="gv-layout"><div class="gv-left"></div><div class="gv-info"></div></div>
    <div class="gv-week"></div></section>`
  const root=parent.querySelector('.gv'), q=sel=>root.querySelector(sel)
  const store=memory([options.key,model?.sha256].filter(Boolean).join('.'))
  const prev=store.get()
  const first=index.rows.find(r=>r.name===prev.name&&r.group===prev.group)
  const entry=index.faces.filter(r=>r.group==='wall' && valid(r.vertices) &&
    isSide(r) && Math.cos(rad(45-r.azimuth_deg))>.2 && index.children(r).length)
    .sort((a,b)=>(a.floor??Infinity)-(b.floor??Infinity)||index.children(b).length-index.children(a).length)
  let row=first || entry[0] ||
    index.zones.find(z=>z.floor!=null) || index.rows[0]
  const state={
    view:Object.hasOwn(views,prev.view)?prev.view:'iso',
    az:finite(prev.az)?quarter(prev.az,45):45,
    side:finite(prev.side)?quarter(prev.side,0):0,
    single:prev.single===true,all:prev.all!==false,
    day:Object.hasOwn(days,prev.day)?prev.day:'mon', schedule:prev.schedule||null,
    find:prev.find===true, query:typeof prev.query==='string'?prev.query:'',
    open:list(prev.open).filter(x=>typeof x==='string')
  }
  if(!row) {
    q('.gv-layout').innerHTML=empty('没有识别到热区或详细表面。')
    q('.gv-week').innerHTML=schedulePanel(index,null,state)
    q('.gv-week').onchange=e=>{
      const key=e.target.dataset.gvField
      if(key==='schedule')state.schedule=index.schedules[+e.target.value]?.name
      if(key==='day')state.day=e.target.value
      store.set(state)
      q('.gv-week').innerHTML=schedulePanel(index,null,state)
    }
    return {select:()=>false}
  }
  const remember=()=>store.set({...state,name:row.name,group:row.group})
  const focusField=key=>q(`[data-gv-field="${key}"]`)?.focus({preventScroll:true})
  function week(){
    const z=index.zone(zoneName(row))
    q('.gv-week').innerHTML=detail('week','温控与作息日程 · '+index.schedules.length,
      state.open.includes('week')?schedulePanel(index,z,state):'',state)
  }
  function render(update=true){
    const left=q('.gv-left')
    left.innerHTML=toolbar(index,row,state)+drawing(index,row,state)+selectors(index,row,state)+
      (state.find?`<div class="gv-finder"><label>跨楼层查找<input type="search" data-gv-field="query" maxlength="180" value="${esc(state.query)}" placeholder="输入热区或构件原名"></label>
        <div class="gv-found">${search(index,state.query)}</div></div>`:'')
    if(update){
      q('.gv-info').innerHTML=information(index,row,state,options)
      week()
    }
    remember()
  }
  function choose(next,orient=true){
    if(!next)return false
    if(row!==next){
      if(norm(zoneName(row))!==norm(zoneName(next)))state.schedule=null
      state.open=state.open.filter(k=>!k.startsWith('mat-')&&k!=='surfaces')
    }
    row=next
    state.find=false
    if(orient)aim(index,row,state)
    render()
    return true
  }
  function select(name,group){
    const found=index.rows.find(r=>norm(r.name)===norm(name) &&
      (!group || group===r.group || (group==='surface'&&!isZone(r))))
    return choose(found)
  }
  root.addEventListener('toggle',e=>{
    const element=e.target,key=element.dataset.gvMore
    if(!key||!root.contains(element))return
    const before=state.open.includes(key)
    if(before===element.open)return
    state.open=element.open?[...state.open,key]:state.open.filter(k=>k!==key)
    remember()
    if(key==='week' && element.open && !q('.gv-lookup')){
      element.insertAdjacentHTML('beforeend',schedulePanel(index,index.zone(zoneName(row)),state))
    }
  },true)
  root.addEventListener('input',e=>{
    if(e.target.dataset.gvField!=='query')return
    state.query=e.target.value
    q('.gv-found').innerHTML=search(index,state.query)
    remember()
  })
  root.addEventListener('change',e=>{
    const k=e.target.dataset.gvField,v=e.target.value
    if(k==='schedule'||k==='day'){
      if(k==='day')state.day=v
      else state.schedule=index.schedules[+v]?.name
      week();remember()
    }else if(k==='object')choose(index.byId.get(v))
    else if(k==='group'){
      const matches=index.rows.filter(r=>r.group===v)
      choose(matches.find(r=>within(r,row,state)&&norm(zoneName(r))===norm(zoneName(row)))||
        matches.find(r=>within(r,row,state))||matches[0])
    }else if(k==='floor'){
      state.all=v==='all'
      state.single=false
      if(state.all)render(false)
      else{
        const floor=index.floors[+v],items=index.rows.filter(r=>r.floor===floor)
        choose(items.includes(row)?row:items.find(r=>r.group===row.group)||items[0])
      }
    }else return
    focusField(k)
  })
  root.addEventListener('click',e=>{
    const t=e.target.closest('[data-gv-id],[data-gv-view],[data-gv-action]')
    if(!t||!root.contains(t))return
    const {gvId:id,gvView:view,gvAction:action}=t.dataset
    if(action==='history')return options.onHistory?.(row.name)
    if(action==='roof' && row.group==='roof')return options.onRoof?.(row.name)
    if(action==='measure')return options.onMeasure?.(row.name,isZone(row)?'zone':'surface')
    if(id){
      const fromDiagram=t.classList.contains('gv-pick')
      choose(index.byId.get(id),!fromDiagram)
      if(e.detail===0)(q(`.gv-pick[data-gv-id="${id}"]`)||q('[data-gv-field="object"]'))?.focus({preventScroll:true})
      return
    }
    if(view){state.view=view;aim(index,row,state)}
    if(action==='rotate'){
      state.single=false
      if(state.view==='iso')state.az=(state.az+90)%360
      else state.side=(state.side+90)%360
    }
    if(action==='single')state.single=!state.single
    if(action==='focus'){state.view='elevation';state.single=true;aim(index,row,state)}
    if(action==='find')state.find=!state.find
    render(false)
    if(action==='find'&&state.find)focusField('query')
    else if(e.detail===0)q(view?`[data-gv-view="${view}"]`:`[data-gv-action="${action}"]`)?.focus({preventScroll:true})
  })
  root.addEventListener('keydown',e=>{
    if(e.target.matches('.gv-pick')&&['Enter',' '].includes(e.key)){
      e.preventDefault()
      e.target.dispatchEvent(new MouseEvent('click',{bubbles:true}))
    }
  })
  if(!first)aim(index,row,state)
  render()
  return {select}
}
