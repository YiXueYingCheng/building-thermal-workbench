/* First-use entry points; research inputs remain explicit and version-bound. */
S.enginePath=null;
let engineMatches=null;
const beforeSetupNav=renderNav;
renderNav=function(){
 libraryTitles.sources=S.boot.workspace?.standalone?'导入来源':'原平台来源';
 if(S.record)beforeSetupNav();
 else nav.innerHTML='<button type="button" data-view="execution" aria-pressed="'+(S.view==='execution')+'">计算队列</button><button type="button" data-view="material-library" aria-pressed="'+(S.view==='material-library')+'">公用材料库</button>';
 if(!S.record&&S.boot.external_models)nav.insertAdjacentHTML('afterbegin','<button type="button" data-view="external" aria-pressed="'+(S.view==='external')+'">外部研究库</button>');
 nav.insertAdjacentHTML('afterbegin','<button type="button" data-view="workspace" aria-pressed="'+(S.view==='workspace')+'">工作区设置</button>');
};
const setupDisclosures=new Map();
let setupScroll=0,setupRefresh=null,setupRefreshMessage='';
function setupEngine(w){
 const e=w.engine;
 const chosen=S.enginePath??e?.executable??'';
 const multiple=engineMatches?.length>1,found=engineMatches?.length===1;
 const open=setupDisclosures.get('setup-engine')??!e;
 return `<article class="setup-resource"><div class="setup-resource-head"><h3>计算引擎</h3><span class="setup-state">${e?'已登记':'待登记'}</span></div>
 <p>${e?esc(e.version):'需要 EnergyPlus '+esc(w.required_engine)}</p>
 <details class="setup-disclosure" id="setup-engine" ${open?'open':''}>
 <summary>${e?'查看或更换引擎':'登记计算引擎'}</summary><div>
 ${!e?`<button class="${engineMatches?.length?'':'primary'}" data-setup="find-engine">查找本机已安装的引擎</button>`:''}
 <p aria-live="polite">${multiple?'找到多个安装位置，请选择一个，再核验并登记。':found?'已找到安装位置。请点「核验并登记引擎」确认版本。':engineMatches?'在常见位置没有找到。装在其他目录时，请点「浏览…」选择 energyplus.exe；尚未安装时，请先安装下方所列版本，再回来查找。':''}</p>
 ${multiple?`<label class="field">找到的安装位置<select id="setup-engine-matches"><option value="">请选择</option>${engineMatches.map(x=>`<option value="${esc(x)}"${x===chosen?' selected':''}>${esc(x)}</option>`).join('')}</select></label>`:''}
 <label class="field">energyplus.exe 完整路径<input id="setup-engine-path" value="${esc(chosen)}" placeholder="选择已安装的 EnergyPlus"></label>
 <div class="actions"><button data-setup="browse-engine">浏览文件…</button><button data-setup="register-engine" class="${chosen?'primary':''}"${chosen?'':' disabled'}>核验并登记引擎</button></div>
 <p class="muted">转换程序要求 ${esc(w.required_engine)}。登记的引擎用于新导入的建筑，已有方案保留各自的绑定。</p></div></details></article>`;
}
function setupResources(w){
 const needsEngine=!w.engine&&!S.boot.records.length;
 const missing=[needsEngine?'登记计算引擎':'',!w.weather_count?'导入气象文件':''].filter(Boolean);
 return `<section class="section setup-resources"><header class="setup-heading"><h2>计算准备</h2></header><div class="setup-resources-grid">
 ${setupEngine(w)}
 <article class="setup-resource"><div class="setup-resource-head"><h3>气象文件</h3><span class="setup-state">${w.weather_count} 个可用地点</span></div>
 <p>按气象站选取 EPW，可引用原文件或保存副本。</p>
 <div class="actions"><button data-weather-action="open">导入 EPW 气象</button><button data-wd-section="library">查看气象登记</button></div></article>
 <article class="setup-resource"><div class="setup-resource-head"><h3>建筑模型</h3></div>
 ${S.boot.external_models?`<p>打开 EnergyPlus 模型或已有 SQL 结果。只读查看无需先登记引擎或气象。</p>
 <div class="actions"><button data-external-go="pick">打开 IDF、epJSON 或 SQL</button></div>`:''}
 <p>从 DeST 项目数据库（.accdb / .mdb）读取建筑、房间和围护构造。</p>
 <div class="actions"><button data-import-action="open"${missing.length?' disabled aria-describedby="setup-building-missing"':''}>导入 DeST 建筑模型</button></div>
 ${missing.length?'<p class="setup-needed" id="setup-building-missing">导入 DeST 前请先'+missing.join('、')+'。</p>':''}
 <details id="setup-building-help" class="setup-disclosure"><summary>导入前准备</summary><div>${buildingImportPreparation()}${buildingImportFileHelp()}</div></details></article>
 <article class="setup-resource"><div class="setup-resource-head"><h3>研究材料</h3></div><p>创建材料、比较保存版本，并查看可用的构件和层位。</p>
 <div class="actions"><button data-view="material-library">打开材料库</button></div>${miSupportMarkup(S.boot.material_support)}</article>
 </div></section>`;
}
function workspaceSetupView(){
 const w=S.boot.workspace,rows=S.boot.records;
 const header=`<header class="section setup-heading setup-page-head"><h1>${rows.length?'工作区设置':'建立你的研究工作区'}</h1>
 <div class="actions"><button data-view="guide">使用指南</button><button data-setup="refresh" ${setupRefresh?'disabled':''}>${setupRefresh?'正在刷新…':'刷新登记状态'}</button></div>
 <p role="status" class="setup-feedback" ${setupRefreshMessage?'':'hidden'}>${esc(setupRefreshMessage)}</p></header>`;
 const plans=workspacePlanSummary(rows);
 return `<div class="setup-page">${header}${rows.length?plans:''}${setupResources(w)}${rows.length?'':plans}</div>`;
}
function setupRememberDetails(){
 for(const el of app.querySelectorAll('.setup-page details'))setupDisclosures.set(setupDetailKey(el),el.open);
}
function setupDetailKey(el){
 return el.id||el.querySelector(':scope>summary').textContent.trim();
}
function renderSetup(){
 const editing=document.activeElement?.id==='setup-engine-path'?document.activeElement:null;
 const caret=editing&&[editing.selectionStart,editing.selectionEnd,editing.selectionDirection];
 setupRememberDetails();renderNav();app.innerHTML=workspaceSetupView();
 for(const el of app.querySelectorAll('.setup-page details')){
  const key=setupDetailKey(el);
  if(setupDisclosures.has(key))el.open=setupDisclosures.get(key);
 }
 if(caret){
  const input=document.getElementById('setup-engine-path');
  input.focus({preventScroll:true});input.setSelectionRange(...caret);
 }
 syncPageSections();
}
const beforeSetupRender=render;
render=function(){if(S.view==='workspace')renderSetup();else beforeSetupRender();};
document.addEventListener('click',event=>{
 if(S.view==='workspace'&&event.target.closest('button,a,summary')){
  setupScroll=window.scrollY;setupRememberDetails();
 }
},true);
document.addEventListener('toggle',event=>{
 const el=event.target;
 if(el.isConnected&&el.matches?.('.setup-page details'))setupDisclosures.set(setupDetailKey(el),el.open);
},true);
function refreshSetup(){
 if(setupRefresh)return;
 const previous=S.boot;
 setupRefreshMessage='';
 setupRefresh=api('/api/bootstrap').then(data=>{
  if(S.boot===previous)S.boot=data;
  setupRefreshMessage='登记状态已刷新。';
 }).catch(err=>{setupRefreshMessage='登记状态刷新失败，可重试。'+err.message;})
 .finally(()=>{setupRefresh=null;if(S.view==='workspace')render();});
 render();
}
const beforeSetupSources=sourcesView;
sourcesView=function(){
 if(!S.boot.workspace?.standalone)return beforeSetupSources();
 const v=S.boot.verification;
 return sourceOverviewView()+`<section class="section"><h2>导入来源核对</h2><p>检查已导入建筑、气象及绑定文件；结果验收从对应计算批次进入。</p><button data-action="verify">重新核对来源</button>${v?`<p>${v.passed?'核对通过':'存在待处理差异'} · ${v.check_count} 项检查 · ${esc(v.created)}</p>${v.failures.map(x=>'<p class="warning">'+esc(x)+'</p>').join('')}`:''}</section>`;
};
const beforeSetupAction=action;
action=async function(button){
 if(button.dataset.view==='workspace'){
  if(S.view==='material-library')mcCheckDraft();
  S.view='workspace';render();
  requestAnimationFrame(()=>{if(S.view==='workspace')window.scrollTo({top:setupScroll,behavior:'instant'});});return;
 }
 if(button.dataset.setupRecord){if(await loadRecord(button.dataset.setupRecord)===false)return;S.view='editor';S.factor='building';render();await loadConfiguration();render();return;}
 const op=button.dataset.setup;if(!op)return beforeSetupAction(button);
 if(op==='manage-plans'){if(!S.record){const first=S.boot.records.find(r=>!r.archived);if(!first)return;await loadRecord(first.id);}S.view='editor';render();requestAnimationFrame(()=>document.getElementById('search')?.focus());return;}
 if(op==='refresh'){refreshSetup();return;}
 const path=document.getElementById('setup-engine-path')?.value||'';S.enginePath=path;
 if(op==='find-engine'){const result=await api('/api/workspace/engine/find',{});engineMatches=result.paths;if(engineMatches.length===1)S.enginePath=engineMatches[0];render();return;}
 if(op==='browse-engine'){const result=await api('/api/workspace/engine/browse',{path});if(result.path){S.enginePath=result.path;engineMatches=null;}render();return;}
 if(op==='register-engine'){await withProgressNotice('正在核验引擎版本与文件…',()=>api('/api/workspace/engine',{path}));engineMatches=null;await bootstrap();render();notice('引擎已登记，可以继续导入气象和建筑。');}
};
document.addEventListener('input',e=>{if(e.target.id==='setup-engine-path'){S.enginePath=e.target.value;const b=document.querySelector('[data-setup="register-engine"]');if(b){b.disabled=!S.enginePath.trim();b.classList.toggle('primary',!b.disabled);}}});
document.addEventListener('change',e=>{if(e.target.id==='setup-engine-matches'){S.enginePath=e.target.value;render();}});

function workspaceRecentIds(){try{return JSON.parse(sessionStorage.getItem('workbench-recent-plans')||'[]');}catch{return [];}}
function workspacePlanSummary(rows){
 const active=rows.filter(r=>!r.archived),drafts=active.filter(r=>r.status==='draft').length;
 const recent=[...new Set([S.id,...workspaceRecentIds()])].map(id=>active.find(r=>r.id===id)).filter(Boolean).slice(0,3);
 const counts=[[drafts,'研究方案'],[active.length-drafts,'只读来源']];
 if(rows.length>active.length)counts.push([rows.length-active.length,'已归档']);
 return `<section class="section setup-plans" id="workspace-plan-summary"><header class="setup-heading"><h2>方案库</h2>
 <button class="primary" data-setup="manage-plans"${S.record||active.length?'':' disabled'}>打开方案库与版本</button></header>
 ${rows.length?`<dl class="setup-counts">${counts.map(([n,name])=>`<div><dt>${name}</dt><dd>${n}</dd></div>`).join('')}</dl>`:'<p class="muted">导入建筑并保存方案后，可从这里继续编辑。</p>'}
 ${recent.length?`<h3>最近打开</h3><div class="setup-recent">${recent.map(r=>`<button data-setup-record="${esc(r.id)}"><span><strong>${esc(r.name)}</strong><small>${esc(r.building||'')}</small></span><span>${r.status==='draft'?'v'+esc(r.revision):'只读来源'} <span aria-hidden="true">›</span></span></button>`).join('')}</div>`:''}</section>`;
}
const workspacePreviousLoadRecord=loadRecord;
loadRecord=async function(...args){const value=await workspacePreviousLoadRecord(...args);if(value===false)return value;try{sessionStorage.setItem('workbench-recent-plans',JSON.stringify([S.id,...workspaceRecentIds().filter(id=>id!==S.id)].slice(0,12)));}catch{}return value;};
