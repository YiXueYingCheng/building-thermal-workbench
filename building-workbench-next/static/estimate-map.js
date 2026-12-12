'use strict';

// Cache completed work and in-flight reads independently of the dialog lifetime.
const estimateMapJobs=new Map();
function estimateMapRead(key,request){
 if(estimateMapJobs.has(key))return estimateMapJobs.get(key).promise;
 const entry={pending:true};
 entry.promise=Promise.resolve().then(request).then(result=>{
  entry.pending=false;
  for(const [old,value] of estimateMapJobs){
   if(estimateMapJobs.size<=12)break;
   if(old!==key&&!value.pending)estimateMapJobs.delete(old);
  }
  return result;
 },error=>{estimateMapJobs.delete(key);throw error;});
 estimateMapJobs.set(key,entry);
 return entry.promise;
}
function estimateMapScenario(rows,month,site,basis){
 const settings=Object.fromEntries(rows.map(({site:s,equipment,local})=>[s.site_id,{
  heating:equipment.heating||'',cooling:equipment.cooling||'',source:equipment.source||'',
  efficiency_scope:local.useLocal?'仅此地点':'本对照统一',factor:local.factor||'',region:local.region||'',
  year:local.year||'',factorSource:local.factorSource||''
 }]));
 return {month:month?.month||0,site:site?.site_id||null,basis,settings};
}
function openEstimateMap(d,month,site,fromLoads=false){
 const rows=estimateSitesRows(d,month).filter(r=>!site||r.site.site_id===site.site_id);
 const scope=estimateScope(estimateSettingsKey(d));
 scope.maps??={};
 const viewId=JSON.stringify([month?.month||0,site?.site_id||null])+(fromLoads?':loads':'');
 const saved=scope.maps[viewId]??={division:S.mapDivision||'country',style:'standard',metric:fromLoads?'total':'electricity',basis:'strict',scroll:0};
 const pairedIds=new Set(rows.filter(r=>r.basis!=='未纳入').map(r=>r.site.site_id));
 const hasClimate=d.sites.some(s=>pairedIds.has(s.site_id)&&s.climate);
 if(!hasClimate&&saved.division==='climate')saved.division='country';
 if(month)saved.basis='strict';
 const loads={heating:'供暖需求降低',cooling:'制冷需求降低',total:'总冷热需求降低'};
 const estimates=estimateComparisonAvailable(d)?{electricity:'估算节电（kWh）',carbon:'估算运行减排（kg CO₂）'}:{};
 const metrics={...loads,...estimates};
 if(!Object.hasOwn(metrics,saved.metric))saved.metric='total';
 const divisions=hasClimate?mapDivisions:Object.fromEntries(Object.entries(mapDivisions).filter(([key])=>key!=='climate'));
 const req=comparisonRequest();
 let restoreTop=saved.scroll;
 const dialog=document.createElement('dialog');
 dialog.className='estimate-map-dialog';
 const title=Object.keys(estimates).length?'冷热需求、节电与运行减排地图':'冷热需求地图';
 dialog.setAttribute('aria-label',title);
 const period=month?[month.month,1,month.month,month.days]:d.period;
 const select=(key,label,entries)=>`<label>${label}<select data-map-choice="${key}">${Object.entries(entries).map(([k,v])=>`<option value="${k}" ${saved[key]===k?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`;
 dialog.innerHTML=`<div class="row"><div><h2>${title}</h2><p class="muted">${esc(site?.city||d.comparison.name)} · ${esc(monthPeriodText(period))}</p></div><button type="button" data-return-estimate autofocus>${fromLoads?'返回负荷对比图':'返回估算'}</button></div>
 <div class="estimate-fields">${select('division','地图分区',divisions)}${select('style','图片样式',{standard:'标准图',pair:'等积双图'})}${select('metric','指标',metrics)}${select('basis','配对口径',month?{strict:'共同月份同步长配对'}:{strict:'严格配对',inclusive:'含已确认跨步长豁免'})}</div>
 ${!hasClimate&&pairedIds.size?'<p class="muted">这些站点尚无可核实的气候类型，可按气象站的国家或省份出图。</p>':''}
 <dl class="estimate-coverage" data-samples></dl><p class="muted" data-map-note></p><div class="actions"><button class="primary" data-action-map="preview">预览地图</button><button data-action-map="export">导出图表与数据包</button><button data-action-map="origin">导出可编辑 Origin 工程</button></div>
 <p data-feedback role="status" aria-live="polite"></p><div data-files class="actions"></div><div data-image></div>`;
 let generation=0,view,signature;
 const feedback=dialog.querySelector('[data-feedback]'),files=dialog.querySelector('[data-files]'),imageSlot=dialog.querySelector('[data-image]');
 const actions=['preview','export','origin'];
 function show(action,result){
  if(action==='preview'){
   const btn=document.createElement('button');
   btn.className='map-thumbnail';btn.setAttribute('aria-label','放大地图');
   const img=document.createElement('img');img.alt=metrics[saved.metric]+' · '+monthPeriodText(period);img.src='data:image/png;base64,'+result.png;
   btn.append(img);btn.onclick=()=>openLargeMap(img.src);imageSlot.replaceChildren(btn);
   if(restoreTop)dialog.scrollTop=restoreTop;
   restoreTop=0;
  }else{
   const links=action==='origin'?[[result.url,'下载 Origin 工程'],[result.package_url,'下载工程、数据与教程']]:
    [['/api/comparison-exports/'+result.id+'/comparison.zip','下载图表与数据包']];
   for(const [url,label] of links){
    if([...files.querySelectorAll('a')].some(a=>a.getAttribute('href')===url))continue;
    const link=document.createElement('a');link.href=url;link.download='';link.className='button';link.textContent=label;files.append(link);
   }
  }
 }
 let busy;
 async function work(action,existing=false){
  const key=JSON.stringify([signature,action]),epoch=generation;
  if(existing&&!estimateMapJobs.has(key))return;
  if(busy.has(action))return;
  busy.add(action);
  const button=dialog.querySelector(`[data-action-map="${action}"]`);button.disabled=true;
  const progress={preview:'正在绘制地图…',export:'正在生成图表与数据包…',origin:'正在生成可编辑 Origin 工程…'};
  const done={preview:'地图已就绪。',export:'图表与数据包已就绪。',origin:'Origin 工程已就绪。'};
  feedback.textContent=progress[action];
  try{
   const payload={...req,map_view:view,expected_dataset_sha256:d.dataset_sha256};
   const route={preview:'comparison-map-preview',export:'comparison-export',origin:'comparison-origin'}[action];
   const result=await estimateMapRead(key,()=>api('/api/'+route,payload));
   if(epoch===generation&&dialog.open){show(action,result);feedback.textContent=done[action];}
  }catch(error){if(epoch===generation&&dialog.open)feedback.textContent=error.message;}
  finally{if(epoch===generation){busy.delete(action);button.disabled=false;}}
 }
 function update(){
  generation++;busy=new Set();
  const pair=saved.style==='pair',load=Object.hasOwn(loads,saved.metric);
  const metricSelect=dialog.querySelector('[data-map-choice="metric"]');
  if(metricSelect.querySelector('option[value="electricity"]')){
   metricSelect.querySelector('option[value="electricity"]').textContent=pair?'估算节电与运行减排':estimates.electricity;
   metricSelect.querySelector('option[value="carbon"]').hidden=pair;
   if(pair&&saved.metric==='carbon'){saved.metric='electricity';metricSelect.value=saved.metric;}
  }
  const members=rows.filter(r=>r.v&&(saved.basis==='inclusive'||r.basis!=='跨步长豁免'));
  const energy=members.filter(r=>Number.isFinite(r.v.energy)).length,carbon=members.filter(r=>Number.isFinite(r.v.emission)).length;
  const available=load?members.length>0&&d.normalized:(pair||saved.metric==='electricity'?energy:carbon)>0;
  const samples=[['所选地点',rows.length],['已配对',members.length]];
  if(!load)samples.push(['可估算节电',energy],['可估算运行减排',carbon]);
  dialog.querySelector('[data-samples]').innerHTML=samples
   .map(([name,count])=>`<div><dt>${name}</dt><dd>${count}<small> 地点</small></dd></div>`).join('');
  dialog.querySelector('[data-map-note]').textContent=load?
   (pair?'左图为降低率（%），右图为单位面积降低量（kWh/m²）。':'颜色表示参考减研究的单位面积负荷差（MJ/m²）。')+'各分区按配对地点等权。':
   (pair?'左图为节电，右图为运行减排。':'')+'各分区按有值站点等权，灰色表示缺少有效估算。';
  feedback.textContent=available?'':load?'负荷地图需要有效配对和已核实的温控面积。':'请返回估算填写设备系数。减排还需地点电力因子、供能地区、年份和出处。';
  view={division:saved.division,style:saved.style,metric:saved.metric};
  if(load)view.load_scope={month:month?.month||0,site:site?.site_id||null,basis:saved.basis};
  else view.scenario=estimateMapScenario(rows,month,site,saved.basis);
  signature=JSON.stringify([d.dataset_sha256,req,view]);
  imageSlot.replaceChildren();files.replaceChildren();
  for(const b of dialog.querySelectorAll('[data-action-map]'))b.disabled=!available;
  if(available)for(const action of actions)work(action,true);
 }
 dialog.onchange=e=>{
  const key=e.target.dataset.mapChoice;if(!key)return;
  saved[key]=e.target.value;restoreTop=0;saved.scroll=0;saveEstimateScope(estimateSettingsKey(d));update();
 };
 dialog.onclick=e=>{
  e.stopPropagation();
  if(e.target.closest('[data-return-estimate]')){dialog.close();return;}
  const b=e.target.closest('[data-action-map]');if(b)work(b.dataset.actionMap);
 };
 dialog.addEventListener('scroll',()=>{saved.scroll=dialog.scrollTop;},{passive:true});
 dialog.addEventListener('close',()=>{generation++;saveEstimateScope(estimateSettingsKey(d));dialog.remove();},{once:true});
 document.body.append(dialog);dialog.showModal();update();dialog.scrollTop=restoreTop;
}
document.addEventListener('click',event=>{
 if(event.target.closest('[data-month-load-map]')){
  const d=S.comparisonData,{month,site}=commonMonthSelection(d);
  event.stopPropagation();openEstimateMap(d,month,site,true);return;
 }
 const button=event.target.closest('[data-estimate-map-launch]');
 if(!button)return;
 const box=button.closest('.material-estimate');
 const ctx=box?estimateContext(box):estimateOverviewContext(button.closest('[data-estimate-overview]'));
 if(ctx){event.stopPropagation();openEstimateMap(ctx.d,ctx.month,ctx.site);}
},true);
