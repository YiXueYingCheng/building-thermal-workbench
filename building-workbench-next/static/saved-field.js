'use strict';
// A frame is one exact saved/aggregated interval, shared by floor and curve.
// Only columns with matching identities and an intact time grid can supply a color.
const SavedField=(()=>{
 const e=x=>esc(String(x??''));
 const daysize=(rate,step)=>rate==='Zone Timestep'?1440/step:rate==='Hourly'?24:1;
 function clock(d,f){
   const days=f.date?[f.date]:d.calendar,rate=f.rate,slots=daysize(rate,d.step_minutes);
   const blocks=[];
   if(rate==='Monthly'||rate==='Run Period'){
     for(const day of days){
       const last=blocks.at(-1);
       if(last&&(rate==='Run Period'||last[0].slice(0,2)===day.slice(0,2))){
         last[1]=day;last[3]+=1440;
       }else blocks.push([day,day,1440,1440]);
     }
   }
   const n=blocks.length||days.length*slots;
   const at=i=>{
     if(blocks.length)return blocks[i];
     const day=days[Math.floor(i/slots)],mins=1440/slots;
     return [day,day,(1+i%slots)*mins,mins];
   };
   function window(i,size){
     if(blocks.length)return {offset:0,count:n,start:'',end:''};
     const span=Math.max(1,Math.floor(Math.min(12000,96000/Math.max(1,size))/slots));
     if(days.length<=span)return {offset:0,count:n,start:f.date,end:f.date};
     const first=Math.floor(i/(slots*span))*span,last=Math.min(days.length,first+span);
     return {offset:first*slots,count:(last-first)*slots,start:days[first],end:days[last-1]};
   }
   return {at,n,window,label:i=>SavedPlot.interval({frequency:rate,step_minutes:d.step_minutes},at(i))};
 }
 function quantity(d,k){
   const def=d.definitions[k];
   const energy=def.unit==='J'&&def.statistic==='Sum',signed=k==='inward';
   const unit=energy?'W':SavedPlot.units[def.unit]||def.unit;
   const decimals=energy?1:k==='rh'?1:2;
   const value=(x,mins)=>energy?x*60000/mins:x;
   const fmt=v=>{
     const s=v&&Math.abs(v)<10**(-decimals)?Number(v.toPrecision(2)).toString():v.toFixed(decimals);
     return (signed&&v>0?'+':'')+s.replace(/^-0(?=\.0+$)/,'0');
   };
   return {energy,signed,unit,value,fmt,heat:['zh','sh','lh','th'].includes(k),moist:['rh','w'].includes(k)};
 }
 const palettes={
   temperature:['#2b619f','#94c9df','#fff0be','#e99154','#af3c2b'],
   signed:['#2164a8','#94cdee','#f6f5ed','#edb077','#b33c29'],
   cool:['#e6f4fd','#9ddaf0','#47acd0','#2574aa','#173b78'],
   warm:['#fff2d6','#ffd099','#f3985d','#d35a35','#902c25'],
   moisture:['#eef5dd','#b8dfcc','#64b9b7','#247c88','#153f68']
 };
 function tint(colors,position){
   const k=Math.min(1,Math.max(0,position))*(colors.length-1),i=Math.min(colors.length-2,Math.floor(k)),r=k-i;
   const channel=(n,c)=>parseInt(colors[n].slice(c,c+2),16);
   const rgb=[1,3,5].map(c=>Math.round(channel(i,c)*(1-r)+channel(i+1,c)*r));
   const light=rgb.map(c=>c/255<=.04045?c/3294.6:((c/255+.055)/1.055)**2.4);
   return {color:'rgb('+rgb.join(',')+')',ink:light[0]*.2126+light[1]*.7152+light[2]*.0722>.181?'#07171c':'#fff'};
 }
 function scale(q,lo,hi){
   const signed=q.signed||q.energy&&lo<0;
   const colors=signed?palettes.signed:q.energy?q.heat?palettes.warm:palettes.cool:q.moist?palettes.moisture:palettes.temperature;
   if(signed){hi=Math.max(Math.abs(lo),Math.abs(hi));lo=-hi;}
   else if(q.energy)lo=0;
   // No visible step for numerical noise. Keep a neutral color for a uniform field.
   const flat=q.fmt(lo)===q.fmt(hi);
   const at=v=>tint(colors,flat?(q.energy&&!signed?0:.5):(v-lo)/(hi-lo));
   const ticks=flat?[lo]:[lo,(lo+hi)/2,hi];
   const legend=flat?'<div class="sf-flat"><i></i>同一数值　'+e(q.fmt(lo))+' '+e(q.unit)+'</div>':
     '<div class="sf-gradient"></div>'+
     '<div class="sf-ticks">'+ticks.map(v=>'<span>'+e(q.fmt(v))+'</span>').join('')+'</div>';
   return {at,legend,paint:flat?at(lo).color:'linear-gradient(90deg,'+colors.join(',')+')'};
 }
 function validate(t,source,req,d,axis,page){
   if(!t.same(d,req)||d.column!==req.column||!t.checked(d,req.binding)||d.sql_sha256!==source.sql_sha256||
      d.model_sha256!==source.model_sha256||d.frequency!==req.frequency||d.step_minutes!==source.step_minutes||
      d.unit!==(SavedPlot.units[req.binding.unit]||req.binding.unit)||
      d.start!==(req.start||source.calendar[0])||d.end!==(req.end||source.calendar.at(-1))||d.points?.length!==page.count)
     throw Error('来源或读数范围不一致。');
   d.points.forEach((p,i)=>{
     const [first,last,minute]=axis.at(page.offset+i);
     if(p[0]!==first||p[1]!==last||p[2]!==minute||!Number.isFinite(p[3]))throw Error('区间未对齐或有缺测。');
   });
   return d.points;
 }
 function fieldHeader(){
   return '<div class="sf-display"><div class="sf-heading"><strong data-sf="title"></strong><span data-sf="unit"></span></div>'+
     '<div class="sf-when"><time data-sf="time"></time><button type="button" data-sf="play" disabled>播放</button></div>'+
     '<div class="sf-nav"><button type="button" data-sf="back" aria-label="分布图上一时段">‹</button><input type="range" data-sf="track" min="0" step="1" aria-label="平面图时段">'+
     '<button type="button" data-sf="next" aria-label="分布图下一时段">›</button></div></div>';
 }
 function fieldFooter(){
   return '<div class="sf-summary"><div data-sf="legend"></div><div class="sf-caption" data-sf="caption"></div>'+
      '<div data-sf="note" class="sf-note"></div><div data-sf="alert" role="status"></div>'+
      '<details class="sf-detail"><summary>本层同刻读数</summary><div data-sf="table"></div></details></div>';
 }
 function mount({t,st,el,match,request,title,notify}){
   const {f,data:{source:d,rows}}=st,root=el.querySelector('.sf-values');
   const get=key=>root.querySelector('[data-sf="'+key+'"]');
   const track=get('track'),play=get('play'),back=get('back'),next=get('next');
   const axis=clock(d,f),q=quantity(d,f.metric),label=title(d,f.metric);
   const all=rows.filter(r=>r.kind===f.kind&&r.shape);
   const index=new Map(all.map(r=>[r.id,r]));
   const visible=[...root.querySelectorAll('[data-tm-object]')].map(node=>({
     node,r:index.get(node.dataset.tmObject),sub:node.querySelector('.tm-sub'),tip:node.querySelector('title')
   })).filter(item=>item.r);
   // Repeated adjacent rooms on several walls share one column, one reading and one scale.
   const eligible=new Map();
   for(const r of all){
     const signal=match(st,r,f.metric);
     if(signal.column)eligible.set(signal.column,{r,signal});
   }
   let dead=false,drawChart=null,playing=0,driving=false,turn=0,page=null,colors=null,series=null;
   const roomKey=root.querySelector('.room-key'),issues=new Map(),natural=st.sel.mode==='natural';
   const overview=roomKey&&root.querySelector('.room-total');
   const unplaced=roomKey?rows.filter(x=>x.kind==='room'&&!x.shape).length:0;
   if(roomKey&&q.energy)roomKey.dataset.power=q.heat?'heat':'cool';
   const live=()=>!dead&&root.isConnected&&t.current(st);
   const initial=f.pin??f.frame??0;
   const initialFrame=Number.isInteger(initial)&&initial>=0&&initial<axis.n?initial:0;
   const position=()=>f.frame??initialFrame;
   const unit=q.unit,hasPages=axis.window(0,eligible.size).count!==axis.n;
   get('title').textContent=label+(q.energy?' · 平均功率':'');
   get('unit').textContent=unit;
   track.max=axis.n-1;
   const note=q.energy?'图上是平均热功率（W），由曲线的区间冷热量（kWh）除以时长换算。设备耗电量需另算。':
     q.signed?'正值传向相邻热区，负值传向构件内部。':
     f.metric==='air'?'显示相邻房间的室温，同一房间的多面墙共用一个读数。':
     q.moist?'显示区间平均值，颜色越深数值越大。':'颜色从蓝到红表示区间均温从低到高，是否超温需对照设定值。';
   get('note').textContent=note;
   function stop(){
     clearInterval(playing);playing=0;
     play.textContent='播放';play.setAttribute('aria-pressed','false');
   }
   function nav(i){
     const when=axis.label(i);
     get('time').textContent=when;track.value=i;
     track.setAttribute('aria-valuetext',when);
     track.disabled=axis.n<2||!eligible.size;
     back.disabled=track.disabled||i===0;next.disabled=track.disabled||i===axis.n-1;
     play.disabled=track.disabled||!colors;
     if(i===axis.n-1)stop();
   }
   function render(){
     const i=position(),when=axis.label(i),lines=[],states=[];
     let n=0,roll=0;
     for(const {r,node,sub,tip} of visible){
       const s=match(st,r,f.metric),a=series?.get(s.column);
       const value=a?.[i-page.offset],good=Number.isFinite(value);
       const msg=good?q.fmt(value)+' '+unit:s.column?series?'需重试':'读取中':s.label;
       const source=s.column?s.saved===f.rate?'原始':'汇总':'';
       const state=good?RoomState.valueState(value):s.column?series?'conflict':'pending':s.state;
       const issue=issues.get(s.column)||s.reason;
       const text=[node.dataset.place,label,when,msg,good?source:issue].filter(Boolean).join(' · ');
       if(good){
         n++;if(s.saved!==f.rate)roll++;
         const {color,ink}=colors.at(value);
         node.style.setProperty('--sf-color',color);node.style.setProperty('--sf-ink',ink);
         node.dataset.sfValue=value;
       }else{
         node.style.removeProperty('--sf-color');node.style.removeProperty('--sf-ink');
         delete node.dataset.sfValue;
       }
       node.dataset.sfState=good?'read':s.column?series?'error':'pending':s.state;
       if(roomKey){RoomState.mark(node,state);states.push(state);}
       node.setAttribute('aria-label',text);tip.textContent=text;
       const tag=natural&&state==='not_applicable'?'不适用':RoomState.short[state];
       if(sub)ThermalMap.setReading(sub,good?roomKey&&value===0?'0':q.fmt(value):roomKey?tag||'—':'—');
       if(get('table').parentElement.open)lines.push('<button type="button" data-sf-id="'+e(r.id)+'" aria-pressed="'+(r.id===f.id)+'"><span>'+e(r.id)+'</span>'+
         '<strong>'+e(msg)+'</strong><small>'+e(good?source:s.column?'待核对':s.state==='coarse'?'频率较粗':'')+'</small></button>');
     }
     RoomState.key(roomKey,states,false,natural);
     if(overview){
       // The field has already read all drawable rooms, including the other
       // floors. Count only verified readings for this exact interval.
       const building=series?all.map(r=>{
         const s=match(st,r,f.metric);
         return s.column?RoomState.valueState(series.get(s.column)?.[i-page.offset]):s.state;
       }):[];
       if(series)for(let k=0;k<unplaced;k++)building.push('conflict');
       RoomState.overview(overview,building,false,natural);
     }
     const table=get('table');
     if(table.parentElement.open)table.innerHTML=lines.join('');
     const counts='本层 '+n+' / '+visible.length+' 处有值'+(roll?'，含 '+roll+' 处汇总':'');
     const missing=n===visible.length?'':roomKey?'。点房间看原因':'。虚线和「—」表示没有可显示的读数';
     const scope=hasPages?page.start+' 至 '+page.end:'所选时段';
     get('caption').textContent=!series?'正在核对各处的同一时段…':!visible.length?'无可定位对象，请按编号查。':
       colors?counts+missing+'。'+scope+'内各层共用固定色标。':eligible.size?'尚未核实本时段的读数。':'当前频率没有可填色的记录。点选位置可查看原因。';
   }
   get('table').parentElement.ontoggle=ev=>{if(live()&&ev.target.open)render();};
   get('table').onclick=ev=>{
     const b=ev.target.closest('[data-sf-id]');if(!b)return;
     const pick=root.querySelector('[data-sx="map-object"]');
     pick.value=b.dataset.sfId;pick.dispatchEvent(new Event('change',{bubbles:true}));
   };
   function load(win){
     const stamp=++turn,requests=[],retry=new Set();
     page=win;series=null;colors=null;issues.clear();
     for(const [column,{r,signal}] of eligible){
       requests.push(request(st,r,signal,win.start,win.end));
       if(st.data.failed.has(signal.key))retry.add(column);
     }
     get('legend').innerHTML='';get('alert').innerHTML='';
     nav(position());render();
     t.keepField(requests);
     const parts=[];
     for(let i=0;i<requests.length;i+=64)parts.push(t.field(requests.slice(i,i+64),d,retry));
     Promise.all(parts).then(chunks=>{
       if(!live()||stamp!==turn)return;
       let lo=Infinity,hi=-Infinity;
       const failed=[],confirmed=new Map();
       chunks.flat().forEach((res,i)=>{
         const req=requests[i];
         try{
           if(res.status!=='fulfilled')throw res.reason;
           const points=validate(t,d,req,res.value,axis,win);
           const values=points.map((p,j)=>q.value(p[3],axis.at(win.offset+j)[3]));
           if(!values.every(Number.isFinite))throw Error('换算后读数无效。');
           confirmed.set(req.column,values);
           for(const v of values){lo=Math.min(lo,v);hi=Math.max(hi,v);}
         }catch(err){
           const reason=err?.message||'未读到记录。';
           failed.push({column:req.column,reason});
           issues.set(req.column,reason);
         }
       });
       if(!hasPages){
         let changed=false;
         for(const {column} of requests){
           const key=eligible.get(column).signal.key;
           if(confirmed.has(column)){
             if(st.data.failed.delete(key))changed=true;
             st.data.problems.delete(key);
           }else{
             st.data.problems.set(key,issues.get(column));
             st.data.failed.add(key);changed=true;
           }
         }
         if(changed)notify?.();
       }
       series=confirmed;colors=series.size?scale(q,lo,hi):null;
       get('legend').innerHTML=colors?colors.legend:'';
       if(colors)get('legend').querySelector('.sf-gradient, .sf-flat i').style.background=roomKey&&lo===0&&hi===0?'white':colors.paint;
       if(!colors)stop();
       if(failed.length){
         const alert=get('alert');
         alert.innerHTML='<div class="sf-warning">'+failed.length+' 条记录未能核实，已留空。'+
           '<button type="button">重新读取</button><div>'+e(failed[0].reason)+'</div></div>';
         alert.querySelector('button').onclick=()=>{
           if(!live())return;
           for(const it of failed)st.data.failed.add(eligible.get(it.column).signal.key);
           t.draw(st);
         };
       }
       nav(position());render();
     });
   }
   function show(i){
     if(!live()||!Number.isInteger(i)||i<0||i>=axis.n)return;
     if(!driving&&f.frame!==i)stop();
     f.frame=i;
     if(!page||i<page.offset||i>=page.offset+page.count){
       load(axis.window(i,eligible.size));return;
     }
     nav(i);render();
   }
   function go(i,user=true){
     if(user)stop();
     if(!live()||i<0||i>=axis.n)return;
     driving=true;
     try{
       if(drawChart)drawChart(i);
       else{f.pin=i;show(i);}
     }finally{driving=false;}
   }
   track.oninput=()=>go(+track.value);
   back.onclick=()=>go(position()-1);
   next.onclick=()=>go(position()+1);
   play.onclick=()=>{
     if(playing){stop();return;}
     if(position()===axis.n-1)go(0);
     play.textContent='暂停';play.setAttribute('aria-pressed','true');
     playing=setInterval(()=>{
       if(!live()||document.hidden||position()>=axis.n-1){stop();return;}
       if(series)go(position()+1,false);
     },430);
   };
   show(initialFrame);
   const power=(i,v)=>q.fmt(q.value(v,axis.at(i)[3]))+' W';
   return {show,power,bind:fn=>{drawChart=fn;},refresh:render,dispose:()=>{dead=true;stop();drawChart=null;}};
 }
 return {fieldHeader,fieldFooter,mount,clock,validate,scale};
})();
