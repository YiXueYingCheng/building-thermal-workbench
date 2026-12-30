/* A review checks evidence; acceptance is an explicit, separately bound action. */
let resultReviewWindow=null;
const reviewDrafts=new Map(), reviewReads=new Map(), reviewChecks=new Map();
function reviewWindowsView(w){
 if(!w)return '';
 const zones=new Map();
 for(const r of w.rows||[]){if(!zones.has(r.zone))zones.set(r.zone,[]);zones.get(r.zone).push(r);}
 const days=w.first==null?'':Array.from({length:3},(_,i)=>(w.first+6*i)+'–'+(w.first+6*i+5)+' 天');
 return `<section class="well"><h3>分段均值与波动幅度</h3><p>${esc(w.source)} · ${esc(w.note)}</p>${zones.size?`<p>每 6 天一段。振幅取该段最大值减最小值。周期性只作参考。</p>${[...zones].map(([zone,rows])=>`<details data-window-room="${esc(zone)}"><summary>${esc(zone)}${w.period_two_zones?.includes(zone)?' · 可见隔日重复':''} · 查看曲线与三段读数</summary>${rows.map(r=>`<p><strong>${esc(r.label)} / ${esc(r.unit)}</strong> · 均值最大差 ${format(r.drift,3)} · 振幅最大增量 ${format(r.growth,3)}</p><table class="table"><thead><tr><th>预热日</th>${days.map(d=>'<th>'+d+'</th>').join('')}</tr></thead><tbody>${[['均值',r.means],['振幅',r.spans]].map(([name,values])=>'<tr><th>'+name+'</th>'+values.map(v=>'<td>'+format(v,3)+'</td>').join('')+'</tr>').join('')}</tbody></table>${warmupSeriesView(w.first,r.values,esc(r.unit))}`).join('')}</details>`).join('')}`:''}</section>`;
}
function scopedBasis(v){
 const r=v.job?.report,w=r?.warmup_windows,l=v.decision?.limits||{};
 if(!w?.complete)return '日均温或日冷热量的完整依据不足。';
 if(r.other_warnings?.length)return '另有待解释的原始警告。';
 if([l.temperature,l.energy].some(x=>typeof x!=='number'||!Number.isFinite(x)||x<0))return '可填写本次用途容差，或直接注明采用依据。';
 const bad=w.rows.find(x=>Math.max(x.drift,x.growth)>l[x.unit==='°C'?'temperature':'energy']);
 return bad?bad.zone+' 的'+bad.label+'超出所填容差，请注明仍可采用的依据。':'各房间均值差和振幅增量均在所填容差内。';
}
function rememberReview(v){
 if(!v?.job?.report_sha256)return;
 const d=reviewDialog();
 reviewDrafts.set(v.key,{hash:v.job.report_sha256,decision:v.decision,scroll:d.querySelector('.focused-body')?.scrollTop,
 rooms:[...d.querySelectorAll('details[data-window-room][open]')].map(el=>el.dataset.windowRoom)});
 if(reviewDrafts.size>12)reviewDrafts.delete(reviewDrafts.keys().next().value);
}
function reviewAnnualTable(report){
 const rows=report?.annual_sensitivity;if(!rows?.length)return '';
 return `<section><h4>年度初始化敏感性 / kWh</h4><div class="table-wrap" tabindex="0"><table class="table batch-detail-table"><thead><tr><th>需求</th><th class="num">原计算</th><th class="num">隔离对照</th><th class="num">变化</th></tr></thead><tbody>${rows.map(r=>`<tr><th>${esc(r.label)}</th><td class="num">${format(r.original_kWh,3)}</td><td class="num">${format(r.comparison_kWh,3)}</td><td class="num">${format(r.delta_kWh,3)}</td></tr>`).join('')}</tbody></table></div>${report.sensitivity_note?`<p class="warning">${esc(report.sensitivity_note)}</p>`:''}</section>`;
}
function reviewDialog(){
 let d=document.getElementById('result-review-dialog');if(d)return d;
 d=document.createElement('dialog');d.id='result-review-dialog';d.setAttribute('aria-labelledby','result-review-title');document.body.append(d);
 d.addEventListener('cancel',e=>{e.preventDefault();closeReview();});
 d.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;e.stopPropagation();if(!b.disabled)void reviewButton(b).catch(x=>{if(resultReviewWindow){resultReviewWindow.error=x.message;resultReviewWindow.pending=false;renderReview();}});});
 d.addEventListener('change',e=>{if(e.target.id==='review-confirm'&&resultReviewWindow){resultReviewWindow.confirmed=e.target.checked;d.querySelector('[data-review-action="accept"]').disabled=!e.target.checked;}});
 d.addEventListener('input',e=>{const limit=e.target.dataset.reviewLimit;if(limit&&resultReviewWindow){
  const v=resultReviewWindow;v.decision??={};v.decision.limits??={};v.decision.limits[limit]=e.target.value===''?null:e.target.valueAsNumber;
  d.querySelector('[data-scope-hint]').textContent=scopedBasis(v);
 }});
 d.addEventListener('input',e=>{const key=e.target.dataset.reviewField;if(key&&resultReviewWindow){resultReviewWindow.decision??={};resultReviewWindow.decision[key]=e.target.type==='checkbox'?e.target.checked:e.target.value;}});
 return d;
}
function calendarSwitchDates(switches,initial){
 return switches.length?switches.map(s=>esc(s.date)+' 转'+esc(s.face)).join('，'):'全年保持'+esc(initial);
}
function calendarReviewIssues(report){
 const issues=report.issues||[];
 const check=report.meridian_check;
 let verified='';
 if(check){
  const solar=check.solar,fit=solar.fit;
  const scope=solar.status==='component_convention'?'辐射分量更接近按小时边界计算，小时内计时仍有不确定性。':'未发现稳定的太阳辐射时序偏移。';
  verified=`<section class="well"><strong>时区警告已核对 · 限当地日历</strong>
  <p>原气象、模型和引擎实际地点一致。站号 ${esc(check.station)}，经度 ${esc(check.longitude)}°，UTC${check.timezone>=0?'+':''}${esc(check.timezone)}。</p>
  <p>冻结气象与 EnergyPlus 公开文件逐字节相同。保留原时标及原警告。</p>
  <details data-window-room="meridian"><summary>太阳辐射与来源依据</summary><p>${esc(fit.samples)} 个有效日照样本，最佳拟合时差 ${esc(fit.best_geometry_offset_hours)} 小时，深夜明显辐射 ${esc(solar.night.hours)} 小时。${scope}</p><a href="${esc(check.source)}" target="_blank" rel="noopener noreferrer">EnergyPlus 原版气象文件</a></details></section>`;
 }
 if(!issues.length)return verified;
 const rows=report.calendar?.rows||[];
 const stable=rows.length&&rows.every(t=>!t.error&&t.changed_days?.length===0);
 const timeZone=issues.some(s=>s.includes('Standard Time Meridian and Time Zone differ by more than 1'));
 return verified+`<div class="well"><strong>${stable?'各项试算的切换日期均一致。仍有警告需要核对。':'本次日历尚待核对。'}</strong>
 ${timeZone?'<p>引擎提示站点经度与所填时区的中央经线相距较远，太阳位置可能受影响。请核对原气象文件的经度、时区和太阳辐射记录的计时方式。首周、首月的负荷试算沿用同一份气象。</p>':''}
 ${issues.map(s=>`<p class="warning">${esc(s)}</p>`).join('')}${report.meridian_pending?`<p>${esc(report.meridian_pending)}</p>`:''}</div>`;
}
function calendarWeatherLoads(report){
 const w=report.weather_load_check;if(!w)return '';
 const days=w.warning_days, original=w.daily_totals, stress=w.stress_totals;
 const number=(n,digits=2)=>n.toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits});
 const share=t=>number(t.cooling_share*100,3)+'%';
 const totals=k=>days.reduce((sum,d)=>sum+d[k],0);
 return `<section class="well"><strong>逐日冷热量与当地日历</strong>
 <p>原输出共 365 天，全年供暖 ${number(original.heating_kWh)} kWh，制冷 ${number(original.cooling_kWh)} kWh，制冷占比 ${share(original)}。</p>
 ${days.length?`<p>${days.length} 个湿球警告日合计供暖 ${number(totals('heating_kWh'))} kWh、制冷 ${number(totals('cooling_kWh'))} kWh。在这些天将供暖归零，并每天额外加入全年最高单日制冷量后，全年制冷占比为 ${share(stress)}。日历规则的次要需求阈值为 ${number(report.calendar.rule.minor_annual_share*100,0)}%。</p>
 <details data-window-room="weather-days"><summary>查看 ${days.length} 个警告日的原始冷热量与湿球核对</summary><p>气象函数回放定位到 ${w.events.length} 个时刻，其中 ${w.nonconverged} 个时刻迭代未收敛。引擎湿球温度与独立求根的最大差为 ${number(w.max_temperature_delta,3)} °C。</p>
 ${w.direct_paths_off?`<p>冻结模型的 ${w.systems} 套理想负荷系统均未启用新风、加湿或除湿，运行时段关闭了气象雨淋标志。</p>`:''}
 <div class="table-wrap"><table class="table"><thead><tr><th>日期</th><th>供暖 / kWh</th><th>制冷 / kWh</th><th>警告时刻数</th></tr></thead><tbody>${days.map(d=>`<tr><th>${esc(d.date)}</th><td>${number(d.heating_kWh,3)}</td><td>${number(d.cooling_kWh,3)}</td><td>${w.events.filter(e=>e.date===d.date).length}</td></tr>`).join('')}</tbody></table></div></details>`:''}
 <p>这些读数来自原计算。日历试算能检验朝向是否改变，逐日冷热量本身的误差仍未实测。</p></section>`;
}
function renderCalendarReview(v,d){
 const j=v.job,r=j.report,c=r?.calendar,accepted=j.acceptance,running=['queued','running'].includes(j.state);
 const canConfirm=!v.pending&&j.state==='ready'&&r?.recommendation==='calendar_decision'&&!accepted;
 const table=c?`<div class="table-wrap"><table class="table"><thead><tr><th>试算条件</th><th>切换日期</th><th>全年与原日历不同的天数</th></tr></thead><tbody>${c.rows.map(t=>`<tr><th>${esc(t.label)}</th>${t.error?`<td colspan="2">${esc(t.error)}</td>`:`<td>${calendarSwitchDates(t.switches,t.initial_face)}</td><td>${t.changed_days.length?`<details data-window-room="${esc(t.label)}"><summary>${t.changed_days.length} 天</summary>${esc(t.changed_days.join('、'))}</details>`:'0 天'}</td>`}</tr>`).join('')}</tbody></table></div>`:'';
 d.innerHTML=`<header class="viewer-head"><div><p class="muted">${esc(r?.city||v.name)} · 第 ${v.index+1} 个算例</p><h2 id="result-review-title">当地光学切换日历复核</h2></div><button data-review-action="close"${v.accepting?' disabled':''}>返回结果明细</button></header>
 <div class="focused-body">${v.error||j.error?`<p role="alert" class="warning">${esc(v.error||j.error)}</p>`:''}
 ${accepted?`<p class="well"><strong>已登记：仅用于当地日历</strong><br>${esc(accepted.reason)}</p>`:''}
 ${running||v.pending?'<p role="status">正在核对原输出并试算。关闭后可以回来继续查看。</p>':c?`<h3>${esc(r.title)}</h3>${calendarReviewIssues(r)}${calendarWeatherLoads(r)}<p><strong>原切换日期</strong>　${calendarSwitchDates(c.original,c.original_initial_face)}</p>${table}
 ${c.warning_dates.length?`<p>原日志与气象函数回放核对的警告日期　${esc(c.warning_dates.join('、'))}</p>`:''}
 <details data-window-room="method"><summary>试算依据与原警告</summary><p>使用原计算的 365 天逐日冷热量。每个试算单独改变表中列出的量，比较全年每日朝向。</p>${r.limits.map(s=>'<p>'+esc(s)+'</p>').join('')}${r.warnings.map(s=>'<p>'+esc(s)+'</p>').join('')}</details>
 ${r.warmup_windows?.rows?.length?`<details data-window-room="warmup"><summary>查看原预热波动</summary>${reviewWindowsView(r.warmup_windows)}</details>`:''}`:r?`<p class="warning">${esc(r.explanation||r.title)}</p>`:'<p>读取原逐日冷热量与警告记录，试算全年每天的材料朝向。</p>'}
 ${canConfirm?`<label class="field">采用说明（选填）<textarea rows="2" maxlength="3000" data-review-field="reason" placeholder="留空时登记本次试算结论">${esc(v.decision?.reason||'')}</textarea></label><label><input type="checkbox" id="review-confirm"${v.confirmed?' checked':''}>我确认仅用于本地点、这份气象和原构造的光学切换日历。${r.weather_load_check?'原算例的气象警告和全年负荷复核状态保留。':'原算例保留预热未通过记录。'}</label>`:''}</div>
 <footer class="viewer-foot"><div class="actions">${!accepted&&!running?`<button data-review-action="check" class="${c?'':'primary'}"${v.pending?' disabled':''}>${j.id?'重新试算':'试算切换日期'}</button>`:''}
 ${accepted||r?.weather_load_check?'<button data-review-action="annual">查看全年负荷复核</button>':''}
 ${canConfirm?`<button class="primary" data-review-action="accept"${v.confirmed&&!v.accepting?'':' disabled'}>仅用于当地日历，附说明采用</button>`:''}
 ${r&&j.id?`<a download href="/api/result-reviews/${esc(j.id)}/download">下载试算记录</a>`:''}</div></footer>`;
 if(!d.open)d.showModal();
}
function renderReview(){
 const v=resultReviewWindow;if(!v)return;const d=reviewDialog(),j=v.job,r=j?.report,accepted=!!j?.acceptance,running=['queued','running'].includes(j?.state),canAccept=['accept_with_notes','user_decision'].includes(r?.recommendation)&&j?.state==='ready'&&!accepted;
 if(j?.workflow==='local_calendar_sensitivity'){renderCalendarReview(v,d);return;}
 const manual=r?.recommendation==='user_decision',scoped=r?.contract==='annual_warmup_scope_v1';
 const stage=accepted?3:j?.workflow==='warmup_annual'&&!j.id?0:r?2:running?1:0,labels=['查看情况','检查依据','决定处理','已登记'];
 d.innerHTML=`<header class="viewer-head"><div><p class="muted">${esc(v.name)} · 第 ${v.index+1} 个算例</p><h2 id="result-review-title" tabindex="-1">结果复核处理</h2></div><button data-review-action="close"${v.accepting?' disabled':''}>返回结果明细</button></header>
 <div class="focused-body"><ol class="review-steps" aria-label="复核进度">${labels.map((s,i)=>`<li${i===stage?' aria-current="step"':''}>${i+1} ${s}</li>`).join('')}</ol>
 <p>计算已经结束。这里检查文件与输出完整性，并记录你对警告及用途的判断；不重新运行建筑模拟。</p>
 ${v.error?`<p class="warning" role="alert">${esc(v.error)}</p>`:''}
 <div role="status" aria-live="polite">${v.registering?'<div class="well"><strong>正在核对原输出和预热记录…</strong><p>可以暂离，重开同一算例会接续本次检查。</p></div>':v.pending?'<p>正在读取…</p>':running?`<div class="well"><strong>${esc(j.message)}</strong><p>可以返回结果列表；检查继续进行，稍后从同一入口查看。结果尚未被接受。</p></div>`:accepted?'<div class="well"><strong>已登记为附说明接受</strong><p>原始数值、日志和警告保留；用户审阅与专项复核采用不同标记，可在结果明细查看。</p></div>':j?.state==='error'||j?.state==='interrupted'?`<p class="warning">${esc(j.error||'检查中断，请重新检查。')}</p>`:!r?'<div class="well"><strong>尚未检查复核依据</strong><p>点击下方按钮核对本次输入和完整输出。检查通过后，可自行审阅警告并填写采用说明。</p></div>':''}</div>
 ${j?.calendar_available?'<p><button data-review-action="calendar">试算当地光学切换日期</button></p>':''}
 ${reviewWindowsView(r?.warmup_windows||j?.warmup_windows)}
 ${j?.failure_info?.warmup_trend?'<details><summary>查看引擎逐项收敛检查</summary>'+warmupTrendView(j.failure_info.warmup_trend)+'</details>':''}
 ${r?`<section class="review-conclusion"><h3>${esc(r.title)}</h3><p>${esc(r.explanation)}</p>${reviewAnnualTable(r)}${r.scope?`<h4>适用范围</h4><p>${esc(r.scope)}</p>`:''}<p>${esc(accepted?'结论已登记，可返回结果明细查看或继续进行同条件对照。':r.next_step||'')}</p>${r.checks?.length?`<details><summary>查看 ${r.checks.length} 项检查依据</summary><ul class="review-checks">${r.checks.map(c=>`<li><strong>${esc(c.label)}</strong>${c.detail?`<p class="muted">${esc(c.detail)}</p>`:''}</li>`).join('')}</ul></details>`:''}<details><summary>保留说明</summary><ul>${(r.limits||[]).map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details></section>`:''}
 ${accepted&&j.user_decision?reviewUserDecisionMarkup({user_decision:j.user_decision}):''}
 ${r?.pending_warnings?.length?`<section><h3>${accepted?'采用时审阅的警告':'本次待审阅警告'} · ${r.pending_warnings.length} 条</h3><ul>${r.pending_warnings.map(w=>`<li>${esc(w)}</li>`).join('')}</ul><details><summary>查看原日志中的警告与上下文</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:22rem;overflow:auto">${esc(r.warning_excerpt||'')}</pre>${r.excerpt_truncated?'<p>摘录较长已截断，完整内容见下载资料中的 eplusout.err。</p>':''}</details><p class="muted">首次提示和末尾汇总可能来自同一事件；上方条目数不等于发生次数。</p></section>`:''}
 ${canAccept&&manual?`<section class="well"><h3>${scoped?'按当前研究用途附说明接受':'附说明采用'}</h3>${scoped?`${r.warmup_windows.complete?`<details><summary>按本次用途容差核对</summary><p>容差分别用于三段均值的最大差和后段振幅相对前段的最大增量。</p>${[['temperature','室温 / °C'],['energy','每间房日供暖量、日制冷量 / kWh']].map(([k,l])=>`<label class="field">${l}<input type="number" min="0" step="any" data-review-limit="${k}" value="${esc(v.decision?.limits?.[k]??'')}"></label>`).join('')}</details>`:''}<p data-scope-hint>${esc(scopedBasis(v))}</p>`:'<p>请写清自己的判断，说明会随结果保留。</p>'}<label class="field">审阅人（姓名或代号）<input data-review-field="reviewer" maxlength="80" value="${esc(v.decision?.reviewer||'')}"></label><label class="field">采用理由<textarea data-review-field="reason" maxlength="3000" rows="3" placeholder="警告可能影响什么，你据什么判断本次结果可用">${esc(v.decision?.reason||'')}</textarea></label>${scoped?'':`<label class="field">用途范围<textarea data-review-field="scope" maxlength="2000" rows="2" placeholder="例如：本项目一月显热负荷的探索性对比；局限与排除用途">${esc(v.decision?.scope||'')}</textarea></label>
 ${r.native_audit?`<label class="review-confirm"><input type="checkbox" data-review-field="reuse_same_input"${v.decision?.reuse_same_input===true?' checked':''}>以后输入和输出要求相同时，允许在上述用途内直接复用。</label><p class="muted">不勾选时，仍可查看采用的结果。原始警告与用途说明始终保留。</p>`:''}`}</section>`:''}
 ${canAccept?'<label class="review-confirm"><input type="checkbox" id="review-confirm"'+(v.confirmed?' checked':'')+(v.accepting||v.registering||v.pending?' disabled':'')+'>我已查看原警告与适用范围，并对本次采用判断负责；原警告继续保留。</label>':''}
 </div><footer class="viewer-foot"><div class="actions">${!running&&!accepted?`<button class="${canAccept?'':'primary'}" data-review-action="check"${v.pending||v.accepting?' disabled':''}>${j?.workflow==='warmup_annual'&&!j.id?(j.assessment_available?'核对并建立复核记录':'核对原输出与预热波动'):r||j?'重新检查依据':'检查复核依据'}</button>`:''}${canAccept?`<button class="primary" data-review-action="accept"${!v.confirmed||v.accepting?' disabled':''}>${v.accepting?'正在登记…':j?.workflow==='warmup_annual'?'按当前研究用途附说明接受':manual?'登记为附说明采用':'确认采用复核结论'}</button>`:''}${r&&j.id?`<a class="button" download="复核资料.zip" href="/api/result-reviews/${esc(j.id)}/download">下载复核资料</a>`:''}<button data-review-action="close"${v.accepting?' disabled':''}>${accepted?'返回结果':running?'稍后回来查看':j?.workflow==='warmup_annual'&&!j.id?'保留未通过，返回':'保持待复核，返回'}</button></div></footer>`;
 if(!d.open)d.showModal();
}
function closeReview(){const v=resultReviewWindow;if(!v||v.accepting)return;rememberReview(v);clearTimeout(v.timer);resultReviewWindow=null;reviewDialog().close();reviewDialog().replaceChildren();if(S.resultViewer)renderResultViewer();}
async function pollReview(v){
 if(resultReviewWindow!==v||!v.job||!['queued','running'].includes(v.job.state))return;
 try{const job=await api('/api/result-reviews/'+v.job.id);if(resultReviewWindow!==v)return;v.job=job;renderReview();if(['queued','running'].includes(job.state))v.timer=setTimeout(()=>pollReview(v),1200);}
 catch(e){if(resultReviewWindow===v){v.error=e.message;renderReview();}}
}
async function openReview(batch,index,name,purpose){
 const key=batch+'/'+index+(purpose?'/'+purpose:''),v={batch,index,key,name,purpose,job:null,pending:true,confirmed:false};resultReviewWindow=v;renderReview();
 try{let request=reviewChecks.get(key)||reviewReads.get(key);if(!request){request=api('/api/result-review?batch='+encodeURIComponent(batch)+'&index='+index+(purpose?'&purpose='+encodeURIComponent(purpose):'')).finally(()=>reviewReads.delete(key));reviewReads.set(key,request);}const job=await request;if(resultReviewWindow!==v)return;v.job=job;v.pending=false;const saved=reviewDrafts.get(key);if(saved&&saved.hash===job?.report_sha256)v.decision=saved.decision;renderReview();if(saved&&saved.hash===job?.report_sha256){for(const el of reviewDialog().querySelectorAll('[data-window-room]'))el.open=saved.rooms.includes(el.dataset.windowRoom);reviewDialog().querySelector('.focused-body').scrollTop=saved.scroll||0;}void pollReview(v);}
 catch(e){if(resultReviewWindow===v){v.pending=false;v.error=e.message;renderReview();}}
}
async function reviewButton(b){
 const v=resultReviewWindow;if(!v)return;const op=b.dataset.reviewAction;
 if(op==='close'){closeReview();return;}if(v.pending||v.accepting)return;
 if(op==='calendar'){rememberReview(v);return openReview(v.batch,v.index,v.name,'local_calendar_sensitivity');}
 if(op==='annual'){rememberReview(v);return openReview(v.batch,v.index,v.name,'warmup_annual');}
 if(op==='check'){
  v.pending=true;v.registering=v.job?.workflow==='warmup_annual'&&!v.job.id;v.error='';v.confirmed=false;renderReview();
  try{let request=reviewChecks.get(v.key);if(!request){request=api('/api/result-reviews',{batch:v.batch,index:v.index,force:!!v.job?.id,purpose:v.purpose||(v.job?.workflow==='local_calendar_sensitivity'?v.job.workflow:undefined)}).finally(()=>reviewChecks.delete(v.key));reviewChecks.set(v.key,request);}const job=await request;if(resultReviewWindow!==v)return;v.job=job;
   if(v.registering&&job?.id){await loadExecution();if(S.executionResults?.id===v.batch)await loadBatchResults(v.batch);render();}
  }finally{v.pending=false;v.registering=false;if(resultReviewWindow===v)renderReview();}
  void pollReview(v);
 }
 if(op==='accept'){
  if(!v.confirmed||!v.job?.report_sha256)throw Error('请先查看并确认本次结论。');
  if(v.job.scoped_manual){
   if(!v.decision?.reviewer?.trim())throw Error('请填写审阅人。');
   if(!v.decision?.reason?.trim()&&scopedBasis(v)!=='各房间均值差和振幅增量均在所填容差内。')throw Error('请注明支持本次全年用途的依据。');
  }else if(v.job.report?.recommendation==='user_decision'&&!['reviewer','reason','scope'].every(k=>v.decision?.[k]?.trim()))throw Error('请填写审阅人、采用理由和用途范围。');
  v.accepting=true;renderReview();
  try{const decision={...(v.decision||{}),acknowledged:v.confirmed};if(v.job.workflow==='local_calendar_sensitivity')decision.scope=v.job.workflow;
   await api('/api/result-reviews/accept',{id:v.job.id,report_sha256:v.job.report_sha256,confirmed:true,decision});v.job=await api('/api/result-reviews/'+v.job.id);await loadExecution();if(S.executionResults?.id===v.batch)await loadBatchResults(v.batch);v.error='';render();}
  finally{v.accepting=false;if(resultReviewWindow===v)renderReview();}
 }
}
// Capture inside the existing result dialog, which stops normal bubbling.
document.addEventListener('click',e=>{const b=e.target.closest('[data-open-result-review]');if(!b)return;e.preventDefault();e.stopPropagation();void openReview(b.dataset.openResultReview,Number(b.dataset.reviewIndex),b.dataset.reviewName||'本批结果',b.dataset.reviewPurpose);},true);

function reviewUserDecisionMarkup(review){const d=review?.user_decision;if(!d)return '';return `<section class="well"><strong>${d.acceptance_mode==='bulk_force'?'用户强制采用':d.acceptance_mode==='scoped_warmup'?'按当前研究用途附说明接受':'附说明采用'}</strong><p>审阅人：${esc(d.reviewer)}</p><p>采用理由：${esc(d.reason)}</p>${d.warmup_basis?.route==='within_limits'?`<p>本次容差 · 室温 ${esc(d.warmup_basis.limits.temperature)} °C · 每间日冷热量 ${esc(d.warmup_basis.limits.energy)} kWh</p>`:''}<p>用途范围：${esc(d.scope)}</p><p class="muted">平台核对输出完整性，未自动证明警告无害。</p></section>`;}
