/* A saved-plan overview. All adoption stays in the existing explicit preview workflow. */
S.sourceOverview=null;S.sourceOverviewError='';S.sourceOverviewFilter={query:'',status:'all',archived:false};S.sourceLegacyOpen=false;
let sourceOverviewFlight=null;
function loadSourceOverview(){
 if(sourceOverviewFlight)return sourceOverviewFlight;
 S.sourceOverviewLoading=true;S.sourceOverviewError='';
 sourceOverviewFlight=(async()=>{try{S.sourceOverview=await api('/api/source-overview');}catch(error){S.sourceOverviewError=error.message;}finally{S.sourceOverviewLoading=false;sourceOverviewFlight=null;}})();
 return sourceOverviewFlight;
}
const sourceScopes={all:'全部方案',updates:'有登记更新',attention:'需核对来源'};
const sourceOpenRows=new Set();
let sourceListScroll=0;
let sourcePageScroll=0;
function sourceOverviewMatches(row){
 const f=S.sourceOverviewFilter;
 if(!f.archived&&row.archived || f.status==='updates'&&!row.update_count || f.status==='attention'&&!row.needs_attention)return false;
 const words=f.query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
 const haystack=[row.name,row.building,row.id,planVersionLabel(row),
  ...row.components.flatMap(c=>[c.label,c.current?.name,c.latest?.name]),
  ...row.weather_updates.flatMap(w=>[w.name,...w.updates.map(u=>u.name)])].filter(Boolean).join(' ').toLocaleLowerCase();
 return words.every(word=>haystack.includes(word));
}
function sourceScopeControls(){
 const f=S.sourceOverviewFilter,rows=(S.sourceOverview?.records||[]).filter(r=>f.archived||!r.archived);
 const counts={all:rows.length,updates:rows.filter(r=>r.update_count>0).length,attention:rows.filter(r=>r.needs_attention).length};
 return Object.entries(sourceScopes).map(([k,label])=>`<button type="button" data-source-scope="${k}" aria-pressed="${f.status===k}"><span>${label}</span><b>${counts[k]}</b></button>`).join('');
}
function sourceVersion(v){return v.name+' v'+v.revision;}
function sourceComponent(c,r){
 const update=c.status==='update_available'&&c.latest;
 return `<div class="source-component"><strong>${esc(c.label)}</strong>
 <div>${c.current?'<small>当前绑定</small>'+esc(sourceVersion(c.current)):'使用方案内取值 · 未绑定库版本'}
 ${c.status==='unbound'?'':`<small>${esc(c.note)}</small>`}
 ${c.local_changes?'<p class="warning">方案内材料有单独修改，采用库更新前请核对。</p>':''}</div>
 ${update?`<div><small>库中可用</small><span>${esc(sourceVersion(c.latest))}</span><button data-source-overview="preview" data-source-kind="${esc(c.kind)}" data-source-plan="${esc(r.id)}">预览${esc(c.label)}差异</button></div>`:''}</div>`;
}
function sourceRow(r){
 const key=r.id+'@'+r.record_sha256;
 const changes=r.components.filter(c=>c.status==='update_available'&&c.current&&c.latest)
  .map(c=>c.label+' · '+sourceVersion(c.current)+' → '+sourceVersion(c.latest));
 if(r.weather_updates.length)changes.push(r.weather_updates.length+' 个地点有气象更新');
 const summary=r.issues[0]||changes.join('　·　')||(r.needs_attention?'展开查看绑定情况':'');
 const status=r.needs_attention?'需核对来源':r.update_count?r.update_count+' 项登记更新':'暂无登记更新';
 return `<details class="source-plan-row" id="source-plan-${esc(r.id)}" data-source-row="${esc(key)}"${sourceOpenRows.has(key)?' open':''}>
 <summary><span class="source-row-main"><strong>${esc(r.name)}</strong><small>${esc(planVersionLabel(r))} · ${esc(r.building)} · ${r.site_count} 地点${r.archived?' · 已归档':''}</small>
 ${summary?`<span class="source-row-change">${esc(summary)}</span>`:''}</span>
 <span class="source-state${r.needs_attention?' attention':r.update_count?' updated':''}">${esc(status)}</span></summary>
 <div class="source-row-body"><div class="source-components">${r.components.map(c=>sourceComponent(c,r)).join('')}</div>
 ${r.weather_updates.map(w=>`<div class="source-site-update"><div><strong>${esc(w.name)}</strong><small>${w.updates.map(u=>esc(u.name)+(u.eligible?'':' · 当前不可选用')).join('、')}</small>
 ${w.reference_required?'<p class="warning">该地点绑定控制参考或日历，更换气象前需重建参考。</p>':''}</div>
 <button data-source-overview="weather" data-source-plan="${esc(r.id)}" data-source-site="${esc(w.id)}">查看地点更新</button></div>`).join('')||'<p class="muted">选用地点暂无气象更新登记。</p>'}
 ${r.issues.map(x=>`<p class="warning">${esc(x)}</p>`).join('')}
 <div class="actions"><button data-source-overview="open" data-source-plan="${esc(r.id)}">核对来源与更新</button><button data-source-overview="plan" data-source-plan="${esc(r.id)}">查看此保存版</button></div></div></details>`;
}
function sourceOverviewRows(){
 const rows=(S.sourceOverview?.records||[]).filter(sourceOverviewMatches);
 return rows.map(sourceRow).join('')||'<p class="empty">没有符合条件的方案。可切换范围或清除筛选。</p>';
}
function sourceOverviewView(){
 const d=S.sourceOverview,f=S.sourceOverviewFilter;
 const status=S.sourceOverviewError?'读取失败，可刷新重试。'+S.sourceOverviewError:S.sourceOverviewLoading?'正在核对来源登记…':d?'上次核对 '+readableTime(d.checked_at):'正在读取方案来源…';
 return `<section class="section source-page" id="source-overview"><header class="source-heading"><div><h1>方案来源与更新</h1>
 <p class="muted">查看最新保存版的材料、建筑使用配置和气象来源。</p></div><button data-source-overview="refresh" ${S.sourceOverviewLoading?'disabled':''}>刷新概览</button></header>
 <p class="source-read-status" role="status">${esc(status)}</p>
 ${S.dirty||S.usageDirty?'<p class="warning">当前编辑有未保存修改。请先保存或撤销，再切换方案核对来源。</p>':''}
 ${d?`<div class="source-scopes" aria-label="筛选方案来源" role="group">${sourceScopeControls()}</div>
 <div class="source-filters"><label class="field">查找方案或来源<input id="source-overview-query" type="search" value="${esc(f.query)}" placeholder="方案名、建筑、材料或气象更新"></label>
 <label class="check"><input id="source-overview-archived" type="checkbox"${f.archived?' checked':''}>包含已归档</label><button data-source-overview="clear">清除筛选</button></div>
 <p class="source-match-count" role="status">显示 ${d.records.filter(sourceOverviewMatches).length} 个方案</p>
 <div id="source-overview-rows" tabindex="0" aria-label="方案来源列表">${sourceOverviewRows()}</div>`:''}</section>`;
}
function redrawSourceRows(){
 const list=document.getElementById('source-overview-rows');
 if(!list)return;
 document.querySelector('.source-match-count').textContent='显示 '+S.sourceOverview.records.filter(sourceOverviewMatches).length+' 个方案';
 list.innerHTML=sourceOverviewRows();list.scrollTop=sourceListScroll;
}
function updateSourceScopeButtons(){
 const group=document.querySelector('.source-scopes');
 if(!group)return;
 const focused=group.contains(document.activeElement)?document.activeElement.dataset.sourceScope:null;
 group.innerHTML=sourceScopeControls();
 if(focused)group.querySelector('[data-source-scope="'+focused+'"]')?.focus({preventScroll:true});
}
const beforeSourceRender=render;
render=function(){
 if(S.view!=='sources')return beforeSourceRender();
 const previous=document.getElementById('source-overview'),focused=previous?.contains(document.activeElement)?document.activeElement:null;
 const query=focused?.id==='source-overview-query';
 const range=query?[focused.selectionStart,focused.selectionEnd]:null;
 const row=focused?.closest('[data-source-row]')?.id;
 const scope=focused?.dataset.sourceScope;
 const action=focused?.dataset.sourceOverview;
 const focusId=focused?.id;
 beforeSourceRender();
 const list=document.getElementById('source-overview-rows');
 if(list)list.scrollTop=sourceListScroll;
 if(!focused)return;
 const anchor=row?document.getElementById(row):document.getElementById('source-overview');
 const next=focusId?document.getElementById(focusId):scope?anchor?.querySelector('[data-source-scope="'+scope+'"]'):
  action?anchor?.querySelector('[data-source-overview="'+action+'"]'):row?anchor?.querySelector('summary'):null;
 next?.focus({preventScroll:true});
 if(query&&next)next.setSelectionRange(...range);
};
document.addEventListener('scroll',event=>{
 if(event.target.id==='source-overview-rows'&&event.target.isConnected)sourceListScroll=event.target.scrollTop;
},true);
document.addEventListener('toggle',event=>{
 const el=event.target,key=el.dataset?.sourceRow;
 if(!key||!el.isConnected)return;
 if(el.open)sourceOpenRows.add(key);else sourceOpenRows.delete(key);
},true);
const sourcesViewBeforeOverview=sourcesView;
sourcesView=function(){return sourceOverviewView()+`<details class="section source-legacy-panel" id="source-legacy-records"${S.sourceLegacyOpen?' open':''}><summary>原平台迁移记录与已有输入包</summary><div class="source-legacy-body">${S.sourceLegacyOpen?migrationInputsMarkup():''}</div></details>`;};
let migrationInputsFlight=null;
function migrationInputsMarkup(){
 if(S.bundlesLoaded)return '<button data-source-overview="retry-inputs">刷新输入包列表</button>'+sourcesViewBeforeOverview().replace('<h1>来源与迁移核对</h1>','<h2>原平台迁移核对</h2>');
 return `<p role="status">${esc(S.bundlesError||'正在读取迁移记录与输入包…')}</p>${S.bundlesError?'<button data-source-overview="retry-inputs">重试读取输入包</button>':''}`;
}
function loadMigrationInputs(){
 if(migrationInputsFlight)return migrationInputsFlight;
 S.bundlesError='';
 migrationInputsFlight=(async()=>{try{S.bundles=await api('/api/model-inputs');S.bundlesLoaded=true;}catch(e){S.bundlesError=e.message;S.bundlesLoaded=false;}finally{migrationInputsFlight=null;const slot=document.querySelector('.source-legacy-body');if(slot)slot.innerHTML=migrationInputsMarkup();}})();return migrationInputsFlight;
}
const renderWeatherBeforeOverview=renderWeatherImport;
renderWeatherImport=function(){renderWeatherBeforeOverview();if(!S.weatherImport?.fromOverview)return;
 const back=weatherDialog().querySelector('[data-weather-action="close"]');
 if(back){back.dataset.sourceOverview='back';back.textContent='返回来源概览';}
};
function backToSourceOverview(){
 closeWeatherImport();void openListLocally('sources');
 window.scrollTo({top:sourcePageScroll,behavior:'instant'});
}
document.addEventListener('click',event=>{
 if(S.weatherImport?.fromOverview&&event.target.closest?.('[data-source-overview="back"]')){
  event.stopImmediatePropagation();backToSourceOverview();
 }
},true);
document.addEventListener('cancel',event=>{
 if(S.weatherImport?.fromOverview&&event.target.id==='weather-import-dialog'){
  event.preventDefault();event.stopImmediatePropagation();backToSourceOverview();
 }
},true);
async function sourceOverviewAction(button){
 const action=button.dataset.sourceOverview;if(!action)return false;
 if(action==='refresh'){await loadSourceOverview();return true;}
 if(action==='clear'){S.sourceOverviewFilter={query:'',status:'all',archived:false};sourceListScroll=0;return true;}
 if(action==='retry-inputs'){await loadMigrationInputs();return true;}
 const r=S.sourceOverview?.records.find(r=>r.id===button.dataset.sourcePlan);if(!r)throw Error('方案概览已变化，请刷新后重试。');
 if(S.dirty||S.usageDirty)throw Error('当前方案或建筑配置还有未保存修改，请先保存或撤销，再切换来源核对对象。');
 const starting=[S.id,S.saved?.revision,S.view],epoch=listViewEpoch;
 const stillHere=()=>listViewEpoch===epoch&&S.view===starting[2]&&S.id===starting[0]&&S.saved?.revision===starting[1]&&!S.dirty&&!S.usageDirty;
 await bootstrap();if(!stillHere())return true;const current=S.boot.records.find(x=>x.id===r.id);
 if(!current||current.revision!==r.revision){await loadSourceOverview();render();throw Error('该方案已有新的保存版本，概览已刷新，请重新选择。');}
 if(!await loadRecord(r.id,r.revision,stillHere))return true;
 sourcePageScroll=window.scrollY;S.view='editor';S.resultIndexOrigin=null;render();
 if(action==='plan')return true;
 openWeatherImport('sources');const m=S.weatherImport;m.fromOverview=true;
 if(action==='weather'){
  if(!S.record.factors.scope.site_ids.includes(button.dataset.sourceSite)){closeWeatherImport();throw Error('所选地点已不在该方案中，请刷新概览。');}
  m.old=button.dataset.sourceSite;m.next='';
 }
 await refreshComponentUpdates(m);
 if(S.weatherImport!==m)return true;
 if(action==='preview'&&!m.componentError){
  const kind=button.dataset.sourceKind,shown=r.components.find(c=>c.kind===kind)?.latest;
  const latest=m.components?.components.find(c=>c.kind===kind&&c.status==='update_available')?.latest;
  if(!shown||!latest||shown.id!==latest.id||shown.sha256!==latest.sha256||shown.revision!==latest.revision){
   m.componentError='库版本已变化，请返回来源概览刷新后再预览。';
  }else{
   const preview=weatherDialog().querySelector('[data-component-update="preview"][data-component-kind="'+kind+'"]');
   if(preview)await configurationAction(preview);
  }
 }
 if(S.weatherImport===m){
  renderWeatherImport();
  if(action==='preview')weatherDialog().querySelector('.component-update-preview,.component-source-updates .warning')?.scrollIntoView({block:'nearest'});
 }
 return true;
}
document.addEventListener('input',event=>{
 if(event.target.id!=='source-overview-query')return;
 S.sourceOverviewFilter.query=event.target.value;sourceListScroll=0;redrawSourceRows();
});
document.addEventListener('change',event=>{
 if(event.target.id!=='source-overview-archived')return;
 S.sourceOverviewFilter.archived=event.target.checked;sourceListScroll=0;
 updateSourceScopeButtons();redrawSourceRows();
});
document.addEventListener('toggle',event=>{
 const el=event.target;
 if(el.id!=='source-legacy-records'||!el.isConnected)return;
 S.sourceLegacyOpen=el.open;
 if(el.open){
  el.querySelector('.source-legacy-body').innerHTML=migrationInputsMarkup();
  if(!S.bundlesLoaded&&!S.bundlesError)void loadMigrationInputs();
 }
},true);
