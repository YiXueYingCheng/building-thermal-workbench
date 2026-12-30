'use strict';
SavedStudy.register('compare',t=>{
 const {e,choice,btn,picker,refKey}=t;
 const rates={day:'逐日',month:'逐月',year:'时段合计',hour:'逐时',step:'逐步'};
 const scopeName=k=>k==='building'?'整栋':k;
 const plus=(v,places=3)=>v==null?'—':(v>0?'+':'')+amount(v,places);
 const amount=(v,p=3)=>{
   if(!Number.isFinite(v))return '—';
   if(v&&Math.abs(v)<Math.pow(10,-p))return Math.abs(v)<1e-8?v.toExponential(2):v.toPrecision(3);
   return v.toLocaleString('zh-CN',{minimumFractionDigits:p,maximumFractionDigits:p});
 };
 const pct=v=>v==null?'参考近零，不计比例':plus(v,2)+'%';
 const label=k=>({zt:'房间显热',ss:'送风显热',lt:'送风潜热',st:'送风总量'})[k];
 const pinRef=(other)=>other?{other:other.ref.batch,otherIndex:other.ref.index,otherSha:other.ref.sha}:{};
 function parse(get,params){
   // Retired trial links must never fall back to a local pair, even with batch IDs attached.
   if(params?.has('archive')||get('archive')||get('proof'))return {legacyArchive:true};
   return Object.fromEntries(['other','otherIndex','otherSha','grain','zone','start','end','metric','point','locate','delta'].map(k=>[k,get(k)]));
 }
 function config(st){
   if(st.c)return st.c;
   const r=st.opts||{};
   const other=t.rows.find(x=>x.ref.batch===r.other&&String(x.ref.index)===String(r.otherIndex)&&x.ref.sha===r.otherSha);
   return st.c={other,grain:r.grain||'day',zone:r.zone||'building',
     start:r.start||'',end:r.end||'',metric:r.metric||'zt',pin:/^\d+$/.test(r.point||'')?Number(r.point):null,
     delta:r.delta==='total'||!r.delta&&!r.point?'total':'point',plot:{}};
 }
 function activeQuery(c){
   return {grain:c.grain,zone:c.zone,start:c.start,end:c.end};
 }
 function proofLink(st,i){
   const c=st.c;
   const map=st.roomMap?.open?{locate:'1',delta:c.delta}:{};
   return t.link('compare',st.sel?.ref||{},{...pinRef(c.other),...activeQuery(c),metric:c.metric,point:i,...map});
 }
 function sideTitle(side){
   return t.control(side.thermal_control)||side.name+' v'+side.revision;
 }
 function evidence(side,src){
   const re=side.recalculation,pr=side.probe_source;
   const location=side.ref.batch+' / #'+side.ref.index;
   const executed=side.source_ref.batch+' / #'+side.source_ref.index;
   const list=[['方案',side.name+' · v'+side.revision],['登记批次',location],['实际执行',executed]];
   if(re)list.push(['补算关系',re.label+'，原批次 '+re.parent+' / #'+re.index+'，'+re.original_step+' → '+re.step+' 分钟']);
   if(pr)list.push(['补测前原批次',pr.batch+' / #'+pr.index+' · '+pr.sha]);
   list.push(['温控',side.control_label],['气象与时段',side.city+' · '+t.showPeriod(side.period)+' · '+side.step_minutes+' 分钟'],
     ['气象指纹',side.weather_sha256],['结果摘要',side.ref.sha],['结果库指纹',side.sql_sha256],['模型指纹',side.model_sha256]);
   const order=LayerHistory.text(side);
   if(order)list.push(['构造层序',order]);
   if(side.systems?.length)list.push(['设备对象',side.systems.join('、')]);
   list.push(['原结果核对',side.acceptance_note],['取数依据',src?.source_label||src?.reason||'未核实']);
   if(src?.formula)list.push(['组合项',src.formula]);
   if(src?.dictionary_ids?.length)list.push(['变量编号',src.dictionary_ids.join('、')]);
   if(src?.check_ids?.length)list.push(['复核编号',src.check_ids.join('、')]);
   return list;
 }
 function sourceScope(d){
   const {calendar:r}=d;
   return [scopeName(d.zone),r.days?(r.start===r.end?r.start:r.start+' 至 '+r.end):'无共同日期',rates[d.grain]].join(' · ');
 }
 function sideDescription(d,key){
   const side=d[key],who=key==='left'?'参考':'对照',s=side.recalculation;
   const title=side.control_label;
   return `<div class="sx-channel"><span>${who} · v${e(side.revision)} · 批次尾号 ${e(side.ref.batch.slice(-8))}</span>
    <strong>${e(title)}</strong>
    <small>${e(side.city)} · ${e(t.showPeriod(side.period))} · ${side.step_minutes} 分钟</small>
    ${s?`<p class="sx-alert">${e(s.label)}，原批次尾号 ${e(s.parent.slice(-8))}</p>`:''}
    ${side.source_ref.batch!==side.ref.batch?`<b>沿用执行批次 ${e(side.source_ref.batch.slice(-8))}</b>`:''}</div>`;
 }
 function moreInfo(d,m){
   const details=['left','right'].map(k=>`<div><h4>${k==='left'?'参考':'对照'} · ${e(sideTitle(d[k]))}</h4><dl>${evidence(d[k],m.sources[k]).map(([label,v])=>`<dt>${label}</dt><dd>${e(v||'未记录')}</dd>`).join('')}</dl></div>`).join('');
   return `<details class="sx-info"><summary>核对两侧批次、气象、原始记录与计算依据</summary><div class="sx-sides">${details}</div><p>${e(d.note)}</p></details>`;
 }
 function describe(d){
   const {zt,st}=d.metrics,s=zt.total?.delta,f=st.total?.delta;
   const reversed=Number.isFinite(s)&&Number.isFinite(f)&&s*f<0&&Math.min(Math.abs(s),Math.abs(f))>1e-10;
   const phrase=v=>Math.abs(v)<1e-10?'相同':(v>0?'多 ':'少 ')+amount(Math.abs(v))+' kWh';
   const msg=zt.available&&st.available?`对照相对参考，房间显热${phrase(s)}，送风总量${phrase(f)}。`:
     zt.available?'房间显热可比。送风总量不能从房间显热推算。':
     st.available?'可核对送风总量，缺少同范围的房间显热。':
     d.available?'仅核对有两侧记录的指标。':'当前范围没有可配对的数据。';
   const same=d.left.weather_sha256&&d.right.weather_sha256&&d.left.weather_sha256===d.right.weather_sha256;
   return `<div class="sx-finding ${reversed?'sx-inverse':''}"><div class="sx-row"><b>${reversed?'两种口径的方向相反　':''}${e(msg)}</b>
      <span>${same?'气象文件一致':'气象文件未确认一致'}</span></div>
      ${d.warnings.length?`<p>${d.warnings.map(e).join(' ')}</p>`:''}</div>`;
 }
 function numberCards(st){
   const {pair:d}=st.data,c=st.c;
   return `<div class="sx-measures">${['zt','ss','lt','st'].map(key=>{
     const m=d.metrics[key],a=m.total;
     return `<button type="button" data-sx="cmp-field" data-field="${key}" aria-pressed="${c.metric===key}" class="${m.available?'':'sx-cannot'}">
       <span>${e(label(key))}</span>
       ${m.available?`<strong>${plus(a.delta)} <small>kWh</small></strong>
          <span>${pct(a.percent)}</span><small>${amount(a.left)} → ${amount(a.right)}</small>`:
          '<strong>不可比</strong><small>点开看缺什么</small>'}
     </button>`;
   }).join('')}</div>`;
 }
 function calendarOptions(d){
   const {common_start:a,common_end:b}=d.calendar;
   if(!a||!b)return [];
   const days=[];
   for(let m=1;m<=12;m++)for(let n=1;n<=[31,28,31,30,31,30,31,31,30,31,30,31][m-1];n++){
     const day=String(m).padStart(2,'0')+'-'+String(n).padStart(2,'0');
     if(day>=a&&day<=b)days.push(day);
   }
   return days;
 }
 function edit(st){
   const d=st.data.pair,r=d.calendar,dates=calendarOptions(d);
   if(!r.days){st.c.pending=null;return '';}
   const draft=st.c.pending??={zone:d.zone,grain:d.grain,start:r.start,end:r.end};
   const zones=d.zones.map(x=>[x,scopeName(x)]);
   if(!d.zones.includes(d.zone))zones.unshift([d.zone,d.zone+' · 无共同房间']);
   const field=(key,label,list)=>`<label>${label}<select data-sx="cmp-${key}">${list.map(([k,v])=>choice(k,v,draft[key])).join('')}</select></label>`;
   return `<div class="sx-range">
     ${field('zone','查看范围',zones)}
     ${field('grain','查看频率',Object.entries(rates))}
     ${field('start','开始日期',dates.map(x=>[x,x]))}${field('end','结束日期',dates.map(x=>[x,x]))}
     ${btn('cmp-apply','更新对照','class="primary" disabled')}</div>
     <div class="sx-edit-msg" role="status"></div>`;
 }
 function roomLayout(st,open){
   if(!t.current(st))return;
   const panel=t.body.querySelector('.sx-pair-layout');
   if(!panel)return;
   panel.classList.toggle('sx-pair-spatial',open);
   const summary=panel.querySelector('.sx-pair-overview'),curve=panel.querySelector('.sx-pair-graph');
   if(!summary||!curve)return;
   // Keep the reader, its cursor and its event handlers mounted during a toggle.
   if(open)curve.after(summary);else curve.before(summary);
 }
 // A map selection edits the same range as the drop-down. Only an explicit update
 // requests a paired read. Never use the geometry of one batch as a stand-in for both.
 function syncRoomMap(st){
   const d=st.data.pair,host=t.body.querySelector('[data-pair-location]');
   if(!host)return;
   const note=text=>{host.innerHTML=`<p class="sx-footnote">${e(text)}</p>`;};
   // g58_results._zone_id escapes rooms named "building" or starting with "zone:".
   const raw=zone=>zone.startsWith('zone:')?zone.slice(5):zone;
   const rooms=new Map(d.zones.filter(zone=>zone!=='building').map(zone=>[raw(zone),zone]));
   if(!rooms.size)return note('两批没有可核对的共同房间，无法按图选房。');
   if(typeof ResultLocation==='undefined')return note('平面图暂未加载，可在「查看范围」按编号选择。');
   const selected=st.c.pending.zone,m=Object.hasOwn(d.metrics,st.c.metric)&&d.metrics[st.c.metric];
   const overlay=m&&typeof SavedDifference!=='undefined'?
     ctx=>SavedDifference.mount({t,st,d,m,rooms,fullLabel,...ctx}):null;
   ResultLocation.mount(host,{
     state:st.roomMap??={open:st.opts.locate==='1'},kinds:['room'],kind:'room',
     caption:overlay?'平面图看房间差值':'',title:overlay?m.label+' · kWh':'',overlay,
     ref:d.left.ref,sql:d.left.sql_sha256,model:d.left.model_sha256,
     other:d.right.ref,otherSql:d.right.sql_sha256,otherModel:d.right.model_sha256,
     allowed:[...rooms.keys()],object:selected==='building'?'':raw(selected),
     onToggle:open=>{roomLayout(st,open);st.c.refreshLink?.();},
     frames:()=>{
       const m=d.metrics[st.c.metric],p=m?.points?.[st.c.plot.point];
       if(!m?.available||!p||selected!==d.zone||t.body.querySelector('.sx-reply')?.hidden)return [];
       return ['left','right'].flatMap(side=>{
         const ids=m.sources[side].dictionary_ids;
         return ids?.length===1?[{column:ids[0],side,grain:d.grain,start:p.start,end:p.end,minute:p.end_minute,
           caption:side==='left'?'参考批同刻分布':'对照批同刻分布'}]:[];
       });
     },
     describe:row=>rooms.get(row.id)===selected&&selected!==d.zone?{label:'待更新，点「更新对照」后读数'}:null,
     onSelect({id}){
       if(!host.isConnected||!t.current(st)||st.data?.pair!==d||!rooms.has(id))return;
       const zone=rooms.get(id);
       t.body.querySelector('[data-sx=cmp-zone]').value=zone;
       st.c.pending.zone=zone;
       updateDraft(st);syncRoomMap(st);
     }
   });
 }
 function updateDraft(st){
   const d=st.data.pair,v=st.c.pending,r=d.calendar,el=t.body;
   if(!v||!r.days)return;
   const changed=v.zone!==d.zone||v.grain!==d.grain||v.start!==r.start||v.end!==r.end,ok=v.start<=v.end;
   el.querySelector('.sx-reply').hidden=changed;
   if(typeof ResultLocation!=='undefined')ResultLocation.sync(el.querySelector('[data-pair-location]'));
   el.querySelector('[data-sx=cmp-apply]').disabled=!ok||!changed;
   const days=calendarOptions(d).filter(x=>x>=v.start&&x<=v.end);
   const step=v.grain==='step'&&d.left.step_minutes===d.right.step_minutes?days.length*1440/d.left.step_minutes:null;
   const note=step?`每项每侧 ${t.fmt(step)} 个区间。${step>10000?'范围较大，可先只看一天。':''}`:'';
   const held=st.c.plot.fixed&&v.grain===d.grain&&v.start===r.start&&v.end===r.end&&
     d.metrics[st.c.metric]?.points?.[st.c.plot.point];
   el.querySelector('.sx-edit-msg').innerHTML=changed?`<div class="sx-row sx-alert"><div>
      <b>${e(scopeName(v.zone))} · ${ok?'待更新':'请调整日期'}</b>
      <p>${ok?'点「更新对照」后读数。'+note:'结束日期不能早于开始日期。'}</p>
      ${held?`<p>沿用已固定的 ${e(fullLabel(held,d.grain))}。</p>`:''}</div>${btn('cmp-undo','恢复原范围')}</div>`:'';
 }
 function describeSources(d,m){
   const facts=['left','right'].map(key=>[key==='left'?'参考':'对照',...evidence(d[key],m.sources[key])]);
   const lines=facts.map(([label,...detail])=>label+'　'+detail.map(([k,v])=>k+' '+(v??'未记录')).join(' · '));
   return [...lines,...d.warnings,d.note];
 }
 function fullLabel(p,grain){
   return grain==='step'||grain==='hour'?p.start+' '+SavedPlot.clock(p.start_minute)+'–'+SavedPlot.clock(p.end_minute):p.start===p.end?p.start:p.start+' 至 '+p.end;
 }
 function chartView(st,m){
   const d=st.data.pair,c=st.c,pts=m.points;
   const info=describeSources(d,m),scope=sourceScope(d);
   const labels=pts.map(p=>fullLabel(p,d.grain)),note=['参考　'+m.sources.left.source_label,'对照　'+m.sources.right.source_label].join('　·　');
   const desc=scope+' · '+m.label;
   const rate='对照减参考，变化率以参考侧为分母。参考为零或接近零时不算比例。';
   const view={title:desc,unit:'kWh',labels,note,scope:[d.left.ref,d.right.ref,d.zone,d.grain,d.calendar.start,d.calendar.end,c.metric],
    series:['left','right'].map((k,i)=>({name:i?'对照':'参考',values:pts.map(p=>p[k])})),energy:true,
    copy:i=>{
      const p=pts[i],total=m.total;
      const read=x=>'参考 '+x.left+' kWh，对照 '+x.right+' kWh，差额 '+x.delta+' kWh，变化率 '+(x.percent==null?'不适用':x.percent+'%');
      return ['请按所选的两个实际来源和同一范围只读核对，不替换、不补零、不提交。',desc,
        '图中区间　'+labels[i]+'　'+read(p),'所选合计　'+read(total),rate,...info].join('\n');
    },
    csv:()=>{
      const metadata=info.slice(0,2),usage=info.slice(2).join(' '),headers=['时段','参考 (kWh)','对照 (kWh)','对照减参考 (kWh)','变化率 (%)','范围','指标','参考批次','对照批次','参考结果指纹','对照结果指纹','参考取数依据（首行）','对照取数依据（首行）','适用范围与核对说明（首行）'];
      downloadResultCsv('冷热核对-'+d.left.ref.batch.slice(-8)+'-'+d.right.ref.batch.slice(-8)+'-'+d.zone+'-'+d.calendar.start+'-'+d.calendar.end+'-'+c.metric+'-'+d.grain+'.csv',[
        headers,...pts.map((p,i)=>[labels[i],p.left,p.right,p.delta,p.percent??'',scope,m.label,d.left.ref.batch,d.right.ref.batch,d.left.ref.sha,d.right.ref.sha,
        i?'':metadata[0],i?'':metadata[1],i?'':rate+usage])]);
    },
     bindTime:fn=>{c.seek=fn;},
     onPoint:i=>{
      view.link=proofLink(st,i);
      if(typeof ResultLocation!=='undefined')ResultLocation.sync(t.body.querySelector('[data-pair-location]'));
    }
   };
   c.refreshLink=()=>{view.link=proofLink(st,c.plot.point);};
   return view;
 }
 function reply(st){
   const d=st.data.pair,c=st.c,el=t.body.querySelector('.sx-reply');
   c.seek=null;c.refreshLink=null;
   if(!Object.hasOwn(d.metrics,c.metric)){
     el.innerHTML=`<p class="sx-alert">这组记录没有指定的对照指标，请重新选择。</p>${numberCards(st)}`;
     return;
   }
   const m=d.metrics[c.metric],r=d.calendar;
   const choices=Object.entries(d.metrics).map(([k,v])=>choice(k,v.label+(v.available?'':' · 不可比'),c.metric)).join('');
   let missing='';
   if(!m.available){
     const rows=['left','right'].map(k=>{
       const src=m.sources[k];
       const av=(src.frequencies||[]).map(f=>t.freq(f,d[k].step_minutes)).join('、');
       return `<p><b>${k==='left'?'参考':'对照'}</b>　${e(src.reason||src.source_label||'尚未核实')}${av?' 已存频率 '+e(av)+'。':''}</p>`;
     }).join('');
     const monthly=r.days&&['step','hour','day'].includes(c.grain)&&
       ['left','right'].every(k=>m.sources[k].frequencies?.includes('Monthly'));
     const tryAll=(monthly?btn('cmp-month','按当前日期核对逐月记录'):'')+
       (r.days&&c.grain!=='year'?btn('cmp-total','核对共同期间合计'):'');
     missing=`<section class="sx-map-gap"><h3>${e(m.label)} · 当前不可比</h3>${rows}
        <p>${e(m.reason)}。缺项不当作零值，也不以其他指标代替。</p>${tryAll}</section>`;
   }
   el.innerHTML=`<div class="sx-pair-overview">${describe(d)}
    <div class="sx-row sx-pair-label"><strong>${e(sourceScope(d))}　${r.days?'累计差额':''}</strong><span>对照 − 参考　·　参考为分母</span></div>
    ${numberCards(st)}
    <div class="sx-pair-explain">房间显热单独看。送风显热与送风潜热相加得到送风总量。这里的冷热量不等于设备耗电量。</div></div>
    <div class="sx-pair-graph">
    <div class="sx-row sx-metric"><label>图表指标　<select data-sx="cmp-metric">${choices}</select></label>
      <span>${m.available?'图、CSV 和复制内容使用同一对照范围。':'缺少可配对的记录。'}</span></div>
    ${missing||'<div class="sx-chart"></div>'}</div>${moreInfo(d,m)}`;
   if(st.roomMap?.open)roomLayout(st,true);
   if(m.available){
     const holder=el.querySelector('.sx-chart');
     const view=chartView(st,m);
     if(c.pin!=null){
       if(c.pin>=m.points.length){holder.innerHTML='<p class="sx-alert">链接中的读数位置不在所选日期范围内，未改选时刻。</p>';return;}
       c.plot={key:JSON.stringify(view.scope),point:c.pin,fixed:true};
       c.pin=null;
     }
     st.dispose=SavedPlot.mount(holder,view,c.plot);
   }
 }
 function paint(st,el){
   if(st.opts?.legacyArchive){
     el.innerHTML='<div class="sx-msg sx-alert" role="alert"><b>这份对照归档不可用</b><p>当前工作区未附带这份归档，未改用其他结果。</p>'+btn('cmp-clear','自行选择两批')+'</div>';
     return;
   }
   const {pair:d}=st.data;
   if(!d){
     el.innerHTML='<div class="sx-msg"><h3>选择另一份算例</h3>从「对照」中任选一份已有结果，将核对双方的共同日期、原始频率和温控条件。<br>同一份执行结果只能核对读数，不能当作两次独立试验。</div>';
     return;
   }
   if(d.kind==='room_conditions')return SavedComfort.paint(t,st,el,calendarOptions(d));
   const weather=d.left.weather_sha256&&d.right.weather_sha256&&d.left.weather_sha256!==d.right.weather_sha256;
   el.innerHTML=LayerHistory.pair(d.left,d.right)+`<div class="sx-conditions">${sideDescription(d,'left')}${sideDescription(d,'right')}</div>
     ${weather?'<p class="sx-alert">两侧气象文件不同。图中差值包含气象影响，不能单独归因于方案变化。</p>':''}
     <div class="sx-pair-layout">${d.calendar.days?'<div data-pair-location></div>':''}
     <div class="sx-pair-result">${edit(st)}<div class="sx-reply"></div></div></div>`;
   // Establish the column width before mounting the plot so reopening restores
   // the scroll position without a second resize.
   syncRoomMap(st);reply(st);updateDraft(st);
   if(st.roomMap?.open)st.locate=false;
 }
 function head(st){
   if(st.opts?.legacyArchive)return '';
   const c=config(st),swap=btn('cmp-flip','互换参考',st.busy||!st.sel||!c.other?'disabled':'');
   return `<div class="sx-double">${picker(st.sel,'参考','cmp-left')}${picker(c.other,'对照','cmp-right')}
    <div class="sx-actions">${swap}</div></div>`;
 }
 async function load(st,force){
   if(st.opts?.legacyArchive)return {};
   const c=config(st),left=st.sel.ref;
   if(!c.other){
     if(st.opts.other||st.opts.otherIndex!==undefined&&String(st.opts.otherIndex)!==''||st.opts.otherSha)throw Error('指定的对照批次或结果摘要未找到。请自行选择，未换用其他结果。');
     return {source:{batch:left.batch,index:left.index,summary_sha256:left.sha}};
   }
   if(SavedComfort.isIndoor(st,c))return SavedComfort.load(t,st,c,force);
   const right=c.other.ref;
   const query={left,right,...activeQuery(c)};
   const pair=await t.memo('contrast',query,force);
   if(refKey(pair.left.ref)!==refKey(left)||refKey(pair.right.ref)!==refKey(right)||pair.direction!=='right-left'||pair.unit!=='kWh'||
      pair.zone!==query.zone||pair.grain!==query.grain||pair.calendar.days&&(query.start&&query.start!==pair.calendar.start||query.end&&query.end!==pair.calendar.end))
        throw Error('实际对照来源或范围与选择不符。请重新核对。');
   return {source:{batch:pair.left.ref.batch,index:pair.left.ref.index,summary_sha256:pair.left.ref.sha},pair};
 }
 function reselect(st,which,next){
   const c=st.c;
   const left=which==='cmp-left'?next:st.sel;
   const right=which==='cmp-right'?next:c.other;
   const room=left?.mode==='natural'||right?.mode==='natural';
   const args={...pinRef(right),metric:room?(SavedComfort.key(c.metric)?c.metric:'t'):(c.indoor?'zt':c.metric),
     locate:st.roomMap?.open?'1':'',delta:c.delta};
   // New objects use their own shared calendar. Do not carry an old room into a different building.
   t.activate('compare',left,args,'',true);
 }
 function replace(st,patch){
   st.scroll=t.body.scrollTop;
   // For the same two sources, every zone follows the same interval grid. Never
   // transfer an ordinal to another date window or frequency.
   const d=st.data.pair,c=st.c;
   const sameWindow=patch.grain===d.grain&&patch.start===d.calendar.start&&patch.end===d.calendar.end;
   const pin=sameWindow?(c.plot.fixed?c.plot.point:c.pin):null;
   Object.assign(c,{pending:null,pin,plot:{}},patch);
   st.details=[];
   t.reload(st,false);
 }
 function metric(st,key){
   if(!Object.hasOwn(st.data.pair.metrics,key))return;
   const c=st.c;
   if(c.plot.fixed)c.pin=c.plot.point;
   c.metric=key;
   st.scroll=t.body.scrollTop;
   t.draw(st);
 }
 function swap(st){
   const c=st.c;
   if(!c.other||!st.sel)return;
   const args={...pinRef(st.sel),...activeQuery(c),metric:c.metric,point:c.plot.fixed?c.plot.point:'',
     locate:st.roomMap?.open?'1':'',delta:c.delta};
   t.activate('compare',c.other,args,'',true);
 }
 return {name:'自选两批对照',tab:'03　两批对照',title:'对照两份已有结果',wait:'正在核对两侧来源、气象与共同时间',params:parse,standalone:st=>!!st.opts?.legacyArchive,
   head,load,paint,
   change(st,a,b){
     if(a?.startsWith('indoor-'))return SavedComfort.change(t,st,a,b.value);
     if(!a?.startsWith('cmp-'))return;
     const value=b.value;
     if(a==='cmp-left'||a==='cmp-right'){if(value!=='')reselect(st,a,t.rows[+value]);return;}
     if(a==='cmp-metric')return metric(st,value);
     if(['cmp-zone','cmp-grain','cmp-start','cmp-end'].includes(a)){
       st.c.pending[a.slice(4)]=value;updateDraft(st);
       if(a==='cmp-zone')syncRoomMap(st);
     }
   },
   click(st,a,b){
     const c=st.c;
     if(a==='cmp-clear')return t.activate('compare',null,{},'',true);
     if(a==='cmp-field')return metric(st,b.dataset.field);
     if(a==='cmp-undo'){st.scroll=t.body.scrollTop;c.pending=null;return t.draw(st);}
     if(a==='cmp-flip')return swap(st);
     if(a==='cmp-apply')return replace(st,c.pending);
     if(a==='cmp-month')return replace(st,{grain:'month',start:st.data.pair.calendar.start,end:st.data.pair.calendar.end});
     if(a==='cmp-total')return replace(st,{grain:'year',start:'',end:''});
   }};
});
