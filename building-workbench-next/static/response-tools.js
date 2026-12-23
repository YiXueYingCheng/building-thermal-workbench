'use strict';

async function copyChartQuestion(snapshot, confirmation){
 try{
  await navigator.clipboard.writeText(snapshot);
 }catch{
  const dialog=document.createElement('dialog');
  dialog.className='spectral-question';
  dialog.setAttribute('aria-label','复制图表提问资料');
  dialog.innerHTML='<header class="viewer-head"><h2>复制图表提问资料</h2><button type="button">返回图表</button></header><div class="spectral-question-body"><label>请使用系统复制或按 Ctrl+C<textarea readonly rows="12"></textarea></label></div>';
  const input=dialog.querySelector('textarea');
  input.value=snapshot;
  dialog.querySelector('button').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>dialog.remove(),{once:true});
  document.body.append(dialog);dialog.showModal();input.focus();input.select();
  return;
 }
 notice(confirmation);
}

// The monthly comparison and material charts share the same mouse-follow preference.
function responseFollowEnabled(){
 try{return localStorage.getItem('cm-follow-mouse')==='on';}catch{return false;}
}
function responsePin(key){
 if(!responseFollowEnabled())return null;
 try{return JSON.parse(sessionStorage.getItem(key));}catch{return null;}
}
function responseTrackingControl(){
 return '<label class="response-follow"><input type="checkbox" role="switch" aria-label="跟随鼠标"><span>跟随鼠标</span></label>';
}
function responseTracking(box,{key,scope,slider,selector,left,width,select}){
 const toggle=box.querySelector('.response-follow input');
 const saved=responsePin(key),matches=saved&&JSON.stringify(saved.scope)===JSON.stringify(scope)&&
   Number.isInteger(saved.index)&&saved.index>=0&&saved.index<=Number(slider.max);
 let follow=responseFollowEnabled(),pinned=Boolean(matches),last=matches?saved.index:null;
 function remember(index){
   try{
     if(pinned)sessionStorage.setItem(key,JSON.stringify({scope,index}));
     else sessionStorage.removeItem(key);
   }catch{}
   last=pinned?index:null;
 }
 function paint(){
   box.dataset.tracking=pinned?'pinned':follow?'following':'manual';
   toggle.checked=follow&&!pinned;
   toggle.nextElementSibling.textContent=pinned?'已固定':'跟随鼠标';
   for(const svg of box.querySelectorAll(selector)){
     svg.setAttribute('role',follow?'button':'img');
     if(follow){svg.setAttribute('tabindex','0');svg.setAttribute('aria-pressed',String(pinned));}
     else{svg.removeAttribute('tabindex');svg.removeAttribute('aria-pressed');}
   }
   box.querySelector('[data-tracking-hint]').textContent=pinned?'再点图表恢复跟随。':follow?'点击图表固定当前时刻。':'';
 }
 toggle.onchange=()=>{
   follow=toggle.checked;pinned=false;
   try{localStorage.setItem('cm-follow-mouse',follow?'on':'off');}catch{}
   remember(Number(slider.value));paint();
 };
 function bind(parent){
   for(const svg of parent.querySelectorAll(selector)){
     const pick=e=>{
       const matrix=svg.getScreenCTM();if(!matrix)return;
       const x=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse()).x;
       select(Math.max(0,Math.min(Number(slider.max),Math.round((x-left)*Number(slider.max)/width))));
     };
     const click=()=>{if(follow){pinned=!pinned;remember(Number(slider.value));paint();}};
     // A browser can round click coordinates even when its pointer events have subpixel precision.
     let press;
     svg.onpointerdown=e=>{if(e.isPrimary && e.button===0)press={clientX:e.clientX,clientY:e.clientY};};
     svg.onpointercancel=()=>{press=null;};
     svg.onpointermove=e=>{if(follow&&!pinned&&e.pointerType==='mouse')pick(e);};
     svg.onclick=e=>{
       if(e.detail)pick(press && Math.abs(press.clientX-e.clientX)<1 && Math.abs(press.clientY-e.clientY)<1 ? press : e);
       press=null;click();
     };
     svg.onkeydown=e=>{
       if(e.key==='Enter'||e.key===' '){e.preventDefault();if(!e.repeat)click();}
       if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
         e.preventDefault();select(Number(slider.value)+(e.key==='ArrowLeft'?-1:1));
       }
     };
   }
   paint();
 }
 bind(box);
 if(matches)select(saved.index);
 else if(saved)remember(null);
 return {bind,changed(index){if(pinned&&last!==index)remember(index);}};
}

function downloadResultCsv(filename, rows){
 const cell=value=>{
   let raw=value??'';
   if(typeof raw==='string' && /^[\s]*[=+@-]/.test(raw))raw="'"+raw;
   return '"'+String(raw).replaceAll('"','""')+'"';
 };
 const text=rows.map(row=>row.map(cell).join(',')).join('\r\n');
 const url=URL.createObjectURL(new Blob(['\uFEFF',text],{type:'text/csv;charset=utf-8'}));
 const a=document.createElement('a');a.href=url;a.download=filename.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_');
 a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function responseIntervals(native){
 return [native,...[5,10,15,30,60].filter(m=>m>native && m%native===0)];
}
function responseExportBar(native,selected){
 const intervals=responseIntervals(native);
 return '<div class="response-export"><label>导出步长 <select data-response-step>'+
   options(intervals.map(m=>[m,m===native?'原步长 · '+m+' 分钟':m+' 分钟均值']),intervals.includes(selected)?selected:native)+
   '</select></label><button class="primary" data-response-file="xlsx">导出 Excel（可编辑图表）</button>'+
   '<button data-response-csv data-response-file="csv">导出简表 CSV</button>'+
   '<details><summary>更多</summary><button data-response-file="full">完整 CSV（含来源）</button></details><small role="status"></small></div>';
}
function responseClock(minutes){
 return String(Math.floor(minutes/60)).padStart(2,'0')+':'+String(minutes%60).padStart(2,'0');
}
function responseMean(values,offset,count){
 if(count===1)return values[offset];
 let sum=0;
 for(let i=offset;i<offset+count;i++)sum+=values[i];
 return sum/count;
}
async function verifiedResponseDownload(button,check,save){
 const status=button.closest('.response-export').querySelector('[role=status]');
 button.disabled=true;status.textContent='正在核对结果版本…';
 try{
   const valid=await check();
   if(!button.isConnected || !button.closest('dialog')?.open)return;
   if(!valid)throw Error('结果来源已变化，请重新打开数据后导出。');
   await save();status.textContent=button.dataset.responseFile==='xlsx'?'已生成 Excel 工作簿':'已生成 CSV';
 }catch(e){status.textContent=e.message;}
 finally{button.disabled=false;}
}

// The timeline returns registered_status + summary_sha256. The wall reader
// returns status + sha256. Neither a chart nor a free-text note grants a use.
function responseOrigin(s){
 const status=s.registered_status??s.status,review=s.review_info,sha=s.summary_sha256??s.sha256;
 const valid=(status==='passed'||status==='reused')&&!s.pending_count;
 const scoped=valid&&review?.decision==='accepted_with_notes'&&typeof review.scope==='string'&&review.scope.trim();
 const automatic=valid&&review===null&&!s.acceptance_scope;
 let label='用途待核',scope='',limit='可查看原数据，使用前请核对原批次。';
 if(status==='review'){
   label='待复核';limit='可查看原数据，测点用途尚未确认。';
 }else if(scoped){
   const mode=review.acceptance_mode??review.user_decision?.acceptance_mode;
   label=mode==='bulk_force'?'用户强制采用（附说明）':'附说明采用';
   scope=review.scope;
   limit='可查看原数据，其他用途须另行核对。';
 }else if(automatic){
   label='自动核验通过';limit='';
 }
 if(status==='reused')label+='（复用）';
 const notice=label+(scope?' · 登记用途「'+scope+'」':'')+(limit?'。'+limit:'');
 const origin=s.batch+' · 算例索引 '+s.index;
 const fields=[['核验状态',label],['登记状态',status||'未提供'],['SQL SHA-256',s.sql_sha256]];
 if(limit)fields.push(['使用提示',limit]);
 if(scoped)fields.push(['登记用途',scope],['复核结论',review.label],['复核时间',review.reviewed_at],
   ['原结果 SHA-256',review.original_result_sha256],['复核依据 SHA-256',review.evidence_sha256]);
 const details=[['批次',s.batch],['算例索引',s.index],['结果 SHA-256',sha],...fields];
 return {notice,label,scope,limit,origin,sha,fields,details};
}
function responseProvenance(sides){
 const items=sides.map((s,i)=>{
   const r=responseOrigin(s),role=sides.length===1?'':i?'研究侧 · ':'基准侧 · ';
   const scope=r.scope.length>70?r.scope.slice(0,66)+'… 展开查看原用途':r.scope;
   const title=role+r.label+(scope?' · '+scope:'');
   return '<details class="response-source'+(r.limit?' response-limited':'')+'"><summary><strong>'+esc(title)+
     '</strong> · 来源'+(r.limit?'<span>'+esc(r.limit)+'</span>':'')+'</summary><dl>'+
     r.details.map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(String(v??'未提供'))+'</dd>').join('')+'</dl></details>';
 });
 return items.join('');
}
function responseQuestionSource(s){
 return responseOrigin(s).details.map(([k,v])=>k+' '+(v??'未提供')).join('\n');
}

function openResponseQuestion(snapshot,check,placeholder){
 const dialog=document.createElement('dialog');
 dialog.className='spectral-question';dialog.setAttribute('aria-labelledby','spectral-question-title');
 dialog.innerHTML='<header class="viewer-head"><h2 id="spectral-question-title">带着这张图问 AI</h2><button type="button" data-back>返回曲线</button></header>'+
   '<div class="spectral-question-body"><label>当前读数与来源<textarea readonly rows="13"></textarea></label>'+
   '<label>你想问什么？<textarea data-question rows="2" placeholder="'+esc(placeholder)+'"></textarea></label>'+
   '<div class="actions"><button type="button" class="primary" data-copy>复制提问资料</button><span role="status"></span></div></div>';
 const readings=dialog.querySelector('[readonly]'),question=dialog.querySelector('[data-question]'),status=dialog.querySelector('[role=status]');
 readings.value=snapshot;
 dialog.querySelector('[data-copy]').onclick=async e=>{
   const button=e.currentTarget;
   button.disabled=true;
   try{
     status.textContent='正在核对来源…';
     if(!(await check()))throw Error('结果来源已变化，请重新打开曲线。');
     if(!dialog.open)return;
     const note=question.value.trim(),content=note?snapshot+'\n\n我的问题\n'+note:snapshot;
     try{await navigator.clipboard.writeText(content);status.textContent='已复制，可以粘贴给 AI。';}
     catch{readings.value=content;readings.focus();readings.select();status.textContent='请按 Ctrl+C 或使用系统复制。';}
   }catch(error){status.textContent=error.message;}
   finally{button.disabled=false;}
 };
 question.oninput=()=>{readings.value=snapshot;status.textContent='';};
 dialog.querySelector('[data-back]').onclick=()=>dialog.close();
 dialog.addEventListener('close',()=>dialog.remove(),{once:true});
 document.body.append(dialog);dialog.showModal();question.focus();
}

// The same interval rows drive both file formats and every chart.
async function responseFile(format,file,rows,columns,dates,sources,sides){
 const origins=sides.map(responseOrigin);
 const prefix=i=>sides.length===1?'':i?'研究侧 · ':'基准侧 · ';
 if(format==='full'){
   origins.forEach((r,i)=>{
     rows[0].push(...r.fields.map(([name])=>prefix(i)+name));
     const values=r.fields.map(pair=>pair[1]);
     for(let j=1;j<rows.length;j++)rows[j].push(...values);
   });
   return downloadResultCsv(file+'.csv',rows);
 }
 const [day,start,end]=dates;
 const headers=['区间开始','区间结束',...columns.map(c=>c.label)];
 const data=rows.slice(1).map(r=>[r[day]+' '+r[start],r[end],...columns.map(c=>r[c.index])]);
 const notices=origins.map((r,i)=>prefix(i)+r.notice);
 if(format==='csv'){
   const refs=origins.map(r=>r.notice+' | '+r.origin+' | 结果 SHA-256 '+r.sha);
   headers.push(...origins.map((_,i)=>prefix(i)+'核验、用途与来源'));
   for(const row of data)row.push(...refs);
   return downloadResultCsv(file+'-简表.csv',[headers,...data]);
 }
 origins.forEach((r,i)=>{
   for(const [k,v] of r.fields)sources.push([prefix(i)+k,v??'未提供']);
   headers.push(prefix(i)+'核验与来源');
   const reference=r.label+' · '+r.origin+' · 详见「测点与来源」';
   for(const row of data)row.push(reference);
 });
 const charts=[];
 columns.forEach((c,i)=>{
   if(!c.chart)return;
   let g=charts.find(g=>g.title===c.chart);
   if(!g){g={title:c.chart,unit:c.unit,columns:[]};charts.push(g);}
   g.columns.push(i+2);
 });
 const resp=await fetch('/api/material-response/workbook',{method:'POST',headers:{'Content-Type':'application/json','X-Workbench-Token':S.boot.token},
   body:JSON.stringify({headers,rows:data,charts,sources,notices})});
 if(!resp.ok)throw Error((await resp.json()).error||'工作簿导出未完成。');
 const url=URL.createObjectURL(await resp.blob()),a=document.createElement('a');
 a.href=url;a.download=file.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_')+'.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

const responsePlans=new DialogReads(3);
let responsePlanPosition;
function openResponseFloor({key,read,walls,current,select}){
 const allowed=new Set(walls),dialog=document.createElement('dialog');
 dialog.className='response-floor';dialog.setAttribute('aria-label','从平面图选墙');
 dialog.innerHTML='<header class="viewer-head"><h2>从平面图选墙</h2><button data-floor-close>返回</button></header><div class="response-floor-body"></div>';
 const body=dialog.lastElementChild;
 document.body.append(dialog);dialog.showModal();
 let geometry,floor;
 function paint(){
   const mapped=geometry.walls.filter(w=>allowed.has(w.id)),onFloor=mapped.filter(w=>w.floor===floor);
   const levelOptions=geometry.floors.map(f=>[f.id,'第 '+(f.id+1)+' 层 · '+mapped.filter(w=>w.floor===f.id).length+' 面可选墙']);
   body.innerHTML='<div class="response-floor-tools"><label>楼层 <select data-response-floor>'+options(levelOptions,floor)+'</select></label><span>'+esc(geometry.building||'')+
     ' · 当前 '+esc(current)+'</span></div><p class="geometry-legend"><span class="geo-target">可选墙面</span><span class="geo-current">当前墙面</span></p>'+
     (onFloor.length?'':'<p>这层没有可选墙面。</p>')+
     '<div class="geometry-canvas">'+geometrySVG({data:geometry,floor,wall:current,room:null},allowed)+'</div>'+
     (mapped.length<allowed.size?'<p>有 '+(allowed.size-mapped.length)+' 面墙未能投影，可返回按墙号选择。</p>':'');
 }
 async function load(){
   body.textContent='正在读取建筑平面…';
   try{
     geometry=await responsePlans.read(key,read);
     if(!dialog.open)return;
     if(!geometry?.floors?.length)throw Error(geometry?.note||'该建筑没有可显示的楼层。');
     floor=responsePlanPosition?.key===key && responsePlanPosition.current===current?responsePlanPosition.floor:
       (geometry.walls.find(w=>w.id===current)?.floor??0);
     paint();
   }catch(error){
     if(dialog.open)body.innerHTML='<p role="alert">'+esc(error.message)+'</p><button data-floor-retry>重新读取</button>';
   }
 }
 dialog.addEventListener('change',e=>{
   if(e.target.matches('[data-response-floor]')){floor=Number(e.target.value);paint();body.querySelector('select').focus();}
 });
 function choose(node){
   const id=node?.dataset.responseWall;
   if(!allowed.has(id))return;
   dialog.close();select(id);
 }
 dialog.addEventListener('click',e=>{
   if(e.target.closest('[data-floor-close]'))dialog.close();
   else if(e.target.closest('[data-floor-retry]'))void load();
   else choose(e.target.closest('[data-response-wall]'));
 });
 dialog.addEventListener('keydown',e=>{
   const wall=e.target.closest('[data-response-wall]');
   if(wall && ['Enter',' '].includes(e.key)){e.preventDefault();choose(wall);}
 });
 dialog.addEventListener('close',()=>{
   if(Number.isInteger(floor))responsePlanPosition={key,current,floor};
   dialog.remove();
 },{once:true});
 void load();
}
function resultFloorPlan(ref,token,walls,current,select){
 openResponseFloor({key:JSON.stringify([ref,token]),read:()=>api('/api/material-response/floor-plan',ref),walls,current,select});
}

let responseSiteSelection;
function responseActions(d,row){
 if(!row)return '';
 const buttons=[];
 if(d.material_response_available && row.status==='paired' && [row.left_evidence,row.right_evidence].every(e=>e?.kind==='execution'))
   buttons.push('<button data-research-response>日照分段汇总</button>');
 if(row.status==='paired'){
   const refs=[row.left_evidence,row.right_evidence];
   if(refs.every(e=>e?.kind==='execution') && row.left_step_minutes===row.right_step_minutes)
     buttons.push(spectralOpenButton(refs,true));
   const sides=['left','right'].filter(s=>row[s+'_spectral_variant'] && row[s+'_evidence']?.kind==='execution');
   if(sides.length && (sides.length===1 || row.left_step_minutes===row.right_step_minutes))
     buttons.push(spectralOpenButton(sides.map(s=>row[s+'_evidence']),false,sides.length===1?(sides[0]==='left'?'基准侧':'研究侧'):''));
 }
 for(const side of ['left','right']){
   const e=row[side+'_evidence'];
   if(e?.kind==='execution' && e.result_sha256 && window.explorerEntry)
     buttons.push(explorerEntry(e,side==='left'?'参考':'研究'));
   if(row[side+'_stack_response'] && e?.kind==='execution')buttons.push('<button data-stack-open data-batch="'+esc(e.batch_id)+'" data-index="'+esc(e.index)+'">'+(side==='left'?'基准':'研究')+' · 分层测点</button>');
 }
 return buttons.join('');
}
function spectralSideNote(row){
 const only=['left','right'].filter(s=>row[s+'_spectral_variant'] && row[s+'_evidence']?.kind==='execution');
 if(row.status!=='paired'||only.length!==1)return '';
 const other=only[0]==='left'?'right':'left',label=other==='left'?'基准侧':'研究侧';
 const reason=S.resultComparison?.record_details?.[other]?.original_envelope?
   label+'采用原墙构造，没有 PE 覆盖层和下层发射层，因此没有覆盖层温度或透过 PE 的散热量。':
   label+'没有可读取的逐步辐射材料响应。';
 return '<details><summary>为什么逐墙材料响应只显示一侧？</summary><p>'+reason+' 同一墙面的表面温度、导热和所属房间室温可在「墙面测点」中逐项核对保存频率。</p></details>';
}
function materialResponseControls(d){
 const sites=d.sites.filter(row=>responseActions(d,row));
 if(!sites.length)return '';
 const key=d.dataset_sha256;
 const selected=sites.find(row=>responseSiteSelection?.key===key && responseSiteSelection.site===row.site_id)||sites[0];
 const selector=sites.length===1?'<span class="response-city">'+esc(selected.city)+'</span>':
   '<label>地点 <select data-response-site>'+options(sites.map(row=>[row.site_id,row.city]),selected.site_id)+'</select></label>';
 return '<section class="response-tools" aria-label="材料响应" data-site="'+esc(selected.site_id)+'"><div class="response-tools-title"><h3>材料响应</h3>'+selector+'</div><div class="response-tool-actions">'+responseActions(d,selected)+'</div><div data-response-why>'+spectralSideNote(selected)+'</div></section>';
}
document.addEventListener('change',e=>{
 if(!e.target.matches('[data-response-site]'))return;
 const d=S.comparisonData,row=d.sites.find(r=>r.site_id===e.target.value);
 if(!row)return;
 responseSiteSelection={key:d.dataset_sha256,site:row.site_id};
 const box=e.target.closest('.response-tools');
 box.dataset.site=row.site_id;box.querySelector('.response-tool-actions').innerHTML=responseActions(d,row);
 box.querySelector('[data-response-why]').innerHTML=spectralSideNote(row);
});

// Drafts are confined to a single document and reading. They never become URL or CSV data.
const chartPrompts=(()=>{
 const drafts=new Map();
 function box(id,placeholder){
  return `<label class="chart-prompt"><span>我的问题 <small>可选</small></span><textarea id="${id}" rows="2" maxlength="1000" placeholder="${esc(placeholder)}"></textarea></label>`;
 }
 function bind(input,identity){
  if(!input)return;
  const key=JSON.stringify(identity);
  if(input.dataset.scope===key)return;
  input.dataset.scope=key;
  input.value=drafts.get(key)||'';
  input.oninput=()=>{
   drafts.delete(key);
   if(input.value)drafts.set(key,input.value);
   if(drafts.size>64)drafts.delete(drafts.keys().next().value);
  };
 }
 function attach(snapshot,input){
  const q=input?.value.trim();
  return q?'我的问题：'+q+'\n\n所选读数与依据\n'+snapshot:snapshot;
 }
 return {box,bind,attach};
})();
