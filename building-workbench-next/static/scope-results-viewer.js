/* Focused views reuse the scheme draft and validated result datasets. */
S.scopeViewer=null;S.resultViewer=null;
const scopeViewPositions=new Map(),scopeOriginalPanel=scopePanel;
function scopeViewKey(){return JSON.stringify([S.id,S.saved?.revision]);}
function scopeViewStatus(){return JSON.stringify(S.record.factors.scope)===JSON.stringify(S.saved.factors.scope)?'与本方案保存版一致':'范围有未保存修改';}
scopePanel=function(){const s=S.record.factors.scope;return `<div class="focused-launcher"><div><h2>地点与时段</h2><p><strong>${s.site_ids.length} 个地点</strong> · ${scopePeriod(s.period)}</p><p>${s.site_ids.slice(0,4).map(id=>esc(S.boot.sites[id]?.name||id)).join('、')}${s.site_ids.length>4?' 等':''}</p><p class="muted">${scopeViewStatus()}</p></div><button class="primary" data-scope-view="open">查看范围与气象</button></div>`;};
function scopeViewDialog(){let d=document.getElementById('scope-viewer');if(d)return d;d=document.createElement('dialog');d.id='scope-viewer';d.setAttribute('aria-labelledby','scope-view-title');document.body.append(d);
 d.addEventListener('cancel',e=>{e.preventDefault();closeScopeViewer();});
 d.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b||b.disabled)return;e.stopPropagation();const v=S.scopeViewer;if(!v||v.pending)return;rememberScopeViewer();const op=b.dataset.scopeView;
  if(op==='close'){closeScopeViewer();return;}if(op==='edit'||op==='view'){v.mode=op;renderScopeViewer();return;}
  const child=['save','library','weather'].includes(b.dataset.scopeTool)||b.dataset.weatherAction||b.dataset.chinaScope;
  if(child){v.suspended=true;d.close();}v.pending=true;
  try{await action(b);}catch(error){v.message=error.message;}finally{v.pending=false;if(child){const childDialog=document.querySelector('dialog[open]');if(childDialog){childDialog.addEventListener('close',resumeScopeViewer,{once:true});}else resumeScopeViewer();}else renderScopeViewer();}
 });return d;}
function rememberScopeViewer(){const v=S.scopeViewer;if(!v||v.suspended)return;const d=scopeViewDialog();v.scroll[v.mode]=d.querySelector('.focused-body')?.scrollTop||0;v.listScroll=d.querySelector('.scope-site-list')?.scrollTop??v.listScroll??0;const details=d.querySelectorAll('.focused-body details');if(v.mode==='edit')v.openDetails=Array.from(details).map(x=>x.open);}
function renderScopeViewer(){const v=S.scopeViewer;if(!v||v.suspended)return;const d=scopeViewDialog(),s=S.record.factors.scope,sites=s.site_ids.map(id=>S.boot.sites[id]||{id,name:id});const old=d.contains(document.activeElement)?document.activeElement:null,focus=old?.dataset.site?['data-site',old.dataset.site]:old?.dataset.period?['data-period',old.dataset.period]:old?.id?['id',old.id]:null;
 const content=v.mode==='edit'?scopeOriginalPanel():`<h3>${scopePeriod(s.period)} · ${sites.length} 个地点</h3><p class="muted">这里核对计算范围；计算进度与已有结果在队列和结果索引中查看。</p><div class="table-wrap"><table class="table"><thead><tr><th>已选地点</th><th>气候 / 地区</th><th>气象来源</th></tr></thead><tbody>${sites.map(x=>`<tr><td>${esc(x.name)}</td><td>${esc(x.climate||'未分类')} · ${esc(x.country||'')}</td><td><button data-scope-tool="weather" data-weather-site="${esc(x.id)}">查看气象详情</button></td></tr>`).join('')}</tbody></table></div>`;
 d.innerHTML=`<header class="viewer-head"><div><p class="muted">${esc(S.record.name)} · ${esc(planVersionLabel(S.saved))}</p><h2 id="scope-view-title" tabindex="-1">${v.mode==='edit'?'编辑计算范围':'范围与气象'}</h2></div><div class="actions">${v.mode==='edit'?'<button data-scope-view="view">← 返回范围查看</button>':!readonly()?'<button class="primary" data-scope-view="edit">编辑地点与时段</button>':''}<button data-scope-view="close">关闭</button></div></header><div class="focused-body">${content}</div><footer class="viewer-foot"><div><p data-scope-view-status>${scopeViewStatus()}</p><p class="muted">关闭保留当前草稿；回主页面保存方案版本。</p><p role="status">${esc(v.message||'')}</p></div><button data-scope-view="close">关闭并返回方案</button></footer>`;
 if(!d.open)d.showModal();const target=focus?Array.from(d.querySelectorAll('['+focus[0]+']')).find(x=>x.getAttribute(focus[0])===focus[1]):null;(target||d.querySelector('#scope-view-title')).focus({preventScroll:true});if(v.mode==='edit'){d.querySelectorAll('.focused-body details').forEach((x,i)=>{if(v.openDetails?.[i]!==undefined)x.open=v.openDetails[i];});const list=d.querySelector('.scope-site-list');if(list)list.scrollTop=v.listScroll||0;}d.querySelector('.focused-body').scrollTop=v.scroll[v.mode]||0;
}
function closeScopeViewer(restore=true){const v=S.scopeViewer;if(!v||v.pending)return;rememberScopeViewer();scopeViewPositions.set(v.key,{scroll:v.scroll,listScroll:v.listScroll,openDetails:v.openDetails});S.scopeViewer=null;scopeViewDialog().close();scopeViewDialog().replaceChildren();document.documentElement.classList.remove('focused-view-open');if(restore){render();requestAnimationFrame(()=>{scrollTo({top:v.mainY,behavior:'instant'});document.querySelector('[data-scope-view="open"]')?.focus({preventScroll:true});});}}
function resumeScopeViewer(){setTimeout(()=>{const v=S.scopeViewer;if(!v||!v.suspended)return;if(document.querySelector('dialog[open]'))return;v.suspended=false;renderScopeViewer();},0);}
const focusedPreviousConfiguration=configurationAction;
configurationAction=async function(b){if(b.dataset.scopeView==='open'){const key=scopeViewKey();S.scopeViewer={key,mode:'view',scroll:{},...scopeViewPositions.get(key),mainY:scrollY};document.documentElement.classList.add('focused-view-open');renderScopeViewer();return true;}return focusedPreviousConfiguration(b);};
for(const type of ['input','change'])document.addEventListener(type,e=>{if(!e.target.closest('#scope-viewer'))return;rememberScopeViewer();queueMicrotask(()=>{document.querySelector('[data-scope-view-status]')?.replaceChildren(document.createTextNode(scopeViewStatus()));});},true);

const sourceBatchDetail=batchDetail,sourceComparisonDetail=comparisonSiteDetail;
batchDetail=function(){return '';};comparisonSiteDetail=function(){return '';};
function resultViewDialog(){let d=document.getElementById('result-viewer');if(d)return d;d=document.createElement('dialog');d.id='result-viewer';d.setAttribute('aria-labelledby','result-view-title');document.body.append(d);d.addEventListener('cancel',e=>{e.preventDefault();closeResultViewer();});d.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;e.stopPropagation();if(b.dataset.resultDetail==='close')closeResultViewer();else if(b.dataset.resultTab){const v=S.resultViewer;v.scroll[v.tab]=d.querySelector('.focused-body').scrollTop;v.tab=b.dataset.resultTab;renderResultViewer();}});return d;}
function resultViewContent(v){const comparison=v.kind==='comparison',data=comparison?S.comparisonData:S.executionResults;
 const raw=comparison?sourceComparisonDetail(data):sourceBatchDetail(data),t=document.createElement('template');t.innerHTML=raw;const source=t.content.firstElementChild;if(!source)return null;
 // Numeric headings share the same alignment as their values; text columns
 // (months, rooms, system types) keep their existing left alignment.
 for(const table of source.querySelectorAll('table')){const rows=Array.from(table.querySelectorAll('tbody tr'));Array.from(table.querySelectorAll('thead th')).forEach((th,i)=>{if(rows.length&&rows.every(row=>row.children[i]?.classList.contains('num')))th.classList.add('num');});}
 const row=source.firstElementChild,title=row.querySelector('h3')?.textContent||'结果明细';row.remove();let current='summary';const groups={summary:'',detail:'',evidence:''};
 for(const el of source.children){let group=current;if(el.matches('.review-note,.comparison-review')||el.classList.contains('warning'))group='evidence';else if(el.matches('h3,h4')&&(!comparison||/月度|逐房间/.test(el.textContent)))group=current='detail';groups[group]+=el.outerHTML;}
 if(!comparison){const r=data.results.find(r=>r.index===S.batchSelected);if(r.loads)groups.summary=sensibleLoadSummary(r.loads,'所选时段显热需求',3)+groups.summary;else if(r.temperature_extrema)groups.summary+=`<p>室温范围 ${format(r.temperature_extrema.min_C,2)} ～ ${format(r.temperature_extrema.max_C,2)} °C</p>`;}
 const hx=comparison?ThermalLibrary.pair(data.sites?.find(r=>r.site_id===v.key),data):ThermalLibrary.result(data.results.find(r=>r.index===S.batchSelected));
 if(hx)groups.summary=hx+groups.summary;
 if(!comparison&&v.origin?.purpose){
  const note=scopePurposeNote(v.origin);
  for(const key of Object.keys(groups))groups[key]=note+(groups[key]||'<p>当前结果没有此类明细。未提供的数据不补零。</p>');
 }
 const history=comparison?LayerHistory.site(data.sites.find(row=>row.site_id===S.comparisonSelected)):
  LayerHistory.batch(data.results.find(row=>row.index===S.batchSelected));
 if(history)for(const key of Object.keys(groups))groups[key]=history+(groups[key]||'<p>当前结果没有此类明细。未提供的数据不补零。</p>');
 return {title,groups};
}
function renderResultViewer(){const v=S.resultViewer;if(!v)return;const content=resultViewContent(v);if(!content){closeResultViewer();return;}const d=resultViewDialog();d.innerHTML=`<header class="viewer-head"><div><p class="muted">${v.kind==='comparison'?'双方已读取的配对结果':'当前批次已读取的结果'}</p><h2 id="result-view-title" tabindex="-1">${esc(content.title)}</h2></div><button data-result-detail="close">← 返回结果列表</button></header><nav class="focused-tabs" aria-label="结果明细">${[['summary','结论'],['detail','月度与房间分解'],['evidence','来源与核查']].map(([k,label])=>`<button data-result-tab="${k}" aria-pressed="${v.tab===k}">${label}</button>`).join('')}</nav><div class="focused-body">${content.groups[v.tab]||'<p>当前结果没有此类明细。未提供的数据不补零。</p>'}</div><footer class="viewer-foot"><p class="muted">保留原列表筛选；完整批次与对照数据仍从结果主页面导出。</p><button data-result-detail="close">返回结果列表</button></footer>`;if(v.origin){d.querySelectorAll('[data-result-detail="close"]').forEach(b=>b.textContent='返回四格对照');d.querySelector('.viewer-foot p').textContent='原核验批次 '+S.executionResults.id+' · 第 '+(v.key+1)+' 个算例';}if(!d.open)d.showModal();d.querySelector('#result-view-title').focus({preventScroll:true});d.querySelector('.focused-body').scrollTop=v.scroll[v.tab]||0;}
const batchCasePositions=new WeakMap();
function openResultViewer(kind,key,origin=null){
 const row=kind==='batch'?S.executionResults?.results.find(r=>r.index===key):null;
 const previous=row&&batchCasePositions.get(row);
 S.resultViewer={kind,key,row,origin,tab:previous?.tab||'summary',scroll:{...previous?.scroll},mainY:scrollY};document.documentElement.classList.add('focused-view-open');renderResultViewer();}
function closeResultViewer(restore=true){const v=S.resultViewer;if(!v)return;
 if(v.row){v.scroll[v.tab]=resultViewDialog().querySelector('.focused-body')?.scrollTop||0;batchCasePositions.set(v.row,{tab:v.tab,scroll:v.scroll});}
 S.resultViewer=null;S.batchSelected=null;S.comparisonSelected=null;resultViewDialog().close();resultViewDialog().replaceChildren();document.documentElement.classList.remove('focused-view-open');if(v.origin){S.executionResults=v.origin.previous.results;S.batchSelected=v.origin.previous.selected;v.origin.trigger.focus({preventScroll:true});return;}if(restore)requestAnimationFrame(()=>{scrollTo({top:v.mainY,behavior:'instant'});const selector=v.kind==='batch'?'[data-batch-case]':'[data-comparison-site]',key=v.kind==='batch'?'batchCase':'comparisonSite';Array.from(document.querySelectorAll(selector)).find(b=>b.dataset[key]===String(v.key))?.focus({preventScroll:true});});}
const focusedPreviousBatchAction=batchResultsAction;
batchResultsAction=async function(b){if(b.dataset.batchCase!==undefined){S.batchSelected=Number(b.dataset.batchCase);openResultViewer('batch',S.batchSelected);return true;}return focusedPreviousBatchAction(b);};
const focusedPreviousComparisonAction=comparisonDetailAction;
comparisonDetailAction=function(b){if(b.dataset.comparisonSite){S.comparisonSelected=b.dataset.comparisonSite;openResultViewer('comparison',S.comparisonSelected);return true;}return focusedPreviousComparisonAction(b);};
const focusedPreviousRender=render;
render=function(){if(S.scopeViewer&&(S.scopeViewer.key!==scopeViewKey()||S.view!=='editor'||S.factor!=='scope')){S.scopeViewer.pending=false;closeScopeViewer(false);}rememberScopeViewer();focusedPreviousRender();renderScopeViewer();if(S.resultViewer)renderResultViewer();};
