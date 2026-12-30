'use strict';
/* Saved revision + evidence pins are the only identity for this dialog. */
window.LayerReview = (() => {
 const cache=new Map();
 let active=null;
 const e=v=>esc(String(v??''));
 const label=k=>k==='Wall'?'外墙':'屋面';
 const pin=r=>({id:r.id,revision:r.revision});
 const dirty=()=>Boolean(S.dirty||S.usageDirty);
 const href=(r,check=false)=>'/?'+new URLSearchParams({panel:'editor',record:r.id,revision:r.revision,...(check?{layerCheck:1}:{})});
 const action=(k,t,more='')=>`<button type="button" data-lr="${k}" ${more}>${e(t)}</button>`;
 const link=(r,t,check=false,main=false)=>`<a class="lr-link${main?' lr-main':''}" href="${e(href(r,check))}">${e(t)}</a>`;
 function status(r){
   const bid=r?.building_id||r?.factors?.building?.id, a=S.boot?.layer_summaries?.[bid];
   if(!a)return null;
   if(r?.provenance?.snapshot_id&&a.snapshot!==r.provenance.snapshot_id)
     return {status:'unknown',reason:'此版本与当前登记不一致，请核对保存来源。'};
   return a;
 }
 function summary(id,revision){
   const object=S.saved?.id===id&&S.saved?.revision===revision?S.saved:S.boot?.records?.find(r=>r.id===id&&r.revision===revision);
   return status(object);
 }
 function badge(r){
   const s=status(r);
   return s?`<span class="lr-tag lr-${s.status}">${s.status==='legacy'?'旧层序':s.status==='unknown'?'层序待核':s.derived?'已修正':'层序已核'}</span>`:'';
 }
 function count(s){
   return [s.changed_walls&&s.changed_walls+' 面外墙',s.changed_roofs&&s.changed_roofs+' 面屋面'].filter(Boolean).join('、');
 }
 function banner(r,compact=false){
   const s=status(r);if(!s)return '';
   const info=s.status==='legacy'?[count(s)+' 沿用旧层序',
     compact?'本次仍按旧模型准备输入。要使用修正版，请先返回方案核对层序。':'部分构件的内外层排反了。可逐面核对并另存修正版，原方案和结果保留。']:
     s.status==='unknown'?['层序待核',s.reason]:
     [s.derived?'层序已修正':'层序已核对',s.walls+' 面外墙、'+s.roofs+' 面屋面已按源表核对。'+(s.derived?'旧方案和结果均保留。':'')];
   return `<div class="lr-banner lr-${s.status}${compact?' is-compact':''}" data-lr-status="${s.status}">
      <div><strong>${e(info[0])}</strong><span>${e(info[1])}</span></div>
      ${compact?'':action('open',s.status==='corrected'?'查看层序':'核对层序')}</div>`;
 }
 function header(f){
   return `<header class="lr-top"><div><p>${e(f.source.name)} · ${typeof f.source.revision==='number'?'已保存 v'+f.source.revision:'导入建筑'}</p>
     <h2 id="lr-title">外墙与屋面层序</h2></div><div>${action('refresh','重新核对',f.saving||f.loading?'disabled':'')}${action('close','关闭')}</div></header>`;
 }
 function fact(title,val){return `<div><dt>${e(title)}</dt><dd>${e(val)}</dd></div>`;}
 function which(f){
   const {report:d}=f;
   return d.details.find(row=>row.id===f.sid);
 }
 function wasChanged(d,row){return row.changed||d.repaired.includes(row.id);}
 function nav(f){
   const d=f.report;
   return `<div class="lr-tabs" role="group" aria-label="构件类型">${['Wall','Roof'].map(t=>{
      const rows=d.details.filter(v=>v.type===t),changes=rows.filter(v=>wasChanged(d,v)).length;
      return action('tab',label(t)+' '+(changes?changes+' / ':'')+rows.length+' 面',`data-kind="${t}" aria-pressed="${f.kind===t}" ${!rows.length?'disabled':''}`);
   }).join('')}</div>`;
 }
 function geometry(f){
   const d=f.report,g=d.geometry,kind=f.kind==='Wall'?'wall':'roof';
   const rows=d.details.filter(r=>r.type===f.kind);
   const options=rows.map(row=>`<option value="${e(row.id)}"${row.id===f.sid?' selected':''}>${e(row.id)} · ${e(row.zone)} · ${row.changed?'需修正':wasChanged(d,row)?'已修正':'一致'}</option>`).join('');
   const picker=`<label class="lr-row"><span>按编号</span><select aria-label="按编号选择构件" data-lr-select="surface">${options}</select></label>`;
   if(!g||typeof ThermalMap==='undefined')return `<div class="lr-left">${nav(f)}${picker}</div>`;
   const shapes=kind==='wall'?g.walls:g.roofs;
   const mapped=rows.map(row=>Object.assign({},row,{shape:shapes.find(s=>s.id===row.id&&s.zone===row.zone),kind,
       why:row.changed?'需修正':wasChanged(d,row)?'已修正':'层序一致'}));
   const levels=g.floors.filter(v=>mapped.some(r=>r.shape?.floor===v.id));
   const selected=mapped.find(r=>r.id===f.sid);
   const floor=levels.find(v=>v.id===selected?.shape?.floor);
   const here=mapped.filter(v=>v.shape&&v.shape.floor===floor?.id);
   const selector=levels.length>1?`<select aria-label="楼层" data-lr-select="level">${levels.map(v=>`<option value="${v.id}"${floor?.id===v.id?' selected':''}>${v.id+1} 层</option>`).join('')}</select>`:floor?`<span>${floor.id+1} 层</span>`:'';
   return `<div class="lr-left"><div class="lr-tools">${nav(f)}${selector}</div>
     <div class="lr-plane">${ThermalMap.plan(g,floor,kind,here,{result:true})}</div>
     <div class="lr-probe"></div>
     <div class="lr-key">${d.status==='legacy'?'<span class="lr-dot need">需修正</span>':d.repaired.length?'<span class="lr-dot fixed">已修正</span>':''}<span class="lr-dot">一致</span><span class="lr-dot now">当前选中</span></div>
     ${picker}</div>`;
 }
 function millimetres(v){return Number((v*1000).toFixed(3));}
 // Each strip uses physical thickness. Compact cells below preserve the layer order for very thin layers.
 function strip(layers,title,variant,colors){
   let pos=0;const total=layers.reduce((sum,l)=>sum+l.thickness,0);
   return `<div class="lr-pack ${variant}"><div class="lr-line"><b>${e(title)}</b><span>${millimetres(layers.reduce((sum,l)=>sum+l.thickness,0))} mm</span></div>
      <svg class="lr-ruler" viewBox="0 0 1000 26" preserveAspectRatio="none" aria-hidden="true">${layers.map(l=>{
        const x=pos,w=l.thickness/total*1000;pos+=w;
        return `<rect class="lr-m${colors.get(l.material_id)}" x="${x}" y="0" width="${w}" height="26"><title>${e(l.name)} · ${millimetres(l.thickness)} mm</title></rect>`;
      }).join('')}</svg>
      <ol data-cols="${Math.min(4,layers.length)}">${layers.map(l=>`<li><span><i class="lr-m${colors.get(l.material_id)}"></i>${e(l.name)}</span><b>${millimetres(l.thickness)} <small>mm</small></b></li>`).join('')}</ol>
   </div>`;
 }
 function compare(f){
   const d=f.report,row=which(f);if(!row)return '';
   const change=wasChanged(d,row);
   const type=label(row.type),flip=d.repaired.includes(row.id);
   const colors=new Map([...new Set(row.after.map(l=>l.material_id))].map((k,i)=>[k,i%6]));
   const before=flip?[...row.after].reverse():row.before;
   const end=row.type==='Roof'?'屋面上方':'室外';
   const position=d.geometry?.walls?.find(w=>w.id===row.id)?.direction;
   const custom=d.decisions?.[row.id]==='keep'||d.library.includes(row.id);
   const msg=change?(flip?(custom?'底层已修正 · 另用自定义构造':'已修正'):'需修正'):'层序一致';
   const edit=[...d.manual,...d.inherited].find(m=>m.id===row.id);
   const other=d.overrides?.includes(row.id);
   return `<div class="lr-right">
      <div class="lr-line"><h3>${e(row.id)} <small>${position?e(position)+'向':''}${type} · ${e(row.zone)}</small></h3><span class="lr-pill${row.changed?' need':''}">${msg}</span></div>
      <div class="lr-way"><b>${end}</b><i></i><b>室内</b></div>
      ${change?strip(before,flip?'修正前':'原模型','old',colors):''}
      ${strip(row.after,change?(flip?'修正后':'按源表修正后'):'当前与源表一致','new',colors)}
      <p class="lr-tail">色带按实际厚度绘制，同色为同种材料。${row.footing?'地基墙也引用此构造，已同步核对。':''}${d.library.includes(row.id)?'此处显示建筑底层构造，方案另选的整套构造仍保留。':edit?'此处显示建筑底层构造，方案的手工设置见下方。':other?'此面另有手工设置，图中仅对照建筑原构造。' :''}</p>
   </div>`;
 }
 function confirmEdits(f){
   const d=f.report;
   if(!d.manual.length&&!d.library.length&&!d.inherited.length&&!d.overrides?.length)return '';
   const manual=d.manual.length?d.manual:d.inherited;
   const decisions=d.existing?.choices||d.decisions;
   const untouched=(d.overrides||[]).filter(id=>!manual.some(m=>m.id===id));
   return `<div class="lr-manual"><h3>方案中的材料修改</h3>
      ${untouched.length?`<p>另有 ${untouched.length} 面登记了逐层设置。与原构造相同的参数随建筑修正，其余未涉及的设置保留。</p>`:''}
      ${d.library.length?`<p>${d.library.length} 面使用构造库。保留已选的整套构造和方向。</p>`:''}
      ${manual.map(m=>`<div class="lr-edit"><strong>${e(m.id)}</strong><div>
      ${m.deltas.map(x=>`<div>${x.slot?(x.pos?'内侧':'外侧'):e(x.name)+' · 原第 '+(x.pos+1)+' 层'} · ${e(x.field)}　${e(x.was)} → ${e(x.value)}${m.already||x.slot||x.pos===x.dest||['keep','reset'].includes(decisions?.[m.id]||f.choices[m.id])?'':'（随材料到第 '+(x.dest+1)+' 层）'}</div>`).join('')}
      </div>${m.needs_choice&&d.status==='legacy'&&!d.existing?`<select data-lr-select="edit" data-id="${e(m.id)}" aria-label="${e(m.id)} 手工改层处理">
      ${[['','请选择'],['material','跟随原材料，内外表面不变'],['keep','保留手工整套层序'],['reset','采用源表，放弃此面改动']].map(([k,t])=>`<option value="${k}"${f.choices[m.id]===k?' selected':''}>${t}</option>`).join('')}</select>`:
      `<span>${m.already?'已按源表排列，保留修改':m.needs_choice?e(({material:'已随原材料迁移',keep:'保留手工整套设置',reset:'采用源表'})[decisions?.[m.id]]||'已核对'):'保留原侧光学设置'}</span>`}</div>`).join('')}
    </div>`;
 }
 function archive(f){
    const rows=f.report?.research_index;
    if(!rows?.length)return '';
    const cities=[...new Set(rows.map(x=>x.city))];
    const fixed=rows.filter(x=>x.status==='corrected');
    if(!cities.includes(f.city))f.city=fixed[0]?.city||cities[0];
    const list=rows.filter(x=>x.city===f.city);
    const title=x=>({W00:'原构造（W00）','固定A':'固定 A 面','翻面':'整栋翻面','补固定B':'固定 B 面（后补）'})[x]||x;
    const group=(status,heading)=>{
       const matches=list.filter(x=>x.status===status);
       return `<section class="lr-set ${status}"><h4>${heading} · ${matches.length} 份</h4>
         ${matches.length?matches.map(x=>`<details class="lr-record"><summary>${e(title(x.label))}</summary>
          <div><span>${e(x.ref.includes('#')?'批次与算例序号（从 0 起）':'研究目录')}</span> <code>${e(x.ref)}</code></div>
          <div>模型指纹 <code>${e(x.model)}</code></div><div>结果库指纹 <code>${e(x.sql)}</code></div></details>`).join(''):'<p>这批档案中没有对应记录。</p>'}
       </section>`;
    };
    return `<details class="lr-facts lr-archive" ${f.archiveOpen?'open':''}>
      <summary>查历史研究输入　${cities.length} 地 · 旧层序 ${rows.length-fixed.length} 份 · 已修正 ${fixed.length} 份</summary>
      <div class="lr-city"><label>研究地点 <select data-lr-select="city" aria-label="研究地点">
        ${cities.map(x=>`<option ${x===f.city?'selected':''}>${e(x)}</option>`).join('')}</select></label>
        <span>按原始模型核对 · 点方案名查看来源</span></div>
      <div class="lr-rows">${group('legacy','沿用旧层序')}${group('corrected','使用修正层序')}</div>
      <p>这里按构造层序归类。研究档案和此处导入的建筑可能使用不同的外表面太阳吸收率。修正层序不会把研究档案的光学设置带进方案。选地点只筛选档案，旧结果不能当作修正后的结果。</p>
    </details>`;
 }
 function source(f){
   const d=f.report;const dt=n=>String(n).padStart(2,'0');
   return `<details class="lr-facts" ${f.expanded?'open':''}><summary>核对依据与保留范围</summary>
     <p>按 DeST 源表中的材料层号核对朝外的一侧。旧转换曾把部分构件的绘图方向当成材料方向，导致内外顺序相反。已分别核对温控和自然室温模型。${d.footings?'同步核对 '+d.footings+' 处地基墙引用。':''}</p>
     <dl>${fact('地点',d.sites.join('、'))}${fact('房间与步长',d.rooms+' 间 · '+d.step+' 分钟')}
     ${fact('统计时段',dt(d.period[0])+'-'+dt(d.period[1])+' 至 '+dt(d.period[2])+'-'+dt(d.period[3]))}
     ${fact('原库指纹',d.original_sha?.slice(0,12))}${fact('温控模型指纹',d.model_sha.slice(0,12))}</dl>
     <p>保留房间、作息、气象、温控、测点与表面光学。临时加选的输出、旧预算和结果留在原计算记录中。新方案要重新核对输入和预算。</p>
     ${d.parent?link(d.parent,'查看原方案'):''}
   </details>`;
 }
 function main(f){
    const d=f.report;
    if(!d||d.status==='unknown')return `<div class="lr-state"><h3>${d?'层序待核':f.loading?'正在核对原始材料与两份模型…':'暂时未能核对'}</h3>
     <p>${e(d?.reason||f.error||'正在读取这个保存版本的源表和模型。')}</p>
     ${f.loading?'':action('refresh','重试')}</div>`;
    const was=d.status==='legacy',fixed=d.repaired.length;
    const head=was?'共 '+(d.changed_walls+d.changed_roofs)+' 面需要调整':fixed?'已修正 '+fixed+' 面':'层序与源表一致';
    const sub=was?'旧版导入时，'+count(d)+'的内外层顺序颠倒。':d.walls+' 面外墙和 '+d.roofs+' 面屋面均已逐面核对。';
    const items=d.details.filter(x=>wasChanged(d,x));
    return `<div class="lr-brief"><div><strong>${head}</strong><span>${e(sub)}</span></div>
       ${items.length>1?`<div class="lr-next">${action('prev','‹','aria-label="上一处变化"')}<span>${items.findIndex(x=>x.id===f.sid)>=0?(items.findIndex(x=>x.id===f.sid)+1)+' / '+items.length:'查看变化'}</span>${action('next','›','aria-label="下一处变化"')}</div>`:''}
      </div>
      <div class="lr-content">${geometry(f)}${compare(f)}</div>
      ${confirmEdits(f)}${archive(f)}${source(f)}
      ${d.barrier?`<p class="lr-warning">${e(d.barrier)} ${d.source_building.id!==d.source.id?link(d.source_building,'核对原建筑',true):''}</p>`:''}`;
 }

 function footer(f){
    const d=f.report;
    const prior=d?.existing||f.done;
    const pending=d?.manual?.filter(x=>x.needs_choice&&!f.choices[x.id]).length||0;
    const legacy=d?.status==='legacy';
    let info=d?.status==='corrected'?'已按外侧到室内的顺序核对。':'本次核对不修改数据。',buttons='';
    if(legacy&&!d.barrier){
      if(prior){
        info=f.done&&!f.done.reused?'修正版已另存，原方案与结果保留。':'此版本已有修正版，不会重复另存。';
        buttons=link(prior,'打开修正版',false,true);
      }else{
        info=dirty()?'请先保存或撤销当前编辑，再另存修正版。':pending?'还有 '+pending+' 面手工修改需要确认。':
          '一次修正全部 '+(d.changed_walls+d.changed_roofs)+' 面。另存为新方案，原方案与结果保留。';
        buttons=action('save',f.saving?'正在核验并另存…':'另存修正版',`class="primary" ${(dirty()||pending||f.saving)?'disabled':''}`);
      }
    }else if(d?.parent){buttons=link(d.parent,'查看原方案');}
    return `<footer class="lr-foot"><div role="status">${f.submitError?`<span class="lr-error">${e(f.submitError)}</span>`:e(info)}</div>${buttons}</footer>`;
 }
 // Keep the geometry at scale. When labels won't fit, the focus/hover line and list still give the full ID.
 function fitLabels(svg){
   if(!svg?.isConnected||!svg.clientWidth)return;
   const lines=Array.from(svg.querySelectorAll('.tm-line'),l=>l.getBBox());
   const texts=Array.from(svg.querySelectorAll('text:not([hidden])'),t=>[t,t.getBBox()]);
   const point=svg.createSVGPoint();
   for(const [t,box] of texts){
     const x=box.x-1,y=box.y-1,right=x+box.width+2,bot=y+box.height+2;
     const crosses=lines.some(a=>a.x-5<right&&a.x+a.width+5>x&&a.y-5<bot&&a.y+a.height+5>y);
     const zone=t.classList.contains('tm-neighbor')?t.previousElementSibling:t.closest('[data-tm-object]')?.querySelector('.tm-zone');
     const outside=zone?.isPointInFill&&[x,(right+x)/2,right].some(u=>[y,bot].some(v=>{
       point.x=u;point.y=v;return !zone.isPointInFill(point);
     }));
     if(crosses||outside)t.setAttribute('hidden','');
   }
   const line=svg.querySelector('[aria-pressed=true] .tm-line');
   if(line){
     const at=line.getPointAtLength(line.getTotalLength()/2);
     const marker=document.createElementNS('http://www.w3.org/2000/svg','circle');
     for(const [key,value] of Object.entries({cx:at.x,cy:at.y,r:9,class:'lr-pin','aria-hidden':'true'}))marker.setAttribute(key,value);
     svg.appendChild(marker);
   }
 }
 function wireMap(dialog){
    const svg=dialog.querySelector('.tm-plan'),tag=dialog.querySelector('.lr-probe');
    if(!svg||!tag)return;
    const restore=()=>{tag.textContent=svg.querySelector('[aria-pressed=true]')?.getAttribute('aria-label')||'选择构件查看层序';};
    function mark(e){
      const el=e.target.closest('[data-tm-object]');
      if(el)tag.textContent=el.getAttribute('aria-label');else restore();
    }
    restore();
    svg.addEventListener('pointerover',mark);
    svg.addEventListener('pointerleave',restore);
    svg.addEventListener('focusin',mark);
    svg.addEventListener('focusout',restore);
    if(dialog.open)fitLabels(svg);else requestAnimationFrame(()=>fitLabels(svg));
 }
 function paint(f,top){
    if(!active||active.f!==f)return;
    const dialog=active.dialog;
    const scroll=top??dialog.querySelector('.lr-body')?.scrollTop??f.top??0;
    const old=dialog.contains(document.activeElement)?document.activeElement:null;
    const key=old?.dataset.lrSelect, cmd=old?.dataset.lr, row=old?.dataset.tmObject;
    dialog.innerHTML=header(f)+'<div class="lr-body">'+main(f)+'</div>'+footer(f);
    for(const el of dialog.querySelectorAll('[data-tm-object]')){
      const r=f.report.details.find(x=>x.id===el.dataset.tmObject);
      el.setAttribute('aria-pressed',String(r.id===f.sid));
      el.dataset.layer=r.changed?'need':wasChanged(f.report,r)?'fixed':'same';
    }
    wireMap(dialog);
    if(f.saving)for(const el of dialog.querySelectorAll('select[data-lr-select=edit]'))el.disabled=true;
    const ref=key?Array.from(dialog.querySelectorAll('[data-lr-select]')).find(x=>x.dataset.lrSelect===key&&x.dataset.id===old.dataset.id):
      cmd?[...dialog.querySelectorAll('[data-lr]')].find(x=>x.dataset.lr===cmd&&(cmd!=='tab'||x.dataset.kind===f.kind)):
      row?[...dialog.querySelectorAll('[data-tm-object]')].find(x=>x.dataset.tmObject===f.sid):null;
    ref?.focus({preventScroll:true});
    const body=dialog.querySelector('.lr-body');
    body.scrollTop=scroll;
    if(f.report&&f.locateCity){
      f.locateCity=false;
      requestAnimationFrame(()=>{
        const view=dialog.querySelector('.lr-archive');
        if(view?.isConnected)body.scrollTop+=view.getBoundingClientRect().top-body.getBoundingClientRect().top-14;
      });
    }
 }
 function choose(f,row){
    if(row){f.kind=row.type;f.sid=row.id;}
 }
 async function fetchReview(f){
    if(f.loading||f.saving)return;
    f.loading=true;f.error='';f.submitError='';const previous=f.report;
    f.report=null;paint(f);
    try{
      const data=await api('/api/layer-order/review',pin(f.source));
      if(data.source.id!==f.source.id||data.source.revision!==f.source.revision)throw Error('收到的核对内容与当前版本不一致。');
      f.report=data;
      if(previous?.review_key!==data.review_key){f.choices={};f.done=null;}
      const selected=data.details.find(row=>row.id===f.sid)||data.details.find(row=>wasChanged(data,row))||data.details[0];
      choose(f,selected);
      if(S.boot.layer_summaries?.[f.bid]&&S.boot.layer_summaries[f.bid].snapshot===data.snapshot){
        const old=S.boot.layer_summaries[f.bid];
        Object.assign(old,{status:data.status,reason:data.reason,changed_walls:data.changed_walls,changed_roofs:data.changed_roofs,walls:data.walls,roofs:data.roofs});
      }
    }catch(err){f.error=err.message;}
    finally{f.loading=false;paint(f,f.top);}
 }
 async function save(f){
    if(f.loading||f.saving||f.done||f.report?.existing||dirty()||f.report?.status!=='legacy'||f.report.barrier)return;
    if(S.saved?.id!==f.source.id||S.saved?.revision!==f.source.revision){f.submitError='已切换方案，请关闭后重新核对。';paint(f);return;}
    f.saving=true;f.submitError='';paint(f);
    try{
      f.done=await api('/api/layer-order/save',{...pin(f.source),review_key:f.report.review_key,confirmed:true,choices:f.choices});
      f.report.existing=f.done;
      try{
        await bootstrap();
        if(S.view==='editor'&&!dirty()&&!document.querySelector('#input-workflow-dialog[open]'))render();
      }catch(_){ /* The deep link below works even if the sidebar could not refresh. */ }
    }catch(err){f.submitError=err.message;}
    finally{f.saving=false;paint(f);}
 }
 function open(trigger,city=''){
    if(active||!status(S.saved))return;
    const record=S.saved;
    const id=JSON.stringify([record.id,record.revision,record.provenance.snapshot_id,record.record_sha256]);
    let f=cache.get(id);
    if(!f){
      f={source:{...pin(record),name:record.name},bid:record.factors.building.id,kind:'Wall',sid:'',choices:{},top:0};
      cache.set(id,f);
      if(cache.size>10)for(const [k,s] of cache){if(!s.loading&&!s.saving&&k!==id){cache.delete(k);break;}}
    }
    if(city){f.city=city;f.archiveOpen=true;f.locateCity=true;}
    const dialog=document.createElement('dialog');
    dialog.id='layer-review';dialog.setAttribute('aria-labelledby','lr-title');
    document.body.appendChild(dialog);active={dialog,f};
    function dismiss(){
      if(active?.dialog!==dialog)return;
      f.top=dialog.querySelector('.lr-body')?.scrollTop||0;
      active=null;dialog.close();dialog.remove();
      if(trigger?.isConnected)trigger.focus({preventScroll:true});
    }
    dialog.addEventListener('cancel',ev=>{ev.preventDefault();dismiss();});
    dialog.addEventListener('toggle',event=>{if(event.target.matches('.lr-facts')&&event.target.isConnected)f[event.target.matches('.lr-archive')?'archiveOpen':'expanded']=event.target.open;},true);
    dialog.addEventListener('keydown',ev=>{
      if(ev.target.hasAttribute('data-tm-object')&&['Enter',' '].includes(ev.key)){
        ev.preventDefault();ev.stopPropagation();ev.target.dispatchEvent(new MouseEvent('click',{bubbles:true}));
      }
    });
    dialog.addEventListener('click',ev=>{
      ev.stopPropagation();
      if(ev.target===dialog){
        const r=dialog.getBoundingClientRect();
        if(ev.clientX<r.left||ev.clientX>r.right||ev.clientY<r.top||ev.clientY>r.bottom)dismiss();
        return;
      }
      const el=ev.target.closest('[data-lr],[data-tm-object]');if(!el)return;
      const key=el.dataset.lr;
      if(key==='close'){dismiss();return;}
      if(key==='refresh'){f.top=dialog.querySelector('.lr-body')?.scrollTop||0;void fetchReview(f);return;}
      if(key==='save'){void save(f);return;}
      const d=f.report;
      if(!d)return;
      if(el.hasAttribute('data-tm-object'))choose(f,d.details.find(x=>x.id===el.dataset.tmObject));
      if(key==='tab'&&el.dataset.kind!==f.kind){
        const rows=d.details.filter(x=>x.type===el.dataset.kind);
        choose(f,rows.find(x=>wasChanged(d,x))||rows[0]);
      }
      if(['prev','next'].includes(key)){
        const list=d.details.filter(x=>wasChanged(d,x));
        const i=list.findIndex(x=>x.id===f.sid),step=key==='prev'?-1:1;
        choose(f,list[(i<0?(step===1?0:list.length-1):(i+step+list.length)%list.length)]);
      }
      paint(f);
    });
    dialog.addEventListener('change',ev=>{
      ev.stopPropagation();
      const t=ev.target,d=f.report,op=t.dataset.lrSelect;
      if(!op||!d)return;
      if(op==='city'){f.archiveOpen=true;f.city=t.value;f.locateCity=true;}
      if(op==='surface')choose(f,d.details.find(x=>x.id===t.value));
      if(op==='level'){
        const shapes=f.kind==='Wall'?d.geometry.walls:d.geometry.roofs;
        const rows=d.details.filter(x=>x.type===f.kind&&shapes.some(y=>x.id===y.id&&y.floor===Number(t.value)));
        choose(f,rows.find(row=>wasChanged(d,row))||rows[0]);
      }
      if(op==='edit'){f.choices[t.dataset.id]=t.value;}
      paint(f);
    });
    if(!f.loading&&!f.report)void fetchReview(f);else paint(f);
    dialog.showModal();
    dialog.querySelector('[data-lr=close]')?.focus({preventScroll:true});
    dialog.querySelector('.lr-body').scrollTop=f.top;
 }
 document.addEventListener('click',event=>{
   const button=event.target.closest('[data-lr=open]');
   if(button){event.preventDefault();event.stopPropagation();open(button);}
 },true);
 return {badge,banner,summary,open};
})();
