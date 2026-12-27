'use strict';
// Record availability and actual values are separate. A stored column is
// evidence for a frequency, never for a particular reading (including zero).
const RoomState=(()=>{
 const names={direct:'已保存',derived:'可汇总',value:'非零',zero:'零值',not_applicable:'不适用',missing:'未保存',
   coarse:'仅较粗频率',conflict:'待核对',pending:'读取中'};
 const short={not_applicable:'非空调',missing:'未存',coarse:'频率粗',conflict:'核对',pending:'…'};
 const caption=(s,pair=false)=>s==='zero'?(pair?'差值为 0':'读数为 0'):s==='value'?(pair?'有差值':'有读数'):names[s]||names.conflict;
 const isGap=s=>['not_applicable','missing','coarse','conflict'].includes(s);
 const valueState=v=>!Number.isFinite(v)?'conflict':v===0?'zero':'value';
 const roomLabel=r=>r.conditioning==='conditioned'?'空调房':r.conditioning==='unconditioned'?'非空调房':'';
 function systemGap(r){
   if(r.conditioning==='unconditioned'&&!r.systems?.length)
     return {state:'not_applicable',label:'不适用',reason:(r.conditioning_reason||'原模型未给这间房配置空调。')+'没有相应的冷热量，单独加选输出也不会产生这项读数。'};
   if(r.systems?.length!==1||['unknown','unconditioned'].includes(r.conditioning))
     return {state:'conflict',label:'待核对',reason:r.systems?.length>1?'这个房间对应多个系统，无法确定应读取哪一条单系统记录。':
       r.conditioning==='unknown'&&r.conditioning_reason||'无法确认这个房间和空调系统的对应关系。'};
   return null;
 }
 function pairGap(room,peer){
   if(!room?.shape||room.unpaired||!peer?.shape)
     return {status:'conflict',reason:'两侧的房间编号、楼层高度或轮廓无法对应。'};
   const l=roomLabel(room),r=roomLabel(peer);
   if(l&&r&&[room,peer].some(x=>x.conditioning==='unconditioned')){
     const reason=l===r?'参考和对照都未给这间房配空调，没有可比较的冷热量。':
       (l==='非空调房'?'参考侧未配空调，对照侧配有空调。':'参考侧配有空调，对照侧未配空调。')+'两侧不能相减。';
     return {status:'not_applicable',reason};
   }
   return {status:'conflict',reason:!l&&room.conditioning_reason?'参考侧 · '+room.conditioning_reason:
      !r&&peer.conditioning_reason?'对照侧 · '+peer.conditioning_reason:'无法确认两侧房间及设备的对应关系。'};
 }
 // Each SVG owns its paint server. Hidden dialogs can coexist on one page.
 let next=0;
 function mark(node,state){
   if(node.dataset.roomState===state)return;
   node.dataset.roomState=state;
   if(state!=='not_applicable')return;
   const svg=node.ownerSVGElement;
   if(!svg||svg.dataset.roomPattern)return;
   const key='room-hatch-'+(++next);
   svg.dataset.roomPattern=key;
   svg.insertAdjacentHTML('afterbegin','<defs><pattern id="'+key+'" patternUnits="userSpaceOnUse" width="9" height="9">'+
     '<rect width="9" height="9" fill="#f4f6f6"/><path d="M-1 1L1 -1 M0 9L9 0 M8 10L10 8" fill="none" stroke="#b8c2c7" stroke-width="1.8"/></pattern></defs>');
   svg.style.setProperty('--room-hatch','url(#'+key+')');
 }
 function key(host,states,pair=false,natural=false){
   if(!host)return;
   const counts=new Map();
   for(const s of states)counts.set(s,(counts.get(s)||0)+1);
   const order=Object.keys(names).filter(k=>counts.has(k));
   const signature=order.map(k=>k+counts.get(k)).join(':');
   if(host.dataset.counts===signature)return;
   host.dataset.counts=signature;
   host.hidden=!states.length;
   const words={value:pair?'有差值':'非零',zero:pair?'差值为 0':'零值',not_applicable:natural?'不适用':'非空调房'};
   host.innerHTML='<strong>本层</strong>'+order.map(k=>'<span data-room-key="'+k+'">'+(words[k]||names[k])+' <b>'+counts.get(k)+'</b></span>').join('');
   host.setAttribute('aria-label','本层各状态的房间数');
 }
 function overview(host,states,pair=false,natural=false){
   if(!host)return;
   host.hidden=states.length===0;
   const counts={};
   for(const s of states)counts[s]=(counts[s]||0)+1;
   const have=(counts.zero||0)+(counts.value||0);
   const parts=['全楼 '+states.length+' 间'];
   if(have)parts.push((pair?'可比较 ':'有读数 ')+have+(counts.zero?'（'+(pair?'零差值 ':'零值 ')+counts.zero+'）':''));
   for(const k of ['not_applicable','missing','coarse','conflict','pending']){
     if(counts[k])parts.push((k==='not_applicable'&&!natural?'非空调房':names[k])+' '+counts[k]);
   }
   const next=parts.join(' · ');
   if(host.textContent!==next)host.textContent=next;
 }
 return {names,short,isGap,caption,valueState,roomLabel,systemGap,pairGap,mark,key,overview};
})();
