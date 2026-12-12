/* Storage inventory and preview. Only a separately confirmed operation can remove files. */
const SM={data:null,history:[],category:'all',query:'',page:0,loading:null,error:''};
function smBytes(n){
 if(!Number.isFinite(n))return '未知';
 const units=['B','KiB','MiB','GiB','TiB'];
 const i=Math.min(units.length-1,Math.floor(Math.log(Math.max(1,Math.abs(n)))/Math.log(1024)));
 return (i?format(n/1024**i,2):String(n))+' '+units[i];
}
function smRows(){
 const query=SM.query.trim().toLocaleLowerCase();
 return (SM.data?.groups||[]).filter(g=>(SM.category==='all'||g.category===SM.category)&&
  [g.label,g.path,...g.references.map(r=>[r.name,r.record_id,r.id].join(' '))].join(' ').toLocaleLowerCase().includes(query));
}
function smOwnerName(r){
 return [r.name||r.record_id||'任务登记',r.revision?'v'+r.revision:'',r.index!=null?'算例 '+(r.index+1):''].filter(Boolean).join(' · ');
}
function smTable(){
 const rows=smRows(),size=30,offset=SM.page*size;
 const body=rows.slice(offset,offset+size).map(g=>{
  const owner=g.references[0],name=g.attempt&&owner?smOwnerName(owner):g.label;
  return `<tr><td><strong>${esc(name)}</strong><small>${esc(g.category_name)} · ${esc(g.location)}${owner?.status?' · '+esc(raStates[owner.status]||owner.status):''}</small>
   <details><summary>文件位置与任务登记</summary><p class="output-path">${esc(g.path)}</p>
   <p>${esc(readableTime(new Date(g.updated_epoch*1000)))} · ${g.files} 个文件${g.shared_files?' · '+g.shared_files+' 个共享文件条目':''}</p>
   ${g.references.map(r=>`<p>${esc(smOwnerName(r))} ${r.id?`<button data-source-batch="${esc(r.id)}">查看批次</button>`:''}</p>`).join('')||'<p>未列出任务登记。</p>'}</details></td>
   <td class="sm-number">${smBytes(g.bytes)}<small>去重贡献 ${smBytes(g.unique_bytes)}</small></td>
   <td>${esc(g.registered)}${g.attempt?`<button data-sm="result-preview" data-attempt="${esc(g.attempt)}">预览结果文件清理</button>`:g.cleanup_allowed?'<button data-sm="preview">预览缓存清理</button>':''}</td></tr>`;
 }).join('');
 return `<p class="muted" role="status">共 ${rows.length} 组${rows.length?' · 第 '+(SM.page+1)+' / '+Math.ceil(rows.length/size)+' 页':''}</p>
 ${body?`<div class="table-scroll" tabindex="0" aria-label="文件分组"><table class="table"><thead><tr><th>内容与位置</th><th>文件体积</th><th>登记与清理</th></tr></thead><tbody>${body}</tbody></table></div>`:'<p class="empty">没有找到符合条件的文件组。</p>'}
 ${rows.length>size?`<div class="actions"><button data-sm="prev"${offset===0?' disabled':''}>上一页</button><button data-sm="next"${offset+size>=rows.length?' disabled':''}>下一页</button></div>`:''}`;
}
function smView(){
 const d=SM.data;
 return `<section class="section sm-page"><header class="sm-heading"><div><h1>空间管理</h1>
 <p class="muted">${d?'上次统计 '+esc(readableTime(d.created)):'查看当前工作区和已登记保存位置。'}</p></div>
 <div class="actions"><button data-archive-open>归档记录</button><button data-sm="refresh"${SM.loading?' disabled':''}>${SM.loading?'正在统计…':'重新统计'}</button></div></header>
 ${SM.error?`<p class="warning" role="alert">${esc(SM.error)}</p>`:''}
 ${d?`<div class="sm-metrics"><div><span>已知文件体积 · 去重</span><strong>${smBytes(d.known_unique_file_bytes)}</strong></div>
 <div><span>文件条目</span><strong>${format(d.files,0)}</strong></div>
 <div><span>已完整扫描的位置</span><strong>${d.locations.filter(l=>l.status==='known').length} / ${d.locations.length}</strong></div></div>
 <div class="actions"><button class="primary" data-sm="preview">预览浏览缓存清理</button><button data-sm="results">查看计算结果占用</button><button data-output-storage="open">管理结果保存位置</button></div>
 ${d.active_tasks.length?'<p class="warning">有排队或运行中的任务，预览会列出当前清理限制。</p>':''}
 <details class="sm-disclosure"><summary>保存位置、分类与统计范围</summary><p>${esc(d.note)}</p>
 ${d.locations.map(l=>`<div class="sm-location"><strong>${esc(l.label)}</strong><span>${l.status==='known'?'已扫描':l.status==='partial'?'部分可读':'待核对'} · ${smBytes(l.bytes)}</span><small class="output-path">${esc(l.path)}</small>
 ${l.error?`<small class="warning">${esc(l.error)}</small>`:''}${l.issues.length?`<small class="warning">${l.issues.length} 处未能读取。</small>`:''}</div>`).join('')}
 <div class="table-scroll"><table class="table"><thead><tr><th>分类</th><th>文件数</th><th>文件体积</th><th>去重贡献</th></tr></thead><tbody>
 ${d.categories.map(c=>`<tr><th>${esc(c.label)}</th><td>${c.files}</td><td>${smBytes(c.bytes)}</td><td>${smBytes(c.unique_bytes)}</td></tr>`).join('')}</tbody></table></div></details>
 ${d.links_not_followed.length?`<details><summary>${d.links_not_followed.length} 处链接未跟随</summary>${d.links_not_followed.map(r=>`<p class="output-path">${esc(r.path)}</p>`).join('')}</details>`:''}
 ${d.issues.map(i=>`<p class="warning">${esc(i)}</p>`).join('')}</section>
 <section class="section sm-page" id="sm-groups"><h2>文件与引用</h2><div class="sm-filters">
 <label class="field">分类<select id="sm-category">${options([['all','全部'],...d.categories.map(c=>[c.id,c.label])],SM.category)}</select></label>
 <label class="field">查找路径、方案或批次<input type="search" id="sm-search" value="${esc(SM.query)}"></label></div><div id="sm-table">${smTable()}</div>`:
 `<p role="status">${SM.loading?'正在统计受管目录，可以先浏览其他页面。':'点击「重新统计」读取目录。'}</p>`}</section>
 <section class="section sm-page"><h2>最近清理记录</h2>${SM.history.length?SM.history.map(r=>`<details><summary>${esc(r.completed)} · 删除 ${r.removed} 个，保留 ${r.retained} 个</summary>${smReceipt(r)}</details>`).join(''):d?'<p>尚无清理记录。</p>':'<p>等待读取记录。</p>'}</section>`;
}
function smReceipt(r){
 return `<p>已删除 ${r.removed} 个文件，合计 ${smBytes(r.removed_file_bytes)}。保留 ${r.retained} 项。</p>
 <p>执行前后观察到的磁盘可用空间变化为 ${smBytes(r.observed_disk_free_change)}。</p><p>${esc(r.note)}</p>
 ${r.state&&r.state!=='complete'?'<p class="warning">本次记录未完成，请重新统计并核对实际文件。</p>':''}
 ${r.files.filter(f=>f.status!=='removed').map(f=>`<p class="warning">${f.status==='pending'?'未确认':'保留'} ${esc(f.relative)} · ${esc(f.reason)}</p>`).join('')}`;
}
const smKinds={
 cache:{title:'浏览缓存清理预览',api:'',confirm:'我已核对文件列表，确认清理这些可再生缓存。'},
 failed:{title:'结果文件清理预览',api:'result-',confirm:'我已核对文件列表，确认删除这些计算明细。删除后无法再查看其中的数据。'},
 retention:{title:'清理明细，保留汇总',api:'retention-',confirm:'我确认删除列出的明细。原汇总保留，但无法从中还原明细、复核原始数据或复用此次计算。'}
};
function smItems(items,formatItem,limit,label){
 if(!items.length)return '';
 const list=part=>`<ul class="sm-items">${part.map(x=>`<li>${formatItem(x)}</li>`).join('')}</ul>`;
 return list(items.slice(0,limit))+(items.length>limit?`<details class="sm-more"><summary>其余 ${items.length-limit} ${label}</summary>${list(items.slice(limit))}</details>`:'');
}
function smFilename(path){return path.split(/[\\/]/).pop()||path;}
function smFileItem(f){
 const path=f.relative||f.path;
 const name=smFilename(path),cache=/^view-([a-f0-9]{64})\.json$/.exec(name);
 const labels={'eplusout.sql':'EnergyPlus 结果数据库','eplusout.csv':'表格输出','eplusout.eso':'变量输出','eplusout.mtr':'计量表输出'};
 const title=cache?'浏览缓存 · '+cache[1].slice(0,12)+'…':name;
 return `<div class="sm-file"><span>${esc(title)}</span>${f.bytes!=null?`<b>${smBytes(f.bytes)}</b>`:''}</div>
 ${Object.hasOwn(labels,name)?`<small>${labels[name]}</small>`:''}${f.reason?`<small>${esc(f.reason)}</small>`:''}<details><summary>文件名与路径</summary><p class="output-path">${esc(path)}</p></details>`;
}
function smReference(r){
 return `<strong>${esc(r.label)}</strong><small>${esc(r.kind)} · ${esc(r.relation)}</small><details><summary>引用来源</summary><p class="output-path">${esc(r.source)}</p></details>`;
}
function smDependencies(d){
 return `<details class="sm-disclosure"><summary>计算归属与核对范围</summary><p class="output-path">${esc(d.path)}</p>
 ${d.owners.map(o=>`<p>${esc(o.batch)} · 算例 ${o.index+1} · ${esc(raStates[o.status]||o.status)}</p>`).join('')}<p>${esc(d.scope)}</p></details>`;
}
function smReport(p){
 const info=p.dependencies||p.inspection,blocked=p.blocked.length>0,files=p.files;
 const references=info?.references||[],blocking=p.inspection?p.inspection.unsupported_references:references;
 const refKey=r=>JSON.stringify([r.kind,r.label,r.relation,r.source]);
 const blockedRefs=new Set(blocking.map(refKey)),compatible=references.filter(r=>!blockedRefs.has(refKey(r)));
 const issues=new Set(p.dependencies?.issues||p.blocked.filter(reason=>/^(?:[A-Za-z]:[\\/]|\/).+ · /.test(reason)));
 const reasons=p.blocked.filter(reason=>!issues.has(reason));
 const volume=blocked?0:p.estimated_file_bytes;
 const fileList=items=>smItems(items,smFileItem,3,'项');
 const owner=info?.owners?.[0],group=SM.data?.groups.find(g=>g.attempt===p.attempt),binding=p.inspection?.binding;
 const entry=group?.references?.find(r=>r.id===(owner?.batch||binding?.batch))||group?.references?.[0];
 const plan=entry?smOwnerName(entry):owner?owner.batch+' · 算例 '+(owner.index+1):binding?binding.batch+' · 算例 '+(binding.idx+1):p.attempt;
 return `<p class="sm-scope">${esc(plan||'工作区 · data/navigation-cache')}${plan&&p.attempt?`<small>${esc(p.attempt)}</small>`:''}</p>
 <div class="sm-metrics"><div><span>预计可释放</span><strong>${smBytes(volume)}</strong></div><div><span>本次拟删除</span><strong>${blocked?0:files.length} <small>个文件</small></strong></div>
 ${info?`<div><span>阻止清理的引用</span><strong>${blocking.length} <small>项</small></strong></div>`:''}</div>
 <p class="sm-caption">按文件内容长度估算，磁盘实际腾出的空间取决于文件系统分配。</p>
 ${blocked?`<section class="sm-reasons"><h3>当前不能清理</h3>
 ${smItems(reasons,text=>esc(text==='仍存在上述引用或研究依据，保留全部原始文件。'?'已找到与这次计算相关的引用，本次保留整次计算的文件。':text),3,'项原因')}
 ${issues.size?`<details><summary>${issues.size} 项资料未能核对</summary>${smItems([...issues],text=>esc(text),3,'项')}</details>`:''}</section>`:''}
 <div class="sm-columns"><section><h3>${blocked?'本次保留的候选文件':'确认后会删除'}</h3>
 ${files.length?fileList([...files].sort((a,b)=>b.bytes-a.bytes)):'<p>当前范围内没有符合条件的文件。</p>'}</section>
 <section><h3>${blocked?'保留原因与关联对象':'保留的内容与原因'}</h3>
 ${blocking.length?`<h4>涉及的引用 · ${blocking.length} 项</h4>${smItems(blocking,smReference,3,'项引用')}`:''}
 ${p.retained.length?`<h4>逐项核对后保留 · ${p.retained.length} 项</h4>${fileList(p.retained)}`:''}
 ${compatible.length?`<details class="sm-disclosure"><summary>沿用汇总的关联 · ${compatible.length} 项</summary>${smItems(compatible,smReference,3,'项引用')}</details>`:''}
 <p>${p.kind==='navigation_cache'?'方案、计算输入、结果、导出和备份均在缓存清理范围之外。下次打开相关页面时会重建缓存。':p.kind==='failed_attempt'?'模型输入、任务记录、结果摘要和诊断日志保留，便于追溯这次计算。':'原汇总、模型输入、诊断日志和已有导出保留。'}</p></section></div>
 ${p.dependencies?smDependencies(p.dependencies):''}
 ${p.inspection?.path?`<details class="sm-disclosure"><summary>核对的结果目录</summary><p class="output-path">${esc(p.inspection.path)}</p></details>`:''}
 <details class="sm-disclosure"><summary>清理影响与预览时间</summary><p>${esc(p.impact)}</p><p>核对于 ${esc(readableTime(p.created))}，有效至 ${esc(readableTime(new Date(p.expires_epoch*1000)))}。</p></details>`;
}
// Previews are immutable snapshots. Reopening restores the snapshot but never its confirmation.
let smReads=new DialogReads(10);
function smPreviewSession(id){
 return {id,view:null,positions:new Map(),timer:null};
}
const smMain=smPreviewSession('sm-cleanup'),smRetention=smPreviewSession('retention-cleanup');
function smDialog(session){
 let d=document.getElementById(session.id);if(d)return d;
 d=document.createElement('dialog');d.id=session.id;d.className='library-adoption sm-preview';d.setAttribute('aria-labelledby',session.id+'-title');
 document.body.append(d);
 d.addEventListener('cancel',e=>{e.preventDefault();smClosePreview(session);});
 return d;
}
function smSavePosition(session){
 const view=session.view,d=document.getElementById(session.id),body=d?.querySelector('.mc-preview-body');
 if(!body||!view?.preview||view.receipt||view.executing)return;
 const open=Array.from(body.querySelectorAll('details'),(el,i)=>el.open?i:-1).filter(i=>i>=0);
 session.positions.set(view.preview.id,{top:body.scrollTop,open});
 if(session.positions.size>12)session.positions.delete(session.positions.keys().next().value);
}
function smClosePreview(session){
 const v=session.view;if(v?.executing)return;
 smSavePosition(session);clearTimeout(session.timer);
 smDialog(session).close();session.view=null;
 if(session===smRetention&&v?.receipt){
  const binding=v.preview.inspection.binding;
  render();void raOpen(binding.batch,binding.idx,true);
 }
}
function smExpired(p){return !p||Date.now()>=p.expires_epoch*1000;}
function smAllow(v){return !!(v?.preview?.files.length&&!v.preview.blocked.length&&!v.pending&&!v.executing&&!v.error&&!v.receipt&&!smExpired(v.preview));}
function smDraw(session){
 const d=smDialog(session),v=session.view,p=v.preview,config=smKinds[v.kind];
 const action=session===smMain?'data-sm':'data-rp',confirmId=session===smMain?'sm-confirm':'rp-confirm';
 let content;
 if(v.receipt)content=smReceipt(v.receipt);
 else if(v.pending)content='<p role="status">正在核对文件和引用，可以先关闭窗口。</p>';
 else if(p)content=smReport(p);
 else content='';
 if(v.error)content=`<p class="warning" role="alert">${esc(v.error)}</p>`+content;
 const allow=smAllow(v);
 const confirm=allow?`<label class="check sm-confirm"><input type="checkbox" id="${confirmId}">${esc(config.confirm)}</label>`:'';
 const expired=p&&!v.receipt&&smExpired(p);
 const status=v.executing?'正在执行已确认的清理…':expired?'预览已到期，请重新核对。':p&&!v.receipt?'预览于 '+readableTime(p.created):'';
 d.innerHTML=`<header class="viewer-head"><h2 id="${session.id}-title">${v.receipt?'清理记录':config.title}</h2><button ${action}="close"${v.executing?' disabled':''}>关闭</button></header>
 <div class="mc-preview-body">${content}</div><footer>${status?`<p role="status">${esc(status)}</p>`:''}${confirm}
 <div class="actions"><button ${action}="close"${v.executing?' disabled':''}>${v.receipt?'完成':'返回'}</button>
 ${!v.pending&&!v.executing&&!v.receipt?`<button ${action}="refresh-preview">${v.error?'重试核对':'重新核对'}</button>`:''}
 ${allow||v.executing?`<button ${action}="execute" disabled>确认清理列出的文件</button>`:''}</div></footer>`;
 if(!d.open)d.showModal();
 clearTimeout(session.timer);
 if(p&&!v.pending&&!v.executing&&!v.receipt){
  const body=d.querySelector('.mc-preview-body'),pos=session.positions.get(p.id);
  if(pos){const details=body.querySelectorAll('details');for(const i of pos.open)if(details[i])details[i].open=true;body.scrollTop=pos.top;}
  if(!expired)session.timer=setTimeout(()=>{if(session.view===v){smSavePosition(session);smDraw(session);}},Math.max(1,p.expires_epoch*1000-Date.now()+30));
 }
}
async function smOpenPreview(session,kind,attempt='',force=false){
 if(session.view?.executing)return;
 smSavePosition(session);
 const config=smKinds[kind];
 const group=SM.data?.groups.find(g=>kind==='cache'?g.category==='cache':g.attempt===attempt);
 const key=JSON.stringify([kind,attempt,group?.path,group?.updated_epoch,group?.bytes,group?.files,group?.references,SM.data?.active_tasks]);
 if(force)smReads.entries.delete(key);
 const v=session.view={kind,attempt,key,pending:true,error:'',preview:null,receipt:null,executing:false};
 smDraw(session);
 try{
  v.preview=await smReads.read(key,()=>api('/api/storage-management/'+config.api+'preview',attempt?{attempt}:{}),p=>!smExpired(p));
 }catch(e){v.error=e.message;}
 finally{v.pending=false;if(session.view===v)smDraw(session);}
}
async function smExecute(session){
 const v=session.view,d=smDialog(session),box=d.querySelector('.sm-confirm input');
 if(!box?.checked||!smAllow(v)){if(v&&!v.executing)smDraw(session);return;}
 const p=v.preview;v.executing=true;smDraw(session);
 try{
  v.receipt=await api('/api/storage-management/'+smKinds[v.kind].api+'execute',{id:p.id,sha256:p.sha256,confirmed:true});
  smReads=new DialogReads(10);
  if(v.kind==='retention'){S.executionResults=null;S.comparisonData=null;RS.results=null;}
  if(S.view==='storage-management')await smOpenPage(true);else SM.data=null;
 }catch(e){v.error=e.message;smReads.entries.delete(v.key);}
 finally{v.executing=false;if(session.view===v)smDraw(session);}
}
async function smOpenPage(force=false){
 const entering=S.view!=='storage-management';
 S.view='storage-management';
 if(force)smReads=new DialogReads(10);
 if(!SM.loading&&(force||entering||!SM.data)){
  SM.error='';
  SM.loading=Promise.all([api('/api/storage-management'),api('/api/storage-management/history')]).then(([data,history])=>{
   SM.data=data;SM.history=history;SM.page=Math.min(SM.page,Math.max(0,Math.ceil(smRows().length/30)-1));
  }).catch(e=>{SM.error=e.message;}).finally(()=>{SM.loading=null;if(S.view==='storage-management')render();});
 }
 render();await SM.loading;
}
const smOldNav=renderNav;
renderNav=function(){
 smOldNav();const b=document.createElement('button');b.dataset.view='storage-management';b.textContent='空间管理';b.setAttribute('aria-pressed',String(S.view==='storage-management'));nav.append(b);
};
const smOldRender=render;
render=function(){
 if(S.view!=='storage-management')return smOldRender();
 const input=document.activeElement,editing=input?.id==='sm-search',range=editing?[input.selectionStart,input.selectionEnd]:null;
 renderNav();app.innerHTML=smView();syncPageSections();
 if(editing){const next=document.getElementById('sm-search');next?.focus({preventScroll:true});next?.setSelectionRange(...range);}
};
function smFilter(){
 SM.page=0;
 const target=document.getElementById('sm-table');
 if(target)target.innerHTML=smTable();
}
document.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b||b.disabled||S.busy)return;
 const op=b.dataset.sm||b.dataset.rp;
 if(!op&&b.dataset.view!=='storage-management'&&!b.dataset.retentionPreview)return;
 e.preventDefault();e.stopImmediatePropagation();
 const session=b.closest('#retention-cleanup')?smRetention:smMain;
 if(op==='close')return smClosePreview(session);
 if(op==='refresh-preview')return void smOpenPreview(session,session.view.kind,session.view.attempt,true);
 if(op==='execute')return void smExecute(session);
 if(b.dataset.retentionPreview)return void smOpenPreview(smRetention,'retention',b.dataset.retentionPreview);
 if(op==='result-preview')return void smOpenPreview(smMain,'failed',b.dataset.attempt);
 if(op==='preview')return void smOpenPreview(smMain,'cache');
 if(op==='results'){
  SM.category='results';SM.query='';SM.page=0;render();
  document.getElementById('sm-groups')?.scrollIntoView({block:'start'});return;
 }
 if(op==='prev'||op==='next'){
  SM.page+=op==='prev'?-1:1;
  document.getElementById('sm-table').innerHTML=smTable();return;
 }
 void smOpenPage(op==='refresh');
},true);
const smComposing=new WeakSet();
function smSearch(t){SM.query=t.value;smFilter();}
document.addEventListener('compositionstart',e=>{if(e.target.id==='sm-search')smComposing.add(e.target);});
document.addEventListener('compositionend',e=>{if(e.target.id==='sm-search'){smComposing.delete(e.target);if(e.target.isConnected)smSearch(e.target);}});
document.addEventListener('input',e=>{if(e.target.id==='sm-search'&&!e.isComposing&&!smComposing.has(e.target))smSearch(e.target);});
document.addEventListener('change',e=>{
 if(e.target.id==='sm-category'){SM.category=e.target.value;smFilter();}
 if(e.target.id==='sm-confirm'||e.target.id==='rp-confirm'){
  const session=e.target.id==='sm-confirm'?smMain:smRetention;
  const submit=smDialog(session).querySelector('button[data-sm="execute"],button[data-rp="execute"]');
  if(submit)submit.disabled=!e.target.checked||!smAllow(session.view);
 }
});
