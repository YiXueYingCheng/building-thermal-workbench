'use strict';
const outputResolutionOptions=[['monthly_period_v1','逐月（默认）'],['timeseries_daily_v1','逐天'],['timeseries_hourly_v1','逐时'],['timeseries_timestep_v1','逐步（不超过 31 天）'],['envelope_probes_v1','整栋详细记录（逐步，最多 31 天）']];
function locationChartHint(mode,contract){
 if(!mode)return '选定原算例后，按该算例的工况核对冷热图。';
 if(!['controlled','both'].includes(mode))return '仅自然室温工况，无冷热需求图。';
 const scope=mode==='both'?'仅温控算例有冷热需求图。':'';
 if(['timeseries_daily_v1','daily_sensible_reference_v1'].includes(contract))
  return scope+'可查看逐日曲线和月度汇总。';
 if(['timeseries_timestep_v1','envelope_probes_v1','variables'].includes(contract))
  return scope+'可看月度汇总。整栋逐步显热记录完整且通过核对时，地点行的「查看冷热图」可按日汇总。';
 return scope+'可看月度汇总。要画逐日图，可直接选逐天保存，或保存完整的逐步显热记录供核对。';
}
function wallChartPreview(m,step,days){
 const {config,layers}=probeSettings(),ui=m.wallEditor;
 const building=S.record.factors.building.id;
 const wall=(ui?.building===building&&ui.wall)||configuredWalls()[0];
 const point=config.points.find(p=>p.wall===wall);
 const frequency=config.points.length?config.frequency:ui?.frequency||config.frequency;
 const hourly=frequency==='Hourly',rate=hourly?'逐时':'每 '+step+' 分钟';
 const count=days*(hourly?24:1440/step);
 let note,action='查看或调整测点',target='wall';
 if(S.saved.factors.building.id!==building){
   note='先保存当前建筑，再选择它的测点。';action=null;
 }else if(config.points.length&&config.building_id!==building){
   note='已登记的测点属于另一栋建筑。请先移除旧测点。';action='核对测点';target='summary';
 }else if(ui?.geometry&&!probeSurfaces(ui.geometry).length){
   note='当前建筑没有可选的外墙或屋面。';action=null;
 }else if(days>31&&!hourly){
   note='逐步测点限 31 天。保留当前时段可选逐时测点。';action='调整测点频率';target='frequency';
 }else if(point?.fields.length){
   note='已选'+point.fields.map(f=>wallMetrics[f]).join('、')+'，每条预计 '+count.toLocaleString('zh-CN')+' 个读数。'+
     (point.fields.includes('inward')?'内表面导热流密度单位为 W/m²，正值传向相邻热区。':'');
 }else{
   note='按需选择表面温度、内表面导热流密度或相邻房间室温。';action='选择测点';
 }
 const button=action&&!inputFlowWindow?.design?'<button type="button" data-chart-probe="'+target+'"'+(m.pending||m.recovering?' disabled':'')+'>'+esc(readonly()?'查看墙面测点':action)+'</button>':'';
 const selectedWalls=configuredWalls();
 const list=selectedWalls.length?'<details data-chart-points'+(m.chartPointsOpen?' open':'')+'><summary>已选测点 · '+selectedWalls.length+' 个表面</summary><ul>'+selectedWalls.map(w=>{
   const fields=(config.points.find(p=>p.wall===w)?.fields||[]).map(f=>wallMetrics[f]);
   const parts=fields.length?[fields.join('、')+'（'+(config.frequency==='Timestep'?'每 '+step+' 分钟':'逐时')+'）']:[];
   for(const layer of layers.filter(p=>p.wall===w)){
     const row=probeLayers(w).layers.find(l=>l.index===layer.layer)?.row;
     parts.push(row&&row.sha256===layer.sha256?'第 '+layer.layer+' 层 '+row.name+' 两侧温度（每 '+step+' 分钟）':'第 '+layer.layer+' 层需重新核对材料版本');
   }
   return '<li><strong>'+esc(w)+'</strong> · '+esc(parts.join('；'))+'</li>';
 }).join('')+'</ul></details>':'';
 return '<div class="chart-preview-wall"><div><strong>'+esc((wall||'表面与房间测点')+' · '+rate)+'</strong><p>'+esc(note)+'</p></div>'+button+'</div>'+list;
}
function variableWindow(days,step,period){
 const valid=Number.isInteger(step)&&step>0&&60%step===0&&Number.isInteger(days)&&days>0;
 if(!valid)return {limit:true,month:false,summary:'请核对原算例时段和求解步长。'};
 const steps=days*1440/step;
 const maxDays=Math.min(7,Math.floor(4320*step/1440));
 const wholeMonth=Array.isArray(period)&&period.length===4&&period.every(Number.isInteger)&&
   period[0]>=1&&period[0]<=12&&period[0]===period[2]&&period[1]===1&&period[3]===days&&
   days===new Date(Date.UTC(2025,period[0],0)).getUTCDate();
 const month=step===5&&wholeMonth;
 const limit=days>maxDays&&!month;
 const summary=month?period[0]+' 月整月 · 每 5 分钟，共 '+steps.toLocaleString('zh-CN')+' 步。':
  '每 '+step+' 分钟的短例最多 '+maxDays+' 天，本次 '+days+' 天、'+steps.toLocaleString('zh-CN')+' 步。';
 return {limit,month,wholeMonth,maxDays,summary:summary+(limit?'整月需每 5 分钟、当月 1 日至月末。':'')};
}
const recordTiers=[
 ['compact','精简记录','月度汇总与已有测点'],
 ['custom','自定义记录','自选频率与测点'],
 ['detail','整栋详细','逐步记录表面与热区'],
 ['full','全量记录','算后探索更多变量']
];
function recordScope(m){
 const period=S.record.factors.scope.period;
 const step=typeof ThermalFlow!=='undefined'?ThermalFlow.stepMinutes(m):S.record.numerics.step_minutes;
 const d=(mo,day)=>Date.UTC(2025,mo-1,day),days=(d(period[2],period[3])-d(period[0],period[1]))/86400000+1;
 const steps=days*1440/step;
 const contract=m.outputContract||m.prepared?.output_contract||'monthly_period_v1';
 const full=variableWindow(days,step,period);
 const active=m.recordingTier==='full'?'full':contract==='envelope_probes_v1'?'detail':
  (m.recordingTier==='custom'||contract!=='monthly_period_v1')?'custom':'compact';
 const source=S.dirty||!m.recordBatch?null:m.recordReference;
 const data=source?.result;
 const limit=full.limit||!!data?.blocked;
 return {period,days,steps,step,contract,active,source,data,full,limit};
}
function selectRecording(m,tier,value){
 if(!m||m.pending||m.recovering||!recordTiers.some(([id])=>id===tier))return;
 const s=recordScope(m);
 if(tier==='detail'&&s.days>31||tier==='full'&&s.limit)return;
 if(tier==='custom'){
  value=value||m.customRate||(s.active==='custom'?s.contract:'timeseries_daily_v1');
  if(value==='timeseries_timestep_v1'&&s.days>31)value='timeseries_daily_v1';
  if(!outputResolutionOptions.slice(0,4).some(([c])=>c===value))return;
  m.customRate=value;
 }
 m.recordingTier=tier;
 // Full recording is always a separate, source-bound flow. No substitution of a regular contract.
 if(tier!=='full'){
  const next=tier==='detail'?'envelope_probes_v1':tier==='custom'?value:'monthly_period_v1';
  if(next!==s.contract){
   m.prepared=null;
   if(m.job?.kind==='prepare')m.job=null;
   m.message='已切换范围，原预算保留。提交前需重备清单。';
  }
  m.outputContract=next;
 }
 if(typeof ThermalFlow!=='undefined')ThermalFlow.tier(m,tier);
 renderInputFlow();
}
function recordingHistory(m){
 const a=S.planActivity;
 return !S.dirty&&a?.record_id===m.id&&a.revision===m.revision?a.batches.filter(b=>b.counts.passed||b.counts.reused):[];
}
function recordingLoad(m,retry=false){
 if(S.dirty||!inputFlowCurrent(m))return;
 const batches=recordingHistory(m);
 const b=batches.find(b=>b.id===m.recordBatch);
 if(!b){m.recordReference=null;return;}
 const index=b.case_count===1?0:m.recordIndex;
 if(!Number.isInteger(index)||index<0||index>=b.case_count){m.recordReference=null;return;}
 const key=new URLSearchParams({record:m.id,revision:m.revision,batch:b.id,index}).toString();
 if(m.recordReference?.key===key&&(!retry||m.recordReference.busy))return;
 const entry=m.recordReference={key,busy:true};
 const step=S.saved.numerics.step_minutes,period=JSON.stringify(S.saved.factors.scope.period);
 api('/api/recording-reference?'+key).then(data=>{
  if(data.source.batch!==b.id||data.source.index!==index||data.step!==step||
     JSON.stringify(data.period)!==period)throw Error('来源或时段已改变，请重新核对。');
  entry.result=data;
 }).catch(error=>entry.error=error.message).finally(()=>{
  entry.busy=false;
  if(m===inputFlowWindow?.model&&m.recordReference===entry)refreshRecording(m);
 });
}
function refreshRecording(m){
 const d=inputFlowDialog(),focus=d.contains(document.activeElement)?document.activeElement:null;
 const id=focus?.dataset.recordTier,field=focus?.id,restore=focus?.matches('[data-rec-rate]')?'[data-rec-rate]:checked':focus?.matches('[data-rec-probe-rate]')?'[data-rec-probe-rate]':focus?.matches('.rec-edit')?'.rec-edit':'';
 renderInputFlow();
 const target=id?d.querySelector('[data-record-tier="'+id+'"]'):field?document.getElementById(field):restore?d.querySelector(restore):null;
 if(target&&d.contains(target))target.focus({preventScroll:true});
}
function recordingSourcePicker(m){
 if(S.dirty)return '保存修改后可按新版本查找样本。';
 const batches=recordingHistory(m);
 if(!batches.length)return S.planActivityError?'版本记录读取失败。<button data-input-flow="reload-scope">重试</button>':
  S.planActivity?'该版本暂无可用的原批次。':'正在读取本版本的批次…';
 const b=batches.find(x=>x.id===m.recordBatch);
 const list='<label>原批次 <select id="record-batch"><option value="">选择批次</option>'+batches.map(x=>`<option value="${esc(x.id)}"${x===b?' selected':''}>${esc(readableTime(x.created))} · ${esc(x.id.slice(-8))}</option>`).join('')+'</select></label>';
 const index=b?.case_count>1?`<label>算例 <select id="record-index"><option value="">请选择</option>${Array.from({length:b.case_count},(_,i)=>`<option value="${i}"${m.recordIndex===i?' selected':''}>第 ${i+1} 项</option>`).join('')}</select></label>`:'';
 const entry=b&&m.recordReference;
 const tail=entry?.busy?'核对原件中，可收起':entry?.error?esc(entry.error):
  entry?.result?esc(entry.result.city)+' · '+(entry.result.mode==='controlled'?'温控':'自然室温'):b?'请选择算例':
  '选一项已算结果，可核对原件。31 天内的短例可查表面与相邻热区已有数据。';
 return `${list} ${index} <span>${tail}</span> ${entry&&!entry.busy?'<button data-input-flow="reload-scope">'+(entry.error?'重试':'重新核对')+'</button>':''}`;
}
function recIcon(kind){
 const path=kind==='rate'?'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>':
  '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/>';
 return '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">'+path+'</svg>';
}
function recordingFrequency(s,locked){
 const {period,days,step,steps,contract,active}=s;
 const detailed=active==='detail',full=active==='full';
 const monthly=contract==='monthly_period_v1';
 const n=contract==='timeseries_daily_v1'?days:contract==='timeseries_hourly_v1'?days*24:monthly?period[2]-period[0]+1:steps;
 const title=`<h4 id="rec-rate-title">${recIcon('rate')}主结果保存频率</h4>`;
 if(full||detailed)return `<div class="rec-frequency">${title}<strong>逐步 · 每 ${step} 分钟</strong>
  <p>每条 ${steps.toLocaleString('zh-CN')} 个读数，保留原有汇总。</p></div>`;
 const choices=outputResolutionOptions.slice(0,4).map(([key],i)=>{
  const unavailable=i===3&&days>31;
  return `<label><input type="radio" name="rec-rate" data-rec-rate value="${key}"${key===contract?' checked':''}${locked||unavailable?' disabled':''}><span>${['逐月','逐天','逐时','逐步'][i]}</span></label>`;
 }).join('');
 const note=days>31?'逐步限 31 天以内。':contract==='timeseries_timestep_v1'?'每 '+step+' 分钟保存。':active==='compact'?'改选频率会进入自定义。':'测点频率独立设置。';
 return `<div class="rec-frequency">${title}
  <div id="output-resolution" role="radiogroup" aria-labelledby="rec-rate-title" aria-describedby="rec-rate-notice">${choices}</div>
  <p id="rec-rate-notice">每条 <b>${n.toLocaleString('zh-CN')}</b> 个${monthly?'月度':''}读数。${note}</p></div>`;
}
function recordingProbes(m,s,locked){
 const {config,layers}=probeSettings(),{active,step,steps,days}=s;
 const ui=m.wallEditor;
 const full=active==='full',detail=active==='detail';
 const title=`<h4>${recIcon('point')}${!full&&ThermalFlow.active(m)?'方案固定测点':'测点设置'}</h4>`;
 if(full)return `<div class="rec-points">${title}<strong>按模型的可用变量记录</strong>
  <p>先查已有结果。表计和材料剩余潜热不在此范围内。</p></div>`;
 const walls=configuredWalls(),first=walls[0],point=config.points.find(p=>p.wall===first);
 const building=S.record.factors.building.id;
 const mismatch=config.points.length&&config.building_id!==building;
 const choice=walls.length?'调整测点':'添加测点';
 const target=mismatch?'summary':'wall';
 const action=inputFlowWindow?.design?'':`<button type="button" class="rec-edit" data-chart-probe="${target}" aria-expanded="${!!ui?.open}"${locked?' disabled':''}>${readonly()?'查看测点':choice}</button>`;
 let desc='';
 if(mismatch)desc='<p class="warning">已有测点属于其他建筑，请先核对。</p>';
 else if(!first)desc='<p>'+(detail?'已包含室外墙面、屋面和各热区，可另选材料层。':ThermalFlow.active(m)?'想长期跟踪某一项或材料层，在这里添加。仅这一次要看四项，可在 02 选「屋面与外墙」。':'可选外墙、屋面、相邻房间或材料层。')+'</p>';
 else{
  const kinds=s.data?.surface_kinds||{};
  const type=ui?.geometry?.roofs?.some(r=>r.id===first)?'Roof':ui?.geometry?.walls?.some(r=>r.id===first)?'Wall':kinds[first];
  const obj=({Roof:'屋面 ',Wall:'外墙 '}[type]||'')+first;
  const fields=(point?.fields||[]).map(f=>wallMetrics[f]);
  const strata=layers.filter(r=>r.wall===first);
  const readings=config.frequency==='Hourly'?days*24:steps;
  const select=`<select aria-label="表面与房间测点保存频率" data-rec-probe-rate${readonly()||locked||inputFlowWindow?.design?' disabled':''}>
    <option value="Hourly"${config.frequency==='Hourly'?' selected':''}>逐时</option>
    <option value="Timestep"${config.frequency==='Timestep'?' selected':''}${days>31?' disabled':''}>每 ${step} 分钟</option></select>`;
  desc=`<div class="rec-target"><b>${esc(obj)}</b>${point?.zone?'<span>相邻热区 '+esc(point.zone)+'</span>':''}
    ${walls.length>1?'<span>等 '+walls.length+' 个表面</span>':''}</div>
    ${fields.length?'<p class="rec-fields">'+esc(fields.join('、'))+'</p>':''}
    ${config.points.length?`<div class="rec-point-rate">测点保存频率 ${select} <span>每条 <b>${readings.toLocaleString('zh-CN')}</b> 个读数</span></div>`:''}
    ${strata.length?'<p>'+esc(strata.map(l=>'第 '+l.layer+' 层').join('、'))+'两侧温度 · 每 '+step+' 分钟</p>':layers.length?'<p>另选 '+layers.length+' 个材料层 · 每 '+step+' 分钟</p>':''}
    ${days>31&&config.points.length&&config.frequency==='Timestep'?'<p class="warning">逐步测点限 31 天。请改为逐时或缩短时段。</p>':''}`;
 }
 return `<div class="rec-points"><div class="rec-point-head">${title}${action}</div>${desc}</div>`;
}
function recordingTiming(data,count){
 if(!Number.isInteger(count)||!Number.isInteger(data?.envelope)||count<=data.detail)return null;
 const pair=data.related_timings,dev=data.development_timings;
 const a=pair?.compact??dev?.compact.median,b=pair?.envelope??dev?.envelope.median;
 if(![a,b].every(v=>Number.isFinite(v)&&v>0))return null;
 const larger=count>data.envelope;
 const enough=Math.max(a,b)<=Math.min(a,b)*2;
 const high=data.resources?.variables;
 const near=!larger||(data.full>=count&&high?.method==='measured'&&Number.isFinite(high.elapsed_seconds)&&high.elapsed_seconds>0);
 const seconds=Math.max(a,b);
 const scale=seconds<1?'不到一秒':seconds<10?'几秒':seconds<60?'几十秒':seconds<600?'几分钟':seconds<3600?'几十分钟':'小时级';
 const note=larger?'本档读数多于整栋详细，用时可能更久。':'';
 const explanation=pair?`同机试跑 · 精简 ${a.toFixed(2)} 秒，整栋详细 ${b.toFixed(2)} 秒。当前频率未实测。${note}`:
  `仅有开发机记录，当前频率未实测。设备和负载不同，实际用时会变。${note}`;
 return {scale:enough&&near?(larger&&seconds<10?'秒级':scale):'仅供对照',explanation,local:!!pair};
}
function recordingEvidence(data){
 const dev=data?.development_timings;
 if(!dev)return '';
 const line=(tag,t)=>`<p><strong>${tag}</strong> · ${t.n} 次，用时 ${t.low.toFixed(2)}–${t.high.toFixed(2)} 秒，中位数 ${t.median.toFixed(2)} 秒。</p>`;
 return `<details data-rec-history><summary>开发试跑记录 · ${dev.compact.n+dev.envelope.n} 次</summary>
  ${line('精简',dev.compact)}${line('整栋详细',dev.envelope)}
  <p>同一模型、气象、时段与步长。这里统计平台计时的单次运行时间，不含排队和结果核验。设备与负载会影响耗时。历史范围不能当作本次用时上下限，也不用于派发。</p>
 </details>`;
}
function recordingStats(s){
 const {data,active,contract,days,step,steps,period}=s;
 if(active==='full'&&(s.limit||data?.derived||data?.note))return '';
 const key=active==='full'?'variables':contract;
 const cost=data?.resources?.[key];
 const name={measured:'同条件实测',sample:'校准样本',original:'原批次实测',interpolated:'样本内插值'}[cost?.method];
 const has=v=>typeof v==='number'&&Number.isFinite(v)&&v>0;
 const fmt=n=>Number(n).toLocaleString('zh-CN');
 const freq={timeseries_daily_v1:['Daily',days],timeseries_hourly_v1:['Hourly',days*24],timeseries_timestep_v1:['Zone Timestep',steps]}[key];
 const extra=freq&&data?.additional?.[freq[0]];
 const base=data?.detail;
 const count=key==='variables'?data?.full:key==='envelope_probes_v1'?data?.envelope:
  data?.contract===key?base:Number.isInteger(extra)&&Number.isInteger(base)?base+extra*freq[1]:null;
 const first=['预计明细读数',Number.isInteger(count)?fmt(count)+' 个':s.source?.busy?'核对中':'待核对'];
 const change=Number.isInteger(base)&&Number.isInteger(count)&&count>base?' 比原批次多 '+fmt(count-base)+' 个。':'';
 const wait=s.source?.busy?'核对中':'待估算';
 const history=active==='custom'&&freq&&!has(cost?.elapsed_seconds)?recordingTiming(data,count):null;
 const part=(label,value)=>`<div><span>${label}</span><strong${value===wait||value==='待核对'?' class="rec-unknown"':''}>${value}</strong></div>`;
 const parts=[first,[history?(history.local?'运行用时 · 粗估':'用时 · 开发机参考'):'运行用时',has(cost?.elapsed_seconds)?cost.elapsed_seconds.toFixed(2)+' 秒':history?.scale||wait],
  ['运行目录',has(cost?.run_bytes)?(cost.run_bytes/1048576).toFixed(2)+' MiB':wait],
  [cost?.method==='interpolated'?'样本峰值内存':'峰值驻留内存',has(cost?.peak_gib)?cost.peak_gib.toFixed(3)+' GiB':wait]];
 const caption=history?.explanation||(name?name+' · 单算例参考，不含排队和核验。':s.source?.busy?'正在核对同条件记录。':S.dirty?'保存新版本后可重新核对。':!data?'请先选择并核对原例。':'缺少同条件样本，暂不估计资源用量。');
 return `<section class="rec-cost" aria-label="用时与资源参考"><h4>用时与资源参考</h4>
  <div class="rec-stats" aria-live="polite">${parts.map(p=>part(...p)).join('')}</div>
  <p class="rec-basis">${esc(caption)}</p>
  <div class="rec-source">明细含测点，不含月度和全期汇总。${change}${key==='variables'&&data?.full_merged?' 原库写入 '+fmt(data.full_raw)+' 个逐步读数，'+fmt(data.full_merged)+' 条等值序列已合并。资源按原库统计。':''}</div>${recordingEvidence(data)}</section>`;
}
function recordFullLink(s){
 const ref=s.data?.source;
 if(!ref||s.limit||s.data.derived||s.data.note||s.source?.busy)return '';
 return '/?'+new URLSearchParams({panel:'case',section:'result',batch:ref.batch,index:ref.index,sha:ref.sha256,compareOutputs:1,tier:'variables'});
}
function recordingAction(m){
 const s=recordScope(m);
 if(s.active!=='full')return '';
 const url=recordFullLink(s);
 return url?`<a class="rec-go" href="${esc(url)}" target="_blank" rel="noopener">核对并查看全量记录 ↗</a>`:
  '<button data-input-flow="use-compact">返回精简记录</button>';
}
function recordingChecks(s){
 const r=s.data,c=r?.full_check,g=c?.geometry;
 const badSize=g&&Object.values(g).some(v=>!v.ok);
 const badTime=s.full.limit||c?.window==='blocked';
 const badOutput=!!c?.output;
 const saved=r?.retention?.state==='saved',held=r?.retention?.state==='held';
 const title=badSize?'规模受限，缩短时段也无效':badOutput?'原输出不兼容':badTime?'时段不符合要求':
  r?.derived?'请选未派生的原批次':r?.blocked?'原件核对未通过':r?.note?'依据待核':
  saved?'已有全量结果，可核对复用':held?'已有暂存结果，可核对保留':
  s.source?.busy?'正在核对原件':s.source?.error?'读取失败，请重试':r?'范围符合，资源待核':'选择原例后核对';
 const period=s.period,span=period[0]+' 月 '+period[1]+' 日'+(s.days===1?'':'至 '+period[2]+' 月 '+period[3]+' 日');
 const {wholeMonth,maxDays}=s.full;
 const correction=[!wholeMonth?'须覆盖同月 1 日至月末':'',s.step!==5?'步长须为 5 分钟':''].filter(Boolean).join('，');
 const when=!maxDays?s.full.summary:badTime?`短例最多 ${maxDays} 天。整月${correction||'须重新核对'}。不能截取原结果。`:
  s.full.month?'完整自然月，时段符合。':'短例时段符合。';
 const status=s.source?.busy?'核对中':'待核';
 const reason=r?.derived?'派生记录不能再作原例。':c?.source_error||r?.note||(!c&&r?.blocked)||
  (s.source?.error?'请重试或重新选择原件。':badSize?'保留该模型可选其他档。要用全量，请换符合规模的模型。':
  badOutput?(c.hourly_probe?'请另选不含逐时测点的兼容原例。原测点和频率保持不变。':
   '可选逐月、逐步或整栋详细的原批次。调整下方频率只影响新计算，原输出保持不变。'):
  badTime?'请另选符合要求的短例或整月原例。':
  !r?(S.dirty?'先保存当前修改。':s.source?.busy?'关闭后可回来查看。':'请选择同版已核验的原算例。'):
  saved?(r.full_merged?'可直接查看，已合并 '+r.full_merged+' 条逐值相同的序列。原编号均可查。':'复核原件后可直接查看，无需重算。'):held?'核对后可直接保留。':
  s.active!=='full'?'选「全量记录」后核对复用与资源。':'若需校准，须另行确认两次串行试跑。');
 const metric=(key,name)=>{
  const v=g[key];
  return `<span class="rec-measure${v.ok?'':' rec-exceeded'}">${name} <b>${esc(v.count)} / ${esc(v.limit)}</b> ${v.ok?'未超':v.count===0?'缺失':'超限'}</span>`;
 };
 const geometry=g?metric('zones','热区')+metric('surfaces','建筑面')+metric('windows','窗面'):
  status+' · 最多 8 个热区，建筑面和窗面各 60 面。';
 const contract=outputResolutionOptions.find(([key])=>key===r?.contract);
 const main=contract?'主输出'+contract[1].replace('（默认）',''):r?.contract==='daily_sensible_reference_v1'?'逐日参考':'原输出类型待核';
 const output=!c||!c.dictionary?status:main+(c.output?'，'+c.output:
  r?.contract==='timeseries_timestep_v1'?'。逐步原值、月度和全期汇总均会核对。':'，类型符合。');
 const resources=s.limit||r?.derived?'原例受限，未评估全量资源。':r?.note?'依据待核，请重新核对。':
  saved?'已登记，复用前再核对原件。':held?'已有校准试跑结果。':
  r?.resources?.variables?'已有同机样本，仍需资源预检。':r?'待核 · 缺少同条件全量样本。':status;
 return {title,html:`<section class="rec-checks" aria-label="全量记录条件">
  <div class="rec-check-head" role="status"><strong>全量记录 · ${esc(title)}</strong><span>${esc(reason)}</span></div>
  <div class="rec-check-list">
   <div><b>时段</b><p>${esc(span)} · ${s.step} 分钟 · ${esc(when)}</p></div>
   <div><b title="实际数量 / 上限">规模</b><p>${geometry}</p></div>
   <div><b>原输出</b><p>${esc(output)}</p></div>
   <div><b>资源</b><p>${esc(resources)}</p></div>
  </div></section>`};
}
function outputResolutionMarkup(m,editor=''){
 const s=recordScope(m),{active,days,step,contract,steps,period,data}=s;
 const noChange=m.pending||m.recovering;
 const detailed=active==='detail',isFull=active==='full';
 const check=recordingChecks(s);
 const cards=recordTiers.map(([id,title,desc])=>{
  const locked=id==='detail'&&days>31||id==='full'&&s.limit;
  const clue=id==='full'?check.title:locked?'最多 31 天，请缩短时段。':desc;
  return `<label class="rec-card${locked?' rec-locked':''}"><input type="radio" name="record-tier" data-record-tier="${id}" value="${id}"${active===id?' checked':''}${noChange||locked?' disabled':''}><span>${title}</span><small>${esc(clue)}</small></label>`;
 }).join('');
 const mode=isFull?data?.mode:typeof ThermalFlow!=='undefined'?ThermalFlow.runMode(m):S.record.factors.condition.operation.mode;
 const loads=['controlled','both'].includes(mode);
 const frequency=contract==='timeseries_daily_v1'?'逐日':contract==='timeseries_hourly_v1'?'逐时':contract==='monthly_period_v1'?'逐月':'每 '+step+' 分钟';
 const n=contract==='timeseries_daily_v1'?days:contract==='timeseries_hourly_v1'?days*24:contract==='monthly_period_v1'?period[2]-period[0]+1:steps;
 const charts=isFull?'可按对象查屋面、室温、透窗日照等曲线，具体以当前模型实际输出目录为准。不能还原步内瞬时值或推算剩余潜热。':
  detailed?'可逐步查看室外墙面和屋面的内外表面温度、内表面导热流密度与各热区气温。'+(loads?'温控理想系统还记录逐步显热冷热需求。':'')+'材料层内部仍需另选。':
  '房间室温'+frequency+'保存，每条预计 '+n.toLocaleString('zh-CN')+' 个读数。另存月度和时段汇总。';
 const note=isFull?`
   ${s.full.month&&!s.limit&&!data?.derived&&!data?.note&&!data?.retention?'<p class="rec-month">首次校准需在工作区额外留出 3 GiB。两次串行试跑需确认，全量结果核对通过可直接保留。</p>':''}
   <p>短例最多 7 天、4,320 步，完整自然月仅支持每 5 分钟。仅保存核验通过的非表计变量。</p>
   <details data-rec-meter><summary>高级选项 · 表计试验</summary><p>${days>3||steps>2160?'当前时段超出表计试验范围。':''}普通表计与累计表计需要独立字典和收支核对，限 3 天、2,160 步。当前仅可核对范围，未开放随全量提交。</p></details>`:
   '';
 const daily=['timeseries_daily_v1','daily_sensible_reference_v1'].includes(contract)&&!isFull;
 const heat=locationChartHint(mode,isFull?'variables':contract);
 return `<section class="recording-panel" aria-labelledby="rec-title"><div class="rec-top"><h3 id="rec-title">保存哪些数据</h3><span>${days} 天 · 每 ${step} 分钟求解 · ${steps.toLocaleString('zh-CN')} 步</span></div>
 <div class="rec-cards" role="radiogroup" aria-labelledby="rec-title">${cards}</div>
 <div class="rec-evidence">${recordingSourcePicker(m)}</div>
 ${data?.observation_surfaces?.length && data.step===step && JSON.stringify(data.period)===JSON.stringify(period)
    && data.source.batch===m.recordBatch && typeof observationCheck==='function'
    ?observationCheck(data,data.observation_surfaces,[],contract):''}
 ${isFull||s.limit||s.source?check.html:''}
 <div class="rec-config">${recordingFrequency(s,noChange)}${recordingProbes(m,s,noChange)}</div>
 ${note}${editor}
 ${ThermalFlow.stats(m,s)}
 <section class="rec-charts" aria-label="本次出图预览"><h4>这次能画哪些图？</h4>
 <div class="rec-chart-grid">
 <div><strong>${isFull?'算后数据探索':detailed?'整栋围护结构与房间':'房间室温'}</strong><p>${charts}</p></div>
 <div><strong>整栋建筑 · 冷热需求</strong><p id="output-resolution-hint">${heat}</p>
 ${loads&&detailed?'<p class="rec-caution">切换后仅保留自选测点，不再自动记录全楼表面、各热区及冷热需求的逐步曲线。</p>':''}
 ${loads&&!daily&&!isFull&&!inputFlowWindow?.design?'<button type="button" data-input-flow="choose-daily"'+(noChange?' disabled':'')+'>'+(detailed?'切换至自定义逐天记录':'改为逐天保存')+'</button>':''}</div>
 </div>
 ${!isFull&&!detailed&&configuredWalls().length?wallChartPreview(m,step,days):''}</section></section>`;
}
document.addEventListener('change',e=>{
 const el=e.target,m=inputFlowWindow?.model;
 if(!m||!el.closest('#input-workflow-dialog'))return;
 if(el.id==='record-batch'||el.id==='record-index'){
  if(el.id==='record-batch'){m.recordBatch=el.value;m.recordIndex=null;}
  else m.recordIndex=el.value===''?null:Number(el.value);
  recordingLoad(m);refreshRecording(m);return;
 }
 if(el.hasAttribute('data-rec-rate'))selectRecording(m,'custom',el.value);
 else if(el.dataset.recordTier)selectRecording(m,el.dataset.recordTier);
 else return;
 const d=inputFlowDialog();
 (d.querySelector(el.hasAttribute('data-rec-rate')?'[data-rec-rate]:checked':'[data-record-tier]:checked'))?.focus({preventScroll:true});
});
function outputResolutionSummary(p){
 const d=p?.output_detail;if(!d)return '';
 const modes=new Set(p.cases?.map(c=>c.mode));
 const mode=modes.has('controlled')&&modes.size>1?'both':p.cases?.[0]?.mode;
 const loadChart=mode?'<p>地点冷热图 · '+locationChartHint(mode,p.envelope_detail?'envelope_probes_v1':p.output_contract)+'</p>':'';
 if(p.envelope_detail)return `<div class="well"><strong>整栋详细记录 · 每 ${p.cases[0].step_minutes} 分钟</strong><p>全批外墙、屋面、热区和适用的冷热指标共 ${p.envelope_detail.series.toLocaleString()} 条序列，${p.envelope_detail.readings.toLocaleString()} 个读数。另保留月度和时段汇总。</p>${loadChart}</div>`;
 const b=p.observation_followup;
 if(b){
   const period=p.cases[0].period,when=switchStamp(period,b.offset).join(' ');
   const points=(1+(Date.UTC(2025,period[2]-1,period[3])-Date.UTC(2025,period[0]-1,period[1]))/86400000)*1440/b.step;
   return '<div class="well"><strong>测点补录 · '+esc(b.wall)+' · '+esc(b.zone)+'</strong><p>'+b.fields.map(f=>esc(probeLabels[f])).join('、')+'，每 '+b.step+' 分钟保存一次，每项 '+points.toLocaleString()+' 个时间点。</p><p class="muted">原输出频率为'+esc(d.label)+'。打开新批次的墙面测点，可回到 '+when+' 的切换。原批次 '+esc(b.source.batch.slice(-8))+'。</p></div>';
 }

 return `<div class="well"><strong>保存频率：${esc(d.label)}</strong>${loadChart}<p>每个主输出项 ${d.points_per_series.toLocaleString()} 个时间点；${esc(d.note)}</p><p class="muted">不同输出频率使用各自的历史空间预算；没有同类样本时不沿用月度结果估算。</p></div>`;
}

function outputResolutionLabel(contract){return outputResolutionOptions.find(r=>r[0]===contract)?.[1]||(contract==='daily_sensible_reference_v1'?'逐日参考':'月度');}
