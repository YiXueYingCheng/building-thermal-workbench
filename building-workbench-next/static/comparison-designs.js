/* Plan the expected differences first. Actual answers always use two pinned versions. */
// Only explicit, recognisable axis values can produce an exact suggestion.
function designMatches(v,base,axes){
 if(!base||!axes.length||!axes.every(([name,value])=>name&&value))return false;
 const facts=v.design,origin=base.design;
 if(facts.context!==origin.context||facts.material_key!==origin.material_key||!facts.optical_key)return false;
 const fields=new Set();
 for(const [name,value] of axes){
  const field=/^(?:表面)?光学(?:策略|切换|状态)?$/.test(name)?'optical':/^(?:材料)?热阻(?:策略|调节|状态)?$/.test(name)?'thermal':'';
  if(!field||fields.has(field)||facts[field]!==value)return false;
  fields.add(field);
 }
 return ['optical','thermal'].every(field=>fields.has(field)||facts[field+'_key']===origin[field+'_key']);
}
function designPinSummary(v){
 return '<strong>'+esc(v.design.summary)+'</strong><small>'+esc([v.design.material,themeVersion(v.ref),v.status].filter(Boolean).join(' · '))+'</small>';
}
function designPicker(st,trigger,{base,axes,bound,exclude,onPick}){
 const choosingBase=!axes;
 const {dialog,body}=st;
 const previous=document.createDocumentFragment(),scroll=body.scrollTop;
 previous.append(...body.childNodes);
 function back(){
  body.replaceChildren(previous);
  dialog.removeEventListener('cancel',cancel);
  body.scrollTop=scroll;trigger.focus({preventScroll:true});
 }
 function cancel(e){e.preventDefault();back();}
 dialog.addEventListener('cancel',cancel);
 const rows=st.catalog.versions.filter(v=>choosingBase||!base||v.building_key===base.building_key);
 const scopeKey=v=>JSON.stringify([v.building_key,v.places,v.period,v.step,v.mode]);
 const scopeLabel=v=>themeFacts([v])+' · '+({controlled:'温控',natural:'自然室温',both:'两种模式'}[v.mode]||v.mode);
 const scopes=new Map(rows.map(v=>[scopeKey(v),scopeLabel(v)]));
 const matches=rows.filter(v=>!choosingBase&&designMatches(v,base,axes)&&!exclude.has(themeKey(v.ref)));
 const scopeButtons=choosingBase?'<label class="field">建筑与计算范围<select data-scope-choice></select></label>':'';
 body.innerHTML='<button class="design-back" data-picker-back>← 返回设计</button><h3>'+ (choosingBase?'选择起始方案':'选择方案版本')+'</h3><div class="design-picker-head">'+(choosingBase?'':'<h3>'+esc(axes.map(a=>a[1]||a[0]||'待填').join(' · '))+'</h3><p>'+esc(base?scopeLabel(base):'请先选定起始方案')+'</p>')+
 scopeButtons+'<label class="field">查找方案<input type="search" data-search placeholder="工况、原方案名、版本或地点"></label></div><div data-picks></div>';
 const scope=body.querySelector('[data-scope-choice]'),search=body.querySelector('[data-search]'),picks=body.querySelector('[data-picks]');
 if(scope)scope.innerHTML=options([['','请选择计算范围，或直接搜索'],...scopes],base?scopeKey(base):'');
 const searchText=v=>[v.name,v.design.summary,v.design.material,scopeLabel(v),themeVersion(v.ref),v.status,v.note,...v.places].join(' ').toLocaleLowerCase();
 function draw(){
  const query=search.value.trim().toLocaleLowerCase();
  if(choosingBase&&!scope.value&&!query){picks.innerHTML='<p class="muted">选择范围后会列出该范围内的方案。</p>';return;}
  const filtered=rows.filter(v=>(!scope?.value||scopeKey(v)===scope.value)&&(!query||searchText(v).includes(query)));
  const primary=choosingBase?filtered:filtered.filter(v=>matches.includes(v));
  const keys=new Set();
  const latest=primary.slice().sort((a,b)=>Number(b.ref.revision||0)-Number(a.ref.revision||0)).filter(v=>{
   if(keys.has(v.ref.id))return false;
   keys.add(v.ref.id);return true;
  });
  const others=filtered.filter(v=>!latest.includes(v));
  const row=v=>{
   const key=themeKey(v.ref),used=exclude.has(key),selected=key===bound;
   return '<article class="design-pick"><div>'+designPinSummary(v)+'<span data-verbatim>'+esc(v.name)+'</span>'+(!scope?.value&&choosingBase||base&&v.design.context!==base.design.context?'<small>'+esc(scopeLabel(v))+'</small>':'')+'</div><button data-pin="'+esc(key)+'" '+(used?'disabled':'')+'>'+ (used?'其他格已选':selected?'当前选用':'选用')+'</button></article>';
  };
  const list=items=>items.map(row).join('');
  picks.innerHTML='<h3>'+(choosingBase?'可选方案':'符合本格设置')+' · '+latest.length+'</h3>'+
  (latest.length?list(latest):'<p class="muted">'+(choosingBase?'没有符合搜索条件的方案。':'没有找到与起始版本及本格设置完全匹配的方案。可先留空，或手动选择。')+'</p>')+
  (others.length?'<details class="design-others" '+(query?'open':'')+'><summary>'+(choosingBase?'其余保存版本':'手动选择 · 其他工况与历史版本')+' · '+others.length+'</summary>'+list(others)+'</details>':'');
  picks.querySelectorAll('[data-pin]').forEach(b=>b.onclick=()=>{back();onPick(b.dataset.pin);});
 }
 body.querySelector('[data-picker-back]').onclick=back;
 if(scope)scope.onchange=draw;search.oninput=draw;draw();body.scrollTop=0;(scope||search).focus();
}

const designReturnKey='workbench-design-budget-return';
try{
 const last=JSON.parse(sessionStorage.getItem(designReturnKey));
 if(last&&typeof last.id==='string'&&Number.isInteger(last.revision)&&Number.isInteger(last.cell)&&typeof last.reviewId==='string')S.designBudgetReturn=last;
}catch{}
let questionQueueReturn=null;
function rememberDesignBudget(context){
 questionQueueReturn=null;
 S.designBudgetReturn=context;
 try{
  if(context)sessionStorage.setItem(designReturnKey,JSON.stringify(context));
  else sessionStorage.removeItem(designReturnKey);
 }catch{}
}
function resumeCalculationDesign(context){
 rememberDesignBudget(null);
 S.comparePage='overview';S.view='compare';render();
 openComparisonDesign(document.querySelector('[data-design-start]'),context);
}

function suspendQuestionForBudget(source,designDialog,review,childDialog){
 rememberDesignBudget(null);
 const parents=Array.from(document.querySelectorAll('dialog[open]')).filter(d=>![source,designDialog,childDialog].includes(d));
 questionQueueReturn={review,view:S.view,nodes:Array.from(app.childNodes),scroll:window.scrollY,reopen:source.reopenQuestion,dialogs:parents};
 if(childDialog?.open)childDialog.close();
 designDialog.close();source.close();
 for(const parent of parents){parent.remove();parent.removeAttribute('open');}
}

function designQueueBack(){
 if(questionQueueReturn&&(!S.executionReview||S.executionReview.id===questionQueueReturn.review))
  return '<button type="button" data-return-budget-question>返回原追问</button>';
 const origin=S.designBudgetReturn;
 if(!origin||(S.executionReview&&S.executionReview.id!==origin.reviewId))return '';
 return '<button type="button" data-resume-calculation-design>返回对照设计</button>';
}

document.addEventListener('click',event=>{
 if(event.target.closest('[data-return-budget-question]')&&questionQueueReturn){
  event.stopImmediatePropagation();if(S.busy)return;
  const route=questionQueueReturn;questionQueueReturn=null;
  S.executionReview=null;S.calculationBudget=null;S.view=route.view;
  app.replaceChildren(...route.nodes);renderNav();
  if(S.view==='collection-home'||S.view==='research-sets')nav.querySelector('[data-view="compare"]')?.setAttribute('aria-pressed','true');
  syncPageSections();window.scrollTo({top:route.scroll,behavior:'instant'});
  for(const parent of route.dialogs){document.body.append(parent);parent.showModal();}
  route.reopen();return;
 }
 if(!event.target.closest('[data-resume-calculation-design]')||!S.designBudgetReturn)return;
 event.stopImmediatePropagation();resumeCalculationDesign(S.designBudgetReturn);
},true);

// Both the version picker and the results use the saved axes' row-major cell order.
function designCellLayout(axes,content){
 if(axes.length!==2)return content.join('');
 const [rows,cols]=axes;
 const head='<thead><tr><th rowspan="2" class="matrix-row-axis">'+esc(rows.name)+'</th><th scope="colgroup" colspan="2">'+esc(cols.name)+'</th></tr><tr>'+
  cols.values.map(v=>'<th scope="col">'+esc(v)+'</th>').join('')+'</tr></thead>';
 return '<table class="design-matrix" aria-label="'+esc(rows.name+'与'+cols.name+'的四格对照')+'"><colgroup><col></colgroup><colgroup span="2"></colgroup>'+head+
  '<tbody>'+rows.values.map((value,r)=>'<tr><th scope="row">'+esc(value)+'</th>'+cols.values.map((_,c)=>{
   const slot=content[2*r+c];
   return slot?'<td>'+slot+'</td>':'<td class="matrix-skipped">本次未核对</td>';
  }).join('')+'</tr>').join('')+'</tbody></table>';
}

const designReadingPositions=new Map();
const pendingMaterialSiteBudgets=new Map();
const pendingMaterialSiteConfirmations=new Map();

function materialSiteConfirmationQuery(id,revision,site){
 return new URLSearchParams({panel:'material-site-confirmation',design:id,revision,site_id:site});
}

function materialJobLink(job){
 const url='?'+new URLSearchParams({panel:'case',batch:job.batch,index:job.index});
 return '<a data-site-queue-case href="'+esc(url)+'" target="_blank" rel="noopener">查看队列算例</a>';
}
function materialResultButton(obs){
 const d=obs.detail;
 if(!d)return '';
 return '<button type="button" data-material-result="'+esc(JSON.stringify(d))+'">查看核验结果</button>';
}
const scopeMetrics=[['供暖','heating_kWh'],['制冷','cooling_kWh'],['合计','total_kWh']];
function siteScopeEffects(report,rows){
 const counted=new Set();
 return report.axes[0].values.map((material,n)=>{
  const i=2*n,left=rows[i].hit,right=rows[i+1].hit;
  let status='可估计',delta=null,count=0;
  if(!left||!right)status='缺少已核验的配对';
  else if(left.identity===right.identity)status='两格共用 1 份结果';
  else if(report.same_scope||report.cells[i+1].shared!==undefined||report.cells[i].input===report.cells[i+1].input)
   status='两格冻结范围相同';
  else{
   delta=scopeMetrics.map(([,key])=>left.loads[key]-right.loads[key]);
   const pair=JSON.stringify([left.identity,right.identity].sort());
   if(!counted.has(pair)){count=1;counted.add(pair);}
  }
  return {i,material,left,right,status,delta,count};
 });
}
function siteScopeDifferences(report,effects){
 const rows=effects.map(e=>{
  const values=e.delta?scopeMetrics.map(([label,key])=>
   '<td data-metric="'+label+'">'+demandChange(e.right.loads[key],e.left.loads[key],3)+'</td>').join(''):
   '<td colspan="3">'+esc(e.status)+(e.left&&e.right?'，无法估计范围效应。':'。')+'</td>';
  return '<tr><th scope="row">'+esc(e.material)+'</th>'+values+'</tr>';
 }).join('');
 const scopes=report.axes[1].values.map((name,i)=>esc(name)+'（'+report.wall_sets[i].length+' 面）');
 return '<table class="matrix-differences" data-scope-differences><caption><strong>铺设范围差值</strong> · '+
  scopes[0]+' 减 '+scopes[1]+'，显热需求 / kWh</caption><thead><tr><th scope="col">材料版本</th>'+
  scopeMetrics.map(([label])=>'<th scope="col">'+label+'</th>').join('')+'</tr></thead><tbody>'+rows+'</tbody></table>';
}
function exportScopeEffects(design,site,city,period,report,effects){
 const headings=['设计编号','设计版本','地点编号','地点','时段（月-日）','步长 / min','材料版本','范围 A','范围 B','判定','计入有效范围对照数',
  ...scopeMetrics.map(([label])=>label+'差值 A−B / kWh')];
 for(const side of ['A','B'])headings.push(side+' 范围墙面数',side+' 来源',side+' 算例序号（从 0 起）',side+' 结果标识');
 const data=effects.map(e=>{
  const missing=e.left&&e.right?'不适用':'';
  const row=[design.id,design.revision,site,city,period.slice(0,2).join('-')+' 至 '+period.slice(2).join('-'),report.step,e.material,
   ...report.axes[1].values,e.status,e.count,...(e.delta||scopeMetrics.map(()=>missing))];
  for(const [col,hit] of [e.left,e.right].entries())row.push(report.wall_sets[col].length,hit?.source||'',hit?.detail?.index??'',hit?.identity||'');
  return row;
 });
 downloadResultCsv(city+'-铺设范围差值.csv',[headings,...data]);
}
function siteScopeConclusion(report,rows,period,counts,effects){
 if(report.same_scope){
  return '<p class="sc-message">两种范围覆盖同一组 '+esc(report.wall_sets[0].length)+' 面外墙，无法单独判断铺设范围的影响。</p>';
 }
 const materialRows=effects.filter(e=>e.delta).map(e=>e.i);
 if(!materialRows.length){
  const {budgets,queued,todo,blocked}=counts;
  const lines=[budgets&&budgets+' 项预算待提交',queued&&queued+' 项已登记队列',todo&&todo+' 项待准备算例',blocked&&blocked+' 项待核对'].filter(Boolean);
  return '<p class="sc-message">'+esc(lines.join('，')||'还需同一地点、两种铺设范围的核验结果。')+'</p>';
 }
 const lines=materialRows.map(i=>{
  const a=rows[i].hit.loads,b=rows[i+1].hit.loads,c=a.cooling_kWh-b.cooling_kWh,h=a.heating_kWh-b.heating_kWh;
  const cooling=Math.abs(c)>=Math.abs(h),v=cooling?c:h,w=cooling?h:c;
  const label=cooling?'制冷':'供暖',other=cooling?'供暖':'制冷';
  const span=period[0]===period[2]&&period[3]>=period[1]?period[3]-period[1]+1:null;
  const time=span===3?'三天':span?span+' 天':'该时段';
  const material=report.axes[0].values[i/2];
  const intro='<span class="sc-sentence">'+esc(material)+' 铺满 '+report.wall_sets[0].length+' 面外墙，比只铺 '+report.wall_sets[1].length+' 面空调房外墙</span>';
  if(c===0&&h===0)return '<p>'+intro+time+'供暖与制冷需求均持平。</p>';
  const amount=Math.abs(v)<.001?'不足 0.001':format(Math.abs(v),3);
  const bothZero=a[cooling?'heating_kWh':'cooling_kWh']===0&&b[cooling?'heating_kWh':'cooling_kWh']===0;
  const support=bothZero?'<span class="sc-support">两种铺法的'+other+'需求均为 <span class="sc-unit">0 kWh</span>，合计需求也<span class="sc-unit">'+demandChange(b.total_kWh,a.total_kWh,3)+' kWh</span>。</span>':'';
  return '<p>'+intro+'<span class="sc-clause">'+time+label+'需求'+(v<0?'减少':'增加')+
   ' <strong class="sc-delta">'+amount+' <small>kWh</small></strong>'+(bothZero?'':'，')+(bothZero?'':other+(w===0?'持平':demandChange(0,w,3)+' kWh'))+'。</span>'+support+'</p>';
 });
 return '<div class="sc-conclusion">'+lines.join('')+'</div>';
}

function siteScopeTable(report,rows,metric,expanded){
 const metrics={cooling:'制冷需求',heating:'供暖需求',total:'合计显热需求'};
 const headers=report.axes[1].values.map((label,i)=>'<th scope="col">'+esc(label)+'<small>'+report.wall_sets[i].length+' 面</small></th>').join('');
 const tableRows=[0,2].map(i=>{
  const left=rows[i],right=rows[i+1],other=report.cells[i+1];
  const same=other.shared===i&&left.pin&&right.pin&&themeKey(left.pin)===themeKey(right.pin)&&
   report.cells[i].input===other.input&&left.state===right.state&&left.hit?.identity===right.hit?.identity&&left.hit?.source===right.hit?.source&&left.job?.batch===right.job?.batch;
  const cells=(same?[i]:[i,i+1]).map(j=>{
   const x=rows[j],hit=x.hit,original=report.other_material==='original'&&j>=2;
   const source=[x.name&&x.pin?x.name+' · '+themeVersion(x.pin):'',hit?.source,x.review,...x.issues].filter(Boolean);
   const value=hit?'<div class="sc-value">'+format(hit.loads[metric+'_kWh'],3)+' <small>kWh</small></div>':
    '<strong class="sc-status">'+esc(x.state)+'</strong>';
   const share=same?'<small class="sc-share">'+(original?'原墙无附加材料，':'')+'两格共用'+(hit?'同一份结果':'同一个算例')+'</small>':'';
   const action=hit?materialResultButton(hit):x.job?materialJobLink(x.job):x.review?'<button type="button" class="sc-next" data-sc-budget>核对地点预算</button>':x.state==='缺该地点的核验结果'?'<button type="button" class="sc-next" data-sc-show-missing>查看待准备算例</button>':'';
   const details=source.length?'<details data-sc-source="'+j+'"'+(expanded.has(j)?' open':'')+'><summary>来源</summary>'+source.map(t=>'<p>'+esc(t)+'</p>').join('')+'</details>':'';
   return '<td'+(same?' colspan="2"':'')+' class="'+(hit?'sc-done':'sc-todo')+'" data-site-cell="'+j+'">'+
    '<div class="sc-body">'+value+share+'<div class="sc-actions">'+action+details+'</div></div></td>';
  }).join('');
  return '<tr><th scope="row">'+esc(report.axes[0].values[i/2])+'</th>'+cells+'</tr>';
 }).join('');
 const options=Object.entries(metrics).map(([k,v])=>'<option value="'+k+'"'+(k===metric?' selected':'')+'>'+v+'</option>').join('');
 return '<div class="sc-table-head"><h4>材料版本 × 铺设范围</h4><select aria-label="矩阵显示指标" data-sc-metric>'+options+'</select></div>'+
  '<table class="sc-matrix" aria-label="各材料和铺设范围的'+esc(metrics[metric])+'"><colgroup><col class="sc-row-label"><col><col></colgroup>'+
  '<thead><tr><th scope="col">材料版本</th>'+headers+'</tr></thead><tbody>'+tableRows+'</tbody></table>';
}
function materialOverviewMatrix(report,slots,joined){
 const headers=report.axes[1].values.map((label,i)=>'<th scope="col">'+esc(label)+'<small>'+report.wall_sets[i].length+' 面</small></th>').join('');
 const rows=report.axes[0].values.map((label,row)=>{
  const i=row*2;
  const content=joined.has(i)?'<td colspan="2">'+slots[i]+'</td>':'<td>'+slots[i]+'</td><td>'+slots[i+1]+'</td>';
  return '<tr><th scope="row">'+esc(label)+'</th>'+content+'</tr>';
 });
 return '<table class="sc-matrix sc-overview-matrix" aria-label="材料版本与铺设范围的四格对照"><colgroup><col class="sc-row-label"><col><col></colgroup><thead><tr><th scope="col">材料版本</th>'+headers+'</tr></thead><tbody>'+rows.join('')+'</tbody></table>';
}
function materialContrastSummary(report,rows){
 const [first,second]=report.axes[0].values;
 const entries=[];
 for(let i=0;i<(report.same_scope?1:2);i++){
  const a=rows[i].hit,b=rows[i+2].hit;
  if(!a||!b)continue;
  const change=a.loads.total_kWh-b.loads.total_kWh;
  const value=change===0?'持平':(change<0?'减少 ':'增加 ')+(Math.abs(change)<.01?'不足 0.01':format(Math.abs(change),2))+' kWh';
  const scope=report.same_scope?'相同的 '+report.wall_sets[0].length+' 面外墙':report.axes[1].values[i];
  entries.push('<div><dt>'+esc(scope)+'</dt><dd>'+esc(value)+'</dd></div>');
 }
 if(!entries.length)return '';
 return '<section class="sc-material-contrast"><h4>材料差值</h4><p>'+esc(first)+' 相对'+esc(second)+'的合计显热需求</p><dl>'+entries.join('')+'</dl></section>';
}
function originalWallReferences(report,site){
 const refs=(report.original_wall_references||[]).filter(o=>!site||o.site===site);
 if(!refs.length)return '';
 return '<details data-other-step><summary>原墙 '+esc([...new Set(refs.map(o=>o.step))].join('、'))+
  ' min · 本设计 '+esc(report.step)+' min</summary><p>步长不同，原墙结果仅供单独查看。</p>'+
  refs.map(o=>'<p>'+esc(o.city)+' · '+format(o.loads.total_kWh,2)+' kWh '+materialResultButton(o)+'</p>').join('')+'</details>';
}
document.addEventListener('click',async event=>{
 const button=event.target.closest('[data-material-result]');
 if(!button||button.disabled)return;
 event.preventDefault();event.stopPropagation();button.disabled=true;
 try{
  const ref=JSON.parse(button.dataset.materialResult);
  const data=await api('/api/execution/'+encodeURIComponent(ref.batch)+'/summary');
  if(!button.isConnected||!button.closest('dialog[open]'))return;
  const row=data.results.find(r=>r.index===ref.index&&r.site_id===ref.site);
  if(data.id!==ref.batch||data.record_id!==ref.pin.id||data.revision!==ref.pin.revision||
     !row?.accepted||row.evidence?.result_sha256!==ref.sha256)throw Error('原批次、地点或核验依据已变化，请重新打开设计核对。');
  const previous={results:S.executionResults,selected:S.batchSelected};
  S.executionResults=data;S.batchSelected=row.index;
  openResultViewer('batch',row.index,{trigger:button,previous});
 }catch(error){notice(error.message,'error');}
 finally{button.disabled=false;}
},true);
function materialJobState(job){
 return ({pending:'已排队',running:'计算中',passed:'核验通过',reused:'已复用',review:'待复核',failed:'失败',cancelled:'已取消',interrupted:'已中断'})[job.status]||job.status;
}

function openMaterialSiteConfirmation(trigger,target){
 const params=materialSiteConfirmationQuery(target.get('design'),target.get('revision'),target.get('site_id'));
 const key=params.toString(),url='/api/material-site-confirmation?'+key;
 const dialog=readingDialog(trigger,'提交前确认');
 dialog.classList.add('site-budget-confirmation');
 const body=dialog.querySelector('.rs-month-body');
 if(trigger!==document.body)dialog.querySelector('[data-close]').textContent='返回地点预算';
 const position=recentCandidate(designReadingPositions,key,{opened:new Set(),scroll:0},24);
 async function read(){
  body.textContent='正在核对已冻结的预算、模型与气象…';
  try{
   if(!pendingMaterialSiteConfirmations.has(key)){
    pendingMaterialSiteConfirmations.set(key,api(url).finally(()=>pendingMaterialSiteConfirmations.delete(key)));
   }
   const r=await pendingMaterialSiteConfirmations.get(key);
   if(!dialog.open)return;
   const stamp=JSON.stringify(r.items.map(i=>[i.checksum,i.status,i.reason]));
   if(position.stamp!==stamp){position.opened.clear();position.scroll=0;position.stamp=stamp;}
   body.innerHTML='<h3>'+esc(r.city)+' · '+esc(r.count)+' 个唯一算例</h3><p>'+esc(r.name)+' · v'+esc(r.revision)+'</p>'+
    '<p>'+esc(referencePeriod(r.period))+' · '+esc(r.step)+' min · 温控冷热需求 · 仅含所选地点</p>'+
    r.items.map(i=>{
     const wall=i.walls.length?i.material+' · '+(i.cells.length===1?i.scope+' ':'')+i.walls.length+' 面':i.material;
     const budgetLink=i.status==='预算就绪'&&i.review?'<a data-native-budget target="_blank" rel="noopener" href="?'+esc(new URLSearchParams({panel:'budget',record:i.pin.id,revision:i.pin.revision,review:i.review,sha:i.checksum}).toString())+'">前往确认提交</a>':'';
     const details=[['方案版本',i.name+' · '+themeVersion(i.pin)],['预算编号',i.review],['原始地点编号',r.site_id],['输入清单',i.bundle],['冻结清单 SHA-256',i.checksum],['模型 SHA-256',i.model_sha256],['气象 SHA-256',i.weather_sha256]];
     return '<article><div class="confirm-item"><strong>'+esc(wall)+'</strong><span>'+esc(i.queue?materialJobState(i.queue):i.status)+'</span></div>'+
      '<p>'+esc(themeVersion(i.pin))+' · '+(i.cells.length>1?'两格共用 · ':'')+(i.result?'已核验':i.review?'1 个算例':'待核对冻结清单')+'</p>'+
      (budgetLink?'<p>'+budgetLink+'</p>':'')+(i.queue?'<p>'+materialJobLink(i.queue)+'</p>':'')+(i.result?materialResultButton(i.result):'')+(i.reason?'<p class="warning">'+esc(i.reason)+'</p>':'')+
      (i.review?'<details data-frozen="'+esc(i.review)+'"><summary>核对来源</summary><dl>'+
       details.map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl></details>':'')+'</article>';
    }).join('');
   const linked=new Set(r.items.flatMap(i=>i.cells));
   if(linked.size<4)body.insertAdjacentHTML('beforeend','<p>另有 '+(4-linked.size)+' 格尚未绑定保存版本，未计入本次清单。</p>');
   body.insertAdjacentHTML('beforeend','<p class="muted">'+esc(r.ready)+' 项预算就绪</p>');
   body.querySelectorAll('[data-frozen]').forEach(el=>{
    el.open=position.opened.has(el.dataset.frozen);
    el.ontoggle=()=>{if(dialog.open){if(el.open)position.opened.add(el.dataset.frozen);else position.opened.delete(el.dataset.frozen);}};
   });
   body.scrollTop=position.scroll;
   body.onscroll=()=>{if(dialog.open)position.scroll=body.scrollTop;};
  }catch(error){
   if(dialog.open){body.innerHTML='<p role="alert">'+esc(error.message)+'</p><button type="button">重新核对</button>';body.querySelector('button').onclick=read;}
  }
 }
 read();
 return dialog;
}

function showDesignDifferences(panel,axes,result,position){
 const items=new Map(result.items.map(item=>[item.cell,item]));
 const places=new Map();
 for(const item of result.items)for(const site of item.sites){
  if(site.mode==='controlled')places.set(site.site,site.city);
 }
 if(!places.size||!result.edges?.length)return;
 const directions=[
  {label:'横向',axis:1,edges:result.edges.filter(e=>e.right-e.left===1)},
  {label:'纵向',axis:0,edges:result.edges.filter(e=>e.right-e.left===2)}
 ].filter(d=>d.edges.length);
 if(!directions.length)return;
 const title=d=>d.label+' · '+axes[d.axis].values.join(' → ');
 panel.innerHTML='<div class="matrix-diff-head"><h4>工况差值</h4></div><div data-diff-body></div>';
 const head=panel.firstElementChild;
 function choice(label,entries,value){
  const field=document.createElement('label'),select=document.createElement('select');
  field.append(label,select);head.append(field);
  for(const [key,text] of entries)select.add(new Option(text,key));
  if(entries.some(([key])=>key===value))select.value=value;
  return select;
 }
 const direction=directions.length>1?choice('比较方向',directions.map(d=>[d.label,title(d)]),position.direction):null;
 if(!direction)head.append(document.createTextNode(title(directions[0])));
 const place=places.size>1?choice('地点',[...places],position.place):null;
 function draw(){
  const d=directions.find(v=>v.label===direction?.value)||directions[0],sid=place?.value||places.keys().next().value;
  const changing=axes[d.axis].values,held=axes[1-d.axis],body=panel.querySelector('[data-diff-body]');
  let bothZero=false;
  const rows=d.edges.map(edge=>{
   const cells=[edge.left,edge.right].map(i=>items.get(i));
   const sites=cells.map(c=>c.sites.find(s=>s.site===sid&&s.mode==='controlled'));
   const label=held.values[d.axis===1?Math.floor(edge.left/2):edge.left%2];
   const reasons=[];
   for(let i=0;i<2;i++){
    const site=sites[i];
    if(!site||site.status!=='已有核验结果'||!site.loads)reasons.push(changing[i]+' · '+(site?.status==='已有核验结果'?'缺显热需求记录':site?.status||cells[i].status||'该地点无温控结果'));
   }
   const reason=reasons.join('；')||edge.sites[sid];
   const ready=reason===''&&sites.every(s=>s?.loads);
   const fields=['heating_kWh','cooling_kWh','total_kWh'],labels=['供暖','制冷','合计'];
   const values=ready?fields.map((k,i)=>{
    const a=sites[0].loads[k],b=sites[1].loads[k];
    bothZero||=a===0&&b===0;
    return '<td data-metric="'+labels[i]+'">'+demandTableChange(a,b)+'</td>';
   }).join(''):'<td colspan="3">'+esc(reason||'尚无可核验的配对')+'</td>';
   return '<tr><th scope="row">'+esc(label)+'</th>'+values+'</tr>';
  });
  body.innerHTML='<table class="matrix-differences"><caption>显热需求变化 / kWh · 后者减前者</caption><thead><tr><th scope="col">'+esc(held.name)+'</th><th scope="col">供暖</th><th scope="col">制冷</th><th scope="col">合计</th></tr></thead><tbody>'+rows.join('')+'</tbody></table>'+(bothZero?'<small>* 两格该项需求均为零。</small>':'');
 }
 if(direction)direction.onchange=()=>{position.direction=direction.value;draw();};
 if(place)place.onchange=()=>{position.place=place.value;draw();};
 draw();
}

function openComparisonDesign(trigger,resume=null){
 const dialog=readingDialog(trigger,'先设计对照');
 dialog.classList.add('design-workspace');
 const body=dialog.querySelector('.rs-month-body');
 const st={dialog,body};
 let linked=resume?.question;
 const source=linked&&trigger.closest('.group-candidates-dialog');
 if(source)dialog.addEventListener('close',()=>source.refreshQuestion?.(),{once:true});
 if(linked)dialog.querySelector('[data-close]').textContent='返回原追问';
 const find=k=>body.querySelector('[data-'+k+']');
 const emptyAxis=()=>({name:'',values:['','']});
 const standardAxes={'热阻策略':['固定蓬松','固定压缩','按反馈调节热阻'],'表面光学策略':['固定 A','季节光学切换']};
 let draft,saved,bindings,view=0,catalogRequest;
 function start(record){
  saved=record;
  draft=record?structuredClone(record):{id:'design_'+crypto.randomUUID().replaceAll('-',''),revision:0,name:'',base:null,axes:[emptyAxis()]};
  bindings=new Map();
  if(record)slots().forEach((c,i)=>{if(record.cells[i])bindings.set(c.key,record.cells[i]);});
 }
 function slots(){
  return Array.from({length:2**draft.axes.length},(_,i)=>{
   const values=draft.axes.map((a,j)=>[a.name,a.values[(i>>(draft.axes.length-1-j))&1]]);
   return {key:JSON.stringify([draft.base,values]),values,label:values.map(v=>v[1]).join(' · ')};
  });
 }
 function page(html,focus){
  view++;
  body.innerHTML=html;body.scrollTop=0;
  const target=body.querySelector(focus||'h3');
  if(target){if(!target.matches('input,button,select'))target.tabIndex=-1;target.focus({preventScroll:true});}
 }
 const backButton='<button class="design-back" data-back>← 返回</button>';
 const note='<p role="status" class="warning" data-note></p>';
 function message(text){const el=find('note');if(el)el.textContent=text;}
 async function loadCatalog(){
  if(st.catalog)return;
  if(!catalogRequest)catalogRequest=api('/api/reading-collections?version-picker=1').then(catalog=>{
   themeLabels(catalog.versions);st.catalog=catalog;st.map=new Map(catalog.versions.map(v=>[themeKey(v.ref),v]));
  }).finally(()=>catalogRequest=null);
  await catalogRequest;
 }
 async function withCatalog(button,next){
  const seq=view;
  button.disabled=true;message('正在读取保存版本…');
  try{await loadCatalog();if(dialog.open&&view===seq){message('');next();}}
  catch(err){if(dialog.open&&view===seq)message(err.message);}
  finally{button.disabled=false;}
 }
 function get(ref){return ref&&st.map.get(themeKey(ref));}
 function home(){
  page('<form data-question><label class="field design-question">你想比较什么？<input data-title maxlength="100" required placeholder="例如，压缩后供暖需求怎样变化？"></label><div class="actions"><button class="primary" data-next>下一步</button></div></form>'+
   '<details class="design-library" data-history><summary>继续已保存的设计</summary><div data-list></div></details>'+note,'[data-title]');
  find('title').value=draft.name;
  find('title').oninput=e=>draft.name=e.target.value;
  find('question').onsubmit=e=>{
   e.preventDefault();draft.name=find('title').value.trim();
   if(!draft.name){message('请写下研究问题。');find('title').focus();return;}
   withCatalog(find('next'),()=>{
    if(!draft.base){const current=st.catalog.versions.find(v=>v.ref.id===S.record?.id&&v.ref.revision===S.record?.revision);draft.base=current?.ref||null;}
    setup();
   });
  };
  const history=find('history'),list=find('list');
  history.ontoggle=async()=>{
   if(!history.open||list.childElementCount)return;
   list.textContent='正在读取…';
   try{
    const {designs}=await api('/api/comparison-designs');
    if(!list.isConnected)return;
    list.innerHTML=designs.length?designs.map((d,i)=>'<button class="design-history-row" data-open="'+i+'">'+esc(d.name)+'</button>').join(''):'<p>尚无已保存的设计。</p>';
    list.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>withCatalog(b,()=>{start(designs[Number(b.dataset.open)]);summary();}));
   }catch(err){if(list.isConnected)list.textContent=err.message;}
  };
 }
 function setup(){
  const origin=get(draft.base);
  const axisMarkup=(a,i)=>{
   const values=standardAxes[a.name]||[];
   const kind=a.custom?'custom':values.length?a.name:a.name?'custom':'';
   return '<fieldset data-axis="'+i+'"><legend>'+(i?'第二个变化项':'要改变哪一项？')+'</legend><select aria-label="变化项" data-axis-kind>'+
    options([['','请选择'],...(!i&&!saved?[['material-scope','材料版本 × 铺设范围']]:[]),...Object.keys(standardAxes).map(k=>[k,k]),['custom','自行填写']],kind)+'</select>'+
    '<label class="field" '+(kind==='custom'?'':'hidden')+'>变化项名称<input maxlength="64" data-name value="'+esc(a.name)+'" placeholder="例如，铺设范围"></label>'+
    '<div class="design-values" '+(kind?'':'hidden')+'>'+a.values.map((v,k)=>'<label class="field">'+(k?'与之比较':'从')+'<input maxlength="64" data-value list="design-values-'+i+'" value="'+esc(v)+'" placeholder="选择或填写"></label>').join('')+'</div><datalist id="design-values-'+i+'">'+values.map(v=>'<option value="'+esc(v)+'"></option>').join('')+'</datalist></fieldset>';
  };
  page(backButton+'<h3>'+esc(draft.name)+'</h3><div class="design-origin">'+(origin?'<div><small>起始方案 · '+esc(themeVersion(origin.ref))+'</small><strong data-verbatim>'+esc(origin.name)+'</strong><small>'+esc(themeFacts([origin]))+'</small></div>':'<span>选一份起始方案，沿用它的条件。</span>')+'<button data-base value="'+esc(draft.base?themeKey(draft.base):'')+'">'+(origin?'更换':'选择起始方案')+'</button></div>'+
    draft.axes.map(axisMarkup).join('')+'<button class="design-axis-toggle" data-toggle-axis>'+(draft.axes.length===1?'＋ 添加第二个变化项':'移除第二个变化项')+'</button>'+
    '<div class="actions"><button class="primary" data-conditions>查看工况</button></div>'+note);
  find('back').onclick=()=>saved?editQuestion():home();
  find('base').onclick=()=>designPicker(st,find('base'),{base:origin,bound:find('base').value,exclude:new Set(),onPick:key=>{draft.base=st.map.get(key).ref;setup();find('base').focus();}});
  body.querySelectorAll('[data-axis]').forEach((box,i)=>{
   const axis=draft.axes[i],name=box.querySelector('[data-name]'),fields=[...box.querySelectorAll('[data-value]')];
   box.querySelector('[data-axis-kind]').onchange=e=>{
    const kind=e.target.value;
    if(kind==='material-scope'){materialSetup();return;}
    draft.axes[i]=kind&&kind!=='custom'?{name:kind,values:standardAxes[kind].slice(0,2)}:{...emptyAxis(),custom:kind==='custom'};
    setup();body.querySelector('[data-axis="'+i+'"] '+(kind==='custom'?'[data-name]':'[data-axis-kind]')).focus();
   };
   name.oninput=()=>{axis.name=name.value;};
   fields.forEach((el,k)=>el.oninput=()=>{axis.values[k]=el.value;});
  });
  find('toggle-axis').onclick=()=>{if(draft.axes.length===1)draft.axes.push(emptyAxis());else draft.axes.pop();setup();};
  find('conditions').onclick=()=>{
   for(const a of draft.axes){a.name=a.name.trim();a.values=a.values.map(v=>v.trim());}
   if(!draft.base){message('请选择起始方案。');find('base').focus();return;}
   if(draft.axes.some(a=>!a.name||a.values.some(v=>!v)||a.values[0]===a.values[1])||new Set(draft.axes.map(a=>a.name)).size!==draft.axes.length){
    message('每个变化项都需要名称和两种不同的取值。');return;
   }
   conditions();
  };
 }
 async function materialSetup(){
  const origin=get(draft.base);
  page(backButton+'<h3>'+esc(draft.name)+'</h3><p class="muted">材料版本 × 铺设范围</p><div class="design-origin"><div><small>起始方案</small><strong>'+esc(origin?.name||'请选择已铺材料的方案')+'</strong></div><button data-base>'+(origin?'更换':'选择起始方案')+'</button></div><div data-material-options></div>'+note);
  find('back').onclick=()=>saved?.material_scope?summary():setup();
  find('base').onclick=()=>designPicker(st,find('base'),{base:origin,bound:origin?themeKey(origin.ref):'',exclude:new Set(),onPick:key=>{
   draft.base=st.map.get(key).ref;draft.otherMaterial=null;materialSetup();
  }});
  if(!origin)return;
  const seq=view,box=find('material-options');
  try{
   message('正在读取材料版本…');
   const params={action:'material-scope-options',base:draft.base};
   const result=await cachedCandidateRead(JSON.stringify(params),()=>api('/api/reading-collections',params));
   if(view!==seq||!dialog.open)return;
   const first=result.materials.find(r=>r.key===result.first);
   if(!first){message('请更换为已铺材料的起始方案，用它确定铺设层位、朝向和控制。原墙可选作第二行。');return;}
   const names=new Map();
   for(const r of result.materials){const label=r.name+' · v'+r.revision;names.set(label,(names.get(label)||0)+1);}
   const name=r=>{const label=r.name+' · v'+r.revision;return names.get(label)>1?label+' · '+r.id.slice(-8):label;};
   const choices=[['','请选择'],['original','原墙（无附加材料）'],...result.materials.filter(r=>r.key!==first.key).map(r=>[r.key,name(r)])];
   const selected=draft.otherMaterial??saved?.material_scope?.other_material??'';
   box.innerHTML='<p>第一行　<strong>'+esc(name(first))+'</strong></p><label class="field">第二行材料<select data-second-material>'+options(choices,selected)+'</select></label><p>两列分别核对全部外墙和空调房外墙。比较量为所选时段的供暖、制冷和合计显热需求。</p><button class="primary" data-preview-material>预览四格</button>';
   message('');
   const second=box.querySelector('[data-second-material]'),next=box.querySelector('[data-preview-material]');
   next.disabled=!second.value;second.onchange=()=>{draft.otherMaterial=second.value;next.disabled=!second.value;};
   next.onclick=()=>{draft.otherMaterial=second.value;materialReport(false);};
  }catch(e){if(view===seq&&dialog.open){message(e.message);box.innerHTML='<button data-retry>重新读取</button>';box.querySelector('[data-retry]').onclick=materialSetup;}}
 }
 async function materialReport(confirmed,notice='',originCell=null){
  const params=confirmed?{action:'read-material-scope',id:saved.id,revision:saved.revision}:
   {action:'preview-material-scope',base:draft.base,other_material:draft.otherMaterial};
  const key=JSON.stringify(params),position=recentCandidate(designReadingPositions,key,{},24);
  const readReport=()=>confirmed?api('/api/material-scope-design?'+new URLSearchParams({design:saved.id,revision:saved.revision})):api('/api/reading-collections',params);
  const baseVersion=get(draft.base);
  page('<section class="sc-study sc-overview">'+backButton+'<h3>'+esc(draft.name)+'</h3><p class="sc-meta">'+esc(themeFacts([baseVersion]))+'</p><div data-material-grid aria-live="polite"></div></section>'+note);
  const box=find('material-grid'),seq=view;
  find('back').onclick=()=>{if(confirmed){start(null);home();}else materialSetup();};
  message('正在核对逐墙设置与结果来源…');
  try{
   const r=await cachedCandidateRead(key,readReport);
   if(view!==seq||!dialog.open)return;
   const canArrange=(cell,i)=>confirmed&&cell?.pin&&saved.cells[i]&&cell.shared===undefined&&
    themeKey(cell.pin)===themeKey(saved.cells[i])&&!cell.observations.length&&cell.status==='已有方案，缺核验结果';
   const checked=r.cells.map((cell,i)=>{
    if(confirmed&&(!cell.pin||!saved.cells[i]||themeKey(cell.pin)!==themeKey(saved.cells[i])))return [];
    return cell.observations.filter(o=>!(cell.evidence_issues?.common||cell.notes||[]).length&&!cell.evidence_issues?.sites?.[o.site]?.length);
   });
   // A partial set of observations must never stand in for the whole design's location scope.
   const siteIds=new Set(checked.flat().map(o=>o.site));
   const single=baseVersion.places.length===1&&siteIds.size===1&&checked.every(list=>list.length<=1);
   const rows=checked.map(list=>({hit:single?list[0]:null}));
   const effects=single?siteScopeEffects(r,rows):[];
   const joined=new Set();
   if(single)for(const {i,left,right} of effects){
    const a=r.cells[i],b=r.cells[i+1];
    if(!left?.identity||left.identity!==right?.identity||left.source!==right.source||b.shared!==i||!a.input||a.input!==b.input||
      !a.pin||!b.pin||themeKey(a.pin)!==themeKey(b.pin))continue;
    const origins=saved?.cell_origins;
    if(origins?.[i+1]&&JSON.stringify(origins[i+1])!==JSON.stringify(origins[i]))continue;
    joined.add(i);
   }
   const html=r.cells.map((cell,i)=>{
    const original=(i<2?r.axes[0].values[0]:r.axes[0].values[1])==='原墙';
    const shared=cell.shared!==undefined;
    const heading=joined.has(i)?'两格共用 1 份核验结果':shared?(cell.observations.length?'与左格共用结果':'与左格条件相同'):cell.status;
    const obs=cell.observations;
    const scope=original?'原墙无附加材料，铺设范围不适用。':cell.walls.length+' 面外墙';
    const details=original?'':'<details data-ms-detail="walls-'+i+'"><summary>'+esc(scope)+'</summary><small>'+esc(cell.walls.join('、')||'无')+'</small></details>';
    const values=obs.map(x=>'<div class="sc-reading">'+(single?'':'<span>'+esc(x.city)+'</span>')+'<div class="sc-value">'+format(x.loads.total_kWh,3)+' <small>kWh</small></div><small>供暖 '+format(x.loads.heating_kWh,3)+' · 制冷 '+format(x.loads.cooling_kWh,3)+' kWh</small></div>').join('');
    const display=obs.length>1?'<details data-ms-detail="loads-'+i+'"><summary>'+obs.length+' 个地点的显热需求</summary>'+values+'</details>':values;
    const evidence=cell.pin?'<details data-ms-detail="source-'+i+'"><summary>方案与结果来源</summary><p>'+esc(cell.name)+' · '+esc(themeVersion(cell.pin))+'</p>'+obs.map(x=>'<small>'+esc(x.city+' · '+x.source)+'</small>').join('')+'</details>':'';
    const alternate=cell.other_steps?.length&&!shared?'<details data-ms-detail="other-'+i+'"><summary>其他步长的已核验批次</summary>'+cell.other_steps.map(r=>'<small>'+esc(r.step+' min · '+r.sources.join('、'))+'</small>').join('')+'</details>':'';
    const arrange=canArrange(cell,i)?'<button type="button" data-material-plan="'+i+'">打开 '+esc(themeVersion(cell.pin))+' 计算安排</button>':'';
    const origin=saved?.cell_origins?.[String(i)];
    const trace=original&&origin?.source_version?'<details data-ms-detail="original-'+i+'"><summary>原墙来源</summary><p>'+esc(origin.source)+' · '+esc(themeVersion(origin.source_version))+'</p><small>'+esc(origin.material)+' · '+origin.walls.length+' 面；两列共用同一份原墙版本。</small></details>':'';
    const derive=confirmed&&original&&!shared&&!cell.pin&&['缺匹配方案','发现匹配方案，调整设计后可确认选用'].includes(cell.status)?'<button data-original-wall="'+i+'">预览原墙方案</button>':'';
    const explanation=original?scope:shared?'两列选中了相同的 '+cell.walls.length+' 面墙。':'';
    const links=confirmed?checked[i].map(o=>materialResultButton(o)).join(''):'';
    return '<article data-material-cell="'+i+'" tabindex="-1" class="sc-overview-cell'+(arrange||derive?' matrix-actionable':'')+'"><strong class="sc-cell-state">'+esc(heading)+'</strong>'+
     (shared?'':display)+(explanation?'<small class="sc-share">'+esc(explanation)+'</small>':'')+
     (links?'<div class="sc-actions">'+links+'</div>':'')+cell.notes.map(n=>'<p>'+esc(n)+'</p>').join('')+alternate+details+evidence+trace+arrange+derive+'</article>';
   });
   const conclusion=baseVersion.places.length===1||r.same_scope
    ?siteScopeConclusion(r,rows,baseVersion.period,{},effects)
    :'<p class="sc-message">本设计含 '+baseVersion.places.length+' 个地点。铺设范围和材料差值需在同一地点配对查看。</p>';
   const results=new Set(checked.flat().map(o=>o.identity)).size;
   const pairs=effects.reduce((n,e)=>n+e.count,0);
   const coverage='4 个设计格 · '+results+' 份核验结果'+(single?' · '+pairs+' 组有效范围对照':'');
   const siteAction=confirmed?'<button type="button" data-material-sites>查看地点明细与缺项</button>':'';
   box.innerHTML=conclusion+materialContrastSummary(r,rows)+
    '<div class="sc-table-head"><h4>各格合计显热需求</h4>'+siteAction+'</div><p class="sc-coverage">'+esc(coverage)+'</p>'+
    materialOverviewMatrix(r,html,joined)+originalWallReferences(r)+
    '<div class="actions">'+(confirmed?'<button data-edit-material>调整设计</button>':'<button class="primary" data-save-material>确认并保存设计</button>')+'</div>';
   message(notice);
   for(const el of box.querySelectorAll('[data-ms-detail]')){
    const id=el.dataset.msDetail;el.open=!!position[id];el.ontoggle=()=>{if(el.isConnected)position[id]=el.open;};
   }
   body.scrollTop=position.scroll||0;body.onscroll=()=>{if(box.isConnected&&body.offsetHeight)position.scroll=body.scrollTop;};
   if(confirmed){
    find('edit-material').onclick=materialSetup;
    const sitesButton=find('material-sites');
    sitesButton.onclick=async()=>{
     sitesButton.disabled=true;
     try{
      const pin=saved.base;
      const [base,fresh]=await Promise.all([
       api('/api/records/'+encodeURIComponent(pin.id)+'?revision='+encodeURIComponent(pin.revision)),
       cachedCandidateRead(key,readReport,true)
      ]);
      if(view!==seq||!dialog.open)return;
      if(themeKey(base)!==themeKey(pin)||themeKey(fresh.base)!==themeKey(pin))throw Error('起始版本已变化，请重新打开设计。');
      showMaterialSites(base,fresh,position);
     }catch(error){if(view===seq&&dialog.open){message(error.message);sitesButton.disabled=false;}}
    };
    if(Number.isInteger(originCell?.cell)){
     const i=originCell.cell;
     box.querySelector('[data-material-cell="'+(joined.has(i-1)?i-1:i)+'"]')?.focus({preventScroll:true});
    }
    box.onclick=async event=>{
     const original=event.target.closest('[data-original-wall]');
     if(original){
      const cell=Number(original.dataset.originalWall),params={id:saved.id,revision:saved.revision,cell};
      original.disabled=true;
      try{
       const p=await api('/api/reading-collections',{...params,action:'preview-original-wall'});
       if(view!==seq||!dialog.open)return;
       const controlName=c=>(c.channel==='thermal'?'热阻':'朝向')+' · '+({feedback:'反馈调节',fixed:'固定',calendar:'按日历切换'}[c.mode]||c.mode);
       page(backButton+'<h3>预览原墙方案</h3><p>起始版本　<strong>'+esc(p.source_name)+' · '+esc(themeVersion(p.source))+'</strong></p>'+
        '<p>'+esc(p.building)+' · '+(p.zones?esc(p.zones)+' 间房 · ':'')+p.scope.site_ids.length+' 个地点 · '+esc(p.scope.period.join('/'))+' · '+p.step+' min</p>'+
        '<h4>移除 '+esc(p.material)+' · v'+p.material_revision+'（'+p.walls.length+' 面墙）</h4><p>'+esc(p.walls.join('、'))+'</p>'+
        p.controls.map(c=>'<p><strong>'+esc(controlName(c))+' · '+c.target_ids.length+' 面墙</strong><br>'+esc(c.target_ids.join('、'))+'</p>').join('')+
        '<p>'+esc(p.existing?'确认后两列共用已有原墙 '+themeVersion(p.existing)+'。':'确认后保存一份独立原墙 v1，填回两列。')+'</p><div class="actions"><button class="primary" data-confirm-wall>确认并填回两格</button><button data-cancel-wall>取消</button></div>'+note);
       const back=()=>materialReport(true,'',{cell});
       find('cancel-wall').onclick=find('back').onclick=back;
       const confirm=find('confirm-wall'),pageId=view;
       confirm.onclick=async()=>{
        confirm.disabled=true;
        try{
         const next=await api('/api/reading-collections',{...params,action:'confirm-original-wall',token:p.token});
         if(view===pageId&&dialog.open){start(next);materialReport(true,'两列已绑定同一份原墙方案。',{cell});}
        }catch(e){if(view===pageId&&dialog.open){message(e.message);confirm.disabled=false;}}
       };
      }catch(e){if(view===seq&&dialog.open){message(e.message);original.disabled=false;}}
      return;
     }
     const button=event.target.closest('[data-material-plan]');
     if(!button||button.disabled)return;
     const i=Number(button.dataset.materialPlan),pin=saved.cells[i];
     const active=()=>dialog.open&&view===seq&&button.isConnected;
     button.disabled=true;
     try{
      rsGuard();
      const fresh=await cachedCandidateRead(key,readReport,true);
      if(!active())return;
      if(!canArrange(fresh.cells[i],i)||fresh.cells[i].input!==r.cells[i].input){
       position.scroll=body.scrollTop;
       await materialReport(true,'本格的方案或结果已变化，已重新核对。',{cell:i});return;
      }
      if(!await loadRecord(pin.id,pin.revision,active)||!active())return;
      if(S.saved.id!==pin.id||S.saved.revision!==pin.revision)throw Error('读取的方案版本与本格不一致。');
      position.scroll=body.scrollTop;
      const context={id:saved.id,revision:saved.revision,cell:i,label:slots()[i].label};
      openInputFlow(true,context,null,button);
     }catch(e){if(active())message(e.message);}finally{button.disabled=false;}
    };
    return;
   }
   const save=find('save-material');
   save.onclick=async()=>{
    save.disabled=true;find('back').disabled=true;message('正在核对并保存设计…');
    try{
     const d=await api('/api/reading-collections',{...params,action:'confirm-material-scope',id:draft.id,name:draft.name,
      expected_revision:draft.revision,token:r.token});
     if(view===seq&&dialog.open){start(d);materialReport(true,'已保存设计 v'+d.revision+'。');}
    }catch(e){if(view===seq&&dialog.open){message(e.message);find('back').disabled=false;save.disabled=false;save.textContent='重新预览';save.onclick=()=>materialReport(false);}}
   };
  }catch(e){if(view===seq&&dialog.open){message(e.message);box.innerHTML='<button data-retry>重新核对</button>';find('retry').onclick=()=>materialReport(confirmed);}}
 }
 function showMaterialSites(base,report,position){
  const scope=base.factors.scope,period=scope.period,siteName=id=>S.boot.sites[id]?.name||id;
  const ids=scope.site_ids.slice().sort((a,b)=>siteName(a).localeCompare(siteName(b),'zh-CN'));
  const duration=referencePeriod(period);
  const picker='<label class="sc-site"><span>地点</span><select data-material-site>'+ids.map(id=>'<option value="'+esc(id)+'">'+esc(siteName(id))+'</option>').join('')+'</select></label>';
   page('<section class="sc-study"><h3>'+esc(saved.name)+'</h3><div class="sc-meta">'+picker+
    '<span>'+esc(duration)+'</span><span>'+esc(report.step)+' min 步长</span></div><div data-site-coverage aria-live="polite"></div>'+
    '<div class="sc-back">'+backButton+'</div></section>'+note);
  find('back').onclick=async()=>{await materialReport(true);find('material-sites')?.focus({preventScroll:true});};
  const select=find('material-site'),box=find('site-coverage');
  select.value=ids.includes(position.site)?position.site:(ids[0]||'');
  const renderSite=(inventory=null)=>{
   const site=select.value;position.site=site;
   if(!site){box.replaceChildren();return;}
   // Only publish actions after the selected location's frozen budgets and queue have been read.
   if(!inventory){
    box.innerHTML='<p role="status">正在核对'+esc(siteName(site))+'的预算与队列记录…</p>';
    const request=box.firstElementChild;
    const params=materialSiteConfirmationQuery(saved.id,saved.revision,site);
    params.set('view','inventory');params.set('report_token',report.token);
    const url='/api/material-site-confirmation?'+params;
    if(!pendingMaterialSiteConfirmations.has(url))pendingMaterialSiteConfirmations.set(url,api(url).finally(()=>pendingMaterialSiteConfirmations.delete(url)));
    pendingMaterialSiteConfirmations.get(url)
     .then(r=>{
      if(!request.isConnected||select.value!==site)return;
      if(r.updated_report)report=r.updated_report;
      renderSite(r);
     })
     .catch(error=>{if(request.isConnected){request.textContent=error.message;const retry=document.createElement('button');retry.textContent='重新核对';retry.onclick=()=>renderSite();box.append(retry);}});
    return;
   }
   const todo=new Map(),blocked=new Set(),used=new Set(),queued=new Set(),budgets=new Set();
   const rows=report.cells.map((c,i)=>{
    const pin=c.pin,bound=pin&&saved.cells[i]&&themeKey(pin)===themeKey(saved.cells[i]);
    const key=JSON.stringify([site,pin?.id,pin?.revision,c.input??i]);
    const hit=bound&&c.observations.find(o=>o.site===site);
    const issues=c.evidence_issues?[...c.evidence_issues.common,...(c.evidence_issues.sites[site]||[])]:[...(c.notes||[])];
    if(inventory.cell_issues?.[i])issues.push(inventory.cell_issues[i]);
    const job=inventory.cell_jobs?.[i],review=inventory.cell_budgets?.[i];
    let state;
    if(hit&&!issues.length){used.add(hit.identity);state='可复用';}
    else if(bound&&job){queued.add(job.batch);state=materialJobState(job);}
    else if(bound&&review&&!issues.length){budgets.add(review);state='预算待提交';}
    else if(!bound||issues.length){blocked.add(key);state=bound?'来源待核对':c.status;}
    else{
     state='缺该地点的核验结果';
     const title=esc(c.name)+' · '+esc(themeVersion(pin)),wall=i>=2&&report.other_material==='original'?'原墙（无附加材料）':c.walls.length+' 面墙';
     const item=todo.get(key)||{title,wall,uses:0};item.uses++;todo.set(key,item);
    }
    return {pin:bound?pin:null,name:c.name,state,job,review,issues,hit:hit&&!issues.length?hit:null};
   });
   const missing=[...todo.values()].map(item=>'<li>'+item.title+' · '+esc(item.wall)+(item.uses>1?' · 两格共用，计 1 项':'')+'</li>').join('');
    const memoryKey=JSON.stringify([saved.id,saved.revision,site,report.token]);
    const views=position.siteViews??=new Map();
    const seen=recentCandidate(views,memoryKey,{metric:'cooling',expanded:new Set()},12);
    const extra=missing?'<details data-sc-missing><summary>查看 '+todo.size+' 项待准备算例</summary><ul>'+missing+'</ul></details><button type="button" data-prepare-site>仅准备所选地点预算</button><div data-site-budget aria-live="polite"></div>':'';
    const effects=siteScopeEffects(report,rows);
    const pairs=effects.reduce((n,e)=>n+e.count,0);
    const differences='<details class="sc-differences"'+(seen.effectsOpen?' open':'')+'><summary>查看各项铺设范围差值 · '+pairs+' 组有效对照</summary>'+
     siteScopeDifferences(report,effects)+'<button type="button" data-scope-csv>导出铺设范围差值 CSV</button></details>';
    box.innerHTML=siteScopeConclusion(report,rows,period,{budgets:budgets.size,queued:queued.size,todo:todo.size,blocked:blocked.size},effects)+
     '<div data-sc-table></div>'+differences+originalWallReferences(report,site)+'<section data-site-preview>'+
     '<span class="sc-count">4 个设计格'+(used.size?' · '+used.size+' 份核验结果':'')+'</span>'+extra+'</section>';
    const table=box.querySelector('[data-sc-table]');
    const differencePanel=box.querySelector('.sc-differences');
    differencePanel.ontoggle=()=>{if(differencePanel.isConnected)seen.effectsOpen=differencePanel.open;};
    box.querySelector('[data-scope-csv]').onclick=()=>exportScopeEffects(saved,site,siteName(site),period,report,effects);
    const draw=()=>{
     table.innerHTML=siteScopeTable(report,rows,seen.metric,seen.expanded);
     const selector=table.querySelector('[data-sc-metric]');
     selector.onchange=()=>{seen.metric=selector.value;draw();table.querySelector('[data-sc-metric]').focus({preventScroll:true});};
     table.querySelectorAll('[data-sc-source]').forEach(el=>{el.ontoggle=()=>{if(!el.isConnected)return;const i=Number(el.dataset.scSource);if(el.open)seen.expanded.add(i);else seen.expanded.delete(i);};});
     table.querySelectorAll('[data-sc-show-missing]').forEach(b=>{b.onclick=()=>{const pending=box.querySelector('[data-sc-missing]');pending.open=true;pending.querySelector('summary').focus();};});
     table.querySelectorAll('[data-sc-budget]').forEach(b=>{b.onclick=()=>box.querySelector('[data-site-confirmation]')?.click();});
    };
    draw();
   const target=materialSiteConfirmationQuery(saved.id,saved.revision,site);
   const openLink=document.createElement('a');
   openLink.textContent='查看提交前确认页';openLink.href='?'+target;
   openLink.hidden=true;openLink.dataset.siteConfirmation='';
   openLink.onclick=event=>{
    if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
    event.preventDefault();const confirmDialog=openMaterialSiteConfirmation(openLink,target);
    confirmDialog.addEventListener('close',()=>{if(box.isConnected&&select.value===site){renderSite();}},{once:true});
   };
   const preview=box.querySelector('[data-site-preview]');
   const refresh=document.createElement('button');
   refresh.type='button';refresh.textContent='刷新地点状态';
   refresh.onclick=()=>renderSite();
   preview.append(refresh);
   preview.insertBefore(openLink,preview.querySelector('[data-prepare-site]'));
   if(inventory?.available){
     openLink.hidden=false;
     const prepare=preview.querySelector('[data-prepare-site]');
     if(prepare&&!prepare.disabled){prepare.classList.remove('primary');prepare.textContent='核对或补齐该地点预算';}
   }
   if(inventory?.queue_only||inventory?.preview_only){
    preview.querySelector('[data-prepare-site]')?.remove();
    return;
   }
   if(!missing)return;
   const button=box.querySelector('[data-prepare-site]'),panel=box.querySelector('[data-site-budget]');
   const request={action:'prepare-material-site-budgets',id:saved.id,revision:saved.revision,site_id:site,token:report.token};
   const key=JSON.stringify(request);
   const receipts=position.budgets??=new Map();
   function show(result){
    openLink.hidden=false;
    button.textContent='重新核对该地点预算';
    panel.innerHTML='<h4>'+esc(result.city)+' · '+result.budgets.length+' 份预算</h4>'+result.budgets.map(b=>{
     const cell=report.cells[b.cells[0]],walls=cell.walls.length?cell.walls.length+' 面墙':'原墙';
     return '<details><summary>'+esc(b.name)+' · '+esc(themeVersion(b.pin))+' · '+esc(walls)+(b.cells.length>1?' · 两格共用':'')+'</summary>'+
      '<p>'+esc(result.city)+' · '+esc(referencePeriod(b.period))+' · '+esc(b.step)+' min · '+esc(b.case_count)+' 个算例 · '+(b.existing_batch?'已有批次': '待确认')+'</p>'+
      '<p>已准备输入 '+format(b.prepared_bytes/1048576,2)+' MiB · '+(b.unknown_estimate_cases?'同类样本不足，暂无法估算运行时间':b.serial_seconds?'预计串行 '+format(b.serial_seconds.median/60,1)+' 分钟':'预计时间待核实')+'</p><dl style="overflow-wrap:anywhere">'+
      [['地点编号',b.site_id],['保存版本',b.pin.id+' · '+themeVersion(b.pin)],['预算编号',b.review],['输入清单',b.bundle_id],['冻结清单 SHA-256',b.checksum],['气象 SHA-256',b.weather_sha256],['模型 SHA-256',b.model_sha256]].map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl></details>';
    }).join('');
   }
   async function follow(task){
    button.disabled=true;panel.textContent='正在核对 '+siteName(site)+' 的输入并准备预算…';
    let checking=false;
    const timer=setInterval(async()=>{
     if(!panel.isConnected){clearInterval(timer);return;}
     if(checking)return;
     checking=true;
     try{
      const progress=await api('/api/material-site-budget-progress?'+new URLSearchParams({token:report.token,site_id:site}));
      if(button.disabled&&panel.isConnected&&progress.stage)panel.textContent=siteName(site)+' · 第 '+progress.index+'/'+progress.total+' 项 · '+progress.name+' · '+progress.stage;
     }catch{}finally{checking=false;}
    },2200);
    try{
     const result=await task;receipts.set(key,result);
     if(panel.isConnected)show(result);
    }catch(error){if(panel.isConnected){panel.textContent=error.message;button.textContent='重新准备该地点预算';}}
    finally{clearInterval(timer);if(button.isConnected)button.disabled=false;}
   }
   button.onclick=()=>{
    let task=pendingMaterialSiteBudgets.get(key);
    if(!task){
     task=api('/api/reading-collections',request).finally(()=>pendingMaterialSiteBudgets.delete(key));
     pendingMaterialSiteBudgets.set(key,task);
    }
    follow(task);
   };
   if(pendingMaterialSiteBudgets.has(key))follow(pendingMaterialSiteBudgets.get(key));
   else if(receipts.has(key))show(receipts.get(key));
  };
  select.onchange=()=>renderSite();renderSite();
 }
 function editQuestion(){
  page(backButton+'<label class="field design-question">研究问题<input maxlength="100" data-title></label><div class="actions"><button class="primary" data-next>下一步</button></div>'+note,'[data-title]');
  find('title').value=draft.name;
  find('back').onclick=()=>{start(saved);summary();};
  find('next').onclick=()=>{const name=find('title').value.trim();if(!name){message('请写下研究问题。');return;}draft.name=name;setup();};
 }
 function conditions(){
  const cells=slots(),origin=get(draft.base);
  const used=new Set(cells.map(c=>bindings.get(c.key)).filter(Boolean).map(themeKey));
  page(backButton+'<h3>为工况选版本</h3><p class="muted">缺版本的工况可以留空，稍后接着选。</p><div data-cells>'+
   designCellLayout(draft.axes,cells.map((c,i)=>{
    const pin=bindings.get(c.key),picked=get(pin);
    const matches=pin?[]:st.catalog.versions.filter(v=>!used.has(themeKey(v.ref))&&designMatches(v,origin,c.values));
    const only=matches.length===1?matches[0]:null;
    const pickLabel=pin?'更换':only?'其他版本':'选择版本';
    return '<article class="design-slot" aria-label="'+esc(c.label)+'"><div>'+(draft.axes.length===1?'<h4>'+esc(c.label)+'</h4>':'')+
     (picked?'<small>'+esc(['已选',picked.design.summary!==c.label?picked.design.summary:'',themeVersion(pin),picked.status].filter(Boolean).join(' · '))+'</small><details><summary>版本详情</summary><p>'+esc(picked.name)+'</p><p>'+esc(picked.design.summary)+'</p></details>':pin?'<small>来源暂不可读</small>':only?'<small>'+esc('匹配到 '+themeVersion(only.ref)+' · '+only.status)+'</small>':'<small>待选版本</small>')+
     '</div><div class="actions">'+(only?'<button data-use="'+esc(themeKey(only.ref))+'" data-index="'+i+'">选用匹配版本</button>':'')+
     '<button data-cell="'+i+'" value="'+esc(pin?themeKey(pin):'')+'">'+pickLabel+'</button>'+(pin?'<button data-clear="'+i+'">移出</button>':'')+'</div></article>';
   }))+'</div><div class="actions"><button class="primary" data-save>保存设计</button></div>'+note);
  find('back').onclick=setup;
  function choose(i,key){
   if(key)bindings.set(cells[i].key,st.map.get(key).ref);else bindings.delete(cells[i].key);
   conditions();body.querySelector('[data-cell="'+i+'"]').focus();
  }
  body.querySelectorAll('[data-use]').forEach(b=>b.onclick=()=>choose(Number(b.dataset.index),b.dataset.use));
  body.querySelectorAll('[data-clear]').forEach(b=>b.onclick=()=>choose(Number(b.dataset.clear),''));
  body.querySelectorAll('[data-cell]').forEach(b=>b.onclick=()=>{
   const i=Number(b.dataset.cell),exclude=new Set(used);exclude.delete(b.value);
   designPicker(st,b,{base:origin,axes:cells[i].values,bound:b.value,exclude,onPick:key=>choose(i,key)});
  });
  find('save').onclick=async()=>{
   const seq=view,buttons=[...body.querySelectorAll('button')];
   buttons.forEach(b=>b.disabled=true);message('正在保存…');
   try{
    const result=await api('/api/reading-collections',{action:'save-design',id:draft.id,expected_revision:draft.revision,name:draft.name,base:draft.base,axes:draft.axes.map(({name,values})=>({name,values})),cells:cells.map(c=>bindings.get(c.key)||null)});
    if(dialog.open&&view===seq){start(result);summary('设计 v'+result.revision+' 已保存。');}
   }catch(err){if(view===seq){message(err.message);buttons.forEach(b=>b.disabled=false);}}
  };
 }
 const versionName=v=>esc(opticalText(v.name))+' · '+esc(themeVersion(v.ref));
 function changesTable(changes){
  const display=value=>typeof value==='number'?format(value,5).replace(/(\.\d*?[1-9])0+$|\.0+$/,'$1'):esc(value);
  return '<table class="table"><caption>本次改动</caption><thead><tr><th>项目</th><th>来源版本</th><th>目标工况</th></tr></thead><tbody>'+
   changes.map(c=>'<tr><th scope="row">'+esc(c.label)+'</th><td>'+display(c.before)+'</td><td>'+display(c.after)+'</td></tr>').join('')+'</tbody></table>';
 }
 async function resolveCell(cell,scope,rules={}){
  const context={cell,scope};
  const back=()=>summary('',context);
  page(backButton+'<h3>'+esc(slots()[cell].label)+'</h3><div data-resolution role="status">正在查找与本格输入匹配的保存版本…</div>'+note);
  const seq=view,box=find('resolution');
  find('back').onclick=back;
  const params={id:saved.id,revision:saved.revision,cell,...linked?.targets?.[cell],rules:{...linked?.targets?.[cell]?.rules,...rules}};
  try{
   const r=await api('/api/reading-collections',{...params,action:'preview-design-cell'});
   if(!dialog.open||seq!==view)return;
   const sourceMarkup='<p>起始方案　<strong>'+versionName(r.source)+'</strong></p>';
   if(r.kind==='options'){
    box.innerHTML=sourceMarkup+'<p>有多套可用规则，请选择本次沿用的版本。</p>'+Object.entries(r.options).map(([field,opts])=>
     '<label class="field">'+(field==='thermal'?'热阻反馈':'光学切换日历')+'<select data-rule="'+field+'"><option value="">请选择</option>'+opts.map(o=>
      '<option value="'+esc(o.key)+'">'+versionName(o.version)+' · '+esc(o.detail)+'</option>').join('')+'</select></label>').join('')+'<button data-continue>预览所选规则</button>';
    find('continue').onclick=()=>{
     const picked={...rules};for(const select of box.querySelectorAll('[data-rule]')){
      if(!select.value){select.focus();message('请选择要沿用的规则。');return;}
      picked[select.dataset.rule]=select.value;
     }
     resolveCell(cell,scope,picked);
    };return;
   }
   if(r.kind==='existing'){
    const single=r.matches.length===1;
    find('back').textContent='← 返回工况';
    const optionText=v=>'<span class="design-match-text"><span class="design-match-title"><strong>'+esc(opticalText(v.name))+'</strong><span class="design-match-revision">'+esc(themeVersion(v.ref))+'</span></span>'+
     (v.archived?'<small>已归档</small>':'')+(v.detail?'<small>'+esc(v.detail)+'</small>':'')+'</span>';
    const list=single?'<div class="design-match-row">'+optionText(r.matches[0])+'</div>':
     r.matches.map((v,i)=>'<label class="design-match-row"><input type="radio" name="design-existing" data-choice="'+i+'">'+optionText(v)+'</label>').join('');
    box.innerHTML='<div class="design-match-list" '+(single?'':'role="radiogroup" aria-labelledby="design-match-label"')+'><p id="design-match-label">'+
     (single?'匹配的保存版本':'选择匹配版本（'+r.matches.length+'）')+'</p>'+list+'</div><div class="design-match-actions"><button class="primary" data-confirm'+
     (single?'':' disabled')+'>选用已有版本并填回</button></div>';
    if(!single)box.querySelector('.design-match-list').onchange=()=>{if(!find('back').disabled)find('confirm').disabled=false;};
   }else{
    const sites=r.sites.map(id=>S.boot.sites[id]?.name||id);
    box.innerHTML='<h4>派生预览</h4>'+sourceMarkup+'<p>新方案　<strong>'+esc(r.name)+' · v1</strong></p>'+
     '<p>'+esc(sites.length===1?sites[0]:sites.length+' 个地点')+' · '+esc(periodLabel(r.period))+' · '+esc(r.step)+' min</p>'+
     '<p>'+esc(r.material)+' · '+esc(r.walls)+' 个构件</p>'+changesTable(r.changes)+
     '<p class="muted">'+esc(r.source_state)+' → '+esc(r.target_state)+'。物性取自该材料的保存版本。</p>'+
     Object.entries(r.origins).map(([f,v])=>'<p>规则来源　'+versionName(v)+'<br><small>'+esc(r.rules[f])+'</small></p>').join('')+
     '<button class="primary" data-confirm>确认保存并填回原格</button>';
   }
   find('confirm').onclick=async e=>{
    const btn=e.currentTarget,chosen=box.querySelector('[data-choice]:checked');
    const choice=r.kind==='existing'?(r.matches.length===1?r.matches[0]:chosen&&r.matches[Number(chosen.dataset.choice)]):null;
    if(r.kind==='existing'&&!choice){message('请选择要填入本格的版本。');return;}
    btn.disabled=true;find('back').disabled=true;message('正在保存…');
    let result;
    try{
     result=await api('/api/reading-collections',{...params,action:'confirm-design-cell',token:r.token,
      choice:choice?.ref||null});
    }catch(err){
     if(dialog.open&&seq===view){message(err.message);btn.disabled=false;find('back').disabled=false;}
     return;
    }
    // The old candidate button still pins the previous design revision until its next read completes.
    if(source){trigger.disabled=true;source.refreshQuestion?.();}
    try{
     if(linked){
      const request={...resume.matchRequest};
      if(!request.right&&cell===linked.edge[1]){request.right=result.cells[cell];delete request.target_recipe;}
      const matches=await api('/api/reading-collections',request);
      const updated=matches.designs.find(item=>item.id===result.id&&item.revision===result.revision);
      if(!updated)throw Error('请返回原追问核对更新后的设计。');
      linked=updated;resume.matchRequest=request;
     }
     st.catalog=null;await Promise.all([loadCatalog(),r.kind==='derive'?bootstrap():null]);
    }catch(err){
     if(dialog.open&&seq===view){box.textContent='工况已保存，请重新打开设计读取。';message(err.message);find('back').disabled=false;find('back').onclick=linked?()=>dialog.close():home;}
     return;
    }
    if(dialog.open&&seq===view){start(result);summary(r.kind==='derive'?'已保存独立方案并填回原格。':'已填入已有版本。',context);}
   };
  }catch(err){if(dialog.open&&seq===view){box.replaceChildren();message(err.message);}}
 }
 function summary(notice='',originCell=null){
  if(saved.material_scope){materialReport(true,notice,originCell);return;}
  const cells=slots(),pins=saved.cells,origin=get(saved.base),count=pins.filter(Boolean).length;
  const edges=cells.length===2?[[0,1]]:[[0,1],[2,3],[0,2],[1,3]];
  const groups=[[cells.map((_,i)=>i).join(','),'全部工况'],...(cells.length===4?edges.map(([a,b])=>[a+','+b,cells[a].label+' → '+cells[b].label]):[])];
  const pairs=edges.filter(([a,b])=>get(pins[a])&&get(pins[b])).map(([a,b])=>[a+','+b,cells[a].label+' → '+cells[b].label]);
  page('<button class="design-back" data-home>← 返回设计首页</button><h3>'+esc(saved.name)+'</h3><p class="muted">'+esc(origin?themeFacts([origin]):'起始版本暂不可读')+'</p>'+
   '<p>'+cells.length+' 项工况，已选 '+count+' 项版本。</p>'+
   '<label class="field" '+(groups.length===1?'hidden':'')+'>核对范围<select data-scope>'+options(groups,groups[0][0])+'</select></label><div class="actions"><button class="primary" data-inspect>核对已有结果与缺项</button><button data-region-library>已派生地区组</button></div><div data-report aria-live="polite"></div>'+
   '<details class="design-library"><summary>查看或调整设计</summary><ul>'+cells.map((c,i)=>'<li>'+esc(c.label)+' · '+esc(get(pins[i])?.status||(pins[i]?'来源暂不可读':'尚未选择版本'))+'</li>').join('')+'</ul><button data-edit>编辑设计</button></details>'+
   (pairs.length?'<details class="design-library"><summary>比较两项已选工况</summary><label class="field">比较方向<select data-pair>'+options(pairs,pairs[0][0])+'</select></label><button data-read>读取差异</button><div data-answer></div></details>':'')+
   (count>=2?'<details class="design-library"><summary>用于对比集</summary><button data-collect>用已选版本建立对比集</button></details>':'')+'<p role="status" data-note>'+esc(notice)+'</p>');
  find('home').hidden=Boolean(linked);
  if(linked)body.querySelectorAll('.design-library').forEach(section=>section.hidden=true);
  find('home').onclick=()=>{start(null);home();};
  find('edit').onclick=editQuestion;
  const matrix=saved.axes.length===2;
  const positionKey=JSON.stringify([saved.id,saved.revision,resume?.matchRequest||null]);
  const position=matrix?recentCandidate(designReadingPositions,positionKey,{},24):{};
  function request(select,button,box,loading,run,afterRender){
   let requestId=0;
   select.onchange=()=>{requestId++;box.replaceChildren();button.disabled=false;};
   button.onclick=async()=>{
    const id=++requestId;box.textContent=loading;button.disabled=true;
    try{const data=await run(select.value.split(',').map(Number));if(box.isConnected&&id===requestId){box.innerHTML=typeof data==='string'?data:data.html;afterRender?.(data);}}
    catch(err){if(box.isConnected&&id===requestId)box.textContent=err.message;}
    finally{if(id===requestId)button.disabled=false;}
   };
  }
  const scope=find('scope'),report=find('report'),inspect=find('inspect');
  find('region-library').onclick=()=>openDesignRegions(find('region-library'),saved,cells,{items:[]},[],get,true);
  const lastScope=originCell?.reviewId?originCell.scope:position.scope||originCell?.scope;
  if(groups.some(([value])=>value===lastScope))scope.value=lastScope;
  let restoring=position.scope===scope.value;
  function rememberScroll(){
   if(matrix&&report.querySelector('.design-matrix')&&body.offsetHeight)position.scroll=body.scrollTop;
  }
  body.onscroll=rememberScroll;
  scope.addEventListener('change',()=>{restoring=false;position.scope=scope.value;position.scroll=0;});
  function siteResult(site){
   const loads=site.loads;
   return '<p>'+esc(site.city)+' · '+(site.mode==='controlled'?'温控':'自然室温')+' · '+esc(site.status)+'</p>'+
    (loads?'<p class="muted">供暖 '+format(loads.heating_kWh,2)+' · 制冷 '+format(loads.cooling_kWh,2)+' · 合计 '+format(loads.total_kWh,2)+' kWh</p>':'');
  }
  function cellReport(item,commonSite){
   const pin=pins[item.cell],sites=item.sites,missing=sites.filter(s=>s.status==='已有方案，缺结果').length;
   const budgets=missing?(linked?.budgets?.[item.cell]||[]):[];
   const budgetButtons=budgets.map((r,i)=>'<button type="button" data-open-design-budget="'+item.cell+'" data-budget-index="'+i+'">打开已有预算'+(budgets.length>1?' · '+esc(r.created)+' · '+esc(r.id.slice(-8)):'')+'</button>').join('');
   const plan=budgetButtons||(!pin?'<button type="button" data-resolve-cell="'+item.cell+'">查找版本或预览派生</button>':missing?'<button type="button" data-plan-cell="'+item.cell+'">'+(linked?'准备输入与预算':'去计算此版本')+'</button>':'');
   const receipt=saved.cell_origins?.[item.cell];
   const history=receipt?'<details><summary>版本来源</summary>'+(receipt.kind==='derive'?
    '<p>派生自　'+versionName(receipt.source)+'</p>'+changesTable(receipt.changes):'<p>选用已有保存版本。</p>')+'</details>':'';
   const matrix=saved.axes.length===2;
   const site=sites.length===1?sites[0]:null;
   const loads=site?.loads;
   const details=matrix&&site?'<p class="matrix-status">'+(commonSite?'':esc(site.city+' · '+(site.mode==='controlled'?'温控':'自然室温')+' · '))+esc(site.status)+'</p>'+
    (loads?'<dl class="matrix-loads">'+[['合计',loads.total_kWh],['供暖',loads.heating_kWh],['制冷',loads.cooling_kWh]].map(([label,value])=>'<div><dt>'+label+'</dt><dd>'+format(value,2)+'</dd></div>').join('')+'</dl>':''):
    site?siteResult(site):sites.length?'<details><summary>地点与模式 · '+sites.length+'</summary>'+sites.map(siteResult).join('')+'</details>':'';
   const partial=plan&&missing<sites.length?'<p class="muted">计算安排将打开此版本的完整范围，请在预算中核对算例。</p>':'';
   return '<article class="design-slot'+(matrix&&plan?' matrix-actionable':'')+'" tabindex="-1" aria-label="'+esc(cells[item.cell].label)+'" data-report-cell="'+item.cell+'"><div>'+
    (matrix?(pin?'<small class="matrix-version">'+esc(themeVersion(pin))+'</small>':''):'<strong>'+esc(cells[item.cell].label)+'</strong>'+(pin?' · '+esc(themeVersion(pin)):''))+(sites.length!==1?'<p>'+esc(item.status||[...new Set(sites.map(s=>s.status))].join('、'))+'</p>':'')+
    details+history+partial+'</div>'+plan+'</article>';
  }
  report.onclick=async event=>{
   const budgetButton=event.target.closest('[data-open-design-budget]');
   if(budgetButton){
    const cell=Number(budgetButton.dataset.openDesignBudget);
    const review=linked.budgets[cell][Number(budgetButton.dataset.budgetIndex)];
    openQuestionBudget(budgetButton,pins[cell],review,dialog);return;
   }
   const empty=event.target.closest('[data-resolve-cell]');
   if(empty){await resolveCell(Number(empty.dataset.resolveCell),scope.value);return;}
   const button=event.target.closest('[data-plan-cell]');if(!button||button.disabled)return;
   const cell=Number(button.dataset.planCell),pin=pins[cell],seq=view;
   button.disabled=true;
   try{
    rsGuard();
    if(linked){
     const {designs}=await api('/api/comparison-designs');
     const current=designs.find(d=>d.id===saved.id);
     if(current?.revision!==saved.revision||themeKey(current.cells[cell])!==themeKey(pin))throw Error('本格已更新，请返回原追问重新核对。');
     if(!dialog.open||view!==seq)return;
    }
    const ok=await loadRecord(pin.id,pin.revision,()=>dialog.open&&view===seq&&button.isConnected);
    if(!ok)return;
    if(S.saved.id!==pin.id||S.saved.revision!==pin.revision)throw Error('读取的方案版本与本格不一致，请重新核对。');
    const context={id:saved.id,revision:saved.revision,cell,scope:scope.value,label:cells[cell].label};
    if(linked){
     if(!source?.open)throw Error('原追问已关闭，请重新打开。');
     openInputFlow(true,context,{source,designDialog:dialog});
    }else{dialog.close();openInputFlow(true,context);}
   }catch(e){message(e.message);}finally{button.disabled=false;}
  };
  request(scope,inspect,report,'正在核对结果…',async selected=>{
   const req={action:'inspect-design',id:saved.id,revision:saved.revision,selected};
   const result=matrix?await cachedCandidateRead(JSON.stringify(req),()=>api('/api/reading-collections',{...req,compare_edges:true,receipt:true})):
    await api('/api/reading-collections',req);
   const first=result.items.find(item=>item.sites.length)?.sites[0];
   const commonSite=matrix&&first&&result.items.every(({sites})=>!sites.length||(sites.length===1&&sites[0].site===first.site&&sites[0].mode===first.mode));
   const content=[];
   for(const item of result.items)content[item.cell]=cellReport(item,commonSite);
   const units=matrix&&result.items.some(item=>item.sites.some(s=>s.loads))?'显热需求 / kWh':'';
   const context=[commonSite&&first.city,commonSite&&(first.mode==='controlled'?'温控':'自然室温'),units].filter(Boolean).join(' · ');
   const html='<p><strong>已确认的缺项　'+result.missing_cases+' 个算例</strong></p>'+
    (context?'<p class="matrix-context">'+esc(context)+'</p>':'')+designCellLayout(saved.axes,content)+
    (selected.filter(i=>pins[i]).length>=2?'<div class="region-launch"><button type="button" data-expand-regions>扩展到其他地点</button></div>':'')+(matrix?'<section class="matrix-reading" data-differences></section>':'')+result.notices.map(n=>'<p>'+esc(n)+'</p>').join('');
   return {html,result};
  },({result})=>{
   const expand=report.querySelector('[data-expand-regions]');
   if(expand)expand.onclick=()=>openDesignRegions(expand,saved,cells,result,scope.value.split(',').map(Number),get);
   if(matrix)showDesignDifferences(report.querySelector('[data-differences]'),saved.axes,result,position);
   if(originCell){report.querySelector('[data-report-cell="'+originCell.cell+'"]')?.focus({preventScroll:restoring});originCell=null;}
   if(restoring)body.scrollTop=position.scroll||0;
   restoring=false;position.scope=scope.value;
  });
  inspect.click();
  if(pairs.length)request(find('pair'),find('read'),find('answer'),'正在读取差异…',async([a,b])=>{
   const data=await api('/api/compare/answer',{left:pins[a].id,left_revision:pins[a].revision,right:pins[b].id,right_revision:pins[b].revision,metric:'total'});
   return '<h4>'+esc(candidateQuestion(data))+'</h4><p>'+esc(data.question.basis)+'</p>'+pairAnswer(data);
  });
  if(find('collect'))find('collect').onclick=()=>{
   const initial={designName:saved.name,designMembers:pins.filter(Boolean)};
   dialog.addEventListener('close',()=>openTheme(trigger,'',initial),{once:true});dialog.close();
  };
 }
 start(null);
 if(!resume){home();return;}
 page('<p role="status">正在返回已保存的对照设计…</p>');
 Promise.all([api('/api/comparison-designs'),loadCatalog()]).then(([{designs}])=>{
  if(!dialog.open)return;
  const current=designs.find(d=>d.id===resume.id);
  if(!current)throw Error('原设计已不可用，请选择其他已保存的设计。');
  start(current);
  if((linked||resume.materialSite)&&current.revision!==resume.revision)throw Error('设计版本已更新，请返回原追问重新核对。');
  if(resume.materialSite){
   if(!current.material_scope)throw Error('此设计未保存材料版本与铺设范围。');
   const params={action:'read-material-scope',id:saved.id,revision:saved.revision};
   const position=recentCandidate(designReadingPositions,JSON.stringify(params),{},24);
   const meta=saved;
   Promise.all([api('/api/records/'+encodeURIComponent(meta.base.id)+'?revision='+meta.base.revision),
    api('/api/material-scope-design?'+new URLSearchParams({design:meta.id,revision:meta.revision}))]).then(([base,report])=>{
    if(!dialog.open||saved!==meta)return;
    if(!base.factors.scope.site_ids.includes(resume.materialSite))throw Error('该地点不在本设计的保存范围内。');
    position.site=resume.materialSite;showMaterialSites(base,report,position);
   }).catch(error=>{if(dialog.open)body.textContent=error.message;});
   return;
  }
  if(current.revision===resume.revision)summary('',resume);
  else summary('设计已有新版本，已重新核对当前工况。');
 }).catch(e=>{if(dialog.open){if(linked)body.textContent=e.message;else{home();message(e.message);}}});
}

async function openQuestionBudget(trigger,pin,review,designDialog){
 const dialog=readingDialog(trigger,'已有计算预算'),body=dialog.querySelector('.rs-month-body');
 dialog.querySelector('[data-close]').textContent='返回设计';
 const read=async()=>{
  body.textContent='正在核对已有预算与保存版本…';
  try{
   const plan=await api('/api/plan-workflow/preparation',{id:pin.id,revision:pin.revision,review:review.id});
   if(!dialog.open)return;
   if(plan.id!==review.id||plan.record_id!==pin.id||plan.revision!==pin.revision||plan.plan_sha256!==review.sha256)
    throw Error('原预算的版本或清单已变化，请返回原追问重新核对。');
   const budget=await readCalculationBudget(plan);
   if(!dialog.open)return;
   if(budget.id!==review.id||budget.plan_sha256!==review.sha256)throw Error('预算依据与原清单不一致。');
   body.innerHTML='<div class="actions"><button type="button" data-question-back>← 返回原追问</button></div><h3>'+esc(plan.record_name)+' · v'+esc(plan.revision)+'</h3><p>已准备 · 未提交 · '+esc(readableTime(plan.created))+'</p>'+
    calculationBudgetView(plan,budget,true)+'<details><summary>原预算编号与清单校验值</summary><p>'+esc(plan.id)+'</p><p>'+esc(plan.plan_sha256)+'</p></details>';
   const submit=body.querySelector('[data-question-submit]'),status=body.querySelector('[data-submit-status]');
   submit.onclick=async event=>{
    event.stopPropagation();if(submit.disabled)return;
    submit.disabled=true;status.textContent='正在核对原清单、结果保存位置与最新预算…';
    try{
     const restored=await api('/api/plan-workflow/preparation',{id:pin.id,revision:pin.revision,review:review.id});
     if(restored.id!==plan.id||restored.plan_sha256!==plan.plan_sha256||restored.record_id!==pin.id||restored.revision!==pin.revision)
      throw Error('原清单已变化，请返回追问重新核对。');
     const [latest]=await Promise.all([readCalculationBudget(restored,true),loadExecution()]);
     const source=document.querySelector('.group-candidates-dialog[open]');
     if(!dialog.open||!source?.reopenQuestion)return;
     if(latest.id!==restored.id||latest.plan_sha256!==restored.plan_sha256||!latest.storage?.destination)
      throw Error('结果保存位置或预算尚未核对，请重新读取。');
     suspendQuestionForBudget(source,designDialog,restored.id,dialog);
     showBudgetPage(restored,latest);
    }catch(err){if(dialog.open)status.textContent=err.message;}
    finally{submit.disabled=false;}
   };
   body.querySelector('[data-question-back]').onclick=()=>{dialog.close();designDialog.close();};
  }catch(e){if(dialog.open){body.innerHTML='<p role="alert">'+esc(e.message)+'</p><button type="button">重新读取</button>';body.querySelector('button').onclick=read;}}
 };
 await read();
}
