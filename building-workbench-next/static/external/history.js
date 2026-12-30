import {requestStock,rawTable} from './stock.js'
import {$,$$,esc,num,units,opt,notice,detail,cmp,pad,req,idtail,saved,remember,skeleton,url,saveBlob,csvCell,copy,stop} from './view.js'
import {shapeMap,bindMap} from './plan.js'
const labels={
 'NaturalGas:Facility':'整栋天然气用量','Site Outdoor Air Drybulb Temperature':'室外干球温度','Electricity:Facility':'整栋用电','DistrictHeatingWater:Facility':'整栋区域供热','DistrictCooling:Facility':'整栋区域供冷',
 'Zone Air Temperature':'室内空气温度','Zone Mean Air Temperature':'热区平均空气温度','Zone Air Relative Humidity':'室内相对湿度','Zone Mean Air Humidity Ratio':'室内空气含湿量',
 'Zone Operative Temperature':'操作温度','Zone Mean Radiant Temperature':'平均辐射温度','Zone People Occupant Count':'人数',
 'Zone People Sensible Heating Energy':'人员显热','Zone Electric Equipment Total Heating Energy':'用电设备放热',
 'Zone Ideal Loads Zone Sensible Heating Energy':'房间供暖显热','Zone Ideal Loads Zone Sensible Cooling Energy':'房间制冷显热',
 'Zone Ideal Loads Supply Air Sensible Heating Energy':'送风供暖显热','Zone Ideal Loads Supply Air Latent Heating Energy':'送风加湿潜热','Zone Ideal Loads Supply Air Total Heating Energy':'送风总热量',
 'Zone Ideal Loads Supply Air Sensible Cooling Energy':'送风制冷显热','Zone Ideal Loads Supply Air Latent Cooling Energy':'送风除湿潜热','Zone Ideal Loads Supply Air Total Cooling Energy':'送风总冷量',
 'Surface Inside Face Temperature':'内表面温度','Surface Outside Face Temperature':'外表面温度','Surface Inside Face Conduction Heat Transfer Rate per Area':'内表面导热流密度',
 'Zone Air System Sensible Heating Rate':'房间供暖显热功率','Zone Air System Sensible Cooling Rate':'房间制冷显热功率'
}
const freq={step:'逐步',hour:'逐时',day:'逐日',month:'逐月',period:'整期',detail:'系统小步'}
const label=s=>labels[s.name]||s.name
const group=s=>s.object||(s.is_meter?'建筑总表':'未命名对象')
const itemName=s=>[label(s),freq[s.grain]||s.frequency,'#'+s.dictionary_id].join(' · ')
const fmt=(x,d=4)=>Number.isFinite(x)&&Math.abs(x)>0&&(Math.abs(x)<.0001||Math.abs(x)>=1e8)?x.toExponential(4):num(x,d)
const clock=m=>pad(Math.floor(m/60))+':'+pad(m%60)
const interval=p=>`${p.start_date} ${clock(p.start_minute)}–${p.start_date!==p.date?p.date+' ':''}${clock(p.end_minute)}`
const reduce=(a,b)=>a+b.minutes
function pointsFor(xs,ys){
 if(xs.length<1400)return Array.from(xs.keys())
 const bins=new Map()
 xs.forEach((x,i)=>{
  let k=Math.round(x*1.5),v=bins.get(k)
  if(!v)bins.set(k,{lo:i,hi:i,first:i,last:i})
  else{if(ys[i]<ys[v.lo])v.lo=i;if(ys[i]>ys[v.hi])v.hi=i;v.last=i}
 })
 return Array.from(new Set(Array.from(bins.values()).flatMap(o=>Object.values(o)))).sort((a,b)=>a-b)
}
export function chart(el,r,args,ctx){
 const {points,series,summary}=r
 if(!points.length){el.innerHTML=notice('这个范围没有原始读数。',true);return}
 const link=ctx.reference, derived=!!r.derived
 const factor=series.unit==='J'?3600000:1,u=factor>1?'kWh':series.unit==='C'?'℃':series.unit||(link?'原库未标单位':'无量纲')
 const pretty=v=>fmt(v/factor)+(u?' '+u:'')
 const src=location.origin+url(link?'/api/reuse-summary':'/api/summary',link||args)
 const raw=location.origin+url(link?'/api/reuse-records':'/api/records',link||args)
 const key='read.'+ctx.selection.proof+JSON.stringify([args.env,args.series,args.start,args.end,link?.term,link?.span].filter(v=>v!==undefined))
 const previous=saved(key)
 let i=Number.isInteger(previous.index)&&previous.index>=0&&previous.index<points.length?previous.index:0
 let locked=!!previous.locked, total=points.reduce(reduce,0),n=points.length
 let min=summary.minimum/factor,max=summary.maximum/factor
 let span=max-min
 const roundoff=span>0&&span<=32*Number.EPSILON*Math.max(Math.abs(min),Math.abs(max))
 let margin=span&&!roundoff?span*.10:Math.max(.01,Math.abs(min)*.05)
 let lower=min-margin,upper=max+margin
 if(min>=0&&lower<0)lower=0
 const precision=[3,5,7,9,11].find(d=>new Set(Array.from({length:5},(_,j)=>fmt(lower+(upper-lower)*j/4,d))).size===5)
 const tick=v=>precision?fmt(v,precision):v.toExponential(9)
 const w=755,h=246,x0=precision&&precision<=5?82:148,x1=w-16,top=15,bottom=h-36
 let elapsed=0
 const xs=points.map(p=>{let t=x0+(x1-x0)*(elapsed+p.minutes/2)/total;elapsed+=p.minutes;return t})
 const ys=points.map(p=>bottom-(bottom-top)*(p.value/factor-lower)/(upper-lower))
 const indices=pointsFor(xs,ys)
 const path=indices.map((idx,j)=>(j?'L':'M')+xs[idx].toFixed(2)+' '+ys[idx].toFixed(2)).join('')
 const lines=Array.from({length:5},(_,j)=>{
  const y=bottom-(bottom-top)*j/4,v=lower+(upper-lower)*j/4
  return `<line class="gridline" x1="${x0}" y1="${y}" x2="${x1}" y2="${y}"/><text x="${x0-9}" y="${y+5}" text-anchor="end">${esc(tick(v))}</text>`
 }).join('')
 let first=points[0],last=points.at(-1)
 const dates=n===1?'':`<text x="${x0}" y="${h-8}">${esc(first.start_date)} ${clock(first.start_minute)}</text><text x="${x1}" y="${h-8}" text-anchor="end">${esc(last.date)} ${clock(last.end_minute)}</text>`
 const moving=`<g id="reading"><line y1="${top}" y2="${bottom}"/><circle r="5"/></g>`
 el.innerHTML=`<div class="between"><h3>${esc(group(series))} · ${esc(ctx.title||label(series))} <small>${esc(u)}</small></h3><span class="muted">${esc(freq[series.grain]||series.frequency)} · ${num(n)} 个读数</span></div>
 <div class="readout"><b id="at"></b><strong id="val"></strong></div>
 <svg id="curve" viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(label(series))}逐区间读数" tabindex="0">
 ${lines}${dates}<path class="lineplot" d="${path}"/>${moving}</svg>
 <div class="row timeline"><button id="prev" class="plain" aria-label="上一区间">‹</button><input type="range" min="0" max="${n-1}" value="${i}" id="cursor" aria-label="查看区间"><button id="next" class="plain" aria-label="下一区间">›</button><button id="freeze" class="plain small"></button></div>
 <div class="readstats">${detail(summary.statistic==='sum'?'所选范围合计':'按时长加权均值',pretty(summary.value))}${detail('最低',pretty(summary.minimum))}${detail('最高',pretty(summary.maximum))}</div>
 ${roundoff?`<p class="mini">本段最高与最低只差 ${esc(span.toExponential(2))} ${esc(u)}，处于浮点数尾差范围。导出保留原精度。</p>`:''}
 <div class="mini">${summary.statistic==='sum'?'每个值是该区间的累计量。':'每个值是该区间的均值。'}${factor!==1?'原值以 J 保存，图上换算为 kWh，导出保留两种单位。':''}${n>1400?'图形保留各段高低点，滑块和导出可查每个原始值。':''}${n>1?'移动查看，单击固定或恢复。':''}</div>
 <div class="actions next"><button id="csv" class="primary">导出所选范围 CSV</button><button id="ask" class="plain">复制给本机 Agent</button></div>
 <details class="evidence"><summary>${derived?'汇总依据与来源':'原始读数与来源'}</summary>
 <div class="facts">${detail('字典编号','#'+series.dictionary_id)}${detail('对象',group(series))}${detail('原始变量',series.name)}${detail('存储规则',series.frequency+' · '+series.stat)}</div>
 <p id="originPoint"></p><p class="mono">${esc(ctx.pair.history)}</p><div class="actions"><a href="${esc(src)}" target="_blank" rel="noopener">紧凑摘要 ↗</a><a href="${esc(raw)}" target="_blank" rel="noopener">${derived?'汇总数据':'所选范围原始数据'} ↗</a></div></details>`
 const svg=$('#curve',el),slider=$('#cursor',el),freeze=$('#freeze',el)
 const update=(idx,save=true)=>{
  i=Math.min(n-1,Math.max(0,idx))
  let p=points[i]
  slider.value=i;slider.setAttribute('aria-valuetext',interval(p)+' '+pretty(p.value))
  $('#val',el).textContent=pretty(p.value);$('#at',el).textContent=interval(p)
  $('#originPoint',el).textContent=derived?`汇总值 ${p.value} ${series.unit} · 由 ${p.source_count} 个原始区间${series.stat==='Sum'?'相加':'按时长加权平均'}，原时间索引 ${p.first_time_index} 至 ${p.last_time_index}。`:'原值 '+p.raw+' '+(series.unit||'')+'　·　时间索引 '+p.time_index+'　·　读数索引 '+p.report_data_index+((p.raw_month!==Number(p.date.slice(0,2))||p.raw_day!==Number(p.date.slice(-2))||p.raw_minutes!==p.minutes)?'。原库标签 '+pad(p.raw_month)+'-'+pad(p.raw_day)+'、'+p.raw_minutes+' 分钟。按这项指标的实际时段显示 '+p.minutes+' 分钟。':'')
  $('#reading line',el).setAttribute('x1',xs[i]);$('#reading line',el).setAttribute('x2',xs[i])
  $('#reading circle',el).setAttribute('cx',xs[i]);$('#reading circle',el).setAttribute('cy',ys[i])
  $('#prev',el).disabled=i===0;$('#next',el).disabled=i===n-1
  freeze.setAttribute('aria-pressed',String(locked));freeze.textContent=locked?'恢复跟随':'固定读数'
  if(save)remember(key,{index:i,locked})
 }
 const move=e=>{
  const rect=svg.getBoundingClientRect()
  const x=(e.clientX-rect.left)*w/rect.width
  let a=0,b=n-1
  while(a<b){let m=(a+b)>>1;if(x<=(xs[m]+xs[m+1])/2)b=m;else a=m+1}
  update(a)
 }
 svg.onpointermove=e=>{if(!locked&&e.pointerType!=='touch')move(e)}
 svg.onclick=e=>{if(!locked)move(e);locked=!locked;update(i)}
 svg.onkeydown=e=>{
  if(['ArrowLeft','ArrowRight',' ','Enter','Home','End'].includes(e.key))e.preventDefault()
  if([' ','Enter'].includes(e.key))freeze.click()
  else if(e.key==='Home')update(0)
  else if(e.key==='End')update(n-1)
  else if(['ArrowLeft','ArrowRight'].includes(e.key))update(i+(e.key==='ArrowRight'?1:-1))
 }
 slider.oninput=()=>update(+slider.value);$('#prev',el).onclick=()=>update(i-1);$('#next',el).onclick=()=>update(i+1)
 freeze.onclick=()=>{locked=!locked;update(i)}
 update(i,false)
 const table=document.createElement('div');el.append(table)
 if(!derived)rawTable(table,points,series,interval,idx=>{locked=true;update(idx)},()=>i)
 else{
  table.innerHTML='<details class="xs-rows"><summary>逐条核对汇总结果</summary><div class="rr-derived">'+points.map((p,j)=>'<button class="plain" data-sum="'+j+'">'+esc(interval(p))+'　'+esc(pretty(p.value))+'　·　'+num(p.source_count)+' 个原始区间</button>').join('')+'</div></details>'
  $$('[data-sum]',table).forEach(b=>b.onclick=()=>{locked=true;update(+b.dataset.sum)})
 }
 $('#csv',el).onclick=()=>{
  if(derived){
   const header=['环境','原字典编号','原对象','原变量','原频率','汇总频率','算法','开始日期','开始时间','结束日期','结束时间','分钟','汇总值','单位',...(factor!==1?['kWh']:[]),'原始区间数','原首时间索引','原末时间索引','结果库 SHA-256','模型 SHA-256','复用清单']
   const rows=points.map(p=>[args.env,args.series,group(series),series.name,series.frequency,r.requested_frequency,series.stat==='Sum'?'相加':'按时长加权平均',(p.start_year?p.start_year+'-':'')+p.start_date,clock(p.start_minute),(p.year?p.year+'-':'')+p.date,clock(p.end_minute),p.minutes,p.value,series.unit,...(factor!==1?[p.value/factor]:[]),p.source_count,p.first_time_index,p.last_time_index,ctx.pair.history,ctx.pair.model,r.receipt].map(v=>csvCell(v,typeof v==='number')).join(','))
   saveBlob(new Blob(['\ufeff',header.join(','),'\r\n',rows.join('\r\n'),'\r\n'],{type:'text/csv;charset=utf-8'}),'汇总-'+ctx.pair.history.slice(0,8)+'-'+r.term+'-'+args.start+'_'+args.end+'.csv')
   return
  }
  const header=['环境','字典编号','原对象','原变量','原频率','统计方式','开始日期','开始时间','结束日期','结束时间','分钟','原值','原单位',...(factor!==1?['kWh']:[]),'时间索引','读数索引','原时间表月份','原时间表日期','原时间表分钟数','结果库 SHA-256','模型 SHA-256',...(link?['复用清单']:[])]
  const rows=points.map(p=>[args.env,args.series,group(series),series.name,series.frequency,series.stat,(p.start_year?p.start_year+'-':'')+p.start_date,clock(p.start_minute),(p.year?p.year+'-':'')+p.date,clock(p.end_minute),p.minutes,p.raw,series.unit,...(factor!==1?[p.raw/factor]:[]),p.time_index,p.report_data_index,p.raw_month,p.raw_day,p.raw_minutes,ctx.pair.history,ctx.pair.model||'',...(link?[r.receipt]:[])].map(v=>csvCell(v,typeof v==='number')).join(','))
  saveBlob(new Blob(['\ufeff',header.join(','),'\r\n',rows.join('\r\n'),'\r\n'],{type:'text/csv;charset=utf-8'}),'记录-'+ctx.pair.history.slice(0,8)+'-'+args.env+'-'+args.series+'-'+args.start+'_'+args.end+'.csv')
 }
 const order=link?LayerHistory.text(ctx.proof):LayerHistory.external(ctx,LayerHistory.text)
 $('#ask',el).onclick=e=>copy(`请只读核对这一份历史结果中 ${group(series)} 的${label(series)}，先看范围摘要 ${src} ，需复核区间时再取 ${raw} 。我选中了 ${interval(points[i])}，${derived?'汇总值':'原值'} ${points[i].value} ${series.unit}。区分原始频率和汇总，原库摘要为 ${ctx.pair.history}。${order}不可用其他批次代替，不运行模拟。`,e.currentTarget)
}
export function showHistory(host,ctx,api){
 const a=ctx.history,m=ctx.model
 if(!a)return
 const envs=a.environments,items=a.series
 const mapEnabled=m&&m.zones.length&&ctx.pair.mode==='bound'
 const groups=new Set(items.map(group)),stateKey='hist.'+ctx.pair.token
 let last=api.initial||saved(stateKey),generation=0,cache=new Map()
 const allowed=envs.filter(v=>v.selectable)
 const initial=allowed.find(v=>v.id===last.env)||(envs.length===1?allowed[0]:null)
 let cur=items.find(x=>x.dictionary_id===last.series)
 if(!cur){
  const preferred=mapEnabled&&m.zones[0]?.name
  const best=items.filter(x=>x.supported&&preferred&&cmp(group(x),preferred))
  cur=best.find(x=>x.name==='Zone Air Relative Humidity'&&x.grain==='step')||best.find(x=>/Zone (Mean )?Air Temperature/.test(x.name)&&['hour','step'].includes(x.grain))||best.find(x=>/Zone (Mean )?Air Temperature/.test(x.name)&&x.grain==='month')||items.find(x=>x.supported)||items[0]
 }
 let filters=cur?group(cur):'',floor=last.floor??m?.floors?.[0]?.index??null
 const coarse=items.length>0&&items.every(s=>['month','period'].includes(s.grain))
 const skipped=Object.values(a.excluded_environment_types||{}).reduce((a,b)=>a+b,0)
 host.innerHTML=`<div class="pageHead"><div><h1>查看原始读数</h1><p>${items.length} 个字典项 · ${envs.length} 个气象时段${skipped?' · 已排除 '+skipped+' 个非气象工况':''}</p></div>
 </div>
 ${LayerHistory.external(ctx)}
 ${coarse?notice('原库只有逐月和整期记录。即使每 '+(m?.simulation?.step_minutes||'若干')+' 分钟求解，也不能从月度记录还原某一天的峰值。'):''}
 <div class="split panel histLayout"><div class="filters">
 <label>气象时段<select id="environment">${opt('','请选择实际气象时段',!initial)}${envs.map(v=>opt(v.id,'#'+v.id+' · '+v.name+' · '+(v.days||'—')+' 天',v.id===initial?.id,!v.selectable)).join('')}</select></label>
 <div id="dates"></div>
 ${mapEnabled?'<div id="historyMap"></div>':''}
 <label><span class="between">查找记录<button class="text" type="button" id="unfilter">显示全部</button></span><input id="search" type="search" placeholder="房间、温度、除湿或原始变量名"></label>
 <label>对象<select id="subject"></select></label>
 <label>指标与保存频率<select id="variable"></select></label><div id="filterHint" class="mini"></div>
 <button id="read" class="primary">读取所选范围</button></div>
 <div class="objectpane" id="graph"></div></div>
 <details class="panel technical"><summary>如何看这份历史记录</summary>
 <div>${a.simulations.map(s=>detail('引擎记录',s.version+' · Completed = '+s.Completed+' · CompletedSuccessfully = '+s.CompletedSuccessfully)).join('')}
 ${ctx.pair.notes.map(n=>notice(n,true)).join('')}${envs.filter(e=>!e.selectable).map(e=>notice(e.name+'　'+e.reason,true)).join('')}
 <p>只展示原库保存的变量、频率和区间。求解步长与保存频率可以不同。按实际覆盖时段读取月值，不能由月度结果反推逐日峰值。</p>
 <p>原库的供冷、供热量不能直接当作空调用电。相对湿度目标与实际达到的湿度可分别核对。</p></div></details>`
 const env=$('#environment',host),subject=$('#subject',host),variable=$('#variable',host),filter=$('#search',host),graph=$('#graph',host),read=$('#read',host),hint=$('#filterHint',host)
 if(ctx.pair.mode==='bound'){
  const stock=document.createElement('div')
  $('.histLayout',host).after(stock)
  requestStock(stock,ctx,label,(s)=>{
   if(!s)return
   cur=s;filters=group(s);filter.value=''
   const z=m.zones.find(z=>zoneMatch(cur,z))
   if(z)floor=z.floor
   rebuild();map();load()
   graph.scrollIntoView({block:'center'})
  })
 }
 const selectedEnv=()=>envs.find(e=>e.id===Number(env.value)&&env.value)
 function dates(){
  const e=selectedEnv()
  const target=$('#dates',host)
  target.innerHTML=e?`<div class="row"><label class="grow">从<input id="start" aria-label="开始日期" value="${esc(last.env===e.id?last.start:e.start_date||e.start)}"></label><label class="grow">至<input id="end" aria-label="结束日期" value="${esc(last.env===e.id?last.end:e.end_date||e.end)}"></label></div>
  <div class="actions"><button id="day1" class="text small">首日</button><button id="allDays" class="text small">全部 ${e.days} 天</button></div>`:notice('有多个环境时，请明确选择一项。设计日和预热记录不放入天气期。')
  if(!e)return
  const start=$('#start',host),end=$('#end',host)
  start.oninput=end.oninput=()=>pause()
  $('#day1',host).hidden=coarse
  const fixed=coarse&&items.every(s=>s.grain==='period')
  if(fixed){start.readOnly=true;end.readOnly=true}
  $('#day1',host).onclick=()=>{start.value=end.value=e.start_date||e.start;load()}
  $('#allDays',host).onclick=()=>{start.value=e.start_date||e.start;end.value=e.end_date||e.end;load()}
 }
 const zoneMatch=(s,z)=>cmp(group(s),z.name)||(z.systems||[]).some(t=>cmp(t.name,group(s)))
 function map(){
  if(!mapEnabled)return
  const dest=$('#historyMap',host)
  let selected=m.zones.find(z=>cur&&zoneMatch(cur,z))
  dest.innerHTML=`<div class="between"><b>按热区定位</b><select id="histLevel" aria-label="查看楼层">${m.floors.map(f=>opt(f.index,f.index+' 层',floor===f.index)).join('')}</select></div><div class="map">${shapeMap(m,{floor,selected:selected?.name,labels:z=>items.some(i=>zoneMatch(i,z))?'有登记':'未匹配'})}</div>`
  $('#histLevel',host).onchange=e=>{floor=+e.target.value;map()}
  bindMap(dest,goTo)
 }
 function rebuild(){
  const txt=filter.value.trim().toLowerCase()
  const matched=items.filter(s=>!txt||[label(s),s.name,group(s),'#'+s.dictionary_id,s.frequency].join(' ').toLowerCase().includes(txt))
  const list=Array.from(new Set(matched.map(group)))
  if(!list.includes(filters))filters=list[0]||''
  subject.innerHTML=list.length?list.map(g=>opt(g,g,filters===g)).join(''):opt('','没有匹配对象')
  const choices=matched.filter(x=>group(x)===filters)
  if(!choices.includes(cur))cur=choices.find(x=>x.supported)||choices[0]
  variable.innerHTML=choices.length?choices.map(s=>opt(s.dictionary_id,itemName(s),s===cur)).join(''):opt('','没有匹配指标')
  hint.textContent=cur?(cur.supported?cur.name+' · '+cur.frequency:cur.reason||'该频率暂不可读。'):'没有匹配的登记。'
  read.disabled=!selectedEnv()||!cur?.supported
 }
 function goTo(name){
  const z=m?.zones.find(z=>cmp(z.name,name))
  const local=items.filter(s=>cmp(group(s),name)||z&&zoneMatch(s,z))
  const candidate=local.find(s=>cur&&s.name===cur.name&&s.grain===cur.grain)||local.find(s=>s.supported&&cmp(group(s),name)&&/Air Temperature/.test(s.name))||local.find(s=>s.supported)
  if(!candidate){
   generation++;cur=null;filters='';subject.innerHTML=opt('','未匹配所选对象');variable.innerHTML=opt('','没有可读记录')
   hint.textContent='可以手动查找其他对象。';read.disabled=true;graph.innerHTML=notice(name+' 没有匹配到可读取的同名记录。请按原名查找其他已存指标。',true)
   map();return
  }
  const same=cur&&cur.name===candidate.name&&cur.grain===candidate.grain
  filter.value='';filters=group(candidate);cur=candidate;if(z)floor=z.floor
  rebuild();map()
  if(same)load()
  else pause('该对象的可读指标已列出。请确认指标和频率后再读取。')
 }
 host.onLocate=goTo
 function pause(msg='选择有变化，点「读取所选范围」查看新的读数。'){
  generation++;graph.innerHTML=notice(msg)
 }
 async function load(){
  const e=selectedEnv(),token=++generation
  if(!e||!cur?.supported){
   const why=!e?(envs.length===1&&envs[0].reason?envs[0].reason:'请选择可读取的气象时段。'):cur?.reason||'请先选择一个可读指标。'
   graph.innerHTML=notice(why,true);return
  }
  const start=$('#start',host).value.trim(),end=$('#end',host).value.trim(),args={...ctx.selection,env:e.id,series:cur.dictionary_id,start,end}
  const id=JSON.stringify(args)
  graph.innerHTML=skeleton('读取所选区间并检查连续性…')
  try{
   const data=cache.get(id)||await req('/api/records',args)
   if(!api.current()||generation!==token)return
   if(data.points.length<35000){if(cache.size>=4)cache.delete(cache.keys().next().value);cache.set(id,data)}
   last={env:e.id,series:cur.dictionary_id,start,end,floor};remember(stateKey,last)
   chart(graph,data,args,ctx)
   if(data.audit){
    const {group,source,month,observed_kWh}=data.audit
    const msg=group+' 组 · '+(month?month+' 月':'全年')+'合计 '+num(observed_kWh,5)+' kWh，与研究对照中的同期值一致。'+
      (source==='extra'?'同组加测':'原计算')+' · '+(data.series.grain==='detail'?'系统小步。':'区域步。')
    graph.insertAdjacentHTML('afterbegin','<div class="xs-proof-note" data-month-check>'+esc(msg)+'</div>')
   }
   const s=cur.name==='Zone Air Relative Humidity'&&m?.zones.find(z=>cmp(z.name,group(cur)))
   if(s?.rh_max_pct!=null)graph.insertAdjacentHTML('beforeend',notice('输入中的上限目标为 '+num(s.rh_max_pct)+'%，所选记录最高为 '+num(data.summary.maximum,3)+'%。这里显示模拟记录中的区间值。'))
  }catch(err){
   if(!api.current()||generation!==token)return
   graph.innerHTML=notice(err.message,true)+'<button id="retrySeries" class="plain">重新读取</button>';$('#retrySeries',graph).onclick=load
  }
 }
 env.onchange=()=>{dates();rebuild();pause()}
 subject.onchange=()=>{filters=subject.value;rebuild();const z=m?.zones.find(z=>cur&&zoneMatch(cur,z));if(z)floor=z.floor;map();pause()}
 variable.onchange=()=>{cur=items.find(s=>s.dictionary_id===Number(variable.value));rebuild();map();pause()}
 filter.oninput=()=>{rebuild();map();pause()}
 $('#unfilter',host).onclick=()=>{filter.value='';filters='';cur=null;rebuild();map();pause()}
 read.onclick=()=>{cache.clear();load()}
 dates();rebuild();map();load()
}

export function showResearchHistory(host,group,query,api){
 const which=query.archive||'main'
 const month=Number(query.month||'0')
 const bad=!['main','extra'].includes(which)||!Number.isInteger(month)||month<0||month>12
 if(bad){host.innerHTML=notice('没有对应的研究档案或月份。请返回对照页选择原值。',true);return}
 let ticket=0,pending='',page=null
 const panels={}
 host.innerHTML=`<section class="xs-sources">
   <div class="between"><h3>${esc(group)} 组 · 研究记录</h3><div class="actions">
    <button class="plain" data-bundle="main">原计算 · 区域步</button><button class="plain" data-bundle="extra">同组加测 · 系统小步</button>
   </div></div><p data-summary class="mini"></p>
   <p class="mini">原库的完成标志需与结束日志一起核查。请到「复用结果」核对本次能直接使用的记录。</p>
  </section><div data-archive-slot></div>`
 const out=$('[data-archive-slot]',host),info=$('[data-summary]',host)
 host.onLocate=name=>{if(page?.onLocate)page.onLocate(name);else pending=name}
 const actions=$$('[data-bundle]',host)
 async function load(source){
  const n=++ticket
  actions.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.bundle===source)))
  info.textContent=source==='main'?'原输入保存了房间显热和送风总量等记录。':'原输入另加了输出请求。送风显热、潜热取自这里，各组系统小步数可能不同。'
  page=null
  if(panels[source]){page=panels[source];out.replaceChildren(page);return}
  out.innerHTML=skeleton('正在核对原计算、来源和气象时段…')
  try{
   const ctx=await req('/api/study-source',{group,source})
   if(ticket!==n||!api.current())return
   const active=ctx.history.environments.filter(e=>e.selectable)
   if(active.length!==1||active[0].days!==365||ctx.group!==group)throw Error('无法确认这一组的全年气象时段，请重新核对。')
   let initial
   if(query.channel&&source===which){
    const series=Object.hasOwn(ctx.channels,query.channel)?ctx.channels[query.channel]:null
    if(!series)throw Error('找不到对照表指定的原始变量。没有改用其他变量。')
    const mm=pad(month),end=[0,31,28,31,30,31,30,31,31,30,31,30,31][month] // 365-day period verified above.
    initial={env:active[0].id,series,start:month?mm+'-01':'01-01',end:month?mm+'-'+end:'12-31'}
   }else if(!query.channel&&source===which&&!saved('hist.'+ctx.pair.token).series){
    initial={env:active[0].id,series:source==='main'?ctx.channels.cool:ctx.channels.latent_c,start:'07-01',end:'07-31'}
   }
   page=document.createElement('div');panels[source]=page
   out.replaceChildren(page)
   showHistory(page,ctx,{...api,initial})
   if(pending){page.onLocate?.(pending);pending=''}
  }catch(e){
   if(ticket!==n||!api.current())return
   out.innerHTML=notice(e.message,true)+'<button data-retry class="plain">重新读取档案</button>'
   $('[data-retry]',out).onclick=()=>load(source)
  }
 }
 actions.forEach(b=>b.onclick=()=>{api.source?.(b.dataset.bundle);load(b.dataset.bundle)})
 load(which)
}
