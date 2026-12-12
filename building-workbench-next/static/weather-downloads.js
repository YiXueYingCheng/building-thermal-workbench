S.weatherDownloads={catalog:null,selected:new Set(),group:'china34',query:'',output:'',batches:[],batch:null,error:'',message:'',pending:false,storage_mode:'copy',reviewed:false,fallback:null,fallbackSelected:new Set(),fallbackReviewed:false};
const wdLabels={connection_blocked:'来源连接受阻',pending:'等待',downloading:'下载及检查中',ready:'可登记',quality_issues:'需核对质量',failed:'失败',running:'进行中',cancelling:'正在停止',cancelled:'已停止',completed:'已完成',completed_with_issues:'完成，部分需处理',interrupted:'已中断'};
let wdTimer=null;
function wd(){return S.weatherDownloads;}
const wdSections={library:'已登记气象',sources:'下载来源',batches:'下载批次'};
Object.assign(wd(),{section:'library',entries:null,entryQuery:'',entrySha:'',batchesLoaded:false});
const wdLoads=new Map(),wdReadErrors=new Map(),wdChecks=new Map();
const wdOpened=new Set(),wdListPositions=new Map();
let wdSitesSnapshot;
function wdMatches(query,fields){
 const normalize=value=>String(value??'').normalize('NFD').replace(/\p{M}/gu,'').toLowerCase();
 const haystack=normalize(fields.join(' '));
 return normalize(query).trim().split(/\s+/).every(term=>haystack.includes(term));
}
function wdRows(){
 const v=wd();
 return (v.catalog?.rows||[]).filter(r=>(v.group==='all'||r.source_group===v.group)&&
  wdMatches(v.query,[r.name,r.region,r.country,r.id,r.dataset,r.period,r.climate_label_from_historical_table]));
}
function wdRowsMarkup(){
 const v=wd(),rows=wdRows();
 if(!rows.length)return '<tr><td colspan="4">当前范围内没有匹配的下载来源。</td></tr>';
 const known=new Set((v.entries||[]).map(r=>r.sha256));
 return rows.map(r=>`<tr><td><input type="checkbox" data-wd-id="${esc(r.id)}" aria-label="选择 ${esc(r.name)}"${v.selected.has(r.id)?' checked':''}></td>
 <td><strong>${esc(r.name)}</strong><small>${esc([r.region||r.country,r.climate_label_from_historical_table].filter(Boolean).join(' · '))}</small></td>
 <td>${esc(r.dataset)}<small>${esc(r.period||'时期见文件头')} · ${(r.bytes/2**20).toFixed(2)} MiB</small></td>
 <td>${known.has(r.epw_sha256)?`<button data-wd-match="${esc(r.epw_sha256)}">查看相同文件的登记</button>`:v.entries?'登记库无相同摘要':'登记信息待读取'}
 <details data-wd-details="src-${esc(r.id)}"><summary>来源与文件版本</summary><p>${esc(r.note)}</p><a href="${esc(r.source_url)}" target="_blank" rel="noopener noreferrer">提供方原文件 ↗</a><p>${esc(r.epw_filename)}</p><small>EPW SHA-256 · ${esc(r.epw_sha256)}</small></details></td></tr>`).join('');
}
function wdEntryRows(){
 const v=wd();
 return (v.entries||[]).filter(r=>(!v.entrySha||r.sha256===v.entrySha)&&wdMatches(v.entryQuery,[r.name,r.country,r.station,r.climate||r.map_climate_source?.climate,r.id,r.sha256,r.path]));
}
function wdEntryMarkup(){
 const rows=wdEntryRows();
 if(!rows.length)return '<p class="muted">当前没有符合条件的登记。</p>';
 return rows.map(r=>{
  const check=wdChecks.get(r.id),site=S.boot.sites?.[r.id],coords=site?.latitude!=null&&site?.longitude!=null?`纬度 ${site.latitude}° · 经度 ${site.longitude}°`:'';
  return `<details class="wd-entry" data-wd-details="entry-${esc(r.id)}"><summary><span><strong>${esc(r.name)}</strong><small>${esc([r.country,r.station&&'站号 '+r.station,r.climate||r.map_climate_source?.climate].filter(Boolean).join(' · '))}</small></span><span>${r.storage_mode==='reference'?'引用原文件':'工作区副本'}</span><span>${esc(weatherFileLabels[r.status]||r.status)}</span></summary>
  <div class="wd-entry-info"><p>${esc([coords,r.created&&'登记于 '+r.created.replace('T',' ')].filter(Boolean).join('　·　'))}</p>
  <dl><dt>气候分区</dt><dd>${esc(r.climate||(r.map_climate_source?r.map_climate_source.climate+' · 沿用相同 EPW 的分类（'+r.map_climate_source.name+'）':'暂无有依据的分类'))}
  ${r.map_climate_source?'<small>'+esc(r.map_climate_source.basis)+'</small>':''}</dd>
  <dt>读取位置</dt><dd>${esc(r.path)}</dd>${r.source_path&&r.source_path!==r.path?`<dt>原始来源</dt><dd>${esc(r.source_path)}</dd>`:''}
  <dt>EPW SHA-256</dt><dd>${esc(r.sha256)}</dd><dt>登记编号</dt><dd>${esc(r.id)}</dd></dl>
  <button data-wd-verify="${esc(r.id)}"${check?.busy?' disabled':''}>${check?.busy?'正在核对…':r.status==='matches'?'重新核对文件':'核对文件内容'}</button>
  ${check?.error?`<span class="warning" role="alert">${esc(check.error)}</span>`:check?.time?`<span role="status">最近核对 ${esc(check.time)}</span>`:''}</div></details>`;
 }).join('');
}
function wdLibraryMarkup(){
 const v=wd();
 return `<div class="row"><h2>已登记的 EPW</h2><button data-weather-action="open">导入本机 EPW</button></div>
 <div class="wd-filters"><label class="field">查找已登记气象<input id="wd-entry-search" placeholder="地点、站号或文件名" value="${esc(v.entryQuery)}"></label>
 <span id="wd-entry-count" role="status">${wdEntryRows().length} / ${v.entries?.length??'—'} 条登记</span>
 ${v.entrySha?'<button data-wd-reset-match>清除文件匹配</button>':''}</div>
 <div class="wd-registry" data-wd-scroll="library" id="wd-entries">${wdEntryMarkup()}</div>`;
}
function wdSourceMarkup(){
 const v=wd(),climates=v.catalog?.climates||[];
 return `<h2>选择下载来源</h2>
 <div class="wd-filters"><label class="field">显示范围<select id="wd-group">${options([['china34','中国 34 地区'],['climate_expansion_74','全球候选地点'],['all','全部来源']],v.group)}</select></label>
 <label class="field">查找下载来源<input id="wd-search" placeholder="地点、气候或数据集" value="${esc(v.query)}"></label></div>
 <div class="actions"><button data-wd="china">选择中国 34 地区</button><button data-wd="global">选择全球气候预设（${v.catalog?.global30?.length??'—'} 类可用）</button><button data-wd="clear">清空勾选</button></div>
 <div class="viewer-table wd-catalog" data-wd-scroll="sources"><table class="table"><thead><tr><th><label class="check"><input type="checkbox" id="wd-all" aria-label="全选当前清单">全选当前</label></th><th>地点 / 气候</th><th>数据集 / 时期</th><th>登记与来源</th></tr></thead><tbody id="wd-items">${wdRowsMarkup()}</tbody></table></div>
 <p id="wd-count">${wdSelectionText()}</p>
 <div class="wd-output"><label class="field">下载文件夹（必填）<input id="wd-output" value="${esc(v.output)}" placeholder="例如 D:\\气象资料"></label>
 <button data-wd="browse"${v.pending?' disabled':''}>浏览文件夹</button><button class="primary" data-wd="start" disabled>开始批量下载</button></div>
 <details data-wd-details="provider"><summary>预设覆盖与来源连接说明</summary><p>${esc(v.catalog?.notice||'')}</p><p>${climates.map(c=>esc(c.climate)+' · '+esc(v.catalog.rows.find(r=>r.id===c.default_id)?.name||'缺少已核对来源')).join('；')}</p><p>连接失败时可从批次重试原来源，或核对备用数据集后另建批次。已取得 EPW 的用户也可从「已登记气象」导入本机文件。</p></details>`;
}
function wdView(){
 const v=wd(),section=v.section,keys=wdPageKeys(section),loading=keys.some(key=>wdLoads.has(key));
 const errors=keys.filter(key=>wdReadErrors.has(key)).map(key=>wdReadErrors.get(key));
 const ready=section==='library'?v.entries!==null:section==='sources'?!!v.catalog:v.batchesLoaded;
 const counts={library:v.entries?.length,sources:v.catalog?.rows.length,batches:v.batchesLoaded?v.batches.length:null};
 return `<section class="section wd-page"><header class="wd-head"><div><h1>气象管理</h1><p class="muted">查看本地 EPW、选择下载来源，或核对下载批次。</p></div><button data-wd-reload${loading||v.pending?' disabled':''}>刷新当前清单</button></header>
 <div class="wd-tabs" role="group" aria-label="气象管理视图">${Object.entries(wdSections).map(([key,label])=>`<button data-wd-section="${key}" aria-pressed="${key===section}">${label}${counts[key]!=null?' <span>'+counts[key]+'</span>':''}</button>`).join('')}</div>
 ${loading?'<p role="status">正在读取清单…</p>':''}${errors.map(error=>`<p class="warning" role="alert">${esc(error)} · 可刷新当前清单重试。</p>`).join('')}
 ${v.error?`<p class="warning" data-wd-feedback="error" role="alert">${esc(v.error)}</p>`:''}${v.message?`<p data-wd-feedback="status" role="status">${esc(v.message)}</p>`:''}
 ${ready?(section==='library'?wdLibraryMarkup():section==='sources'?wdSourceMarkup():wdBatchMarkup()):''}</section>`;
}
function wdPageKeys(section){
 if(section==='library')return ['entries'];
 if(section==='sources')return ['catalog','entries','batches'];
 return ['batches'];
}
const wdRoutes={entries:'/api/weather-library/entries',catalog:'/api/weather-downloads/catalog',batches:'/api/weather-downloads'};
function wdLoad(key,refresh){
 const v=wd(),sites=S.boot.sites;
 const ready=key==='entries'?v.entries!==null&&wdSitesSnapshot===sites:key==='batches'?v.batchesLoaded:!!v.catalog;
 if(wdLoads.has(key))return wdLoads.get(key);
 if(ready&&!refresh&&!wdReadErrors.has(key))return null;
 wdReadErrors.delete(key);
 const read=api(wdRoutes[key]).then(data=>{
  if(key==='entries'){v.entries=data;wdSitesSnapshot=sites;wdChecks.clear();}
  if(key==='catalog')v.catalog=data;
  if(key==='batches'){
   const selected=data.find(x=>x.id===v.batch?.id);
   if(refresh||(v.batch&&!selected)){v.reviewed=false;v.fallback=null;v.fallbackReviewed=false;}
   v.batch=selected||(!v.batches.length?data[0]:null)||null;v.batches=data;v.batchesLoaded=true;
  }
 }).catch(error=>wdReadErrors.set(key,error.message)).finally(()=>wdLoads.delete(key));
 wdLoads.set(key,read);return read;
}
async function wdOpen(section=wd().section,refresh=false){
 const v=wd();S.view='weather-downloads';v.section=section;
 const reads=wdPageKeys(section).map(key=>wdLoad(key,refresh)).filter(Boolean);
 render();
 if(reads.length){
  await Promise.all(reads);
  if(S.view!=='weather-downloads'||v.section!==section)return;
  render();
 }
 wdPoll();
}
function wdRememberDetails(root){
 if(!root)return;
 for(const node of root.querySelectorAll('[data-wd-details]')){
  if(node.open)wdOpened.add(node.dataset.wdDetails);else wdOpened.delete(node.dataset.wdDetails);
 }
 for(const el of root.querySelectorAll('[data-wd-scroll]'))wdListPositions.set(el.dataset.wdScroll,el.scrollTop);
}
function wdRestoreDetails(){
 for(const node of app.querySelectorAll('[data-wd-details]'))node.open=wdOpened.has(node.dataset.wdDetails);
 for(const el of app.querySelectorAll('[data-wd-scroll]'))el.scrollTop=wdListPositions.get(el.dataset.wdScroll)||0;
}
document.addEventListener('scroll',event=>{
 const key=event.target.dataset?.wdScroll;
 if(key)wdListPositions.set(key,event.target.scrollTop);
},true);
document.addEventListener('toggle',event=>{
 const node=event.target,key=node.dataset?.wdDetails;
 if(!key||!node.isConnected)return;
 if(node.open)wdOpened.add(key);else wdOpened.delete(key);
},true);
async function wdVerifyEntry(id){
 const v=wd(),row=v.entries?.find(r=>r.id===id);
 if(!row||wdChecks.get(id)?.busy)return;
 const check={busy:true};wdChecks.set(id,check);render();
 try{
  const result=await api('/api/weather-library/verify',{id});
  if(wdChecks.get(id)!==check)return;
  if(result.id!==id||result.sha256!==row.sha256)throw Error('登记记录已更新，请刷新当前清单。');
  Object.assign(row,result);check.time=new Date().toLocaleTimeString();
 }catch(error){check.error=error.message;}
 finally{check.busy=false;if(S.view==='weather-downloads'&&v.section==='library')render();}
}
const wdOldRender=render;
render=function(){
 const old=app.querySelector('.wd-page');wdRememberDetails(old);
 if(S.view!=='weather-downloads'){wdOldRender();return;}
 if(wd().entries&&wdSitesSnapshot!==S.boot.sites&&!wdLoads.has('entries')&&!wdReadErrors.has('entries')){
  void wdLoad('entries',false).then(()=>{if(S.view==='weather-downloads')render();});
 }
 const input=old?.contains(document.activeElement)?document.activeElement:null;
 renderNav();app.innerHTML=wdView();wdRestoreDetails();wdSyncSelection();wdSyncFallback();syncPageSections();
 if(wdLoads.has('batches'))app.querySelectorAll('#wd-batch-panel button,#wd-batch-panel select,#wd-batch-panel input,[data-wd="start"]').forEach(el=>el.disabled=true);
 if(input?.id){
  const next=document.getElementById(input.id);next?.focus({preventScroll:true});
  if(next?.tagName==='INPUT'&&input.selectionStart!=null)next.setSelectionRange(input.selectionStart,input.selectionEnd);
 }
};
const wdOldAction=action;
action=async function(b){
 if(b.dataset.view==='weather-downloads'){void wdOpen();return;}
 if('wdReload' in b.dataset){void wdOpen(wd().section,true);return;}
 if(b.dataset.wdSection){wd().message='';wd().error='';void wdOpen(b.dataset.wdSection);return;}
 if(b.dataset.wdMatch){wd().entrySha=b.dataset.wdMatch;wd().entryQuery='';void wdOpen('library');return;}
 if('wdResetMatch' in b.dataset){wd().entrySha='';render();return;}
 if(b.dataset.wdVerify){void wdVerifyEntry(b.dataset.wdVerify);return;}
 if(b.dataset.wd)return wdAction(b);
 return wdOldAction(b);
};
document.addEventListener('input',e=>{
 if(e.target.id!=='wd-entry-search')return;
 wd().entryQuery=e.target.value;
 const list=document.getElementById('wd-entries');wdRememberDetails(list);
 list.innerHTML=wdEntryMarkup();wdListPositions.set('library',0);wdRestoreDetails();
 document.getElementById('wd-entry-count').textContent=wdEntryRows().length+' / '+wd().entries.length+' 条登记';
});
function wdBusy(){return ['running','cancelling'].includes(wd().batch?.state);}
function wdSelectionText(){const v=wd(),rows=wdRows(),chosen=(v.catalog?.rows||[]).filter(r=>v.selected.has(r.id)),visible=rows.filter(r=>v.selected.has(r.id)).length;return `当前清单 ${rows.length} 项，已勾选 ${visible} 项；全部已选 ${chosen.length} 项${chosen.length>visible?'（另有 '+(chosen.length-visible)+' 项不在当前清单）':''}，EPW 合计约 ${(chosen.reduce((sum,r)=>sum+r.bytes,0)/2**20).toFixed(1)} MiB。全选／取消只影响当前显示范围与搜索结果；下载压缩包另有临时占用。`;}
function wdSyncSelection(){const v=wd(),rows=wdRows(),count=rows.filter(r=>v.selected.has(r.id)).length,all=document.getElementById('wd-all');if(!all)return;all.checked=rows.length>0&&count===rows.length;all.indeterminate=count>0&&count<rows.length;all.disabled=!rows.length;all.setAttribute('aria-checked',all.indeterminate?'mixed':String(all.checked));document.querySelectorAll('[data-wd-id]').forEach(el=>el.checked=v.selected.has(el.dataset.wdId));document.getElementById('wd-count').textContent=wdSelectionText();const start=document.querySelector('[data-wd="start"]');if(start)start.disabled=!v.selected.size||!v.output.trim()||v.pending||!v.batchesLoaded||wdLoads.has('batches')||wdBusy();}
function wdUpdateCatalog(){
 const body=document.getElementById('wd-items');if(!body)return;
 wdRememberDetails(body);body.innerHTML=wdRowsMarkup();wdListPositions.set('sources',0);
 wdRestoreDetails();wdSyncSelection();
}
function wdUpdateBatch(){
 const old=document.getElementById('wd-batch-panel');
 if(old){const template=document.createElement('template');wdRememberDetails(old);template.innerHTML=wdBatchMarkup();old.replaceWith(template.content.firstElementChild);wdRestoreDetails();wdSyncFallback();}
 wdSyncSelection();
}
const wdComposingInputs=new WeakSet();
function wdSearchChanged(input){if(input.isConnected&&S.view==='weather-downloads'){wd().query=input.value;wdUpdateCatalog();}}
document.addEventListener('compositionstart',e=>{if(e.target.id==='wd-search')wdComposingInputs.add(e.target);});
document.addEventListener('compositionend',e=>{if(e.target.id==='wd-search'){wdComposingInputs.delete(e.target);wdSearchChanged(e.target);}});
function wdBatchMarkup(){const v=wd(),b=v.batch;
 return `<div id="wd-batch-panel"><h2>下载批次与检查</h2><label class="field">查看批次<select id="wd-batch"${v.pending?' disabled':''}><option value="">请选择</option>${v.batches.map(x=>`<option value="${x.id}"${b?.id===x.id?' selected':''}>${esc(x.created)} · ${x.kind==='fallback'?'JRC 备用':'原来源'} · ${x.items.length} 项 · ${esc(wdLabels[x.state]||x.state)}</option>`).join('')}</select></label>${b?`${b.kind==='fallback'?'<p><strong>JRC 备用数据批次</strong> · 与原 TMYx 是不同数据集</p><button data-wd="parent"'+(v.pending?' disabled':'')+'>返回原下载批次</button>':''}<p role="status">${esc(wdLabels[b.state]||b.state)} · ${b.items.filter(i=>['ready','quality_issues','failed'].includes(i.state)).length} / ${b.items.length} 项</p><p>${esc(b.output)}</p><p>${esc(b.message||'')}</p>${(b.network_issues||[]).map(n=>'<p class="warning">'+esc(n.message)+'</p>').join('')}<div class="actions"><button data-wd="refresh">刷新进度</button><button data-wd="cancel"${!wdBusy()?' disabled':''}>完成当前文件后停止</button><button data-wd="resume"${wdBusy()||v.pending?' disabled':''}>${b.kind==='fallback'?'重试备用来源':'重试原来源'}／继续未完成项</button>${b.kind!=='fallback'?`<button data-wd="fallback-preview"${wdBusy()||v.pending||b.items.every(i=>i.state==='ready')?' disabled':''}>为失败地点查看已核对备用</button>`:''}</div><div class="viewer-table"><table class="table"><thead><tr><th>地点</th><th>状态</th><th>说明</th></tr></thead><tbody>${b.items.map(i=>`<tr><td>${esc(i.name)}${i.source?'<br><small>'+esc(i.source.dataset)+' · '+esc(i.source.period||'')+'</small>':''}</td><td>${esc(wdLabels[i.state]||i.state)} · 已尝试 ${i.attempts||0} 次${i.result?.reused?' · 复用已有文件':''}</td><td>${esc(i.error||'')}${i.source?.epw_sha256?`<details data-wd-details="batch-source-${esc(b.id)}-${esc(i.id)}"><summary>本批文件版本</summary><p>${esc(i.source.epw_filename||i.source.dataset)}</p><small>EPW SHA-256 · ${esc(i.source.epw_sha256)}</small></details>`:''}${i.quality?`<details data-wd-details="quality-${esc(b.id)}-${esc(i.id)}"><summary>逐时质量检查</summary>${weatherQualityMarkup(i.quality)}</details>`:''}</td></tr>`).join('')}</tbody></table></div>${weatherStorageChoice(v.storage_mode,'id="wd-storage-mode"',v.pending||wdBusy())}<label class="check"><input type="checkbox" id="wd-reviewed"${wdBusy()||v.pending||!b.items.some(i=>i.state==='ready')?' disabled':''}${v.reviewed?' checked':''}>已查看地点、来源与质量提示，登记本批通过检查的气象</label><button data-wd="register"${!v.reviewed||wdBusy()||v.pending||!b.items.some(i=>i.state==='ready')?' disabled':''}>登记本批可用地点到气象库</button><p>可用地点之后在方案“范围”中选择。质量异常文件保留供核对。</p>`:(v.batches.length?'<p>请选择要查看的下载批次。</p>':'<p>当前没有下载批次。</p>')}${wdFallbackMarkup()}</div>`;
}
async function wdPoll(){clearTimeout(wdTimer);if(S.view!=='weather-downloads'||!wd().batch||!wdBusy())return;wdTimer=setTimeout(async()=>{try{const id=wd().batch.id;const updated=await api('/api/weather-downloads/'+id);if(wd().batch?.id!==id)return;wd().batch=updated;wd().batches=wd().batches.map(b=>b.id===updated.id?updated:b);if(S.view==='weather-downloads')wdUpdateBatch();}catch(e){wd().error=e.message;if(S.view==='weather-downloads'){const panel=document.getElementById('wd-batch-panel');let error=panel?.querySelector('.wd-poll-error');if(panel&&!error){error=document.createElement('p');error.className='warning wd-poll-error';error.setAttribute('role','alert');panel.prepend(error);}if(error)error.textContent='进度暂未刷新：'+e.message;}}wdPoll();},1800);}

function wdShowFeedback(v){
 if(S.view!=='weather-downloads'||!(v.error||v.message))return;
 const kind=v.error?'error':'status';
 noticeIfOutOfView(app.querySelector('[data-wd-feedback="'+kind+'"]'),v.error||v.message,kind);
}
async function wdAction(b){const v=wd();if(v.pending)return;v.error='';v.message='';try{
 const op=b.dataset.wd;
 if(op==='china'||op==='global'){v.selected=new Set(v.catalog[op==='china'?'china34':'global30']);v.group=op==='china'?'china34':'climate_expansion_74';v.query='';return;}
 if(op==='clear'){v.selected.clear();return;}
 if(op==='browse'){v.pending=true;render();const r=await api('/api/weather-downloads/browse',{path:v.output});if(r.path)v.output=r.path;return;}
 if(op==='start'){v.fallback=null;v.pending=true;render();v.batch=await api('/api/weather-downloads/start',{ids:[...v.selected],output:v.output});v.section='batches';v.batches=await api('/api/weather-downloads');v.reviewed=false;return;}
 if(!v.batch)throw Error('请先选择批次。');
 if(op==='parent'){v.pending=true;v.batch=await api('/api/weather-downloads/'+v.batch.parent_batch_id);v.fallback=null;v.reviewed=false;return;}
 if(op==='fallback-preview'){v.pending=true;render();const id=v.batch.id;const p=await api('/api/weather-downloads/fallback-preview',{id});if(v.batch?.id!==id)return;v.fallback=p;v.fallbackSelected=new Set(p.rows.filter(r=>r.alternative).map(r=>r.id));v.fallbackReviewed=false;return;}
 if(op==='fallback-close'){v.fallback=null;return;}
 if(op==='fallback-start'){if(!v.fallbackReviewed)throw Error('请先确认备用数据的来源、年份和时区差异。');v.pending=true;render();v.batch=await api('/api/weather-downloads/fallback-start',{id:v.fallback.batch_id,ids:[...v.fallbackSelected],stamp:v.fallback.stamp,reviewed:true});v.batches=await api('/api/weather-downloads');v.fallback=null;v.reviewed=false;v.message='已建立独立的备用下载批次，原批次保留。';return;}
 if(op==='refresh'){v.fallback=null;v.batch=await api('/api/weather-downloads/'+v.batch.id);v.batches=await api('/api/weather-downloads');return;}
 if(op==='cancel'||op==='resume'){v.fallback=null;v.reviewed=false;v.pending=true;render();v.batch=await api('/api/weather-downloads/'+op,{id:v.batch.id});return;}
 if(op==='register'){if(!v.reviewed)throw Error('请先查看地点、来源与质量提示并勾选确认。');v.pending=true;render();const r=await api('/api/weather-downloads/register',{id:v.batch.id,ids:v.batch.items.filter(i=>i.state==='ready').map(i=>i.id),storage_mode:v.storage_mode,reviewed:true});v.message='登记成功 '+r.items.filter(i=>i.status==='registered').length+' 项；'+r.note;const failures=r.items.filter(i=>i.status==='failed');if(failures.length)v.error=failures.map(i=>i.id+'：'+i.error).join('；');const boot=await api('/api/bootstrap');S.boot.sites=boot.sites;S.boot.workspace=boot.workspace;return;}
 }catch(e){v.error=e.message;}finally{v.pending=false;if(S.view==='weather-downloads')render();wdPoll();if(b.dataset.wd==='fallback-preview'&&v.fallback)document.getElementById('wd-fallback-panel')?.scrollIntoView({block:'start'});if(b.dataset.wd==='fallback-start')document.getElementById('wd-batch-panel')?.scrollIntoView({block:'start'});wdShowFeedback(v);}}
const wdOldNav=renderNav;renderNav=function(){wdOldNav();const b=document.createElement('button');b.dataset.view='weather-downloads';b.textContent='气象管理';b.setAttribute('aria-pressed',String(S.view==='weather-downloads'));nav.append(b);};
document.addEventListener('input',e=>{if(e.target.id==='wd-output'){wd().output=e.target.value;wdSyncSelection();}if(e.target.id==='wd-search'&&!e.isComposing&&!wdComposingInputs.has(e.target))wdSearchChanged(e.target);});
document.addEventListener('change',async e=>{const t=e.target,v=wd();if(t.id==='wd-all'){for(const row of wdRows()){if(t.checked)v.selected.add(row.id);else v.selected.delete(row.id);}wdSyncSelection();}if(t.dataset.wdId){if(t.checked)v.selected.add(t.dataset.wdId);else v.selected.delete(t.dataset.wdId);wdSyncSelection();}if(t.id==='wd-group'){v.group=t.value;wdUpdateCatalog();}if(t.id==='wd-storage-mode')v.storage_mode=t.value;if(t.id==='wd-reviewed'){v.reviewed=t.checked;const register=app.querySelector('[data-wd="register"]');if(register)register.disabled=!t.checked||t.disabled;}if(t.id==='wd-fallback-reviewed'){v.fallbackReviewed=t.checked;wdSyncFallback();}if(t.dataset.wdFallbackId){if(t.checked)v.fallbackSelected.add(t.dataset.wdFallbackId);else v.fallbackSelected.delete(t.dataset.wdFallbackId);v.fallbackReviewed=false;wdSyncFallback();}if(t.id==='wd-fallback-all'){v.fallbackSelected=new Set(t.checked?v.fallback.rows.filter(r=>r.alternative).map(r=>r.id):[]);v.fallbackReviewed=false;wdUpdateBatch();}if(t.id==='wd-batch'){try{if(v.pending)return;v.pending=true;v.fallback=null;clearTimeout(wdTimer);v.batch=t.value?await api('/api/weather-downloads/'+t.value):null;v.pending=false;v.reviewed=false;render();wdPoll();}catch(e){v.pending=false;v.error=e.message;render();wdShowFeedback(v);}}});

function wdSyncFallback(){
 const v=wd(),button=document.querySelector('[data-wd="fallback-start"]');
 if(button)button.disabled=v.pending||!v.fallbackReviewed||!v.fallbackSelected.size;
 const check=document.getElementById('wd-fallback-reviewed');if(check)check.checked=v.fallbackReviewed;
 const all=document.getElementById('wd-fallback-all'),count=v.fallback?.rows.filter(r=>r.alternative).length||0;
 if(all){all.checked=count>0&&v.fallbackSelected.size===count;all.indeterminate=v.fallbackSelected.size>0&&v.fallbackSelected.size<count;}
}
function wdFallbackMarkup(){
 const v=wd(),p=v.fallback;if(!p||p.batch_id!==v.batch?.id)return '';
 const count=p.rows.filter(r=>r.alternative).length;
 return `<section class="section" id="wd-fallback-panel"><h2>确认备用气象数据</h2><p>${esc(p.notice)}</p>
 <p>本批 ${p.rows.length} 个未完成／异常地点，其中 ${count} 个有已核对备用。没有备用的地点会保留在原批次。</p>
 <p class="warning">更换数据集可能改变计算结果。部分时区与原文件不同；保留原始时标，未平移数据。不能作为原 TMYx 算例的同数据复现。</p>
 <label class="check"><input id="wd-fallback-all" type="checkbox"${count&&v.fallbackSelected.size===count?' checked':''}${!count||v.pending?' disabled':''}>全选有备用的地点</label>
 <div class="viewer-table"><table class="table"><thead><tr><th>选择／地点</th><th>原来源</th><th>已核对备用／差异</th></tr></thead><tbody>
 ${p.rows.map(r=>{const a=r.alternative,o=r.original;return `<tr><td><label class="check"><input type="checkbox" data-wd-fallback-id="${esc(r.id)}"${!a||v.pending?' disabled':''}${v.fallbackSelected.has(r.id)?' checked':''}>${esc(r.name)}</label></td><td>${esc(o?.dataset||'未找到来源')}<br>${esc(o?.period||'')}<br>${esc(wdLabels[r.state]||r.state)}</td><td>${a?`<strong>${esc(a.dataset)} · ${esc(a.period)}</strong><p>同坐标 ${a.latitude}, ${a.longitude}；时区 UTC${a.original_timezone} → UTC${a.timezone}</p><p>${esc(a.note)}</p><details data-wd-details="fallback-${esc(p.batch_id)}-${esc(r.id)}"><summary>文件质量与来源</summary><p>${a.quality_notes.map(esc).join('；')}</p><a href="${esc(a.source_url)}" target="_blank" rel="noopener noreferrer">JRC 原始文件 ↗</a><p>SHA-256：${esc(a.epw_sha256)}</p></details>`:esc(r.unavailable_reason)}</td></tr>`;}).join('')}
 </tbody></table></div><label class="check"><input type="checkbox" id="wd-fallback-reviewed"${v.fallbackReviewed?' checked':''}${v.pending||!count?' disabled':''}>已确认所选地点的来源、年份与时区差异，下载这套备用数据</label>
 <div class="actions"><button class="primary" data-wd="fallback-start"${v.pending||!v.fallbackReviewed||!v.fallbackSelected.size?' disabled':''}>确认并下载所选备用</button><button data-wd="fallback-close"${v.pending?' disabled':''}>取消备用选择</button></div><p>下载后再次检查文件完整性与逐时质量；登记时使用“JRC 备用”名称。已有方案的气象不会被替换。</p></section>`;
}
