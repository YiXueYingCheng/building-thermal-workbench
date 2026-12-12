/* Read-only version navigation. A rename never moves results to a later revision. */
const historyPageSize=8;
const historyGroups={record:null,views:new Map()};
let historySnapshots;

function historyGroupValue(record,key){
 const factorKeys=factors.map(([id])=>id);
 const omit=(object,keys)=>Object.fromEntries(Object.entries(object||{}).filter(([id])=>!keys.includes(id)));
 if(factorKeys.includes(key))return record.factors[key];
 if(key==='other_factors')return omit(record.factors,factorKeys);
 if(key==='execution')return omit(record.execution,['wall_observations','stack_response']);
 if(key==='other_record')return omit(record,['id','revision','saved_at','record_sha256','name','factors','numerics','execution','provenance']);
 return record[key];
}
function historyVersionPair(row){
 return JSON.stringify([S.history.record_id,row.changes.previous_revision,row.revision]);
}
function historySnapshot(id,revision){
 historySnapshots??=new DialogReads(4);
 return historySnapshots.read(JSON.stringify([id,revision]),async()=>{
   const value=await api('/api/records/'+encodeURIComponent(id)+'?revision='+encodeURIComponent(revision));
   if(value.id!==id||value.revision!==revision)throw Error('读取的版本与所选记录不一致。');
   return value;
 });
}
function historyGroupBody(row,view){
 if(view.error)return '<p class="warning">'+esc(view.error)+' <button type="button" data-history-retry>重新读取</button></p>';
 if(!view.rows)return '<p role="status">正在读取两个保存版本…</p>';
 const rows=view.rows,offset=view.page*historyPageSize,visible=rows.slice(offset,offset+historyPageSize);
 if(!rows.length)return '<p>该版本仅记录了此类变更，缺少可列出的逐项值。</p>';
 let body;
 if(view.key==='probes')body='<ul class="version-batch-list">'+visible.map(item=>'<li>'+esc(item)+'</li>').join('')+'</ul>';
 else{
   const table=visible.map(item=>{
     const field=item.path.at(-1);
     return '<tr><th scope="row">'+esc(item.label)+'</th><td>'+planValue(item.a,field)+'</td><td>'+planValue(item.b,field)+'</td></tr>';
   }).join('');
   body='<div class="table-scroll"><table class="table history-change-table"><thead><tr><th>修改项</th><th>'+esc(planVersionLabel({revision:row.changes.previous_revision}))+'</th><th>'+esc(planVersionLabel(row))+'</th></tr></thead><tbody>'+table+'</tbody></table></div>';
 }
 if(rows.length>historyPageSize){
   const pager=(step,label,disabled)=>'<button type="button" data-history-page="'+step+'"'+(disabled?' disabled':'')+'>'+label+'</button>';
   body+='<div class="actions history-pages">'+pager(-1,'上一页',offset===0)+'<span>'+String(offset+1)+'–'+(offset+visible.length)+' / '+rows.length+' 项</span>'+pager(1,'下一页',offset+visible.length>=rows.length)+'</div>';
 }
 return body;
}
function versionChangeDetails(row){
 const change=row.changes,groups=change.groups||[];
 const relative=change.first?'':' · 相对'+planVersionLabel({revision:change.previous_revision});
 if(!groups.length)return '<p class="version-change">'+esc(change.summary+relative)+'</p>';
 const view=historyGroups.views.get(historyVersionPair(row)),panelId='history-change-'+encodeURIComponent(String(row.revision));
 const controls=groups.map(g=>{
   const active=view?.key===g.key;
   const count=g.key==='probes'&&change.details?.length?' · '+change.details.length+' 项':'';
   return '<button type="button" data-history-group="'+esc(g.key)+'" aria-controls="'+esc(panelId)+'" aria-expanded="'+active+'">'+esc(g.label+count)+'</button>';
 }).join('');
 return '<div class="history-change-box"><span class="version-change">'+esc('版本差异'+relative)+'</span><div class="history-change-buttons">'+controls+'</div><div id="'+esc(panelId)+'" class="history-change-body"'+(view?'':' hidden')+'>'+(view?historyGroupBody(row,view):'')+'</div></div>';
}
async function readHistoryGroup(row,view){
 const id=S.history.record_id,pair=historyVersionPair(row);
 try{
   const records=await Promise.all([row.changes.previous_revision,row.revision].map(rev=>historySnapshot(id,rev)));
   const values=records.map(r=>historyGroupValue(r,view.key));
   view.rows=planFields(...values).filter(f=>!f.equal).map(f=>({...f,label:planFieldName(f.path,view.key,values)||row.changes.groups.find(g=>g.key===view.key).label}));
 }catch(error){view.error=error.message;}
 const current=S.history?.versions.find(r=>r.revision===row.revision);
 if(historyGroups.views.get(pair)!==view||S.history?.record_id!==id||current?.changes.previous_revision!==row.changes.previous_revision)return;
 const card=document.querySelector('[data-history-row="'+CSS.escape(String(row.revision))+'"]');
 const body=card?.querySelector('.history-change-body');
 if(body)body.innerHTML=historyGroupBody(row,view);
}
document.addEventListener('click',e=>{
 const button=e.target.closest('[data-history-group],[data-history-page],[data-history-retry]');
 if(!button||button.disabled)return;
 const card=button.closest('[data-history-row]');
 const row=S.history?.versions.find(r=>String(r.revision)===card?.dataset.historyRow);
 if(!row)return;
 e.preventDefault();e.stopImmediatePropagation();
 const pair=historyVersionPair(row),key=button.dataset.historyGroup;
 let view=historyGroups.views.get(pair);
 if(key){
   if(view?.key===key)historyGroups.views.delete(pair);
   else{
     view={key,page:0,rows:key==='probes'?row.changes.details||[]:null};
     historyGroups.views.set(pair,view);
     if(!view.rows)void readHistoryGroup(row,view);
   }
 }else if(!view)return;
 else if(button.hasAttribute('data-history-retry')){view.error='';void readHistoryGroup(row,view);}
 else view.page=Math.min(Math.ceil(view.rows.length/historyPageSize)-1,Math.max(0,view.page+Number(button.dataset.historyPage)));
 card.querySelector('.history-change-box').outerHTML=versionChangeDetails(row);
 const focus=key?'[data-history-group="'+CSS.escape(key)+'"]':button.dataset.historyPage?'[data-history-page="'+button.dataset.historyPage+'"]:enabled':'[data-history-group][aria-expanded="true"]';
 (card.querySelector(focus)||card.querySelector('[data-history-page]:enabled'))?.focus({preventScroll:true});
},true);
function versionHistoryPanel(){
 const d=S.history;if(!d||d.record_id!==S.saved.id)return '';
 if(historyGroups.record!==d.record_id){historyGroups.record=d.record_id;historyGroups.views.clear();}
 return `<section class="version-history" id="version-history"><div class="row"><h2>保存版本记录</h2><div class="actions"><button data-action="history">刷新记录</button><button data-action="close-version-history">收起记录</button></div></div><p class="muted">${esc(d.note)}</p><p id="version-history-dirty" class="${S.dirty?'warning':'muted'}">${S.dirty?'当前修改尚未保存；版本对照使用保存内容，切换版本前请先保存或撤销。':'可查看旧版，或将某版与当前查看的保存版本逐项对照。'}</p><div class="version-history-list">${d.versions.map(r=>{
  const selected=r.revision===S.saved.revision;
  return `<article class="version-history-card${selected?' selected-version':''}" data-history-row="${esc(r.revision)}"><div class="row"><h3>${esc(planVersionLabel(r))}${r.latest?' · 最新保存':''}${selected?' · 正在查看':''}</h3><small class="muted">${esc(readableTime(r.saved_at))}</small></div><p>${esc(r.name)}</p>${versionNoteMarkup(r,true)}${versionChangeDetails(r)}<p class="muted">${esc(periodLabel(r.period))} · ${r.step_minutes} min · ${r.site_count} 地点</p>
  <p class="muted">${r.input_count===null?'计算记录暂未能读取':`${r.issues.length?'当前可核对记录：':''}${r.input_count} 个输入包 · ${r.batches.length} 个批次 · ${r.comparison_count} 个比较`}</p>
  ${r.batches?.length?`<ul class="version-batch-list">${r.batches.map(b=>`<li>${esc(b.status)} · ${(b.counts.passed||0)+(b.counts.reused||0)} / ${b.case_count} 项通过${b.counts.review?' · 待复核 '+b.counts.review:''}${b.counts.pending?' · 待算 '+b.counts.pending:''}${b.counts.running?' · 运行 '+b.counts.running:''}</li>`).join('')}</ul>`:''}
  ${r.historical?'<p class="muted">原正式 15 min 历史结果保留在此来源版本。</p>':''}
  ${r.issues.length?`<details><summary class="warning">部分记录未能核对 · ${r.issues.length} 项</summary>${r.issues.map(x=>`<p class="warning">${esc(x)}</p>`).join('')}</details>`:''}
  <div class="actions"><button data-revision="${esc(r.revision)}"${selected||S.dirty?' disabled':''}>${selected?'正在查看':'查看此版与计算记录'}</button><button data-history-compare="${esc(r.revision)}"${selected?' disabled':''}>与当前查看版对照</button></div></article>`;
 }).join('')}</div></section>`;
}
function updateVersionHistoryDirty(){
 const note=document.getElementById('version-history-dirty');if(note){note.className=S.dirty?'warning':'muted';note.textContent=S.dirty?'当前修改尚未保存；版本对照使用保存内容，切换版本前请先保存或撤销。':'可查看旧版，或将某版与当前查看的保存版本逐项对照。';}
 document.querySelectorAll('#version-history [data-revision]').forEach(b=>b.disabled=S.dirty||b.dataset.revision===String(S.saved.revision));
 document.querySelectorAll('[data-history-latest]').forEach(b=>b.disabled=S.dirty);
}
function latestVersionButton(){
 const latest=S.boot.records.find(r=>r.id===S.saved.id);
 return latest&&latest.revision!==S.saved.revision?`<button data-history-latest="${esc(latest.revision)}"${S.dirty?' disabled':''}>返回最新保存版 ${esc(latest.revision)}</button>`:'';
}
async function readVersionHistory(){
 const id=S.saved.id;
 const history=await api('/api/version-history/'+encodeURIComponent(id));
 if(S.saved.id!==id)throw Error('当前方案已切换，请重新查看版本记录。');
 S.history=history;
}
async function navigateHistoryVersion(revision){
 const history=S.history,id=S.saved.id;
 await loadRecord(id,revision);
 if(history?.record_id===id)S.history=history;
}
async function compareHistoryVersion(revision){
 const row=S.history?.versions.find(r=>String(r.revision)===String(revision));
 if(!row||row.revision===S.saved.revision)throw Error('请选择另一个保存版本。');
 const previous={...S};
 try{
  S.left=S.saved.id;S.right=S.saved.id;S.compareVersions={left_revision:row.revision,right_revision:S.saved.revision};
  const natural=S.saved.factors.condition.operation.mode==='natural';
  S.planComparisonDraft={name:S.saved.name+' · '+planVersionLabel(S.saved)+' 对照 '+planVersionLabel(row),metric:natural?'temperature':'total'};
  await loadComparison();
  // Determine the metric from both pinned snapshots, never from an unsaved editor draft.
  if([S.comparison.left,S.comparison.right].some(r=>r.factors.condition.operation.mode==='natural'))S.planComparisonDraft.metric='temperature';
  resetComparisonDetails();S.resultComparison=null;S.comparisonData=null;S.comparisonExport=null;S.view='compare';S.comparePage='config';
  notice('正在对照两个保存版本，尚未新建比较关系。');
 }catch(error){Object.assign(S,previous);throw error;}
}
async function versionHistoryAction(button){
 const revision=button.dataset.revision;
 if(revision&&button.closest('#version-history')){
  const row=S.history?.versions.find(r=>String(r.revision)===revision);if(!row)throw Error('没有该保存版本，请刷新记录。');
  await navigateHistoryVersion(row.revision);return true;
 }
 if(button.dataset.historyLatest){
  const latest=S.boot.records.find(r=>r.id===S.saved.id);if(!latest)throw Error('没有该方案，请刷新记录。');
  await navigateHistoryVersion(latest.revision);return true;
 }
 if(button.dataset.historyCompare){await compareHistoryVersion(button.dataset.historyCompare);return true;}
 switch(button.dataset.action){
  case 'history':await readVersionHistory();return true;
  case 'close-version-history':S.history=null;return true;
 }
 return false;
}
