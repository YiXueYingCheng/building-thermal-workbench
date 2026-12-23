/* Shared by the city search and the batch picker. Never grants a new use. */
(() => {
  'use strict';
  const el = (type, style, text) => {
    const node = document.createElement(type);
    if (style) node.className = style;
    if (text != null) node.textContent = text;
    return node;
  };
  const button = (caption, action, style) => {
    const b = el('button',style,caption);
    b.type = 'button';
    b.addEventListener('click',action);
    return b;
  };
  const stamp = v => (v || '').slice(0,16).replace('T',' ');
  const period = v => {
    const [a,b,c,d] = v.period;
    return a === 1 && b === 1 && c === 12 && d === 31 ? '全年' : a+' 月 '+b+' 日 – '+c+' 月 '+d+' 日';
  };
  const ref = v => v.batch+' / #'+v.index+' / '+(v.purpose?.calendar_sha || v.sha);
  const records = {verified:'已签收 · 依据相符',unsigned:'未签收',outdated:'依据待复核',record_only:'仅存说明'};
  const flight = new Map();
  let dialog, body, heading, sub, opener, active = '', previous, generation = 0;
  function ensureDialog() {
    if (dialog) return;
    dialog = el('dialog','purpose-dialog');
    dialog.setAttribute('aria-labelledby','purpose-heading');
    const bar = el('div','purpose-header');
    const labels = el('div');
    heading = el('h2',null,'用途与依据');
    heading.id = 'purpose-heading';
    sub = el('div','purpose-meta');
    labels.append(heading,sub);
    const remember = () => {
      if (dialog.open && previous && previous.key === active) {
        previous.top = body.scrollTop;
        previous.open = [...body.querySelectorAll('details')].map(d => d.open);
      }
    };
    const close = button('关闭',() => { remember(); dialog.close(); });
    dialog.addEventListener('cancel', remember);
    close.autofocus = true;
    bar.append(labels, close);
    body = el('div','purpose-body');
    body.setAttribute('aria-live','polite');
    body.tabIndex = 0;
    dialog.append(bar,body);
    document.body.append(dialog);
    dialog.addEventListener('close',() => {
      if (dialog.open) return;
      if (opener?.isConnected) opener.focus({preventScroll:true});
    });
  }
  function provenance(row) {
    const box = el('details','purpose-proof');
    box.append(el('summary',null,'查看编号与指纹'));
    const fingerprint = row.report_sha256 || row.evidence_sha256;
    if (row.id) box.append(el('code',null,row.id));
    if (fingerprint) {
      box.append(el('small',null,row.report_sha256 ? '报告 SHA-256' : '签收依据 SHA-256'),el('code',null,fingerprint));
    }
    if (row.id && /^review_[a-f0-9]{32}$/.test(row.id) && row.url === '/api/result-reviews/'+row.id) {
      const link = el('a',null,'查看原复核记录（JSON） ↗');
      link.href = row.url; link.target = '_blank'; link.rel = 'noopener';
      const hint = row.state === 'verified'
        ? '原记录可能还显示“尚未采用”。采用范围请看最终签收内容和本次核对结果。'
        : '原记录里的“检查完成”只说明当时做过检查。是否签收、依据是否有效，以本次核对结果为准。';
      box.append(link,el('small',null,hint));
    }
    return box;
  }
  function paint(v, snapshot, restored) {
    const {data,when} = snapshot;
    const p = data.purpose;
    body.replaceChildren(el('p','purpose-boundary',p.message));
    for (const row of data.records) {
      const card = el('section','purpose-record');
      const line = el('div','purpose-line');
      const badge = el('span','purpose-badge',records[row.state] || '待核对');
      badge.dataset.kind = row.state;
      line.append(el('h3',null,row.title),badge);
      card.append(line,el('p',null,row.note));
      if (row.state === 'verified') {
        card.append(el('div','purpose-meta','签收于 '+stamp(row.signed_at)+'　·　核对 '+row.sources+' 项依据'));
      }
      if (row.id) card.append(provenance(row));
      body.append(card);
    }
    if (!data.records.length && p.state === 'review') {
      body.append(el('p',null,'没有找到与这条记录匹配的签收。'));
    }
    const where = el('details','purpose-proof');
    const reused = !!p.origin || v.status === 'reused';
    const title = p.origin ? '当前引用、原批次与结果指纹' : reused ? '当前引用批次与结果指纹'
      : p.calendar_sha ? '原批次与日历签收指纹' : '原批次与结果指纹';
    where.append(el('summary',null,title),
      el('code',null,(reused?'当前引用　':'')+v.batch+' / #'+v.index));
    if (p.origin) {
      where.append(el('code',null,'原批次　'+p.origin.batch+' / #'+p.origin.index),
        el('code',null,'原执行　'+p.origin.attempt));
    }
    where.append(el('code',null,p.calendar_sha || v.sha));
    const tail = el('div','purpose-line purpose-tail');
    tail.append(el('span','purpose-meta',(restored?'上次核对 ':'核对于 ')+when),button('重新核对',()=>open(v,opener,true)));
    body.append(where,tail);
    if (restored) {
      body.querySelectorAll('details').forEach((node,i) => { node.open = !!snapshot.open?.[i]; });
    }
    body.scrollTop = restored ? snapshot.top || 0 : 0;
  }
  async function open(v, from, refresh=false) {
    ensureDialog();
    opener = from;
    const key = ref(v), ticket = ++generation;
    active = key;
    sub.textContent = v.city+' · '+period(v)+' · #'+v.index;
    if (!dialog.open) dialog.showModal();
    if (!refresh && previous?.key === key) {paint(v,previous,true);return;}
    previous = null;
    body.replaceChildren(el('p','purpose-loading','正在核对原件和签收范围… 可以先关闭，重开会继续显示进度。'));
    body.scrollTop = 0;
    const proof = v.purpose.calendar_sha ? {calendar_sha:v.purpose.calendar_sha} : {sha:v.sha};
    const path = '/api/result-purpose?'+new URLSearchParams({batch:v.batch,index:v.index,...proof});
    if (!flight.has(key)) {
      const task = fetch(path,{cache:'no-store',credentials:'same-origin',redirect:'error'}).then(async response=>{
        const data = await response.json();
        if (!response.ok) throw Error(data.error || '暂时无法核对，请重试。');
        if (data.readonly !== true || ref(data) !== key || !Array.isArray(data.records) || !data.purpose)
          throw Error('核对来源已变化，请重新查询并选择原算例。');
        return data;
      }).finally(()=>flight.delete(key));
      flight.set(key, task);
    }
    try {
      const data = await flight.get(key);
      if (ticket !== generation) return;
      previous = {key,data,when:new Date().toLocaleTimeString('zh-CN',{hour12:false})};
      if (dialog.open) paint(v,previous,false);
    } catch (e) {
      if (ticket !== generation || !dialog.open) return;
      body.replaceChildren(el('p','purpose-boundary',e.message||'暂时无法核对。'),
        button('重试核对',()=>open(v,opener,true)));
    }
  }
  function reset() {
    generation++; previous = null;
    if (dialog?.open) dialog.close();
  }
  function card(v,pick) {
    const p = v.purpose, box = el('article','purpose-card');
    box.dataset.kind = p.state;
    const left = el('div','purpose-content');
    const line = el('div','purpose-line');
    const badge = el('span','purpose-badge',p.label);
    badge.dataset.kind = p.state;
    line.append(badge,el('strong',null,v.name+' · v'+v.revision));
    left.append(line,el('div','purpose-meta',v.city+' · '+period(v)+' · 批次尾号 '+v.batch.slice(-8)+' / #'+v.index));
    if (p.scopes.length) left.append(el('div','purpose-topics',(p.state === 'review'?'相关记录　':'登记用途　')+p.scopes.join('　/　')));
    left.append(el('p',null,p.message));
    box.append(left);
    const actions = el('div','purpose-actions');
    if (v.link && pick) actions.append(button(p.state === 'unexamined'?'核对汇总':'选择此算例',pick,'primary'));
    if (p.evidence_url) {
      const b = button(p.state === 'review'?'查看复核记录':'核对用途与依据',()=>open(v,b));
      b.setAttribute('aria-label',b.textContent+' · '+v.name+' · '+v.city+' #'+v.index);
      actions.append(b);
    }
    if (actions.childElementCount) box.append(actions);
    return box;
  }
  window.ResultPurpose = {card,reset};
})();
