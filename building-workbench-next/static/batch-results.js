'use strict';
function resetBatchResults(){S.batchFilter={query:'',climate:'',status:'',mode:''};S.batchTable='sites';S.batchSelected=null;S.batchExport=null;}
resetBatchResults();
async function loadBatchResults(id,reset=false){
 const d=await api('/api/execution/'+id+'/summary');
 if(reset)resetBatchResults();
 if(d.dataset_sha256!==S.executionResults?.dataset_sha256)S.batchExport=null;
 S.executionResults=d;
 if(!d.results.some(r=>r.index===S.batchSelected))S.batchSelected=null;
}
function batchBadge(r){
 const badge=`<span class="tag ${r.acceptance==='reviewed'?'status-reviewed':r.accepted?'status-ok':'warning'}">${esc(r.status_label)}</span>`;
 if(!r.calendar_adoption)return badge;
 const calendar=`<span class="tag status-reviewed" title="${esc(r.calendar_adoption.scope)}">${esc(r.calendar_adoption.label)}</span>`;
 return calendar+(r.accepted?' '+badge:'<small>全年负荷待复核</small>');
}
// Group repeated text for display only. Preserve raw records and acceptance rules.
function warningGroups(warnings){
 const groups=new Map();for(const text of warnings||[])groups.set(text,(groups.get(text)||0)+1);
 return Array.from(groups,([text,records])=>({text,records}));
}
function warningRecordsView(warnings){
 const groups=warningGroups(warnings);
 return groups.map(g=>`<p class="warning warning-record">${esc(g.text)}${g.records>1?`<br><small>同文日志 ${g.records} 条 · 已合并展示</small>`:''}</p>`).join('')+(groups.some(g=>g.records>1)?'<p class="muted">日志条数不等于发生次数；首次提示和末尾汇总可能重复记录同一事件。原始日志与导出记录保留。</p>':'');
}
function pendingWarningView(warnings){
 return `<div class="review-note"><strong>自动校验已完成，${warningGroups(warnings).length} 类警告待复核</strong><p>请打开“复核处理”检查依据，再明确采用结论。此结果尚未纳入气候汇总。</p>${warningRecordsView(warnings)}</div>`;
}
// These are display labels only. Never infer acceptance or a missing meter
// from a warning string. Both record lists come from the verified result.
function nativeWarningGroups(rows){
 const categories=[
  [/SetUpDesignDay:\s*Entered DesignDay Barometric Pressure/i,'设计日气压'],
  [/GetHTSurfaceData:.*Ground.*no "Ground Temperatures"/i,'未指定地温'],
  [/LifeCycleCost:UsePriceEscalation.*has no energy cost/i,'能源费用缺项'],
  [/Output:Meter:MeterFileOnly requested.*already on "Output:Meter"/i,'表计重复请求'],
  [/Processing Monthly Tabular Reports: Variable names not valid/i,'月报变量无效'],
  [/CheckUsedConstructions:.*unused constructions/i,'未用构造'],
  [/Output:Meter.*invalid key[ _]name\s*=\s*["']?NaturalGas:Facility\b/i,'未生成天然气表'],
  [/^原模型有 \d+ 项输出要求未在结果中核实/,'工作台输出核对提示']
 ];
 const groups=new Map();
 for(const row of rows){
  const label=categories.find(([pattern])=>pattern.test(row))?.[1]||'其他提示';
  if(!groups.has(label))groups.set(label,[]);
  groups.get(label).push(row);
 }
 return [...groups].sort((a,b)=>b[1].length-a[1].length);
}
function nativeWarningDifference(rows,reference){
 // Compare one for one. A workbench note may be absent from the engine log.
 const left=new Map(warningGroups(reference).map(x=>[x.text,x.records]));
 return rows.filter(text=>{
  if(!left.get(text))return true;
  left.set(text,left.get(text)-1);return false;
 });
}
function nativeWarningCounts(rows){
 return nativeWarningGroups(rows).map(([label,group])=>label+' '+group.length+' 条').join('、');
}
function nativeRoomReadings(r,annual,evidence){
 const m=r.native_measurements;
 if(!m)return '';
 const stats=[['operative_c','操作温度','°C'],['air_c','热区平均空气温度','°C'],
  ['heat_w','供暖显热功率','W'],['cool_w','制冷显热功率','W']].filter(([key])=>Number.isFinite(m[key]));
 const months=Array.isArray(m.operative_monthly)?m.operative_monthly.filter(x=>Number.isInteger(x?.month)&&x.month>=1&&x.month<=12&&Number.isFinite(x.value)):[];
 if(!stats.length&&!months.length)return '';
 const period=annual?'全年':'时段';
 const value=x=>x!==0&&Math.abs(x)<.005?x.toPrecision(2):x.toFixed(2);
 const id=key=>Number.isSafeInteger(m.ids?.[key])?' · 字典号 '+m.ids[key]:'';
 const heading=`${m.zone?esc(m.zone)+' · ':''}${stats.length?period+'平均值':'逐月记录'}`;
 const power=stats.some(([,_,unit])=>unit==='W');
 if(evidence)return `<details><summary>房间读数与原库字典号 · ${heading}</summary>
  <dl class="bn-source">${stats.map(([key,label,unit])=>`<div><dt>${label}</dt><dd>${m[key]} ${unit}${id(key)}</dd></div>`).join('')}
   ${months.length?`<div><dt>逐月操作温度</dt><dd>°C${id('operative_monthly')}</dd></div>`:''}</dl>
  ${months.length?`<ol>${months.map(x=>`<li>${x.month} 月 · ${x.value} °C</li>`).join('')}</ol>`:''}</details>`;
 return `<section class="bn-readings" aria-label="房间原始读数"><strong>${heading}</strong>
  ${stats.length?`<dl class="bn-measures">${stats.map(([key,label,unit])=>`<div><dt>${label}</dt><dd title="${m[key]} ${unit}${id(key)}">${value(m[key])} <small>${unit}</small></dd></div>`).join('')}</dl>`:''}
  ${power?`<p>功率为${period}平均值，单位 W。峰值和设备用电量需另查。</p>`:''}
  ${months.length?`<p class="bn-caption">逐月操作温度 · °C · ${months.length} 个月</p>
   <dl class="bn-months">${months.map(x=>`<div><dt>${x.month} 月</dt><dd title="${x.value} °C${id('operative_monthly')}">${value(x.value)}</dd></div>`).join('')}</dl>`:''}
 </section>`;
}
function nativeOutputEvidence(r,raw,initial,reviewRows,groups,verified,annual,accepted){
 const n=r.native_outputs,s=n.scope,ref=r.evidence||{},checks=r.checks||{};
 const detail=(label,value)=>value==null||value===''?'':`<div><dt>${label}</dt><dd>${esc(String(value))}</dd></div>`;
 const end=Array.isArray(n.day_end_meter_ids)?n.day_end_meter_ids:[];
 const flags=checks.sqlite_completion_flags;
 const fields=Array.isArray(n.absent)?n.absent.filter(Array.isArray):[];
 const original=rows=>rows.map(text=>`<li>${esc(String(text))}</li>`).join('');
 const others=initial.length?nativeWarningDifference(raw,initial):[];
 const notes=nativeWarningDifference(initial,raw);
 const resolved=verified?nativeWarningDifference(initial,reviewRows):[];
 const gas=verified?.gas||n.gas;
 const summary=verified?.summary_sha256||r.native_measurements?.summary_sha256;
 const hashes=[detail('模型 SHA-256',ref.model_sha256),detail('气象 SHA-256',r.weather_sha256),
  detail(accepted?'采用后摘要 SHA-256':'结果 SHA-256',ref.result_sha256),
  detail('首次结果 SHA-256',accepted?.original_result_sha256),detail('采用依据 SHA-256',accepted?.evidence_sha256),
  detail('原库 SHA-256',verified?.sql_sha256||r.native_measurements?.sql_sha256),
  detail('表计明细 SHA-256',verified?.mtd_sha256),summary!==ref.result_sha256&&summary!==accepted?.original_result_sha256?detail('复核用结果 SHA-256',summary):'',
  detail('补充说明 SHA-256',r.native_details_sha256)].join('');
 return `<dl class="bn-source">
  ${detail('来源批次',ref.batch_id)}${Number.isSafeInteger(ref.index)?detail('算例',ref.index+1):''}
  ${detail('气象时段编号',s.environment)}${detail('时段名称',s.name)}
  ${end.length?detail('按日末归属的日表编号',end.join('、')):''}
  ${flags?detail('原库完成标志',[flags.Completed,flags.CompletedSuccessfully].join(' / ')):''}
 </dl>
 ${checks.process_exit_zero&&checks.err_end_success&&checks.full_period&&checks.monthly_reconciliation?
  '<p>已核对进程退出、结束日志、正式时段覆盖和逐月合计。原库完成标志保持原值。</p>':''}
 ${nativeRoomReadings(r,annual,true)}
 ${hashes?`<details><summary>核对文件与结果指纹</summary><dl class="bn-source">${hashes}</dl></details>`:''}
 ${accepted&&verified?`<p><strong>首次待核 ${initial.length} 条，采用前复核 ${reviewRows.length} 条。</strong>采用范围以登记的用途为准，原始警告和首次待核清单均保留。</p>`:
  verified?`<p><strong>首次待核 ${initial.length} 条，按原文件只读复核后仍需核对 ${reviewRows.length} 条。</strong>本次复核保留原记录，未更改签收状态。</p>`:''}
 ${gas?.gas_reason?`<p>${esc(gas.gas_reason)}</p>`:''}
 ${resolved.length?`<p>只读核对后移出待核范围的有${nativeWarningCounts(resolved)}。</p>`:''}
 ${others.length?`<p>未列入${accepted?'首次待核清单':'待复核'}的原始警告共 ${others.length} 条，${nativeWarningCounts(others)}。原文保留在下方。</p>`:''}
 ${notes.length?`<p>首次待核清单还包含${nativeWarningCounts(notes)}。</p>`:''}
 ${fields.length?`<details><summary>${verified||accepted?'首次记录中':''}未核实的输出请求 · ${fields.length} 项</summary><ul>${fields.map(v=>`<li>${esc(v.slice(1).filter(Boolean).join(' · '))}</li>`).join('')}</ul></details>`:''}
 ${reviewRows.length?`<p>以下按${accepted?'采用前的复核':'待复核'}记录归类。同一事件可能出现多条日志，条数不代表发生次数。</p>
  ${groups.map(([label,rows])=>`<details><summary>${label} · ${rows.length} 条</summary>${warningRecordsView(rows)}</details>`).join('')}`:''}
 ${(verified||accepted)&&initial.length?`<details><summary>首次待核清单 · ${initial.length} 条，保留当时的工作台提示</summary><ol>${original(initial)}</ol></details>`:''}
 ${raw.length?`<details><summary>全部原始警告 · ${raw.length} 条，按日志顺序</summary><ol>${original(raw)}</ol></details>`:''}`;
}
function nativeOutputView(r,view='batch'){
 const n=r?.native_outputs;
 if(!n?.scope)return '';
 const amount=v=>Number.isSafeInteger(v)&&v>=0;
 const raw=Array.isArray(r.warnings)?r.warnings:[],pending=Array.isArray(r.pending_warnings)?r.pending_warnings:[];
 // Acceptance is established by the server. Never infer it from an empty
 // warning list or from the read-only meter check.
 const accepted=r.accepted&&['passed','reused'].includes(r.status)&&!pending.length&&
  r.review_info?.decision==='accepted_with_notes'?r.review_info:null;
 const scopeText=accepted?.user_decision?.scope||accepted?.display_scope||accepted?.scope;
 const initial=accepted?(Array.isArray(accepted.warnings)?accepted.warnings:
  Array.isArray(r.reviewed_warnings)?r.reviewed_warnings:[]):pending;
 const verified=r.native_verification?.schema===1&&Array.isArray(r.native_verification.pending_warnings)?r.native_verification:null;
 const reviewRows=verified?.pending_warnings||initial,available=verified||n;
 const groups=nativeWarningGroups(reviewRows.length||verified?reviewRows:raw);
 const counts=groups.map(([label,rows])=>label+' '+rows.length+' 条').join(' · ');
 const ground=Number.isFinite(n.ground_default_c)?`未指定地温，引擎全年采用默认值 ${n.ground_default_c} °C。请核对是否符合当地条件。`:
  nativeWarningGroups(raw).some(([label])=>label==='未指定地温')?'接地表面未指定地温，请核对地温假设。':'';
 const dates=r.period||[],annual=dates.join('-')==='1-1-12-31';
 const period=dates.length===4&&dates.every(amount)?`${dates[0]} 月 ${dates[1]} 日至 ${dates[2]} 月 ${dates[3]} 日`:'';
 const scope=[period,amount(r.days)?r.days+' 天':'',amount(n.scope.design_days)?'已排除 '+n.scope.design_days+' 个设计日':''].filter(Boolean);
 const stored=amount(n.requested)&&amount(n.series);
 const notes=[amount(n.readings)?n.readings.toLocaleString('zh-CN')+' 个读数':'',
  available.not_applicable>0&&amount(available.not_applicable)?available.not_applicable+' 项'+(available.gas?.gas_absent===true?'天然气表':'')+'不适用，未填零':'',
  available.unverified===0?'未核实输出 0 项':amount(available.unverified)?(accepted&&!verified?'首次记录中有 ':'')+available.unverified+' 项未核实':'',
  available.reason].filter(Boolean);
 const evidence=view==='evidence',detail=view==='detail';
 const title=[Array.isArray(r.warnings)?'原始警告 '+raw.length+' 条':'',
  accepted?(reviewRows.length?'采用前复核 '+reviewRows.length+' 条':''):
   verified?'只读复核后仍待核 '+reviewRows.length+' 条':pending.length?'待复核 '+pending.length+' 条':'',
  r.status==='review'?(verified?'尚未签收':r.mode==='controlled'?'暂未纳入气候汇总':''):''].filter(Boolean);
 return `<section class="bn-output${evidence?' review-note':''}" aria-label="原生模型输出核对">
  ${accepted?`<div class="bn-accepted"><strong>附说明采用</strong>
    ${scopeText?`<span>适用范围 · ${esc(scopeText)}</span>`:''}</div>`:''}
  <div class="bn-scope">
   <div><strong>${annual?'全年':''}正式气象时段</strong><p>${esc(scope.join(' · '))}</p></div>
   <div><strong>${stored?`原请求 ${n.requested} 项 · 实存 ${n.series} 条序列`:'原生输出待核对'}</strong><p>${esc(notes.join(' · '))}</p></div>
  </div>
  ${evidence?'':nativeRoomReadings(r,annual,false)}
  ${title.length||ground?`<div class="bn-warnings${verified||accepted?' bn-rechecked':pending.length?' bn-pending':''}">
   <strong>${title.join(' · ')}</strong>${counts?`<p>${counts}</p>`:''}
   ${accepted?`<p>${initial.length?'首次待核清单保留 '+initial.length+' 条。':''}原警告随采用说明保留。</p>`:
    verified?`<p>首次待核清单保留 ${initial.length} 条。这里只重新核对已有记录，未更改批次状态。</p>`:''}
   ${ground?`<p class="bn-ground">${esc(ground)}</p>`:''}
  </div>`:''}
  ${detail?'<button type="button" data-result-tab="evidence">查看来源与警告原文</button>':
    `<details class="bn-evidence"${evidence?' open':''}><summary>核对来源与警告原文</summary>${nativeOutputEvidence(r,raw,initial,reviewRows,groups,verified,annual,accepted)}</details>`}
  ${view==='batch'?`<div class="bn-actions"><button type="button" data-batch-case="${r.index}">查看算例明细</button>
   ${pending.length&&r.evidence?.batch_id?`<button type="button" data-open-result-review="${esc(r.evidence.batch_id)}" data-review-index="${r.evidence.index}" data-review-name="${esc(r.city)}">复核处理</button>`:''}</div>`:''}
 </section>`;
}
function warmupSeriesView(first,values,unit){
 const low=Math.min(...values),high=Math.max(...values),last=first+values.length-1;
 const point=(v,i)=>[12+576*i/Math.max(1,values.length-1),high===low?52:94-84*(v-low)/(high-low)];
 const points=values.map((v,i)=>point(v,i).join(',')).join(' '),digits=unit==='°C'?3:2;
 return '<figure class="wu-figure"><div class="wu-axis'+(high===low?' wu-flat':'')+'"><span>'+format(high,digits)+' '+esc(unit)+'</span>'+
  (high===low?'':'<span>'+format(low,digits)+' '+esc(unit)+'</span>')+'</div>'+
  '<svg viewBox="0 0 600 104" role="img" aria-label="'+esc('第 '+first+' 至 '+last+' 天，范围 '+format(low,digits)+' 至 '+format(high,digits)+' '+unit)+'">'+
  '<path d="M12 10H588 M12 52H588 M12 94H588" class="wu-grid"/><polyline fill="none" points="'+points+'"/>'+
  values.map((v,i)=>{const [x,y]=point(v,i);return '<circle cx="'+x+'" cy="'+y+'" r="2.9"><title>第 '+(first+i)+' 天 · '+format(v,digits)+' '+esc(unit)+'</title></circle>';}).join('')+
  '</svg><figcaption><span>第 '+first+' 天</span><span>第 '+last+' 天</span></figcaption></figure>';
}
const warmupLabels={'Min Temp':'最低温','Max Temp':'最高温','Max Heat Load':'峰值供暖负荷','Max Cool Load':'峰值制冷负荷'};
function warmupComparison(value,unit){
 return unit==='W'?format(value*100,3)+'%':format(value,4)+' °C';
}
function warmupScopeView(trend,zone,measure,limits){
 const windows=trend.scope_windows;
 if(!windows)return '';
 const label=({'峰值供暖负荷':'日供暖量','峰值制冷负荷':'日制冷量','最低温':'日平均室温','最高温':'日平均室温'})[measure];
 if(!label)return '';
 const title='<section class="wu-scope"><h4>预热波动复核</h4>';
 const daily=(windows.rows||[]).filter(r=>r.zone.toUpperCase()===zone.toUpperCase()&&['日平均室温','日供暖量','日制冷量'].includes(r.label));
 const row=daily.find(r=>r.label===label);
 if(!row){
  const reason=windows.first==null?windows.note:
   (windows.source||'原计算')+'缺少这个房间的'+label+'记录，无法核对其均值和振幅。';
  return title+'<p>'+esc(reason||'缺少连续 18 个完整预热日的记录。')+'</p></section>';
 }
 const number=n=>Number(n).toLocaleString('zh-CN',{maximumSignificantDigits:5});
 const limit=limits?.[row.unit==='°C'?'temperature':'energy'];
 const scope=windows.complete&&Number.isFinite(limit)&&limit>=0?
  '<p>全年需求用途容差 '+number(limit)+' '+esc(row.unit)+' · '+(Math.max(row.drift,row.growth)<=limit?'两项均在容差内':'超出本次容差')+'</p>':'';
 const ordered=[row,...daily.filter(r=>r!==row)];
 const segments=Array.from({length:3},(_,i)=>(windows.first+6*i)+'–'+(windows.first+6*i+5)+' 天');
 return title+'<p>'+esc(windows.source)+' · '+esc(label)+' · 第 '+windows.first+'–'+windows.last+' 个预热日</p>'+
  '<dl><div><dt>均值最大差</dt><dd>'+number(row.drift)+' <small>'+esc(row.unit)+'</small></dd></div>'+
  '<div><dt>振幅最大增量</dt><dd>'+number(row.growth)+' <small>'+esc(row.unit)+'</small></dd></div></dl>'+
  (windows.complete?'':'<p>'+esc(windows.note)+'</p>')+scope+
  '<details data-warmup-detail="scope-segments"><summary>查看三段读数</summary><p>每段 6 天。均值最大差取最高段均值减最低段均值。每段振幅取最大值减最小值，后段相对前段的最大增幅记为振幅最大增量。各段持平或缩小时记为 0。</p>'+
  ordered.map(r=>'<table class="table"><caption>'+esc(r.label)+' / '+esc(r.unit)+'</caption><thead><tr><th>预热日</th>'+segments.map(s=>'<th>'+s+'</th>').join('')+'</tr></thead><tbody>'+
   [['均值',r.means],['振幅',r.spans]].map(([name,values])=>'<tr><th>'+name+'</th>'+values.map(n=>'<td>'+number(n)+'</td>').join('')+'</tr>').join('')+'</tbody></table>').join('')+'</details></section>';
}
function warmupRules(t,comparisons){
 function limit(unit){
  const values=[...new Set(comparisons.filter(c=>c.unit===unit&&Number.isFinite(c.tolerance)).map(c=>Number((c.tolerance*(unit==='W'?100:1)).toPrecision(8))))];
  return values.length?'≤ '+values.join(' / ')+(unit==='W'?'%':' °C'):'本记录未提供限值';
 }
 return '<section class="wu-rules"><h3>预热收敛规则</h3><p>逐房间比较相邻两个预热日，四项都在限值内才满足收敛要求。</p>'+
  '<dl><div><dt>日最低、最高室温</dt><dd>两天的绝对温差 <b>'+esc(limit('°C'))+'</b></dd></div>'+
  '<div><dt>供暖、制冷日峰值</dt><dd>两天的相对差 <b>'+esc(limit('W'))+'</b></dd></div></dl>'+
  '<details data-warmup-detail="rules"><summary>负荷比值与预热天数</summary><p>当日峰值 ≤ 0.0001 W 时，比值取零。其余情况，两日峰值各按至少 100 W 计，取两者差的绝对值除以调整后的当日峰值。</p>'+
  (t.minimum_days?'<p>本模型至少预热 '+t.minimum_days+' 天'+(t.maximum_days?'，最多 '+t.maximum_days+' 天':'')+'。</p>':'')+
  '<p>分段均值、振幅和周期供复核时参考。引擎原判以日志为准。</p></details></section>';
}
function warmupCoverage(t){
 const c=t.coverage;
 if(!c)return '';
 const days=c.engine_days==null?'引擎总天数待核对':'引擎预热 '+c.engine_days+' 天';
 const text=c.state==='recording'?'已记录 '+c.observed_days+' 天，等待预热结束。':
  days+' · 已记录 '+c.observed_days+' 天'+(c.state==='complete'?' · 日序完整':'');
 return '<p class="'+(c.state==='incomplete'?'warning':'muted')+'">'+esc(text)+'</p>';
}
function warmupRoomView(t,selection,limits){
 const logged=(t.engineChecks||[]).map(c=>({zone:c.zone.toUpperCase(),label:warmupLabels[c.measure]||c.label,unit:c.unit==='比值'?'W':'°C',
  delta:c.value,tolerance:c.tolerance,failed:!c.passed,environment:c.environment,day:c.days}));
 const failures=(logged.length?logged.filter(c=>c.failed):[...(t.rows||[])]).sort((a,b)=>
  b.delta/b.tolerance-a.delta/a.tolerance||a.zone.localeCompare(b.zone));
 const series=(t.series||t.rows||[]).map(c=>({...c,zone:c.zone.toUpperCase()}));
 const failedRooms=new Set(failures.map(c=>c.zone));
 const zones=[...new Set([...failedRooms,...[...new Set([...series.map(c=>c.zone),...Object.keys(t.temperature_context||{})])].sort()])];
 const closest=series.filter(c=>Number.isFinite(c.delta)).reduce((best,c)=>!best||c.delta/c.tolerance>best.delta/best.tolerance?c:best,null);
 const zone=zones.includes(selection.zone)?selection.zone:failures[0]?.zone||closest?.zone||zones[0];
 const curves=series.filter(c=>c.zone===zone);
 const context=t.temperature_context?.[zone];
 if(context)curves.push({label:'最低温',values:context,unit:'°C'});
 const measures=[...new Set([...failures.filter(c=>c.zone===zone).map(c=>c.label),...curves.map(c=>c.label)])];
 const nearest=!failedRooms.has(zone)&&closest?.zone===zone?closest.label:measures[0];
 const measure=measures.includes(selection.measure)?selection.measure:nearest;
 const row=curves.find(c=>c.label===measure);
 const incomplete=t.coverage?.state==='incomplete';
 const pair=t.coverage&&t.coverage.state!=='complete'&&!logged.length?'已记录的最近两天':'末两天';
 const heading=failedRooms.size?(logged.length?'引擎判定未通过':'最近两天超限')+' · '+failedRooms.size+' 间房':
  incomplete?'预热记录不完整':t.first===t.last&&t.first?'已记录 1 天，待比较':
  series.length?pair+(t.loads?'的已存指标均在限值内':'的已存室温均在限值内'):'暂缺可判读的房间记录';
 const rows=failures.map(c=>'<button type="button" class="wu-fail-row" data-wu-room="'+esc(c.zone)+'" data-wu-metric="'+esc(c.label)+'"><strong>'+esc(c.zone)+'</strong><span>'+esc(c.label)+'</span><span>'+
  warmupComparison(c.delta,c.unit)+' <small>／ '+warmupComparison(c.tolerance,c.unit)+'</small></span></button>');
 const summary='<section class="wu-summary'+(rows.length||incomplete?' wu-alert':!series.length?' wu-pending':'')+'"><h3>'+esc(heading)+'</h3>'+warmupCoverage(t)+
  (rows.length?'<p>按超限倍数排序 · 比较值 ／ 限值</p>'+rows.slice(0,5).join('')+
   (rows.length>5?'<details data-warmup-detail="other-failures"><summary>其余 '+(rows.length-5)+' 项</summary>'+rows.slice(5).join('')+'</details>':''):'')+
  (t.note&&(incomplete||!t.first||t.note.includes('缺少')||t.note.includes('不符')||(!series.length&&!rows.length))?'<p>'+esc(t.note)+'</p>':'')+
  (t.first&&!t.loads?'<p>原清单只保存逐日室温。负荷仍由引擎核查，原清单没有负荷曲线。</p>':'')+'</section>';
 const read=failures.find(c=>c.zone===zone&&c.label===measure)||logged.find(c=>c.zone===zone&&c.label===measure)||row;
 const metrics=read&&Number.isFinite(read.delta)?'<p class="wu-reading">'+pair+'比较值 <strong>'+warmupComparison(read.delta,read.unit)+'</strong>　限值 '+warmupComparison(read.tolerance,read.unit)+'</p>':'';
 const chart=zones.length?'<section class="wu-room" data-warmup-observation><h3>房间逐日记录</h3><div class="wu-picks">'+
  '<label>房间<select data-warmup-zone>'+options(zones.map(z=>[z,z+(failedRooms.has(z)?' · '+(logged.length?'未通过':'超限'):'')]),zone)+'</select></label>'+
  '<label>逐日指标<select data-warmup-measure>'+options(measures.map(m=>[m,m]),measure)+'</select></label></div>'+metrics+
  (logged.some(c=>c.failed&&c.zone===zone)?warmupScopeView(t,zone,measure,limits):'')+
  (row?.values?.length===1?'<p class="wu-reading">第 '+t.first+' 天　<strong>'+format(row.values[0],row.unit==='W'?2:3)+' '+esc(row.unit)+'</strong></p>':
   row?.values?warmupSeriesView(t.first,row.values,row.unit):'<p class="wu-empty">原记录未提供此项逐日曲线。</p>')+'</section>':'';
 return summary+warmupRules(t,logged.length?logged:series)+chart+(t.diagnostic_replay?'<details data-warmup-detail="replay"><summary>查看隔离回放</summary>'+warmupTrendView(t.diagnostic_replay)+'</details>':'');
}
function warmupTrendView(t){
 if(!t)return '';
 const labels={period_two:'隔天重复',shrinking:'波动逐渐缩小',unclear:'趋势待定'};
 const fmt=(v,unit)=>unit==='W'?format(v*100,3)+'%':format(v,4)+' °C';
 const ext=(t.rows||[]).map(r=>{
  const unit=r.unit||'°C', label=labels[r.kind]==='趋势待定'&&r.direction?r.direction:labels[r.kind];
  const key=esc(r.zone+' / '+r.label);
  return '<details data-warmup-detail="'+key+'"><summary>'+key+' · '+fmt(r.delta,unit)+' / 限值 '+fmt(r.tolerance,unit)+'</summary>'+
   '<p>第 '+(t.last-1)+' 天 '+format(r.previous,3)+' '+unit+' → 第 '+t.last+' 天 '+format(r.latest,3)+' '+unit+' · 绝对差 '+format(Math.abs(r.latest-r.previous),3)+' '+unit+'</p>'+
   (r.verified?'<p>末两天比较值已与引擎日志核对。</p>':'')+
   '<p><strong>'+esc(label)+'</strong>'+(r.means?' · 前 10 天均值 '+format(r.means[0],3)+'，后 10 天 '+format(r.means[1],3)+' '+unit:'')+'</p>'+
   (r.values?warmupSeriesView(t.first,r.values,unit):'')+
   (r.max_two_day_delta==null?'':'<p>相隔两天的最大差异 '+fmt(r.max_two_day_delta,unit)+'</p>')+'</details>';
 }).join('');
 const context=Object.entries(t.temperature_context||{}).map(([zone,values])=>'<details data-warmup-detail="'+esc(zone)+'"><summary>'+esc(zone)+' · 同期最低室温</summary>'+warmupSeriesView(t.first,values,'°C')+'</details>').join('');
 return '<section class="well"><h3>'+(t.replay?'隔离回放 · 逐日峰值':'预热诊断')+'</h3>'+warmupCoverage(t)+
  (t.first?'<p>第 '+t.first+'–'+t.last+' 个预热日 · '+t.step+' 分钟步长'+(t.ended?' · 预热已结束':'')+'</p>':'')+
  (t.maximum_days?'<p>本模型预热范围 '+t.minimum_days+'–'+t.maximum_days+' 天</p>':t.minimum_days?'<p>本模型至少预热 '+t.minimum_days+' 天</p>':'')+
  (t.note?'<p>'+esc(t.note)+'</p>':'')+ext+context+(t.diagnostic_replay?warmupTrendView(t.diagnostic_replay):'')+'</section>';
}
let warmupReads;
const warmupPositions=new Map();
document.addEventListener('click', event=>{
 const button=event.target.closest('[data-warmup-batch]');
 if(!button)return;
 event.stopImmediatePropagation();
 if(button.disabled||S.busy)return;
 const {warmupBatch,warmupIndex,warmupAttempt}=button.dataset;
 const failed=button.dataset.warmupFailed==='true';
 const job=S.execution?.batches?.find(b=>b.id===warmupBatch)?.jobs.find(j=>j.idx===Number(warmupIndex));
 const key=[warmupBatch,warmupIndex,warmupAttempt,job?.status||failed].join('/');
 const position=warmupPositions.get(key)||{scroll:0,open:new Set()};
 warmupPositions.delete(key);warmupPositions.set(key,position);
 if(warmupPositions.size>6)warmupPositions.delete(warmupPositions.keys().next().value);
 const x=scrollX,y=scrollY;
 const dialog=document.createElement('dialog');
 dialog.setAttribute('aria-label','预热诊断');
 dialog.className='wu-dialog';
 dialog.innerHTML='<header><div><h2>算例预热记录</h2><p data-wu-meta></p></div><button data-close autofocus>关闭</button></header><div data-trend-body>正在读取最近预热日…</div><div data-trend-error role="status"></div>';
 document.body.append(dialog);
 const body=dialog.querySelector('[data-trend-body]'),errorBox=dialog.querySelector('[data-trend-error]');
 let timer,current;
 function remember(){
  if(!current)return;
  position.scroll=dialog.scrollTop;
  position.open=new Set(Array.from(body.querySelectorAll('details[open]'),d=>d.dataset.warmupDetail));
 }
 function draw(t){
  remember();current=t;position.snapshot=t;
  const focusKey=document.activeElement?.matches('[data-warmup-zone]')?'[data-warmup-zone]':
   document.activeElement?.matches('[data-warmup-measure]')?'[data-warmup-measure]':null;
  const range=t.first?'显示第 '+t.first+(t.first===t.last?'':'–'+t.last)+' 天':'';
  dialog.querySelector('[data-wu-meta]').textContent=[button.dataset.warmupCity,range,t.step?t.step+' 分钟步长':'',t.ended||t.coverage?.engine_days?'预热已结束':''].filter(Boolean).join(' · ');
  const draft=reviewDrafts.get(warmupBatch+'/'+warmupIndex);
  const limits=t.job_status==='review'&&t.scope_report_hash&&draft?.hash===t.scope_report_hash?draft.decision?.limits:t.scope_limits;
  body.innerHTML=warmupRoomView(t,position,limits);
  for(const item of body.querySelectorAll('details'))item.open=position.open.has(item.dataset.warmupDetail);
  if(focusKey)body.querySelector(focusKey)?.focus({preventScroll:true});
  dialog.scrollTop=position.scroll;
 }
 dialog.addEventListener('change',e=>{
  if(!current)return;
  if(e.target.matches('[data-warmup-zone]')){position.zone=e.target.value;delete position.measure;}
  else if(e.target.matches('[data-warmup-measure]')){position.zone=body.querySelector('[data-warmup-zone]').value;position.measure=e.target.value;}
  else return;
  draw(current);
 });
 dialog.addEventListener('click',e=>{
  e.stopPropagation();
  const room=e.target.closest('[data-wu-room]');
  if(room&&current){
   position.zone=room.dataset.wuRoom;position.measure=room.dataset.wuMetric;draw(current);
   body.querySelector('[data-warmup-zone]')?.focus();
  }
  if(e.target.closest('[data-close]'))dialog.close();
  if(e.target.closest('[data-retry]'))void refresh(true);
 });
 dialog.addEventListener('scroll',()=>{if(dialog.open&&current)position.scroll=dialog.scrollTop;});
 dialog.addEventListener('toggle',e=>{
  const detail=e.target;
  if(!dialog.open||!body.contains(detail)||!detail.matches('[data-warmup-detail]'))return;
  if(detail.open)position.open.add(detail.dataset.warmupDetail);else position.open.delete(detail.dataset.warmupDetail);
 },true);
 dialog.addEventListener('close',()=>{
  clearTimeout(timer);dialog.remove();
  if(S.view!=='execution')return;
  const card=document.getElementById('batch-'+warmupBatch);
  const opener=card?.querySelector(`[data-warmup-index="${CSS.escape(warmupIndex)}"]`)||card?.querySelector('[data-queue-detail-kind="cases"] > summary');
  if(opener){opener.focus({preventScroll:true});scrollTo({left:x,top:y,behavior:'instant'});}
 },{once:true});
 const query=new URLSearchParams({batch:warmupBatch,index:warmupIndex});
 async function refresh(force=false){
  clearTimeout(timer);errorBox.replaceChildren();
  try{
   warmupReads??=new DialogReads(6);
   const read=await warmupReads.read(key,async()=>{
    let trend=await api('/api/warmup-trend?'+query);
    if(failed&&!trend.job_status){
     const data=await api('/api/failed-result?'+query);
     trend={...trend,engineChecks:data.failure_info?.engine_checks||[]};
    }
    return {trend,at:Date.now()};
   },saved=>!force&&((!saved.trend.live&&!saved.trend.scope_windows&&saved.trend.ended&&saved.trend.series?.length)||Date.now()-saved.at<5000));
   if(!dialog.open)return;
   if(warmupAttempt&&read.trend.attempt&&warmupAttempt!==read.trend.attempt)throw Error('算例已有新的运行记录，请从队列重新打开。');
   if(current?.series?.length&&read.trend.live&&!read.trend.first&&read.trend.coverage?.state!=='incomplete'){
    errorBox.textContent='显示上次完整记录。'+(read.trend.note||'等候下一次读取。');
   }else draw(read.trend);
   if(read.trend.live&&!read.trend.ended)timer=setTimeout(()=>refresh(true),5000);
   else if(read.trend.live&&!read.trend.engineChecks?.length){
    const t=read.trend,atCap=t.maximum_days&&t.last>=t.maximum_days;
    if(t.rows?.length||atCap||(!t.loads&&!t.maximum_days))timer=setTimeout(()=>refresh(true),20000);
   }
  }catch(error){
   if(!dialog.open)return;
   if(!current)body.replaceChildren();
   errorBox.innerHTML='<p class="warning">'+esc(error.message)+'</p><button type="button" data-retry>重新读取</button>';
  }
 }
 dialog.showModal();
 if(warmupAttempt&&position.snapshot)draw(position.snapshot);
 void refresh();
},true);
function failureInfoView(info){
 if(!info)return '';
 const checks=info.failed_checks||[];
 const decisions=info.engine_checks||checks;
 const shown=(n,unit)=>unit==='比值'?format(n*100,4)+'%':format(n,6)+' °C';
 const criteria=checks.length?`<p>未通过项：${esc(info.failed_checks_summary)}。</p><details><summary>查看涉及房间的引擎原判</summary><div class="table-wrap" tabindex="0"><table class="table batch-detail-table"><thead><tr><th>房间</th><th>检查项</th><th>末两天差异</th><th>限值</th><th>引擎判定</th></tr></thead><tbody>${decisions.map(c=>`<tr><td>${esc(c.zone)}</td><td>${esc(c.label)}</td><td>${shown(c.value,c.unit)}</td><td>${shown(c.tolerance,c.unit)}</td><td>${c.passed?'通过':'未通过'}</td></tr>`).join('')}</tbody></table></div></details>`:'';
 return `<div class="review-note"><strong>${esc(info.title)}</strong><p>${esc(info.explanation)}</p>${info.zones.length?`<p>涉及房间：${info.zones.map(z=>esc(z.zone)+'（'+z.warmup_days+' 天）').join('、')}。</p>`:''}${criteria}${warmupTrendView(info.warmup_trend)}<p>${esc(info.next_step)}</p><details><summary>查看错误日志摘录</summary>${info.log_excerpt.map(t=>'<p class="warning">'+esc(t)+'</p>').join('')}${info.truncated?'<p>日志过长，仅显示前段。</p>':''}<p class="muted">这是日志说明，未改变核验状态。</p></details></div>`;
}
function siteRecalculationView(d,r){
 const alternative=!!r.comparison_attempt;
 if(!r.failed_attempt&&!alternative)return '';
 const adopted=r.evidence?.original_failure;
 const attempts=(r.recalculations||[]).map(s=>{
  const ready=['passed','reused'].includes(s.status);
  const status=s.adopted?'已确认并入':ready?(alternative?'已通过，可在工况对照中选用':'已通过，等待确认并入'):({pending:'排队',running:'计算中',review:'待复核',failed:'补算失败',interrupted:'中断',cancelled:'已取消'}[s.status]||s.status);
  const button=!alternative&&!adopted&&ready?`<button class="primary" data-site-recalc="adopt" data-child="${esc(s.child)}" data-checksum="${esc(s.result_sha256)}">确认并入原批汇总…</button>`:'';
  return `<p><strong>${s.step} min · ${esc(status)}</strong> <button data-site-recalc="open" data-child="${esc(s.child)}">查看补算记录</button> ${button}</p>`;
 }).join('');
 const bound=r.step_calibration_bound;
 const steps=(r.available_steps||[]).filter(s=>!bound||s===r.original_step_minutes);
 const footer=`${attempts&&!adopted?'<button data-site-recalc="refresh">刷新补算状态</button>':''}<p role="status" data-site-message></p>`;
 if(r.failure_info?.kind==='warmup_convergence'&&r.original_step_minutes===1){
  return attempts?`<section class="well"><h3>已有补算记录</h3>${attempts}${footer}</section>`:'';
 }
 const originalDownload=r.failure_info?.kind==='warmup_convergence'?'':`<a download href="/api/failed-result/download?batch=${esc(d.id)}&index=${r.index}">下载原失败诊断</a>`;
 const title=bound&&!adopted&&!steps.length?'全量记录的求解步长':alternative?'为工况对照加算本地点':'仅补算本地点';
 const stepHelp=bound&&!adopted?`<p>原校准仅适用于 ${esc(r.original_step_minutes)} 分钟求解步长。更改保存频率不会改变求解步长。</p>
 <p>${r.step_note?'':'换步长时，请在「计算安排 → 全量记录」选择按新步长核验通过的原算例。'}原校准记录保留，切回原条件可重新核对。</p>`:'';
 return `<section class="well"><h3>${title}</h3>${alternative?`<p>原算例 ${r.original_step_minutes} min 已通过。${bound&&!steps.length?'':'加算结果供对照单独选用。'}</p>`:`<p>原算例 ${r.original_step_minutes} min · 失败。${originalDownload}</p>`}${adopted?.error?`<details><summary>原失败原因</summary><p>${esc(adopted.error)}</p></details>`:''}
 ${r.step_note?'<p class="review-note">'+esc(r.step_note)+'</p>':''}${stepHelp}${attempts}${!adopted&&steps.length?`<label>补算步长 <select data-site-step>${steps.map(s=>`<option value="${s}">${s} min</option>`).join('')}</select></label> <button class="primary" data-site-recalc="submit">仅提交${esc(r.city)}${alternative?'加算':'补算'}</button><p>沿用本地点原模型、气象和时段。${alternative?'核验通过后，在对应工况对照的地点明细里选用。':'核验通过后，由你确认并入。'}</p>`:!adopted&&!bound?'<p>此工况没有其他兼容的求解步长。</p>':''}
 ${footer}</section>`;
}
document.addEventListener('click',async event=>{
 const b=event.target.closest('[data-site-recalc]');if(!b)return;
 event.preventDefault();event.stopImmediatePropagation();
 const d=S.executionResults,r=d?.results.find(x=>x.index===S.batchSelected);if(!r)return;
 const section=b.closest('section'),op=b.dataset.siteRecalc;
 if(op==='adopt'&&!window.confirm(`将${r.city}的 ${r.recalculations.find(s=>s.child===b.dataset.child).step} min 补算结果计入原批汇总和后续导出？原失败记录将保留。`))return;
 b.disabled=true;
 const msg=section?.querySelector('[data-site-message]');
 try{
  if(op==='open'||op==='parent'){
   await loadBatchResults(b.dataset.child,true);S.batchSelected=op==='open'?0:Number(b.dataset.index);
   S.resultViewer.key=S.batchSelected;S.resultViewer.tab='summary';render();return;
  }
  let message='';
  if(op==='submit'){
   const step=Number(section.querySelector('[data-site-step]').value);
   if(r.step_calibration_bound&&step!==r.original_step_minutes)throw Error('求解步长已改变，请按新条件重新核对全量记录。');
   const response=await api('/api/site-recalculation/submit',{parent:d.id,index:r.index,attempt:r.failed_attempt||r.comparison_attempt,step_minutes:step,purpose:r.comparison_attempt?'comparison':'recovery'});
   message=response.startup?.error||(response.reused_submission?'此步长已有补算记录，状态见上方。':'该地点的补算已登记。');
  }else if(op==='adopt'){
   await api('/api/site-recalculation/adopt',{parent:d.id,index:r.index,child:b.dataset.child,result_sha256:b.dataset.checksum});
   message='已确认并入，原批汇总已更新。';
  }
  await loadBatchResults(d.id);render();
  const status=document.querySelector('#result-viewer [data-site-message]');if(status)status.textContent=message;
 }catch(e){if(msg)msg.textContent=e.message;else notice(e.message,'error');}
 finally{b.disabled=false;}
},true);
const independentBatchLinks=new WeakMap();
function independentRerunEntry(d,r){
 if(!r||d.archive_scope)return '';
 const links=independentBatchLinks.get(d);
 const items=[];
 if(links?.parent)items.push(rerunResultLink(links.parent.parent,links.parent.index,'查看原批次结果'));
 const children=(links?.children||[]).filter(c=>c.idx===r.index);
 for(const child of children)items.push(rerunResultLink(child.id,0,'查看独立重跑 · '+child.id.slice(-8)));
 if(r.status==='passed'&&r.accepted&&r.evidence?.data_retention?.mode!=='summary_retained'){
  items.push(`<button data-independent-batch="${esc(d.id)}" data-index="${r.index}">按原条件独立重跑…</button>`);
 }
 return items.length?'<div class="actions">'+items.join(' ')+'</div>':'';
}
function rerunResultLink(id,index,label){
 const params=new URLSearchParams({panel:'case',batch:id,index:String(index),section:'result'});
 return `<a class="button" href="?${esc(params.toString())}">${esc(label)}</a>`;
}
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-independent-batch]');
 if(!button)return;
 event.preventDefault();event.stopImmediatePropagation();
 const batch=button.dataset.independentBatch,index=Number(button.dataset.index);
 const source={batch,index},key='rerun-confirm:'+batch+':'+index;
 const dialog=document.createElement('dialog');
 dialog.className='queue-results-dialog';
 dialog.setAttribute('aria-label','按原条件独立重跑');
 dialog.innerHTML='<header class="viewer-head"><h2>按原条件独立重跑</h2><button data-close>关闭</button></header><div class="focused-body"><p role="status">正在核对原算例与冻结文件…</p></div>';
 document.body.append(dialog);dialog.showModal();
 const body=dialog.querySelector('.focused-body');
 const call=(op,data)=>api('/api/independent-rerun/'+op,data);
 let decision,busy=false;
 dialog.querySelector('[data-close]').onclick=()=>dialog.close();
 dialog.addEventListener('close',()=>{dialog.remove();button.focus({preventScroll:true});},{once:true});
 const message=text=>{const el=document.createElement('p');el.setAttribute('role','status');el.textContent=text;body.append(el);};
 function links(h){
  return (h.parent?'<p>'+rerunResultLink(h.parent.parent,h.parent.index,'查看原批次结果')+'</p>':'')+
   (h.children.length?'<details open><summary>独立重跑记录（'+h.children.length+'）</summary>'+h.children.map(c=>
    '<p>'+rerunResultLink(c.id,0,'查看重跑批次')+' '+esc(({passed:'核验通过',running:'正在实算',pending:'排队',failed:'失败',review:'待复核',cancelled:'已取消',interrupted:'已中断'})[c.status]||c.status)+' · '+esc(c.id)+'</p>').join('')+'</details>':'');
 }
 try{
  const h=await call('history',source);
  if(!dialog.open)return;
  const pending=sessionStorage.getItem(key);
  if(pending){
   decision=JSON.parse(pending);
   body.innerHTML=links(h)+'<p>上次确认后尚未收到回执。可按原确认查回批次。</p><button data-confirm class="primary">重试同一次确认</button>';
  }else{
   body.innerHTML=links(h)+'<p role="status">正在核对原算例与冻结文件…</p>';
   const v=await call('preview',source);
   if(!dialog.open)return;
   const c=v.conditions,p=c.period,w=c.warmup;
   decision={...source,after:v.after,confirmation:v.confirmation};
   const row=(label,value)=>`<tr><th scope="row">${esc(label)}</th><td style="overflow-wrap:anywhere">${esc(String(value))}</td></tr>`;
   body.innerHTML=links(h)+`<h3>${esc(c.record_name)} · v${esc(String(c.revision))}</h3><p>${esc(c.site)} · ${p[0]}月${p[1]}日—${p[2]}月${p[3]}日 · ${c.step_minutes} 分钟</p>
    <p><strong>新增实算 ${v.additional_cases} 项</strong> · 复用已有结果 ${v.cache_hits} 项</p>
    <table class="table"><tbody>${row('原批次',c.batch)}${row('原计算记录',c.attempt)}${row('运行模式',modes[c.mode]||c.mode)}${w?row('预热天数',w.minimum_days+' 至 '+w.maximum_days+' 天'):''}${row('结果保存位置',c.output_path)}</tbody></table>
    <details><summary>查看冻结文件与校验值</summary><table class="table"><tbody>${row('冻结清单',c.review)}${row('清单 SHA-256',c.plan_sha256)}${row('模型 SHA-256',c.model_sha256)}${row('气象文件',c.weather)}${row('气象 SHA-256',c.weather_sha256)}${row('冻结依赖文件数',c.dependency_count)}${row('引擎',c.engine)}${row('引擎 SHA-256',c.engine_sha256)}${row('执行程序指纹',c.executor_sha256)}${row('输出约定',c.output_contract)}${row('原结果 SHA-256',c.result_sha256)}</tbody></table></details>
    <p>确认后将新建一个批次，使用同一模型、气象和步长实际计算一次。</p><button class="primary" data-confirm>确认独立实算 1 项</button>`;
  }
  const submit=body.querySelector('[data-confirm]');
  submit.onclick=async()=>{
   if(busy)return;
   busy=true;submit.disabled=true;
   try{
    sessionStorage.setItem(key,JSON.stringify(decision));
    const receipt=await call('confirm',decision);
    sessionStorage.removeItem(key);
    if(!dialog.open)return;
    body.innerHTML='<h3>'+ (receipt.reused_submission?'已找到同一次确认的批次':'独立重跑批次已登记')+'</h3><p>'+esc(receipt.id)+'</p>'+
     rerunResultLink(receipt.id,0,'查看重跑批次')+' '+rerunResultLink(batch,index,'查看原批次结果');
    if(receipt.startup?.error)message(receipt.startup.error);
   }catch(error){
    if(dialog.open){
     message(error.message);submit.textContent='重试同一次确认';submit.disabled=false;
     if(!body.querySelector('[data-recheck]')){
      const recheck=document.createElement('button');recheck.dataset.recheck='';
      recheck.textContent='重新核对条件';body.append(recheck);
      recheck.onclick=()=>{sessionStorage.removeItem(key);dialog.close();button.click();};
     }
    }
   }finally{busy=false;}
  };
 }catch(error){body.querySelector('[role=status]')?.remove();message(error.message);}
},true);
function batchDetail(d){
 const r=d.results.find(r=>r.index===S.batchSelected);if(!r)return '';
 const table=(heads,rows)=>`<div class="table-wrap" tabindex="0"><table class="table batch-detail-table"><thead><tr>${heads.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
 const review=r.review_info;
 const warmup=r.failure_info?.kind==='warmup_convergence';
 return `<section id="batch-detail" class="well batch-detail" tabindex="-1"><div class="row"><h3>${esc(r.city)} · ${esc(modes[r.mode])}</h3><button data-action="close-batch-detail">收起明细</button></div><p>${batchBadge(r)} · ${esc(r.climate||'未分类')} · ${esc(r.site_kind)} · ${r.period.slice(0,2).join('-')} 至 ${r.period.slice(2).join('-')} · ${r.step_minutes} min</p>
 ${warmup?`<p><strong>${esc(r.failure_info.title)}</strong>。本项尚未纳入汇总。</p><p><button data-result-tab="evidence">查看来源与核查</button></p>`:''}
 ${r.calendar_adoption?`<p><button data-open-result-review="${esc(d.id)}" data-review-index="${r.index}" data-review-name="${esc(r.city)}" data-review-purpose="local_calendar_sensitivity">查看日历采用记录</button></p>`: ''}
 ${nativeOutputView(r,'detail')}
 ${independentRerunEntry(d,r)}
 ${siteRecalculationView(d,r)}
 ${d.site_recalculation?`<p><button data-site-recalc="parent" data-child="${esc(d.site_recalculation.parent)}" data-index="${d.site_recalculation.idx}">${d.site_recalculation.purpose==='comparison'?'返回原地点，查看加算记录':'返回原地点，查看或确认并入'}</button></p>`:''}
 ${review?`<div class="review-note"><strong>复核结论与依据</strong><p>${esc(review.method)} · ${esc(new Date(review.reviewed_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}))}</p><p>${esc(review.note)}</p>${reviewUserDecisionMarkup(review)}<details><summary>原始警告与接受范围</summary>${warningRecordsView(review.warnings)}<p class="muted">${esc(review.display_scope)}</p></details></div>`:''}
 ${r.native_outputs?.scope?nativeOutputView(r,'evidence'):r.pending_warnings.length?pendingWarningView(r.pending_warnings):''}
 ${r.pending_warnings.length||review?`<div class="review-note"><button class="primary" data-open-result-review="${esc(r.evidence.batch_id)}" data-review-index="${r.evidence.index}" data-review-name="${esc(d.record_name)}">${review?'查看复核处理':'复核处理'}</button><p class="muted">检查依据、查看适用范围、登记结论；未知问题保持待复核。</p></div>`:''}
 ${warmup?`<div class="review-note"><button class="primary" data-open-result-review="${esc(r.evidence.batch_id)}" data-review-index="${r.evidence.index}" data-review-name="${esc(d.record_name)}" ${r.calendar_adoption?'data-review-purpose="warmup_annual"':''}>${r.calendar_adoption?'核对全年供暖、制冷与合计':'核对原输出与预热波动'}</button> <a download="failed-case-${r.index+1}.zip" href="/api/failed-result/download?batch=${esc(d.id)}&index=${r.index}">下载失败诊断</a></div>`:''}
 ${!warmup&&['failed','interrupted'].includes(r.status)?`<p><button data-failure-info="${esc(d.id)}" data-failure-index="${r.index}">查看失败原因与处理</button> <a class="button" download="failed-case-${r.index+1}.zip" href="/api/failed-result/download?batch=${esc(d.id)}&index=${r.index}">下载失败诊断</a></p>`:''}
 ${r.failure_info?failureInfoView(r.failure_info):r.error?`<p class="warning">${esc(r.error)}</p>`:''}
 ${!warmup&&!r.accepted&&!r.pending_warnings.length?`<p class="muted">${esc(r.status_label)}；空缺不作为零负荷。</p>`:''}
 ${r.monthly?.length?`<h3>月度显热需求 / kWh</h3><p class="muted">仅包括所选时段内的记录，短时段不代表完整月份。</p>${table(['月份','供暖','制冷','合计'],r.monthly.map(m=>`<tr><td>${m.month} 月</td>${['heating','cooling','total'].map(k=>`<td class="num">${format(m[k+'_kWh'],3)}</td>`).join('')}</tr>`))}`:''}
 ${r.temperatures?.length?`<h3>房间温度 / °C</h3>${table(['房间','时段均温','最低','最高'],r.temperatures.map(t=>`<tr><td>${esc(t.zone)}</td>${['mean_C','min_C','max_C'].map(k=>`<td class="num">${format(t[k],3)}</td>`).join('')}</tr>`))}`:''}
 ${r.rooms?.length?`<details><summary>查看各空调系统的显热需求</summary><p class="muted">保留原系统名称，不自行映射为房间名称。</p>${table(['系统','类型','需求 / kWh'],r.rooms.map(t=>`<tr><td>${esc(t.system)}</td><td>${t.kind==='heating'?'供暖':'制冷'}</td><td class="num">${format(t.kWh,3)}</td></tr>`))}</details>`:''}</section>`;
}
function batchRows(d){
 const f=S.batchFilter,q=f.query.trim().toLocaleLowerCase();
 return d.results.filter(r=>(!f.climate||r.climate===f.climate)&&(!f.status||r.acceptance===f.status)&&(!f.mode||r.mode===f.mode)&&(!q||[r.city,r.site_id,r.climate,r.site_kind,r.country].join(' ').toLocaleLowerCase().includes(q)));
}
function batchBuildingLink(d,r){
 const evidence=r.evidence
 if(!S.boot?.external_models||d.archive_scope||!r.accepted||!evidence||!/^batch_[a-f0-9]{32}$/.test(evidence.batch_id)
    ||!Number.isSafeInteger(evidence.index)||evidence.index<0||!evidence.result_sha256)return ''
 const search=new URLSearchParams({panel:'external',batch:evidence.batch_id,index:String(evidence.index),tab:'model',summary:evidence.result_sha256})
 return ` <a class="button" href="/?${esc(search.toString())}" target="_blank" rel="noopener">${evidence.original_failure?'看补算建筑':'看建筑与构造'} ↗</a>`
}
function batchList(d){
 if(S.batchTable==='classes')return `<p class="muted">气候表覆盖全部 30 类，仅汇总已接受的温控结果。自然室温不做跨房间或气候平均。地点范围不是统计误差；面积未知时 MJ/m² 留空。</p><div class="table-wrap" tabindex="0"><table class="table batch-climate-grid"><thead><tr><th>气候类型</th><th>有效 / 所选</th><th class="num">供暖均值 / kWh</th><th class="num">制冷均值 / kWh</th><th class="num">合计均值 / kWh</th><th>合计地点范围 / kWh</th></tr></thead><tbody>${d.classes.map(c=>`<tr><td><button data-batch-climate="${esc(c.climate)}">${esc(c.climate+' · '+c.name)}</button></td><td>${c.valid_sites} / ${c.selected_sites}<small>${c.status==='no_data'?'无数据':c.status==='partial'?'部分地点有效':'所选地点已接受'}</small></td>${['heating','cooling','total'].map(k=>`<td class="num">${format(c[k+'_kWh_mean'],3)}</td>`).join('')}<td>${format(c.total_kWh_min,3)} ～ ${format(c.total_kWh_max,3)}</td></tr>`).join('')}</tbody></table></div>`;
 const rows=batchRows(d);
 return `<p id="batch-result-count" class="muted" aria-live="polite">显示 ${rows.length} / ${d.results.length} 个算例。${d.archive_scope?'仅含已接入的归档结果。':'批次数据包包含全部地点。'}</p>${rows.length?`<p class="muted scroll-hint">窄屏可左右滑动查看完整结果。</p><div class="table-wrap" tabindex="0" aria-label="本批结果，可横向滚动"><table class="table batch-result-grid"><thead><tr><th>地点 / 气候</th><th>模式 / 核验</th><th class="num">供暖 / kWh</th><th class="num">制冷 / kWh</th><th class="num">合计 / kWh</th><th>室温极值 / °C</th><th>图表与明细</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${esc(r.city)}<small>${esc(r.climate||'未分类')} · ${esc(r.site_kind)} · ${r.step_minutes} min${r.evidence?.original_failure?' · 已并入补算':''}</small></td><td>${esc(modes[r.mode])}<small>${r.days?r.days+' 天':r.calendar_adoption?'365 天逐日参考':'尚无完整结果'}</small>${batchBadge(r)}${LayerHistory.batch(r,true)}</td>${['heating','cooling','total'].map(k=>`<td class="num">${r.loads?format(r.loads[k+'_kWh'],3):'—'}</td>`).join('')}<td>${format(r.temperature_extrema?.min_C,2)} ～ ${format(r.temperature_extrema?.max_C,2)}</td><td>${siteLoadChartButton(r)}<button id="batch-case-${r.index}" data-batch-case="${r.index}">查看明细</button>${batchBuildingLink(d,r)}</td></tr>`).join('')}</tbody></table></div>`:'<p class="empty">当前筛选下无结果。未计算地区保留无数据。</p>'}`;
}
function sensibleLoadSummary(loads,title,precision=2){
 const number=key=>Number.isFinite(loads[key+'_kWh'])?`${format(loads[key+'_kWh'],precision)} <small>kWh</small>`:'—';
 return `<div class="load-summary"><div><h3>${esc(title)}</h3><strong>${number('total')}</strong></div>
 <dl>${[['heating','供暖'],['cooling','制冷']].map(([key,label])=>`<div><dt class="load-key ${key}">${label}</dt><dd>${number(key)}</dd></div>`).join('')}</dl></div>`;
}
// A location pick belongs to this verified result set, not the list filter,
// the modal detail selection, or the cases requested for export.
const batchLocationPicks=new WeakMap();
function keepBatchLocation(previous,next){
 if(!previous||previous===next||previous.id!==next.id||!/^[a-f0-9]{64}$/.test(previous.dataset_sha256)||
    previous.dataset_sha256!==next.dataset_sha256)return;
 const index=batchLocationPicks.get(previous);
 if(index==null)return;
 const old=previous.results.find(r=>r.index===index),now=next.results.find(r=>r.index===index);
 if(now&&old&&old.site_id===now.site_id&&old.mode===now.mode&&old.status===now.status&&
    old.evidence?.batch_id===now.evidence?.batch_id&&old.evidence?.index===now.evidence?.index&&
    old.evidence?.result_sha256===now.evidence?.result_sha256)batchLocationPicks.set(next,index);
}
function batchMissingDatabase(row){
 const retention=row.evidence?.data_retention||row.data_retention;
 if(retention?.mode!=='summary_retained')return false;
 const sql=file=>String(file).replaceAll('\\','/').split('/').pop().toLowerCase()==='eplusout.sql';
 return !retention.removed_artifacts?.length||retention.removed_artifacts.some(sql)||!Object.keys(row.artifacts||{}).some(sql);
}
function batchCanExplore(d,row){
 const ref=row?.evidence,parent=ref?.original_failure,source=parent||ref;
 return ref?.kind==='execution'&&!!ref.batch_id&&Number.isSafeInteger(ref.index)&&ref.index>=0&&
  /^[a-f0-9]{64}$/.test(ref.result_sha256)&&source.batch_id===d?.id&&source.index===row.index&&
  (!parent||!!parent.adopted)&&!batchMissingDatabase(row)&&
  (row.status==='review'||(row.accepted&&['passed','reused'].includes(row.status)));
}
function batchLocationSummary(d,r){
 if(!r)return '';
 const ref=r.evidence,original=ref?.original_failure,mode=modes[r.mode]||r.mode;
 const ready=r.accepted&&['passed','reused'].includes(r.status),review=r.status==='review';
 const available=batchCanExplore(d,r);
 const context=[r.city,mode,'算例 '+(r.index+1),r.step_minutes+' 分钟'].join(' · ');
 let values='',note='';
 if(!ready&&!review){
  note=r.failure_info?.title||r.choice_error||'此算例暂无可读取的结果，空缺不计为零。';
 }else{
  if(r.mode==='controlled'&&r.loads)values=sensibleLoadSummary(r.loads,'时段总显热需求');
  const range=r.temperature_extrema;
  if(range&&Number.isFinite(range.min_C)&&Number.isFinite(range.max_C))
   values+=`<p class="batch-room-range">室温范围 <strong>${format(range.min_C)} ～ ${format(range.max_C)} °C</strong></p>`;
  if(batchMissingDatabase(r))note='原始时序不可读，可查看保留的汇总。';
  else if(!available)note='原结果来源不完整，请重新核验本批次。';
  else if(review)note='结果待复核，可先查看原始输出。';
  else if(original)note=`原批次 ${original.step_minutes} 分钟求解失败，现用已并入的 ${r.step_minutes} 分钟补算，批次尾号 ${ref.batch_id.slice(-8)}。`;
  else if(r.mode==='natural')note='自然室温算例不计算供暖和制冷需求。';
 }
 return `<div class="batch-place-title"><strong>${esc(context)}</strong>${batchBadge(r)}
   ${(available||batchMissingDatabase(r))&&r.monthly?.length?siteLoadChartButton(r):''}
   <button type="button" data-batch-case="${r.index}">查看算例明细</button></div>
   ${LayerHistory.batch(r)}
   ${note?'<p class="batch-place-note">'+esc(note)+'</p>':''}
   ${nativeOutputView(r,'location')}
   <div class="batch-place-data">${values?'<div>'+values+'</div>':''}
   ${available?`<div class="batch-place-links"><div class="actions">${rtResultEntries(ref)}</div>${ThermalLibrary.result(r)}</div>`:''}</div>`;
}
function batchLocationPicker(d){
 const index=batchLocationPicks.get(d),active=d.results.find(r=>r.index===index);
 const rows=d.results.map(r=>[r.index,[r.city,modes[r.mode]||r.mode,'算例 '+(r.index+1),r.status_label].join(' · ')]);
 return `<section class="batch-place" aria-label="按地点看结果">
   ${d.archive_scope?'<p class="batch-place-note">'+esc(d.archive_scope)+'</p>':''}
   <div class="batch-place-picker"><label for="batch-place-choice">按地点看结果 · ${rows.length} 项</label>
   <select id="batch-place-choice" data-batch="${esc(d.id)}" aria-describedby="batch-place-help">
    ${options([['','请选择地点与模式'],...rows],index??'')}</select>
   <small id="batch-place-help">${batchPlaceHint(active,d)}</small></div>
   <div data-batch-place-summary aria-live="polite">${batchLocationSummary(d,active)}</div></section>`;
}
function batchPlaceHint(row,d){
 if(row&&d.archive_scope)return '切换地点不影响下方列表筛选';
 return row?'不影响下方列表筛选和批次导出':'选后可查看数据探索、平面图和热湿结果';
}
document.addEventListener('change',event=>{
 const select=event.target;
 if(select.id!=='batch-place-choice')return;
 const d=S.executionResults;
 if(!d||d.id!==select.dataset.batch)return;
 const row=d.results.find(r=>String(r.index)===select.value);
 if(row)batchLocationPicks.set(d,row.index);else batchLocationPicks.delete(d);
 const panel=select.closest('.batch-place');
 panel.querySelector('#batch-place-help').textContent=batchPlaceHint(row,d);
 panel.querySelector('[data-batch-place-summary]').innerHTML=batchLocationSummary(d,row);
});
function batchHeadline(d){
 const single=d.results.length===1?d.results[0]:null;
 const period=d.annual?'全年':monthPeriodText(d.period);
 const categories=[['routine_passed','核验通过'],['reviewed','附说明接受'],['pending_review','待复核'],['unfinished','尚未完成'],['failed','失败'],['cancelled','已取消']];
 const statuses=categories.filter(([key])=>d.counts[key]>0).map(([key,label])=>`${label} ${d.counts[key]} 项`).join(' · ');
 const meta=[d.record_name+' · v'+d.revision,period,d.step_label];
 if(single?.mode==='natural')meta.push('关闭主动供暖、制冷和除湿');
 else if(d.conditioned_area_m2)meta.push(`温控面积 ${format(d.conditioned_area_m2,3)} m²`);
 const available=single&&batchCanExplore(d,single);
 return `<div class="batch-report-head"><div><h2>${single?`<span>${esc(single.city)}</span> · ${single.mode==='natural'?'自然室温':'算例结果'}`:'本批计算结果'}</h2><p>${meta.map(esc).join(' · ')}</p></div>
 <div class="batch-report-state">${esc(statuses||'尚无核验记录')}<button data-action="refresh-batch-results">重新核验</button><button class="batch-inline-close" data-action="close-execution-results">关闭结果</button></div></div>
 ${LayerHistory.batch(single)}
 ${nativeOutputView(single)}
 ${single?.loads?sensibleLoadSummary(single.loads,'时段总显热需求'):''}
 ${independentRerunEntry(d,single)}
 ${available?rtResultEntries(single.evidence):''}
 ${d.results.length>1?batchLocationPicker(d):''}`;
}
function batchResultsView(){
 const d=S.executionResults,c=d.counts,f=S.batchFilter;
 const link=(name,label)=>`<a class="button" download="${esc(name)}" href="/api/batch-exports/${esc(S.batchExport.id)}/${encodeURIComponent(name)}">${label}</a>`;
 return `<section class="section batch-report" id="execution-results">${batchHeadline(d)}${researchInputNoteMarkup(d.research_input_note)}
 ${c.pending_review?'<p class="warning">待复核项已完成自动校验；请在算例明细的“来源与核查”打开“复核处理”，检查依据后明确采用结论。</p>':''}<details class="batch-basis"><summary>查看汇总口径</summary><p class="muted">${esc(d.note)} 负荷为所选时段的显热需求，单位 kWh。自然室温不填负荷。附说明接受项可在明细中查看依据。</p></details>
 <div class="actions batch-toolbar">${c.pending_review?`<button data-bulk-review="${esc(d.id)}">强制采用待复核结果…</button>`:''}<button data-batch-table="sites" aria-pressed="${S.batchTable==='sites'}">地点结果</button>${d.archive_scope?'':`<button data-batch-table="classes" aria-pressed="${S.batchTable==='classes'}">气候汇总</button><button data-action="export-batch" class="primary"${!c.completed?' disabled':''}>导出本批数据包</button>${S.batchExport?link('batch.zip',S.batchExport.selection?.length?'下载批次包（含所选明细）':'下载批次包（基础汇总）')+(S.batchExport.files?.['daily.csv']?link('daily.csv','整栋原生日表 CSV'):'')+link('阅读说明.txt','阅读说明'):''}`}<a target="_blank" rel="noopener" href="/api/execution/${d.id}/summary">${d.archive_scope?'所选归档数据与核验':'完整数据与核验'} JSON ↗</a></div>
 ${d.results.length===1?ThermalLibrary.result(d.results[0]):''}
 ${batchExportWarnings(S.batchExport)}
 ${d.archive_scope?'':exportHistoryView('batch',d.id)}
 ${S.batchTable==='sites'?`${d.results.length===1?'<details class="batch-one-filter"><summary>筛选地点结果</summary>':''}<div class="batch-filters"><label class="field">搜索地点或站点类型<input id="batch-query" type="search" value="${esc(f.query)}" placeholder="城市、气候或站点名称"></label><label class="field">气候类型<select id="batch-climate">${options([['','全部气候'],...d.classes.map(c=>[c.climate,c.climate+' · '+c.name])],f.climate)}</select></label><label class="field">核验状态<select id="batch-status">${options([['','全部状态'],['passed','核验通过 / 已复用'],['reviewed','附说明接受'],['review','待复核'],['pending','排队'],['running','计算中'],['failed','失败'],['interrupted','中断'],['cancelled','已取消']],f.status)}</select></label><label class="field">运行模式<select id="batch-mode">${options([['','全部模式'],...d.modes.map(m=>[m,modes[m]])],f.mode)}</select></label></div>${d.results.length===1?'</details>':''}`:''}
 ${batchDetail(d)}<div id="batch-results-list">${batchList(d)}</div></section>`;
}
document.addEventListener('input',event=>{
 if(event.target.id!=='batch-query')return;S.batchFilter.query=event.target.value;
 const list=document.getElementById('batch-results-list');if(list)list.innerHTML=batchList(S.executionResults);
});
document.addEventListener('change',event=>{
 const key={'batch-climate':'climate','batch-status':'status','batch-mode':'mode'}[event.target.id];if(!key)return;
 S.batchFilter[key]=event.target.value;document.getElementById('batch-results-list').innerHTML=batchList(S.executionResults);
});
async function batchResultsAction(button){
 if(button.dataset.batchCase!==undefined){S.batchSelected=Number(button.dataset.batchCase);setTimeout(()=>{const p=document.getElementById('batch-detail');p?.focus();p?.scrollIntoView({block:'start'});},0);return true;}
 if(button.dataset.batchTable){S.batchTable=button.dataset.batchTable;S.batchSelected=null;return true;}
 if(button.dataset.batchClimate){S.batchTable='sites';S.batchFilter={query:'',climate:button.dataset.batchClimate,status:'',mode:'controlled'};S.batchSelected=null;return true;}
 switch(button.dataset.action){
 case 'close-batch-detail':{const index=S.batchSelected;S.batchSelected=null;setTimeout(()=>document.getElementById('batch-case-'+index)?.focus(),0);return true;}
 case 'refresh-batch-results':if(await loadBatchResults(S.executionResults.id,false,true))notice('本批结果与复核依据已重新核对。');return true;
 case 'export-batch':{
  const d=S.executionResults,receipt=await chooseBatchExport(d);
  if(receipt && S.executionResults?.dataset_sha256===d.dataset_sha256){
   S.batchExport=receipt;
   await refreshOpenExportHistory('batch',d.id);
   notice('数据包已生成，可下载本次选择的结果。');
  }
  return true;
 }
 }
 return false;
}

const batchExportOptions=new DialogReads(3);
const batchExportSelections=new Map();
const batchSeriesNotes={
 loads:'各理想负荷系统的供暖、制冷显热 · J',
 temperatures:'房间平均空气温度、操作温度 · °C',
 thermal:'热阻 C 态时间占比 · 原值及 %，有记录时含切换次数',
 optical:'A 面朝外占比 · 原值及 %',
 schedules:'作息对象 · 沿用原单位，共用记录只列一次'
};
function batchExportScope(info,pairs){
 const names=new Set(pairs.map(([g,f])=>g+'|'+f));
 const files=[],days=[];
 for(const item of info.cases){
  const matched=item.available.filter(([g,f])=>names.has(g+'|'+f));
  if(!matched.length)continue;
  const daily=matched.some(([g,f])=>g==='loads'&&f==='Daily');
  if(daily&&item.building_daily_issue==='')days.push(item);
  files.push({item,matched,daily});
 }
 return {files,days};
}
function batchExportSelection(info,pairs,scope){
 if(!pairs.length)return '';
 const {files,days}=scope;
 const dayNote=pairs.some(([g,f])=>g==='loads'&&f==='Daily')?
  days.length?`daily.csv 预计含 ${days.length} 个算例的整栋原生逐日显热（kWh），生成时再核对完整性。${files.some(x=>x.daily&&x.item.building_daily_issue)?'其余逐日项仅列系统明细。':''}`:
   '仅系统逐日明细，缺少完整的原生逐日系统配对，不含 daily.csv。':'不含整栋日表。';
 return `<b>${files.length} / ${info.total_cases} 个算例有匹配明细</b>　${dayNote}
  <details><summary>核对文件、算例及所选频率</summary>
   <p>series-index.json 列明细文件、来源摘要和缺项。文件编号从 1 起。共享作息有别名时另附名称对照表。</p>
   ${files.map(({item,matched,daily})=>{
     const label=matched.map(([g,f])=>{
      const count=item.series_counts?.find(([a,b])=>a===g&&b===f)?.[2];
      return info.groups[g]+' · '+rtFreq[f]+(count?' '+count+' 条序列':'');
     }).join('、');
     return `<p><b>case-${String(item.index+1).padStart(3,'0')}.csv · ${esc(item.city)}</b>　${esc(label)}
       ${daily?esc(item.building_daily_issue||'另含整栋原生日表'):''}</p>`;
   }).join('')}
  </details>`;
}
function batchExportRoute(row,item){
 if(!row)return '先选一个算例，再打开该地点的图或变量。';
 const ref=row.evidence;
 const status=esc(row.status_label);
 if(!['passed','reused','review'].includes(row.status))return status+' · 没有可读取的正式结果。';
 const retained=ref?.data_retention?.mode==='summary_retained';
 const hasRef=!!(ref?.batch_id&&ref.result_sha256);
 const chart=hasRef?siteLoadChartButton(row):'';
 const explore=hasRef&&!retained?explorerEntry(ref):'';
 let note='';
 if(!hasRef)note='缺少原结果标识，请刷新本批结果。';
 else if(retained)note='仅保留摘要，不能从摘要还原逐步数据。';
 else if(!chart)note='此项没有可用的整栋冷热图。';
 else if(item?.note)note=item.note;
 else if(item?.building_daily_issue)note=item.building_daily_issue;
 else if(item?.building_daily_issue==='')note='可核对整栋原生日表。若同时有逐步记录，请留意核对提示。';
 else if(item?.available.some(([g,f])=>g==='loads'&&f==='Zone Timestep'))
  note='有系统逐步显热。请在冷热图核对能否汇总到日，月值不能拆成日值。';
 else if(item)note='未检出原生逐日或逐步系统显热。';
 return `<div class="actions">${chart}${explore}</div><small>${status} · ${esc(monthPeriodText(row.period))} · 求解 ${row.step_minutes} min　${esc(note)}</small>`;
}
function batchExportWarnings(receipt){
 return (receipt?.daily_warnings||[]).map(w=>`<p class="warning">原生日表 · 算例 ${w.index+1} · ${esc(w.city)}　${esc(w.warning)}</p>`).join('');
}
function chooseBatchExport(batch){
 const dialog=document.createElement('dialog'),rows=batch.results;
 const request={id:batch.id,expected_dataset_sha256:batch.dataset_sha256};
 const verified=typeof recentBatchReads==='undefined'?null:recentBatchReads.entries.get(batch.id)?.view_token;
 const key=JSON.stringify([batch.id,batch.dataset_sha256,verified]);
 dialog.className='batch-export-dialog';
 dialog.setAttribute('aria-labelledby','batch-export-title');
 dialog.innerHTML=`<header class="viewer-head"><h2 id="batch-export-title">选择数据包内容</h2><button type="button" data-recheck disabled>重新核对</button><button type="button" data-close>关闭</button></header>
  <div class="focused-body">
   <h3>全批次 · ${rows.length} 个算例 · ${esc(monthPeriodText(batch.period))}</h3>
   <p>始终包含基础汇总和核验来源。列表筛选和下方单个算例的选择都不缩小批次包。</p>
   <details><summary>基础文件与单位</summary>
    <p>sites.csv 保留各算例和状态。按实际数据附月度显热、系统显热（kWh）、房间温度（°C）和气候汇总。缺值留空，仅核实面积时列 MJ/m²。</p>
    <p>dataset.json、复核记录、清单和阅读说明随包提供。原始 SQL、气象与模型不随包复制。</p></details>
   <section class="bx-route"><h3>单个算例另存</h3>
    <p>要把逐步记录汇总为整栋日值，请在冷热图核对后选「逐日」导出。要表面热流等原始变量，请在数据探索里选对象和时段。</p>
    <label>单独查看<select data-bx-case>${rows.length>1?'<option value="">请选择算例</option>':''}
     ${rows.map(r=>`<option value="${r.index}">${r.index+1} · ${esc(r.city)} · ${esc(modes[r.mode]||r.mode)} · ${esc(r.status_label)}</option>`).join('')}</select></label>
    <div data-bx-route aria-live="polite"></div></section>
   <h3>批次标准明细 <small>可多选</small></h3>
   <p>按原保存频率导出所选类别的全部匹配对象，覆盖各算例的正式时段。case-*.csv 列对象、变量编号、区间结束时刻、统计方式、原值和原单位，并区分所选批次与取值批次。整栋日表仅取原生逐日记录。</p>
   <div data-choices></div><div data-bx-files></div>
   <p role="alert" class="warning"></p></div>
  <footer class="actions"><span data-bx-total aria-live="polite"></span><button data-build class="primary">仅导出基础汇总</button></footer>`;
 document.body.append(dialog);
 dialog.addEventListener('click',event=>event.stopPropagation());
 const get=s=>dialog.querySelector(s);
 const choices=get('[data-choices]'),run=get('[data-build]'),close=get('[data-close]'),recheck=get('[data-recheck]');
 const picker=get('[data-bx-case]'),body=get('.focused-body'),files=get('[data-bx-files]');
 // The chart resolves its index against the open batch. Do not let a stale
 // selector address a different row if that batch is refreshed underneath.
 const checkRoute=e=>{
  if(!dialog.contains(e.target)||!e.target.closest('[data-site-load],[data-explore]'))return;
  const current=S.executionResults;
  if(current?.id===batch.id&&current.dataset_sha256===batch.dataset_sha256)return;
  e.preventDefault();e.stopImmediatePropagation();
  get('[data-bx-route]').textContent='批次已变化，请关闭并重新打开批次包。';
 };
 window.addEventListener('click',checkRoute,true);
 dialog.addEventListener('close',()=>window.removeEventListener('click',checkRoute,true),{once:true});
 // A recheck replaces the inventory object. Keep choices with the verified batch,
 // including while its next set of available frequencies is still in flight.
 const position=recentCandidate(batchExportSelections,key,{index:picker.value},batchExportOptions.limit);
 picker.value=position.index;
 let inventory,receipt,busy=false;
 const selected=()=>Array.from(choices.querySelectorAll('input:checked'),e=>[e.dataset.group,e.value]);
 const navigate=()=>{
  const row=rows.find(r=>String(r.index)===picker.value);
  get('[data-bx-route]').innerHTML=batchExportRoute(row,inventory?.cases.find(c=>c.index===row?.index));
 };
 picker.onchange=navigate;
 const remember=()=>{
  position.index=picker.value;
  if(inventory)Object.assign(position,{pairs:selected(),scroll:body.scrollTop,expanded:files.querySelector('details')?.open});
 };
 const dismiss=()=>{remember();dialog.close();};
 close.onclick=dismiss;
 dialog.oncancel=e=>{if(busy)e.preventDefault();else remember();};
 const done=new Promise(resolve=>dialog.addEventListener('close',()=>{dialog.remove();resolve(receipt);},{once:true}));
 choices.onchange=()=>{
  const pairs=selected(),n=pairs.length;
  const scope=inventory&&batchExportScope(inventory,pairs);
  files.innerHTML=inventory?batchExportSelection(inventory,pairs,scope):'';
  const daily=pairs.some(([g,f])=>g==='loads'&&f==='Daily');
  const dayText=daily?(scope.days.length?'整栋日表 '+scope.days.length+' 项':'无整栋日表'):'';
  get('[data-bx-total]').innerHTML=n?`全批次 + ${scope.files.length} 个算例的明细 <span>${dayText}</span>`:'全批次 · 仅基础汇总';
  run.textContent=n?'生成所选数据包':'仅导出基础汇总';
 };
 run.onclick=async()=>{
  if(busy)return;
  const selection=selected();
  busy=true;run.disabled=close.disabled=recheck.disabled=true;body.inert=true;
  run.textContent='正在生成数据包…';
  try{
   receipt=await api('/api/batch-export',{...request,selection,inventory_sha256:inventory?.inventory_sha256});
   dismiss();
  }catch(error){
   if(!inventory)choices.textContent='请重新核对可选数据。';
   batchExportOptions.entries.delete(key);
   get('[role="alert"]').textContent=error.message;
   get('[role="alert"]').scrollIntoView({block:'nearest'});
  }finally{
   busy=false;run.disabled=close.disabled=recheck.disabled=false;body.inert=false;
   run.textContent=selection.length?'生成所选数据包':'仅导出基础汇总';
  }
 };
 dialog.showModal();
 function loadOptions(){
  recheck.disabled=true;
  choices.textContent='正在核对已保存的指标和频率…';
  inventory=null;choices.onchange();navigate();
  if(position.pairs?.length){
   run.disabled=true;
   run.textContent='正在核对原选择…';
   get('[data-bx-total]').textContent='全批次 · 正在核对所选明细';
  }
  batchExportOptions.read(key,()=>api('/api/batch-export/options',request)).then(info=>{
   if(!dialog.open||busy)return;
   inventory=info;
   const dailyCount=info.cases.filter(c=>c.building_daily_issue===''&&c.available.some(([g,f])=>g==='loads'&&f==='Daily')).length;
   const row=(key,label)=>{
    const available=info.choices.filter(x=>x.group===key);
    const preferred=key==='loads'&&dailyCount?'Daily':['thermal','optical'].includes(key)?info.frequencies.find(f=>available.some(x=>x.frequency===f)):null;
    return '<fieldset><legend>'+esc(label)+'</legend><small>'+esc(batchSeriesNotes[key])+'</small>'+(available.length?info.frequencies.map(f=>{
     const item=available.find(x=>x.frequency===f);
     return item?`<label><input type="checkbox" data-group="${esc(key)}" value="${esc(f)}"${preferred===f?' checked':''}> ${esc(rtFreq[f])} · ${item.cases}/${info.total_cases}${key==='loads'&&f==='Daily'?(dailyCount?'（整栋日表 '+dailyCount+' 项）':'（仅系统明细）'):''}</label>`:'';
    }).join(''):'<span class="muted">未找到对应的时序记录</span>')+'</fieldset>';
   };
   const missing=info.cases.filter(c=>!c.available.length);
   choices.innerHTML=Object.entries(info.groups).map(([k,v])=>row(k,v)).join('')+
    '<p class="muted">分数为可选算例数 / 全批算例数。逐步文件可能较大。</p>'+
    (missing.length?`<details><summary>有 ${missing.length} 个算例缺少标准明细</summary>${missing.map(c=>'<p>'+esc(c.city)+' · '+esc(c.note||'没有匹配的输出记录')+'</p>').join('')}</details>`:'');
   if(position.pairs){
    const keys=new Set(position.pairs.map(pair=>JSON.stringify(pair)));
    for(const input of choices.querySelectorAll('input[data-group]'))input.checked=keys.has(JSON.stringify([input.dataset.group,input.value]));
    if(selected().length!==keys.size)get('[role="alert"]').textContent='部分明细已不可选，请检查本次选择。';
   }
   navigate();choices.onchange();
   if(position.expanded&&files.querySelector('details'))files.querySelector('details').open=true;
   if(position.scroll!=null)body.scrollTop=position.scroll;
  }).catch(error=>{
   if(dialog.open&&!busy){
    choices.textContent='可选数据读取失败。'+error.message+' 可重新核对。';
    choices.onchange();
   }
  }).finally(()=>{if(!busy)run.disabled=recheck.disabled=false;});
 }
 recheck.onclick=()=>{
  if(busy)return;
  remember();
  get('[role="alert"]').textContent='';
  batchExportOptions.entries.delete(key);loadOptions();
 };
 loadOptions();
 return done;
}
