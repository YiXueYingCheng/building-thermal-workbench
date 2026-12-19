/* Saved comparisons are immutable links to versions; filters and matches only affect display. */
S.comparisonSearch='';S.comparisonLibraryFilter='all';S.comparisonLibraryOpen=true;
const comparisonMetricLabels={total:'总冷热需求',heating:'供暖需求',cooling:'制冷需求',temperature:'室温表现'};
function currentComparisonDraft(){
 const c=S.comparison;
 return S.planComparisonDraft||{name:c?c.right.name+' 对照 '+c.left.name:'',metric:c&&(c.left.factors.condition.operation.mode==='natural'||c.right.factors.condition.operation.mode==='natural')?'temperature':'total'};
}
function sameComparisonPair(c){return S.comparison&&['left','right'].every(side=>c[side].id===S.comparison[side].id&&c[side].revision===S.comparison[side].revision);}
function matchingComparisons(){return S.boot.comparisons.filter(c=>sameComparisonPair(c)&&c.metric===currentComparisonDraft().metric);}
function exactComparisonMatch(){return matchingComparisons().filter(c=>c.name===currentComparisonDraft().name.trim()).sort((a,b)=>a.created.localeCompare(b.created)||a.id.localeCompare(b.id))[0];}
function comparisonMatchBody(){
 const rows=matchingComparisons();
 if(!rows.length)return '<p class="muted">当前双方版本和指标尚未保存比较关系。填写下方名称并保存后，即可选择已有批次查看结果。</p>';
 return `<p>这两个保存版本已有 ${rows.length} 个${esc(comparisonMetricLabels[currentComparisonDraft().metric])}比较，可直接查看已有结果。</p><div class="comparison-matches">${rows.map(c=>`<div class="row"><span>${esc(savedReadingTitle(c))}</span><button data-matched-results="${esc(c.id)}">选择批次并查看结果</button></div>`).join('')}</div><p class="muted">查看结果会沿用此比较的名称和指标；不需要再次保存。</p>`;
}
function comparisonMatchView(){return `<div class="well" id="comparison-match" aria-live="polite">${comparisonMatchBody()}</div>`;}
function updateComparisonMatch(){
 const el=document.getElementById('comparison-match');if(el)el.innerHTML=comparisonMatchBody();
 const button=document.querySelector('[data-action="save-comparison"]');if(button)button.textContent=exactComparisonMatch()?'复用已保存比较':'保存比较关系';
 const note=document.getElementById('comparison-save-note');if(note)note.textContent=exactComparisonMatch()?'名称、双方版本和指标完全相同，将打开原比较，不新增记录。':'保存后固定双方版本；改变比较名称、任一版本或指标将另存一条记录。';
}
function comparisonSummarySide(c,side){
 const d=c.display?.[side],ref=c[side];
 return `<div><span class="source-role">${side==='left'?'基准':'研究'}</span><p>${esc(d?.name||ref.id)}</p>${versionNoteText(ref)?versionNoteMarkup(ref):''}<small class="muted">${esc(planVersionLabel(ref))}${d&&!d.issue?' · '+esc(periodLabel(d.period))+' · '+d.step_minutes+' min · '+d.site_count+' 地点':''}</small>${d?.issue?'<p class="warning">此绑定版本暂未能读取；请核查原记录。</p>':''}</div>`;
}
const pairReads=new Map();
S.pairStatus='all';
const pairStatusOptions=[['all','全部读取状态'],['sources','有来源待核对'],['paired','上次已配对'],['missing','缺来源'],['limited','口径受限'],['unread','来源待查']];
function rememberPairRead(id,d){
 const m=d.common_months;
 const kind=!m&&d.paired_sites&&!d.blocked?.length?'paired':'limited';
 pairReads.set(id,{kind,note:m?'仅共同月份':d.paired_sites+'/'+d.selected_sites+' 个地点配对'});
}
function pairReadState(c){
 const sides=[c.display?.left,c.display?.right];
 if(sides.some(s=>s?.issue))return {kind:'missing',note:'绑定版本不可读'};
 const saved=pairReads.get(c.id);
 if(saved)return saved;
 if(sides.every(s=>s?.batch_count>0))return {kind:'sources',note:'已登记批次，待核对'};
 if(sides.some(s=>s?.group==='workspace'&&s.batch_count===0))return {kind:'missing',note:'本地方案缺批次'};
 return {kind:'unread',note:'需核对历史来源'};
}
function comparisonLibraryCard(c){
 const id=esc(c.id);
 return `<article class="comparison-library-card" data-comparison-card="${id}">
 <header class="compare-card-head"><div><small>${esc(comparisonMetricLabels[c.metric]||c.metric)} · ${pairReads.has(c.id)?'上次读取 · ':''}${esc(pairReadState(c).note)}</small><h3>${esc(savedReadingTitle(c))}</h3></div>
 <button class="primary" data-comparison-results="${id}">查看结果与地图</button></header>
 <div class="compare-sides">${comparisonSummarySide(c,'left')}${comparisonSummarySide(c,'right')}</div>
 <footer class="compare-card-foot"><small>保存于 ${esc(readableTime(c.created))}</small><div class="actions"><button data-open-comparison="${id}">查看配置差异</button>
 <button data-collect-pair="${id}">加入对比集</button>${relationButton({kind:'comparison',id:c.id,label:'删除比较'})}</div></footer></article>`;
}
function comparisonLibraryRows(){
 const query=S.comparisonSearch.trim().toLocaleLowerCase(),filter=S.comparisonLibraryFilter;
 const rows=S.boot.comparisons.filter(c=>{
  if(S.pairStatus!=='all'&&pairReadState(c).kind!==S.pairStatus)return false;
  if(filter==='selected'&&!sameComparisonPair(c))return false;
  if(filter==='workspace'&&!['left','right'].every(s=>c.display?.[s]?.group==='workspace'))return false;
  if(filter==='sources'&&!['left','right'].some(s=>['sources','archived'].includes(c.display?.[s]?.group)))return false;
  const labels=[c.name,savedReadingTitle(c),comparisonMetricLabels[c.metric],c.display?.left?.name,c.display?.right?.name,versionNoteText(c.left),versionNoteText(c.right)];
  return query.split(/\s+/).every(word=>opticalSearch(labels,word));
 });
 const size=6,pages=Math.max(1,Math.ceil(rows.length/size));S.comparisonLibraryPage=Math.min(S.comparisonLibraryPage||0,pages-1);const start=S.comparisonLibraryPage*size,visible=rows.slice(start,start+size);
 return `<p class="list-count" role="status">显示 ${rows.length} / ${S.boot.comparisons.length} 个比较</p><div class="comparison-library-list">${visible.map(comparisonLibraryCard).join('')||'<p class="empty">没有符合条件的比较。可清空搜索或选择“全部比较”。</p>'}</div>${pages>1?`<div class="actions"><button data-comparison-list-page="${S.comparisonLibraryPage-1}"${S.comparisonLibraryPage===0?' disabled':''}>上一页</button><span>第 ${S.comparisonLibraryPage+1} / ${pages} 页</span><button data-comparison-list-page="${S.comparisonLibraryPage+1}"${S.comparisonLibraryPage+1>=pages?' disabled':''}>下一页</button></div>`:''}`;
}
function comparisonLibraryView(){return `<section class="section comparison-library"><details id="comparison-library"${S.comparisonLibraryOpen?' open':''}><summary>已保存的两两比较 · ${S.boot.comparisons.length}</summary><div class="grid2 compare-filters"><label class="field">查找比较<input id="comparison-search" value="${esc(S.comparisonSearch)}" placeholder="比较名称、双方方案或指标"></label><label class="field">显示范围<select id="comparison-library-filter">${options([['all','全部比较'],['workspace','双方均为本工作区方案'],['sources','含原平台或归档来源'],['selected','当前双方保存版本']],S.comparisonLibraryFilter)}</select></label><label class="field">读取状态<select id="pair-status">${options(pairStatusOptions,S.pairStatus)}</select></label></div><p class="muted">上次读取仅指本页会话内所选的批次。更换来源后需重新核验。</p><div id="comparison-library-rows">${comparisonLibraryRows()}</div></details></section>`;}
async function openSavedComparison(id,results=false){
 const c=S.boot.comparisons.find(c=>c.id===id);if(!c)throw Error('没有找到该比较，请刷新比较列表。');
 const previous={...S,comparisonSources:{...S.comparisonSources}};
 try{
  if(results)await comparisonResultAction({dataset:{comparisonResults:id}});
  else{
   S.left=c.left.id;S.right=c.right.id;S.compareVersions={left_revision:c.left.revision,right_revision:c.right.revision};S.planComparisonDraft={name:c.name,metric:c.metric};
   await loadComparison(id);
   if(S.resultComparison?.comparison.id!==id){resetComparisonDetails();S.resultComparison=null;S.comparisonData=null;S.comparisonExport=null;}
  }
  S.view='compare';S.comparePage=results?'results':'config';
 }catch(error){Object.assign(S,previous);throw error;}
}
async function comparisonLibraryAction(button){
 if(button.dataset.openComparison||button.dataset.matchedResults||button.dataset.comparisonResults){await openSavedComparison(button.dataset.openComparison||button.dataset.matchedResults||button.dataset.comparisonResults,!!(button.dataset.matchedResults||button.dataset.comparisonResults));return true;}
 return false;
}
document.addEventListener('input',event=>{
 const id=event.target.id;
 if(id==='comparison-search'){S.comparisonSearch=event.target.value;S.comparisonLibraryPage=0;document.getElementById('comparison-library-rows').innerHTML=comparisonLibraryRows();}
 if(['comparison-name','comparison-metric'].includes(id)){capturePlanComparisonDraft();updateComparisonMatch();}
});
document.addEventListener('change',event=>{
 const id=event.target.id;
 if(id==='pair-status'){S.pairStatus=event.target.value;S.comparisonLibraryPage=0;document.getElementById('comparison-library-rows').innerHTML=comparisonLibraryRows();}
 if(id==='comparison-library-filter'){S.comparisonLibraryFilter=event.target.value;S.comparisonLibraryPage=0;document.getElementById('comparison-library-rows').innerHTML=comparisonLibraryRows();}
 if(id==='comparison-metric'){capturePlanComparisonDraft();updateComparisonMatch();}
});
document.addEventListener('toggle',event=>{if(event.target.id==='comparison-library')S.comparisonLibraryOpen=event.target.open;},true);
