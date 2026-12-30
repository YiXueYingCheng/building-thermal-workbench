import {$,$$,esc,req,num,notice,skeleton,copy,url,saveBlob,csvCell} from './view.js'

const words={timestep:'逐步',detailed:'系统小步',hourly:'逐时',daily:'逐日',monthly:'逐月',runperiod:'整期'}
const showFreq=i=>words[i.frequency.toLowerCase()]||i.frequency
const target=i=>i.meter?'整栋计量表':i.object==='*'?'全部适用对象':i.object
const states={listed:'已登记',unlisted:'未保存',not_applicable:'不适用',verify:'待核对'}
const state=i=>Object.hasOwn(states,i.status)?i.status:'verify'
const tip=i=>{
 if(state(i)==='listed')return num(i.ids.length)+' 个字典项'
 if(i.reason)return i.reason
 if(state(i)==='not_applicable')return i.meter&&i.variable.toLowerCase()==='naturalgas:facility'?'模型没有用气设备，引擎未生成天然气表。':'此项不适用于该模型。'
 return state(i)==='unlisted'?'原库没有按此频率保存该项。':'需进一步核对原输入和原库。'
}
export function requestStock(host,ctx,localName,open){
 const dictionary=new Map(ctx.history.series.map(s=>[s.dictionary_id,s]))
 host.innerHTML=`<details class="xs-stock panel"><summary>核对输入要求和原库登记</summary><div data-checks></div></details>`
 const details=$('details',host),slot=$('[data-checks]',host)
 let loading=false,ok=false
 details.ontoggle=()=>{if(details.open)run()}
 async function run(){
  if(loading||ok)return
  loading=true
  slot.innerHTML=skeleton('核对对象、变量、计量表和保存频率…')
  try{
   const a=await req('/api/stock',ctx.selection)
   paint(a);ok=true
  }catch(e){
   slot.innerHTML=notice(e.message,true)+'<button class="plain">重新核对</button>'
   $('button',slot).onclick=run
  }finally{loading=false}
 }
 function paint(a){
  const counts=new Map(),totals={listed:0,unlisted:0,not_applicable:0,verify:0}
  for(const i of a.items){
   totals[state(i)]++
   for(const id of i.ids)counts.set(id,1+(counts.get(id)||0))
  }
  const shared=[...counts.values()].filter(n=>n>1).length
  const label=i=>localName({name:i.variable})
  slot.innerHTML=`<div class="xs-stock-head"><strong>原输入请求 · ${num(a.items.length)} 项</strong>
    <span class="mini">匹配字典项 ${num(a.matched)} / ${num(a.dictionary)} 个 · 其中 ${num(shared)} 个由多项请求共用</span></div>
    <div class="xs-tally" role="group" aria-label="按核对状态筛选">
     ${Object.entries(states).map(([code,title])=>`<button type="button" data-status="${code}" aria-pressed="false"${totals[code]?'':' disabled'}>${title}<strong>${num(totals[code])} 项</strong></button>`).join('')}
    </div>
    <p class="mini">点击上方状态筛选。已登记只说明原库有对应条目。未保存指该频率没有记录，不适用指模型没有对应的输出。两者都不能当作零。</p>
    <div class="actions xs-links"><input type="search" data-filter placeholder="查找指标、频率、对象或原因" aria-label="查找指标、频率、对象、原因或字典编号">
     <button type="button" class="plain" data-export>导出全部核对项 CSV</button><button type="button" class="plain" data-copy>复制给 AI</button></div>
    <div class="xs-stock-head"><span class="mini" data-visible role="status"></span><button type="button" class="text" data-clear>清除筛选</button></div>
    <div class="ar-scroll" data-table></div>`
  const order=['unlisted','verify','not_applicable','listed']
  const sorted=[...a.items].sort((x,y)=>order.indexOf(state(x))-order.indexOf(state(y)))
  const grid=$('[data-table]',slot),search=$('[data-filter]',slot),clear=$('[data-clear]',slot),cards=$$('[data-status]',slot)
  let selected=''
  function build(){
   const query=search.value.toLowerCase().trim()
   const list=sorted.filter(i=>(!selected||state(i)===selected)&&(!query||[label(i),i.variable,target(i),showFreq(i),states[state(i)],tip(i),i.ids.map(id=>'#'+id).join(' ')].join(' ').toLowerCase().includes(query)))
   for(const b of cards)b.setAttribute('aria-pressed',String(selected===b.dataset.status))
   clear.hidden=!selected&&!query
   $('[data-visible]',slot).textContent=(states[selected]||'全部请求')+' · 显示 '+num(list.length)+' / '+num(a.items.length)+' 项'
   grid.innerHTML=list.length?`<table class="ar-table"><thead><tr><th>对象</th><th>变量或计量表</th><th>频率</th><th>核对状态与依据</th></tr></thead><tbody>${list.map(i=>{
    const code=state(i)
    const ids=i.ids.map(n=>`<button class="text" type="button" data-open-id="${n}">#${n} ${esc(dictionary.get(n)?.object||'')}${counts.get(n)>1?' · 共用':''}</button>`)
    return `<tr><td>${esc(target(i))}${i.file_only?'<small>仅计量表输出</small>':''}${i.schedule?`<small>日程 ${esc(i.schedule)}</small>`:''}</td>
     <td>${esc(label(i))}${label(i)!==i.variable?`<small>${esc(i.variable)}</small>`:''}</td><td>${esc(showFreq(i))}</td>
     <td><b class="xs-state xs-${code}">${states[code]}</b>${code!=='listed'?esc(tip(i)):ids.length===1?ids[0]:`<details><summary>${num(ids.length)} 个字典项</summary>${ids.join(' ')}</details>`}</td></tr>`
    }).join('')}</tbody></table>`:notice('没有匹配项。')
   grid.scrollTop=0
  }
  grid.onclick=e=>{
   const id=e.target.closest('[data-open-id]')?.dataset.openId
   if(id){open(dictionary.get(Number(id)));details.open=false}
  }
  for(const b of cards)b.onclick=()=>{selected=selected===b.dataset.status?'':b.dataset.status;build()}
  clear.onclick=()=>{selected='';search.value='';build();search.focus()}
  search.oninput=build;build()
  $('[data-export]',slot).onclick=()=>{
   const head=['指标','原始名称','对象或通配符','保存频率','日程','计量表','仅计量表文件','字典编号','核对状态','核对依据','原输入 SHA-256','原库 SHA-256']
   const rows=a.items.map(i=>[label(i),i.variable,i.object,i.frequency,i.schedule||'',i.meter?'是':'否',i.file_only?'是':'否',i.ids.join(' '),states[state(i)],tip(i),ctx.pair.model,ctx.pair.history])
   saveBlob(new Blob(['\ufeff',[head,...rows].map(r=>r.map(v=>csvCell(v,false)).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}),'原输入与结果库-'+ctx.pair.history.slice(0,8)+'.csv')
  }
  $('[data-copy]',slot).onclick=e=>copy('请只读核对原输入的全部输出请求。先读取 '+location.origin+url('/api/stock',ctx.selection)+' 。按 status 分列已登记（listed）、该频率未保存（unlisted）、不适用（not_applicable）和待核对（verify），结合 reason 说明原因，并指出多项共用和一项覆盖多个对象的情况。已登记不保证各区间完整。不要仅凭字典缺项判定不适用，不要把缺项当零。原输入 SHA-256 '+ctx.pair.model+' ，原库 SHA-256 '+ctx.pair.history+' 。不提交计算。',e.currentTarget)
 }
}

export function rawTable(host,points,series,interval,go,index){
 host.innerHTML='<details class="xs-rows"><summary>逐条核对原始读数</summary><div data-raw></div></details>'
 const details=$('details',host),slot=$('[data-raw]',host),size=40
 let start=null
 details.ontoggle=()=>{if(details.open&&start==null)draw(index())}
 function draw(at){
  start=Math.floor(Math.max(0,Math.min(points.length-1,at))/size)*size
  slot.innerHTML=`<div class="ar-quick"><button class="plain" data-pre ${start?'':'disabled'}>上一页</button><button class="text" data-now>定位所选区间</button>
    <button class="plain" data-next ${start+size<points.length?'':'disabled'}>下一页</button>
    <span>${start+1}–${Math.min(start+size,points.length)} / ${num(points.length)}</span></div>
    <div class="ar-scroll"><table class="ar-table"><thead><tr><th>区间</th><th>原值 ${esc(series.unit||'')}</th><th>数据行</th></tr></thead><tbody>
    ${points.slice(start,start+size).map((p,j)=>`<tr><td><button type="button" class="text" data-row="${start+j}">${esc(interval(p))}</button></td><td>${esc(p.raw)}</td><td>${esc(p.report_data_index)}</td></tr>`).join('')}</tbody></table></div>`
  $('[data-pre]',slot).onclick=()=>draw(start-size)
  $('[data-next]',slot).onclick=()=>draw(start+size)
  $('[data-now]',slot).onclick=()=>draw(index())
  $$('[data-row]',slot).forEach(b=>b.onclick=()=>go(Number(b.dataset.row)))
  const cell=$('[data-row="'+at+'"]',slot),box=$('.ar-scroll',slot)
  if(cell){cell.closest('tr').classList.add('xs-on');if(at>start)box.scrollTop=Math.max(0,cell.getBoundingClientRect().top-box.getBoundingClientRect().top-box.clientHeight/2)}
 }
}
