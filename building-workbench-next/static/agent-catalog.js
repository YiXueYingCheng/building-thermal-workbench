'use strict';
// This page never handles a session token or accepts an arbitrary API address.
const $=id=>document.getElementById(id);
const text=(id,value)=>{$(id).textContent=value;};
const fields=['batch','case','category','object','field','date'];
const frequencies={'Zone Timestep':'逐步',Hourly:'逐时',Daily:'逐日',Monthly:'逐月','Run Period':'整个时段'};
const priority=Object.keys(frequencies);
const heat='Surface Inside Face Conduction Heat Transfer Rate per Area';
const names={
 [heat]:'内表面导热流密度','Surface Inside Face Temperature':'内表面温度',
 'Surface Outside Face Temperature':'外表面温度','Zone Mean Air Temperature':'房间平均空气温度',
 'Zone Operative Temperature':'房间操作温度','Site Outdoor Air Drybulb Temperature':'室外干球温度',
 'Schedule Value':'作息值','Zone People Occupant Count':'房间人数',
 'Zone Ideal Loads Supply Air Sensible Heating Energy':'供暖显热需求',
 'Zone Ideal Loads Supply Air Sensible Cooling Energy':'制冷显热需求'
};
const trUnit=u=>({C:'°C','W/m2':'W/m²','J/m2':'J/m²'}[u]||u||'无量纲');
const num=r=>r.ReportDataDictionaryIndex;
const title=r=>r.display?.label||(Object.hasOwn(names,r.Name)?names[r.Name]:r.Name);
const pad=n=>String(n).padStart(2,'0');
const mmdd=(m,d)=>pad(m)+'-'+pad(d);
const param=new URLSearchParams(location.search);
let resumeKey='agent-catalog-v1:'+location.pathname+location.search;
let resume={};
try{resume=JSON.parse(sessionStorage.getItem(resumeKey))||{};}catch{}
const exact=['batch','index','sha','variable'].some(k=>param.has(k));
const initial=exact?{batch:param.get('batch'),index:param.get('index'),sha:param.get('sha'),
 field:param.get('variable'),day:param.get('day'),time:param.get('time'),whole:false,pinned:true}:
 {day:param.get('day'),time:param.get('time'),...resume};
function validLink(p){
 return [...param.keys()].length===6 && [...param.keys()].every(k=>param.getAll(k).length===1) &&
   /^batch_[a-f0-9]{32}$/.test(p.batch) && /^[0-9]{1,9}$/.test(p.index) && /^[0-9a-f]{64}$/.test(p.sha) &&
   /^-?[1-9][0-9]{0,8}$/.test(p.field) && /^\d\d-\d\d$/.test(p.day) && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(p.time);
}
const inflight=new Map();
let revision=0,batches=[],batch,rows=[],row,inv,objects=[],object,field,answer,position,address,restoreScroll=true;
text('host','只读 · 本机 '+location.port);
function verify(ok,reason='原结果标识或核验状态已变化，请刷新目录。'){
 if(!ok)throw Error(reason);
}
async function request(url){
 const ticket=revision;
 try{return await sharedRequest(url);}
 catch(error){if(ticket===revision)throw error;return null;}
}
function sharedRequest(url){
 if(inflight.has(url))return inflight.get(url);
 const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),35000);
 const work=fetch(url,{signal:controller.signal,cache:'no-store',redirect:'error',mode:'same-origin'})
  .then(async r=>{
   const data=await r.json();
   if(!r.ok)throw Error(data.error||'读取失败，请重新核对。');
   return data;
  }).finally(()=>{clearTimeout(timer);inflight.delete(url);});
 inflight.set(url,work);
 return work;
}
function choose(id,options,prefer,prompt){
 const el=$(id),values=options.map(([v,label])=>new Option(label,String(v)));
 el.replaceChildren(...values);
 if(prompt)el.prepend(new Option(prompt,''));
 if(prefer!=null && values.some(v=>v.value===String(prefer)))el.value=String(prefer);
 else el.selectedIndex=0;
 el.disabled=!values.length;
}
function clearFrom(id){
 for(const key of fields.slice(fields.indexOf(id)))choose(key,[]);
 if(['batch','case'].includes(id))text('source','');
 if(['batch','case','category'].includes(id))text('scope','');
 text('limits','');text('timing','');$('clock').disabled=true;$('allDay').hidden=true;
}
function pending(message){
 revision++;answer=null;
 $('roof-link').href='/research-flow.html';$('roof-link').textContent='研究问题 · 屋面与房间 ↗';
 $('ready').hidden=true;$('empty').hidden=false;$('warning').hidden=true;
 $('fallback').value='';$('fallback').hidden=true;text('notice','');text('task','');text('command','');
 $('position').removeAttribute('href');$('agent-probe').hidden=true;$('agent-probe').removeAttribute('href');
 text('status','');text('empty',message);
 return revision;
}
function fail(err){
 pending('读取成功之前不会生成任务。');
 if(requested.pinned)text('bound-notice','未能确认原来的读数，未替换指标或时刻。');
 const reason=err.name==='AbortError'?'本次读取超时。':err instanceof TypeError?'暂时无法读取本机结果。':err.message;
 text('warning',reason+' ');$('warning').hidden=false;
 const retry=document.createElement('button');
 retry.textContent='重新读取';retry.onclick=refresh;$('warning').append(retry);
}
function attempt(fn){
 Promise.resolve().then(fn).catch(fail);
}
function period(p){return mmdd(...p)+' 至 '+mmdd(...p.slice(2));}
function selected(){
 return {batch:$('batch').value,index:$('case').value,sha:inv?.summary_sha256,field:$('field').value,
         category:$('category').value,day:$('date').value,time:$('clock').value,whole:$('whole').checked};
}
// Keep the requested time and source through a retry, even before the selectors are populated.
let requested=initial;
async function loadIndex(previous){
 requested=previous;
 clearFrom('batch');
 if(previous.pinned){
  text('bound-notice','正在按图上位置核对原记录。');
  $('bound-notice').hidden=false;
  verify(validLink(previous),'读数地址不完整，请回到原图或重新选择。');
 }
 const ticket=pending('正在读取本机结果索引…');
 const data=await request('/api/result-index');
 if(ticket!==revision)return;
 batches=data.batches.filter(b=>b.record && /^batch_[a-f0-9]{32}$/.test(b.id));
 if(!batches.length)return pending('本工作区还没有已登记的计算批次。');
 if(previous.pinned)verify(batches.some(b=>b.id===previous.batch),'找不到图中批次，未选择其他结果。');
 choose('batch',batches.map(b=>[b.id,`${b.record.name} · v${b.record.revision} · ${b.id.slice(-8)}`]),
        previous.batch, batches.length>1||previous.batch&&!batches.some(b=>b.id===previous.batch)?'请选择已保存批次':null);
 return selectBatch(previous);
}
async function selectBatch(previous={}){
 requested={...previous,batch:$('batch').value};
 clearFrom('case');
 batch=batches.find(b=>b.id===$('batch').value);
 if(!batch)return pending('请选择具体批次，避免不同版本或重跑结果混用。');
 const ticket=pending('正在核对这份批次的地点和算例…');
 const summary=await request('/api/execution/'+batch.id+'/summary');
 if(ticket!==revision)return;
 verify(summary.id===batch.id&&summary.record_id===batch.record.id&&summary.revision===batch.record.revision);
 rows=summary.results;
 if(!rows.length)return pending('这份批次还没有算例结果。');
 if(previous.pinned)verify(rows.some(r=>String(r.index)===previous.index),'原算例序号已失效，请回到批次核对。');
 choose('case',rows.map(r=>[r.index,`${r.city} · 算例 ${r.index+1} · ${r.status_label}`]),previous.index,rows.length>1?'请选择地点和算例':null);
 return selectCase(previous);
}
async function selectCase(previous={}){
 requested={...previous,batch:$('batch').value,index:$('case').value};
 clearFrom('category');text('source','');
 row=rows.find(r=>String(r.index)===$('case').value);
 if(!row)return pending('请选择一个具体地点和算例。');
 const ev=row.evidence;
 if(!row.accepted||row.review_info)return pending('当前状态为「'+row.status_label+'」，请先从批次查看核验记录和用途，不生成通用取数任务。');
 if(ev?.batch_id!==batch.id||ev.index!==row.index)return pending('该项引用其他结果，请切换到实际取值批次'+(ev?.batch_id?'（尾号 '+ev.batch_id.slice(-8)+'）':'')+'。');
 if(ev.data_retention?.mode==='summary_retained')return pending('只保留了摘要，无法从摘要还原测点时序。');
 const ticket=pending('正在核对原件，读取这个算例的输出目录…');
 const data=await request('/api/result-timeline/inventory?'+new URLSearchParams({batch:batch.id,index:row.index}));
 if(ticket!==revision)return;
 verify(data.batch===batch.id&&data.index===row.index&&data.summary_sha256===ev.result_sha256&&
        data.step_minutes===row.step_minutes&&!data.review_info&&['passed','reused'].includes(data.registered_status));
 inv=data;
 text('source',period(inv.period)+' · 求解 '+inv.step_minutes+' 分钟 · '+inv.acceptance_note+' · 批次尾号 '+inv.batch.slice(-8));
 if(previous.sha&&previous.batch===inv.batch&&Number(previous.index)===inv.index&&previous.sha!==inv.summary_sha256){
  sessionStorage.removeItem(resumeKey);
  return pending('之前的结果已发生变化。请重新打开此页，按新目录重新选取读数。');
 }
 const same=previous.sha===inv.summary_sha256&&previous.batch===inv.batch&&Number(previous.index)===inv.index;
 if(!same)previous=previous.sha?{}:{day:previous.day,time:previous.time};
 const surface=new Map(inv.objects.surfaces.map(s=>[s.name.toUpperCase(),s]));
 const zones=new Set(inv.objects.zones.map(z=>z.toUpperCase()));
 const grouped=new Map();
 for(const v of inv.dictionary){
  if(!priority.includes(v.ReportingFrequency)||v.IsMeter||!['Avg','Sum'].includes(v.Type))continue;
  const key=v.KeyValue||'',k=key.toUpperCase();
  if(!grouped.has(k)){
   const s=surface.get(k);
   const kind=s?(s.kind==='Wall'?(s.outdoors?'外墙':'其他墙面'):({Roof:s.outdoors?'屋面':'顶棚',Door:'门',Floor:'楼地面',Window:'窗'}[s.kind]||'表面')):
    zones.has(k)?'房间 / 热区':v.Name==='Schedule Value'?'作息':k==='ENVIRONMENT'?'室外环境':'其他对象';
   grouped.set(k,{key,kind,zone:s?.zone,probe:s?.outdoors&&s.zone&&['Roof','Wall'].includes(s.kind),vars:[]});
  }
  grouped.get(k).vars.push(v);
 }
 const ranked=['屋面','外墙','房间 / 热区','窗','门','楼地面','其他墙面','表面','室外环境','其他对象','作息'];
 objects=[...grouped.values()].sort((a,b)=>ranked.indexOf(a.kind)-ranked.indexOf(b.kind)||a.key.localeCompare(b.key,'zh-CN',{numeric:true}));
 if(!objects.length)return pending('未找到可读取的固定频率或汇总指标。');
 const counts=new Map();
 for(const [id,g] of objects.entries()){
  g.id=id;
  g.vars.sort((a,b)=>priority.indexOf(a.ReportingFrequency)-priority.indexOf(b.ReportingFrequency)||
       (b.Name===heat)-(a.Name===heat)||num(a)-num(b));
  counts.set(g.kind,(counts.get(g.kind)||0)+1);
 }
 text('scope','仅列已保存数据的对象 · '+objects.length+' 个对象，'+objects.reduce((sum,g)=>sum+g.vars.length,0)+' 条序列');
 const restored=objects.find(g=>g.vars.some(v=>String(num(v))===previous.field));
 if(previous.pinned)verify(restored,'图上的变量已无法定位，请在原结果核对。');
 choose('category',[...counts].map(([key,n])=>[key,key+'（'+n+'）']),restored?.kind);
 return selectCategory(previous,restored);
}
function selectCategory(previous={},restored){
 const list=objects.filter(g=>g.kind===$('category').value);
 choose('object',list.map(g=>[g.id,(g.key||'全局')+(g.zone?' · '+g.zone:'')]),restored?.id);
 return selectObject(previous);
}
function selectObject(previous={}){
 object=objects[+$('object').value];
 const freq=v=>v.ReportingFrequency==='Zone Timestep'?inv.step_minutes+' 分钟':frequencies[v.ReportingFrequency];
 choose('field',object.vars.map(v=>[num(v),`${title(v)} · ${freq(v)} · ${trUnit(v.Units)} · #${num(v)}`]),previous.field);
 return selectField(previous);
}
function selectField(previous={}){
 field=object.vars.find(v=>String(num(v))===$('field').value);
 const fine=['Zone Timestep','Hourly'].includes(field.ReportingFrequency);
 const full=field.ReportingFrequency==='Run Period',monthly=field.ReportingFrequency==='Monthly';
 const options=[],p=inv.period,finish=Date.UTC(2025,p[2]-1,p[3]);
 for(let t=Date.UTC(2025,p[0]-1,p[1]);t<=finish;t+=86400000){
  const day=new Date(t).toISOString().slice(5,10),last=options.at(-1);
  if(last&&(full||monthly&&last[0].slice(0,2)===day.slice(0,2)))last[1]=day;
  else options.push([day,day]);
 }
 text('limits','#'+num(field)+' · '+field.Name+' · '+(field.Type==='Avg'?'区间均值':'区间累计')+
  (object.kind==='屋面'&&!object.vars.some(v=>v.Name==='Surface Outside Face Temperature')?'。此屋面未保存外表面温度。':''));
 text('dayLabel',monthly||full?'实际统计时段':'模拟日期');
 if(previous.pinned)verify(fine&&options.some(([day])=>day===previous.day),'该日期或频率不支持按时刻定位，未使用其他记录。');
 choose('date',options.map(([a,b])=>[a,a===b?a:a+' 至 '+b]),previous.day??$('date').value);
 $('date').dataset.ends=JSON.stringify(Object.fromEntries(options));
 $('allDay').hidden=$('when').hidden=!fine;
 $('whole').checked=previous.whole??$('whole').checked;
 $('clock').value=previous.time||$('clock').value||'12:00';
 return selectTime();
}

const drafts=new Map();
let currentKey='';
async function selectTime(){
 const ticket=pending('正在核对原始时段和实际读数…');
 const start=$('date').value,end=JSON.parse($('date').dataset.ends)[start];
 const precise=!$('when').hidden&&!$('whole').checked;
 $('clock').disabled=!precise;
 if(precise&&!$('clock').value)return pending('请选择当地时刻，或改为查看全天汇总。');
 const q={batch:inv.batch,index:inv.index,variable:num(field),start,end,sha:inv.summary_sha256};
 if(precise)q.time=$('clock').value;
 const url='/api/result-timeline/reading?'+new URLSearchParams(q);
 text('timing',precise?'按原模拟当地时间定位到覆盖该时刻的区间。':'按已保存区间的统计方式读取。');
 const a=await request(url);
 if(ticket!==revision)return;
 verify(a.summary_sha256===inv.summary_sha256&&a.sql_sha256===inv.sql_sha256&&a.batch===inv.batch&&a.index===inv.index&&
  a.object===field.KeyValue&&a.name===field.Name&&a.variable===num(field)&&a.statistic===field.Type&&
  a.unit===field.Units&&a.frequency===field.ReportingFrequency&&Number.isFinite(a.value)&&a.position.startsWith('/?panel=case&'));
 answer=a;
 address=new URL(url,location.origin).href;
 position=new URL(a.position,location.origin).href;
 currentKey=url;
 $('extra').value=drafts.get(currentKey)||'';
 $('extra').placeholder=a.direction?'例如，能否从这个热流推算房间的制冷需求？':'例如，这个读数能说明什么？还需要哪些证据？';
 $('position').href=position;
 const [m1,d1,m2,d2]=inv.period;
 if(object.probe&&Date.UTC(2025,m2-1,d2)-Date.UTC(2025,m1-1,d1)<31*86400000){
  $('agent-probe').href=position+'&probe=1';$('agent-probe').hidden=false;
 }
 if(requested.pinned)text('bound-notice','已定位到图中区间 · 指标 #'+a.variable+' · '+a.interval);
 const focus=({'Surface Outside Face Temperature':'outside','Surface Inside Face Temperature':'inside',[heat]:'inward'})[a.name];
 const roof=object.kind==='屋面' && focus && ['Zone Timestep','Hourly'].includes(a.frequency);
 $('roof-link').href=roof?'/research-flow.html?'+new URLSearchParams({batch:a.batch,index:a.index,sha:a.summary_sha256,
  city:a.city,surface:a.object,focus,frequency:a.frequency==='Hourly'?'Hourly':'Timestep',start,end}):'/research-flow.html';
 $('roof-link').textContent=roof?'核对这面屋顶和相邻房间 ↗':'研究问题 · 屋面与房间 ↗';
 text('timing','实际覆盖 '+a.interval+' · '+a.samples+' 个原始区间');
 text('status','已核对原结果');
 text('measure',object.kind+' '+(object.key||'全局')+' · '+title(field));
 text('answer',a.value.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:4})+' '+trUnit(a.unit));
 text('meta',a.interval+' · '+(a.statistic==='Avg'?'均值':'累计')+(a.direction?'。'+a.direction:''));
 text('command',"Invoke-RestMethod -Uri '"+address+"'");
 $('empty').hidden=true;$('ready').hidden=false;
 compose();
 try{sessionStorage.setItem(resumeKey,JSON.stringify(selected()));}catch{}
 if(restoreScroll){
  restoreScroll=false;
  if(resume.sha===inv.summary_sha256){
   $('proof').open=!!resume.open;
   requestAnimationFrame(()=>window.scrollTo(0,Number(resume.top)||0));
  }
 }
}
function compose(){
 if(!answer)return;
 const a=answer;
 const spec=object.kind+' '+(a.object||'全局')+' 的'+title(field);
 const ask='请核对'+a.city+'，'+a.interval+'，'+spec+'的'+(a.statistic==='Avg'?'均值':'累计值')+'，注明单位'+(a.direction?'和正负方向':'')+'。';
 text('question',ask);
 const extra=$('extra').value.trim();
 const parts=[ask];
 if(extra)parts.push('我的补充问题：'+extra);
 parts.push('请只读下方本机地址，可直接用浏览器或 PowerShell 的 Invoke-RestMethod。请勿扫描工作区、补算、提交或采用。',
  address,
  batch.record.name+' v'+batch.record.revision+' · '+a.batch+' · 算例索引 '+a.index+' · 原模拟当地时间',
  '请核对 object、variable、interval 和 statistic。指标 #'+a.variable+' · '+a.name+' · '+a.statistic+' · '+trUnit(a.unit)+' · '+frequencies[a.frequency]+(a.saved_minutes?'（'+a.saved_minutes+' 分钟）':'')+'。',
  '按 value 和 samples 作答，附来源链接。若缺失、来源变化或无法连接，请说明，勿用其他对象替代。',
  '回看位置 '+position);
 text('task',parts.join('\n'));
 $('notice').textContent='';$('fallback').hidden=true;
}
async function copy(value,kind){
 if(!answer)return;
 const current=revision;
 try{
  await navigator.clipboard.writeText(value);
  if(current===revision)text('notice','已复制'+kind+'。仅在能访问此工作台的本机使用。');
 }catch{
  if(current!==revision)return;
  text('notice','浏览器未允许复制，请手动复制下方文字。');
  const t=$('fallback');t.hidden=false;t.value=value;t.focus();t.select();
 }
}
function releasePosition(){
 $('bound-notice').hidden=true;
 if(requested.pinned)requested={};
 if(exact && location.search){
  history.replaceState(null,'',location.pathname);
  resumeKey='agent-catalog-v1:'+location.pathname;
 }
}
function refresh(){
 const prev=requested.pinned?requested:$('field').value?selected():requested;
 attempt(()=>loadIndex(prev));
}
$('refresh').onclick=refresh;
for(const [id,fn] of Object.entries({batch:selectBatch,case:selectCase,category:selectCategory,
  object:selectObject,field:selectField,date:selectTime,whole:selectTime})){
 $(id).onchange=()=>{releasePosition();attempt(()=>fn());};
}
$('clock').oninput=()=>{releasePosition();attempt(selectTime);};
$('extra').oninput=()=>{
 if(!answer)return;
 drafts.set(currentKey,$('extra').value);
 if(drafts.size>20)drafts.delete(drafts.keys().next().value);
 compose();
};
$('copy').onclick=()=>copy($('task').textContent,'任务与来源');
$('link').onclick=()=>copy(address,'取数地址');
$('copyCommand').onclick=()=>copy($('command').textContent,'只读命令');
window.addEventListener('pagehide',()=>{
 if(!answer)return;
 try{sessionStorage.setItem(resumeKey,JSON.stringify({...selected(),top:scrollY,open:$('proof').open}));}catch{}
});
window.addEventListener('pageshow',e=>{if(e.persisted)refresh();});
attempt(()=>loadIndex(initial));

