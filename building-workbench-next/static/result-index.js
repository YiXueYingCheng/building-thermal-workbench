/* Discovery links only. Numerical results remain in their original pinned views. */
S.resultIndex=null;S.resultIndexError='';S.resultIndexFilter={query:'',kind:'all',building:'',step:''};
S.resultIndexLimits={comparison:20,batch:20,historical:20};S.resultIndexOrigin=null;
let resultIndexTarget='';
let resultIndexFlight=null;
function loadResultIndex(){
 if(resultIndexFlight)return resultIndexFlight;
 S.resultIndexLoading=true;S.resultIndexError='';
 resultIndexFlight=(async()=>{try{S.resultIndex=await api('/api/result-index');}catch(error){S.resultIndexError=error.message;}finally{S.resultIndexLoading=false;resultIndexFlight=null;}})();return resultIndexFlight;
}
function resultIndexRecords(row){return row.kind==='batch'?[row.record]:Object.values(row.sides);}
function resultIndexAll(){const d=S.resultIndex;return d?[...d.comparisons,...d.batches,...d.historical]:[];}
function resultIndexMatches(row,terms){
 const f=S.resultIndexFilter;
 if(f.kind!=='all'&&row.kind!==f.kind)return false;
 return resultIndexRecords(row).some(r=>{
  const steps=row.actual_steps||[r.step_minutes];
  if(f.building&&r.building_id!==f.building||f.step&&!steps.some(s=>String(s)===f.step))return false;
  const names=row.kind==='batch'?(row.site_names||[]):r.site_names;
  return matchesResultScope(terms,[row.name,row.id,row.status,r.name,r.id,String(r.revision),'v'+r.revision,r.building,...r.material_summary,...names],r.period,steps);
 });
}
function resultIndexFacts(r){return `${esc(r.building)} · ${esc(periodLabel(r.period))} · ${r.step_minutes} min · ${r.site_names.length<=3?esc(r.site_names.join('、'))+' · ':''}${r.site_count} 地点 · ${esc(modes[r.mode]||r.mode)}`;}
function resultIndexVersion(r){return `<button class="index-version" data-index-record="${esc(r.id)}" data-index-revision="${esc(r.revision)}">查看绑定方案 · ${esc(planVersionLabel(r))}</button>`;}
function resultIndexCard(row){
 const buttons=`<button class="${row.kind!=='batch'||hasVerifiedBatchResult(row)?'primary':''}" data-index-open="${esc(row.id)}">${row.kind==='comparison'?'选择批次并读取配对结果':row.kind==='batch'?batchResultLinkText(row):'查看已迁入的 15 min 历史结果'}</button>${row.archive_scope?'':row.kind==='batch'?`<button data-ra-batch="${esc(row.id)}" title="检查文件是否齐全，以及可继续进行哪些分析">检查结果文件</button>`:''}${row.kind!=='historical'&&!row.archive_scope?`<button data-index-exports="${esc(row.id)}">查看已导出数据包</button>`:''}`;
 if(row.kind==='batch'){
  const r=row.record,names=row.site_names||[],single=row.site_count===1&&names.length===1;
  const title=single?names[0]:row.name,subtitle=single?row.name:resultSitePreview(names);
  const step=row.case_count===1&&row.actual_steps?.length===1?row.actual_steps[0]+' min':row.step_label;
  return `<article class="index-card index-batch" id="index-${esc(row.id)}" data-index-kind="batch">
  <div class="index-batch-head"><div><h3>${esc(title)}</h3><span class="list-period">${esc(resultPeriodTitle(r.period))} · ${esc(step)}</span></div><span class="tag">${esc(row.status)}</span></div>
  <p class="list-record-sub">${esc(subtitle)} · ${esc(planVersionLabel(r))} · ${row.site_count} 地点 · ${row.case_count} 算例</p>
  <div class="actions">${buttons}${row.case_count===1&&hasVerifiedBatchResult(row)&&!row.archive_scope?'<button data-external-go="batch" data-source-id="'+esc(row.id)+'">查看本次建筑与构造</button>':''}</div>
  <details class="index-source"><summary>方案与登记详情</summary><p>${esc(r.building)} · 方案时段 ${esc(periodLabel(r.period))} · 方案设定 ${r.step_minutes} min · 方案完整范围 ${r.site_count} 地点</p>
  <p>${r.material_summary.map(esc).join('；')}</p>${researchInputNoteMarkup(r.research_input_note,true)}
  <p>${esc(batchCountSummary(row.counts))}${row.adopted_count?' · 已并入 '+row.adopted_count+' 项补算':''} · ${esc(readableTime(row.created))} · 批次 ${esc(row.id.slice(-8))}</p>${row.archive_scope?'<p>'+esc(row.archive_scope)+'</p>':resultIndexVersion(r)}</details></article>`;
 }
 return `<article class="index-card" id="index-${esc(row.id)}" data-index-kind="${row.kind}"><div class="row"><h3>${esc(row.name)}</h3><span class="tag">${row.kind==='historical'?'只读历史快照':esc(comparisonMetricLabels[row.metric]||row.metric)}</span></div><div class="grid2">${['left','right'].map(side=>{const r=row.sides[side];return `<div class="index-side"><strong>${side==='left'?'基准':'研究'}：${esc(r.name)}</strong><p class="muted">${esc(planVersionLabel(r))} · ${resultIndexFacts(r)}</p><p class="index-recipe">${r.material_summary.map(esc).join('；')}</p>${researchInputNoteMarkup(r.research_input_note,true)}${row.kind==='comparison'?`<p class="muted">绑定此版本的批次 ${r.batch_ids.length}${r.historical?' · 有原正式历史来源':''}</p>`:''}</div>`;}).join('')}</div>${row.kind==='comparison'?`<p class="muted">保存于 ${esc(readableTime(row.created))}。${['left','right'].every(s=>row.sides[s].batch_ids.length||row.sides[s].historical)?'双方已有登记来源，读取时再核对可配对地点。':'至少一侧尚缺登记来源，可打开查看具体情况。'}</p>`:'<p class="muted">原平台正式全球 15 min；保留原比较口径。后续 5 min 与新建筑批次列在上方。</p>'}<div class="actions">${buttons}</div></article>`;
}
function resultIndexRows(){
 const all=resultIndexAll(),terms=resultSearchTerms(S.resultIndexFilter.query),rows=all.filter(r=>resultIndexMatches(r,terms));
 const labels={batch:'计算批次',comparison:'已保存的比较',historical:'原平台历史'};
 return `<p class="list-count" role="status">匹配 ${rows.length} / ${all.length} 条入口</p>`+(Object.entries(labels).map(([kind,label])=>{
  const group=rows.filter(r=>r.kind===kind);
  if(!group.length)return '';
  if(kind==='batch'&&terms.length)group.sort((a,b)=>Number(hasVerifiedBatchResult(b))-Number(hasVerifiedBatchResult(a)));
  return `<section class="index-group" id="result-index-${kind}"><h2>${label} <span class="tag">${group.length}</span></h2>${group.slice(0,S.resultIndexLimits[kind]).map(resultIndexCard).join('')}${group.length>S.resultIndexLimits[kind]?`<button data-index-more="${kind}">再显示 20 条</button>`:''}</section>`;
 }).join('')||'<p class="empty">没有匹配的记录。可调整搜索条件或清除筛选。</p>');
}
function resultIndexView(){
 const d=S.resultIndex,f=S.resultIndexFilter;
 const head=`<div class="row"><h1>结果索引</h1><div class="row"><button data-external-go="results">外部历史结果</button>${SavedStudy.entry()}${SavedStudy.entry(null,"map")}${SavedStudy.entry(null,"compare")}<a class="button" href="/research-flow.html">用中文提问 · 屋面与室温</a><a class="button" href="/agent-tasks.html">按对象查读数</a><button data-action="refresh-result-index">刷新索引</button></div></div>`;
 if(!d)return `<section class="section">${head}<p role="status">${esc(S.resultIndexError?'索引读取失败：'+S.resultIndexError:'正在读取索引…')}</p></section>`;
 const records=resultIndexAll().flatMap(resultIndexRecords);
 const buildings=[...new Map(records.map(r=>[r.building_id,r.building])).entries()].sort((a,b)=>a[1].localeCompare(b[1]));
 const steps=[...new Set([...records.map(r=>r.step_minutes),...d.batches.flatMap(b=>b.actual_steps||[])])].sort((a,b)=>a-b);
 return `<section class="section" id="result-index">${head}${externalProjectSlot('results')}<p class="index-read-at muted" role="status">${esc(S.resultIndexError?'刷新失败：'+S.resultIndexError:S.resultIndexLoading?'正在刷新索引…':'读取于 '+readableTime(d.read_at||d.checked_at))}</p>
 <div class="index-filter"><label class="field">搜索地点、月份或方案<input id="result-index-query" type="search" value="${esc(f.query)}" placeholder="地点与月份可一起输入"></label><label class="field">记录类型<select id="result-index-kind">${options([['all','全部类型'],['comparison','已保存的比较'],['batch','计算批次'],['historical','原平台历史']],f.kind)}</select></label><label class="field">建筑<select id="result-index-building">${options([['','全部建筑'],...buildings],f.building)}</select></label><label class="field">求解步长<select id="result-index-step">${options([['','全部步长'],...steps.map(s=>[String(s),s+' min'])],f.step)}</select></label><button data-action="clear-result-index-filter">清除筛选</button></div>${d.issues.length?`<details class="warning index-issues"><summary>${d.issues.length} 条记录未纳入索引，需核对</summary>${d.issues.map(x=>`<p>${esc(x.id)}：${esc(x.message)}</p>`).join('')}</details>`:''}<div id="result-index-rows">${resultIndexRows()}</div><details class="index-source"><summary>索引范围与核对口径</summary><p>${esc(d.note)}</p></details></section>`;
}
function resultIndexReturnView(){
 return S.resultIndexOrigin&&['compare','execution','editor','results'].includes(S.view)?'<div class="index-return"><button data-action="return-result-index">← 返回结果索引</button><span class="muted">保留上次搜索和筛选</span></div>':'';
}
function finishResultIndexNavigation(){
 if(!resultIndexTarget)return;const target=document.getElementById(resultIndexTarget);resultIndexTarget='';
 if(target){target.tabIndex=-1;target.focus({preventScroll:true});target.scrollIntoView({block:'start'});}else window.scrollTo({top:0});
}
async function resultIndexAction(button){
 const a=button.dataset.action;
 if(a==='refresh-result-index'){await loadResultIndex();return true;}
 if(a==='clear-result-index-filter'){S.resultIndexFilter={query:'',kind:'all',building:'',step:''};S.resultIndexLimits={comparison:20,batch:20,historical:20};return true;}
 if(button.dataset.indexMore){S.resultIndexLimits[button.dataset.indexMore]+=20;return true;}
 if(a==='return-result-index'){S.view='result-index';if(!S.resultIndex)await loadResultIndex();resultIndexTarget='index-'+S.resultIndexOrigin;return true;}
 if(button.dataset.indexRecord){
  const r=resultIndexAll().flatMap(resultIndexRecords).find(r=>r.id===button.dataset.indexRecord&&String(r.revision)===button.dataset.indexRevision);if(!r)throw Error('未找到此保存版本，请刷新索引。');
  await loadRecord(r.id,r.revision);S.resultIndexOrigin=button.closest('[data-index-kind]').id.slice(6);S.view='editor';resultIndexTarget='plan-activity';return true;
 }
 const id=button.dataset.indexOpen||button.dataset.indexExports;if(!id)return false;
 const row=resultIndexAll().find(r=>r.id===id);if(!row)throw Error('未找到此入口，请刷新索引。');
 const previous={...S,comparisonSources:{...S.comparisonSources}};
 try{
  if(row.kind==='batch'){
   await loadBatchResults(id,true);await loadExecution();S.view='execution';resultIndexTarget='execution-results';
   if(button.dataset.indexExports)await refreshExportHistory('batch',id);
  }else if(row.kind==='comparison'){
   await bootstrap();await openSavedComparison(id,true);resultIndexTarget='comparison-results';
   if(button.dataset.indexExports)await refreshExportHistory('comparison',id);
  }else{S.results=await api('/api/results');S.view='results';resultIndexTarget='legacy-result-purpose';}
  S.resultIndexOrigin=id;return true;
 }catch(error){Object.assign(S,previous);resultIndexTarget='';throw error;}
}
document.addEventListener('input',event=>{
 if(event.target.id!=='result-index-query')return;S.resultIndexFilter.query=event.target.value;S.resultIndexLimits={comparison:20,batch:20,historical:20};document.getElementById('result-index-rows').innerHTML=resultIndexRows();
});
document.addEventListener('change',event=>{
 const key={'result-index-kind':'kind','result-index-building':'building','result-index-step':'step'}[event.target.id];if(!key)return;
 S.resultIndexFilter[key]=event.target.value;S.resultIndexLimits={comparison:20,batch:20,historical:20};document.getElementById('result-index-rows').innerHTML=resultIndexRows();
});
