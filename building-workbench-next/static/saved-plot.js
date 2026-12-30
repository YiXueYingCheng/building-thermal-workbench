'use strict';
/* One local reader for a single registered column and for paired thermal records. */
const SavedPlot=(()=>{
 const e=v=>esc(String(v??''));
 const pad=n=>String(n).padStart(2,'0');
 const num=(v,d=4)=>Number.isFinite(v)?v.toLocaleString('zh-CN',{maximumSignificantDigits:Math.max(d,5)}):'—';
 // Keep the same significant digits for small non-zero readings. Only the
 // on-chart label is shortened. The decimal is available on hover.
 const compact=(v,d)=>{
   const text=num(v,d);
   return text.length>11?v.toExponential(d-1).replace(/\.?0+(?=e)/,''):text;
 };
 const wattHours=v=>Math.abs(v)<.00001?compact(v*1000,5):(v*1000).toFixed(2);
 const clock=t=>pad(Math.floor(t/60))+':'+pad(t%60);
 const freq=(f,step)=>({'Zone Timestep':'每 '+step+' 分钟',Timestep:'每 '+step+' 分钟',Hourly:'逐时',Daily:'逐日',Monthly:'逐月','Run Period':'全期'})[f]||f||'—';
 const units={C:'℃','W/m2':'W/m²',J:'kWh','kgWater/kgDryAir':'g/kg 干空气'};
 const interval=(d,p)=>{
   const m={'Zone Timestep':d.step_minutes,Hourly:60}[d.frequency];
   if(m)return p[0]+' '+clock(p[2]-m)+'–'+clock(p[2]);
   return p[0]===p[1]?p[0]:p[0]+' 至 '+p[1];
 };
 function provenance(d){
   return [d.city,d.record_id,d.revision,d.batch,d.index,d.source_batch,d.source_index,d.summary_sha256,d.sql_sha256,d.model_sha256,d.step_minutes,d.acceptance_note];
 }
 const provNames=['地点','方案','版本','批次','序号','实际执行批次','执行序号','汇总指纹','结果库指纹','模型指纹','求解步长（分钟）','原结果核对'];
 function single(d,title,extra=''){
   const moments=d.points.map(p=>interval(d,p)),values=d.points.map(p=>p[3]);
   const unit=d.unit,identity=d.key+' · #'+d.column;
   const derived=d.saved!==d.frequency;
   const gran=freq(d.saved,d.step_minutes)+(derived?' → '+freq(d.frequency,d.step_minutes)+'汇总':'原始记录');
   const stats=d.aggregation==='Sum'?'区间累计':'区间均值';
   const remark=d.variable==='Surface Inside Face Conduction Heat Transfer Rate per Area'?'正值传向相邻热区，负值传向构件内部。':'';
   const order=LayerHistory.text(d);
   const evidence=['只读核对这条曲线，按原始记录判断，缺项请说明。',title,identity,d.variable,
      gran+' · '+stats+' · '+d.start+' 至 '+d.end+' · '+values.length+' 个读数',
      ...provenance(d).map((v,i)=>provNames[i]+'　'+v),order,remark,extra].filter(Boolean);
   return {title,unit,labels:moments,series:[{name:d.key,values}],note:[identity,stats,gran,remark,extra].filter(Boolean).join('　·　'),
     scope:[d.summary_sha256,d.sql_sha256,d.column,d.frequency,d.start,d.end],energy:unit==='kWh',
     csv:()=>downloadResultCsv([d.city,d.key,'变量'+d.column,d.start,d.end].join('-')+'.csv',[
       ['时段','对象','指标','显示值','单位','原变量','变量编号','原单位','统计方式','记录频率','查看频率',...provNames,'备注'],
       ...moments.map((m,i)=>[m,d.key,title,values[i],unit,d.variable,d.column,d.original_unit,d.aggregation,d.saved,d.frequency,...provenance(d),[order,remark,extra].filter(Boolean).join(' ')])]),
     copy:i=>[...evidence,'当前区间　'+moments[i]+'　'+values[i]+' '+unit].join('\n')};
 }
 function mount(box,view,state){
   const {title,unit,labels,series,scope}=view,n=labels.length;
   if(!n||!series.length||series.some(s=>s.values.length!==n||!s.values.every(Number.isFinite)))throw Error('原始区间或数值不完整，图表未生成。');
   const key=JSON.stringify(scope);
   if(state.key!==key){state.key=key;state.point=view.initial??0;state.fixed=false;state.question='';state.ask=false;}
   const isPair=series.length>1;
   const small=v=>v!==0&&Math.abs(v)<1;
   let low=Infinity,high=-Infinity;
   let extra=!!view.meanPower;
   for(const s of series)for(const v of s.values){
     if(v<low)low=v;if(v>high)high=v;
     if(!extra&&unit==='kWh'&&small(v))extra=true;
   }
   if(!extra&&isPair&&unit==='kWh')extra=series[0].values.some((v,i)=>small(series[1].values[i]-v));
   const one=n===1;
   const range=high-low||Math.max(Math.abs(low)*.1,1);
   const baseline=view.energy?Math.min(0,low):low-range*.08;
   const top=high+range*.07;
   const palette=['#19674e','#855222'];
   const cell=(label,style,displayUnit=unit)=>`<span class="sx-cell"><span class="sx-key ${style}">${e(label)}</span>
     <span class="sx-value"><strong data-num></strong> ${e(displayUnit)}</span>${extra?'<small data-wh></small>':''}</span>`;
   box.innerHTML=`<div class="sx-row sx-plot-title"><h3>${e(title)} <small>${e(unit)}</small></h3><span>${n.toLocaleString('zh-CN')} 个读数${isPair?' / 每侧':''}</span></div>
    <div class="sx-read${isPair?' sx-dual':''}"><b data-when></b><div class="sx-cells">${series.map((s,j)=>cell(s.name,'sx-k'+j)).join('')}${isPair?cell('差值','sx-gap',view.deltaUnit||unit):''}</div></div>
    ${one?'':`<div class="sx-graph"></div><div class="sx-slider">
       <button type="button" data-shift="-1" aria-label="上一条">‹</button>
       <input type="range" min="0" max="${n-1}" step="1" aria-label="按时段查看读数">
       <button type="button" data-shift="1" aria-label="下一条">›</button><button type="button" data-pin></button>
     </div>`}
    <div class="sx-footnote">${e(view.note)}</div>
    <div class="sx-row sx-output"><div class="sx-actions">
     <button type="button" data-csv>导出当前数据 CSV</button><button type="button" data-copy>复制给 AI</button></div>
     <span>${one?'仅一条汇总值，无区间曲线。':'移动查看，点击固定或恢复。也可用方向键。'}</span></div>
     <details class="sx-ask"${state.ask?' open':''}><summary>加上我的问题（可选）</summary>
       <label>想问什么？<textarea rows="2" data-question placeholder="例如，这个时段的差异主要来自哪里？">${e(state.question)}</textarea></label>
       <div class="sx-row"><span>连同固定读数、范围和来源一起复制。不会自动发送。</span><button type="button" data-question-copy>复制问题与来源</button></div></details>`;
   const q=a=>box.querySelector(a),all=a=>box.querySelectorAll(a);
   q('[data-question]').oninput=ev=>{state.question=ev.target.value;};
   q('.sx-ask').ontoggle=ev=>{state.ask=ev.target.open;};
   q('[data-question-copy]').onclick=()=>q('[data-copy]').click();
   q('[data-csv]').onclick=()=>view.csv();
   q('[data-copy]').onclick=()=>{
     const question=q('.sx-ask').open?q('[data-question]').value.trim():'';
     copyChartQuestion([question,view.copy(state.point),view.link||''].filter(Boolean).join('\n'),'已复制本次读数、查看范围与来源。');
   };
   const cells=Array.from(all('.sx-cell'),el=>({value:el.querySelector('[data-num]'),hint:el.querySelector('[data-wh]')}));
   let x,y;
   const mark=(i,pin)=>{
     const current=state.point=Math.max(0,Math.min(n-1,i));
     state.fixed=pin;
     q('[data-when]').textContent=labels[current];
     const vals=series.map(s=>s.values[current]);
     cells.forEach(({value,hint},j)=>{
       const delta=j===vals.length,v=delta?vals[1]-vals[0]:vals[j];
       const sign=delta&&v>0?'+':'',digits=delta?5:6;
       const text=compact(v,digits);
       value.textContent=sign+text;
       value.title=text.includes('e')?sign+num(v,digits)+' '+(delta&&view.deltaUnit||unit):'';
       if(hint)hint.textContent=view.meanPower?'（平均 '+view.meanPower(current,v)+'）':small(v)?'（'+sign+wattHours(v)+' Wh）':'';
     });
     if(view.onPoint)view.onPoint(current);
     if(one)return;
     q('input[type=range]').value=current;
     q('input[type=range]').setAttribute('aria-valuetext',labels[current]+' '+vals.map(v=>num(v)).join('、')+' '+unit);
     q('[data-pin]').textContent=pin?'恢复跟随':'固定读数';
     q('[data-pin]').setAttribute('aria-pressed',String(pin));
     q('[data-shift="-1"]').disabled=current===0;
     q('[data-shift="1"]').disabled=current===n-1;
     if(!x||!q('[data-marker]'))return;
     q('[data-marker]').setAttribute('transform','translate('+x(current)+',0)');
     all('[data-dot]').forEach((el,j)=>el.setAttribute('cy',y(vals[j])));
     q('svg').setAttribute('aria-label',title+' '+q('input[type=range]').getAttribute('aria-valuetext'));
   };
   if(view.bindTime)view.bindTime(i=>mark(i,true));
   mark(state.point,state.fixed);
   if(one)return ()=>{};
   const graph=q('.sx-graph'),track=q('input[type=range]');
   track.oninput=()=>mark(+track.value,true);
   all('[data-shift]').forEach(b=>b.onclick=()=>mark(state.point+Number(b.dataset.shift),true));
   q('[data-pin]').onclick=()=>mark(state.point,!state.fixed);
   function paint(){
     const w=graph.clientWidth;if(w<50)return;
     const h=w<480?175:213,ceil=14,bottom=h-30,edge=w-14;
     const ticks=Array.from({length:5},(_,i)=>baseline+(top-baseline)*i/4);
     const tick=v=>v&&Math.abs(v)<.0001?v.toExponential(1):Number(v.toPrecision(3)).toString();
     const left=Math.max(38,...ticks.map(v=>13+tick(v).length*7.5));
     const span=edge-left;
     x=i=>left+i*span/(n-1);
     y=v=>bottom-(v-baseline)/(top-baseline)*(bottom-ceil);
     const grid=ticks.map(v=>`<path d="M${left} ${y(v)}H${edge}" stroke="#dce6e2"/><text x="${left-7}" y="${y(v)+4}" text-anchor="end">${tick(v)}</text>`).join('');
     const k=Math.min(n,Math.max(2,Math.floor(span/105)));
     const axis=Array.from({length:k},(_,j)=>{
       const i=Math.round(j*(n-1)/(k-1));
       const stamp=labels[i].split('–')[0].split(' 至 ')[0];
       return `<text x="${x(i)}" y="${h-7}" text-anchor="${!j?'start':j===k-1?'end':'middle'}">${e(stamp)}</text>`;
     }).join('');
     // Retain extrema in viewport buckets without dropping any trace values or cursor stops.
     const lines=series.map((s,j)=>{
       const stride=Math.max(1,Math.ceil(n/(2*w))),indices=[];
       for(let i=0;i<n;i+=stride){
         let a=i,b=i;for(let p=i+1;p<Math.min(i+stride,n);p++){
           if(s.values[p]<s.values[a])a=p;if(s.values[p]>s.values[b])b=p;
         }
         if(a===b)indices.push(i);else indices.push(Math.min(a,b),Math.max(a,b));
       }
       if(indices[0]!==0)indices.unshift(0);
       if(indices.at(-1)!==n-1)indices.push(n-1);
       const path=indices.map(i=>x(i).toFixed(2)+' '+y(s.values[i]).toFixed(2)).join('L');
       return `${isPair?'':`<path d="M${path}V${bottom}H${left}Z" fill="#e5f1e9"/>`}
         <path d="M${path}" fill="none" stroke="${palette[j]}" stroke-width="2.3" stroke-linejoin="round" ${j&&n<=60?'stroke-dasharray="9 4"':''}/>
         ${n<41?indices.map(i=>j?`<rect x="${x(i)-3}" y="${y(s.values[i])-3}" width="6" height="6" fill="${palette[j]}"/>`:`<circle cx="${x(i)}" cy="${y(s.values[i])}" r="3" fill="${palette[j]}"/>`).join(''):''}`;
     }).join('');
     const held=graph.contains(document.activeElement);
     graph.innerHTML=`<svg role="button" tabindex="0" viewBox="0 0 ${w} ${h}">${grid}${axis}${lines}
       <g data-marker><path d="M0 ${ceil}V${bottom}" stroke="#27483f" stroke-width="1.75"/>
       ${series.map((_,j)=>`<circle data-dot r="5" stroke="white" stroke-width="1.5" fill="${palette[j]}"/>`).join('')}</g></svg>`;
     const svg=q('svg'),pick=ev=>Math.round(((ev.clientX-svg.getBoundingClientRect().left)*w/svg.getBoundingClientRect().width-left)/span*(n-1));
     svg.onpointermove=ev=>{if(!state.fixed&&ev.pointerType==='mouse')mark(pick(ev),false);};
     svg.onclick=ev=>mark(state.fixed||!ev.detail?state.point:pick(ev),!state.fixed);
     svg.onkeydown=ev=>{
       const offsets={ArrowRight:state.point+1,ArrowLeft:state.point-1,Home:0,End:n-1};
       if(Object.hasOwn(offsets,ev.key)){ev.preventDefault();mark(offsets[ev.key],true);}
       if(['Enter',' '].includes(ev.key)){ev.preventDefault();if(!ev.repeat)mark(state.point,!state.fixed);}
     };
     if(held)svg.focus({preventScroll:true});
     mark(state.point,state.fixed);
   }
   const observer=new ResizeObserver(paint);observer.observe(graph);paint();
   return ()=>observer.disconnect();
 }
 return {single,mount,freq,units,num,interval,clock};
})();
