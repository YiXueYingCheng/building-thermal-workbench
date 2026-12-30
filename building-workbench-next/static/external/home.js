import {$,$$,req,esc,skeleton,notice,opt,setSession,saveBlob,idtail} from './view.js'
import {showGeometry} from './geometry.js'
import {showHistory,showResearchHistory} from './history.js'
import {arrange} from './arrange.js'
import {showChooser,showReceipt} from './reuse.js'
import {choose,source} from './register.js'

const tabs={model:'建筑与构造',history:'原始结果',reuse:'复用结果',import:'导入工作台',plan:'文件副本',origin:'来源与登记'}
const modes={bound:'输入与原库相符',model:'已识别输入',history:'单独查库',conflict:'配对冲突',separate:'待核对来源'}
import {nativeImport} from './native-import.js'
import {thumb,projectAt} from './cards.js'
// A preset is visible only when this workspace explicitly supplies its metadata.
function catalogue(features){
 const items=new Map(),groups=new Map(),folders=new Map()
 const studies=features?.studies===true,studyTitle=features?.study_title||'已有研究档案'
 const studyIds=new Set(studies&&Array.isArray(features.study_examples)?features.study_examples:[])
 for(const k of Array.isArray(features?.examples)?features.examples:[]){
  if(typeof k!=='string'||!k||items.has(k)||!Object.hasOwn(features.examples_meta||{},k))continue
  const m=features.examples_meta[k]
  if(typeof m?.scope!=='string'||!m.scope)continue
  const label=String(m.title||k),study=studyIds.has(k)
  const item={k,label,study,history:study||m.has_history===true,note:m.description||''}
  items.set(k,item)
  if(!folders.has(m.scope))folders.set(m.scope,study?studyTitle:m.group||label)
  if(study)continue
  const key=m.group||m.scope
  if(!groups.has(key))groups.set(key,{label:m.group||label,choices:[]})
  item.group=groups.get(key);item.group.choices.push(item)
 }
 for(const {choices} of groups.values()){
  const counts=new Map()
  for(const item of choices)counts.set(item.label,(counts.get(item.label)||0)+1)
  for(const item of choices)if(counts.get(item.label)>1)item.label+=' · '+item.k
 }
 return {items,groups:[...groups.values()],folders,studies,studyTitle,studyItems:[...items.values()].filter(m=>m.study)}
}
const choices=(list,k)=>list.map(m=>opt(m.k,m.label,m.k===k)).join('')
function sampleCard(v,i,results){
 const item=v.choices[0]
 return `<article class="xs-card" data-card="${esc(item.k)}">${thumb(i%3)}
   <div class="xs-card-body"><h2>${esc(v.label)}</h2><p data-dimensions></p><p class="mini" data-description>${esc(item.note)}</p>
   ${v.choices.length>1?`<label class="xs-choice"><select aria-label="${esc(v.label)}的输入">${choices(v.choices,item.k)}</select></label>`:''}
   <div class="xs-actions"><button class="plain" data-tab="model">看模型</button><button class="${results?'primary':'plain'}" data-tab="history"${item.history?'':' hidden'}>看原结果</button><button class="${results&&item.history?'plain':'primary'}" data-tab="import">导入工作台</button></div></div></article>`
}
function title(ctx){
 if(ctx.saved)return ctx.saved.title+' · v'+ctx.saved.version
 if(ctx.native)return ctx.native.city+' · 批次 '+ctx.native.batch.slice(-8)
 if(ctx.preset?.study)return ctx.preset.label+' · '+ctx.k+' 组'
 return ctx.preset?.label||ctx.model?.name||'结果库 · '+idtail(ctx.base?.pair.history)
}
function intro(ctx){
 const {model:m,base:c,saved:v}=ctx
 return [m?.format,m&&'EnergyPlus '+m.version,m&&m.floors.length+' 层',m&&m.zones.length+' 个热区',!v&&ctx.preset?.note,v?v.details:m?.source?.control,!v&&c?modes[c.pair.mode]:null].filter(Boolean).map(esc).join('　·　')
}
function lookup(q){
 if(q.project)return {project:q.project,version:String(q.version)}
 if(q.batch)return {batch:q.batch,index:String(q.index??0),...(q.summary?{summary:q.summary}:{})}
 if(q.bookmark?.startsWith('external_'))return {receipt:q.bookmark}
 if(q.bookmark)return {bookmark:q.bookmark}
 if(q.selection)return {selection:q.selection}
 if(q.example)return {example:q.example}
 if(q.tab==='compare')return {study:true,reference:q.reference||'',other:q.study||''}
 if(q.tab==='pick')return {pick:q.scope||'folder'}
 return {landing:q.tab==='results'?'results':'home'}
}
async function load(id,refresh){
 if(id.project){
  const v=await req('/api/version',id)
  return {saved:v.version,model:v.model,base:v.original,k:v.version.from_example,rev:v}
 }
 let base
 if(id.bookmark)base=(await req('/api/reopen',{id:id.bookmark})).case
 else if(id.selection)base=await req('/api/case',id.selection)
 else base=await req(id.batch?'/api/batch':'/api/example',refresh?{...id,refresh:'1'}:id)
 const conflict=!['model','bound','history'].includes(base.pair.mode)
 return {base,k:id.example,model:conflict?null:base.model,conflict,native:base.native}
}
function projects(data){
 const byId=new Map()
 for(const v of data.versions){
  if(!byId.has(v.project))byId.set(v.project,[])
  byId.get(v.project).push(v)
 }
 const list=[...byId].map(([k,all])=>{
  const v=all[0]
  return `<div class="xs-item" data-project="${esc(k)}">
  ${thumb(0,true)}<div><h3>${esc(v.title)}</h3><p class="mini">${esc(v.input_name)} · ${v.zones} 个热区 · 最近 ${esc(v.created.slice(0,16).replace('T',' '))}</p></div>
  <select aria-label="${esc(v.title)}的版本">${all.map(v=>opt(v.version,'v'+v.version+' · '+v.details+(v.weather_name?' · 已选气象':''))).join('')}</select>
  <div class="actions"><button class="plain" data-version="model">打开</button><button class="plain" data-version="plan">编辑副本</button></div></div>`
 }).join('')
 const receipts=data.receipts||[]
 const shelf=receipts.length?`<div class="xs-divider"><h2>已复用的结果 <small>${receipts.length} 份清单</small></h2>
  ${receipts.map(b=>`<div class="rr-result-line"><div><h3>${esc(b.title)}${b.revision?' · v'+b.revision:''}</h3>
    <p class="mini">${esc(b.source)} · ${esc(b.engine.split('-')[0])} · ${b.count} 项 · ${esc(b.created.slice(0,16).replace('T',' '))}</p></div>
    <button class="plain" data-receipt="${esc(b.id)}">打开已复用结果</button></div>`).join('')}</div>`:''
 return `${shelf}<div class="xs-divider"><h2>外部试改文件 <small>${byId.size} 组 · ${data.versions.length} 个版本</small></h2>
 ${list||'<p class="mini">使用「导出试改副本」单独保存的文件会列在这里。</p>'}</div>
 <div class="xs-divider"><h2>已登记原件 <small>${data.bookmarks.length} 份</small></h2>
 ${data.bookmarks.map(b=>`<div class="xs-item xs-bookmark">${b.model?thumb(1,true):'<div class="mx-dbonly">仅结果</div>'}<div><h3>${esc(b.title)}</h3><p class="mini">${esc([b.model,b.history].filter(Boolean).join(' · '))}</p></div><small>${esc(modes[b.mode])}</small><button class="plain" data-bookmark="${esc(b.id)}">核对并打开</button></div>`).join('')||'<p class="mini">从「来源与登记」记住本机文件的位置。原文件移动或变化后需重新核对。</p>'}</div>`
}

export function mount(node,readToken,onLibraryChange,onWorkspace,shared){
 setSession(readToken)
 const root=node.shadowRoot||node.attachShadow({mode:'open'})
 root.innerHTML=`<link rel="stylesheet" href="/thermal-flow.css"><link rel="stylesheet" href="/layer-history.css">${['style','geometry','arrange','workbench','native-import','reuse'].map(f=>`<link rel="stylesheet" href="/external/${f}.css">`).join('')}
 <div class="xs-main"></div>`
 const stage=$('.xs-main',root),pages=new Map()
 let active=null,paused=false,serial=0,libraryEpoch=0
 let directory
 function features(){
  return directory??=req('/api/features').then(catalogue).catch(e=>{directory=null;throw e})
 }
 function link(q){
  const a={panel:'external'}
  for(const key of ['example','batch','index','summary','project','version','bookmark','tab','reference','study','scope','archive','channel','month']){
   if(q[key]!=null&&q[key]!=='')a[key]=q[key]
  }
  return location.pathname+'?'+new URLSearchParams(a)
 }
 function address(p){
  if(p!==active||paused||!node.isConnected)return
  onWorkspace?.(p.q)
  history.replaceState(history.state,'',link(p.q.selection?{tab:'pick'}:p.q))
 }
 function scroll(p,y,immediate=false){
  const apply=()=>{if(p===active&&!paused&&node.isConnected)window.scrollTo({top:y,left:0,behavior:'instant'})}
  if(immediate)apply()
  requestAnimationFrame(apply)
 }
 function capture(){
  if(active&&!paused&&node.isConnected)active.y=scrollY
 }
 function changed(){libraryEpoch++;onLibraryChange?.()}
 function move(q,fresh=false){
  capture()
  paused=false
  const id=lookup(q),key=JSON.stringify(id)
  let p=pages.get(key)
  if(fresh){pages.delete(key);p=null}
  const first=!p
  if(!p){
   p={id,key,container:document.createElement('div'),serial:++serial,q,y:0,views:{},dirty:false}
   pages.set(key,p)
  }
  active=p
  if(stage.firstChild!==p.container)stage.replaceChildren(p.container)
  if(first){
   if(id.landing)landing(p)
   else if(id.pick)choose(p.container,{features,back:()=>move({tab:'home'}),selection:(s,tab)=>move({selection:s,tab})},q.scope)
   else if(id.receipt)showReceipt(p.container,id.receipt,{back:()=>move({tab:'home'})})
   else if(id.study)comparison(p)
   else open(p,fresh)
  }else{
   if(id.landing&&p.epoch!==libraryEpoch)refreshLibrary(p)
   if(p.switch&&q.tab)p.switch(q.tab,q.roof)
   else if(!p.switch&&p.loading)p.q=q
  }
  if(id.landing)renderDrafts(p)
  address(p);scroll(p,p.y,true)
  if(pages.size>8){
   for(const [k,s] of pages){
    if(pages.size<=8)break
    if(!s.dirty&&!s.loading&&s!==p&&!s.id.landing&&!s.id.study&&!s.id.pick)pages.delete(k)
   }
  }
 }
 function landing(p){
  const el=p.container,results=p.id.landing==='results'
  el.innerHTML=`<div class="xs-head"><div><h1>${results?'外部历史结果':'外部研究库'}</h1><p>${results?'选择已有的 EnergyPlus SQL 结果库，按房间、构件或时段查看原始读数。':'查看 IDF、epJSON 模型和已有 SQL 结果，或把模型导入「编辑方案」。'}</p></div>
     <div class="actions"><button class="plain" data-saved>我的方案</button><button class="primary" data-pick>${results?'打开本机结果库':'打开本机模型或结果'}</button></div></div>
    <div data-presets></div>
    <div data-ordinary></div><div data-lib></div>`
  $('[data-pick]',el).onclick=()=>move({tab:'pick'})
  $('[data-saved]',el).onclick=()=>$('[data-ordinary]',el).scrollIntoView({block:'start'})
  renderPresets($('[data-presets]',el),results)
  renderDrafts(p);refreshLibrary(p)
 }
 async function renderPresets(el,results){
  el.replaceChildren()
  try{
   const {items,groups,studies,studyItems,studyTitle}=await features()
   el.innerHTML=(groups.length?`<div class="xs-cards">${groups.map((s,i)=>sampleCard(s,i,results)).join('')}</div>`:'')+
    (studies?`<section class="xs-project"><div><h2>${esc(studyTitle)}</h2><p>按温控和屋面条件比较全年与逐月热量。</p></div>
     <div class="xs-actions"><button class="primary" data-study>对照已有结果</button>
      ${studyItems.length?`<select aria-label="研究组" data-group>${studyItems.map(m=>opt(m.k,m.k+' 组 · '+m.label)).join('')}</select>
      <button class="plain" data-plan>用本组模型建方案</button><button class="plain" data-original>查看本组原始结果</button>`:''}</div></section>`:'')
   if(studies)$('[data-study]',el).onclick=()=>move({tab:'compare'})
   if(studyItems.length){
    const group=$('[data-group]',el)
    $('[data-plan]',el).onclick=()=>move({example:group.value,tab:'import'})
    $('[data-original]',el).onclick=()=>move({example:group.value,tab:'history'})
   }
   $$('[data-card]',el).forEach(card=>{
    const variant=$('select',card),selected=()=>items.get(variant?.value||card.dataset.card)
    const show=()=>{
     const item=selected()
     $('[data-tab="history"]',card).hidden=!item.history
     $('[data-description]',card).textContent=item.note
     $('[data-dimensions]',card).textContent=''
     projectAt(card,{example:item.k})
    }
    if(variant)variant.onchange=show
    show()
    $$('[data-tab]',card).forEach(b=>b.onclick=()=>move({example:selected().k,tab:b.dataset.tab}))
   })
  }catch{
   el.innerHTML=notice('暂时未能读取工作区资料目录，仍可打开本机文件。',true)+'<button class="plain">重试</button>'
   $('button',el).onclick=()=>renderPresets(el,results)
  }
 }
 function renderDrafts(p){
  const area=$('[data-ordinary]',p.container);if(!area)return
  const list=shared.native?.drafts?.()||[]
  const stamp=JSON.stringify(list);if(stamp===p.nativeStamp)return
  p.nativeStamp=stamp
  area.innerHTML=`<section class="xs-divider" aria-label="导入工作台的方案">
  <h2>已导入工作台 <small>${list.length} 个研究方案</small></h2>
  ${list.length?list.map(r=>`<div class="im-draft"><div><h3>${esc(r.name)}</h3><p class="mini">版本 ${r.revision} · ${r.site_count} 个地点 · ${r.step_minutes} 分钟步长</p></div>
   <button type="button" class="plain" data-open-draft="${esc(r.id)}">继续编辑</button></div>`).join(''):'<p class="mini">点击「导入工作台」建立研究方案。这里和「编辑方案」打开的是同一份内容。</p>'}
   <div data-edit-warning role="status"></div></section>`
  $$('[data-open-draft]',area).forEach(btn=>btn.onclick=async()=>{
   btn.disabled=true
   try{await shared.native.open(btn.dataset.openDraft,()=>active===p&&!paused&&area.isConnected)}
   catch(e){$('[data-edit-warning]',area).innerHTML=notice(e.message,true)}
   finally{btn.disabled=false}
  })
 }
 async function refreshLibrary(p){
  const el=$('[data-lib]',p.container)
  p.epoch=libraryEpoch;el.innerHTML=skeleton('读取本机方案和原件登记…')
  try{
   const data=await req('/api/library')
   el.innerHTML=projects(data)
   $$('[data-receipt]',el).forEach(b=>b.onclick=()=>move({bookmark:b.dataset.receipt}))
   $$('[data-project]',el).forEach(row=>{
     const v=$('select',row)
     v.onchange=()=>projectAt(row,{project:row.dataset.project,version:v.value})
     v.onchange()
   })
   $$('[data-bookmark]',el).forEach(b=>projectAt(b.closest('.xs-item'),{id:b.dataset.bookmark}))
   $$('[data-version]',el).forEach(b=>b.onclick=()=>{
    const row=b.closest('[data-project]')
    move({project:row.dataset.project,version:$('select',row).value,tab:b.dataset.version})
   })
   $$('[data-bookmark]',el).forEach(b=>b.onclick=()=>move({bookmark:b.dataset.bookmark}))
  }catch(e){el.innerHTML=notice(e.message,true)+'<button class="plain">重试</button>';$('button',el).onclick=()=>refreshLibrary(p)}
 }
 async function comparison(p){
  const el=p.container
  el.innerHTML='<div class="xs-return"><button class="text" data-back>← 外部研究库</button></div><div data-compare></div>'
  $('[data-back]',el).onclick=()=>move({tab:'home'})
  const host=$('[data-compare]',el)
  host.innerHTML=skeleton('正在核对研究档案…')
  try{
   const {studies,studyTitle,studyItems}=await features()
   if(!studies){host.innerHTML=notice('当前工作区未附带这份研究档案，未改用其他结果。',true);return}
   if(!$('[data-study-style]',root)){
    const sheet=document.createElement('link')
    sheet.rel='stylesheet';sheet.href='/external/study.css';sheet.dataset.studyStyle=''
    root.insertBefore(sheet,stage)
   }
   const {showStudy}=await import('./study.js')
   await showStudy(host,{title:studyTitle,reference:p.q.reference,study:p.q.study,
    canPlan:id=>studyItems.some(m=>m.k===id),onPlan:id=>move({example:id,tab:'import'})})
  }catch(e){
   host.innerHTML=notice(e.message,true)+'<button class="plain">重试</button>'
   $('button',host).onclick=()=>comparison(p)
  }
 }
 async function open(p,refresh){
  const el=p.container
  p.loading=true
  el.innerHTML=`<div class="xs-return"><button class="text" data-back>← 外部研究库</button></div>${skeleton('核对模型、几何与已有结果…')}`
  $('[data-back]',el).onclick=()=>move({tab:'home'})
  try{
   const presets=p.id.example?await features():null
   if(presets&&!presets.items.has(p.id.example))throw Error('当前工作区没有提供此模型。请重新选择本机资料。')
   const ctx=await load(p.id,refresh)
   if(ctx.k)ctx.preset=(presets||await features().catch(()=>null))?.items.get(ctx.k)
   if(pages.get(p.key)!==p)return
   detail(p,ctx)
  }catch(e){
   console.warn('读取建筑',e.message)
   el.innerHTML='<div class="xs-return"><button class="text" data-back>← 外部研究库</button></div>'+notice(e.message,true)+'<div class="actions"><button class="primary" data-retry>重新读取</button><button class="plain" data-source>另选资料</button></div>'
   $('[data-retry]',el).onclick=()=>move(p.q,true)
   $('[data-back]',el).onclick=()=>move({tab:'home'})
   $('[data-source]',el).onclick=()=>move({tab:'pick'})
  }finally{p.loading=false}
 }
 function detail(p,ctx){
  const el=p.container,m=ctx.model,c=ctx.base,v=ctx.saved
  const canPlan=!!m&&(!!ctx.rev?.editor||!!c&&['bound','model'].includes(c.pair.mode))
  const archived=!!ctx.preset?.study&&!!c&&(!v||v.raw)
  const historyAllowed=(c?.history||archived)&&!ctx.conflict&&(!v||v.raw)
  const reuseAllowed=!!historyAllowed&&!v
  const available={model:!!m,reuse:reuseAllowed,import:canPlan&&!v,plan:canPlan,history:!!historyAllowed,origin:true}
  const part=ctx.preset?.group
  const titleText=title(ctx)
  const changeSites=part?.choices.length>1&&!v
  const draftTitle=titleText
  const home=()=>move({tab:'home'})
  el.innerHTML=`<div class="xs-return"><button class="text" data-back>← 外部研究库</button>
   ${p.id.selection?'<button class="text" data-picker>重选输入与结果</button>':''}
   ${archived?'<button class="text" data-compare>查看研究对照 →</button>':''}</div>
   <div class="xs-head xs-context"><div><h1>${esc(titleText)}</h1><p>${intro(ctx)}</p></div>
   <div class="actions">
    ${changeSites?`<select data-alternate aria-label="选择输入">${choices(part.choices,ctx.k)}</select>`:''}
    ${canPlan&&!v?`<button data-new class="primary" aria-expanded="false">导入工作台</button>`:''}
    ${v?'<button class="plain" data-saved-input>导出本版输入</button>':''}
    ${!p.id.selection?'<button class="plain" data-renew>重新核对</button>':''}
   </div></div>
   <div data-alert aria-live="polite"></div>
   ${(ctx.rev?.notices||[]).map(n=>notice(n,true)).join('')}
   ${v&&!v.raw?`<div class="xs-unsim"><b>本版输入已改动，尚无本版计算结果。</b>${c?.history?'<button class="text" data-previous>单独看原始结果</button>':''}</div>`:''}
   <div class="xs-tabs" role="tablist" aria-label="本次建筑">
   ${Object.entries(tabs).filter(([t])=>available[t]).map(([t,l])=>`<button type="button" id="xs-tab-${t}" role="tab" aria-controls="xs-panel-${t}" data-view-tab="${t}">${t==='plan'?(v?'编辑试改副本':'导出试改副本'):l}</button>`).join('')}</div>
   <div class="xs-body"></div>`
  const body=$('.xs-body',el),alert=$('[data-alert]',el)
  $('[data-back]',el).onclick=home
  const bind=(key,fn)=>{const b=$('['+key+']',el);if(b)b.onclick=fn}
  bind('data-picker',()=>move({tab:'pick'}))
  bind('data-compare',()=>move({tab:'compare'}))
  bind('data-previous',()=>move({selection:c.selection,tab:'history'}))
  bind('data-renew',()=>{
   if(!p.dirty)return move(p.q,true)
   alert.innerHTML=notice('重新核对来源会清除本页未保存的安排。已保存版本不受影响。',true)+'<div class="actions"><button class="plain" data-confirm>放弃本页修改并重读</button><button class="text" data-cancel>保留修改</button></div>'
   $('[data-confirm]',alert).onclick=()=>move(p.q,true)
   $('[data-cancel]',alert).onclick=()=>alert.replaceChildren()
  })
  const alternate=$('[data-alternate]',el)
  if(alternate)alternate.onchange=()=>{
   const example=alternate.value;alternate.value=ctx.k
   move({example,tab:p.q.tab})
  }
  bind('data-new',()=>switchTab('import'))
  function afterSave(r){
   changed()
   if(active===p&&!paused)move({project:r.project,version:String(r.version),tab:'plan'})
   else {
    alert.innerHTML=notice('已保存为 v'+r.version+'。可从外部研究库重新打开。')
    if(active===p)address(p)
   }
  }
  bind('data-saved-input',async e=>{
   const b=e.currentTarget;b.disabled=true
   try{
    const buf=await req('/api/saved-download',{project:v.project,version:v.version,claim:v.claim_id},true,true)
    saveBlob(buf,ctx.rev.summary.filename)
   }catch(err){alert.innerHTML=notice(err.message,true)}
   finally{b.disabled=false}
  })

  const buttons=$$('[data-view-tab]',el)
  function switchTab(name,roof=null){
   if(!Object.hasOwn(available,name)||!available[name])name=available.model?'model':available.history?'history':'origin'
   const prev=p.q.tab
   if(p.views[prev]&&name!==prev&&active===p)p.views[prev].y=p.y||0
   p.q={...p.q,tab:name};delete p.q.roof
   if($('[data-new]',el))$('[data-new]',el).hidden=name==='import'
   address(p)
   buttons.forEach(b=>{
    const yes=b.dataset.viewTab===name
    b.setAttribute('aria-selected',String(yes));b.tabIndex=yes?0:-1
   })
   if(name==='reuse'&&p.views[name]&&p.views[name].from!==p.q.archive){p.views[name].remove();delete p.views[name]}
   let section=p.views[name]
   if(!section){
    section=p.views[name]=document.createElement('section')
    section.setAttribute('role','tabpanel')
    section.id='xs-panel-'+name;section.setAttribute('aria-labelledby','xs-tab-'+name)
    body.append(section)
    if(name==='import')nativeImport(section,ctx,{title:draftTitle+' · 研究方案'},
       {...shared.native,history:historyAllowed?()=>switchTab('history'):null,touched:flag=>{p.dirty=flag},fresh:()=>move(p.q,true),current:()=>active===p&&p.q.tab==='import'&&!paused&&section.isConnected,back:()=>switchTab('model')})
    if(name==='model'){
     p.map=showGeometry(section,m,{key:p.key,heading:false,onRoof:canPlan?obj=>{switchTab('plan',obj)}:null,
       onMeasure:canPlan?(obj,kind)=>{switchTab('plan');p.plan?.measure(obj,kind)}:null,
       onHistory:historyAllowed?obj=>{switchTab('history');p.views.history.onLocate?.(obj)}:null})
    }
    if(name==='origin'){
     if(c)source(section,c,{changed,selection:s=>move({selection:s})})
     if(v)section.insertAdjacentHTML('afterbegin',`<div class="panel xs-evidence"><h3>${esc(v.title)} · v${v.version}</h3>
      <p>${esc(v.details)} · ${esc(v.weather_name||'未选择气象')}${v.base_version?' · 基于 v'+v.base_version:''}</p>
      <p>本版输入</p><code>${esc(v.sha)}</code><p>最初输入</p><code>${esc(v.anchor)}</code></div>`)
    }
    if(name==='reuse'){
     const launch=async()=>{
      try{
       if(!archived&&(c?.pair.mode!=='bound'||m?.format!=='IDF')){
        const reason=c?.pair.mode!=='bound'?'还缺能把本次输入和这份结果库对应起来的运行清单。请保留原交付包和气象文件，重新选择同一次计算的输入和原库。':
          '这里登记的是 epJSON 输入与历史结果。此入口能核对 OpenStudio 原交付包或已登记的研究包，不能凭这两个文件确认执行经过。工作台原有批次请从对应方案的计算安排核对复用。'
        section.innerHTML=`<section class="rr-box"><h2>可查看历史，暂不能按这份原件复用</h2><p>${esc(reason)}</p>
         <div class="actions"><button class="primary" data-x-history>看原始结果</button><button class="plain" data-x-info>核对来源</button></div></section>`
        $('[data-x-history]',section).onclick=()=>switchTab('history')
        $('[data-x-info]',section).onclick=()=>switchTab('origin')
        return
       }
       section.innerHTML=skeleton('正在读取所选原件…')
       const selection=archived?(await req('/api/study-source',{group:ctx.k,source:p.q.archive||'main'})).selection:c.selection
       showChooser(section,{selection},{changed,top:()=>{if(active===p&&!paused&&p.q.tab==='reuse')section.scrollIntoView({block:'start'})}})
      }catch(e){
       section.innerHTML=notice(e.message,true)+'<button class="plain" data-try>重新核对</button>'
       $('[data-try]',section).onclick=launch
      }
     }
     section.from=p.q.archive;launch()
    }
    if(name==='history'){
     const current=()=>pages.get(p.key)===p
     if(archived){
      const start={archive:p.q.archive,channel:p.q.channel,month:p.q.month}
      showResearchHistory(section,ctx.k,start,{current,source:kind=>{
       p.q.archive=kind
       p.q.channel=kind===start.archive?start.channel:null;p.q.month=kind===start.archive?start.month:null
       address(p)
      }})
     }else showHistory(section,c,{current})
    }
    if(name==='plan'){
     const inner=document.createElement('div')
     section.innerHTML=notice(v?'这里只编辑和导出试改文件。如需继续计算，请导出本版输入，再从外部研究库打开并导入工作台。':'这里用于单独导出试改文件。要同时修改多个构件、作息或除湿策略，请用「导入工作台」。')
     section.append(inner)
     p.plan=arrange(inner,ctx,{
      title:draftTitle,shared,afterSave,dirty:d=>p.dirty=d,openStudy:archived?reference=>move({tab:'compare',reference}):null,
      locate:obj=>{switchTab('model');if(obj)p.map?.select(obj)}
    })}
   }
   for(const [k,v] of Object.entries(p.views))v.hidden=k!==name
   if(roof&&name==='plan')p.plan?.selectRoof(roof)
   if(prev!==name||roof){
    p.y=roof?0:section.y||0;scroll(p,p.y)
   }
  }
  p.switch=switchTab
  buttons.forEach((b,i)=>{
   b.onclick=()=>{capture();switchTab(b.dataset.viewTab)}
   b.onkeydown=e=>{
    const j={ArrowLeft:(i+buttons.length-1)%buttons.length,ArrowRight:(i+1)%buttons.length,Home:0,End:buttons.length-1}[e.key]
    if(j!=null){e.preventDefault();buttons[j].focus();buttons[j].click()}
   }
  })
  switchTab(p.q.tab,p.q.roof)
 }
 return {
  resume(q){
   if(q||!active){move(q||{tab:'home'});return}
   if(paused){paused=false;if(active.id.landing)renderDrafts(active);address(active);scroll(active,active.y,true)}
  },
  pause(){capture();paused=true}
 }
}
