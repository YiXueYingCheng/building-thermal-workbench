import {$,$$,esc,req,notice,num,skeleton} from './view.js'

function moisture(control){
 const v=control?.humidity
 if(!control||control.mode!=='dual')return '保留原控制日程'
 return typeof v==='number'?'相对湿度上限 '+num(v)+'%':v?.mode==='shr'?'固定显热比 '+num(v.ratio,3):v?.mode==='supply'?'固定送风含湿量 '+num(v.ratio*1000,3)+' g/kg':v?.mode==='inherit'?'沿用原除湿':'不主动控湿'
}
function label(r){
 if(r.control?.mode==='dual')return num(r.control.heating)+'–'+num(r.control.cooling)+' ℃'
 return r.conditioned?'原温控日程':'自然室温'
}
const pad=n=>String(n).padStart(2,'0')
function info(r){
 const fmt=r.period.map(pad), period=fmt[0]+'-'+fmt[1]+' 至 '+fmt[2]+'-'+fmt[3]
 const lines=[
  ['建筑与构造',r.storeys+' 层 · '+r.rooms+' 个热区 · '+num(r.area_m2)+' m²',r.walls+' 面外墙、'+r.roofs+' 面屋面、'+r.openings+' 个门窗洞口。可在方案中分别修改构造和材料。'],
  ['温控与除湿',label(r)+' · '+moisture(r.control),r.conditioned?'原有 '+r.conditioned+' 间空调房。可在「计算安排」改控制方式、温度与除湿策略。':'保留原房间的空调归属。'],
  ['原有作息',r.weekends?.length?'周六、周日分别保留':'沿用文件内日程','人员、照明、设备沿用原件。'+(r.ventilation||r.infiltration?'同时保留 '+r.ventilation+' 项通风、'+r.infiltration+' 项渗透。':'')],
  ['计算与输出',period+' · '+r.step_minutes+' 分钟', (r.year?r.year+' 年日历。':'')+'保留 '+r.outputs+' 项变量请求、'+r.meters+' 项计量表请求。可在工作台加选记录。']
 ]
 return `<div class="im-facts">${lines.map(([title,main,sub],i)=>`<div class="im-fact"><div><span>${esc(title)}</span><b>${esc(main)}</b><p>${esc(sub)}</p></div></div>`).join('')}</div>`
}
export function nativeImport(container,ctx,defaults,hooks){
 const selection=ctx.base.selection, fingerprint=ctx.base.pair.model
 let pending=false,revision=0,weather=null,available=[],preview=null,design='source',saved=null,initial=true,confirmed=false
 const find=s=>$(s,container)
 container.innerHTML=`<section class="im-work">
 <div class="im-intro"><div><h2>把模型加入工作台</h2><p>保存一份建筑原配置，建立可编辑的研究方案。历史结果留在外部研究库，原文件不变。</p></div><span class="im-tag">只准备输入 · 不启动计算</span></div>
 <div class="im-grid"><section class="panel im-input"><div class="im-between"><h3>沿用原模型</h3><small data-im-format></small></div><div data-im-carry>${skeleton('核对原模型设置…')}</div><div data-im-details></div></section>
 <section class="panel im-new">
 <h3>在工作台继续</h3>
 <label>研究方案名称<input data-im-name type="text" maxlength="60" value="${esc(defaults.title.slice(0,60))}"></label>
 <div class="im-between"><label for="native-epw">使用的 EPW 气象</label><button type="button" class="text" data-im-folder>另选文件夹</button></div>
 <select id="native-epw" data-im-weather disabled><option>正在读取…</option></select>
 <div class="im-mini" data-im-place></div>
 <div data-im-design></div>
 <div data-im-open></div>
 <div data-im-alert role="status" aria-live="polite"></div>
 <button class="primary im-action" data-im-action disabled>导入并编辑方案</button>
 <div class="im-mini" data-im-next>下一步可改构造、作息、工况和地点，再核对计算输入与预算。</div>
 </section></div></section>`
 const err=message=>find('[data-im-alert]').innerHTML=message?notice(message,true):''
 const action=find('[data-im-action]'),title=find('[data-im-name]'),chooser=find('[data-im-weather]')
 const values=()=>({selection,model_sha256:fingerprint,weather:weather?.selection||null,design})
 function lock(busy){
   pending=busy
   for(const ctrl of $$('button,select,input',container))ctrl.disabled=busy||confirmed
   if(!busy){
    chooser.disabled=!available.length||confirmed
    action.disabled=!(preview&&weather&&title.value.trim())&&!saved
    if(find('[data-im-use]'))find('[data-im-use]').disabled=!find('[data-im-use]').value
    if(find('[data-im-reload]'))find('[data-im-reload]').disabled=false
   }
 }
 function pick(list){
  const previous=weather
  const key=w=>JSON.stringify(w?.selection)
  for(const w of list)if(!available.some(v=>key(w)===key(v)))available.push(w)
  chooser.innerHTML='<option value="">请选择气象文件</option>'+available.map((v,i)=>`<option value="${i}">${esc(v.name)}</option>`).join('')
  chooser.value=previous?String(available.findIndex(a=>key(a)===key(previous))):''
 }
 function trace(r){
   const targets=r.alternatives||[],types=r.dependencies||[]
   const schedules=types.find(x=>x.type.toLowerCase()==='schedule:file')?.count
   const dynamic=types.some(x=>/^(energymanagementsystem|pythonplugin|externalinterface):/i.test(x.type))
   const brief=[schedules?schedules+' 项外部作息引用':'',dynamic?'控制程序或插件':''].filter(Boolean).join('、')
   const choices=targets.map((v,i)=>{
    const date=v.period.map(pad)
    return `<section class="im-choice"><h3>${esc(v.name)} · v${v.version}</h3>
     <p>${esc(v.sites.join('、'))} · ${date[0]}-${date[1]} 至 ${date[2]}-${date[3]} · ${v.step} 分钟</p>
     <p class="im-mini">${v.zones} 个热区、各表面和开口的几何一致。${v.construction_matches?'原建筑构造也一致，温控、作息和输出以这个方案为准。':'构造或材料有差异，不能作为这份结果的原配置。'}</p>
     <button class="primary" data-im-path="${i}">打开这份 DeST 方案</button></section>`
   }).join('')
   container.innerHTML=`<section class="im-work">
     <div class="im-intro"><div><h2>${targets.length?'继续研究这栋建筑':'先核对模型依赖'}</h2><p>${targets.length?'可以查看原来的研究，也可以打开几何相同的工作台方案。':'模型与已有结果保留在外部研究库。'}</p></div></div>
     <div class="im-grid im-related"><section class="panel"><h3>已选的模型文件</h3>
     <p>${brief?'这份文件含 '+esc(brief)+'。':'这份文件还有需要核实的对象。'}只复制模型可能改变运行条件。本次未导入，也没有运行外部程序。</p>
     <details class="im-details"><summary>查看依赖和具体原因</summary><p>${esc(r.warning)}</p></details>
     <div class="actions"><button class="plain" data-im-review>看建筑与构造</button>${hooks.history?'<button class="plain" data-im-history>看原结果</button>':''}</div>
     </section><section class="panel im-new"><h3>${targets.length?'工作台中的独立方案':'如何继续'}</h3>
     ${choices||'<p>请从原项目取得模型使用的配套资料，或选择一份已把作息和控制写在模型里的文件。</p><button class="plain" data-im-retry>重新核对</button>'}
     <div role="status" data-im-alert></div></section></div></section>`
   find('[data-im-review]').onclick=hooks.back
   if(find('[data-im-history]'))find('[data-im-history]').onclick=hooks.history
   if(find('[data-im-retry]'))find('[data-im-retry]').onclick=hooks.fresh
   for(const btn of $$('[data-im-path]',container))btn.onclick=async()=>{
    try{btn.disabled=true;await hooks.open(targets[Number(btn.dataset.imPath)].id,hooks.current)}
    catch(e){err(e.message)}finally{btn.disabled=false}
   }
 }
 function paint(r){
  find('[data-im-format]').textContent=r.format+' '+r.version+(r.version===r.target_version?'':' → '+r.target_version)
  find('[data-im-carry]').innerHTML=info(r)
  find('[data-im-details]').innerHTML=`<details class="im-details"><summary>查看转换与保留明细</summary><ul>${(r.notes||[]).map(t=>`<li>${esc(t)}</li>`).join('')}</ul><p>模型标识 ${esc(fingerprint.slice(0,12))} · 仅核对输入，跨版本数值待实算验证。</p></details>`
  find('[data-im-place]').textContent=r.weather?(r.location_matches?'地点与原模型一致':'请核对气象站与原地点')+' · '+r.weather.city+' '+r.weather.station:'可选择同目录 EPW，或使用已登记地点。'
  const show=!!r.design_days&&r.design_active
  find('[data-im-design]').innerHTML=show?`<label>设计日处理<select data-im-sizing><option value="source">沿用原件 · 含 ${r.design_days} 个设计日</option><option value="weather">只算气象时段</option></select></label><p class="im-mini">${design==='source'?'设计日与气象期单独计算，增加计算量，设计日不计入全年结果。':'保留设计日定义，本次关闭设计日求解。'}</p>`:''
  if(show){
   const s=find('[data-im-sizing]');s.value=design;s.onchange=()=>{hooks.touched?.(true);design=s.value;check()}
  }
  const warnings=(r.warnings||[]).filter(t=>!show||!t.includes('设计日'))
  const v=r.drafts||[]
  find('[data-im-open]').innerHTML=warnings.map(t=>notice(t,true)).join('')+(r.existing?
   `<div class="im-existing"><b>已入库 · ${esc(r.existing.name)}</b><p>可继续已有方案，或从原配置另建一份。</p>${v.length?`<label>已有方案<select data-im-use>${v.map(i=>`<option value="${esc(i.id)}">${esc(i.name)} · v${i.revision}</option>`).join('')}</select></label>`:''}<button type="button" class="plain" data-im-continue>${v.length?'继续编辑已有方案':'查看已导入的原配置'}</button></div>`:'')
  const resume=find('[data-im-continue]')
  if(resume)resume.onclick=async()=>{
   lock(true);err('')
   try{await hooks.open(find('[data-im-use]')?.value||r.existing.id,hooks.current)}
   catch(e){err(e.message)}finally{lock(false)}
  }
  action.textContent=r.existing?'从原配置另建方案':'导入并编辑方案'
 }
 async function check(){
   const stamp=++revision
   preview=null;err('');lock(true)
   action.textContent='正在核对模型与气象…'
   try{
    const r=await req('/api/import-preview',values(),true)
    if(stamp!==revision)return
    if(r.archive_only){trace(r);return}
    pick([...(r.local_weather||[]),...(r.registered_weather||[]).map(w=>({name:'已登记 · '+w.name,selection:{site:w.id}}))])
    if(initial){
     initial=false
     if(r.local_weather?.length===1){
      weather=r.local_weather[0]
      chooser.value=String(available.findIndex(a=>a.key===weather.key))
      return check()
     }
    }
    paint(r);preview=r
   }catch(e){
    if(stamp!==revision)return
    action.textContent='待核对'
    if(!find('.im-fact')){
      find('[data-im-carry]').innerHTML=notice(e.message,true)+`<p>仍可查看原模型与历史结果。工作台没有忽略依赖或替换配置。</p><button class="plain" data-im-review>回到建筑与构造</button>`
      find('[data-im-review]').onclick=hooks.back
    }else err(e.message)
    find('[data-im-details]').innerHTML='<button class="text" data-im-retry>重新核对</button>'
    find('[data-im-retry]').onclick=check
   }finally{if(stamp===revision)lock(false)}
 }
 chooser.onchange=()=>{hooks.touched?.(true);weather=chooser.value===''?null:available[Number(chooser.value)];check()}
 title.oninput=()=>{hooks.touched?.(true);if(!pending)lock(false)}
 find('[data-im-folder]').onclick=async()=>{
  err('');lock(true)
  try{
   const c=await req('/api/weather-pick',{},true)
   if(!c.cancelled){pick(c.weather||[]);if(!c.weather?.length)err('这个目录中没有识别到 EPW。');else chooser.focus()}
  }catch(e){err(e.message)}finally{lock(false)}
 }
 action.onclick=async()=>{
  if(pending)return
  err('');lock(true)
  try{
   if(!saved){
    if(!weather||!preview)throw new Error('请先选择气象文件。')
    hooks.check()
    action.textContent='正在核对输入与原始配置…'
    const name=title.value.trim()
    const r=await req('/api/import-stage',{...values(),title:name,claim:preview.claim},true)
    saved=await hooks.create(r,name)
   }
   confirmed=true;hooks.touched?.(false);action.textContent='打开已建方案'
   find('[data-im-open]').innerHTML=`<div class="im-existing"><b>已加入工作台</b><p>原配置保留在方案库中。可继续编辑，或重新核对模型再建一份。</p><button type="button" class="text" data-im-reload>重新核对并另建方案</button></div>`
   find('[data-im-reload]').onclick=hooks.fresh
   await hooks.open(saved,hooks.current)
  }catch(e){
   err(e.message)
   action.textContent=saved?'重新打开已建方案':'重试导入'
  }finally{lock(false)}
 }
 check()
}

