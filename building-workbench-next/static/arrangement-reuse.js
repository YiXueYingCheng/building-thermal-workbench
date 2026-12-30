'use strict';
// A verified reference belongs to its own batch. It never becomes an imitation
// job in the new batch. Keep the original batch, row and summary bound together.
globalThis.ArrangementReuse=(()=>{
 const e=v=>esc(String(v??''));
 const hash=s=>s?.result_sha256||s?.sha256;
 const sameResult=(a,b)=>a?.batch===b.batch&&a?.index===b.index&&!!hash(b)&&hash(a)===hash(b);
 const nativeSource=s=>s?.review_id&&(s.original_result_sha256||Number.isSafeInteger(s.requested));
 function orderBadge(c){
  return c.source?LayerHistory.badge({model_sha256:c.source.model_sha256??c.reuse_model_sha256,layer_history:c.layer_history}):'';
 }
 function originalLink(s,caption){
  if(!s?.batch||!Number.isSafeInteger(s.index)||s.index<0||!hash(s))return '';
  // Pin the accepted summary, never the pre-review file or the present job.
  const query=new URLSearchParams({panel:'case',section:'result',batch:s.batch,index:s.index,sha:hash(s),fromBudget:1});
  return `<a class="ar-source" href="/?${e(query)}" target="_blank" rel="noopener">${caption} ↗</a>`;
 }
 function sourceLink(check){
  const s=check.source;
  if(!s)return '';
  if(nativeSource(s))return originalLink(s,'查看已采用结果');
  const qs=new URLSearchParams({panel:'result-index',study:'map',batch:s.batch,index:s.index,sha:s.sha256});
  return `<a href="/?${e(qs)}" rel="noopener" target="_blank" class="ar-source" aria-label="在平面图核对${e(check.city)}温控原结果，批次尾号 ${e(s.batch.slice(-8))}">查看温控原结果 ↗</a>`;
 }
 function row(check){
  const s=check.source;
  return `<li>
   <span class="ar-site">${e(check.city)}</span>
   <span>${s?`原结果 v${Number(s.revision)} · 批次尾号 ${e(s.batch.slice(-8))} · 算例 ${Number(s.index)+1} · ${Number(s.step_minutes)} 分钟${orderBadge(check)}`:e(check.reason)}</span>
   ${s?sourceLink(check):'<b>温控需算</b>'}
  </li>`;
 }
 function summary(r){
  if(r.reused===r.controlled)return '温控可复用，预算只需核对自然室温';
  if(!r.reused)return '温控和自然室温都列入预算';
  return `${r.controlled} 个地点中，${r.reused} 个可复用温控结果`;
 }
 function facts(r){
  const list=`<ul class="ar-checks">${r.checks.map(row).join('')}</ul>`;
  return r.controlled<3?list:`<details><summary>逐个地点看来源和原因</summary>${list}</details>`;
 }
 function contract(id){
  return ({monthly_period_v1:'主结果逐月',timeseries_daily_v1:'主结果逐日',
    timeseries_hourly_v1:'主结果逐时',timeseries_timestep_v1:'主结果逐步',
    envelope_probes_v1:'整栋详细记录',variables:'全量记录'})[id]||'原输出设置';
 }
 // Keep the outstanding request separate. Link completed jobs only through
 // their exact saved plan and input bundle, not a matching name or city.
 function history(p,omit=new Set()){
  const w=S.workflow?.data;
  if(!w||!p?.bundle_id||w.id!==p.record_id||w.revision!==p.revision)return '';
  const items=[];
  for(const h of w.preparation_history||[]){
   if(h.bundle_id!==p.bundle_id||!h.plan_sha256||h.lifecycle?.kind!=='finished')continue;
   const partial=b=>b.relation==='covered_dispatch'||b.dispatch_basis?.review===h.id;
   const done=(h.lifecycle.batches||[]).filter(b=>((b.relation==='exact_review'&&b.review===h.id)||partial(b))&&b.mode==='run'&&
       b.jobs?.length&&b.jobs.every(j=>j.batch_id===b.id&&['passed','reused'].includes(j.status)));
   if(!done.length)continue;
   const links=done.filter(b=>!omit.has(b.id)).map(b=>`<a class="ar-source" href="/?panel=result-index&amp;batch=${e(encodeURIComponent(b.id))}" rel="noopener" target="_blank">${partial(b)?'查看已派发部分':'查看结果'} · ${e(b.id.slice(-8))} ↗</a>`).join('');
   const label=h.id===p.id?'这份清单已有结果':'同组输入已有结果';
   items.push(`<div class="ar-finished"><b>${label} · ${e(contract(h.output_contract))}</b>${links}${historicalBudgetButton(h)}</div>`);
  }
  if(items.length<3)return items.join('');
  return `<details><summary>查看同组输入的 ${items.length} 份已完成清单</summary>${items.join('')}</details>`;
 }
 function syncHistory(){
  const cell=document.querySelector('#input-workflow-dialog .ar-history');
  if(!cell)return;
  const p=inputFlowWindow?.model?.prepared;
  if(!p||p.id!==cell.dataset.review)return;
  const value=history(p,new Set(wholeChecks(p,null,true).map(c=>c.source.batch)));
  if(cell.arContent!==value){cell.innerHTML=value;cell.arContent=value;}
 }
 async function external(request,button){
  try{
   const surface=await import('/external/reuse.js')
   if(!button.isConnected||button.closest('dialog:not([open])'))return
   surface.openReuse(request,{token:()=>S.boot.token,changed:()=>clearModelList()})
  }catch(err){
   const host=button.parentElement
   if(!host)return
   let fault=host.querySelector('[data-rr-fault]')
   if(!fault){fault=document.createElement('small');fault.dataset.rrFault='';host.append(fault)}
   fault.textContent='复用入口暂时无法打开，请重试。'
   console.error('复用入口',err)
  }
 }
 // A paired plan may keep the controlled side outside the executable case
 // list. Join only identical site/mode references and trust the live budget
 // over an earlier preparation, including when a source has ceased to match.
 function wholeChecks(d,p,preparing=false){
  const native=d?.native_reuse||p?.native_reuse;
  const paired=d?.reuse_review?.checks||[];
  const direct=d?.direct_result;
  if(!direct&&!native&&!d?.external_reuse?.length&&!paired.some(c=>nativeSource(c.source))&&
      !d?.cases?.some(c=>c.reusable&&nativeSource(c.reuse_source)))return [];
  const cells=new Map();
  function put(c,s){
   const key=JSON.stringify([c.site_id,c.mode]);
   const prior=cells.get(key),previous=prior?.source;
   if(c.reusable!==true||!s?.batch||!Number.isSafeInteger(s.index)||s.index<0||!hash(s)){
    cells.delete(key);return;
   }
   const same=sameResult(previous,s);
   const row={...c,source:same?{...previous,...s}:s};
   if(same&&!row.layer_history&&prior.layer_history){
    row.layer_history=prior.layer_history;
    row.reuse_model_sha256??=prior.reuse_model_sha256;
   }
   cells.set(key,row);
  }
  for(const c of native?.checks||[])put(c,c.source);
  for(const c of paired)if(c.reusable)put(c,c.source);
  if(!preparing)for(const c of d.cases||[])if(typeof c.reusable==='boolean'&&(!direct||c.reusable))put(c,c.reuse_source);
  if(direct){
   const c=d.cases?.[0]||native?.checks?.[0]||{};
   const old=[...cells.values()].find(v=>sameResult(v.source,direct));
   const proof=old||(sameResult(c.reuse_source||c.source,direct)?c:null);
   cells.clear();
   put({...c,...old,layer_history:proof?.layer_history,reuse_model_sha256:proof?.reuse_model_sha256,
        city:direct.city||old?.city||c.city,mode:direct.mode||old?.mode||c.mode,reusable:true},
    {...old?.source,...direct});
  }
  return [...cells.values()];
 }
 function caseLabel(c){
  return [c.city||c.site_id,c.mode==='natural'?'自然室温':c.mode==='controlled'?'温控':''].filter(Boolean).join(' · ')||'原算例';
 }
 function contrastLinks(available){
  const bySite=new Map();
  for(const c of available){
   if(c.mode!=='controlled'||!c.site_id||!hash(c.source))continue;
   bySite.set(c.site_id,bySite.has(c.site_id)?null:c.source);
  }
  const links=[];
  for(const item of available){
   const a=bySite.get(item.site_id),b=item.source;
   if(!a||item.mode!=='natural'||!hash(b))continue;
   const args=new URLSearchParams({panel:'result-index',study:'compare',batch:a.batch,index:a.index,sha:hash(a),
     other:b.batch,otherIndex:b.index,otherSha:hash(b),metric:'t',grain:'step'});
   links.push(`<a class="ar-source" rel="noopener" target="_blank" href="/?${e(args)}">${e(item.city)} · 对照温控与自然室温 ↗</a>`);
  }
  if(!links.length)return '';
  const list=`<div class="ar-contrast-links">${links.join('')}</div>`;
  return links.length<4?list:`<details><summary>查看 ${links.length} 个地点的温控与自然室温对照</summary>${list}</details>`;
 }
 // Saved comparisons bind some controlled results outside the dense case
 // list. Keep source indices, original bindings and dispatch indices distinct.
 function dispatchPlan(d,p){
  const plan=d?.dispatch;
  if(!plan)return null;
  const cases=d.cases||[],refs=(d.reuse_review?.checks||p?.reuse_review?.checks||[]).filter(c=>c.reusable);
  const available=[...refs],pending=[],covered=[];
  for(const c of cases){
   if(c.reusable===false)pending.push(c);
   else if(c.reusable===true){
    available.push({...c,source:c.reuse_source});
    if(c.reuse_source?.coverage_reference===true)covered.push(c);
   }
  }
  function sameIndices(indices,rows){
   if(!Array.isArray(indices)||indices.length!==rows.length)return false;
   const rest=new Set(indices);
   return rows.every(c=>rest.delete(c.index))&&!rest.size;
  }
  const valid=plan.requested===cases.length+refs.length&&available.length===plan.reused&&
   plan.pending===pending.length&&plan.reused+plan.pending===plan.requested&&d.needs_compute===plan.pending&&
   sameIndices(plan.missing_indices,pending)&&sameIndices(plan.covered_indices,covered)&&
   covered.every(({index,reuse_source:s})=>(s.target_index==null||s.target_index===index)&&
    (s.target_review==null||s.target_review===d.id))&&
   available.every(({source:s,site_id,mode})=>s?.batch&&Number.isSafeInteger(s.index)&&s.index>=0&&hash(s)&&
    (s.site_id==null||s.site_id===site_id)&&(!s.mode||s.mode===mode));
  const batch=d.existing_batch||p?.existing_batch||S.execution?.batches?.find(b=>b.dispatch_basis&&b.dispatch_basis.review===d.id);
  const registered=!!batch||Object.keys(d.existing_counts||{}).length>0;
  return {plan,available,pending,covered,valid,batch,registered};
 }
 function dispatchView(info,p){
  const {plan,available,pending,covered,valid,registered}=info;
  if(!valid)return '<section class="ar-budget ar-review-check" role="alert"><strong>预算和算例名单未能对应</strong><span>请刷新预算，重新核对原结果和待算范围。</span></section>';
  const saved=plan.previous_pending-plan.pending;
  const heading=registered?
   `已登记 · 复用 ${plan.reused} 份，另 ${plan.pending} 份已交给原批次`:
   plan.pending?`共 ${plan.requested} 份 · 复用 ${plan.reused} 份，只需计算 ${plan.pending} 份`:
   `${plan.reused} 份均可复用 · 无需新建批次`;
  const savings=saved>0?`<span>比原预算少算 <b>${saved} 份</b>。已有结果包含本次所需的全部读数。</span>`:'';
  const fold=kind=>queueDetailAttributes(p.id,kind);
  const labels=items=>`<ul>${items.map(c=>`<li>${e(caseLabel(c))}${!registered&&c.reason?`<small>${e(c.reason)}</small>`:''}</li>`).join('')}</ul>`;
  const missing=pending.length?`<div class="ar-dispatch-list"><b>${registered?'原批次登记的算例':'待算名单'}</b>
   ${labels(pending.slice(0,6))}${pending.length>6?`<details ${fold('dispatch-cases')}><summary>查看其余 ${pending.length-6} 份</summary>${labels(pending.slice(6))}</details>`:''}</div>`:'';
  const rows=available.map(c=>{
   const s=c.source,caption='查看'+(c.mode==='natural'?'自然室温':'温控')+'原结果';
   let link=originalLink(s,caption);
   if(s.source_origin==='history'){
    const q=new URLSearchParams({panel:'result-index',study:'map',batch:s.batch,index:s.index,sha:hash(s)});
    link=`<a class="ar-source" href="/?${e(q)}" target="_blank" rel="noopener">${caption} ↗</a>`;
   }
   const request=s.coverage_reference&&Number.isSafeInteger(s.requests)?`本次 ${s.requests} 项输出请求，`:'';
   const count=Number.isSafeInteger(s.readings)?
    `<span>${request}所需 ${s.readings.toLocaleString('zh-CN')} 个读数已核齐。</span>`:'';
   const label=s.coverage_reference?'<span class="ar-dispatch-tag">本次新增复用</span>':'<span class="ar-dispatch-tag prior">原预算已复用</span>';
   const scope=s.display_scope?`<span class="ar-scope">适用范围 · ${e(s.display_scope)}</span>`:'';
   return `<div class="ar-whole-row"><div><b>${e(caseLabel(c))}${s.review_id?' · 附说明采用':''} ${label}${orderBadge(c)}</b>${count}${scope}<small>批次尾号 ${e(s.batch.slice(-8))} · 算例 ${s.index+1}</small></div>${link}</div>`;
  }).join('');
  const originals=available.length>4?`<details ${fold('reuse-sources')}><summary>查看 ${available.length} 份原结果</summary>${rows}</details>`:rows;
  return `<section class="ar-budget ar-whole"><div class="ar-whole-head"><strong role="status">${heading}</strong>${savings}</div>
   ${missing}${originals}${contrastLinks(available)}</section>
   <details class="budget-fold ar-frozen-budget" ${fold('frozen-budget')}><summary>查看原预算 · 可复用 ${plan.previous_reused} 份，需算 ${plan.previous_pending} 份</summary>
   <p>原预算把${covered.slice(0,4).map(c=>e(caseLabel(c))).join('、')}${covered.length>4?'等 '+covered.length+' 份':''}列为待算。核对模型、气象、运行条件和每项输出后，确认已有结果能满足本次要求。</p>
   <small>原预算仅供对照。${pending.length&&!registered?'下方耗时和磁盘用量按本次待算名单估算。':''}</small></details>`;
 }
 function wholeGaps(d,checks){
  if(d?.direct_result)return '';
  // A reason belongs to the current check, not a previous plan snapshot.
  const rows=(d?.native_reuse?.checks||[]).filter(c=>c.reusable===false&&c.reason&&
    !checks.some(x=>x.site_id===c.site_id&&x.mode===c.mode));
  if(!rows.length)return '';
  const list=rows.map(c=>`<div class="ar-local-note"><b>${e(caseLabel(c))}</b> ${e(c.reason)}</div>`).join('');
  return rows.length<3?list:`<details><summary>查看 ${rows.length} 份不能整份复用的原因</summary>${list}</details>`;
 }
 function wholeResult(c){
  const s=c.source,label=caseLabel(c);
  const count=v=>Number.isSafeInteger(v)&&v>=0;
  const numbers=[count(s.requested)?'原请求 '+s.requested+' 项':'',
   count(s.series_count)?'实存 '+s.series_count+' 条序列':'',
   count(s.readings)?s.readings.toLocaleString('zh-CN')+' 个读数':'',
   s.not_applicable>0&&count(s.not_applicable)?s.not_applicable+' 项不适用':'',
   count(s.unverified)?'未核实输出 '+s.unverified+' 项':''].filter(Boolean);
  return `<div class="ar-whole-row"><div>
   <b>${e(label)}${s.review_id?' · 附说明采用':''}${orderBadge(c)}</b>
   ${numbers.length?`<span>${e(numbers.join(' · '))}</span>`:''}
   ${s.display_scope?`<span class="ar-scope">适用范围 · ${e(s.display_scope)}</span>`:''}
   <small>批次尾号 ${e(s.batch.slice(-8))} · 算例 ${s.index+1}</small></div>
   ${originalLink(s,s.review_id?'查看已采用结果':'查看原结果')}</div>`;
 }
 function wholeConclusion(d,checks,preparing){
  const pending=preparing?[]:(d.cases||[]).filter(c=>c.reusable===false);
  const natural=pending.filter(c=>c.mode==='natural').length;
  let title='本地完整算例 · '+checks.length+' 份可整份复用';
  let hint=preparing?'实际需计算的份数将在预算中核对。':'';
  if(preparing&&d.existing_batch&&d.native_reuse?.reused&&checks.length===1&&
     d.existing_batch.id===checks[0].source.batch){
   title='温控结果可直接查看 · 无需重算';
   hint='已核对相同输入和输出要求。可直接打开原批次，不新增计算。';
  }else if(d.direct_result){
   title='本地完整算例 · 可直接查看';
   hint='本次条件和输出要求均已核对，无需另建任务。';
  }else if(preparing&&d.reuse_review){
   hint='已核对温控来源。自然室温另行核对，最终份数见预算。';
  }else if(!preparing){
   if(natural&&natural===pending.length&&checks.some(c=>c.mode==='controlled')){
    title='温控可整份复用 · 只需计算自然室温 '+natural+' 份';
    hint='本次预算只计关闭空调的算例，温控不重复计算。';
   }else if(d.needs_compute===0||(!pending.length&&d.cases?.length)){
    hint='无需新增计算。可先查看原结果。';
   }else if(pending.length)hint='其余 '+pending.length+' 份列入计算预算。';
  }
  const list=checks.map(wholeResult).join('');
  return `<div class="ar-whole-head"><strong role="status">${e(title)}</strong>${hint?`<span>${e(hint)}</span>`:''}</div>
   ${checks.length>3?`<details><summary>查看 ${checks.length} 份算例的来源与采用范围</summary>${list}</details>`:list}
   ${wholeGaps(d,checks)}`;
 }
 function externalPart(d,separate=false){
  if(!S.boot?.external_reuse||!d?.external_reuse?.length)return ''
  const opening=separate?
   '<details class="ar-x-check ar-x-optional"><summary>另查外部历史文件 · 按指标选用</summary><small>下方只核对外部文件。这里缺少的记录不影响上方已核实的本地算例。</small>':
   '<section class="ar-x-check"><strong>外部历史文件 · 单独复用所需数据</strong><small>仅查看已有数据无需计算。要生成完整结果，工作台按整份算例核对预算。</small>';
  return `${opening}
   ${d.external_reuse.map(x=>{
    const mode=x.mode==='controlled'?'温控侧':x.mode==='natural'?'自然室温':''
    const heading=[x.city||x.site,mode].filter(Boolean).join(' · ')
    const info=x.lines
    return `<div class="ar-x-entry"><div><b>${e(heading)}</b>
     ${info?`<small>${e(x.source)}</small>
      ${x.available>1?`<small>共 ${e(x.available)} 份来源可选，以下只列这一份。</small>`:''}`:`<small>${e(x.note)}</small>`}</div>
     ${x.request?`<button type="button" data-x-check="${e(JSON.stringify(x.request))}">${x.available===undefined?'核对外部结果':x.available?'选择已有数据':'查看不匹配原因'}</button>`:''}
     ${info?`<div class="ar-x-lines">
      <span>${e(info.counts)}</span>
      ${info.missing?`<strong class="ar-x-gap">${separate?'该外部文件':''}${e(info.missing)}</strong>`:''}
      ${info.pending?`<span class="ar-x-gap">${e(info.pending)}</span>`:''}
      ${info.relief?`<span>${e(info.relief)}</span>`:''}
      ${info.other?`<small>${e(info.other)}</small>`:''}
      ${x.extra_natural?'<small>自然室温是关闭空调的另一份算例，单独核对。</small>':''}
     </div>`:''}</div>`
   }).join('')}${separate?'</details>':'</section>'}`
 }
 document.addEventListener('click',event=>{
  const b=event.target.closest?.('[data-x-check]')
  if(!b||b.disabled)return
  event.stopPropagation()
  void external({review:JSON.parse(b.dataset.xCheck)},b)
 },true)
 function budget(d,p){
  const r=d?.reuse_review;
  const whole=wholeChecks(d,p);
  const x=externalPart(d,!!whole.length);
  const gaps=whole.length?'':wholeGaps(d,whole);
  if(!r&&!whole.length&&!gaps)return x;
  const cases=d.cases||[];
  const n=cases.filter(c=>c.mode==='natural'&&!c.reusable).length;
  const c=cases.filter(c=>c.mode==='controlled'&&!c.reusable).length;
  const title=c>0&&n>0?`需算温控 ${c} 份、自然室温 ${n} 份`:
    n>0?`只需补算自然室温 ${n} 份`:c>0?`只需补算温控 ${c} 份`:'全部可复用，无需新增计算';
  const note=r?.reused?'已核对的温控原结果直接引用，不重复排队。':x?'按整份算例计算，不能只求解缺少的指标。':'温控和自然室温分别核对。';
  const links=contrastLinks([...(r?.checks||[]).filter(c=>c.reusable),
     ...cases.filter(c=>c.reusable).map(c=>({...c,source:c.reuse_source}))]);
  if(whole.length){
   const old=r&&!p?.historical?history(p,new Set(whole.map(c=>c.source.batch))):'';
   return `<section class="ar-budget ar-whole">${wholeConclusion(d,whole,false)}${links}${old}</section>${x}`;
  }
  if(gaps)return `<section class="ar-budget ar-whole ar-review-check"><strong>本地完整算例 · ${c||n?e(title):'暂不能整份复用'}</strong>${gaps}${r&&!p?.historical?history(p):''}</section>${x}`;
  return x+`<div class="ar-budget"><strong>${x?'本地完整算例 · ':''}${e(title)}</strong><span>${note}</span>${links}${p?.historical?'':history(p)}</div>`;
 }
 function connect(d,m,v){
  d.querySelector('.ar-review')?.remove();
  d.querySelector('.ar-x-prepared')?.remove();
  const prepared=m.prepared,r=prepared?.reuse_review,anchor=d.querySelector('.flow-solver');
  if(!prepared||!anchor||v.detail||S.dirty||!m.generated||prepared.bundle_id!==m.generated.id
      ||!ThermalFlow.matchesManifest(m,m.generated)||ThermalFlow.edits(m))return;
  const whole=wholeChecks(prepared,null,true);
  const gaps=whole.length?'':wholeGaps(prepared,whole);
  const part=externalPart(prepared,!!whole.length)
  if(part)anchor.insertAdjacentHTML('afterend','<div class="ar-x-prepared">'+part+'</div>')
  if(!r&&!whole.length&&!gaps)return;
  const panel=document.createElement('section');
  panel.className='ar-review'+(whole.length?' ar-whole':gaps?' ar-review-check ar-whole':r.reused===r.controlled?'':' ar-review-check');
  panel.setAttribute('aria-label',whole.length||gaps?'本地完整算例复用核对':'温控结果复用核对');
  const refresh=`<button class="th-link" type="button" data-ar-refresh ${m.pending||m.recovering?'disabled':''}>重新查复用</button>`;
  const title=r&&(!r.reused&&r.controlled>1?'各地点的两份输入都列入预算':summary(r));
  panel.innerHTML=whole.length||gaps?
   `${whole.length?wholeConclusion(prepared,whole,true):'<strong>本地完整算例 · 暂不能整份复用</strong>'+gaps}<div class="ar-heading">${refresh}</div>
    ${r?`<div class="ar-history" data-review="${e(prepared.id)}"></div>`:''}`:
   `<div class="ar-heading"><strong role="status">${part?'要求完整输出时，':''}${e(title)}</strong>${refresh}</div>
    <div class="ar-count">当前清单 · ${e(contract(prepared.output_contract))} · 本次共 ${r.requested} 份 · 温控${part?'整份':''}可复用 ${r.reused} 份 · 其余 ${r.pending} 份继续核对</div>
   ${facts(r)}<div class="ar-history" data-review="${e(prepared.id)}"></div>`;
  anchor.after(panel);syncHistory();
  panel.querySelector('[data-ar-refresh]').addEventListener('click',event=>{
   event.stopPropagation();
   if(!m.pending&&inputFlowWindow?.model===m){
    for(const [key,item] of budgetReads)if(!item.pending&&JSON.parse(key)[0]===prepared.id)budgetReads.delete(key);
    void prepareInputFlow(m,m.generated.id).catch(error=>{m.error=error.message;renderInputFlow();});
   }
  });
 }
 return {connect,budget,sourceLink,syncHistory,external,wholeChecks,dispatchPlan,dispatchView};
})();

