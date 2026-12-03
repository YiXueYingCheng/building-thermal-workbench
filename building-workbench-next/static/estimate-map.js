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
function openEstimateMap(d,month,site){
 const rows=estimateSitesRows(d,month).filter(r=>!site||r.site.site_id===site.site_id);
 const scope=estimateScope(d.dataset_sha256);
 scope.maps??={};
 const viewId=JSON.stringify([month?.month||0,site?.site_id||null]);
 const saved=scope.maps[viewId]??={division:S.mapDivision||'country',style:'standard',metric:'electricity',basis:'strict',scroll:0};
 const req=comparisonRequest();
 let restoreTop=saved.scroll;
 const dialog=document.createElement('dialog');
 dialog.className='estimate-map-dialog';
 dialog.setAttribute('aria-label','节电与运行减排地图');
 const period=month?[month.month,1,month.month,month.days]:d.period;
 const select=(key,label,entries)=>`<label>${label}<select data-map-choice="${key}">${Object.entries(entries).map(([k,v])=>`<option value="${k}" ${saved[key]===k?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`;
 dialog.innerHTML=`<div class="row"><div><h2>节电与运行减排地图</h2><p class="muted">${esc(site?.city||d.comparison.name)} · ${esc(monthPeriodText(period))}</p></div><button type="button" data-return-estimate autofocus>返回估算</button></div>
 <div class="estimate-fields">${select('division','地图分区',mapDivisions)}${select('style','图片样式',{standard:'标准图',pair:'等积双图'})}${select('metric','指标',{electricity:'估算节电（kWh）',carbon:'估算运行减排（kg CO₂）'})}${select('basis','配对口径',{strict:'严格配对',inclusive:'含已确认跨步长豁免'})}</div>
 <p data-samples></p><div class="actions"><button data-action-map="preview">预览地图</button><button data-action-map="export">导出图表与数据包</button><button data-action-map="origin">导出可编辑 Origin 工程</button></div>
 <p data-feedback role="status" aria-live="polite"></p><div data-files class="actions"></div><div data-image></div>`;
 let generation=0,view,signature;
 const feedback=dialog.querySelector('[data-feedback]'),files=dialog.querySelector('[data-files]'),imageSlot=dialog.querySelector('[data-image]');
 const actions=['preview','export','origin'];
 function show(action,result){
  if(action==='preview'){
   const btn=document.createElement('button');
   btn.className='map-thumbnail';btn.setAttribute('aria-label','放大估算地图');
   const img=document.createElement('img');img.alt='所选时段与配对口径的估算地图';img.src='data:image/png;base64,'+result.png;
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
  const pair=saved.style==='pair';
  dialog.querySelector('[data-map-choice="metric"]').closest('label').hidden=pair;
  const members=rows.filter(r=>r.v&&(saved.basis==='inclusive'||r.basis!=='跨步长豁免'));
  const energy=members.filter(r=>Number.isFinite(r.v.energy)).length,carbon=members.filter(r=>Number.isFinite(r.v.emission)).length;
  const available=pair?energy>0:(saved.metric==='electricity'?energy:carbon)>0;
  dialog.querySelector('[data-samples]').textContent=`所选 ${rows.length} 地点 · 配对 ${members.length} · 可估算节电 ${energy} · 可估算运行减排 ${carbon}。`+
   (pair?'左图为节电，右图为运行减排。':'')+'各分区按有值站点等权，灰色表示缺少有效估算。';
  feedback.textContent=available?'':'请返回估算填写设备系数。减排还需地点电力因子、供能地区、年份和出处。';
  view={division:saved.division,style:saved.style,metric:pair?'electricity':saved.metric,scenario:estimateMapScenario(rows,month,site,saved.basis)};
  signature=JSON.stringify([d.dataset_sha256,req,view]);
  imageSlot.replaceChildren();files.replaceChildren();
  for(const b of dialog.querySelectorAll('[data-action-map]'))b.disabled=!available;
  if(available)for(const action of actions)work(action,true);
 }
 dialog.onchange=e=>{
  const key=e.target.dataset.mapChoice;if(!key)return;
  saved[key]=e.target.value;restoreTop=0;saved.scroll=0;saveEstimateScope(d.dataset_sha256);update();
 };
 dialog.onclick=e=>{
  e.stopPropagation();
  if(e.target.closest('[data-return-estimate]')){dialog.close();return;}
  const b=e.target.closest('[data-action-map]');if(b)work(b.dataset.actionMap);
 };
 dialog.addEventListener('scroll',()=>{saved.scroll=dialog.scrollTop;},{passive:true});
 dialog.addEventListener('close',()=>{generation++;saveEstimateScope(d.dataset_sha256);dialog.remove();},{once:true});
 document.body.append(dialog);dialog.showModal();update();dialog.scrollTop=restoreTop;
}
document.addEventListener('click',event=>{
 const button=event.target.closest('[data-estimate-map-launch]');
 if(!button)return;
 const box=button.closest('.material-estimate');
 const ctx=box?estimateContext(box):estimateOverviewContext(button.closest('[data-estimate-overview]'));
 if(ctx){event.stopPropagation();openEstimateMap(ctx.d,ctx.month,ctx.site);}
},true);
