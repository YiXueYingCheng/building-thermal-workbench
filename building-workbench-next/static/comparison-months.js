const commonMonthMetrics = ['heating','cooling','total'];
const commonMonthChoices = new Map();

function monthPeriodText(p){
 return `${p[0]}月${p[1]}日—${p[2]}月${p[3]}日`;
}
function monthStartText(p,month){
 return p[0]===month && p[1]===1 ? '从本月1日起算并预热' : `从${p[0]}月${p[1]}日开始，连续运行至本月`;
}
function commonMonthSelection(d){
 const choice=commonMonthChoices.get(d.dataset_sha256);
 const month=d.common_months.months.find(m=>m.month===choice?.month) ?? (d.common_months.months.length===1?d.common_months.months[0]:null);
 const valid=month?.sites.filter(s=>!s.reason)||[];
 return {month,valid,site:valid.find(s=>s.site_id===choice?.site)||valid[0]};
}
function rememberCommonMonth(d,month,site){
 commonMonthChoices.delete(d.dataset_sha256);
 commonMonthChoices.set(d.dataset_sha256,{month,site});
 if(commonMonthChoices.size>4)commonMonthChoices.delete(commonMonthChoices.keys().next().value);
}
const monthColors={left:'#526e91',right:'#11715e'};
function monthContext(scope,month){
 const a=scope.left_period,b=scope.right_period;
 if(a[0]===b[0]&&a[1]===b[1])return `双方均从${a[0]}月${a[1]}日起算，各自预热。`;
 return `参考${monthStartText(a,month)}，研究${monthStartText(b,month)}。起算日期不同，月初负荷可能受此前运行影响。`;
}
function monthSeries(site){
 const rows=commonMonthMetrics.map(key=>({name:metricNames[key],left:site['left_'+key+'_kWh'],right:site['right_'+key+'_kWh']}));
 const peak=Math.max(...rows.flatMap(r=>[r.left,r.right]));
 return rows.map(r=>({...r,width:side=>peak>0?r[side]/peak:0}));
}
function monthChange(site,metric){
 const delta=site[metric+'_saved_kWh'],percent=site[metric+'_saved_percent'];
 const direction=delta>0?'降低':delta<0?'增加':'持平';
 const relative=delta!==0&&Number.isFinite(percent);
 return {label:`研究侧${metricNames[metric]}${direction}`,direction,
  value:format(Math.abs(relative?percent:delta)),unit:relative?'%':'kWh',
  note:relative?`相差 ${format(Math.abs(delta))} kWh`:delta!==0?'参考需求为零，按绝对差值显示':'两侧需求相同'};
}
function commonMonthLink(d,month,site,day){
 const req=comparisonRequest(),p=new URLSearchParams({panel:'compare',comparison:req.id,left_source:req.left_source,
  right_source:req.right_source,mode:req.mode,month:month.month,site:site.site_id,day,
  metric:monthDisplayMetric(d,site),dataset:d.dataset_sha256});
 return new URL('/?'+p,location.origin).href;
}
async function restoreMonthLink(p){
 const month=Number(p.get('month')),day=Number(p.get('day'));
 if(!p.get('dataset')||!p.get('site')||!Number.isInteger(month)||!Number.isInteger(day))throw Error('读数链接缺少地点、日期或结果标识。');
 if(!await showComparisonResults()||S.view!=='compare'||S.comparePage!=='results')return;
 const d=S.comparisonData,m=d?.common_months?.months.find(v=>v.month===month);
 const site=m?.sites.find(v=>v.site_id===p.get('site')&&!v.reason);
 if(!d||d.dataset_sha256!==p.get('dataset')||!site||day<1||day>m.days||monthDisplayMetric(d,site)!==p.get('metric')){
  S.comparisonData=null;S.comparisonReceipt=null;
  throw Error('原对照、地点或结果标识已变化，无法定位当日读数。请核对双方来源。');
 }
 rememberCommonMonth(d,month,site.site_id);
 const state=monthDailyState(d,m,site);
 Object.assign(state,{trendDay:day,pinned:true,pane:'trend'});
 requestAnimationFrame(()=>{if(currentMonthDaily()?.state===state)document.querySelector('month-load-trend')?.scrollIntoView({block:'center'});});
}
function monthOriginNote(state){
 if(!state.sources)return '';
 return ['left','right'].map((side,i)=>{
  const v=state.sources[side],warning=v.daily_source?.warning;
  return `${i?'研究':'参考'} · ${esc(rtDaySource(v))}${warning?`<span role="alert" class="warning">${esc(warning)}</span>`:''}`;
 }).join('　');
}
function monthSelectedIndices(pin){
 return ['left','right'].map(side=>{
  const ref=pin?.[side+'_evidence'];
  return ref?.original_failure?.index??ref?.index??'';
 });
}
function exportMonthDays(d,month,site,state,metric,day){
 if(!state.rows?.length||!state.sources)return;
 const field=metric+'_kWh';
 const keys=['地点','日期','参考_kWh','研究_kWh','参考减研究_kWh','地点编号','整栋显热需求','selected','核验数据标识'];
 const values=[site.site_id,metricNames[metric]];
 const refs=[];
 for(const side of ['left','right']){
  const tag=side==='left'?'参考':'研究',v=state.sources[side],src=v.daily_source;
  keys.push(...['所选来源','取值批次','取值索引(从0起)','结果摘要','SQL摘要','日值来源','原频率','记录间隔_min','核对提示'].map(k=>tag+k));
  refs.push(d[side].id,v.batch,v.index,v.summary_sha256,v.sql_sha256,rtDaySource(v),
   src?.source_frequency||v.frequency,src?.step_minutes??1440,src?.warning||'');
 }
 keys.push('参考所选索引(从0起)','研究所选索引(从0起)');
 refs.push(...monthSelectedIndices(d.sites.find(r=>r.site_id===site.site_id)));
 const rows=state.rows.map((r,i)=>[site.city,r.date,r.left[field],r.right[field],r.left[field]-r.right[field],
  ...values,Number(i===day-1),d.dataset_sha256,...refs]);
 downloadResultCsv(`${site.city}-${month.month}月-逐日${metricNames[metric]}.csv`,[keys,...rows]);
}

function monthQuestionText(d,month,site,row,metric,chart){
 const field=metric+'_kWh',delta=row.left[field]-row.right[field];
 const evidence=d.sites.find(s=>s.site_id===site.site_id);
 const lines=[
  `${site.city} · ${chart} · 整栋建筑${metricNames[metric]}（显热）`,
  `选中日期 ${row.date}，参考 ${format(row.left[field])} kWh，研究 ${format(row.right[field])} kWh。`,
  `当日差值（参考减研究）${delta>0?'+':''}${format(delta)} kWh，正值表示需求降低，负值表示增加。`,
  `图上范围 ${month.month} 月 1 日至 ${month.days} 日，每天一条；本月合计为参考 ${format(site['left_'+field])} kWh、研究 ${format(site['right_'+field])} kWh。`,
  monthContext(d.common_months,month.month)
 ];
 for(const side of ['left','right']){
  const record=d.records[side],source=evidence[side+'_evidence'];
  lines.push('',`${side==='left'?'参考':'研究'} · ${record.name} v${record.revision}（${record.id}）`,
   `原计算时段 ${monthPeriodText(d.common_months[side+'_period'])}，实际求解步长 ${site[side+'_step_minutes']} 分钟。`,
   `取值批次 ${source.batch_id} · 算例索引 ${source.index}`);
  const daily=monthDailyState(d,month,site).sources?.[side];
  if(daily)lines.push(rtDaySource(daily),...(daily.daily_source?.warning?[daily.daily_source.warning]:[]));
  const origin=monthRecalculation(side,evidence,site,true);
  if(origin)lines.push(origin);
 }
 if(chart==='逐日走势'&&typeof location!=='undefined'&&typeof comparisonRequest==='function')
   lines.push('本工作区只读位置 '+commonMonthLink(d,month,site,Number(row.date.slice(-2))));
 return lines.join('\n');
}

function copyMonthQuestion(d,month,site,row,metric,chart,input){
 return copyChartQuestion(chartPrompts.attach(monthQuestionText(d,month,site,row,metric,chart),input),
  `已复制 ${site.city} ${row.date} 的${metricNames[metric]}读数与来源${input?.value.trim()?'，含你的问题':''}。`);
}

function commonMonthChart(d,m,site){
 // Downloadable vector figure. Keep source periods and units with the figure when it leaves the page.
 const scope=d.common_months,change=monthChange(site,d.metric);
 const title=`${site.city} · ${m.month}月建筑显热需求`;
 const lines=title.match(/.{1,32}/gu)||[title];
 const top=34+(lines.length-1)*27;
 const groups=monthSeries(site).map((r,i)=>{
  const y=top+129+i*58;
  const pair=['left','right'].map((side,j)=>{
   const rowY=y+j*20;
   return `<line x1="144" x2="563" y1="${rowY}" y2="${rowY}" stroke="#edf1f1" stroke-width="8"/>
   <rect x="144" y="${rowY-4}" width="${419*r.width(side)}" height="8" rx="2" fill="${monthColors[side]}"/>
   <text x="704" y="${rowY+5}" text-anchor="end">${format(r[side])}</text>`;
  }).join('');
  return `<text x="28" y="${y+13}" font-weight="600">${r.name}</text>${pair}`;
 }).join('');
 return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 736 ${top+383}" width="736" height="${top+383}" role="img" aria-label="${esc(title)}" font-family="Segoe UI,Microsoft YaHei,sans-serif" font-size="14" fill="#203934">
 <title>${esc(title)}</title><rect width="100%" height="100%" fill="#fff"/>
 ${lines.map((line,i)=>`<text x="28" y="${34+27*i}" font-size="22" font-weight="650">${esc(line)}</text>`).join('')}
 <text x="28" y="${top+29}">${m.month}月1日至${m.month}月${m.days}日 · ${change.label} ${change.value} ${change.unit}</text>
 <line x1="28" x2="708" y1="${top+50}" y2="${top+50}" stroke="#d8e2de"/>
 <text x="28" y="${top+85}">需求量 / kWh</text>
 <rect x="550" y="${top+75}" width="14" height="9" rx="2" fill="${monthColors.left}"/><text x="571" y="${top+85}">参考</text>
 <rect x="636" y="${top+75}" width="14" height="9" rx="2" fill="${monthColors.right}"/><text x="657" y="${top+85}">研究</text>
 ${groups}<line x1="28" x2="708" y1="${top+289}" y2="${top+289}" stroke="#d8e2de"/>
 <g fill="#4e655b"><text x="28" y="${top+313}">参考 · ${monthPeriodText(scope.left_period)} · ${site.left_step_minutes} min</text>
 <text x="28" y="${top+335}">研究 · ${monthPeriodText(scope.right_period)} · ${site.right_step_minutes} min</text>
 <text x="28" y="${top+361}" font-size="13">${monthContext(scope,m.month)}</text></g></svg>`;
}
function monthTable(m){
 const rows=m.sites.map(s=>{
  const site=`${esc(s.city)}<small>参考 ${s.left_step_minutes??'—'} min · 研究 ${s.right_step_minutes??'—'} min</small>`;
  if(s.reason)return `<tr><th>${site}</th><td colspan="6" class="cm-reason">未纳入 · ${esc(s.reason)}</td></tr>`;
  return commonMonthMetrics.map((k,i)=>`<tr>${i===0?`<th rowspan="3">${site}</th>`:''}<th scope="row">${metricNames[k]}</th><td>${format(s['left_'+k+'_kWh'])}</td><td>${format(s['right_'+k+'_kWh'])}</td><td>${format(s[k+'_saved_kWh'])}</td><td>${format(s[k+'_saved_MJ_m2'])}</td><td>${s[k+'_saved_percent']==null?'—':format(s[k+'_saved_percent'])+'%'}</td></tr>`).join('');
 }).join('');
 return `<div class="table-scroll"><table class="table"><caption>差值按参考减研究计算，正值表示需求降低。</caption><thead><tr><th>地点 / 实际步长</th><th>需求</th><th>参考 / kWh</th><th>研究 / kWh</th><th>降低 / kWh</th><th>降低 / MJ/m²</th><th>降低率</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}
function monthDisplayMetric(d,site){
 if(d.metric==='total'){
  for(const [metric,other] of [['cooling','heating'],['heating','cooling']]){
   if(site['left_'+other+'_kWh']===0 && site['right_'+other+'_kWh']===0 &&
      (site['left_'+metric+'_kWh']>0||site['right_'+metric+'_kWh']>0))return metric;
  }
 }
 return d.metric;
}
function monthRecalculation(side,evidence,site,full=false){
 const source=evidence?.[side+'_evidence'],old=source?.original_failure;
 if(!old?.batch_id||!source.batch_id)return '';
 const ident=id=>full?id:'尾号 '+id.slice(-8);
 const role=side==='left'?'参考':'研究';
 const failure=old.status==='failed'?'执行失败':old.status==='interrupted'?'运行中断':'未取值';
 const step=n=>Number.isInteger(n)&&n>0?'（'+n+' 分钟）':'';
 return role+'原批次 '+ident(old.batch_id)+step(old.step_minutes)+failure+
  '，本月采用补算批次 '+ident(source.batch_id)+step(site[side+'_step_minutes'])+'。';
}
function commonMonthView(d){
 const scope=d.common_months,{month,valid,site}=commonMonthSelection(d);
 const buttons=scope.months.map(m=>`<button data-common-month="${m.month}" aria-label="比较共同的 ${m.month} 月" aria-pressed="${month?.month===m.month}">${m.month} 月</button>`).join('');
 const header=`<header class="cm-heading"><h3>共同月份负荷对比</h3><div class="cm-months" role="group" aria-label="选择比较月份">${buttons}</div></header>`;
 const periods=`<div class="cm-periods"><span><b>参考</b> ${monthPeriodText(scope.left_period)}${site?` · ${site.left_step_minutes} min`:''}</span><span><b>研究</b> ${monthPeriodText(scope.right_period)}${site?` · ${site.right_step_minutes} min`:''}</span></div>`;
 if(!month)return `<section class="cm-panel">${header}${periods}<p class="cm-note">${buttons?'选择双方完整覆盖的月份，查看负荷差值。':'双方没有共同覆盖的完整自然月。'}</p></section>`;
 const rows=month.sites.reduce((n,s)=>n+(s.reason?1:commonMonthMetrics.length),0);
 const csv=`<div><button data-common-month-export="csv">导出全部地点月表 CSV</button>
  <small>${month.month} 月 · ${month.sites.length} 个地点 · ${rows} 行。配对地点列供暖、制冷和合计，未纳入的地点列原因。</small></div>`;
 if(!site)return `<section class="cm-panel" id="selected-common-month">${header}${periods}<p>${month.month} 月没有可配对地点。</p><div class="cm-details">${monthTable(month)}</div><div class="cm-downloads">${csv}</div></section>`;
 const metric=monthDisplayMetric(d,site),change=monthChange(site,metric);
 const picker=valid.length>1?`<select id="common-month-site" aria-label="图表地点">${options(valid.map(s=>[s.site_id,s.city]),site.site_id)}</select>`:esc(site.city);
 const state=monthDailyState(d,month,site);
 const amounts=['left','right'].map(side=>`<div><span class="cm-key ${side}">${side==='left'?'参考':'研究'} · v${esc(d.records[side].revision)}</span><b>${format(site[side+'_'+metric+'_kWh'])}<small>kWh</small></b></div>`).join('');
 const evidence=d.sites.find(row=>row.site_id===site.site_id);
 const changes=['left','right'].map(side=>monthRecalculation(side,evidence,site)).filter(Boolean);
 const adopted=changes.length?'<div class="cm-adopted"><b>取值依据</b><div>'+changes.map(esc).join('<br>')+'</div></div>':'';
 const records=['left','right'].map(side=>`<p><b>${side==='left'?'参考':'研究'}</b> · ${esc(d.records[side].name)} v${esc(d.records[side].revision)}<small>${esc(evidence?.[side+'_evidence']?.batch_id||evidence?.[side+'_evidence']?.job_id||d[side].id)}</small></p>`).join('');
 return `<section class="cm-panel cm-report" id="selected-common-month">${header}
 ${LayerHistory.site(evidence)}
 <div class="cm-title"><h4><span>${picker}</span> ${month.month} 月负荷对照</h4><span>${month.month} 月 1 日 — ${month.month} 月 ${month.days} 日 · ${month.paired_sites} / ${month.sites.length} 个地点配对</span></div>
 <div class="cm-overview"><div class="cm-change" data-direction="${change.direction}"><span>${change.label}</span><strong>${change.value}<small>${change.unit}</small></strong><p>${change.note}</p></div><div class="cm-pair">${amounts}</div></div>
 ${adopted}
 <div class="cm-tabs" role="group" aria-label="负荷视图"><button data-cm-pane="trend" aria-pressed="${state.pane==='trend'}">逐日走势</button><button data-cm-pane="loads" aria-pressed="${state.pane==='loads'}">负荷对比图</button><button data-cm-pane="table" aria-pressed="${state.pane==='table'}">月度明细${month.paired_sites<month.sites.length?` · ${month.sites.length-month.paired_sites} 个地点未纳入`:''}</button></div>
 <div id="cm-trend-pane"${state.pane==='trend'?'':' hidden'}><month-load-trend></month-load-trend><div id="cm-daily">${monthDailyView(state)}</div></div>
 <div id="cm-loads-pane"${state.pane==='loads'?'':' hidden'}>${commonMonthChart(d,month,site)}<div class="actions"><button type="button" data-month-load-map>按分区绘制负荷地图</button></div></div>
 <div id="cm-table-pane" class="cm-details"${state.pane==='table'?'':' hidden'}>${monthTable(month)}</div>
 <details class="cm-evidence"${state.evidenceOpen?' open':''}><summary>配对依据与原始记录</summary>${periods}<p class="cm-note">${monthContext(scope,month.month)}</p>${['left','right'].map(side=>monthRecalculation(side,evidence,site,true)).filter(Boolean).map(v=>'<p>'+esc(v)+'</p>').join('')}${records}</details>
 ${materialEstimateView(d,site,month)}${estimateSitesView(d,month)}
 <div class="cm-downloads">${csv}<div><button data-common-month-export="svg">下载当前地点月图 SVG</button>
  <small>${esc(site.city)} · ${month.month} 月 · 供暖、制冷和合计，含双方时段与步长。</small></div></div></section>`;
}
function commonMonthCsv(d,m){
 const {left_period:left,right_period:right}=d.common_months;
 const rows=[['比较月份','月内天数','地点','地点编号','配对状态','排除原因','参考方案','研究方案','参考所选来源','研究所选来源','参考实际结果来源','研究实际结果来源','参考原时段','研究原时段','参考起算','研究起算','参考步长_min','研究步长_min','建筑显热需求','参考_kWh','研究_kWh','参考减研究_kWh','降低_MJ_m2','降低率_%','核验数据标识','参考取值索引(从0起)','研究取值索引(从0起)','参考结果摘要','研究结果摘要','参考所选索引(从0起)','研究所选索引(从0起)']];
 const evidence=new Map(d.sites.map(s=>[s.site_id,s]));
 for(const s of m.sites){
  const pin=evidence.get(s.site_id);
  for(const k of (s.reason?[null]:commonMonthMetrics)){
   rows.push([m.month,m.days,s.city,s.site_id,s.reason?'未纳入':'同月同步长配对',s.reason,
    d.records.left.name+' v'+d.records.left.revision,d.records.right.name+' v'+d.records.right.revision,
    d.left.id,d.right.id,pin?.left_evidence?.batch_id||pin?.left_evidence?.job_id||(s.reason?'':d.left.id),
    pin?.right_evidence?.batch_id||pin?.right_evidence?.job_id||(s.reason?'':d.right.id),
    monthPeriodText(left),monthPeriodText(right),monthStartText(left,m.month),monthStartText(right,m.month),
    s.left_step_minutes,s.right_step_minutes,k&&metricNames[k],s['left_'+k+'_kWh'],s['right_'+k+'_kWh'],s[k+'_saved_kWh'],s[k+'_saved_MJ_m2'],s[k+'_saved_percent'],d.dataset_sha256,
    pin?.left_evidence?.index,pin?.right_evidence?.index,pin?.left_evidence?.result_sha256,pin?.right_evidence?.result_sha256,...monthSelectedIndices(pin)]);
  }
 }
 const field=v=>'"'+String(typeof v==='string'&&/^[\s]*[=+@-]/.test(v)?"'"+v:v??'').replaceAll('"','""')+'"';
 return '\uFEFF'+rows.map(row=>row.map(field).join(',')).join('\r\n');
}
function commonMonthAction(button){
 const d=S.comparisonData;
 if(!d?.common_months)return false;
 if(button.dataset.commonMonth){
  const requested=Number(button.dataset.commonMonth);
  if(d.common_months.months.some(m=>m.month===requested))rememberCommonMonth(d,requested,commonMonthSelection(d).site?.site_id);
  return true;
 }
 const {month,site}=commonMonthSelection(d);
 if(!month)return false;
 const stem=`共同月份-${month.month}月-${d.dataset_sha256.slice(0,12)}`;
 if(button.dataset.commonMonthExport==='csv')rlDownload(stem+'.csv',commonMonthCsv(d,month),'text/csv;charset=utf-8');
 if(button.dataset.commonMonthExport==='svg'&&site)rlDownload(stem+'-'+site.site_id+'.svg',commonMonthChart(d,month,site),'image/svg+xml;charset=utf-8');
 return true;
}
document.addEventListener('change',e=>{
 if(e.target.id!=='common-month-site')return;
 const d=S.comparisonData;
 rememberCommonMonth(d,commonMonthSelection(d).month.month,e.target.value);
 render();
});
document.addEventListener('toggle',e=>{
 if(e.target.matches?.('.cm-evidence') && e.target.isConnected){
  const current=currentMonthDaily();if(current)current.state.evidenceOpen=e.target.open;
 }
},true);
const monthDailyViews = new Map();

function monthDailyState(d,m,site){
 const key=JSON.stringify([d.dataset_sha256,m.month,site.site_id]);
 if(!monthDailyViews.has(key)){
  let saved={};
  try{saved=JSON.parse(sessionStorage.getItem('cm-trend:'+key))||{};}catch{}
  const trendDay=Number.isInteger(saved.day)&&saved.day>=1&&saved.day<=m.days?saved.day:1;
  monthDailyViews.set(key,{key,open:false,metric:commonMonthMetrics.includes(d.metric)?d.metric:'total',day:1,
   trendDay,pinned:saved.pinned===true,pane:m.paired_sites<m.sites.length?'table':'trend'});
  if(monthDailyViews.size>8)monthDailyViews.delete(monthDailyViews.keys().next().value);
 }
 const state=monthDailyViews.get(key);
 monthDailyViews.delete(key);
 monthDailyViews.set(key,state);
 return state;
}

async function monthDailySide(evidence,month,site,side){
 if(evidence?.kind!=='execution')throw Error('这个来源只登记了汇总，无法读取算例逐日记录。');
 const {batch_id:batch,index}=evidence;
 const {summary:inventory}=await rtReadInventory(batch,index);
 if(inventory.batch!==batch || inventory.index!==index || inventory.identity!==evidence.identity || inventory.summary_sha256!==evidence.result_sha256 ||
    inventory.step_minutes!==site[side+'_step_minutes'] || !['passed','reused'].includes(inventory.registered_status)){
  throw Error('当前登记与本次对比的算例不一致，请重新读取对比结果。');
 }
 const frequencies=inventory.coverage.filter(c=>c.signal==='显热需求').map(c=>c.frequency);
 if(!frequencies.includes('Daily')&&!inventory.building_daily_candidate){
  if(frequencies.length && frequencies.every(f=>f==='Monthly'||f==='Run Period')){
   throw Error('只保存了月度或全期冷热需求汇总，无法还原每天的负荷。');
  }
  throw Error('缺少原生逐日冷热需求记录。'+(frequencies.length?'已登记频率为 '+frequencies.map(f=>rtFreq[f]||f).join('、')+'。':''));
 }
 if(inventory.building_daily_issue)throw Error(inventory.building_daily_issue);
 const date=day=>rtMD(month.month,day);
 const result=await rtReadDetail(batch,index,inventory.view_token,'daily',{
  system:'',scope:'building',start:date(1),end:date(month.days)
 });
 if(result.batch!==batch||result.index!==index||result.identity!==inventory.identity||result.summary_sha256!==inventory.summary_sha256||
    result.sql_sha256!==inventory.sql_sha256||result.scope!=='building'||result.start!==date(1)||result.end!==date(month.days)){
  throw Error('逐日记录与所选算例或月份不一致，请重新核对来源。');
 }
 if(result.rows.length!==month.days || result.rows.some((row,i)=>row.date!==date(i+1))){
  throw Error('缺少完整自然月的逐日记录。');
 }
 for(const metric of commonMonthMetrics){
  const actual=result.sums[metric+'_kWh'],expected=site[side+'_'+metric+'_kWh'];
  if(!Number.isFinite(actual)||!Number.isFinite(expected)||Math.abs(actual-expected)>Math.max(1e-7,1e-8*Math.abs(expected))){
   throw Error('逐日负荷之和与本次对比的月度值不符，请重新核对来源。');
  }
 }
 return result;
}

async function loadMonthDaily(d,m,site,state){
 if(state.loading)return;
 const evidence=d.sites.find(s=>s.site_id===site.site_id);
 state.loading=true;
 state.errors=[];
 try{
  const sides=['left','right'];
  const values=await Promise.allSettled(sides.map(side=>monthDailySide(evidence?.[side+'_evidence'],m,site,side)));
  state.errors=values.flatMap((v,i)=>v.status==='rejected'?[(i?'研究侧':'参考侧')+' · '+v.reason.message]:[]);
  const [left,right]=values.map(v=>v.value);
  state.sources=state.errors.length?null:{left,right};
  state.rows=state.errors.length?null:left.rows.map((row,i)=>({date:row.date,left:row,right:right.rows[i]}));
  state.wholeOnly=!!state.rows&&[left,right].some(v=>v.daily_source?.kind==='derived');
  if(!state.rows||state.wholeOnly){state.roomSides=null;state.roomOpen=false;}
  else if(state.open&&state.roomOpen&&!state.roomSides)void loadMonthRooms(d,m,site,state);
 }finally{
  state.loading=false;
  refreshMonthDaily(state);
  const trend=document.querySelector?.('month-load-trend');
  if(trend?.state===state)trend.update();
 }
}

const monthRoomReads = new RecentViewReader(8);

async function monthRoomSide(evidence,month,state,side){
 const range={start:rtMD(month.month,1),end:rtMD(month.month,month.days)};
 const url=rtCaseUrl('daily-rooms',evidence.batch_id,evidence.index,range);
 const {summary}=await monthRoomReads.read(url,false,async known=>{
  const data=await api(url+(known?'&known='+encodeURIComponent(known):''));
  return {view_token:data.view_token,summary:data.unchanged?undefined:data};
 });
 if(summary.identity!==evidence.identity || summary.summary_sha256!==evidence.result_sha256 ||
    !['passed','reused'].includes(summary.registered_status))throw Error('结果登记发生变化，请重新读取对比。');
 if(summary.rows.length!==month.days)throw Error('缺少完整月份的房间记录。');
 return summary.rows.map((row,i)=>{
  const building=state.rows?.[i]?.[side];
  if(!building||row.date!==building.date)throw Error('房间日期与建筑当天的记录不符。');
  const totals={};
  for(const metric of commonMonthMetrics){
   const field=metric+'_kWh';
   totals[field]=row.rooms.reduce((sum,r)=>sum+r[field],0);
   if(!Number.isFinite(totals[field])||Math.abs(totals[field]-building[field])>Math.max(1e-7,1e-8*Math.abs(building[field]))){
    throw Error('房间合计与 '+row.date+' 的建筑负荷不符。');
   }
  }
  return {rooms:row.rooms,totals};
 });
}

async function loadMonthRooms(d,month,site,state){
 if(state.roomLoading)return;
 state.roomLoading=true;
 state.roomErrors=[];
 try{
  const pin=d.sites.find(s=>s.site_id===site.site_id);
  const reads=await Promise.allSettled(['left','right'].map(side=>monthRoomSide(pin[side+'_evidence'],month,state,side)));
  state.roomErrors=reads.flatMap((r,i)=>r.status==='rejected'?[(i?'研究侧':'参考侧')+' · '+r.reason.message]:[]);
  state.roomSides=state.roomErrors.length?null:reads.map(r=>r.value);
 }finally{
  state.roomLoading=false;
  refreshMonthDaily(state);
 }
}

function monthRoomTable(state){
 if(state.roomErrors?.length)return `<div role="alert">${state.roomErrors.map(s=>`<p>${esc(s)}</p>`).join('')}</div><button data-cm-daily="room-retry">重新读取房间明细</button>`;
 if(!state.roomSides)return '<p role="status">正在读取双方模型的房间连接与逐日负荷…</p>';
 const field=state.metric+'_kWh',index=state.day-1;
 const [left,right]=state.roomSides.map(days=>days[index]);
 const pairs=new Map();
 for(const [side,day] of [['left',left],['right',right]]){
  for(const record of day.rooms){
   const key=record.room.toUpperCase();
   if(!pairs.has(key))pairs.set(key,{name:record.room});
   pairs.get(key)[side]=record[field];
  }
 }
 const all=Array.from(pairs.values(),p=>({...p,delta:p.left==null||p.right==null?null:p.left-p.right}));
 const increases=all.filter(p=>p.delta<0);
 const onlyIncreases=state.roomOrder==='increase';
 const rows=(onlyIncreases?increases:all).sort((a,b)=>
  Number(a.delta==null)-Number(b.delta==null) || (onlyIncreases?a.delta-b.delta:b.delta-a.delta) || a.name.localeCompare(b.name,'zh-CN',{numeric:true}));
 const signed=v=>(v>0?'+':'')+format(v);
 const totalLeft=left.totals[field],totalRight=right.totals[field];
 const unmatched=all.filter(p=>p.delta==null).length;
 return `<div class="cm-room-head"><strong>${state.rows[index].date} · ${metricNames[state.metric]} <small>kWh</small></strong>
 <select id="cm-room-order" aria-label="房间显示顺序"><option value="saving">全部房间 · 降低最多在前</option>
 <option value="increase"${onlyIncreases?' selected':''}>仅看需求增加（${increases.length}）</option></select></div>
 ${unmatched?`<p class="cm-note">${unmatched} 个房间仅一侧有记录，双方均有读数的房间可计算差值。</p>`:''}
 <div class="cm-room-scroll" tabindex="0" aria-label="房间负荷明细"><table class="table"><thead><tr><th scope="col">房间</th><th scope="col">参考</th><th scope="col">研究</th><th scope="col">差值</th></tr></thead><tbody>
 ${rows.map(p=>`<tr><th scope="row">${esc(p.name)}</th><td>${p.left==null?'—':format(p.left)}</td><td>${p.right==null?'—':format(p.right)}</td><td>${p.delta==null?'—':signed(p.delta)}</td></tr>`).join('')||'<tr><td colspan="4">当天没有配对房间的需求增加。</td></tr>'}
 </tbody></table></div><div class="cm-room-total"><strong>全部房间合计</strong> <span>参考 ${format(totalLeft)}</span><span>研究 ${format(totalRight)}</span><span>差值 ${signed(totalLeft-totalRight)} kWh</span><small>已与建筑当日负荷核对</small></div>`;
}

function monthDailyPlot(deltas,day){
 const lower=Math.min(0,...deltas),upper=Math.max(0,...deltas);
 const extent=upper-lower;
 const rawStep=extent/3;
 const magnitude=extent?10**Math.floor(Math.log10(rawStep)):1;
 const step=magnitude*[1,2,2.5,5,10].find(k=>k*magnitude>=rawStep);
 const first=Math.floor(lower/step),last=Math.ceil(upper/step);
 const y=v=>extent?12+128*(last-v/step)/(last-first):52;
 const axis=[],grid=[];
 for(let tick=first;tick<=last;tick++){
  const value=tick*step,pos=y(value);
  const label=(value>0?'+':'')+value.toLocaleString('zh-CN',{maximumSignificantDigits:4});
  axis.push(`<text x="100%" y="${pos}" dy=".35em" text-anchor="end">${label}</text>`);
  grid.push(`<line class="${tick===0?'cm-zero':'cm-grid-line'}" x2="100%" y1="${pos}" y2="${pos}"/>`);
 }
 const n=deltas.length,slot=100/n,zero=y(0),base=extent?140:52;
 const marks=deltas.map((delta,i)=>{
  const d=i+1,pos=y(delta),selected=d===day;
  const cls=delta>0?'cm-saving':delta<0?'cm-increase':'cm-flat';
  const tick=d===1||d===n||d%5===0;
  // Only one date label near the selection, even on narrow screens.
  const label=selected||tick&&Math.abs(d-day)>=3&&(d!==n-1);
  const title=`${d} 日 · ${delta===0?'持平':delta>0?'降低':'增加'} ${format(Math.abs(delta))} kWh`;
  return `<svg x="${i*slot}%" width="${slot}%" height="100%" data-cm-day="${d}" class="cm-day-slot${selected?' is-selected':''}">
   <title>${title}</title><rect class="cm-day-target" width="100%" height="100%"/>
   ${delta===0?`<line class="${cls}" x1="30%" x2="70%" y1="${zero}" y2="${zero}"/>`:
     `<line class="${cls}" x1="50%" x2="50%" y1="${zero}" y2="${pos}"/>`}
   </svg>${label?`<text class="cm-day-label${selected?' is-selected':''}${!selected&&d!==1&&d!==n&&d%10!==0?' intermediate':''}" x="${(i+.5)*slot}%" y="${base+23}" text-anchor="middle">${d}</text>`:''}`;
 }).join('');
 const height=base+30;
 return `<div class="cm-daily-plot${extent?'':' is-flat'}" role="img" aria-label="逐日需求差值，单位 kWh。${extent?'横轴为日期，正值表示降低，负值表示增加。':'本月每天的需求差值均为零。'}">
 <span class="cm-axis-unit" aria-hidden="true">kWh</span>
 <svg class="cm-daily-axis" height="${height}" aria-hidden="true">${axis.join('')}</svg>
 <svg class="cm-daily-marks" height="${height}" aria-hidden="true">${grid.join('')}${marks}</svg>
 <span class="cm-date-unit" aria-hidden="true">日</span></div>`;
}

function monthDailyView(state){
 const toggle=`<button id="cm-daily-toggle" data-cm-daily="toggle" aria-expanded="${state.open}" aria-controls="cm-daily-content">${state.open?'收起逐日差值':'查看逐日差值'}</button>`;
 if(!state.open)return `${toggle}<div id="cm-daily-content" hidden></div>`;
 let content;
 if(state.errors?.length){
  content=`<div role="alert">${state.errors.map(e=>`<p>${esc(e)}</p>`).join('')}</div><button data-cm-daily="retry">重新读取逐日记录</button>`;
 }else if(!state.rows){
  content='<p role="status">正在核对双方的逐日负荷…</p>';
 }else{
  const {metric,day,rows}=state,field=metric+'_kWh',selected=rows[day-1];
  const deltas=rows.map(r=>r.left[field]-r.right[field]);
  const choices=commonMonthMetrics.map(k=>`<button data-cm-daily="metric" data-metric="${k}" aria-pressed="${k===metric}">${metricNames[k]}</button>`).join('');
  const delta=deltas[day-1],direction=delta>0?'降低':delta<0?'增加':'持平';
  const dates=rows.map((r,i)=>{
   const [monthNumber,dayNumber]=r.date.split('-').map(Number);
   return `<option value="${i+1}"${day===i+1?' selected':''}>${monthNumber} 月 ${dayNumber} 日</option>`;
  }).join('');
  content=`<div class="cm-daily-head"><div><h4>每日需求差值</h4><p class="cm-note">参考减研究 · 正值为降低，负值为增加</p></div>
  <div class="cm-metric-pick" role="group" aria-label="逐日需求指标">${choices}</div></div>
  <div class="cm-delta-body"><div class="cm-daily-values">
   <select id="cm-daily-day" aria-label="差值明细日期">${dates}</select>
   <div class="cm-delta-reading" data-direction="${direction}" aria-live="polite">
    <span>当日${direction}</span><strong>${format(Math.abs(delta))}</strong><small>kWh</small></div>
   <dl>${['left','right'].map(side=>`<div><dt><i class="cm-key ${side}" aria-hidden="true"></i>${side==='left'?'参考':'研究'}</dt><dd>${format(selected[side][field])} <small>kWh</small></dd></div>`).join('')}</dl>
  </div><div class="cm-delta-figure">${monthDailyPlot(deltas,day)}
   ${deltas.every(v=>v===0)?'<p class="cm-flat-note">本月每天的需求均持平。</p>':''}</div></div>
  ${chartPrompts.box('cm-delta-question','例如，哪一天的需求差值最大？请说明计算依据。')}
  <p class="cm-note">${monthOriginNote(state)}</p>
  <div class="cm-delta-footer"><button type="button" data-cm-daily="copy">复制给 AI</button>
  <button type="button" data-cm-daily="export">导出整月${esc(metricNames[state.metric])}差值 CSV · ${state.rows.length} 天</button>
  ${state.wholeOnly?'<small>整栋日值含逐步汇总。按房间展开需要两侧的原生逐日记录。</small>':`<button id="cm-room-toggle" data-cm-daily="rooms" aria-expanded="${!!state.roomOpen}" aria-controls="cm-room-detail">${state.roomOpen?'收起房间明细':'按房间展开'}</button>`}</div>
  <section id="cm-room-detail" aria-label="房间负荷明细"${state.roomOpen?'':' hidden'}>${state.roomOpen?monthRoomTable(state):''}</section>`;
 }
 return `${toggle}<section id="cm-daily-content" aria-label="逐日负荷对比">${content}</section>`;
}

function currentMonthDaily(){
 const d=S.comparisonData;
 if(!d?.common_months || !document.getElementById('cm-daily'))return;
 const {month,site}=commonMonthSelection(d);
 if(site)return {d,month,site,state:monthDailyState(d,month,site)};
}
function refreshMonthDaily(state,focus){
 if(currentMonthDaily()?.state!==state)return;
 const target=document.getElementById('cm-daily');
 const active=document.activeElement;
 if(!focus&&target.contains(active)){
  if(active.id)focus='#'+CSS.escape(active.id);
  else if(active.classList.contains('cm-room-scroll'))focus='.cm-room-scroll';
  else if(active.dataset.metric)focus=`[data-metric="${CSS.escape(active.dataset.metric)}"]`;
 }
 target.innerHTML=monthDailyView(state);
 chartPrompts.bind(target.querySelector('#cm-delta-question'),['delta',state.key,state.day,state.metric]);
 const scroller=target.querySelector('.cm-room-scroll');
 if(scroller)scroller.scrollTop=state.roomScroll||0;
 if(focus)target.querySelector(focus)?.focus({preventScroll:true});
}

document.addEventListener('click',event=>{
 const control=event.target.closest('#cm-daily [data-cm-daily],#cm-daily [data-cm-day]');
 if(!control)return;
 event.stopImmediatePropagation();
 const {d,month,site,state}=currentMonthDaily();
 const action=control.dataset.cmDaily;
 if(action==='export')return exportMonthDays(d,month,site,state,state.metric,state.day);
 if(action==='copy'){
  void copyMonthQuestion(d,month,site,state.rows[state.day-1],state.metric,'每日需求差值',document.getElementById('cm-delta-question'));
  return;
 }
 if(action==='toggle')state.open=!state.open;
 if(action==='metric')state.metric=control.dataset.metric;
 if(control.dataset.cmDay)state.day=Number(control.dataset.cmDay);
 if(action==='rooms')state.roomOpen=!state.roomOpen;
 if(state.roomOpen&&!state.roomSides&&(action==='rooms'||action==='room-retry'))void loadMonthRooms(d,month,site,state);
 if(state.open&&!state.rows&&(action==='toggle'||action==='retry')&&!state.loading)void loadMonthDaily(d,month,site,state);
 refreshMonthDaily(state,action==='metric'?`[data-metric="${state.metric}"]`:action==='toggle'?'#cm-daily-toggle':action==='rooms'?'#cm-room-toggle':null);
},true);
document.addEventListener('change',event=>{
 if(event.target.id!=='cm-daily-day'&&event.target.id!=='cm-room-order')return;
 const {state}=currentMonthDaily();
 if(event.target.id==='cm-room-order'){
  state.roomOrder=event.target.value;
  state.roomScroll=0;
 }else state.day=Number(event.target.value);
 refreshMonthDaily(state,'#'+event.target.id);
});
document.addEventListener('scroll',event=>{
 if(event.target.matches?.('#cm-room-detail .cm-room-scroll')){
  const current=currentMonthDaily();
  if(current)current.state.roomScroll=event.target.scrollTop;
 }
},true);

function installMonthTrend(){
 document.addEventListener('click',event=>{
  const button=event.target.closest('[data-cm-pane]');
  if(!button)return;
  const current=currentMonthDaily();
  if(!current)return;
  event.stopImmediatePropagation();
  const pane=button.dataset.cmPane;
  current.state.pane=pane;
  const report=button.closest('.cm-report');
  for(const tab of report.querySelectorAll('[data-cm-pane]')){
   const active=tab.dataset.cmPane===pane;
   tab.setAttribute('aria-pressed',String(active));
   report.querySelector('#cm-'+tab.dataset.cmPane+'-pane').hidden=!active;
  }
  if(pane==='trend')report.querySelector('month-load-trend').update();
 },true);
 if(typeof customElements==='undefined')return;
 customElements.define('month-load-trend',class extends HTMLElement{
  connectedCallback(){
   queueMicrotask(()=>{
    if(!this.isConnected)return;
    const current=currentMonthDaily();
    if(!current)return;
    Object.assign(this,current);
    this.metric=monthDisplayMetric(this.d,this.site);
    try{this.follow=localStorage.getItem('cm-follow-mouse')==='on';}catch{this.follow=false;}
    if(this.state.pinned)this.follow=true;
    this.update();
    const delta=document.getElementById('cm-delta-question');
    chartPrompts.bind(delta,['delta',this.state.key,this.state.day,this.state.metric]);
    this.observer=new ResizeObserver(()=>{
     if(this.plot?.clientWidth&&this.plot.clientWidth!==this.width)this.draw();
    });
    this.observer.observe(this);
   });
  }
  disconnectedCallback(){this.observer?.disconnect();}
  update(){
   if(!this.state||this.state.pane!=='trend')return;
   const s=this.state;
   if(!s.rows){
    if(s.errors?.length){
     this.innerHTML=`<div role="alert">${s.errors.map(msg=>`<p>${esc(msg)}</p>`).join('')}</div><button type="button">重新读取逐日走势</button>`;
     this.querySelector('button').onclick=e=>{e.stopPropagation();void loadMonthDaily(this.d,this.month,this.site,s);this.update();};
    }else{
     this.innerHTML='<p role="status">正在核对双方的逐日负荷…</p>';
     if(!s.loading)void loadMonthDaily(this.d,this.month,this.site,s);
    }
    return;
   }
   this.field=this.metric+'_kWh';
   this.innerHTML=`<div class="cm-trend-head"><h4>每日${metricNames[this.metric]}</h4><div class="cm-trend-controls">
   <label class="cm-follow"><input type="checkbox" role="switch" aria-label="跟随鼠标" aria-describedby="cm-tracking-hint"><span></span></label>
   <select aria-label="走势日期">${s.rows.map((r,i)=>`<option value="${i+1}">${this.month.month} 月 ${i+1} 日</option>`).join('')}</select></div></div>
   <div class="cm-readings"><dl aria-live="polite" aria-atomic="true">${['参考','研究','当日差值'].map((t,i)=>`<div><dt${i<2?' class="cm-key '+(i===0?'left':'right')+'"':''}>${t}</dt><dd><b></b><small>kWh</small></dd></div>`).join('')}</dl></div>
   <svg class="cm-trend-svg" role="img"></svg>
   ${chartPrompts.box('cm-trend-question','例如，这一天的降幅和全月平均相比如何？')}
   <p class="cm-note">${monthOriginNote(s)}</p>
   <div class="cm-trend-foot"><span id="cm-tracking-hint" role="status"></span><div class="cm-chart-actions"><button type="button" data-copy-day-link>复制读数位置</button><button type="button" data-copy-reading>复制给 AI</button><button type="button" data-export-daily>导出逐日${esc(metricNames[this.metric])} CSV · ${s.rows.length} 天</button></div></div>`;
   this.plot=this.querySelector('svg');
   const select=this.querySelector('select');
   select.onchange=()=>this.selectDay(Number(select.value));
   const toggle=this.querySelector('input');
   toggle.onchange=()=>{
    this.follow=toggle.checked;s.pinned=false;
    try{localStorage.setItem('cm-follow-mouse',this.follow?'on':'off');}catch{}
    this.showTracking();this.saveDay();
   };
   const togglePin=()=>{if(this.follow){s.pinned=!s.pinned;this.showTracking();this.saveDay();}};
   this.plot.onclick=e=>{e.stopPropagation();if(e.detail)this.pointerDay(e);togglePin();};
   this.plot.onpointermove=e=>{if(this.follow&&!s.pinned&&e.pointerType==='mouse')this.pointerDay(e);};
   this.plot.onkeydown=e=>{
    if(e.key==='Enter'||e.key===' '){e.preventDefault();if(!e.repeat)togglePin();}
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();this.selectDay(Math.max(1,Math.min(s.rows.length,s.trendDay+(e.key==='ArrowRight'?1:-1))));}
   };
   this.querySelector('[data-copy-day-link]').onclick=e=>{
    e.stopPropagation();
    void copyChartQuestion(commonMonthLink(this.d,this.month,this.site,s.trendDay),'已复制本工作区的只读位置。');
   };
   this.querySelector('[data-copy-reading]').onclick=e=>{
    e.stopPropagation();
    void copyMonthQuestion(this.d,this.month,this.site,s.rows[s.trendDay-1],this.metric,'逐日走势',this.querySelector('#cm-trend-question'));
   };
   this.querySelector('[data-export-daily]').onclick=e=>{
    e.stopPropagation();
    exportMonthDays(this.d,this.month,this.site,s,this.metric,s.trendDay);
   };
   this.showTracking();this.draw();
  }
  showTracking(){
   const pinned=this.state.pinned;
   this.dataset.tracking=pinned?'pinned':this.follow?'following':'manual';
   this.querySelector('input').checked=this.follow&&!pinned;
   this.querySelector('.cm-follow span').textContent=pinned?'已固定':'跟随鼠标';
   this.querySelector('.cm-trend-foot span').textContent=this.follow?(pinned?'已固定当前日期，再点图表恢复跟随。':'点击图表即可固定当前日期。'):'';
   this.plot.setAttribute('role',this.follow?'button':'img');
   this.plot.setAttribute('aria-label',`${this.month.month} 月每日${metricNames[this.metric]}${this.follow?'，点击切换日期固定状态':''}`);
   if(this.follow){this.plot.setAttribute('tabindex','0');this.plot.setAttribute('aria-pressed',String(pinned));}
   else{this.plot.removeAttribute('aria-pressed');this.plot.removeAttribute('tabindex');}
  }
  saveDay(){try{sessionStorage.setItem('cm-trend:'+this.state.key,JSON.stringify({day:this.state.trendDay,pinned:this.state.pinned}));}catch{}}
  draw(){
   const rows=this.state.rows,n=rows.length,field=this.field;
   const values=rows.flatMap(r=>[r.left[field],r.right[field]]);
   const lo=Math.min(...values),hi=Math.max(...values);
   const rough=(hi-lo||Math.max(1,hi*.1))/3;
   const magnitude=10**Math.floor(Math.log10(rough));
   const step=([1,2,2.5,5,10].find(k=>k*magnitude>=rough)||10)*magnitude;
   const low=Math.max(0,Math.floor(lo/step)*step),high=Math.max(low+step,Math.ceil(hi/step)*step);
   const width=this.width=this.plot.clientWidth||680;
   const axis=v=>v.toLocaleString('zh-CN',{maximumSignificantDigits:4});
   const pad=Math.max(40,axis(high).length*8+12),end=width-25;
   this.x=i=>pad+i*(end-pad)/(n-1);
   this.y=v=>12+(high-v)/(high-low)*132;
   this.plot.setAttribute('viewBox',`0 0 ${width} 180`);
   const grid=[];
   for(let i=0;i<=Math.round((high-low)/step);i++){
    const t=low+i*step,y=this.y(t);
    grid.push(`<line x1="${pad}" x2="${end}" y1="${y}" y2="${y}" stroke="#e5ebe7"/><text x="${pad-8}" y="${y+4}" text-anchor="end">${axis(t)}</text>`);
   }
   const points=side=>rows.map((r,i)=>`${this.x(i)},${this.y(r[side][field])}`);
   const a=points('left'),b=points('right');
   const ticks=width<480?[1,10,20,n]:[1,5,10,15,20,25,n];
   this.plot.innerHTML=grid.join('')+`<polygon points="${a.concat(b.slice().reverse()).join(' ')}" fill="#eff5f1"/>
    <path class="cm-guide" stroke="#899e93" stroke-dasharray="2 4"/>
    <polyline points="${a.join(' ')}" fill="none" stroke="${monthColors.left}" stroke-width="1.8" stroke-dasharray="6 5"/>
    <polyline points="${b.join(' ')}" fill="none" stroke="${monthColors.right}" stroke-width="2.6"/>
    ${['left','right'].map(side=>`<circle data-side="${side}" r="4" fill="${monthColors[side]}" stroke="#fff" stroke-width="2"/>`).join('')}
    ${ticks.map(t=>`<text data-tick="${t}" x="${this.x(t-1)}" y="165" text-anchor="middle">${t} 日</text>`).join('')}
    <g class="cm-date-tag"><rect x="-21" y="149" width="42" height="23" rx="5" fill="#e6f0e9"/><text y="165" text-anchor="middle"></text></g>`;
   this.selectDay(this.state.trendDay);
  }
  pointerDay(e){
   const point=this.plot.getScreenCTM();if(!point)return;
   const {x,y}=new DOMPoint(e.clientX,e.clientY).matrixTransform(point.inverse());
   const n=this.state.rows.length;
   if(e.type==='pointermove'&&(x<this.x(0)-1||x>this.x(n-1)+1||y<10||y>145))return;
   const day=1+Math.max(0,Math.min(n-1,Math.round((x-this.x(0))/(this.x(1)-this.x(0)))));
   if(day!==this.state.trendDay)this.selectDay(day);
  }
  selectDay(day){
   const s=this.state,r=s.rows[day-1],x=this.x(day-1),field=this.field;
   s.trendDay=day;this.querySelector('select').value=String(day);
   chartPrompts.bind(this.querySelector('#cm-trend-question'),['trend',s.key,day,this.metric]);
   this.plot.querySelector('.cm-guide').setAttribute('d',`M${x},12 V148`);
   for(const dot of this.plot.querySelectorAll('circle')){
    dot.setAttribute('cx',x);dot.setAttribute('cy',this.y(r[dot.dataset.side][field]));
   }
   this.plot.querySelector('.cm-date-tag').setAttribute('transform',`translate(${x} 0)`);
   this.plot.querySelector('.cm-date-tag text').textContent=day+' 日';
   for(const tick of this.plot.querySelectorAll('[data-tick]'))tick.setAttribute('visibility',Math.abs(this.x(Number(tick.dataset.tick)-1)-x)<43?'hidden':'visible');
   const delta=r.left[field]-r.right[field];
   this.querySelector('.cm-readings dl div:last-child dt').textContent=delta>0?'当日减少':delta<0?'当日增加':'当日持平';
   [r.left[field],r.right[field],Math.abs(delta)].forEach((value,i)=>{this.querySelectorAll('.cm-readings dd b')[i].textContent=format(value);});
   this.saveDay();
  }
 });

}
installMonthTrend();
