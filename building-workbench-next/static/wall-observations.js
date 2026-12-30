'use strict';
const wallMetrics={outside:'外表面温度',inside:'内表面温度',inward:'内表面导热流密度',air:'所属房间室温'};

function probeLayers(wall){
 const materials=S.record.factors.materials,app=materials.applications.find(a=>a.target_ids.includes(wall)&&materials.definitions.some(d=>d.id===a.material_id&&d.model==='layer_stack_v1'));
 if(!app)return {layers:[]};
 const def=materials.definitions.find(d=>d.id===app.material_id);
 return {app,layers:def.layers.map((layer,i)=>({index:i+1,row:stackSource(layer)}))};
}
function probeExecutionDraft(){
 const m=typeof inputFlowWindow!=='undefined'?inputFlowWindow?.model:null;
 return m&&typeof ThermalFlow!=='undefined'?ThermalFlow.probeExecution(m):S.record.execution;
}
function probeSettings(){
 const ex=probeExecutionDraft();
 return {config:ex.wall_observations||{frequency:'Hourly',points:[]},layers:ex.stack_response||[]};
}
function configuredWalls(){
 const {config,layers}=probeSettings();
 return [...new Set([...config.points,...layers].map(p=>p.wall))];
}
function probeSurfaces(geometry){
 return [...(geometry?.walls||[]).filter(w=>w.exterior),...(geometry?.roofs||[])];
}
function probeSurfacePicker(ui){
 const g=ui.geometry,exterior=g.walls.filter(w=>w.exterior),roofs=g.roofs||[];
 const roof=roofs.some(r=>r.id===ui.wall),items=roof?roofs:exterior;
 if(!items.length)return '';
 const kinds=[...(exterior.length?[['Wall','外墙']]:[]),...(roofs.length?[['Roof','屋面']]:[])];
 return '<label>构件 <select data-probe-kind>'+options(kinds,roof?'Roof':'Wall')+'</select></label>'+
   '<label>'+(roof?'屋面':'外墙')+'与相邻热区 <select data-wall-target>'+options(items.map(w=>[w.id,w.id+' · '+w.zone]),ui.wall)+'</select></label>'+
   (g.floors?.length?'<button type="button" data-wall-map>'+(roof?'从平面图选屋面':'从平面图选墙')+'</button>':'');
}
function wallProbeRows(ui){
 const {config,layers}=probeSettings();
 const roofs=new Set((ui.geometry?.roofs||[]).map(s=>s.id));
 const surfaces=new Set(probeSurfaces(ui.geometry).map(s=>s.id));
 return configuredWalls().map(w=>{
   const point=config.points.find(p=>p.wall===w),installed=probeLayers(w).layers;
   const titles=layers.filter(p=>p.wall===w).map(p=>{
     const layer=installed.find(l=>l.index===p.layer&&l.row?.sha256===p.sha256);
     return layer?layer.row.name+' 两侧温度':'第 '+p.layer+' 层（铺设或版本已变）';
   });
   const fields=(point?.fields||[]).map(f=>wallMetrics[f]);
   const known=surfaces.has(w),kind=!known?'':roofs.has(w)?'屋面 ':'外墙 ';
   const state=!known?' disabled':ui.wall===w?' aria-current="true"':'';
   return '<li><button type="button" data-probe-view="'+esc(w)+'"'+state+'>'+kind+esc(w)+'</button>'+
     '<div class="probe-metrics">'+[...fields,...titles].map(name=>'<span>'+esc(name)+'</span>').join('')+'</div>'+
     (readonly()?'':'<button type="button" data-wall-remove="'+esc(w)+'" aria-label="移除 '+esc(w)+' 的测点">移除</button>')+'</li>';
 }).join('');
}
function fixedTools(ui){
 if(readonly()||!ui.wall)return '';
 return '<div class="tp-fixed-tools"><b>'+esc(ui.wall)+' · 固定测点</b><span><button type="button" data-probe-fields="all">全选这 4 项</button>'+
  '<button type="button" data-probe-fields="none">清空这 4 项</button></span></div>';
}
function wallCrossSection(ui){
 const {config,layers:selected}=probeSettings(),wall=ui.wall,entry=probeSurfaces(ui.geometry).find(w=>w.id===wall);
 if(!entry)return '<p>此建筑没有已识别的室外墙面或屋面。</p>';
 const point=config.points.find(p=>p.wall===wall),{app,layers}=probeLayers(wall),lock=readonly()?' disabled':'';
 const field=f=>'<label><input type="checkbox" data-wall-field="'+f+'"'+(point?.fields.includes(f)?' checked':'')+lock+'> '+wallMetrics[f]+'</label>';
 const part=(type,name,content)=>'<div class="probe-part '+type+'"><strong>'+esc(name)+'</strong>'+content+'</div>';
 if(entry.type==='Roof')return '<div class="probe-direction">室外 → 屋面 → '+esc(entry.zone)+'</div><div class="probe-section">'+
   part('probe-surface','外表面',field('outside'))+part('probe-surface','屋面内表面',field('inside')+field('inward'))+
   part('probe-room',entry.zone,field('air'))+'</div><small class="muted">内表面导热流密度以传向相邻热区为正，单位 W/m²。</small>';
 const material=layers.map(({index,row})=>row&&row.content.model!=='optical_surface_v1'?
   part('probe-layer','第 '+index+' 层 · '+row.name,'<label><input type="checkbox" data-probe-layer="'+index+'"'+(selected.some(p=>p.wall===wall&&p.layer===index&&p.sha256===row.sha256)?' checked':'')+lock+'> 两侧温度</label>'):
   part('probe-base',row?.name||'未核对材料','<small>'+(row?'表面涂层':'请核对版本')+'</small>')).join('');
 const base=label=>part('probe-base',label,'');
 const middle=app?.position==='interior'?base('原墙构造')+material:app?.position==='between'?
   base('原构造至第 '+app.after_layer+' 层')+material+base('其余原构造'):material+base(app?'原墙构造':'墙体构造');
 return '<div class="probe-direction">室外 → 室内</div><div class="probe-section" aria-label="从室外到室内的测点位置">'+
   part('probe-surface','外表面',field('outside'))+middle+
   part('probe-surface','内表面',field('inside')+field('inward'))+
   part('probe-room',entry.zone||'所属房间',field('air'))+'</div>'+
   (layers.length?'<small class="muted">实体层的两侧温度按求解步保存，生成模型时核对有限差分节点。</small>':'');
}
function probeTiming(ui){
 const {config,layers}=probeSettings(),points=config.points,frequency=points.length?config.frequency:ui.frequency||config.frequency;
 const days=stackDates(S.record.factors.scope.period).length;
 const step=typeof ThermalFlow!=='undefined'&&typeof inputFlowWindow!=='undefined'?ThermalFlow.stepMinutes(inputFlowWindow?.model):S.record.numerics.step_minutes;
 const zones=new Map(probeSurfaces(ui.geometry).map(w=>[w.id,w.zone]));
 const count=new Set(points.flatMap(p=>p.fields.map(f=>f+'|'+(f==='air'?(zones.get(p.wall)||p.zone||p.wall):p.wall)))).size;
 const hasBoth=points.some(p=>layers.some(l=>l.wall===p.wall));
 const perSurface=days*1440/(frequency==='Hourly'?60:step),perLayer=days*1440/step;
 const timing='<label>表面与房间 · 统一保存频率 <select data-wall-frequency'+(readonly()?' disabled':'')+'>'+options([['Hourly','逐时'],...(days<=31||frequency==='Timestep'?[['Timestep','每 '+step+' 分钟（求解步长）']]:[])],frequency)+'</select></label>';
 const quantities=[...(count?['表面与房间 '+count+' 条，每条 '+perSurface.toLocaleString()+' 个读数']:[]),...(layers.length?['层两侧温度 '+(2*layers.length)+' 条，每条 '+perLayer.toLocaleString()+' 个读数']:[])];
 return '<div class="probe-timing">'+timing+(layers.length?'<span>材料层 · 每 '+step+' 分钟</span>':'')+'</div>'+
   (days>31&&frequency==='Timestep'?'<p class="warning">逐步表面测点最多支持连续 31 天，请改为逐时或缩短时段。</p>':'')+
   (hasBoth&&frequency==='Hourly'&&step<60?'<p class="probe-hint">看材料切换前后时，层温每 '+step+' 分钟有读数，墙面和房间每小时有读数。'+(days<=31&&!readonly()?'<button data-probe-align>将墙面与房间也设为每 '+step+' 分钟</button>':'逐步对照需在支持逐步保存的短时段选取相同频率。')+'</p>':'')+
   (quantities.length?'<p class="muted">'+quantities.join('。')+'。</p>':'');
}
function wallEditor(m){
 const building=S.record.factors.building.id;
 if(m.wallEditor?.building!==building)m.wallEditor={building,open:false,wall:null};
 const ui=m.wallEditor,walls=configuredWalls(),g=ui.geometry;
 if(g&&!probeSurfaces(g).some(w=>w.id===ui.wall)){
   const available=probeSurfaces(g);
   ui.wall=available.find(w=>walls.includes(w.id))?.id||available[0]?.id;
 }
 const changedBuilding=building!==S.saved.factors.building.id;
 const rows=wallProbeRows(ui);
 return '<details class="well" data-wall-editor'+(ui.open?' open':'')+'><summary>外墙、屋面与材料层测点'+(walls.length?' · '+walls.length+' 个表面':'')+'</summary>'+
   (changedBuilding?'<p>请先保存已选建筑，再读取它的表面。</p>':g?'<div class="spectral-controls">'+probeSurfacePicker(ui)+'</div>'+fixedTools(ui)+wallCrossSection(ui)+probeTiming(ui):
   '<p>'+esc(ui.error||'正在读取外墙、屋面与热区…')+'</p>'+(ui.error?'<button data-wall-load>重新读取</button>':''))+
   (rows?'<section class="probe-selection" aria-label="已选测点"><h4>已选测点 <span>'+walls.length+' 个表面</span></h4>'+
     '<ul class="probe-configured">'+rows+'</ul></section>':'')+
   (g&&walls.length&&!changedBuilding?'<button data-probe-transfer>将测点用于对照方案…</button>':'')+
   (ui.message?'<p role="status">'+esc(ui.message)+'</p>':'')+'</details>';
}
async function loadProbeGeometry(m){
 const ui=m.wallEditor;
 if(ui.geometry||ui.loading||ui.building!==S.saved.factors.building.id)return;
 const selected=configuredWalls();
 ui.loading=true;ui.error='';
 try{
   const g=await ThermalMap.read(m);
   if(m.wallEditor!==ui)return;
   ui.geometry=g;
   const available=probeSurfaces(g);
   if(!available.some(w=>w.id===ui.wall)){
     ui.wall=available.find(w=>selected.includes(w.id))?.id||available[0]?.id;
   }
 }catch(e){ui.error=e.message;}
 finally{ui.loading=false;if(inputFlowWindow?.model===m&&m.wallEditor===ui)renderInputFlow();}
}
document.addEventListener('toggle',e=>{
 if(e.target.matches?.('[data-chart-points]')&&e.target.isConnected&&inputFlowWindow)inputFlowWindow.model.chartPointsOpen=e.target.open;
 if(!e.target.matches?.('[data-wall-editor]')||!e.target.isConnected||!inputFlowWindow)return;
 const m=inputFlowWindow.model,ui=m.wallEditor;
 ui.open=e.target.open;
 inputFlowDialog().querySelector('.rec-edit')?.setAttribute('aria-expanded',String(ui.open));
 if(ui.open&&!ui.error)void loadProbeGeometry(m);
},true);
function focusChartProbe(dialog,ui){
 if(!ui?.jumpTarget)return;
 const editor=dialog.querySelector('[data-wall-editor][open]');
 if(!editor)return;
 const selector={wall:'[data-wall-target]',inward:'[data-wall-field="inward"]',frequency:'[data-wall-frequency]',summary:'summary'}[ui.jumpTarget];
 const field=editor.querySelector(selector)||editor.querySelector('[data-wall-load]')||editor.querySelector('summary');
 field.scrollIntoView({block:'center'});
 field.focus({preventScroll:true});
 if(ui.geometry||ui.error||ui.jumpTarget==='summary')delete ui.jumpTarget;
}
function updateProbe(m,field,value,checked){
 if(readonly())return;
 const ui=m.wallEditor,{config,layers}=probeSettings(),wall=ui.wall,ex={...probeExecutionDraft()};
 if(config.points.length&&config.building_id!==ui.building&&field!=='remove')throw Error('请先移除上一栋建筑的测点。');
 if(field==='frequency'){
   ui.frequency=value;
   if(config.points.length)ex.wall_observations={...config,frequency:value};
 }else if(field==='layer'){
   const row=probeLayers(wall).layers.find(l=>l.index===value)?.row;
   if(!row||row.content.model==='optical_surface_v1')throw Error('请重新核对所选材料层。');
   const keep=layers.filter(p=>p.wall!==wall||p.layer!==value);
   ex.stack_response=checked?[...keep,{wall,layer:value,sha256:row.sha256}]:keep;
 }else if(field==='wall'||field==='fields'){
   const existing=config.points.find(p=>p.wall===wall),fields=new Set(existing?.fields||[]);
   if(field==='fields'){fields.clear();if(value==='all')Object.keys(wallMetrics).forEach(f=>fields.add(f));}
   else if(checked)fields.add(value);else fields.delete(value);
   const points=config.points.filter(p=>p.wall!==wall);
   if(fields.size)points.push({wall,zone:probeSurfaces(ui.geometry).find(w=>w.id===wall).zone,fields:[...fields]});
   ex.wall_observations={building_id:ui.building,frequency:config.points.length?config.frequency:ui.frequency||config.frequency,points};
 }else if(field==='remove'){
   if(ex.wall_observations)ex.wall_observations={...config,points:config.points.filter(p=>p.wall!==value)};
   if(ex.stack_response)ex.stack_response=layers.filter(p=>p.wall!==value);
 }
 const page=inputFlowDialog().querySelector('.input-flow-body'),scroll=page.scrollTop;
 const active=document.activeElement;
 const focus=active?.hasAttribute('data-wall-field')?'[data-wall-field="'+active.dataset.wallField+'"]':
   active?.hasAttribute('data-probe-layer')?'[data-probe-layer="'+active.dataset.probeLayer+'"]':
   active?.hasAttribute('data-rec-probe-rate')?'[data-rec-probe-rate]':
   active?.matches('[data-wall-frequency],[data-probe-align]')?'[data-wall-frequency]':'';
 if(JSON.stringify(ex)!==JSON.stringify(probeExecutionDraft())&&!ThermalFlow.editProbes(m,ex))setPath('execution',ex);
 ui.message='';renderInputFlow();
 const refreshed=inputFlowDialog().querySelector('.input-flow-body');
 if(refreshed){refreshed.scrollTop=scroll;if(focus)refreshed.querySelector(focus)?.focus({preventScroll:true});}
}
document.addEventListener('change',e=>{
 if(!e.target.closest('[data-wall-editor],#input-workflow-dialog [data-rec-probe-rate]')||!inputFlowWindow)return;
 const m=inputFlowWindow.model,ui=m.wallEditor,el=e.target;
 try{
   if(el.hasAttribute('data-probe-kind')){
     const entries=el.value==='Roof'?ui.geometry.roofs:ui.geometry.walls.filter(w=>w.exterior);
     ui.wall=entries.find(w=>configuredWalls().includes(w.id))?.id||entries[0].id;
     ui.message='';renderInputFlow();
   }
   if(el.hasAttribute('data-wall-target')){ui.wall=el.value;ui.message='';renderInputFlow();}
   if(el.hasAttribute('data-wall-field'))updateProbe(m,'wall',el.dataset.wallField,el.checked);
   if(el.hasAttribute('data-probe-layer'))updateProbe(m,'layer',Number(el.dataset.probeLayer),el.checked);
   if(el.matches('[data-wall-frequency],[data-rec-probe-rate]'))updateProbe(m,'frequency',el.value);
 }catch(error){ui.message=error.message;renderInputFlow();}
},true);
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-chart-probe],[data-open-wall-probes],[data-wall-load],[data-wall-map],[data-wall-remove],[data-probe-view],[data-probe-align],[data-probe-transfer],[data-probe-fields]');
 if(!b||b.disabled)return;
 e.preventDefault();e.stopImmediatePropagation();
 if(b.hasAttribute('data-open-wall-probes')){
   closeConditionViewer();const m=openInputFlow(false);
   inputFlowWindow.detail=false;m.showInspection=false;
   if(m.recordingTier==='full')m.recordingTier=null;
   renderInputFlow();
   m.wallEditor.open=true;renderInputFlow();document.querySelector('[data-wall-editor]')?.scrollIntoView({block:'center'});return;
 }
 const m=inputFlowWindow?.model;if(!m)return;
 const ui=m.wallEditor;
 if(b.hasAttribute('data-chart-probe')){
   ui.open=true;ui.jumpTarget=b.dataset.chartProbe;renderInputFlow();return;
 }
 if(b.hasAttribute('data-wall-load'))void loadProbeGeometry(m);
 if(b.hasAttribute('data-probe-view')){ui.wall=b.dataset.probeView;ui.message='';renderInputFlow();}
 if(b.hasAttribute('data-wall-map')){
   const kind=ui.geometry.roofs?.some(row=>row.id===ui.wall)?'roof':'wall';
   ThermalMap.open(m,{scope:'point',kind,trigger:b,chosen:[ui.wall],onApply:([wall])=>{
      if(inputFlowWindow?.model===m&&m.wallEditor===ui&&wall){ui.wall=wall;ui.message='';ui.jumpTarget='wall';renderInputFlow();}
   }});
   return;
 }
 try{
   if(b.hasAttribute('data-probe-fields'))updateProbe(m,'fields',b.dataset.probeFields);
   if(b.hasAttribute('data-wall-remove'))updateProbe(m,'remove',b.dataset.wallRemove);
   if(b.hasAttribute('data-probe-align'))updateProbe(m,'frequency','Timestep');
   if(b.hasAttribute('data-probe-transfer'))openProbeTransfer(m);
 }catch(error){ui.message=error.message;renderInputFlow();}
},true);
