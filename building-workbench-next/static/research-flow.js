(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const address = path => new URL(path,location.origin).href;
  const bytes = n => Number.isFinite(n) ? (n/1048576).toFixed(2)+' MiB' : '未知';
  const value = (n,unit) => Number.isFinite(n) ? n.toFixed(2)+' '+unit : '未知';
  const period = a => a ? a[0]+' 月 '+a[1]+' 日 – '+a[2]+' 月 '+a[3]+' 日' : '';
  const metric = (label,n) => `<div><small>${esc(label)}</small><b>${esc(n)}</b></div>`;
  const tab = (path,caption,main=false) => path ? `<a target="_blank" rel="noopener" href="${esc(path)}" class="${main?'primary':''}">${esc(caption)} ↗</a>` : '';
  const store = 'research.flow.v1';
  const report = $('report'), notice = $('notice');
  let last, active = '', loading = false, serial = 0;
  const getState = () => { try {return JSON.parse(localStorage.getItem(store)) || {}} catch {return {}} };
  function remember() {
    if (!last || loading) return;
    const state = {key:active, top:scrollY, opened:[...report.querySelectorAll('details[open]')].map(el=>el.id),
      digest:last.answer?.source?.summary_sha256, status:last.status};
    try {localStorage.setItem(store, JSON.stringify(state))} catch {}
  }
  function scope(q) {
    for (const name of ['city','surface','start','end']) $(name).value = q.get(name) || '';
    $('focus').value = q.get('focus') || 'outside';
    $('frequency').value = q.get('frequency') || 'auto';
    $('city').required = !q.has('batch');
    $('period').value = q.has('start') ? 'range' : q.has('season') ? 'summer' : 'all';
    toggle();
  }
  function toggle(){
    const exact = $('period').value === 'range';
    $('window').hidden = !exact;
    $('start').required = $('end').required = exact;
  }
  function title(r) {
    if (r.status === 'ready') return r.reuse ? '可复用已有结果，无需新增计算' : '原结果已能回答，无需新增计算';
    if (r.answer?.alternative) return '所选频率有缺项，可先看已存'+r.answer.alternative.label+'记录';
    if (r.status === 'registered') return '已登记补测，等待核对结果';
    if (r.status === 'missing') return r.plan ? (r.review?'已有补测预算，等待确认':'缺少逐步记录，建议补算 1 个算例') : '现有记录不足';
    if (r.status === 'object_missing') return '找不到指定屋面';
    if (r.status === 'choose') return r.answer ? '请确认观测对象' : '请选择原算例';
    return r.choices.length ? '这些结果暂不能用于屋面问答' : '本次未找到可用结果';
  }
  function ready(a) {
    const label = a.required[0].label, unit = a.required[0].unit;
    return `<div class="metrics">${a.days.map(d=>{
      const n=d.delta_minutes;
      const text=Number.isFinite(n) ? (n===0?'同一时段达峰':`室温${n>0?'晚':'早'} ${Math.abs(n)} 分钟`) : '待核对';
      const p=(tag,v,u)=> `<small>${esc(tag)} ${esc(v.start)}–${esc(v.end)} · ${value(v.value,esc(u))}</small>`;
      return `<div><small>${esc(d.date)} · ${d.count} 对读数</small><b>${text}</b>${p('屋面',d.surface_peak,unit)}${p('室温',d.air_peak,'°C')}${d.note?`<small>⚠ ${esc(d.note)}</small>`:''}</div>`;
    }).join('')}</div>
    <p class="muted">${esc(label)}与相邻热区空气均温，每 ${esc(a.saved_minutes)} 分钟取区间均值。比较同一天的最高值，不能据此认定因果。</p>`;
  }
  function budget(r) {
    const e=r.plan.estimate, cost=r.cost||{}, m=cost.measured || cost;
    return `<div class="metrics">${metric('按原条件另算',r.new_cases+' 个算例')}${metric('新增逐步序列',e.added_series+' 条')}${metric('新增读数',e.added_readings.toLocaleString('zh-CN')+' 个')}</div>
      <h3>${cost.measured?'同机同条件单次试跑':'资源参考'} · ${esc(period(r.plan.period))}</h3>
      <p>引擎用时 ${value(m.elapsed_seconds,'秒')}　结果库 ${bytes(m.sql_bytes)}　运行目录 ${bytes(m.run_bytes)}　峰值驻留 ${value(m.peak_gib,'GiB')}</p>
      <small>${cost.measured?'仅供判断量级，实际耗时和空间会变动。':esc(cost.note)} 确认提交前还会重新检查保存位置和空间。</small>`;
  }
  function evidence(r,a) {
    if (!a) return '';
    return `<details id="measures"><summary>所需物理量与实际保存频率</summary>
      <div class="sources">${a.required.map(d=>`<div class="source"><b>${esc(d.label)} · ${esc(d.unit)}</b>
        <p>${esc(d.object)} · ${esc(d.reason || (d.count ? d.count+' 个区间':'待核对'))}</p>
        <small>${esc(d.meaning)}</small><small>同口径登记频率　${esc(d.registered_frequencies.join('、') || '无')}</small><code>${esc(d.sql_name)}</code></div>`).join('')}</div></details>
      <details id="trace"><summary>${r.files?.rows?.length?'来源、保存档位与文件体积':'来源与结果指纹'}</summary>
      <p>${esc(r.original.name)} · v${esc(r.original.revision)} · ${esc(period(r.original.period))}</p>
      <small>原批次 / ${esc(r.original.index)}</small><code>${esc(r.original.batch)} · ${esc(r.original.sha)}</code>
      <small>本次核对的原始结果 / ${esc(a.source.index)}</small><code>${esc(a.source.batch)} · ${esc(a.source.summary_sha256)}</code>
      <small>SQL 文件 SHA-256</small><code>${esc(a.source.sql_sha256)}</code>
      ${r.reuse?`<small>${esc(r.reuse.reason)} · 模型与依赖核对值</small><code>${esc(r.reuse.physical_digest)}</code>`:''}
      <div class="sources">${(r.files?.rows||[]).map(f=>`<div class="source"><b>${esc(f.tier?.label)}</b>
        <small>${esc(f.ref?.batch)}</small>结果库 ${bytes(f.sql_bytes)} · 登记文件 ${bytes(f.registered_bytes)}<small>${esc(f.state_label)}</small></div>`).join('')}</div>
      <small>${esc(r.files?.note)}</small>${tab(a.links.case,'查看对应批次')}</details>`;
  }
  function draw(r) {
    const a=r.answer, ok=r.status==='ready';
    const opts=a && ['choose','object_missing'].includes(r.status);
    const extra = a && r.original ? `${esc(r.original.city)}　${esc(a.start)} – ${esc(a.end)}　${esc(a.surface)}${a.zone?' / '+esc(a.zone):''}`:'查询结果';
    report.dataset.status=r.status;
    report.innerHTML=`<section class="paper hero ${ok?'':'wait'}"><div class="eyebrow">${extra}</div>
      <h2>${esc(title(r))}</h2><p>${esc(r.message)}</p>
      ${r.status==='unavailable' && r.choices.length?'':'<p class="muted">'+esc(r.frequency_note)+'</p>'}
      ${opts?`<div class="sources">${a.surfaces.map(s=>`<button data-wall="${esc(s.surface)}">${esc(s.surface)}<small>相邻热区 ${esc(s.zone)}</small></button>`).join('')}</div>`:''}
      ${!a && r.choices.length?'<div class="purpose-list" id="candidates"></div>':''}
      ${a && !ok?a.required.map(d=>`<small>${esc(d.object)}　${esc(d.label)}　${esc(d.reason || (d.count ? d.count+' 个区间':'请核对'))}</small>`).join(''):''}
      ${a?.alternative?`<div class="actions"><button class="primary" id="alternative">查看${esc(a.alternative.label)}记录 · ${esc(a.alternative.count)} 对</button></div>`:''}
      ${ok?ready(a):r.plan && r.status==='missing'?(a?.alternative?'<details id="step-budget"><summary>仍需逐步读数时，查看补测量与资源依据</summary>'+budget(r)+'</details>':budget(r)):''}
      <div class="actions">
      ${ok?tab(r.link,'看曲线、导出与追问',true):r.plan?tab(a.links.probe,r.review?'查看已有预算与进度':'核对补测与预算',!a?.alternative):''}
      ${r.link && !ok?tab(r.link,'查看逐项依据'):''}
      <button id="again">重新核对</button><button id="ask">复制给本机 Agent</button></div>
      <div id="question" hidden><label>想继续问什么（可选）<input id="prompt" maxlength="500"></label>
      <button id="copy">复制问题与来源</button><small id="copied" role="status"></small></div>
      ${evidence(r,a)}</section>`;
    $('again').onclick = () => run(active);
    if (a?.alternative) $('alternative').onclick=()=>{
      const p=new URLSearchParams(active);
      p.set('frequency',a.alternative.frequency);
      for(const k of ['batch','index','sha'])p.set(k,r.original[k]);
      run(p.toString());
    };
    for(const b of report.querySelectorAll('[data-wall]')) b.onclick=()=>{
      const p = new URLSearchParams(active); p.set('surface',b.dataset.wall); run(p.toString());
    };
    const list = $('candidates');
    if (list) {
      const current = r.choices.filter(v=>v.purpose.state !== 'pending');
      const pending = r.choices.filter(v=>v.purpose.state === 'pending');
      const show = v => ResultPurpose.card(v,()=>{
        const p = new URLSearchParams(active);
        for (const k of ['batch','index','sha']) p.set(k,v[k]);
        run(p.toString());
      });
      list.append(...current.map(show));
      if (current.length && pending.length) {
        const rest=document.createElement('details'), label=document.createElement('summary');
        label.textContent='未完成或已取消 · '+pending.length+' 项';
        rest.id='remaining';rest.append(label,...pending.map(show));list.append(rest);
      } else list.append(...pending.map(show));
    }
    $('ask').onclick=()=>{$('question').hidden=false;$('prompt').focus()};
    $('copy').onclick=async ()=>{
      const task=[$('prompt').value.trim(), '只读查询下方地址。先用一次 GET 的结果回答，证据冲突再查。不替换测点、不提交、不签收。',
        '若为 object_missing 或 choose，只列本次返回的候选并等我选。选定后仅修改 surface 或一次指定 batch、index、sha。',
        '先看 choices[].purpose。屋面受限时说明范围，不替换来源。核对具体用途时只读对应的 evidence_url，逐项区分已签收、旧试算和未核实的记录。',
        '请区分求解步长、请求频率和各项实际记录，未配对时不要报告共同保存频率。若为 missing，用 required 的频率及 cost 说明缺项与最小补算量。ready 时列同日峰值区间、时差、日界和图表链接。',
        address('/api/research-flow?'+active), title(r), r.message, r.frequency_note,
        a?.alternative?'已有其他保存频率，可另查。不能替代所选频率或据此还原更细的峰值。'+address(a.alternative.link):'',
        a?`${a.surface||''} ${a.zone||''} · ${a.source.batch} / ${a.source.index} · ${a.source.summary_sha256}`:'',
        r.link?address(r.link):'',ok?'区间均值的同日峰值时差仅描述先后，请标注日界。':''].filter(Boolean).join('\n');
      try {await navigator.clipboard.writeText(task);$('copied').textContent='已复制，本机使用。'}
      catch {const box=document.createElement('textarea');box.readOnly=true;box.value=task;$('copied').replaceChildren(box);box.select()}
    };
  }
  async function run(raw) {
    const p=new URLSearchParams(raw), key=p.toString();
    if (loading && key===active) return;
    remember();
    const previous=getState(), ticket=++serial;
    ResultPurpose.reset();
    active=key;loading=true;last=null;
    scope(p);
    history.replaceState(null,'','?'+key);
    $('resume').hidden=true;
    $('binding').textContent=p.has('batch')?'已指定原算例。切换频率保留来源，改地点后重新匹配。':'查询只读取结果。准备预算与提交计算分别确认。';
    notice.textContent='正在核对实际保存的序列和来源…';
    report.replaceChildren();delete report.dataset.status;
    try {
      const res=await fetch('/api/research-flow?'+key,{cache:'no-store'});
      const data=await res.json();
      if(!res.ok) throw Error(data.error || data.message || '暂时无法核对，请重试。');
      if(ticket!==serial) return;
      draw(data);last=data;loading=false;notice.textContent='';
      if(previous.key===key && previous.status===data.status && previous.digest===data.answer?.source?.summary_sha256){
        for(const id of previous.opened||[]) {const el=$(id);if(el?.tagName==='DETAILS')el.open=true}
        if(Number.isFinite(previous.top)) scrollTo(0,previous.top);
      }
      remember();
    } catch (err) {
      if(ticket!==serial)return;
      loading=false; notice.textContent=err.message+' ';
      const retry=document.createElement('button');retry.textContent='重试';retry.onclick=()=>run(key);notice.append(retry);
    }
  }
  $('filter').onsubmit = e => {
    e.preventDefault();
    const city=$('city').value.trim(),old=new URLSearchParams(active);
    const p=new URLSearchParams({focus:$('focus').value,frequency:$('frequency').value});
    if(city)p.set('city',city);
    if(old.has('batch')&&city===(old.get('city')||'')){
      for(const k of ['batch','index','sha'])p.set(k,old.get(k));
    }
    if($('surface').value.trim()) p.set('surface',$('surface').value.trim());
    if($('period').value==='summer'){p.set('season','summer');p.set('days','3')}
    if($('period').value==='range'){p.set('start',$('start').value.trim());p.set('end',$('end').value.trim())}
    run(p.toString());
  };
  $('period').onchange=toggle;
  $('resume').onclick=()=>run(getState().key);
  addEventListener('pagehide',remember);
  addEventListener('pageshow',e=>{if(e.persisted&&active)run(active)});
  if(location.search)run(location.search);
  else $('resume').hidden=!getState().key;
})();
