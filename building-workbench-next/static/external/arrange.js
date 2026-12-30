import {$,$$,req,esc,bytes,num,opt,notice,skeleton,cmp,saveBlob,stop} from './view.js'
const freq={Timestep:'逐步',Hourly:'逐时',Daily:'逐日',Monthly:'逐月',RunPeriod:'整个时段'}
const field=(name,v)=>`<div class="ar-info"><span>${esc(name)}</span><strong>${esc(v)}</strong></div>`
const metric=(label,v)=>`<div><span>${esc(label)}</span><strong>${esc(v)}</strong></div>`
const pc=v=>v==null?'未识别':num((1-v)*100,7)+'%'
const rgb=v=>Math.round((1-v)*1e10)/1e8
const noon=v=>v==null?'随原模型':num(v,5)+' ℃'
const match=(a,b)=>a&&b&&a.scope===b.scope&&a.id===b.id&&a.rev===b.rev
const vlabel=(d,v)=>d.variables.find(x=>cmp(x.variable,v))?.label||v
const assign=(host,key,val)=>{const a=$(key,host);if(a)a.textContent=val}
function lines(list,d){
 if(!list.length)return '<p class="mini">没有此类输出请求。</p>'
 return `<div class="ar-scroll"><table class="ar-table"><thead><tr><th>对象</th><th>指标</th><th>频率</th><th>说明</th></tr></thead><tbody>
 ${list.map(x=>`<tr><td>${esc((x.key||x.object)==='*'?'全部适用对象':x.key||x.object)}</td>
 <td>${esc(vlabel(d,x.variable))}${vlabel(d,x.variable)!==x.variable?`<small>${esc(x.variable)}</small>`:''}</td>
 <td>${esc(freq[x.frequency]||x.frequency)}</td><td>${esc(x.reason||x.schedule&&'随日程 '+x.schedule||'保留原请求')}</td></tr>`).join('')}
 </tbody></table></div>`
}
function showReview(host,state,d,ctx,ctrl){
 const {summary:s,conditions:c,scope:f,budget:b,study:a,claim}=state.review
 const roof=s.roof,heat=s.thermostat,step=s.step,v=ctx.saved
 const name=v?.title||ctrl.title,valid=!c.blockers.length
 const diff=[]
 if(roof?.changed)diff.push([roof.name+' · 太阳反射率',pc(roof.old_solar),pc(roof.solar)])
 if(heat?.changed)diff.push(['供暖 / 制冷设定',noon(heat.old_heat)+' / '+noon(heat.old_cool),noon(heat.heat)+' / '+noon(heat.cool)])
 if(step?.changed)diff.push(['求解步长',step.old_minutes+' 分钟',step.minutes+' 分钟'])
 if(s.added.length)diff.push(['变量输出请求',d.existing.length+' 项',d.existing.length+s.added.length+' 项'])
 const energy=!!(ctrl.openStudy&&a?.match&&a.exact&&a.weather_match)
 let history=state.review.original_history?'输入与原模型一致，可查看原库。请到「复用结果」核对气象、运行记录和所需指标。':
  s.changed?'本次输入已有改动。要确认哪些数据还能用，请到「复用结果」核对。':'这里只核对了模型输入。请到「复用结果」核对已有数据。'
 if(energy)history='模型输入和气象与研究档案中的 '+a.match+' 组相同，可查看历史对照。要沿用数据，请到「复用结果」核对本次条件和指标。'
 else if(ctrl.openStudy&&a?.exact&&a.match)history='输入文件与研究档案中的 '+a.match+' 组一致。所选气象尚未匹配，不能认作同一计算条件。'
 else if(ctrl.openStudy&&a?.condition_matches?.length)history+=' 温控和屋面条件接近 '+a.condition_matches.join('、')+' 组，输入文件存在差异。'
 const w=c.weather
 host.innerHTML=`<div class="ar-result">
   <div class="ar-title"><div><div class="ar-eyebrow">输入已生成 · 未启动模拟</div><h2>${valid?'计算条件已核对':'还有 '+c.blockers.length+' 项待核对'}</h2></div>
    <span class="ar-chip">${esc(s.format)} · ${esc(s.version)} · ${bytes(s.size_bytes)}</span></div>
   ${c.blockers.length?`<div class="ar-warn"><b>可保存输入，以下条件会影响正式计算</b><ul>${c.blockers.map(i=>`<li>${esc(i)}</li>`).join('')}</ul></div>`:''}
   <div class="ar-metrics">${metric('运行期',f.days?f.days+' 天':'见输入')+metric('求解步数',f.steps?num(f.steps):'未核实')+metric('预计新增序列',f.extra_series==null?'待核实':num(f.extra_series)+' 条')+metric('预计新增读数',f.extra_readings==null?'待核实':num(f.extra_readings)+' 个')}</div>
   <h3>与最初输入相比</h3>
   ${diff.length?`<table class="ar-table"><thead><tr><th>项目</th><th>最初</th><th>本次</th></tr></thead><tbody>${diff.map(([k,o,n])=>`<tr><td>${esc(k)}</td><td>${esc(o)}</td><td><strong>${esc(n)}</strong></td></tr>`).join('')}</tbody></table>`:`<p>${s.changed?'输入内容已变。请核对下方文件摘要。':'模型文件与最初输入逐字节一致。'}</p>`}
   ${roof?.changed?`<p class="mini">另建该屋面的构造和外层材料，${num(roof.changed_surfaces.length)} 面受影响。${roof.inside_solar==null?'':'背面太阳吸收率保留为 '+num(roof.inside_solar,7)+'。'}原材料的其余使用位置保持原样。</p>`:''}
   <h3>输出清单</h3>
   <p>原有 ${num(d.existing.length)} 项变量请求保留，新增 ${num(s.added.length)} 项，重合 ${num(s.skipped.length)} 项。</p>
   <p class="mini">按实际输出请求计数。通配请求可对应多条曲线，预估读数只含本次新增项。计量表、汇总表等原设置仍保留。</p>
   <details><summary>原有 · ${d.existing.length} 项</summary>${lines(d.existing,d)}</details>
   ${s.added.length?`<details ${s.added.length<=3?'open':''}><summary>新增 · ${s.added.length} 项</summary>${lines(s.added,d)}</details>`:''}
   ${s.skipped.length?`<details open><summary>共用或已覆盖 · ${s.skipped.length} 项</summary>${lines(s.skipped,d)}</details>`:''}
   <h3>已有结果能否使用？</h3><p>${esc(history)}</p>
   ${energy?'<button class="text" data-research>查看历史对照 →</button>':''}
   <h3>运行依据与空间</h3>
   <div class="ar-pairs">${field('本机引擎',c.engine.status)+field('气象覆盖',w?.coverage||'未核实')+field('当前工作盘可用',num(b.free_bytes/1073741824,2)+' GiB')+field('本次复制结果库','0 B')}</div>
   ${b.sample?`<p>${esc(b.sample.name)}的历史样本约 ${num(b.sample.elapsed,3)} 秒，${b.sample.kind==='output'?'输出文件':'运行目录'} ${bytes(b.sample.bytes)}${b.sample.peak_gib!=null?'，峰值内存约 '+num(b.sample.peak_gib,3)+' GiB':''}。${b.sample.same_input?'输入与气象相符。':'仅作参考，尚未确认与本次设置完全一致。'}</p>
   ${b.sample.notes?.length?`<div class="callout"><b>原计算使用了哪些文件？</b>${b.sample.notes.map(line=>`<p>${esc(line)}</p>`).join('')}<small>已核过归档中的内容，尚未把这些文件接入本次输入。</small></div>`:''}`:'<p>尚未找到同一来源的资源样本。</p>'}
   ${b.observed?`<div class="ar-sample">
    <h3>${b.observed.size_matches?'同规模历史实测':'历史记录 · 本次输出规模已变'}</h3>
    <div class="ar-pairs">${field('引擎耗时',b.observed.engine_s.map(v=>num(v,2)).join('–')+' 秒')+field('运行目录',b.observed.run_bytes.map(v=>num(v/1048576,1)).join('–')+' MiB')}</div>
    <p class="mini">${esc(b.observed.ground)}${b.observed.size_matches?'这组数据可供规划本次用时和空间。':'本次改了步长或加了输出，需另估空间。'}</p></div>`:''}
   <p class="mini">历史耗时不含排队，目录大小不代表磁盘峰值。未核定本次峰值内存和正式预算。</p>
   <details><summary>气象、运行文件与适用范围</summary>
    ${w?`<p>${esc([w.city,w.country,w.station,w.source].filter(Boolean).join(' · '))} · ${num(w.rows)} 条</p>`:''}
    <ul>${[...(c.engine.evidence||[]),...c.notes,...s.warnings].map(t=>`<li>${esc(t)}</li>`).join('')}</ul></details>
   <details><summary>文件摘要与导出</summary><p>原始模型</p><code>${esc(s.source_sha256)}</code><p>本次模型</p><code>${esc(s.sha256)}</code>
    ${w?.sha256?`<p>气象</p><code>${esc(w.sha256)}</code>`:''}
    <button class="plain" data-manifest>导出核对清单 JSON</button></details>
   <div class="ar-commit">
    ${v?`<p><b>${esc(v.title)}</b> · 以 v${v.version} 为起点，保存时保留旧版本。</p>`:`<label>方案名称<input type="text" data-name maxlength="100" value="${esc(state.name??name)}"></label>`}
    <div class="actions"><button class="primary" data-save>${v?'另存新版本':'保存试改文件 v1'}</button><button class="plain" data-download>导出 ${esc(s.format)} 输入</button></div>
    <p class="mini">只保存模型和本次选择，原始结果不随新版本复制。下载的输入不含外部文件与气象。</p>
    <div aria-live="polite" data-feedback></div>
   </div></div>`
 const feedback=$('[data-feedback]',host),nameField=$('[data-name]',host)
 if(nameField)nameField.oninput=()=>state.name=nameField.value
 if(energy)$('[data-research]',host).onclick=()=>ctrl.openStudy(a.match)
 const job={...state.request,claim}
 async function perform(kind){
  if(state.busy)return
  const seq=state.seq
  state.busy=true;ctrl.lock(true)
  feedback.innerHTML=skeleton(kind==='save'?'重新核对来源并保存版本…':'核对要导出的资料…')
  try{
   if(kind==='save'){
    const result=await req('/api/save',{...job,title:v?v.title:nameField.value.trim(),
     parent:v?{project:v.project,version:v.version,claim_id:v.claim_id}:{}},true)
    if(seq!==state.seq)return
    ctrl.dirty(false)
    if(v&&result.version===v.version){feedback.innerHTML=notice('本次选择与已保存版本相同，没有重复保存。');return}
    feedback.innerHTML=notice('已保存 v'+result.version+'。')
    ctrl.afterSave(result)
   }else{
    const binary=kind==='download'
    const payload=await req(binary?'/api/download-input':'/api/review-copy',job,true,binary)
    if(seq!==state.seq)return
    saveBlob(binary?payload:new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}),binary?s.filename:'输入核对-'+s.sha256.slice(0,12)+'.json')
    feedback.innerHTML=notice('已核对并交给浏览器下载。')
   }
  }catch(e){feedback.innerHTML=notice(e.message,true)}
  finally{state.busy=false;ctrl.lock(false)}
 }
 for(const k of ['download','manifest','save'])$('[data-'+k+']',host).onclick=()=>perform(k)
}

export function arrange(host,ctx,actions){
 const base=ctx.base,orig=ctx.rev?.options||{},s=base.selection
 let pendingRoof,pendingPoint,ready=false,d,period,choices=[],el,reviewPane,out,step,report,stale
 const state={seq:0,busy:false,queued:false,review:null,request:null,
    extra:(orig.extra||[]).map(v=>({...v})),name:actions.title}
 const q=selector=>$(selector,host)
 const ctrl={...actions,lock(on){
   if(!el)return
   el.inert=on
   if(reviewPane)reviewPane.inert=on
 }}
 async function init(){
  host.innerHTML=skeleton('识别原模型、温控和输出请求…')
  try{
   const desc=await req('/api/describe',s)
   d=desc.input;period=desc.period;choices=desc.weather.slice()
   if(ctx.rev?.weather&&!choices.some(x=>match(x.selection,ctx.rev.weather))){
    choices.push({selection:ctx.rev.weather,name:ctx.saved.weather_name,source:'上次已选'})
   }
   draw();ready=true
   if(pendingRoof)selectRoof(pendingRoof)
   if(pendingPoint)measure(...pendingPoint)
  }catch(e){
   ready=false
   host.innerHTML=notice(e.message,true)+'<button class="plain" data-retry>重新读取条件</button>'
   q('[data-retry]').onclick=init
  }
 }
 function draw(){
  const t=d.thermostat,st=d.step,defaults=orig.step_minutes??st.minutes,roofs=d.roofs||[]
  const enabled=d.supported
  host.innerHTML=`<div class="ar-layout"><div class="ar-form">
   <section class="panel ar-part"><div class="ar-title"><h2>气象与求解</h2><span>${esc(d.format)} · ${esc(d.version)}</span></div>
    <div class="ar-pairs">
    ${field('原模型时段',period.days?period.start+' 至 '+period.end+' · '+period.days+' 天':'请核对模型中的运行期')}
    <label>求解步长<select data-step ${enabled&&st.supported?'':'disabled'}>${st.choices?.length?st.choices.map(i=>opt(i,i+' 分钟'+(i===st.minutes?' · 原设定':''),i===defaults)).join(''):opt('',st.minutes?st.minutes+' 分钟':'沿用原模型')}</select></label>
    </div>
    ${!st.supported&&st.reason?notice(st.reason):''}
    <div class="ar-weather"><label>本次使用的 EPW 气象文件<select data-weather></select></label><button class="plain" data-pick-weather>选择文件夹</button></div>
    <div data-weather-note class="mini"></div><div data-picker-msg role="status"></div>
   </section>
   <section class="panel ar-part"><div class="ar-title"><h2>屋面与温控</h2><button class="text" data-locate>从图上选屋面</button></div>
    ${!enabled&&d.reason?notice(d.reason,true):''}
    <label>要修改的屋面<select data-roof ${!enabled||!roofs.length?'disabled':''}>${opt('',roofs.length?'全部沿用原模型':'未识别可选屋面',!orig.roof)}
      ${roofs.map(r=>opt(r.name,[r.name,r.zone,r.area_m2!=null?num(r.area_m2)+' m²':'',pc(r.solar)].filter(Boolean).join(' · '),r.name===orig.roof)).join('')}</select></label>
    ${roofs.length>1?'<p class="mini">一次只改一面。改选其他屋面后，上一面会沿用最初输入。</p>':''}
    <div data-roof-edit></div>
    <div class="ar-divider"><div class="between"><h3>温控设定</h3>${t.supported?`<span class="mini">${t.zones.length} 个热区</span>`:''}</div>
     ${enabled&&t.supported?`<div class="ar-pairs">
       <label>供暖下限 / ℃<input type="number" step="any" data-heat value="${esc(orig.heat??t.heat)}"></label>
       <label>制冷上限 / ℃<input type="number" step="any" data-cool value="${esc(orig.cool??t.cool)}"></label></div>
       <div class="ar-quick"><span class="mini">原设定 ${num(t.heat)}–${num(t.cool)} ℃</span><button class="plain" data-range>设为 16–26 ℃</button><button class="text" data-original-range>恢复原设定</button></div>
       <p class="mini">只调整已识别的双设定点。设备可用时间、人员日程和原有控湿设置保持不变。</p>`:notice(t.reason||'沿用原温控。请在建筑与构造中查看原始条件。')}
    </div>
   </section>
   <section class="panel ar-part"><div class="ar-title"><h2>这次要多存什么？</h2><button class="text" data-map>从图上选测点</button></div>
    <p class="mini">沿用模型中原有的 ${num(d.existing.length)} 项变量输出请求，按需加选指标。保存频率与求解步长分开。</p>
    <details><summary>查看原有请求</summary>${lines(d.existing,d)}</details>
    <div data-addfields ${!enabled||!d.variables.length?'hidden':''}>
     <label>指标<select data-variable>${d.variables.map((v,i)=>opt(i,v.label+(v.unit?' · '+v.unit:''),i===1)).join('')}</select></label>
     <div class="ar-pairs ar-more"><label>记录对象<select data-object></select></label><label>保存频率<select data-rate></select></label></div>
     <div class="ar-quick"><button class="plain" data-add>＋ 加入清单</button><span class="mini" data-rate-note></span></div>
     <div data-map-note aria-live="polite"></div>
     <div data-extra></div>
    </div>
    ${enabled&&d.variables.length?'':notice('现有输出请求保留，本模型没有可直接追加的指标。')}
   </section>
   <div class="ar-bar"><button class="primary" data-check>生成输入并核对</button><span>不启动计算</span></div></div>
   <aside class="ar-aside"><section class="panel ar-part ar-focus"><div class="ar-title"><h2>本次安排</h2><span class="ar-chip">${ctx.saved?'基于 v'+ctx.saved.version:'基于原件'}</span></div>
     <div data-preview></div>
     <div data-stale class="mini" role="status">修改设置时只更新此处。选好后点击「生成输入并核对」。</div>
     <button class="primary" data-runcheck>生成输入并核对</button>
    </section><div data-report aria-live="polite"></div></aside></div>`
  el=q('.ar-form');step=q('[data-step]');out=q('[data-preview]');report=q('[data-report]');stale=q('[data-stale]')
  weather(ctx.rev?.weather)
  paintRoof(orig.solar)
  function onChange(){
   state.seq++
   state.review=null;state.request=null
   report.replaceChildren();reviewPane=null
   state.queued=false
   q('[data-runcheck]').disabled=false;q('[data-check]').disabled=false
   actions.dirty(true)
   stale.textContent='当前选择尚未核对。可继续修改，选好后再核对一次。'
   preview()
  }
  state.edit=onChange
  q('[data-variable]').onchange=()=>{fields();clearHint()}
  step.onchange=()=>{fields(true);onChange()}
  q('[data-roof]').onchange=()=>{paintRoof();onChange()}
  q('[data-weather]').onchange=()=>{weatherNote();onChange()}
  q('[data-pick-weather]').onclick=pickWeather
  q('[data-map]').onclick=()=>actions.locate(q('[data-object]')?.value||'')
  q('[data-locate]').onclick=()=>actions.locate(q('[data-roof]').value||roofs[0]?.name)
  if(q('[data-range]')){
   for(const which of ['heat','cool'])q('[data-'+which+']').oninput=onChange
   q('[data-range]').onclick=()=>{q('[data-heat]').value='16';q('[data-cool]').value='26';onChange()}
   q('[data-original-range]').onclick=()=>{q('[data-heat]').value=t.heat;q('[data-cool]').value=t.cool;onChange()}
  }
  q('[data-rate]').onchange=updateCount
  q('[data-object]').onchange=()=>{clearHint();updateCount()}
  q('[data-add]').onclick=add
  q('[data-runcheck]').onclick=q('[data-check]').onclick=check
  fields();showExtra();preview()
 }
 function clearHint(){q('[data-map-note]').innerHTML=''}
 function selectedWeather(){
  const val=q('[data-weather]').value
  return val===''?null:choices[Number(val)]?.selection??null
 }
 function weather(prev){
  q('[data-weather]').innerHTML=opt('',choices.length?'暂不选择 · 仅准备输入':'未选气象 · 可另选文件夹')+choices.map((w,i)=>opt(i,(w.city?w.city+' · ':'')+w.name,match(w.selection,prev))).join('')
  weatherNote()
 }
 function weatherNote(){
  const cur=choices.find(i=>match(i.selection,selectedWeather()))
  q('[data-weather-note]').textContent=cur?cur.source+'。生成输入时核对时段覆盖。':choices.length?'已找到 '+choices.length+' 份气象文件，请确认本次要用哪一份。':'没有随输入找到 EPW，仍可生成并保存模型。'
 }
 async function pickWeather(){
  const button=q('[data-pick-weather]'),msg=q('[data-picker-msg]')
  button.disabled=true;msg.innerHTML=skeleton('请在系统窗口选择气象文件夹…')
  try{
   const c=await req('/api/weather-pick',{},true)
   msg.innerHTML='';if(c.cancelled)return
   const keep=selectedWeather()
   for(const item of c.weather)if(!choices.some(i=>match(i.selection,item.selection)))choices.push(item)
   weather(keep)
   msg.innerHTML=notice(c.weather.length?'已找到 '+c.weather.length+' 份气象文件，请在上方选择。':'这个目录里没有可识别的 EPW。',!c.weather.length)
  }catch(e){msg.innerHTML=notice(e.message,true)}
  finally{button.disabled=false}
 }
 function currentRoof(){return d.roofs.find(r=>r.name===q('[data-roof]').value)}
 function paintRoof(solar=null){
  const r=currentRoof(),slot=q('[data-roof-edit]')
  if(!r){slot.innerHTML='';return}
  if(!r.supported||r.solar==null||!d.supported){slot.innerHTML=notice(r.reason||'该屋面暂时只能保留原构造。',true);return}
  slot.innerHTML=`<div class="ar-optics">
   <div class="ar-pairs"><label>太阳反射率 / %<input data-reflect type="number" min="0" max="100" step="any" value="${rgb(solar??r.solar)}"></label>
    <div class="ar-info"><span>对应太阳吸收率</span><strong data-solar></strong></div></div>
   <div class="ar-quick"><button class="plain" data-pct="65">65%</button><button class="plain" data-pct="80">80%</button>
    <button class="text" data-pct="${rgb(r.solar)}">恢复原值 ${pc(r.solar)}</button></div>
   <p class="mini">只改所选面的外侧太阳吸收率。热阻、长波发射率和其他屋面不变。</p></div>`
  const input=q('[data-reflect]')
  function label(){assign(slot,'[data-solar]',input.value&&input.checkValidity()?num(alpha(),9):'请填 0–100')}
  input.oninput=()=>{label();state.edit()}
  $$('[data-pct]',slot).forEach(b=>b.onclick=()=>{input.value=b.dataset.pct;input.oninput()})
  label()
 }
 function alpha(){return +(1-Number(q('[data-reflect]').value)/100).toFixed(10)}
 function selectRoof(name){
  if(!ready){pendingRoof=name;return}
  if(!d.roofs.some(r=>r.name===name))return
  const rl=q('[data-roof]')
  if(rl.value!==name){rl.value=name;paintRoof();state.edit()}
  requestAnimationFrame(()=>{if(host.isConnected){rl.scrollIntoView({block:'center'});q('[data-reflect]')?.select()}})
 }


 function variable(){return d.variables[Number(q('[data-variable]').value)]}
 function fields(preserve=false){
  const v=variable()
  if(!v)return
  const list=q('[data-object]'),rate=q('[data-rate]')
  const chosen=list.value,previous=rate.value
  const objects=v.objects
  list.innerHTML=(v.wildcard?opt('*','全部适用对象 · '+objects.length):'')+objects.map(k=>opt(k,k,cmp(k,chosen))).join('')
  rate.innerHTML=v.frequencies.map(f=>opt(f,f==='Timestep'?'每 '+(step.value||d.step_minutes)+' 分钟':freq[f],f===(previous||'Timestep'))).join('')
  if(!preserve&&!chosen&&v.wildcard)list.value='*'
  q('[data-add]').disabled=!list.value||!rate.value
  updateCount()
 }
 function updateCount(){
  const f=q('[data-rate]').value
  const n=period.days,r={Timestep:Math.round(n*1440/(Number(step.value)||d.step_minutes)),Hourly:n*24,Daily:n,Monthly:period.months,RunPeriod:1}[f]
  const v=variable()
  if(!v)return
  q('[data-rate-note]').textContent=(n&&r?'每条预计 '+num(r)+' 个读数':'按运行时段保存')+' · 重合项会合并'
 }
 function measure(name,kind){
  if(!ready){pendingPoint=[name,kind];return}
  const ok=v=>v&&v.objects.some(o=>cmp(o,name))&&(kind==='zone'?v.scope!=='surface':v.scope==='surface')
  const idx=ok(variable())?d.variables.indexOf(variable()):d.variables.findIndex(ok)
  if(idx===-1||!d.supported){
   stale.textContent='该对象没有对应的可选指标，请保留原有请求或另选对象。'
   stale.scrollIntoView({block:'center'})
   return
  }
  q('[data-variable]').value=String(idx);fields()
  q('[data-object]').value=variable().objects.find(o=>cmp(o,name))
  q('[data-map-note]').innerHTML=notice('已定位 '+name+'。确认指标和频率后，点「加入清单」。')
  updateCount()
  requestAnimationFrame(()=>{if(host.isConnected){q('[data-variable]').scrollIntoView({block:'center'});q('[data-variable]').focus({preventScroll:true})}})
 }
 function add(){
  const v=variable(),o=q('[data-object]').value,f=q('[data-rate]').value
  if(!o||!f||!v)return
  if(state.extra.some(i=>i.variable===v.variable&&cmp(i.object,o)&&i.frequency===f)){
   q('[data-map-note]').innerHTML=notice('这项已在本次清单里，保留一份。');return
  }
  state.extra.push({variable:v.variable,object:o,frequency:f})
  clearHint();showExtra();state.edit()
 }
 function showExtra(){
  const slot=q('[data-extra]')
  slot.innerHTML=state.extra.map((v,i)=>`<div class="ar-extra"><div><strong>${esc(vlabel(d,v.variable))}</strong>
    <p class="mini">${esc(v.object==='*'?'全部适用对象':v.object)} · ${esc(freq[v.frequency])}</p></div>
    <button class="text" data-remove="${i}">移除</button></div>`).join('')
  $$('[data-remove]',slot).forEach(b=>b.onclick=()=>{state.extra.splice(Number(b.dataset.remove),1);clearHint();showExtra();state.edit()})
 }
 function preview(){
  const r=currentRoof(),o=q('[data-reflect]'),t=q('[data-heat]'),u=q('[data-cool]')
  const msg=r&&o&&o.value!==''&&o.checkValidity()?r.name+' · '+num(o.value,7)+'%':o?'待核对':'沿用原屋面'
  out.innerHTML=`<div class="ar-rows">${[
    ['气象',choices.find(a=>match(a.selection,selectedWeather()))?.city|| (selectedWeather()?'已选择':'尚未选择')],
    ['反射率',msg],['温控',t?t.value+'–'+u.value+' ℃':'沿用原控制'],['步长',step.value?step.value+' 分钟':'沿用原步长'],['加选指标',state.extra.length+' 项']
   ].map(([k,v])=>`<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join('')}</div>`
 }
 function inputs(){
  const options={},r=currentRoof(),pct=q('[data-reflect]'),t=q('[data-heat]'),u=q('[data-cool]')
  if(pct){
   if(pct.value===''||!pct.checkValidity())throw Error('太阳反射率请填入 0 到 100 之间的数值。')
   if(Number(pct.value)!==rgb(r.solar)){options.roof=r.name;options.solar=alpha()}
  }
  if(t){
   if(t.value===''||u.value===''||!t.checkValidity()||!u.checkValidity()||Number(t.value)>=Number(u.value))throw Error('请填写有效的温控范围，供暖下限应低于制冷上限。')
   if(+t.value!==d.thermostat.heat||+u.value!==d.thermostat.cool){options.heat=+t.value;options.cool=+u.value}
  }
  if(!step.disabled&&step.value&&+step.value!==d.step.minutes)options.step_minutes=+step.value
  if(state.extra.length)options.extra=state.extra.slice()
  return {selection:s,options,weather:selectedWeather()}
 }
 async function check(){
  if(state.queued||state.busy)return
  const seq=++state.seq
  state.queued=true;report.innerHTML=skeleton('正在生成独立输入，核对文件和资料覆盖…')
  stale.textContent='核对中，可继续修改。旧范围的结果不会覆盖新选择。'
  q('[data-check]').disabled=true;q('[data-runcheck]').disabled=true
  try{
   const data=inputs(),result=await req('/api/review',data,true)
   if(seq!==state.seq)return
   state.request=data;state.review=result
   stale.textContent='本次选择已核对。保存或导出时会再核对来源。'
   showReview(report,state,d,ctx,ctrl)
   reviewPane=report.firstElementChild
  }catch(e){
   if(seq!==state.seq)return
   stale.textContent='输入未核对完成。'
   report.innerHTML=notice(e.message,true)+'<button class="plain" data-retry>重试</button>'
   q('[data-retry]').onclick=check
  }finally{
   if(seq===state.seq){
    state.queued=false;q('[data-runcheck]').disabled=false;q('[data-check]').disabled=false
    if(host.isConnected&&!host.hidden)report.scrollIntoView({block:'start'})
   }
  }
 }
 init()
 return {selectRoof,measure}
}
