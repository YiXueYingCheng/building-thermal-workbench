'use strict';
// Mixed-mode comparisons use both actual sensor streams. The energy reader
// remains separate: a free-running room has no comparable HVAC load.
const SavedComfort=(()=>{
 const metrics={t:'室内空气温度',rh:'室内相对湿度',w:'空气含湿量'};
 const rates={step:'逐步',hour:'逐时',day:'逐日',month:'逐月',year:'时段均值'};
 const fields={step:'Zone Timestep',hour:'Hourly',day:'Daily',month:'Monthly',year:'Run Period'};
 const key=k=>Object.hasOwn(metrics,k);
 const room=id=>id?.startsWith('zone:')?id.slice(5):id;
 const mode=s=>s.mode==='natural'?'自然室温':'温控';
 const stamp=(d,p)=>SavedPlot.interval({frequency:fields[d.grain],step_minutes:d.left.step_minutes},p);
 const isIndoor=(st,c)=>key(c.metric)||(!st.opts?.metric&&(st.sel.mode==='natural'||c.other?.mode==='natural'));
 async function load(t,st,c,force){
   const left=st.sel.ref,right=c.other.ref;
   const metric=key(c.metric)?c.metric:'t',zone=c.zone==='building'?null:c.zone;
   const grain=(st.opts?.grain||c.indoor)?c.grain:st.sel.step===c.other.step?'step':'hour';
   c.indoor=true;c.metric=metric;c.grain=grain;
   const q={left,right,grain,room_metric:metric,start:c.start,end:c.end,...(zone?{zone}:{})};
   const d=await t.memo('contrast',q,force);
   if(d.kind!=='room_conditions'||d.direction!=='right-left'||d.metric!==metric||
      t.refKey(d.left.ref)!==t.refKey(left)||t.refKey(d.right.ref)!==t.refKey(right)||
      st.sel.mode!==d.left.mode||c.other.mode!==d.right.mode||d.grain!==grain||(zone&&d.zone!==zone)||
      (q.start&&q.start!==d.calendar.start)||(q.end&&q.end!==d.calendar.end))
     throw Error('房间、时间或实际取数来源发生变化，请重新核对。');
   if(!d.reason&&(!d.zones.includes(d.zone)||!d.points.length||
      !['left','right'].every(k=>d.sources[k]?.frequency===fields[grain])||
      !d.points.every(p=>p.length===6&&p.slice(3).every(Number.isFinite)&&p[4]-p[3]===p[5])))
     throw Error('两侧读数不完整，未生成差值。');
   c.zone=d.zone||'building';
   return {source:{batch:left.batch,index:left.index,summary_sha256:left.sha},pair:d};
 }
 function scope(d){return [d.left.ref,d.right.ref,d.zone,d.metric,d.grain,d.calendar.start,d.calendar.end];}
 function pinLink(t,st,i){
   const d=st.data.pair,r=d.right.ref;
   return t.link('compare',d.left.ref,{other:r.batch,otherIndex:r.index,otherSha:r.sha,zone:d.zone,
       grain:d.grain,start:d.calendar.start,end:d.calendar.end,metric:d.metric,point:i,locate:st.roomMap?.open?'1':'0'});
 }
 function info(d,k){
   const a=d[k],s=d.sources[k],which=k==='left'?'参考':'对照',order=LayerHistory.text(a);
   return [[which,mode(a)+' · '+a.control_label],['方案',a.name+' · v'+a.revision],
     ['地点与气象',a.city+' · '+a.weather_sha256],['登记批次',a.ref.batch+' / #'+a.ref.index],
     ['执行批次',a.source_ref.batch+' / #'+a.source_ref.index],['取数对象',s?s.key+' · '+s.variable+' · #'+s.column:'未配到读数'],
     ['原始记录',s?SavedPlot.freq(s.saved,a.step_minutes)+' · '+s.source_count+' 个':'—'],
     ['结果摘要',a.ref.sha],['原结果库',a.sql_sha256],['实际模型',a.model_sha256],...(order?[['构造层序',order]]:[]),['原结果核对',a.acceptance_note]];
 }
 function chart(t,st,d){
   const c=st.c,pts=d.points,labels=pts.map(p=>stamp(d,p));
   const a=mode(d.left),b=mode(d.right),same=a===b;
   const left=same?'参考':a,right=same?'对照':b,sign=right+' − '+left;
   const source=['left','right'].map(k=>info(d,k).map(([name,value])=>name+' '+value).join(' · '));
   const title=room(d.zone)+' · '+d.label;
   const points=pts.map(([, , ,x,y,diff])=>[x,y,diff]);
   const meta=[title,rates[d.grain]+'区间均值',d.calendar.start+' 至 '+d.calendar.end,pts.length+' 对读数',sign].join(' · ');
   const side=k=>{const s=d.sources[k],s0=t.freq(s.saved,d[k].step_minutes);return s.saved===s.frequency?s0+'原始记录':s0+'记录汇总';};
   const note='差值为'+sign+'。'+(side('left')===side('right')?'两侧均取'+side('left'):'参考取'+side('left')+'，对照取'+side('right'))+'。';
   const view={title,unit:d.unit,deltaUnit:d.delta_unit,scope:scope(d),labels,
      series:[{name:left,values:points.map(r=>r[0])},{name:right,values:points.map(r=>r[1])}],
      note,initial:0,
      copy:i=>['按两个固定来源核对所选房间的区间均值。',meta,labels[i]+'　'+left+' '+points[i][0]+' '+d.unit+
        '，'+right+' '+points[i][1]+' '+d.unit+'，差值 '+points[i][2]+' '+d.delta_unit,note,...d.warnings,...source].join('\n'),
      csv:()=>downloadResultCsv(['室内对照',room(d.zone),d.metric,d.calendar.start,d.calendar.end,d.grain].join('-')+'.csv',[
        ['区间','房间','指标',left+' ('+d.unit+')',right+' ('+d.unit+')',sign+' ('+d.delta_unit+')','统计方式',
          '参考批次','对照批次','参考算例序号','对照算例序号','参考结果指纹','对照结果指纹','参考变量编号','对照变量编号','取数说明（首行）'],
        ...points.map((values,i)=>[labels[i],room(d.zone),d.label,...values,rates[d.grain]+'区间均值',
          d.left.ref.batch,d.right.ref.batch,d.left.ref.index,d.right.ref.index,d.left.ref.sha,d.right.ref.sha,
          d.sources.left.column,d.sources.right.column,i?'':[note,...d.warnings,...source].join(' ')])]),
      onPoint:i=>{view.link=pinLink(t,st,i);ResultLocation.sync(t.body.querySelector('[data-room-pair-map]'));}
   };
   c.refreshLink=()=>{view.link=pinLink(t,st,c.plot.point);};
   return view;
 }
 function set(t,st,patch){
   const c=st.c,d=st.data.pair;
   if(d?.kind!=='room_conditions')return;
   if(!Object.hasOwn(patch,'grain')&&!Object.hasOwn(patch,'start')&&!Object.hasOwn(patch,'end')){
     c.pin=c.plot.fixed?c.plot.point:c.pin;
   }else c.pin=null;
   st.scroll=t.body.scrollTop;
   Object.assign(c,{plot:{}},patch);st.details=[];
   t.reload(st,false);
 }
 function change(t,st,a,v){
   if(!a?.startsWith('indoor-'))return;
   const k=a.slice(7),d=st.data.pair;
   if(k==='metric'||k==='zone'||k==='grain')set(t,st,{[k]:v});
   if(k==='start')set(t,st,{start:v,end:v>d.calendar.end?v:d.calendar.end});
   if(k==='end')set(t,st,{start:v<d.calendar.start?v:d.calendar.start,end:v});
 }
 function paint(t,st,el,dates){
   const {e,choice}=t,d=st.data.pair,c=st.c,r=d.calendar;
   const opts=(id,label,items,selected)=>`<label>${label}<select data-sx="indoor-${id}">${items.map(([v,txt])=>choice(v,txt,selected)).join('')}</select></label>`;
   const dateList=dates.map(v=>[v,v]);
   const roomList=d.zones.map(z=>[z,room(z)]);
   if(d.zone&&!d.zones.includes(d.zone))roomList.unshift([d.zone,room(d.zone)+' · 未匹配']);
   const controls=`<div class="sx-range sx-room-controls">
      ${opts('zone','房间',roomList,d.zone)}${opts('metric','指标',Object.entries(metrics),d.metric)}
      ${opts('grain','查看频率',Object.entries(rates).map(([k,v])=>[k,k==='step'&&d.left.step_minutes===d.right.step_minutes?'每 '+d.left.step_minutes+' 分钟':v]),d.grain)}
      ${opts('start','开始日期',dateList,r.start)}${opts('end','结束日期',dateList,r.end)}</div>`;
   const trace=['left','right'].map(k=>`<div><h4>${k==='left'?'参考':'对照'} · ${e(mode(d[k]))}</h4><dl>${info(d,k).map(([h,v])=>`<dt>${e(h)}</dt><dd>${e(v||'未记录')}</dd>`).join('')}</dl></div>`).join('');
   const same=d.left.weather_sha256===d.right.weather_sha256&&d.left.site_id===d.right.site_id;
   const name=['left','right'].find(k=>d[k].mode==='controlled');
   const rel=name&&d[name].ref;
   const partner=(st.sel.mode==='natural'?st.sel:c.other).paired_control;
   const linked=partner&&rel&&t.refKey(partner)===t.refKey(rel);
   const caption=linked?'温控原批次 · '+rel.batch.slice(-8):name?'温控与自然室温':'两份自然室温';
   const title=name?d[name].control_label:'关闭主动供暖、制冷与除湿';
   const warnings=d.warnings.map(text=>`<p class="sx-alert">${e(text)}</p>`).join('');
   const compact=matchMedia('(max-width: 939px)').matches;
   st.roomMap??={open:st.opts.locate==='1'||!compact&&st.opts.locate!=='0'};
   el.innerHTML=LayerHistory.pair(d.left,d.right)+`<section class="sx-room-compare">
      <div class="sx-room-head"><strong>${e(caption)}</strong><span>${e(title)}</span>
      <span>${same?e(d.left.city)+' · 同一气象':'请核对气象'} · ${d.zones.length} 间可定位</span></div>
      ${warnings}
      <div class="sx-pair-layout${st.roomMap.open?' sx-pair-spatial':''}">
      <div data-room-pair-map></div>
      <div class="sx-pair-result">${r.days&&roomList.length?controls:''}
      ${d.reason?`<div class="sx-msg sx-alert" role="alert">${e(d.reason)} 不能把缺项当成零值。</div>`:'<div class="sx-chart"></div>'}
      <p class="sx-footnote">自然室温关闭主动供暖、制冷与除湿。图中对照室内环境，空调负荷不按零计。</p></div></div>
      <details class="sx-info"><summary>核对两侧批次、房间和读数来源</summary><div class="sx-sides">${trace}</div></details></section>`;
   if(!compact)st.locate=false;
   const first=mode(d.left),second=mode(d.right);
   el.querySelector('.sx-room-compare').style.setProperty('--sx-compare-direction',JSON.stringify(' · '+(first!==second?second+' − '+first:'对照 − 参考')));
   const holder=el.querySelector('.sx-chart'),layout=el.querySelector('.sx-pair-layout');
   const rooms=new Map(d.zones.map(id=>[room(id),id]));
   c.refreshLink=null;
   const map=el.querySelector('[data-room-pair-map]');
   if(!rooms.size){map.hidden=true;layout.classList.remove('sx-pair-spatial');}
   else ResultLocation.mount(map,{
     state:st.roomMap,kinds:['room'],kind:'room',caption:'从平面图选房间',title:'共同房间',
     ref:d.left.ref,sql:d.left.sql_sha256,model:d.left.model_sha256,
     other:d.right.ref,otherSql:d.right.sql_sha256,otherModel:d.right.model_sha256,
     allowed:[...rooms.keys()],object:room(d.zone),
     onToggle:open=>{layout.classList.toggle('sx-pair-spatial',open);c.refreshLink?.();},
     frames:()=>{
       const p=d.points[c.plot.point];
       if(!p)return [];
       return ['left','right'].map(k=>({column:d.sources[k].column,side:k,grain:d.grain,
         start:p[0],end:p[1],minute:p[2],caption:(k==='left'?'参考':'对照')+'同刻分布'}));
     },
     onSelect:({id})=>{
       if(!map.isConnected||!t.current(st)||st.data?.pair!==d||!rooms.has(id)||rooms.get(id)===d.zone)return;
       set(t,st,{zone:rooms.get(id)});
     }
   });
   if(!holder)return;
   if(c.pin!=null){
     if(c.pin>=d.points.length){holder.innerHTML='<p class="sx-alert">指定的读数超出本次日期范围，未自动改选。</p>';return;}
     c.plot={key:JSON.stringify(scope(d)),fixed:true,point:c.pin};c.pin=null;
   }
   st.dispose=SavedPlot.mount(holder,chart(t,st,d),c.plot);
 }
 return {isIndoor,key,load,paint,change};
})();

