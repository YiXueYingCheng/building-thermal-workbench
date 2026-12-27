'use strict';

// Counts refer to the original period. A smaller plot window must never silently
// shorten the simulation or its warm-up. Only explicit confirmation creates a draft and budget.
const showProbePreview=(()=>{
 const labels={outside:'外表面温度',inside:'内表面温度',inward:'内表面导热流密度',air:'相邻房间室温',heating:'供暖显热需求',cooling:'制冷显热需求'};
 const units={outside:'°C',inside:'°C',inward:'W/m²',air:'°C',heating:'J',cooling:'J'};
 const count=n=>n.toLocaleString('zh-CN');
 const states=new Map(),fullReads=new Map();
 const placeKey='wb.fullVerification.view.1';
 // Only remember presentation state. Never persist a confirmation, ticket,
 // file path, progress or the outcome of an integrity check in the browser.
 function place(a,write=false){
  if(a.initialTier!=='variables'||!a.state)return;
  const s=a.state,ref=a.inv;
  const id=JSON.stringify([ref.batch,ref.index,ref.summary_sha256,ref.view_token]);
  for(const kind of ['sessionStorage','localStorage']){
   try{
    const storage=window[kind],rows=JSON.parse(storage.getItem(placeKey)||'[]');
    if(write){
     rows.unshift({id,top:s.top||0,more:!!s.more});
     storage.setItem(placeKey,JSON.stringify(rows.filter((x,i)=>!i||x.id!==id).slice(0,12)));
    }else{
     const found=rows.find(x=>x.id===id);
     if(found&&Number.isFinite(found.top)&&found.top>=0){
      s.top=found.top;s.more=found.more===true;return;
     }
    }
   }catch{} // Private windows still have the in-memory dialog state.
  }
 }
 let dialog,active,sequence=0;
 const find=s=>dialog.querySelector(s);
 function keep(){
  const body=find('.pp-body');
  if(!active?.data||!body)return;
  active.state.top=active.restoreTop??body.scrollTop;
  active.state.open=!!find('[data-pp-building]')?.open;
  const details=find('[data-pp-evidence]');
  if(details)active.state.more=details.open;
  place(active,true);
 }
 function hide(){
  keep();
  const button=active?.button;
  ++sequence;active=null;dialog.close();
  if(button?.isConnected)button.focus({preventScroll:true});
 }
 function total(p){
  return Object.values(p.totals).reduce((v,r)=>({target:v.target+r.target,saved:v.saved+r.saved}),{target:0,saved:0});
 }
 function stats(name,n,points,help,selected){
  return `<section class="pp-count${selected?' is-selected':''}"><b>${name}</b>
   <div>${n?'+'+count(n*points):'0'} <span>${n?'个读数':'个新增读数'}</span></div>
   <small>${n?'新增 '+n+' 条序列':help}</small></section>`;
 }
 function showVariableTotal(result){
  const e=result.derivation.estimate;
  const box=find('.pp-all');
  box.querySelector('div').innerHTML='+'+esc(count(e.distinct_added_readings??e.added_readings))+' <span>个读数</span>';
  box.querySelector('small').textContent='新增 '+count(e.distinct_added_series??e.added_series)+' 条序列';
  let total=box.querySelector('.pp-full-total');
  if(!total){total=document.createElement('small');total.className='pp-full-total';box.append(total);}
  total.textContent='预计共 '+count(e.distinct_readings??e.total_readings)+' 个逐步读数';
 }
 function markTier(s){
  const tier=s.tier||'selected';
  for(const button of dialog.querySelectorAll('.pp-actions [data-pp-plan]')){
   const chosen=button.dataset.ppPlan===tier;
   button.classList.toggle('primary',chosen);
   button.setAttribute('aria-pressed',String(chosen));
  }
  for(const [i,card] of [...dialog.querySelectorAll('.pp-count')].entries()){
   card.classList.toggle('is-selected',tier===['selected','envelope','variables'][i]);
  }
 }
 function selection(a,changed=false){
  const {data:p,state:s,where:w}=a,t=total(p),n=s.picks.size,delta=t.target-t.saved;
  if(typeof observationCheck==='function' && find('.pp-inventory')){
   const fields=changed?[...new Set([...(a.question?.fields.filter(k=>w.fields[k]!=null)||[]),...s.picks])]:
    (s.inventoryFields||a.question?.fields||[]);
   s.inventoryFields=fields;
   find('.pp-inventory').innerHTML=observationCheck(p,[{wall:a.surface,zone:w.zone,kind:w.kind}],fields);
  }
  const base=a.inv.dictionary.filter(r=>!r.IsMeter&&!r.SourceDictionaryIndex&&r.ReportingFrequency==='Zone Timestep').length;
  const selected=stats('只补所选',n,p.points,Object.values(w.fields).every(id=>id!=null)?'无需补测':'未选缺项',n>0);
  if(changed)find('.pp-counts').firstElementChild.outerHTML=selected;
  else find('.pp-counts').innerHTML=selected+
    stats('整栋详细记录',delta,p.points,'本档已存齐',false)+
    '<section class="pp-count pp-all"><b>全变量试验</b><div>待核对</div><small>需同条件实测依据</small></section>';
  for(const [i,added] of (changed?[n]:[n,delta]).entries()){
   const line=document.createElement('small');
   line.textContent='预计共 '+count((base+added)*p.points)+' 个逐步读数';
   find('.pp-counts').children[i].append(line);
  }
  if(!changed){
   const checked=entryFor(a,'variables');
   if(checked.result?.derivation&&!checked.error)showVariableTotal(checked.result);
  }
  find('.pp-status').textContent=n?'本次选择　'+[...s.picks].map(k=>labels[k]).join('、'):
    Object.values(w.fields).every(id=>id!=null)?'这里的 4 项均可查看，无需补测。':'勾选下方缺项，比较记录范围。';
  find('[data-pp-copy]').disabled=!n;
  find('[data-pp-plan="selected"]').disabled=!n;
  find('[data-pp-plan="envelope"]').disabled=!delta;
  markTier(s);
  find('textarea').hidden=true;find('textarea').value='';
  // Checkbox changes only alter the selected-point request. Keep the other
  // tiers' panels intact, including expanded details and pending work.
  if(changed&&s.tier&&s.tier!=='selected')return;
  find('[data-pp-note]').textContent='复制清单不会提交计算';
  if(changed&&s.tier==='selected'){
   const cached=entryFor(a,'selected');
   showPlan(a,'selected',!n||cached.result||cached.error?'restore':'check',false);
  }
 }
 function content(a){
  const {data:p,state:s,where:w}=a,t=total(p);
  const list=Object.entries(w.fields).map(([k,id])=>{
   const name=labels[k]+' <small>'+units[k]+'</small>';
   if(id!=null)return `<div class="pp-line"><span>${name}</span><button data-pp-read="${Number(id)}">查看已存曲线 ↗</button></div>`;
   return `<label class="pp-line"><span><input type="checkbox" data-pp-field="${k}" ${s.picks.has(k)?'checked':''}>${name}</span><span>原批次未保存</span></label>`;
  }).join('');
  const rows=Object.entries(p.totals).map(([k,v])=>`<tr><th scope="row">${labels[k]}</th><td>${v.saved} / ${v.target}</td><td>${count((v.target-v.saved)*p.points)}</td></tr>`).join('');
  const full=monthPeriodText(p.period);
  const windowInfo=variableWindow(p.points*p.step_minutes/1440,p.step_minutes,p.period);
  find('.pp-body').innerHTML=`
   <div class="pp-source">${esc(p.city)} · ${esc(full)} · 每 ${p.step_minutes} 分钟<br>${esc(p.record_name)} v${p.revision} · 算例 ${p.index+1} · 批次尾号 ${esc(p.batch.slice(-8))}</div>
   <div class="pp-where"><strong>相对原批次的读数增量</strong><button type="button" data-pp-inventory>先查已有数据 ↓</button></div>
   <div class="pp-counts" aria-live="polite"></div>
   <div class="pp-rule">点「先查已有数据」，有同条件记录就能直接看图。上方按原算例完整时段计，每条 ${count(p.points)} 个读数。图上截取的日期只影响查看范围。</div>
   <h3>${w.kind==='roof'?'屋面':'外墙'} ${esc(a.surface)} <small>相邻热区 ${esc(w.zone)}</small></h3>
   <p class="pp-status" aria-live="polite"></p>
   <div class="pp-list">${list}</div>
   <div class="pp-inventory"></div>
   <details data-pp-building ${s.open?'open':''}><summary>整栋范围 · 已存 ${t.saved} / ${t.target} 条逐步序列</summary>
    <p>${p.walls} 面外墙、${p.roofs} 个屋面、${p.zones} 个热区${p.systems?'和 '+p.systems+' 个理想负荷系统':'，未计冷热需求'}。同一房间只计一次室温。</p>
    <table><thead><tr><th>指标</th><th>已有 / 目标</th><th>新增读数</th></tr></thead><tbody>${rows}</tbody></table>
    <p>不含门窗、材料层节点、表计及其他引擎变量。月度和整段汇总不计入逐步读数。仅比较记录量，不能据此推算文件大小和计算耗时。</p>
   </details>
   <section class="pp-next">
    <h3>核对完整补测清单</h3>
    <div class="pp-actions"><button class="primary" data-pp-plan="selected">核对所选补测</button>
    <button data-pp-plan="envelope">核对整栋详细记录</button>
    <button data-pp-plan="variables" ${windowInfo.limit?'disabled':''}>核对全变量试验</button></div>
    <p class="pp-rule"><strong>全变量试验 · ${esc(windowInfo.summary)}</strong> 短例最多 7 天、4,320 步，完整自然月仅支持每 5 分钟。最多 8 个热区，建筑面与窗面各不超过 60 面。按求解步长记录模型可报告的非表计变量。无法还原步内瞬时变化，也不能据此推断材料剩余潜热。</p>
    <div class="pp-proposal" aria-live="polite"></div>
   </section>`;
  selection(a);
  const jump=find('[data-pp-inventory]');
  if(!find('wb-observation-check'))jump.hidden=true;
  jump.onclick=()=>{
   const box=find('wb-observation-check');
   if(!box)return;
   box.showCheck();
  };
  if(windowInfo.limit){
   find('.pp-all div').textContent='超出范围';
   find('.pp-all small').textContent='按原例完整时段核对';
  }
  if(s.tier)showPlan(a,s.tier,'restore');
  find('.pp-body').scrollTop=s.top||0;
 }
 function fullContent(a){
  const p=a.data,windowInfo=variableWindow(p.points*p.step_minutes/1440,p.step_minutes,p.period);
  if(windowInfo.limit)throw Error(windowInfo.summary);
  find('.pp-body').classList.add('pp-full-view');
  find('.pp-body').innerHTML=`
   <div class="pp-source">${esc(p.city)} · ${esc(monthPeriodText(p.period))} · 每 ${p.step_minutes} 分钟<br>${esc(p.record_name)} v${p.revision} · 原批次尾号 ${esc(p.batch.slice(-8))} · 算例 ${p.index+1}</div>
   <section class="pp-next">
    <div class="pp-proposal" aria-live="polite"></div>
    <div class="pp-original-increment">
    <section class="pp-count pp-all"><b>相对原批次的记录增量</b><div>待核对</div><small>按原算例完整时段核对</small></section>
    <p class="pp-rule">如能复用，新增实算为 0 项。此处按整份原例核对，无需先选墙面或屋面。</p>
    </div><button data-pp-plan="variables">重新核对全量记录</button>
   </section>`;
  const entry=entryFor(a,'variables');
  a.restoreTop=a.state.top||0;
  showPlan(a,'variables',entry.result||entry.busy||entry.error?'restore':'check',false);
  if(entry.result&&!entry.error&&!entry.busy)resumeCheck(a,entry);
  find('.pp-body').scrollTop=a.state.top||0;
 }
 function checklist(a){
  const {data:p,state:s,where:w}=a;
  return ['补测清单 · 仅供核对，不执行计算',
    p.record_name+' v'+p.revision+' · '+p.city+' · '+p.batch+' · 算例索引 '+p.index,
    '原结果 SHA-256 '+p.summary_sha256,
    '保留原条件及全部已有输出。原时段 '+monthPeriodText(p.period)+'，求解与测点记录间隔 '+p.step_minutes+' 分钟。',
    (w.kind==='roof'?'屋面 ':'外墙 ')+a.surface+' · 相邻热区 '+w.zone,
    ...[...s.picks].map(k=>(k==='air'?w.zone:a.surface)+' · '+labels[k]+'（'+units[k]+'）'),
    '预计增加 '+s.picks.size+' 条逐步序列，共 '+count(s.picks.size*p.points)+' 个读数。需单独确认新预算。'].join('\n');
 }
 function requestFor(a,tier){
  const p=a.data;
  const body={source:{batch:p.batch,index:p.index,sha256:p.summary_sha256},tier};
  if(tier==='selected'){
   const picks=a.state.picks;
   const keep=a.question?.fields.filter(k=>a.where.fields[k]!=null)||[];
   body.points=[{wall:a.surface,zone:a.where.zone,fields:[...new Set([...keep,...picks])].sort()}];
  }
  return body;
 }
 function planKey(a,tier){return JSON.stringify(requestFor(a,tier))}
 function entryFor(a,tier){
  const key=planKey(a,tier);
  if(tier==='variables'){
   const shared=JSON.stringify([key,a.inv.view_token]);
   if(!fullReads.has(shared)){
    if(fullReads.size>=24){
     const oldest=[...fullReads].find(([,v])=>!v.busy);
     if(oldest)fullReads.delete(oldest[0]);
    }
    fullReads.set(shared,{});
   }
   return fullReads.get(shared);
  }
  const cache=a.state.cache??=new Map();
  if(!cache.has(key))cache.set(key,{});
  return cache.get(key);
 }
function calibrationPanel(a,v){
  const g=v.gate,gb=n=>n.toFixed(2)+' GiB';
  return `<div class="pp-kicker">本机还没有同条件样本 · 尚未运行</div>
   <b>建立校准样本</b>
   <p>${esc(v.name)} v${v.revision} · ${esc(monthPeriodText(a.data.period))} · 每 ${v.minutes} 分钟，共 ${count(v.points)} 步</p>
   <div class="pp-pair">
    <div><strong>1　字典基准</strong>沿用原输出，核实可记录的变量。</div>
    <div><strong>2　${v.window==='month'?'整月全量记录':'全变量短例'}</strong>追加逐步变量，测量耗时和占用。</div>
   </div>
   <p>两次串行，沿用原模型、气象和作息。第二次按正式观测范围记录。校准成功后会暂存结果，可选择直接登记或只留样本。</p>
   <div class="pp-meter">${[['可用内存',g.available,g.ram_needed],['可提交内存',g.commit,g.ram_needed],['工作区磁盘',g.disk,g.disk_needed]].map(([k,x,y])=>
    `<div class="${x<y?'warning':''}">${k}<strong>${gb(x)}</strong>需 ${gb(y)}</div>`).join('')}</div>
   <p class="pp-rule">门槛含用户预留。每次引擎最多 ${v.seconds} 秒，进程内存上限 ${v.memory_gib} GiB，两次临时文件合计上限 ${v.disk_gib} GiB。每次启动前重新核对，超限会停止。</p>
   ${v.window==='month'?'<p class="pp-rule">整月逐项核验另需时间。可以收起窗口，回来接着看。校准期间请保持工作台服务运行。</p>':''}
   ${g.allowed?'<button class="primary" data-pp-calibrate>确认串行试跑 2 次</button>':'<p role="alert">'+esc(g.reason)+'</p>'}
   <button data-pp-plan="variables">重新核对资源</button>`;
 }
 function measurements(rows){
  if(!rows?.length)return '';
  return `<div class="pp-pair">${rows.map((s,i)=>`<div><strong>${i?'全量记录':'字典基准'}　${s.elapsed_seconds.toFixed(2)} 秒</strong>
    运行目录 ${(s.run_bytes/1048576).toFixed(2)} MiB<br>峰值驻留 ${s.peak_gib.toFixed(3)} GiB</div>`).join('')}</div>`;
 }
 function storageReceipt(s){
  if(!s)return '';
  if(!['compressed','already'].includes(s.status))
   return '<p>已保留原始结果。此位置无法确认压缩效果，未计入节省空间。</p>';
  const mib=n=>(n/1048576).toFixed(2)+' MiB';
  const saved=s.before_bytes-s.allocated_bytes;
  const note=s.status==='already'?'原文件已压缩':saved>0?'节省 '+mib(saved):'未减少占用';
  return `<p>登记时结果库占用 ${mib(s.allocated_bytes)} · ${note}。解压后内容校验一致。</p>`;
 }
 const verifyStages={
  waiting:[0,'等待开始核验','正在等当前工作区准备就绪。'],
  source:[0,'核对来源与原件','核对原批次、冻结条件和文件指纹。'],
  integrity:[0,'检查结果库完整性','正在检查数据库结构。此步骤没有逐条计数，整月数据可能需要几分钟。'],
  calendar:[0,'核对计算时段','核对预定日期、求解步长和实际输出时刻。'],
  readings:[1,'逐条核对读数','检查缺值、重复时刻、原有读数和变量定义。'],
  measurements:[2,'复查原有测点','核对测点的对象、单位、时刻和覆盖范围。'],
  summary:[2,'核对汇总','核对月度与整段读数、冷热需求和室温。'],
  files:[3,'核对结果文件','复核文件指纹和逐步变量目录。'],
  compress:[3,'无损压缩结果库','按你的选择核对压缩前后的文件内容。'],
  register:[3,'正在登记结果','正在把这份结果登记为已完成批次。'],
  confirm:[3,'复读并确认','正在确认原件和已登记记录一致。']
 };
 function duration(seconds){
  const n=Math.max(0,Math.floor(seconds||0));
  return n>=60?Math.floor(n/60)+' 分 '+String(n%60).padStart(2,'0')+' 秒':n+' 秒';
 }
 function detailHtml(a,e,job){
  const times=job?.state==='ready'&&job.durations;
  const parts=['核对来源和结果库','核对读数与时刻','复查测点和汇总',job?.kind==='keep'?'文件复核和登记':'复核文件与回执'];
  const seconds=[0,0,0,0];
  if(times)for(const [key,n] of Object.entries(times))if(verifyStages[key])seconds[verifyStages[key][0]]+=n;
  return `<details data-pp-evidence ${a.state.more?'open':''}><summary>核验范围与依据</summary>
   <p data-pp-bounds>${scopeText(e)}</p>
    ${times?`<dl class="pp-timings">${parts.map((label,i)=>`<div><dt>${label}</dt><dd>${seconds[i]<.01?'不足 0.01':seconds[i].toFixed(2)} 秒</dd></div>`).join('')}</dl>`:''}
    <p>沿用原模型、气象、作息与求解步长。核对原始文件、数据库结构、每个变量的时刻和读数，再复核测点、月度与全期汇总。</p>
    <p>逐个核对原始编号。原库读数含逐步记录和汇总，不含预热。</p>
    <p>原批次 <code>${esc(a.data.batch)}</code> · 算例 ${a.data.index+1}</p>
   </details>`;
 }
 function scopeText(e){
  if(!e?.total_series||!Number.isFinite(e.all_rows))return '';
  return '原库 '+count(e.total_series)+' 条逐步序列，每条 '+count(e.points_per_series)+' 个时刻。另核对 '+count(e.all_rows-e.total_readings)+' 条月度与全期汇总。';
 }
 function verifyHtml(a,entry){
  const keep=entry.audit?.kind==='keep';
  return `<section class="pp-verifying">
   <div class="pp-eyebrow"><span>${keep?'保留并登记':'只读复验'} · 不会重算</span><span data-pp-elapsed></span></div>
   <div class="pp-reading"><b role="status" data-pp-stage>连接核验进度</b><strong data-pp-percent></strong></div>
   <progress data-pp-progress aria-label="当前步骤进度"></progress>
   <div data-pp-counted></div>
   <ol class="pp-steps">${['检查原件','读数与时刻','测点与汇总',keep?'核对登记':'文件复核'].map(t=>'<li>'+t+'</li>').join('')}</ol>
   <p class="pp-reminder">可以收起或关闭页面。保持工作台服务运行，重开同一算例即可接着看。</p>
   ${detailHtml(a,entry.audit?.scope||entry.result?.derivation?.estimate)}
  </section>`;
 }
 function paintProgress(entry){
  const box=find('.pp-verifying'),j=entry.audit;
  if(!box||!j)return;
  const [step,title,note]=verifyStages[j.stage]||verifyStages.waiting;
  const text=(q,v)=>{const node=box.querySelector(q);if(node.textContent!==v)node.textContent=v;};
  text('[data-pp-elapsed]','已用 '+duration(j.elapsed_seconds));
  text('[data-pp-stage]',title);
  if(j.scope)text('[data-pp-bounds]',scopeText(j.scope));
  const meter=box.querySelector('progress'),counted=j.stage==='readings'&&j.total>0;
  if(counted){
   meter.max=j.total;meter.value=j.checked;
   meter.setAttribute('aria-valuetext',count(j.checked)+' / '+count(j.total)+' 条');
  }else{
   meter.removeAttribute('value');meter.removeAttribute('aria-valuetext');
  }
  text('[data-pp-percent]',counted?Math.floor(j.checked*1000/j.total)/10+'%':'');
  text('[data-pp-counted]',entry.reconnecting?'连接暂时中断，正在取回进度。':counted?
   '本步骤已核对 '+count(j.checked)+' / '+count(j.total)+' 条（含汇总）':note);
  box.querySelectorAll('.pp-steps li').forEach((el,i)=>{
   el.dataset.state=i===step?'current':i<step?'done':'later';
   if(i===step)el.setAttribute('aria-current','step');else el.removeAttribute('aria-current');
  });
 }
 function retainedHtml(a,r,entry){
  const {choice,compress,audit}=entry;
  const t=r.retention, e=r.derivation.estimate;
  const meta=`<div class="pp-kicker">全变量试验 · 原批次 ${esc(r.derivation.source.batch.slice(-8))} · ${esc(monthPeriodText(r.derivation.period))}</div>`;
  if(t.state==='saved'){
   const link='/?'+new URLSearchParams({panel:'case',section:'result',batch:t.batch,index:t.index,sha:t.sha256});
   if(entry.failure)return '<div class="pp-actions"><button data-pp-recheck>重新核验原件</button></div><p class="pp-rule">已保留原登记。请先核对文件，修复后可重试。</p>';
   const finished=audit?.state==='ready'&&audit.receipt?.sha256===t.sha256&&audit.total>0;
   return `<section class="pp-verified">
    <div class="pp-eyebrow"><span>已登记 · 无需重算</span><span>全量批次 ${esc(t.batch.slice(-8))}</span></div>
    <b>${finished?(audit.kind==='keep'?'核验通过，已登记结果':'核验通过，原件与登记一致'):'全量结果可直接查看'}</b>
    ${finished?`<p class="pp-complete" role="status">本次核对 ${count(audit.checked)} 条（含汇总） · 用时 ${duration(audit.elapsed_seconds)} · ${esc(audit.finished.slice(11,19))} 完成</p>`:''}
    <dl class="pp-summary">${[['逐步序列',e.distinct_series??e.total_series],['每条读数',e.points_per_series],['逐步读数合计',e.distinct_readings??e.total_readings]].map(([text,n])=>`<div><dt>${text}</dt><dd>${count(n)}</dd></div>`).join('')}</dl>
    ${e.distinct_series?`<p>原库 ${count(e.total_series)} 条，合并 ${count(e.total_series-e.distinct_series)} 条逐值相同的记录。可按任一原编号查询。</p>`:''}
    ${storageReceipt(t.sql_storage)}
    <div class="pp-actions"><a class="pp-link" data-pp-saved href="${esc(link)}">查看已登记结果 ↗</a>
     <button data-pp-recheck>${finished?'再次核验原件':'只读核验原件'}</button></div>
    <p class="pp-rule">${finished?'重开可查看本次核验记录。':'需要核实文件和读数时，可单独复验。'}整月核验可能需要几分钟，不会新增批次。</p>
    ${detailHtml(a,e,finished?audit:null)}
   </section>`;
  }
  const size=(t.bytes/1048576).toFixed(2)+' MiB';
  const badge=`<b>试跑结果已暂存 · 无需重算</b>
   <p>原库 ${count(e.total_series)} 条序列 × ${count(e.points_per_series)} 步，共 ${count(e.total_readings)} 个逐步读数。暂存文件 ${size}。</p>`;
  if(choice){
   const keep=choice==='keep';
   return meta+badge+`<div class="variable-budget"><strong>${keep?'确认保留并登记这份结果？':'只保留校准样本？'}</strong>
    <p>${keep?'将重新核验本次试跑，在本工作区另存「'+esc(r.draft_name)+'」并登记 1 个已完成批次。不会再次运行引擎。':
     '将清除本次暂存的全变量数据和运行文件（'+size+'）。以后要看这些逐步曲线需重新计算。'}</p>
    <p>原批次、原结果和校准样本都将保留。</p>
    ${keep?`<label class="pp-compression"><input type="checkbox" data-pp-compress ${compress?'checked':''}>
     <span>无损压缩本次结果库<small>仅限支持压缩的本地磁盘。可直接查图，登记和读取可能稍慢。计算时仍需预留完整空间。</small></span></label>`:''}
    <div class="pp-actions"><button data-pp-choice="cancel">返回选择</button>
    <button class="${keep?'primary':'warning'}" data-pp-decision="${choice}">${keep?'确认登记，不重算':'确认清除暂存结果'}</button></div></div>`;
  }
  return meta+badge+measurements(r.measurements)+
   (e.excluded?.length?`<p>已排除 ${e.excluded.length} 项缺少排放因子的碳当量。原有读数及汇总已逐条核对。</p>`:'')+
   `<p>保留后可从结果索引查看曲线和导出。仅留样本会清除暂存结果。现在收起，稍后仍可选择。</p>
   <div class="pp-actions"><button class="primary" data-pp-choice="keep">保留并登记结果</button>
   <button data-pp-choice="discard">仅留校准样本</button></div>`;
 }
 const retentionRoute='/api/variable-calibration/';
 function visibleCheck(entry){
  return active?.data&&active.state.tier==='variables'&&entryFor(active,'variables')===entry?active:null;
 }
 function refreshCheck(entry,scroll=false){
  const owner=visibleCheck(entry);
  if(owner)renderPlan(owner,'variables',entry,scroll);
 }
 function acceptCheck(entry,plan){
  const job=plan.retention_job;
  entry.audit=job||null;
  if(job?.state==='failed')entry.failure=job.reason;
  return plan;
 }
 function waitForCheck(ms){return new Promise(done=>setTimeout(done,ms));}
 async function watchCheck(entry,request,job){
  entry.busy='verify';entry.choice=null;entry.reconnecting=false;
  const display=visibleCheck(entry);
  if(display&&!find('.pp-verifying')){entry.audit=job;refreshCheck(entry);}
  const status={source:request.source,calibration:job.calibration,id:job.id};
  let failed=0;
  while(job.state==='running'){
   entry.audit=job;
   if(visibleCheck(entry))paintProgress(entry);
   await waitForCheck(visibleCheck(entry)?800:1800);
   try{
    job=await api(retentionRoute+'retention-status',status);
    entry.reconnecting=false;failed=0;
   }catch(error){
    entry.reconnecting=true;
    if(++failed>=3)throw Error('暂时读不到进度。请重新连接查看，工作台不会自动重做核验。');
   }
  }
  entry.reconnecting=false;entry.audit=job;
  if(job.kind==='keep'&&job.state==='ready'){
   for(const s of states.values()){
    if(s.sourceKey===JSON.stringify(request.source))s.cache?.clear();
   }
  }
  if(job.state==='failed'){
   entry.failure=job.reason||'核验未通过。请核对原件后重试。';
   if(entry.result?.retention?.state==='saved'&&job.kind==='check')return entry.result;
  }
  if(job.state==='ready'&&job.receipt?.state==='saved'&&entry.result?.derivation?.calibration===job.calibration){
   return {...entry.result,retention:job.receipt,retention_job:job};
  }
  // A reopened page has no saved plan. Load its current evidence once.
  // A restarted service returns idle. It must never replay an old decision.
  const plan=await api('/api/probe-plan',{...request,calibration_preview:true});
  if(plan.retention_job?.state==='running')return watchCheck(entry,request,plan.retention_job);
  return acceptCheck(entry,plan);
 }
 async function handleCheck(entry,request,call,scroll=false){
  entry.error='';entry.failure='';entry.busy='verify';
  try{
   entry.result=await watchCheck(entry,request,await call);
  }catch(error){entry.error=error.message;}
  finally{
   entry.busy=null;
   refreshCheck(entry,scroll);
  }
 }
 async function resumeCheck(a,entry){
  const request=requestFor(a,'variables'),previous=entry.audit;
  if(!entry.result?.retention)return;
  try{
   const job=await api(retentionRoute+'retention-status',{source:request.source,
      calibration:entry.result.derivation.calibration});
   if(entry.busy||entry.audit!==previous||!visibleCheck(entry))return;
   if(job.state!=='idle'&&job.id!==previous?.id)
    await handleCheck(entry,request,Promise.resolve(job));
  }catch{} // A collapsed, completed view stays usable offline. Refresh is explicit.
 }
 function startCheck(a,entry,keep,storage={}){
  if(entry.busy)return;
  const r=entry.result,t=r?.retention,request=requestFor(a,'variables');
  if(!t||t.state!==(keep?'held':'saved'))return;
  const calibration=keep?t.calibration:r.derivation.calibration;
  const kind=keep?'keep':'check',previous=entry.audit?.id;
  const body={source:request.source,calibration,...(keep?{choice:'keep',confirmed:true,...storage}:
    {registered:{batch:t.batch,index:t.index,sha256:t.sha256}})};
  entry.audit={kind,stage:'waiting'};
  const call=api(retentionRoute+(keep?'retain':'recheck'),body).catch(async error=>{
   // The first response might be lost after the server accepted the work.
   // Look up the same source and intent, never POST the choice twice.
   const job=await api(retentionRoute+'retention-status',{source:request.source,calibration});
   if(!job.id||job.kind!==kind||job.id===previous)throw error;
   return job;
  });
  const more=find('[data-pp-evidence]');
  if(more)a.state.more=more.open;
  entry.choice=null;a.restoreTop=0;
  void handleCheck(entry,request,call);
  refreshCheck(entry,true);
  if(a.initialTier==='variables')find('.pp-body').scrollTop=0;
  find('[data-pp-back]').focus({preventScroll:true});
 }
 async function retentionClick(a,b){
  if(a.state.tier!=='variables')return;
  const entry=entryFor(a,'variables'),r=entry.result;
  if(entry.busy||entry.error||r?.retention?.state!=='held')return;
  const panel=find('.pp-proposal');
  if(b.dataset.ppChoice){
   entry.compress=false;
   entry.choice=b.dataset.ppChoice==='cancel'?null:b.dataset.ppChoice;
   renderPlan(a,'variables',entry,true);
   panel.querySelector(entry.choice?'[data-pp-choice="cancel"]':'[data-pp-choice="keep"]').focus({preventScroll:true});
   return;
  }
  const choice=b.dataset.ppDecision;
  if(!choice||entry.choice!==choice)return;
  const storage=choice==='keep'&&panel.querySelector('[data-pp-compress]')?.checked?{compress_sql:true}:{};
  if(choice==='keep')return startCheck(a,entry,true,storage);
  const request=requestFor(a,'variables');
  entry.choice=null;entry.busy='decision';
  renderPlan(a,'variables',entry,true);
  try{
   const receipt=await api('/api/variable-calibration/decision',{source:request.source,
      calibration:r.retention.calibration,choice,confirmed:true,...storage});
   if(receipt.state!=='sample_only')throw Error('请重新核对暂存状态。');
   entry.result=await api('/api/probe-plan',{...request,calibration_preview:true});
   entry.result.sampleOnly=true;
  }catch(e){entry.error=e.message;}
  finally{
   entry.busy=null;
   if(active?.state===a.state)renderPlan(active,'variables',entry,active===a);
  }
 }

 function progress(entry){
  const j=entry.job,n=j?.measurements?.length||0;
  const msg=j?.stage==='base'?'1 / 2　正在生成变量字典':j?.stage==='variables'?'2 / 2　正在测量全量记录':
   j?.stage==='verifying'?'两次试跑已结束，正在逐项核对原有读数与新增序列':
   n===2?'正在核对原有读数与新增序列':n?'正在检查字典与剩余资源':'正在核对原条件与可用资源';
  const rows=j?.total?`<progress data-pp-progress aria-label="校准读数核验" max="${j.total}" value="${j.checked}"></progress><small>已核对 ${count(j.checked)} / ${count(j.total)} 条（含汇总）</small>`:'';
  return `<b role="status">${msg}</b>${rows}${measurements(j?.measurements)}<p>可以收起窗口，重开后继续查看。不会提交正式计算。</p>`;
 }
 async function follow(a,entry,request,job){
  entry.busy='calibrate';
  while(job.state==='running'){
   const changed=entry.job?.stage!==job.stage||entry.job?.measurements.length!==job.measurements.length||entry.job?.checked!==job.checked;
   entry.job=job;
   if(changed)refreshCheck(entry,active===a&&job.checked==null);
   await new Promise(done=>setTimeout(done,650));
   job=await api('/api/variable-calibration/status',{source:request.source,ticket:job.ticket});
  }
  entry.job=job;
  if(job.state!=='ready')throw Error(job.reason||'请重新核对本机样本。');
  refreshCheck(entry);
  return api('/api/probe-plan',{...request,calibration_preview:true});
 }

 function renderPlan(a,tier,entry,scroll=false){
  if(active!==a||!dialog.open||a.state.tier!==tier||entry!==entryFor(a,tier))return;
  const panel=find('.pp-proposal');
  const r=entry.result;
  const verifying=entry.busy==='verify',full=a.initialTier==='variables';
  const details=find('[data-pp-evidence]');
  const top=find('.pp-body').scrollTop;
  if(details)a.state.more=details.open;
  if(full){
   const saved=r?.retention?.state==='saved'&&!entry.error;
   find('.pp-original-increment').hidden=!!(saved||entry.busy||entry.error);
   const refresh=find('[data-pp-plan="variables"]');
   refresh.hidden=!!entry.busy||!!entry.error;
   refresh.textContent=saved?'刷新登记状态':'重新核对全量记录';
  }
  find('[data-pp-back]').textContent=a.question?'返回研究问题':verifying?'收起核验':'返回图表';
  panel.setAttribute('aria-live',verifying?'off':'polite');
  panel.classList.toggle('pp-check-card',verifying||!!(r?.retention?.state==='saved'&&!entry.busy&&!entry.error));
  if(tier==='selected'&&!a.state.picks.size){
   panel.innerHTML='<p role="status">还没有选择补测项。勾选后会按新范围核对。</p>';
   return;
  }
  find('[data-pp-note]').textContent=r?.review?'原方案与结果均保留':'复制清单不会提交计算';
  if(tier==='variables'&&(entry.error||entry.busy==='check')){
   find('.pp-full-total')?.remove();
   find('.pp-all div').textContent=entry.error?'未通过':'核对中';
   find('.pp-all small').textContent='按模型与原批次核对';
  }
  if(verifying){
   panel.innerHTML=verifyHtml(a,entry);
   paintProgress(entry);
  }
  else if(entry.busy==='calibrate'){
   find('.pp-all div').textContent='校准中';
   panel.innerHTML=progress(entry);
  }
  else if(entry.busy==='decision')panel.innerHTML='<p role="status">正在核对并处理暂存结果，可以先收起。不会启动计算。</p>';
  else if(entry.busy)panel.innerHTML=`<p role="status">${entry.busy==='prepare'?'正在另存派生方案并核对预算':entry.busy==='budget'?'正在读取预算':'正在检查原始资料和同条件结果'}，可以先收起。</p>`;
  else if(entry.error)panel.innerHTML=`<p role="alert">${esc(entry.error)}</p><button data-pp-plan="${tier}">${entry.audit?.kind?'重新读取状态':'重新核对'}</button>`;
  else if(r?.calibration){
   find('.pp-all div').textContent='待校准';
   find('.pp-all small').textContent='确认后串行试跑两次';
   panel.innerHTML=calibrationPanel(a,r.calibration);
  }
  else if(!r)panel.replaceChildren();
  else {
   const {estimate:e}=r.derivation;
   const mode=probeTierName(tier);
   if(tier==='variables'){
    showVariableTotal(r);
   }
   const link=where=>probeTarget(where,a,tier);
   const x=r.reused,p=r.review;
   const notes=r.rejected?.length?`<details><summary>未采用的结果（显示 ${r.rejected.length} 条）</summary>${r.rejected.map(j=>`<p>${esc(j.batch.slice(-8))} · ${esc(j.reason)}</p>`).join('')}</details>`:'';
   const help=(r.sampleOnly?'<p role="status">已清除暂存结果，原算例和校准样本均已保留。</p>':'')+`<div class="pp-kicker">${mode} · ${r.checked?'已核对 '+r.checked+' 个候选结果':'未找到其他同条件结果'}</div>`;
   const limits=tier==='variables'?(r.measurements?'<b>本机样本已核对</b>'+measurements(r.measurements):'')+variableBudget(r.cost,r.preflight,e):'';
   if(r.retention)panel.innerHTML=retainedHtml(a,r,entry);
   else if(x)panel.innerHTML=help+`<b>已有数据可用 · 无需新增计算</b>
    <p>批次 ${esc(x.source.batch.slice(-8))} 的 ${count(x.series.length)} 条序列已逐项核对。仅用于本次观测，保留原批次。</p>
    <a class="pp-link" href="${esc(link(x))}">查看可用数据 ↗</a>${notes}`;
   else if(p)panel.innerHTML=help+limits+`<b>${p.existing_batch?'已登记批次':'补测预算已准备 · 未提交'}</b>
    <p>${esc(p.record_name)} v${p.revision} · 清单 ${esc(p.id.slice(-8))}</p>
    ${p.existing_batch?`<a class="pp-link" href="/?panel=case&amp;batch=${esc(p.existing_batch.id)}&amp;index=0">查看批次进度 ↗</a>`:
    '<button class="primary" data-pp-budget>查看预算与提交确认</button>'}${notes}`;
   else if(r.preflight&&!r.preflight.allowed)panel.innerHTML=help+limits+'<button data-pp-plan="variables">重新核对资源</button>';
   else panel.innerHTML=help+limits+`<b>新增实算 1 项 · ${count(e.distinct_added_series??e.added_series)} 条新序列</b>
    <p>沿用原方案、气象、作息和步长，完整重算 ${esc(monthPeriodText(a.data.period))}，补充 ${count(e.distinct_added_readings??e.added_readings)} 个逐步读数。原方案和结果均保留。</p>
    ${limits?'':probeCostLine(r.cost)}
    <p>另存为「${esc(r.draft_name)}」v1。下一步只准备预算，提交还需单独确认。</p>
    <button data-pp-prepare class="primary">另存方案并准备预算</button>${notes}`;
  }
  if(entry.failure&&!entry.busy&&!entry.error){
   panel.insertAdjacentHTML('afterbegin',`<p role="alert">上次核验未完成。${esc(entry.failure)}</p>`);
  }
  if(full&&(!entry.busy||verifying)){
   find('.pp-body').scrollTop=a.restoreTop??top;
   a.restoreTop=null;
  }
  if(scroll&&a.initialTier!=='variables'){
   const body=find('.pp-body');
   body.scrollTop=body.scrollHeight;
   if(!entry.busy&&r?.measurements&&panel.clientHeight>body.clientHeight)
    body.scrollTop+=panel.getBoundingClientRect().top-body.getBoundingClientRect().top-8;
  }
 }
 function showPlan(a,tier,action,scroll=true){
  const entry=entryFor(a,tier),request=requestFor(a,tier);
  a.state.tier=tier;
  markTier(a.state);
  if(action==='restore'||entry.busy)return renderPlan(a,tier,entry);
  if(action==='prepare'){
   if(!entry.result?.derivation||entry.result.review||entry.result.reused||entry.result.preflight?.allowed===false)return;
   request.confirmed=true;request.intent=entry.result.derivation.intent;
  }
  const run=action==='calibrate';
  if(run&&(!entry.result?.calibration?.gate?.allowed||tier!=='variables'))return;
  if(action==='check'&&tier==='variables')request.calibration_preview=true;
  entry.busy=action;entry.error='';entry.failure='';entry.job=null;entry.choice=null;
  renderPlan(a,tier,entry,scroll);
  const call=run?api('/api/variable-calibration/start',{source:request.source,ticket:entry.result.calibration.ticket,confirmed:true}):
   api(action==='prepare'?'/api/probe-prepare':'/api/probe-plan',request);
  call.then(result=>{
    if(tier==='variables'&&!run){
     if(result.retention_job?.state==='running')return watchCheck(entry,request,result.retention_job);
     acceptCheck(entry,result);
    }
    const job=run?result:result.calibration;
    return run||job?.state==='running'?follow(a,entry,request,job):result;
   })
   .then(result=>{entry.result=result;})
   .catch(e=>{entry.error=e.message;})
   .finally(()=>{
    entry.busy=null;
    if(tier==='variables')refreshCheck(entry,scroll&&active===a);
    else if(active?.state===a.state)renderPlan(active,tier,entry,scroll&&active===a);
   });
 }
 async function openPrepared(a){
  const tier=a.state.tier,entry=entryFor(a,tier),p=entry.result?.review;
  if(!p||p.existing_batch||entry.busy)return;
  entry.busy='budget';renderPlan(a,tier,entry);
  try{
   const [execution,budget]=await Promise.all([api('/api/execution'),readCalculationBudget(p)]);
   if(active!==a||!dialog.open||a.state.tier!==tier||entry!==entryFor(a,tier))return;
   if(S.dirty)throw Error('请先保存正在编辑的方案，再进入计算队列。');
   hide();
   for(const el of [...document.querySelectorAll('dialog[open]')].reverse())el.close();
   S.execution=execution;if(!S.resourcesDirty)S.resourceDraft=copy(execution.resources);
   showBudgetPage(p,budget);
  }catch(e){entry.error=e.message;}
  finally{
   entry.busy=null;
   if(active?.state===a.state)renderPlan(active,tier,entry);
  }
 }
 function init(){
  dialog=document.createElement('dialog');dialog.id='probe-preview';
  dialog.setAttribute('aria-labelledby','pp-title');document.body.append(dialog);
  dialog.addEventListener('cancel',e=>{e.preventDefault();hide();});
  window.addEventListener('pagehide',keep);
  dialog.addEventListener('toggle',e=>{
   if(e.target.matches('[data-pp-evidence]')&&dialog.contains(e.target)&&active?.state)
    active.state.more=e.target.open;
  },true);
  dialog.addEventListener('change',e=>{
   if(e.target.hasAttribute('data-pp-compress')&&active?.state.tier==='variables'){
    entryFor(active,'variables').compress=e.target.checked;
    return;
   }
   const k=e.target.dataset.ppField;
   if(!k||!active?.data)return;
   const picks=active.state.picks;
   if(e.target.checked)picks.add(k);else picks.delete(k);
   selection(active,true);
  });
  dialog.addEventListener('click',e=>{
   e.stopPropagation();
   const b=e.target.closest('button'),a=active;
   if(!b||!a)return;
   if(b.hasAttribute('data-pp-back'))return a.question?location.assign(a.question.back):hide();
   if(b.hasAttribute('data-pp-retry'))return load(a);
   if(!a.data)return;
   if(b.hasAttribute('data-pp-recheck')&&a.state.tier==='variables')return startCheck(a,entryFor(a,'variables'),false);
   if(b.dataset.ppChoice||b.dataset.ppDecision)return retentionClick(a,b);
   if(b.hasAttribute('data-pp-calibrate'))return showPlan(a,'variables','calibrate');
   if(b.dataset.ppPlan)return showPlan(a,b.dataset.ppPlan,'check');
   if(b.hasAttribute('data-pp-prepare'))return showPlan(a,a.state.tier,'prepare');
   if(b.hasAttribute('data-pp-budget'))return openPrepared(a);
   if(b.dataset.ppRead){
    const id=Number(b.dataset.ppRead);
    hide();a.read(id);return;
   }
   if(b.hasAttribute('data-pp-copy')&&a.state.picks.size){
    const msg=checklist(a);
    if(!navigator.clipboard?.writeText)return manual(msg);
    Promise.resolve().then(()=>navigator.clipboard.writeText(msg)).then(()=>{
     if(active===a&&msg===checklist(a))find('[data-pp-note]').textContent='已复制清单 · 未提交计算';
    }).catch(()=>{if(active===a&&msg===checklist(a))manual(msg);});
   }
  });
 }
 function manual(value){
  const el=find('textarea');
  el.hidden=false;el.value=value;el.focus();el.select();
  find('[data-pp-note]').textContent='请手动复制清单';
 }
 async function load(a){
  const ticket=++sequence,inv=a.inv;
  find('.pp-body').innerHTML='<p role="status">正在核对原模型、表面和实际保存的区间，可以先返回。</p>';
  try{
   const p=await rtReadDetail(inv.batch,inv.index,inv.view_token,'probe-preview',{sha:inv.summary_sha256});
   if(ticket!==sequence||active!==a||!dialog.open)return;
   if(a.initialTier==='variables'){
    if(p.batch!==inv.batch||p.index!==inv.index||p.summary_sha256!==inv.summary_sha256)
     throw Error('原结果标识已变化，请从原批次重新打开。');
    const key=JSON.stringify([inv.view_token,'full',inv.batch,inv.index,inv.summary_sha256]);
    a.data=p;a.state=states.get(key)||{picks:new Set()};
    if(!states.has(key))place(a);
    states.delete(key);states.set(key,a.state);
    if(states.size>30)states.delete(states.keys().next().value);
    return fullContent(a);
   }
   const w=p.surfaces[a.surface];
   if(p.batch!==inv.batch||p.index!==inv.index||p.summary_sha256!==inv.summary_sha256||!w||
     w.zone!==a.zone||Object.values(w.fields).some(id=>id!=null&&!a.valid(id)))
    throw Error('表面、房间或原结果标识已变化，请从原批次重新打开。');
   a.data=p;a.where=w;
   const key=JSON.stringify([inv.view_token,a.surface,a.question?.back]);
   const first=Object.keys(w.fields).find(k=>w.fields[k]==null);
   a.state=states.get(key)||{picks:new Set(a.question?.missing||(first?[first]:[]))};
    a.state.sourceKey=JSON.stringify(requestFor(a,'variables').source);
   states.delete(key);states.set(key,a.state);
   if(states.size>30)states.delete(states.keys().next().value);
   find('footer').hidden=false;
   content(a);
  }catch(e){
   if(ticket!==sequence||active!==a)return;
   find('.pp-body').innerHTML=`<p role="alert">${esc(e.message)}</p><button data-pp-retry>重新核对</button>`;
  }
 }
 return (inv,g,button,valid,read,question=null,initialTier=null)=>{
  if(!dialog)init();
  if(dialog.open)return;
  const a=active={inv,surface:g.key.toUpperCase(),zone:String(g.zone||'').toUpperCase(),button,valid,read,question,initialTier};
  dialog.innerHTML=`<header><h2 id="pp-title">${initialTier==='variables'?'核对全量记录':'补测范围预览'}</h2><button data-pp-back autofocus>${question?'返回研究问题':'返回图表'}</button></header>
    <div class="pp-body"></div><footer hidden><div><span data-pp-note role="status"></span></div>
    <button data-pp-copy>复制所选补测清单</button><textarea aria-label="手动复制清单" readonly hidden></textarea></footer>`;
  dialog.showModal();void load(a);
 };
})();

function probeTarget(reuse,a,tier){
 const source=reuse.source,params=new URLSearchParams({batch:source.batch,index:source.index,sha:source.sha256});
 const {period}=a.data;
 const date=(i)=>period.slice(i,i+2).map(v=>String(v).padStart(2,'0')).join('-');
 params.set('start',a.question?.start||date(0));params.set('end',a.question?.end||date(2));
 if(tier==='variables'){
  params.set('panel','case');params.set('section','result');
  params.delete('start');params.delete('end');return '/?'+params;
 }
 const ids=reuse.series.filter(row=>row.key.toUpperCase()===a.surface||row.key.toUpperCase()===a.where.zone);
 if(a.question&&ids.some(r=>r.field===a.question.focus)&&ids.some(r=>r.field==='air')){
  params.set('focus',a.question.focus);params.set('surface',a.surface);params.set('frequency','Timestep');
  return '/research-questions.html?'+params;
 }
 params.set('panel','case');params.set('section','result');params.set('explorer','1');
 params.set('variables',(ids.length?ids:reuse.series).slice(0,4).map(r=>r.sql_id).join(','));
 return '/?'+params;
}
function probeBudgetOrigin(d){
 const args=new URLSearchParams({panel:'case',section:'result',batch:d.source.batch,index:d.source.index});
 return `<div class="pp-origin"><b>${probeTierName(d.tier)} · 新增 ${(d.estimate.distinct_added_readings??d.estimate.added_readings).toLocaleString('zh-CN')} 个可查读数</b>
 <div>${esc(d.record_name)} v${d.revision} · 原批次 ${esc(d.source.batch.slice(-8))} · 沿用气象、作息和原时段
 <a href="/?${esc(String(args))}" target="_blank" rel="noopener">核对原结果 ↗</a></div></div>`;
}


function probeTierName(tier){
 return {selected:'指定补测',envelope:'整栋详细记录',variables:'全变量试验（不含表计）'}[tier]||'补测';
}
function variableBudget(cost,gate,e){
 const mb=n=>Number.isFinite(n)?(n/1048576).toFixed(2)+' MiB':'未知';
 const gib=n=>Number.isFinite(n)?n.toFixed(2)+' GiB':'未知';
 const num=n=>Number.isFinite(n)?n.toLocaleString('zh-CN'):'未知';
 const series=e.distinct_series??e.total_series,added=e.distinct_added_series??e.added_series;
 const merged=e.total_series-series;
 return `<div class="variable-budget">
  <b>预计可查 ${num(e.distinct_readings??e.total_readings)} 个逐步读数</b>
  <p>原有 ${num(series-added)} 条，新增 ${num(added)} 条，共 ${num(series)} 条 × ${num(e.points_per_series)} 步。月度与全期汇总另保留。</p>
  ${merged>0?`<p>原库按 ${num(e.total_series)} 条序列、${num(e.total_readings)} 个逐步读数估算空间。同一对象、指标和时段下逐值相同的 ${num(merged)} 条重复记录，查询、作图和导出只计一次。原编号均保留。</p>`:''}
  ${e.excluded?.length?`<p>原字典 ${num(e.dictionary_names)} 个名称，排除 ${num(e.excluded.length)} 项。${esc(e.excluded_reason)}</p>`:''}
  <p>同条件参考样本${e.excluded?.length&&!cost?.exact_trial?'（排除前）':''}　结果库 ${mb(cost?.sql_bytes)} · 运行目录 ${mb(cost?.run_bytes)} · 引擎 ${Number.isFinite(cost?.elapsed_seconds)?cost.elapsed_seconds.toFixed(2)+' 秒':'未知'}<br>
  峰值驻留 ${gib(cost?.observed_peak_gib)} · 峰值提交 ${gib(cost?.observed_peak_commit_gib)}。实测值不含排队，实际用量可能变化。</p>
  <small>${esc(cost?.note||'资源数值仅供参考。')}</small>
  ${gate?.month_limits?`<p>整月运行保护 · 引擎最多 ${num(gate.month_limits.seconds)} 秒，进程内存 ${gib(gate.month_limits.memory_gib)}，运行目录 ${gib(gate.month_limits.target_bytes/1073741824)}。超限或跌破预留时停止本次运行。核验时间另计。</p>`:''}
  ${gate?`<p>本次预检含预留　${gate.capacity?.same_volume?'结果和工作区同盘共需 '+mb(gate.required_disk_bytes):'结果盘需 '+mb(gate.required_disk_bytes)+'，工作区需 '+mb(gate.required_workspace_bytes)}。可用及可提交内存均需 ${gib(gate.required_memory_gib)}，当前分别为 ${gib(gate.available_gib)} 和 ${gib(gate.commit_available_gib)}。</p>
  ${gate.allowed?'<p>单项资源预检通过。提交时会复核，启动还取决于在算任务、共享名额和实时余量。</p>':'<p class="warning" role="alert">'+esc(gate.reason||'资源依据不足，请重新核对。')+'</p>'}`:''}
 </div>`;
}
function probeCostLine(cost){
 const c=cost?.measured||cost;
 if(!c?.run_bytes)return '<p>暂无同条件实测，耗时和文件体积未知。</p>';
 const label=cost.measured?'同条件单次实测':'按同条件范围插值';
 return `<p>${label} · 结果目录 ${(c.run_bytes/1048576).toFixed(2)} MiB · ${c.elapsed_seconds?Number(c.elapsed_seconds).toFixed(2)+' 秒':'耗时未知'}。实际开销可能变化。</p>`;
}

