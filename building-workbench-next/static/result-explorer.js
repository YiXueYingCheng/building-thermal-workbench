'use strict';

// Links identify a registered result, never a file or a request to calculate.
function explorerEntry(ref,side=''){
 if(!ref?.batch_id||!ref.result_sha256)return '';
 const parent=ref.original_failure;
 const selected=parent?` data-parent-batch="${esc(parent.batch_id)}" data-parent-index="${Number(parent.index)}"`:'';
 const caption=(side?esc(side)+' · ':'')+'数据探索';
 if(ref.data_retention?.mode==='summary_retained')return '<span class="muted">'+esc(side)+'仅保留摘要，时序不可读</span>';
 return `<button class="${side?'':'primary '}rx-entry" data-explore="${esc(ref.batch_id)}" data-index="${Number(ref.index)}" data-sha="${esc(ref.result_sha256)}"${selected}>${caption}</button>`;
}
function explorerPin(p){
 const sha=p.get('sha'),vars=(p.get('variables')||'').split(','),start=p.get('start'),end=p.get('end');
 const point=p.get('point')??'0',bin=p.get('bin')||'raw';
 if(p.get('explorer')!=='1'||!/^([a-f0-9]{64})$/.test(sha||'')||vars.length>4||
    vars.some(v=>!/^[-]?[1-9]\d{0,8}$/.test(v))||new Set(vars).size!==vars.length||
    ![start,end].every(d=>/^\d\d-\d\d$/.test(d||''))||!/^\d{1,5}$/.test(point)||
    !['raw','hour','day'].includes(bin))throw Error('读数位置不完整，请从原结果重新复制。');
 return {sha,ids:vars.map(Number),start,end,point:Number(point),bin,mode:p.get('by')==='metric'&&p.get('probe')!=='1'?'metric':'object',probe:p.get('probe')==='1',locate:p.get('locate')==='1'};
}

const openExplorer=(()=>{
 const cache=new Map(), keyOf=r=>r.ReportDataDictionaryIndex, freqOf=r=>r.ReportingFrequency;
 const inside='Surface Inside Face Temperature',outside='Surface Outside Face Temperature',
       flux='Surface Inside Face Conduction Heat Transfer Rate per Area',air='Zone Mean Air Temperature';
 const names={[inside]:'内表面温度',[outside]:'外表面温度',[flux]:'内表面导热流密度',[air]:'房间平均空气温度'};
 const freqs=rtQueryable;
 const unit=r=>({C:'°C','W/m2':'W/m²','J/m2':'J/m²'}[r.Units]||r.Units||'无量纲');
 const type=r=>r.Type==='Avg'?'均值':r.Type==='Sum'?'累计':r.Type;
 const metricLabel=r=>rtControlName(r.Name)||r.display?.label||(Object.hasOwn(names,r.Name)?names[r.Name]:rtVariableName(r.Name));
 const label=r=>metricLabel(r)+(r.duplicate?' #'+keyOf(r):'');
 const originalIds=rtSqlIds, numberLabel=rtSqlLabel;
 const fmt=n=>n!==0&&Math.abs(n)<.0001?Number(n.toPrecision(4)).toString():
   n.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:4});

 const canon=s=>String(s||'').trim().toUpperCase();
 const time=n=>rtMD(Math.floor(n/60),n%60).replace('-',':');
 const opt=(v,t,chosen)=>`<option value="${esc(v)}"${v===chosen?' selected':''}>${esc(t)}</option>`;
 const md=(m,d)=>rtMD(m,d);
 const dates=period=>{
  const a=[];
  for(let t=Date.UTC(2025,period[0]-1,period[1]);t<=Date.UTC(2025,period[2]-1,period[3]);t+=86400000)
   a.push(new Date(t).toISOString().slice(5,10));
  return a;
 };
 const span=(inv,f)=>({'Zone Timestep':inv.step_minutes,Hourly:60,Daily:1440})[f];
 const freqLabel=(inv,f)=>f==='Zone Timestep'?'逐步 · '+inv.step_minutes+' min':rtFreq[f]||f;
 function build(inv){
  const groups=new Map(),byId=new Map(),seen=new Map();
  function get(key){
   const k=canon(key);
   if(!groups.has(k))groups.set(k,{key:key||'全局',kind:'其他对象',vars:[]});
   return groups.get(k);
  }
  for(const item of inv.dictionary){
   const r={...item};
   if(!freqs.includes(freqOf(r))||r.IsMeter)continue;
   const k=JSON.stringify([canon(r.KeyValue),r.Name,freqOf(r)]);
   if(seen.has(k)){r.duplicate=true;seen.get(k).duplicate=true;}else seen.set(k,r);
   get(r.KeyValue).vars.push(r);byId.set(keyOf(r),r);
  }
  for(const z of inv.objects?.zones||[])get(z).kind='房间 / 热区';
  for(const r of inv.objects?.surfaces||[]){
   const g=get(r.name);
   g.kind=r.kind==='Wall'?(r.outdoors?'外墙':'其他墙面'):({Roof:r.outdoors?'屋面':'顶棚',Window:'窗',Door:'门',Floor:'楼地面'}[r.kind]||r.kind||'表面');
   g.zone=r.zone;g.surface=true;g.eligible=!!(r.outdoors&&r.zone&&['Wall','Roof'].includes(r.kind));
  }
  const order=['屋面','外墙','房间 / 热区','窗','门','其他墙面','楼地面'];
  const score=g=>(g.vars.length?0:100)+(order.includes(g.kind)?order.indexOf(g.kind):10);
  const list=[...groups.values()].sort((a,b)=>score(a)-score(b)||a.key.localeCompare(b.key,'zh-CN',{numeric:true}));
  list.forEach((v,i)=>v.pos=i);
  const g=list.find(g=>g.vars.some(r=>r.Name===inside&&freqOf(r)==='Zone Timestep'))||list.find(g=>g.vars.length);
  if(!g)throw Error('没有可按固定间隔读取的逐步、逐时、逐日或汇总记录。');
  const search=[...byId.values()].map(r=>searchable(r,groups.get(canon(r.KeyValue)),inv));
  const metrics=new Map();
  for(const r of byId.values()){
   if(!metrics.has(r.Name))metrics.set(r.Name,[]);
   metrics.get(r.Name).push(r);
  }
  const namesByLabel=new Map();
  for(const rows of metrics.values()){
   const name=metricLabel(rows[0]);
   namesByLabel.set(name,(namesByLabel.get(name)||0)+1);
  }
  const metricNames=[...metrics.entries()].map(([key,rows])=>{
   const text=metricLabel(rows[0]);
   return [key,namesByLabel.get(text)>1?text+' · '+key:text];
  }).sort((a,b)=>a[1].localeCompare(b[1],'zh-CN',{numeric:true}));
  return {inv,list,byId,groups,g,days:dates(inv.period),search,metrics,metricNames,mode:'object'};
 }
 function defaults(x,g,f){
  x.g=g;x.f=f||freqs.find(v=>g.vars.some(r=>freqOf(r)===v))||'Zone Timestep';
  const len=span(x.inv,x.f),initial=len?Math.min(31,Math.floor(12000*len/1440),x.days.length):x.days.length;
  x.start=x.days[0];x.end=x.days[initial-1];x.bin='raw';
  const rows=g.vars.filter(r=>freqOf(r)===x.f);
  x.targetQuery='';x.metric=null;
  x.ids=[...rows].sort((a,b)=>(a.Name===inside?-2:a.Name===flux?-1:0)-(b.Name===inside?-2:b.Name===flux?-1:0)).slice(0,2).map(keyOf);
 }
 function restorePin(x,p){
  x.wider=null;
  const rows=p.ids.map(id=>x.byId.get(id)||[...x.byId.values()].find(r=>r.source_sql_ids?.includes(id)));
  if(rows.some(r=>!r||freqOf(r)!==freqOf(rows[0]))||!x.days.includes(p.start)||!x.days.includes(p.end))
    throw Error('原指标或时段与这份结果不一致。');
  x.g=x.groups.get(canon(rows[0].KeyValue));x.f=freqOf(rows[0]);
  x.mode=p.mode||'object';x.targetQuery='';x.metric=rows[0].Name;
  const ids=rows.map(keyOf);
  if(new Set(ids).size!==ids.length)throw Error('这些编号对应同一条已核实相同的序列，请只选一次。');
  Object.assign(x,{ids,start:p.start,end:p.end,bin:p.bin,query:'',pinned:true,point:p.point,requested:p.point});
 }
 function key(x){return JSON.stringify([x.inv.view_token,x.ids,x.start,x.end,x.bin]);}
 function intervals(x){
  const n=span(x.inv,x.f);
  if(!n||x.ids.some(id=>!['Avg','Sum'].includes(x.byId.get(id).Type)))return [];
  return [['hour',60,'按小时'],['day',1440,'按日']].filter(([,m])=>m>n&&m%n===0);
 }
 function invalid(x){
  if(new Set(x.ids).size!==x.ids.length)return '同一个变量编号只能选一次。';
  if(!x.ids.length)return x.mode==='metric'?'请先勾选要查看的对象。':'请至少勾选一个已保存的指标。';
  const i=x.days.indexOf(x.start),j=x.days.indexOf(x.end);
  if(i<0||j<i)return '结束日期不能早于开始日期。';
  if(x.bin!=='raw'&&!intervals(x).some(([b])=>b===x.bin))return '当前记录不支持所选汇总间隔。';
  const minutes=span(x.inv,x.f);
  if(minutes){
   const max=Math.min(31,Math.floor(12000*minutes/1440));
   if(j-i+1>max)return '此频率一次最多读取 '+max+' 天，请缩短日期范围。';
  }else if(x.f==='Run Period'?(i||j!==x.days.length-1):
    (i&&x.start.slice(3)!=='01')||(j<x.days.length-1&&x.days[j+1].slice(3)!=='01'))
    return '请选择完整的已保存统计时段。';
  return '';
 }
 function align(x,answers){
  const ref=answers[0].rows,minutes=span(x.inv,x.f),size=x.bin==='raw'?1:(x.bin==='hour'?60:1440)/minutes;
  if(answers.length!==x.ids.length||!ref.length||ref.length%size||answers.some((a,i)=>keyOf(a.variable)!==x.ids[i]||a.summary_sha256!==x.inv.summary_sha256||
   a.rows.length!==ref.length||a.rows.some((r,i)=>r.TimeIndex!==ref[i].TimeIndex||r.label!==ref[i].label||!Number.isFinite(r.Value))))
   throw Error('各列的时间或来源不一致，无法联动。');
  const result=[];
  for(let i=0;i<ref.length;i+=size){
   const end=ref[i+size-1],stamp=end.label;
   let range=stamp;
   if(minutes){
    const n=Number(stamp.slice(-5,-3))*60+Number(stamp.slice(-2));
    range=stamp.slice(0,6)+time(n-size*minutes)+'–'+time(n);
   }
   const values=answers.map(a=>{
    if(size===1)return a.rows[i].Value;
    const total=a.rows.slice(i,i+size).reduce((s,r)=>s+r.Value,0);
    return a.variable.Type==='Sum'?total:total/size;
   });
   result.push({range,values,first:ref[i].TimeIndex,last:end.TimeIndex,count:size});
  }
  return result;
 }
 let dlg,active,serial=0;
 const find=q=>dlg.querySelector(q);
 const isCurrent=(x,id)=>active===x&&serial===id&&dlg.open;
 const warn=msg=>{const node=find('[data-rx-message]');if(node)node.textContent=msg;};
 function remember(){
  if(active?.inv&&find('.rx-controls')){
   active.scroll=find('.rx-scroll').scrollTop;
   if(active.place?.open)active.mapScroll=find('.rx-location')?.scrollTop;
   active.hitScroll=find('.rx-hits').scrollTop;
   const list=find('.rx-checks');
   if(list)active.checkScroll={name:list.dataset.scope,top:list.scrollTop};
   const table=find('.rx-original');
   if(table&&active.data)active.tableScroll={top:table.scrollTop,left:table.scrollLeft,page:+table.dataset.page};
   active.more=[...dlg.querySelectorAll('details[data-rx-detail][open]')].map(n=>n.dataset.rxDetail);
  }
 }
 function resetPlot(x){
  x.pin=null;x.rawPage=null;x.answers=null;x.tableScroll=null;x.wider=null;
  x.requested=null;x.point=0;x.pinned=false;x.data=null;x.error='';x.reading=false;x.wanted=false;
  if(!intervals(x).some(([b])=>b===x.bin))x.bin='raw';
  ++serial;
 }
 function close(){
  remember();++serial;const trigger=active?.trigger;active=null;dlg.close();
  if(trigger?.isConnected)trigger.focus({preventScroll:true});
 }
 function head(x){
  return `<header class="viewer-head"><div><h2 id="rx-title">${esc(x.inv?.city||'算例')} · 数据探索</h2>
  <p>${esc(x.caption)}${x.inv?'　'+monthPeriodText(x.inv.period)+' · 求解 '+Number(x.inv.step_minutes)+' min':''}</p></div>
  <button data-rx="close" autofocus>${x.trigger?.closest?.('.batch-export-dialog')?'返回批次包':'返回'}</button></header>`;
 }
 function originText(x){
  const d=x.inv,parent=x.ref?.original_failure;
  const at=(batch,index)=>`${batch} · 算例 ${index+1}（从 1 起，索引 ${index} 从 0 起）`;
  return (parent?`所选父批 ${at(parent.batch_id,parent.index)}　补算`:'')+'取值批次 '+at(d.batch,d.index);
 }
 function csvName(x){
  const d=x.inv;
  return `${d.city}_算例${d.index+1}_${x.start}_${x.end}_${freqLabel(d,x.f)}_${x.bin}_${x.ids.join('_')}.csv`.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_');
 }
 function exportScope(x){
  const d=x.inv,n=x.data.length,parent=x.ref?.original_failure;
  const items=x.ids.map(id=>{
   const r=x.byId.get(id),display=rtSeriesUnit(r);
   const units=r.Units||'无量纲';
   return `<li><b>${esc(r.KeyValue||'全局')}</b> · ${esc(label(r))} · ${esc(type(r))} · ${esc(units)}
    ${display.unit!==units?' → '+esc(display.unit):''} <small>${esc(numberLabel(r))}${r.SharedSchedule?' · 共用 '+esc(r.SharedSchedule)+' #'+r.SourceDictionaryIndex:''}</small></li>`;
  });
  return `<section class="rx-export">
   <b>本次 CSV · ${esc(d.city)} · ${esc(x.start)} 至 ${esc(x.end)}</b>
   <p>${esc(freqLabel(d,x.f))} → ${binName(x)} · <span class="rx-count">${n} 个区间 × ${x.ids.length} 条序列 = ${n*x.ids.length} 行</span></p>
   <ul>${items.join('')}</ul>
   <p>${x.bin==='raw'?'按原频率导出。':'导出图上汇总值。要逐条读数，请把显示间隔改为「原记录」后重新查看。'}光标只标记所在区间。</p>
   ${parent?`<p>所选父批 · 算例 ${parent.index+1} → 补算取值批次 · 算例 ${d.index+1}（均从 1 起）</p>`:''}
   <details data-rx-detail="columns"><summary>文件、字段与来源</summary>
    <p>${esc(csvName(x))}</p>
    <p>${esc(originText(x))}</p>
    <p>object / name 为对象与变量。interval、source_count 为区间和原始点数。value / units 沿用原单位，display_value / display_unit 为换算列。selected=1 标记当前区间。</p>
    <p>batch、case_index 指实际取值批次和从 0 起的索引。${parent?'selected_batch、selected_case_index 指所选父批和从 0 起的索引。':''}另附核验状态、用途、结果与 SQL 校验值。${x.ids.some(id=>x.byId.get(id).source_sql_ids)?'equivalent_sql_ids 列出已核实相同的原编号，只计一条序列。':''}</p>
   </details>
   <div class="actions"><button class="primary" data-rx="csv">导出当前数据 CSV</button></div>
   <small>全批标准明细请到批次结果选「导出本批数据包」。整栋逐日显热请从温控算例的「查看冷热图」核对全部系统。</small>
  </section>`;
 }
 function source(x){
  const d=x.inv;
  return `<details data-rx-detail="source"><summary>来源与核验 · ${esc(d.acceptance_note)}</summary>
   <p>${esc(x.caption)} · ${esc(originText(x))}</p>
   <p>结果 SHA-256　${esc(d.summary_sha256)}<br>SQL SHA-256　${esc(d.sql_sha256)}</p>
   <p>${d.model_sha256?'模型 SHA-256　'+esc(d.model_sha256):'未能核实运行模型，仅使用本库记录。'}</p><p>${esc(d.note)}${d.dictionary.some(r=>r.IsMeter)?' 表计仅在原清单列示，不用于联动或推算碳排放。':''}${d.objects?.partial?' 对象索引只列前一万项。':''}</p></details>`;
 }
 function entryRange(x){
  if(x.pin?.rangeNote)return `<p class="muted" role="status">${esc(x.pin.rangeNote)}</p>`;
  const m=x.trigger?.closest?.('#result-timeline')?.querySelector('#rt-month')?.value;
  if(!m||x.pin)return '';
  return `<p class="muted">概览位于 ${Number(m)} 月。数据探索有独立选区，当前为 ${esc(x.start)} 至 ${esc(x.end)}。可在“选择对象与时段”调整。</p>`;
 }
 function info(x){
  const count=new Set(x.list.filter(g=>g.surface&&g.vars.some(r=>r.Name.startsWith('Surface ')))).size;
  return `<div class="rx-stats"><div><small>全库已登记频率</small><b>${freqs.filter(f=>x.inv.coverage.some(v=>v.frequency===f)).map(f=>esc(freqLabel(x.inv,f))).join(' / ')}</b></div>
   <div><small>已记录表面</small><b>${count} 面</b></div>
   <div><small>已登记分层测点</small><b>${x.inv.stack_selections?.length||0} 项</b></div>
   ${x.inv.variable_outputs?`<div><small>全变量试验 · 非表计</small><b>${x.inv.variable_outputs.series.toLocaleString('zh-CN')} 条逐步序列</b>${x.inv.variable_outputs.raw_series?`<small>同一对象下逐值相同的 ${x.inv.variable_outputs.raw_series-x.inv.variable_outputs.series} 条已合并，原编号可查</small>`:''}</div>`:''}</div>`;
 }
 const norm=s=>String(s??'').normalize('NFKC').trim().toLowerCase();
 function searchable(r,g,inv){
  const d=r.display||{},terms=[metricLabel(r),d.label,...(d.aliases||[])].map(norm);
  const members=[r.KeyValue,g.zone,d.zone].map(norm);
  const fields=[...terms,...members,g.kind,d.kind,r.Name,r.Units,unit(r),type(r),freqLabel(inv,freqOf(r)),freqOf(r),
    g.kind==='屋面'?'屋顶 房顶':'',g.kind==='房间 / 热区'?'室内 房间':''];
  return {members,terms,text:norm(fields.join(' ')),original:norm(r.Name),r,g};
 }
 function searchRows(x,text){
  const q=norm(text).replace(/\s+/g,' ');
  const tokens=q.replace(/^(屋顶|房顶|屋面|外墙|内墙|顶棚|楼板|外窗|内窗|地面)(?:的)?/,'$1 ')
   .replace(/(#-?\d+|(?<![a-z_])s_\d+|r\d+-\d+)/g,' $1 ').split(/[\s,，、;；·]+/).filter(Boolean);
  if(!tokens.length)return [];
  const exact=x.search.some(a=>a.original===q);
  const tests=tokens.map(t=>/^#-?\d+$/.test(t)?a=>originalIds(a.r).includes(Number(t.slice(1))):
    /^(?:s_\d+|r\d+-\d+|door_\d+|window_\d+)$/.test(t)?a=>a.members.includes(t):a=>a.text.includes(t));
  const hits=x.search.filter(a=>exact?a.original===q:tests.every(test=>test(a)));
  const rank=a=>Number(tokens.some(t=>a.terms.includes(t)))*10-freqs.indexOf(freqOf(a.r));
  return hits.sort((a,b)=>rank(b)-rank(a));
 }
 function filterObjects(x){
  const q=norm(x.query),hits=q?searchRows(x,q):[],matches=new Set(hits.map(a=>a.g));
  const objs=x.list.filter(g=>!q||matches.has(g)||norm([g.kind,g.key,g.zone].join(' ')).includes(q));
  if(find('#rx-object'))find('#rx-object').innerHTML=(objs.includes(x.g)?'':opt('','选择匹配对象',''))+
   objs.map(g=>opt(String(g.pos),g.kind+' · '+g.key+(g.vars.length?'':'（无记录）'),g===x.g?String(g.pos):'')).join('');
  const box=find('.rx-hits');
  box.hidden=!q;
  find('#rx-match').textContent=!q?'':hits.length?hits.length.toLocaleString('zh-CN')+' 条匹配 · 点击单独查看':
    '这份结果没有匹配的可读记录。请核对对象或换个关键词。';
  if(!q){box.replaceChildren();return;}
  box.innerHTML=hits.slice(0,x.limit||30).map(({r,g})=>{
    const d=r.display||{},name=d.kind||g.kind,z=d.zone||g.zone;
    const obj=[name,r.KeyValue,z&&z!==r.KeyValue&&!name.includes(z)?'相邻 '+z:''].filter(Boolean).join(' · ');
    return '<button type="button" data-rx-hit="'+keyOf(r)+'"><span><b>'+esc(label(r))+'</b> · '+esc(unit(r))+'<small>'+esc(obj)+'</small></span>'+
     '<span>'+esc(freqLabel(x.inv,freqOf(r)))+' · '+esc(type(r))+' · '+esc(numberLabel(r))+'<small>'+esc(r.Name)+'</small></span></button>';
  }).join('')+(hits.length>(x.limit||30)?'<button data-rx="more">再显示 30 条</button>':'');
  if(!hits.length)box.innerHTML='<small>没有用其他对象代替。可在下方切换查找方式，或按对象核对补测范围。</small>';
  box.scrollTop=x.hitScroll||0;
 }
 function chooseHit(x,id){
  const r=x.byId.get(id);
  if(!r)return;
  const same=freqOf(r)===x.f,range=[x.start,x.end];
  defaults(x,x.groups.get(canon(r.KeyValue)),freqOf(r));
  if(same)[x.start,x.end]=range;
  x.ids=[id];x.metric=r.Name;resetPlot(x);
  if(invalid(x))return render(x);
  void read(x,true);
 }
 function canPreview(x,tier=null){
  return (tier==='variables'||x.g.eligible)&&x.days.length<=31&&['passed','reused'].includes(x.inv.registered_status)&&!x.inv.review_info;
 }
 function showScope(x,button,tier=null){
  if(!canPreview(x,tier))return;
  const valid=id=>x.byId.has(id)&&freqOf(x.byId.get(id))==='Zone Timestep';
  showProbePreview(x.inv,x.g,button,valid,id=>{
   if(active!==x||!valid(id))return;
   const start=x.start,end=x.end;
   const point=x.f==='Zone Timestep'&&x.bin==='raw'&&x.data?x.point:0;
   defaults(x,x.g,'Zone Timestep');
   const limit=Math.min(31,Math.floor(12000*x.inv.step_minutes/1440));
   if(x.days.indexOf(end)>=x.days.indexOf(start)){
    x.start=start;x.end=x.days[Math.min(x.days.indexOf(end),x.days.indexOf(start)+limit-1)];
   }
   x.ids=[id];resetPlot(x);x.point=point;x.pinned=true;
   void read(x,true);
  },null,tier);
 }
 function metricRows(x){
  const query=norm(x.targetQuery);
  return x.metrics.get(x.metric).filter(r=>freqOf(r)===x.f&&(!query||norm(r.KeyValue).includes(query)||originalIds(r).some(id=>'#'+id===query)));
 }
 function checks(x,rows){
  const byMetric=x.mode==='metric';
  return rows.map(r=>`<label><input type="checkbox" data-rx-id="${keyOf(r)}" ${x.ids.includes(keyOf(r))?'checked':x.ids.length>=4?'disabled':''}>
   <span>${esc(byMetric?(r.KeyValue||'全局')+' · '+numberLabel(r):label(r)+(r.source_sql_ids?' · '+numberLabel(r):''))} <small>${esc(unit(r))} · ${esc(type(r))}</small></span></label>`).join('');
 }
 function refreshTargets(x){
  const rows=metricRows(x),node=find('.rx-checks');
  node.innerHTML=checks(x,rows);node.classList.toggle('rx-long',rows.length>10);node.scrollTop=0;
  find('#rx-count').textContent=rows.length+' 条匹配记录';
 }
 function changeMetric(x,name,f){
  const rows=x.metrics.get(name);
  const available=freqs.filter(v=>rows.some(r=>freqOf(r)===v));
  const freq=f||(available.includes(x.f)?x.f:available[0]);
  if(freq!==x.f)defaults(x,x.g,freq);
  x.metric=name;x.targetQuery='';x.query='';x.ids=[];
  const matches=metricRows(x);
  if(matches.length===1){
   x.g=x.groups.get(canon(matches[0].KeyValue));x.ids=[keyOf(matches[0])];
  }
  resetPlot(x);
 }
 function ranges(x){
  if(x.f==='Run Period')return '';
  const month=x.days.filter(d=>d.slice(0,2)===x.start.slice(0,2));
  const choices=x.f==='Monthly'?[['本月',month],['全部月份',x.days]]:
    [['首日',x.days.slice(0,1)],['前 7 天',x.days.slice(0,7)],['本月',month]];
  return `<div class="rx-ranges">${choices.map(([name,days])=>{
   const start=days[0],end=days.at(-1);
   const tooLong=span(x.inv,x.f)&&days.length*1440/span(x.inv,x.f)>12000;
   return `<button type="button" data-rx-range="${start}" data-until="${end}" title="${tooLong?'超出单次读取上限，请缩短范围':start+' 至 '+end}" ${tooLong?'disabled':''}>${name}</button>`;
  }).join('')}<small>本月按起始日所在月选取，仅限本算例时段</small></div>`;
 }
 // A map location is always bound to this inventory. The metric name, native
 // frequency, statistic and units travel with the selection, never the column number.
 const kinds={'房间 / 热区':'room','外墙':'wall','屋面':'roof'};
 const ideal=r=>r.IndexGroup==='System'&&r.Name.startsWith('Zone Ideal Loads ');
 function locationOf(x,r){
  const g=r?x.groups.get(canon(r.KeyValue)):x.g;
  if(r&&ideal(r)&&r.display?.zone)return {kind:'room',object:r.display.zone};
  return {kind:kinds[g.kind]||'room',object:kinds[g.kind]?g.key:'',unmapped:!kinds[g.kind]};
 }
 function selection(x){
  const all=x.ids.map(id=>x.byId.get(id)),byMetric=x.mode==='metric';
  const rows=byMetric?all.filter(r=>r.Name===x.metric):all;
  const at=r=>canon(r.KeyValue)===canon(x.g.key);
  const anchor=rows.find(at)||rows.at(-1);
  const chosen=anchor?x.groups.get(canon(anchor.KeyValue)):x.g;
  // A surface and its explicitly selected air series can be transferred as
  // one group. If two surfaces share that room, keep the shared series fixed.
  const oneFace=!byMetric&&chosen.eligible&&!all.some(r=>{
   const g=x.groups.get(canon(r.KeyValue));
   return g.surface&&g!==chosen&&canon(g.zone)===canon(chosen.zone);
  });
  const adjacent=r=>oneFace&&r.Name===air&&canon(r.KeyValue)===canon(chosen.zone);
  const fields=anchor?rows.filter(r=>canon(r.KeyValue)===canon(anchor.KeyValue)||adjacent(r)):[];
  if(!anchor&&byMetric){
   const sample=x.metrics.get(x.metric)?.find(r=>freqOf(r)===x.f);
   if(sample)fields.push(sample);
  }
  const location=locationOf(x,anchor||fields[0]);
  if(!anchor&&byMetric)location.object='';
  return {all,fields,adjacent,location,anchor};
 }
 function atLocation(x,scope,row){
  const object=x.groups.get(canon(row.id));
  const fail=(label,state='missing')=>({label,state,object});
  if(!object||kinds[object.kind]!==row.kind||row.kind!=='room'&&canon(row.zone)!==canon(object.zone))
   return fail('原清单和图上位置不一致，请按编号核对。','conflict');
  if(!scope.fields.length)return {state:'none',label:'选择该处指标',object};
  if(scope.location.unmapped)return fail('该指标未对应到可核对的平面位置，请按编号查看。','none');
  if((scope.location.kind==='room')!==(row.kind==='room')){
   return fail(row.kind==='room'?'墙面或屋面指标不适用于房间。':'房间指标不能当作表面读数。','none');
  }
  let group=object;
  const ids=[];
  for(const src of scope.fields){
   let g=object;
   if(scope.adjacent(src)){
    if(!object.eligible||!row.zone)return fail('无法核实相邻房间。','conflict');
    g=x.groups.get(canon(row.zone));
   }else if(ideal(src)){
    if(row.kind!=='room')return fail('请选择房间查看理想负荷系统。');
    if(row.conditioning==='unconditioned'&&!row.systems?.length)
     return fail(row.conditioning_reason||'未配空调，冷热指标不适用。','not_applicable');
    if(row.conditioning==='unknown')return fail(row.conditioning_reason||'尚未核实该房间的空调归属。','conflict');
    if(row.systems?.length!==1)return fail(row.systems?.length>1?'房间对应多套理想负荷系统，请按系统编号查看。':'尚未核实该房间的空调归属。','conflict');
    g=group=x.groups.get(canon(row.systems[0]));
   }
   const same=(g?.vars||[]).filter(r=>r.Name===src.Name);
   const matching=same.filter(r=>freqOf(r)===x.f);
   if(!matching.length){
    const coarse=same.length&&same.every(r=>freqs.indexOf(freqOf(r))>freqs.indexOf(x.f));
    return fail((coarse?'仅存较粗频率，':'')+'缺少'+freqLabel(x.inv,x.f)+'的'+metricLabel(src)+'。',coarse?'coarse':'missing');
   }
   const r=matching[0];
   if(matching.length!==1||scope.anchor&&src.duplicate||r.Type!==src.Type||r.Units!==src.Units||
      r.ScheduleName!==src.ScheduleName||ideal(r)!==ideal(src)||
      ideal(r)&&r.display?.zone&&canon(r.display.zone)!==canon(row.id))
     return fail(metricLabel(src)+' 的原编号、口径或归属需核对。','conflict');
   ids.push(keyOf(r));
  }
  return {state:'direct',label:'同频已保存',ids,group,object};
 }
 function locate(x){
  const host=find('[data-rx-map]');
  if(!host)return;
  const scope=selection(x),state=x.place??={},d=x.inv;
  const add=!!x.mapAdd&&x.ids.length>0;
  const valid=()=>active===x&&host.isConnected&&dlg.open;
  const note=find('.rx-map-note');
  function explain(msg,group){
   note.textContent=msg;
   if(group){
    const b=document.createElement('button');
    b.type='button';b.textContent='查看 '+group.key+' 的指标';
    b.onclick=()=>{if(valid())chooseGroup(group);};
    note.append(b);
   }
  }
  function chooseGroup(g){
   x.mode='object';x.g=g;x.query='';x.targetQuery='';
   find('.rx-selector').open=true;
   render(x,'#rx-object');find('#rx-object').scrollIntoView({block:'nearest'});
  }
  function select(row){
   if(!valid())return;
   const target=atLocation(x,scope,row);
   if(target.state==='none'&&!scope.fields.length)return chooseGroup(target.object);
   if(!target.ids){
    explain(row.id+' · '+target.label.replace(/。+$/,'')+'。'+(x.ids.length?'已保留原选择。':''),target.object);
    return;
   }
   const updated=add?[...x.ids,...target.ids]:scope.all.map(r=>{
    const i=scope.fields.indexOf(r);
    return i<0?keyOf(r):target.ids[i];
   });
   if(!add&&!scope.anchor)updated.push(...target.ids);
   const ids=[...new Set(updated)];
   if(ids.length>4)return explain('最多联动 4 条曲线。请先移除一项或切换到「换位置」。');
   if(!add&&ids.length<updated.length)return explain('该处的指标已在对照中，保留原曲线。');
   const unchanged=ids.length===x.ids.length&&ids.every((id,i)=>id===x.ids[i]);
   if(add&&unchanged)return explain('已选中该处的同一条记录。');
   const {point,pinned,requested}=x;
   Object.assign(x,{g:target.group,ids,query:'',targetQuery:''});
   find('.rx-selector').open=false;
   if(unchanged&&x.data)return render(x);
   resetPlot(x);
   Object.assign(x,{point,pinned,requested:pinned?requested??point:null});
   if(invalid(x)){find('.rx-selector').open=true;return render(x);}
   void read(x,false);
  }
  const fields=scope.fields.map(r=>scope.adjacent(r)?'相邻房间室温':metricLabel(r));
  const tools=find('.rx-map-tools');
  tools.querySelector('[data-map-scope]').textContent=fields.length?
    [!add&&scope.anchor?scope.anchor.KeyValue:'',fields.join('、'),freqLabel(d,x.f)].filter(Boolean).join(' · ')+
      (x.bin==='raw'?'':' → '+binName(x)):
    '点图查看该处的指标，再勾选要看的曲线。';
  const actions=tools.querySelector('.rx-map-actions');
  actions.hidden=!x.ids.length||!fields.length;
  actions.querySelectorAll('button').forEach(b=>{
   b.setAttribute('aria-pressed',String((b.dataset.rxMapAction==='add')===add));
   b.onclick=()=>{
    if(!valid())return;
    x.mapAdd=b.dataset.rxMapAction==='add';
    render(x,'[data-rx-map-action="'+b.dataset.rxMapAction+'"]');
   };
  });
  const {kind,object}=scope.location;
  const selected=scope.all.map(r=>locationOf(x,r)).filter(a=>a.kind===kind&&a.object).map(a=>a.object);
  ResultLocation.mount(host,{state,ref:{batch:d.batch,index:d.index,sha:d.summary_sha256},
   sql:d.sql_sha256,model:d.model_sha256,kinds:['room','wall','roof'],kind,object,selected,
   frames:()=>{
    if(!x.data||!scope.anchor||x.inv.review_info||x.ref?.original_failure)return [];
    const range=x.data[x.point]?.range||'';
    const slot=/^(\d\d-\d\d) \d\d:\d\d–(\d\d):(\d\d)$/.exec(range);
    const period=/^(\d\d-\d\d)(?: 至 (\d\d-\d\d))?$/.exec(range);
    if(!slot&&!period)return [];
    const rate=x.bin==='day'?'Daily':x.bin==='hour'?'Hourly':x.f;
    const time=slot?{start:slot[1],minute:+slot[2]*60+Number(slot[3])}:{start:period[1],end:period[2]};
    return scope.fields.map(r=>({column:keyOf(r),rate,...time}));
   },
   describe:r=>atLocation(x,scope,r),onSelect:select});
  if(state.open&&x.mapScroll)find('.rx-location').scrollTop=x.mapScroll;
 }
 function locationSummary(x){
  if(!x.data)return '';
  return `<div class="rx-map-values">
    <button type="button" data-rx="chart"><b data-map-interval></b>查看曲线 ↓</button>
    ${x.ids.map((id,i)=>{
     const r=x.byId.get(id);
     return `<div class="rx-c${i}"><span>${esc(r.KeyValue)} · ${esc(label(r))}</span><strong><span data-map-value="${i}"></span> ${esc(unit(r))}</strong></div>`;
    }).join('')}
   </div>`;
 }
 function controls(x){
  const g=x.g,byMetric=x.mode==='metric';
  if(!x.metric)x.metric=x.byId.get(x.ids[0])?.Name||g.vars.find(r=>freqOf(r)===x.f)?.Name||x.metricNames[0][0];
  const group=byMetric?x.metrics.get(x.metric):g.vars;
  const rows=byMetric?metricRows(x):group.filter(r=>freqOf(r)===x.f);
  const missing=g.surface?[inside,outside,flux].filter(n=>!rows.some(r=>r.Name===n)):[];
  const room=!byMetric&&g.zone&&x.groups.get(canon(g.zone))?.vars.find(r=>r.Name===air&&freqOf(r)===x.f);
  const name=metricLabel(x.metrics.get(x.metric)[0]);
  const metricSelect=()=>x.metricNames.map(([n,title])=>opt(n,title,x.metric)).join('');
  const full=x.f==='Run Period';
  const starts=x.days.filter((d,i)=>!i||x.f!=='Monthly'||d.endsWith('-01'));
  const ends=x.days.filter((d,i)=>i===x.days.length-1||x.f!=='Monthly'||x.days[i+1].endsWith('-01'));
  const opts=(list,v)=>list.map(a=>opt(a,a,v)).join('');
  return `<details class="rx-selector" data-rx-detail="choose"><summary>选择对象与时段　${esc(byMetric?name:g.key)} · ${x.ids.length} 项 · ${esc(freqLabel(x.inv,x.f))}</summary><div class="rx-controls">
   <div class="rx-mode" role="group" aria-label="查找方式"><button data-rx-mode="object" aria-pressed="${!byMetric}">按对象</button><button data-rx-mode="metric" aria-pressed="${byMetric}">按指标</button></div>
   <label class="rx-search-label">搜索全部记录<input id="rx-search" type="search" maxlength="160" placeholder="输入中文、英文或编号，如 外墙 日照、室温、S_3105" value="${esc(x.query)}"></label>
   <small id="rx-match" role="status"></small><div class="rx-hits" hidden></div>
   <div class="rx-fields">
    ${byMetric?`<label>指标<select id="rx-metric" title="${esc(x.metric)}">${metricSelect()}</select></label>`:'<label>计算对象<select id="rx-object"></select></label>'}
    <label>已存频率<select id="rx-frequency">${freqs.filter(f=>f===x.f||group.some(r=>freqOf(r)===f)).map(f=>opt(f,freqLabel(x.inv,f),x.f)).join('')}</select></label>
   </div>
   ${byMetric?`<div class="rx-target"><label>筛选对象<input type="search" id="rx-target" maxlength="160" value="${esc(x.targetQuery||'')}" placeholder="房间、表面或 #编号"></label>
    <small><span id="rx-count" role="status">${rows.length} 条匹配记录</span>${name===x.metric?'':' · '+esc(x.metric)}</small></div>`:''}
   <div class="rx-checks${rows.length>10?' rx-long':''}" data-scope="${esc(JSON.stringify([byMetric?x.metric:g.key,x.f,byMetric]))}">${checks(x,room?[...rows,room]:rows)}</div>
   ${byMetric?'':`<div class="rx-preview-link">
   ${!rows.length||missing.length||g.zone&&!room?`<details data-rx-detail="missing"><summary>${esc(g.key)} · ${esc(freqLabel(x.inv,x.f))}未保存${esc([...missing.map(n=>names[n]),...(g.zone&&!room?['相邻房间室温']:[])].join('、'))}</summary><p>可切换已存频率查看其他记录，月均值无法还原逐步波动。${canPreview(x)?'补测预览会按原求解步长另行核对。':x.days.length>31?'逐步补测预览限原时段不超过 31 天。':'此处仅支持自动核验通过的室外墙面和屋面预览。'}</p></details>`:''}
   ${canPreview(x)?'<button type="button" data-rx="probe">查看补测范围</button>':''}
   ${x.fullOrigin&&canPreview(x,'variables')?'<button type="button" data-rx="verification">返回全量核验</button>':''}
   </div>`}
   <small>选择框筛选候选项。导出包含下方全部已选曲线，可点 × 移除。仅导出当前算例，显示间隔决定 CSV 的区间。</small>
   <div class="rx-chips">${x.ids.map((id,i)=>{const r=x.byId.get(id);return `<button data-rx-remove="${id}" title="移除此项"><i class="rx-c${i}"></i>${esc(r.KeyValue)} · ${esc(label(r))} ×</button>`;}).join('')}<small>同频可跨对象 · ${x.ids.length}/4</small></div>
   ${ranges(x)}
   <div class="rx-dates">
    <label>从<select id="rx-start" ${full?'disabled':''}>${opts(starts,x.start)}</select></label>
    <label>到<select id="rx-end" ${full?'disabled':''}>${opts(ends,x.end)}</select></label>
    <label>显示间隔<select id="rx-bin">${opt('raw','原记录',x.bin)}${intervals(x).map(([v,,t])=>opt(v,t,x.bin)).join('')}</select></label>
    <button class="primary" data-rx="read" ${invalid(x)||x.reading?'disabled':''}>${x.reading?'正在核对…':'查看联动图'}</button>
   </div>
   <div role="status" data-rx-message>${esc(invalid(x))}</div></div></details>`;
 }
 // Use the verified rows already on screen. The date fields, raw table, copied
 // position and exported rows must all describe the same slice as the chart.
 const canFocusDay=x=>x.start!==x.end&&x.bin==='raw'&&span(x.inv,x.f)<1440;
 function dayButton(x){
  if(x.wider)return `<button data-rx="day" class="rx-day">回到 ${esc(x.wider.start)} 至 ${esc(x.wider.end)}</button>`;
  return canFocusDay(x)?
   '<button data-rx="day" class="rx-day">只看这一天</button>':'';
 }
 function changeDay(x){
  if(!x.data||(!x.wider&&!canFocusDay(x)))return;
  if(x.wider){
   const {start,end,answers,data,offset}=x.wider;
   Object.assign(x,{start,end,answers,data,point:offset+x.point,wider:null});
  }else{
   const count=1440/span(x.inv,x.f),day=x.data[x.point].range.slice(0,5);
   const offset=Math.floor(x.point/count)*count,limit=offset+count;
   const data=x.data.slice(offset,limit);
   if(!Number.isInteger(count)||!x.days.includes(day)||data.length!==count||
      data.some(row=>row.count!==1||row.range.slice(0,5)!==day)){
    warn('当天的原始记录不完整，已保留原时段。');return;
   }
   x.wider={start:x.start,end:x.end,answers:x.answers,data:x.data,offset};
   x.answers=x.answers.map(a=>({...a,rows:a.rows.slice(offset,limit)}));
   Object.assign(x,{start:day,end:day,data,point:x.point-offset});
  }
  x.pinned=true;x.pin=null;x.rawPage=Math.floor(x.point/pageSize);x.tableScroll=null;
  render(x,'[data-rx="day"]');
  find('.rx-clockbar').scrollIntoView({block:'nearest'});
 }
 function chart(x,r,i){
  const rows=x.data,small=matchMedia('(max-width:650px)').matches,w=small?330:780,h=122,left=58,right=w-15;
  const numbers=rows.map(row=>row.values[i]);
  const min=Math.min(...numbers),max=Math.max(...numbers),gap=(max-min||Math.max(Math.abs(max),1))*.12;
  const px=j=>rows.length===1?(left+right)/2:left+j*(right-left)/(rows.length-1);
  const py=v=>10+88*(max+gap-v)/(max-min+2*gap);
  const coords=numbers.map((v,j)=>px(j).toFixed(2)+','+py(v).toFixed(2));
  const ticks=min===max?[min]:[min,(max+min)/2,max];
  const axis=v=>Math.abs(v)>9999||Math.abs(v)<.01&&v!==0?v.toExponential(1):Number(v.toFixed(2));
  const tick=(j,align)=>`<text x="${px(j)}" y="118" text-anchor="${align}">${esc(rows[j].range.slice(0,5))}${rows[j].range.includes('–')?' '+rows[j].range.slice(-5):''}</text>`;
  return `<section class="rx-curve rx-c${i}">
   <header><span><i></i>${esc(r.KeyValue)} · ${esc(label(r))} <small title="${esc(r.Name)}">${esc(numberLabel(r))}</small></span>
   <strong><span data-rx-value></span> <small>${esc(unit(r))} · ${esc(type(r))}</small></strong></header>
   <small class="rx-extrema">最低 ${fmt(min)} · 最高 ${fmt(max)} ${esc(unit(r))}<span data-rx-alt></span><a data-rx-lookup hidden target="_blank" rel="noopener">　查读数 ↗</a></small>
   ${rows.length>1?`<svg viewBox="0 0 ${w} ${h}" data-rx-plot="${i}" role="img" aria-label="${esc(label(r))}，使用上方滑块可逐点读数">
   ${ticks.map(v=>`<path d="M${left} ${py(v)}H${right}" stroke="#d9e3df"/><text x="${left-6}" y="${py(v)+4}" text-anchor="end">${axis(v)}</text>`).join('')}
   <polyline fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round" points="${coords.join(' ')}" opacity="${rows.length>w*3 ? .78 : 1}"/>
   <line y1="2" y2="100" stroke="#38554e" stroke-width="1.2"/><circle r="4.5" stroke="white" stroke-width="1.7" fill="currentColor"/>
   ${tick(0,'start')}${tick(rows.length-1,'end')}</svg>`:'<small>这段时间只有一个统计值。</small>'}
   </section>`;
 }
 function mark(x,j){
  x.point=j;
  const row=x.data[j];
  if(typeof ResultLocation!=='undefined')ResultLocation.sync(find('[data-rx-map]'));
  find('#rx-clock').textContent=row.range;
  const instant=find('[data-map-interval]');
  if(instant){
   instant.textContent=row.range;
   dlg.querySelectorAll('[data-map-value]').forEach((node,i)=>{node.textContent=fmt(row.values[i]);});
  }
  const table=find('.rx-original');
  if(table){
   for(const old of table.querySelectorAll('[aria-current]'))old.removeAttribute('aria-current');
   for(const item of table.querySelectorAll('[data-rx-row="'+j+'"]'))item.setAttribute('aria-current','true');
  }
  chartPrompts.bind(find('#rx-question'),['explorer',key(x),j]);
  find('#rx-slider').value=j;
  find('#rx-slider').setAttribute('aria-valuetext',row.range);
  find('#rx-follow').checked=x.follow&&!x.pinned;
  find('.rx-switch span').textContent=x.pinned?'已固定':x.follow?'跟随鼠标':'手动查看';
  dlg.querySelectorAll('.rx-curve').forEach((box,i)=>{
   box.querySelector('[data-rx-value]').textContent=fmt(row.values[i]);
   const r=x.byId.get(x.ids[i]),display=rtSeriesUnit(r);
   box.querySelector('[data-rx-alt]').textContent=display.scale===1&&display.unit===(r.Units||'无量纲')?'':'　当前折合 '+fmt(row.values[i]*display.scale)+' '+display.unit;
   const lookup=box.querySelector('[data-rx-lookup]');
   const original=x.bin==='raw' && ['Zone Timestep','Hourly'].includes(x.f);
   // A binned point, a substituted failure or a scoped review needs its own provenance.
   lookup.hidden=!original || !!x.ref?.original_failure || !!x.inv.review_info || !!r.IsMeter ||
     !['Avg','Sum'].includes(r.Type) || !['passed','reused'].includes(x.inv.registered_status);
   if(!lookup.hidden){
    lookup.href='/agent-tasks.html?'+new URLSearchParams({batch:x.inv.batch,index:x.inv.index,
     sha:x.inv.summary_sha256,variable:r.ReportDataDictionaryIndex,day:row.range.slice(0,5),time:row.range.slice(6,11)});
   }
   const pt=box.querySelector('polyline')?.points.getItem(j);
   if(!pt)return;
   const l=box.querySelector('line'),c=box.querySelector('circle');
   l.setAttribute('x1',pt.x);l.setAttribute('x2',pt.x);
   c.setAttribute('cx',pt.x);c.setAttribute('cy',pt.y);
  });
 }
 function locationLink(x){
  const url=new URL('/',location.origin);
  url.search=new URLSearchParams({panel:'case',section:'result',batch:x.inv.batch,index:x.inv.index,explorer:1,
   sha:x.inv.summary_sha256,variables:x.ids.join(','),start:x.start,end:x.end,bin:x.bin,point:x.point});
  const parent=x.ref?.original_failure;
  if(parent){
   url.searchParams.set('selected_batch',parent.batch_id);
   url.searchParams.set('selected_index',String(parent.index));
  }
  if(x.mode==='metric')url.searchParams.set('by','metric');
  if(x.place?.open)url.searchParams.set('locate','1');
  return url.href;
 }
 const binName=x=>x.bin==='raw'?'原记录':x.bin==='day'?'按日汇总':'按小时汇总';
 function question(x){
  const row=x.data[x.point],d=x.inv;
  return ['请结合已存结果分析以下读数，请区分区间均值与累计值，保留原单位和核验范围。',
   x.caption+'　'+d.city+'　'+monthPeriodText(d.period)+'　求解步长 '+d.step_minutes+' min',
   [originText(x),d.acceptance_note,LayerHistory.text(d)].filter(Boolean).join('　'),
   '模拟当地时间 '+row.range+'　'+freqLabel(d,x.f)+' / '+binName(x)+'　每个值来自 '+row.count+' 个原始区间',
   ...x.ids.map((id,i)=>{const r=x.byId.get(id);return [r.KeyValue,label(r),r.Name,numberLabel(r),type(r),row.values[i],unit(r),r.SharedSchedule?'共用原记录 '+r.SharedSchedule+' #'+r.SourceDictionaryIndex:''].filter(v=>v!=='').join(' · ');}),
   ...new Set(x.ids.map(id=>rtSeriesDirection(x.byId.get(id).Name)).filter(Boolean)),
   '结果 SHA-256 '+d.summary_sha256,'SQL SHA-256 '+d.sql_sha256,'本工作区只读位置 '+locationLink(x)].join('\n');
 }
 function csv(x){
  const d=x.inv;
  const rows=[['batch','case_index','summary_sha256','sql_sha256','city','step_minutes','frequency','display','interval','first_time_index','last_time_index','source_count','variable_id','object','name','statistic','units','value','selected','status','acceptance_note','label','sql_variable_id','sql_object','display_unit','display_value']];
  const parent=x.ref?.original_failure;
  if(parent)rows[0].push('selected_batch','selected_case_index');
  const traced=x.ids.some(id=>x.byId.get(id).source_sql_ids);
  if(traced)rows[0].push('equivalent_sql_ids');
  x.data.forEach((v,j)=>x.ids.forEach((id,i)=>{
   const r=x.byId.get(id);
   rows.push([d.batch,d.index,d.summary_sha256,d.sql_sha256,d.city,d.step_minutes,x.f,x.bin,v.range,v.first,v.last,v.count,id,
    r.KeyValue,r.Name,r.Type,r.Units,v.values[i],Number(j===x.point),d.registered_status,d.acceptance_note,label(r),r.SourceDictionaryIndex??id,r.SharedSchedule??r.KeyValue,rtSeriesUnit(r).unit,v.values[i]*rtSeriesUnit(r).scale]);
   if(parent)rows[rows.length-1].push(parent.batch_id,parent.index);
   if(traced)rows[rows.length-1].push(r.source_sql_ids?.join(' | ')||'');
  }));
  downloadResultCsv(csvName(x),rows);
 }
 const pageSize=50;
 function rawTable(x){
  const raw=x.answers[0].rows,n=raw.length,page=x.rawPage,first=page*pageSize;
  const last=Math.min(first+pageSize,n),size=x.data[0].count;
  const headers=x.ids.map(id=>{
   const r=x.byId.get(id);
   return `<th title="${esc(r.Name)}">${esc(r.KeyValue)} · ${esc(numberLabel(r))}<br>${esc(label(r))} / ${esc(unit(r))}</th>`;
  }).join('');
  const rows=raw.slice(first,last).map((r,i)=>{
   const point=Math.floor((first+i)/size);
   return `<tr><td><button data-rx-row="${point}" ${point===x.point?'aria-current="true"':''}>${esc(r.label)}</button></td>
   ${x.answers.map(a=>`<td>${a.rows[first+i].Value}</td>`).join('')}</tr>`;
  }).join('');
  return `<div class="rx-ranges"><button data-rx-page="prev" ${page?'':'disabled'}>上一页</button><span>${first+1}–${last} / ${n}</span>
   <button data-rx-page="next" ${last===n?'disabled':''}>下一页</button><button data-rx-page="current">定位图上读数</button></div>
   <div class="rx-original" data-page="${page}"><table class="table"><thead><tr><th>${span(x.inv,x.f)?'区间结束时刻':'统计时段'}</th>${headers}</tr></thead><tbody>${rows}</tbody></table></div>`;
 }
 function plot(x){
  if(x.error)return `<p role="alert">${esc(x.error)}</p><button data-rx="retry">重新核对</button>`;
  if(x.reading)return '<p role="status">正在核对原结果和所选时段，可先返回。</p>';
  if(!x.data)return '<p>选好指标和时段后，点击「查看联动图」。</p>';
  return `<div class="rx-clockbar"><b id="rx-clock"></b><small>${esc(binName(x))} · ${x.data.length} 个区间</small>${dayButton(x)}
   <label class="rx-switch" ${x.data.length===1?'hidden':''}><input type="checkbox" role="switch" id="rx-follow"><span></span></label></div>
   <input id="rx-slider" aria-label="查看读数的时刻" type="range" min="0" max="${x.data.length-1}" ${x.data.length===1?'hidden':''}>
   ${x.ids.map((id,i)=>chart(x,x.byId.get(id),i)).join('')}
   <p class="muted">${x.data.length>1?'点击曲线固定读数，再点恢复跟随。':''}当地模拟时间 · ${x.bin==='raw'?'保留原始统计口径。':'等长区间按 Avg 求均值、Sum 求和。'}${[...new Set(x.ids.map(id=>rtSeriesDirection(x.byId.get(id).Name)).filter(Boolean))].join(' ')}</p>
   ${chartPrompts.box('rx-question','例如，此时热流朝哪个方向？能否据此判断房间制冷需求？')}
   <div class="actions"><button data-rx="position">复制读数位置</button><button data-rx="ai">带着读数问 AI</button></div>
   ${exportScope(x)}
   <details data-rx-detail="numbers"><summary>查看原始数值 · ${x.answers[0].rows.length} 个区间</summary>
    <small>点击时刻固定图上对应区间。${x.bin==='raw'?'':'图中已汇总，下表保留原始频率和原单位。'}</small>
    <div id="rx-table">${rawTable(x)}</div></details>`;
 }
 function render(x,focus){
  const mapFocus=document.activeElement?.closest('[data-rx-map] [data-tm-object]')?.dataset.tmObject;
  remember();
  const location=x.inv.model_sha256&&typeof ResultLocation!=='undefined'?`<aside class="rx-location">
    <div data-rx-map></div>
    <div class="rx-map-tools">
     <div class="rx-map-actions" role="group" aria-label="点选平面图后">
      <button type="button" data-rx-map-action="move">换位置</button>
      <button type="button" data-rx-map-action="add">加入对照</button>
     </div>
     <span data-map-scope></span><p class="rx-map-note" role="status"></p>${locationSummary(x)}
    </div></aside>`:'<p class="muted">平面位置未能核实，请按对象或指标查找。</p>';
  dlg.innerHTML=head(x)+`<div class="rx-scroll">${LayerHistory.render(x.inv)}${info(x)}${entryRange(x)}${source(x)}
   <div class="rx-workspace">${location}<div class="rx-analysis">${controls(x)}${roofPeaks.section(x)}<div class="rx-chart">${plot(x)}</div></div></div></div>`;
  filterObjects(x);
  locate(x);
  // A readout link already specifies the curves and time. Show the point first
  // on wide screens too, without overriding sections reopened by the reader.
  for(const node of dlg.querySelectorAll('details[data-rx-detail]'))node.open=x.more?.includes(node.dataset.rxDetail)??(node.dataset.rxDetail==='choose'&&!x.pin);
  if(x.data)mark(x,x.point);
  const list=find('.rx-checks'),table=find('.rx-original');
  if(x.checkScroll?.name===list.dataset.scope)list.scrollTop=x.checkScroll.top;
  if(table&&x.tableScroll?.page===+table.dataset.page)table.scrollTo(x.tableScroll.left,x.tableScroll.top);
  const next=focus&&find(focus);
  if(next)next.focus({preventScroll:true});
  else if(mapFocus)Array.from(dlg.querySelectorAll('[data-rx-map] [data-tm-object]')).find(n=>n.dataset.tmObject===mapFocus)?.focus({preventScroll:true});
  find('.rx-scroll').scrollTop=x.scroll||0;
 }
 async function read(x,focus){
  if(invalid(x)){warn(invalid(x));return;}
  const id=++serial,k=key(x);
  x.wanted=true;x.data=null;x.answers=null;x.error='';x.reading=true;
  render(x);
  try{
   const result=await rtReadDetail(x.inv.batch,x.inv.index,x.inv.view_token,'series',{variables:x.ids.join(','),start:x.start,end:x.end});
   const answers=result.series.map(r=>({...r,summary_sha256:result.summary_sha256}));
   if(!isCurrent(x,id)||key(x)!==k)return;
   const data=align(x,answers);
   if(x.requested!=null&&x.requested>=data.length)throw Error('指定读数已不在原时段内。');
   x.point=x.requested??Math.min(x.point,data.length-1);x.requested=null;x.data=data;x.answers=answers;x.rawPage=Math.floor(x.point*data[0].count/pageSize);
  }catch(e){
   if(!isCurrent(x,id))return;
   x.error=e.message;
  }
  if(!isCurrent(x,id))return;
  x.reading=false;render(x,focus?'#rx-slider':undefined);
  if(focus&&x.data){
   if(matchMedia('(max-width:650px)').matches)find('.rx-selector').open=false;
   find('.rx-chart').scrollIntoView({block:'nearest'});
  }
 }
 function handleClick(e){
  const x=active,b=e.target.closest('button'),svg=e.target.closest('[data-rx-plot]');
  if(svg&&x?.data){
   x.pinned=!x.pinned;x.follow=true;
   return mark(x,nearest(svg,e,x));
  }
  if(!b||!x)return;
  const action=b.dataset.rx;
  if(action==='close')return close();
  if(action==='retry')return open(x.ref,x.trigger,x.pin);
  if(!x.inv)return;
  if(b.dataset.rxMode){
   if(x.mode===b.dataset.rxMode)return;
   x.mode=b.dataset.rxMode;
   if(x.mode==='metric'){
    const name=x.byId.get(x.ids[0])?.Name;
    if(name&&name!==x.metric){x.metric=name;x.targetQuery='';}
   }
   return render(x,'[data-rx-mode="'+x.mode+'"]');
  }
  if(b.dataset.rxRange){
   if(x.start!==b.dataset.rxRange||x.end!==b.dataset.until){
    x.start=b.dataset.rxRange;x.end=b.dataset.until;resetPlot(x);
    render(x,'#rx-start');
   }
   return;
  }
  if(b.hasAttribute('data-rx-remove')){
   x.ids=x.ids.filter(id=>id!==+b.dataset.rxRemove);resetPlot(x);return render(x,x.mode==='metric'?'#rx-metric':'#rx-object');
  }
  if(b.hasAttribute('data-rx-hit'))return chooseHit(x,+b.dataset.rxHit);
  if(action==='more'){x.limit=(x.limit||30)+30;x.hitScroll=find('.rx-hits').scrollTop;return filterObjects(x);}
  if(action==='peaks')return roofPeaks.run(x,entry=>{
   if(active?.peaks===entry&&entry.key===roofPeaks.scope(active))render(active);
  });
  const r=x.peaks?.key===roofPeaks.scope(x)&&x.peaks.data;
  if(r&&action==='peaks-csv')return roofPeaks.exportRows(r);
  if(r&&action==='peaks-copy')return copyChartQuestion(roofPeaks.text(r),'已复制峰值与来源');
  if(r&&b.dataset.roofPlot){
   const [i,j]=b.dataset.roofPlot.split(':').map(Number),row=r.days[i].rows[j];
   const vars=[row.outside,row.solar,row.air].filter(Boolean).map(a=>a.variable);
   restorePin(x,{ids:vars,start:x.start,end:x.end,point:row.outside.point,bin:'raw'});
   x.pin=null;
   return read(x,true);
  }
  if(action==='probe')return showScope(x,b);
  if(action==='verification')return showScope(x,b,'variables');
  if(action==='read')return read(x,true);
  if(!x.data)return;
  if(action==='chart'){
   const bar=find('.rx-clockbar'),control=find('#rx-slider');
   if(!control.hidden)control.focus({preventScroll:true});
   bar.scrollIntoView({block:'start'});return;
  }
  if(action==='day')return changeDay(x);
  if(b.dataset.rxPage){
   const current=b.dataset.rxPage==='current';
   x.rawPage=current?Math.floor(x.point*x.data[0].count/pageSize):x.rawPage+(b.dataset.rxPage==='prev'?-1:1);
   find('#rx-table').innerHTML=rawTable(x);
   if(current)find('.rx-original [aria-current]')?.scrollIntoView({block:'center'});
   return;
  }
  if(b.hasAttribute('data-rx-row')){
   x.pinned=true;mark(x,+b.dataset.rxRow);find('.rx-clockbar').scrollIntoView({block:'nearest'});return;
  }
  if(action==='csv')csv(x);
  if(action==='ai'||action==='position'){
   const msg=action==='ai'?'已复制提问资料':'已复制本工作区的只读位置';
   const input=find('#rx-question');
   void copyChartQuestion(action==='ai'?chartPrompts.attach(question(x),input):locationLink(x),
    action==='ai'&&input.value.trim()?'已复制问题、读数与来源':msg);
  }
 }
 function nearest(svg,e,x){
  const rect=svg.getBoundingClientRect(),w=svg.viewBox.baseVal.width;
  const fraction=((e.clientX-rect.left)*w/rect.width-58)/(w-73);
  return Math.round(Math.min(1,Math.max(0,fraction))*(x.data.length-1));
 }
 function change(e){
  const x=active,n=e.target;
  if(!x?.inv)return;
  if(n.id==='rx-follow'){
   x.pinned=false;x.follow=n.checked;
   try{localStorage.setItem('cm-follow-mouse',x.follow?'on':'off');}catch{}
   return mark(x,x.point);
  }
  if(n.hasAttribute('data-roof-scope')){x.roof=n.value;x.peaks=null;return render(x,'[data-roof-scope]');}
  if(n.id==='rx-object'){
   if(!n.value)return;
   x.g=x.list[+n.value];x.query='';
   return render(x,'#rx-object');
  }
  if(n.id==='rx-metric'||(n.id==='rx-frequency'&&x.mode==='metric')){
   changeMetric(x,n.id==='rx-metric'?n.value:x.metric,n.id==='rx-frequency'?n.value:null);
   return render(x,'#'+n.id);
  }
  if(n.id==='rx-frequency')defaults(x,x.g,n.value);
  else if(n.id==='rx-start')x.start=n.value;
  else if(n.id==='rx-end')x.end=n.value;
  else if(n.id==='rx-bin')x.bin=n.value;
  else if(n.hasAttribute('data-rx-id')){
   const id=+n.dataset.rxId;
   if(n.checked&&x.ids.length>=4)return;
   if(n.checked&&x.mode==='metric')x.g=x.groups.get(canon(x.byId.get(id).KeyValue));
   x.ids=n.checked?[...x.ids,id]:x.ids.filter(v=>v!==id);
  }else return;
  resetPlot(x);render(x,n.id?'#'+n.id:'[data-rx-id="'+n.dataset.rxId+'"]');
 }
 function init(){
  dlg=document.createElement('dialog');dlg.id='result-explorer';dlg.setAttribute('aria-labelledby','rx-title');
  document.body.append(dlg);
  dlg.addEventListener('cancel',e=>{e.preventDefault();close();});
  dlg.addEventListener('click',e=>{e.stopPropagation();handleClick(e);});
  dlg.addEventListener('change',change);
  dlg.addEventListener('input',e=>{
   if(e.target.id==='rx-slider'){active.pinned=true;mark(active,+e.target.value);}
   if(e.target.id==='rx-target'){active.targetQuery=e.target.value;refreshTargets(active);}
   if(e.target.id==='rx-search'){active.query=e.target.value;active.limit=30;active.hitScroll=0;filterObjects(active);}
  });
  dlg.addEventListener('pointermove',e=>{
   const svg=e.target.closest('[data-rx-plot]');
   if(svg&&e.pointerType==='mouse'&&active?.data&&active.follow&&!active.pinned)mark(active,nearest(svg,e,active));
  });
 }
 async function open(ref,trigger,pin=null,preview=false){
  if(!dlg)init();
  const scope=[ref.batch_id,ref.index,ref.result_sha256].join(':'),id=++serial;
  const owner=S.executionResults?.id===ref.batch_id?S.executionResults:S.execution?.batches?.find(b=>b.id===ref.batch_id);
  const caption=[owner?.record_name,owner?.revision?'v'+owner.revision:'',(ref.original_failure?'补算取值 · ':'')+'算例 '+(Number(ref.index)+1)+'（从 1 起）'].filter(Boolean).join(' · ');
  const x=active={ref,trigger,pin,caption};
  dlg.innerHTML=head(x)+'<div class="rx-scroll"><p role="status">正在核对已保存的输出清单，可先返回。</p></div>';
  if(!dlg.open)dlg.showModal();
  try{
   const {summary:inv}=await rtReadInventory(ref.batch_id,ref.index);
   if(!isCurrent(x,id))return;
   if(inv.summary_sha256!==ref.result_sha256||inv.batch!==ref.batch_id||inv.index!==Number(ref.index))
    throw Error('原批次或结果标识发生变化，已停止定位。');
   const old=cache.get(scope);
   if(old?.inv.view_token===inv.view_token&&!pin){
    Object.assign(x,old,{trigger,ref,caption,pin});
   }else{
    Object.assign(x,build(inv),{point:0,query:'',follow:responseFollowEnabled(),pinned:false,wanted:true,scroll:0});
    if(pin)restorePin(x,pin);else defaults(x,x.g);
    if(pin?.locate)x.place={open:true};
   }
   if(preview==='variables')x.fullOrigin=true;
   if(x.requested!=null&&invalid(x))throw Error(invalid(x));
   cache.delete(scope);cache.set(scope,x);if(cache.size>5)cache.delete(cache.keys().next().value);
   if(x.wanted&&!x.data&&x.ids.length)await read(x,false);else render(x);
   if(preview&&active===x&&x.mode!=='object'){x.mode='object';render(x);}
   if(preview&&active===x&&dlg.open){
    if(canPreview(x,preview))showScope(x,find(preview==='variables'?'[data-rx="verification"]':'[data-rx="probe"]'),preview==='variables'?'variables':null);
    else warn('请先选择自动核验通过的室外墙面或屋面，再查看补测范围。');
   }
   if(pin?.probe&&active===x&&dlg.open&&x.data&&x.pin===pin)showScope(x,find('[data-rx="probe"]'));
  }catch(e){
   if(!isCurrent(x,id))return;
   dlg.innerHTML=head(x)+`<div class="rx-scroll"><p role="alert">${esc(e.message)}</p><button data-rx="retry">重新核对</button></div>`;
  }
 }
 document.addEventListener('click',e=>{
  const b=e.target.closest('[data-explore]');
  if(!b)return;
  e.preventDefault();e.stopImmediatePropagation();
  void open({batch_id:b.dataset.explore,index:+b.dataset.index,result_sha256:b.dataset.sha,
    original_failure:b.dataset.parentBatch?{batch_id:b.dataset.parentBatch,index:Number(b.dataset.parentIndex)}:null},b);
 },true);
 return open;
})();
