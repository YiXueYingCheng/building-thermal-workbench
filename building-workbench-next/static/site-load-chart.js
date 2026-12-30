'use strict';

// A read-only view of one registered location. Other reporting frequencies can coexist in its SQL.
function siteLoadChartButton(row) {
  if (row.mode !== 'controlled' || !(row.accepted || row.status === 'review') || !row.loads) return '';
  return `<button data-site-load="${row.index}" aria-label="${esc(row.city)} · 查看冷热图">查看冷热图</button> `;
}

let siteLoadView = null;
const siteLoadNames = {daily: '逐日', monthly: '逐月'};
const siteLoadColors = ['#9c6833', '#467a9f'];
const siteLoadAxis = {left:69, width:680, top:58, bottom:262};

function siteLoadCenters(count) {
  const slot = siteLoadAxis.width / count;
  return {first:siteLoadAxis.left + slot / 2, slot, span:slot * (count - 1)};
}

function siteLoadMonths(row) {
  const [sm, sd, em, ed] = row.period;
  return (row.monthly || []).map(point => {
    const m = point.month;
    const first = m === sm ? sd : 1;
    const last = m === em ? ed : new Date(Date.UTC(2025, m, 0)).getUTCDate();
    return {...point, start: rtMD(m, first), end: rtMD(m, last), label: m + '月'};
  });
}

function siteLoadDays(rows) {
  return rows.map(point => {
    const date = point.date || rtMD(point.month, point.day);
    return {...point, start: date, end: date, label: date};
  });
}

function siteLoadDialog() {
  let dialog = document.getElementById('site-load-chart');
  if (!dialog) {
    dialog = document.createElement('dialog');
    dialog.id = 'site-load-chart';
    dialog.setAttribute('aria-labelledby', 'site-load-title');
    document.body.append(dialog);
    dialog.addEventListener('cancel', event => { event.preventDefault(); closeSiteLoadChart(); });
  }
  return dialog;
}

function closeSiteLoadChart() {
  const dialog = siteLoadDialog();
  siteLoadView.scroll = dialog.querySelector('.focused-body')?.scrollTop || 0;
  dialog.close();
  if (siteLoadView.trigger?.isConnected) siteLoadView.trigger.focus({preventScroll:true});
}

function siteLoadSubtitle(view) {
  return `${view.row.city} · ${view.batch.record_name} · v${view.batch.revision}`;
}

function siteLoadRange(view) {
  const [sm, sd, em, ed] = view.row.period;
  return `${sm}月${sd}日—${em}月${ed}日`;
}

function siteLoadPointRange(point) {
  return point.start === point.end ? point.start : point.start + ' 至 ' + point.end;
}

function siteLoadOrigin(view) {
  if (view.frequency === 'monthly') return {kind:'monthly', label:'原月度汇总'};
  return view.dailySource || {kind:'native', label:'原生逐日记录'};
}

function siteLoadProvenance(view) {
  const origin = siteLoadOrigin(view);
  return origin.kind === 'derived'
    ? `${origin.label} · ${origin.system_count} 个系统 · 每天 ${origin.intervals_per_day} 个区间`
    : origin.label;
}

function singleMonthNote(view) {
  if (view.frequency !== 'monthly' || view.monthly.length !== 1) return '';
  const [firstMonth,,lastMonth] = view.row.period;
  return firstMonth === lastMonth
    ? `计算时段只覆盖 ${firstMonth} 月，按月累计后只有一条读数。`
    : '这份结果只登记了一条月度读数。';
}

function copySiteLoadQuestion(view) {
  const {row,batch,frequency} = view;
  const points = view[frequency], point = points[view.positions[frequency]];
  const range = siteLoadPointRange(point), label = siteLoadNames[frequency];
  const source = row.evidence;
  const lines = [
    `${row.city} · 整栋建筑${label}冷热需求（显热）`,
    siteLoadProvenance(view),
    `选中时段（月-日）${range}，供暖 ${format(point.heating_kWh,4)} kWh，制冷 ${format(point.cooling_kWh,4)} kWh，合计 ${format(point.total_kWh ?? point.heating_kWh + point.cooling_kWh,4)} kWh。`,
    `模拟时段 ${siteLoadRange(view)}，实际求解步长 ${row.step_minutes} 分钟。`,
    singleMonthNote(view) || `当前图表按${frequency === 'daily' ? '日' : '月'}累计，共 ${points.length} 条读数。`
  ];
  const order = LayerHistory.text(source);
  if (order) lines.push(order);
  if (siteLoadOrigin(view).warning) lines.push(siteLoadOrigin(view).warning);
  if (view.loadFrequencies?.length) lines.push('显热需求已登记的保存频率：'+view.loadFrequencies.map(f=>rtFreq[f] || f).join('、')+'。');
  if (frequency === 'monthly') lines.push(view.daily?.length ? `可切换到逐日图查看 ${view.daily.length} 天的读数。` : '当前图表没有可切换的整栋建筑逐日读数。');
  lines.push('',`方案 ${batch.record_name} v${batch.revision}（${batch.record_id}）`,
    `取值批次 ${source.batch_id} · 来源算例序号 ${source.index+1}（从 1 起） · ${row.status_label}`);
  if (source.batch_id !== batch.id) lines.push(`所选批次 ${batch.id} · 算例序号 ${row.index+1}（从 1 起），该地点采用补算结果。`);
  lines.push('结果摘要 SHA-256 '+source.result_sha256);
  if (frequency==='daily' && view.sql) lines.push('SQL SHA-256 '+view.sql);
  return copyChartQuestion(lines.join('\n'),`已复制 ${row.city} ${range} 的${label}冷热需求与来源，可粘贴给 AI。`);
}

function siteLoadShell(view) {
  siteLoadDialog().innerHTML = `<header class="viewer-head"><div><h2 id="site-load-title">整栋建筑冷热需求</h2><p>${esc(siteLoadSubtitle(view))}</p></div><button data-site-load-action="close" autofocus>返回地点结果</button></header><div class="focused-body"><p role="status">正在读取该地点已保存的冷热需求…</p></div>`;
}

function siteLoadPlot(points, interactive = false) {
  const width = 780, {left, width:plotWidth, top, bottom} = siteLoadAxis;
  const {first, slot} = siteLoadCenters(points.length);
  const x = i => first + i * slot;
  const max = Math.max(...points.map(p => Math.max(p.heating_kWh, p.cooling_kWh)));
  const raw = (max || 1) / 4;
  const power = 10 ** Math.floor(Math.log10(raw));
  const tick = ([1, 2, 2.5, 5, 10].find(v => v >= raw / power) || 10) * power;
  const count = Math.max(1, Math.ceil((max || 1) / tick));
  const y = value => bottom - (bottom - top) * value / (tick * count);
  const text = (x, y, value, anchor='start') => `<text x="${x}" y="${y}" text-anchor="${anchor}">${esc(String(value))}</text>`;
  let content = text(left, 29, '显热需求 / kWh');
  for (let i = 0; i <= count; i++) {
    const pos = y(tick * i);
    content += `<path stroke="#ccd8d3" d="M${left} ${pos}h${plotWidth}"/>` + text(left-8, pos+5, Number((tick*i).toPrecision(5)), 'end');
  }
  ['heating_kWh','cooling_kWh'].forEach((field, side) => {
    const color = siteLoadColors[side];
    const legendX = width - 170 + side * 78;
    content += `<rect x="${legendX}" y="17" width="14" height="12" fill="${color}"/>` + text(legendX+21,29,side ? '制冷' : '供暖');
    if (points.length > 48) {
      content += `<polyline fill="none" stroke="${color}" stroke-width="2" points="${points.map((p,i)=>x(i)+','+y(p[field])).join(' ')}"/>`;
    } else {
      const bar = Math.min(46, slot * 0.35);
      points.forEach((p, i) => {
        const pos = y(p[field]);
        content += `<rect x="${x(i)+(side ? 1 : -bar-1)}" y="${pos}" width="${bar}" height="${bottom-pos}" fill="${color}"/>`;
      });
    }
  });
  const labels = Math.min(7, points.length);
  for (let k = 0; k < labels; k++) {
    const i = labels === 1 ? 0 : Math.round(k * (points.length - 1) / (labels - 1));
    content += text(x(i), bottom+26, points[i].label, 'middle');
  }
  if (interactive && points.length > 1) {
    content += `<line data-site-cursor x1="${x(0)}" x2="${x(0)}" y1="${top}" y2="${bottom}" stroke="currentColor" stroke-dasharray="4 3" pointer-events="none"/>`;
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} 306" role="img" aria-label="供暖和制冷显热需求，单位千瓦时" fill="#253e38" font-size="16" font-family="Microsoft YaHei, sans-serif">${content}</svg>`;
}

function siteLoadExports(view) {
  const points = view[view.frequency], ref = view.row.evidence;
  const name = siteLoadNames[view.frequency], origin = siteLoadOrigin(view);
  const first = points[0].start, last = points.at(-1).end;
  const scope = first===last ? first : first+' 至 '+last;
  const canRead = ref?.kind==='execution' && ref.data_retention?.mode!=='summary_retained';
  const link = canRead ? `<button type="button" data-site-load-action="timeline">${view.frequency==='daily'?'选时段或查原变量':'查看月度概览与原变量'}</button>` : '';
  const source = origin.kind==='derived' ? '图中日值来自逐步汇总。各系统的逐步原值可在批次包中另存。' : '';
  return `<div class="load-export" data-site-export>
    <div><strong>${esc(view.row.city)} · 整栋 · ${esc(scope)}</strong>
      <span>${name} CSV 共 ${points.length} 行，含供暖、制冷、合计（kWh）和来源。选中位置只作标记。</span>
      ${source?`<span>${source}</span>`:''}
    </div>
    <div class="actions"><button data-site-load-action="csv">导出${name} CSV</button><button data-site-load-action="png">保存整图 PNG</button></div>
    ${link}
  </div>`;
}

function showSiteLoadPlot(view, frequency) {
  const points = view[frequency];
  if (!points?.length || points.some(p => !Number.isFinite(p.heating_kWh) || !Number.isFinite(p.cooling_kWh))) {
    throw Error('缺少成对的供暖、制冷读数。');
  }
  view.frequency = frequency;
  const name = siteLoadNames[frequency];
  const body = siteLoadDialog().querySelector('.focused-body');
  const tabs = view.daily?.length && view.monthly.length ? ['daily','monthly'].map(key =>
    `<button data-site-load-action="${key}" aria-pressed="${frequency===key}">${siteLoadNames[key]}</button>`).join('') : '';
  const total = key => format(points.reduce((sum,p)=>sum+p[key],0),2);
  const note = [siteLoadRange(view), `${name} · ${points.length} ${frequency==='daily'?'天':'个月度值'}`, view.row.status_label].join(' · ');
  const monthNote = singleMonthNote(view);
  const origin = siteLoadOrigin(view);
  body.innerHTML = LayerHistory.render(view.row.evidence)+`<div class="site-load-tools"><strong>${esc(note)}</strong><div class="actions">${tabs}</div></div>
    <section data-site-reader aria-label="${name}读数">
      <p data-site-origin class="muted"><strong>${esc(siteLoadProvenance(view))}</strong></p>
      ${origin.warning ? `<p class="warning" role="alert">${esc(origin.warning)}</p>` : ''}
      <div class="site-load-tools"><strong data-site-period></strong>${points.length > 1 ? responseTrackingControl() : ''}</div>
      <div class="site-load-tools"><div class="site-load-readings"><span>供暖 <b data-site-heat></b> kWh</span><span>制冷 <b data-site-cool></b> kWh</span><span>合计 <b data-site-sum></b> kWh</span></div><button type="button" data-site-load-action="copy">复制给 AI</button></div>
      ${monthNote ? `<p class="muted">${esc(monthNote)}</p>` : ''}
      ${points.length > 1 ? `<input data-site-slider type="range" aria-label="${frequency==='daily'?'查看日期':'查看月份'}" min="0" max="${points.length-1}" value="0"><small data-tracking-hint></small>` : ''}
      <figure>${siteLoadPlot(points,true)}</figure>
    </section>
    <div class="site-load-tools"><span>时段累计　供暖 <b>${total('heating_kWh')}</b> kWh　制冷 <b>${total('cooling_kWh')}</b> kWh</span></div>
    ${siteLoadExports(view)}
    ${view.note?`<p class="muted">${esc(view.note)}</p>`:''}
    <details><summary>查看${name}数值（${points.length}）</summary><div class="table-wrap"><table class="table"><thead><tr><th>实际时段（月-日）</th><th>供暖 / kWh</th><th>制冷 / kWh</th></tr></thead><tbody>${points.map(p=>`<tr><td>${esc(p.start===p.end?p.start:p.start+' 至 '+p.end)}</td><td>${format(p.heating_kWh,4)}</td><td>${format(p.cooling_kWh,4)}</td></tr>`).join('')}</tbody></table></div></details><p data-site-load-message role="status"></p>`;
  const reader = body.querySelector('[data-site-reader]');
  const slider = reader.querySelector('[data-site-slider]'), cursor = reader.querySelector('[data-site-cursor]');
  const period = reader.querySelector('[data-site-period]'), heat = reader.querySelector('[data-site-heat]');
  const cool = reader.querySelector('[data-site-cool]'), sum = reader.querySelector('[data-site-sum]');
  const {first,slot,span} = siteLoadCenters(points.length);
  let tracking, selected;
  const select = index => {
    index = Math.max(0, Math.min(points.length - 1, index));
    if (index === selected) return;
    selected = index;
    view.positions[frequency] = index;
    const point = points[index];
    const range = siteLoadPointRange(point);
    period.textContent = name + '读数 · ' + range;
    heat.textContent = format(point.heating_kWh,4);
    cool.textContent = format(point.cooling_kWh,4);
    sum.textContent = format(point.total_kWh ?? point.heating_kWh + point.cooling_kWh,4);
    if (slider) {
      slider.value = String(index);
      slider.setAttribute('aria-valuetext',range);
      cursor.setAttribute('x1',first + index * slot);
      cursor.setAttribute('x2',first + index * slot);
      tracking?.changed(index);
    }
  };
  select(view.positions[frequency] ?? 0);
  if (slider) {
    slider.oninput = () => select(Number(slider.value));
    tracking = responseTracking(reader,{key:view.pinKey,scope:frequency,slider,selector:'svg',left:first,width:span,select});
  }
}

async function readSiteLoadChart(view) {
  const row = view.row, evidence = row.evidence;
  try {
    if (row.daily_reference?.data_checks_passed && row.daily_reference.daily?.length) {
      view.daily = siteLoadDays(row.daily_reference.daily);
      view.dailySource = {kind:'native',label:'原生逐日参考',
        system_count:row.daily_reference.conditioned_systems,model_sha256:row.daily_reference.model_sha256};
      view.sql = row.daily_reference.source_sql_sha256;
    } else if (evidence?.data_retention?.mode === 'summary_retained') {
      view.note = '本地点保留了月度汇总，原始明细已清理。';
    } else {
      const inventory = (await rtReadInventory(evidence.batch_id, evidence.index)).summary;
      if (inventory.summary_sha256 !== evidence.result_sha256 || inventory.identity !== evidence.identity ||
          inventory.batch !== evidence.batch_id || inventory.index !== evidence.index ||
          JSON.stringify(inventory.period) !== JSON.stringify(row.period)) {
        throw Error('结果登记已变化，请返回地点表重新读取批次。');
      }
      view.loadFrequencies = [...new Set((inventory.coverage || []).filter(c=>c.signal==='显热需求').map(c=>c.frequency))];
      if ((inventory.systems.length && !inventory.building_daily_issue) || inventory.building_daily_candidate) {
        const [sm, sd, em, ed] = row.period;
        const result = await rtReadDetail(evidence.batch_id,evidence.index,inventory.view_token,'daily',
          {scope:'building', start:rtMD(sm,sd), end:rtMD(em,ed)});
        if (result.summary_sha256 !== evidence.result_sha256 || result.sql_sha256 !== inventory.sql_sha256 ||
            result.identity !== inventory.identity || result.scope!=='building' || result.start!==rtMD(sm,sd) || result.end!==rtMD(em,ed)) {
          throw Error('逐日结果来源已变化，请重新核对批次。');
        }
        view.daily = siteLoadDays(result.rows);
        view.dailySource = {kind:'native',label:'原生逐日记录',...result.daily_source,
          model_sha256:result.daily_source?.model_sha256 || inventory.model_sha256};
        view.sql = result.sql_sha256;
      } else {
        view.note = inventory.building_daily_issue || '此地点的冷热需求保留了月度汇总，没有可用的整栋逐日记录。';
      }
    }
    if (siteLoadView === view) {
      const pinned = responsePin(view.pinKey)?.scope;
      const frequency = pinned === 'monthly' && view.monthly.length ? 'monthly' : view.daily?.length ? 'daily' : 'monthly';
      showSiteLoadPlot(view,frequency);
    }
  } catch (error) {
    if (siteLoadView !== view) return;
    view.note = error.message;
    siteLoadDialog().querySelector('.focused-body').innerHTML = `<p class="warning" role="alert">${esc(error.message)}</p><div class="actions"><button data-site-load-action="retry">重新读取</button>${view.monthly.length?'<button data-site-load-action="monthly">查看已登记的月度汇总</button>':''}</div>`;
  }
}

function openSiteLoadChart(trigger) {
  const batch = S.executionResults, index = Number(trigger.dataset.siteLoad);
  const row = batch?.results.find(r=>r.index === index);
  if (!row || !siteLoadChartButton(row)) return;
  const key = JSON.stringify([batch.id,batch.dataset_sha256,index,row.evidence?.batch_id,
    row.evidence?.index,row.evidence?.result_sha256,row.evidence?.data_retention?.receipt_sha256,row.status_label,
    row.period,row.review_info,row.status,row.daily_reference?.source_sql_sha256,row.daily_reference?.model_sha256]);
  const dialog = siteLoadDialog();
  if (siteLoadView?.key !== key) {
    const source = {id:batch.id,record_id:batch.record_id,record_name:batch.record_name,revision:batch.revision};
    siteLoadView = {key,pinKey:'site-load-pin:'+key,batch:source,row,monthly:siteLoadMonths(row),positions:{},scroll:0,trigger};
    siteLoadShell(siteLoadView);
    readSiteLoadChart(siteLoadView);
  }
  siteLoadView.trigger = trigger;
  if (!dialog.open) dialog.showModal();
  dialog.querySelector('.focused-body').scrollTop = siteLoadView.scroll;
}

function siteLoadDownload(blob, view, extension) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  const title = [view.row.city,view.batch.record_name,'v'+view.batch.revision,siteLoadRange(view),siteLoadNames[view.frequency]+'冷热需求'].join('_');
  link.download = title.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_').slice(0,170) + '.' + extension;
  link.href = url; link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function exportSiteLoadCsv(view) {
  const e = view.row.evidence, frequency = view.frequency;
  const origin = siteLoadOrigin(view);
  const saved = origin.kind==='derived' ? `每 ${origin.step_minutes} 分钟` : siteLoadNames[frequency];
  const lines = [['开始(月-日)','结束(月-日)','供暖显热需求(kWh)','制冷显热需求(kWh)','合计(kWh)','保存频率','地点','方案','版本','核验状态','批次','来源批次','来源算例序号(从1起)','结果摘要SHA256',
    '显示频率','读数来源','系统数','每系统每分项原区间数','selected','核对提示','原SQL摘要SHA256','模型摘要SHA256','逐步字典编号','所选批次算例序号(从1起)']];
  view[frequency].forEach((p,i)=>lines.push([p.start,p.end,p.heating_kWh,p.cooling_kWh,p.total_kWh ?? p.heating_kWh+p.cooling_kWh,
    saved,view.row.city,view.batch.record_name,view.batch.revision,view.row.status_label,view.batch.id,e.batch_id,e.index+1,e.result_sha256,
    siteLoadNames[frequency],origin.label,origin.system_count ?? '',origin.intervals_per_day ?? 1,Number(i===view.positions[frequency]),
    origin.warning || '',frequency==='daily' ? view.sql || '' : '',origin.model_sha256 || '',origin.dictionary_ids?.join(' ') || '',view.row.index+1]));
  const field = value => {
    let s = String(value);
    if (typeof value==='string' && /^\s*[=+@-]/.test(s)) s = "'" + s;
    return '"' + s.replace(/"/g,'""') + '"';
  };
  const csv = lines.map(line=>line.map(field).join(',')).join('\r\n')+'\r\n';
  siteLoadDownload(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}),view,'csv');
}

async function exportSiteLoadImage(view) {
  const svg = siteLoadPlot(view[view.frequency]);
  const image = new Image();
  image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg.replace('<svg ', '<svg width="1560" height="612" '));
  await image.decode();
  const canvas = document.createElement('canvas');
  canvas.width = 1680; canvas.height = 840;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#fff'; ctx.fillRect(0,0,canvas.width,canvas.height);
  ctx.fillStyle = '#253e38'; ctx.font = 'bold 44px "Microsoft YaHei", sans-serif';
  ctx.fillText('整栋建筑'+siteLoadNames[view.frequency]+'冷热需求',60,74);
  ctx.font = '28px "Microsoft YaHei", sans-serif';
  ctx.fillText(siteLoadSubtitle(view),60,133,1560);
  ctx.drawImage(image,60,155,1560,612);
  ctx.fillText([siteLoadRange(view),view.row.status_label,siteLoadProvenance(view),siteLoadOrigin(view).warning].filter(Boolean).join(' · '),60,807,1560);
  const blob = await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
  if (!blob) throw Error('未生成图片，请重试。');
  siteLoadDownload(blob,view,'png');
}

document.addEventListener('click', async event => {
  const button = event.target.closest('[data-site-load],[data-site-load-action]');
  if (!button) return;
  event.preventDefault(); event.stopImmediatePropagation();
  if (button.hasAttribute('data-site-load')) { openSiteLoadChart(button); return; }
  const action = button.dataset.siteLoadAction, view = siteLoadView;
  if (action==='close') { closeSiteLoadChart(); return; }
  if (action==='retry') { view.note=''; siteLoadShell(view); readSiteLoadChart(view); return; }
  try {
    if (action==='daily' || action==='monthly') showSiteLoadPlot(view,action);
    else if (action==='timeline') {
      const ref=view.row.evidence;
      button.dataset.rtSha=ref.result_sha256;
      button.dataset.rtParent=view.batch.id;
      button.dataset.rtParentIndex=view.row.index;
      button.dataset.rtView=view.frequency==='daily'?'daily':'month';
      button.dataset.rtDate=view[view.frequency][view.positions[view.frequency]??0].start;
      await rtOpen(ref.batch_id,ref.index,null,button);
    }
    else if (action==='copy') await copySiteLoadQuestion(view);
    else if (action==='csv') exportSiteLoadCsv(view);
    else if (action==='png') await exportSiteLoadImage({...view});
  } catch (error) {
    const target = siteLoadDialog().querySelector('[data-site-load-message]');
    if (target && siteLoadView===view) target.textContent = error.message;
  }
},true);
