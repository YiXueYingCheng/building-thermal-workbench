/* Read-only budget and recovery information; no submission or settings writes. */
S.calculationBudget=null;S.budgetError='';S.storageReport=null;
function budgetBytes(n){return n===null||n===undefined?'暂无依据':n>=2**30?format(n/2**30,2)+' GiB':format(n/2**20,2)+' MiB';}
function historicalBudgetButton(plan){
 return plan.plan_sha256?`<button type="button" data-historical-budget="${esc(plan.id)}" data-checksum="${esc(plan.plan_sha256)}">查看历史预算</button>`:'';
}
const historicalBudgetPositions=new Map();
let historicalBudgetReads;
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-historical-budget]');
 if(!button)return;
 event.stopPropagation();
 const review=button.dataset.historicalBudget,checksum=button.dataset.checksum;
 const key=review+checksum;
 const position=recentCandidate(historicalBudgetPositions,key,{scroll:0,expanded:[]},5);
 const dialog=readingDialog(button,'历史预算'),body=dialog.querySelector('.rs-month-body');
 function remember(){
  position.scroll=body.scrollTop;
  position.expanded=Array.from(body.querySelectorAll('details'),el=>el.open);
 }
 body.addEventListener('scroll',()=>{if(dialog.open&&body.querySelector('.calculation-budget'))remember();});
 body.addEventListener('toggle',()=>{if(dialog.open&&body.querySelector('.calculation-budget'))remember();},true);

 const refresh=document.createElement('button');
 refresh.type='button';refresh.textContent='重新核对';
 dialog.querySelector('header').insertBefore(refresh,dialog.querySelector('[data-close]'));
 historicalBudgetReads??=new DialogReads(5);
 async function read(force){
  refresh.disabled=true;body.textContent='正在核对原清单与预算…';
  try{
   const budget=await historicalBudgetReads.read(key,()=>api('/api/plan-workflow/historical-budget',{review,plan_sha256:checksum}),()=>!force);
   if(!dialog.open)return;
   body.innerHTML=`<h3>${esc(budget.record_name)} · v${esc(budget.revision)}</h3><p>清单生成于 ${esc(budget.plan_created.replace('T',' '))} · ${budget.case_count} 个算例</p><p class="muted">用原清单和核对时的设备、实测样本估算。</p>`+calculationBudgetView({...budget,historical:true},budget,true);
   body.querySelectorAll('details').forEach((el,i)=>{el.open=position.expanded[i]||false;});
   body.scrollTop=position.scroll;
  }catch(error){if(dialog.open)body.textContent=error.message;}
  finally{refresh.disabled=false;}
 }
 refresh.onclick=()=>read(true);await read(false);
},true);
function budgetTime(n){return n>=3600?format(n/3600,2)+' 小时':format(n/60,1)+' 分钟';}
function budgetRange(r,fn){return r?`${fn(r.min)} ～ ${fn(r.max)}（中位数折算 ${fn(r.median)}）`:'暂无足够的同类实测样本';}
// A budget is a dated reading of one frozen plan; submission checks the current state again.
const budgetReads=new Map();
function readCalculationBudget(p,refresh=false){
 const queue=S.execution;
 const key=JSON.stringify([p.id,p.plan_sha256,S.outputStorage?.default,queue?.resources,
  queue?.batches?.map(batch=>[batch.id,batch.jobs.map(job=>[job.idx,job.status,job.attempt])])]);
 const previous=budgetReads.get(key);
 if(previous&&(!refresh||previous.pending))return previous.promise;
 const entry={pending:true};
 entry.promise=api('/api/calculation-budget',{review_id:p.id,plan_sha256:p.plan_sha256}).then(d=>{
  if(d.id!==p.id||d.plan_sha256!==p.plan_sha256)throw Error('预算与当前清单不一致，请重新读取。');
  return d;
 }).catch(error=>{if(budgetReads.get(key)===entry)budgetReads.delete(key);throw error;}).finally(()=>{
  entry.pending=false;
  for(const [id,item] of budgetReads){if(budgetReads.size<=8)break;if(!item.pending)budgetReads.delete(id);}
 });
 budgetReads.set(key,entry);
 return entry.promise;
}
async function refreshCalculationBudget(refresh=true){
 pageBudgetRead=null;
 const p=S.executionReview;S.calculationBudget=null;S.budgetError='';if(!p)return;
 try{const d=await readCalculationBudget(p,refresh);if(S.executionReview===p)S.calculationBudget=d;}
 catch(e){if(S.executionReview===p)S.budgetError=e.message;}
}
const pendingBudgetPlaces=new Map();
let pageBudgetRead=null;
function budgetPlaceKey(plan){return JSON.stringify([plan.id,plan.plan_sha256]);}
function budgetFoldKey(el){
 return el.dataset.queueDetail||el.querySelector(':scope > summary')?.textContent.trim();
}
function captureBudgetPlace(section){
 const folds=[...section.querySelectorAll('details')];
 const readingLine=section.querySelector('.budget-reading-bar').getBoundingClientRect().bottom+1;
 const anchor=folds.filter(el=>el.dataset.queueDetail&&el.getClientRects().length&&el.getBoundingClientRect().top<=readingLine).at(-1)||section;
 return {anchor:anchor.dataset.queueDetail,top:anchor.getBoundingClientRect().top,
  expanded:folds.filter(el=>el.open).map(budgetFoldKey)};
}
function restoreBudgetPlace(section,place){
 const folds=[...section.querySelectorAll('details')];
 for(const fold of folds)fold.open=place.expanded.includes(budgetFoldKey(fold));
 const anchor=folds.find(el=>el.dataset.queueDetail&&el.dataset.queueDetail===place.anchor)||section;
 window.scrollBy({top:anchor.getBoundingClientRect().top-place.top,behavior:'instant'});
}
function rememberBudgetPlace(key,place){
 pendingBudgetPlaces.delete(key);
 pendingBudgetPlaces.set(key,place);
 if(pendingBudgetPlaces.size>8)pendingBudgetPlaces.delete(pendingBudgetPlaces.keys().next().value);
}
function foldPendingBudget(){
 const plan=S.executionReview,section=document.getElementById('execution-review');
 const key=budgetPlaceKey(plan);
 if(section&&(S.calculationBudget||!pendingBudgetPlaces.has(key)))rememberBudgetPlace(key,captureBudgetPlace(section));
 S.foldedBudget=plan;S.executionReview=null;pageBudgetRead=null;
 S.calculationBudget=null;S.budgetError='';
 requestAnimationFrame(()=>document.querySelector('[data-action="reopen-budget"]')?.focus());
}
function foldedBudgetView(plan){
 return `<section class="section budget-page"><header class="budget-page-head"><div><h2>已收起的预算</h2>
 <h3>${esc(plan.record_name)}</h3><p>v${esc(plan.revision)} · ${esc(plan.case_count)} 个算例</p></div>
 <button type="button" data-action="reopen-budget">继续查看预算</button></header></section>`;
}
// Only the estimate runs in the background. Identity checks and explicit submission
// keep their ordinary action guards. An old response never repaints a later view.
async function readBudgetPage(plan,refresh,place){
 const reading={plan};pageBudgetRead=reading;S.calculationBudget=null;S.budgetError='';
 if(refresh&&place)rememberBudgetPlace(budgetPlaceKey(plan),place);
 try{
  const budget=await readCalculationBudget(plan,refresh);
  if(pageBudgetRead===reading&&S.executionReview===plan)S.calculationBudget=budget;
 }catch(error){
  if(pageBudgetRead===reading&&S.executionReview===plan)S.budgetError=error.message;
 }
 if(pageBudgetRead!==reading||S.executionReview!==plan)return;
 pageBudgetRead=null;
 const section=document.getElementById('execution-review');
 if(S.view!=='execution'||!section)return;
 const old=section.querySelector('#calculation-budget');
 if(old)old.outerHTML=calculationBudgetView();
 if(place&&S.calculationBudget)restoreBudgetPlace(section,place);
}
function showBudgetPage(plan,budget=null,dailyRecordSha=null){
 S.executionReview=plan;S.foldedBudget=null;S.calculationBudget=budget;S.budgetError='';
 S.budgetDailyRecordSha=dailyRecordSha;
 S.executionResults=null;resetBatchResults();S.view='execution';
 const place=pendingBudgetPlaces.get(budgetPlaceKey(plan));
 pageBudgetRead=null;
 if(!budget)void readBudgetPage(plan,false,place);
 render();
 requestAnimationFrame(()=>{
  const section=document.getElementById('execution-review');
  if(!section||S.executionReview!==plan)return;
  if(place&&S.calculationBudget)restoreBudgetPlace(section,place);
  else section.scrollIntoView({block:'start',behavior:'instant'});
 });
}
function launchAmount(bytes){
 const n=Math.max(0,Math.round(bytes));
 if(n<1024)return n.toLocaleString('zh-CN')+' B';
 const unit=n<1048576?1024:n>=1073741824&&n%1073741824===0?1073741824:1048576;
 return (n/unit).toLocaleString('zh-CN',{maximumFractionDigits:2})+' '+({1024:'KiB',1048576:'MiB',1073741824:'GiB'})[unit];
}
function launchSpaceView(s,live=false){
 if(!s)return '';
 const rows=s.checks||[],names={workspace:'工作盘',target:'结果盘',both:'工作与结果同盘'};
 if(!rows.length)return s.reason?'<p class="warning">'+esc(s.reason)+'</p>':'';
 const tight=rows.some(r=>r.shortage_bytes>0);
 const title=live?'派发时核对':'下一项启动';
 const scope=s.active_jobs?'已计入本端 '+s.active_jobs+' 项在算任务的增长余量。':'';
 const peers=rows.some(r=>r.peer_bytes>0)?'已计入其他工作台的启动留量。':'';
 const extra=(r)=>Math.max(0,r.required_bytes-r.reserve_bytes);
 const cards=rows.map(r=>{
  const name=names[r.role],drive=String(r.drive||'').replace(/[\\/]+$/,'');
  const short=r.shortage_bytes>0;
  const ratio=short?Math.min(99,Math.floor(100*r.available_bytes/Math.max(1,extra(r)))):100;
  const exact='可用 '+r.free_bytes.toLocaleString('zh-CN')+' B，含预留共需 '+r.required_bytes.toLocaleString('zh-CN')+' B';
  return `<div class="launch-drive${short?' short':''}" title="${esc(exact)}">
   <div><strong>${name} ${esc(drive)}</strong><b>${short?'还差 '+launchAmount(r.shortage_bytes):'够用'}</b></div>
   <p>扣除预留后 <strong>${launchAmount(r.available_bytes)}</strong> · 需 ${launchAmount(extra(r))}</p>
   <span class="launch-line" aria-hidden="true"><i style="width:${ratio}%"></i></span>
   ${r.free_bytes<r.reserve_bytes?'<small>还差 '+launchAmount(r.reserve_bytes-r.free_bytes)+' 才达到预留线</small>':''}
   ${r.peer_bytes?'<small>其中其他工作台占用 '+launchAmount(r.peer_bytes)+'</small>':''}
  </div>`;
 }).join('');
 const next=tight?'等空间释放后'+(live?'后台会自动复查。':'刷新预算。'):'';
 return `<section class="launch-space${tight?' tight':''}" aria-label="${title}的磁盘余量">
  <header><h4>${title} · ${tight?'磁盘空间不足':'磁盘余量够用'}</h4><span>${rows.length>1?'每盘':'同盘只'}预留 ${launchAmount(rows[0].reserve_bytes)}</span></header>
  <div class="launch-drives">${cards}</div>
  <small>${next}${scope}${peers}${live?'':'只核对下一项的本机磁盘。实际启动还要检查内存、并发名额和其他工作台的占用。'}</small>
 </section>`;
}
function budgetSourceLink(c){
 const source=c?.reuse_source;
 if(!source)return '';
 const query=new URLSearchParams({panel:'case',section:'result',batch:source.batch,index:source.index,sha:source.result_sha256,fromBudget:1});
 return `<div class="budget-source"><a href="?${esc(query)}" target="_blank" rel="noopener">只读查看原结果 ↗</a>
  <small>批次尾号 ${esc(source.batch.slice(-8))} · 算例 ${Number(source.index)+1}</small>
  ${source.display_scope?'<small class="source-scope">仅限原用途 · '+esc(source.display_scope)+'</small>':''}</div>`;
}
function storageBudgetView(d){
 const s=d.storage;if(!s)return '';
 if(s.reference_only)return `<p>已准备的输入占 ${budgetBytes(s.prepared_bytes)}。按当前原件核对，无需另存结果副本。</p>
 ${(s.observations||[]).map(x=>`<p>${esc(x.city)} · 本清单原运行采样最大 ${budgetBytes(x.peak_bytes)}，最近一次 ${budgetBytes(x.last_bytes)}。${x.finalized?'采样已结束':'观测中'}${x.adequate?'':'，覆盖情况待核对'}。</p>`).join('')}`;
 return `<section class="well" id="storage-budget"><h3>磁盘空间预算</h3>${outputStorageBudget(s)}<div class="metrics"><span><strong>${budgetBytes(s.capacity?.target_free_bytes??d.machine.disk_free_gib*2**30)}</strong>结果位置可用</span><span><strong>${budgetBytes(d.policy.disk_reserve_gib*2**30)}</strong>保留空间</span><span><strong>${budgetBytes(s.available_after_reserve_bytes)}</strong>扣除保留后的余量</span></div>
 <p>本清单已准备输入占用：${budgetBytes(s.prepared_bytes)}，已包含在当前磁盘占用中。</p><p>新增执行模型副本：${budgetBytes(s.execution_model_copy_bytes)}。这里只计模型文件，输出与日志另计。</p>
 <p><strong>预计新增成果保留量：</strong>${budgetRange(d.additional_retained_bytes,budgetBytes)}。</p><p><strong>历史采样空间参考：</strong>${budgetRange(s.historical_peak_allocation_bytes,budgetBytes)}。</p>
 ${s.historical_peak_allocation_bytes&&s.historical_peak_allocation_bytes.max>s.available_after_reserve_bytes?'<p class="warning">历史采样空间参考的上沿超过扣除保留后的余量；请缩小批次或另行安排存储。</p>':''}
 ${s.unknown_peak_cases?`<p class="muted">${s.unknown_peak_cases} 个需算任务缺少足够的同类完整采样；当前不能给出整批运行空间预测。</p>`:''}
 ${s.observations.length?`<h4>本清单的实际运行采样</h4>${s.observations.map(x=>`<p>${esc(x.city)} · ${esc(jobLabels[x.status]||x.status)}：采样最大 ${budgetBytes(x.peak_bytes)}，最近一次 ${budgetBytes(x.last_bytes)}；${x.finalized?'采样已结束':'观测中'}${x.adequate?'':'，覆盖情况待核对'}。</p>`).join('')}`:'<p class="muted">本清单尚无运行采样；开始计算后自动记录，刷新预算可查看。</p>'}
 <p class="muted">采样参考按各算例目录的历史采样最大值合计，包含需保留的结束目录；不等于同时运行峰值，也不保证捕获瞬时最高占用。</p>
 ${d.groups.some(g=>g.observed_peak_range)?`<details><summary>同类已完成样本</summary>${d.groups.filter(g=>g.observed_peak_range).map(g=>`<p>${esc(modes[g.mode])} · ${g.disk_sample_count} 个合格采样：${budgetRange(g.observed_peak_range,budgetBytes)}${g.disk_sample_count<3?'；样本不足，仅展示实测参考':''}。</p>`).join('')}</details>`:''}
 ${s.excluded_disk_observations?`<p class="muted">${s.excluded_disk_observations} 份采样记录未通过核对，未用于估算。</p>`:''}</section>`;
}
function budgetCaseGroup(p,d,reuse){
 const label=reuse?'可复用':'还要算',cases=d.cases.filter(c=>c.reusable===reuse);
 const count=`<span class="budget-count"><span>${label}</span><strong>${cases.length}</strong><small>项</small></span>`;
 if(!cases.length)return `<div class="budget-group empty">${count}<span class="budget-cities">—</span></div>`;
 const names=[...new Set(cases.map(c=>c.city))];
 return `<details class="budget-group ${reuse?'reusable':'compute'}" ${queueDetailAttributes(p.id,reuse?'reuse':'compute')}>
 <summary>${count}<span class="budget-cities">${esc(resultSitePreview(names))} <span aria-hidden="true">⌄</span></span></summary>
 <ul>${cases.map(c=>`<li><strong>${esc(c.city)}</strong><small>${esc(modes[c.mode]||c.mode)} · ${esc(c.reason)}</small>${reuse&&cases.length>1?budgetSourceLink(c):''}</li>`).join('')}</ul></details>`;
}
function budgetDiskWarning(d){
 if(d.storage?.reference_only)return '';
 const free=d.storage?.available_after_reserve_bytes??(d.machine.disk_free_gib-d.policy.disk_reserve_gib)*2**30;
 if(d.storage?.capacity?.fits===false)return d.storage?.variables?'':'整批模型副本和预留空间已超过当前余量。';
 if(d.additional_retained_bytes?.max>free)return '按历史保留量上沿估算，整批可能超过剩余空间。';
 if(d.storage?.historical_peak_allocation_bytes?.max>free)return '历史采样空间上沿超过扣除预留后的余量。';
 return '';
}
function budgetDecisionKey(d){
 const disk=d.storage.startup;
 return JSON.stringify([d.cases.map(c=>[c.index,c.reusable,c.cache_invalid,c.reuse_source]),d.storage.destination,
  budgetDiskWarning(d),disk?.fits,disk?.checks?.map(c=>[c.role,c.shortage_bytes>0]),d.storage.variables?.preflight?.allowed,d.policy]);
}
function budgetAction(p,d,standalone){
 if(p.historical)return '';
 const dest=d?.storage?.destination;
 if(p.existing_batch)return `<aside class="budget-decision"><h4>已提交</h4><p>本次核对显示相同输入当前可复用的结果。</p>
 <button class="primary" data-prepared-batch="${esc(p.existing_batch.id)}">查看原批次</button>
 <button data-action="prepare-independent">另备独立清单（不计算）</button></aside>`;
 if(d?.needs_compute&&d.storage?.variables?.preflight?.allowed===false)return '<aside class="budget-decision"><h4>全量记录暂不能提交</h4><p>'+esc(d.storage.variables.preflight.reason)+' 余量满足后请刷新预算。</p></aside>';
 const button=standalone?'data-question-submit':'data-action="submit-execution"';
 const only=d?.storage?.reference_only,waiting=d?.storage?.startup&&d.storage.startup.fits!==true;
 return `<aside class="budget-decision"><h4>${only?'全部可复用':standalone?'已有预算':'提交到计算队列'}</h4>
 ${only?'<p>只登记原结果的引用，不启动计算，不另存副本。原件或用途有变化时，先请你重新确认。</p>':dest?`<p>结果保存到 <strong>${esc(dest.label)}</strong></p><small class="budget-path">${esc(dest.path)}</small>`:'<p>核对预算与结果保存位置后可以提交。</p>'}
 ${!only&&d?.reusable?`<small>先登记 ${d.reusable} 项复用，另有 ${d.needs_compute} 项进入队列。</small>`:''}
 ${waiting?'<strong class="budget-wait">可以排队，当前需等待</strong>':''}
 ${d&&S.changedSubmitBudget===d?'<p class="warning" role="status">提交前发现复用来源、资源状态或保存位置发生变化。请查看最新预算，再次确认。</p>':''}
 <button type="button" class="primary" ${button}${dest?'':' disabled'}>${standalone?'前往确认提交':only?'确认登记复用':waiting?'确认排队等待':'确认提交到队列'}</button>
 ${standalone?'<small role="status" data-submit-status></small>':''}
 ${dest&&!standalone?`<small>${d.needs_compute===0?'全部可复用；提交时再次核验。':`整份清单共 ${p.case_count} 项，其中 ${d.needs_compute} 项需要计算。`}</small>`:''}</aside>`;
}
function calculationBudgetView(p=S.executionReview,d=S.calculationBudget,standalone=false){
 if(!p)return '';
 const valid=d?.id===p.id&&d?.plan_sha256===p.plan_sha256;
 const reading=!standalone&&pageBudgetRead?.plan===p;
 const refresh=standalone?'':`<button data-action="refresh-calculation-budget"${reading?' disabled':''}>${S.budgetError?'重试估算':'刷新预算'}</button>`;
 const head=`<header class="budget-summary-head"><h3>算例去向</h3>${refresh}</header>`;
 const start=`<div ${standalone?'':'id="calculation-budget"'} class="calculation-budget"><div class="budget-layout"><section class="budget-breakdown">${head}`;
 if(!valid)return start+`<p role="status"${S.budgetError?' class="warning"':''}>${esc(S.budgetError||(reading?'正在估算，可先收起清单。':'预算尚未核对，可刷新读取。'))}</p></section>${budgetAction(p,null,standalone)}</div></div>`;
 const policyChanged=!standalone&&S.execution&&JSON.stringify(S.execution.resources)!==JSON.stringify(d.policy);
 const diskWarning=budgetDiskWarning(d);
 return start+`<div class="budget-groups">${budgetCaseGroup(p,d,true)}${budgetCaseGroup(p,d,false)}</div>
 ${d.reusable===1?budgetSourceLink(d.cases.find(c=>c.reusable)):d.reusable>1?'<small class="budget-stamp">展开「可复用」查看每项原件和采用范围。</small>':''}
 ${d.invalid_cache?`<p class="warning">其中 ${d.invalid_cache} 项缓存未通过核验，已计入「还要算」。</p>`:''}
 <small class="budget-stamp">核对于 ${esc(readableTime(d.created))}</small></section>${budgetAction(p,d,standalone)}</div>
 ${ThermalLedger.summary(p,d)}
 ${p.existing_batch?'':launchSpaceView(d.storage?.startup)}
 ${d.storage?.variables?variableBudget(d.storage.variables.cost,d.storage.variables.preflight,d.storage.variables.estimate):''}
 ${diskWarning?`<p class="warning">${diskWarning} 请核对下方磁盘预算。</p>`:''}
 ${policyChanged?'<p class="warning">设备投入已变化，请刷新预算。</p>':''}
 <details class="budget-fold" ${queueDetailAttributes(p.id,'resources')}><summary>耗时与磁盘预算</summary>
 <p>串行耗时：${budgetRange(d.serial_seconds,budgetTime)}。按 ${d.assumed_parallel} 路均分：${budgetRange(d.ideal_parallel_seconds,budgetTime)}。</p>
 <p class="muted">资源等待会延长实际耗时。当前保留内存 ${d.policy.reserve_gib} GiB，磁盘 ${d.policy.disk_reserve_gib} GiB。${!standalone&&S.resourcesDirty?'尚未应用的设备投入不计入预算。':''}</p>
 ${d.unknown_estimate_cases?`<p class="muted">${d.unknown_estimate_cases} 项缺少同类实测，整批耗时与保留量暂无法估算。</p>`:''}
 ${d.cpu?.enabled?cpuBudgetMarkup(d.cpu):''}
 ${storageBudgetView(d)||`<p>预计新增保留量：${budgetRange(d.additional_retained_bytes,budgetBytes)}；新增磁盘峰值：${budgetBytes(d.peak_extra_bytes)}。</p>`}
 </details><details class="budget-fold" ${queueDetailAttributes(p.id,'basis')}><summary>估算依据与同类样本</summary>
 <p>${esc(d.basis)}</p>${d.limits.map(x=>`<p class="muted">${esc(x)}</p>`).join('')}
 ${d.excluded_history?'<p class="muted">有 '+esc(d.excluded_history)+' 条历史记录缺少可核验的来源、耗时或占用数据，已排除在本次估算之外。</p>':''}
 <p>核对时队列运行 ${d.queue_running} 项，等待 ${d.queue_pending} 项。</p>
 ${d.groups.map(g=>`<p>${esc(modes[g.mode])} · ${g.step_minutes} min · ${esc(resultPeriodTitle(g.period))}：${g.total} 个算例，同类实测 ${g.sample_count} 个。</p>`).join('')}</details></div>`;
}
const openPreparedInputBeforeBudget=openPreparedInput;
openPreparedInput=async function(...args){await openPreparedInputBeforeBudget(...args);showBudgetPage(S.executionReview);};
const executionActionBeforeBudget=executionAction;
executionAction=async function(button){
 if(button.dataset.action==='refresh-calculation-budget'){
  const plan=S.executionReview,section=document.getElementById('execution-review');
  if(plan&&section)void readBudgetPage(plan,true,S.calculationBudget?captureBudgetPlace(section):pendingBudgetPlaces.get(budgetPlaceKey(plan)));
  return true;
 }
 if(button.dataset.action==='open-storage'||button.dataset.action==='refresh-storage'){S.storageReport=await api('/api/storage-status');return true;}
 if(button.dataset.action==='close-storage'){S.storageReport=null;return true;}
 const done=await executionActionBeforeBudget(button);
 if(done&&button.dataset.action==='save-resources'){budgetReads.clear();if(S.executionReview)await refreshCalculationBudget();}
 return done;
};
function storageReportView(){
 const r=S.storageReport;if(!r)return '';
 const labels={available_unverified:'可访问，未重算哈希',matches:'哈希一致',unavailable:'不可访问',directory_unexpanded:'目录存在，未展开',observed_only:'仅记录当前哈希',historical_hash_differs:'与部分历史哈希不同',changed_during_read:'读取期间变化'};
 return `<section class="section" id="storage-report"><div class="row"><h2>存储与恢复</h2><div class="actions"><button data-action="refresh-storage">刷新清单</button><button data-action="close-storage">关闭</button></div></div><p class="muted">${esc(r.created)} · 查看不会备份、迁移或清理文件。</p>
 <div class="metrics"><span><strong>${budgetBytes(r.local_bytes)}</strong>本地待保护内容</span><span><strong>${r.local_files}</strong>文件</span><span><strong>${budgetBytes(r.disk_free_bytes)}</strong>工作区磁盘可用</span></div><p>${esc(r.coverage)}</p>
 <details><summary>各部分占用与外置依赖</summary>${Object.entries(r.groups).map(([k,v])=>`<p>${esc(k)}：${budgetBytes(v.bytes)} · ${v.files} 个文件</p>`).join('')}
 <p>外置依赖状态：${Object.entries(r.dependency_status).map(([s,n])=>`${esc(labels[s]||s)} ${n}`).join('；')}。本页检查可访问性，备份时另做哈希核对；历史来源变化与当前计算输入核验分别记录。</p>
 <div class="table-wrap"><table class="table"><thead><tr><th>登记位置 / 实际位置</th><th>状态</th><th>大小</th></tr></thead><tbody>${r.dependencies.map(x=>`<tr><td>${esc(x.path)}${x.resolved_path!==x.path?'<small>'+esc(x.resolved_path||'未找到')+'</small>':''}</td><td>${esc(labels[x.status]||x.status)}</td><td>${budgetBytes(x.bytes)}</td></tr>`).join('')}</tbody></table></div><p>未展开的链接：${esc(r.links_not_followed.join('；')||'无')}。</p></details>
 <h3>本地备份与隔离恢复</h3>${r.backups.length?r.backups.map(b=>`<p>${esc(b.created)} · ${esc(b.version)} · ${b.files} 个文件 · ${budgetBytes(b.bytes)} · ${b.archive_available?'备份包存在':'备份包不可访问'}<small>${esc(b.archive)}</small></p>`).join(''):'<p>当前尚无完成的工作区备份。</p>'}
 ${r.drills.map(d=>`<p>恢复演练：${d.passed?'文件及数据库核验通过':'待核对'} · ${d.restored_files} 个文件 · ${esc(d.created)}<small>${esc(d.target)}</small></p>`).join('')}
 <p class="muted">本地备份与原件同盘，不能覆盖磁盘损坏。外置依赖不在包内；恢复副本禁用调度，绝对路径尚未迁移。完整异盘灾备需另定目的地与外置资料范围。</p>
 <p><a href="/api/workspace-docs/recovery" target="_blank" rel="noopener">备份与恢复操作说明 ↗</a></p></section>`;
}
const guideViewBeforeRecovery=guideView;
guideView=function(){return guideViewBeforeRecovery()+storageReportView();};
