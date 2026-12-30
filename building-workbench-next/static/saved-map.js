'use strict';
/* Use the frozen model bound to this result, never the currently edited plan. */
SavedStudy.register('map', t=>{
 const {e,choice,btn,freq,rates}=t;
 const labels={room:'房间',wall:'外墙',roof:'屋面'};
 const names={air:'相邻房间室温',lc:'送风除湿潜热',lh:'送风加湿潜热'};
 const title=(d,key)=>names[key]||d.fields[key]||key;
 const fields=kind=>kind==='room'?['t','rh','w','zc','zh','sc','lc','tc','sh','lh','th']:['inside','outside','inward','air'];
 const name=r=>labels[r.kind]+' '+r.id+(r.kind==='room'?'':' · '+(r.zone||'相邻房间待核对'));
 const sourceKey=f=>({kind:f.kind,object:f.id,metric:f.metric,rate:f.rate,date:f.date,...(f.values?{shade:'value'}:{})});
 const options=get=>({kind:get('kind'),object:get('object'),metric:get('metric'),rate:get('rate'),date:get('date'),point:get('point'),shade:get('shade')});
 const row=(st)=>st.data.rows.find(r=>r.kind===st.f.kind&&r.id===st.f.id);
 const richSelect=CSS.supports('appearance','base-select')&&CSS.supports('selector(select::picker(select))');
 const usesSystem=(r,k)=>r.kind==='room'&&!['t','rh','w'].includes(k);
 const sourceObject=(r,k)=>k==='air'?r.zone:usesSystem(r,k)?r.systems?.[0]:r.id;
 const conflict=reason=>({state:'conflict',label:'待核对',reason});
 // One lookup drives the floor plan, metric menu, gap explanation and actual column request.
 // No value reads just to open the picker. A null column is ambiguous, not absent.
 function match(st,r,k){
   const {f:{rate,date},data:{source:d,failed}}=st;
   if(!r)return {state:'none',label:''};
   if(k==='air'&&!r.zone)return conflict('没有核实这处表面对应的房间。');
   if(usesSystem(r,k)){
     const gap=RoomState.systemGap(r);
     if(gap)return gap;
   }
   const series=r.series[k]||{};
   const ambiguous=()=>conflict('原记录有重复或统计口径不一致，无法确定应使用哪一条。');
   if(series[rate]===null)return ambiguous();
   const available=rates.filter(q=>Number.isSafeInteger(series[q])&&series[q]>0);
   const finer=available.filter(q=>rates.indexOf(q)<rates.indexOf(rate));
   const nativeDaily=(k==='zc'||k==='zh')&&rates.indexOf(rate)>=2&&d.sensible_rollup_allowed===false;
   const saved=available.includes(rate)?rate:finer.find(q=>!nativeDaily||rates.indexOf(q)>=2);
   if(saved){
     const column=series[saved],key=JSON.stringify([column,rate,date]);
     if(failed.has(key))return {state:'conflict',label:'需重试',column,saved,key,
       reason:st.data.problems?.get(key)||'读取时没有核实这条记录，请重试。'};
     return {state:saved===rate?'direct':'derived',label:saved===rate?'已保存':'可汇总',saved,column,key};
   }
   if(finer.length)return conflict('这份结果需核对原生逐日冷热量，不能用逐步或逐时值代替。');
   if(rates.some(q=>series[q]===null))return ambiguous();
   if(available.length){
     const labels=available.map(q=>freq(q,d.step_minutes));
     return {state:'coarse',label:labels.length>2?'最细'+labels[0]:'仅'+labels.join('、'),
       reason:'只保存了'+labels.join('、')+'记录，无法还原'+freq(rate,d.step_minutes)+'的变化。'};
   }
   return {state:'missing',label:'未保存',reason:r.kind==='room'?
     (usesSystem(r,k)?'本房间配有空调，但本次没有保存':'本次没有保存这间房的')+title(d,k)+'记录。没有读数，不能按 0 计。':'本批次没有保存这个对象的该项记录。'};
 }
 const {modelRows,floors}=ResultLocation;
 // A cross-view link is possible only if this viewer resolves the very same
 // original column and interval. Never prefer a merely similar room, other
 // reporting frequency, or combined supply metric over the one on screen.
 function distribution(d,r,frame){
   const rate=frame.rate||({step:rates[0],hour:rates[1],day:rates[2],month:rates[3],year:rates[4]})[frame.grain];
   if(!rates.includes(rate)||!Number.isSafeInteger(frame.column)||!d.calendar.includes(frame.start))return;
   const date=rates.indexOf(rate)<2?frame.start:'';
   const f={kind:r.kind,id:r.id,rate,date,values:true};
   const probe={data:{source:d,failed:new Set()},f};
   const choices=fields(r.kind).filter(k=>match(probe,r,k).column===frame.column);
   if(choices.length!==1)return;
   f.metric=choices[0];
   const time=SavedField.clock(d,f),minutes=frame.minute??1440;
   let point;
   if(date)point=minutes/time.at(0)[3]-1;
   else for(let i=0;i<time.n;i++){if(time.at(i)[0]===frame.start){point=i;break;}}
   if(!Number.isInteger(point)||point<0||point>=time.n)return;
   const [first,last,end]=time.at(point);
   if(first!==frame.start||last!==(frame.end||first)||end!==minutes)return;
   return {href:t.link('map',{batch:d.batch,index:d.index,sha:d.summary_sha256},{...sourceKey(f),point}),
     title:r.id+' · '+title(d,f.metric)+' · '+time.label(point),name:title(d,f.metric)};
 }
 function init(st){
   const {source:d,rows}=st.data,o=st.opts;
   const kind=Object.hasOwn(labels,o.kind)?o.kind:'room';
   const s=rows.find(r=>r.kind===kind&&r.id===o.object);
   // Start at the finest saved frequency on the model, including surface-only
   // probes. Keep the frequency pinned across object changes and direct links.
   const initial=!o.kind&&!o.object&&!o.metric&&!o.date&&!o.point&&!o.rate&&
     rates.find(rate=>rows.some(r=>Object.values(r.series).some(columns=>columns[rate]>0)));
   const f=st.f={kind,id:o.object||'',metric:o.metric||fields(kind)[0],rate:o.rate||initial||rates[0],date:o.date||'',
     floor:s?.floor??floors(rows,kind)[0],plot:{},pin:/^\d+$/.test(o.point||'')?Number(o.point):null,values:o.shade==='value'};
   if(kind!==o.kind&&o.kind||!fields(kind).includes(f.metric)||!rates.includes(f.rate)||f.date&&(!d.calendar.includes(f.date)||rates.indexOf(f.rate)>2)){
     f.problem='链接中的对象类型、指标、频率或日期不适用于本批次。请重新选择，未读取其他数据。';
   }
 }
 function mapPane(st){
   const {f,data:{rows,source:d}}=st,g=d.geometry,levels=floors(rows,f.kind);
   const all=rows.filter(r=>r.kind===f.kind);
   const shown=all.filter(r=>r.shape&&r.floor===f.floor),floor=g.floors.find(x=>x.id===f.floor);
   const tabs=Object.entries(labels).map(([kind,label])=>btn('map-kind',label+' '+rows.filter(r=>r.kind===kind).length,
     `data-kind="${kind}" aria-pressed="${kind===f.kind}"`)).join('');
   const nums=all.map(r=>choice(r.id,(r.shape?(r.floor+1)+' 层':'未定位')+' · '+r.id+(f.kind==='room'?'':' · '+(r.zone||'相邻房间待核对')+(r.shape?.direction?' · '+r.shape.direction:'')),f.id)).join('');
   const unlocated=all.length-all.filter(r=>r.shape).length;
   return `<section class="sx-board${f.values?' sf-values':''}">
     <div class="sf-switch" role="group" aria-label="平面图填色方式">
       ${btn('map-style','保存情况','data-view="saved" aria-pressed="'+!f.values+'"')}
       ${btn('map-style','数值分布','data-view="value" aria-pressed="'+f.values+'"')}
     </div>
     <div class="sx-row"><div class="sx-actions">${tabs}</div>
       ${levels.length?`<label class="sx-level"><select aria-label="楼层" data-sx="map-level">${levels.map(i=>choice(i,(i+1)+' 层',f.floor)).join('')}</select></label>`:''}
     </div>
     ${f.values?SavedField.fieldHeader():''}
     ${f.values&&f.kind==='room'?'<div class="room-total" hidden></div>':''}
     <div class="sx-plane">${ThermalMap.plan(g,floor,f.kind,shown,{compact:f.values,values:f.values,result:true})}</div>
     ${f.kind==='room'?'<div class="room-key" hidden></div><div class="room-note sx-phone-gap" hidden></div>':''}
     ${f.values?SavedField.fieldFooter():''}
     <div class="sx-map-key"${f.kind==='room'?' hidden':''}><span data-state="direct">已保存</span><span data-state="derived">可汇总</span><span data-state="coarse">仅较粗频率</span><span data-state="missing">未保存</span><span data-state="conflict" hidden>待核对</span><span data-state="chosen">选中</span></div>
     <label class="sx-picker"><span>按编号查</span><select data-sx="map-object">${row(st)?'':'<option value="">请选择'+labels[f.kind]+'</option>'}${nums}</select></label>
     ${f.values?'':'<p class="sx-footnote">颜色表示记录情况。切到「数值分布」，可看同一时段各处的读数。</p>'}
     ${unlocated?`<p class="sx-footnote">${unlocated} 个对象未能定位，可按编号查看。</p>`:''}
     ${g.warnings?.length?`<details><summary>平面图说明</summary>${g.warnings.map(x=>'<p>'+e(x)+'</p>').join('')}</details>`:''}
   </section>`;
 }
 function controls(st){
   const {f,data:{source:d}}=st,r=row(st),surface=f.kind!=='room';
   const dateOk=rates.indexOf(f.rate)<3;
   const rateOptions=rates.map(rate=>choice(rate,freq(rate,d.step_minutes),f.rate)).join('');
   return `<div class="sx-target">
     <div class="sx-row"><h3>${e(r?name(r):'在图上选择'+labels[f.kind])}${r&&!surface?'<span class="room-type">'+e(st.sel.mode==='natural'?'自然室温':RoomState.roomLabel(r))+'</span>':''}</h3>
     ${r&&surface&&r.zone?btn('to-room','看相邻房间'):''}</div>
     <div class="sx-map-form">
       <label class="sx-map-measure"><span>指标 <small id="sx-map-summary" aria-live="polite" class="sx-map-count"></small></span>
         <select data-sx="map-metric" aria-label="指标" aria-describedby="sx-map-summary"></select></label>
       <label>查看频率<select data-sx="map-rate">${rateOptions}</select></label>
       <label>日期<select data-sx="map-date" ${dateOk?'':'disabled'}>${choice('','全部 '+d.calendar.length+' 天',f.date)}
        ${dateOk?d.calendar.map(dt=>choice(dt,dt,f.date)).join(''):''}</select></label>
     </div></div>`;
 }
 function availability(st,el){
   const {f,data:{source:d,rows}}=st,r=row(st),select=el.querySelector('[data-sx="map-metric"]');
   const options=fields(f.kind).map(k=>({k,metric:title(d,k),...match(st,r,k)}));
   const count=options.filter(x=>x.state==='direct'||x.state==='derived').length;
   const summary=el.querySelector('.sx-map-count');
   summary.textContent=r?'可查 '+count+' / '+options.length+' 项':'';
   const rich=r&&richSelect;
   select.dataset.state=options.find(x=>x.k===f.metric)?.state||'none';
   select.innerHTML=(rich?'<button type="button"><selectedcontent></selectedcontent></button>':'')+
     options.map(x=>{
       const text=rich?`<span class="sx-measure-name">${e(x.metric)}</span> <span class="sx-measure-tag">${e(x.label)}</span>`:
         e(x.metric+(x.label?' · '+x.label:''));
       return `<option value="${e(x.k)}" data-state="${x.state}"${x.k===f.metric?' selected':''}>${text}</option>`;
     }).join('');
   const level=new Map(rows.filter(a=>a.kind===f.kind&&a.floor===f.floor).map(a=>[a.id,a]));
   const states=[];
   let conflictShown=false;
   el.querySelectorAll('.sx-plane [data-tm-object]').forEach(node=>{
     const s=level.get(node.dataset.tmObject),signal=match(st,s,f.metric);
     node.dataset.availability=signal.state;
     if(signal.state==='conflict')conflictShown=true;
     node.setAttribute('aria-pressed',String(s===r));
     node.dataset.place??=node.getAttribute('aria-label');
     if(f.kind==='room'&&!f.values){
       RoomState.mark(node,signal.state);
       states.push(signal.state);
       const line=node.querySelector('.tm-sub');
       const tag=signal.state==='not_applicable'&&st.sel.mode==='natural'?'不适用':RoomState.short[signal.state];
       if(line)ThermalMap.setReading(line,tag||Number(s.shape.area_m2).toFixed(1)+' m²');
     }
     const text=[node.dataset.place,title(d,f.metric),signal.label,signal.reason].filter(Boolean).join(' · ');
     node.setAttribute('aria-label',text);node.querySelector('title').textContent=text;
   });
   el.querySelector('.sx-map-key [data-state="conflict"]').hidden=!conflictShown;
   if(f.kind==='room'&&!f.values)RoomState.key(el.querySelector('.room-key'),states,false,st.sel.mode==='natural');
   const why=el.querySelector('.sx-phone-gap'),pick=options.find(x=>x.k===f.metric);
   if(why){
     why.hidden=!r||!pick?.reason;
     why.dataset.state=pick?.state||'';
     why.textContent=why.hidden?'':[r.id,pick.metric,pick.label,pick.reason].join(' · ');
   }
 }
 function unavailable(st,r,signal){
   const {f,data:{source:d}}=st,metric=title(d,f.metric),obj=f.metric==='air'&&r.zone?r.zone:r.id;
   const available=sourceObject(r,f.metric)?rates.filter(k=>r.series[f.metric]?.[k]&&k!==f.rate):[];
   const choices=fields(f.kind).filter(k=>k!==f.metric&&['direct','derived'].includes(match(st,r,k).state));
   if(r.kind==='room'){
     const raw=signal.state==='coarse'?available:[];
     const airRate=f.metric!=='t'&&!choices.includes('t')&&rates.find(k=>r.series.t?.[k]>0);
     const buttons=choices.map(k=>btn('map-view',k==='t'?'看室温':title(d,k),'data-field="'+k+'"'));
     if(airRate)buttons.unshift(btn('map-view','看'+freq(airRate,d.step_minutes)+'室温','data-field="t" data-rate="'+airRate+'"'));
     return `<section class="sx-map-gap" data-state="${signal.state}"><h3>${e(obj)} · ${e(metric)}　${e(RoomState.names[signal.state])}</h3>
       <p class="room-why">${e(signal.reason)}</p>
       ${raw.length?`<div class="sx-actions">看已存读数 ${raw.map(k=>btn('map-raw',freq(k,d.step_minutes),'data-rate="'+k+'"')).join('')}</div>`:''}
       ${buttons.length?`<div class="sx-actions">同一房间 ${buttons.join('')}</div>`:''}
       ${signal.state==='missing'?`<p>如需补测，请在计算安排中加选 ${e(obj)} 的${e(metric)}，按${e(freq(f.rate,d.step_minutes))}保存。这里不会发起计算。</p>`:''}</section>`;
   }
   const supplement=signal.state!=='conflict'?`<p>如需补测，请在计算安排中加选 ${e(obj)} 的${e(metric)}，按${e(freq(f.rate,d.step_minutes))}保存。这里不会发起计算。</p>`:'';
   return `<section class="sx-map-gap"><h3>${e(obj)} · ${e(metric)}　${signal.state==='conflict'?'待核对':'缺少'+e(freq(f.rate,d.step_minutes))+'记录'}</h3>
     <p>${e(signal.reason)}未补零，未换用其他对象。</p>
     ${available.length?`<div class="sx-actions">看已存读数 ${available.map(k=>btn('map-raw',freq(k,d.step_minutes),'data-rate="'+k+'"')).join('')}</div>`:''}
     ${choices.length?`<div class="sx-actions">同一对象另有 ${choices.map(k=>btn('map-view',title(d,k),'data-field="'+k+'"')).join('')}</div>`:''}
     ${supplement}</section>`;
 }
 function request(st,r,signal,start=st.f.date,end=st.f.date){
   const {f:{metric,rate},data:{source:d}}=st;
   const object=sourceObject(r,metric);
   const binding={object,...d.definitions?.[metric],saved:signal.saved};
   return {...st.sel.ref,column:signal.column,frequency:rate,start,end,...(binding.variable?{binding}:{})};
 }
 function drawCurve(st,holder,r,signal,field){
   const {f,data:{source:d,rows}}=st;
   const {metric,date,rate}=f,ordinary=metric!=='air';
   const key=request(st,r,signal),{column,binding}=key;
   const others=ordinary?[]:rows.filter(a=>a.kind!=='room'&&a.zone===r.zone&&a.series.air?.[signal.saved]===column);
   const group=others.length>1?'室温属于 '+r.zone+'，'+others.length+' 面共用这一条记录（'+others.map(a=>a.id).join('、')+'）。':'';
   const extra=group||(!ordinary?'相邻房间室温属于 '+r.zone+'。':r.kind!=='room'?'该读数只属于 '+r.id+'。':
     usesSystem(r,metric)?r.id+' 对应的理想负荷系统为 '+binding.object+'。':'');
   holder.innerHTML=t.loading('正在核对所选区间');
   const link=sourceKey(f);const resume=f.resume;
   t.memo('curve',key,st.data.failed.has(signal.key)).then(data=>{
     if(!t.current(st)||!holder.isConnected)return;
     const axis=SavedField.clock(d,f);
     SavedField.validate(t,d,key,data,axis,{offset:0,count:axis.n});
     if(st.data.failed.delete(signal.key)){st.data.problems.delete(signal.key);availability(st,t.body);field?.refresh();}
     const desc=(ordinary?r.id:r.zone)+' · '+title(d,metric);
     const view=SavedPlot.single(data,desc,extra);
     const status=t.body.querySelector('.sx-room-status'),phone=t.body.querySelector('.sx-phone-gap');
     view.onPoint=i=>{
       view.link=t.link('map',st.sel.ref,{...link,point:i});field?.show(i);
       if(!status)return;
       const state=RoomState.valueState(data.points[i][3]);
       if(status.dataset.state===state)return;
       status.dataset.state=state;
       const from=signal.saved===rate?'已保存'+freq(rate,d.step_minutes)+'记录':'由'+freq(signal.saved,d.step_minutes)+'记录汇总';
       status.textContent=from+'　·　'+(state==='zero'?'当前区间确有读数，数值为 0 '+data.unit:
         r.conditioning==='unconditioned'?'可查看已保存的'+title(d,metric):'当前区间有非零读数');
       status.hidden=false;
       if(phone){
         phone.dataset.state=state;
         phone.textContent=desc+' · '+status.textContent;
         phone.hidden=false;
       }
     };
     if(field){
       view.bindTime=field.bind;
       if(f.frame!=null&&f.pin==null)view.initial=f.frame;
       if(view.energy){
         const copy=view.copy;
         view.meanPower=field.power;
         view.copy=i=>copy(i)+'\n平面图显示同区间平均功率　'+field.power(i,data.points[i][3])+'（区间累计量除以实际时长）';
       }
     }
     if(f.pin!=null&&f.pin>=view.labels.length){
       f.pin=null;
       holder.innerHTML=`<p class="sx-alert">链接中的读数位置超出所选记录范围。${btn('map-show-range','查看该范围')}</p>`;
       return;
     }
     if(f.pin!=null){view.initial=f.pin;f.plot={key:JSON.stringify(view.scope),point:f.pin,fixed:true};f.pin=null;}
     holder.className='sx-chart';
     f.window=JSON.stringify([rate,date]);
     const unmount=SavedPlot.mount(holder,view,f.plot);
     st.dispose=()=>{unmount();field?.dispose();};
     if(resume!=null){t.body.scrollTop=resume;f.resume=null;}
     t.revealPoint(st);
   }).catch(err=>{
     if(!t.current(st)||!holder.isConnected)return;
     st.data.failed.add(signal.key);
     st.data.problems.set(signal.key,err.message||'读取失败，请重试。');
     availability(st,t.body);field?.refresh();
     holder.innerHTML=t.failure(err,'map-retry');
   });
 }
 function paint(st,el){
   if(!st.f)init(st);
   const {f,data:{source:d}}=st,r=row(st);
   if(!f.problem&&!d.calendar.includes(f.date))f.date='';
   el.innerHTML=LayerHistory.render(d)+`<div class="sx-map-block">${mapPane(st)}<section class="sx-map-right">${controls(st)}
     ${f.kind==='room'?'<div class="sx-room-status" hidden></div>':''}
     <div class="sx-at-map" aria-live="polite"></div></section></div>${t.info(d,st.sel)}`;
   const holder=el.querySelector('.sx-at-map');
   const plane=el.querySelector('.sx-plane');
   availability(st,el);
   plane.onclick=ev=>{
     const id=ev.target.closest('[data-tm-object]')?.dataset.tmObject;
     if(id)select(st,id);
   };
   plane.onkeydown=ev=>{
     if(![' ','Enter'].includes(ev.key)||ev.repeat)return;
     ev.preventDefault();const id=ev.target.closest('[data-tm-object]')?.dataset.tmObject;
     if(id){select(st,id);Array.from(el.querySelectorAll('[data-tm-object]')).find(a=>a.dataset.tmObject===id)?.focus({preventScroll:true});}
   };
   function hideTime(){
     if(f.values)el.querySelectorAll('.sf-display,.sf-summary').forEach(item=>{item.hidden=true;});
   }
   if(f.problem){hideTime();holder.innerHTML=`<p class="sx-alert">${e(f.problem)} ${btn('map-reset','重新选择')}</p>`;return;}
   if(f.values&&f.pin!=null&&f.pin>=SavedField.clock(d,f).n){
     hideTime();
     holder.innerHTML=`<p class="sx-alert">链接中的读数位置超出所选记录范围。${btn('map-show-range','查看该范围')}</p>`;return;
   }
   if(f.values)st.locate=false;
   const field=f.values&&(!f.id||r)?SavedField.mount({t,st,el,match,request,title,notify:()=>availability(st,el)}):null;
   if(field)st.dispose=field.dispose;
   if(!r){
     if(f.id)hideTime();
     holder.innerHTML=f.id?`<p class="sx-alert">此批次未找到${labels[f.kind]} ${e(f.id)}，请自行选择。没有切换测点。</p>`:
       `<p class="sx-msg">${f.values?'点选图上的'+labels[f.kind]+'查看整条曲线，拖动时间轴可同步看各处读数。':'选一个'+labels[f.kind]+'，展开「指标」看它存了哪些数据。也可以先选指标，在图上找有记录的位置。'}</p>`;
     return;
   }
   const signal=match(st,r,f.metric);
   if(!signal.column){holder.innerHTML=unavailable(st,r,signal);return;}
   f.resume=st.scroll;
   drawCurve(st,holder,r,signal,field);
 }
 function update(st,patch){
   const f=st.f,sameTime=(patch.rate??f.rate)===f.rate&&(patch.date??f.date)===f.date;
   const pin=sameTime?(f.values?f.frame??f.pin:f.window===JSON.stringify([f.rate,f.date])&&(f.plot?.fixed||patch.values)?f.plot.point:null):null;
   if(!sameTime){f.frame=null;f.plot={};}
   const active=document.activeElement, anchor=active?.dataset.sx;
   st.scroll=t.body.scrollTop;st.details=[];
   if(st.f.problem){st.f=null;st.opts={};init(st);}
   Object.assign(st.f,patch,{pin,problem:''});
   if(rates.indexOf(st.f.rate)>2)st.f.date='';
   t.draw(st);
   if(anchor?.startsWith('map-'))t.body.querySelector('[data-sx="'+anchor+'"]'+(active.dataset.kind?'[data-kind="'+active.dataset.kind+'"]':'')+(active.dataset.view?'[data-view="'+active.dataset.view+'"]':''))?.focus({preventScroll:true});
 }
 function select(st,id){
   const r=st.data.rows.find(r=>r.kind===st.f.kind&&r.id===id);
   if(r)update(st,{id,floor:r.floor??st.f.floor});
 }
 function kind(st,k,id=''){
   const r=st.data.rows.find(r=>r.kind===k&&r.id===id),old=st.f.metric;
   const metric=fields(k).includes(old)?old:k==='room'?'t':'inside';
   update(st,{kind:k,id,metric,floor:r?.floor??floors(st.data.rows,k)[0]});
 }
 return {name:'平面图看结果',tab:'02　平面图',title:'在平面图上看结果',params:options,wait:'正在核对模型和平面位置',
   head:st=>t.picker(st.sel,'选择结果','map-source')+(st.sel?btn('refresh','重新核对',st.busy?'disabled':''):''),
   load:async(st,force)=>{
     const d=await SavedStudy.drawing(st.sel.ref,force);
     return {source:d,rows:modelRows(d),failed:new Set(),problems:new Map()};
   },paint,distribution,
   change(st,a,b){
     const v=b.value;
     if(a==='map-source'&&v!=='')return t.activate('map',t.rows[+v],st.f&&!st.f.problem?sourceKey(st.f):{});
     if(a==='map-level')return update(st,{floor:+v,id:''});
     if(a==='map-object')return select(st,v);
     if(['map-date','map-metric','map-rate'].includes(a))update(st,{[a.slice(4)]:v});
   },
   click(st,a,b){
     if(a==='map-style'&&st.f.values!==(b.dataset.view==='value'))return update(st,{values:b.dataset.view==='value'});
     if(a==='map-kind'&&b.dataset.kind!==st.f.kind)return kind(st,b.dataset.kind);
     if(a==='to-room')return kind(st,'room',row(st).zone);
     if(a==='map-reset')return update(st,{});
     if(a==='map-view')return update(st,{metric:b.dataset.field,rate:b.dataset.rate||st.f.rate});
     if(a==='map-raw')return update(st,{rate:b.dataset.rate});
     if(a==='map-show-range'){st.f.pin=null;st.f.frame=null;st.f.plot={};return update(st,{});}
     if(a==='map-retry')return update(st,{});
   }};
});
