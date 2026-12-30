'use strict';
// Only the result being read can attest to its own layer order. A scheme,
// city, revision number or another result is never a substitute for its model.
window.LayerHistory=(()=>{
 const copy={
   legacy:['旧层序结果','按当时的输入保留，不能代表修正后的表现。'],
   corrected:['层序已核对','这份结果所用模型的原构造层序与来源一致。'],
   unknown:['层序待核','尚无足够依据确认这份结果所用模型的层序。'],
   native:['','']
 };
 const hash=value=>typeof value==='string'&&/^[0-9a-f]{64}$/.test(value);
 const escape=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 function check(source){
   const h=source?.layer_history;
   if(!hash(source?.model_sha256)||source.model_sha256!==h?.model_sha256||
      typeof h.status!=='string'||!Object.hasOwn(copy,h.status))return {status:'unknown',detail:''};
   return {status:h.status,detail:typeof h.detail==='string'?h.detail.trim():''};
 }
 function message(item,label){
   const [title,note]=copy[item.status];
   if(!title)return null;
   const explanation=item.status==='legacy'?[note,item.detail].filter(Boolean).join(' '):item.detail||note;
   return [(label?label+' · ':'')+title,explanation];
 }
 function block(item,label,link=''){
   const parts=message(item,label);
   return parts?'<div class="layer-history" role="note" data-layer-history="'+item.status+'"><strong>'+
     escape(parts[0])+'</strong> <span>'+escape(parts[1])+'</span>'+link+'</div>':'';
 }
 function render(source,label=''){return block(check(source),label);}
 function text(source,label=''){return message(check(source),label)?.join('，')||'';}
 function title(source){return copy[check(source).status][0];}
 function badge(source){
   const item=check(source),parts=message(item,'');
   return parts?'<span class="layer-history-badge" data-layer-history="'+item.status+'" title="'+
     escape(parts[1])+'">'+escape(parts[0])+'</span>':'';
 }
 function pair(left,right,labels=['参考','对照']){
   const a=check(left),b=check(right);
   if(a.status===b.status&&a.detail===b.detail)return block(a,labels.join('与'));
   const first=block(a,labels[0]),second=block(b,labels[1]);
   return first&&second?'<div class="layer-history-pair">'+first+second+'</div>':first+second;
 }
 function batch(row,compact=false){
   if(!row||!['passed','reused','review'].includes(row.status))return '';
   if(compact)return badge(row.evidence);
   const item=check(row.evidence),draft=row.layer_editor;
   if(row.status!=='passed'||item.status!=='legacy'||!draft||!/^draft_[a-f0-9]{32}$/.test(draft.record)||
       !Number.isSafeInteger(draft.revision)||draft.revision<1)return block(item,'');
   const url='/?panel=editor&record='+draft.record+'&revision='+draft.revision+'&layerCheck=1';
   return block(item,'',' <a target="_blank" rel="noopener" href="'+escape(url)+'">回原方案 v'+draft.revision+' 核对层序 ↗</a>');
 }
 function site(row){
   if(!row)return '';
   const {left_evidence:a,right_evidence:b}=row;
   if(row.status==='excluded'&&(!a||!b))return a?render(a,'参考'):b?render(b,'研究'):'';
   return pair(a,b,['参考','研究']);
 }
 function comparison(sites){
   const paired=sites.filter(row=>row.status==='paired');
   if(paired.length===1)return site(paired[0]);
   // A mixed comparison must not borrow a verdict from the first site.
   const counts={legacy:[0,0],unknown:[0,0],corrected:[0,0]};
   for(const row of paired)for(const [i,source] of [row.left_evidence,row.right_evidence].entries()){
     const n=counts[check(source).status];
     if(n)n[i]++;
   }
   return Object.entries(counts).map(([status,[a,b]])=>{
     const label=[a&&'参考 '+a+' 个地点',b&&'研究 '+b+' 个地点'].filter(Boolean).join('、');
     return label?block({status},label):'';
   }).join('');
 }
 function external(ctx,format=render){
   if(!ctx?.history)return '';
   const p=ctx.pair;
   if(p?.mode!=='bound'||!hash(p.history)||ctx.model?.sha256!==p.model||
      !p.token||ctx.selection?.proof!==p.token)return format(null);
   return format({model_sha256:p.model,layer_history:ctx.layer_history});
 }
 return {render,text,title,badge,pair,batch,site,comparison,external};
})();
