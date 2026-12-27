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
    const select=$('frequency');
    select.querySelector('[data-minutes]')?.remove();
    if(q.has('minutes')){
      const option=new Option('每 '+q.get('minutes')+' 分钟','m:'+q.get('minutes'));
      option.dataset.minutes='';select.append(option);select.value=option.value;
    }else select.value=q.get('frequency') || 'auto';
    $('city').required = !q.has('batch');
    $('period').value = q.has('start') ? 'range' : q.has('season') ? 'summer' : q.get('days')==='3'?'three':'all';
    toggle();
  }
  function toggle(){
    const exact = $('period').value === 'range';
    $('window').hidden = !exact;
    $('start').required = $('end').required = exact;
  }
  function title(r) {
    if (r.reason==='frequency_mismatch')return '记录间隔与要求不同';
    if (r.status === 'ready') return r.reuse ? '可复用已有结果，无需新增计算' : '原结果已能回答，无需新增计算';
    if (r.answer?.alternative) return '所选频率有缺项，可先看已存'+r.answer.alternative.label+'记录';
    if (r.status === 'registered') return '已登记补测，等待核对结果';
    if (r.status === 'missing') return r.plan ? (r.review?'已有补测预算，等待确认':'缺少逐步记录，建议补算 1 个算例') : '现有记录不足';
    if (r.status === 'object_missing') return '找不到指定屋面';
    if (r.status === 'choose') return r.answer ? '请确认观测对象' : '请选择原算例';
    return r.choices.length ? '这些结果暂不能用于屋面问答' : '本次未找到可用结果';
  }
  function ready(a) {
    const {label,unit}=a.required[0];
    const peak=(name,v,u)=>{
      const title=name+' '+v.start+'–'+v.end+'，在图上核对';
      const text=`<span>${name} ${esc(v.start)}–${esc(v.end)}</span> <span>${value(v.value,esc(u))}</span>`;
      return v.chart_url?`<a title="${esc(title)}" href="${esc(v.chart_url)}">${text}</a>`:`<small>${text}</small>`;
    };
    return `<div class="values">${a.days.map(d=>{
      const n=d.delta_minutes;
      const text=Number.isFinite(n) ? (n===0?'同一区间达峰':`室温${n>0?'晚':'早'} ${Math.abs(n)} 分钟`) : '峰值时差不唯一';
      return `<div class="day"><small>${esc(d.date)} · ${d.count} 对读数</small><b>${text}</b>
        ${peak('屋面',d.surface_peak,unit)}${peak('室温',d.air_peak,'°C')}
        ${d.note?`<small class="edge">${esc(d.note)}</small>`:''}</div>`;
    }).join('')}</div>
    <p class="muted">点击峰值区间可在图上核对。${esc(label)}与相邻热区空气均温均为 ${esc(a.saved_minutes)} 分钟区间均值。峰值先后不能证明因果。</p>`;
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
    const opts=a && !a.surface && ['choose','object_missing'].includes(r.status);
    const extra = a && r.original ? `${esc(r.original.city)}　${esc(a.start)} – ${esc(a.end)}　${esc(a.surface)}${a.zone?' / '+esc(a.zone):''}`:'查询结果';
    report.dataset.status=r.status;
    report.innerHTML=`<section class="paper hero ${ok?'':'wait'}"><div class="eyebrow">${extra}</div>
      <h2>${esc(title(r))}</h2><p>${esc(r.message)}</p>
      ${r.status==='unavailable' && r.choices.length?'':'<p class="muted">'+esc(r.frequency_note)+'</p>'}
      ${opts?`<div class="sources roofs">${a.surfaces.map(s=>`<button data-wall="${esc(s.surface)}">${esc(s.surface)}<small>相邻热区 ${esc(s.zone)}</small></button>`).join('')}</div>`:''}
      ${!a && !r.reason && r.choices.length?'<div class="purpose-list" id="candidates"></div>':''}
      ${a && !ok?a.required.map(d=>`<small>${esc(d.object)}　${esc(d.label)}　${esc(d.reason || (d.count ? d.count+' 个区间':'请核对'))}</small>`).join(''):''}
      ${a?.alternative?`<div class="actions"><button class="primary" id="alternative">查看${esc(a.alternative.label)}记录 · ${esc(a.alternative.count)} 对</button></div>`:''}
      ${ok?ready(a):r.plan && r.status==='missing'?(a?.alternative?'<details id="step-budget"><summary>仍需逐步读数时，查看补测量与资源依据</summary>'+budget(r)+'</details>':budget(r)):''}
      ${r.original?`<div class="verify-source"><b>${esc(r.original.name)} · v${esc(r.original.revision)}</b>　原批次尾号 ${esc(r.original.batch.slice(-8))}${r.reuse?'　→　取值批次尾号 '+esc(a.source.batch.slice(-8)):''}</div>`:''}
      <div class="actions">
      ${ok?tab(r.link,'看曲线、导出与追问',true):r.plan?tab(a.links.probe,r.review?'查看已有预算与进度':'核对补测与预算',!a?.alternative):''}
      ${r.link && !ok?tab(r.link,'查看逐项依据'):''}
      <button id="again">重新核对</button></div>
      <div id="question">
        <label for="prompt" id="ask">继续问 Agent <span>可选 · 自动附上本次查询和来源</span></label>
        <div class="question-entry"><textarea id="prompt" maxlength="500" rows="1" aria-describedby="ask-help" placeholder="${ok?'例如，最后一天的时差能说明什么？':opts?'例如，选屋面时需要注意什么？':'例如，现有数据能回答哪些问题？'}"></textarea>
        <button id="copy" class="primary">复制问题与来源</button></div>
        <small id="ask-help">复制后，粘贴到能访问本机的 Agent 对话里。这里不会自动发送。</small>
        <small id="copied" role="status"></small>
      </div>
      ${evidence(r,a)}</section>`;
    $('again').onclick = () => run(active,{refresh:true});
    if (a?.alternative) $('alternative').onclick=()=>{
      const p=new URLSearchParams(active);
      p.delete('minutes');p.set('frequency',a.alternative.frequency);
      for(const k of ['batch','index','sha'])p.set(k,r.original[k]);
      run(p.toString());
    };
    for(const b of report.querySelectorAll('[data-wall]')) b.onclick=()=>{
      const p = new URLSearchParams(active);
      p.set('surface',b.dataset.wall);
      const note=$('parse-note');
      delete note.dataset.error;
      note.textContent='已按你的选择改查 '+b.dataset.wall+'，保留来源和日期。';
      run(p);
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
    const prompt=$('prompt'), status=$('copied');
    prompt.oninput=()=>{
      status.replaceChildren();
      prompt.style.height='auto';
      prompt.style.height=(prompt.scrollHeight+2)+'px';
    };
    $('copy').onclick=async ()=>{
      const url=new URL(r.query_url||'/api/research-flow?'+active,location.origin);
      url.searchParams.set('brief','1');
      const question=prompt.value;
      const task=[question.trim()||'请帮我核对这次屋面与相邻房间的查询结果。',
        '只读以下本机摘要，不替换测点或频率，不提交、不签收。先给简短结论，再附证据和入口。',
        url.href,
        '先看 status 和 choices[].purpose。object_missing 或 choose 时只列返回的选项，等我确认后再指定 surface 或 batch、index、sha。不要遍查候选。',
        'missing 时看 answer.required 的实际频率、plan 和 cost，区分求解步长和保存间隔。受限或无法核实时说明原因。',
        'ready 时用 answer.source 和 answer.days 核对峰值、时差和日界，给原图链接。取原值用峰值的 reading_url，24:00 为当日区间终点。仅在需独立复算时取一次 full_url，不打印整段序列。',
        title(r), r.message, r.frequency_note,
        a?.alternative?'已有其他保存频率，可另查。不能替代所选频率或据此还原更细的峰值。'+address(a.alternative.link):'',
        a?`${a.surface||''} ${a.zone||''} · ${a.source.batch} / ${a.source.index} · ${a.source.summary_sha256}`:'',
        r.link?address(r.link):'',ok?'区间均值的同日峰值时差仅描述先后，请标注日界。':''].filter(Boolean).join('\n');
      try {await navigator.clipboard.writeText(task);if(question===prompt.value)status.textContent='已复制。请到 Agent 对话中粘贴。'}
      catch {
        if(question!==prompt.value)return;
        const box=document.createElement('textarea');box.readOnly=true;box.value=task;
        box.setAttribute('aria-label','手动复制问题与来源');
        status.replaceChildren('浏览器未允许自动复制。请手动复制下方内容。',box);box.select();
      }
    };
  }
  const flights=new Map();
  function load(path){
    if(flights.has(path))return flights.get(path);
    const work=fetch(path,{cache:'no-store',redirect:'error',mode:'same-origin'}).then(async res=>{
      const body=await res.json();
      if(!res.ok)throw Error(body.error||body.message||'暂时无法核对，请重试。');
      return body;
    }).finally(()=>flights.delete(path));
    flights.set(path,work);
    return work;
  }
  function pin(p,ref){
    for(const k of ['batch','index','sha'])p.set(k,ref[k]);
  }
  function setBinding(p){
    const fixed=p.has('batch');
    $('unlock').hidden=!fixed;
    $('binding').textContent=fixed?'原批次尾号 '+p.get('batch').slice(-8)+' · 算例 '+(Number(p.get('index'))+1):'按地点匹配已登记的批次';
  }
  async function run(raw,{refresh=false}={}) {
    const p=new URLSearchParams(raw);
    p.delete('brief');
    const key=p.toString();
    if (key===active && (loading || (!refresh && last && !report.hidden))) {
      if(last)report.scrollIntoView({block:'start'});
      return;
    }
    remember();
    const previous=getState(), ticket=++serial;
    ResultPurpose.reset();
    active=key;loading=true;last=null;
    scope(p);
    setBinding(p);
    history.replaceState(null,'','?'+key);
    $('resume').hidden=true;
    notice.textContent='正在核对实际保存的序列和来源…'; delete notice.dataset.error;
    report.hidden=false;report.replaceChildren();delete report.dataset.status;
    try {
      // This page displays peaks. The linked curves load the full series when opened.
      const brief=new URLSearchParams(p);brief.set('brief','1');
      const data=await load('/api/research-flow?'+brief);
      if(ticket!==serial) return;
      if(data.original){
        pin(p,data.original);active=p.toString();setBinding(p);
        history.replaceState(null,'','?'+active);
      }
      draw(data);last=data;loading=false;notice.textContent='';
      if(data.original && !p.has('city'))$('city').placeholder=data.original.city;
      if(previous.key===active && previous.status===data.status && previous.digest===data.answer?.source?.summary_sha256){
        for(const id of previous.opened||[]) {const el=$(id);if(el?.tagName==='DETAILS')el.open=true}
        if(Number.isFinite(previous.top)) scrollTo(0,previous.top);
      } else if(report.getBoundingClientRect().top>innerHeight*.7){
        report.scrollIntoView({block:'start'});
      }
      remember();
    } catch (err) {
      if(ticket!==serial)return;
      loading=false;notice.dataset.error='1';notice.textContent=err.message+' ';
      const retry=document.createElement('button');retry.textContent='重试';retry.onclick=()=>run(key,{refresh:true});notice.append(retry);
    }
  }
  function formScope() {
    const city=$('city').value.trim(), old=new URLSearchParams(active);
    const freq=$('frequency').value, p=new URLSearchParams({focus:$('focus').value});
    if(freq.startsWith('m:'))p.set('minutes',freq.slice(2));else p.set('frequency',freq);
    if(city)p.set('city',city);
    if(old.has('batch')&&city===(old.get('city')||'')){
      for(const k of ['batch','index','sha'])p.set(k,old.get(k));
    }
    if($('surface').value.trim()) p.set('surface',$('surface').value.trim());
    if($('period').value==='summer'){p.set('season','summer');p.set('days','3')}
    if($('period').value==='three')p.set('days','3');
    if($('period').value==='range'){p.set('start',$('start').value.trim());p.set('end',$('end').value.trim())}
    return p;
  }
  function dirty(){
    remember();++serial;loading=false;
    report.hidden=true;notice.textContent='条件已更改，请重新查询。';delete notice.dataset.error;
  }
  $('filter').oninput=()=>{
    dirty();setBinding(formScope());
    $('parse-note').textContent='下方条件已修改，点“按条件查”以新条件为准。';delete $('parse-note').dataset.error;
  };
  $('sentence').oninput=()=>{
    $('parse-note').textContent='按“识别并查询”使用这句话。下方仍是上次查询的条件。';
    delete $('parse-note').dataset.error;
  };
  $('filter').onsubmit=e=>{e.preventDefault();run(formScope());};
  $('period').onchange=toggle;
  $('unlock').onclick=()=>{
    const p=formScope();
    for(const k of ['batch','index','sha'])p.delete(k);
    if(!p.has('city')){
      const city=last?.original?.city||last?.choices?.[0]?.city;
      if(city)p.set('city',city);
    }
    if(!p.has('city')){dirty();active='';scope(p);setBinding(p);$('city').focus();return;}
    run(p);
  };
  $('resume').onclick=()=>run(getState().key);
  $('example').onclick=()=>{$('sentence').value=$('example').textContent;$('sentence').focus()};
  $('question-search').onsubmit=async event=>{
    event.preventDefault();
    const note=$('parse-note'), raw=$('sentence').value.trim();
    dirty();const ticket=serial;
    notice.textContent='';delete note.dataset.error;note.textContent='正在核对已登记的地点…';
    try{
      const index=await load('/api/result-index');
      if(ticket!==serial || raw!==$('sentence').value.trim())return;
      const terms=RoofQuery.interpret(raw,index.batches.flatMap(b=>b.site_names||[]));
      if(!terms.surface)delete terms.surface;
      const p=new URLSearchParams(terms), old=new URLSearchParams(active);
      if(terms.city===old.get('city') && old.has('batch'))pin(p,Object.fromEntries(old));
      note.textContent='已把问题填入下方条件。请核对指标和范围。';
      await run(p);
    }catch(e){
      if(ticket!==serial)return;
      note.dataset.error='1';note.textContent=e.message;
    }
  };
  addEventListener('pagehide',remember);
  addEventListener('pageshow',e=>{if(e.persisted&&active&&!last&&!loading)run(active)});
  if(location.search)run(location.search);
  else $('resume').hidden=!getState().key;
})();
