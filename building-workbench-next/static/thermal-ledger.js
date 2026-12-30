'use strict';
const ThermalLedger=(()=>{
 const n=v=>Number(v).toLocaleString('zh-CN'),e=x=>esc(String(x??''));
 const group={sensible:'房间冷热',supply:'送风与除湿',comfort:'室内温湿度',actions:'温控过程',roof:'屋面与外墙'};
 const freq={Monthly:'逐月',Daily:'逐日',Hourly:'逐时',Timestep:'逐步'};
 const title={ready:'可以直接查看',partial:'只保存了部分数据',changed:'温控条件已改变',scope:'需要逐项核对',unknown:'仍有记录待核对',none:'没有匹配的已核验结果'};
 const action=(name,label,look='')=>`<button type="button" class="${look}" data-therm-action="${name}">${label}</button>`;
 const link=(href,label,primary=false)=>href?`<a target="_blank" class="tl-link${primary?' main':''}" rel="noopener" href="${e(href)}">${e(label)}<span aria-hidden="true"> ↗</span></a>`:'';
 function where(src){
   return `${e(src.name)} · v${src.revision} · 批次尾号 ${e(src.batch.slice(-8))} · 算例 ${1+src.index}`;
 }
 function table(data){
   return data.groups.map(g=>`<div class="tl-group"><b>${e(group[g.group])}</b>${g.fields.map(f=>{
      const tags=[f.direct?`原有 ${n(f.direct)}`:'',f.derived?`可汇总 ${n(f.derived)}`:''].filter(Boolean);
      return `<div class="tl-item"><span>${e(f.label)} <small>${freq[f.frequency]}</small></span>
       <span>${tags.join(' · ')} ${f.missing?`<span class="tl-lack">缺 ${n(f.missing)}</span>`:''}</span>
       ${f.href?link(f.href,f.direct+f.derived>1?'查看读数':'打开记录'):`<small>${e(f.reason||'缺少记录')}</small>`}</div>`;
   }).join('')}</div>`).join('');
 }
 function panel(entry,changed){
   if(changed)return '<div class="tl-intro">温控或固定测点有修改。保存新版本后核对，旧结果仍可单独查看。</div>';
   if(!entry||entry.busy)return '<div class="tl-intro" role="status">正在核对本工作区已有结果，可先收起…</div>';
   if(entry.error)return `<div class="th-warning">已有结果仍未核清。${e(entry.error)} ${action('stock','重新核对')}</div>`;
   const data=entry.data;
   if(!data||data.state==='empty')return '';
   const best=data.best;
   const tested=!!best&&data.state!=='unknown';
   const can=!!best&&data.can_skip;
   const native=S.boot?.external_reuse&&S.saved?.factors?.building?.definition_status==='checked_energyplus_import';
   const titleText=(native?'本地批次 · ':'')+(title[data.state]||'需要再核对');
   const missing=best&&data.missing?[...new Set(data.groups.flatMap(g=>g.fields.filter(f=>f.missing).map(f=>f.label)))]:[];
   const list=missing.length?`<p class="tl-lack">缺少${missing.slice(0,5).map(e).join('、')}${missing.length>5?'等 '+missing.length+' 项':''}。${tested?'其他同工况原件也缺少时，再按需补算。':''}</p>`:'';
   const deferred=data.deferred||[];
   return `<aside class="tl-result ${can?'tl-ok':''}" data-coverage="${e(data.state)}">
    <div class="tl-top"><div><b>${e(titleText)}</b>
     ${best?`<span>原有 ${n(data.direct)} 条 · 可汇总 ${n(data.derived)} 条${data.missing?` · 本批缺 ${n(data.missing)} 条`:''}</span>`:''}
    </div>${best&&data.direct+data.derived?link(best.href,can?'直接查看已有结果':'查看已有部分',true):''}</div>
    <p>${can?'所选研究指标都能从这一批查看，不用重新计算。另行生成新输入时，预算会按整份输入核对。':e(data.reason)}</p>
    ${native?`<div class="ar-x-entry"><span>本地整份算例在准备预算时核对。这里只查外部已有指标。</span>${action('external-reuse','查外部历史文件')}</div>`:''}
    ${list}
    ${best?.not_applicable?`<p>${n(best.not_applicable)} 间采用双设定点，原启停指令不适用。</p>`:''}
    ${best?LayerHistory.render(best)+`<p class="tl-src">${where(best)}</p>`:''}
    ${deferred.length?`<div class="tl-more">${deferred.map(d=>`<p>${e(d.reason)} ${link(d.href,'核对原结果')}</p>`).join('')}
     ${deferred.some(d=>d.bytes>0)?action('stock-large','包含大库再核对'):''}</div>`:''}
    <div class="tl-foot">${best||data.issues?.length?`<details ${entry.visible?'open':''} data-stock-detail><summary>逐项看来源和缺项</summary>
     ${best?table(data):''}
     ${data.sources.filter(s=>s.batch!==best?.batch||s.index!==best?.index).map(s=>`<p>${where(s)}${LayerHistory.badge(s)} · ${n(s.direct+s.derived)}/${n(s.total)} 条可读 ${s.direct+s.derived?link(s.href,'打开该批次'):''}</p>`).join('')}
     ${(data.issues||[]).map(issue=>`<p>${e(issue)}</p>`).join('')}
     <small>同一来源内核对，不拼接不同批次。汇总只从较细记录生成。只核查本工作区已登记的结果。</small></details>`:''}
     ${action('stock','重新核对','th-link')}</div>
   </aside>`;
 }
 function paired(p,d,info){
   const data=info.paired,control=data.controls;
   const thermostat=control?e(ThermalFlow.describe(control))+(control.zones?.length?' · '+e(control.zones.join('、')):''):'按保存的启停温控';
   const period=data.schedule==='always'?'全天可用':data.schedule==='custom'?'按已保存的分时作息':'沿用房间作息';
   function side(key,name,condition){
     const row=data[key],jobs=d.cases.filter(c=>c.mode===key&&!c.reusable).length;
     const state=!jobs?'复用原结果':jobs===row.cases?'待算 '+n(jobs)+' 份':'复用 '+n(row.cases-jobs)+' 份 · 待算 '+n(jobs)+' 份';
     const items=Object.entries(row.frequencies).map(([k,f])=>`${e(group[k])} · ${e(freq[f])}`);
     return `<div class="ar-side"><div><strong>${name}</strong><span>${state}</span></div>
       <p>${condition}</p>
       ${items.length?`<p>${items.join('　')}</p>`:''}
       ${row.zones.length?`<p>所选房间　${e(row.zones.join('、'))}</p>`:''}
       ${row.surfaces.length?`<p>所选表面　${e(row.surfaces.join('、'))}</p>`:''}
       <small>${row.count?`本次加选涉及 ${n(row.count)} 条序列 · ${n(row.points)} 个读数`:'使用主结果与原有测点，未加选其他指标'}</small>
     </div>`;
   }
   return `<section class="tl-budget"><h4>温控和自然室温分别记录什么 · v${e(p.revision)}</h4>
    <div class="ar-sides">${side('controlled','温控',thermostat+' · '+period)}
    ${side('natural','自然室温','关闭主动供暖、制冷与除湿，保留其余建筑和气象条件。')}</div></section>`;
 }
 function summary(p,d){
   const info=d?.thermal_summary;
   if(!info)return '';
   if(info.paired&&d.reuse_review)return paired(p,d,info);
   const record=info.recording,mode=info.control;
   const control=info.natural?'自然室温':mode?`${e(ThermalFlow.describe(mode))} · ${mode.zones?.length?e(mode.zones.join('、')):'全部空调房'}`:'按保存的启停温控';
   const period=info.schedule==='always'?'全天可用':info.schedule==='custom'?'按已保存的分时作息':'沿用房间作息';
   const spec=info.plan;
   return `<section class="tl-budget">
    <h4>本次将按这些条件运行 · v${p.revision}</h4>
    <p>${control}${info.natural?'':' · '+period}${info.both?'。另有自然室温算例。':''}</p>
    ${spec?`<p>${Object.entries(spec.frequencies).map(([k,f])=>`${e(group[k])} <b>${freq[f]}</b>`).join('　')}</p>
    ${spec.zones.length||spec.surfaces.length?`<p>${spec.zones.length?'温湿度与过程 · '+e(spec.zones.join('、')):''} ${spec.surfaces.length?'表面 · '+e(spec.surfaces.join('、')):''}</p>`:''}
    <p>清单共 ${n(record.count)} 条研究序列、${n(record.points)} 个读数，已扣除重复请求。${d.needs_compute?'整份输入尚需计算 '+n(d.needs_compute)+' 项。':'可复用已核验的计算结果。'}</p>`:''}
    <small>本页按完整输入和执行条件匹配。能从旧结果查看某个指标，并不代表整份新清单都可复用。</small>
   </section>`;
 }
 return {panel,summary};
})();
