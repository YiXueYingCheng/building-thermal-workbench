'use strict';

function estimateSitesState(d,month){
 const scope=estimateScope(estimateSettingsKey(d));
 scope.overviews??={};
 return scope.overviews[month?.month??0]??={open:false,scroll:0};
}
function estimateSitesRows(d,month){
 return (month?.sites??d.sites).map(site=>{
  const issue=estimateSiteIssue(site,month);
  const {local,equipment}=estimateSettings(d,site);
  const basis=issue?'未纳入':month?'共同月份同步长配对':site.pairing_basis;
  const v=issue?null:estimateValues(site,equipment,local);
  let note=issue;
  if(v){
   const missing=[];
   if(v.energy===null)missing.push('需填写有效设备系数');
   if(!v.hasFactor)missing.push('缺电力排放因子');
   else if(v.factor===null)missing.push('排放因子无效');
   else if(!v.documented)missing.push('缺因子地区、年份或出处');
   if(v.energy!==null && v.documented && v.factor!==null && v.emission===null)missing.push('减排估算超出数值范围');
   note=missing.join(' · ');
  }
  return {site,local,equipment,basis,note,v};
 });
}
function estimateSitesMeans(rows){
 const paired=rows.filter(r=>r.v);
 return [['严格配对',paired.filter(r=>['严格配对','共同月份同步长配对'].includes(r.basis))],['含已确认豁免',paired]].map(([label,members])=>{
  const metric=key=>{
   const values=members.map(r=>r.v[key]).filter(Number.isFinite);
   return {count:values.length,mean:values.length?values.reduce((sum,v)=>sum+v/values.length,0):null};
  };
  return {label,paired:members.length,energy:metric('energy'),emission:metric('emission')};
 });
}
function estimateSitesView(d,month=null){
 const sites=month?.sites??d.sites;
 if(!estimateComparisonAvailable(d)||sites.length<2||!sites.some(s=>!estimateSiteIssue(s,month)))return '';
 const state=estimateSitesState(d,month);
 return `<details class="estimates-overview" data-estimate-overview="${esc(d.dataset_sha256)}" data-month="${month?.month??0}" ${state.open?'open':''}>
 <summary>各地点节电与运行减排</summary><div data-estimate-body></div></details>`;
}
function estimateOverviewContext(box){
 const d=S.comparisonData;
 if(!d||d.dataset_sha256!==box?.dataset.estimateOverview||!estimateComparisonAvailable(d))return null;
 const number=Number(box.dataset.month);
 const month=number?d.common_months?.months.find(m=>m.month===number):null;
 return number&&!month?null:{d,month};
}
function fillEstimateOverview(box,d,month){
 const body=box.querySelector('[data-estimate-body]');
 const cell=v=>Number.isFinite(v)?format(v,2):'—';
 const scope=estimateScope(estimateSettingsKey(d));
 if(!body.firstElementChild){
  const period=month?[month.month,1,month.month,month.days]:d.period;
  body.innerHTML=`<p>${esc(monthPeriodText(period))} · 按地点等权计算均值，节电和减排各自只计入有估算值的地点。负值表示用电或排放增加。</p>
  <fieldset class="estimate-carbon"><legend>多地点共用的电热泵效率</legend><div class="estimate-fields">${estimateEquipmentFields(scope.shared,'data-estimate-shared')}</div></fieldset>
  <div class="table-scroll"><table class="table"><caption>各地点平均估算</caption><thead><tr><th>配对口径</th><th class="num">配对地点</th><th class="num">平均节电 / kWh</th><th>节电样本</th><th class="num">平均运行减排 / kg CO₂</th><th>减排样本</th></tr></thead><tbody data-estimate-means></tbody></table></div>
  <div class="actions estimate-actions"><button class="primary" type="button" data-estimate-map-launch>绘制估算地图</button><button type="button" data-estimate-sites-export>导出全部地点估算 CSV</button></div>
  <p class="muted">选择地点可填写该地电力因子或单独设置设备效率。</p>
  <div class="table-scroll estimate-site-scroll" tabindex="0" aria-label="各地点估算明细"><table class="table"><thead><tr><th>地点</th><th>配对口径</th><th>参考 / 研究步长（min）</th><th class="num">节电 / kWh</th><th class="num">运行减排 / kg CO₂</th><th>说明</th></tr></thead><tbody data-estimate-sites></tbody></table></div>`;
 }
 for(const field of body.querySelectorAll('[data-estimate-shared]')){
  const value=scope.shared[field.dataset.estimateShared]??'';
  if(field.value!==value)field.value=value;
 }
 const rows=estimateSitesRows(d,month);
 body.querySelector('[data-estimate-means]').innerHTML=estimateSitesMeans(rows).map(r=>
  `<tr><th>${r.label}</th><td class="num">${r.paired}</td><td class="num">${cell(r.energy.mean)}</td><td>${r.energy.count} 地点</td><td class="num">${cell(r.emission.mean)}</td><td>${r.emission.count} 地点</td></tr>`).join('');
 body.querySelector('[data-estimate-sites]').innerHTML=rows.map(({site,basis,note,v})=>
  `<tr><th>${v?`<button type="button" data-estimate-edit="${esc(site.site_id)}">${esc(site.city)}</button>`:esc(site.city)}</th><td>${esc(basis)}</td><td>${esc(site.left_step_minutes??'—')} / ${esc(site.right_step_minutes??'—')}</td>
  <td class="num">${cell(v?.energy)}</td><td class="num">${cell(v?.emission)}</td><td>${esc(note)}</td></tr>`).join('');
}
function estimateSitesCsv(d,month){
 const rows=estimateSitesRows(d,month);
 const period=month?[month.month,1,month.month,month.days]:d.period;
 const meta=[d.comparison.name,...['left','right'].map(s=>d.records[s].name+' v'+d.records[s].revision),
  monthPeriodText(d.common_months?.left_period??d.period),monthPeriodText(d.common_months?.right_period??d.period),
  monthPeriodText(period),d.left.id,d.right.id,d.dataset_sha256];
 const header=['对照','参考版本','研究版本','参考原时段','研究原时段','估算时段','参考所选来源','研究所选来源','核验数据标识','记录','地点','地点编号','配对口径','节电_kWh','运行减排_kgCO2','配对地点数','节电样本数','减排样本数','说明',
  '参考步长_min','研究步长_min','参考实际来源','研究实际来源','效率范围','效率依据','供暖系数','制冷系数','供能地区','因子年份','因子出处','电力因子_kgCO2/kWh','参考供暖显热_kWh','研究供暖显热_kWh','供暖节电_kWh','参考制冷显热_kWh','研究制冷显热_kWh','制冷节电_kWh'];
 const lines=[header];
 for(const m of estimateSitesMeans(rows)){
  const line=[...meta,'地点等权均值','','',m.label,m.energy.mean,m.emission.mean,m.paired,m.energy.count,m.emission.count,'按各指标有值的地点分别取均值'];
  lines.push([...line,...Array(header.length-line.length).fill(null)]);
 }
 const pins=new Map(d.sites.map(s=>[s.site_id,s]));
 for(const {site,basis,note,v,local,equipment} of rows){
  const pin=pins.get(site.site_id);
  const sources=['left','right'].map(side=>{
   const evidence=pin?.[side+'_evidence'];
   return evidence?.batch_id||evidence?.job_id||(v?d[side].id:null);
  });
  const loads=(v?.parts??[]).flatMap(p=>[p.left,p.right,p.power]);
  lines.push([...meta,'地点',site.city,site.site_id,basis,v?.energy??null,v?.emission??null,null,null,null,note,
   site.left_step_minutes,site.right_step_minutes,...sources,v?(local.useLocal?'仅此地点':'本对照统一'):'',v?(equipment.source?.trim()||'自定情景假设'):'',
   v?.parts[0].cop,v?.parts[1].cop,local.region,local.year,local.factorSource,v?.factor,...(v?loads:Array(6).fill(null))]);
 }
 downloadResultCsv(`各地点节电与运行减排-${period.join('-')}-${d.dataset_sha256.slice(0,12)}.csv`,lines);
}
document.addEventListener('toggle',event=>{
 const box=event.target;
 if(!box.isConnected||!box.matches?.('[data-estimate-overview]'))return;
 const ctx=estimateOverviewContext(box);
 if(!ctx)return;
 const {d,month}=ctx,state=estimateSitesState(d,month);
 state.open=box.open;
 if(box.open){
  fillEstimateOverview(box,d,month);
  box.querySelector('.estimate-site-scroll').scrollTop=state.scroll;
 }
 saveEstimateScope(estimateSettingsKey(d));
},true);
document.addEventListener('scroll',event=>{
 if(!event.target.matches?.('.estimate-site-scroll'))return;
 const ctx=estimateOverviewContext(event.target.closest('[data-estimate-overview]'));
 if(ctx)estimateSitesState(ctx.d,ctx.month).scroll=event.target.scrollTop;
},true);
function refreshEstimateOverviews(){
 for(const box of document.querySelectorAll('[data-estimate-overview][open]')){
  const ctx=estimateOverviewContext(box);
  if(ctx)fillEstimateOverview(box,ctx.d,ctx.month);
 }
}
document.addEventListener('input',event=>{
 const input=event.target;
 if(input.matches('[data-estimate-field]')){refreshEstimateOverviews();return;}
 if(!input.matches('[data-estimate-shared]'))return;
 const ctx=estimateOverviewContext(input.closest('[data-estimate-overview]'));
 if(!ctx)return;
 const scope=estimateScope(estimateSettingsKey(ctx.d));
 scope.shared[input.dataset.estimateShared]=input.value;
 saveEstimateScope(estimateSettingsKey(ctx.d));
 for(const box of document.querySelectorAll('.material-estimate')){
  const detail=estimateContext(box);
  if(!detail||detail.local.useLocal)continue;
  box.querySelector(`[data-estimate-field="${input.dataset.estimateShared}"]`).value=input.value;
  box.querySelector('[data-estimate-output]').innerHTML=estimateOutput(detail.d,detail.site,detail.equipment,detail.local);
 }
 refreshEstimateOverviews();
});
document.addEventListener('change',event=>{
 if(event.target.matches('[data-estimate-mode]'))refreshEstimateOverviews();
});
document.addEventListener('click',event=>{
 const button=event.target.closest('[data-estimate-sites-export],[data-estimate-edit]');
 if(!button)return;
 const ctx=estimateOverviewContext(button.closest('[data-estimate-overview]'));
 if(!ctx)return;
 event.stopPropagation();
 const {d,month}=ctx,siteId=button.dataset.estimateEdit;
 if(!siteId){estimateSitesCsv(d,month);return;}
 if(month){
  rememberCommonMonth(d,month.month,siteId);
  render();
 }else{
  S.comparisonSelected=siteId;
  openResultViewer('comparison',siteId);
 }
 const parent=month?document.getElementById('selected-common-month'):document.getElementById('result-viewer');
 const detail=parent?.querySelector('.material-estimate');
 if(detail){
  detail.open=true;
  detail.querySelector('[data-estimate-field="factor"]').focus();
 }
},true);
