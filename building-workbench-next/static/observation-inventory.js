'use strict';

// Read-only observation checks are deliberately independent of preparation and submission.
const observationCheck=(()=>{
 const fields={outside:'外表面温度',air:'相邻房间室温',inside:'内表面温度',inward:'内表面导热流密度'};
 const rates={'Zone Timestep':'逐步',Hourly:'逐时',Daily:'逐日'};
 const labels={native:'已有原值',aggregate:'可汇总',missing:'确实缺测',restricted:'用途受限',unverified:'待核实'};
 const requests=new Map(),views=new Map();
 const fmt=n=>n.toLocaleString('zh-CN');
 function remember(map,key,entry){
  map.delete(key);map.set(key,entry);
  if(map.size>32){
   for(const [id,value] of map)if(!value.pending){map.delete(id);break;}
  }
  return entry;
 }
 function link(rows,result,text){
  const r=rows[0],s=r.source,scope=result.scope;
  const date=i=>scope.period.slice(i,i+2).map(x=>String(x).padStart(2,'0')).join('-');
  const p=new URLSearchParams({panel:'case',section:'result',batch:s.batch,index:s.index,sha:s.sha256,
    explorer:1,variables:rows.map(x=>x.sql_id).join(','),start:date(0),end:date(2)});
  if(r.state==='aggregate' && (result.frequency==='Daily'||scope.step_minutes<60))
   p.set('bin',result.frequency==='Daily'?'day':'hour');
  const minutes=({'Zone Timestep':scope.step_minutes,Hourly:60,Daily:1440})[r.original_frequency];
  const days=Math.min(31,Math.floor(12000*minutes/1440));
  if(r.original_count>days*1440/minutes){
   const d=new Date(Date.UTC(2025,scope.period[0]-1,scope.period[1]));
   d.setUTCDate(d.getUTCDate()+days-1);
   p.set('end',d.toISOString().slice(5,10));text+='（前 '+days+' 天）';
  }
  return `<a target="_blank" rel="noopener" href="/?${esc(p.toString())}">${esc(text)} ↗</a>`;
 }
 function report(r,when){
  const n=r.rows.length,paired=n===2,number=fmt(r.points||0);
  const together=r.same_source&&r.rows.every(x=>x.original_frequency===r.rows[0].original_frequency);
  const answer=r.same_source?
    (paired?number+' 对读数可用':n+' 条序列齐全')+' · 新增实算 0 项':
    r.split?'分属不同批次，不能配对':
    r.new_cases===null?'仍需核实，暂不估算新增量':
    '缺 '+r.missing_series+' 条序列 · '+fmt(r.new_readings)+' 个读数 · 需实算 1 项';
  const rows=r.rows.map(row=>{
   const more=row.source?`${row.state==='aggregate'?rates[row.original_frequency]+' '+fmt(row.original_count)+' 个原值 → ':''}${fmt(row.count)} 个${rates[r.frequency]}读数`:esc(row.reason);
   return `<li><div><b>${esc(row.key)} · ${fields[row.field]}</b><small>${more}</small></div>
    <div><span class="oi-${row.state}">${labels[row.state]}</span>${row.source&&!together?link([row],r,row.state==='aggregate'?'查看汇总曲线':'查看原曲线'):''}</div></li>`;
  }).join('');
  const sources=r.rows.filter(row=>row.source);
  const actual=r.same_source&&sources[0]?.source;
  const cross=actual&&(actual.batch!==r.target.batch||actual.index!==r.target.index);
  const origin=actual?(cross?'相同条件下的另一批次提供了这些读数':'取自原批次')+' · 尾号 '+esc(actual.batch.slice(-8))+' · 算例 '+(actual.index+1):'';
  const basis=r.frequency==='Zone Timestep'?'逐步原值':rates[r.frequency]+'均值';
  const details=sources.length?`<details><summary>取值来源与编号</summary>${sources.map(row=>`<div>${esc(row.key)} · ${fields[row.field]} · 原库 #${row.sql_id} · 第 1 个读数 ${row.first.toFixed(3)} ${row.unit==='C'?'°C':'W/m²'}<br>${esc(row.source.batch)} · 第 ${row.source.index+1} 项<br>摘要 SHA-256　${esc(row.source.sha256)}<br>原库 SHA-256　${esc(row.sql_sha256)}</div>`).join('')}</details>`:'';
  const checked=Number.isInteger(r.sources_checked)?'已核对 '+fmt(r.sources_checked)+' 个来源':'';
  const reason=r.partial?' '+esc(r.search_issue||'仅核对了部分候选，请重查。'):'';
  const note=r.new_cases===1?
   (r.new_readings===r.step_readings?'已按原时段逐步计数。':'按所查频率计缺口。逐步补测至少新增 '+fmt(r.step_readings)+' 个原值。')+
   (r.missing_series<n?'同批配对可能还需记录其他量。':'')+'尚未提交。':
   r.split?'未跨批拼接。':r.same_source?'仅核对所选数据。整档复用需单独核对。':'';
  const agg=r.rows.some(x=>x.state==='aggregate');
  const next=together?'无需补算。新页可查读数、导出'+(agg?'汇总值':'原值')+' CSV。':
   r.same_source?'无需补算。原记录频率不同，请分别打开下方曲线。':
   r.split?'请分别查看下方曲线，不能把不同来源当成同一次计算。':
   r.new_cases===1?(sources.length?'已有的可单独看图。':'')+'要补齐数据，请核对补测清单。':
   '请核对原批次、用途和文件完整性，再重查已有数据。';
  return `<div class="oi-answer ${r.same_source?'oi-found':r.new_cases===1?'oi-absent':'oi-check'}"><div><strong>${answer}</strong><span>${next}</span></div>${together?link(r.rows,r,agg?'查看汇总曲线':'查看原曲线'):''}</div>
   ${actual?'<p class="oi-origin">'+origin+' · '+basis+'</p>':''}
   <ul>${rows}</ul>${details}<small>${agg?'按等长区间取均值。':''}${note}${reason} ${checked} · ${esc(when)}</small>`;
 }
 function select(name,label,options,current){
  return `<label>${label}<select data-oi="${name}">${options.map(([v,t])=>`<option value="${esc(v)}" ${v===current?'selected':''}>${esc(t)}</option>`).join('')}</select></label>`;
 }
 class Check extends HTMLElement{
  connectedCallback(){
   const ctx=this.ctx=JSON.parse(this.dataset.context);
   const {source,scope,items,picks,frequency,view_token}=ctx;
   const key=JSON.stringify([source,scope,view_token,items.length===1?items[0].wall:'',picks,frequency]);
   const v=this.v=remember(views,key,views.get(key)||{
    wall:items.length===1?items[0].wall:'',fields:picks.join(',')||'outside,air',frequency});
   const options=[['outside,air','外表面温度与室温'],['inside,air','内表面温度与室温'],
    ['inward,air','导热流密度与室温'],[Object.keys(fields).join(','),'表面与室温全部四项'],...Object.entries(fields)];
   if(picks.length&&!options.some(x=>x[0]===picks.join(',')))options.unshift([picks.join(','),picks.map(k=>fields[k]).join('、')]);
   const surfaces=items.map(x=>[x.wall,(x.kind==='roof'?'屋面 ':'外墙 ')+x.wall+' · '+x.zone]);
   const [m,d,toM,toD]=scope.period;
   this.innerHTML=`<div class="oi-heading"><strong>补算前先看已有数据</strong><small>${m}月${d}日—${toM}月${toD}日 · 每 ${scope.step_minutes} 分钟求解 · 只读</small></div>
    <div class="oi-controls">${items.length>1?select('wall','表面与相邻热区',[['','请选择表面'],...surfaces],v.wall):''}
    ${select('fields','所需数据',options,v.fields)}${select('frequency','查看频率',Object.entries(rates),v.frequency)}
    <button type="button">核对已有数据</button></div><div class="oi-result" role="status" aria-live="polite"></div>`;
   this.onchange=e=>{
    if(!e.target.dataset.oi)return;
    v[e.target.dataset.oi]=e.target.value;
    this.refresh();
   };
   this.querySelector('button').onclick=()=>this.refresh(true);
   this.refresh();
  }
  showCheck(){
   // The shortcut reuses the same check and leaves an explicit retry to the user.
   if(!requests.has(this.key))this.refresh(true);
   this.scrollIntoView({block:'start'});
   (this.querySelector('.oi-answer a')||this.querySelector('select'))?.focus({preventScroll:true});
  }
  refresh(force=false){
   const {source,scope,items,view_token}=this.ctx,v=this.v;
   const item=items.find(x=>x.wall===v.wall),button=this.querySelector('button');
   const box=this.querySelector('.oi-result');
   const request={source,view_token,scope,frequency:v.frequency,
    point:{wall:v.wall,zone:item?.zone,fields:v.fields.split(',')}};
   const key=this.key=JSON.stringify(request);
   const state=requests.get(key);
   button.disabled=!item||!!state?.pending;
   button.textContent=state?.pending?'核对中…':state?.data?'重查已有数据':state?.error?'重试':'核对已有数据';
   if(!item){box.textContent='选择表面后核对该地点的完整计算时段。';return;}
   if(force&&!state?.pending){
    const entry=remember(requests,key,{});
    entry.pending=api('/api/observation-inventory',request).then(data=>{
     entry.data=data;entry.when=new Date().toLocaleTimeString('zh-CN');
    }).catch(error=>entry.error=error.message||'读取失败，请重试。').finally(()=>{entry.pending=null;});
    return this.refresh();
   }
   if(state?.pending){
    box.textContent='正在核对同一地点的冻结条件、用途和原始读数。可以先关闭。';
    state.pending.then(()=>{if(this.isConnected&&this.key===key)this.refresh();});
   }else if(state?.data){
    box.innerHTML=report(state.data,state.when);
    const details=box.querySelector('details');
    if(details){
     details.open=!!state.open;
     details.ontoggle=()=>{state.open=details.open;};
    }
   }else box.textContent=state?.error||'核对本地点的同条件记录。这里的选择不改动保存档位和补测清单。';
  }
 }
 customElements.define('wb-observation-check',Check);
 return (data,items,picks=[],contract='')=>{
  const source=data.source||{batch:data.batch,index:data.index,sha256:data.summary_sha256};
  const scope={step_minutes:data.step_minutes??data.step,period:data.period,mode:data.mode};
  const frequency=({timeseries_daily_v1:'Daily',timeseries_hourly_v1:'Hourly'})[contract]||'Zone Timestep';
  const ctx={source,view_token:data.view_token,scope,items,picks:picks.filter(k=>Object.hasOwn(fields,k)),frequency};
  return `<wb-observation-check data-context="${esc(JSON.stringify(ctx))}"></wb-observation-check>`;
 };
})();
