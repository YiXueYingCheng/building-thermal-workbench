import {$,$$,esc,num,opt,bytes,req,notice,skeleton,idtail,stop} from './view.js'
const types={model:'只看模型',bound:'模型与原库已配对',conflict:'输入与结果不符',separate:'缺少配对凭据',history:'只看结果库'}
const inputLabel=m=>[m.name,m.zones&&m.zones+' 个热区',m.control].filter(Boolean).join(' · ')
function resultLabel(d){return [d.name,d.hint?.location,d.hint?.control,bytes(d.size)].filter(Boolean).join(' · ')}
export function source(host,c,call){
 const pair=c.pair,can=pair.can_register
 const missing=['separate','conflict'].includes(pair.mode)
 host.innerHTML=`${missing?notice('已停止配对。请选回原输入，或分开查看下方两份资料。',true):''}
   <section class="panel xs-evidence"><div class="between"><div><h2>${esc(types[pair.mode])}</h2>
   <p class="mini">登记保存在本工作台。再次打开会检查来源，原件留在原位置。</p></div>
   ${can?`<button class="plain" data-register ${c.registration?'disabled':''}>${c.registration?'已登记原件':'登记原件'}</button>`:''}</div>
   <div class="xs-evidence-msg" aria-live="polite"></div>
   ${missing?`<div class="actions xs-links">${pair.suggested.map((s,i)=>`<button class="primary" data-suggest="${i}">核对匹配的 ${esc(s.control||s.name)}</button>`).join('')}<button data-solo="model" class="plain">单独看输入</button><button data-solo="history" class="plain">单独查原库</button></div>`:''}
   ${(pair.notes||[]).map(n=>notice(n,true)).join('')}
   <div class="xs-columns">
    ${pair.model?`<div><h3>输入模型</h3><p>${esc(c.model.name)} · ${esc(c.model.format)} · ${esc(c.model.version)}</p><code>${esc(pair.model)}</code></div>`:''}
    ${pair.history?`<div><h3>原始结果库</h3><p>${num(c.history.series.length)} 个字典项 · ${num(c.history.environments.length)} 个气象时段</p><code>${esc(pair.history)}</code></div>`:''}
   </div>
   ${pair.proofs.length?`<details><summary>核对来源文件及摘要 · ${pair.proofs.length} 项</summary>${pair.proofs.map(p=>`<p>${esc(p.name)}</p><code>${esc(p.sha256)}</code>`).join('')}</details>`:''}
   ${c.native?`<div class="xs-columns"><div><h3>工作台原算例</h3>${esc(c.native.city)} · 批次尾号 ${esc(c.native.batch.slice(-8))} · 算例 ${c.native.index+1}<code>${esc(c.native.summary)}</code></div></div>`:''}
   ${c.model?.external_references?.length?`<details><summary>外部引用 · ${c.model.external_references.length} 项</summary><p>仅识别输入中声明的引用。不会执行模型中的插件，也不按声明路径读取其他文件。</p>
     <div class="xs-scroller">${c.model.external_references.map(i=>`<p>${esc([i.kind||i.type,i.name||i.object,i.file_name||i.file||i.target||i.reference||i.field||i.module].filter(Boolean).join(' · ')||'外部引用 '+idtail(i.reference_sha256))}</p>`).join('')}</div></details>`:''}
   ${c.model?.warnings?.length?`<details><summary>模型识别提示 · ${c.model.warnings.length} 项</summary>${c.model.warnings.map(i=>`<p>${esc(i)}</p>`).join('')}</details>`:''}
   </section>`
 const one=$('[data-register]',host)
 if(one)one.onclick=async()=>{
  one.disabled=true
  const msg=$('.xs-evidence-msg',host)
  msg.innerHTML=skeleton('重新检查输入和结果来源…')
  try{
   const r=await req('/api/register',c.selection,true)
   one.textContent='已登记原件';c.registration=r.id
   msg.innerHTML=notice('可从外部研究库的「已登记原件」重新打开。未复制原始结果库。')
   call.changed()
  }catch(e){msg.innerHTML=notice(e.message,true);one.disabled=false}
 }
 $$('[data-solo],[data-suggest]',host).forEach(b=>b.onclick=()=>{
  const s={...c.selection};delete s.proof
  if(b.dataset.solo==='model')s.db=''
  else if(b.dataset.solo==='history')s.model=''
  else s.model=pair.suggested[Number(b.dataset.suggest)].id
  call.selection(s)
 })
}
import {thumb,projectAt} from './cards.js'
export function choose(host,call,defaultScope){
 host.innerHTML=`<div class="xs-return"><button class="text" data-back>← 外部研究库</button> / 选择来源</div>
 <section class="panel xs-evidence"><div class="between"><div><h1>打开本机模型或结果</h1><p>选择资料所在的文件夹。可只读输入、只查结果，或同时选择两者。</p></div>
 <button class="primary" data-pick>选择本机文件夹</button></div>
 <p class="mini">识别 IDF、epJSON 和 EnergyPlus SQL 结果库。文件留在本机。选择「导入为方案」后还可核对气象和模型依赖。</p>
 <div class="actions xs-links" data-folders hidden></div>
 <div aria-live="polite" data-status></div><div data-dir></div></section>`
 $('[data-back]',host).onclick=call.back
 const status=$('[data-status]',host),dir=$('[data-dir]',host)
 let gen=0
 function draw(c){
  dir.innerHTML=`<div class="between xs-divider"><div><h2>${esc(c.title)}</h2><p class="mini">${c.models.length} 份输入 · ${c.histories.length} 份结果 · ${c.weather.length} 份气象文件</p></div><button class="plain" data-refresh>重新扫描</button></div>
   ${!c.models.length&&!c.histories.length?notice('没有找到可打开的模型或结果库。请确认所选文件夹中有 IDF、epJSON 或 EnergyPlus SQL 文件。',true):''}
   ${c.incomplete?notice('还有未扫描的文件。请缩小所选目录，以便核对完整来源。',true):''}
   <div class="xs-columns">
     <label>模型输入<select data-m>${opt('','暂不选模型')}${c.models.map(m=>opt(m.id,inputLabel(m),c.models.length===1)).join('')}</select><small data-m-info></small></label>
   <label>历史结果<select data-d>${opt('','暂不选结果')}${c.histories.map(d=>opt(d.id,resultLabel(d),c.histories.length===1)).join('')}</select><small data-d-info></small></label>
   </div><div class="mx-pick">${thumb(1,true)}<div class="actions"><button data-import class="primary">导入为方案</button><button data-open class="plain">只读打开</button><span class="mini" data-hint></span></div></div>`
  const model=$('[data-m]',dir),data=$('[data-d]',dir),open=$('[data-open]',dir)
  const take=$('[data-import]',dir)
  let last
  function update(){
   const m=c.models.find(m=>m.id===model.value),d=c.histories.find(d=>d.id===data.value)
   $('[data-m-info]',dir).textContent=m?inputLabel(m):''
   $('[data-d-info]',dir).textContent=d?resultLabel(d):''
   open.disabled=!m&&!d
   take.disabled=!m
   if(last!==model.value){
    last=model.value;projectAt(dir,m?{scope:c.id,rev:c.rev,model:m.id}:null,true)
   }
   $('[data-hint]',dir).textContent=m&&d?(d.hint?.model&&d.hint.model!==m.id?'登记信息指向另一份输入，将检查差异。':'核对来源后才能在同一张图上查询。'):m?'只载入所选模型。':d?'只核对所选结果库。':'请选择一份资料。'
  }
  model.onchange=data.onchange=update;update()
  $('[data-refresh]',dir).onclick=()=>read(c.id)
  take.onclick=()=>call.selection({scope:c.id,rev:c.rev,model:model.value,db:''},'import')
  open.onclick=()=>call.selection({scope:c.id,rev:c.rev,model:model.value,db:data.value})
 }
 async function read(scope){
  const ticket=++gen,pick=$('[data-pick]',host)
  status.innerHTML=skeleton(scope?'读取文件清单…':'请在系统窗口选择文件夹…');pick.disabled=true
  try{
   const c=scope?await req('/api/catalog',{scope,refresh:'1'}):await req('/api/pick',{},true)
   if(ticket!==gen)return
   status.innerHTML=''
   if(c.cancelled)status.textContent='已取消选择，原有内容保持不变。'
   else draw(c)
  }catch(e){if(ticket===gen)status.innerHTML=notice(e.message,true)}
  finally{if(ticket===gen)pick.disabled=false}
 }
 $('[data-pick]',host).onclick=()=>read()
 const extra=$('[data-folders]',host)
 async function presets(){
  extra.hidden=true
  try{
   const {folders}=await call.features()
   if(folders.size){
    extra.innerHTML='<span class="mini">已有资料</span>'+[...folders].map(([k,n])=>`<button class="plain" data-catalog="${esc(k)}">${esc(n)}</button>`).join('')
    extra.hidden=false
    $$('[data-catalog]',extra).forEach(b=>b.onclick=()=>read(b.dataset.catalog))
   }
   // Never replace a locally picked folder when this optional lookup finishes late.
   if(defaultScope&&!gen){
    if(folders.has(defaultScope))read(defaultScope)
    else status.innerHTML=notice('当前工作区未提供该目录，请选择本机文件夹。',true)
   }
  }catch{
   extra.hidden=false
   extra.innerHTML='<span class="mini">目录暂时不可用，仍可选择本机文件夹。</span><button class="plain">重试</button>'
   $('button',extra).onclick=presets
  }
 }
 presets()
}
