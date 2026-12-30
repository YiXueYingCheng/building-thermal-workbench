/* Input preparation stays with its saved version; closing a reader never submits a run. */
const inputFlowJobs=new Map();
function inputProgressMarkup(m){
 const j=m.job;if(!j)return m.pending?'<p>准备中；首个算例完成后显示实测估时。</p>':'';
 const seconds=n=>n<60?Math.ceil(n)+' 秒':Math.ceil(n/60)+' 分钟';
 if(j.state==='ready'&&j.kind==='prepare'&&j.result?.reuse_review){
  const r=j.result.reuse_review;
  return `<p>已核对 ${Number(r.requested)} 份输入 · 已确认温控 ${Number(r.reused)} 份可复用 · 其余 ${Number(r.pending)} 份继续核对</p>`;
 }
 const eta=j.remaining_range_seconds;
 return `<p>${esc(j.stage)} · ${j.completed||0} / ${j.total} 算例${j.city?' · '+esc(j.city):''}</p><progress max="${j.total||1}" value="${j.completed||0}" aria-label="输入准备进度"></progress><p>已用 ${seconds(j.elapsed_seconds||0)}${j.state==='running'&&eta?' · 预计剩余 '+seconds(eta[0])+'—'+seconds(eta[1])+'（按已完成算例估算，包含波动）':j.state==='running'?' · 首个算例完成后估算剩余时间':''}${j.resumed?' · 已核对续接 '+j.resumed+' 项':''}</p>`;
}
async function pollInputPreparation(m,job){
 let polls=0;
 for(;;){const previous=m.job?.id;m.job=job;if(previous!==job.id&&inputFlowWindow?.model===m)renderInputFlow();const p=inputFlowWindow?.model===m?document.getElementById('input-flow-progress'):null;if(p)p.innerHTML=inputProgressMarkup(m);
  if(!['queued','running'].includes(job.state))break;
  await new Promise(resolve=>setTimeout(resolve,[350,750][polls++]||1500));job=await api('/api/input-preparations/'+job.id);
 }
 if(job.state!=='ready')throw Error(job.error||'输入准备未完成；成功项保留，可重试续接。');
 return job.result;
}
async function recoverInputFlow(m){
 try{
  if(inputFlowWindow?.model!==m||inputFlowWindow.detail)return;
  m.recoveryError='';
  const job=await api('/api/input-preparations/latest?id='+encodeURIComponent(m.id)+'&revision='+m.revision+'&prefer_active=1');
  if(!job||inputFlowWindow?.model!==m||inputFlowWindow.detail)return;
  if(job.kind==='daily'){
   m.observingDaily=true;
   try{await inputFlowTask(m,'这个版本正在准备逐日参考。',async()=>{await pollInputPreparation(m,job);m.message='逐日参考清单已准备好，可从方案的逐日核对入口查看。';});}
   finally{m.observingDaily=false;m.job=null;}
   return true;
  }
  if(!await ThermalFlow.recover(m,job))return;
  if(job.kind==='generate'||m.prepared&&m.prepared.id!==job.result?.id)m.prepared=null;
  if(m.lastRecovered===job.id&&job.state==='ready'){
   if(m.prepared&&m.prepared.id===job.result?.id){m.prepared=job.result;m.job=job;m.message=job.lifecycle?.label||m.message;}
   return;
  }
  m.job=job;
  if(job.kind==='prepare'&&m.generated?.id!==job.bundle_id)m.generated=await api('/api/model-inputs/'+job.bundle_id+'/manifest.json');
  if(['queued','running'].includes(job.state))await inputFlowTask(m,'正在继续读取后台输入准备进度…',async()=>{const result=await pollInputPreparation(m,job);if(job.kind==='prepare'){m.prepared=result;m.outputContract=result.output_contract;}else m.generated=result;m.message='输入准备完成；尚未提交计算。';});
  else if(job.state==='ready'){if(job.kind==='prepare'){m.prepared=job.result;m.outputContract=job.result.output_contract;}else m.generated=job.result;m.message=job.lifecycle?.label||'已恢复本版本的输入记录；提交与结果状态见方案流程。';}
  else m.error=job.error||'上次输入准备未完成；完成项保留，可重试续接。';
  if(job.state==='ready'||m.job?.state==='ready')m.lastRecovered=job.id;
  renderInputFlow();
  return ['queued','running'].includes(job.state);
 }catch(e){m.recoveryError=e.message;renderInputFlow();return true;}
}
let inputFlowWindow=null;
const inputFlowInspectionMarkup=inputInspectionView;
planningPanel=()=>'';
inputInspectionView=()=>'';
function inputFlowIdentity(){return JSON.stringify([S.saved.id,S.saved.revision]);}
function inputFlowState(design=null){
 // The comparison reader follows the saved scope. It does not offer the
 // per-run switch and must not inherit a pending change from the editor.
 const key=inputFlowIdentity(),slot=design?'design|'+key:key;
 let m=inputFlowJobs.get(slot);
 if(!m){m={key,id:S.saved.id,revision:S.saved.revision,name:S.saved.name,preview:null,previewKey:null,generated:S.dirty||design?null:S.generated,inspection:null,prepared:null,pending:false,error:'',message:''};inputFlowJobs.set(slot,m);}
 return m;
}
function inputFlowCurrent(m){return m.key===inputFlowIdentity()&&S.view===(inputFlowWindow?.model===m?inputFlowWindow.originView:'editor');}
function chooseSolverStep(m,step){
 if(readonly()||m.pending||m.recovering||m.thermo?.saving||!ThermalFlow.supportedSteps.includes(step))return;
 if(ThermalFlow.active(m))ThermalFlow.chooseStep(m,step);
 else if(step!==S.record.numerics.step_minutes){
  // Legacy templates without a thermal editor use their own version flow.
  setPath('numerics.step_minutes',step);
  configurationPathChanged('numerics.step_minutes');
  render();
 }
 inputFlowDialog().querySelector('[data-flow-step]')?.focus({preventScroll:true});
}
function solverStepPanel(m,full){
 const s=recordScope(m),saved=S.saved.numerics.step_minutes,delta=s.step!==saved;
 const combined=ThermalFlow.active(m);
 const locked=m.pending||m.recovering||m.thermo?.saving||combined&&(S.dirty||!m.thermo?.draft);
 const options=ThermalFlow.supportedSteps.map(x=>[x,x+' 分钟']);
 const extras=(!S.record.factors.condition.controls?.length?materialControlSummary(S.record,S.dirty):'')+ordinaryTimeBasis();
 const count=Number.isSafeInteger(s.steps)&&s.steps>0?' · '+s.steps.toLocaleString('zh-CN')+' 步 / 算例':'';
 const more=S.record.provenance.adapter==='ordinary_building_v1'?'时段与预热说明':'方案说明';
 const help=full?(combined?'全量记录沿用原批次。调整步长会切到自定义记录。':'全量记录沿用所选原批次的步长。'):'保存频率在下方单独设置';
 return `<section class="flow-solver" aria-label="计算时段与求解步长">
 <div class="flow-solver-bar">
 <div class="flow-step-field">
 <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/></svg>
 ${select('求解步长','numerics.step_minutes',options,s.step,'data-flow-step aria-describedby="flow-step-help"'+(locked?' disabled':''))}
 </div>
 <div class="flow-solver-span">${esc(periodLabel(s.period))}${count}</div>
 <span id="flow-step-help">${help}</span>
 ${extras?`<button type="button" class="flow-time-toggle" data-input-flow="timing" aria-controls="flow-time-info" aria-expanded="false">${more}</button>`:''}</div>
 ${delta?`<div class="flow-step-change" role="status"><span>步长从 ${saved} 分钟改为 ${s.step} 分钟。${combined&&!S.dirty?'可继续调整温控和固定测点，核对后一起保存为一个新版本。':'请返回方案保存后继续。'}</span>
 <button type="button" data-input-flow="undo-step"${locked?' disabled':''}>撤销步长修改</button></div>`:''}
 ${extras?`<div id="flow-time-info" class="input-flow-settings" hidden>${extras}</div>`:''}
 ${ThermalFlow.arrangementPanel(m)}
 </section>`;
}
function toggleFlowTime(d,show){
 const info=d.querySelector('#flow-time-info'),trigger=d.querySelector('[data-input-flow="timing"]');
 if(!info||!trigger)return;
 info.hidden=!show;
 trigger.setAttribute('aria-expanded',String(show));
}
function inputFlowDialog(){
 let d=document.getElementById('input-workflow-dialog');if(d)return d;
 d=document.createElement('dialog');d.id='input-workflow-dialog';d.setAttribute('aria-labelledby','input-workflow-title');document.body.append(d);
 d.addEventListener('cancel',e=>{e.preventDefault();closeInputFlow();});
 d.addEventListener('change',e=>{
  if(!e.target.hasAttribute('data-flow-step')||!inputFlowWindow)return;
  e.stopPropagation();chooseSolverStep(inputFlowWindow.model,Number(e.target.value));
 });
 d.addEventListener('click',e=>{const b=e.target.closest('button');if(!b||b.hasAttribute('data-historical-budget'))return;e.stopPropagation();if(b.disabled)return;void inputFlowButton(b).catch(x=>{const m=inputFlowWindow?.model;if(m){m.error=x.message;renderInputFlow();}});});
 return d;
}
function closeInputFlow(returnToOrigin=true){
 const v=inputFlowWindow;if(!v)return;
 ThermalMap.dismiss();
 const dialog=inputFlowDialog();rememberInputFlowPlace(dialog);dialog.flowPlace=null;
 inputFlowWindow=null;inputFlowDialog().close();S.planningOpen=false;
 if(!returnToOrigin)return;
 if(v.regionButton?.isConnected){v.regionButton.focus({preventScroll:true});return;}
 if(v.question){v.question.designDialog.close();return;}
 if(v.design){resumeCalculationDesign(v.design);return;}
 if(v.originView==='editor'&&S.dirty)render();
 requestAnimationFrame(()=>{scrollTo({top:v.y,behavior:'instant'});document.querySelector('[data-action="preview"]')?.focus({preventScroll:true});});
}
function openInputFlow(autoPreview=true,design=null,question=null,regionButton=null){
 const m=inputFlowState(design||inputFlowWindow?.design);if(!inputFlowWindow)inputFlowWindow={model:m,y:scrollY,detail:!S.dirty&&!!m.showInspection,originView:S.view,design,question,regionButton};else inputFlowWindow.model=m;
 S.planningOpen=true;
 if(!S.dirty){
  if(S.planActivity)recordingLoad(m);
  else void refreshFlowHistory(m);
 }
 renderInputFlow();
 if(inputFlowWindow?.detail&&m.inspection)return m;
 if(!m.recovering){
  const priorWork=m.work;
  m.recovering=true;renderInputFlow();
  m.recovery=(async()=>{
   if(priorWork)await priorWork;
   const busy=await recoverInputFlow(m);
   if(m.thermo?.loading)await m.thermo.wait;
   return busy;
  })().finally(()=>{m.recovering=false;renderInputFlow();if(inputFlowWindow?.model===m&&autoPreview&&!m.recoveryError&&!m.generated&&!m.pending&&!ThermalFlow.edits(m)&&!inputFlowPreview(m))void readInputFlowPreview(m);});
 }
 return m;
}
async function refreshFlowHistory(m){
 await loadPlanActivity();
 if(inputFlowWindow?.model!==m||!inputFlowCurrent(m))return;
 recordingLoad(m);
 refreshRecording(m);
}
async function inputFlowTask(m,message,work){
 if(m.pending)return;
 m.pending=true;m.error='';m.message=message;renderInputFlow();
 m.work=Promise.resolve().then(work).catch(e=>{m.error=e.message;m.message='操作未完成，可重试；没有提交计算。';});
 try{await m.work;}
 finally{m.work=null;m.pending=false;renderInputFlow();if(inputFlowCurrent(m))void refreshFlowHistory(m);}
}
function inputFlowPreview(m){
 const key=ThermalFlow.previewKey(m);
 return key===m.previewKey?m.preview:m.previews?.get(key);
}
async function readInputFlowPreview(m){
 if(ThermalFlow.edits(m))return;
 const key=ThermalFlow.previewKey(m),payload=copy({id:S.id,revision:S.saved.revision,changes:changes(),...ThermalFlow.arrangement(m)});
 await inputFlowTask(m,'正在核对本版本的地点与计算设置…',async()=>{
  const p=await api('/api/preview',payload);
  m.previews??=new Map();
  m.previews.set(key,p);
  if(m.previews.size>2)m.previews.delete(m.previews.keys().next().value);
  m.preview=p;m.previewKey=key;
  m.message=p.generation?.supported?'算例范围已核对，可生成并检查模型输入。':'请按核对提示完善方案。';
 });
}
async function generateInputFlow(m){
 if(S.dirty)throw Error('请先返回方案并保存版本，再生成输入。');
 if(!ThermalFlow.ready(m)){renderInputFlow();return;}
 const payload={id:m.id,revision:m.revision,kind:'generate',thermal:ThermalFlow.request(m),...ThermalFlow.arrangement(m)};
 await inputFlowTask(m,'正在生成并核对模型输入…可以关闭窗口，稍后从“计算安排”回来查看。',async()=>{
  const job=await api('/api/input-preparations',payload);
  m.generated=await pollInputPreparation(m,job);m.lastRecovered=job.id;m.inspection=null;m.prepared=null;m.showInspection=false;m.caseReading=null;
  m.message=m.generated.reused?'已核对并复用本版本输入；没有启动计算。':'模型输入已保存；没有启动计算。';
  if(inputFlowCurrent(m)&&!S.dirty)S.generated=m.generated;
 });
}
async function inspectInputFlow(m,id){
 await inputFlowTask(m,'正在读取已保存输入与差异…',async()=>{
  const d=await api('/api/input-inspection/'+encodeURIComponent(id));
  m.inspection=d;
  // Inspecting an older bundle is read-only. Do not redirect the current
  // arrangement to another combination, step, or output contract.
  if(d.record.id===m.id&&d.record.revision===m.revision&&inputFlowWindow?.model===m&&!inputFlowWindow.detail&&
     ThermalFlow.matchesManifest(m,d.manifest)){
   if(m.generated?.id!==d.manifest.id){m.prepared=null;m.job=null;m.lastRecovered=null;}
   m.generated={...d.manifest,exact_matches:d.manifest.cases.filter(x=>x.exact_input_match).length};
  }
  m.message='已读取绑定版本的模型与差异。';
  m.showInspection=true;m.caseReading=null;
  if(inputFlowWindow?.model===m){inputFlowWindow.detail=true;S.inputInspectionError='';}
 });
}
async function prepareInputFlow(m,id){
 if(recordScope(m).active==='full')throw Error('全量记录请通过原批次核对，当前未准备普通清单。');
 if(S.dirty)throw Error('请先保存或撤销未保存修改，再准备计算清单。');
 const message=ThermalFlow.runMode(m)==='both'?'正在查可复用的温控结果并准备预算，不提交计算。':'正在核对输入并准备预算清单…本操作不提交计算。';
 let completed=false;
 await inputFlowTask(m,message,async()=>{
  const manifest=m.generated?.id===id?m.generated:await api('/api/model-inputs/'+id+'/manifest.json');
  if(inputFlowWindow?.model!==m||!inputFlowCurrent(m))return;
  if(!ThermalFlow.matchesManifest(m,manifest))throw Error('当前安排与所选输入不一致，请按本次选择重新核对输入。');
  if(m.generated?.id!==id){m.generated=manifest;m.prepared=null;}
  const job=await api('/api/input-preparations',{id:m.id,revision:m.revision,kind:'prepare',bundle_id:id,output_contract:m.outputContract||'monthly_period_v1',...ThermalFlow.arrangement(m)});
  m.prepared=await pollInputPreparation(m,job);m.lastRecovered=job.id;m.outputContract=m.prepared.output_contract;
  completed=true;
  m.message=m.prepared.native_reuse?.reused?'已找到同条件结果，可直接查看。':m.prepared.existing_batch?'已找到本输入的原批次，未重新排队。':'计算清单已准备，下一步查看预算。';
 });
 if(completed&&m.prepared?.reuse_review&&inputFlowWindow?.model===m&&!inputFlowWindow.detail){
  const pane=inputFlowDialog().querySelector('.input-flow-body');
  if(pane)pane.scrollTop=0;
 }
}
async function showInputFlowBudget(m){
 await inputFlowTask(m,'正在读取空间预算与队列…',async()=>{
  const p=m.prepared,[execution,budget]=await Promise.all([api('/api/execution'),readCalculationBudget(p)]);
  // Closing or switching while reading must not navigate the user later.
  if(inputFlowWindow?.model!==m||!inputFlowCurrent(m)||S.dirty){m.message='预算已读取；再次打开后可前往计算队列。';return;}
  const question=inputFlowWindow.question;
  if(question){
   if(!question.source.open||!question.designDialog.open)throw Error('原追问已关闭，请重新核对。');
   if(p.record_id!==m.id||p.revision!==m.revision||budget.id!==p.id||budget.plan_sha256!==p.plan_sha256)throw Error('预算与本格的保存版本不一致，请重新核对。');
   suspendQuestionForBudget(question.source,question.designDialog,p.id,inputFlowDialog());
  }else rememberDesignBudget(inputFlowWindow.design?{...inputFlowWindow.design,reviewId:p.id}:null);
  closeInputFlow(false);S.execution=execution;if(!S.resourcesDirty)S.resourceDraft=copy(execution.resources);showBudgetPage(p,budget);notice(budget.direct_result?'已核对同条件结果，无需重算。':'请核对预算与清单。尚未提交计算。');
 });
}
function rememberInputFlowPlace(d){
 ThermalFlow.rememberPlace(d,inputFlowWindow?.model);
 const page=d.querySelector('.input-flow-body'),place=d.flowPlace;
 if(!page||!place)return;
 place.scroll=page.scrollTop;
 place.advanced=!!page.querySelector('[data-rec-meter][open]');
 place.history=!!page.querySelector('[data-rec-history][open]');
 place.clock=!!page.querySelector('[data-input-flow="timing"][aria-expanded="true"]');
 place.expanded=[...page.querySelectorAll('details[data-stack-plan],details[data-stack-group]')].map(el=>el.open);
}
async function inspectFlowCase(m,index){
 const manifest=m.inspection.manifest,c=manifest.cases[index];
 if(!Number.isInteger(index)||!c)return;
 const key=manifest.id+'|'+index;
 if(m.caseReading?.key===key&&m.caseReading.value){m.caseReading.visible=true;renderInputFlow();return;}
 m.caseReading={key,index,visible:true};
 await inputFlowTask(m,'正在读取所选算例的模型输入…',async()=>{
  m.caseReading.value=c.audit?await api('/api/input-inspection/'+manifest.id+'/cases/'+index):c;
  m.message='已读取所选算例的生成记录。';
 });
 if(inputFlowWindow?.model===m && inputFlowWindow.detail && m.caseReading?.value){
  inputFlowDialog().querySelector('#input-detail')?.scrollIntoView({block:'start'});
 }
}
function renderInputFlow(){
 const v=inputFlowWindow;if(!v)return;const m=v.model;
 if(!inputFlowCurrent(m)){closeInputFlow(false);return;}
 const d=inputFlowDialog();rememberInputFlowPlace(d);d.flowPlace=null;
 if(m.recoveryError){
  d.innerHTML='<header class="viewer-head"><h2 id="input-workflow-title">计算安排与输入核对</h2><button data-input-flow="close">返回</button></header><div class="input-flow-body"><p role="status">准备记录读取失败。'+esc(m.recoveryError)+'</p><button data-input-flow="retry">重试读取进度</button></div>';
  if(!d.open)d.showModal();return;
 }
 if(m.observingDaily){
  d.innerHTML='<header class="viewer-head"><div><p class="muted">'+esc(m.name)+' · v'+esc(m.revision)+'</p><h2 id="input-workflow-title">逐日参考准备进度</h2></div><button data-input-flow="close">返回</button></header><div class="input-flow-body"><p>本版本正在准备逐日参考清单。</p><div id="input-flow-progress" role="status">'+inputProgressMarkup(m)+'</div></div>';
  if(!d.open)d.showModal();return;
 }
 const reading=m.caseReading;
 const placeKey=v.detail?m.inspection?.manifest_sha256+'|'+(reading?.visible?reading.index:'list'):'plan|'+(S.dirty?'draft':m.generated?.id||'preview');
 m.places??=new Map();if(!m.places.has(placeKey))m.places.set(placeKey,{});
 const place=m.places.get(placeKey);
 const p=inputFlowPreview(m),g=!S.dirty?m.generated:null;
 if(p)S.preview=p;if(g)S.generated=g;
 const full=!v.detail&&recordScope(m).active==='full';
 let body='';
 if(v.detail&&m.inspection){
  S.inputInspection=m.inspection;S.inputDetail=reading?.visible&&reading.value?reading.index:null;
  S.inputDetailData=reading?.value?reading:null;
  body=inputFlowInspectionMarkup().replace('<button data-action="close-input-inspection">收起输入核对</button>','<button data-input-flow="back">← 返回输入摘要</button>');
 }
 else{
  const thermal=ThermalFlow.before(m);
  body=v.design?'':solverStepPanel(m,full);
  if(v.design)body='<p class="muted">'+esc(v.design.label)+' · '+esc(periodLabel(S.saved.factors.scope.period))+' · '+esc(S.saved.numerics.step_minutes)+' min</p>';
  const editor=!v.design&&!full?wallEditor(m):'';
  body=(v.design?'':LayerReview.banner(S.saved,true))+body+thermal+ThermalFlow.work(m)+outputResolutionMarkup(m,editor)+ThermalFlow.summary(m);
  if(!S.dirty)body+=stackPlanSummary(S.saved);
  if(S.dirty)body+='<p class="warning">当前有未保存修改，请先返回方案保存版本。已有模型仍属于原保存版本。</p>';
  if(!full&&g){body+=`<section class="input-flow-result"><h3>模型输入已就绪</h3><p>完整输入包含 ${g.case_count} 个算例 · 已保存 v${m.revision} · 尚未由此操作提交计算。</p><p class="muted">下表列出全部输入，变化数以源模型为对照。${m.prepared?.reuse_review?'需实际计算的范围以复用核对后的预算为准。':''}</p>${caseListView('generated')}<button data-input-flow="inspect"${m.pending?' disabled':''}>查看模型差异与实际参数</button><details><summary>来源与完整记录</summary><a href="/api/model-inputs/${esc(g.id)}/manifest.json" target="_blank" rel="noopener">差异与来源清单 ↗</a> · <a href="/api/model-inputs/${esc(g.id)}/record.json" target="_blank" rel="noopener">绑定方案版本 ↗</a><p><button data-input-flow="generate"${m.pending?' disabled':''}>重新核对并生成输入</button></p></details></section>`;}
  else if(!full&&ThermalFlow.pendingPreview(m))body+=ThermalFlow.pendingPreview(m);
  else if(!full&&p){
   const issues=new Set([...(p.errors||[]),...(p.requirements||[]),...(p.generation?.reasons||[])]);
   body+='<h3>待生成的算例</h3>';
   if(p.valid)body+=`<p>${p.selected_sites} 个地点 · ${p.case_count??'待确定'} 个算例。这里只确认将计算什么，尚未生成模型。</p>`;
   body+=[...issues].map(x=>`<p class="warning">${esc(x)}</p>`).join('')+caseListView('preview');
  }
  else if(!full&&!m.pending)body+='<button data-input-flow="preview">核对算例范围</button>';
  if(!full&&!g&&!S.dirty&&S.planActivity?.inputs.length)body+=`<details><summary>本版本已有 ${S.planActivity.inputs.length} 份输入</summary>${S.planActivity.inputs.map(x=>`<button data-inspect-input="${esc(x.id)}"${m.pending?' disabled':''}>读取已有输入 · ${esc(readableTime(x.created))}</button>`).join('')}</details>`;
 }
 const phase=m.prepared||m.job?.kind==='prepare'?3:g||m.job?.kind==='generate'?2:1;
 const next=m.prepared?'budget':g?'prepare':'generate',label={budget:m.prepared?.native_reuse?.reused?'查看复用核对':m.prepared?.existing_batch?'查看已有计算批次':S.boot?.simulation_allowed===false?'查看预算（不计算）':'前往预算与提交',prepare:ThermalFlow.runMode(m)==='both'||(S.boot?.external_reuse&&S.saved?.factors?.building?.definition_status==='checked_energyplus_import')?'查复用并准备预算':'准备计算清单（不计算）',generate:'生成模型输入（不计算）'}[next];
 d.innerHTML=`<header class="viewer-head"><div><p class="muted">${esc(m.name)} · 已保存 v${m.revision}</p><h2 id="input-workflow-title">计算安排与输入核对 ${S.boot?.simulation_allowed===false?'<small class="native-trial-tag">隔离体验 · 不启动计算</small>':''}</h2></div><button data-input-flow="close">返回方案</button></header><div class="input-flow-steps" aria-label="输入准备进度"><span class="${phase===1?'current':''}">1 核对算例</span><span class="${phase===2?'current':''}">2 生成与检查输入</span><span class="${phase===3?'current':''}">3 ${S.boot?.simulation_allowed===false?'核对预算':'预算与提交'}</span></div><div class="input-flow-body">${v.detail&&m.inspection?(m.inspection.record.id===S.saved.id&&m.inspection.record.revision===S.saved.revision?materialControlSummary(S.saved):''):S.record.factors.condition.controls?.length||v.design?materialControlSummary(S.record,S.dirty):''}${body}</div><footer class="viewer-foot input-flow-footer"><div id="input-flow-status" role="status" aria-live="polite" class="${m.error?'warning':m.pending?'input-flow-pending':''}"><strong>${esc(!v.detail&&S.dirty?'修改尚未保存。请先返回方案保存，再核对输入和预算。':full?'核对原件不会启动计算。':m.error||m.message||'生成输入与准备清单均不启动计算。')}</strong><div id="input-flow-progress">${full?'':inputProgressMarkup(m)}</div>${m.pending?'<p>可翻页、关闭后返回；核对不会提交计算。</p>':''}</div><div class="actions">${full?recordingAction(m):v.detail?'<button data-input-flow="back">返回输入摘要</button>':`<button class="primary" data-input-flow="${next}"${m.pending||m.recovering||S.dirty||(!g&&!p?.generation?.supported)?' disabled':''}>${S.dirty?'保存后可继续':label}</button>`}<button data-input-flow="close">返回方案</button></div></footer>`;
 ThermalFlow.connect(d,m,v);
 if(full){
  const steps=d.querySelector('.input-flow-steps');
  steps.setAttribute('aria-label','全量记录核对流程');
  steps.innerHTML='<span class="current">1 选择原例</span><span>2 核对已有记录</span><span>3 查看结果或确认校准</span>';
 }
 if(v.design)d.querySelectorAll('[data-input-flow="close"]').forEach(button=>button.textContent=v.question?'返回原追问':'返回对照设计');
 if(v.regionButton)d.querySelectorAll('[data-input-flow="close"]').forEach(button=>button.textContent='返回地区组方案');
 if(!d.open)d.showModal();d.flowPlace=place;
 const page=d.querySelector('.input-flow-body');
 page.querySelectorAll('details[data-stack-plan],details[data-stack-group]').forEach((el,i)=>{el.open=place.expanded?.[i]||false;});
 if(place.advanced)page.querySelector('[data-rec-meter]')?.setAttribute('open','');
 if(place.history)page.querySelector('[data-rec-history]')?.setAttribute('open','');
 if(place.clock)toggleFlowTime(d,true);
 page.scrollTop=place.scroll||0;
 focusChartProbe(d,m.wallEditor);
}
async function inputFlowButton(b){
 const m=inputFlowWindow?.model;if(!m)return;
 if(b.dataset.thermAction)return ThermalFlow.click(m,b);
 const op=b.dataset.inputFlow;if(op==='close'){closeInputFlow();return;}
 if(op==='timing'){toggleFlowTime(inputFlowDialog(),b.getAttribute('aria-expanded')!=='true');return;}
 if(op==='undo-step'){chooseSolverStep(m,S.saved.numerics.step_minutes);return;}
 if(op==='choose-daily'){selectRecording(m,'custom','timeseries_daily_v1');inputFlowDialog().querySelector('[data-rec-rate]:checked')?.focus();return;}
 if(op==='use-compact'){selectRecording(m,'compact');inputFlowDialog().querySelector('[data-record-tier]:checked')?.focus();return;}
 if(op==='reload-scope'){
  if(!S.planActivity)return refreshFlowHistory(m);
  if(inputFlowWindow?.model===m){recordingLoad(m,true);refreshRecording(m);}
  return;
 }
 if(op==='retry'){if(!m.recovering)openInputFlow();return;}
 if(b.dataset.casePage){await inputReviewAction(b);return;}
 if(m.pending||m.recovering)return;
 if(op==='back'){m.showInspection=false;inputFlowWindow.detail=false;renderInputFlow();return;}
 if(b.dataset.inputDetail!==undefined)return inspectFlowCase(m,Number(b.dataset.inputDetail));
 if(b.dataset.action==='close-input-detail'&&m.caseReading){m.caseReading.visible=false;renderInputFlow();return;}
 if(recordScope(m).active==='full'&&!inputFlowWindow.detail)return;
 if(op==='preview')return readInputFlowPreview(m);
 if(['generate','prepare','budget'].includes(op)&&!ThermalFlow.ready(m))return;
 if(op==='generate')return generateInputFlow(m);
 if(op==='inspect'||b.dataset.inspectInput)return inspectInputFlow(m,b.dataset.inspectInput||m.generated.id);
 if(op==='prepare')return prepareInputFlow(m,m.generated.id);
 if(op==='budget')return showInputFlowBudget(m);
 if(await inputReviewAction(b))renderInputFlow();
}
const inputFlowBeforeAction=action;
action=async function(b){
 const op=b.dataset.action;
 if(op==='save'&&S.dirty){
   const previous=inputFlowJobs.get(inputFlowIdentity());
   const probesChanged=['wall_observations','stack_response'].some(key=>JSON.stringify(S.saved.execution?.[key])!==JSON.stringify(S.record.execution?.[key]));
   const result=await inputFlowBeforeAction(b);
   // Carry only the output choice across this save. Prepared inputs and budgets belong to their original version.
   if(probesChanged&&previous?.outputContract&&S.saved.id===previous.id&&S.saved.revision===previous.revision+1){
     const next=inputFlowState();
     if(!['timeseries_timestep_v1','envelope_probes_v1'].includes(previous.outputContract)||stackDates(S.saved.factors.scope.period).length<=31){next.outputContract=previous.outputContract;next.recordingTier=previous.recordingTier;next.customRate=previous.customRate;}
   }
   return result;
 }
 if(['preview','refresh-planning','generate','prepare-execution'].includes(op)||b.dataset.inspectInput||b.dataset.prepareInput){
  if(['preview','refresh-planning','generate'].includes(op)&&!S.dirty&&regionalOrigin(S.saved)?.daily)return openDailyReference();
  if(op==='generate'||op==='prepare-execution'||b.dataset.prepareInput){
   const last=inputFlowJobs.get(inputFlowIdentity());
   if(last)last.showInspection=false;
  }
  const m=openInputFlow(op==='preview'||op==='refresh-planning');
  if(op==='preview'||op==='refresh-planning'||m.pending)return;
  if(m.recovering&&await m.recovery)return;
  if(inputFlowWindow?.model!==m||m.pending)return;
  if(b.dataset.inspectInput){if(!m.pending)void inspectInputFlow(m,b.dataset.inspectInput);else m.message='正在核对算例，完成后可读取已有输入。';}
  else if(recordScope(m).active==='full')return;
  else if(b.dataset.prepareInput){if(!m.pending)void prepareInputFlow(m,b.dataset.prepareInput);}
  else if(op==='generate'&&!m.pending)void generateInputFlow(m);
  else if(op==='prepare-execution'&&!m.pending&&m.generated)void prepareInputFlow(m,m.generated.id);
  return;
 }
 return inputFlowBeforeAction(b);
};
// Workflow entry buttons use the same focused reader as the scheme header.
workflowDispatch=function(dataset){const b=document.createElement('button');Object.assign(b.dataset,dataset);return action(b);};
const inputFlowBeforeRender=render;
render=function(){inputFlowBeforeRender();renderInputFlow();};
window.addEventListener('beforeunload',e=>{if([...inputFlowJobs.values()].some(m=>m.pending||m.thermo?.saving)){e.preventDefault();e.returnValue='';}});
