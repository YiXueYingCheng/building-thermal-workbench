'use strict';

// All dates are EnergyPlus local simulation dates. Selection never triggers a new calculation.
const roofPeaks=(()=>{
 const series=['solar','outside','air'];
 const titles={solar:'日照',outside:'外表面',air:'相邻热区'};
 const unit=k=>k==='solar'?'W/m²':'°C';
 const caption=r=>r.surface?'仅 '+r.surface:'整栋 · '+Object.keys(r.roofs).length+' 面室外屋面';
 const value=(p,k)=>p?p.value.toFixed(2)+' '+unit(k):'缺少逐步记录';
 const delay=(a,b,n)=>n==null?a+'与'+b+'的峰值时差无法确定':n===0?a+'与'+b+'同时达峰':a+'比'+b+(n>0?'晚':'早')+Math.abs(n)+' 分钟达峰';
 const significance=d=>[d.solar_tied?'各面日照峰值相同':'',d.margin>0?'与第二名相差 '+d.margin.toFixed(5)+' °C':''].filter(Boolean).join(' · ');
 const difference=a=>delay('外表面','日照',a.warming_minutes)+' · '+delay('室温','外表面',a.air_minutes);
 const scope=x=>JSON.stringify([x.inv.view_token,x.start,x.end,x.roof||'']);
 function section(x){
  const roofs=x.inv.objects?.surfaces.filter(s=>s.kind==='Roof'&&s.outdoors)||[];
  if(!roofs.length)return '';
  const entry=x.peaks?.key===scope(x)?x.peaks:null;
  const disabled=x.days.indexOf(x.start)>x.days.indexOf(x.end)||entry?.pending;
  return `<details data-rx-detail="roof" class="rp"><summary>哪面屋顶最热？ <span>日照、外表面与室温</span></summary>
    <div class="rp-tools"><label>比较范围<select data-roof-scope><option value="">全部室外屋面（${roofs.length} 面）</option>${roofs.map(r=>`<option ${x.roof===r.name?'selected':''} value="${esc(r.name)}">${esc(r.name)} · ${esc(r.zone)}</option>`).join('')}</select></label>
    <button class="primary" data-rx="peaks" ${disabled?'disabled':''}>${entry?.pending?'正在比较…':entry?.error?'重新核对':'比较同日峰值'}</button></div>
    <small>${esc(x.start)} 至 ${esc(x.end)} · 每 ${x.inv.step_minutes} 分钟的区间均值。可在「选择对象与时段」更改日期。</small>
    <div aria-live="polite">${entry?.pending?'正在核对模型与逐步记录，可以先返回。':entry?.error?'<p role="alert">'+esc(entry.error)+'</p>':entry?.data?report(entry.data):''}</div></details>`;
 }
 function winners(d){return d.rows.filter(r=>r.selected)}
 function report(r){
  const issue=r.missing.length?`<details data-rx-detail="gaps"><summary>缺少或无法确认 ${r.missing.length} 项 · 查看对象</summary>${r.missing.map(v=>`<p>${esc(v.surface)} · ${esc(v.object)} · ${titles[v.metric]} · ${esc(v.reason)}</p>`).join('')}</details>`:'';
  const days=r.days.map((d,i)=>{
   const hits=winners(d);
   return '<div class="rp-day"><b>'+d.date+'　'+(r.surface?'仅此单面':!d.ranked?'缺少外表面温度，无法判定整栋最高':hits.length>1?'并列最高':'外表面最热')+'</b>'+
    (hits.length?hits:d.rows).map(a=>`<div class="rp-card"><div><strong>${esc(a.surface)}</strong> · ${esc(a.zone)}
    ${a.outside?`<button data-roof-plot="${i}:${d.rows.indexOf(a)}">看曲线 ↗</button>`:''}</div>
    <div class="rp-values">${series.map(k=>{
      const p=a[k];return `<div><small>${titles[k]}</small><strong>${value(p,k)}</strong>${p?esc(p.intervals.join('、'))+(p.ties>1?' · '+p.ties+' 段并列':'')+(p.boundary?' · 日界':''):''}</div>`;
     }).join('')}</div>${a.outside?'<small>'+difference(a)+'</small>':''}</div>`).join('')+'<small>'+significance(d)+'</small></div>';
  }).join('');
  return `<p>${esc(caption(r))} · ${esc(r.acceptance_note)}</p>
   ${days||'<b>没有对应的逐步数据，无法比较。请先核对记录范围。</b>'}${issue}
   <p>${esc(r.note)} 时差按峰值区间结束时刻相减。精确排序不代表差异具有工程显著性。</p><div class="actions"><button data-rx="peaks-copy">复制峰值与来源</button>
   ${r.days.length?'<button data-rx="peaks-csv">导出各面峰值 CSV</button>':''}</div>`;
 }
 function exportRows(r){
  const rows=[['batch','index','summary_sha256','sql_sha256','scope','day','roof','zone','rank','metric','dictionary_id','unit','mean_peak','intervals','ties','boundary','acceptance']];
  for(const d of r.days)for(const a of d.rows)for(const k of series){
   const p=a[k];
   rows.push([r.batch,r.index,r.summary_sha256,r.sql_sha256,d.scope,d.date,a.surface,a.zone,r.surface?'单面':!d.ranked?'不可排名':a.selected?'最高':'其他',
    r.metrics[k][0],p?.variable,unit(k),p?.value,p?.intervals.join('、'),p?.ties,p?.boundary,r.acceptance_note]);
  }
  downloadResultCsv(r.city+'_屋面峰值_'+r.start+'_'+r.end+'.csv',rows);
 }
 function text(r){
  const params={batch:r.batch,index:r.index,sha:r.summary_sha256,start:r.start,end:r.end};
  if(r.surface)params.surface=r.surface;
  return [r.city+' · '+(r.surface?'仅 '+r.surface:'全部 '+Object.keys(r.roofs).length+' 面室外屋面')+' · '+r.start+' 至 '+r.end+' · 每 '+r.step_minutes+' 分钟',
   ...r.days.flatMap(d=>!d.ranked&&!r.surface?[d.date+' 数据不全，不能判定整栋最高']:winners(d).map(a=>[d.date,a.surface,a.zone,significance(d),difference(a),...series.map(k=>{
    const p=a[k];return titles[k]+' '+value(p,k)+(p?' #'+p.variable+' '+p.intervals.join('、')+(p.ties>1?' 并列 '+p.ties+' 段':'')+(p.boundary?' 日界':''):'');
   })].join(' · '))),
   '同日峰值以区间结束时间相减。精确排序不代表差异具有工程显著性。',
   ...r.missing.map(m=>m.surface+' '+m.object+' '+titles[m.metric]+' '+m.reason),r.note,r.acceptance_note,
   '结果 '+r.summary_sha256,'SQL '+r.sql_sha256,location.origin+'/api/result-timeline/roof-peaks?'+new URLSearchParams(params)].join('\n');
 }
 async function run(x,resume){
  const k=scope(x);
  const e=x.peaks={key:k,pending:true};
  resume(e);
  try{
   const params={sha:x.inv.summary_sha256,start:x.start,end:x.end};
   if(x.roof)params.surface=x.roof;
   e.data=await rtReadDetail(x.inv.batch,x.inv.index,x.inv.view_token,'roof-peaks',params);
  }catch(err){e.error=err.message}
  e.pending=false;resume(e);
 }
 return {section,run,exportRows,text,scope};
})();
