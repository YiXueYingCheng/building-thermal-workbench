'use strict';
// Every location comes from the model that produced the selected result.
const ResultLocation=(()=>{
 const labels={room:'房间',wall:'外墙',roof:'屋面'};
 const words={direct:'已保存',derived:'可汇总',not_applicable:'不适用',missing:'未保存',coarse:'仅较粗频率',conflict:'待核对',none:'可选择'};
 const icon='<svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M2 2h16v16H2zM9 2v6H2m10 10v-6h6M9 8v3"/></svg>';
 const sessions=new WeakMap(), mounted=new WeakMap();
 function modelRows(d){
   const g=d.geometry,shapes={room:g.rooms,wall:g.walls.filter(s=>s.exterior),roof:g.roof_planes};
   const byKind={};
   for(const [kind,list] of Object.entries(shapes)){
     const index=byKind[kind]=new Map();
     for(const s of list){
       const id=kind==='room'?s.zone:s.id;
       index.set(id,index.has(id)?null:s);
     }
   }
   return d.objects.map(r=>{
     const s=byKind[r.kind].get(r.id);
     const verified=s&&s.zone===r.zone&&g.floors.some(level=>level.id===s.floor)
       &&(r.kind==='wall'?s.line?.length===2:r.kind==='roof'?s.polygon?.length>=3:s.polygons?.length);
     return verified?{...r,shape:s,floor:s.floor}:r;
   }).sort((a,b)=>a.id.localeCompare(b.id,'zh-CN',{numeric:true}));
 }
 function floors(rows,kind){return [...new Set(rows.filter(r=>r.kind===kind&&r.floor!=null).map(r=>r.floor))].sort((a,b)=>a-b);}
 // Reuse the original result lookup. The pair view also needs matching room
 // envelopes, not just the same display name in two runs.
 function pinned(r){return [r?.batch,r?.index,r?.sha];}
 function check(d,sql,model){
   if(sql&&sql!==d.sql_sha256||model&&model!==d.model_sha256)throw Error('位置与当前结果的模型或结果库不一致。');
 }
 function align(a,b){
   return a?.kind==='room'&&b?.kind==='room'&&a.id===b.id&&a.shape&&b.shape&&
     a.shape.elevation===b.shape.elevation&&!!a.shape.envelope_key&&a.shape.envelope_key===b.shape.envelope_key;
 }
 function bind(d,peer,cfg){
   check(d,cfg.sql,cfg.model);
   if(peer)check(peer,cfg.otherSql,cfg.otherModel);
   const candidates=peer&&new Map(modelRows(peer).filter(r=>r.kind==='room').map(r=>[r.id,r]));
   const rows=modelRows(d).map(r=>!candidates||align(r,candidates.get(r.id))?r:{...r,unpaired:true});
   return {d,rows,peer,paired:candidates};
 }
 // Use only the already verified model and the active reading. This operation
 // must remain local as the user scrubs the curve.
 function sync(host){
   const ctx=mounted.get(host);
   ctx?.links?.();
   ctx?.overlay?.sync();
 }
 function mount(host,cfg){
   if(!host)return;
   const {ref,other,state,kinds,kind,object}=cfg;
   const key=JSON.stringify([pinned(ref),other&&pinned(other),cfg.sql,cfg.model,cfg.otherSql,cfg.otherModel]);
   let s=sessions.get(state);
   if(!s||s.key!==key){
     s={key,open:s?.open??!!state.open,kind:kinds.includes(kind)?kind:kinds[0],levels:{},prev:''};
     sessions.set(state,s);
   }
   const ctx={host,cfg,s};
   mounted.set(host,ctx);
   const live=()=>mounted.get(host)===ctx&&sessions.get(state)===s;
   const token=JSON.stringify([kind,object]);
   if(token!==s.prev||!kinds.includes(s.kind)){
     s.prev=token;s.kind=kinds.includes(kind)?kind:kinds[0];s.locate=true;
   }
   const button=(id,txt,more='')=>'<button type="button" data-rl="'+id+'" '+more+'>'+txt+'</button>';
   host.classList.add('rl-map');
   function focus(id,k){
     const target=id==='shape'?Array.from(host.querySelectorAll('[data-tm-object]')).find(n=>n.dataset.tmObject===k):
       Array.from(host.querySelectorAll('[data-rl]')).find(n=>n.dataset.rl===id&&(!k||n.dataset.kind===k));
     target?.focus({preventScroll:true});
   }
   function read(force=false){
     if(s.busy)return;
     s.busy=true;s.error='';s.value=null;
     const load=r=>SavedStudy.drawing(r,force);
     Promise.all([load(ref),other?load(other):null]).then(([d,peer])=>{s.value=bind(d,peer,cfg);})
       .catch(err=>{s.error=err.message||'暂时读不到原计算模型。';})
       .finally(()=>{
         s.busy=false;
         const current=s.repaint;
         if(current)current();
       });
   }
   function draw(){
     if(!live())return;
     ctx.links=null;ctx.overlay=null;
     const caption=kinds.length===1?labels[kinds[0]]:'对象';
     const kept=host.contains(document.activeElement)?document.activeElement:null;
     const trigger=button('toggle',icon+'<span>'+esc(cfg.caption||'从平面图选'+caption)+'</span><i aria-hidden="true"></i>','aria-expanded="'+s.open+'"');
     host.innerHTML=trigger;
     if(kept?.dataset.rl==='toggle')focus('toggle');
     if(!s.open)return;
     const wrap=document.createElement('div');wrap.className='rl-wrap';
     host.append(wrap);
     if(!s.value&&!s.error&&!s.busy)read();
     if(s.busy){wrap.innerHTML='<p role="status">正在核对'+(other?'两批房间位置':'原模型位置')+'…</p>';return;}
     if(s.error){
       wrap.innerHTML='<p role="alert">'+esc(s.error)+' 可继续按编号查找。 '+button('retry','重试')+'</p>';return;
     }
     const {rows,d}=s.value,g=d.geometry,levels=floors(rows,s.kind);
     cfg.onRows?.(rows);
     const chosen=rows.find(r=>r.id===object&&r.kind===kind);
     if(s.locate&&chosen?.shape)s.levels[kind]=chosen.floor;
     s.locate=false;
     const level=levels.includes(s.levels[s.kind])?s.levels[s.kind]:levels[0];
     const all=rows.filter(r=>r.kind===s.kind);
     const allowed=cfg.allowed&&new Set(cfg.allowed);
     const visible=all.filter(r=>r.shape&&r.floor===level).map(r=>{
       const info=r.unpaired?{state:'conflict',label:'两批位置或编号未能对应',disabled:true}:
         allowed&&!allowed.has(r.id)?{state:'missing',label:'该房间没有可配对的冷热记录',disabled:true}:cfg.describe?.(r)||{};
       const tag=Object.hasOwn(words,info.state)?info.state:'none';
       return {...r,tag,tip:info.label||words[tag],inspectOnly:!!info.disabled,disabled:!!info.disabled&&!cfg.overlay};
     });
     const tabs=kinds.length>1?kinds.map(k=>button('kind',labels[k],'data-kind="'+k+'" aria-pressed="'+(k===s.kind)+'"')).join(''):'';
     const floorBox=levels.length?'<select data-rl="floor" aria-label="平面图楼层">'+levels.map(i=>'<option value="'+i+'"'+(level===i?' selected':'')+'>'+(i+1)+' 层</option>').join('')+'</select>':'';
     const intro=other?'按两批共同房间选择':'点图选择'+labels[s.kind];
     wrap.innerHTML='<div class="rl-tools">'+(tabs||'<strong>'+esc(cfg.title||intro)+'</strong>')+floorBox+'</div>';
     if(!visible.length){
       wrap.innerHTML+='<p>这里没有可核实的'+labels[s.kind]+'位置，请沿用编号选择。</p>';return;
     }
     const ids=new Set(cfg.selected||[]);
     if(s.kind===kind&&object)ids.add(object);
     const floor=g.floors.find(f=>f.id===level);
     const rowsById=new Map(visible.map(r=>[r.id,r]));
     const values=new Set(visible.map(r=>r.tag));
     const legend=Array.from(values).filter(k=>k!=='none').map(k=>'<span data-rl-status="'+k+'">'+words[k]+'</span>').join('');
     const noShape=all.filter(r=>!r.shape).length;
     const unmatched=visible.filter(r=>r.unpaired).length;
     wrap.insertAdjacentHTML('beforeend','<div class="rl-plane">'+ThermalMap.plan(g,floor,s.kind,visible,{compact:true,values:!!cfg.overlay})+'</div>'+
       '<div class="rl-key">'+legend+'<span data-rl-status="selected">选中</span></div>'+
       '<p class="rl-note" aria-live="polite"></p>'+
       (other&&unmatched?'<p>本层 '+unmatched+' 间的编号、标高或轮廓未能对应，未填色。</p>':
         other&&!cfg.overlay?'<p>两批房间编号、标高和空间轮廓已核对。</p>':'')+
       (noShape?'<p>'+noShape+' 个对象未能定位，可按编号查找。</p>':''));
     const note=wrap.querySelector('.rl-note');
     const held=visible.filter(r=>ids.has(r.id));
     const text=r=>[r.id,s.kind==='wall'?r.shape.direction+'外墙':'',s.kind==='room'?'':r.zone,r.tip].filter(Boolean).join(' · ');
     const reset=()=>{note.textContent=held.length===1?text(held[0]):held.length?'本层已选 '+held.map(r=>r.id).join('、'):intro;};
     reset();
      if(cfg.frames&&chosen?.shape&&chosen.floor===level&&!chosen.unpaired&&kind===s.kind&&
          (!allowed||allowed.has(chosen.id))){
        const links=document.createElement('div');
        links.className='rl-fields';links.hidden=true;
        wrap.append(links);
        ctx.links=()=>{
          if(!live()||!s.open)return;
          const urls=[];
          for(const frame of cfg.frames()||[]){
            const right=frame.side==='right',source=right?s.value.peer:d;
            const item=right?s.value.paired?.get(chosen.id):chosen;
            if(!source||!item)continue;
            const entry=SavedStudy.mapLink(source,item,frame);
            if(entry)urls.push({...entry,caption:frame.caption});
          }
          links.hidden=!urls.length;
          while(links.childElementCount>urls.length)links.lastChild.remove();
          urls.forEach(({href,title,name,caption},i)=>{
            const a=links.children[i]||document.createElement('a');
            if(!a.parentNode){a.target='_blank';a.rel='noopener noreferrer';links.append(a);}
            const label=caption||(urls.length===1?'看同刻分布':name+'分布');
            if(a.href!==href){
              a.href=href;a.title=title+'，在新窗口查看数值分布';
              a.textContent=label+' ↗';
            }
          });
        };
        ctx.links();
      }
     for(const node of wrap.querySelectorAll('[data-tm-object]')){
       const r=rowsById.get(node.dataset.tmObject);
       node.dataset.rlStatus=r.tag;
       if(s.kind==='room'&&!cfg.overlay&&r.tag!=='none')RoomState.mark(node,r.tag);
       node.setAttribute('aria-pressed',String(ids.has(r.id)&&!r.disabled));
       const desc=text(r);
       node.setAttribute('aria-label',desc);node.querySelector('title').textContent=desc;
       node.onpointerenter=node.onfocus=()=>{if(ctx.overlay)ctx.overlay.inspect(r);else note.textContent=desc;};
       node.onpointerleave=node.onblur=()=>{if(ctx.overlay)ctx.overlay.inspect(null);else reset();};
     }
     ctx.rows=rowsById;
     ctx.overlay=cfg.overlay?.({wrap,all,visible,level,chosen:held[0],note,paired:s.value.paired,
       live:()=>live()&&wrap.isConnected&&s.open});
     ctx.overlay?.sync();
   }
   s.repaint=()=>{if(live()&&host.isConnected&&s.open)draw();};
   function select(node,keyboard){
     const r=ctx.rows?.get(node.dataset.tmObject);
     if(!r||r.disabled||!live()||!s.open||!s.value)return;
     if(ctx.overlay?.explain?.(r)||r.inspectOnly)return;
     cfg.onSelect(r);
     if(keyboard)requestAnimationFrame(()=>focus('shape',r.id));
   }
   host.onclick=ev=>{
     ev.stopPropagation();const obj=ev.target.closest('[data-tm-object]');
     if(obj){select(obj,false);return;}
     const b=ev.target.closest('button[data-rl]');if(!b)return;
     const id=b.dataset.rl;
     if(id==='toggle')state.open=s.open=!s.open;
     if(id==='retry')read(true);
     if(id==='kind')s.kind=b.dataset.kind;
     draw();focus(id==='retry'?'toggle':id,b.dataset.kind);
     if(id==='toggle')cfg.onToggle?.(s.open);
   };
   host.oninput=ev=>ev.stopPropagation();
   host.onchange=ev=>{
     ev.stopPropagation();
     if(ev.target.dataset.rl!=='floor')return;
     s.levels[s.kind]=Number(ev.target.value);draw();focus('floor');
   };
   host.onkeydown=ev=>{
     if(ev.key==='Escape'||ev.key==='Tab')return;
     ev.stopPropagation();const obj=ev.target.closest('[data-tm-object]');
     if(!obj||!['Enter',' '].includes(ev.key))return;
     ev.preventDefault();if(!ev.repeat)select(obj,true);
   };
   draw();
 }
 return {mount,modelRows,floors,sync};
})();
