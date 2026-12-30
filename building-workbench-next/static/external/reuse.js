import {$,$$,esc,num,opt,notice,skeleton,req,setSession,bytes,saved,remember} from './view.js'
import {chart} from './history.js'

const rate=(v,p)=>({Timestep:`每 ${p.step_minutes} 分钟`,Hourly:'逐时',Daily:'逐日',Monthly:'逐月',RunPeriod:'整期',Detailed:'系统小步'})[v]||v
const dataName=r=>r.label||r.name
const object=r=>r.meter?'整栋':r.key||r.object||'未命名对象'
const say=r=>object(r).toLowerCase()==='environment'?'室外':object(r)
const kind=(r,p)=>[dataName(r),rate(r.rate||r.frequency,p),r.derived?'汇总':'原始',say(r)].join(' · ')
const idOf=(r,rate=r.frequency)=>r.id+'_'+rate
const en=p=>'EnergyPlus '+p.engine.split('-')[0]
const openLink=id=>location.pathname+'?'+new URLSearchParams({panel:'external',bookmark:id})
const verdict=p=>`<span class="rr-good">已核对</span> ${p.days} 天 · ${en(p)} · ${p.start} 至 ${p.end}`
const lnk=(query,title)=>`<a href="/?${esc(new URLSearchParams(query))}" target="_blank" rel="noopener">${esc(title)} ↗</a>`
function evidence(o){
 const p=o.proof
 const msg=p.flags_unfilled||String(p.completed).toUpperCase()==='FALSE'&&String(p.completed_successfully).toUpperCase()==='FALSE'?
  '库内两项完成标志仍是 FALSE / FALSE，可能沿用了初始值。已另核对结束日志、预热和正式期读数。':'执行记录和正式期读数已核对。'
 return `<details class="rr-notes"><summary>为什么可以复用 · 查看完成标志和来源</summary>
  <p>${msg}${p.exit_basis==='zero_required_by_archive_writer'?'该研究包只有在运行正常退出后才会保存，包内没有另存退出码。':''}</p>
  <p>引擎预热 ${num(p.warmup_days)} 天，收敛通过。${num(p.warnings)} 条警告，${num(p.severe)} 条严重错误。只取正式气象期，排除 ${num(p.excluded_environments??p.excluded_design_count)} 个其他环境。</p>
  ${(o.notes||[]).map(x=>`<p>${esc(x)}</p>`).join('')}
  ${o.common?`<p>与其他同条件结果共有 ${o.common} 条，${num(o.common_points)} 个读数逐个相等。选用一份来源，不重复相加。</p>`:''}
  <dl class="rr-proof">${[['引擎',p.engine],['实际输入',p.model_sha256],['气象文件',p.weather_sha256],['结果库',p.sql_sha256],['核对凭据',p.evidence_sha256]].map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
 </details>`
}
function failures(result){
 const rejected=result.rejected||[]
 if(!rejected.length)return ''
 const groups=new Map()
 for(const r of rejected){
  const cause=r.reasons.map(v=>v.replace(/。$/,'')).join('，')
  if(!groups.has(cause))groups.set(cause,[])
  groups.get(cause).push(r.label)
 }
 return `<details class="rr-notes" ${result.options.length?'':'open'}><summary>哪些来源不能代替本次计算 · ${rejected.length} 份</summary>
 <div class="rr-reject">${[...groups].map(([cause,labels])=>`<div><b>${esc(labels.join('、'))}</b><span>${esc(cause)}</span></div>`).join('')}</div></details>`
}
const explain=c=>!c?'':c.full?'该来源覆盖当前所需记录。':
  c.reasons.filter(v=>!/^\d+ 项/.test(v)).join('。')
const category=c=>c.meter?'整栋表计':/^surface/i.test(c.name)?'表面':/^site /i.test(c.name)?'室外':/loads supply|loads mixed|loads outdoor/i.test(c.name)?'送风与除湿':'房间与温控'
const duration=(v,p)=>v==='RunPeriod'&&p.start==='01-01'&&p.end==='12-31'?'全年':rate(v,p)
function grouped(rows){
 const groups=new Map()
 for(const row of rows){
  const k=JSON.stringify([row.meter,row.name.toLowerCase(),row.object,row.reason,row.basis,row.available])
  if(!groups.has(k))groups.set(k,[])
  groups.get(k).push(row)
 }
 return [...groups.values()]
}
function gasNote(rows,p){
 if(!rows.length)return ''
 return grouped(rows).map(group=>{
  const r=group[0]
  const labels=group.map(v=>duration(v.frequency,p)).join('、')
  return `<section class="rr-na">
   <div><b>不适用 · ${esc(dataName(r))}</b><span>${esc(labels)}</span></div>
   <p>${esc(r.reason)}</p>
   ${r.basis?`<details><summary>查看原模型和引擎依据</summary><p>${esc(r.basis)}</p><code>${esc(r.name.toLowerCase()==='naturalgas:facility'?'NaturalGas:Facility':r.name)}</code></details>`:''}
  </section>`
 }).join('')
}
function gaps(rows,p,terms,unverified=false){
 if(!rows.length)return ''
 const shared=rows.filter(v=>v.shared_term).length
 const remaining=rows.length-shared
 const hint=unverified?'待核对 · 查看依据':shared?
  `原字段未保存 · ${shared} 项可共用室温均值${remaining?'，仍缺 '+remaining+' 项':'，无需为此补算'}`:'未保存 · 查看缺少的记录'
 const common=rows.every(v=>v.not_requested)?'这些指标适用于本模型。原计算没有要求保存它们，所以原库没有对应记录。':
  rows.every(v=>v.basis&&v.basis===rows[0].basis)?rows[0].basis:''
 return `<details class="rr-notes ${unverified?'rr-pending':'rr-missing'}"><summary>${rows.length} 项${hint}</summary>
  ${common?`<p class="rr-source-note">${esc(common)}</p>`:''}
  ${grouped(rows).sort((a,b)=>Number(!!a[0].shared_term)-Number(!!b[0].shared_term)).map(group=>{
   const r=group[0]
   const shared=group.filter(v=>v.shared_term)
   const links=shared.map(v=>{
    const name=duration(v.frequency,p)+'室温均值'
    return terms&&!terms.has(v.shared_term)?`<small>${esc(name)}未选入此清单</small>`:
     `<button class="text" type="button" data-shared="${esc(v.shared_term)}">${terms?'查看':'定位'}${esc(name)}${terms?'':' ↓'}</button>`
   }).join('')
   return `<div class="rr-item rr-miss"><span><b>${esc(dataName(r))}</b><small>${esc(say(r))}</small></span>
    <span>${esc(group.map(v=>duration(v.frequency,p)).join('、'))}</span>
    <span>${esc(r.reason)}${r.available?.length?'（已存 '+r.available.map(f=>esc(rate(f,p))).join('、')+'）':''}
    ${!common&&r.basis?`<small>${esc(r.basis)}</small>`:''}
    ${links?`<span class="rr-shared">${links}</span>`:''}</span></div>`
  }).join('')}</details>`
}
function coverage(o,terms=null){
 const c=o.coverage,p=o.proof
 const by=kind=>c.items.filter(v=>v.kind===kind)
 if(!c)return gasNote(o.not_applicable||[],p)+gaps(o.unrecorded||[],p,terms)+gaps(o.unverified||[],p,terms,true)
 const counts=[[c.direct,'直接保存',''],[c.derived,'可汇总','rr-blue'],[c.missing,'原字段未保存','rr-lack'],[c.not_applicable,'不适用','rr-inactive']]
 if(c.unverified)counts.push([c.unverified,'待核对','rr-pending'])
 const intro=terms?'原计算安排':'本次要求'
 const content=`<div class="rr-count" aria-label="${intro} ${c.total} 项">
  ${counts.map(([n,label,style])=>`<div class="${n?style:''}"><b>${num(n)}</b><span>${label}</span></div>`).join('')}
 </div>
 ${gasNote(by('not_applicable'),p)}
 ${gaps(by('missing'),p,terms)}${gaps(by('unverified'),p,terms,true)}
 ${explain(c)?`<p class="rr-comment">${esc(explain(c))}。</p>`:''}`
 if(terms)return `<details class="rr-notes rr-original"><summary>核对原计算安排的 ${c.total} 项要求${c.not_applicable?' · '+c.not_applicable+' 项不适用':''}</summary>
  <p>这里说明原安排和这份来源的对应关系。实际复用范围以所选清单为准。</p>${content}</details>`
 return `<div class="rr-heading"><strong>本次要求 ${c.total} 项</strong><span>${c.direct+c.derived} 项可直接选用</span></div>
  ${content}`
}
const priorities=['zone air temperature','zone air relative humidity','zone ideal loads zone sensible cooling energy','zone ideal loads zone sensible heating energy','zone ideal loads supply air sensible cooling energy','zone ideal loads supply air latent cooling energy','zone ideal loads supply air total cooling energy','districtcooling:facility','electricity:facility']
function order(item){
 const rank=priorities.indexOf(item.name.toLowerCase())
 return (rank===-1?50:rank)*20+({Timestep:1,Hourly:2,Detailed:3,Daily:4,Monthly:5,RunPeriod:6}[item.rate||item.frequency]||7)
}
function optionsFor(o){
 const usable=o.series.filter(s=>s.ok)
 const byId=new Map(usable.map(r=>[r.id,r]))
 const choices=new Map()
 for(const item of o.coverage?.items||[]){
  if(!['direct','derived'].includes(item.kind))continue
  const r=byId.get(item.id)
  if(!r)continue
  choices.set(idOf(r,item.frequency),{...r,rate:item.frequency,derived:item.kind==='derived',requested:true})
 }
 for(const r of usable)if(!choices.has(idOf(r)))choices.set(idOf(r),{...r,rate:r.frequency,derived:false,requested:false})
 return [...choices].sort((a,b)=>order(a[1])-order(b[1])||a[1].id-b[1].id)
}
function rowMarkup(key,r,p){
 const from=r.derived?'由'+rate(r.frequency,p)+(r.aggregation==='Sum'?'相加':'加权平均'):'原始 · '+num(r.count)+' 个'
 const u=({C:'℃',J:'J', 'W/m2':'W/m²'})[r.unit]||r.unit
 return `<label class="rr-item" title="${esc(r.name+' · #'+r.id)}">
   <input type="checkbox" data-term="${esc(key)}"><span><b>${esc(dataName(r))}</b><small>${esc(say(r))}${u?' · '+esc(u):' · 原库未标单位'}</small></span>
   <span>${esc(rate(r.rate,p))}</span><span class="${r.derived?'rr-blue':'rr-origin'}">${esc(from)}${r.shared?'<small class="rr-common">热区均温共用</small>':''}</span></label>`
}
async function budgetFor(review){
 const payload={review_id:review.id,plan_sha256:review.plan_sha256}
 return req('/api/calculation-budget',payload,true)
}


export function showChooser(host,request,opts={}){
 const panel=document.createElement('section')
 panel.className='rr-shell'
 host.replaceChildren(panel)
 let live=null,seq=0
 const again=()=>load()
 async function load(){
  const generation=++seq
  panel.innerHTML=skeleton(request.selection?'正在核对原件、结束日志和正式期读数…':'正在比对本次输入、气象和已有结果。首次会逐条核对全年记录…')
  panel.setAttribute('aria-busy','true')
  try{
   const data=await req('/api/reuse-check',request,true)
   if(generation!==seq)return
   const prev=live
   live=data
   draw(data.options.findIndex(x=>x.claim===prev?.claim))
  }catch(err){
   if(generation!==seq)return
   panel.innerHTML=`<section class="rr-box"><h2>这次没能确认可复用的原件</h2>${notice(err.message,true)}
   <p>仍可查阅原有记录。这里只在来源和执行情况都能核实后提供复用。</p>
   <button class="plain" data-retry>重新核对</button></section>`
   $('[data-retry]',panel).onclick=again
  }finally{if(generation===seq)panel.setAttribute('aria-busy','false')}
 }
 const chosenBySource=new Map()
 function draw(index=0){
  const data=live,t=data.target,scope=t?.scope
  const context=t?[t.title,t.city,t.mode==='natural'?'自然室温':'温控',t.step_minutes+' 分钟',en(t)].map(esc).join(' · '):'按原模型、原气象和原引擎核对'
  const o=data.options[Math.max(index,0)]
  const head=`<div class="rr-top"><div><h2>${o?(t?'本次有哪些数据可以直接用？':'原计算可以直接用哪些数据？'):'这次条件下没有找到可直接用的记录'}</h2>
   <p>${context}${scope?.modified?' · 按本次未保存设置核对':''}</p></div><button class="plain" data-retry>重新核对</button></div>`
  if(!o){
   panel.innerHTML=`<div class="rr-box">${head}<p>${data.rejected?.length?'下面列出了每份结果不匹配的原因。':'当前没有与这份模型配对并登记的外部结果。'}本次未启动计算。</p>${failures(data)}${data.origin?lnk(data.origin,'按原件单独复用'):''}</div>`
   $('[data-retry]',panel).onclick=again
   return
  }
  live.claim=o.claim
  const p=o.proof,c=o.coverage,rows=optionsFor(o)
  const sharedTerms=new Set((c?.items||[]).map(v=>v.shared_term).filter(Boolean))
  for(const [k,r] of rows)if(sharedTerms.has(k))r.shared=true
  const requested=rows.filter(([,r])=>r.requested),other=rows.filter(([,r])=>!r.requested)
  const missing=o.series.filter(r=>!r.ok)
  const picked=chosenBySource.get(o.claim)||new Set((c?requested:rows).map(([key])=>key))
  chosenBySource.set(o.claim,picked)
  const list=(arr)=>arr.map(([key,row])=>rowMarkup(key,row,p)).join('')
  const further=other.length>0&&requested.length>0
  const useable=`<div class="rr-choices" aria-label="可勾选的已有数据">
   <div class="rr-toolbar"><strong>选择要复用的数据</strong>
    <div>${requested.length?'<button class="text" data-action="requested">按本次要求选</button>':''}
    <button class="text" data-action="all">全选</button><button class="text" data-action="none">清空</button></div>
   </div>
   <div class="rr-filter"><input type="search" aria-label="筛选指标或对象" placeholder="查找指标或对象" data-search>
    <select aria-label="指标分类" data-filter>${opt('','全部类别')}${[...new Set(rows.map(([,r])=>category(r)))].map(v=>opt(v,v)).join('')}</select></div>
   ${requested.length?`<h3>本次要求中可用的 ${requested.length} 项</h3>${list(requested)}`:''}
   ${further?`<details class="rr-more"><summary>同一来源还保存了 ${other.length} 条原始记录</summary>${list(other)}</details>`:list(other)}
   <p hidden data-empty>未找到匹配的指标，换一个关键词试试。</p>
   ${missing.length?`<details class="rr-notes"><summary>未通过核对的 ${missing.length} 项</summary>${missing.map(r=>`<p>${esc(dataName(r)+' · '+say(r)+' · '+r.reason)}</p>`).join('')}</details>`:''}
  </div>`
  panel.innerHTML=`<div class="rr-box">${head}
  ${scope?.extra_natural?'<p class="rr-warn">这里只核对温控侧。自然室温按关闭空调的条件另行核对。</p>':''}
  <div class="rr-source">
   <div><b>${verdict(p)}</b>
    <h3>${esc(o.label)} · ${o.count} 条原始记录</h3>
    <p>${num(o.points)} 个读数 · ${t?'与所选工况相符':'沿用原计算条件'} · 只引用这一份来源</p>
   </div>
   ${data.options.length>1?`<label>选择同条件来源<select data-source>${data.options.map((s,i)=>opt(i,s.label+' · '+s.count+' 条',s===o)).join('')}</select></label>`:''}
  </div>
  ${!t?`<p class="rr-comment">复用后可直接查看、导出和再次打开。要核对改过设置的方案，请从「计算安排」按新条件查复用。</p>`:''}
  ${o.conflicts?`<p class="rr-warn">有 ${o.conflicts} 条记录与其他同条件来源的数值不同，请确认要使用的来源。</p>`:''}
  ${LayerHistory.render(p)}
  ${coverage(o)}${evidence(o)}${failures(data)}
  ${data.origin?`<p class="rr-separate">只看原引擎的结果？ ${lnk(data.origin,'按原件单独复用')}</p>`:''}
  </div>
  ${useable}
  <div class="rr-act">
   <div><strong role="status" data-count></strong>
   <p>只保存所选数据的引用。原库、方案和原预算保持不变。</p></div>
   <div class="rr-do"><button type="button" class="text" data-jump>调整所选指标 ↓</button><button type="button" class="primary" data-adopt>复用并查看</button></div>
   <div hidden data-submit-error></div>
  </div>`
  $('[data-jump]',panel).onclick=()=>{
   $('.rr-choices',panel).scrollIntoView({block:'start'})
   $('[data-search]',panel).focus({preventScroll:true})
  }
  const source=$('[data-source]',panel),adopt=$('[data-adopt]',panel),count=$('[data-count]',panel)
  const fields=$$('[data-term]',panel),search=$('[data-search]',panel),filter=$('[data-filter]',panel)
  const refresh=()=>{count.textContent='已选 '+picked.size+' 项 · 新增计算 0 份';adopt.disabled=!picked.size}
  function sync(){for(const f of fields)f.checked=picked.has(f.dataset.term);refresh()}
  const showRows=()=>{
   const v=search.value.trim().toLowerCase(),bucket=filter.value
   let total=0
   fields.forEach((el,i)=>{
    const r=rows[i][1]
    const show=(!bucket||category(r)===bucket)&&(!v||[r.name,say(r),dataName(r),rate(r.rate,p),'#'+r.id].join(' ').toLowerCase().includes(v))
    el.closest('label').hidden=!show
    if(show)total++
   })
   const more=$('.rr-more',panel)
   if(more){
    more.hidden=!$('label:not([hidden])',more)
    if(!more.hidden&&(v||bucket))more.open=true
   }
   const reqTitle=$('.rr-choices h3',panel)
   if(reqTitle)reqTitle.hidden=!$('.rr-choices > label:not([hidden])',panel)
   $('[data-empty]',panel).hidden=!!total
   $('[data-action=all]',panel).textContent=v||bucket?'全选筛选项':'全选'
   $('[data-action=none]',panel).textContent=v||bucket?'清空筛选项':'清空'
  }
  for(const link of $$('[data-shared]',panel))link.onclick=()=>{
   const input=fields.find(f=>f.dataset.term===link.dataset.shared)
   if(!input)return
   search.value=filter.value=''
   showRows()
   input.focus({preventScroll:true})
   input.closest('label').scrollIntoView({block:'center'})
  }
  if(source)source.onchange=()=>draw(+source.value)
  $('[data-retry]',panel).onclick=again
  search.oninput=filter.onchange=showRows
  for(const f of fields)f.onchange=()=>{picked[f.checked?'add':'delete'](f.dataset.term);refresh()}
  $$('[data-action]',panel).forEach(b=>b.onclick=()=>{
    const which=b.dataset.action
    if(which==='requested'){
     picked.clear();for(const [key] of requested)picked.add(key)
     search.value=filter.value='';showRows()
    }else for(const f of fields)if(!f.closest('label').hidden)picked[which==='all'?'add':'delete'](f.dataset.term)
    sync()
  })
  sync()
  adopt.onclick=async()=>{
   if(!picked.size||adopt.disabled)return
   const error=$('[data-submit-error]',panel)
   error.hidden=true
   const frozen=$$('input,button,select',panel).filter(b=>!b.disabled)
   frozen.forEach(b=>b.disabled=true)
   adopt.textContent='复核原件和预算…'
   const id=++seq
   try{
    const review=await req('/api/reuse-prepare',{request,claim:o.claim,items:[...picked]},true)
    opts.changed?.()
    const verified=await budgetFor(review)
    if(verified.id!==review.id||!verified.reference_only||verified.needs_compute!==0||verified.submitted)
     throw Error('预算与选择不一致，请重新核对。')
    if(seq!==id)return
    const next=document.createElement('section')
    next.className='rr-shell'
    panel.hidden=true;host.append(next)
    showReceipt(next,review.id,{verified,back:()=>{
     next.remove();panel.hidden=false;opts.top?.();adopt.focus({preventScroll:true})
    },backLabel:'返回选择',inline:true})
    opts.top?.()
   }catch(e){error.hidden=false;error.textContent=e.message}
   finally{frozen.forEach(b=>b.disabled=false);adopt.textContent='复用并查看'}
  }
 }
 load()
}


// A shortcut must identify an actual item on the receipt. Do not jump to
// an arbitrary room when a metric has several objects.
function shortcuts(items,p){
 const common=[]
 for(const idx of [0,1,2,5,6,7,8]){
  const rows=items.filter(r=>!r.derived&&r.name.toLowerCase()===priorities[idx])
  if(!rows.length||new Set(rows.map(r=>object(r))).size!==1)continue
  const r=rows[0]
  common.push(`<button type="button" class="plain" data-quick="${esc(r.term)}" title="${esc(kind(r,p))}">${esc(dataName(r))}<small>${esc(rate(r.rate,p))}</small></button>`)
  if(common.length===5)break
 }
 return common.length<2?'':`<div class="rr-quick" role="group" aria-label="常用指标">${common.join('')}</div>`
}

export async function showReceipt(host,id,opts={}){
 const again=()=>showReceipt(host,id,{...opts,verified:null})
 host.innerHTML=`<div class="xs-return"><button class="text" data-list>← ${esc(opts.backLabel||'外部研究库')}</button>
 ${opts.inline?`<a href="${esc(openLink(id))}" target="_blank" rel="noopener">单独打开这份清单 ↗</a>`:''}</div><section class="rr-shell" data-result>${skeleton('核对已保存的引用与原件…')}</section>`
 $('[data-list]',host).onclick=opts.back
 const panel=$('[data-result]',host)
 try{
  const data=opts.verified||await req('/api/reuse-review',{id})
  const p=data.proof,items=data.items.slice().sort((a,b)=>order(a)-order(b)||a.id-b.id)
  const key='receipt.'+id
  const last=saved(key).term
  panel.innerHTML=`<div class="rr-box">
   <div class="rr-top"><div><p>${esc(data.title)}${data.revision?' · v'+data.revision:''}${data.title!==data.source?' · '+esc(data.source):''}</p>
   <h2>已复用 ${items.length} 项 · 新增计算 0 份</h2></div><button class="plain" data-retry>重新核对</button></div>
   <p>${verdict(p)} · ${data.direct} 项原始记录 · ${data.derived} 项汇总</p>
   <p class="rr-comment">本次只保存 ${bytes(data.reference_bytes)} 的引用清单。再次查看需保留原件。${data.target?'原计算安排和预算不变。':''}</p>
   ${LayerHistory.render(p)}
   ${coverage(data,new Set(items.map(i=>i.term)))}
   <div class="rr-pick"><label>查看指标<select data-series>${items.map(i=>opt(i.term,kind(i,p),last===i.term)).join('')}</select></label></div>
   ${shortcuts(items,p)}
   <div class="rr-graph" data-graph></div>
   ${evidence(data)}
   <details class="rr-notes"><summary>所选清单与预算 · ${items.length} 项</summary>
   <p>本次预算只涉及所选数据，引用 ${data.source_columns} 条原始序列。未创建计算任务。</p>
   <div class="rr-derived">${items.map(item=>`<button class="plain" data-read="${esc(item.term)}">${esc(kind(item,p))}</button>`).join('')}</div>
   <code>${esc(id)}</code></details>
  </div>`
  $('[data-retry]',panel).onclick=again
  const select=$('[data-series]',panel),area=$('[data-graph]',panel)
  let generation=0
  const recent=new Map()
  async function load(){
   const term=select.value,idx=++generation,item=items.find(i=>i.term===term)
   for(const b of $$('[data-quick]',panel))b.setAttribute('aria-pressed',String(b.dataset.quick===term))
   remember(key,{term})
   const ref={id,term}
   area.innerHTML=skeleton('从原件读取并比对所选序列…')
   try{
    const result=recent.get(term)||await req('/api/reuse-records',ref)
    if(generation!==idx)return
    if(result.receipt!==id||result.term!==term||result.sql_sha256!==p.sql_sha256||
       result.value_sha256!==item.value_sha256||result.derived!==item.derived)
       throw Error('清单和本次读数不一致，请重新核对。')
    if(!recent.has(term)){recent.set(term,result);if(recent.size>2)recent.delete(recent.keys().next().value)}
    const method=item.derived?'从'+rate(item.frequency,p)+'原值'+(item.aggregation==='Sum'?'相加':'按时长加权平均')+'得到。原库没有直接保存这个频率。':
     item.frequency==='Detailed'?'按空调系统实际小步记录。相邻区间时长可能不同。':'原库直接保存，按原始时间区间显示。'
    const shared=data.coverage?.items.some(r=>r.shared_term===item.term)
    area.innerHTML=`<p class="rr-hint">${shared?'这份室温均值与本热区的平均空气温度共用同一份记录。':''}${esc(method)}${item.unit==='J'&&!item.meter?' 此处是热量，不能当作空调用电。':''}</p>
     <div class="rr-zoom"><label>查看月份<select data-month></select></label><label>查看日期<select data-day></select></label></div>
     <div class="panel rr-chart"></div>${(result.warnings||[]).map(v=>`<p class="mini">${esc(v)}</p>`).join('')}`
    plot(area,result,item,data,ref)
   }catch(e){
    if(generation!==idx)return
    area.innerHTML=notice(e.message,true)+'<button class="plain" data-try>重试读取</button>'
    $('[data-try]',area).onclick=load
   }
  }
  select.onchange=load
  $$('[data-quick]',panel).forEach(b=>b.onclick=()=>{
   if(select.value!==b.dataset.quick){select.value=b.dataset.quick;load()}
  })
  $$('[data-read],[data-shared]',panel).forEach(b=>b.onclick=()=>{
   const term=b.dataset.read||b.dataset.shared
   if(select.value!==term){select.value=term;load()}
   select.focus();select.scrollIntoView({block:'center'})
  })
  load()
 }catch(e){
  panel.innerHTML=notice(e.message,true)+'<button class="plain" data-retry>重新核对</button>'
  $('[data-retry]',panel).onclick=again
 }
}

let inDialog
export function openReuse(request,api){
 setSession(api.token)
 const signature=JSON.stringify(request)
 if(!inDialog){
   const d=document.createElement('dialog')
   d.className='ar-external-dialog'
   d.setAttribute('aria-label','复用外部结果')
   const area=document.createElement('div')
   d.append(area)
   document.body.append(d)
   const root=area.attachShadow({mode:'open'})
   root.innerHTML=`<link rel="stylesheet" href="/layer-history.css">${['style','workbench','reuse'].map(s=>`<link rel="stylesheet" href="/external/${s}.css">`).join('')}
    <div class="rr-modal"><header><strong>计算安排　/　复用外部结果</strong><button type="button" class="plain" data-close>返回安排</button></header><main></main></div>`
   const box=$('main',root)
   // A closed dialog reports a zero scrollTop. Capture the position before
   // hiding it, including Escape, and keep the same pending request and DOM.
   inDialog={d,box,top:0}
   const capture=()=>{if(d.open)inDialog.top=box.scrollTop}
   box.addEventListener('scroll',capture,{passive:true})
   d.addEventListener('cancel',capture)
   $('[data-close]',root).onclick=()=>{capture();d.close()}
 }
 const {d,box}=inDialog
 if(inDialog.signature!==signature){
  inDialog.signature=signature
  inDialog.top=box.scrollTop=0
  showChooser(box,request,{changed:api.changed,top:()=>{inDialog.top=box.scrollTop=0}})
 }
 if(!d.open){
  const top=inDialog.top
  d.showModal()
  box.scrollTop=top
 }
}


// A view is a subset of a single, already verified series. Switching dates
// never fetches that whole series again or changes the receipt.
function restrictTo(result,span){
 if(!span)return result
 const points=result.points.filter(p=>p.start_date.startsWith(span))
 let sum=0,carry=0,minutes=0,min=Infinity,max=-Infinity
 const additive=result.series.stat==='Sum'
 for(const p of points){
  const x=additive?p.value:p.value*p.minutes,total=sum+x
  carry+=Math.abs(sum)>=Math.abs(x)?(sum-total)+x:(x-total)+sum
  sum=total;minutes+=p.minutes;min=Math.min(min,p.value);max=Math.max(max,p.value)
 }
 const value=points.length===1?points[0].value:(sum+carry)/(additive?1:minutes)
 const summary={...result.summary,count:points.length,minutes,minimum:min,maximum:max,value}
 return {...result,points,summary,start:points[0].start_date,end:points.at(-1).date}
}
function plot(area,result,item,data,ref){
 const dates=[...new Set(result.points.map(p=>p.start_date))]
 const months=[...new Set(dates.map(x=>x.slice(0,2)))]
 const key='dates.'+data.id
 const old=saved(key)
 const m=$('[data-month]',area),d=$('[data-day]',area)
 m.innerHTML=opt('','全部月份')+months.map(v=>opt(v,Number(v)+' 月',old.month===v)).join('')
 m.closest('label').hidden=item.rate==='RunPeriod'||months.length===1
 const ds=()=>dates.filter(v=>v.startsWith(m.value))
 function days(first){
  d.closest('label').hidden=['Monthly','RunPeriod'].includes(item.rate)||(!m.value&&months.length>1)
  d.innerHTML=opt('','全部日期')+ds().map(v=>opt(v,v,first&&old.day===v)).join('')
 }
 function update(){
  const span=item.rate==='RunPeriod'?'':(d.closest('label').hidden?'':d.value)||m.value
  const view=restrictTo(result,span)
  const args={env:data.proof.environment,series:item.id,start:view.start,end:view.end}
  chart($('.rr-chart',area),view,args,{title:dataName(item),proof:data.proof,selection:{proof:data.id},
    pair:{history:data.proof.sql_sha256,model:data.proof.model_sha256},reference:span?{...ref,span}:ref})
 }
 days(true);update()
 m.onchange=()=>{days(false);remember(key,{month:m.value,day:''});update()}
 d.onchange=()=>{remember(key,{month:m.value,day:d.value});update()}
}

