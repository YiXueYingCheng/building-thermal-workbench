/* Show what the actual output writers request, without saving a revision or a model. */
const ThermalOutputs=(()=>{
const h=v=>esc(String(v??'')), fmt=n=>Number(n).toLocaleString('zh-CN');
const fields={outside:'外表面温度',inside:'内表面温度',inward:'内表面导热流密度',air:'房间室温'};
const stages={main:'主结果',layer:'材料层',fixed:'固定测点',envelope:'整栋详细',extra:'本次加选',warmup:'预热核验',meter:'计量表'};
const groups={sensible:'房间冷热',supply:'除湿与总量',comfort:'室内温湿度',actions:'温控过程',roof:'屋面与外墙',layer:'材料层',fixed:'固定测点'};
const origins={main:'主结果已含',saved:'方案已设',envelope:'整栋已含',new:'本次新增'};
const labels={
 'Zone Air System Sensible Heating Rate':'房间空气系统显热供暖功率','Zone Air System Sensible Cooling Rate':'房间空气系统显热制冷功率',
 'NaturalGas:Facility':'整栋天然气用量','Electricity:Facility':'整栋用电',
 'DistrictHeatingWater:Facility':'整栋区域供热','DistrictCooling:Facility':'整栋区域供冷',
 'Zone Air Temperature':'室内空气温度','Zone Air Relative Humidity':'室内相对湿度',
 'Zone Mean Air Temperature':'热区平均空气温度','Site Outdoor Air Drybulb Temperature':'室外干球温度',
 'Zone People Sensible Heating Energy':'人员显热得热量','Zone Electric Equipment Total Heating Energy':'电气设备总得热量',
 'Zone People Occupant Count':'房间人数','Schedule Value':'日程值','Zone Operative Temperature':'房间操作温度',
 'Zone Ideal Loads Zone Sensible Heating Energy':'房间供暖显热量','Zone Ideal Loads Zone Sensible Cooling Energy':'房间制冷显热量',
 'Surface Outside Face Temperature':fields.outside,'Surface Inside Face Temperature':fields.inside,
 'Surface Inside Face Conduction Heat Transfer Rate per Area':fields.inward
};
const rate=(f,step)=>f==='Timestep'?`每 ${step} 分钟`:({Daily:'逐日',Hourly:'逐时',Monthly:'逐月',RunPeriod:'全时段',Annual:'逐年',Detailed:'系统小步'})[f]||f;
const unit=u=>({'C':'℃','W/m2':'W/m²','W/m^2':'W/m²'})[u]||u;
const sharedRequest=(r,scope)=>r.selection.some(i=>scope.selected[i].sources.length>1);
const action=(key,label,css='')=>`<button type="button" class="${css}" data-ol="${key}">${h(label)}</button>`;
const jump='<button type="button" class="th-link" data-therm-action="list">查看输出清单</button>';

// The first hint is local. It uses the same object identity as the model, including a
// shared room across different surfaces. Totals in the preview always come from the server.
function overlap(config,faces,q,fromFixed,step){
 const byName=new Map(faces.map(f=>[f.name,f.zone])), chosen=new Set(q.surfaces), near=new Map();
 for(const wall of chosen){
   const zone=byName.get(wall);
   if(!zone)continue;
   if(!near.has(zone))near.set(zone,[]);
   near.get(zone).push(wall);
 }
 const rooms=new Map(),sameWall=new Map();
 for(const pt of config.points){
   const zone=byName.get(pt.wall)||pt.zone;
   for(const f of pt.fields){
     if(f==='air'&&near.has(zone)){
       if(!rooms.has(zone))rooms.set(zone,new Set());
       rooms.get(zone).add(pt.wall);
     }else if(f!=='air'&&chosen.has(pt.wall)){
       if(!sameWall.has(pt.wall))sameWall.set(pt.wall,new Set());
       sameWall.get(pt.wall).add(fields[f]||f);
     }
   }
 }
 const n=rooms.size+[...sameWall.values()].reduce((s,x)=>s+x.size,0);
 if(!n)return '';
 const same=config.frequency===q.frequencies.roof;
 const subject=fromFixed?'02 本次加选':'03 固定测点';
 const lines=[];
 for(const [zone,walls] of rooms){
   const left=near.get(zone).join('、'),right=[...walls].join('、');
   lines.push(left===right?`${left} 对应的 ${zone} 房间室温`:`02 的 ${left} 与 03 的 ${right} 都记录 ${zone} 的房间室温`);
 }
 for(const [wall,titles] of sameWall)lines.push(wall+' 的 '+[...titles].join('、'));
 const cue=same?`与 ${subject} 共用 ${n} 项，${rate(config.frequency,step)}只存一份。`:
   `与 ${subject} 有 ${n} 项指标相同，频率不同，分别保存。02 ${rate(q.frequencies.roof,step)}，03 ${rate(config.frequency,step)}。`;
 const detail=lines.slice(0,2).join('。')+'。'+(lines.length>2?'其余对象见清单。':rooms.size&&!sameWall.size?'不同墙面或屋面的表面数据各自保留。':'');
 return `<p class="tp-shared ol-hint"><strong>${h(cue)}</strong> <span>${h(detail)}</span> ${jump}</p>`;
}

function source(s){
 const label=s.point||groups[s.group]||s.group;
 return (['fixed','layer'].includes(s.group)?'03':'02')+' · '+label+(s.layer!=null?' 第 '+s.layer+' 层':'');
}
function translated(r){
 if(labels[r.variable])return labels[r.variable];
 const m=r.variable.match(/^(.*?) Control (Mode|Previous Mode|Reference Temperature)$/);
 return m?m[1]+' '+({'Mode':'温控模式','Previous Mode':'上次温控模式','Reference Temperature':'温控参考温度'})[m[2]]:r.variable;
}
function selectedRow(r,idx,step){
 const u=unit(r.unit),shared=r.sources.length>1;
 const tags=[...r.sources].sort((a,b)=>source(a).localeCompare(source(b),'zh-CN',{numeric:true}));
 const who=tags.map(s=>`<span title="${h(groups[s.group])}">${h(source(s))}</span>`).join('');
 return `<tr data-ol-item="${idx}" data-origin="${r.origin}" data-shared="${shared}">
 <th scope="row"><b>${h(r.object)}</b>${r.zone&&r.zone!==r.object?`<small>相邻 ${h(r.zone)}</small>`:''}</th>
 <td>${h(r.label)}${u?` <small class="ol-unit">${h(u)}</small>`:''}</td>
 <td>${h(rate(r.frequency,step))}<small>${fmt(r.count)} 个读数</small></td>
 <td><span class="ol-origin ${r.origin==='new'?'is-new':''}">${h(origins[r.origin])}</span></td>
 <td><div class="ol-sources">${shared?'<b>共用</b>':''}${who}</div></td>
 </tr>`;
}
function rawRow(r,idx,scope){
 const list=r.selection.map(i=>scope.selected[i]),desc=list[0]?.label||translated(r);
 const variable=h(r.variable),all=r.object==='*',label=desc!==r.variable?`<b>${h(desc)}</b>`:'';
 return `<tr data-ol-raw="${idx}" data-origin="${h(r.origin)}" data-shared="${sharedRequest(r,scope)}">
 <th scope="row">${all?'所有适用对象 *':h(r.object)}${list.length?`<small>覆盖所选 ${list.length} 条</small>`:''}</th>
 <td>${label}<small>${variable}</small>${r.stage==='meter'&&r.variable.toLowerCase()==='naturalgas:facility'?'<small>只有模型实际设有用气设备，才会生成这张表。适用情况见「查可复用数据」。</small>':''}</td><td>${h(rate(r.frequency,scope.step))}${r.schedule?`<small>受日程 ${h(r.schedule)} 限制</small>`:''}</td>
 <td><span class="ol-origin ${r.origin==='new'?'is-new':''}">${r.from_file?'原文件':r.origin==='new'?'新增':'原有'}</span> ${h(stages[r.stage])}<small>${h(r.id)}</small></td></tr>`;
}
function filterButtons(c,raw=false){
 const values=[['all','全部',c.total],['original','原有',c.original],['added','新增',c.added],['shared',raw?'涉及共用':'其中共用',c.shared]];
 return `<div class="ol-filters" role="group" aria-label="筛选${raw?'全部请求':'所选明细'}">${values.map(([id,label,n])=>
  `<button type="button" data-filter="${id}"><span>${label}</span><b>${fmt(n)}</b></button>`).join('')}</div>`;
}
const opts=(items,value)=>items.map(([id,name])=>`<option value="${h(id)}"${id===value?' selected':''}>${h(name)}</option>`).join('');
function bar(scope,v){
 const rows=v.raw?scope.declarations:scope.selected;
 const freq=[...new Set(rows.map(r=>r.frequency))].map(f=>[f,rate(f,scope.step)]);
 return `<div class="ol-bar">
 <label class="ol-query"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg><input type="search" aria-label="搜索对象、指标或来源" placeholder="搜索房间、表面或指标" maxlength="150" value="${h(v.query)}"></label>
 <select aria-label="筛选保存频率" data-ol-rate>${opts([['','所有频率'],...freq],v.rate)}</select>
 <span class="ol-match" role="status"></span></div>`;
}
function formula(c){
 return `<div class="ol-formula"><span>02 本次加选 <b>${fmt(c.once)}</b> ＋ 03 固定 <b>${fmt(c.fixed)}</b> − 两处共用 <b>${fmt(c.both)}</b> ＝ <b>${fmt(c.total)} 条</b></span><span>共 <b>${fmt(c.points)}</b> 个读数</span></div>`;
}
function items(scope,v){
 const {selected,step,declarations}=scope;
 const tags=r=>r.sources.map(s=>source(s)+' '+groups[s.group]).join(' ');
 const terms=selected.map(r=>[r.object,r.zone,r.variable,r.label,r.unit,unit(r.unit),tags(r),origins[r.origin],...r.ids].join(' ').toLowerCase());
 const rows=v.raw?declarations:selected;
 const word=v.query.trim().toLowerCase();
 const matched=[];
 for(const [idx,r] of rows.entries()){
   if(v.rate&&r.frequency!==v.rate)continue;
   if(v.filter==='file'&&!r.from_file)continue;
   if(v.filter==='shared'&&!(v.raw?sharedRequest(r,scope):r.sources.length>1))continue;
   if(v.filter==='original'&&r.origin==='new'||v.filter==='added'&&r.origin!=='new')continue;
   if(word){
     const text=v.raw?[r.id,r.variable,r.object,translated(r),stages[r.stage],r.from_file?'原文件':'',...r.selection.map(i=>terms[i])].join(' ').toLowerCase():terms[idx];
     if(!text.includes(word))continue;
   }
   matched.push(idx);
 }
 if(v.raw){
   const rank=r=>sharedRequest(r,scope)?0:r.origin==='new'?1:r.selection.length?2:r.stage==='warmup'?3:4;
   matched.sort((a,b)=>rank(rows[a])-rank(rows[b]));
 }else{
   const rank=r=>r.sources.length>1?0:r.origin==='new'?2:1;
   const cmp=new Intl.Collator('zh-CN',{numeric:true});
   matched.sort((a,b)=>rank(rows[a])-rank(rows[b])||cmp.compare(rows[a].object,rows[b].object));
 }
 return matched;
}

function listHTML(side,v){
 const i=side.inventory,c=i.counts,raw=v.raw;
 const titles=raw?['对象','输出指标与引擎原名','保存频率','来源与请求编号']:['记录对象','指标','保存频率','原有 / 新增','由哪些选择使用'];
 let counts,advice;
 if(raw){
   const all=i.declarations,total=all.length,added=all.filter(r=>r.origin==='new').length;
   const linked=all.filter(r=>r.selection.length).length,shared=all.filter(r=>sharedRequest(r,i)).length;
   const aux=all.filter(r=>['layer','fixed'].includes(r.stage)&&!r.selection.length&&['Monthly','RunPeriod'].includes(r.frequency));
   const warmup=all.filter(r=>r.stage==='warmup').length;
   counts=filterButtons({total,original:total-added,added,shared},true);
   const first=c.total?`所选 ${fmt(c.total)} 条明细对应 ${fmt(linked)} 项请求。`:'';
   const supplement=aux.length?`另有 ${fmt(aux.length)} 项固定测点汇总。`:'';
   counts+=`<p class="ol-explain">${first}${supplement}${warmup?'含 '+warmup+' 项预热核验请求。':''}</p>`;
   advice='这里按模型的变量和计量表请求计数。带 * 的一项可覆盖多个对象，实际读数以结果为准。';
 }else{
   counts=filterButtons(c)+formula(c);
   advice='主结果、整栋详细或已保存的固定测点已包含的，归为原有。共用只计一次。';
 }
 return `<div class="ol-tabs" role="group" aria-label="清单范围">
  <button type="button" data-ol="chosen" aria-pressed="${!raw}">所选明细 <span>${fmt(c.total)}</span></button>
  <button type="button" data-ol="raw" aria-pressed="${raw}">全部请求 <span>${fmt(i.declarations.length)}</span></button>
 </div>
 <div class="ol-pane" tabindex="0" aria-label="输出清单内容">
 ${counts}
 ${i.from_file?`<div class="ol-file"><span>原文件有 <strong>${fmt(i.from_file.variables)} 项变量、${fmt(i.from_file.meters)} 项计量表</strong>。${i.from_file.missing?'请核对未匹配项。':'原频率已保留，同一请求只列一次。'}</span> <button type="button" data-ol="file" aria-pressed="${raw&&v.filter==='file'}">只看原文件</button></div>`:''}
 <p class="ol-note">${advice}</p>
 ${side.warnings.length?`<div class="ol-warning">${side.warnings.map(h).join(' ')}</div>`:''}
 ${bar(i,v)}
 <table class="${raw?'ol-raw':'ol-selected'}" aria-label="${raw?'模型输出请求':'所选输出明细'}"><thead><tr>${titles.map(t=>`<th scope="col">${t}</th>`).join('')}</tr></thead><tbody></tbody></table>
 <div class="ol-empty" hidden></div>
 </div>`;
}
function fill(d,scope,v){
 const keys=items(scope,v),limit=Math.min(keys.length,v.limit||120),raw=v.raw;
 d.querySelectorAll('[data-filter]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.filter===v.filter)));
 d.querySelector('[data-ol=file]')?.setAttribute('aria-pressed',String(raw&&v.filter==='file'));
 const base=raw?scope.declarations.length:scope.selected.length;
 d.querySelector('.ol-match').textContent=`显示 ${fmt(limit)} / ${fmt(keys.length)} ${raw?'项请求':'条'}`;
 const body=d.querySelector('tbody');
 body.innerHTML=keys.slice(0,limit).map(k=>raw?rawRow(scope.declarations[k],k,scope):selectedRow(scope.selected[k],k,scope.step)).join('');
 const table=d.querySelector('table'),empty=d.querySelector('.ol-empty');
 table.hidden=!keys.length;
 empty.hidden=keys.length>0&&limit===keys.length;
 empty.innerHTML=keys.length?(limit<keys.length?action('more','继续显示 '+fmt(Math.min(keys.length-limit,120))+' 条'):''):
   !base&&!raw?'未加选指标或固定测点。'+action('raw','查看主结果及汇总'):
   !base?'当前模型没有变量或计量表请求。':'没有符合条件的输出。'+action('clear','清除筛选');
}
function place(view,raw){
 const id=raw?'input':'chosen';
 view[id]??={raw,query:'',filter:'all',rate:'',top:0,limit:120};
 return view[id];
}
// Keep each site's reply, including an in-flight read, with its exact assessment key.
function forSite(entry,id,retry){
 if(!id||entry.data.site===id)return entry;
 entry.sites??=new Map();
 let other=entry.sites.get(id);
 if(!other||retry&&other.error){
   other={busy:true};
   entry.sites.set(id,other);
   other.wait=api('/api/thermal/assess',{...entry.payload,inventory:true,preview_site:id})
    .then(data=>{other.data=data}).catch(e=>{other.error=e.message}).finally(()=>{other.busy=false});
 }
 return other;
}
function open(trigger,get,current){
 if(!current()||document.getElementById('thermal-output-list'))return;
 const d=document.createElement('dialog');
 d.id='thermal-output-list';d.setAttribute('aria-labelledby','ol-title');
 d.innerHTML=`<header><div><h2 id="ol-title">最终输出清单</h2><div class="ol-sub"></div></div>${action('close','返回选择','ol-back')}</header>
 <div class="ol-choose"></div><div class="ol-body"></div>
 <footer><span>计算前预览 · 不保存、不启动计算</span>${action('close','关闭')}</footer>`;
 document.body.append(d);
 const body=d.querySelector('.ol-body'),sub=d.querySelector('.ol-sub'),choose=d.querySelector('.ol-choose');
 let token=0,entry,page,side,view,v;
 function save(){
   const pane=body.querySelector('.ol-pane');
   if(v&&pane)v.top=pane.scrollTop;
 }
 function finish(){
   if(!d.isConnected)return;
   token++;d.remove();
   const nav=trigger.isConnected?trigger:document.querySelector('#input-workflow-dialog .ol-open');
   nav?.focus({preventScroll:true});
 }
 function closeList(){save();d.close();finish()}
 d.addEventListener('cancel',e=>{e.preventDefault();closeList()});
 // A search input normally consumes Escape and loses its text before the dialog sees it.
 d.addEventListener('keydown',e=>{
   if(e.key==='Escape'&&!e.isComposing&&e.target.type==='search'){
     e.preventDefault();e.stopPropagation();closeList();
   }
 });
 d.addEventListener('close',finish);
 function show(){
   v=place(view,view.raw);
   body.innerHTML=listHTML(side,v);
   fill(body,side.inventory,v);
   const pane=body.querySelector('.ol-pane');
   pane.scrollTop=v.top;
 }
 function loading(){
   body.setAttribute('aria-busy','true');
   body.innerHTML='<div role="status" class="ol-loading"><b>正在核对本次输入…</b><p>可以先关闭，再次打开会接着读取。</p></div>';
 }
 async function load(retry=false){
   const seq=++token;
   save();v=null;
   entry=get(retry);
   const here=()=>seq===token&&d.open;
   if(entry?.busy){loading();await entry.wait;}
   if(!here())return;
   let site=entry?.data?.sites?.find(s=>s.id===entry.chosenSite)||entry?.data?.sites?.[0];
   page=site&&current()?forSite(entry,site.id,retry):entry;
   if(page?.busy){loading();await page.wait;}
   if(!here())return;
   body.setAttribute('aria-busy','false');
   if(!current()||!entry){
     sub.textContent='选择已改变';choose.innerHTML='';
     body.innerHTML='<p class="ol-loading">请返回当前选择，再打开清单。</p>';return;
   }
   const sites=entry.data?.sites||[];
   const cities=sites.length>1?`<label>地点<select data-ol-site>${opts(sites.map(x=>[x.id,x.name]),site.id)}</select></label>`:'';
   if(page.error||!page.data?.cases?.[0]?.inventory){
     sub.textContent=site?.name||'待核对';choose.innerHTML=cities;
     body.innerHTML=`<div class="ol-loading" role="alert"><b>未能读出清单</b><p>${h(page.error||'未收到完整的输出请求。')}</p>${action('retry','重新读取')}</div>`;return;
   }
   const cases=page.data.cases;
   side=cases.find(c=>c.mode===page.mode)||cases[0];
   const scope=side.inventory,[a,b,c,f]=scope.period;
   page.views??={};
   view=page.views[side.mode]??={raw:!scope.counts.total};
   const mode=x=>x.mode==='natural'?'自然室温':'温控';
   sub.textContent=`${site.name} · ${a} 月 ${b} 日–${c} 月 ${f} 日 · ${scope.step} 分钟求解 · ${mode(side)} · 方案 v${h(page.data.revision)}`;
   choose.innerHTML=cities+(cases.length>1?`<div role="group" aria-label="选择算例">${cases.map(x=>`<button type="button" aria-pressed="${side===x}" data-ol-mode="${h(x.mode)}">${mode(x)}</button>`).join('')}</div>`:'');
   show();
 }
 function filter(){
   v.limit=120;fill(body,side.inventory,v);
 }
 d.addEventListener('input',e=>{
   if(v&&e.target.type==='search'){v.query=e.target.value;filter();}
 });
 d.addEventListener('change',e=>{
   const el=e.target;
   if(el.hasAttribute('data-ol-site')){entry.chosenSite=el.value;void load();return;}
   if(v&&el.hasAttribute('data-ol-rate')){v.rate=el.value;filter();}
 });
 d.addEventListener('click',e=>{
   const b=e.target.closest('button');if(!b)return;
   const k=b.dataset.ol;
   if(k==='close'){closeList();return;}
   if(!current()){void load();return;}
   if(k==='retry'){void load(true);return;}
   if(b.dataset.olMode){page.mode=b.dataset.olMode;void load();d.querySelector('[data-ol-mode][aria-pressed="true"]')?.focus({preventScroll:true});return;}
   if(!v)return;
   if(b.dataset.filter){v.filter=b.dataset.filter;filter();return;}
   if(k==='more'){
     const y=body.querySelector('.ol-pane').scrollTop;
     v.limit+=120;fill(body,side.inventory,v);body.querySelector('.ol-pane').scrollTop=y;return;
   }
   if(k==='clear'){Object.assign(v,{query:'',filter:'all',rate:'',top:0,limit:120});show();body.querySelector('input').focus();return;}
   if(k==='file'){
     const on=v.raw&&v.filter==='file';save();view.raw=true;
     Object.assign(place(view,true),{filter:on?'all':'file',rate:'',query:'',top:0,limit:120});
     show();body.querySelector('[data-ol=file]')?.focus({preventScroll:true});return;
   }
   if(k==='raw'||k==='chosen'){
     save();view.raw=k==='raw';show();body.querySelector('.ol-tabs [aria-pressed="true"]').focus({preventScroll:true});
   }
 });
 d.showModal();void load();
}
return {overlap,open};
})();
