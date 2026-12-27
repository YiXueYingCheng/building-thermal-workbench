'use strict';
const $=id=>document.getElementById(id);
const esc=x=>String(x??'').replace(/[<>"'&]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=x=>Number(x).toFixed(2);
const freqLabel={'Zone Timestep':'逐步',Hourly:'逐时',Daily:'逐日',Monthly:'逐月','Run Period':'整个计算时段'};
const focusTitles={outside:'屋面外表面温度',inside:'屋面内表面温度',inward:'屋面内表面导热流密度'};
const fields=['focus','frequency','surface','start','end'];
const flight=new Map();
let source=null, current=null, catalog=null, requested=null, sequence=0, position=0, savedChoice={}, chart=null;
let following=false, pinned=false, retry=null;
const query=values=>new URLSearchParams(Object.entries(values).filter(([,v])=>v!==''&&v!=null)).toString();
const mmdd=(m,d)=>[m,d].map(i=>String(i).padStart(2,'0')).join('-');
const option=(k,label)=>new Option(label,k);
const choices=(id,opts,selected='')=>{
  $(id).replaceChildren(...opts.map(pair=>option(...pair)));
  $(id).value=selected;
};
function get(path){
  if(flight.has(path))return flight.get(path);
  const promise=fetch(path,{cache:'no-store',credentials:'same-origin',redirect:'error'}).then(async r=>{
    const body=await r.json();
    if(!r.ok)throw Error(body.error||'读取失败，请核对本机来源。');
    return body;
  }).finally(()=>flight.delete(path));
  flight.set(path,promise);
  return promise;
}
function status(msg='',again=null){
  $('message').textContent=msg;retry=again;$('retry').hidden=!again;
}
function clear(){
  ++sequence;chart=null;current=null;
  $('content').replaceChildren();$('answer').hidden=true;status();
}
function invalid(e,again){
  clear();status(e.message||'服务暂不可用，请重试。',again);$('scope').open=true;
}
function selectRoof(items,value){
  choices('surface',[['','请选择屋面'],...items.map(x=>[x.surface,`${x.surface} · ${x.zone}`])],value);
}
function controls(){
  return Object.fromEntries(fields.map(k=>[k,$(k).value.trim()]));
}
function showPurpose(v) {
  const target = $('purpose');
  target.replaceChildren();
  target.hidden = !v;
  if (v) target.append(ResultPurpose.card(v));
}
async function batches(){
  ResultPurpose.reset();showPurpose(null);
  clear();source=null;savedChoice={};requested=null;
  $('from-question').href='/research-flow.html';
  $('change').hidden=true;$('scope').open=true;
  $('scope-label').textContent='选择已计算的方案与地点';
  $('batch').parentElement.hidden=$('case').parentElement.hidden=false;
  choices('batch',[['','正在读取…']]);choices('case',[['','请先选择批次']]);selectRoof([]);
  $('start').value=$('end').value='';
  history.replaceState(null,'',location.pathname);
  const serial=sequence;
  try{
    const {batches:list}=await get('/api/result-index');
    if(serial!==sequence)return;
    choices('batch',[['','请选择批次'],...list.map(b=>[b.id,`${b.name} · v${b.record.revision} · ${b.step_label} · ${b.id.slice(-8)}`])]);
    if(!list.length)status('尚无已登记批次。请先回工作台查看计算结果。');
  }catch(e){if(serial===sequence)invalid(e,batches);}
}
let cases=[];
async function selectBatch(){
  ResultPurpose.reset();showPurpose(null);
  clear();source=null;savedChoice={};cases=[];selectRoof([]);
  const id=$('batch').value, serial=sequence;
  choices('case',[['','请选择地点与算例']]);
  $('start').value=$('end').value='';
  if(!id)return;
  status('正在核对原批次…');
  try{
    const data=await get('/api/result-purpose?batch='+encodeURIComponent(id));
    if(serial!==sequence)return;
    if(data.batch!==id || !data.readonly)throw Error('批次标识不符。');
    cases=data.choices.sort((a,b)=>a.index-b.index);
    choices('case',[['','请选择地点与算例'],...cases.map(r=>[String(r.index),`${r.city} · ${r.mode==='controlled'?'温控':r.mode==='natural'?'自然运行':r.mode} · ${r.purpose.label}${r.purpose.scopes.length?'（'+r.purpose.scopes.join('、')+'）':''} · #${r.index}`])]);
    status(cases.length?'':'该批次没有已登记算例。');
    if(cases.length===1){$('case').value=String(cases[0].index);selectCase();}
  }catch(e){if(serial===sequence)invalid(e,selectBatch);}
}
function selectCase(){
  clear();source=null;savedChoice={};selectRoof([]);
  $('start').value=$('end').value='';
  const item=cases.find(x=>String(x.index)===$('case').value);
  ResultPurpose.reset();
  showPurpose(item && item.purpose.state !== 'automatic' ? item : null);
  $('read').disabled=!item || !['automatic','unexamined'].includes(item.purpose.state);
  if(!item || $('read').disabled)return;
  if(item.batch!==$('batch').value || !item.sha){status('来源发生变化，请重新选择。');return;}
  source={batch:item.batch,index:item.index,sha:item.sha};
  const [m,d,n,e]=item.period;
  $('start').value=mmdd(m,d);$('end').value=mmdd(n,e);
  if (new Date(2025,n-1,e)-new Date(2025,m-1,d) > 30.5*86400000) {
    status('请在原时段内选取连续 1 至 31 天，再核对结果。');return;
  }
  read();
}
function applyQuestion(event){
  event.preventDefault();
  let target;
  try {
    const text=$('question').value;
    target=RoofQuery.target(text);
    const freq=RoofQuery.frequency(text);
    if(freq.minutes && freq.frequency==='Timestep' && current?.source?.step_minutes!==Number(freq.minutes))
      throw Error('无法按指定分钟数定位。请在“从问题查找”核对保存频率和批次。');
    if(freq.frequency!=='auto')$('frequency').value=freq.frequency;
  }
  catch(error){ $('intent').textContent=error.message;return; }
  const key=target.focus;
  const ids=target.surface?[target.surface]:[];
  $('focus').value=key;
  $('scope').open=true;
  $('intent').textContent=`按「${focusTitles[key]}与相邻热区空气均温」理解。请确认批次、地点和日期。分析仅说明同时段变化与峰值先后。`;
  savedChoice={};clear();
  if(ids.length){
    const found=[...$('surface').options].find(o=>o.value.toUpperCase()===ids[0].toUpperCase());
    $('surface').value=found?.value||'';
    if(!found){status('请先核对来源，再从原清单中明确选择该屋面。');return;}
  }
  if(!source||!$('surface').value){status('请选择批次、算例和屋面。');return;}
  status('确认下方范围后，点「核对结果」。');
}
function linkTo(p){
  history.replaceState(null,'',location.pathname+'?'+query(p));
}
async function read(params=null,point=null){
  if(!source){status('请先选择原批次和算例。');return;}
  const p=params||{...source,...controls(),...savedChoice};
  const path='/api/research-questions?'+query(p);
  const serial=++sequence;
  requested=p;current=null;chart=null;
  $('answer').hidden=false;$('caption').textContent='正在核对原始 SQL 和所选区间…';
  $('content').replaceChildren();status();
  linkTo({...p,point});
  try{
    const r=await get(path);
    if(serial!==sequence)return;
    if(r.source.summary_sha256!==p.sha||r.source.batch!==p.batch||r.source.index!==Number(p.index))throw Error('已登记的来源发生变化。');
    if(point!=null&&(!/^\d{1,5}$/.test(String(point))||Number(point)>=r.series.length))throw Error('读数位置超出所选范围，请重新核对。');
    current=r;requested={...p,start:r.start,end:r.end};
    $('scope-label').textContent=`${r.source.city} · ${r.start} 至 ${r.end} · 批次 ${r.source.batch.slice(-8)} · 算例 #${r.source.index}　更改范围`;
    selectRoof(r.surfaces,r.surface||'');
    $('focus').value=r.focus;$('start').value=r.start;$('end').value=r.end;
    $('frequency').value=p.frequency||'auto';
    $('scope').open=!r.surface||r.status==='choose';
    $('from-question').href='/research-flow.html?'+query({...source,...controls()});
    position=point==null?(r.days[0]?.surface_peak.point||0):Number(point);
    pinned=point!=null;
    paint();
    if(point!=null) $('plot')?.scrollIntoView({block:'center'});
  }catch(e){if(serial===sequence)invalid(e,()=>read(p,point));}
}
function hint(d){
  const positive=d>0;
  if(d===null)return '无唯一时差';
  if(!d)return '同一区间';
  const n=Math.abs(d);
  const time=[n>=60?Math.floor(n/60)+' 小时':'',n%60?(n%60)+' 分':''].filter(Boolean).join(' ');
  return (positive?'晚 ':'早 ')+time;
}
function peakCell(peak,unit,title){
  return `<td data-title="${esc(title)}"><b>${fmt(peak.value)} ${unit}</b>
  <button class="link" data-point="${peak.point}">${peak.start}–${peak.end}</button>
  ${peak.ties>1?`<small>并列 ${peak.ties} 次</small>`:''}</td>`;
}
function peaks(r){
  const [left,right]=r.required;
  return `<section class="paper"><div class="spread"><h2>每日峰值</h2><button data-csv="days">导出峰值 CSV</button></div>
    <p class="note">时差按热区空气峰值时刻减去屋面峰值时刻计算，均取区间结束时间。点时段可定位原读数。</p>
    <div class="scroll"><table class="peaks"><thead><tr><th>日期</th><th>${left.label}</th><th>${right.label}</th><th>空气峰值出现时间</th></tr></thead><tbody>
    ${r.days.map(d=>`<tr><td>${d.date}</td>${peakCell(d.surface_peak,left.unit,left.label)}${peakCell(d.air_peak,right.unit,right.label)}
    <td data-title="相对屋面"><strong>${hint(d.delta_minutes)}</strong>${d.note?`<small class="warning">${d.note}</small>`:''}</td></tr>`).join('')}
    </tbody></table></div></section>`;
}
function evidence(r){
  const ref=r.source;
  const labels={missing:'缺项',available:'可读',choose:'请选择',invalid:'需核对',registered:'已登记'};
  const cards=r.required.map(d=>{
    const records=d.records.map(v=>`${esc((v.source_sql_ids||[v.variable]).map(n=>'#'+n).join(' / '))}${v.source_sql_ids?'（已核实相同）':''} ${esc(freqLabel[v.frequency]||v.frequency)}${v.valid?'':'（单位或统计不符）'}`).join(' · ');
    const select=d.choices?`<select aria-label="选择${d.label}原字典" data-id="${d.key==='air'?'air_id':'surface_id'}">
      <option value="">请选择字典编号</option>${d.choices.map(id=>`<option value="${id}">#${id}</option>`).join('')}</select>`:'';
    return `<div class="item"><div class="spread"><h3>${d.label} / ${d.unit}</h3>
      <span class="state ${d.state==='available'?'':'warn'}">${labels[d.state]}</span></div>
      <p>${esc(d.object)} · ${d.count?d.count+' / '+r.expected+' 个区间':esc(d.reason||'待核对')}</p>
      ${select}<small>${records||'无对应字典项'}</small><small>${d.sql_name} · Avg</small></div>`;
  }).join('');
  const add=r.suggestion?`<p class="warning">如仍需指定频率，可保留原工况，按${r.frequency==='Hourly'?'逐时':'逐步'}补测${r.required.filter(d=>r.missing.includes(d.key)).map(d=>esc(d.object)+' 的'+d.label).join('、')}。每条需 ${r.expected} 个区间。汇总不能还原这些读数。</p>
   ${r.links.probe?`<a href="${esc(r.links.probe)}">前往原算例核对补测</a>　`:''}<button id="suggest">复制补测需求</button> <small id="copy-state" role="status">仅复制建议，未准备预算或提交任务。</small>`:'';
  return `<section class="paper"><h2>本题所需的两项记录</h2>
    <div class="grid">${cards}</div>
    ${r.alternative?`<div class="actions"><a href="${esc(r.alternative.link)}">查看同一算例的${esc(r.alternative.label)}记录 · ${esc(r.alternative.count)} 对</a></div>`:''}
    ${r.alternative&&add?'<details id="alternate-probe"><summary>仍需指定频率时，查看补测需求</summary>'+add+'</details>':add}
    <details id="sources"><summary>来源、核验与使用限制</summary>
    <p>${esc(ref.city)} · ${ref.mode==='controlled'?'温控运行':ref.mode==='natural'?'自然运行':esc(ref.mode)} · 求解步长 ${ref.step_minutes} 分钟 · ${esc(ref.acceptance_note)}</p>
    <p>批次 <code>${ref.batch}</code> · 算例 #${ref.index} · 执行 <code>${esc(ref.attempt)}</code></p>
    <p>结果 SHA-256　<code>${ref.summary_sha256}</code><br>SQL SHA-256　<code>${ref.sql_sha256}</code></p>
    ${r.limits.map(t=>`<p>${esc(t)}</p>`).join('')}</details>
    <div class="actions"><a href="${esc(r.links.case)}">打开原批次算例</a>
    ${Object.keys(focusTitles).filter(k=>k!==r.focus).map(k=>`<button data-more="${k}">改看${focusTitles[k]}</button>`).join('')}</div></section>`;
}
function paint(){
  const r=current;
  $('caption').textContent=r.surface?`${r.surface}　→　${r.zone}　·　${r.start} 至 ${r.end}`:'选择屋面';
  if(!r.surface){
    $('content').innerHTML=`<div class="paper">${esc(r.message)}<p>${esc(r.frequency_note)}</p><div class="actions">${r.surfaces.map(s=>`<button data-roof="${esc(s.surface)}">${esc(s.surface)} · ${esc(s.zone)}</button>`).join('')}</div><a href="${esc(r.links.case)}">核对原批次</a></div>`;return;
  }
  const ready=r.status==='ready';
  const deltas=r.days.map(d=>d.delta_minutes);
  let title=r.message;
  if(ready){
    const direction=deltas.every(v=>v>0)?'晚于':deltas.every(v=>v<0)?'早于':'';
    const prefix=deltas.length===1?'当天':`这 ${deltas.length} 天`;
    title=direction?`${prefix}，空气温度${deltas.length>1?'都':''}比屋面${r.focus==='inward'?'导热':'温度'}更${direction[0]}达到峰值`:'每日峰值时刻对照';
  }
  $('content').innerHTML=`<section class="paper lead ${ready?'':'warn'}"><h2>${title}</h2>
   <p class="question">${esc(r.source.city)} · ${r.required[0].label} 与 ${r.required[1].label}</p><p class="note">${esc(r.frequency_note)}</p>
   ${ready?`<div class="readouts">${r.days.slice(0,3).map(d=>`<div><b>${d.date}</b><strong>${hint(d.delta_minutes)}</strong>
    <small>${d.note?`<span class="warning">${d.note}</span>`:`屋面 ${d.surface_peak.end}　空气 ${d.air_peak.end}`}</small></div>`).join('')}</div>
    ${r.days.length>3?'<a href="#peak-days">上方为前 3 日，查看全部日期</a>':''}
    <div class="note">仅说明同日峰值的先后。空调控制、日照和内热源等均可能影响温度，不能据此确定因果。</div>`:''}</section>
   ${r.series.length?`<section class="paper"><div class="spread"><h2>${ready?'同一时刻的两条记录':'仅显示已保存的记录'}</h2>
   <label><input type="checkbox" id="follow"> <span id="follow-label"></span></label></div>
   <div id="lineup"></div>
   <svg id="plot" role="img" aria-label="所选时段曲线，下方滑块可逐点查看"></svg>
   <input type="range" min="0" max="${r.series.length-1}" id="slider" aria-label="模拟当地时间">
   <div class="spread"><strong id="clock"></strong><small>区间均值 · 共 ${r.series.length} 个区间</small></div>
   <div class="actions"><button data-csv="series">导出曲线 CSV</button><a id="explorer">在原结果中定位</a></div></section>`:''}
   ${ready?'<div id="peak-days">'+peaks(r)+'</div>':''}${evidence(r)}`;
  if(r.series.length)setupChart();
}
function mark(j,save=true){
  const r=current,v=r.series[j];position=j;
  $('slider').value=j;
  $('clock').textContent=`${v.date}　${v.start}–${v.end}`;
  $('slider').setAttribute('aria-valuetext',$('clock').textContent);
  $('follow').checked=following&&!pinned;
  $('follow-label').textContent=pinned?'已固定 · 开启跟随鼠标':'跟随鼠标';
  $('explorer').href=r.links.explorer+'&point='+j;
  const x=chart.x(j);
  const line=$('cursor');
  line.setAttribute('x1',x);line.setAttribute('x2',x);
  for(const [i,d] of chart.metrics.entries()){
    $('lookup-'+i).href='/agent-tasks.html?'+query({...source,variable:d.variable,day:v.date,time:v.start});
    $('read-'+i).textContent=`${v[d.key].toFixed(4)} ${d.unit}`;
    $('dot-'+i).setAttribute('cx',x);
    $('dot-'+i).setAttribute('cy',chart.ys[i](v[d.key]));
  }
  if(save)linkTo({...requested,point:j});
}
function draw(){
  const plot=$('plot');
  if(!plot||!plot.clientWidth||!current)return;
  const rows=current.series,metrics=current.required.filter(d=>d.state==='available');
  const width=Math.max(plot.clientWidth,220),left=48,right=14;
  const split=metrics.length===2&&metrics[0].unit!==metrics[1].unit;
  const h=split?122:200,height=split?2*h+78:h+48;
  const x=j=>left+j*(width-left-right)/(rows.length-1);
  const ys=[];
  let svg='';
  for(let band=0;band<=(split?1:0);band++){
    const values=rows.flatMap(r=>metrics.filter((d,i)=>!split||i===band).map(d=>r[d.key]));
    const a=Math.min(...values),b=Math.max(...values),pad=Math.max(.1,(b-a)*.07);
    const lo=a-pad,hi=b+pad,top=16+band*(h+35);
    const y=n=>top+(hi-n)*h/(hi-lo);
    for(let i=0;i<=4;i++){
      const n=hi-(hi-lo)*i/4;
      svg+=`<line x1="${left}" x2="${width-right}" y1="${y(n)}" y2="${y(n)}" stroke="var(--line)"/>
        <text x="${left-6}" y="${y(n)+4}" text-anchor="end">${n.toFixed(1)}</text>`;
    }
    if(split)svg+=`<text x="${left}" y="${top-5}">${metrics[band].unit}</text>`;
    for(const [i,d] of metrics.entries()){
      if(split&&i!==band)continue;
      ys[i]=y;
      const pts=rows.map((v,j)=>x(j).toFixed(2)+','+y(v[d.key]).toFixed(2)).join(' ');
      const air=d.key==='air';
      svg+=`<polyline fill="none" stroke="var(--${air?'air':'main'})" stroke-width="${rows.length>width?1.4:2.1}"
        stroke-linejoin="round" points="${pts}"/>`;
    }
  }
  const per=1440/current.target_minutes;
  const every=Math.ceil((rows.length/per)/Math.max(1,Math.floor((width-left-right)/80)));
  for(let i=0;i<rows.length;i+=per*every){
    svg+=`<text x="${x(i)}" y="${height-6}">${rows[i].date}</text>`;
  }
  svg+=`<text x="${width-right}" text-anchor="end" y="${height-6}">24:00</text>
    <line id="cursor" y1="6" y2="${height-26}" stroke="var(--sub)" stroke-dasharray="3 3"/>`;
  metrics.forEach((d,i)=>{svg+=`<circle id="dot-${i}" r="5" fill="var(--${d.key==='air'?'air':'main'})" stroke="white" stroke-width="2"/>`;});
  plot.setAttribute('viewBox',`0 0 ${width} ${height}`);
  plot.innerHTML=svg;
  chart={x,ys,metrics,left,right,width};mark(position,false);
}
function setupChart(){
  const plot=$('plot');
  $('lineup').innerHTML=current.required.filter(d=>d.state==='available').map((d,i)=>
    `<b class="${d.key==='air'?'air':'roof'}">${esc(d.object)} · ${d.label}　<span id="read-${i}"></span>　<a id="lookup-${i}" target="_blank" rel="noopener" aria-label="核对${esc(d.object)} 的${esc(d.label)}读数">查读数 ↗</a></b>`).join('');
  draw();
  $('slider').oninput=e=>{pinned=true;mark(Number(e.target.value));};
  $('follow').onchange=e=>{
    following=e.target.checked;pinned=false;
    try{localStorage.setItem('rq-follow',following?'1':'0');}catch{}
    mark(position,false);
  };
  const nearest=e=>{
    const count=current.series.length;
    const x=(e.clientX-plot.getBoundingClientRect().left-chart.left)/(chart.width-chart.left-chart.right);
    return Math.max(0,Math.min(count-1,Math.round(x*(count-1))));
  };
  plot.onpointermove=e=>{if(chart&&following&&!pinned&&e.pointerType==='mouse')mark(nearest(e),false);};
  plot.onclick=e=>{
    if(!chart)return;
    pinned=following?!pinned:true;mark(nearest(e),pinned);
    if(!pinned)linkTo(requested);
  };
}
const quote=v=>{
  let s=String(v??'');
  if(typeof v==='string'&&/^[\s]*[=+\-@]/.test(s))s="'"+s;
  return '"'+s.replace(/"/g,'""')+'"';
};
function download(kind){
  const r=current,s=r.source, daily=kind==='days';
  const cols=['地点','屋面','相邻热区','开始日期','结束日期','频率','每区间分钟','批次','算例序号','结果 SHA-256','SQL SHA-256'];
  const src=[s.city,r.surface,r.zone,r.start,r.end,r.frequency,r.saved_minutes,s.batch,s.index,s.summary_sha256,s.sql_sha256];
  const a=r.required.filter(d=>d.state==='available');
  for(const d of a){
    cols.push(d.label+'字典编号',d.label+'单位',d.label+'统计',d.label+'变量');
    src.push(d.variable,d.unit,d.statistic,d.sql_name);
  }
  const lines=daily?
    [[...cols,'日期','区间数',a[0].label+'峰值','屋面峰值首区间','屋面并列数','空气峰值','空气峰值首区间','空气并列数','空气减屋面时差 / min','限制'],
    ...r.days.map(d=>{const l=d.surface_peak,h=d.air_peak;
      return [...src,d.date,d.count,l.value,l.start+'–'+l.end,l.ties,h.value,h.start+'–'+h.end,h.ties,d.delta_minutes,d.note+'仅描述同日峰值先后，不作因果推断。'];})]:
    [[...cols,'日期','区间开始','区间结束','SQL TimeIndex','点序号',...a.map(d=>d.label+' / '+d.unit),'已选','本题状态'],
    ...r.series.map(v=>[...src,v.date,v.start,v.end,v.time_index,v.point,...a.map(d=>v[d.key]),Number(v.point===position),r.status])];
  const file=new Blob(['\uFEFF'+lines.map(row=>row.map(quote).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
  const link=document.createElement('a');
  link.href=URL.createObjectURL(file);
  link.download=`${r.surface.replace(/[^a-z0-9_-]/gi,'_')}_${r.focus}_${r.start}_${r.end}_${kind}.csv`;
  link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}
$('content').addEventListener('change',e=>{
  if(!e.target.dataset.id)return;
  const selectors=[...document.querySelectorAll('[data-id]')];
  if(selectors.every(el=>el.value)){
    savedChoice=Object.fromEntries(selectors.map(el=>[el.dataset.id,el.value]));read();
  }
});
$('content').addEventListener('click',async e=>{
  const b=e.target.closest('button');
  if(!b||!current)return;
  const d=b.dataset;
  if(d.roof||d.more){
    if(d.roof)$('surface').value=d.roof;
    if(d.more){$('focus').value=d.more;$('question').value='';$('intent').textContent='';}
    savedChoice={};await read();$('answer').scrollIntoView({block:'start'});
  }else if(d.csv)download(d.csv);
  else if(d.point!==undefined&&chart){
    pinned=true;mark(+d.point);$('plot').scrollIntoView({block:'center'});
  }else if(b.id==='suggest'){
    const text=JSON.stringify(current.suggestion,null,2);
    const target=$('copy-state');
    try{await navigator.clipboard.writeText(text);target.textContent='已复制补测需求，未创建任务。';}
    catch{target.textContent='请手动复制';const t=document.createElement('textarea');t.rows=6;t.readOnly=true;t.value=text;target.append(t);t.select();}
  }
});
$('batch').onchange=selectBatch;$('case').onchange=selectCase;
$('change').onclick=batches;
$('read').onclick=()=>read();
$('ask').onsubmit=applyQuestion;
$('retry').onclick=()=>retry?.();
$('answer').ontoggle=()=>{if($('answer').open&&current?.series.length)draw();};
let frame=0;
window.addEventListener('resize',()=>{
  cancelAnimationFrame(frame);
  frame=requestAnimationFrame(()=>{if(current?.series.length)draw();});
});
for(const k of fields)$(k).oninput=()=>{
  clear();savedChoice={};$('intent').textContent='';
  if(source){linkTo({...source,...controls()});status('选择已改变，点「核对结果」读取该范围。');}
};
async function init(){
  try{
    try{following=localStorage.getItem('rq-follow')==='1';}catch{}
    catalog=await get('/api/research-questions?catalog=1');
    choices('focus',Object.keys(catalog.focus).map(k=>[k,catalog.quantities[k].label]),'outside');
    $('definitions').innerHTML=`<p>${esc(catalog.clock)}${esc(catalog.difference)}</p>`+
      Object.values(catalog.quantities).map(q=>`<p><b>${esc(q.label)} / ${esc(q.unit)}</b>　${esc(q.meaning)}
        <small>${esc(q.sql_name)} · ${esc(q.statistic)}</small></p>`).join('');
    const params=new URLSearchParams(location.search);
    if(!params.size)return batches();
    $('change').hidden=false;
    $('batch').parentElement.hidden=$('case').parentElement.hidden=true;
    const p=Object.fromEntries(params),point=p.point;delete p.point;
    if([...params].length!==Object.keys(Object.fromEntries(params)).length||
        Object.keys(p).some(k=>!['batch','index','sha',...fields,'surface_id','air_id'].includes(k))||
        !p.batch||p.index==null||!p.sha)throw Error('来源参数不完整，请重新选择批次。');
    source={batch:p.batch,index:p.index,sha:p.sha};
    await read(p,point);
  }catch(e){invalid(e,init);}
}
init();
