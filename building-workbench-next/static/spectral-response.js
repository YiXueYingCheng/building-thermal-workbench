'use strict';
const spectralInventories=new RecentViewReader(), spectralReads=new DialogReads(8);
const spectralRoomReads=new DialogReads(6);
const spectralEndpoint='/api/material-response/spectral';
let spectralView;

function spectralRefs(evidence){
 return evidence.map(e=>({batch:e.batch_id,index:e.index,sha256:e.result_sha256}));
}
function spectralOpenButton(evidence,general=false,role=''){
 return '<button '+(general?'data-wall-observe':'data-spectral-open')+'="'+esc(JSON.stringify(spectralRefs(evidence)))+'" data-response-role="'+esc(role)+'">'+(general?'外墙与屋面测点':'逐墙材料响应')+(role?'（仅'+esc(role)+'）':'')+'</button>';
}
function spectralDialog(){
 let dialog=document.getElementById('spectral-response');
 if(dialog)return dialog;
 dialog=document.createElement('dialog');dialog.id='spectral-response';dialog.setAttribute('aria-labelledby','spectral-title');
 dialog.innerHTML='<header class="viewer-head"><div><h2 id="spectral-title">材料响应</h2><p data-spectral-context></p></div><button data-spectral-close>关闭</button></header><div class="spectral-body"></div>';
 document.body.append(dialog);
 return dialog;
}
function spectralError(box,error,op){
 box.innerHTML='<p role="alert">'+esc(error.message)+'</p><button data-spectral-retry="'+op+'">重新读取</button>';
}
async function openSpectral(refs,general=false,role=''){
 const dialog=spectralDialog(),body=dialog.querySelector('.spectral-body'),key=JSON.stringify([refs,general,role]);
 if(spectralView?.key!==key){
   spectralView={key,refs,general,role,sequence:0,index:0,fields:Object.keys(wallMetrics)};
   dialog.querySelector('h2').textContent=general?'外墙与屋面测点':'材料响应';
   dialog.querySelector('[data-spectral-context]').textContent='';body.textContent='正在核对材料结果…';
 }
 const v=spectralView;
 if(!dialog.open)dialog.showModal();
 try{
   const receipt=await spectralInventories.read(key,false,async known=>{
     const data=await api(spectralEndpoint,{results:refs,known,general});
     return {view_token:data.view_token,summary:data.unchanged?undefined:data};
   });
   if(v!==spectralView || v.token===receipt.view_token && body.querySelector('[data-spectral-wall]'))return;
   const meta=receipt.summary,dates=stackDates(meta.period);
   v.meta=meta;v.token=meta.view_token;v.wall=meta.selected_walls?.[0]||meta.walls[0];v.date=dates.length>1 && dates.length<=7?'all':dates[0][0];v.index=0;
   v.frequency=meta.point_frequencies?.[v.wall]||meta.frequencies?.[0]||'Zone Timestep';
   if(meta.bookmark&&meta.walls.includes(meta.bookmark.wall)){
     v.wall=meta.bookmark.wall;v.date=switchStamp(meta.period,meta.bookmark.offset)[0];
     v.index=Math.floor((meta.bookmark.offset%1440)/(v.frequency==='Hourly'?60:meta.step_minutes));
     v.initialSwitch=meta.bookmark.offset;
   }
   const ranges=dates.length>1 && dates.length<=7?[['all','整个时段（'+dates.length+' 天）'],...dates]:dates;
   v.pinKey='material-pin:'+JSON.stringify([meta.view_token,general,role]);
   const scope=responsePin(v.pinKey)?.scope;
   if(scope&&meta.walls.includes(scope.wall)&&ranges.some(([day])=>day===scope.date)&&
      (general?meta.frequencies.includes(scope.frequency):scope.frequency===v.frequency)){
     v.wall=scope.wall;v.date=scope.date;v.frequency=scope.frequency;
   }
   dialog.querySelector('[data-spectral-context]').textContent=(role?'仅'+role+'有此类逐墙材料响应 · ':'')+meta.sides.map(s=>s.name).join('　／　');
   body.innerHTML=responseProvenance(meta.sides)+(general&&!meta.frequencies.length?'<p>这份结果没有保存表面或热区的逐时、逐步测点数据。选择表面可查看各项实际登记的频率。</p>':'')+'<div class="spectral-controls"><label>'+(general?'观测表面':'墙面')+' <select data-spectral-wall>'+spectralSurfaceOptions(meta,v.wall)+'</select></label><strong data-spectral-location></strong><button data-spectral-floor>从平面图选墙</button>'+
     '<label>时段 <select data-spectral-date>'+options(ranges,v.date)+'</select></label><span>'+esc(meta.city)+'</span>'+
     (general?(meta.frequencies.length?'<label>已存频率 <select data-observed-frequency>'+options(meta.frequencies.map(f=>[f,f==='Hourly'?'逐时':'每 '+meta.step_minutes+' 分钟']),v.frequency)+'</select></label>':''):'<span>每 '+meta.step_minutes+' 分钟</span>')+'</div><div data-spectral-detail></div>';
   if(meta.bookmark_issue){
     const warning=document.createElement('p');warning.className='warning';warning.textContent=meta.bookmark_issue;body.prepend(warning);
   }
   await loadSpectral(v);
 }catch(error){if(v===spectralView){v.sequence++;spectralError(body,error,'open');}}
}
async function spectralRange(cache,req){
   const key=JSON.stringify(req),full=cache.entries.get(JSON.stringify({...req,date:'all'}));
   if(cache.entries.get(key)?.ready || (req.date!=='all' && full?.ready)){
     if(!(await api(spectralEndpoint,{results:req.results,general:req.general,known:req.view_token})).unchanged)throw Error('结果来源已变化，请重新打开。');
   }
   let data;
   if(req.date!=='all' && full){
     const entire=await full.promise,i=entire.dates.indexOf(req.date),n=1440/entire.step_minutes;
     if(i<0)throw Error('所选日期超出已读时段。');
     data={...entire,dates:[req.date],points:n,sides:entire.sides.map(s=>({...s,values:Object.fromEntries(
       Object.entries(s.values).map(([field,values])=>[field,values.slice(i*n,(i+1)*n)]))}))};
   }else data=await cache.read(key,()=>api(spectralEndpoint,req));
   if(data.view_token!==req.view_token || data.wall!==req.wall)throw Error('结果来源已更新，请重新打开。');
   return data;
}
function spectralSurfaceOptions(meta,current){
 if(!Object.keys(meta.roofs||{}).length)return options(meta.walls.map(w=>[w,w]),current);
 const group=(label,items)=>items.length?'<optgroup label="'+label+'">'+options(items,current)+'</optgroup>':'';
 return group('外墙',meta.walls.filter(w=>!Object.hasOwn(meta.roofs,w)).map(w=>[w,w]))+
   group('屋面',meta.walls.filter(w=>Object.hasOwn(meta.roofs,w)).map(w=>[w,'屋面 '+w+' · '+meta.roofs[w]]));
}
function roomLabel(room){
 if(!room?.zone)return '房间归属未核实';
 return (room.floor?'第 '+room.floor+' 层':'楼层未核实')+' · '+room.zone;
}
async function loadSpectral(v){
 const seq=++v.sequence,d=spectralDialog(),box=d.querySelector('[data-spectral-detail]');
 const req={results:v.refs,view_token:v.token,wall:v.wall,date:v.date};
 if(v.general)Object.assign(req,{general:true,frequency:v.frequency});
 const roof=Object.hasOwn(v.meta.roofs||{},v.wall);
 d.querySelector('[data-spectral-floor]').hidden=roof;
 box.textContent='正在读取所选表面的测点结果…';d.querySelector('[data-spectral-location]').textContent='';
 v.data=null;v.roomData=null;v.roomPending=null;v.tracking=null;
 try{
   const data=await spectralRange(spectralReads,req);
   if(v!==spectralView || seq!==v.sequence)return;
   const labels=data.sides.map(side=>roomLabel(side.room));
   d.querySelector('[data-spectral-location]').textContent=new Set(labels).size===1?labels[0]:labels.join(' ／ ');
   v.data=data;drawSpectral(v,box);
 }catch(error){if(v===spectralView && seq===v.sequence)spectralError(box,error,'day');}
}
const spectralPanels=[
 {title:'材料温度',unit:'°C',fields:['cover','surface']},
 {title:'8–13 µm 向天空的净散热',unit:'W/m²',fields:['sky'],sign:'正值向天空散热'},
 {title:'墙体内表面导热',unit:'W/m²',fields:['inward'],sign:'正值向室内，负值向墙内'}
];
function spectralLines(data,panel,v){
 const lines=[];
 const pairedMeasurements=v.general && data.sides.filter(side=>panel.fields.some(field=>v.fields.includes(field) && side.values[field]?.length)).length>1;
 const repeated=data.sides.length===2 && data.sides[0].variant===data.sides[1].variant;
 for(const [i,s] of data.sides.entries()){
   const covered=s.variant==='covered', prefix=s.variant==='broadband'?'宽带面':covered?'PE':'裸露发射面';
   const side=data.sides.length===2?(i?'研究 · ':'基准 · '):'';
   for(const field of panel.fields){
     if(!s.values[field])continue;
     if(v.general){
       if(v.fields.includes(field))lines.push({label:(data.sides.length===1?'':i?'研究 · ':'基准 · ')+wallMetrics[field],style:(i?'pe':pairedMeasurements?'baseline':'observation')+({inside:' bare',air:' cover'}[field]||''),values:s.values[field]});
       continue;
     }
     const label=field==='cover'?'PE 覆盖层':field==='surface'&&covered?'下层发射层':field==='sky'&&covered?'发射层透过 PE':prefix;
     const style=(repeated?i===0:s.variant==='broadband')?'baseline':s.variant==='bare'?'bare':'pe';
     lines.push({label:side+label,style:style+(field==='cover'?' cover':''),values:s.values[field]});
   }
 }
 return lines;
}
function spectralGraph(lines,data,panel,scaleLines=lines,states=null){
 let low=Infinity,high=-Infinity;
 for(const line of scaleLines)for(const value of line.values){low=Math.min(low,value);high=Math.max(high,value);}
 if(!scaleLines.length){low=0;high=1;}
 if(panel.sign){low=Math.min(0,low);high=Math.max(0,high);}
 const span=high-low || 1, magnitude=10**Math.floor(Math.log10(span/3));
 const step=[1,2,5,10].map(x=>x*magnitude).find(x=>x>=span/3);
 const bottom=Math.floor(low/step)*step,top=Math.max(bottom+step,Math.ceil(high/step)*step);
 const x=i=>55+745*i/Math.max(1,data.points-1),y=value=>7+68*(top-value)/(top-bottom);
 let svg='';
 if(states){
   let start=0;
   for(let i=1;i<=states.length;i++){
     if(i<states.length && states[i]===states[start])continue;
     const left=x(Math.max(0,start-.5)),right=x(Math.min(states.length-1,i-.5));
     svg+='<rect class="room-band state-'+states[start]+'" x="'+left+'" y="7" width="'+(right-left)+'" height="68"/>';
     start=i;
   }
 }
 for(let i=0;lines.length && i<=Math.round((top-bottom)/step);i++){
   const val=bottom+i*step,yy=y(val);
   svg+='<line class="'+(Math.abs(val)<step/100?'zero':'grid')+'" x1="55" x2="800" y1="'+yy+'" y2="'+yy+'"/><text x="48" y="'+(yy+4)+'" text-anchor="end">'+Number(val.toPrecision(5))+'</text>';
 }
 for(const line of lines){
   const path=line.values.map((v,i)=>(i?'L':'M')+x(i).toFixed(2)+' '+y(v).toFixed(2)).join(' ');
   svg+='<path class="series '+line.style+'" d="'+path+'"/>';
 }
 const perDay=1440/data.step_minutes;
 const ticks=data.dates.length>1?data.dates.map((d,i)=>[i*perDay,d]):[0,6,12,18].map(h=>[h*60/data.step_minutes,h+':00']);
 for(const [i,label] of ticks)svg+='<text x="'+x(i)+'" y="94">'+esc(label)+'</text>';
 svg+='<text x="800" y="94" text-anchor="end">24:00</text><line data-spectral-cursor y1="5" y2="77"/>';
 return '<svg viewBox="0 0 815 99" role="img" aria-label="'+esc(panel.title+'时间曲线')+'">'+svg+'</svg>';
}
const roomModes=['停机','供暖','制冷'];
function updateRoomExport(v,box){
 for(const btn of box.querySelectorAll('[data-response-file]'))btn.disabled=(!!v.showRoom && !v.roomData)||!v.lines.some(lines=>lines.length);
}
async function showRoomControls(v,box){
 const wallData=v.data,details=box.querySelector('[data-spectral-room]'),slot=details.querySelector('[data-room-content]');
 if(v.roomPending===wallData || v.roomData)return;
 v.roomPending=wallData;slot.textContent='正在读取这个房间的逐步温控记录…';
 try{
   const data=await spectralRange(spectralRoomReads,{results:v.refs,view_token:v.token,wall:v.wall,date:v.date,room_controls:true});
   if(spectralView!==v || v.data!==wallData)return;
   if(data.points!==wallData.points || data.step_minutes!==wallData.step_minutes ||
      data.dates.join()!==wallData.dates.join() || data.sides.length!==wallData.sides.length ||
      data.sides.some((s,i)=>s.sha256!==wallData.sides[i].sha256 || s.room.zone!==wallData.sides[i].room.zone)){
     throw Error('房间记录与当前墙面的来源或时段不一致。');
   }
   v.roomData=data;
   const panels=data.sides.map((s,i)=>s.values.air?[{values:s.values.air,style:data.sides.length>1 && !i?'baseline':'pe'}]:[]);
   slot.innerHTML='<div class="room-key">'+roomModes.map((m,i)=>'<span><i class="room-band state-'+i+'"></i>'+m+'</span>').join('')+'</div>'+
     data.sides.map((s,i)=>'<section class="room-side"><h4>'+esc(s.name)+'</h4><div data-room-status="'+i+'"></div>'+
       (s.values.air||s.values.state?spectralGraph(panels[i],data,{title:'房间空气温度与温控状态'},panels.flat(),s.values.state):'')+
       s.notes.map(n=>'<small>'+esc(n)+'</small>').join('')+'</section>').join('');
   v.tracking?.bind(slot);updateRoomExport(v,box);moveSpectral(v,v.index);
 }catch(error){
   if(spectralView!==v || v.data!==wallData)return;
   v.roomData=null;slot.innerHTML='<p role="alert">'+esc(error.message)+'</p><button data-room-retry>重新读取房间记录</button>';
   slot.querySelector('button').onclick=()=>showRoomControls(v,box);
 }finally{if(v.roomPending===wallData)v.roomPending=null;}
}
function wallOtherFrequency(v){
 return v.frequency==='Hourly'?'Zone Timestep':'Hourly';
}
function wallOtherLabel(v){
 return wallOtherFrequency(v)==='Hourly'?'逐时':'每 '+v.meta.step_minutes+' 分钟';
}
function wallFieldState(v,field){
 const sides=v.data.sides;
 const absent=sides.filter(s=>!s.values[field]);
 if(!absent.length)return '';
 const label=absent.length===1&&sides.length===2?(absent[0]===sides[0]?'基准侧':'研究侧'):'';
 const labels=absent.map(s=>{
   const f=s.saved_frequencies[field];
   if(f===null)return '房间待核实';
   if(!f?.length)return '未记录';
   if(f.includes(wallOtherFrequency(v)))return '有'+wallOtherLabel(v)+'记录';
   return f.every(k=>['Daily','Monthly','Run Period'].includes(k))?'仅有汇总':'见保存明细';
 });
 return '（'+label+[...new Set(labels)].join(' / ')+'）';
}
function wallFrequencyHint(v){
 const other=wallOtherFrequency(v);
 if(!v.meta.frequencies?.includes(other))return '';
 const fields=Object.keys(wallMetrics).filter(field=>v.data.sides.some(s=>
   !s.values[field]&&s.saved_frequencies[field]?.includes(other)));
 if(!fields.length)return '';
 return '<div class="wall-frequency-note"><span>'+esc(fields.map(f=>wallMetrics[f]).join('、'))+
  '另有'+esc(wallOtherLabel(v))+'记录。切换后只显示所选频率。</span>'+
  '<button type="button" data-use-frequency="'+other+'">查看'+esc(wallOtherLabel(v))+'记录</button></div>';
}
function wallOutputCoverage(v,hasCurves){
 const sides=v.data.sides,step=v.meta.step_minutes;
 const labels={'Zone Timestep':'每 '+step+' 分钟',Hourly:'逐时',Daily:'逐日',Monthly:'逐月','Run Period':'时段汇总'};
 const sideName=i=>sides.length===1?'本批次':i?'研究侧':'基准侧';
 const cells=Object.entries(wallMetrics).map(([field,name])=>{
   const columns=sides.map(s=>{
     const freq=s.saved_frequencies[field];
     if(!freq?.length)return '<td class="coverage-empty">'+(freq===null?'房间待核实':'未记录')+'</td>';
     const ordered=[...Object.keys(labels).filter(f=>freq.includes(f)),...freq.filter(f=>!labels[f])];
     const fine=ordered.find(f=>f===v.frequency)||ordered.find(f=>f==='Zone Timestep'||f==='Hourly');
     const summaryOnly=ordered.every(f=>['Daily','Monthly','Run Period'].includes(f));
     const primary=fine||(summaryOnly?null:ordered[0]);
     const other=ordered.filter(f=>f!==primary).map(f=>labels[f]||f);
     return '<td><span class="coverage-value '+(fine?'coverage-detail':'coverage-aggregate')+'">'+esc(primary?labels[primary]||primary:'仅有汇总')+'</span>'+
       (other.length?'<small>'+esc(other.join(' · '))+'</small>':'')+'</td>';
   });
   return '<tr><th scope="row">'+esc(name)+'</th>'+columns.join('')+'</tr>';
 }).join('');
 return '<details data-observation-coverage'+((v.showCoverage??!hasCurves)?' open':'')+'><summary>测点保存明细<span class="coverage-wall">'+esc(v.wall)+'</span></summary>'+
   '<table aria-label="'+esc(v.wall)+' 的测点保存频率"><thead><tr><th scope="col">观测量</th>'+sides.map((s,i)=>'<th scope="col">'+sideName(i)+'</th>').join('')+'</tr></thead><tbody>'+cells+'</tbody></table>'+
   '<div class="coverage-foot"><p>本次每 '+step+' 分钟求解一次。可切换实际保存的频率，逐时均值和汇总值无法还原更细的曲线。</p></div></details>';
}
function spectralInterval(data,index){
 const minute=index*data.step_minutes,day=data.dates[Math.floor(minute/1440)],start=minute%1440;
 return day+' '+responseClock(start)+'–'+responseClock(start+data.step_minutes);
}
function spectralQuestion(v){
 const {data,index}=v;
 const text=[(v.general?'表面测点':'逐墙材料响应')+' · '+data.city+' · '+data.wall,
   '图上时段 '+data.dates[0]+' 至 '+data.dates.at(-1)+'，当前游标 '+spectralInterval(data,index),
   '求解步长 '+v.meta.step_minutes+' 分钟，本图每 '+data.step_minutes+' 分钟一条。'];
 const inward=!v.general||v.fields.includes('inward');
 const includeSky=!v.general&&data.sides.some(s=>s.values.sky);
 if(inward&&data.sides.some(s=>s.values.inward))text.push('内表面导热以向相邻热区为正、向构件内部为负，单位 W/m²。');
 if(includeSky)text.push('8–13 µm 净散热以向天空为正，单位 W/m²。');
 const value=(n,unit)=>Number.isFinite(n)?n.toFixed(2)+' '+unit:'缺少读数';
 data.sides.forEach((s,i)=>{
   const role=data.sides.length===2?(i?'研究侧':'基准侧'):(v.role||'本批次');
   text.push('',role+' · '+s.name+' · '+roomLabel(s.room),responseOrigin(s).notice);
   const fields=v.general?v.fields:['cover','surface','sky','inward'];
   const names=v.general?wallMetrics:{
     cover:'PE 覆盖层温度',surface:s.variant==='covered'?'下层发射层温度':'外露表面温度',
     sky:s.variant==='covered'?'发射层透过 PE 的净散热':'向天空的净散热',inward:'内表面导热'
   };
   for(const key of fields){
     if(!s.values[key]&&!v.general)continue;
     text.push(names[key]+' '+value(s.values[key]?.[index],['inward','sky'].includes(key)?'W/m²':'°C'));
   }
   const room=v.showRoom&&v.roomData?.sides[i];
   if(room){
     const a=room.values;
     const readings=[a.state&&roomModes[a.state[index]],a.air&&'室温 '+value(a.air[index],'°C'),
       a.heating&&'供暖 '+value(a.heating[index],'kW'),a.cooling&&'制冷 '+value(a.cooling[index],'kW')].filter(Boolean);
     text.push('同期房间温控 · '+(readings.join('，')||'此结果缺少记录'));
   }
 });
 if(!v.general&&!(v.showRoom&&v.roomData))text.push('','这份摘录未包含同期房间温控记录。');
 if(inward&&data.sides.some(s=>s.values.inward)){
   if(data.sides.length===2&&data.sides.every(s=>Number.isFinite(s.values.inward?.[index])))
     text.push('当前内表面导热差值（基准 − 研究） '+value(data.sides[0].values.inward[index]-data.sides[1].values.inward[index],'W/m²'));
   text.push('','游标附近的内表面导热（W/m²），列顺序同上');
   for(let i=Math.max(0,index-2);i<=Math.min(data.points-1,index+2);i++){
     const readings=data.sides.map(s=>Number.isFinite(s.values.inward?.[i])?s.values.inward[i].toFixed(2):'缺少读数');
     text.push(spectralInterval(data,i)+'  '+readings.join('  /  ')+(i===index?'  ← 游标':''));
   }
 }
 text.push('','计算结果来源');
 data.sides.forEach((s,i)=>text.push((data.sides.length===1?'':i?'研究侧 · ':'基准侧 · ')+s.name,responseQuestionSource(s)));
 return text.join('\n');
}
function spectralSourceCurrent(v,data){
 return api(spectralEndpoint,{results:v.refs,general:v.general,known:data.view_token})
   .then(r=>r.unchanged&&v.data===data&&v===spectralView);
}
function openSpectralQuestion(v){
 const data=v.data;
 openResponseQuestion(spectralQuestion(v),()=>spectralSourceCurrent(v,data),'例如：为什么这面墙夜间的热流会改变方向？');
}
function drawSpectral(v,box){
 const data=v.data;
 const roof=Object.hasOwn(v.meta.roofs||{},v.wall);
 const panels=v.general?[{title:roof?'屋面与相邻热区温度':'墙面与房间温度',unit:'°C',fields:['outside','inside','air']},
   roof?{title:'屋面内表面导热流密度',unit:'W/m²',fields:['inward'],sign:'正值传向相邻热区，负值传向屋面内部'}:spectralPanels[2]]:spectralPanels;
 v.lines=panels.map(p=>spectralLines(data,p,v));
 const opts=v.general?'<div class="spectral-controls">'+Object.entries(wallMetrics).map(([f,label])=>{
   const n=data.sides.filter(s=>s.values[f]).length;
   return '<label><input type="checkbox" data-observed-field="'+f+'"'+(n&&v.fields.includes(f)?' checked':'')+(n?'':' disabled')+'> '+label+
     esc(wallFieldState(v,f))+'</label>';
 }).join('')+'</div>'+wallFrequencyHint(v):'';
 const missing=v.general&&data.sides.length===2?data.sides.flatMap((s,i)=>Object.keys(s.values).length?[]:[(i?'研究侧':'基准侧')+'在当前保存频率下缺少所选表面和所属热区的测点记录。']).join(''):'';
 const hasCurves=data.sides.some(s=>Object.keys(s.values).length);
 box.innerHTML=(missing?'<p data-observation-gap>'+esc(missing)+'</p>':'')+(v.general?wallOutputCoverage(v,hasCurves)+'<div data-switch-host></div>':'')+opts+(v.general&&!hasCurves?'':'<div class="spectral-time"><div class="spectral-time-head"><label for="spectral-time-slider">查看时刻 <output data-spectral-clock></output></label>'+(v.lines.some(lines=>lines.length)?'<button type="button" data-spectral-question>带着这张图问 AI</button>':'')+'</div><input id="spectral-time-slider" aria-label="联动时间游标" data-spectral-slider type="range" min="0" max="'+(data.points-1)+'" step="1"></div>'+
   panels.map((panel,i)=>!v.lines[i].length?'':'<section class="spectral-panel"><div class="spectral-heading"><h3>'+panel.title+' <small>/ '+panel.unit+'</small></h3>'+
      (panel.sign?'<small>'+panel.sign+'</small>':'')+'</div><dl class="spectral-legend">'+v.lines[i].map((line,j)=>
      '<div><dt><i class="'+line.style+'"></i>'+esc(line.label)+'</dt><dd><b data-sp-value="'+i+'-'+j+'"></b></dd></div>').join('')+
      (panel.fields.includes('inward')&&data.sides.length===2&&data.sides.every(s=>s.values.inward)?'<div><dt>差值（基准 − 研究）</dt><dd><b data-inward-difference></b></dd></div>':'')+
      '</dl>'+spectralGraph(v.lines[i],data,panel)+'</section>').join('')+
   (!v.lines.some(ls=>ls.length)?'<p>当前没有可绘制的已选量。请勾选指标或切换已存频率。</p>':'')+
   (v.general?'':'<details data-spectral-room'+(v.showRoom?' open':'')+'><summary>查看房间温控</summary><div data-room-content></div></details>')+responseExportBar(data.step_minutes,v.exportStep));
 const coverage=box.querySelector('[data-observation-coverage]');
 const other=box.querySelector('[data-use-frequency]');
 if(other)other.onclick=()=>{
   const select=spectralDialog().querySelector('[data-observed-frequency]');
   if(!select||v!==spectralView||v.data!==data)return;
   select.value=other.dataset.useFrequency;
   select.dispatchEvent(new Event('change',{bubbles:true}));
 };
 const ask=box.querySelector('[data-spectral-question]');
 if(ask){
   ask.insertAdjacentHTML('beforebegin',responseTrackingControl());
   box.querySelector('.spectral-time').insertAdjacentHTML('beforeend','<small data-tracking-hint></small>');
   ask.onclick=()=>openSpectralQuestion(v);
 }
 if(coverage)coverage.ontoggle=()=>{if(coverage.isConnected&&v.data===data)v.showCoverage=coverage.open;};
 if(v.general){
   const targets=v.meta.sides.flatMap((s,i)=>s.switch_walls?.includes(v.wall)?
    [{ref:v.refs[i],token:s.source_token,label:v.refs.length===1?s.name:(i?'研究侧 · ':'基准侧 · ')+s.name}]:[]);
   mountWallSwitches(v,box.querySelector('[data-switch-host]'),targets,v.wall,null,
     ()=>{
       const at=switchOffset(data.period,data.dates[0],v.index*data.step_minutes),selected=v.switchState?.selected;
       if(!hasCurves)return selected??switchOffset(data.period,data.dates[0],0);
       return selected!=null&&at<=selected&&selected<at+data.step_minutes?selected:at;
     },
     async offset=>{
       const day=switchStamp(data.period,offset)[0],dialog=spectralDialog(),wall=v.wall;
       const detailed=v.meta.frequencies.includes('Zone Timestep');
       if(v.date!=='all'&&v.date!==day||detailed&&v.frequency!=='Zone Timestep'){
         if(v.date!=='all'){v.date=day;dialog.querySelector('[data-spectral-date]').value=day;}
         if(detailed){v.frequency='Zone Timestep';dialog.querySelector('[data-observed-frequency]').value=v.frequency;}
         await loadSpectral(v);
       }
       if(spectralView===v&&wall===v.wall&&v.data?.dates.includes(day)&&dialog.querySelector('[data-spectral-slider]'))
         moveSpectral(v,Math.floor((offset-switchOffset(v.data.period,v.data.dates[0],0))/v.data.step_minutes));
     },hasCurves&&v.frequency==='Hourly'&&v.meta.step_minutes!==60);
 }
 if(v.general&&!hasCurves)return;
 const details=box.querySelector('[data-spectral-room]');
 if(details)details.ontoggle=()=>{
   if(v.data!==data || !details.isConnected)return;
   v.showRoom=details.open;updateRoomExport(v,box);
   if(details.open){if(v.roomData)moveSpectral(v,v.index);else void showRoomControls(v,box);}
 };
 updateRoomExport(v,box);
 if(details?.open)void showRoomControls(v,box);
 box.querySelector('[data-response-step]').onchange=e=>{v.exportStep=Number(e.target.value);};
 box.querySelectorAll('[data-response-file]').forEach(btn=>btn.onclick=e=>{
   const step=Number(box.querySelector('[data-response-step]').value);
   const room=details?.open?v.roomData:null;
   if(details?.open && !room)return;
   void verifiedResponseDownload(e.currentTarget,async()=>await spectralSourceCurrent(v,data) && !!room===!!details?.open,
     ()=>exportSpectral(data,step,room,btn.dataset.responseFile,v.general?v.fields:null));
 });
 v.tracking=null;
 if(ask)v.tracking=responseTracking(box,{key:v.pinKey,scope:{wall:v.wall,date:v.date,frequency:v.frequency},
   slider:box.querySelector('[data-spectral-slider]'),selector:'.spectral-panel svg,.room-side svg',left:55,width:745,select:i=>moveSpectral(v,i)});
 moveSpectral(v,v.index);
}
function exportSpectral(data,step,room=null,format='full',selected=null){
 const native=data.step_minutes,count=step/native;
 if(!responseIntervals(native).includes(step))throw Error('请选择原步长或其整数倍。');
 const fields=selected?Object.fromEntries(selected.map(f=>[f,wallMetrics[f]+(f==='inward'?' / W/m²':' / °C')])):
   {cover:'PE 覆盖层温度 / °C',surface:'发射面温度 / °C',sky:'8–13 µm 向天空净散热 / W/m²',inward:'内表面导热 / W/m²'};
 const series=[],sourceHeaders=[],sourceValues=[],roomHeaders=[];
 const cols=[],sources=[['地点',data.city],[selected?'表面编号':'墙号',data.wall],['原始保存步长 / min',native],['导出步长 / min',step],['内表面导热','正值向相邻热区，负值向构件内部。'],['聚合','温度、热流密度与功率按区间取平均，温控分钟数按状态累计。']];
 for(const [i,side] of data.sides.entries()){
   const label=data.sides.length===1?side.name:(i?'右侧 · ':'左侧 · ')+side.name;
   const alias=data.sides.length===1?'':i?'研究 · ':'基准 · ';
   sources.push([alias+'方案',side.name],[alias+'批次',side.batch],[alias+'算例索引',side.index],[alias+'结果 SHA-256',side.sha256],[alias+'所属房间',roomLabel(side.room)]);
   for(const [field,name] of Object.entries(fields)){
     if(side.values[field]){
       cols.push({index:8+series.length,label:alias+name,chart:field==='sky'?'向天空净散热':field==='inward'?'内表面导热':'温度',unit:name.endsWith('°C')?'°C':'W/m²'});
       series.push([label+' · '+name,side.values[field]]);
     }
   }
   sourceHeaders.push(label+' · 批次',label+' · 算例索引',label+' · 结果 SHA-256');
   sourceValues.push(side.batch,side.index,side.sha256);
   if(selected){
     sourceHeaders.push(label+' · 相邻热区',label+' · 楼层');
     sourceValues.push(side.room?.zone??'',side.room?.floor??'');
   }
   if(room){
     roomHeaders.push(...['房间','楼层','室温 / °C','供暖显热 / kW','制冷显热 / kW','温控状态','停机 / min','供暖 / min','制冷 / min'].map(name=>label+' · '+name));
   }
 }
 if(room)room.sides.forEach((s,i)=>{
   const alias=data.sides.length===1?'':i?'研究 · ':'基准 · ',offset=8+series.length+9*i;
   for(const [j,name,chart,unit,key] of [[2,'室温 / °C','房间温度','°C','air'],[3,'供暖显热 / kW','房间显热功率','kW','heating'],[4,'制冷显热 / kW','房间显热功率','kW','cooling'],[5,'温控状态',null,null,'state'],[6,'停机 / min','温控时长','min','state'],[7,'供暖 / min','温控时长','min','state'],[8,'制冷 / min','温控时长','min','state']])
     if(s.values[key])cols.push({index:offset+j,label:alias+name,chart,unit});
 });
 const rows=[['地点',selected?'表面编号':'墙号','月日','区间开始','区间结束','原步长 / min','导出步长 / min','原始点数',...series.map(s=>s[0]),...roomHeaders,...sourceHeaders]];
 for(let i=0;i<data.points;i+=count){
   const m=i*native%1440;
   const roomCells=[];
   for(const side of room?.sides||[]){
     const a=side.values,modes=a.state?.slice(i,i+count);
     roomCells.push(side.room.zone,side.room.floor,...['air','heating','cooling'].map(k=>a[k]?responseMean(a[k],i,count):null),
       modes?[...new Set(modes)].map(s=>roomModes[s]).join(' / '):null,
       ...roomModes.map((_,s)=>modes?modes.filter(value=>value===s).length*native:null));
   }
   rows.push([data.city,data.wall,data.dates[Math.floor(i*native/1440)],responseClock(m),responseClock(m+step),
     native,step,count,...series.map(s=>responseMean(s[1],i,count)),...roomCells,...sourceValues]);
 }
 return responseFile(format,[data.city,data.wall,data.dates[0],data.dates.at(-1),step+'min',room?'墙面与房间响应':selected?'表面测点':'逐墙响应'].join('_'),rows,cols,[2,3,4],sources,data.sides);
}
function moveSpectral(v,index){
 if(!v?.data)return;
 const d=spectralDialog(),data=v.data,i=Math.max(0,Math.min(data.points-1,index));
 v.index=i;
 v.tracking?.changed(i);
 v.switchNav?.();
 d.querySelector('[data-spectral-clock]').textContent=spectralInterval(data,i);
 d.querySelector('[data-spectral-slider]').value=i;
 const x=55+745*i/Math.max(1,data.points-1);
 for(const cursor of d.querySelectorAll('[data-spectral-cursor]')){cursor.setAttribute('x1',x);cursor.setAttribute('x2',x);}
 v.lines.forEach((lines,p)=>lines.forEach((l,j)=>{d.querySelector('[data-sp-value="'+p+'-'+j+'"]').textContent=l.values[i].toFixed(2);}));
 const difference=d.querySelector('[data-inward-difference]');
 if(difference)difference.textContent=(data.sides[0].values.inward[i]-data.sides[1].values.inward[i]).toFixed(2);
 if(v.showRoom && v.roomData)v.roomData.sides.forEach((s,side)=>{
   const a=s.values,slot=d.querySelector('[data-room-status="'+side+'"]');
   if(slot)slot.textContent=[a.state?roomModes[a.state[i]]:null,a.air?'室温 '+a.air[i].toFixed(2)+' °C':null,
     a.heating?'供暖 '+a.heating[i].toFixed(2)+' kW':null,a.cooling?'制冷 '+a.cooling[i].toFixed(2)+' kW':null].filter(Boolean).join('　');
 });
}
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-spectral-open],[data-wall-observe],[data-spectral-close],[data-spectral-floor],[data-spectral-retry]');
 if(!b)return;
 e.preventDefault();e.stopImmediatePropagation();
 if(b.hasAttribute('data-spectral-close'))return spectralDialog().close();
 if(b.hasAttribute('data-spectral-retry'))return void (b.dataset.spectralRetry==='open'?openSpectral(spectralView.refs,spectralView.general,spectralView.role):loadSpectral(spectralView));
 if(b.hasAttribute('data-spectral-floor')){
   const v=spectralView;
   return resultFloorPlan(v.refs[0],v.token,v.meta.walls.filter(w=>!Object.hasOwn(v.meta.roofs||{},w)),v.wall,wall=>{
     if(v!==spectralView||wall===v.wall)return;
     v.wall=wall;spectralDialog().querySelector('[data-spectral-wall]').value=wall;void loadSpectral(v);
   });
 }
 void openSpectral(JSON.parse(b.dataset.wallObserve||b.dataset.spectralOpen),b.hasAttribute('data-wall-observe'),b.dataset.responseRole||'');
},true);
document.addEventListener('change',e=>{
 if(!e.target.matches('[data-spectral-date],[data-spectral-wall],[data-observed-frequency],[data-observed-field]'))return;
 const v=spectralView;
 if(e.target.hasAttribute('data-observed-field')){
   v.fields=[...spectralDialog().querySelectorAll('[data-observed-field]')].filter(n=>n.checked||n.disabled&&v.fields.includes(n.dataset.observedField)).map(n=>n.dataset.observedField);
   drawSpectral(v,spectralDialog().querySelector('[data-spectral-detail]'));return;
 }
 if(e.target.hasAttribute('data-spectral-wall'))v.wall=e.target.value;
 else if(e.target.hasAttribute('data-observed-frequency')){v.frequency=e.target.value;v.index=0;}
 else{v.date=e.target.value;v.index=0;if(v.switchState)v.switchState.selected=null;}
 void loadSpectral(v);
});
document.addEventListener('input',e=>{if(e.target.matches('[data-spectral-slider]'))moveSpectral(spectralView,Number(e.target.value));});
