/* Viewing is local and cancellable; mutation actions retain existing guards. */
let historyViewEpoch=0;
const navigationHistoryPanel=versionHistoryPanel;
versionHistoryPanel=function(){return S.historyLoading?'<section id="version-history" class="section"><div class="row"><h2>保存版本记录</h2><button data-action="close-version-history">收起记录</button></div><p role="status">正在读取版本摘要，可继续查看其他功能…</p></section>':navigationHistoryPanel();};
let versionReads,versionReadsBoot;
async function openHistoryLocally(refresh=false){
 const epoch=++historyViewEpoch,id=S.id;
 if(versionReadsBoot!==S.boot){versionReads=new DialogReads(8);versionReadsBoot=S.boot;}
 const batches=S.execution?.batches.filter(b=>b.record_id===id).map(b=>[b.id,b.counts]);
 const key=JSON.stringify([id,S.boot.records.find(r=>r.id===id)?.revision,batches]);
 S.historyLoading=true;render();
 try{
  const value=await versionReads.read(key,()=>api('/api/version-history/'+encodeURIComponent(id)),()=>!refresh);
  if(epoch===historyViewEpoch&&S.id===id)S.history=value;
 }catch(error){if(epoch===historyViewEpoch&&S.id===id)notice(error.message,'error');}
 finally{if(epoch===historyViewEpoch){S.historyLoading=false;if(S.view==='editor')render();}}
}
async function openExecutionLocally(){S.view='execution';S.executionError='';render();scrollTo({top:0,behavior:'instant'});try{await loadExecution();}catch(e){S.executionError=e.message;}if(S.view==='execution')render();}
const navigationExecutionView=executionView;
executionView=function(){return S.execution?navigationExecutionView():`<section class="section"><h1>计算队列</h1><p role="status">${esc(S.executionError||'正在读取任务摘要，可切换到其他页面…')}</p><button data-view="execution">重新读取</button></section>`;};

S.queueQuery='';S.queueCategory='all';S.queueGroupOpen=new Set();

function queueGroups(){
 const groups=new Map();
 for(const b of S.execution?.batches||[]){
  const key=JSON.stringify([b.record_id||b.record_name,b.revision,b.output_contract]);
  if(!groups.has(key)){
   const owner=S.boot.records.find(r=>r.id===b.record_id)?.research_set;
   groups.set(key,{key,name:b.record_name,revision:b.revision,owner,batches:[]});
  }
  groups.get(key).batches.push(b);
 }
 for(const group of groups.values()){
  group.hasReruns=group.batches.some(b=>b.rerun_role);
  if(group.hasReruns){
   group.name=group.batches.find(b=>b.version_name)?.version_name||
              group.batches.find(b=>b.rerun_role==='original')?.record_name||group.name;
  }
 }
 return [...groups.values()];
}

// Desktop links only open existing records. Submission and retry use the normal confirmation flow.
function adoptedResultPin(job,sha,child){
 if(!job?.recalculations?.some(r=>r.adopted))return null;
 return {kind:'adopted',index:job.idx,site:job.site_id,attempt:job.attempt,sha,child};
}
function matchesAdoptedResult(batch,id,pin){
 const row=batch.results.find(r=>r.index===pin.index);
 const ref=row?.evidence,prior=ref?.original_failure;
 return batch.id===id&&row?.accepted===true&&row.site_id===pin.site&&
  !!prior?.adopted&&prior.batch_id===id&&prior.index===pin.index&&prior.attempt===pin.attempt&&
  !!ref.result_sha256&&(!pin.sha||ref.result_sha256===pin.sha)&&
  (!pin.child||(ref.batch_id===pin.child.batch_id&&ref.index===pin.child.index));
}
async function openPanelDestination(params){
 const kind=params.get('panel');
 S.view='execution';render();
 await loadExecution();
 if(S.view!=='execution')return;
 render();
 if(kind==='budget'){
  const review=params.get('review'),id=params.get('record'),rawRevision=params.get('revision');
  const checksum=params.get('sha'),daily=params.get('daily');
  if(['panel','review','record','revision','sha'].some(k=>params.getAll(k).length!==1)||!id||
     !/^review_[0-9a-f]{32}$/.test(review)||!/^[0-9a-f]{64}$/.test(checksum)||
     params.has('daily')&&(params.getAll('daily').length!==1||!/^[0-9a-f]{64}$/.test(daily)))
   throw Error('预算链接缺少有效的清单、方案版本或校验值，请从原方案重新打开。');
  let revision;
  try{revision=/^source_[0-9a-f]{16}$/.test(rawRevision)?rawRevision:JSON.parse(rawRevision);}
  catch{throw Error('预算链接中的方案版本无效。');}
  if(!(Number.isSafeInteger(revision)&&revision>0||typeof revision==='string'&&/^source_[0-9a-f]{16}$/.test(revision)))
   throw Error('预算链接中的方案版本无效。');
  notice('正在读取所选清单，核对保存版本和已有关联批次…');
  const workflow=await api('/api/plan-workflow',{id,revision,defer_branch:true});
  if(S.view!=='execution')return;
  const records=[...workflow.preparations,...workflow.preparation_history].filter(r=>r.id===review);
  if(workflow.id!==id||workflow.revision!==revision||records.length!==1||records[0].plan_sha256!==checksum)
   throw Error('预算与原方案版本或清单校验值不一致，请从原方案重新打开。');
  const entry=records[0],submitted=S.execution.batches.find(b=>b.review===review||b.dispatch_basis?.review===review);
  if(submitted?.dispatch_basis?.review===review&&submitted.dispatch_basis.plan_sha256!==checksum)
   throw Error('派发批次的原预算校验值已变化，请从原方案重新打开。');
  if(!entry.valid||submitted||workflow.preparation_history.includes(entry)){
   // A relocated or already used review may be read via the historical
   // verifier only. It must never become a restored, submittable plan.
   const ids=new Set((entry.lifecycle?.batches||[]).map(b=>b.id));
   if(submitted)ids.add(submitted.id);
   const linked=S.execution.batches.filter(b=>ids.has(b.id));
   if(linked.length)requestAnimationFrame(()=>linked.forEach(b=>revealPanelBatch(b)));
   notice();
   return showHistoricalBudgetPage({id:review,record_id:id,revision,plan_sha256:checksum,created:entry.created,daily});
  }
  const plan=daily?await api('/api/reference-readiness/daily-restore',{id,revision,review_id:review,plan_sha256:checksum,record_sha256:daily}):
                   await api('/api/plan-workflow/preparation',{id,revision,review});
  if(plan.id!==review||plan.plan_sha256!==checksum||plan.record_id!==id||plan.revision!==revision)
   throw Error('保存版本或预算已变化，请从控制面板重新打开。');
  if(S.view!=='execution')return;
  notice();showBudgetPage(plan,null,daily);return;
 }
 if(kind==='queue'){
  if(params.get('scope')==='attention'){S.queueCategory='attention';render();}
  if(params.get('scope')==='paused'){
   const batch=S.execution.batches.find(b=>b.mode==='pause'&&b.jobs.some(j=>j.status==='pending'&&!j.manual_start));
   if(batch){revealPanelBatch(batch);return;}
  }
  document.getElementById('execution-batches')?.scrollIntoView();return;
 }
 const batch=S.execution.batches.find(b=>b.id===params.get('batch'));
 const raw=params.get('index'),job=batch&&/^\d+$/.test(raw||'')&&batch.jobs.find(j=>j.idx===Number(raw));
 // Archived, indexed results have no active job. Open only an exact pinned
 // reading, never a retry, an adoption, or an unverified fallback.
 if(!batch&&kind==='case'&&params.get('section')==='result'&&params.has('explorer')&&
    !['selected_batch','selected_index','probe','fromBudget','thermal','compareOutputs'].some(k=>params.has(k))&&
    [...params.keys()].every(k=>params.getAll(k).length===1)&&/^\d+$/.test(raw||'')){
  const id=params.get('batch'),index=Number(raw),pin=explorerPin(params);
  await loadResultIndex();
  if(S.view!=='execution')return;
  const archived=S.resultIndex?.batches.filter(r=>r.id===id&&r.archive_scope);
  if(archived?.length===1){
   S.view='result-index';render();
   if(!await loadBatchResults(id,true,false,{index,sha:pin.sha}))return;
   const d=S.executionResults,row=d?.results.find(r=>r.index===index);
   if(!d?.archive_scope||d.id!==id||!row?.accepted||!batchCanExplore(d,row)||
      row.evidence.result_sha256!==pin.sha)throw Error('原结果标识不符，已停止定位。');
   batchLocationPicks.set(d,index);drawQueueResult();
   await openExplorer(row.evidence,null,pin);return;
  }
 }
 if(!job)throw Error('这条算例已不在当前队列，请核对批次或地点。');
 revealPanelBatch(batch,job);
 const section=params.get('section');
 if(params.get('question')==='roof' && params.get('probe')==='1' && !params.has('explorer')){
  if(kind!=='case'||section!=='result'||!['passed','reused'].includes(job.status))
   throw Error('需要自动核验通过的原算例。');
  const q=new URLSearchParams();
  for(const name of ['batch','index','sha','surface','focus','frequency','start','end']){
   if(params.getAll(name).length!==1)throw Error('研究问题缺少定位信息，请从研究页重新进入。');
   q.set(name,params.get(name));
  }
  const [answer,{summary:inv}]=await Promise.all([api('/api/research-questions?'+q),rtReadInventory(batch.id,job.idx)]);
  const request=answer.suggestion;
  if(S.view!=='execution')return;
  if(!request||request.frequency!=='Timestep'||request.sha!==inv.summary_sha256||
     request.batch!==inv.batch||request.index!==inv.index)throw Error('原问题已变化或不再需要逐步补测，请回到研究页重新核对。');
  const back='/research-questions.html?'+q;
  showProbePreview(inv,{key:request.surface,zone:request.zone},null,
    id=>inv.dictionary.some(x=>x.ReportDataDictionaryIndex===id),
    id=>location.assign('/?'+new URLSearchParams({panel:'case',section:'result',batch:batch.id,index:job.idx,sha:request.sha,explorer:1,variables:id,start:request.start,end:request.end})),
    {...request,back});
  return;
 }
 if(params.get('compareOutputs')==='1'){
  if(kind!=='case'||section!=='result'||!['passed','reused'].includes(job.status))throw Error('请先选择已核验的原批次。');
  if(await loadBatchResults(batch.id,true)&&S.executionResults?.id===batch.id){
   const row=S.executionResults.results.find(r=>r.index===job.idx);
   if(row?.evidence?.batch_id!==batch.id||row.evidence.index!==job.idx)throw Error('请从实际取值批次核对。');
   const full=params.get('tier')==='variables';
   if(full&&(!params.get('sha')||params.get('sha')!==row.evidence.result_sha256))throw Error('原批次结果已变化，请返回计算安排重新核对。');
   await openExplorer(row.evidence,null,null,full?'variables':true);
  }
  return;
 }
 if(params.has('explorer')){
  if(kind!=='case'||section!=='result'||!['passed','reused','review'].includes(job.status))
   throw Error('指定算例的结果不可用，请核对原批次。');
  const pin=explorerPin(params);
  let selected=batch.id,index=job.idx,source=null;
  if(params.has('selected_batch')||params.has('selected_index')){
   selected=params.get('selected_batch');
   const rawIndex=params.get('selected_index');
   const parent=S.execution.batches.find(b=>b.id===selected);
   if(params.getAll('selected_batch').length!==1||params.getAll('selected_index').length!==1||!/^\d+$/.test(rawIndex||''))
    throw Error('所选原批次信息不完整，请从原批次重新打开。');
   index=Number(rawIndex);
   source=adoptedResultPin(parent?.jobs.find(j=>j.idx===index),pin.sha,{batch_id:batch.id,index:job.idx});
   if(!source)throw Error('未能复核原批次与补算的关系，请从原批次重新打开。');
  }
  if(await loadBatchResults(selected,true,false,source)&&S.executionResults?.id===selected){
   const row=S.executionResults.results.find(r=>r.index===index);
   if(!row?.evidence||row.evidence.result_sha256!==pin.sha)throw Error('原结果标识不符，已停止定位。');
   await openExplorer(row.evidence,null,pin);
  }
  return;
 }
 if(section==='result'&&params.get('fromBudget')==='1'&&job.status!=='passed')
  throw Error('原任务状态已变化，请回预算页重新核对。');
 const adopted=adoptedResultPin(job,params.get('sha'));
 if(section==='result'&&(adopted||['passed','reused','review'].includes(job.status))){
  const source=params.get('fromBudget')==='1'?{index:job.idx,sha:params.get('sha')}:adopted;
  if(params.get('thermal')==='1'){
   if(!await loadBatchResults(batch.id,true,false,source)||S.executionResults?.id!==batch.id)return;
   const row=S.executionResults.results.find(r=>r.index===job.idx),ev=row?.evidence;
   if(!ev?.result_sha256||params.getAll('sha').length!==1||params.get('sha')!==ev.result_sha256||row.accepted!==true||!['passed','reused'].includes(row.status))
     throw Error('热湿记录的来源或状态已变化，请从原批次重新核对。');
   const location={batch:ev.batch_id,index:ev.index,sha:ev.result_sha256};
   for(const key of ['metric','room','grain','day'])if(params.has(key))location[key]=params.get(key);
   ThermalView.open(location);return;
  }
  if(await loadBatchResults(batch.id,true,false,source)&&S.executionResults?.id===batch.id&&S.executionResults.results.length>1){
   await openQueueCase(S.queueResultWindow,job.idx);
  }
  return;
 }
 if(job.calendar_adoption&&section==='annual-review')
  await openReview(batch.id,job.idx,job.city,'warmup_annual');
 else if(job.status==='review'||((job.status==='failed'||job.calendar_adoption)&&section==='calendar-review'))
  await openReview(batch.id,job.idx,job.city,section==='calendar-review'?'local_calendar_sensitivity':undefined);
 else if(['failed','interrupted'].includes(job.status))await openFailureDiagnostic(batch.id,job.idx);
}

function revealPanelBatch(batch,job){
 const article=document.getElementById('batch-'+batch.id);
 if(!article)return;
 const group=article.closest('details.queue-group');
 if(group){group.open=true;S.queueGroupOpen.add(group.dataset.queueGroup);}
 const cases=article.querySelector('details[data-queue-detail-kind="cases"]');
 let target=article;
 if(job&&cases){
  cases.open=true;openQueueDetails.add(cases.dataset.queueDetail);
  target=cases.querySelector('tbody')?.rows[batch.jobs.indexOf(job)]||article;
 }
 target.tabIndex=-1;target.focus({preventScroll:true});target.scrollIntoView({block:'center'});
}
function queueBatchMatches(batch,terms){
 if(!terms.length)return true;
 const labels=[batch.record_name,queueRoleLabel(batch),batch.id,batch.record_id,'v'+batch.revision,batchCountSummary(batch.counts)];
 return batch.jobs.some(job=>matchesResultScope(terms,[...labels,job.city,job.site_id,modes[job.mode]],job.period,[job.step_minutes]));
}
function queueGroupRow(group,batches){
 const id=sectionHash(group.key),jobs=batches.flatMap(b=>b.jobs),names=[...new Set(jobs.map(j=>j.city))];
 const periods=[...new Set(jobs.map(j=>resultPeriodTitle(j.period)))],steps=[...new Set(jobs.map(j=>j.step_minutes).filter(Number.isFinite))].sort((a,b)=>a-b);
 const counts={};
 for(const batch of batches)for(const [k,n] of Object.entries(batch.counts))counts[k]=(counts[k]||0)+n;
 const one=batches.length===1,singleSite=names.length===1;
 const next=one&&jobs.length===1?jobs[0].step_followup:null;
 const ready=batches.some(hasVerifiedBatchResult);
 const linkText=one?queueResultLabel(batches[0]):(ready?'选择计算结果':'选择批次')+'（'+batches.length+' 批）';
 const shortcut=next?queueFollowupButton(next,'list-open ready')
  :`<button class="list-open${ready?' ready':''}" ${one?`data-batch-results="${esc(batches[0].id)}"`:`data-queue-picker aria-controls="queue-cards-${id}"`}>${esc(linkText)}</button>`;
 const siteAsTitle=singleSite&&!group.hasReruns;
 const title=siteAsTitle?names[0]:group.name;
 const topFacts=[periods.length===1?periods[0]:periods.length+' 个计算时段',steps.length?steps.map(s=>s+' min').join(' / '):'步长待核'];
 const sub=[siteAsTitle?group.name:resultSitePreview(names),'v'+group.revision];
 if(one&&queueRoleLabel(batches[0]))sub.push(queueRoleLabel(batches[0]));
 if(!one||jobs.length>1)sub.push(batches.length+' 批 · '+jobs.length+' 个算例');
 if(one)sub.push(readableTime(batches[0].created));
 return `<article class="queue-entry has-shortcut"><details class="queue-group" data-queue-group="${esc(id)}"${S.queueGroupOpen.has(id)?' open':''}><summary>
 <span class="list-record-head"><strong>${esc(title)}</strong><span class="list-period">${esc(topFacts.join(' · '))}</span></span>
 <span class="list-record-sub">${esc(sub.join(' · '))}</span><span class="list-record-status">${esc(batchCountSummary(counts))}${next?` · 后续 v${esc(next.revision)}（${esc(next.step_minutes)} min）已通过`:''}</span>
 </summary><div class="queue-group-body" id="queue-cards-${id}">${batches.map(b=>queueBatchCard(b,true,!one||Boolean(next))).join('')}</div></details>
 ${shortcut}</article>`;
}
function queueFilteredRows(){
 const groups=queueGroups(),terms=resultSearchTerms(S.queueQuery);
 let count=0;
 const rows=[];
 for(const group of groups){
  if(S.queueCategory==='research'&&!group.owner||S.queueCategory==='other'&&group.owner)continue;
  const batches=group.batches.filter(b=>(S.queueCategory!=='attention'||queueNeedsAttention(b))&&queueBatchMatches(b,terms));
  if(!batches.length)continue;
  count+=batches.length;
  if(terms.length){
   for(const batch of batches)rows.push({group:{...group,key:batch.id},batches:[batch]});
  }else rows.push({group,batches});

 }
 if(terms.length)rows.sort((a,b)=>Number(hasVerifiedBatchResult(b.batches[0]))-Number(hasVerifiedBatchResult(a.batches[0]))||b.batches[0].created.localeCompare(a.batches[0].created));
 return `<p role="status" class="list-count">显示 ${count} / ${S.execution.batches.length} 个批次${terms.length?'':' · '+rows.length+' 个版本分组'}</p>${rows.map(r=>queueGroupRow(r.group,r.batches)).join('')||'<p class="empty">没有匹配的批次。可更换地点、月份，或调整任务范围。</p>'}`;
}
executionBatches=function(){
 return `<div class="queue-filters"><label>搜索地点、月份或方案<input id="queue-query" type="search" value="${esc(S.queueQuery)}" placeholder="地点与月份可一起输入"></label><label>任务范围<select id="queue-category">${options([['all','全部记录'],['attention','运行与待处理'],['research','对比集研究任务'],['other','其他方案与历史记录']],S.queueCategory)}</select></label></div>
 <div id="queue-groups">${queueFilteredRows()}</div>`;
};
document.addEventListener('toggle',e=>{const k=e.target.dataset?.queueGroup;if(k&&e.target.isConnected){if(e.target.open)S.queueGroupOpen.add(k);else S.queueGroupOpen.delete(k);}},true);
function refreshQueueGroups(){const p=document.getElementById('queue-groups');if(p)p.innerHTML=queueFilteredRows();}
document.addEventListener('input',e=>{if(e.target.id==='queue-query'){S.queueQuery=e.target.value;refreshQueueGroups();}});
document.addEventListener('change',e=>{if(e.target.id==='queue-category'){S.queueCategory=e.target.value;refreshQueueGroups();}});

let queueResultEpoch=0;
const batchReadingPositions=new WeakMap();
const navigationResultsMarkup=executionResults;
executionResults=function(){return S.queueResultWindow?'':navigationResultsMarkup();};
async function openQueueCase(v,index){
 v.suspended=true;
 queueResultDialog().close();
 S.batchSelected=index;
 openResultViewer('batch',index);
 resultViewDialog().addEventListener('close',()=>{if(S.queueResultWindow===v){v.suspended=false;drawQueueResult();}},{once:true});
}
function queueResultDialog(){let d=document.getElementById('queue-results-dialog');if(d)return d;d=document.createElement('dialog');d.id='queue-results-dialog';d.className='queue-results-dialog';d.setAttribute('aria-labelledby','queue-result-title');document.body.append(d);d.addEventListener('cancel',e=>{e.preventDefault();closeQueueResult();});d.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b)return;e.stopPropagation();if(b.dataset.action==='close-execution-results'){closeQueueResult();return;}const v=S.queueResultWindow;if(!v||v.pending)return;v.scroll=d.querySelector('.focused-body').scrollTop;if(b.dataset.batchCase!==undefined){await openQueueCase(v,Number(b.dataset.batchCase));return;}v.pending=true;try{await batchResultsAction(b);}catch(error){v.error=error.message;}finally{v.pending=false;drawQueueResult();}});return d;}
function drawQueueResult(){
 const v=S.queueResultWindow;if(!v||v.suspended)return;
 const d=queueResultDialog();
 const receipt=v.verified&&!v.error&&!v.pending?`<p class="muted" data-batch-read-status>${v.reused?'已读取最近核验的结果 · 登记与文件状态一致':'本次已完成内容核验'} · ${esc(readableTime(v.verified))}</p>`:'';
 d.innerHTML=`<header class="viewer-head"><h2 id="queue-result-title">计算结果与核验</h2><button data-action="close-execution-results">${S.view==='result-index'?'关闭并返回索引':v.trigger?.closest?.('#comparison-results')?'关闭并返回对照':'关闭并返回任务'}</button></header><div class="focused-body">${v.error?'<p class="warning" role="alert">'+esc(v.error)+'</p>':''}${v.pending?(v.preview?'<p role="status">正在确认上次核验后有无变化…</p><div inert>'+navigationResultsMarkup()+'</div>':'<p role="status">正在核验批次文件。可以先关闭窗口。</p>'):receipt+navigationResultsMarkup()}</div>`;
 if(v.restore&&!v.pending){
  for(const [selector,open] of [['.batch-one-filter',v.restore.filtersOpen],['.batch-basis',v.restore.basisOpen]]){
   const details=d.querySelector(selector);if(details)details.open=!!open;
  }
  v.restore=null;
 }
 if(!d.open)d.showModal();
 d.querySelector('.focused-body').scrollTop=v.scroll||0;
}
function closeQueueResult(){const v=S.queueResultWindow;if(!v)return;
 const dialog=queueResultDialog(),data=S.executionResults;
 if(!v.pending&&data?.id===v.id){
  batchReadingPositions.set(data,{table:S.batchTable,filter:{...S.batchFilter},scroll:dialog.querySelector('.focused-body').scrollTop,
   filtersOpen:dialog.querySelector('.batch-one-filter')?.open,basisOpen:dialog.querySelector('.batch-basis')?.open});
 }
 ++queueResultEpoch;S.queueResultWindow=null;queueResultDialog().close();queueResultDialog().replaceChildren();S.executionResults=null;resetBatchResults();requestAnimationFrame(()=>{scrollTo({top:v.y,behavior:'instant'});(v.trigger?.isConnected?v.trigger:document.querySelector(`[data-batch-results="${v.id}"], [data-index-open="${v.id}"]`))?.focus({preventScroll:true});});}
const recentBatchReads=new RecentViewReader();
function readBatchView(id,force){
 return recentBatchReads.read(id,force,known=>api('/api/execution/'+id+'/summary?view='+(force?'refresh':'recent')+(known?'&known='+encodeURIComponent(known):'')));
}
loadBatchResults=async function(id,reset=false,force=false,source=null){
 const epoch=++queueResultEpoch;let v=S.queueResultWindow;
 if(!v||v.id!==id){S.executionResults=null;resetBatchResults();v=S.queueResultWindow={id,y:scrollY,scroll:0,trigger:document.activeElement};}
 if(source)v.resultPin=source;
 const previous=!force&&!v.resultPin&&recentBatchReads.entries.get(id);
 if(previous)S.executionResults=previous.summary;
 v.pending=true;v.preview=Boolean(previous);v.error='';drawQueueResult();
 try{
   const read=await readBatchView(id,force);
   if(epoch!==queueResultEpoch||S.queueResultWindow!==v)return false;
   const d=read.summary||read;
   if(v.resultPin?.kind==='adopted'){
    if(!matchesAdoptedResult(d,id,v.resultPin))
     throw Error('原批次与取值结果的对应关系已变化，请回到批次重新核对。');
   }else if(v.resultPin){
    const pin=v.resultPin;
    const evidence=d.results.find(row=>row.index===pin.index)?.evidence;
    if(!pin.sha||d.id!==id||evidence?.batch_id!==id||evidence.index!==pin.index||evidence.result_sha256!==pin.sha)
     throw Error('这份预算引用的原结果已变化，未改用其他结果。请回预算页重新核对。');
   }
   if(read.independent_runs)independentBatchLinks.set(d,read.independent_runs);
   if(reset){
    resetBatchResults();
    const saved=batchReadingPositions.get(d);
    if(saved){
     S.batchTable=saved.table;S.batchFilter={...saved.filter};v.scroll=saved.scroll;v.restore=saved;
    }
   }
   if(d.dataset_sha256!==S.executionResults?.dataset_sha256)S.batchExport=null;
   keepBatchLocation(S.executionResults,d);
   S.executionResults=d;v.verified=read.verified;v.reused=read.reused;
   return true;
 }catch(e){
   if(epoch===queueResultEpoch&&S.queueResultWindow===v){S.executionResults=null;v.error=e.message;v.verified=null;}
   return false;
 }finally{
   if(epoch===queueResultEpoch&&S.queueResultWindow===v){v.pending=false;v.preview=false;drawQueueResult();}
 }
};
let listViewEpoch=0,sourceSelectionBusy=false,indexSelectionEpoch=0;
async function openListLocally(view){
 const epoch=++listViewEpoch,samePage=S.view===view;
 S.view=view;
 const sources=view==='sources';
 const read=sources?loadSourceOverview():loadResultIndex();render();
 if(!sources||!samePage)scrollTo({top:0,behavior:'instant'});
 await read;
 if(epoch===listViewEpoch&&S.view===view)render();
}
async function selectSourceLocally(button){
 if(sourceSelectionBusy?.isConnected)return;
 sourceSelectionBusy=button;button.disabled=true;const label=button.textContent;button.textContent='正在读取所选方案…';
 try{await sourceOverviewAction(button);}catch(e){notice(e.message,'error');}finally{if(sourceSelectionBusy===button)sourceSelectionBusy=null;if(button.isConnected){button.disabled=false;button.textContent=label;}}
}
async function selectIndexVersionLocally(button){
 const epoch=++indexSelectionEpoch,view=S.view,ident=S.id,revision=S.saved?.revision;
 const stillHere=()=>epoch===indexSelectionEpoch&&S.view===view&&S.id===ident&&S.saved?.revision===revision&&!S.dirty&&!S.usageDirty;
 button.disabled=true;const label=button.textContent;button.textContent='正在读取绑定方案…';
 try{if(await loadRecord(button.dataset.indexRecord,/^\d+$/.test(button.dataset.indexRevision)?Number(button.dataset.indexRevision):button.dataset.indexRevision,stillHere)){S.resultIndexOrigin=button.closest('[data-index-kind]').id.slice(6);S.view='editor';render();scrollTo({top:0,behavior:'instant'});}}catch(e){notice(e.message,'error');}finally{if(button.isConnected){button.disabled=false;button.textContent=label;}}
}
async function openStepFollowup(button){
 const id=button.dataset.queueFollowup,index=Number(button.dataset.followupIndex);
 if(!await loadBatchResults(id,true))return;
 const v=S.queueResultWindow,d=S.executionResults;
 if(v?.id!==id||d?.id!==id)return;
 const row=d.results.find(r=>r.index===index);
 if(!row?.accepted){v.error='后续算例的核验状态已变化，请刷新队列。';drawQueueResult();return;}
 if(d.results.length>1)await openQueueCase(v,index);
}
// Capture just these read-only entries. All other actions keep their existing rules.
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b||b.disabled||S.busy||b.closest('dialog'))return;
 const a=b.dataset.action,view=b.dataset.view,flow=b.dataset.flowOpen;
 if(view==='sources'||view==='result-index'){e.stopImmediatePropagation();void openListLocally(view);return;}
 if(a==='refresh-result-index'||b.dataset.sourceOverview==='refresh'){e.stopImmediatePropagation();void openListLocally(a==='refresh-result-index'?'result-index':'sources');return;}
 if(b.dataset.sourceScope){
  e.stopImmediatePropagation();S.sourceOverviewFilter.status=b.dataset.sourceScope;sourceListScroll=0;
  updateSourceScopeButtons();redrawSourceRows();return;
 }
 if(['open','plan','weather','preview'].includes(b.dataset.sourceOverview)){e.stopImmediatePropagation();void selectSourceLocally(b);return;}
 if(b.dataset.indexRecord){e.stopImmediatePropagation();void selectIndexVersionLocally(b);return;}
 if(b.dataset.indexOpen&&resultIndexAll().some(r=>r.id===b.dataset.indexOpen&&r.kind==='batch')){e.stopImmediatePropagation();void loadBatchResults(b.dataset.indexOpen,true);return;}
 if(a==='history'||flow==='history'){e.stopImmediatePropagation();void openHistoryLocally(Boolean(b.closest('#version-history')));return;}
 if(a==='close-version-history'){e.stopImmediatePropagation();++historyViewEpoch;S.historyLoading=false;S.history=null;render();return;}
 if(view==='editor'){e.stopImmediatePropagation();S.view='editor';render();void loadPlanActivity({forceWorkflow:false});return;}
 if(view==='execution'||flow==='queue'){e.stopImmediatePropagation();void openExecutionLocally();return;}
 if(b.hasAttribute('data-queue-picker')){
  e.stopImmediatePropagation();
  const group=b.closest('.queue-entry').querySelector('.queue-group');
  group.open=true;S.queueGroupOpen.add(group.dataset.queueGroup);
  const choices=[...group.querySelectorAll('[data-batch-results]')];
  const first=choices.find(choice=>S.execution.batches.some(batch=>batch.id===choice.dataset.batchResults&&hasVerifiedBatchResult(batch)))||choices[0];
  first?.focus();return;
 }
 if(b.dataset.queueFollowup){
  e.stopImmediatePropagation();void openStepFollowup(b);return;
 }
 if(b.dataset.sourceBatch&&b.closest('#comparison-results')){
  e.stopImmediatePropagation();b.focus({preventScroll:true});void loadBatchResults(b.dataset.sourceBatch,true);return;
 }
 if(b.dataset.batchResults){e.stopImmediatePropagation();void loadBatchResults(b.dataset.batchResults,true);return;}
},true);
