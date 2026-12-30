'use strict';
let rtSequence=0,rtState=null;
const rtInventories=new RecentViewReader();
const rtDetails=new DialogReads(8);
const rtRoomReads=new RecentViewReader(4);
function rtDetail(kind,params){
 return rtReadDetail(rtState.batch,rtState.index,rtState.inventory.view_token,kind,params);
}
function rtReadDetail(batch,index,token,kind,params){
 // The location chart, timeline and comparison share this exact building read.
 if(kind==='daily'&&params.scope==='building')params={scope:'building',start:params.start,end:params.end};
 const url=rtCaseUrl(kind,batch,index,params);
 return rtDetails.read(JSON.stringify([url,token]),async()=>{
  const result=await api(url);
  if(result.view_token!==token||(kind==='daily'&&(result.batch!==batch||result.index!==index)))throw Error('结果资料已更新，请重新打开。');
  return result;
 });
}
const rtFreq={Daily:'逐日',Monthly:'逐月','Run Period':'整个计算时段',Hourly:'逐时','Zone Timestep':'逐步','HVAC System Timestep':'HVAC 系统步'};
function rtDialog(){
 let d=document.getElementById('result-timeline');
 if(!d){d=document.createElement('dialog');d.id='result-timeline';d.setAttribute('aria-labelledby','rt-title');document.body.append(d);d.addEventListener('cancel',e=>{e.preventDefault();rtClose();});}
 return d;
}
function rtClose(){
 const trigger=rtState?.trigger;
 const d=rtDialog();d.close();
 if(trigger?.isConnected)trigger.focus({preventScroll:true});
}
function rtShell(body){
 const d=rtDialog(), back=rtState.context?'返回月度差异':rtState.fromChart?'返回冷热图':'返回结果';
 const sub=rtState.inventory?.city || rtState.context?.city || '';
 d.innerHTML=`<header class="viewer-head"><div><h2 id="rt-title">${sub?`<span class="rt-city">${esc(sub)}</span> · `:''}<span id="rt-view-title">计算结果概览</span></h2>${sub?`<p class="muted">算例 ${rtState.index+1}${rtState.inventory?.period?' · '+monthPeriodText(rtState.inventory.period):''}</p>`:''}</div><button data-rt-close autofocus>${back}</button></header>${rtState.inventory?rtFrequencyBanner(rtState.inventory):''}<div class="focused-body">${body}</div>`;
 if(d.open)d.querySelector('[data-rt-close]').focus({preventScroll:true});
}
function rtCaseUrl(kind,batch,index,extra={}){return '/api/result-timeline/'+kind+'?'+new URLSearchParams({batch,index,...extra});}
function rtReadInventory(batch,index){
 const url=rtCaseUrl('inventory',batch,index);
 return rtInventories.read(url,false,async known=>{
  const result=await api(url+(known?'&known='+encodeURIComponent(known):''));
  return {view_token:result.view_token,summary:result.unchanged?undefined:result};
 });
}
function rtOptions(a){return a.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('');}
function rtMD(m,d){return [m,d].map(x=>String(x).padStart(2,'0')).join('-');}
function rtMonthRange(){
 const [s,sd,e,ed]=rtState.inventory.period,m=rtState.month;
 const first=m===s?sd:1,last=m===e?ed:new Date(Date.UTC(2025,m,0)).getUTCDate();
 return {start:rtMD(m,first),end:rtMD(m,last),first,last};
}
function rtDateFields(prefix){
 const range=rtMonthRange();
 return `<div class="rt-dates"><label>开始月-日<input id="${prefix}-start" value="${range.start}" maxlength="5"></label><label>结束月-日<input id="${prefix}-end" value="${range.end}" maxlength="5"></label></div>`;
}
function rtFrequencyBanner(d){
 const entries=d.frequencies.filter(f=>f.records>0);
 const step=entries.filter(f=>[-1,0].includes(f.IntervalType)).sort((a,b)=>a.min_minutes-b.min_minutes)[0];
 const finest=step||[1,2,3,4].map(i=>entries.find(f=>f.IntervalType===i)).find(Boolean);
 const label=step?(step.min_minutes===step.max_minutes?`每 ${step.min_minutes} min`:`系统步，${step.min_minutes}–${step.max_minutes} min`):({1:'逐小时',2:'逐日',3:'逐月',4:'整个计算时段'})[finest?.IntervalType];
 const counts=entries.map(f=>esc(f.label)+' '+format(f.records,0)+' 条').join(' · ');
 const note=finest?.IntervalType===3?'可查看每月统计，月内具体时刻未记录。':finest?.IntervalType===4?'本次仅保存整个计算时段的汇总。':entries.length?'各指标可查的频率取决于其实际记录。':'';
 return `<section class="rt-frequency-banner" aria-label="算例实际输出频率"><div><strong>最细输出 · ${esc(label||'无时间记录')}</strong><span>模型求解步长 ${esc(d.step_minutes)} min</span></div><p>${counts?'时间记录：'+counts+'。 ':''}${note}</p></section>`;
}
function rtHasDays(d){return d.systems.length>0||d.building_daily_candidate===true;}
function rtDaySource(d){
 const src=d.daily_source;
 if(!src)return '原生逐日记录';
 return src.kind==='derived'?`${src.label} · ${src.system_count} 个系统 · 每天 ${src.intervals_per_day} 个区间`:src.label;
}
function rtDayPanel(d){
 if(!rtHasDays(d))return '';
 const canBuild=!d.building_daily_issue||d.building_daily_candidate;
 const building=canBuild?'<option value="">整栋建筑（全部系统）</option>':'';
 const note=d.building_daily_candidate?'先核对全期逐步记录，再按天汇总整栋显热。单个系统的原读数可在「数据探索」查看。':d.building_daily_issue;
 return `<section data-rt-panel="daily" hidden><h3>逐日显热需求</h3>
  <div class="rt-fields"><label>查看范围<select id="rt-system">${building}${rtOptions(d.systems)}</select></label>${rtDateFields('rt')}</div>
  ${note?`<p class="muted">${esc(note)}</p>`:''}
  ${canBuild?'<button data-rt-period>选择整个计算时段</button>':''}
  <button class="primary" data-rt-load>读取所选范围</button><div id="rt-daily" aria-live="polite"></div></section>`;
}
function rtInventory(d){
 const [start,,end]=d.period, monthChoices=Array.from({length:end-start+1},(_,i)=>[start+i,(start+i)+' 月']);
 const tabs=[['month','月度概览'],...(rtHasDays(d)?[['daily','逐日冷热需求']]:[]),['source','输出清单与来源']];
 const sides=rtState.context?.sides;
 const context=sides?`<label>对照工况<select id="rt-side">${options(sides.map((s,i)=>[i,s.name]),rtState.context.side)}</select></label>`:'';
 return LayerHistory.render(d)+`${d.registered_status==='review'?'<p class="warning" role="status">此结果仍待复核。可在「输出清单与来源」查看接受说明。</p>':''}<div class="rt-navigation"><div class="rt-toolbar">${context}<label>查看月份<select id="rt-month">${options(monthChoices,rtState.month)}</select></label></div>
 <div class="rt-tabs" role="group" aria-label="查看内容">${tabs.map(([k,v])=>`<button data-rt-tab="${k}" aria-pressed="false">${v}</button>`).join('')}${explorerEntry(rtReference(d,rtState))}${d.stack_selections?.length?'<button data-stack-open data-batch="'+esc(d.batch)+'" data-index="'+d.index+'">材料响应</button>':''}</div></div>
 <section data-rt-panel="month"></section>
 ${rtDayPanel(d)}
 <section data-rt-panel="source" hidden><h3>实际输出频率</h3><p>${esc(d.acceptance_note||'沿用已登记接受范围')}</p><div class="viewer-table"><table class="table"><thead><tr><th>频率</th><th>时间记录数</th></tr></thead><tbody>${d.frequencies.map(f=>`<tr><td>${esc(f.label)}</td><td>${f.records}</td></tr>`).join('')}</tbody></table></div>
 <details><summary>按变量类别查看输出数量</summary><div class="viewer-table"><table class="table"><thead><tr><th>变量类别</th><th>频率</th><th>登记项数</th></tr></thead><tbody>${d.coverage.map(x=>`<tr><td>${esc(x.signal)}</td><td>${esc(rtFreq[x.frequency]||x.frequency)}</td><td>${x.items}</td></tr>`).join('')}</tbody></table></div></details>
 <details><summary>原始变量与对象（${d.dictionary.length} 项）</summary><label>查找原始输出<input type="search" id="rt-dictionary-search" placeholder="输入中文指标、原变量、对象或 #编号"></label><div id="rt-dictionary"></div></details>
 <details><summary>文件与核对时间</summary><p>SQL 校验值 <code>${esc(d.sql_sha256)}</code></p><p>文件核对 ${format(d.timing.verification_seconds,3)} 秒，读取与登记复查 ${format(d.timing.query_seconds,3)} 秒。</p></details></section>`;
}
function rtMonthView(){
 const d=rtState.inventory,m=rtState.month;
 const row=d.monthly_loads?.find(r=>r.month===m), ctl=d.monthly_controls||{};
 const controls=[];
 function card(label,value){return `<div><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`;}
 for(const [key,label] of [['face_a','采用 A 的时间占比'],['compressed','压缩时间占比'],['layer_state_c','受控层处于 C 态的时间占比'],['switches','热阻切换次数']]){
   if(!ctl[key])continue;
   const value=ctl[key].months?.[m];
   if(!Number.isFinite(value)){controls.push(card(label,ctl[key].error||'缺少本月读数'));continue;}
   if(key==='face_a')controls.push(card('光学参数组选用时间占比','A '+format(value*100)+'% / B '+format((1-value)*100)+'%'));
   else controls.push(card(label,key==='switches'?format(value,0)+' 次':format(value*100)+'%'));
   if(key==='compressed')controls.push(card('蓬松时间占比',format((1-value)*100)+'%'));
 }
 const finer=d.dictionary.some(r=>['Hourly','Zone Timestep'].includes(r.ReportingFrequency));
 const signals=[...new Set(d.dictionary.filter(r=>r.KeyValue==='EMS' && rtControlName(r.Name) && rtQueryable.includes(r.ReportingFrequency)).map(r=>r.Name))];
 const shortcuts=signals.length>4?`<label>材料控制指标<select id="rt-material-signal">${options(signals.map(n=>[n,rtControlName(n)]),signals[0])}</select></label><button data-rt-explore data-rt-control-picker>查看材料时序</button>`:signals.map(name=>`<button data-rt-explore data-rt-control="${esc(name)}">查看${esc(rtControlName(name))}</button>`).join('');
 const note=signals.length?'按指标查看实际保存的材料状态。区间占比无法还原区间内的具体切换时刻。':'本结果未登记可识别的材料控制时序。';
 const daily=d.building_daily_candidate?'可以核对逐步记录，汇总整栋建筑的每日显热需求。':d.systems.length?(d.building_daily_issue?'本月可查看各系统的逐日供暖、制冷需求。':'可查看整栋建筑或单个系统的逐日供暖、制冷需求。'):finer?'可按指标查看已记录的细时段。':'本结果的房间或系统需求明细请按实际输出频率查看。';
 return `${row?sensibleLoadSummary(row,`${m} 月建筑显热需求`):'<p>本结果没有建筑月度冷热需求汇总。</p>'}
 ${controls.length?`<h3>材料控制的月度记录</h3><div class="rt-cards rt-controls">${controls.join('')}</div>`:''}
 <p class="muted">${note} ${daily}</p><div class="actions">${shortcuts}${rtHasDays(d)?'<button data-rt-tab-jump="daily">查看逐日冷热需求</button>':''}</div>
 ${!finer?`<details class="rt-estimate"><summary>如需补算 · 估算新计算的短时段记录量</summary><div class="rt-toolbar"><label>起始日<select id="rt-est-start">${rtOptions(Array.from({length:rtMonthRange().last-rtMonthRange().first+1},(_,i)=>String(rtMonthRange().first+i)))}</select></label>
 <label>天数<input id="rt-est-days" type="number" min="1" max="31" value="${Math.min(7,rtMonthRange().last-rtMonthRange().first+1)}"></label>
 <label>计划输出<select id="rt-est-frequency"><option value="step">逐步</option><option value="hour">逐时</option><option value="day">逐日</option></select></label></div><p id="rt-est-output" aria-live="polite"></p>
 <p class="muted">需要补算时，在研究方案中选定短时段，再到「计算安排」选保存频率、核对预算并提交。这里仅估算记录数。</p></details>`:''}
 <details><summary>结果接受说明</summary><p>${esc(d.acceptance_note||'沿用原结果接受范围')}</p></details>`;
}
function rtEstimate(){
 const d=rtDialog(),out=d.querySelector('#rt-est-output');if(!out)return;
 const day=Number(d.querySelector('#rt-est-start').value),days=Number(d.querySelector('#rt-est-days').value);
 const max=Math.min(31,rtMonthRange().last-day+1);
 d.querySelector('#rt-est-days').max=max;
 if(!Number.isInteger(days)||days<1||days>max){out.textContent=`请选择 1 至 ${max} 天。`;return;}
 const freq=d.querySelector('#rt-est-frequency').value,n=freq==='day'?1:freq==='hour'?24:1440/rtState.inventory.step_minutes;
 out.textContent=`${rtMD(rtState.month,day)} 至 ${rtMD(rtState.month,day+days-1)}，每个变量、每个对象预计 ${format(days*n,0)} 个读数。实际文件大小还取决于输出对象数量。`;
}
function rtReference(d,state){
 const ref={batch_id:d.batch,index:d.index,result_sha256:d.summary_sha256};
 if(state?.selectedBatch&&(state.selectedBatch!==d.batch||state.selectedIndex!==d.index))
  ref.original_failure={batch_id:state.selectedBatch,index:state.selectedIndex};
 return ref;
}
function rtResultEntries(ref){
 const button=(view,title)=>`<button class="batch-timeline-entry" data-rt-batch="${esc(ref.batch_id)}" data-rt-index="${Number(ref.index)}" data-rt-sha="${esc(ref.result_sha256||'')}" data-rt-parent="${esc(ref.original_failure?.batch_id||'')}" data-rt-parent-index="${ref.original_failure?.index??''}" data-rt-view="${view}">${title}</button>`;
 return [explorerEntry(ref),button('month','计算结果概览'),button('source','输出清单与来源')].join(' ');
}
function rtDictionary(){
 const target=rtDialog().querySelector('#rt-dictionary');if(!target)return;
 const q=rtDialog().querySelector('#rt-dictionary-search').value.normalize('NFKC').trim().toLowerCase();
 const rows=rtState.inventory.dictionary.filter(r=>{
   if(/^#-?[0-9]+$/.test(q))return rtSqlIds(r).includes(Number(q.slice(1)));
   const fields=[r.display?.label,...(r.display?.aliases||[]),rtVariableName(r.Name),r.Name,r.KeyValue,r.ReportingFrequency,rtFreq[r.ReportingFrequency]];
   return fields.join(' ').normalize('NFKC').toLowerCase().includes(q);
 });
 const line=r=>{
   const id=r.ReportDataDictionaryIndex,name=rtControlName(r.Name)||r.display?.label||rtVariableName(r.Name);
   const action=!r.IsMeter&&rtQueryable.includes(r.ReportingFrequency)?`<button data-rt-variable="${id}">查看数据</button>`:'仅列示';
   return `<tr><td>${esc(rtSqlLabel(r))} · ${esc(name)}${r.Name!==name?`<br><small>${esc(r.Name)}</small>`:''}</td>
     <td>${esc(r.KeyValue)}</td><td>${esc(rtFreq[r.ReportingFrequency]||r.ReportingFrequency)}</td>
     <td>${esc(r.Units||'无量纲')} · ${esc(r.Type)}</td><td>${action}</td></tr>`;
 };
 target.innerHTML=`<p>匹配 ${rows.length} 项，显示前 ${Math.min(rows.length,100)} 项。</p><div class="viewer-table"><table class="table"><thead><tr><th>原变量</th><th>原对象</th><th>频率</th><th>单位／统计</th><th>数据探索</th></tr></thead><tbody>${rows.slice(0,100).map(line).join('')}</tbody></table></div>`;
}
function rtExploreFromTimeline(b){
 const d=rtState.inventory,ref=rtReference(d,rtState);
 const name=b.dataset.rtControl||rtDialog().querySelector('#rt-material-signal')?.value;
 const match=d.dictionary.filter(r=>!r.IsMeter&&(b.hasAttribute('data-rt-variable')?
  rtSqlIds(r).includes(Number(b.dataset.rtVariable)):r.KeyValue==='EMS'&&r.Name===name));
 const f=rtQueryable.find(freq=>match.some(r=>r.ReportingFrequency===freq));
 const rows=match.filter(r=>r.ReportingFrequency===f);
 if(!f||rows.length!==1){
   rtShowTab('source');
   const search=rtDialog().querySelector('#rt-dictionary-search');
   search.closest('details').open=true;search.value=name||'';rtDictionary();search.focus();return;
 }
 const [sm,sd,em,ed]=d.period;
 let {start,end,first,last}=rtMonthRange();
 if(f==='Run Period'){start=rtMD(sm,sd);end=rtMD(em,ed);}
 const maxDays=Math.floor(12000*d.step_minutes/1440);
 const clipped=f==='Zone Timestep'&&last-first+1>maxDays;
 if(clipped){
  const wanted=Number(rtState.daily?.rows[rtState.dayIndex]?.date.slice(3)||rtState.fromChart?.slice(3)||first);
  const begin=Math.min(last-maxDays+1,Math.max(first,wanted));
  start=rtMD(rtState.month,begin);end=rtMD(rtState.month,begin+maxDays-1);
 }
 void openExplorer(ref,b,{sha:d.summary_sha256,ids:[rows[0].ReportDataDictionaryIndex],start,end,bin:'raw',point:0,mode:'metric',
   rangeNote:clipped?`本月超过单次读取量，先看 ${start} 至 ${end} 共 ${maxDays} 天。可调整起止日期分段导出。`:''});
}
function rtShowTab(tab){
 const d=rtDialog(),panel=d.querySelector(`[data-rt-panel="${tab}"]`);if(!panel)return;
 for(const p of d.querySelectorAll('[data-rt-panel]'))p.hidden=p!==panel;
 for(const b of d.querySelectorAll('[data-rt-tab]'))b.setAttribute('aria-pressed',String(b.dataset.rtTab===tab));
 if(rtState.tab!==tab)d.querySelector('.focused-body').scrollTop=0;
 rtState.tab=tab;
 d.querySelector('#rt-view-title').textContent=tab==='source'?'输出清单与来源':'计算结果概览';
 if(tab==='month' && panel.dataset.month!==String(rtState.month)){
   panel.innerHTML=rtMonthView();panel.dataset.month=rtState.month;rtEstimate();
 }
 if(tab==='daily'&&!panel.dataset.initialRead){
  panel.dataset.initialRead='1';
  void rtLoad();
 }
 if(tab==='source'&&!d.querySelector('#rt-dictionary').children.length)rtDictionary();
}
async function rtOpen(batch,index,context=null,trigger=document.activeElement){
 const view=trigger?.dataset?.rtView;
 const expected=context?.sides[context.side];
 const sha=expected?.sha||trigger?.dataset?.rtSha;
 const selectedBatch=expected?.selectedBatch||trigger?.dataset?.rtParent||batch;
 const selectedIndex=expected?.selectedIndex??(trigger?.dataset?.rtParentIndex?Number(trigger.dataset.rtParentIndex):index);
 const fromChart=trigger?.dataset?.rtDate;
 const key=JSON.stringify([batch,index,context,sha,selectedBatch,selectedIndex,fromChart,fromChart?view:'']),dialog=rtDialog();
 const same=rtState?.key===key;
 const state=same?rtState:{key,batch,index,context,selectedBatch,selectedIndex,fromChart,
   month:context?.month??(fromChart?Number(fromChart.slice(0,2)):undefined)};
 rtState=state;state.trigger=trigger;
 if(!same)rtSequence++;
 if(!state.inventory)rtShell('<p role="status">正在读取当前算例实际保存的频率与时段…</p>');
 if(!dialog.open)dialog.showModal();
 // Keep the current controls, scroll position and pending detail read while the receipt is checked.
 const body=dialog.querySelector('.focused-body');body.inert=true;
 const request=(state.openRequest||0)+1;
 state.openRequest=request;
 try{
   const receipt=await rtReadInventory(batch,index);
   if(rtState!==state||request!==state.openRequest)return;
   const d=receipt.summary;
   if(d.batch!==batch||d.index!==index||(sha&&sha!==d.summary_sha256)||
      (expected&&!['passed','reused'].includes(d.registered_status)))throw Error('已有结果登记发生变化，请返回来源页重新读取。');
   if(state.inventory===d){
     if(view&&view!==state.tab&&!(view==='month'&&state.tab==='daily'))rtShowTab(view);
     return;
   }
   rtSequence++;state.daily=null;
   state.inventory=d;
   state.month=state.month>=d.period[0]&&state.month<=d.period[2]?state.month:d.period[0];
   rtShell(rtInventory(d));rtShowTab(view||'month');
 }catch(e){
   if(rtState===state&&request===state.openRequest){
    rtSequence++;state.inventory=null;state.daily=null;
    rtShell(`<p class="warning" role="alert">${esc(e.message)}</p><p>可返回结果检查原始资料。</p>`);
   }
 }finally{
   if(rtState===state&&request===state.openRequest)body.inert=false;
 }
}
function rtInvalidate(){
 if(!rtState)return;rtSequence++;rtState.daily=null;
 const b=rtDialog().querySelector('[data-rt-load]');if(b)b.disabled=false;
 const t=rtDialog().querySelector('#rt-daily');if(t)t.textContent='请读取所选范围的逐日需求。';
}
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-rt-period],[data-rt-batch],[data-rt-close],[data-rt-load],[data-rt-export],[data-rt-day],[data-rt-tab],[data-rt-tab-jump],[data-rt-rooms],[data-rt-room-retry],[data-rt-variable],[data-rt-explore]');
 if(!b)return;e.preventDefault();e.stopImmediatePropagation();
 if(b.hasAttribute('data-rt-variable')||b.hasAttribute('data-rt-explore'))rtExploreFromTimeline(b);
 else if(b.dataset.rtTab||b.dataset.rtTabJump)rtShowTab(b.dataset.rtTab||b.dataset.rtTabJump);
 else if(b.hasAttribute('data-rt-close'))rtClose();
 else if(b.hasAttribute('data-rt-period')){
   const d=rtDialog(),[sm,sd,em,ed]=rtState.inventory.period;
   d.querySelector('#rt-start').value=rtMD(sm,sd);d.querySelector('#rt-end').value=rtMD(em,ed);rtInvalidate();
 }
 else if(b.hasAttribute('data-rt-rooms')){
   rtState.roomsOpen=!rtState.roomsOpen;b.setAttribute('aria-expanded',String(rtState.roomsOpen));
   b.textContent=rtState.roomsOpen?'收起房间明细':'按房间展开';
   rtDialog().querySelector('#rt-room-readout').hidden=!rtState.roomsOpen;
   if(rtState.roomsOpen)void rtShowRooms();
 }
 else if(b.hasAttribute('data-rt-room-retry'))void rtShowRooms();
 else if(b.hasAttribute('data-rt-load'))rtLoad();
 else if(b.hasAttribute('data-rt-export'))rtExport();
 else if(b.hasAttribute('data-rt-day'))rtSelectDay(Number(b.dataset.rtDay));
 else rtOpen(b.dataset.rtBatch,Number(b.dataset.rtIndex),null,b);
},true);
document.addEventListener('input',e=>{
 if(e.target.id==='rt-dictionary-search')rtDictionary();
 else if(e.target.id==='rt-est-days')rtEstimate();
 else if(['rt-start','rt-end'].includes(e.target.id))rtInvalidate();
});
document.addEventListener('change',e=>{
 const t=e.target;
 if(['rt-est-start','rt-est-frequency'].includes(t.id))rtEstimate();
 else if(t.id==='rt-day')rtSelectDay(t.selectedIndex);
 else if(t.id==='rt-system'){
   const period=rtDialog().querySelector('[data-rt-period]');if(period)period.hidden=!!t.value;
   if(t.value){const range=rtMonthRange();rtDialog().querySelector('#rt-start').value=range.start;rtDialog().querySelector('#rt-end').value=range.end;}
   rtInvalidate();
 }
 else if(t.id==='rt-side'){
   const ctx={...rtState.context,side:Number(t.value),month:rtState.month},side=ctx.sides[ctx.side];
   rtOpen(side.batch,side.index,ctx,rtState.trigger);
 }else if(t.id==='rt-month'){
   rtState.month=Number(t.value);rtInvalidate();
   const dailyPanel=rtDialog().querySelector('[data-rt-panel="daily"]');
   if(dailyPanel)delete dailyPanel.dataset.initialRead;
   const range=rtMonthRange();
   if(rtDialog().querySelector('#rt-start')){
     rtDialog().querySelector('#rt-start').value=range.start;rtDialog().querySelector('#rt-end').value=range.end;
   }
   rtShowTab(rtState.tab);
 }
});
function rtChart(data){
 const n=data.rows.length,peak=Math.max(...data.rows.map(r=>Math.max(r.heating_kWh,r.cooling_kWh)),0);
 const raw=peak/3,mag=peak?10**Math.floor(Math.log10(raw)):1;
 const step=([1,2,2.5,5,10].find(k=>k*mag>=raw)||10)*mag;
 const ticks=peak?Math.ceil(peak/step):0,cap=ticks*step;
 const x=i=>n===1?500:8+984*i/(n-1),y=v=>cap?134-122*v/cap:75;
 const grid=[],axis=[];
 for(let i=0;i<=ticks;i++){
  const pos=y(step*i);
  grid.push(`<line x1="0" x2="1000" y1="${pos}" y2="${pos}"/>`);
  axis.push(`<text x="100%" y="${pos}" dy=".35em" text-anchor="end">${(step*i).toLocaleString('zh-CN',{maximumSignificantDigits:4})}</text>`);
 }
 const lines=['heating','cooling'].map(type=>{
  const points=data.rows.map((r,i)=>`${x(i)},${y(r[type+'_kWh'])}`).join(' ');
  return `<polyline class="rt-line ${type}" points="${points}"/>`;
 });
 return `<div class="rt-load-chart" data-days="${n}" data-cap="${cap}">
 <span class="rt-axis-unit" aria-hidden="true">kWh</span>
 <svg class="rt-load-axis" aria-hidden="true">${axis.join('')}</svg>
 <svg class="rt-load-lines" viewBox="0 0 1000 146" preserveAspectRatio="none" role="img" aria-label="逐日供暖与制冷需求，可点击选日">
 <g class="rt-grid">${grid.join('')}</g>${lines.join('')}
 <line class="rt-day-guide" y1="6" y2="140"/><line class="rt-dot heating"/><line class="rt-dot cooling"/></svg>
 <div class="rt-load-dates">${[...new Set([0,Math.floor((n-1)/2),n-1])].map(i=>`<span>${esc(data.rows[i].date)}</span>`).join('')}</div></div>`;
}

function rtDaily(d){
 const rooms=d.scope==='building'&&d.daily_source?.kind!=='derived'&&['passed','reused'].includes(d.registered_status);
 return `<header class="rt-day-title"><h4>${esc(d.system)} · 每日显热需求</h4><span>${esc(d.start)} — ${esc(d.end)} · ${d.rows.length} 天</span></header>
 <p class="muted" data-rt-day-source>${esc(rtDaySource(d))}</p>
 ${d.daily_source?.warning?`<p class="warning" role="alert">${esc(d.daily_source.warning)}</p>`:''}
 <div class="rt-day-controls"><label>日期 <select id="rt-day">${d.rows.map(r=>{const [m,day]=r.date.split("-").map(Number);return `<option value="${esc(r.date)}">${m} 月 ${day} 日</option>`;}).join("")}</select></label>
 <label class="rt-follow"><input type="checkbox" id="rt-follow" role="switch" aria-label="跟随鼠标"><span>跟随鼠标</span></label></div>
 <dl id="rt-selected" class="rt-day-values" aria-live="polite">${[['heating','供暖'],['cooling','制冷'],['total','当日合计']].map(([key,label])=>`<div><dt class="load-key ${key}">${label}</dt><dd><b data-day-value="${key}"></b> <small>kWh</small></dd></div>`).join('')}</dl>
 ${rtChart(d)}
 <p class="rt-range-sums">所选时段累计　供暖 ${format(d.sums.heating_kWh,3)} · 制冷 ${format(d.sums.cooling_kWh,3)} · 合计 ${format(d.sums.total_kWh,3)} kWh</p>
 ${rooms?'<div class="rt-day-actions"><button data-rt-rooms aria-expanded="false" aria-controls="rt-room-readout">按房间展开</button></div>':''}
 <div class="load-export"><div><strong>${esc(d.system)} · ${esc(d.start)} 至 ${esc(d.end)} · ${d.rows.length} 行</strong>
 <span>逐日供暖、制冷、合计（kWh）及来源。标出所选日期${rooms?'，不含房间分项':''}。</span></div>
 <button data-rt-export>导出逐日 CSV</button></div>
 ${rooms?'<section id="rt-room-readout" hidden></section>':''}
 <details><summary>逐日数值 · ${d.rows.length} 天</summary><p>${esc(d.meaning)}</p><p>${esc(d.acceptance_note||'')}</p><div class="viewer-table"><table class="table"><thead><tr><th>月-日</th><th>供暖 / kWh</th><th>制冷 / kWh</th><th>合计 / kWh</th></tr></thead><tbody>${d.rows.map((r,i)=>`<tr data-rt-row="${i}"><td><button data-rt-day="${i}">${esc(r.date)}</button></td><td>${format(r.heating_kWh,6)}</td><td>${format(r.cooling_kWh,6)}</td><td>${format(r.total_kWh,6)}</td></tr>`).join('')}</tbody></table></div><p class="muted">SQL 原始年字段：${[...new Set(d.rows.map(r=>r.time.Year))].join('、')}；按原模拟日历展示。完整数值及来源校验值随 CSV 保留。</p></details>`;
}

function rtSelectDay(i){
 const s=rtState,d=s?.daily,r=d?.rows[i];if(!r)return;
 const dialog=rtDialog(),chart=dialog.querySelector('.rt-load-chart');
 dialog.querySelector('#rt-day').value=r.date;
 for(const node of dialog.querySelectorAll('[data-day-value]'))node.textContent=format(r[node.dataset.dayValue+'_kWh'],3);
 const x=d.rows.length===1?500:8+984*i/(d.rows.length-1),cap=Number(chart.dataset.cap);
 const mark=(node,y1,y2)=>{
  node.setAttribute('x1',x);node.setAttribute('x2',x);
  node.setAttribute('y1',y1);node.setAttribute('y2',y2);
 };
 mark(chart.querySelector('.rt-day-guide'),6,140);
 for(const key of ['heating','cooling']){
  const y=cap?134-122*r[key+'_kWh']/cap:75;
  mark(chart.querySelector('.rt-dot.'+key),y-.01,y+.01);
 }
 dialog.querySelector('.rt-selected')?.classList.remove('rt-selected');
 dialog.querySelector(`[data-rt-row="${i}"]`)?.classList.add('rt-selected');
 s.dayIndex=i;
 if(s.roomsOpen)rtShowRooms();
}

function rtWireChart(){
 const s=rtState,dialog=rtDialog(),plot=dialog.querySelector('.rt-load-lines'),toggle=dialog.querySelector('#rt-follow');
 function paint(){
  toggle.checked=!!s.follow&&!s.pinned;
  toggle.nextElementSibling.textContent=s.pinned?'已固定':'跟随鼠标';
  plot.setAttribute('aria-label',s.pinned?'已固定当前日期，再点图表恢复跟随':s.follow?'逐日冷热需求，点击固定当前日期':'逐日冷热需求，点击选日或使用日期选择器');
  plot.dataset.tracking=s.pinned?'pinned':s.follow?'following':'manual';
 }
 function pick(e){
  const rect=plot.getBoundingClientRect(),n=s.daily.rows.length;
  const i=Math.max(0,Math.min(n-1,Math.round((((e.clientX-rect.left)/rect.width)*1000-8)*(n-1)/984)));
  if(i!==s.dayIndex)rtSelectDay(i);
 }
 toggle.onchange=()=>{s.follow=toggle.checked;s.pinned=false;paint();};
 plot.onpointermove=e=>{if(s.follow&&!s.pinned&&e.pointerType==='mouse')pick(e);};
 plot.onclick=e=>{pick(e);if(s.follow){s.pinned=!s.pinned;paint();}};
 paint();
}

async function rtShowRooms(){
 const s=rtState,d=s.daily,target=rtDialog().querySelector('#rt-room-readout'),day=d.rows[s.dayIndex];
 if(!target||!s.roomsOpen)return;
 const month=day.date.slice(0,2);
 if(s.roomMonth?.month!==month||s.roomMonth.data!==d){
  const range=d.rows.filter(r=>r.date.startsWith(month+'-'));
  const url=rtCaseUrl('daily-rooms',s.batch,s.index,{start:range[0].date,end:range.at(-1).date});
  const view=s.roomMonth={month,data:d};
  target.innerHTML='<p role="status">正在按模型连接核对房间与系统…</p>';
  try{
   const {summary}=await rtRoomReads.read(url,false,async known=>{
    const result=await api(url+(known?'&known='+encodeURIComponent(known):''));
    return {view_token:result.view_token,summary:result.unchanged?undefined:result};
   });
   if(summary.identity!==d.identity||summary.sql_sha256!==d.sql_sha256||summary.summary_sha256!==d.summary_sha256||summary.rows.length!==range.length)throw Error('房间明细与当前建筑结果不一致，请重新核对。');
   for(const [i,row] of summary.rows.entries()){
    if(row.date!==range[i].date||['heating_kWh','cooling_kWh','total_kWh'].some(k=>{
     const total=row.rooms.reduce((sum,r)=>sum+r[k],0),expected=range[i][k];
     return !Number.isFinite(total)||!Number.isFinite(expected)||Math.abs(total-expected)>Math.max(1e-7,1e-8*Math.abs(expected));
    }))throw Error('房间合计与建筑的逐日读数不符。');
   }
   view.rows=summary.rows;
  }catch(error){
   if(rtState===s&&s.daily===d&&s.roomMonth===view&&target.isConnected){
    s.roomMonth=null;target.innerHTML=`<p role="alert">${esc(error.message)}</p><button data-rt-room-retry>重新读取房间</button>`;
   }
   return;
  }
  if(rtState!==s||s.daily!==d||s.roomMonth!==view||!target.isConnected||!s.roomsOpen)return;
 }
 if(!s.roomMonth.rows)return;
 const row=s.roomMonth.rows.find(v=>v.date===d.rows[s.dayIndex].date);
 const sorted=[...row.rooms].sort((a,b)=>b.total_kWh-a.total_kWh||a.room.localeCompare(b.room));
 target.innerHTML=`<h4>${esc(row.date)} · ${sorted.length} 个房间</h4><div class="viewer-table rt-room-table" tabindex="0"><table class="table"><thead><tr><th>房间</th><th>供暖 / kWh</th><th>制冷 / kWh</th><th>合计 / kWh</th></tr></thead><tbody>${sorted.map(r=>`<tr><th scope="row">${esc(r.room)}</th><td>${format(r.heating_kWh,3)}</td><td>${format(r.cooling_kWh,3)}</td><td>${format(r.total_kWh,3)}</td></tr>`).join('')}</tbody></table></div>`;
}
async function rtLoad(){const seq=++rtSequence,target=rtDialog().querySelector('#rt-daily'),button=rtDialog().querySelector('[data-rt-load]');const system=rtDialog().querySelector('#rt-system').value;const params={system,scope:system?'system':'building',start:rtDialog().querySelector('#rt-start').value.trim(),end:rtDialog().querySelector('#rt-end').value.trim()};rtState.daily=null;button.disabled=true;target.innerHTML='<p role="status">正在读取所选范围…</p>';try{const d=await rtDetail('daily',params);if(seq!==rtSequence)return;if(d.summary_sha256!==rtState.inventory.summary_sha256||d.sql_sha256!==rtState.inventory.sql_sha256||
     d.identity!==rtState.inventory.identity||d.scope!==params.scope||d.start!==params.start||d.end!==params.end||(system&&system!==d.system))throw Error('结果资料已更新，请重新打开。');const same=rtState.daySource===d;
   if(!same){
    const match=d.rows.findIndex(r=>r.date===rtState.fromChart);
    rtState.pinned=match>=0;rtState.dayIndex=Math.max(0,match);rtState.roomMonth=null;
   }
   rtState.roomsOpen=false;rtState.daySource=d;rtState.daily=d;
   target.innerHTML=rtDaily(d);rtWireChart();rtSelectDay(rtState.dayIndex||0);}catch(e){if(seq===rtSequence)target.innerHTML=`<p class="warning" role="alert">${esc(e.message)}</p>`;}finally{if(seq===rtSequence)button.disabled=false;}}
function rtExport(){
 const d=rtState?.daily;
 if(!d)return;
 const src=d.daily_source,derived=src?.kind==='derived';
 const headings=['batch','case_index','identity','summary_sha256','sql_sha256','registered_status','acceptance_note',
  'system','frequency','aggregation','source_units','display_units','month_day','sql_year','time_index','interval_minutes',
  'heating_kWh','cooling_kWh','total_kWh','selected','city','scope','source_kind','source_frequency','source_minutes',
  'source_intervals_per_day','system_count','source_warning','model_sha256','source_dictionary_ids','selected_batch','selected_case_index'];
 const rows=d.rows.map((r,i)=>[d.batch,d.index,d.identity,d.summary_sha256,d.sql_sha256,d.registered_status,d.acceptance_note,
  d.system,d.frequency,d.aggregation,d.source_units,d.units,r.date,derived?'':r.time.Year,derived?'':r.time.TimeIndex,r.time.Interval,
  r.heating_kWh,r.cooling_kWh,r.total_kWh,Number(i===rtState.dayIndex),d.city,d.scope,src?.kind||'native',
  src?.source_frequency||d.frequency,src?.step_minutes??1440,src?.intervals_per_day??1,d.system_count,src?.warning||'',
  src?.model_sha256||rtState.inventory.model_sha256||'',src?.dictionary_ids?.join(' ')||'',rtState.selectedBatch,rtState.selectedIndex]);
 downloadResultCsv(`daily-loads-${d.index+1}-${d.start}-${d.end}.csv`,[headings,...rows]);
}

const rtPriorView=resultViewContent;
resultViewContent=function(v){
 const d=rtPriorView(v);
 if(d&&v.kind==='batch'){
   const row=S.executionResults.results.find(r=>r.index===S.batchSelected);
   if(!row?.evidence)return d;
   const batch=esc(row.evidence.batch_id),idx=row.evidence.index;
   const entries=batchCanExplore(S.executionResults,row)?rtResultEntries(row.evidence):
     batchMissingDatabase(row)?'<span class="muted">仅保留摘要，时序不可读</span>':'';
   d.groups.summary+=`<p>${entries}
     ${row.stack_response?.selections?.length?`<button data-stack-open data-batch="${batch}" data-index="${idx}">材料响应</button>`:''}
     ${spectralOpenButton([row.evidence],true)} ${row.spectral_variant?spectralOpenButton([row.evidence]):''}</p>`;
 }
 return d;
};
const rtPriorReport=raReport;
raReport=function(r){return rtPriorReport(r)+`<p>${rtResultEntries(rtReference(r))}</p>`;};

