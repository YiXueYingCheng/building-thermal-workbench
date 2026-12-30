import {$,$$,esc,cmp,units,opt,detail,notice,tile,remember,saved,num,pad,stop,arrow} from './view.js'
const kindCN={Wall:'墙体',Roof:'屋面',Door:'门',GlassDoor:'玻璃门',Floor:'地面',Ceiling:'顶棚',Window:'窗',TubularDaylightDome:'采光罩'}
export const roofs=m=>m.surfaces.filter(s=>!s.is_opening&&cmp(s.kind,'Roof')&&cmp(s.boundary,'Outdoors'))
export const construction=(m,s)=>m.constructions.find(c=>cmp(c.name,s?.construction))
export const layer=(m,n)=>m.materials.find(x=>cmp(x.name,n))
const inside=(p,x,y)=>{
 let yes=false
 for(let a=0,b=p.length-1;a<p.length;b=a++){
  const [ax,ay]=p[a],[bx,by]=p[b]
  if((ay>y)!==(by>y)&&x<(bx-ax)*(y-ay)/(by-ay)+ax)yes=!yes
 }
 return yes
}
const bounds=p=>{
 let l=Infinity,r=-Infinity,t=Infinity,b=-Infinity
 p.forEach(([x,y])=>{l=Math.min(l,x);r=Math.max(r,x);b=Math.max(b,y);t=Math.min(t,y)})
 return {l,r,t,b,w:r-l,h:b-t}
}
function labelPos(p){
 const {l,r,t,b,w,h}=bounds(p)
 let x=(l+r)/2,y=(t+b)/2
 if(!inside(p,x,y)){
  for(let i=1;i<6;i++)for(let j=1;j<6;j++)if(inside(p,l+j*w/6,t+i*h/6))return [l+j*w/6,t+i*h/6,w/2,h/2]
 }
 return [x,y,w,h]
}
const safePoints=p=>Array.isArray(p)&&p.length>=3&&p.every(a=>Array.isArray(a)&&a.length>=2&&a.every(Number.isFinite))
function projection(points){
 const {l,r,t,b,w,h}=bounds(points)
 const s=Math.min(382/(w||1),296/(h||1))
 return ([x,y])=>[+(239+(x-(r+l)/2)*s).toFixed(2),+(174-(y-(b+t)/2)*s).toFixed(2)]
}
export function shapeMap(model,{kind='zone',floor,selected,items,labels,mode='flat'}){
 const zones=model.zones.filter(z=>z.floor==floor||floor==null)
 const rows=(items||zones).filter(s=>floor==null||s.floor==floor)
 const walls=!['zone','roof'].includes(kind)
 const raw=zones.flatMap(z=>(z.polygons||[]).filter(safePoints))
 const surfaces=rows.map(s=>s.vertices).filter(safePoints)
 const pts=[...raw,...surfaces].flat()
 if(!pts.length)return notice('缺少这一层的可定位顶点。仍可按名称查看原声明。')
 const pt=projection(pts)
 const names=[]
 let img='',paint=''
 function hot(s,html){
  let on=cmp(s.name,selected)
  return `<g role="button" tabindex="0" class="mapPick${on?' chosen':''}" aria-pressed="${on}" aria-label="${esc(s.name)}" data-map="${esc(s.name)}"><title>${esc(s.name)}</title>${html}</g>`
 }
 const path=p=>p.map(a=>a.join(',')).join(' ')
 if(kind!=='zone'){
  for(let p of raw)img+=`<polygon class="basePoly" points="${path(p.map(pt))}"/>`
  if(walls)zones.forEach(z=>{
   const p=z.polygons.find(safePoints)
   if(!p)return
   const [x,y,w,h]=labelPos(p.map(pt))
   if(w>62&&h>20)names.push(`<text class="areaLabel ghost" x="${x}" y="${y}">${esc(stop(z.name,18))}</text>`)
  })
 }
 const ordered=rows.slice().sort((a,b)=>Number(cmp(a.name,selected))-Number(cmp(b.name,selected)))
 for(const s of ordered){
  const polys=(kind==='zone'?s.polygons:[s.vertices]).filter(safePoints).map(p=>p.map(pt))
  if(!polys.length)continue
  const on=cmp(s.name,selected)
  const p=polys.slice().sort((a,b)=>bounds(b).w*bounds(b).h-bounds(a).w*bounds(a).h)[0]
  const [x,y,w,h]=labelPos(p),name=stop(s.name,21)
  if(walls&&Math.min(bounds(p).w,bounds(p).h)<5||walls&&Math.abs(s.tilt_deg-90)<.001){
   let a=p[0],b=a,len=0
   for(let u of p)for(let v of p){let d=Math.hypot(u[0]-v[0],u[1]-v[1]);if(d>len){a=u;b=v;len=d}}
   if(len<.1)continue
   let line=`x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}"`
   paint+=hot(s,`<line class="hit" ${line}/><line class="wall" ${line}/>`)
  }else{
   let note=labels?.(s)??(kind==='zone'?units(s.floor_area_m2??s.projected_area_m2,'m²',1):s.zone)
   const font=Math.min(16,w*1.48/Math.max(name.length,1))
   const title=(font>=9&&h>=23)?`<text x="${x}" y="${y-(h>45?5:0)}" font-size="${font}" class="areaLabel${on?' light':''}">${esc(name)}</text>`:''
   const extra=title&&note&&h>45&&w>65?`<text x="${x}" y="${y+14}" class="areaLabel sub${on?' light':''}">${esc(note)}</text>`:''
   paint+=hot(s,polys.map(v=>`<polygon class="poly" points="${path(v)}"/>`).join('')+title+extra)
  }
 }
 return `<svg class="planSvg" viewBox="0 0 478 348" role="group" aria-label="按原始顶点绘制的建筑平面图">
 <path d="M24 17 16 40 24 35 32 40Z" fill="#396257"/><text x="24" y="57" text-anchor="middle" font-size="13" fill="#315648">北</text>
 ${img}${names.join('')}${paint}</svg>`
}
export function bindMap(el,onSelect){
 $$('[data-map]',el).forEach(g=>{
  g.onclick=()=>onSelect(g.dataset.map)
  g.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();onSelect(g.dataset.map);$$('[data-map]',el).find(a=>a.dataset.map===g.dataset.map)?.focus({preventScroll:true})}}
 })
}
