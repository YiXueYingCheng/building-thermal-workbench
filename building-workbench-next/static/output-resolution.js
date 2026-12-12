'use strict';
const outputResolutionOptions=[['monthly_period_v1','逐月（默认）'],['timeseries_daily_v1','逐天'],['timeseries_hourly_v1','逐时'],['timeseries_timestep_v1','逐步（不超过 31 天）']];
function locationChartHint(hasLoads,contract){
 if(!hasLoads)return '本次只算自然室温，地点行没有供暖、制冷需求图。';
 if(contract==='timeseries_daily_v1'||contract==='daily_sensible_reference_v1')return '计算完成后，在地点行点「查看冷热图」，可看整栋建筑每天的供暖和制冷，也可切换到月度汇总。';
 return '地点行可查看已保存的月度冷热需求。要画整栋建筑的逐日冷热需求图，请选择「逐天」。';
}
function wallChartPreview(m,step,days){
 const {config,layers}=probeSettings(),ui=m.wallEditor;
 const building=S.record.factors.building.id;
 const wall=(ui?.building===building&&ui.wall)||configuredWalls()[0];
 const point=config.points.find(p=>p.wall===wall),hasFlux=point?.fields.includes('inward');
 const frequency=config.points.length?config.frequency:ui?.frequency||config.frequency;
 const roof=ui?.geometry?.roofs?.some(surface=>surface.id===wall);
 const perStep=frequency==='Timestep'||(frequency==='Hourly'&&step===60);
 let note,action,target;
 if(S.saved.factors.building.id!==building){
   note='先保存当前建筑，再选择它的测点。';
 }else if(config.points.length&&config.building_id!==building){
   note='已登记的测点属于另一栋建筑。请先移除旧测点。';action='核对墙面测点';target='summary';
 }else if(ui?.geometry&&!probeSurfaces(ui.geometry).length){
   note='当前建筑没有可选的外墙或屋面。';
 }else if(days>31&&(step<60||frequency==='Timestep')){
   note='当前时段超过 31 天。要按求解步长记录，请先缩短计算时段；保留此时段可选逐时测点。';action='查看墙面测点';target='wall';
 }else if(!hasFlux){
   const missing=[...(!wall?['选一面外墙或屋面']:[]),'勾选「内表面导热」',...(!perStep?['将「墙面与房间」从逐时改为每 '+step+' 分钟']:[])];
   note='还需'+missing.join('，')+'。';action=wall?'去勾选内表面导热':'去选墙和测量项';target=wall?'inward':'wall';
 }else if(!perStep){
   note='已选内表面导热，目前逐时保存。要看每 '+step+' 分钟的波动，只需调整墙面测点频率。';action='去调整测点频率';target='frequency';
 }else{
   note='已选内表面导热，预计每 '+step+' 分钟一条，所选时段共 '+(days*1440/step).toLocaleString()+' 条（W/m²，'+(roof||!ui?.geometry?'正值传向相邻热区':'正值向室内')+'）。';action='查看或调整测点';target='inward';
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
 return '<div class="chart-preview-wall"><div><strong>'+esc(wall?wall+' · ':'')+(roof?'屋面内表面导热流密度':wall&&!ui?.geometry?'内表面导热流密度':'入室热流')+' · 每 '+step+' 分钟</strong><p>'+esc(note)+'</p></div>'+button+'</div>'+list;
}
function outputResolutionMarkup(m){
 const period=S.record.factors.scope.period,step=S.record.numerics.step_minutes;
 const day=(mo,d)=>Date.UTC(2025,mo-1,d),days=(day(period[2],period[3])-day(period[0],period[1]))/86400000+1;
 const contract=m.outputContract||m.prepared?.output_contract||'monthly_period_v1';
 const points=contract==='timeseries_daily_v1'?days:contract==='timeseries_hourly_v1'?days*24:contract==='timeseries_timestep_v1'?days*1440/step:period[2]-period[0]+1;
 const opts=outputResolutionOptions.map(([k,label])=>`<option value="${k}"${contract===k?' selected':''}${k==='timeseries_timestep_v1'&&days>31?' disabled':''}>${label}</option>`).join('');
 const hasLoads=['controlled','both'].includes(S.record.factors.condition.operation.mode);
 const roomFrequency=contract==='timeseries_timestep_v1'?'每 '+step+' 分钟':contract==='timeseries_daily_v1'?'逐日':contract==='timeseries_hourly_v1'?'逐时':'逐月';
 return `<section class="well"><h3>结果保存的时间尺度</h3><label class="field">主结果保存频率<select id="output-resolution" aria-describedby="output-resolution-hint"${m.pending||m.recovering?' disabled':''}>${opts}</select></label>
 <p class="muted">求解步长 ${step} 分钟。主结果另存月度与时段汇总；墙面测点可单独设频率。逐步主输出最多支持 31 天。</p></section>
 <section class="chart-preview" aria-label="本次出图预览"><h3>这次能画哪些图？</h3>
 <div><strong>整栋建筑 · 冷热需求</strong><p id="output-resolution-hint">${locationChartHint(hasLoads,contract)}</p></div>
 <div><strong>房间 · 室温</strong><p>${roomFrequency}保存，每个房间预计 ${points.toLocaleString()} 个读数。算完可在结果明细中查看。</p></div>
 ${wallChartPreview(m,step,days)}</section>`;
}
function outputResolutionSummary(p){
 const d=p?.output_detail;if(!d)return '';
 const b=p.observation_followup;
 if(b){
   const period=p.cases[0].period,when=switchStamp(period,b.offset).join(' ');
   const points=(1+(Date.UTC(2025,period[2]-1,period[3])-Date.UTC(2025,period[0]-1,period[1]))/86400000)*1440/b.step;
   return '<div class="well"><strong>测点补录 · '+esc(b.wall)+' · '+esc(b.zone)+'</strong><p>'+b.fields.map(f=>esc(probeLabels[f])).join('、')+'，每 '+b.step+' 分钟保存一次，每项 '+points.toLocaleString()+' 个时间点。</p><p class="muted">原输出频率为'+esc(d.label)+'。打开新批次的墙面测点，可回到 '+when+' 的切换。原批次 '+esc(b.source.batch.slice(-8))+'。</p></div>';
 }
 const loadChart=p.cases?.length?'<p>地点冷热图 · '+(p.cases.some(c=>c.mode==='controlled')?(['daily_sensible_reference_v1','timeseries_daily_v1'].includes(p.output_contract)?'逐日和逐月':'逐月'):'仅自然室温工况，无冷热需求图')+'</p>':'';
 return `<div class="well"><strong>保存频率：${esc(d.label)}</strong>${loadChart}<p>每个主输出项 ${d.points_per_series.toLocaleString()} 个时间点；${esc(d.note)}</p><p class="muted">不同输出频率使用各自的历史空间预算；没有同类样本时不沿用月度结果估算。</p></div>`;
}
document.addEventListener('change',e=>{if(e.target.id!=='output-resolution')return;const m=inputFlowWindow?.model;if(!m||m.pending||m.recovering)return;m.outputContract=e.target.value;m.prepared=null;if(m.job?.kind==='prepare')m.job=null;m.message='输出频率已选择。重新准备清单后再提交；旧清单和结果仍保留。';renderInputFlow();});

function outputResolutionLabel(contract){return outputResolutionOptions.find(r=>r[0]===contract)?.[1]||(contract==='daily_sensible_reference_v1'?'逐日参考':'月度');}
