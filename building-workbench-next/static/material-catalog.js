/* Independent material editing never mutates a scheme until its adoption preview is accepted. */
S.materialCatalog={data:null,sources:null,tab:'research',query:'',filter:'all',selected:null,draft:null,parent:null,dirty:false,pending:false,error:'',message:'',preview:null,back:null,schemeContext:null};
function mc(){return S.materialCatalog;}
function mcForScheme(){
 const context=mc().schemeContext;
 return S.view==='material-library' && context && S.record && context.id===S.id && context.revision===S.saved?.revision;
}
function mcPreviewStamp(){
 return mcForScheme()?JSON.stringify([S.id,S.saved.revision,changes()]):null;
}
function mcExampleOrigin(row) {
 if (!row?.builtin) return row?.example_origin || null;
 if (!row.source_sha256 || !row.license) return null;
 return {id:row.id, revision:row.revision, name:row.name, license:row.license, sha256:row.source_sha256};
}
function mcRows(){return [...(mc().data?.presets||[]),...(mc().data?.versions||[])];}
function mcRow(){return mcRows().find(r=>r.id+':'+r.revision===mc().selected);}
function mcValue(v,d=5){return v==null?'—':typeof v==='number'?format(v,d):esc(v);}
function mcFields(d){
 const rows=d.states.flatMap(s=>[[s.name+' · 厚度 / mm',s.thickness_mm],[s.name+' · 导热率 / W/(m·K)',s.conductivity_W_mK],[s.name+' · 热阻 / m²·K/W',materialViewerR(s)]]);
 const keys=d.optics_depend_on_state?['A_R','B_R','A_C','B_C']:['A_R','B_R'];
 for(const k of keys){const o=d.optics[k];rows.push([k.replace('_',' 面 · ')+' · 太阳反射率',o?.reflectance??(o?.solar_absorptance!=null?1-o.solar_absorptance:null)],[k.replace('_',' 面 · ')+' · 发射率',o?.emissivity]);}
 return rows;
}
function mcTable(d){return `<div class="viewer-table"><table class="table"><thead><tr><th>参数</th><th>值</th></tr></thead><tbody>${mcFields(d).map(([k,v])=>`<tr><td>${esc(k)}</td><td>${mcValue(v)}</td></tr>`).join('')}</tbody></table></div>`;}
function mcList(){
 const v=mc(),q=v.query.trim().toLowerCase();
 if(v.tab==='sources')return (v.sources?.rows||[]).filter(r=>(v.filter==='all'||r.kind===v.filter)&&[r.name,r.display_name,r.building_name,r.kind].join(' ').toLowerCase().includes(q)).map(r=>`<button class="mc-item" data-mc-source="${esc(r.key)}" aria-pressed="${v.selected===r.key}"><strong>${esc(r.display_name||r.name)}</strong><span>${esc(r.building_name)} · ${esc(mcKind(r.kind))}</span><small>${esc(r.name)}</small></button>`).join('')||'<p class="muted">没有符合筛选的来源材料。</p>';
 const versions=mcRows(),latest=new Map();for(const r of versions)latest.set(r.id,Math.max(latest.get(r.id)||0,r.revision));
 return (v.data?.preset_issues||[]).map(issue=>'<p class="muted">'+esc(issue)+'</p>').join('') + (versions.filter(r=>(v.filter!=='latest'||r.revision===latest.get(r.id))&&[r.name,r.content.kind,r.content.source_note].join(' ').toLowerCase().includes(q)).map(r=>`<button class="mc-item" data-mc-select="${esc(r.id+':'+r.revision)}" aria-pressed="${v.selected===r.id+':'+r.revision}"><strong>${esc(r.name)}</strong><span>${r.builtin?'内置参考 · 只读':'v'+r.revision+(r.revision===latest.get(r.id)?' · 最新':'')} · ${solidDefinition(r.content)?'实体材料 · 质量守恒':'等效热阻材料'}</span></button>`).join('')||'<p class="muted">没有符合筛选的库版本。</p>');
}
function mcKind(kind){return ({Material:'有蓄热不透明材料','Material:NoMass':'无独立蓄热材料','Material:AirGap':'空气层','WindowMaterial:SimpleGlazingSystem':'等效玻璃窗'})[kind]||kind;}
const mcSourceLabels={thickness:'厚度 / m',conductivity:'导热率 / W/(m·K)',density:'密度 / kg/m³',specific_heat:'比热 / J/(kg·K)',thermal_resistance:'热阻 / m²·K/W',thermal_absorptance:'长波发射率',solar_absorptance:'太阳吸收率',visible_absorptance:'可见光吸收率',roughness:'表面粗糙度',u_factor:'传热系数 / W/(m²·K)',solar_heat_gain_coefficient:'太阳得热系数',visible_transmittance:'可见光透射率'};
function mcInput(label,key,value,type='number'){return `<label class="field">${label}<input data-mc-field="${key}" type="${type}" ${type==='number'?'step="any"':''} value="${esc(value??'')}"${mc().pending?' disabled':''}></label>`;}
function mcEditor(){const v=mc(),d=v.draft;return `<h2>${v.parent?'编辑材料 · 保存为新版本':'登记材料 · 新身份'}</h2><p class="muted">${v.parent?'基于 v'+v.parent.revision+'；原版本保留。':'按已支持的单层等效热阻模型填写名称与参数。'}材料库保存不会自动更新任何方案。</p>${mcInput('材料名称','name',d.name,'text')}<p>类别：单层等效热阻材料 · R/C 独立状态 · 不计该层自身蓄热</p><h3>热学状态</h3>${d.states.map((s,i)=>`<fieldset><legend>${esc(s.name)} · ${esc(s.id)}</legend><div class="grid2"><label class="field">输入方式<select data-mc-field="states.${i}.thermal_input"><option value="resistance"${s.thermal_input!=='conductivity_thickness'?' selected':''}>直接热阻</option><option value="conductivity_thickness"${s.thermal_input==='conductivity_thickness'?' selected':''}>厚度与导热率</option></select></label>${s.thermal_input==='conductivity_thickness'?mcInput('厚度 / mm',`states.${i}.thickness_mm`,s.thickness_mm)+mcInput('导热率 / W/(m·K)',`states.${i}.conductivity_W_mK`,s.conductivity_W_mK):mcInput('热阻 / m²·K/W',`states.${i}.resistance_m2K_W`,s.resistance_m2K_W)}</div></fieldset>`).join('')}<h3>光学参数</h3><label class="field">状态关系<select data-mc-field="optics_depend_on_state"><option value="false"${!d.optics_depend_on_state?' selected':''}>R/C 共用光学参数</option><option value="true"${d.optics_depend_on_state?' selected':''}>R/C 分别配置</option></select></label>${(d.optics_depend_on_state?['A_R','B_R','A_C','B_C']:['A_R','B_R']).map(k=>`<fieldset><legend>${esc(k.replace('_',' 面 · '))}${d.optics_depend_on_state?'':'（两态共用）'}</legend><div class="grid2">${mcInput('太阳反射率 / 0–1',`optics.${k}.reflectance`,d.optics[k]?.reflectance??(d.optics[k]?.solar_absorptance!=null?1-d.optics[k].solar_absorptance:null))}${mcInput('发射率 / 0–1',`optics.${k}.emissivity`,d.optics[k]?.emissivity)}</div></fieldset>`).join('')}<p class="muted">当前为不透明材料，太阳吸收率 = 1 − 反射率。未提供的面可留空，选用与计算时仍核对所需参数。</p><label class="field">来源与说明<textarea data-mc-field="source_note" rows="3">${esc(d.source_note||'')}</textarea></label><div class="actions"><button class="primary" data-mc="save"${v.pending?' disabled':''}>${v.parent?'保存新版本':'登记到材料库'}</button><button data-mc="discard"${v.pending?' disabled':''}>撤销本次材料编辑</button></div><p role="status">${v.dirty?'材料库有未保存编辑':'正在编辑独立材料草稿'}</p>`;}
function mcScopeFields(row){
 if(!wallScopeSource()||row.content.model!=='equivalent_resistance_no_layer_storage')return '';
 const factors=S.record.factors,app=factors.materials.applications[0];
 if(factors.condition.controls.some(c=>c.mode!=='fixed')||factors.condition.reference_runs.length)return '';
 const states=row.content.states.map(s=>[s.id,s.name]);
 const faces=['A','B'].filter(f=>row.content.states.some(s=>row.content.optics[f+'_'+s.id]?.emissivity!=null));
 return '<div class="grid2"><label class="field">铺设范围<select id="mc-eca-scope">'+options([...(app?[['keep','沿用当前应用与控制']]:[]),['all','全部室外墙'],['conditioned','空调房室外墙']],app?'keep':'all')+'</select></label>'+
 '<label class="field">固定热学状态<select id="mc-eca-state">'+options(states,'R')+'</select></label><label class="field">朝外面<select id="mc-eca-face">'+options(faces.map(f=>[f,f+' 面']),'A')+'</select></label></div>';
}
function mcDetails(){const v=mc();if(v.draft)return mcEditor();
 if(v.tab==='sources'){const r=v.sources?.rows.find(r=>r.key===v.selected);if(!r)return '<h2>来源材料</h2><p>选择一项查看原模型中的参数。此目录只读；方案局部修改仍在建筑构造中核对。</p>';return `<h2>${esc(r.display_name||r.name)}</h2><p>${esc(r.building_name)} · ${esc(mcKind(r.kind))} · 来源只读</p><p class="muted">${esc(r.name_basis)}</p><div class="viewer-table"><table class="table"><thead><tr><th>属性</th><th>来源值</th></tr></thead><tbody>${Object.entries(r.values).map(([k,x])=>`<tr><td>${esc(mcSourceLabels[k]||k)}</td><td>${mcValue(x)}</td></tr>`).join('')}</tbody></table></div><details><summary>查看来源编号与名称依据</summary><p>模型编号：${esc(r.name)}</p><p>${esc(r.source.path)}</p><p>来源校验：${esc(r.source.sha256)}</p>${r.name_source?`<p>名称依据：${esc(r.name_source.path)}</p>`:""}${r.public_candidates?.length?`<p>公共库对应：${r.public_candidates.map(c=>esc(c.name)+" · "+esc(c.id)).join("；")}</p><p>名称按导热率、密度和比热核对；当前模型的厚度、光学等数值保持原值，不据此替换物性。</p>`:""}</details>`;}
 const r=mcRow();if(!r)return '<h2>公用材料库</h2><p>选择左侧材料版本查看；可编辑并保存新版本，或以现有定义登记另一份材料。</p>';
 if(r.builtin)return `<h2>${esc(r.name)}</h2><p>内置参考 · ${esc(r.license)} · ${esc(r.source)}</p>${mcTable(r.content)}<p>${esc(r.content.source_note)}</p><p>先复制为自己的材料，可调整参数并保存独立版本；不会自动加入任何方案。</p><button class="primary" data-mc="clone">复制为我的材料</button> <button data-material-transfer="export">导出材料 JSON</button>`;
 return `<div class="row"><h2>${esc(r.name)} · v${r.revision}</h2><span class="tag">等效热阻材料</span></div><p class="muted">保存于 ${esc(r.created.replace('T',' '))}。应用构件、层位和控制规则由方案决定。</p>${mcForScheme()?mcScopeFields(r):''}<div class="actions"><button data-mc="edit">编辑并保存新版本</button><button data-mc="clone">复制为新材料</button>${mcForScheme()?`<button class="primary" data-mc="preview"${readonly()?' disabled':''}>预览选入当前方案</button>`:''}</div>${mcTable(r.content)}<details><summary>来源与模型说明</summary><p>${esc(r.content.source_note||'未填写来源说明')}</p>${r.example_origin?`<p>示例来源 · ${esc(r.example_origin.name)} v${esc(r.example_origin.revision)} · ${esc(r.example_origin.license)}</p><p>原文件 SHA-256 · ${esc(r.example_origin.sha256)}</p>`:''}<p>忽略材料层自身蓄热；表中记录两种状态，工况指定固定状态或切换规则。</p></details>${mcVersionDiff(r)}`;
}
function mcVersionDiff(r){const prev=mc().data.versions.filter(x=>x.id===r.id&&x.revision<r.revision).sort((a,b)=>b.revision-a.revision)[0];if(!prev)return '';const rows=mcFields(r.content),old=new Map(mcFields(prev.content).map(([label,value,key])=>[key||label,value]));return `<details><summary>与上一版本 v${prev.revision} 对照</summary><div class="viewer-table"><table class="table"><thead><tr><th>参数</th><th>v${prev.revision}</th><th>v${r.revision}</th></tr></thead><tbody>${rows.map(([k,x,id])=>`<tr${old.get(id||k)!==x?' class="mc-changed"':''}><td>${esc(k)}</td><td>${mcValue(old.get(id||k))}</td><td>${mcValue(x)}</td></tr>`).join('')}</tbody></table></div><p>名称：${esc(prev.name)} → ${esc(r.name)}</p><p>来源说明${prev.content.source_note===r.content.source_note?'保持':'已修改'}。</p></details>`;}
const mcTabHistory = new Map();
const mcListOffsets = new Map();
const mcOpenSections = new Map();
let mcLibraryRead=null;
let mcSourceRead=null;
let mcOpenRequest=0;

function mcDetailBody(){
 const v=mc(), row=mcRow(), html=mcDetails();
 if(!row||v.tab!=='research'||v.draft)return html;
 const content=document.createElement('template');
 content.innerHTML=html;
 const heading=content.content.querySelector('h2');
 if(!heading)return html;
 const header=document.createElement('header');
 header.className='mc-material-heading';
 const versions=mcRows().filter(r=>r.id===row.id).sort((a,b)=>b.revision-a.revision);
 const caption=document.createElement('span');
 caption.className='mc-version-label';
 caption.textContent=row.builtin?'内置参考 · 只读':('已保存 · '+(row.revision===versions[0].revision?'最新版本':'历史版本'));
 header.append(caption,heading);
 if(versions.length>1){
  const label=document.createElement('label');
  label.textContent='查看版本 ';
  const select=document.createElement('select');
  select.id='mc-version';
  for(const version of versions){
   const key=version.id+':'+version.revision;
   select.add(new Option('v'+version.revision+(version===versions[0]?' · 最新':''),key,key===v.selected,key===v.selected));
  }
  label.append(select);header.append(label);
 }
 content.content.prepend(header);
 return content.innerHTML;
}
function mcRestoreBrowse(){
 const list=app.querySelector('#mc-list');
 if(list){list.dataset.tab=mc().tab;list.scrollTop=mcListOffsets.get(mc().tab)||0;}
 const detail=app.querySelector('#mc-detail');
 if(!detail||mc().draft)return;
 const key=JSON.stringify([mc().tab,mc().selected]);
 detail.dataset.browseKey=key;
 const expanded=mcOpenSections.get(key);
 if(expanded)for(const section of detail.querySelectorAll('details')){
  const name=section.querySelector('summary')?.textContent;
  if(expanded.has(name))section.open=expanded.get(name);
 }
}
function mcRememberBrowse(){
 const list=app.querySelector('#mc-list'),detail=app.querySelector('#mc-detail');
 if(list?.dataset.tab)mcListOffsets.set(list.dataset.tab,list.scrollTop);
 if(!detail?.dataset.browseKey)return;
 const sections=new Map();
 for(const section of detail.querySelectorAll('details')){
  const title=section.querySelector('summary')?.textContent;
  if(title)sections.set(title,section.open);
 }
 mcOpenSections.set(detail.dataset.browseKey,sections);
}
function materialCatalogView(){
 const v=mc(),research=v.tab==='research';
 const filters=research?[['all','全部保存版本'],['latest','每种材料最新版本']]:[['all','全部类别'],...Array.from(new Set((v.sources?.rows||[]).map(r=>r.kind))).map(k=>[k,mcKind(k)])];
 return `<section class="section mc-page mc-browser">
 <header class="mc-browser-heading"><div><h1>公用材料库</h1><p class="muted">${mcForScheme()?'为「'+esc(S.record.name)+'」v'+esc(S.saved.revision)+' 选用材料。'+(readonly()?'此方案只读，另存后可选用。':'请先预览，再确认选入方案草稿。'):'浏览材料版本、热学与光学参数。选用材料请从方案的「材料与应用」进入。'}</p></div><div class="actions"><button data-mc="refresh"${v.pending||v.draft?' disabled':''}>刷新库</button><button data-mc="back">返回${v.back?.material?'材料配置':'原工作区'}</button></div></header>
 <div class="mc-browser-bar"><div class="mc-tabs"><button data-mc-tab="research" aria-pressed="${research}">研究材料与版本</button><button data-mc-tab="sources" aria-pressed="${!research}">普通构造材料 · 来源只读</button></div>${research?'<div class="actions"><button data-mc="new">登记材料</button><button data-mc="new-stack">组合多层材料</button><button data-material-transfer="import">导入材料 JSON</button></div>':''}</div>
 ${v.error?`<p class="warning" role="alert">${esc(v.error)}</p>`:''}${v.message?`<p class="mc-message" role="status">${esc(v.message)}</p>`:''}${v.pending?'<p role="status">正在处理…</p>':''}
 ${v.sources?.issues?.length&&!research?'<div class="warning">'+v.sources.issues.map(esc).join('<br>')+'</div>':''}
 <div class="mc-layout"><aside class="mc-list-panel"><label class="field">查找材料<input id="mc-search" value="${esc(v.query)}" placeholder="名称或来源"></label><label class="field">筛选<select id="mc-filter">${options(filters,v.filter)}</select></label><div id="mc-list">${mcList()}</div></aside><article id="mc-detail" class="mc-detail">${mcDetailBody()}</article></div></section>`;
}
async function openMaterialCatalog(fromMaterial=false,row=null){
 const v=mc();
 if(row)mcCheckDraft();
 v.schemeContext=(fromMaterial||row)&&S.record&&S.saved?{id:S.id,revision:S.saved.revision}:null;
 v.preview=null;
 v.message='';
 if(!v.schemeContext && v.back)v.back.material=false;
 if(S.view!=='material-library')v.back={view:S.view,scroll:scrollY,material:fromMaterial};
 if(fromMaterial)closeMaterialViewer(false);
 S.view='material-library';
 if(!row&&v.data&&!mcLibraryRead){render();return;}
 const request=++mcOpenRequest;
 v.pending=true;render();
 try{
  mcLibraryRead??=api('/api/material-library').finally(()=>{mcLibraryRead=null;});
  const data=await mcLibraryRead;
  if(request!==mcOpenRequest)return;
  v.data=data;
  if(row){
   const saved=v.data.versions.find(r=>r.id===row.id&&r.revision===row.revision&&r.sha256===row.sha256);
   if(!saved)throw Error('所选材料版本已变化，请重新选择。');
   Object.assign(v,{tab:'research',filter:'all',query:'',error:'',message:'',selected:saved.id+':'+saved.revision});
  }else if(!v.selected&&mcRows().length){
   const first=mcRows()[0];v.selected=first.id+':'+first.revision;
  }
 }catch(error){if(request===mcOpenRequest)v.error=error.message;}finally{
  if(request===mcOpenRequest){v.pending=false;if(S.view==='material-library')render();}
 }
}
function mcCheckDraft(){if(mc().draft)throw Error('材料仍在编辑，请先保存版本或撤销本次材料编辑。');}
function mcReadField(t){const d=mc().draft;if(!d)return;const path=t.dataset.mcField,keys=path.split('.');let obj=d;for(const k of keys.slice(0,-1))obj=obj[k]??=(/^[0-9]+$/.test(k)?[]:{});const value=t.type==='number'?(t.value===''?null:Number(t.value)):path==='optics_depend_on_state'?t.value==='true':t.value;obj[keys.at(-1)]=value;
 if(path.startsWith('optics.')){const o=d.optics[keys[1]];o.input_basis='reflectance';o.solar_absorptance=o.reflectance==null?null:1-o.reflectance;}
 mc().dirty=true;mc().preview=null;
}
function mcSavedContent(){const d=copy(mc().draft);for(const k of Object.keys(d.optics)){const o=d.optics[k];if(['reflectance','solar_absorptance','emissivity'].every(x=>o[x]==null))delete d.optics[k];}if(!d.optics_depend_on_state){for(const face of ['A','B']){if(d.optics[face+'_R'])d.optics[face+'_C']=copy(d.optics[face+'_R']);else delete d.optics[face+'_C'];}}return d;}
function mcAdoptionDialog(){let d=document.getElementById('mc-adoption');if(d)return d;d=document.createElement('dialog');d.id='mc-adoption';document.body.append(d);d.addEventListener('cancel',e=>{e.preventDefault();d.close();});d.addEventListener('click',e=>{const op=e.target.closest('[data-mc-adopt]')?.dataset.mcAdopt;if(!op)return;e.stopPropagation();if(op==='close'){d.close();return;}const v=mc(),p=v.preview;if(!p||p.stamp!==mcPreviewStamp()||readonly()){d.querySelector('[data-mc-preview-status]').textContent='方案已变化，请关闭后重新预览。';return;}setPath('factors.materials',copy(p.data.materials));setPath('factors.condition.controls',copy(p.data.controls));S.materialParent=copy(p.data.target);v.message='材料已选入当前方案草稿；请返回方案核对并保存版本。其他方案保持原版本。';v.preview=null;d.close();render();});return d;}
function mcShowAdoption(){const p=mc().preview,d=mcAdoptionDialog(),before=S.record.factors.materials.definitions[0],after=p.data.target.content,old=new Map(before?mcFields(before).map(([label,value,key])=>[key||label,value]):[]);d.innerHTML=`<header class="viewer-head"><div><h2>核对材料选用</h2><p>${esc(S.record.name)} → ${esc(p.data.target.name)} v${p.data.target.revision}</p></div><button data-mc-adopt="close">关闭</button></header><div class="mc-preview-body">${p.data.notes.map(n=>'<p>'+esc(n)+'</p>').join('')}<div class="viewer-table"><table class="table"><thead><tr><th>参数</th><th>当前方案</th><th>选用后</th></tr></thead><tbody>${mcFields(after).map(([k,x,id])=>`<tr${old.get(id||k)!==x?' class="mc-changed"':''}><td>${esc(k)}</td><td>${mcValue(old.get(id||k))}</td><td>${mcValue(x)}</td></tr>`).join('')}</tbody></table></div><p>应用：${p.data.materials.applications.map(a=>a.target_ids.length+' 个构件 · '+(a.position==='between'?'原构造第 '+esc(a.after_layer)+' 层后':a.position==='interior'?'内侧':'外侧')).join('；')}。</p>${stackSurfacePreview(p.data.audit)}<p>采用后仍需保存方案版本。</p><details><summary>查看完整字段差异</summary><pre>${esc(JSON.stringify({material:p.data.differences,controls:p.data.control_differences},null,2))}</pre></details><p class="warning" data-mc-preview-status></p></div><footer class="actions"><button data-mc-adopt="close">返回材料库</button><button class="primary" data-mc-adopt="apply">确认选入方案草稿</button></footer>`;d.showModal();}
function mcRenderSelection(){
 // Keep the list nodes, scroll position and search while browsing.
 app.querySelectorAll('[data-mc-select],[data-mc-source]').forEach(b=>b.setAttribute('aria-pressed',String((b.dataset.mcSelect||b.dataset.mcSource)===mc().selected)));
 app.querySelector('#mc-detail').innerHTML=mcDetailBody();
 mcRestoreBrowse();
 app.querySelectorAll('.mc-message,.mc-page [role="alert"]').forEach(el=>el.remove());
 syncPageSections();
}
function mcRevealSelection(){
 const list=app.querySelector('#mc-list');
 const selected=list?.querySelector('[aria-pressed=true]');
 if(!selected)return;
 const item=selected.getBoundingClientRect(),box=list.getBoundingClientRect();
 if(item.top<box.top)list.scrollTop+=item.top-box.top;
 else if(item.bottom>box.bottom)list.scrollTop+=item.bottom-box.bottom;
}
async function mcAction(b){const v=mc();
 if(b.dataset.mc==='back'&&(!v.pending||mcLibraryRead||mcSourceRead)){
  const back=v.back||{view:'editor',scroll:0};
  S.view=back.view;render();scrollTo({top:back.scroll,behavior:'instant'});
  if(back.material)openMaterialViewer();
  return;
 }
 if(v.pending)return;v.error='';v.message='';let selectionOnly=false;try{
 if(b.dataset.mcSelect||b.dataset.mcSource){mcRememberBrowse();mcCheckDraft();v.selected=b.dataset.mcSelect||b.dataset.mcSource;selectionOnly=true;return;}
 if(b.dataset.mcTab){
  mcRememberBrowse();mcCheckDraft();
  if(v.tab!==b.dataset.mcTab){
   mcTabHistory.set(v.tab,{query:v.query,filter:v.filter,selected:v.selected});
   v.tab=b.dataset.mcTab;
   Object.assign(v,mcTabHistory.get(v.tab)||{query:'',filter:'all',selected:null});
  }
  if(v.tab==='sources'&&!v.sources){
   v.pending=true;render();
   mcSourceRead=api('/api/material-library/source-materials').finally(()=>{mcSourceRead=null;});
   v.sources=await mcSourceRead;
  }
  return;
 }
 const op=b.dataset.mc;
 if(op==='discard'){v.draft=null;v.parent=null;v.exampleOrigin=null;v.dirty=false;return;}
 if(['new','clone','edit'].includes(op)){mcCheckDraft();const r=mcRow();if(op==='edit'&&r?.builtin)throw Error('请先复制内置材料再保存自己的版本。');v.draft=copy(op==='new'?v.data.template:r.content);v.exampleOrigin=op==='clone'?mcExampleOrigin(r):null;v.parent=op==='edit'?{id:r.id,revision:r.revision}:null;if(op!=='edit'&&v.draft.name)v.draft.name+=' · 新材料';v.dirty=false;return;}
 if(op==='refresh'){mcCheckDraft();v.pending=true;render();v.data=await api('/api/material-library');if(v.tab==='sources')v.sources=await api('/api/material-library/source-materials');return;}
 if(op==='save'){v.pending=true;const content=mcSavedContent();render();const r=await api('/api/components',{kind:'material',name:content.name,content,parent:v.parent,example_origin:v.exampleOrigin,...(content.model==='layer_stack_v1'?{assemble:true}:{})});v.draft=null;v.dirty=false;v.parent=null;v.exampleOrigin=null;v.data=await api('/api/material-library');v.query='';v.filter='all';v.selected=r.id+':'+r.revision;v.message='已保存并显示材料库 v'+r.revision+'。没有修改任何方案；选用时请预览。';return;}
 if(op==='preview'){if(!mcForScheme())return;mcCheckDraft();if(readonly())throw Error('当前方案只读，请先另存研究方案。');if(S.usageDirty)throw Error('请先保存或撤销建筑配置编辑。');const r=mcRow(),context=v.schemeContext,stamp=mcPreviewStamp();
 const payload={id:S.id,revision:S.saved.revision,changes:changes(),target:{id:r.id,revision:r.revision,sha256:r.sha256}};
 const scope=document.querySelector('#mc-eca-scope')?.value;
 if(scope&&scope!=='keep'){
  const state_id=document.querySelector('#mc-eca-state').value,face=document.querySelector('#mc-eca-face').value;
  v.pending=true;render();
  const walls=await currentWallInventory();
  payload.selection={state_id,face,targets:walls.filter(w=>scope==='all'||w.conditioned===true).map(w=>w.id)};
 }
 v.pending=true;render();const data=await api('/api/material-library/adoption-preview',payload);if(context!==v.schemeContext||stamp!==mcPreviewStamp())throw Error('方案已变化，请重新预览。');v.preview={data,stamp};mcShowAdoption();return;}
 }catch(e){v.error=e.message;}finally{v.pending=false;if(S.view==='material-library'){if(selectionOnly)mcRenderSelection();else render();}}}
const mcRenderNav=renderNav;renderNav=function(){mcRenderNav();const b=document.createElement('button');b.dataset.view='material-library';b.textContent='材料库';b.setAttribute('aria-pressed',String(S.view==='material-library'));nav.append(b);};
const mcRender=render;render=function(){mcRememberBrowse();if(S.view==='material-library'){renderNav();app.innerHTML=materialCatalogView();mcRestoreBrowse();syncPageSections();}else mcRender();};
const mcPreviousAction=action;action=async function(b){
 // Browsing can finish after navigation. Saving or adopting still uses the normal action lock.
 if(b.dataset.view==='material-library'){void openMaterialCatalog().catch(error=>notice(error.message,'error'));return;}
 if(b.dataset.mcTab){void mcAction(b).catch(error=>notice(error.message,'error'));return;}
 if(b.dataset.mc||b.dataset.mcSelect||b.dataset.mcSource){await mcAction(b);return;}
 return mcPreviousAction(b);
};
const mcPreviousLibraryView=materialViewerLibraryView;materialViewerLibraryView=function(){return '<button data-configuration="material-catalog">打开公用材料库</button>'+mcPreviousLibraryView();};
const mcPreviousViewerAction=materialViewerAction;materialViewerAction=async function(b,v){if(b.dataset.configuration==='material-catalog'){await openMaterialCatalog(true);return;}return mcPreviousViewerAction(b,v);};
const mcPreviousConfiguration=configurationAction;configurationAction=async function(b){if(b.dataset.configuration==='material-catalog'){await openMaterialCatalog(true);return true;}return mcPreviousConfiguration(b);};
document.addEventListener('input',e=>{if(e.target.dataset.mcField){mcReadField(e.target);return;}if(e.target.id==='mc-search'){mc().query=e.target.value;document.getElementById('mc-list').innerHTML=mcList();}});
document.addEventListener('change',async e=>{
 if(e.target.id!=='mc-version')return;
 await mcAction({dataset:{mcSelect:e.target.value}});
 mcRevealSelection();
 app.querySelector('#mc-version')?.focus({preventScroll:true});
});
document.addEventListener('change',e=>{if(e.target.id==='mc-filter'){mc().filter=e.target.value;document.getElementById('mc-list').innerHTML=mcList();}if(e.target.dataset.mcField&&e.target.tagName==='SELECT'){mcReadField(e.target);render();}});
window.addEventListener('beforeunload',e=>{if(mc().draft&&mc().dirty){e.preventDefault();e.returnValue='';}});
