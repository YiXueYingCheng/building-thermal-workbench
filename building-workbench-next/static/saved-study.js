'use strict';
/* Read-only result views. Keep completed and pending reads tied to their exact sources. */
const SavedStudy=(()=>{
 const e=esc,fmt=v=>Number.isFinite(v)?v.toLocaleString('zh-CN'):'—';
 const rates=['Zone Timestep','Hourly','Daily','Monthly','Run Period'];
 const norm=f=>f==='Timestep'?'Zone Timestep':f;
 const freq=SavedPlot.freq;
 const refKey=r=>JSON.stringify([r.batch,r.index,r.sha]);
 const same=(d,r)=>d?.batch===r.batch&&d.index===r.index&&d.summary_sha256===r.sha;
 const normKey=v=>String(v??'').trim().toLowerCase();
 const checked=(d,b)=>normKey(d.key)===normKey(b.object)&&d.saved===b.saved&&
    (!b.variable||normKey(d.variable)===normKey(b.variable)&&d.original_unit===b.unit&&d.aggregation===b.statistic);
 const showPeriod=p=>p?.length===4?p.map(x=>String(x).padStart(2,'0')).join('-').replace(/^(.{5})-/,'$1 至 '):'';
 const fixed=r=>({batch:r.batch,index:r.index,sha:r.sha});
 const scopeLabel={research:'研究加选',fixed:'固定测点',layer:'材料层',envelope:'整栋详细',main:'其他原始记录',na:'不适用'};
 const statusLabel={pending:'待核实',direct:'已保存',derived:'可汇总',partial:'记录不全',missing:'未保存',na:'不适用'};
 const sectionLabels={sensible:'房间冷热',supply:'送风与除湿',comfort:'室内外温湿度',actions:'温控过程',roof:'屋面与外墙',weather:'室外气象'};
 const choice=(v,text,held)=>`<option value="${e(v)}"${v===held?' selected':''}>${e(text)}</option>`;
 const btn=(id,text,args='')=>`<button type="button" data-sx="${id}" ${args}>${e(text)}</button>`;
 const views=new Map(),pages=new Map(),reads=new Map();
 let dialog,body,menu,header,title,opener,active,roster,requested,seed,lastPanel='saved',serial=0;
 let listFlight,listError='',byRef=new Map();
 function entry(r=null,tab='saved',name=''){
   return `<button type="button" class="${tab==='saved'?'primary':''}" data-study-tab="${e(tab)}"${r?' data-study-ref="'+e(JSON.stringify(fixed(r)))+'"':''}>${e(name||views.get(tab)?.name||'核对已存数据')}</button>`;
 }
 function control(ctrl){
   if(!ctrl)return '';
   if(ctrl.mode!=='dual')return ThermalFlow.describe(ctrl);
   return ctrl.heating+'–'+ctrl.cooling+' ℃ · '+ThermalFlow.humidityText(ctrl.humidity);
 }
 function short(c){
   const order=LayerHistory.title(c);
   const name=c.mode==='natural'?'自然室温 · 关闭空调':control(c.control)||c.name;
   return `${name} · v${c.revision} · ${c.city} · ${showPeriod(c.period)} · ${c.step} min · ${c.ref.batch.slice(-8)} / ${c.ref.index+1}${c.replacement?' · 已采用补算':''}${c.state==='reused'?' · 复用':''}${order?' · '+order:''}`;
 }
 function picker(sel,label='选择结果',id='pick'){
   const opts=roster.rows.map((r,i)=>choice(i,short(r),sel&&refKey(r.ref)===refKey(sel.ref)?i:-1)).join('');
   return `<label class="sx-picker"><span>${label}</span><select data-sx="${id}">${sel?'':'<option selected value="">请选择已完成的算例</option>'}${opts}</select></label>`;
 }
 // The visible field needs one binding for every room, even across floors.
 // Pin just its current page. The other viewers still share 22 recent reads.
 let fieldKeys=new Set();
 function trimReads(keep){
   const limit=22+fieldKeys.size;
   if(reads.size<=limit)return;
   for(const [k,row] of reads){
     if(!row.busy&&k!==keep&&!fieldKeys.has(k))reads.delete(k);
     if(reads.size<=limit)break;
   }
 }
 function keepField(requests){
   fieldKeys=new Set(requests.map(req=>JSON.stringify(['curve',req])));
   trimReads();
 }
 function memo(route,body,force=false,load=null){
   const key=JSON.stringify([route,body]),existing=reads.get(key);
   if(existing&&(!force||existing.busy))return existing.read;
   const slot={busy:true};
   reads.set(key,slot);
   slot.read=(load?load():api('/api/thermal/'+route,body)).then(d=>{
     slot.busy=false;
     trimReads(key);
     return d;
   },err=>{reads.delete(key);throw err;});
   return slot.read;
 }
 // Collect only missing columns, then share each pending/result promise with
 // the ordinary single-curve reader. Playback itself performs no network reads.
 function field(requests,source,retry=new Set()){
   const pending=[];
   let transfer;
   const read=async()=>{
     const {batch,index,sha,frequency,start,end}=pending[0];
     const columns=pending.map(({column,binding})=>({column,binding}));
     const data=await api('/api/thermal/field',{batch,index,sha,frequency,start,end,columns});
     const {columns:rows,...meta}=data;
     if(!same(meta,pending[0])||meta.sql_sha256!==source.sql_sha256||meta.model_sha256!==source.model_sha256||
       meta.frequency!==frequency||meta.start!==(start||source.calendar[0])||meta.end!==(end||source.calendar.at(-1))||
       rows?.length!==columns.length||columns.some(({column},i)=>rows[i].column!==column)){
       throw Error('分布读数与原结果或时段不一致，请重新核对。');
     }
     return rows.map(r=>({...meta,...r}));
   };
   return Promise.allSettled(requests.map(req=>memo('curve',req,retry.has(req.column),()=>{
     const pos=pending.push(req)-1;
     transfer??=Promise.resolve().then(read);
     return transfer.then(rows=>{
       const d=rows[pos];
       if(d.error)throw Error(d.error);
       if(!same(d,req)||!checked(d,req.binding)||d.column!==req.column||d.frequency!==req.frequency||
          d.sql_sha256!==source.sql_sha256||d.model_sha256!==source.model_sha256)
         throw Error('指标与所选对象不一致。');
       return d;
     });
   })));
 }
 function info(source,sel){
   const p=sel?.replacement;
   const list=[['方案',sel?.name+' · v'+sel?.revision],['批次与序号',source.batch+' / #'+source.index],
     ['执行来源',source.source_batch+' / #'+source.source_index],
     ...(p?[['原失败批次',p.batch+' / #'+p.index+' · 此处已选用补算']]:[]),
     ...(source.coverage?[['全量核对',source.coverage.method==='verified_index'?'原库与原核验清单一致，另核对关键指标的数值范围。':'覆盖待核实'],['待核实',source.coverage.unconfirmed+' 条']]:[]),
     ['结果摘要',source.summary_sha256],['原结果库',source.sql_sha256],['计算模型',source.model_sha256],['冻结清单',source.plan_sha256]];
   return `<details class="sx-info"><summary>核对批次、模型与结果来源</summary><dl>${list.map(([k,v])=>`<dt>${e(k)}</dt><dd>${e(v)}</dd>`).join('')}</dl><p>${e(source.acceptance_note)}。这里核对原记录的可读性，比较和免算另按所选条件判断。</p></details>`;
 }
 function openGraph(st,r,selected,extra=''){
   const column=r.dictionary_ids?.[0],d=st.data.source;
   if(!column||r.dictionary_ids.length!==1)return;
   st.inspect={column,frequency:norm(selected||r.actual_frequency),r,extra,plot:{},offset:body.scrollTop,from:document.activeElement?.dataset.row};
   drawGraph(st);
 }
 function back(st){
   const old=st.inspect;st.inspect=null;
   draw(st);body.scrollTop=old.offset;
   body.querySelector('button[data-row="'+Number(old.from)+'"]')?.focus({preventScroll:true});
 }
 function drawGraph(st,force=false){
   dispose(st);
   const g=st.inspect,r=g.r,src=st.data.source;
   const opts=[...new Set([r.actual_frequency,...(r.aggregate_to||[]),...(r.status==='derived'?[norm(r.requested_frequency)]:[])])];
   const binding={object:r.key_value,variable:r.variable_name,unit:r.actual_unit,statistic:r.actual_statistic,saved:r.actual_frequency};
   const req={...st.sel.ref,column:g.column,frequency:g.frequency,binding};
   const readKey=++serial;
   title.textContent='核对原始读数';
   header.innerHTML=`<div class="sx-row">${btn('back','← 返回清单')}<label>查看频率 <select data-sx="curve-rate">${opts.map(f=>choice(f,freq(f,src.step_minutes)+(f===r.actual_frequency?' · 原始':' · 汇总'),g.frequency)).join('')}</select></label></div>`;
   body.innerHTML=loading('正在按实际保存区间读取');
   const desc=[r.zone,r.key_value===r.zone||r.zone&&/ ideal|_ideal/i.test(r.key_value)?'':r.key_value,label(r)].filter(Boolean).join(' · ');
   memo('curve',req,force).then(d=>{
     if(!current(st)||st.inspect!==g||readKey!==serial)return;
     if(!same(d,req)||d.column!==g.column||src.sql_sha256!==d.sql_sha256||src.model_sha256!==d.model_sha256||
        src.plan_sha256!==d.plan_sha256||src.step_minutes!==d.step_minutes||d.frequency!==req.frequency||
        !checked(d,binding))throw Error('本次读数来源发生变化。请重新核对。');
     body.innerHTML=LayerHistory.render(src)+`<div class="sx-chart"></div>${info(src,st.sel)}`;body.scrollTop=0;
     const view=SavedPlot.single(d,desc,g.extra);
     if(g.pin!=null){
       if(g.pin>=d.points.length)throw Error('指定时间点超出原记录范围。请返回清单重新选择。');
       g.plot={key:JSON.stringify(view.scope),point:g.pin,fixed:true};g.pin=null;
     }
     view.onPoint=i=>{view.link=link('saved',st.sel.ref,{column:g.column,rate:g.frequency,point:i});};
     st.dispose=SavedPlot.mount(body.querySelector('.sx-chart'),view,g.plot);
     if(g.open)body.querySelector('.sx-info').open=true;
     body.scrollTop=g.scroll||0;
   }).catch(err=>{if(current(st)&&readKey===serial)body.innerHTML=failure(err,'retry-curve');});
 }
 function link(view,sel,query={}){
   return location.origin+'/?'+new URLSearchParams({panel:'result-index',study:view,...sel,...query});
 }
 function loading(text){return `<p class="sx-msg" role="status">${text}… 可以先关闭，重开后继续查看。</p>`;}
 function failure(err,retry='retry'){
   return `<div class="sx-msg sx-alert" role="alert"><b>暂时没有读到这份记录</b><p>${e(err.message||err)}</p><p>未把读取失败列为数据缺项。请检查原件或重新选择来源。</p>${btn(retry,'重新读取')}</div>`;
 }
 function setup(){
   dialog=document.createElement('dialog');dialog.id='saved-study';dialog.setAttribute('aria-labelledby','sx-title');
   dialog.innerHTML=`<div class="sx-head"><div><span role="status" data-list-state>计算结果　/　只读核对</span><h2 id="sx-title"></h2></div>
    <div class="sx-actions">${btn('refresh-list','刷新批次','title="重新查找已完成或恢复的算例，保留当前读数"')}${btn('close','关闭','autofocus')}</div></div>
    <nav class="sx-menu" aria-label="查看已存结果"></nav><div class="sx-tools"></div><div class="sx-body"></div>`;
   document.body.append(dialog);
   body=dialog.querySelector('.sx-body');menu=dialog.querySelector('.sx-menu');header=dialog.querySelector('.sx-tools');title=dialog.querySelector('h2');
   dialog.addEventListener('cancel',ev=>{ev.preventDefault();close();});
   dialog.addEventListener('click',ev=>{
     ev.stopPropagation();const b=ev.target.closest('button[data-sx]');
     if(!b)return;
     const act=b.dataset.sx;
     if(act==='close')return close();
     if(act==='refresh-list')return refreshList();
     if(act==='tab'){
       if(active?.id===b.dataset.tab)return;
       return activate(b.dataset.tab,active?.sel||null);
     }
     if(act==='retry-list')return choose(true);
     if(!active)return;
     if(act==='retry')return reload(active);
     if(act==='back')return back(active);
     if(act==='retry-curve')return drawGraph(active,true);
     if(act==='refresh')return reload(active);
     active.view.click?.(active,act,b);
   });
   dialog.addEventListener('change',ev=>{
     ev.stopPropagation();
     const target=ev.target,act=target.dataset.sx;
     if(act==='pick'){
       if(target.value==='')return;
       const sel=roster.rows[+target.value];if(sel)activate(lastPanel,sel);
     }else if(active&&act==='curve-rate'){
       active.inspect.frequency=target.value;active.inspect.scroll=0;drawGraph(active);
     }else active?.view.change?.(active,act,target);
   });
   dialog.addEventListener('input',ev=>{
     ev.stopPropagation();active?.view.input?.(active,ev.target.dataset.sx,ev.target);
   });
 }
 const current=s=>s===active&&dialog?.open;
 function dispose(s){if(s?.dispose){s.dispose();s.dispose=null;}}
 function leave(){
   if(!active)return;
   if(!active.busy&&!active.error){
     if(active.inspect){
       if(body.querySelector('.sx-chart')){active.inspect.scroll=body.scrollTop;active.inspect.open=body.querySelector('.sx-info')?.open;}
     }else{
       active.scroll=body.scrollTop;
       active.details=Array.from(body.querySelectorAll('details:not(.sx-ask)')).map(d=>d.open);
     }
   }
   dispose(active);serial++;
 }
 function close(){
   leave();dialog.close();
   if(opener?.isConnected)opener.focus({preventScroll:true});
 }
 function countStatus(a,key){return a.filter(x=>x.status===key).length;}
 function revealPoint(st){
   if(!st.locate||!current(st))return;
   const chart=body.querySelector('.sx-chart'),read=chart?.querySelector('.sx-read');
   if(!read)return;
   st.locate=false;
   const windowBox=body.getBoundingClientRect(),plot=chart.getBoundingClientRect();
   if(plot.bottom>windowBox.bottom||plot.top<windowBox.top){
     // Only the initial opening of a shared reading locates the plot.
     // Later openings restore the exact position left by the reader.
     body.scrollTop+=plot.top-windowBox.top-12;
   }
 }
 function drawPicker(st){
   header.innerHTML=st.view.head?st.view.head(st):`${picker(st.sel)}${st.sel?btn('refresh','重新核对',st.busy?'disabled':''):''}`;
 }
 function draw(st){
   if(!current(st))return;
   dispose(st);
   title.textContent=st.view.title;
   menu.innerHTML=Array.from(views,([id,v])=>btn('tab',v.tab,`data-tab="${id}" aria-pressed="${id===st.id}"`)).join('');
   menu.hidden=views.size<2;
   if(st.inspect&&!st.error)return drawGraph(st);
   drawPicker(st);
   if(!st.sel&&!st.view.standalone?.(st)){
     body.innerHTML=st.notice||`<p class="sx-msg">${roster.rows.length?'请先选择要核对的批次。':'当前工作区没有通过核验的已登记结果。'}</p>`;
     if(roster.skipped)body.insertAdjacentHTML('beforeend',`<p>${roster.skipped} 项来源暂未核实。</p>`);
     return;
   }
   if(st.busy)body.innerHTML=loading(st.view.wait);
   else if(st.error)body.innerHTML=failure(st.error);
   else {st.view.paint(st,body);body.querySelectorAll('details:not(.sx-ask)').forEach((d,i)=>{if(st.details?.[i])d.open=true;});}
   if(!st.busy){body.scrollTop=st.scroll||0;revealPoint(st);}
 }
 function reload(st,force=true){
   if(st.busy)return;
   if(force&&st.data){
     st.scroll=body.scrollTop;
     for(const [key,x] of reads)if(!x.busy&&st.sel&&key.includes(st.sel.ref.sha))reads.delete(key);
   }
   st.error=null;st.busy=true;st.data=null;st.inspect=null;
   if(current(st))draw(st);
   const run=async()=>{
      try{
        const data=await st.view.load(st,force);
        if(!st.view.standalone?.(st)&&!same(data.source,st.sel.ref))throw Error('原批次或结果摘要已变化，请重新选择。');
        st.data=data;
        st.view.loaded?.(st,force);
      }catch(err){st.error=err;}
      st.busy=false;
      if(current(st))draw(st);
   };
   void run();
 }
 function activate(id,sel,opts={},notice='',explicit=false){
   if(!views.has(id))return;
   // A natural-only completion can point at an earlier controlled job. Never
   // infer that relation from names, site labels, timestamps or list order.
   if(id==='compare'&&sel?.paired_control&&!notice&&!explicit&&!opts.legacyArchive&&
      !opts.other&&!opts.otherSha&&!String(opts.otherIndex??'')){
     const peer=listed(sel.paired_control);
     if(peer?.mode==='controlled'){
       opts={...opts,other:sel.ref.batch,otherIndex:String(sel.ref.index),otherSha:sel.ref.sha};
       sel=peer;
     }else{
       notice='<p class="sx-alert">本次引用的温控原件尚未找到。请刷新批次或核对来源，未改用其他温控结果。</p>';
       sel=null;
     }
   }
   if(dialog.open&&active)leave();
   lastPanel=id;
   const view=views.get(id),key=JSON.stringify([id,sel?.ref,opts]);
   // An explicit change starts with the requested controls, while memo retains the data.
   // Reopening the same panel restores both the controls and the position.
   // A missing link is a distinct error, never a cached empty selection.
   let st=explicit||notice?null:pages.get(key);
   if(!st){
     if(explicit)pages.delete(key);
     st={id,sel,opts,view,notice,scroll:0,locate:id!=='saved'&&/^\d+$/.test(String(opts.point??''))};
     if(!notice)pages.set(key,st);
     if(pages.size>14)pages.delete(pages.keys().next().value);
   }
   active=st;
   if((sel||view.standalone?.(st))&&!st.data&&!st.busy&&!st.error)reload(st,false);
   else draw(st);
 }
 const listed=r=>r&&byRef.get(refKey(r));
 const lost=p=>p.sel&&!listed(p.sel.ref)||p.c?.other&&!listed(p.c.other.ref)||p.c&&p.opts.other&&!p.c.other;
 function listState(){
   const action=dialog.querySelector('[data-sx=refresh-list]'),state=dialog.querySelector('[data-list-state]');
   action.disabled=!!listFlight;
   action.textContent=listError?'重试刷新':'刷新批次';
   state.textContent=listFlight?'正在刷新批次…':listError?(roster?'刷新失败，保留原列表':'批次暂时无法读取'):
      '只读核对 · '+fmt(roster?.rows.length)+' 个算例';
   state.title=listError;
 }
 // The roster can change while a chart is open. Refresh its metadata only.
 // Share one in-flight list read, independent of curve and comparison caches.
 function readList(force){
   if(listFlight)return listFlight;
   if(roster&&!force)return Promise.resolve();
   listError='';
   listFlight=api('/api/thermal/available',{}).then(next=>{
     const fresh=new Map();
     if(!Array.isArray(next?.rows))throw Error('没有读到完整的批次列表。');
     for(const row of next.rows){
       const r=row?.ref;
       if(!/^batch_[a-f0-9]{32}$/.test(r?.batch)||!Number.isSafeInteger(r.index)||r.index<0||
          !/^[a-f0-9]{64}$/.test(r.sha)||fresh.has(refKey(r)))throw Error('批次、算例或结果摘要不明确。');
       fresh.set(refKey(r),row);
     }
     roster=next;byRef=fresh;
     for(const [k,p] of pages)if(lost(p))pages.delete(k);
   }).catch(err=>{listError=err.message||'暂时无法更新批次。';throw err;})
     .finally(()=>{listFlight=null;listState();});
   listState();
   return listFlight;
 }
 function selectRequested(){
   const sel=listed(requested);
   const err=requested&&!sel?'指定批次或结果摘要未找到，未切换到其他结果。请核对原链接，或自行选择已登记结果。':'';
   activate(lastPanel,sel,seed,err?failure(err,'retry-list'):'');
 }
 async function refreshList(){
   if(!active||active.notice)return choose(true);
   try{await readList(true);}catch{return;}
   const st=active;
   if(!st)return;
   // Rebind both selectors by full identity, never by their previous row numbers.
   if(lost(st)){
     requested=st.sel?.ref;seed=st.opts;
     if(dialog.open)leave();
     active=null;
     if(dialog.open)selectRequested();
     return;
   }
   if(!dialog.open||st.inspect)return;
   // Updating an ordinary picker must not reset the chart, filters or scroll.
   if(st.sel)drawPicker(st);
   else draw(st);
 }
 async function choose(force=false){
   if(dialog.open&&active)leave();active=null;const n=++serial;
   header.innerHTML='';menu.hidden=true;title.textContent='查看已存结果';body.innerHTML=loading('正在查找可用批次');
   try{
     await readList(force||roster&&requested&&!listed(requested));
     if(n!==serial||!dialog.open)return;
     selectRequested();
   }catch(err){if(dialog.open&&n===serial)body.innerHTML=failure(err,'retry-list');}
 }
 function open(id='saved',ref=null,opts={}){
   if(!dialog)setup();
   if(!views.has(id))return;
   if(!dialog.open){
     opener=document.activeElement;dialog.showModal();
     if(!ref&&active&&active.id===id){draw(active);return;}
     if(!ref&&!active&&lastPanel===id&&(requested||Object.keys(seed||{}).length)){void choose();return;}
   }
   lastPanel=id;requested=ref;seed=opts;
   if(active&&ref&&active.sel&&active.id===id&&refKey(active.sel.ref)===refKey(ref)&&!Object.keys(opts).length){
     draw(active);return;
   }
   void choose();
 }
 function fromURL(params){
   const id=params.get('study');
   if(!views.has(id))return;
   const get=(k)=>params.getAll(k).length===1?params.get(k):'';
   const r=['batch','index','sha'].some(k=>params.has(k))?{batch:get('batch'),index:/^\d+$/.test(get('index'))?Number(get('index')):-1,sha:get('sha')}:null;
   open(id,r,views.get(id).params?.(get,params)||{});
 }
 document.addEventListener('click',ev=>{
   const b=ev.target.closest?.('[data-study-tab]');if(!b)return;
   ev.preventDefault();ev.stopPropagation();
   open(b.dataset.studyTab,b.dataset.studyRef?JSON.parse(b.dataset.studyRef):null);
 },true);
 // The inventory has a focus view for requested series. Other verified variables remain searchable.
 function section(r){return r.section==='na'?'na':r.section==='main'?'main':'picked';}
 function focusName(d){return d.has_plan?'研究加选':d.rows.some(r=>r.section==='envelope')?'整栋与测点':'原有测点';}
 function isIssue(r){return ['partial','missing'].includes(r.status);}
 function summary(d,sel){
   const chosen=d.rows.filter(r=>section(r)==='picked'),na=d.rows.filter(r=>section(r)==='na');
   const target=d.has_plan?chosen.filter(r=>r.section==='research'):chosen;
   const direct=countStatus(target,'direct'),issues=target.filter(isIssue),der=countStatus(target,'derived');
   const amount=target.filter(r=>r.status==='direct').reduce((a,r)=>a+r.actual,0);
   const full=direct===target.length;
   const count=target.length;
   const title=!count?'已核对原库中的输出记录':d.has_plan?
      (full?'研究清单中的 '+count+' 条都已保存':'研究清单有 '+issues.length+' 条待核对'+(der?'，'+der+' 条可汇总':'')):
      focusName(d)+' · '+direct+' 条有完整记录';
   const unconfirmed=target.some(r=>r.pending)||d.has_plan&&!full&&d.research_actual==null;
   const tip=unconfirmed?'仅列出已核对的部分。待核实项不等于漏存。':!d.has_plan?'原批次未留新版研究清单，仅列可核对的记录。未申请的指标不算漏存。':
     full?'原始时间和读数已逐项核对。':'可汇总的细记录单列，未当成原频率保存。';
   return `<div class="sx-summary">
     <div><h3>${e(title)}</h3><p>${e(tip)}</p></div>
     <div class="sx-number"><span>${d.has_plan?'研究项实存':'以上实存读数'}</span><b>${unconfirmed?'未核实':fmt(amount)}</b>${d.has_plan?' / '+fmt(d.research_expected):' 个'}</div>
     <div class="sx-number"><span>其中需核对</span><b>${issues.length}</b> 条</div>
   </div>
   ${na.length?`<div class="sx-na"><div><b>${na.length} 间房的旧启停指令不适用</b>　双设定点直接按需调节，无需补算。这 ${na.length} 项不计入研究清单。</div>${btn('section','查看房间','data-key="na"')}</div>`:''}
   ${(d.warnings||[]).filter(w=>!w.includes('没有冻结的热湿研究清单')).map(w=>`<p class="sx-alert">${e(w)}</p>`).join('')}`;
 }
 function matches(st){
   const {filter:f,data:d}=st;
   const search=f.q.trim().toLowerCase().split(/\s+/).filter(Boolean);
   return d.rows.map((r,i)=>({r,i})).filter(({r})=>{
      if(f.key==='issues'&&!isIssue(r)||!['issues','all'].includes(f.key)&&f.key!==section(r))return false;
      if(f.freq&&norm(r.actual_frequency||r.requested_frequency)!==f.freq)return false;
      if(f.group&&r.group!==f.group)return false;
      const txt=[r.zone,r.key_value,r.variable_name,r.label,label(r),r.unit,r.surfaces.join(' '),r.dictionary_ids.map(id=>'#'+id).join(' '),
        statusLabel[r.pending?'pending':r.status],scopeLabel[r.section],['air','t'].includes(r.field)?'室温 房间温度':'',r.field==='lc'?'除湿 潜冷':'',r.field==='lh'?'加湿':'',
        r.aggregate_to?.length?'可汇总':''].join(' ').toLowerCase();
      return search.every(t=>txt.includes(t));
   });
 }
 function label(r){
   return ({lc:'送风除湿潜热',lh:'送风加湿潜热'})[r.field]||r.label||r.variable_name;
 }
 function rowHTML(st,{r,i}){
   const direct=r.status==='direct',der=r.status==='derived',na=r.status==='na',step=st.data.source.step_minutes;
   const place=[r.zone,...(r.surfaces||[])].filter(Boolean);
   if(!r.surfaces?.length&&/^Surface /i.test(r.variable_name)&&r.zone)place.push(r.key_value);
   if(!place.length)place.push(r.key_value==='Environment'?'室外气象':r.key_value);
   const id=r.dictionary_ids.map(x=>'#'+x).join('、');
   const stored=r.actual_frequency?freq(r.actual_frequency,step):'—';
   const asked=r.requested_frequency?freq(r.requested_frequency,step):'未留清单';
   const info=`<span>${e(label(r))}${r.unit?' · '+e(SavedPlot.units[r.unit]||r.unit):''}</span>`;
   const obj=r.surfaces?.length>1?`${r.zone} · ${r.surfaces.length} 面共用`:place.join(' · '),active=(direct||der)&&r.dictionary_ids.length===1&&rates.includes(r.actual_frequency);
   return `<tr class="sx-data">
      <th scope="row"><span>${e(obj)}</span><small>${e(sectionLabels[r.group]||scopeLabel[r.section])}　${e(id)}</small></th>
      <td><details><summary>${info}</summary><p>${e(r.key_value)} · ${e(r.variable_name)} ${e(r.unit)}</p>
       ${r.surfaces?.length>1?`<p>关联表面 ${r.surfaces.map(e).join('、')}</p>`:''}<p>${e(r.reason)}${r.sections?.length>1?' 同时属于'+r.sections.map(x=>e(scopeLabel[x]||x)).join('、')+'。':''}</p>
       ${r.aggregate_to?.length?`<p>可汇总为 ${r.aggregate_to.map(f=>e(freq(f,step))).join('、')}。</p>`:''}</details>
       ${!direct&&!na?`<small>${e(r.reason)}</small>`:''}</td>
      <td data-key="计划 → 实存">${na?'—':!r.requested_frequency?'— → '+e(stored):e(asked)+' → '+e(stored)}</td>
      <td data-key="读数">${na?'—':der?'原值未存':r.expected==null?'—':fmt(r.expected)} → <b>${fmt(r.actual)}</b>${der?'<small>原始细记录，目标 '+fmt(r.expected)+' 个</small>':''}</td>
      <td data-key="核对"><span class="sx-badge sx-${e(r.status)}">${e(statusLabel[r.pending?'pending':r.status])}</span></td>
      <td>${active?btn('inspect',r.actual===1?'看读数':'看曲线',`data-row="${i}"`):na?'无需补算':'请核对来源'}</td>
   </tr>`;
 }
 function listing(st){
   const rows=matches(st),d=st.data,f=st.filter,max=32;
   const limit=Math.max(1,Math.ceil(rows.length/max));f.page=Math.max(0,Math.min(limit-1,f.page));
   const info=rows.length?'共 '+fmt(rows.length)+' 条':'没有符合条件的记录';
   const nav=limit>1?`<div class="sx-actions">${btn('prev','上一页',!f.page?'disabled':'')}<span>${f.page+1} / ${limit}</span>${btn('next','下一页',f.page+1===limit?'disabled':'')}</div>`:'';
   body.querySelector('.sx-lines').innerHTML=`<div class="sx-row sx-listhead"><span role="status">${info}　·　点指标看原变量和可汇总频率</span>${nav}</div>
     ${rows.length?`<table class="sx-table"><thead><tr><th>房间或表面</th><th>指标 · 显示单位</th><th>计划 → 实存频率</th><th>应有 → 实有读数</th><th>核对</th><th>查看</th></tr></thead><tbody>
     ${rows.slice(f.page*max,(f.page+1)*max).map(x=>rowHTML(st,x)).join('')}</tbody></table>`:
     `<p class="sx-msg">${f.key==='issues'?'这批没有被判为漏存或不全的指标。':'当前筛选没有匹配项。可改看全部记录，确认是否保存了这个指标。'} ${btn('clear','查看全部')}</p>`}`;
 }
 function inventory(st,el){
   const d=st.data,rows=d.rows;
   st.filter??={q:'',freq:'',group:'',key:rows.some(r=>section(r)==='picked')?'picked':'all',page:0};
   const f=st.filter;
   const counts={picked:0,na:0,main:0,issues:0,all:rows.length};
   rows.forEach(r=>{counts[section(r)]++;if(isIssue(r))counts.issues++;});
   const groups=Array.from(new Set(rows.filter(r=>f.key==='all'||section(r)===f.key||f.key==='issues'&&isIssue(r)).map(r=>r.group)));
   const tabs=[['picked',focusName(d)],['na','不适用'],['issues',rows.some(r=>r.pending)?'需核对':'缺项或不全'],['main','其他原始记录'],['all','全部核对项']];
   el.innerHTML=LayerHistory.render(d.source)+summary(d,st.sel)+`<div class="sx-tabs">${tabs.filter(([k])=>counts[k]).map(([k,name])=>btn('section',name+'　'+fmt(counts[k]),`data-key="${k}" aria-pressed="${f.key===k}"`)).join('')}</div>
     <div class="sx-filter">
      <label><span>搜索当前分组</span><input type="search" value="${e(f.q)}" data-sx="find" placeholder="房间、墙号、指标或变量编号"></label>
      <label><span>指标类别</span><select data-sx="group">${choice('','所有类别',f.group)}${groups.map(k=>choice(k,sectionLabels[k]||scopeLabel[k]||k,f.group)).join('')}</select></label>
      <label><span>原始频率</span><select data-sx="rate">${choice('','所有频率',f.freq)}${rates.filter(t=>rows.some(r=>norm(r.actual_frequency||r.requested_frequency)===t)).map(t=>choice(t,freq(t,d.source.step_minutes),f.freq)).join('')}</select></label>
     </div><div class="sx-lines"></div>
     <p class="sx-footnote">应有数只按可核对的冻结清单列出。“—”表示没有对应依据。月度和全期汇总不能还原逐步变化。</p>${info(d.source,st.sel)}`;
   listing(st);
 }
 function resetFilter(st,key){st.filter={q:'',freq:'',group:'',key,page:0};st.details=[];st.scroll=0;draw(st);}
 views.set('saved',{name:'核对已存数据',tab:'01　实存清单',title:'算前选择与实存清单',wait:'正在核对原始文件和时间区间',
   params:get=>({column:get('column'),rate:get('rate'),point:get('point')}),
   loaded(st,force){
     const {column,rate,point}=st.opts;
     if(force||!column)return;
     const r=st.data.rows.find(r=>r.dictionary_ids.length===1&&r.dictionary_ids[0]===Number(column)&&
       ['direct','derived'].includes(r.status)&&(!rate||rate===r.actual_frequency||r.aggregate_to?.includes(rate)||r.status==='derived'&&rate===norm(r.requested_frequency)));
     if(!r||!/^\d+$/.test(column)||point&&!/^\d+$/.test(point))throw Error('链接指定的读数与这份清单不一致。请重新核对或选择来源。');
     st.filter={key:'all',q:'#'+column,freq:'',group:'',page:0};
     st.inspect={column:+column,frequency:rate||r.actual_frequency,r,extra:'',plot:{},offset:0,pin:point?+point:null};
   },
   load:(st,force)=>memo('actual',st.sel.ref,force),paint:inventory,
   input(st,a,t){if(a==='find'){st.filter.q=t.value;st.filter.page=0;listing(st);}},
   change(st,a,t){if(['group','rate'].includes(a)){st.filter[a==='rate'?'freq':'group']=t.value;st.filter.page=0;listing(st);}},
   click(st,a,b){
     if(a==='clear'||a==='section'){resetFilter(st,b.dataset.key||'all');return;}
     if(a==='prev'||a==='next'){st.filter.page+=a==='prev'?-1:1;listing(st);return;}
     if(a==='inspect'){
       const r=st.data.rows[+b.dataset.row];
       st.details=Array.from(body.querySelectorAll('details')).map(d=>d.open);
       openGraph(st,r,r.status==='derived'?r.requested_frequency:r.actual_frequency);
     }
   }});
 const tools={e,checked,choice,btn,freq,rates,fmt,info,current,link,short,control,loading,failure,same,memo,field,keepField,picker,showPeriod,refKey,draw,reload,activate,revealPoint,
   get body(){return body;},get rows(){return roster?.rows||[];}};
 function drawing(ref,force=false){
   const pinned=fixed(ref);
   return memo('drawing',pinned,force).then(data=>{
     if(!same(data,pinned)||!data.model_sha256||!data.sql_sha256)
       throw Error('平面图来源与所选结果不一致。请重新核对。');
     return data;
   });
 }
 const mapLink=(...args)=>views.get('map')?.distribution(...args);
 return {entry,open,fromURL,drawing,mapLink,register:(key,create)=>views.set(key,create(tools))};
})();
