/* Load after app.js and response-tools.js. No additional service or page state. */
(() => {
 'use strict';
 const groups = [
   ['房间显热', ['zt','zc','zh'], '需要同一房间的理想负荷供暖、制冷显热记录。'],
   ['送风冷热', ['st','ss','sh','sc','lt','sl','hl'], '请在输出清单中核对送风端的显热与潜热。不能用送风总量减去房间显热来估算除湿。'],
   ['温湿度', ['T','RH','W'], '请在输出清单中核对同一热区的空气温度、相对湿度和含湿量。仅有室温无法推算湿度。'],
   ['控制指令', ['mode'], '需要逐步保存房间的控制模式。月均状态码或冷热量不能还原启停时刻。']
 ];
 const grains = {step:'逐步',hour:'逐时',day:'逐日',month:'逐月',year:'全期'};
 const modes = ['关闭','供暖','制冷'];
 const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const pad = n => String(n).padStart(2,'0');
 const clock = n => pad(Math.floor(n/60))+':'+pad(n%60);
 const period = data => data.period.map(pad).join('-').replace(/^(.{5})-/,'$1 至 ');
 const timed = grain => grain==='step' || grain==='hour';
 const interval = p => p.start_minute==null ? p.label : clock(p.start_minute)+'–'+clock(p.end_minute);
 const num = value => value!==0 && Math.abs(value)<.001 ? Number(value.toPrecision(4)).toString() :
   value.toLocaleString('zh-CN',{maximumFractionDigits:4});
 const show = (d,n) => d.metric==='mode' ? modes[n] : num(n);
 const option = (value,label,selected,disabled=false) =>
   `<option value="${esc(value)}"${selected?' selected':''}${disabled?' disabled':''}>${esc(label)}</option>`;
 const btn = (action,text,extra='') => `<button type="button" data-tv="${action}" ${extra}>${text}</button>`;
 const get = (s,name) => s.el.querySelector(`[data-tv="${name}"]`);
 const sessions = new Map();
 let dialog, active, opener;
 const loading = label => `<p class="tv-message" role="status">${label}，可先关闭，稍后回来继续查看。</p>`;
 const failure = (e,action) => `<div class="tv-message tv-error" role="alert"><strong>这次读取未完成</strong><p>${esc(e.message||e)}</p>${btn(action,'重新读取')}</div>`;

 function init(){
   dialog=document.createElement('dialog');
   dialog.id='thermal-view';
   dialog.setAttribute('aria-label','热湿结果');
   document.body.append(dialog);
   dialog.addEventListener('cancel',e=>{e.preventDefault();close();});
   dialog.addEventListener('click',e=>e.stopPropagation());
   dialog.addEventListener('close',()=>{
     if(!dialog.open && opener?.isConnected)opener.focus({preventScroll:true});
   });
 }
 function close(){
   active.scroll=get(active,'body').scrollTop;
   dialog.close();
 }
 function open(ref){
   if(!dialog)init();
   const request={batch:ref.batch,index:Number(ref.index),sha:ref.sha};
   const target=Object.fromEntries(['metric','room','day','grain','end','track'].filter(k=>ref[k]!==undefined).map(k=>[k,ref[k]]));
   const key=JSON.stringify([request,target]);
   if(!dialog.open)opener=document.activeElement;
   if(active && dialog.open)active.scroll=get(active,'body').scrollTop;
   let s=sessions.get(key);
   if(!s){
     const el=document.createElement('div');
     el.className='tv-shell';
     el.innerHTML=`<div class="tv-head"><div><h2 data-tv="heading">热湿结果</h2><p data-tv="caption">已保存的计算结果</p></div>${btn('close','关闭','autofocus')}</div>
       <div class="tv-body" data-tv="body"><div data-tv="history"></div><div data-tv="controls"></div>
         <div class="tv-layout">
           <div class="tv-glance" data-tv="glance" aria-hidden="true" hidden><span></span><strong></strong></div>
           <div data-tv="map" hidden></div><div data-tv="result"></div>
         </div>
         <div data-tv="source"></div></div>`;
     s={ref:request,target,el,scroll:0,cache:new Map(),picks:[],map:{open:new URLSearchParams(location.search).get('locate')==='1'}};
     el.addEventListener('click',e=>click(s,e));
     el.addEventListener('change',e=>change(s,e.target));
     get(s,'body').addEventListener('scroll',()=>{if(dialog.open && s===active)s.scroll=get(s,'body').scrollTop;});
   }
   sessions.delete(key);
   sessions.set(key,s);
   if(sessions.size>4){
     const oldest=sessions.keys().next().value;
     sessions.get(oldest).observer?.disconnect();
     sessions.delete(oldest);
   }
   active=s;
   const detached=s.el.parentNode!==dialog;
   if(detached)dialog.replaceChildren(s.el);
   if(!dialog.open)dialog.showModal();
   if(detached&&s.catalog&&!get(s,'map').hidden)mountLocation(s);
   get(s,'body').scrollTop=s.scroll;
   if(!s.catalog && !s.busy && !s.failed)load(s);
 }
 function validate(data,ref){
   if(data.batch!==ref.batch || data.index!==ref.index || data.summary_sha256!==ref.sha ||
      !['passed','reused'].includes(data.registered_status))throw Error('所选批次或结果已变化，请从原入口重新选择。');
 }
 function locate(s){
   const t=s.target;
   if(!Object.keys(t).length)return;
   const m='metric' in t?s.metrics.get(t.metric):available(s,s.group)[0];
   if(!m?.objects.length)throw Error('指定指标没有可用记录。');
   const obj='room' in t?m.objects.find(o=>o.id===t.room):m.objects[0];
   if(!obj)throw Error(`房间“${t.room}”没有此项记录，请核对房间编号。`);
   const grain='grain' in t?t.grain:obj.grains[0];
   if(!obj.grains.includes(grain))throw Error('该房间没有指定时间粒度的记录。');
   if('day' in t){
     if(!timed(grain)||!s.days.includes(t.day))throw Error('指定日期不在可读取的日内时段中。');
     s.day=t.day;
   }
   s.group=groups.findIndex(([,keys])=>keys.includes(m.key));
   s.picks[s.group]={metric:m.key,object_id:obj.id,grain};
   if(t.track)s.aux=t.track;
   if(obj.id!=='building')s.lastRoom=obj.id;
 }
 function controlInfo(d,room='building'){
   const c=roomControl(d,room),whole=room==='building';
   if(c?.mode!=='dual'&&c?.mode!=='legacy')return '';
   const rooms=c.mode==='dual'?d.dual_rooms:d.legacy_rooms;
   if(whole&&c.mode==='legacy'&&!rooms)return ThermalFlow.describe(c);
   if(!whole&&!rooms?.includes(room))return '';
   const count=rooms?.filter(id=>roomControl(d,id)===c).length;
   if(whole&&!count)return '';
   const where=whole?`${count} 间 · `:c===d.native_control?'本房间沿用原设置 · ':'本房间 · ';
   const note=whole&&d.native_control&&c.zones?.length?'，其余房间沿用原设置':'';
   if(c.mode==='legacy')return where+ThermalFlow.describe(c)+note;
   const target=ThermalFlow.humidityText(c.humidity);
   return `${where}双设定点 ${c.heating}–${c.cooling} ℃ · ${c.availability==='always'?'全天可用':'沿用作息'} · ${target}${note}`;
 }
 function roomControl(d,room){
   const t=d.thermal_control;
   if(room==='building'||!t?.zones?.length)return t;
   return t.zones.includes(roomName(room))?t:d.native_control;
 }
 function roomLine(s,id){
   if(!s.manualLine)s.line=s.catalog.dual_rooms?.includes(id)?(roomControl(s.catalog,id)?.cooling??27):27;
 }
 async function load(s){
   if(s.busy)return;
   s.busy=true;
   get(s,'result').innerHTML=loading('正在核对输出清单');
   try {
     const d=await api('/api/thermal/catalog',s.ref);
     validate(d,s.ref);
     s.catalog=d;
     s.metrics=new Map(d.metrics.map(m=>[m.key,m]));
     s.group=Math.max(0,groups.findIndex((_,i)=>available(s,i).length));
     const [m,day]=d.period, start=Date.UTC(2025,m-1,day);
     s.days=Array.from({length:d.days},(_,i)=>new Date(start+i*86400000).toISOString().slice(5,10));
     s.day=s.days[0];
     get(s,'heading').textContent='热湿结果 · v'+d.revision;
     get(s,'caption').textContent=`${d.city} · ${period(d)} · ${d.days} 天 · ${d.step_minutes} 分钟求解`;
     const info=controlInfo(d);
     if(info)get(s,'caption').append(document.createElement('br'),info);
     get(s,'history').innerHTML=LayerHistory.render(d);
     get(s,'source').innerHTML=sourceDetails(d);
     try{locate(s);}catch(e){
       get(s,'result').innerHTML=`<div class="tv-message tv-error" role="alert"><strong>无法定位指定读数</strong>
         <p>${esc(e.message)} 未切换到其他房间或时段。</p></div>`;
       return;
     }
     drawControls(s);
   } catch(e){
     s.failed=true;
     get(s,'result').innerHTML=failure(e,'retry-list');
   } finally {s.busy=false;}
 }
 function available(s,i){
   return groups[i][1].map(key=>s.metrics.get(key)).filter(m=>m?.objects.length);
 }
 // Keep the catalog's reserved aggregate ID separate from a zone actually called "building".
 const roomId=z=>z==='building'||z.startsWith('zone:')?'zone:'+z:z;
 const roomName=id=>id==='building'?'整栋':id.replace(/^zone:/,'');
 function roomStatus(s,m,grain,id,row=s.rooms?.get(id)){
   const obj=m.objects.find(o=>o.id===id);
   const source=obj?.sources[grain];
   if(source){
     const sum=source.formula.includes('+')||(s.group<2&&row?.systems?.length>1);
     return {state:source.derived||sum?'derived':'direct',label:source.source_label+(sum?'，分项合计':'')};
   }
   if(obj){
     const order=Object.keys(grains);
     if(order.indexOf(grain)<order.indexOf(obj.grains[0]))return {state:'coarse',label:'最细仅有'+grains[obj.grains[0]]+'记录'};
     return {state:'conflict',label:'当前粒度缺少可核对的记录'};
   }
   if(m.key==='mode'&&s.catalog.dual_rooms?.includes(id))return {state:'not_applicable',label:'双设定点，旧启停指令不适用'};
   if(s.group<2&&id!=='building'){
     if(row?.conditioning==='unconditioned'&&!row.systems?.length)
       return {state:'not_applicable',label:row.conditioning_reason||'未配空调，冷热指标不适用'};
     if(row?.conditioning==='unknown'||!row?.systems?.length)
       return {state:'conflict',label:row?.conditioning_reason||'尚未核实该房间的空调归属'};
   }
   // The drawing marks conflicting dictionary entries with null, including
   // individual components of catalog sums that have no complete source.
   const columns=({sl:['lc'],hl:['lh'],zt:['zc','zh'],ss:['sc','sh'],
     lt:['lc','lh'],st:['tc','th','sc','sh','lc','lh']})[m.key]||[m.key.toLowerCase()];
   if(columns.some(k=>Object.values(row?.series?.[k]||{}).includes(null)))
     return {state:'conflict',label:'指标的原始编号、单位或统计方式待核对'};
   return {state:'missing',label:'未保存此项或缺少合计所需的分项'};
 }
 // The verified drawing can arrive after the catalog. Only update the explanation,
 // never change a selection or start a series read on its arrival.
 function explainGap(s){
   const note=get(s,'room-gap');
   if(!note)return;
   const {metric,grain,object_id:id}=s.picks[s.group];
   const info=roomStatus(s,s.metrics.get(metric),grain,id);
   const badge=({not_applicable:'不适用',missing:'未保存',coarse:'仅较粗频率',conflict:'待核对'})[info.state];
   if(!badge)return;
   note.dataset.state=info.state;
   for(const name of ['object_id','grain']){
     const option=get(s,name).querySelector('option:disabled');
     if(option){
       option.dataset.base??=option.textContent;
       option.textContent=option.dataset.base+(name==='grain'&&info.state==='not_applicable'?'':' · '+badge);
     }
   }
   note.textContent=info.label.replace(/。+$/,'')+'。未换用其他对象。';
 }
 function mountLocation(s){
   const host=get(s,'map'),p=s.picks[s.group],m=s.metrics.get(p.metric);
   ResultLocation.mount(host,{
     state:s.map,ref:s.ref,sql:s.catalog.sql_sha256,model:s.catalog.model_sha256,
     kinds:['room'],kind:'room',object:p.object_id==='building'?'':roomName(p.object_id),
     onRows:rows=>{
       s.rooms=new Map(rows.filter(r=>r.kind==='room').map(r=>[roomId(r.id),r]));
       explainGap(s);
     },
     describe:row=>roomStatus(s,m,p.grain,roomId(row.id),row),
     frames:()=>{
       const d=s.item?.data,v=d?.points[s.item.point];
       if(!v||d.object_id!==p.object_id||d.metric!==p.metric||d.grain!==p.grain||
          d.dictionary_ids?.length!==1||d.day&&d.day!==s.day)return [];
       const [start,end]=d.day?[d.day]:v.label.split(' 至 ');
       return [{column:d.dictionary_ids[0],grain:d.grain,start,end,minute:v.end_minute}];
     },
     onSelect:({id})=>chooseObject(s,roomId(id))
   });
 }
 function chooseObject(s,id,focus){
   const pick=s.picks[s.group];
   if(!pick||id===pick.object_id)return;
   const x=s.item;
   if(x?.data&&s.follow===undefined)s.follow=x.pinned?x.data.points[x.point]:false;
   pick.object_id=id;
   if(id!=='building')s.lastRoom=id;
   drawControls(s,focus);
 }
 function sourceDetails(d){
   const selected=`${d.batch} · 序号 ${d.index}`,actual=`${d.source_batch} · 序号 ${d.source_index}`;
   const rows=[
     ['方案版本',`${d.record_id} · ${d.revision}`],['所选批次',selected],
     ['原执行批次',selected===actual?'本批次原算例':actual],
     ['地点',`${d.city} · ${d.site_id}`],['计算时段',`${period(d)} · ${d.step_minutes} 分钟求解`],
     ['结果摘要',d.summary_sha256],['原库指纹',d.sql_sha256],['模型指纹',d.model_sha256],
     ['核对结论',d.acceptance_note]
   ];
   return `<details class="tv-source"><summary>核对数据来源<span>${selected===actual?'原批次':'已复用'} · ${esc(d.summary_sha256.slice(0,12))}</span></summary>
     <dl>${rows.map(([name,value])=>`<dt>${name}</dt><dd>${esc(value)}</dd>`).join('')}</dl>
     <p>序号从 0 起。指纹采用 SHA-256。这里只读已登记的结果，沿用原签收范围。</p></details>`;
 }
 function drawControls(s,focus){
   const i=s.group,[title,keys,guide]=groups[i],list=available(s,i);
   const missing=keys.map(k=>s.metrics.get(k)).filter(m=>m && !m.objects.length);
   const absent=j=>groups[j][1].every(k=>s.metrics.get(k)?.applicable===false);
   const nav=groups.map(([name],j)=>btn('group',name+(!available(s,j).length?(absent(j)?'<small>不适用</small>':'<small>缺项</small>'):''),
     `data-group="${j}" aria-pressed="${i===j}"`)).join('');
   let fields='',gap='';
   if(list.length){
     const pick=s.picks[i] ||= {};
     const m=list.find(x=>x.key===pick.metric)||list[0];
     const id=pick.object_id||m.objects.find(x=>x.id===s.lastRoom)?.id||m.objects[0].id;
     const obj=m.objects.find(x=>x.id===id);
     const grain=pick.grain||obj?.grains[0]||'step';
     Object.assign(pick,{metric:m.key,object_id:id,grain});
     const present=obj?.grains.includes(grain);
     const grainText=g=>g==='step'?`逐步 · ${s.catalog.step_minutes} 分钟`:grains[g];
     const objectOptions=(obj?'':option(id,roomName(id),true,true))+
       m.objects.map(x=>option(x.id,x.label,x===obj)).join('');
     const grainOptions=(present?'':option(grain,grainText(grain),true,true))+
       (obj?.grains||[]).map(g=>option(g,grainText(g),g===grain)).join('');
     const field=(id,label,opts)=>`<label>${label}<select data-tv="${id}">${opts}</select></label>`;
     fields=`<div class="tv-fields${timed(grain)?' tv-with-day':''}">
       ${field('metric','指标',list.map(x=>option(x.key,x.label,x===m)).join(''))}
       ${field('object_id','对象',objectOptions)}
       ${field('grain','时间粒度',grainOptions)}
       ${timed(grain)?field('day','模拟日期',s.days.map(d=>option(d,d,d===s.day)).join('')):''}</div>`;
     if(missing.length)fields+=`<details class="tv-missing"><summary>${esc(missing.map(x=>x.label).join('、'))} 缺项</summary><p>${guide}</p></details>`;
     if(!present){
       gap=`<div class="tv-message tv-error" role="status"><h3>${esc(roomName(id))} · ${esc(m.label)}</h3>
         <p>${grainText(grain)} · <span data-tv="room-gap"></span></p>
         ${obj?obj.grains.map(g=>btn('change-grain','看'+grainText(g),`data-grain="${g}"`)).join(' '):''}</div>`;
     }else if(!obj.grains.some(g=>['step','hour','day'].includes(g)))
       fields+='<p class="tv-limits">此项只保存了汇总值，无法拆分为逐日、逐时或逐步曲线。</p>';
   }
   get(s,'controls').innerHTML=`<div class="tv-nav" role="group" aria-label="指标分类">${nav}</div>${fields}`;
   get(s,'glance').hidden=true;
   get(s,'map').hidden=!list.length;
   if(list.length)mountLocation(s);
   if(focus==='group')s.el.querySelector(`[data-group="${i}"]`).focus({preventScroll:true});
   else if(focus)get(s,focus)?.focus({preventScroll:true});
   if(!list.length||gap){
     s.item=null;
     s.observer?.disconnect();
     get(s,'source').innerHTML=sourceDetails(s.catalog);
     if(gap){
       get(s,'result').innerHTML=gap;
       explainGap(s);
       return;
     }
     if(absent(i)){
       get(s,'result').innerHTML=`<div class="tv-message tv-empty" role="status"><h3>双设定点 · 旧启停指令不适用</h3><p>${esc(missing[0].reason)}</p></div>`;
       return;
     }
     const found=missing.some(m=>m.recorded_frequencies.length);
     const reason=keys.length===1 ? (missing[0]?.recorded_frequencies.includes('Zone Timestep')
       ? missing[0].reason : '') : found?'原库中的频率、对象或分项不足以读取此项。':'这份计算结果没有保存所需的输出。';
     get(s,'result').innerHTML=`<div class="tv-message tv-empty" role="status"><h3>${title}暂无可用读数</h3>
       <p>${esc(reason)}${guide}</p><p>展开下方“核对数据来源”可查看本次读取的批次和原库。</p></div>`;
     return;
   }
   read(s);
 }
 function read(s,retry=false){
   const p=s.picks[s.group],params={...s.ref,...p,day:timed(p.grain)?s.day:''};
   const key=JSON.stringify(params);
   let item=retry?null:s.cache.get(key);
   if(!item){
     item={point:0,pinned:false};
     api('/api/thermal/series',params).then(d=>{
       validate(d,s.ref);
       if(['source_batch','source_index','sql_sha256','model_sha256'].some(k=>d[k]!==s.catalog[k]) ||
          ['metric','object_id','grain','day'].some(k=>d[k]!==params[k]))
         throw Error('读数与所选对象、时间或原库不符，请核对来源。');
       if(!d.points?.length || d.points.some(r=>!Number.isFinite(r.value)))throw Error('所选读数有缺失，未补零。');
       if(d.linked)item.columns=linkedChannels(d);
       if(s.target.end!=null && s.target.day===d.day && s.target.metric===d.metric &&
           s.target.room===d.object_id && s.target.grain===d.grain){
         const i=d.points.findIndex(v=>v.end_minute===s.target.end);
         if(i<0)throw Error('原时段与固定的时间不一致，请重新核对。');
         item.point=i;item.pinned=true;
       }
       item.data=d;
     }).catch(e=>{item.error=e;}).finally(()=>{if(s.item===item)render(s,item);});
   }
   s.cache.delete(key);
   s.cache.set(key,item);
   if(s.cache.size>16)s.cache.delete(s.cache.keys().next().value);
   s.item=item;
   ResultLocation.sync(get(s,'map'));
   render(s,item);
 }
 function change(s,target){
   const id=target.dataset.tv,value=target.value;
   if(id==='point')return mark(s,+value,true);
   if(['line','window','aux'].includes(id)){
     if(id==='line' && (!value.trim()||!Number.isFinite(+value*1e6)||+value< -273.15)){
       target.value=s.line;
       return;
     }
     if(id==='line')s.manualLine=true;
     s[id]=id==='aux'?value:+value;
     if(id==='aux')s.item.aux=value;
     return review(s);
   }
   if(id==='object_id')return chooseObject(s,value,id);
   if(id==='day')s.day=value;
   else if(id==='metric'||id==='grain')s.picks[s.group][id]=value;
   else return;
   s.follow=undefined;
   drawControls(s,id);
 }
 function click(s,e){
   const b=e.target.closest('button[data-tv]');
   if(!b)return;
   const action=b.dataset.tv;
   if(action==='close')return close();
   if(action==='retry-list')return load(s);
   if(action==='retry')return read(s,true);
   if(action==='change-grain')return change(s,{dataset:{tv:'grain'},value:b.dataset.grain});
   if(action==='group'){
     if(s.group===+b.dataset.group)return;
     s.follow=undefined;
     s.group=+b.dataset.group;
     return drawControls(s,'group');
   }
   const x=s.item;
   if(!x?.data)return;
   if(action==='pin')mark(s,x.point,!x.pinned);
   if(action==='prev' || action==='next')mark(s,x.point+(action==='prev'?-1:1),true);
   if(action==='peak')mark(s,x.peak,true);
   if(action==='line-preset'){s.manualLine=true;s.line=+b.dataset.line;get(s,'line').value=s.line;review(s);}
   if(action==='copy')copyReading(s,x);
   if(action==='csv')exportCsv(s,x.data);
 }

 // Each comparison starts at local midnight. Never divide a native interval.
 function total(a){
   let sum=0,carry=0;
   for(const v of a){
     const next=sum+v;
     carry+=Math.abs(sum)>=Math.abs(v)?(sum-next)+v:(v-next)+sum;
     sum=next;
   }
   return sum+carry;
 }
 function grouped(values,count){
   if(count===1)return values;
   const out=[];
   for(let i=0;i<values.length;i+=count)out.push(total(values.slice(i,i+count))/count);
   return out;
 }
 function measure(values,minutes,line){
   const above=values.filter(t=>t-line>8*Number.EPSILON*Math.max(1,Math.abs(t),Math.abs(line)));
   return [above.length*minutes,total(above.map(t=>t-line))*minutes/60,Math.max(...values)];
 }
 function linkedChannels(d){
   const {fields,minutes}=d.linked,width=d.points[0].end_minute/minutes;
   if(!Number.isInteger(width) || !fields.T || d.points.length*width*minutes!==1440)
     throw Error('联动时段与当前室温不一致。');
   const columns={};
   for(const [key,f] of Object.entries(fields)){
     if(f.values.length*minutes!==1440 || f.values.some(v=>!Number.isFinite(v)))
       throw Error('同刻读数有缺失，未补零。');
     if(key==='T')continue;
     if(key==='mode' && width>1){
       // Report a mixed bin explicitly. An average of state codes is not an action.
       columns[key]=d.points.map((_,i)=>{
         const states=f.values.slice(i*width,(i+1)*width);
         return states.every(v=>v===states[0])?states[0]:null;
       });
     }else columns[key]=grouped(f.values,width);
   }
   return columns;
 }
 const linkValue=(key,n)=>key==='mode'?(n===null?'多种指令':modes[n]):num(n);
 function linkPanel(s,x){
   const {fields,minutes,missing}=x.data.linked;
   const order=['odbt','RH','W','mode','zh','zc','sh','sc','hl','sl'];
   const keys=order.filter(k=>fields[k]);
   const tracks=keys.filter(k=>k!=='mode'||x.data.points[0].end_minute===minutes);
   const bins=[15,30,60,120].filter(n=>n>minutes && n%minutes===0);
   roomLine(s,x.data.object_id);
   if(!bins.includes(s.window))s.window=bins.includes(30)?30:bins[0];
   s.aux??=tracks.includes('RH')?'RH':tracks.includes('zc')?'zc':tracks[0]||'';
   x.aux=tracks.includes(s.aux)?s.aux:'';
   const absentTrack=s.aux&&!x.aux?option(s.aux,(s.metrics.get(s.aux)?.label||'室外干球温度')+' · 当前不可用',true,true):'';
   const track=tracks.length||absentTrack?`<label>同刻曲线<select data-tv="aux">${absentTrack}${option('','仅看室温',!s.aux)}${tracks.map(k=>option(k,fields[k].label,s.aux===k)).join('')}</select></label>`:'';
   const controls=`<div class="tv-review-controls"><label>评价线 <input type="number" step="any" data-tv="line" value="${s.line}" aria-label="超温评价线（摄氏度）"> °C</label>
     <div>${[26,27,28].map(t=>btn('line-preset',t+'°',`data-line="${t}"`)).join('')}</div>${track}</div>`;
   const readings=keys.length?`<div class="tv-sync">${keys.map(k=>`<div><span>${esc(fields[k].label)}</span>
     <div><b data-channel="${k}"></b> <small>${esc(fields[k].unit)}</small></div></div>`).join('')}</div>`:'';
   const absent=Object.keys(missing);
   const issues=absent.length?`<details class="tv-missing"><summary>缺少 ${absent.length} 项同频记录，查看原因</summary>
     ${absent.map(k=>`<p>${esc(s.metrics.get(k)?.label||'室外干球温度')} · ${esc(missing[k])}</p>`).join('')}</details>`:'';
   const table=`<div class="tv-eval"><div class="tv-eval-title"><h3>当日超温评价</h3>
     <label>先取均温 <select data-tv="window">${bins.map(n=>option(n,n+' 分钟',n===s.window)).join('')}</select></label></div>
     <div class="tv-eval-grid" data-tv="stats"></div>
     <p>从 00:00 分组。区间均温高于评价线才计入整段，忽略浮点尾差。度时按超出温差乘时长累计。分组不改变求解步长。</p></div>`;
   return {controls,readings:readings+issues,table};
 }
 function review(s){
   const x=s.item,l=x.data.linked,raw=l.fields.T.values;
   const a=measure(raw,l.minutes,s.line),b=measure(grouped(raw,s.window/l.minutes),s.window,s.line);
   const diff=b.map((v,i)=>v-a[i]);
   if(Math.abs(diff[2])<=8*Number.EPSILON*Math.max(1,Math.abs(a[2]),Math.abs(b[2])))diff[2]=0;
   x.stats=[a,b,diff];
   const row=(label,values,signed=false)=>`<span>${label}</span>${values.map(v=>`<b>${signed&&v>0?'+':''}${num(v)}</b>`).join('')}`;
   get(s,'stats').innerHTML=`<span>高于 ${s.line} °C</span><span>时长 (min)</span><span>度时 (°C·h)</span><span>峰值 (°C)</span>`+
     row(`原记录 ${l.minutes} 分钟`,a)+row(`先均温 ${s.window} 分钟`,b)+row('均温后减原值',diff,true);
   for(const b of s.el.querySelectorAll('[data-line]'))b.setAttribute('aria-pressed',String(+b.dataset.line===s.line));
   const graph=get(s,'graph');
   if(graph.clientWidth)plot(s,graph,x);
 }
 function linkSnapshot(s,x){
   const d=x.data,p=d.points[x.point],f=d.linked?.fields;
   const lines=[`请核对以下工作台原结果。仅按已存证据分析，缺项不要补零。`,
     `${d.city} · ${d.site_id} · ${d.record_id} 版本 ${d.revision} · ${period(d)} · 求解 ${d.step_minutes} 分钟`,
     controlInfo(s.catalog,d.object_id),
     `对象 ${d.object_id}，${d.day||''} ${interval(p)}，模拟当地时间，序列索引 ${x.point}（从 0 起）。`,
     `${s.metrics.get(d.metric).label} ${p.value} ${d.unit}，${d.source_label}，原变量编号 ${d.dictionary_ids.join(',')}。`];
   if(f){
     for(const [k,col] of Object.entries(x.columns)){
       const v=col[x.point];
       lines.push(`${f[k].label} ${k==='mode'?linkValue(k,v):v} ${f[k].unit}，变量 ${f[k].dictionary_ids.join(',')}。`);
     }
     for(const [key,why] of Object.entries(d.linked.missing))
       lines.push(`缺项 · ${s.metrics.get(key)?.label||'室外干球温度'} · ${why}`);
     lines.push(d.linked.note,`当日按未舍入均温高于 ${s.line} °C 统计，忽略浮点尾差，00:00 对齐。以下依次为分钟、°C·h、峰值 °C。`,
       `原记录 ${d.linked.minutes} 分钟 · ${x.stats[0].join(' / ')}`,
       `先取 ${s.window} 分钟均温 · ${x.stats[1].join(' / ')}`);
   }else lines.push(d.note);
   lines.push(`所查 ${d.batch} / ${d.index}，原执行 ${d.source_batch} / ${d.source_index}（序号从 0 起）。`,
     `结果摘要 SHA-256 ${d.summary_sha256}`,`SQL SHA-256 ${d.sql_sha256}`,`模型 SHA-256 ${d.model_sha256}`,
     LayerHistory.text(s.catalog),d.acceptance_note,d.warning,`复读 POST /api/thermal/series ${JSON.stringify({...s.ref,metric:d.metric,object_id:d.object_id,grain:d.grain,day:d.day})}`);
   return lines.filter(Boolean).join('\n');
 }
 async function copyReading(s,x){
   const text=linkSnapshot(s,x);
   try{
     await navigator.clipboard.writeText(text);
     if(x!==s.item)return;
     const b=get(s,'copy');
     b.textContent='已复制';
     setTimeout(()=>{b.textContent='复制给 AI';},2000);
   }catch{
     if(x!==s.item)return;
     const out=get(s,'fallback');
     out.hidden=false;
     const field=out.querySelector('textarea');
     field.value=text;field.focus();field.select();
   }
 }

 function render(s,x){
   s.observer?.disconnect();
   const box=get(s,'result'),d=x.data;
   if(!d){
     get(s,'source').innerHTML=sourceDetails(s.catalog);
     box.innerHTML=x.error?failure(x.error,'retry'):loading('正在读取并核对原库');
     return;
   }
   // A fixed reading tracks its actual interval across rooms, even while an earlier room is loading.
   if(s.follow!==undefined){
     const a=s.follow;
     if(a){
       const point=d.points.findIndex(b=>a.label===b.label&&a.start_minute===b.start_minute&&a.end_minute===b.end_minute);
       if(point<0){
         get(s,'source').innerHTML=sourceDetails(s.catalog);
         box.innerHTML=failure('所选房间没有相同的时间区间，未切换读数。','retry');
         return;
       }
       x.point=point;
     }
     x.pinned=!!a;
     s.follow=undefined;
   }
   const m=s.metrics.get(d.metric), obj=m.objects.find(o=>o.id===d.object_id);
   const n=d.points.length,values=d.points.map(p=>p.value);
   const panel=d.linked?linkPanel(s,x):null;
   x.peak=values.indexOf(Math.max(...values));
   const unit=`<small>${esc(d.unit)}</small>`;
   let summary='';
   if(n>1 && d.metric!=='mode'){
     if(d.unit==='kWh')summary=`<span>${d.day?'本日':'全期'}合计 <b>${num(values.reduce((a,b)=>a+b,0))}</b> ${unit}</span>`;
     summary+=btn('peak',`定位最高值 <b>${num(values[x.peak])}</b> ${unit}`);
   }
   const controls=n>1?`${panel?.controls||''}<div class="tv-graph" data-tv="graph"></div>
     <div class="tv-tools"><div class="tv-locate">${btn('prev','‹','aria-label="上一个读数"')}
       <select data-tv="point" aria-label="定位读数">${d.points.map((p,i)=>option(i,interval(p),i===x.point)).join('')}</select>
       ${btn('next','›','aria-label="下一个读数"')}</div>
       ${btn('pin','固定读数')}<span class="tv-hint" data-tv="hint"></span></div>`:'';
   const formula=d.formula.split(' + ').map(k=>s.metrics.get(k)?.label||({qh:'送风总热量',qc:'送风总冷量'})[k]||k).join(' ＋ ');
   box.innerHTML=`<div class="tv-report${n===1?' tv-single':''}">
     <div class="tv-caption"><span>${esc(obj.label)} · ${esc(m.label)}</span><span>${esc(d.source_label)} · ${n} 条</span></div>
     <div class="tv-read"><div><span data-tv="when"></span><strong data-tv="value"></strong> ${unit}</div>
       <div class="tv-totals">${summary}</div></div>${controls}${panel?.readings||''}</div>
     ${panel?.table||''}
     ${d.warning?`<p role="alert" class="tv-error">${esc(d.warning)}</p>`:''}
     <div class="tv-foot"><p>${esc(d.linked?.note||d.note)}</p><div>${btn('copy','复制给 AI')} ${btn('csv','导出当前 CSV')}</div></div>
     <label data-tv="fallback" hidden>浏览器未允许自动复制，请按 Ctrl+C 复制所选资料。<textarea rows="6" readonly></textarea></label>`;
   get(s,'source').innerHTML=sourceDetails(d);
   const list=get(s,'source').querySelector('dl');
   list.insertAdjacentHTML('beforeend',`<dt>取值口径</dt><dd>${esc(formula)} · ${esc(d.frequency)}</dd>
     <dt>变量编号</dt><dd>${esc(d.dictionary_ids.join('、'))}</dd>
     ${d.check_ids?`<dt>交叉核对</dt><dd>${esc(d.check_ids.join('、'))}</dd>`:''}`);
   if(d.linked){
     list.insertAdjacentHTML('beforeend',`<dt>同刻变量</dt><dd>${Object.values(d.linked.fields)
       .map(f=>esc(f.label)+' '+esc(f.dictionary_ids.join('、'))).join(' · ')}</dd>`);
     review(s);
   }
   if(n>1){
     const graph=get(s,'graph');
     const redraw=()=>{if(s.item===x && graph.clientWidth)plot(s,graph,x);};
     s.observer=new ResizeObserver(redraw);
     s.observer.observe(graph);
     if(!d.linked)redraw();
   }
   mark(s,x.point,x.pinned);
 }
 function mark(s,index,fixed){
   const x=s.item,d=x.data,last=d.points.length-1;
   const i=x.point=Math.max(0,Math.min(last,index)),p=d.points[i];
   ResultLocation.sync(get(s,'map'));
   x.pinned=fixed;
   const when=(d.day?d.day+' · ':'')+interval(p),value=show(d,p.value);
   get(s,'when').textContent=when;
   get(s,'value').textContent=value;
   const glance=get(s,'glance');
   glance.hidden=false;
   glance.firstElementChild.textContent=roomName(d.object_id)+' · '+when;
   glance.lastElementChild.textContent=value+' '+d.unit;
   if(d.linked){
     for(const el of s.el.querySelectorAll('[data-channel]')){
       const k=el.dataset.channel;
       el.textContent=linkValue(k,x.columns[k][i]);
     }
     const inline=get(s,'aux-value');
     if(inline)inline.textContent=linkValue(x.aux,x.columns[x.aux][i]);
   }
   if(!last)return;
   get(s,'prev').disabled=i===0;
   get(s,'next').disabled=i===last;
   get(s,'point').value=String(i);
   get(s,'pin').textContent=fixed?'恢复跟随':'固定读数';
   get(s,'pin').setAttribute('aria-pressed',String(fixed));
   get(s,'hint').textContent=fixed?'已固定，再点图表解除。':'移动查看，点击固定。';
   if(!x.xy)return;
   const [cx,cy]=x.xy[i];
   const cursor=get(s,'cursor');
   cursor?.setAttribute('transform',`translate(${cx} 0)`);
   cursor?.querySelector('circle').setAttribute('cy',cy);
   if(x.auxY)cursor?.querySelector('.tv-second')?.setAttribute('cy',x.auxY[i]);
   get(s,'graph').querySelector('svg')?.setAttribute('aria-label',
     `${when}，${value} ${d.unit}。方向键定位，回车切换固定。`);
 }
 function plot(s,graph,x){
   const d=x.data,ps=d.points,n=ps.length,mode=d.metric==='mode',energy=d.unit==='kWh';
   const values=ps.map(p=>p.value),extent=d.linked?[...values,s.line]:values;
   const hi=Math.max(...extent),lo=Math.min(...extent);
   const deltaY=hi-lo,margin=deltaY?Math.max(deltaY*.04,energy?0:.001):Math.max(Math.abs(hi)*.05,.1);
   const base=energy?0:lo-margin,cap=hi+margin,rough=(cap-base)/4;
   const magnitude=10**Math.floor(Math.log10(rough));
   const jump=magnitude*([1,1.5,2,2.5,3,4,5,6,8,10].find(k=>k*magnitude>=rough)||10);
   const start=Math.floor(base/jump),end=Math.ceil(cap/jump);
   const ticks=mode?[0,1,2]:Array.from({length:end-start+1},(_,i)=>Number(((start+i)*jump).toPrecision(12)));
   const low=ticks[0],high=ticks.at(-1),names=ticks.map(v=>mode?modes[v]:num(v));
   const aux=d.linked && x.aux?x.columns[x.aux]:null;
   const w=graph.clientWidth,h=d.linked?(w<480?160:180):(w<480?192:228),L=14+Math.max(4,...names.map(t=>t.length))*7.4,R=w-17;
   if(R<=L)return;
   const top=14,bottom=h-29,delta=(R-L)/n;
   const Y=v=>bottom-(v-low)/(high-low)*(bottom-top);
   x.xy=values.map((v,i)=>[L+(i+.5)*delta,Y(v)]);
   const grid=ticks.map((v,i)=>`<path class="tv-grid" d="M${L} ${Y(v)}H${R}"/><text x="${L-10}" y="${Y(v)+4}" text-anchor="end">${esc(names[i])}</text>`).join('');
   const full=h+(aux?100:0),floor=full-29;
   let auxiliary='';
   x.auxY=null;
   if(aux){
     const isMode=x.aux==='mode',meta=d.linked.fields[x.aux];
     const min=isMode||meta.unit==='kW'?0:Math.min(...aux),max=isMode?2:Math.max(...aux);
     const at=v=>max===min?floor-32:floor-(v-min)/(max-min)*61;
     x.auxY=aux.map(at);
     const path=isMode||meta.unit==='kW'?`M${L} ${x.auxY[0]}`+x.auxY.map((y,i)=>`V${y}H${L+(i+1)*delta}`).join(''):
       'M'+x.auxY.map((y,i)=>x.xy[i][0]+' '+y).join('L');
     const bars=(isMode?[0,1,2]:[...new Set([min,max])]).map(v=>`<path class="tv-grid" d="M${L} ${at(v)}H${R}"/>
       <text x="${L-9}" y="${at(v)+4}" text-anchor="end">${isMode?modes[v]:num(+v.toPrecision(3))}</text>`).join('');
     auxiliary=`${bars}<text x="${L}" y="${floor-74}">${esc(meta.label)} <tspan data-tv="aux-value"></tspan> ${esc(meta.unit)}</text>
       <path class="tv-line tv-extra-line" d="${path}"/>`;
   }
   let ticksX='';
   if(timed(d.grain)){
     const k=w<480?4:6;
     for(let i=0;i<=k;i++)ticksX+=`<text x="${L+(R-L)*i/k}" y="${full-5}" text-anchor="middle">${clock(i*1440/k)}</text>`;
   }else{
     const k=Math.min(n,Math.max(2,Math.floor((R-L)/56)));
     for(let j=0;j<k;j++){
       const i=Math.round(j*(n-1)/(k-1)),label=ps[i].label;
       ticksX+=`<text x="${x.xy[i][0]}" y="${h-5}" text-anchor="middle">${esc(d.grain==='month'?label.slice(0,2)+'月':label)}</text>`;
     }
   }
   let trace;
   if(energy && n<=16){
     const width=Math.min(delta*.55,66);
     trace=x.xy.map(([a,b])=>`<rect class="tv-bar" x="${a-width/2}" y="${b}" width="${width}" height="${bottom-b}" rx="3"/>`).join('');
   }else{
     const path=(mode||energy)?`M${L} ${x.xy[0][1]}`+x.xy.map(([,b],i)=>`V${b}H${L+(i+1)*delta}`).join(''):
       'M'+x.xy.map(p=>p.join(' ')).join('L');
     const first=energy?L:x.xy[0][0];
     trace=(!mode?`<path class="tv-area" d="${path}V${bottom}H${first}Z"/>`:'')+`<path class="tv-line" d="${path}"/>`;
   }
   const focused=graph.contains(document.activeElement);
   graph.innerHTML=`<svg viewBox="0 0 ${w} ${full}" role="button" tabindex="0">
     ${grid}${ticksX}${trace}${auxiliary}
     ${d.linked?`<path class="tv-limit-line" d="M${L} ${Y(s.line)}H${R}"/>`:''}
     <g data-tv="cursor"><path d="M0 ${top}V${floor}"/><circle cx="0" r="5"/>
       ${aux?'<circle class="tv-second" cx="0" r="4"/>':''}</g></svg>`;
   const svg=graph.firstElementChild;
   const point=e=>Math.floor(((e.clientX-svg.getBoundingClientRect().left)*w/svg.getBoundingClientRect().width-L)/delta);
   svg.onpointermove=e=>{if(!x.pinned && e.pointerType==='mouse')mark(s,point(e),false);};
   svg.onclick=e=>mark(s,x.pinned||!e.detail?x.point:point(e),!x.pinned);
   svg.onkeydown=e=>{
     const keys={ArrowLeft:x.point-1,ArrowRight:x.point+1,Home:0,End:n-1};
     if(Object.hasOwn(keys,e.key)){e.preventDefault();mark(s,keys[e.key],true);}
     if(e.key==='Enter'||e.key===' '){e.preventDefault();if(!e.repeat)mark(s,x.point,!x.pinned);}
   };
   if(focused)svg.focus({preventScroll:true});
   mark(s,x.point,x.pinned);
 }
 function exportCsv(s,d){
   const m=s.metrics.get(d.metric),obj=m.objects.find(o=>o.id===d.object_id);
   const scope=[d.city,d.record_id,d.revision,d.batch,d.index,d.source_batch,d.source_index,d.summary_sha256,
     d.sql_sha256,d.model_sha256,period(d),d.step_minutes,d.source_label,d.dictionary_ids.join('|'),d.acceptance_note,[d.warning,LayerHistory.text(s.catalog)].filter(Boolean).join(' ')];
   const rows=[['模拟日期','时段','对象','指标','数值','单位','控制指令','地点','方案','版本','批次','序号','原执行批次','原序号',
     '摘要 SHA-256','原库 SHA-256','模型 SHA-256','计算期','求解步长（分钟）','读数来源','变量编号','核对结论','提示']];
   const pairs=Object.entries(s.item.columns||{});
   for(const [key] of pairs){
     const col=d.linked.fields[key];
     rows[0].push(`${col.label} ${col.unit}（变量 ${col.dictionary_ids.join('|')}）`);
   }
   const info=controlInfo(s.catalog,d.object_id);
   if(info)rows[0].push('温控与湿度目标');
   d.points.forEach((p,i)=>rows.push([d.day||p.label,interval(p),obj.label,m.label,p.value,d.unit,
     d.metric==='mode'?modes[p.value]:'',...scope,...pairs.map(([k,col])=>k==='mode'?linkValue(k,col[i]):col[i]),...(info?[info]:[])]));
   downloadResultCsv([d.city,obj.label,m.label,d.day||grains[d.grain],d.summary_sha256.slice(0,8)].join('-')+'.csv',rows);
 }
 window.ThermalView=Object.freeze({open});
})();
