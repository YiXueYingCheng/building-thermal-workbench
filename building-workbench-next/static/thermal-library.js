'use strict';
const ThermalLibrary=(()=>{
 const e=v=>esc(String(v??''));
 const valid=Number.isFinite;
 const n=v=>!valid(v)?'缺项':(Math.abs(v)<.005&&v!==0?(v<0?'−':'')+'<0.01':v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}));
 const delta=(a,b)=>valid(a)&&valid(b)?b-a:null;
 const plus=v=>!valid(v)?'缺项':(v>1e-8?'+':'')+n(Math.abs(v)<1e-8?0:v);
 const percent=(a,b,tol)=>valid(a)&&valid(b)&&valid(tol)&&tol>=0&&a>tol?plus(100*((b-a)/a))+'%':'';
 const json=v=>e(JSON.stringify(v));
 const variables=[['zt','房间显热合计'],['ss','送风显热合计'],['sl','送风除湿潜热'],['hl','送风加湿潜热'],['st','送风冷热总量']];
 const ref=r=>r&&typeof r.batch_id==='string'&&Number.isSafeInteger(r.index)&&/^[a-f0-9]{64}$/.test(r.result_sha256)?{batch:r.batch_id,index:r.index,sha:r.result_sha256}:null;
 const openBtn=(r,label,cls='')=>`<button type="button" class="${cls}" data-hx-open="${json(r)}">${e(label)}</button>`;
 function result(row){
   const r=ref(row?.evidence);
   if(!r||row.accepted===false||row.evidence?.data_retention?.mode==='summary_retained'||!['passed','reused'].includes(row.status))return '';
   return `<aside class="hx-entry"><div><strong>冷热、除湿与房间温湿度</strong><p>查原始读数，或按房间看超温时长和温控动作。未保存的项目会标明。</p></div><div class="sx-actions">${SavedStudy.entry(r)}${SavedStudy.entry(r,"map")}${SavedStudy.entry(r,"compare",row.mode==='natural'?'温控与自然室温对照':'')}${openBtn(r,'查看热湿结果')}</div></aside>`;
 }
 const pairStates=new Map();
 function pair(site,data){
   if(!site||site.status!=='paired'||data?.common_months||data?.metric==='temperature')return '';
   const left=ref(site.left_evidence),right=ref(site.right_evidence);
   if(!left||!right)return '';
   const tips=site.step_waiver||site.pairing_basis!=='严格配对';
   if(tips)return `<aside class="hx-entry"><div><strong>分开查看双方热湿记录</strong><p>本对照含跨步长豁免，不能直接沿用到新增的热湿指标。</p></div><div>${openBtn(left,'查看参考侧')}${openBtn(right,'查看研究侧')}</div></aside>`;
   const body={left,right,site_id:site.site_id},key=JSON.stringify(body);
   const box=pairStates.get(key);
   return `<div class="hx-pair" data-hx-panel="${e(key)}">${pairHTML(box)}</div>`;
 }
 function pairHTML(s){
   const top=`<div class="hx-entry"><div><strong>加上除湿，两个方案的排序会变吗？</strong><p>核对同一地点、同一时段的整栋记录，供暖和制冷按正值相加。</p></div><button type="button" data-hx-read ${s?.loading?'disabled':''}>${s?.loading?'正在读两侧记录…':s?.data?'重新核对':s?.error?'重新读取':'比较显热和潜热'}</button></div>`;
   if(!s?.data)return top+(s?.error?`<p role="alert" class="warning">${e(s.error)}</p>`:'');
   const {left:a,right:b}=s.data;
   const labels=['参考 · '+a.name,'研究 · '+b.name];
   const stamp=side=>`<div><b>${e(side.name)} · ${e(side.ref.batch.slice(-8))}</b>${variables.map(([k,label])=>`<p>${label} · ${e(side.sources[k]?.source_label||side.missing[k]||'缺项')}</p>`).join('')}</div>`;
   return top+`<section class="hx-data">${grid(a.values,b.values,labels,s.data.zero_tolerance_J/3.6e6)}
    <div class="hx-links">${openBtn(a.ref,'查看参考侧原记录')}${openBtn(b.ref,'查看研究侧原记录')}</div>
    <details><summary>核对两侧来源与缺项</summary><div class="hx-sides">${stamp(a)}${stamp(b)}</div></details></section>`;
 }
 async function readPair(panel){
   const key=panel.dataset.hxPanel,old=pairStates.get(key);
   if(old?.loading)return;
   const s={loading:true};pairStates.set(key,s);
   function draw(){document.querySelectorAll('[data-hx-panel]').forEach(el=>{if(el.dataset.hxPanel===key)el.innerHTML=pairHTML(s);});}
   draw();
   try{s.data=await api('/api/thermal/ledger',JSON.parse(key));}
   catch(err){s.error=err.message;}
   finally{s.loading=false;draw();}
 }
 function grid(a,b,names,tol){
   const dir=delta(a.zt,b.zt),total=delta(a.st,b.st);
   const reverse=valid(dir)&&valid(total)&&Math.abs(dir)>1e-7&&Math.abs(total)>1e-7&&dir*total<0;
   const differences=variables.map(([k,label])=>{
     const l=a[k],r=b[k],dx=delta(l,r),ratio=percent(l,r,tol);
     return `<tr${k==='st'?' class="hx-total"':''}><th scope="row">${label}</th><td>${e(n(l))}</td><td>${e(n(r))}</td><td><b>${e(plus(dx))}</b>${ratio?`<small>${e(ratio)}</small>`:''}</td></tr>`;
   }).join('');
   const outcome=(diff,k)=>`${k}${diff>1e-7?'增加':diff< -1e-7?'减少':'持平'}${Math.abs(diff)>1e-7?' '+e(n(Math.abs(diff)))+' kWh':''}`;
   const full=valid(total)&&valid(dir);
   const headline=full?`${outcome(dir,'房间显热')}，${outcome(total,'送风冷热总量')}。`:'缺少完整的显热或送风总量记录，无法判断两种口径的排序。';
   return `<div class="hx-finding${reverse?' hx-alert':''}" role="status"><strong>${reverse?'排序反转 · ':''}${e(names[1])} 相对 ${e(names[0])}</strong> ${headline}</div>
    <div class="hx-scroll"><table class="hx-matrix"><thead><tr><th scope="col">整栋需求 / kWh</th><th scope="col">${e(names[0])}</th><th scope="col">${e(names[1])}</th><th scope="col">变化</th></tr></thead><tbody>${differences}</tbody></table></div>
    <p class="hx-note">变化率以参考侧为基准，参考为零或接近零时不算比例。加湿与除湿分开列，缺项不计为零。这些热量不能直接当作设备耗电量。</p>`;
 }
 document.addEventListener('click',ev=>{
   const b=ev.target.closest?.('[data-hx-open],[data-hx-read]');if(!b)return;
   ev.preventDefault();ev.stopPropagation();
   if(b.dataset.hxOpen){ThermalView.open(JSON.parse(b.dataset.hxOpen));return;}
   readPair(b.closest('[data-hx-panel]'));
 },true);
 return {result,pair};
})();
