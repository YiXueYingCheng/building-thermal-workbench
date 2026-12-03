'use strict';

// A read-only view of one registered location. Other reporting frequencies can coexist in its SQL.
function siteLoadChartButton(row) {
  if (row.mode !== 'controlled' || !(row.accepted || row.status === 'review') || !row.loads) return '';
  return `<button data-site-load="${row.index}" aria-label="${esc(row.city)} · 查看冷热图">查看冷热图</button> `;
}

let siteLoadView = null;
const siteLoadNames = {daily: '逐日', monthly: '逐月'};
const siteLoadColors = ['#9c6833', '#467a9f'];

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

function siteLoadShell(view) {
  siteLoadDialog().innerHTML = `<header class="viewer-head"><div><h2 id="site-load-title">整栋建筑冷热需求</h2><p>${esc(siteLoadSubtitle(view))}</p></div><button data-site-load-action="close" autofocus>返回地点结果</button></header><div class="focused-body"><p role="status">正在读取该地点已保存的冷热需求…</p></div>`;
}

function siteLoadPlot(points) {
  const width = 780, left = 69, right = 31, top = 58, bottom = 262;
  const plotWidth = width - left - right, slot = plotWidth / points.length;
  const x = i => left + (i + 0.5) * slot;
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
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} 306" role="img" aria-label="供暖和制冷显热需求，单位千瓦时" fill="#253e38" font-size="16" font-family="Microsoft YaHei, sans-serif">${content}</svg>`;
}

function showSiteLoadPlot(view, frequency) {
  const points = view[frequency];
  if (!points?.length || points.some(p => !Number.isFinite(p.heating_kWh) || !Number.isFinite(p.cooling_kWh))) {
    throw Error('缺少成对的供暖、制冷读数。');
  }
  view.frequency = frequency;
  const name = siteLoadNames[frequency];
  const body = siteLoadDialog().querySelector('.focused-body');
  const tabs = view.daily && view.monthly.length ? ['daily','monthly'].map(key =>
    `<button data-site-load-action="${key}" aria-pressed="${frequency===key}">${siteLoadNames[key]}</button>`).join('') : '';
  const total = key => format(points.reduce((sum,p)=>sum+p[key],0),2);
  const note = [siteLoadRange(view), `${name} · ${points.length} ${frequency==='daily'?'天':'个月度值'}`, view.row.status_label].join(' · ');
  body.innerHTML = `<div class="site-load-tools"><strong>${esc(note)}</strong><div class="actions">${tabs}</div></div>
    <figure>${siteLoadPlot(points)}</figure>
    <div class="site-load-tools"><span>时段累计　供暖 <b>${total('heating_kWh')}</b> kWh　制冷 <b>${total('cooling_kWh')}</b> kWh</span><div class="actions"><button data-site-load-action="png">保存图片 PNG</button><button data-site-load-action="csv">导出 CSV</button></div></div>
    ${view.note?`<p class="muted">${esc(view.note)}</p>`:''}
    <details><summary>查看${name}数值（${points.length}）</summary><div class="table-wrap"><table class="table"><thead><tr><th>实际时段（月-日）</th><th>供暖 / kWh</th><th>制冷 / kWh</th></tr></thead><tbody>${points.map(p=>`<tr><td>${esc(p.start===p.end?p.start:p.start+' 至 '+p.end)}</td><td>${format(p.heating_kWh,4)}</td><td>${format(p.cooling_kWh,4)}</td></tr>`).join('')}</tbody></table></div></details><p data-site-load-message role="status"></p>`;
}

async function readSiteLoadChart(view) {
  const row = view.row, evidence = row.evidence;
  try {
    if (row.daily_reference?.data_checks_passed && row.daily_reference.daily?.length) {
      view.daily = siteLoadDays(row.daily_reference.daily);
    } else if (evidence?.data_retention?.mode === 'summary_retained') {
      view.note = '本地点保留了月度汇总，原始明细已清理。';
    } else {
      const inventory = (await rtReadInventory(evidence.batch_id, evidence.index)).summary;
      if (inventory.summary_sha256 !== evidence.result_sha256 || inventory.identity !== evidence.identity) throw Error('结果登记已变化，请返回地点表重新读取批次。');
      if (inventory.systems.length && !inventory.building_daily_issue) {
        const [sm, sd, em, ed] = row.period;
        const result = await rtReadDetail(evidence.batch_id,evidence.index,inventory.view_token,'daily',
          {scope:'building', start:rtMD(sm,sd), end:rtMD(em,ed)});
        view.daily = siteLoadDays(result.rows);
      } else {
        view.note = inventory.systems.length ? inventory.building_daily_issue : '此地点的冷热需求保留了月度汇总，未保存整栋建筑的逐日读数。';
      }
    }
    if (siteLoadView === view) showSiteLoadPlot(view,view.daily?'daily':'monthly');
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
    row.evidence?.index,row.evidence?.result_sha256,row.evidence?.data_retention?.receipt_sha256,row.status_label]);
  const dialog = siteLoadDialog();
  if (siteLoadView?.key !== key) {
    const source = {id:batch.id,record_name:batch.record_name,revision:batch.revision};
    siteLoadView = {key,batch:source,row,monthly:siteLoadMonths(row),scroll:0,trigger};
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
  const lines = [['开始(月-日)','结束(月-日)','供暖显热需求(kWh)','制冷显热需求(kWh)','合计(kWh)','保存频率','地点','方案','版本','核验状态','批次','来源批次','来源算例序号(从1起)','结果摘要SHA256']];
  for (const p of view[frequency]) lines.push([p.start,p.end,p.heating_kWh,p.cooling_kWh,p.total_kWh ?? p.heating_kWh+p.cooling_kWh,siteLoadNames[frequency],view.row.city,view.batch.record_name,view.batch.revision,view.row.status_label,view.batch.id,e.batch_id,e.index+1,e.result_sha256]);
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
  ctx.fillText(siteLoadRange(view)+' · '+view.row.status_label,60,807);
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
  if (action==='retry') { siteLoadShell(view); readSiteLoadChart(view); return; }
  try {
    if (action==='daily' || action==='monthly') showSiteLoadPlot(view,action);
    else if (action==='csv') exportSiteLoadCsv(view);
    else if (action==='png') await exportSiteLoadImage({...view});
  } catch (error) {
    const target = siteLoadDialog().querySelector('[data-site-load-message]');
    if (target && siteLoadView===view) target.textContent = error.message;
  }
},true);
