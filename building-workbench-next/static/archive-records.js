(function archiveBrowser(){
 const state={catalog:null,load:null,error:'',batch:'',queries:new Map(),parentQueries:new Map(),scroll:new Map(),details:new Set(),pending:new Map(),failures:new Map()};
 const labels={'acceptance.json':'复核接受记录','report.json':'复核报告','outcome.json':'复核依据','job.json':'复核任务','execution.json':'运行记录','plan.json':'冻结清单','record.json':'方案快照','manifest.json':'输入清单'};
 const outcomes={match:'内容一致',mismatch:'内容不符',missing:'文件缺失',unavailable:'归档盘或目录不可用',denied:'没有读取权限',unreadable:'读取失败',redirected:'路径已重定向',changed:'核对期间文件发生变化',not_file:'此位置不是普通文件'};
 const dialog=document.createElement('dialog');
 dialog.className='library-adoption sm-preview archive-browser';
 dialog.setAttribute('aria-labelledby','archive-title');
 dialog.innerHTML=`<header class="viewer-head"><h2 id="archive-title">归档记录</h2><button data-ar="close">关闭</button></header><div class="mc-preview-body"></div>`;
 document.body.append(dialog);
 const body=dialog.querySelector('.mc-preview-body');
 const normalized=s=>String(s).replaceAll('\\','/').toLocaleLowerCase();
 const filename=p=>p.split('/').pop();
 const query=()=>state.queries.get(state.batch)||'';
 const batchTitle=b=>`${b.name} · v${b.revision}`;
 const scopeKey=id=>state.catalog.revision+'|'+id;
 const detailsKey=id=>state.batch+'|'+id;
 function remember(){state.scroll.set(state.batch,body.scrollTop);}
 function close(){remember();dialog.close();}
 function restore(){body.scrollTop=state.scroll.get(state.batch)||0;}
 function members(id){return state.catalog.files.filter(f=>Object.hasOwn(f.owners,id));}
 function matches(f,id,b,words){
  const c=state.catalog;
  const hay=normalized([id,b.name,...b.sites,'v'+b.revision,f.sha256,f.local,f.source,c.archive_root+'/'+f.source,
   ...f.owners[id].map(path=>c.original_root+'/'+path),...f.owners[id].map(path=>labels[filename(path)]||'')].join(' '));
  return words.every(word=>hay.includes(word));
 }
 function resultLine(f){
  const key=scopeKey(f.sha256),pending=state.pending.has(key);
  const check=state.catalog.checks[f.sha256],error=state.failures.get(key);
  const label=check?outcomes[check.status]||'请重新核对':'归档时已校验';
  const when=check?.checked_at||state.catalog.archived_at;
  const extra=check?.status==='mismatch'?`<small>登记 ${format(f.bytes,0)} B · 实读 ${format(check.actual_bytes,0)} B${check.actual_sha256?' · 实读 SHA-256 '+esc(check.actual_sha256):''}</small>`:'';
  return `<div class="ar-verdict" role="status"><strong class="${check&&check.status!=='match'?'warning':''}">${pending?'正在读取归档原件…':esc(label)}</strong>
   ${!pending?`<small>${esc(readableTime(when))}</small>${extra}`:''}
   ${!pending&&check?.last_match&&check.status!=='match'?`<small>上次一致 ${esc(readableTime(check.last_match))}</small>`:''}
   ${error?`<small class="warning">${esc(error)}</small>`:''}</div>
   <button data-ar="check" data-id="${esc(f.sha256)}"${pending?' disabled aria-busy="true"':''}>${pending?'核对中…':(error||check&&check.status!=='match')?'重试核对':check?'重新核对原件':'核对归档原件'}</button>`;
 }
 function fileRow(f,id){
  const aliases=f.owners[id],names=[...new Set(aliases.map(filename))];
  const title=names.map(n=>labels[n]||n).join(' / ');
  return `<article class="ar-file"><div><strong>${esc(title)}</strong>
   <small>${esc(names.join(' / '))} · ${smBytes(f.bytes)}</small>
   <details data-file-details="${esc(f.sha256)}"${state.details.has(detailsKey(f.sha256))?' open':''}><summary>路径与校验值</summary>
   ${Object.keys(f.owners).length>1?`<p>有 ${Object.keys(f.owners).length} 个旧批次引用这份内容，核对清理回执登记的同一份原件。</p>`:''}
   <dl><dt>核对的归档原件</dt><dd>${esc(state.catalog.archive_root+'/'+f.source)}</dd>
   <dt>本批次的原路径</dt><dd>${aliases.map(a=>esc(state.catalog.original_root+'/'+a)).join('<br>')}</dd>
   <dt>原 8776 位置</dt><dd>${esc(f.local)}</dd><dt>登记 SHA-256</dt><dd>${esc(f.sha256)}</dd></dl></details></div>
   <div class="ar-check" data-verdict="${esc(f.sha256)}">${resultLine(f)}</div></article>`;
 }
 function paintList(){
  const el=body.querySelector('.ar-list');if(!el||!state.catalog)return;
  const c=state.catalog,words=normalized(query().trim()).split(/\s+/).filter(Boolean);
  const batch=state.batch;
  if(batch){
   const files=members(batch).filter(f=>matches(f,batch,c.batches[batch],words)).sort((a,b)=>a.owners[batch][0].localeCompare(b.owners[batch][0],'zh-CN'));
   el.innerHTML=`<p class="muted">${files.length} 份归档文件</p>`+(files.length?files.map(f=>fileRow(f,batch)).join(''):'<p>没有符合条件的文件。</p>');return;
  }
  const rows=Object.entries(c.batches).map(([id,b])=>({id,b,files:members(id).filter(f=>matches(f,id,b,words))}))
   .filter(row=>row.files.length).sort((a,b)=>a.b.sites.join(' ').localeCompare(b.b.sites.join(' '),'zh-CN')||b.b.created.localeCompare(a.b.created));
  el.innerHTML=`<p class="muted">${rows.length} 个旧批次 · ${new Set(rows.flatMap(r=>r.files.map(f=>f.sha256))).size} 份归档文件</p>`+
   (rows.map(({id,b,files})=>`<article class="ar-batch"><div><strong>${esc(b.sites.join('、'))}</strong><span>${esc(batchTitle(b))}</span>
    <small>${esc(readableTime(b.created))} · ${esc(id)}</small></div><button data-ar="batch" data-id="${esc(id)}">查看归档文件（${files.length}）</button></article>`).join('')||'<p>没有符合条件的旧批次。</p>');
 }
 function draw(){
  const c=state.catalog,b=c?.batches[state.batch];
  if(!c){body.innerHTML=state.error?`<p role="alert">${esc(state.error)}</p><button data-ar="refresh">重试</button>`:'<p role="status">正在读取本机归档登记…</p>';return;}
  body.innerHTML=`<div class="ar-heading"><div>${b?`<button data-ar="back">← 返回旧批次</button><h3>${esc(b.sites.join('、'))}</h3><p>${esc(batchTitle(b))}</p><small>${esc(state.batch)}</small>`:
   `<h3>按旧批次查找</h3>${c.revision?`<p>${esc(c.reason)}</p>`:''}`}</div><button data-ar="refresh"${state.load?' disabled':''}>${state.load?'正在读取…':'刷新登记'}</button></div>
   ${state.error?`<p class="warning" role="alert">${esc(state.error)}</p>`:''}
   ${c.files.length?`<label class="field">查找${b?'本批次文件':'旧批次或归档文件'}<input type="search" class="ar-search" value="${esc(query())}" placeholder="${b?'文件名、原路径或校验值':'地点、方案名、批次编号或文件名'}"></label><div class="ar-list"></div>`:'<p>本工作区暂无归档记录。</p>'}`;
  paintList();restore();
 }
 async function load(refresh=false){
  if(state.load||state.catalog&&!refresh)return;
  state.error='';
  state.load=api('/api/storage-management/archives');
  draw();
  try{
   const c=await state.load;
   if(state.catalog?.revision!==c.revision){state.details.clear();state.failures.clear();state.scroll.clear();state.parentQueries.clear();}
   else{
    for(const [id,check] of Object.entries(state.catalog.checks)){
     if(!c.checks[id]||c.checks[id].checked_at<check.checked_at)c.checks[id]=check;
    }
   }
   if(!Object.hasOwn(c.batches,state.batch))state.batch='';
   state.catalog=c;
  }catch(e){state.error=e.message;}
  finally{state.load=null;if(dialog.open)draw();}
 }
 function switchTo(id){
  remember();
  if(id&&state.parentQueries.get(id)!==query()){
   const words=normalized(query().trim()).split(/\s+/).filter(Boolean);
   const group=members(id);
   state.queries.set(id,words.length&&group.some(f=>!matches(f,id,state.catalog.batches[id],words))?query():'');
   state.parentQueries.set(id,query());state.scroll.delete(id);
  }
  state.batch=id;draw();body.querySelector(id?'[data-ar="back"]':'.ar-search')?.focus({preventScroll:true});
 }
 function updateRow(id){
  const el=body.querySelector(`[data-verdict="${id}"]`),file=state.catalog?.files.find(f=>f.sha256===id);
  if(dialog.open&&el&&file)el.innerHTML=resultLine(file);
 }
 async function verify(id){
  const key=scopeKey(id),revision=state.catalog.revision;
  if(state.pending.has(key))return;
  state.failures.delete(key);
  const flight=api('/api/storage-management/archive-check',{revision,file_id:id});
  state.pending.set(key,flight);updateRow(id);
  try{
   const answer=await flight;
   if(state.catalog?.revision===revision)state.catalog.checks[id]=answer;
  }catch(e){state.failures.set(key,e.message);}
  finally{state.pending.delete(key);updateRow(id);}
 }
 document.addEventListener('click',e=>{
  if(!e.target.closest('[data-archive-open]'))return;
  if(!dialog.open)dialog.showModal();
  draw();void load();
 });
 dialog.addEventListener('cancel',e=>{e.preventDefault();close();});
 dialog.addEventListener('click',e=>{
  const btn=e.target.closest('button[data-ar]');if(!btn||btn.disabled)return;
  switch(btn.dataset.ar){
   case 'close':close();break;
   case 'back':switchTo('');break;
   case 'batch':switchTo(btn.dataset.id);break;
   case 'refresh':remember();void load(true);break;
   case 'check':void verify(btn.dataset.id);break;
  }
 });
 body.addEventListener('input',e=>{
  if(e.target.matches('.ar-search')){state.queries.set(state.batch,e.target.value);paintList();}
 });
 body.addEventListener('toggle',e=>{
  const el=e.target;if(!el.dataset?.fileDetails||!el.isConnected)return;
  const k=detailsKey(el.dataset.fileDetails);if(el.open)state.details.add(k);else state.details.delete(k);
 },true);
})();
