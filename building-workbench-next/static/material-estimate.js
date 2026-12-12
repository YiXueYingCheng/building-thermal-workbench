'use strict';

// Assumptions belong to the exact paired result. The simulated loads are read-only.
const estimateScopes = new Map();
const estimateComponents = [['heating','供暖'],['cooling','制冷']];

function estimateSettingsKey(d){return d.estimate_settings_sha256||d.dataset_sha256;}
function estimateScope(hash){
 if(!estimateScopes.has(hash)){
  let saved;
  try{saved=JSON.parse(sessionStorage.getItem('material-estimate-v1/'+hash));}catch{}
  estimateScopes.set(hash,saved?.shared && saved?.sites ? saved : {shared:{},sites:{}});
 }
 return estimateScopes.get(hash);
}
function estimateSettings(d,site){
 const scope=estimateScope(estimateSettingsKey(d));
 const local=scope.sites[site.site_id]??={equipment:{},open:{}};
 return {scope,local,equipment:local.useLocal?local.equipment:scope.shared};
}
function saveEstimateScope(hash){
 try{sessionStorage.setItem('material-estimate-v1/'+hash,JSON.stringify(estimateScope(hash)));}catch{}
}
function estimateNumber(raw){
 const value=String(raw??'').trim();
 if(!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(value))return null;
 const n=Number(value);
 return Number.isFinite(n)?n:null;
}
function estimateValues(site,equipment,local){
 const parts=[];
 for(const [key,label] of estimateComponents){
  const left=site['left_'+key+'_kWh'],right=site['right_'+key+'_kWh'];
  const delta=left-right,raw=String(equipment[key]??'').trim();
  const cop=estimateNumber(raw);
  const unused=left===0 && right===0 && !raw;
  const power=unused?0:cop>0?delta/cop:null;
  parts.push({label,left,right,delta,cop,power:Number.isFinite(power)?power:null});
 }
 const sum=parts.every(p=>p.power!==null)?parts[0].power+parts[1].power:null;
 const energy=Number.isFinite(sum)?sum:null;
 const factor=estimateNumber(local.factor);
 const hasFactor=!!String(local.factor??'').trim();
 const documented=Boolean(local.region?.trim() && /^\d{4}$/.test(local.year??'') && local.factorSource?.trim());
 const emission=energy!==null && factor!==null && documented?energy*factor:null;
 return {parts,energy,hasFactor,factor,documented,emission:Number.isFinite(emission)?emission:null};
}
function estimateAmount(value,label,increase,unit,missing){
 const title=value<0?increase:label;
 const amount=value===null?`<span class="estimate-missing">${missing}</span>`:
  `<strong>${format(Math.abs(value),2)} <small>${unit}</small></strong>`;
 return `<div class="estimate-amount"><span>${title}</span>${amount}</div>`;
}
function estimateArea(d,site){
 const area=d.wall_coverage?.added_m2;
 return d.annual && site.savings_per_added_m2 && Number.isFinite(area) && area>0?area:null;
}
function estimateOutput(d,site,equipment,local){
 const v=estimateValues(site,equipment,local);
 const area=estimateArea(d,site);
 const energy=estimateAmount(v.energy,'估算节电','估算用电增加','kWh','需填写有效设备系数');
 const missing=!v.hasFactor?'待填电力排放因子':v.factor===null?'因子须为非负数':!v.documented?'待补充供能地区、四位年份和出处':v.energy===null?'待核对设备系数':'超出数值范围';
 const carbon=estimateAmount(v.emission,'估算运行减排','估算运行排放增加','kg CO₂',missing);
 return `<div class="estimate-total" role="status">${energy}${carbon}</div>
 <div class="table-scroll"><table class="table"><caption>供暖与制冷分项 · kWh</caption><thead><tr><th>分项</th><th class="num">参考显热</th><th class="num">研究显热</th><th class="num">显热减少</th><th class="num">估算节电</th></tr></thead><tbody>${v.parts.map(p=>`<tr><th>${p.label}</th>${[p.left,p.right,p.delta,p.power].map(n=>`<td class="num">${n===null?'—':format(n,2)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
 ${area && v.energy!==null?`<p class="muted">按新增净铺设面积 ${format(area)} m² 折算 · 年节电 ${format(v.energy/area)} kWh/m²${v.emission===null?'':` · 年运行减排 ${format(v.emission/area)} kg CO₂/m²`}</p>`:''}
 <div class="actions estimate-actions"><button class="primary" type="button" data-estimate-map-launch>绘制估算地图</button> <button type="button" data-estimate-export ${v.energy===null||v.hasFactor&&v.emission===null?'disabled':''}>导出本地点估算 CSV</button></div>`;
}
function estimateComparisonAvailable(d){
 const selected=S.resultComparison;
 return selected?.material_estimate_available && selected.comparison.id===d.comparison.id &&
    d.mode==='controlled' && d.metric!=='temperature' && !!d.dataset_sha256;
}
function estimateSiteIssue(site,month){
 if(site.reason || (!month && site.status!=='paired'))return site.reason||'未配对';
 if(estimateComponents.some(([k])=>['left','right'].some(side=>{
  const value=site[side+'_'+k+'_kWh'];return !Number.isFinite(value)||value<0;
 })))return '缺少有效显热负荷';
 return '';
}
function comparisonEstimateShortcut(d){
 if(!d||!estimateComparisonAvailable(d))return '';
 const month=d.common_months?commonMonthSelection(d).month:null;
 const sites=d.common_months?month?.sites:d.sites;
 if(!sites?.some(s=>!estimateSiteIssue(s,month)))return '';
 return '<button type="button" data-jump-estimate>节电与减排估算</button>';
}
function revealComparisonEstimate(){
 const result=document.getElementById('comparison-results');
 let box=result?.querySelector('[data-estimate-overview]')||result?.querySelector('.material-estimate');
 if(!box&&!S.comparisonData?.common_months){
  const site=S.comparisonData?.sites.find(s=>!estimateSiteIssue(s,null));
  if(!site)return;
  S.comparisonSelected=site.site_id;
  openResultViewer('comparison',site.site_id);
  box=document.querySelector('#result-viewer .material-estimate');
 }
 if(box){
  box.open=true;
  box.querySelector('summary').focus({preventScroll:true});
  box.scrollIntoView({block:'start'});
 }
}
function estimateField(key,label,values,numeric=false,attr='data-estimate-field'){
 return `<label>${label}<input type="text" ${attr}="${key}" ${numeric?'inputmode="decimal"':''} maxlength="${numeric?24:240}" value="${esc(values[key]??'')}"></label>`;
}
function estimateEquipmentFields(equipment,attr){
 return estimateField('heating','供暖性能系数（热量 / 电量）',equipment,true,attr)
  +estimateField('cooling','制冷性能系数（冷量 / 电量）',equipment,true,attr)
  +estimateField('source','效率依据（设备资料、实测或情景假设）',equipment,false,attr);
}
function materialEstimateView(d,site,month=null){
 if(!estimateComparisonAvailable(d)||estimateSiteIssue(site,month))return '';
 const {local,equipment}=estimateSettings(d,site);
 const period=month?`${month.month}月1日—${month.month}月${month.days}日`:monthPeriodText(d.period);
 return `<details class="material-estimate" data-estimate-hash="${esc(d.dataset_sha256)}" data-estimate-site="${esc(site.site_id)}" data-estimate-month="${month?.month??0}" ${local.open[month?.month??0]?'open':''}><summary>估算供暖制冷节电与运行减排</summary>
 <p class="muted">${esc(site.city)} · ${esc(period)} · ${esc(site.pairing_basis||'共同月份同步长配对')}。按参考减研究计算，负值表示增加。</p>
 <div class="estimate-workspace"><div class="estimate-settings"><div class="estimate-fields"><label>电热泵效率适用范围<select data-estimate-mode><option value="shared">本对照各地点统一</option><option value="local" ${local.useLocal?'selected':''}>仅此地点单独设置</option></select></label>
 ${estimateEquipmentFields(equipment)}</div>
 <p class="muted">估算节电 = 供暖显热减少量 ÷ 供暖系数 + 制冷显热减少量 ÷ 制冷系数。供暖系数填 3 表示每用 1 kWh 电可供 3 kWh 热。两侧采用同一设备假设，全年宜取各季运行效率，材料驱动用电另计。</p>
 <fieldset class="estimate-carbon"><legend>本地点的电力排放因子（可选）</legend><div class="estimate-fields">
 ${estimateField('factor','排放因子 / kg CO₂ 每 kWh 电',local,true)}${estimateField('region','供能地区',local)}${estimateField('year','因子年份',local)}${estimateField('factorSource','因子出处',local)}</div></fieldset>
 </div><div data-estimate-output>${estimateOutput(d,site,equipment,local)}</div></div></details>`;
}
function estimateContext(box){
 const d=S.comparisonData;
 if(!d||d.dataset_sha256!==box.dataset.estimateHash)return null;
 const monthNumber=Number(box.dataset.estimateMonth);
 const month=d.common_months?.months.find(m=>m.month===monthNumber);
 if(monthNumber && !month)return null;
 const site=(month?.sites??d.sites).find(s=>s.site_id===box.dataset.estimateSite);
 if(!site)return null;
 return {d,site,month,...estimateSettings(d,site)};
}
function estimateCsv(context){
 const {d,site,month,local,equipment}=context;
 const v=estimateValues(site,equipment,local);
 if(v.energy===null || v.hasFactor && v.emission===null)return;
 const period=month?[month.month,1,month.month,month.days]:d.period;
 const cols=['地点','地点编号','配对口径','参考方案','研究方案','参考结果来源','研究结果来源','参考原时段','研究原时段','估算时段','参考步长_min','研究步长_min','效率适用范围','效率依据','供暖系数','制冷系数','供能地区','因子年份','因子出处','电力因子_kgCO2/kWh','核验数据标识','分项','参考显热_kWh','研究显热_kWh','显热减少_kWh','估算节电_kWh','估算运行减排_kgCO2','新增净铺设面积_m2','单位新增面积年节电_kWh/m2','单位新增面积年运行减排_kgCO2/m2'];
 const pin=d.sites.find(r=>r.site_id===site.site_id);
 const area=estimateArea(d,site);
 const basis=[site.city,site.site_id,site.pairing_basis||'共同月份同步长配对',...['left','right'].map(s=>d.records[s].name+' v'+d.records[s].revision),
   pin?.left_evidence?.batch_id||d.left.id,pin?.right_evidence?.batch_id||d.right.id,monthPeriodText(d.common_months?.left_period??d.period),monthPeriodText(d.common_months?.right_period??d.period),monthPeriodText(period),
   site.left_step_minutes,site.right_step_minutes,local.useLocal?'仅此地点':'本对照统一',equipment.source?.trim()||'自定情景假设',v.parts[0].cop,v.parts[1].cop,
   local.region,local.year,local.factorSource,v.factor,d.dataset_sha256];
 const values=(power,emission)=>[power,emission,area,area?power/area:null,area&&emission!==null?emission/area:null];
 const rows=v.parts.map(p=>[...basis,p.label,p.left,p.right,p.delta,...values(p.power,v.emission===null?null:p.power*v.factor)]);
 rows.push([...basis,'供暖制冷合计',...['left','right','delta'].map(k=>v.parts[0][k]+v.parts[1][k]),...values(v.energy,v.emission)]);
 downloadResultCsv(`${site.city}-显热对应节电减排-${period.join('-')}.csv`,[cols,...rows]);
}
document.addEventListener('toggle',e=>{
 const box=e.target;
 if(!box.isConnected||!box.matches?.('.material-estimate'))return;
 const ctx=estimateContext(box);
 if(ctx){ctx.local.open[box.dataset.estimateMonth]=box.open;saveEstimateScope(estimateSettingsKey(ctx.d));}
},true);
document.addEventListener('input',e=>{
 const key=e.target.dataset?.estimateField;
 if(!key)return;
 const box=e.target.closest('.material-estimate'),ctx=estimateContext(box);
 if(!ctx)return;
 const target=['heating','cooling','source'].includes(key)?ctx.equipment:ctx.local;
 target[key]=e.target.value;
 saveEstimateScope(estimateSettingsKey(ctx.d));
 box.querySelector('[data-estimate-output]').innerHTML=estimateOutput(ctx.d,ctx.site,ctx.equipment,ctx.local);
});
document.addEventListener('change',e=>{
 if(!e.target.matches('[data-estimate-mode]'))return;
 const box=e.target.closest('.material-estimate'),ctx=estimateContext(box);
 if(!ctx)return;
 ctx.local.useLocal=e.target.value==='local';
 const equipment=ctx.local.useLocal?ctx.local.equipment:ctx.scope.shared;
 for(const key of ['heating','cooling','source'])box.querySelector(`[data-estimate-field="${key}"]`).value=equipment[key]??'';
 saveEstimateScope(estimateSettingsKey(ctx.d));
 box.querySelector('[data-estimate-output]').innerHTML=estimateOutput(ctx.d,ctx.site,equipment,ctx.local);
});
document.addEventListener('click',e=>{
 const button=e.target.closest('[data-estimate-export]');
 if(!button)return;
 e.stopPropagation();
 const context=estimateContext(button.closest('.material-estimate'));
 if(context)estimateCsv(context);
},true);
