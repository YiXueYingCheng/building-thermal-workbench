/* Spatial selection uses the same source faces as fixed probes. Never infer a roof from a room name. */
const ThermalMap=(()=>{
 const array=v=>Array.isArray(v)?v:[];
 const roomLabel=r=>r.active?'':r.controlled?'作息全天关闭':'无空调';
 // A closed schedule still has equipment. In 02 use the room configuration as
 // a preview; assessment verifies the actual connections in the generated model.
 function roomScope(z){
  const x=z.draft,rows=z.rows.rooms;
  const actions=!!x.picks.actions&&x.control!=='natural',only=actions&&!x.picks.comfort;
  const eligible=only?rows.filter(r=>r.controlled):rows;
  const chosen=x.oneRoom?new Set(x.rooms):null;
  const selected=chosen?eligible.filter(r=>chosen.has(r.zone)):eligible;
  const equipped=selected.filter(r=>r.controlled);
  const hidden=chosen&&only?rows.filter(r=>!r.controlled&&chosen.has(r.zone)):[];
  const unknown=!!chosen&&chosen.size!==hidden.length+selected.length;
  return {actions,only,eligible,selected,equipped,hidden,unknown};
 }
 const caption={target:'调整温控的房间',rooms:'记录数据的房间',surfaces:'本次记录的表面',point:'定位方案固定测点'};
 const label={room:'房间',wall:'外墙',roof:'屋面'};
 const idRows=(g,kind)=>kind==='room'?array(g.rooms):kind==='roof'?array(g.roof_planes):array(g.walls).filter(w=>w.exterior);
 const realId=(r,kind)=>kind==='room'?r.zone:r.id;
 function matching(g,m,building){
  return !g.supported||(g.record_id===m.id&&g.revision===m.revision&&g.building_id===building);
 }
 async function read(m){
  const ui=m.wallEditor;
  if(!ui||ui.building!==S.saved.factors.building.id)throw Error('请先保存当前建筑。');
  if(ui.geometry)return ui.geometry;
  if(ui.geometryRead)return ui.geometryRead;
  ui.geometryRead=(async()=>{
   const g=await api('/api/building-geometry/'+encodeURIComponent(m.id)+'?revision='+encodeURIComponent(m.revision));
   if(!matching(g,m,ui.building))throw Error('平面图与当前方案不符，请重新读取。');
   const walls=array(g.walls).slice(),roofs=array(g.roofs).slice();
   if(!g.supported||g.unplotted_walls?.length||!g.roofs){
    const known=m.thermo?.rows?.faces;
    const more=known?known.map(f=>({...f,id:f.name})):await api('/api/material-library/targets',{id:m.id,revision:m.revision,changes:{}});
    for(const item of more){
     if(item.type==='Wall'&&!walls.some(w=>w.id===item.id))walls.push({...item,exterior:true});
     if(item.type==='Roof'&&!roofs.some(r=>r.id===item.id))roofs.push(item);
    }
   }
   const verified={...g,walls,roofs,floors:array(g.floors),rooms:array(g.rooms),roof_planes:array(g.roof_planes)};
   ui.geometry=verified;
   return verified;
  })();
  try{return await ui.geometryRead;}finally{delete ui.geometryRead;}
 }
 function records(m,scope,g){
  const rows=m.thermo?.rows;
  if(scope==='target'||scope==='rooms'){
   const only=scope==='rooms'&&roomScope(m.thermo).only;
   return (rows?.rooms||[]).map(r=>({id:r.zone,zone:r.zone,kind:'room',active:r.active,controlled:r.controlled,
    disabled:scope==='target'?!r.active:only&&!r.controlled,why:roomLabel(r)}));
  }
  if(scope==='point'){
   return probeSurfaces(g).map(s=>({id:s.id,zone:s.zone,kind:s.type==='Roof'?'roof':'wall'}));
  }
  return (rows?.faces||[]).map(s=>({id:s.name,zone:s.zone,kind:s.type==='Roof'?'roof':'wall'}));
 }
 function pair(m,scope,g){
  const rows=records(m,scope,g),indexes={};
  for(const kind of ['room','roof','wall']){
   const index=indexes[kind]=new Map();
   for(const item of idRows(g,kind)){
    const id=realId(item,kind);
    index.set(id,index.has(id)?null:item);
   }
  }
  for(const r of rows){
   const shape=indexes[r.kind].get(r.id);
   if(!shape||r.zone!==shape.zone||!g.floors.some(f=>f.id===shape.floor))continue;
   if(r.kind==='wall'&&!shape.line)continue;
   r.shape=shape;r.floor=shape.floor;
  }
  return rows;
 }
 function setReading(sub,txt){
   sub.textContent=txt;
   const limit=Number(sub.dataset.maxWidth);
   if(limit&&String(txt).length*10>limit){
     sub.setAttribute('lengthAdjust','spacingAndGlyphs');sub.setAttribute('textLength',String(limit));
   }else sub.removeAttribute('textLength');
 }
 function plan(g,floor,kind,rows,{compact=false,values=false,result=compact}={}){
  if(!floor)return '<div class="tm-unmapped">这些对象没有可核实的平面位置，请按清单选择。</div>';
  const rooms=g.rooms.filter(r=>r.floor===floor.id);
  const pts=rooms.flatMap(r=>r.polygons.flat()).concat(rows.flatMap(r=>r.shape?.polygon||r.shape?.line||[]));
  const bounds=floor.bounds.slice();
  for(const [x,y] of pts){bounds[0]=Math.min(bounds[0],x);bounds[2]=Math.max(bounds[2],x);bounds[1]=Math.min(bounds[1],y);bounds[3]=Math.max(bounds[3],y);}
  const [x0,y0,x1,y1]=bounds,h=410;
  const margin=kind==='wall'||!compact?126:94;
  const w=compact&&kind!=='wall'?Math.min(560,Math.max(400,Math.ceil((x1-x0)/Math.max(.01,y1-y0)*346)+margin)):560;
  const sc=Math.min((w-margin)/Math.max(.01,x1-x0),(h-(values&&kind==='wall'?102:64))/Math.max(.01,y1-y0));
  const xy=([x,y])=>[w/2+(x-(x1+x0)/2)*sc,h/2-(y-(y1+y0)/2)*sc];
  const points=p=>p.map(a=>xy(a).map(n=>n.toFixed(2)).join(',')).join(' ');
  const occupants=[];
  function word(p,txt,sub='',extra=''){
   const [x,y]=p,width=Math.max(txt.length*8.4,sub.length*7.8,45),height=sub?35:19;
   if(x<width/2||y<height/2||x>w-width/2||y>h-height/2||
      occupants.some(t=>Math.abs(t.x-x)<(t.width+width)/2+2&&Math.abs(t.y-y)<(t.height+height)/2+2))return '';
   occupants.push({x,y,width,height});
   return `<text x="${x}" y="${y+(sub?-2:5)}" class="${extra}">${esc(txt)}</text>`+
     (sub?`<text x="${x}" y="${y+14}" class="tm-sub">${esc(sub)}</text>`:'');
  }
   // Fit the two lines inside the actual room, including L shapes. For a
   // narrow perimeter room use a leader into the free margin. Choose the
   // anchor only on a floor change, never from the length of a live number.
   function roomText(shape,id,sub){
     const [cx,cy]=xy(shape.label),polys=shape.polygons.map(p=>p.map(xy));
     const width=Math.max(56,Math.min(116,id.length*7.5)),half=width/2+3;
     const free=(x,y)=>!occupants.some(t=>Math.abs(x-t.x)<half+t.width/2&&Math.abs(y-t.y)<21+t.height/2);
     function inside(x,y,p){
       let hit=false;
       for(let i=0,j=p.length-1;i<p.length;j=i++){
         const [a,b]=p[i],[c,d]=p[j];
         if((b>y)!==(d>y)&&x<a+(c-a)*(y-b)/(d-b))hit=!hit;
       }
       return hit;
     }
     function label(x,y,span,leader=''){
       occupants.push({x,y,width:span,height:37});
       const fit=id.length*9>span?' textLength="'+span+'" lengthAdjust="spacingAndGlyphs"':'';
       return '<g class="'+(leader?'tm-callout':'tm-inside')+'">'+leader+
          '<text x="'+x+'" y="'+(y-4)+'"'+fit+'>'+esc(id)+'</text>'+
          '<text x="'+x+'" y="'+(y+14)+'" class="tm-sub" data-max-width="'+span+'">'+esc(sub)+'</text></g>';
     }
     const space=(x,y,dx)=>polys.some(p=>[-18,0,18].every(v=>[-dx,0,dx].every(u=>inside(x+u,y+v,p))));
     for(const dy of [0,-7,7,-14,14,-21,21,-28,28]){
       const y=cy+dy;
       if(free(cx,y)&&space(cx,y,half)){
         const span=space(cx,y,47)&&free(cx-16,y)&&free(cx+16,y)?88:width;
         return label(cx,y,span);
       }
     }
     for(const sign of [-1,1]){
       const edge=xy([0,sign<0?y1:y0])[1],y=edge+sign*29;
       if(y<19||y>h-19||Math.abs(cy-edge)>84||!free(cx,y)||cx<69||cx>w-46)continue;
       // Only use an unobstructed leader through this room.
       if(!polys.some(p=>inside(cx,edge-sign*2,p)))continue;
       const line='<path d="M'+cx+' '+(y-sign*20)+' V'+(edge-sign*10)+'"/>';
       return label(cx,y,Math.max(width,72),line);
     }
     return word([cx,cy],id,sub);
   }
  const ground=rooms.map(r=>r.polygons.map(p=>'<polygon class="tm-footprint" points="'+points(p)+'"/>').join('')+
     (kind==='wall'?word(xy(r.label),r.zone,'','tm-neighbor'):'')).join('');
  const visible=rows.map(r=>{
   const s=r.shape;if(!s)return '';
   let content;
   if(kind==='wall'){
    const [a,b]=s.line.map(xy),rad=s.azimuth*Math.PI/180;
    const pos=[(a[0]+b[0])/2+Math.sin(rad)*(values?50:37),(a[1]+b[1])/2-Math.cos(rad)*(values?27:18)];
    const line=points(s.line);
    content=`${values?'<polyline class="tm-edge" points="'+line+'"/>':''}<polyline class="tm-line" points="${line}"/><polyline class="tm-hit" points="${line}"/>${word(pos,s.id,values?'—':'')}`;
   }else{
    const polygons=kind==='roof'?[s.polygon]:s.polygons;
    const sub=values?'—':kind==='roof'?s.zone:r.why||Number(s.area_m2).toFixed(1)+' m²';
     const annotation=result&&kind==='room'?roomText(s,r.id,sub):word(xy(s.label),r.id,sub);
     content=polygons.map(p=>'<polygon class="tm-zone" points="'+points(p)+'"/>').join('')+annotation;
   }
   const name=description(r);
   return `<g data-tm-object="${esc(r.id)}" role="button" tabindex="${r.disabled?-1:0}" aria-disabled="${!!r.disabled}" aria-label="${esc(name)}"><title>${esc(name)}</title>${content}</g>`;
  }).join('');
  return `<svg class="tm-plan" viewBox="0 0 ${w} ${h}" aria-label="${floor.id+1} 层${label[kind]}平面图，北向朝上" role="group">
    <path fill="#34594d" d="M28 21 20 44 28 39 36 44Z"/><text x="28" y="62">北</text>
    ${ground}${visible}</svg>`;
 }
 function description(r){
  return [r.kind==='room'?'房间':r.kind==='roof'?'屋面':(r.shape?.direction||'')+'外墙',r.id,
   r.kind!=='room'?r.zone:'',r.why].filter(Boolean).join(' · ');
 }
 function button(key,text,more=''){
  return `<button type="button" data-tm="${key}" ${more}>${esc(text)}</button>`;
 }
 let dialog;
 function open(m,{scope,kind,trigger,chosen,onApply}){
  if(dialog?.open||!m.wallEditor)return;
  const ui=m.wallEditor,one=scope==='point',draft=new Set(chosen);
  const recording=scope==='rooms'?roomScope(m.thermo):null;
  const oldScope=m.thermo?.mapPlace?.[scope]||{};
  let g,rows,level,visible=[],held=false,selectedTab=kind;
  const d=dialog=document.createElement('dialog');
  d.id='thermal-plan-map';d.setAttribute('aria-labelledby','tm-title');
  const current=()=>d.open&&inputFlowWindow?.model===m&&m.wallEditor===ui;
  const head=`<header><div><span>计算安排　/　${scope==='target'?'01 温控':one?'03 固定测点':'02 本次加选'}</span><h2 id="tm-title">${caption[scope]}</h2></div>${button('close','取消')}</header>`;
  const help=scope==='target'?'只调整选中房间的温控。其他房间沿用原启停和作息。':
    recording?.only?'温控过程只选有空调的房间。全天关闭仍可记录。灰色房间可在「室内温湿度」中选择。':
    recording?.actions?'温湿度记录全部所选房间。温控过程按实际设备连接核对，作息全天关闭也可记录。':
    recording?'温湿度可选全部房间，包括无空调房。这里不修改温控设置。':
    one?'先定位一个表面，返回后选择具体测量项目。':'点击屋面色块或外墙线段。每面记录内外表面温度、内表面导热流密度和相邻室温。';
  document.body.appendChild(d);
  d.innerHTML=head+'<div class="tm-unmapped" role="status">正在读取该版本的平面图…</div>';
  d.showModal();
  const finish=apply=>{
    if(!d.open)return;
    const ok=apply&&current()&&!m.pending&&!m.recovering&&!m.thermo?.saving;
    d.close();d.remove();
    if(ok)onApply([...draft]);
    if(trigger?.isConnected)trigger.focus({preventScroll:true});
  };
  d.addEventListener('cancel',e=>{e.preventDefault();finish(false);});
  function savePlace(){
   if(!m.thermo)return;
   m.thermo.mapPlace??={};
   m.thermo.mapPlace[scope]={kind:selectedTab,level,offset:d.querySelector('.tm-list')?.scrollTop||0};
  }
  const onTab=()=>rows.filter(r=>r.kind===selectedTab);
  const levels=()=>[
    ...g.floors.filter(f=>onTab().some(r=>r.floor===f.id)).map(f=>f.id),
    ...(onTab().some(r=>r.floor==null)?[-1]:[])];
  function locate(preference){
   const allowed=levels(),first=onTab().find(r=>draft.has(r.id));
   level=allowed.includes(preference)?preference:first?(first.floor??-1):allowed[0];
  }
  function update(){
   for(const el of d.querySelectorAll('[data-tm-object]')){
    const selected=draft.has(el.dataset.tmObject);
    if(el.matches('input'))el.checked=selected;
    else el.setAttribute('aria-pressed',String(selected));
   }
   for(const btn of d.querySelectorAll('[data-tm=kind]')){
    const k=btn.dataset.kind;
    btn.textContent=label[k]+' · '+rows.filter(r=>r.kind===k&&draft.has(r.id)).length;
   }
   for(const btn of d.querySelectorAll('[data-tm=floor]')){
    const f=Number(btn.dataset.level),slice=onTab().filter(r=>(r.floor??-1)===f&&!r.disabled);
    btn.textContent=(f===-1?'仅清单':(f+1)+' 层')+'　'+slice.filter(r=>draft.has(r.id)).length+' / '+slice.length;
   }
   for(const btn of d.querySelectorAll('[data-tm=direction]')){
    const dir=btn.dataset.dir,set=rows.filter(r=>r.kind==='wall'&&r.shape?.direction===dir);
    const n=set.filter(r=>draft.has(r.id)).length;
    btn.textContent=dir+' '+n+'/'+set.length;
    btn.setAttribute('aria-pressed',n===set.length?'true':n?'mixed':'false');
    btn.title=(n===set.length?'移除':'选中')+'全楼'+dir+'向外墙';
   }
   const note=d.querySelector('[data-tm-total]');
   const count=recording?.actions?rows.filter(r=>r.controlled&&draft.has(r.id)).length:0;
   note.textContent=one?(draft.size?'已定位 '+[...draft][0]:'请选择一个表面'):
      recording?.actions?(recording.only?'':'温湿度 '+draft.size+' 间 · ')+'温控过程 '+count+' 间'+(count?'':'，请选有空调的房间'):
      selectedTab==='room'?'已选 '+draft.size+' 间房':
      ['roof','wall'].map(k=>label[k]+' '+rows.filter(r=>r.kind===k&&draft.has(r.id)).length+' 面').join('　·　');
   d.querySelector('[data-tm=apply]').disabled=one&&!draft.size;
  }
  function paint(restore=false){
   visible=onTab().filter(r=>(r.floor??-1)===level);
   const floor=g.floors.find(f=>f.id===level);
   const tabs=[...new Set(rows.map(r=>r.kind))];
   const controls=tabs.length>1?tabs.map(k=>button('kind',label[k],`data-kind="${k}" aria-pressed="${k===selectedTab}"`)).join(''):'';
   const floors=levels().map(f=>button('floor','',`data-level="${f}" aria-pressed="${f===level}"`)).join('');
   const list=visible.map(r=>{
    const a=r.shape;
    const desc=[r.kind==='wall'&&a?.direction?a.direction+'向外墙':'',r.kind==='room'?r.why:r.zone,
      recording?.actions&&!recording.only&&!r.controlled?'仅温湿度':'',
      r.kind==='room'&&a?Number(a.area_m2).toFixed(1)+' m²':'',!a?'清单选择':''].filter(Boolean).join(' · ');
    return `<label data-tm-row="${esc(r.id)}"><input type="${one?'radio':'checkbox'}" name="tm-choices" data-tm-object="${esc(r.id)}" ${r.disabled?'disabled':''}>
     <span><b>${esc(r.id)}</b><small>${esc(desc)}</small></span></label>`;
   }).join('');
   const bulk=one?'':button('all','全选'+label[selectedTab])+button('none','清空'+label[selectedTab]);
   const compass=!one&&selectedTab==='wall'?['北','东北','东','东南','南','西南','西','西北'].filter(dir=>rows.some(r=>r.kind==='wall'&&r.shape?.direction===dir)):[];
   const directions=compass.length?'<div class="tm-compass"><b>全楼按朝向选墙</b>'+compass.map(dir=>button('direction',dir,'data-dir="'+dir+'"')).join('')+'</div>':'';
   const local=one||levels().length<=1?'':button('level-all',floor?'全选本层':'全选此页')+button('level-none',floor?'清空本层':'清空此页');
   d.innerHTML=head+`<div class="tm-main"><p class="tm-help">${help}</p>
   <div class="tm-toolbar"><div>${controls}${floors}</div><div>${bulk}</div></div>
   ${directions}<div class="tm-layout"><section><div class="tm-sheet">${plan(g,floor,selectedTab,visible)}</div>
    <div class="tm-guide"><span class="tm-key">已选</span>${floor?'按地面标高分层 · 本层 '+Number(floor.elevation.toFixed(3))+' m':'模型中未能可靠定位'}
     ${selectedTab==='roof'?' · 按实际屋面投影':''}</div></section>
   <section class="tm-index"><div class="tm-tools"><b>${label[selectedTab]}清单</b><div>${local}</div></div>
    <div class="tm-list">${list||'此范围暂无可选对象。'}</div></section></div>
   <p class="tm-hover" aria-live="polite">${floor?'图和清单同步。切换楼层会保留已选项。':'此页只显示已核实的编号，不猜测位置。'}</p></div>
   <footer><b data-tm-total role="status"></b>${button('apply',one?'定位此表面':'应用选择','class="primary"')}</footer>`;
   update();
   if(restore&&oldScope.level===level&&oldScope.kind===selectedTab)d.querySelector('.tm-list').scrollTop=oldScope.offset||0;
   savePlace();
  }
  function mark(id){
   if(!rows||!d.querySelector('.tm-hover'))return;
   const r=visible.find(x=>x.id===id);
   for(const el of d.querySelectorAll('[data-tm-row],g[data-tm-object]'))
    el.classList.toggle('tm-on',!!r&&(el.dataset.tmRow||el.dataset.tmObject)===id);
   const tip=d.querySelector('.tm-hover');
   const why=r?.disabled?(recording?' · 无温控过程可记录':' · 不能调整温控'):
     recording?.actions&&!r?.controlled?' · 仅记录温湿度':'';
   if(tip)tip.textContent=r?description(r)+why:'图和清单同步。切换楼层会保留已选项。';
  }
  function flip(id,fromMap=false){
   const r=visible.find(x=>x.id===id);
   if(!r||r.disabled)return;
   if(one)draft.clear();
   draft.has(id)?draft.delete(id):draft.add(id);
   update();mark(id);
   if(fromMap){
     const row=[...d.querySelectorAll('[data-tm-row]')].find(el=>el.dataset.tmRow===id);
     if(row){
      const container=row.parentElement,rect=row.getBoundingClientRect(),box=container.getBoundingClientRect();
      if(rect.top<box.top||rect.bottom>box.bottom)container.scrollTop+=rect.top-box.top-(box.height-rect.height)/2;
     }
   }
  }
  async function load(){
   if(held)return;held=true;
   try{
    g=await read(m);
    if(!current()){finish(false);return;}
    rows=pair(m,scope,g);
    if(!rows.length)throw Error('这份模型没有相应的可选对象。');
    const eligible=new Set(rows.filter(r=>!r.disabled).map(r=>r.id));
    if([...draft].some(id=>!eligible.has(id)))throw Error('当前选择与模型清单已不一致，请先核对。');
    if(!onTab().length)selectedTab=rows[0].kind;
    locate(one?null:oldScope.level);paint(true);
    (d.querySelector('[data-tm=floor][aria-pressed=true]')||d.querySelector('[data-tm=close]')).focus({preventScroll:true});
   }catch(e){
    if(current())d.innerHTML=head+'<div class="tm-unmapped" role="alert">'+esc(e.message)+' '+button('retry','重新读取')+'</div>';
   }finally{held=false;}
  }
  d.addEventListener('change',e=>{if(e.target.matches('input[data-tm-object]'))flip(e.target.dataset.tmObject);});
  d.addEventListener('pointerover',e=>{const el=e.target.closest('[data-tm-row],g[data-tm-object]');if(el)mark(el.dataset.tmRow||el.dataset.tmObject);});
  d.addEventListener('focusin',e=>{if(e.target.dataset.tmObject)mark(e.target.dataset.tmObject);});
  d.addEventListener('keydown',e=>{
   if(e.target.matches('g[data-tm-object]')&&['Enter',' '].includes(e.key)){
     e.preventDefault();if(!e.repeat)flip(e.target.dataset.tmObject,true);
   }
  });
  d.addEventListener('click',e=>{
   e.stopPropagation();
   const obj=e.target.closest('g[data-tm-object]');
   if(obj){flip(obj.dataset.tmObject,true);return;}
   const b=e.target.closest('[data-tm]'),action=b?.dataset.tm;
   if(!b||b.disabled)return;
   if(action==='close'||action==='apply'){if(rows)savePlace();finish(action==='apply');return;}
   if(action==='retry'){void load();return;}
   if(!rows)return;
   if(action==='kind'||action==='floor'){
    if(action==='kind'){selectedTab=b.dataset.kind;locate(level);}
    else level=Number(b.dataset.level);
    paint();d.querySelector('[data-tm='+action+'][aria-pressed=true]')?.focus({preventScroll:true});
    return;
   }
   if(one)return;
   if(action==='direction'){
    for(const item of rows.filter(r=>r.kind==='wall'&&r.shape?.direction===b.dataset.dir))
     b.getAttribute('aria-pressed')==='true'?draft.delete(item.id):draft.add(item.id);
    update();
    return;
   }
   const set=action.startsWith('level-')?visible:onTab();
   for(const r of set)if(!r.disabled)action.endsWith('all')?draft.add(r.id):draft.delete(r.id);
   update();
  });
  void load();
 }
 function dismiss(){if(dialog?.open){dialog.close();dialog.remove();}}
 return {read,open,dismiss,roomLabel,roomScope,plan,setReading};
})();
