'use strict';
// Colour the common room geometry with the same right-minus-left kWh used by
// the chart. The requested or selected room is never a proxy for a neighbour.
const SavedDifference=(()=>{
 const finite=Number.isFinite;
 const escText=s=>esc(String(s??''));
 const signed=(v,d=3)=>{
   if(!finite(v))return '—';
   if(v===0)return '0';
   const abs=Math.abs(v);
   const n=abs<.0001||abs>=1e5?abs.toExponential(d-1).replace(/\.?0+e/,'e'):String(+abs.toPrecision(d));
   return (v>0?'+':'−')+n;
 };
 const same=(a,b,keys)=>!!a&&!!b&&keys.every(k=>a[k]===b[k]);
 const sameRef=(a,b)=>same(a,b,['batch','index','sha']);
 const aligned=(a,b)=>sameRef(a?.ref,b.ref)&&sameRef(a?.source_ref,b.source_ref)&&
   same(a,b,['model_sha256','sql_sha256','step_minutes']);
 function validate(data,d,m,req,rooms){
   const bad=()=>{throw Error('两批来源、指标或区间与当前对照不一致。');};
   if(!aligned(data.left,d.left)||!aligned(data.right,d.right)||
      data.direction!=='right-left'||data.grain!==d.grain||data.unit!=='kWh'||data.metric!==req.metric||
      !same(data.calendar,d.calendar,['start','end','days','common_start','common_end'])||
      data.zero_tolerance_J!==d.zero_tolerance_J||data.offset!==req.offset||
      !Number.isSafeInteger(data.count)||data.count<1||data.offset>=data.count||
      !Array.isArray(data.slots)||data.slots.length!==Math.min(12000,Math.floor(120000/rooms.length),data.count-data.offset)||
      !Array.isArray(data.rooms)||data.rooms.length!==rooms.length)bad();
   if(m.available&&(data.count!==m.points.length||data.slots.some((p,i)=>
     !same(p,m.points[i+data.offset],['start','end','start_minute','end_minute']))))bad();
   return data.rooms.map((r,i)=>{
     const room=rooms[i],zone=req.zones[i];
     const invalid=reason=>({zone,available:false,status:'conflict',reason,invalid:true});
     if(!r||r.zone!==zone)return invalid('返回的房间编号与选择不符。');
     if(r.available===false){
       if(r.total!=null||['left','right','delta'].some(k=>r[k]?.length))return invalid('未通过核对的房间仍带有读数。');
       return {zone,available:false,status:RoomState.isGap(r.status)?r.status:'conflict',reason:r.reason||'没有完整的配对记录。'};
     }
     if(r.available!==true||r.status&&r.status!=='available')return invalid('配对标记与读数状态不一致。');
     if(r.envelope_key!==room.shape.envelope_key||r.elevation!==room.shape.elevation)
       return invalid('房间位置与原模型不一致。');
     const ok=p=>p&&[p.left,p.right,p.delta].every(finite)&&p.left>=0&&p.right>=0&&p.delta===p.right-p.left;
     if(!ok(r.total)||!finite(r.extent)||r.extent<0||
        ['left','right','delta'].some(k=>!Array.isArray(r[k])||r[k].length!==data.slots.length))
       return invalid('房间读数数量或差值不符。');
     const check=zone===d.zone;
     if(check&&(!m.available||!same(r.total,m.total,['left','right','delta'])))return invalid('房间合计与对照不符。');
     for(let j=0;j<r.left.length;j++){
       const p={left:r.left[j],right:r.right[j],delta:r.delta[j]};
       if(!ok(p)||Math.abs(p.delta)>r.extent||check&&!same(p,m.points[j+data.offset],['left','right','delta']))
         return invalid('房间读数或差值与对照不符。');
     }
     return r;
   });
 }
 function mount({t,st,d,m,rooms,fullLabel,wrap,all,visible,level,chosen,note,live,paired}){
   const c=st.c,metric=c.metric,r=d.calendar;
   const good=all.filter(x=>x.shape&&!x.unpaired&&rooms.has(x.id));
   const active=()=>live()&&t.current(st)&&st.data?.pair===d&&c.metric===metric;
   const el=key=>wrap.querySelector('[data-diff="'+key+'"]');
   const both=m.available&&m.points.length>1;
   const plane=wrap.querySelector('.rl-plane'),key=wrap.querySelector('.rl-key');
   wrap.classList.add('sd-rooms','sf-values');
   plane.insertAdjacentHTML('beforebegin',
     '<div class="sf-switch" role="group" aria-label="差值范围"'+(both?'':' hidden')+'>'+
     '<button type="button" data-diff="point">跟随曲线</button><button type="button" data-diff="total">所选合计</button></div>'+
     '<div class="sd-current"><strong data-diff="stamp"></strong><span>对照 − 参考</span></div>');
   key.className='sd-key';
   key.innerHTML='<div class="sd-direction"><span>− 减少</span><span>不变</span><span>+ 增加</span></div>'+
     '<div data-diff="scale"></div><div data-diff="legend"></div>';
   note.className='sd-info room-note';note.removeAttribute('aria-live');
   note.insertAdjacentHTML('beforebegin',
     '<div class="sf-nav sd-nav" data-diff="nav" hidden><button type="button" data-diff="prev" aria-label="上一个差值区间">‹</button>'+
     '<input data-diff="range" type="range" min="0" max="'+Math.max(0,m.points.length-1)+'" step="1" aria-label="选择平面图和对照曲线的共同区间">'+
     '<button type="button" data-diff="next" aria-label="下一个差值区间">›</button></div>');
   note.insertAdjacentHTML('afterend','<div class="sd-status" role="status" data-diff="status"></div>'+
     '<button type="button" data-diff="retry" hidden>重试差值</button>'+
     '<details class="sd-detail"><summary>逐间读数与导出</summary><div data-diff="list"></div>'+
     '<button type="button" data-diff="csv" disabled>导出各层当前差值 CSV</button></details>');
   const details=wrap.querySelector('.sd-detail'),range=el('range');
   const counts=document.createElement('div');counts.className='room-key';counts.hidden=true;
   const overview=document.createElement('div');overview.className='room-total';overview.hidden=true;
   plane.before(overview);
   plane.after(counts,note);
   const identity=JSON.stringify([d.left.ref,d.right.ref,metric,d.grain,r.start,r.end,level,c.pending?.zone]);
   const selection=st.roomMap;
   if(selection.inspected?.key!==identity)selection.inspected=null;
   const inspected=()=>selection.inspected&&visible.find(x=>x.id===selection.inspected.id);
   const nodes=new Map([...wrap.querySelectorAll('[data-tm-object]')].map(node=>[node.dataset.tmObject,
     {node,sub:node.querySelector('.tm-sub'),title:node.querySelector('title')}]));
   let hover=null,page=null,keyPage=null,generation=0,prev='',frame=new Map(),time='',lastScale='';
   const mode=()=>both&&c.delta==='point'?'point':'total';
   const when=()=>mode()==='point'?fullLabel(m.points[c.plot.point??0],d.grain):
     (r.start===r.end?r.start:r.start+' 至 '+r.end)+' 合计';
   const desired=()=>mode()==='point'?(c.plot.point??0):0;
   const unchanged=()=>c.pending&&c.pending.grain===d.grain&&c.pending.start===r.start&&c.pending.end===r.end;
   function summary(room){
     const v=room&&frame.get(room.id);
     if(!room)return '点有数值的房间可重新选择对照对象，点其他房间可查看原因。';
     if(!v)return '';
     if(!v.available)return room.id+' · '+RoomState.caption(v.status,true)+'　'+v.reason;
     const n=x=>x===0?'0':signed(x,5).slice(1);
     return room.id+'　差值 '+signed(v.delta,5)+' kWh'+(v.delta===0?(v.left===0?'（两侧均为 0）':'（两侧相同）'):'')+'\n参考 '+n(v.left)+'　→　对照 '+n(v.right)+' kWh';
   }
   function inspect(room){
     hover=room;
     const item=hover||inspected()||chosen;
     const detail=summary(item);
     note.textContent=detail;
     note.hidden=!detail;
     const value=frame.get(item?.id);
     note.dataset.state=value?.available?RoomState.valueState(value.delta):value?.status||'';
     note.title=value?.available?'参考 '+value.left+' kWh，对照 '+value.right+' kWh，差值 '+value.delta+' kWh':'';
   }
   function explain(room){
     const reading=frame.get(room.id);
     if(reading?.available||!reading&&!room.inspectOnly){
       selection.inspected=null;
       return false;
     }
     selection.inspected={key:identity,id:room.id};
     for(const [id,{node}] of nodes)node.toggleAttribute('data-inspected',id===room.id);
     inspect(null);
     if(page)status();
     return true;
   }
   function list(){
     if(!details.open)return;
     el('list').innerHTML='<span>本层 · 参考 → 对照 · kWh</span>'+visible.map(room=>{
       const v=frame.get(room.id);
       return '<button type="button" data-room="'+escText(room.id)+'"><b>'+escText(room.id)+'</b>'+(v?.available?
         '<strong>'+escText(signed(v.delta,5))+'</strong><span>'+escText(v.left)+' → '+escText(v.right)+'</span>':
         '<strong>'+escText(RoomState.caption(v?.status,true))+'</strong><span>'+escText(v?.reason||'—')+'</span>')+'</button>';
     }).join('');
   }
   el('list').onclick=ev=>{
     const button=ev.target.closest('button[data-room]');
     if(!button||!active())return;
     const node=nodes.get(button.dataset.room)?.node;
     node?.dispatchEvent(new MouseEvent('click',{bubbles:true}));
   };
   function paint(){
     const states=[];
     for(const room of visible){
       const {node,sub,title}=nodes.get(room.id),p=frame.get(room.id);
       if(p?.available){
         const {color,ink}=page.colors[mode()].at(p.delta);
         node.style.setProperty('--sf-color',color);node.style.setProperty('--sf-ink',ink);
         node.dataset.sfValue=p.delta;
       }else{
         node.style.removeProperty('--sf-color');node.style.removeProperty('--sf-ink');
         delete node.dataset.sfValue;
       }
       const state=p?.available?RoomState.valueState(p.delta):p?.status;
       if(state){RoomState.mark(node,state);states.push(state);}
       else delete node.dataset.roomState;
       node.toggleAttribute('data-inspected',room.id===selection.inspected?.id);
       const label=p?.available?signed(p.delta):RoomState.short[state]||'—';
       if(sub)ThermalMap.setReading(sub,label);
       const tip=[room.id,m.label,time,p?.available?'参考 '+p.left+'，对照 '+p.right+'，差值 '+p.delta+' kWh':p?.reason||'待核对'].join(' · ');
       node.setAttribute('aria-label',tip);title.textContent=tip;
     }
     RoomState.key(counts,states,true);
     RoomState.overview(overview,page?[...frame.values()].map(v=>v.available?RoomState.valueState(v.delta):v.status):[],true);
     inspect(hover);list();
   }
   function clear(message,retry=false){
     page=null;prev='';lastScale='';frame.clear();
     key.hidden=true;el('csv').disabled=true;el('stamp').textContent=time;
     el('status').textContent=message;el('retry').hidden=!retry;
     el('status').dataset.error=String(retry);
     if(retry)for(const room of all)frame.set(room.id,{status:'conflict',reason:message});
     paint();
   }
   function status(){
     const ok=visible.filter(x=>frame.get(x.id)?.available).length;
     const invalid=[...page.data.values()].some(x=>x.invalid);
     const help=inspected()?'已保留'+(c.pending.zone==='building'?'整栋':c.pending.zone)+'的对照选择。':
       ok===visible.length?'':'点房间查看原因。';
     el('status').textContent=ok===visible.length&&!invalid&&!help?'':
       '本层 '+ok+' / '+visible.length+' 间有值。'+help+(invalid?'部分读数未通过核对。':'');
     el('status').dataset.error=String(invalid);
     el('retry').hidden=!invalid;
   }
   function render(){
     const scope=mode(),point=scope==='point',at=desired()-page.offset;
     if(prev===scope+at)return;
     prev=scope+at;time=when();el('stamp').textContent=time;
     if(lastScale!==scope){
       lastScale=scope;
       const colors=page.colors[scope];
       key.hidden=!colors;
       if(colors){
         const scale=el('scale');
         scale.innerHTML=colors.legend;
         const flat=scale.querySelector('.sf-flat'),bar=scale.querySelector('.sf-gradient');
         if(bar)bar.style.background=colors.paint;
         if(flat)flat.querySelector('i').style.background=colors.allZero?'white':colors.paint;
         key.firstElementChild.hidden=!!flat;
         el('legend').textContent='各层共用色标'+(point?'，随时间移动保持不变':'')+'。';
       }
     }
     frame=new Map();
     for(const room of all){
       const row=page.data.get(room.id);
       frame.set(room.id,!row?RoomState.pairGap(room,paired?.get(room.id)):!row.available?row:
         {available:true,...(point?{left:row.left[at],right:row.right[at],delta:row.delta[at]}:row.total)});
     }
     status();
     el('csv').disabled=!page.colors[scope];
     paint();
   }
   async function request(offset,force){
     const seq=++generation,result=new Map();
     keyPage=offset;
     clear('正在核对两批房间读数…');
     try{
       for(let i=0;i<good.length;i+=64){
         const group=good.slice(i,i+64);
         const body={left:d.left.ref,right:d.right.ref,metric,grain:d.grain,start:r.start,end:r.end,
           zones:group.map(x=>rooms.get(x.id)),offset};
         const value=await t.memo('difference',body,force);
         if(seq!==generation||!active())return;
         const rows=validate(value,d,m,body,group);
         group.forEach((x,j)=>result.set(x.id,rows[j]));
       }
       const valid=[...result.values()].filter(v=>v.available);
       function scale(key){
         if(!valid.length)return null;
         const high=valid.reduce((a,x)=>Math.max(a,key==='total'?Math.abs(x.total.delta):x.extent),0);
         const neutral=high>0&&high<=d.zero_tolerance_J/3600000;
         const colors=SavedField.scale({signed:true,fmt:signed,unit:'kWh'},0,neutral?0:high);
         colors.allZero=high===0;
         if(neutral)colors.legend='<div class="sf-flat"><i></i>差值在零值容差内，保留微小读数</div>';
         return colors;
       }
       page={offset,data:result,colors:{point:scale('point'),total:scale('total')}};
       render();
     }catch(err){
       if(seq===generation&&active())clear((err.message||'暂时读不到差值。')+' 原曲线可独立查看。',true);
     }
   }
   function sync(force=false){
     if(!active())return;
     const i=desired();
     el('point').setAttribute('aria-pressed',String(mode()==='point'));
     el('total').setAttribute('aria-pressed',String(mode()==='total'));
     const ready=unchanged()&&(!m.available||c.pin==null);
     el('nav').hidden=mode()!=='point'||!ready||d.zone!==c.pending?.zone;
     if(!ready||!good.length){
       generation++;keyPage=null;time='';
       clear(!good.length?'两批没有位置可核实的共同房间。':c.pin!=null?'请核对所选区间。':'日期或频率已更改，更新对照后显示差值。');
       return;
     }
     time=when();
     range.value=i;range.setAttribute('aria-valuetext',time);el('prev').disabled=i===0;el('next').disabled=i===m.points.length-1;
     const width=Math.min(12000,Math.floor(120000/Math.min(64,good.length)));
     const offset=Math.floor(i/width)*width;
     if(force||keyPage!==offset)void request(offset,force);
     else if(page)render();
     else el('stamp').textContent=time;
   }
   for(const k of ['point','total'])el(k).onclick=()=>{c.delta=k;c.refreshLink?.();sync();};
   el('retry').onclick=()=>sync(true);
   range.oninput=()=>c.seek?.(Number(range.value));
   el('prev').onclick=()=>c.seek?.(desired()-1);
   el('next').onclick=()=>c.seek?.(desired()+1);
   details.ontoggle=()=>{if(active())list();};
   el('csv').onclick=()=>{
     if(!page||!active()||!unchanged())return;
     const notes=[...d.warnings,LayerHistory.text(d.left,'参考'),LayerHistory.text(d.right,'对照')].filter(Boolean).join(' ');
     const source=['left','right'].flatMap(k=>[d[k].city,d[k].ref.batch,d[k].ref.index,d[k].ref.sha,d[k].sql_sha256]);
     const name=['房间差值',metric,r.start,r.end,mode()==='point'?d.grain+'-'+desired():'累计'].join('-');
     downloadResultCsv(name+'.csv',[
       ['房间','楼层','指标','时段','参考 (kWh)','对照 (kWh)','对照减参考 (kWh)','缺项说明','查看频率',
         ...['参考','对照'].flatMap(k=>['地点','批次','算例序号','结果摘要','结果库指纹'].map(s=>k+s)),'核对说明','读数状态'],
       ...all.map(room=>{
         const v=frame.get(room.id);
         return [room.id,room.floor==null?'':room.floor+1,m.label,time,v?.left??'',v?.right??'',v?.delta??'',
           v?.reason||'',mode()==='total'?'累计':d.grain,...source,notes,
           RoomState.caption(v?.available?RoomState.valueState(v.delta):v?.status,true)];
       })]);
   };
   return {sync,inspect,explain};
 }
 return {mount,validate};
})();
