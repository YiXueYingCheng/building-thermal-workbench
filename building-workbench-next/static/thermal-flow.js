/* Solver, thermostat and fixed probes belong to the revision. A paired
   natural-temperature run and optional records belong to the input bundle. */
const ThermalFlow=(()=>{const groups=[
 ['sensible','房间冷热','供暖、制冷显热','Daily','house'],
 ['supply','把除湿算进去','保存送风显热、潜热和总量，沿用上方除湿策略','Hourly','drop'],
 ['comfort','室内温湿度','室内外温度、相对湿度、含湿量','Timestep','temp'],
 ['actions','超温与温控过程','逐步室温、出力和可用的启停指令','Timestep','pulse'],
 ['roof','屋面与外墙','表面温度、热流与相邻室温','Timestep','roof']
];
const rates={Monthly:'逐月',Daily:'逐日',Hourly:'逐时',Timestep:'逐步'};
const icons={house:'M3 11 12 3l9 8 M5 10v11h14V10 M10 21v-6h4v6',drop:'M12 2C10 6 5 10 5 15a7 7 0 0 0 14 0c0-5-5-9-7-13Z M9 15q0 3 3 3',temp:'M9 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0 M12 9v8 M17 6h3 M17 10h2',pulse:'M2 12h4l4-8 4 16 4-8h4',roof:'M2 10 12 4l10 6 M3 14h18 M3 18h18',leaf:'M20 4C10 3 1 9 6 18c9 4 15-4 14-14Z M3 21l12-12'};
const icon=name=>`<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[name]}"/></svg>`;
const fmt=n=>Number(n).toLocaleString('zh-CN'),ck=x=>x?' checked':'',ds=x=>x?' disabled':'';
const select=(name,label,options,value,locked=false)=>`<label>${esc(label)}<select data-th="${name}" aria-label="${esc(label)}"${ds(locked)}>${options.map(([id,t])=>`<option value="${esc(id)}"${id===value?' selected':''}>${esc(t)}</option>`).join('')}</select></label>`;
const num=(key,label,n,limit='',unit='℃')=>`<label>${label}<span class="th-unit"><input type="number" data-th="${key}" aria-label="${label}" value="${esc(String(n??''))}" step="any" ${limit}>${unit?`<span>${unit}</span>`:''}</span></label>`;
const button=(key,label,css='')=>`<button type="button" data-therm-action="${key}" class="${css}">${esc(label)}</button>`;
const active=m=>!!(inputFlowWindow?.model===m&&!inputFlowWindow.design&&!inputFlowWindow.detail&&S.saved?.id===m.id&&S.saved.revision===m.revision&&S.record.factors.condition.operation.mode!=='inherited');
const cacheKey=m=>`g58-flow:4:${m.id}:${m.revision}:${S.saved.record_sha256}`;
const currentOp=()=>S.saved.factors.condition.operation;
const natural=x=>x.control==='natural';
const staged=m=>!!(m.thermo&&m.thermo.draft&&!S.dirty);
const mode=x=>natural(x)?'natural':x.both?'both':'controlled';
// The primary mode may change with the thermostat. A historical "both"
// remains the saved default even when the extra case is skipped this time.
const persistentMode=x=>natural(x)?'natural':currentOp().mode==='both'?'both':'controlled';
const supportedSteps=[1,2,5,10,15,30,60];
function usesDraft(m){
 return !!(m&&active(m)&&staged(m)&&m.recordingTier!=='full');
}
function runMode(m){
 return usesDraft(m)?mode(m.thermo.draft):S.record.factors.condition.operation.mode;
}
function stepMinutes(m){
 return usesDraft(m)?m.thermo.draft.step:S.record.numerics.step_minutes;
}
function stepChange(m){
 return staged(m)&&m.thermo.draft.step!==S.saved.numerics.step_minutes;
}
function chooseStep(m,n){
 if(!staged(m)||!active(m)||readonly()||m.pending||m.recovering||m.thermo.saving||!supportedSteps.includes(n))return;
 if(m.thermo.draft.step===n&&m.recordingTier!=='full')return;
 m.thermo.draft.step=n;
 touched(m);
}
function arrangement(m){
 if(!usesDraft(m))return {};
 const x=m.thermo.draft;
 if(natural(x)||x.both===(currentOp().mode==='both'))return {};
 return {include_natural:x.both};
}
function arranged(m){return arrangement(m).include_natural!==undefined;}
function needsReview(m){return !!(edits(m)||arranged(m)||request(m));}
function previewKey(m){
 const pair=arrangement(m).include_natural;
 return capabilityKey()+(pair===undefined?'':'|include_natural='+pair);
}
const fingerprint=t=>JSON.stringify(t?[Object.keys(t.frequencies).sort().map(k=>[k,t.frequencies[k]]),[...t.zones].sort(),[...t.surfaces].sort()]:null);
function usePlan(m,t,paired){
 if(!staged(m)||m.thermo.activated)return;
 const x=m.thermo.draft;
 if(typeof paired==='boolean'&&!natural(x))x.both=paired;
 if(t){
  Object.assign(x,{picks:copy(t.frequencies),rooms:[...t.zones],surfaces:[...t.surfaces],oneRoom:!!t.zones.length});
  m.recordingTier='custom';
 }
 if(t||typeof paired==='boolean'){m.thermo.activated=true;remember(m);}
}
// The same policy is used in the editor, check, budget and result views.
// Keep the legacy null / number meaning intact. Values in the model are kg/kg.
function original(record){
 const b=record?.factors?.building;
 return b?.native_control||(b?.definition_status==='checked_energyplus_import'?{mode:'native'}:null);
}
function shiftDecimal(n,power){
 if(!Number.isFinite(n))return null;
 const [base,exponent]=String(n).split('e');
 return Number(base+'e'+(Number(exponent||0)+power));
}
function humidityText(h,source=null){
 if(h===null)return '不主动控湿';
 if(Number.isFinite(h))return '相对湿度上限 '+h+'%';
 if(h?.mode==='shr'&&Number.isFinite(h.ratio))return '固定显热比 '+h.ratio;
 if(h?.mode==='supply'&&Number.isFinite(h.ratio))return '送风含湿量 '+shiftDecimal(h.ratio,3)+' g/kg';
 if(h?.mode==='inherit')return source?.humidity!==undefined&&source.humidity?.mode!=='inherit'?'沿用原模型 · '+humidityText(source.humidity):'沿用原模型除湿';
 return '除湿规则待核对';
}
function modeName(t){
 if(t?.mode==='native')return '原模型温控';
 if(t?.mode==='dual'||Number.isFinite(t?.heating)&&Number.isFinite(t?.cooling))
   return '双设定点 '+t.heating+'–'+t.cooling+' ℃';
 return '启停温控';
}
function describe(t,source=null){
 const label=modeName(t);
 return t&&t.humidity!==undefined?label+' · '+humidityText(t.humidity,source):label;
}
function moistureDefaults(t,source){
 const h=t?.humidity!==undefined?t.humidity:source?{mode:'inherit'}:null;
 const metric=h?.mode==='inherit'?source?.humidity:h;
 return {moisture:h===null?'none':Number.isFinite(h)?'rh':h?.mode||'unknown',
   rh:Number.isFinite(metric)?metric:60,
   shr:metric?.mode==='shr'?metric.ratio:0.7,
   supplyGrams:metric?.mode==='supply'?shiftDecimal(metric.ratio,3):7.7};
}
function humidity(x){
 if(x.moisture==='none')return null;
 if(x.moisture==='rh')return x.rh;
 if(x.moisture==='shr')return {mode:'shr',ratio:x.shr};
 if(x.moisture==='supply')return {mode:'supply',ratio:shiftDecimal(x.supplyGrams,-3)};
 return {mode:x.moisture};
}
function defaults(rows){
 const op=currentOp(),t=op.thermal_control,source=rows.native_control||original(S.saved);
 const template=rows.rooms.find(r=>r.active&&t?.zones?.includes(r.zone))||rows.rooms.find(r=>r.active);
 // Imported controls replace the previous selection in full. Preserve its explicit
 // time window when the user changes only a temperature or humidity setting.
 const savedHours=source&&t?op.overrides?.[template?.id]?.available:null;
 const available=savedHours?'custom':t?.availability||'inherit';
 const schedule=copy(savedHours||template?.hours||{weekday:Array(24).fill(1),weekend:Array(24).fill(1)});
 if(template?.hours?.sunday&&!schedule.sunday)schedule.sunday=[...schedule.weekend];
 return {control:op.mode==='natural'?'natural':t?.mode==='legacy'?'legacy':t?'dual':source?'native':'legacy',both:op.mode==='both',
   step:S.saved.numerics.step_minutes,low:t?.heating??source?.heating??16,high:t?.cooling??source?.cooling??26,
   ...moistureDefaults(t,source),available,
   schedule,
   target:t?.zones||[],legacy:template?.thresholds||[16,18,26,29],
   picks:{},rooms:[],surfaces:[],oneRoom:false,part:!!t?.zones?.length};
}
function remember(m){
 const z=m.thermo;if(!staged(m))return;
 try{sessionStorage.setItem(cacheKey(m),JSON.stringify({draft:z.draft,source:z.rows.record_sha256,main:m.outputContract,tier:m.recordingTier,placed:z.placed,activated:z.activated,paused:z.paused}))}catch{}
}
function restore(m,z,rows){
 z.rows=rows;z.source=rows.native_control||original(S.saved);z.initial=defaults(rows);z.draft=copy(z.initial);
 let stored;
 try{stored=JSON.parse(sessionStorage.getItem(cacheKey(m)))}catch{}
 if(stored?.source===rows.record_sha256&&stored.draft&&stored.draft.picks){
  z.draft={...copy(z.initial),...stored.draft};
  if(!supportedSteps.includes(z.draft.step))z.draft.step=z.initial.step;
  if(typeof z.draft.both!=='boolean')z.draft.both=z.initial.both;
  if(z.initial.schedule.sunday&&!z.draft.schedule.sunday){
   z.draft.schedule.sunday=[...(z.draft.available==='custom'?z.draft.schedule.weekend:z.initial.schedule.sunday)];
  }
  if(!stored.draft.moisture&&stored.draft.control==='dual'&&typeof stored.draft.humid==='boolean')z.draft.moisture=stored.draft.humid?'rh':'none';
  delete z.draft.humid;
  if(z.draft.target?.length)z.draft.part=true;z.placed=stored.placed||{};z.activated=stored.activated;z.paused=stored.paused;
  if(stored.main)m.outputContract=stored.main;
  if(stored.tier)m.recordingTier=stored.tier;
 }
 usePlan(m,m.generated?.identity?.thermal,m.generated?.identity?.include_natural);
 if(m.generated&&!matchesManifest(m,m.generated))invalidate(m);
}
function ensure(m){
 if(m.thermo)return m.thermo;
 const z=m.thermo={cache:new Map(),placed:{},loading:true};
 const source=cacheKey(m);
 z.wait=api('/api/thermal/options',{id:m.id,revision:m.revision}).then(data=>{
  z.loaded=data;
  if(source===cacheKey(m))restore(m,z,data);
 }).catch(e=>z.error=e.message).finally(()=>{z.loading=false;if(active(m)&&m.thermo===z)renderInputFlow()});
 return z;
}
function request(m){
 if(!active(m)||!staged(m)||recordScope(m).active==='full')return null;
 return draftRequest(m);
}
// Render pending output choices without enabling a review against the old step.
function draftRequest(m){
 const x=m.thermo.draft,frequencies={};
 for(const [key] of groups){
  if(!x.picks[key]||natural(x)&&['actions','supply','sensible'].includes(key))continue;
  frequencies[key]=x.picks[key];
 }
 if(!Object.keys(frequencies).length)return null;
 const manual=(frequencies.comfort||frequencies.actions)&&x.oneRoom;
 const rooms=manual?ThermalMap.roomScope(m.thermo):null;
 // If no chosen room is eligible, issue() stops the request. Never translate
 // an explicit nonempty selection into the server's [] (all rooms) shorthand.
 const zones=manual?(rooms.selected.length&&!rooms.unknown?rooms.selected.map(r=>r.zone):[...x.rooms]):[];
 return {frequencies,zones:zones.sort(),
         surfaces:frequencies.roof?[...x.surfaces].sort():[]};
}
function selection(m){
 if(!staged(m))return null;
 const {initial:i,source,draft:x}=m.thermo;
 const dual=x.control==='dual',legacy=x.control==='legacy';
 const cfg={mode:persistentMode(x),thermal:null,thresholds:null,zones:[],availability:'inherit'};
 const sameMode=cfg.mode===currentOp().mode;
 if(!dual&&!legacy)return sameMode&&x.control===i.control?null:cfg;
 const zones=x.part||x.target.length?[...x.target].sort():[];
 const sameScope=JSON.stringify([...i.target].sort())===JSON.stringify(zones);
 const available=x.available==='custom'?'inherit':x.available;
 const sameTime=x.available===i.available&&(x.available!=='custom'||dayTypes(i.schedule).every(k=>JSON.stringify(x.schedule[k])===JSON.stringify(i.schedule[k])));
 if(dual){
  cfg.thermal={mode:'dual',heating:x.low,cooling:x.high,humidity:humidity(x),availability:available,zones};
  const sameTemperatures=i.low===x.low&&i.high===x.high;
  const sameMoisture=JSON.stringify(humidity(i))===JSON.stringify(cfg.thermal.humidity);
  const sameOriginal=i.control==='native'&&source?.mode==='dual'&&!zones.length&&
    (x.moisture==='inherit'||(source.humidity?.mode==='shr'&&x.moisture==='shr'&&source.humidity.ratio===x.shr)||
      (source.humidity?.mode==='supply'&&x.moisture==='supply'&&source.humidity.ratio===cfg.thermal.humidity.ratio)||
      (x.moisture==='none'&&source.humidity===null)||(x.moisture==='rh'&&Number.isFinite(x.rh)&&source.humidity===x.rh));
  if(sameMode&&sameScope&&sameTemperatures&&sameTime&&(i.control==='dual'&&sameMoisture||sameOriginal))return null;
 }else{
  const changed=JSON.stringify(x.legacy)!==JSON.stringify(i.legacy);
  const explicit=x.moisture!=='inherit'&&(!!source||x.moisture!=='none');
  const samePolicy=JSON.stringify(humidity(i))===JSON.stringify(humidity(x));
  if(sameMode&&i.control==='legacy'&&!changed&&sameTime&&samePolicy&&(!explicit&&!source||sameScope))return null;
  if(explicit)cfg.legacy_humidity=humidity(x);
  if(source||changed||explicit||x.available!=='inherit'){
   if(source||changed)cfg.thresholds=x.legacy;
   cfg.zones=zones;cfg.availability=available;
  }
 }
 if(x.available==='custom')cfg.schedule=x.schedule;
 return cfg;
}
function issue(m){
 const z=m.thermo;
 if(!staged(m))return '';
 const x=z.draft,o=request(m);
 if(x.control==='dual'&&(!Number.isFinite(x.low)||!Number.isFinite(x.high)||x.high<=x.low))return '供暖下限需要低于制冷上限。';
 if(['legacy','dual'].includes(x.control)){
  if(x.moisture==='rh'&&(!Number.isFinite(x.rh)||x.rh<=0||x.rh>100))return '相对湿度上限须大于 0 且不超过 100%。';
  if(x.moisture==='shr'&&(!Number.isFinite(x.shr)||x.shr<=0||x.shr>1))return '显热比须大于 0 且不超过 1，例如 0.70。';
  if(x.moisture==='supply'&&!(humidity(x).ratio>0))return '请填写大于 0 的送风含湿量，单位为 g/kg。';
  if(!['none','rh','shr','supply'].includes(x.moisture)&&!(x.moisture==='inherit'&&z.source))return '请核对当前除湿方式，选择有效的除湿策略。';
 }
 if(x.control==='legacy'&&(!x.legacy.every(Number.isFinite)||!(x.legacy[0]<=x.legacy[1]&&x.legacy[1]<x.legacy[2]&&x.legacy[2]<=x.legacy[3])))return '启停温度需要按供暖启动、停止和制冷停止、启动排列。';
 if(!natural(x)&&x.control!=='native'&&x.available==='custom'&&!Object.values(x.schedule).some(d=>d.some(Boolean)))return '请至少选择一个可用时段。如需全程关机，可选自然室温。';
 if(!natural(x)&&x.control!=='native'&&x.part&&!x.target.length)return '请选择应用温控的房间，或改为全部可用空调房。';
 if(o?.frequencies.roof&&!o.surfaces.length)return '请勾选需要记录的实际屋面或外墙。';
 if((o?.frequencies.comfort||o?.frequencies.actions)&&x.oneRoom&&!x.rooms.length)return '请选择要记录的房间。';
 if(o?.frequencies.comfort||o?.frequencies.actions){
  const scope=ThermalMap.roomScope(z);
  if(scope.unknown)return '所选房间与当前方案不一致，请重新选择房间。';
  if(scope.actions&&!scope.equipped.length&&(x.oneRoom||z.rows.rooms.length)){
   return '温控过程需要有空调的房间。请加选空调房，或取消「超温与温控过程」后只记录温湿度。';
  }
 }
 if(edits(m)&&readonly())return '正在查看历史版本。要改步长、温控或固定测点，请先回到最新版本，或另存为方案。';
 return '';
}
// Probe edits live with this revision's pending controls, never in the shared editor.
function fixed(ex){
 const w=ex.wall_observations;
 return {wall_observations:w?.points?.length?copy(w):null,stack_response:copy(ex.stack_response||[])};
}
function fixedKey(ex){
 const p=fixed(ex),w=p.wall_observations;
 if(w){
  for(const pt of w.points)pt.fields.sort();
  w.points.sort((a,b)=>a.wall.localeCompare(b.wall));
 }
 p.stack_response.sort((a,b)=>a.wall.localeCompare(b.wall)||a.layer-b.layer);
 return JSON.stringify(p);
}
function probeExecution(m){
 if(!m||!active(m)||!staged(m)||m.recordingTier==='full'||!m.thermo.draft.probes)return S.record.execution;
 return {...S.record.execution,...m.thermo.draft.probes};
}
function edits(m){return !!(staged(m)&&(stepChange(m)||selection(m)||m.thermo.draft.probes));}
function externalNative(){
 return S.boot?.external_reuse&&S.saved?.factors?.building?.definition_status==='checked_energyplus_import';
}
function arrangementPanel(m){
 if(!usesDraft(m))return '';
 const x=m.thermo.draft;
 const off=natural(x),n=S.saved.factors.scope.site_ids.length,per=!off&&x.both?2:1;
 const summary=off?'仅自然室温':x.both?'温控、自然室温各一份':'仅温控';
 const tip=off?'空调关闭。需要两份对照时，请先在 01 选择温控方式，再在这里勾选「另算一份自然室温」。':
   x.both?(m.prepared?.reuse_review?'已核对原结果，详见下方。':'保持建筑和气象不变，准备预算时先查温控结果。'):
   currentOp().mode==='both'?'这次只安排温控。原方案的两种算例仍保留。':'勾选后，同一地点增加一份关闭空调的对照。';
 return `<section class="th-arrangement" aria-labelledby="th-arrangement-title">
  <div class="th-arrangement-head"><strong id="th-arrangement-title">本次计算安排</strong>
   <span class="th-case-quantity" role="status">${n} 个地点 · ${n*per} 份算例</span></div>
  <div class="th-arrangement-detail">
   ${off?'':`<label class="th-check"><input type="checkbox" data-th="both" aria-describedby="th-arrangement-hint"${ck(x.both)}${ds(m.pending||m.recovering||m.thermo.saving)}>另算一份自然室温</label><span class="th-chip">仅本次 · 不改版本</span>`}
   <span id="th-arrangement-hint"><b>${summary}</b>　${tip}</span>
  </div>
  ${externalNative()?`<div class="ar-x-entry"><div><b>已有结果怎么用</b><small>本地整份算例在准备预算时核对。这里只查外部历史文件中已保存的指标。${n>1?'可逐个地点核对。':''}</small></div>
  ${n>1?`<select aria-label="核对外部结果的地点" data-x-site>${S.saved.factors.scope.site_ids.map(site=>`<option value="${esc(site)}">${esc(S.boot.sites?.[site]?.name||site)}</option>`).join('')}</select>`:''}
  <button type="button" data-therm-action="external-reuse"${ds(m.pending||m.recovering||m.thermo.saving)}>查外部历史文件</button></div>`:''}
  </section>`;
}
function editLabel(m){
 return [stepChange(m)&&'步长',selection(m)&&'温控',m.thermo?.draft?.probes&&'固定测点'].filter(Boolean).join('、');
}
function editProbes(m,ex){
 if(!active(m)||S.dirty)return false;
 const z=m.thermo;
 if(!staged(m)||m.pending||m.recovering||z.saving||readonly()||recordScope(m).active==='full')
  throw Error('请先等方案读取完成，再调整固定测点。');
 if(fixedKey(ex)===fixedKey(probeExecution(m)))return true;
 if(fixedKey(ex)===fixedKey(S.saved.execution))delete z.draft.probes;
 else z.draft.probes=fixed(ex);
 z.activated=true;m.error='';m.message='已更新固定测点，原版本保留。';
 invalidate(m);remember(m);
 return true;
}
function assessmentKey(m){
 return JSON.stringify([m.thermo.rows.record_sha256,stepMinutes(m),runMode(m),selection(m),request(m),recordScope(m).contract,m.thermo.draft.probes||null]);
}
function payloadFor(m){
 return {id:m.id,revision:m.revision,source:m.thermo.rows.record_sha256,selection:selection(m),
         ...arrangement(m),...(stepChange(m)?{step_minutes:stepMinutes(m)}:{}),
         probes:m.thermo.draft.probes,thermal:request(m),contract:recordScope(m).contract};
}
function invalidate(m){
 m.generated=null;m.prepared=null;m.job=null;m.lastRecovered=null;
 if(m.id===S.id)S.generated=null;
}
// Requests which keep the saved mode deliberately have no include_natural.
// Missing fields on legacy manifests therefore mean the saved default.
function matchesChoices(m,thermal,included){
 const actual=included??(currentOp().mode==='both');
 return !edits(m)&&actual===(runMode(m)==='both')&&fingerprint(thermal)===fingerprint(request(m));
}
// A material study may have saved only one site or one side of the same
// revision. It remains inspectable but must not take over the main workflow.
function wholeScope(m,manifest){
 if(!manifest||manifest.partial_scope||manifest.identity?.selected_mode)return false;
 if(manifest.record_id!=null&&manifest.record_id!==m.id)return false;
 if(manifest.revision!=null&&manifest.revision!==m.revision)return false;
 const sites=manifest.identity?.selected_site_ids;
 return !sites||JSON.stringify(sites)===JSON.stringify(S.saved.factors.scope.site_ids);
}
function matchesManifest(m,manifest){
 if(!active(m))return manifest.identity?.include_natural===undefined;
 return !!(usesDraft(m)&&wholeScope(m,manifest)&&matchesChoices(m,manifest.identity?.thermal,manifest.identity?.include_natural));
}
async function recover(m,job){
 if(inputFlowWindow?.model!==m||inputFlowWindow.detail)return false;
 if(!active(m))return job.include_natural===undefined&&job.result?.identity?.include_natural===undefined&&job.result?.include_natural===undefined;
 await ensure(m).wait;
 if(!staged(m)||!active(m))return false;
 if(m.recordingTier==='full')return false;
 let prev=job.thermal||job.result?.identity?.thermal||job.result?.thermal_plan||null;
 let included=job.include_natural??job.result?.identity?.include_natural??job.result?.include_natural;
 if(job.kind==='prepare'&&job.bundle_id){
  const doc=m.generated?.id===job.bundle_id?m.generated:await api('/api/model-inputs/'+job.bundle_id+'/manifest.json');
  prev??=doc.identity?.thermal;
  included??=doc.identity?.include_natural;
  if(!active(m)||!staged(m)||!wholeScope(m,doc))return false;
  if((included??(currentOp().mode==='both'))!==(doc.identity?.include_natural??(currentOp().mode==='both')))return false;
  if(fingerprint(prev)!==fingerprint(doc.identity?.thermal))return false;
  if(!m.thermo.activated)m.outputContract=job.result?.output_contract||job.output_contract||m.outputContract;
  usePlan(m,prev,included);
  if(!matchesManifest(m,doc))return false;
  const contract=job.result?.output_contract||job.output_contract;
  if(contract&&recordScope(m).contract!==contract)return false;
  m.generated=doc;
  return true;
 }
 if(!active(m)||job.kind==='generate'&&job.result&&!wholeScope(m,job.result))return false;
 usePlan(m,prev,included);
 return matchesChoices(m,prev,included);
}
async function lookup(m,key,entry,large=false){
 const z=m.thermo;
 if(entry.stock?.busy||!entry.payload?.thermal||entry.payload.selection||entry.payload.probes||entry.payload.step_minutes||entry.payload.include_natural!==undefined||runMode(m)==='both')return;
 const a=entry.stock={busy:true,visible:entry.stock?.visible,large};
 const paint=()=>{
  if(active(m)&&m.thermo===z&&key===assessmentKey(m)&&z.cache.get(key)===entry){
    const wrapper=inputFlowDialog().querySelector('[data-th-stock]');
    if(wrapper)wrapper.innerHTML=ThermalLedger.panel(a,false);
  }
 };
 paint();
 try{a.data=await api('/api/thermal/stock',{...entry.payload,include_large:large});}
 catch(e){a.error=e.message;}
 finally{a.busy=false;paint();}
}
async function inspect(m,retry=false,forList=false){
 const z=m.thermo;
 if(!staged(m)||!active(m)||issue(m)||recordScope(m).active==='full'||(!forList&&!needsReview(m)))return;
 const key=assessmentKey(m),old=z.cache.get(key);
 if(old&&!(retry&&old.error))return;
 const payload=copy(payloadFor(m));
 const entry={busy:true,payload};
 z.cache.set(key,entry);
 refreshReceipt(m);
 entry.wait=api('/api/thermal/assess',{...payload,inventory:true})
    .then(data=>{entry.data=data}).catch(e=>{entry.error=e.message}).finally(()=>{entry.busy=false});
 await entry.wait;
 for(const [k,r] of z.cache){
  if(z.cache.size<=16)break;
  if(k!==key&&!r.busy&&![...(r.sites?.values()||[])].some(site=>site.busy)&&!r.stock?.busy)z.cache.delete(k);
 }
 // A late reply belongs only to the checked revision, selections and frequencies.
 if(m.thermo===z&&active(m)&&staged(m)&&key===assessmentKey(m)){
  refreshReceipt(m);
  resumeStock(m);
  if(entry.data)freshPreview(m);
 }
}
function resumeStock(m){
 if(!active(m)||!staged(m)||edits(m)||!request(m)||arranged(m)||runMode(m)==='both')return;
 const z=m.thermo,key=assessmentKey(m),entry=z.cache.get(key);
 if(entry?.data&&!entry.stock)void lookup(m,key,entry);
}
function withScope(list,chosen,kind,labels){
 return `<div class="th-pick">${list.map(([id,label])=>`<label><input type="checkbox" data-th="${kind}" value="${esc(id)}"${ck(chosen.includes(id))}>${esc(label)}</label>`).join('')||`<span>${esc(labels||'未找到相符对象')}</span>`}</div>`;
}
function collapsible(z,key,title,content,open=false){
 return `<details class="th-more" data-th-section="${key}"${(z.placed?.[key]??open)?' open':''}><summary>${title}</summary>${content}</details>`;
}
function members(z,key){
 if(key==='target')return z.rows.rooms.filter(r=>r.active).map(r=>r.zone);
 if(key==='rooms')return ThermalMap.roomScope(z).eligible.map(r=>r.zone);
 return z.rows.faces.filter(f=>key==='surfaces'||f.type===(key==='roof'?'Roof':'Wall')).map(f=>f.name);
}
const fieldOf=key=>key==='roof'||key==='wall'?'surfaces':key;
function picked(z,key){
 const x=z.draft,field=fieldOf(key);
 if(key==='target'&&!x.part&&!x.target.length)return members(z,key);
 if(key==='rooms')return ThermalMap.roomScope(z).selected.map(r=>r.zone);
 return x[field];
}
function applyScope(m,key,items){
 const z=m.thermo,x=z.draft,field=fieldOf(key);
 if(key==='roof'||key==='wall'){
  const range=new Set(members(z,key));
  items=[...x.surfaces.filter(id=>!range.has(id)),...items];
 }
 if(field==='rooms'){
  const available=new Set(members(z,key));
  items=items.filter(id=>available.has(id));
 }
 const ids=[...new Set(items)].sort();
 if(JSON.stringify([...picked(z,field)].sort())===JSON.stringify(ids))return;
 if(field==='target')x.part=true;
 if(field==='rooms'){
  // Keep manual choices currently hidden by the actions-only filter. Changing
  // the visible selection must not erase the user's other temperature rooms.
  ids.push(...ThermalMap.roomScope(z).hidden.map(r=>r.zone));
  x.oneRoom=true;
 }
 x[field]=ids;
 touched(m);
}
const mapIcon='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M3 4h18v16H3z M3 11h5m4 0h9 M14 4v7 M10 15v5"/></svg>';
function mapButton(key,title){
 return `<button type="button" data-therm-action="map-${key}" class="tp-map" aria-haspopup="dialog">${mapIcon}${title}</button>`;
}
function bulk(z,key,noun){
 const all=members(z,key),set=new Set(picked(z,key)),n=all.filter(id=>set.has(id)).length;
 return `<div class="tp-bulk"><span>${n} / ${all.length}</span>
   <button type="button" data-therm-action="all-${key}"${ds(n===all.length)}>全选${noun}</button>
   <button type="button" data-therm-action="none-${key}"${ds(!n)}>清空${noun}</button></div>`;
}
function roomList(z,key){
 const target=key==='target';
 const opts=target?z.rows.rooms.filter(r=>r.active):ThermalMap.roomScope(z).eligible;
 return `<div class="tp-list"><div class="tp-title"><b>${target?'本次调整温控':'记录范围'} · ${opts.length} 间可选</b>${bulk(z,key,'房间')}</div>`+
  withScope(opts.map(r=>[r.zone,r.zone+(r.active?'':' · '+ThermalMap.roomLabel(r))]),picked(z,key),key)+'</div>';
}
function surfaceList(m,key){
 const z=m.thermo,roof=key==='roof',text=roof?'屋面':'外墙';
 const opts=z.rows.faces.filter(f=>f.type===(roof?'Roof':'Wall'));
 if(!opts.length)return '';
 const walls=new Map((m.wallEditor?.geometry?.walls||[]).filter(w=>w.exterior).map(w=>[w.id,w]));
 const ids=opts.map(f=>[f.name,[f.name,!roof&&walls.get(f.name)?.direction,f.zone].filter(Boolean).join(' · ')]);
 return `<div class="tp-list"><div class="tp-title"><b>${text}</b>${bulk(z,key,text)}</div>`+
   withScope(ids,z.draft.surfaces,'surfaces')+'</div>';
}
function sharedPoints(m,q,fromFixed=false){
 if(!q?.frequencies.roof||!q.surfaces.length)return '';
 return ThermalOutputs.overlap(probeSettings().config,m.thermo.rows.faces,q,fromFixed,stepMinutes(m));
}
function roomsBlock(z,comfort,actions){
 const x=z.draft;
 if(!comfort&&!actions)return '';
 const title=[comfort&&'室内温湿度',actions&&'超温与温控过程'].filter(Boolean).join(' · ');
 const {selected,equipped,hidden}=ThermalMap.roomScope(z);
 const counts=[comfort&&('温湿度 '+selected.length+' 间'),actions&&('温控过程 '+equipped.length+' 间')].filter(Boolean);
 const scope=z.rows.rooms.length?counts.join(' · '):'按实际模型核对房间';
 const note=actions?'温控过程按实际设备连接核对，作息全天关闭也可记录。':'';
 const extra=comfort&&actions&&selected.length>equipped.length?'其中 '+(selected.length-equipped.length)+' 间无空调，只记录温湿度。':
   hidden.length?'之前选的 '+hidden.length+' 间无空调房已保留，勾回「室内温湿度」即可查看。':'';
 return `<section class="tp-scope tp-rooms">
 <div class="tp-title"><b>${title}</b>${mapButton('rooms','从平面图选房间')}</div>
 <div class="tp-row"><strong>${scope}</strong><label class="th-check"><input type="checkbox" data-th="oneRoom"${ck(x.oneRoom)}>只记录指定房间</label></div>
 ${x.oneRoom?roomList(z,'rooms'):''}
 <p>${extra}${note}选房只影响记录，不改变 01 的温控范围。</p></section>`;
}
function facesBlock(m,q){
 if(!q?.frequencies.roof)return '';
 const z=m.thermo,x=z.draft,types=new Set(z.rows.faces.map(f=>f.type));
 const n=members(z,'roof').filter(id=>x.surfaces.includes(id)).length;
 return `<section class="tp-scope tp-faces">
 <div class="tp-title"><b>屋面与外墙</b><div class="tp-row">${types.has('Roof')?mapButton('roof','平面图选屋面'):''}${types.has('Wall')?mapButton('wall','平面图选外墙'):''}</div></div>
 <div class="tp-row"><strong>屋面 ${n} 面 · 外墙 ${x.surfaces.length-n} 面</strong>${x.surfaces.length?'<span>'+esc(x.surfaces.slice(0,3).join('、'))+(x.surfaces.length>3?' 等':'')+'</span>':'<span>请在图上或清单中选择</span>'}</div>
 <p>本次每面记录 4 项，含外表面温度、内表面温度、内表面导热流密度和相邻室温。要单选某项或固定保存，请用 03。</p>
 ${sharedPoints(m,q)}
 ${collapsible(z,'faces','按编号选择或全选',surfaceList(m,'roof')+surfaceList(m,'wall'))}</section>`;
}
function paired(x){
 if(natural(x)||!x.both)return '';
 return `<div class="tp-pair"><div><b>温控算例</b><span>按 01 的设置运行。可记录冷热、除湿、温控过程和环境数据。</span></div>
 <div><b>自然室温算例</b><span>空调关闭。可记录室内温湿度、屋面和外墙，不记录空调出力与启停。</span></div></div>`;
}
function dayTypes(hours){return hours?.sunday?['weekday','weekend','sunday']:['weekday','weekend'];}
function dayLabel(day,hours){return day==='weekday'?'工作日':day==='sunday'?'周日':hours?.sunday?'周六':'周末';}
function clockStrip(day,numbers,hours){
 return '<div class="th-hours">'+numbers.map((on,i)=>{
  const start=String(i).padStart(2,'0'),end=String(i+1).padStart(2,'0'),desc=dayLabel(day,hours)+' '+start+':00–'+end+':00';
  return '<label title="'+desc+'"><input type="checkbox" aria-label="'+desc+'" data-th="time-'+day+'-'+i+'"'+ck(on)+'><span>'+start+'</span></label>';
 }).join('')+'</div>';
}
function operatingTime(z){
 const x=z.draft;
 if(x.available!=='custom'){
  const rows=z.rows.rooms.filter(r=>r.active&&(!x.target.length||x.target.includes(r.zone)));
  const different=rows.some(r=>!r.always&&r.hours);
  if(x.available!=='inherit'||!different)return '';
  return collapsible(z,'schedule',z.source?'查看代表日空调作息':'查看当前房间作息',(z.source?'<p>这里只列出代表时段。未修改的可用时段按原文件日历执行。</p>':'')+rows.map(r=>'<div class="th-actual"><b>'+esc(r.zone)+'</b><span>'+dayTypes(r.hours).map(day=>dayLabel(day,r.hours)+' '+humanHours(r.hours?.[day])).join(' · ')+'</span></div>').join(''));
 }
 const hours=x.schedule;
 return '<div class="th-schedule"><div class="th-head"><b>允许空调运行的小时</b><span>深色可用 · 每格从标注整点起算 1 小时</span></div>'+
 '<div class="th-row">'+button('daytime','白天 08–18')+button('night','夜间 20–次日 08')+button('every','全天')+button('mirror','周末同工作日')+'</div>'+
 dayTypes(hours).map(k=>'<p><b>'+dayLabel(k,hours)+'</b>　'+humanHours(hours[k])+'</p>'+clockStrip(k,hours[k],hours)).join('')+
 '<p class="th-info">保存至所选房间的方案作息。建筑默认作息与其他方案保持不变。</p></div>';
}
function humanHours(row){
 if(!row)return '沿用';
 if(row.every(Boolean))return '全天';
 let spans=[],start=null;
 for(let i=0;i<=24;i++){
  if(row[i]&&start==null)start=i;
  if(!row[i]&&start!=null){spans.push(String(start).padStart(2,'0')+':00–'+String(i).padStart(2,'0')+':00');start=null;}
 }
 return spans.join('、')||'关闭';
}
function humidityHint(h){
 if(Number.isFinite(h))return '室温在设定范围内也可主动除湿。实际湿度请查看温湿度记录。';
 if(h?.mode==='shr')return '显热比是制冷时显冷量占总冷量的目标比例。实际潜冷量请查送风记录。';
 if(h?.mode==='supply')return '设定制冷时每千克干空气中的水蒸气克数。房间湿度随送风和室内条件变化。';
 if(h===null)return '制冷时仍可能除湿，室温合适时不会为湿度单独开机。';
 return '沿用文件中的除湿规则。';
}
function moisturePanel(z){
 const x=z.draft;
 const list=[['none','不主动控湿'],['rh','主动控湿 · 相对湿度上限'],['shr','固定显热比'],['supply','指定送风含湿量']];
 if(z.source)list.unshift(['inherit','沿用原模型']);
 const key=x.moisture;
 const effective=key==='inherit'?z.source?.humidity:humidity(x);
 const detail=key==='rh'?num('rh','相对湿度上限目标',x.rh,'min="0" max="100"','%'):
   key==='shr'?num('shr','目标显热比',x.shr,'min="0" max="1"',''):
   key==='supply'?num('supplyGrams','送风含湿量',x.supplyGrams,'min="0"','g/kg'):
   key==='inherit'?`<strong class="th-source-setting">${esc(humidityText(effective))}</strong>`:'';
 const byTemp=x.control==='legacy';
 const usesRH=key==='rh'||Number.isFinite(effective);
 const hint=byTemp&&usesRH?'湿度上限仅在空调启用时生效。要在室温合适时也能除湿，请选「双设定点」。':
   usesRH?humidityHint(60):humidityHint(effective);
 return `<div class="th-humidity"><div class="th-row">
  ${select('moisture','除湿策略',list,key)}${detail}</div><p class="th-info" aria-live="polite">${esc(hint)}</p></div>`;
}
function importedControl(z){
 const t=z.source,dual=t?.mode==='dual';
 const name=dual?'双设定点 '+t.heating+'–'+t.cooling+' ℃':'原模型温控';
 const humidity=t?.humidity===undefined?'按原文件执行':humidityText(t.humidity);
 const x=z.draft,canAdjust=dual&&z.rows.rooms.some(r=>r.active)&&x.low===t.heating&&x.high===t.cooling&&x.available==='inherit'&&!x.part&&!x.target.length;
 return `<div class="th-origin">
  <div><span>温控方式</span><strong>${esc(name)}</strong></div>
  <div><span>除湿策略</span><strong>${esc(humidity)}</strong>${canAdjust?button('edit-humidity','保留原温度，调整除湿','th-link'):''}</div>
  <div><span>空调可用时段</span><strong>${t?.availability==='always'?'全天可用':'沿用原模型作息'}</strong></div>
 </div>
 <p class="th-info">${esc(t?.reason||humidityHint(t?.humidity))}${z.rows.rooms.some(r=>r.active)?' 选择「双设定点」可修改温度上下限和除湿策略。':''}</p>`;
}
function before(m){
 if(!active(m))return '';
 const z=ensure(m);
 if(z.loaded&&!z.draft)restore(m,z,z.loaded);
 if(z.loading)return `<div class="th-loading" role="status">正在读取房间和当前温控…</div>`;
 if(z.error)return `<div class="th-warning">当前温控未读到 · ${esc(z.error)} ${button('retry','重新读取')}</div>`;
 if(S.dirty)return '<div class="th-warning">方案有未保存的编辑，请先保存或撤销，再选本次温控。</div>';
 const x=z.draft,dual=x.control==='dual',off=natural(x),opts=z.rows.rooms.filter(r=>r.active);
 const source=z.source,originalMode=!!source&&x.control==='native';
 const core=[['legacy','启停温控','按四个温度控制启停'],['dual','双设定点','调节温度上下限与除湿策略'],['natural','自然室温','只算关闭主动冷热和除湿的工况']];
 const titles=source?[['native','沿用原模型','保留导入时的温控和除湿'],core[1],core[0],core[2]]:core;
 const frozen=S.dirty||m.pending||m.recovering||z.saving;
 const picker=`<div class="th-modes${source?' th-imported':''}" role="radiogroup" aria-label="温控方式">${titles.map(([id,title,note])=>`<label><input type="radio" name="thermal-mode" data-th="control" value="${id}"${ck(id===x.control)}${ds((id==='dual'||(id==='legacy'&&source))&&!opts.length)}><span><strong>${title}</strong><small>${note}</small></span></label>`).join('')}</div>`;
 const different=selection(m);
 const ranges=new Set(opts.map(r=>r.thresholds?.join('/')));
 const varied=ranges.size>1&&JSON.stringify(x.legacy)===JSON.stringify(z.initial.legacy);
 const rangeText=varied?'各房间沿用自己的启停温度':
   `低于 ${x.legacy[0]??'—'} ℃ 启暖，到 ${x.legacy[1]??'—'} ℃ 停。高于 ${x.legacy[3]??'—'} ℃ 启冷，到 ${x.legacy[2]??'—'} ℃ 停。`;
 const limitFields=collapsible(z,'limits','调整启停温度',`<div class="th-row">${['供暖启动','供暖停止','制冷停止','制冷启动'].map((t,i)=>num('threshold'+i,t,x.legacy[i])).join('')}</div>${ranges.size>1?'<p>上方以第一间为例。调整温度后，所选房间采用相同的四个值。只改时段，各房间仍保留自己的温度。</p>':''}`);
 const multi=opts.length>1?`<label class="th-check"><input type="checkbox" data-th="part"${ck(x.part||x.target.length)}>只调整部分房间</label>`:'';
 const scope=`<div class="th-row">${select('available','空调可用时段',[['inherit','沿用房间作息'],['always','全天可用'],['custom','自定义作息']],x.available)}
 ${multi}${opts.length>1?mapButton('target','从平面图选房间'):''}</div>${operatingTime(z)}
 ${x.part||x.target.length?roomList(z,'target')+`<p class="th-info">其他房间沿用${source?'原模型温控':'原启停'}和作息。不会为无空调房增设设备。</p>`:''}`;
 const controls=off?`<p class="th-info">${currentOp().mode==='natural'?'沿用方案的自然室温设置。':'这里会将方案改为仅算自然室温，核对后保存为新版本。若想保留温控并加算一份对照，请恢复已保存温控，在上方「本次计算安排」中勾选。'}</p>`:
 originalMode?importedControl(z):`
 <div class="th-climate">
 ${dual?`<div class="th-temperatures"><div class="th-row th-limits">${num('low','供暖下限',x.low)}<span class="th-join">至</span>${num('high','制冷上限',x.high)}</div>
 <p class="th-info">预计室温在范围内时，无需为调温开机。</p></div>`:
 `<div class="th-temperatures"><b>启停温度</b><p class="th-info">${esc(rangeText)}</p>${limitFields}</div>`}
 ${moisturePanel(z)}</div>
 ${scope}`;
 return `<fieldset class="th-block th-controls"${ds(frozen)}><div class="th-head"><h3><span>01</span>房间怎么控温与除湿</h3>
 ${different?button('reset','恢复已保存温控','th-link'):`<span class="th-chip">沿用 v${esc(String(m.revision))} · ${opts.length} 间可用空调房</span>`}</div>
 ${picker}${source&&!opts.length?'<p class="th-info">当前没有可调的空调房，请核对原模型的设备和可用时段。</p>':''}${controls}
 <div data-th-combo-note aria-live="polite">${different?'<p class="th-warning">温控有变化。核对后可和步长、固定测点的修改一起保存，原版本、预算和结果保留。</p>':''}</div></fieldset>`;
}
function work(m){
 if(!active(m)||!staged(m))return '';
 const z=m.thermo,x=z.draft;
 if(recordScope(m).active==='full')return '<section class="th-block"><p>全量记录沿用已选原批次的运行条件。本次安排、步长和加选指标已暂存，切回自定义可以继续。</p></section>';
 const choice=draftRequest(m),keys=choice?.frequencies||{},rooms=ThermalMap.roomScope(z);
 const choices=groups.map(([key,title,note,rec,pic])=>{
  const off=natural(x)&&['sensible','supply','actions'].includes(key),rate=x.picks[key],on=!!rate&&!off;
  const hint=off?'自然室温没有空调出力':key==='actions'&&(x.control==='dual'||x.control==='native'&&z.source?.mode==='dual')?'逐步室温和出力，双设定点无原启停指令':note;
  const cadence=on?select('rate-'+key,title+'保存频率',Object.entries(rates).map(([id,l])=>[id,id==='Timestep'?'每 '+stepMinutes(m)+' 分钟':l]),rate,key==='actions'):'';
  const range=key==='roof'?(x.surfaces.length?x.surfaces.length+' 面':'待选表面'):['sensible','supply'].includes(key)?'全部适用空调房':
   !z.rows.rooms.length?'按实际模型核对':key==='actions'?rooms.equipped.length+' 间空调房':rooms.selected.length+' 间';
  return `<div data-goal-key="${key}" class="th-goal${on?' picked':''}${off?' off':''}">
  <label><input type="checkbox" data-th="goal" value="${key}"${ck(on)}${ds(off)}>${icon(pic)}<span><b>${title}</b><small>${hint}</small>${on?'<em class="tp-range">'+range+'</em>':''}</span></label>
  ${cadence}</div>`;
 }).join('');
 const zonePick=roomsBlock(z,keys.comfort,keys.actions),faces=facesBlock(m,choice);
 const canAdd=groups.some(([k])=>!keys[k]&&(!natural(x)||!['sensible','supply','actions'].includes(k)));
 const target=natural(x)?null:x.control==='native'||x.moisture==='inherit'?z.source?.humidity:x.moisture==='rh'?x.rh:null;
 const prompt=Number.isFinite(target)&&!x.picks.comfort?`<div class="th-warning">要核对 ${esc(String(target))}% 控湿目标，需要室内相对湿度记录。${button('add-rh','加存逐步温湿度','th-link')}</div>`:'';
 return `<fieldset class="th-block th-research"${ds(S.dirty||m.pending||m.recovering||z.saving)}>
 <div class="th-head"><h3><span>02</span>这次想看什么</h3><div class="tp-row"><span class="th-caption">可多选 · 仅本次加存</span>${canAdd?button('pick-all','全选可用项','th-link'):''}${choice?button('clear','清空本次加选','th-link'):''}</div></div>
 ${paired(x)}
 <div class="th-goals">${choices}</div>
 ${zonePick||faces?'<div class="tp-scopes">'+zonePick+faces+'</div>':''}${prompt}
 ${choice?`<div class="th-foot"><span>${choice.frequencies.sensible&&choice.frequencies.supply?'已搭配房间冷热，可单独取消。':''}对象、指标、频率相同时只存一份。不同频率分别保留。</span></div>`:
 '<p class="th-info">不加选时沿用下方保存档位。选择指标后可分别调整频率。</p>'}
 <div class="th-feedback" data-th-feedback aria-live="polite">${feedback(m)}</div></fieldset>`;
}
function feedback(m){
 if(!staged(m))return '';
 const x=issue(m),z=m.thermo;
 if(x)return `<p class="th-warning">${esc(x)}</p>`;
 if(!needsReview(m))return '';
 const a=z.cache.get(assessmentKey(m));
 if(a?.error)return `<p class="th-warning">${esc(a.error)} ${button('recheck','重新核对')}</p>`;
 if(!a)return '<div class="th-review"><span>'+(arranged(m)&&!edits(m)&&!request(m)?'本次只调整算例组合，核对后可沿用当前版本生成输入。':'选好步长、温控和保存内容后一起核对。')+'</span>'+button('check','核对本次选择')+'</div>';
 if(!a.data)return '<p class="th-info">正在核对本次选择，可关闭后再回来。</p>';
 const d=a.data;
 return d.cases.map(side=>{
   const c=side.inventory.counts;
   const draft=z.draft,source=z.source;
   const policy=draft.control==='native'?source:draft.control==='dual'?{mode:'dual',heating:draft.low,cooling:draft.high,humidity:humidity(draft)}:
    {mode:'legacy',humidity:humidity(draft)};
   const name=side.mode==='natural'?'自然室温':(side.dual&&policy?.mode==='dual'?side.dual+' 间':'')+describe(policy,source);
   const total=c.total?`<span>02 与 03 合计 ${fmt(c.total)} 条 · 原有 ${fmt(c.original)} 条 · 新增 ${fmt(c.added)} 条${c.shared?' · 其中共用 '+fmt(c.shared)+' 条':''}</span>`:'';
   return `<div class="th-count"><span><b>${esc(name)}${side.humidistats?' · '+fmt(side.humidistats)+' 间设湿度上限':''}</b>${total}</span>
   ${c.total?`<strong>${fmt(c.points)} <small>个所选读数</small></strong>`:''}</div>
   ${side.warnings.filter(t=>!(side.mode==='natural'&&t.includes('温控一侧'))).map(t=>`<p class="th-info">${esc(side.dual&&policy?.mode==='dual'&&t.includes("EMS")?"双设定点由引擎调温，原启停指令不适用。其他房间仅保留可核实的指令。":t)}</p>`).join('')}`;
 }).join('')+
 button('list','查看最终输出清单','th-link ol-checked')+
 (d.locations>1?'<p class="th-info">上述计数取首个地点作为示例，完整清单按各地点实际模型核对。</p>':'')+
  (request(m)&&!edits(m)&&!arranged(m)&&runMode(m)!=='both'?`<div data-th-stock>${ThermalLedger.panel(a.stock,false)}</div>`:'');
}
function pendingPreview(m){
 if(!usesDraft(m)||!edits(m))return '';
 const x=m.thermo.draft,n=S.saved.factors.scope.site_ids.length;
 const subjects=natural(x)?'自然室温':x.both?'温控和自然室温各一份':'温控';
 const probes=probeSettings();
 return `<section class="th-block" data-th-pending><h3>本次输入预览</h3><p>${n} 个地点 · 每个地点${subjects} · 共 ${n*(mode(x)==='both'?2:1)} 个算例 · 每 ${stepMinutes(m)} 分钟求解。</p>
 <p class="th-info">固定测点涉及 ${probes.config.points.length} 个表面、${probes.layers.length} 个材料层。可在保存前预览最终输出清单。</p></section>`;
}
function summary(m){
 if(!active(m)||!staged(m)||recordScope(m).active==='full')return '';
 const g=m.generated;
 if(!g||(!g.identity?.thermal&&!g.cases?.some(c=>c.thermal_control)&&!m.thermo.source&&runMode(m)!=='both'))return '';
 // When a controlled case is reused, prepared cases are only the remaining
 // subset. Never label the earlier model using the next case's receipt.
 const receipts=m.prepared?.reuse_review?null:m.prepared?.thermal_recording;
 const heading=m.prepared?.reuse_review?'本次完整输入 · 温控与自然室温':receipts?'已核对待执行清单':'已生成模型输入';
 return `<section class="th-block th-verified"><div class="th-head"><h3>${icon('pulse')} ${heading}</h3><span class="th-chip">未启动计算</span></div>
 ${(g.cases||[]).map((c,i)=>{
  const t=c.thermal_control||currentOp().thermal_control||m.thermo.source,r=receipts?.[i]||c.thermal_recording;
  const description=describe(t,m.thermo.source)+(t?.zones?.length?' · '+t.zones.length+' 间':'');
  return `<div class="th-case"><b>${esc(c.city||'')} · ${c.mode==='natural'?'自然室温':esc(description)}</b>
   ${r?`<p>02 加选 ${r.count} 条 · ${fmt(r.points)} 个读数${receipts?` · 在主结果与固定测点之外新增 ${r.added} 条`:''}</p>${r.warnings.map(w=>`<p>${esc(t?.mode==='dual'&&w.includes("EMS")?"双设定点不使用原启停指令，温控效果可查室温和冷热出力。":w)}</p>`).join('')}`:''}
   <div class="th-hash">输入指纹 ${esc(c.model_sha256?.slice(0,14)||'待核对')} · 以实际结果回读为准</div></div>`;
 }).join('')}</section>`;
}
function stats(m,s){
 if(!active(m)||!staged(m)||s.active==='full'||(!needsReview(m)&&!currentOp().thermal_control&&runMode(m)!=='both'))return recordingStats(s);
 return `<div class="th-estimate"><b>资源预估</b> · ${runMode(m)==='both'?'准备清单时按地点核对已有温控结果。':''}研究读数只统计所选指标，文件体积、耗时和内存见准备后的预算。</div>`;
}
function refreshReceipt(m){
 if(!active(m))return;
 const d=inputFlowDialog(),box=d.querySelector('[data-th-feedback]');
 if(box)box.innerHTML=feedback(m);
 updateFooter(d,m);
}
function ready(m){
 if(!active(m))return true;
 if(!staged(m)||edits(m)||issue(m))return false;
 if(m.generated&&matchesManifest(m,m.generated))return true;
 if(!needsReview(m))return true;
 return !!m.thermo.cache.get(assessmentKey(m))?.data;
}
function updateFooter(d,m){
 const z=m.thermo;
 const next=d.querySelector('.input-flow-footer .primary');
 if(!next||!active(m)||S.dirty||recordScope(m).active==='full')return;
 if(!z?.draft){next.disabled=true;return;}
 if(next.dataset.inputFlow&&!next.dataset.thNext){
   next.dataset.thNext=next.dataset.inputFlow;next.dataset.thNextName=next.textContent;
 }
 const change=edits(m),pending=m.recovering||m.pending||z.saving;
 const need=needsReview(m)&&!m.generated;
 const measure=need?z.cache.get(assessmentKey(m)):null;
 const e=issue(m);
 let preview=d.querySelector('.input-flow-footer .ol-open');
 if(!preview){
   next.insertAdjacentHTML('beforebegin',button('list','预览输出清单','ol-open'));
   preview=next.previousElementSibling;
   preview.title='查看原有、新增与共用的输出';
 }
 preview.disabled=!!(pending||e);
 const note=d.querySelector('#input-flow-status strong');
 const extra=d.querySelector('.input-flow-result [data-input-flow=generate]');
 if(extra)extra.disabled=!!(pending||!ready(m));
 if(need&&!measure?.data){
  delete next.dataset.inputFlow;
  next.dataset.thermAction=measure?.error?'recheck':'check';
  next.textContent=measure?.busy?'正在核对…':measure?.error?'重新核对':'核对本次选择';
  next.disabled=!!(pending||e||measure?.busy);
  if(note&&!pending)note.textContent=e||measure?.error||(measure?.busy?'正在核对，可关闭后再回来。':
    change?editLabel(m)+'待保存，先核对本次选择。':arranged(m)?'本次调整算例组合，沿用 v'+m.revision+'，不新增版本。':'选好后一起核对。此步不保存、不计算。');
  return;
 }
 if(change){
  delete next.dataset.inputFlow;
  next.dataset.thermAction='save';next.textContent=z.saving?'正在保存…':'保存为新版本并继续';
  next.disabled=!!(pending||e||!measure?.data);
  if(note&&!m.error)note.textContent=editLabel(m)+'将保存为一个新版本。'+(arranged(m)||runMode(m)==='both'?'自然室温对照和 ':'')+'02 的加选仅用于本次输入。';
 }else{
  delete next.dataset.thermAction;
  next.dataset.inputFlow=next.dataset.thNext;next.textContent=next.dataset.thNextName;
  const preview=inputFlowPreview(m);
  next.disabled=!!(pending||!ready(m)||(!m.generated&&!preview?.generation?.supported));
  if(note&&!m.error&&!m.pending){
   if(e)note.textContent=e;
   else if(measure?.data&&!m.generated)note.textContent=(arranged(m)?'沿用 v'+m.revision+'，不新增版本。':'已核对本次选择。')+'下一步只生成输入，不启动计算。';
  }
  if(note&&!m.error&&!m.pending&&!e&&m.generated&&(arranged(m)||m.generated.identity?.thermal||m.generated.cases?.some(c=>c.thermal_control)||z.source)){
   const counts=m.generated.cases.map(c=>c.thermal_recording?.count||0).reduce((a,b)=>a+b,0);
   note.textContent=m.prepared?.native_reuse?.reused&&m.prepared?.existing_batch?'已找到同条件结果 · 无需重算':
     m.prepared?.reuse_review?'复用核对完成 · 未提交计算':
     (m.prepared?'已准备清单':'已生成输入')+(counts?' · '+counts+' 条研究序列':'')+' · 本次未提交';
   const info=document.createElement('button');info.type='button';info.dataset.thermAction='show';info.className='th-link';info.textContent='查看核对记录';note.append(info);
  }
 }
}
function tier(m,t){
 if(!active(m)||!staged(m))return;
 const z=m.thermo;z.activated=true;
 if(t==='compact'&&Object.keys(z.draft.picks).length){
   z.paused={...z.draft.picks};z.draft.picks={};invalidate(m);m.message='本次加选已暂存。切回自定义可恢复。';
 }else if(t==='custom'&&z.paused&&!Object.keys(z.draft.picks).length){z.draft.picks=z.paused;z.paused=null;invalidate(m);}
 remember(m);
}
function rememberPlace(d,m){
 const z=m?.thermo;if(!z?.draft)return;
 for(const el of d.querySelectorAll('[data-th-section]'))z.placed[el.dataset.thSection]=el.open;
 remember(m);
}
function repaint(m,el){
 const d=inputFlowDialog(),pane=d.querySelector('.input-flow-body'),scroll=pane?.scrollTop??0;
 const key=el?.dataset.th,value=el?.value;
 renderInputFlow();
 const match=key&&[...d.querySelectorAll('[data-th]')].find(x=>x.dataset.th===key&&x.value===value);
 match?.focus({preventScroll:true});
 const body=d.querySelector('.input-flow-body');if(body)body.scrollTop=scroll;
}
function change(m,el){
 const z=m.thermo,x=z.draft,key=el.dataset.th,v=el.value,b=el.checked;
 if(m.pending||m.recovering||z.saving||!key)return;
 if(key==='goal'){
  if(b)x.picks[v]=groups.find(g=>g[0]===v)[3];else delete x.picks[v];
  if(v==='supply'&&b&&!x.picks.sensible)x.picks.sensible='Daily';
 }else if(key.startsWith('time-')){
  const [,day,index]=key.split('-');x.schedule[day][Number(index)]=b?1:0;
 }else if(key.startsWith('rate-'))x.picks[key.slice(5)]=v;
 else if(['rooms','target','surfaces'].includes(key))x[key]=b?[...new Set([...x[key],v])]:x[key].filter(k=>k!==v);
 else if(key.startsWith('threshold'))x.legacy[Number(key.slice(-1))]=v===''?null:Number(v);
 else if(el.type==='number')x[key]=v===''?null:Number(v);
 else if(el.type==='checkbox'){
  x[key]=b;if(key==='part'&&!b)x.target=[];
 }else x[key]=v;
 // The standalone natural mode suppresses the second case, while retaining
 // the pending checkbox if the user returns to the controlled strategy.
 if(key==='control'&&v==='dual'&&!z.source&&x.control!==z.initial.control)x.available='always';
 if(key==='control'&&v==='legacy'&&!z.source)x.available='inherit';
 touched(m,el);
}
function touched(m,el){
 const z=m.thermo;
 if(recordScope(m).active==='full'||(Object.keys(z.draft.picks).length&&recordScope(m).active==='compact')){
  m.recordingTier='custom';m.outputContract=m.outputContract||'monthly_period_v1';
 }
 z.activated=true;m.error='';m.message='已更新本次选择，原输入和历史预算保留。';
 invalidate(m);remember(m);
 if(el?.type==='number'&&el.ownerDocument){
  // Keep the actual controls mounted as focus moves across the temperature
  // fields. Replacing the input on blur used to swallow the next click.
  const d=inputFlowDialog(),live=d.querySelector('.th-controls'),t=el.ownerDocument.createElement('template');
  t.innerHTML=before(m);
  const fresh=t.content.querySelector('.th-controls');
  if(fresh&&live){
   for(const css of ['.th-head','.th-temperatures > p.th-info','[data-th-combo-note]']){
    const a=live.querySelector(css),b=fresh.querySelector(css);if(a&&b&&a.innerHTML!==b.innerHTML)a.innerHTML=b.innerHTML;
   }
  }
  d.querySelectorAll('.input-flow-result,.th-verified,.rec-checks,.rec-evidence').forEach(x=>x.hidden=true);
  const button=d.querySelector('.input-flow-footer .primary');
  if(button?.dataset.thNext&&button.dataset.thNext!=='generate'){button.dataset.thNext='generate';button.dataset.thNextName='生成模型输入（不计算）';}
  const job=d.querySelector('#input-flow-progress');if(job)job.replaceChildren();
  refreshReceipt(m);globalThis.ArrangementReuse?.connect(d,m,inputFlowWindow);return;
 }
 repaint(m,el);
}
async function save(m){
 const z=m.thermo,choice=edits(m);
 if(!choice||z.saving||issue(m)||!z.cache.get(assessmentKey(m))?.data||m.pending||S.dirty)return;
 const payload=copy(payloadFor(m)),old=copy(z.draft),saved={tier:m.recordingTier,contract:m.outputContract};
 const id=m.id,key=m.key;
 z.saving=true;m.error='';renderInputFlow();
 try{
  const reply=await api('/api/thermal/version',payload);
  if(!active(m)||m.key!==key){notice('方案已保存，请在版本记录中查看。');return;}
  await bootstrap();
  if(!active(m))return;
  const priorCache=cacheKey(m);
  closeInputFlow(false);await loadRecord(id,reply.revision);S.view='editor';render();
  const fresh=inputFlowState();fresh.recordingTier=saved.tier;fresh.outputContract=saved.contract;
  const rows=await api('/api/thermal/options',{id,revision:reply.revision});
  if(S.id!==id||S.saved.revision!==reply.revision)return;
  const next=fresh.thermo={cache:new Map(),placed:copy(z.placed),activated:true,loaded:rows};
  restore(fresh,next,rows);
  next.initial=defaults(rows);next.draft={...copy(next.initial),both:!natural(old)&&old.both,picks:old.picks,rooms:old.rooms,oneRoom:old.oneRoom,surfaces:old.surfaces};
  next.activated=true;next.paused=z.paused?copy(z.paused):null;
  fresh.recordingTier=saved.tier;fresh.outputContract=saved.contract;
  invalidate(fresh);if(priorCache!==cacheKey(fresh))try{sessionStorage.removeItem(priorCache)}catch{}remember(fresh);
  fresh.message=reply.changed?`已保存 v${reply.revision}，原版本与预算保留。`:'已沿用当前版本。';
  const url=new URL(location.href);url.searchParams.set('panel','editor');url.searchParams.set('arrange','1');url.searchParams.set('record',id);url.searchParams.set('revision',reply.revision);history.replaceState(null,'',url);
  openInputFlow(true);
  if(active(fresh)&&needsReview(fresh))void inspect(fresh);
 }catch(e){m.error=e.message;if(!active(m))notice(e.message,'error');}
 finally{z.saving=false;if(active(m))renderInputFlow();}
}
async function click(m,b){
 const z=m.thermo,k=b.dataset.thermAction;
 if(k==='retry'){m.thermo=null;renderInputFlow();return;}
 if(!staged(m)||m.pending||m.recovering||z.saving)return;
 if(k==='external-reuse'&&externalNative()){
  const target=copy(payloadFor(m)),site=inputFlowDialog().querySelector('[data-x-site]')?.value;
  if(site)target.preview_site=site;
  return globalThis.ArrangementReuse.external({target},b);
 }
 if(k==='edit-humidity'){
   const d=inputFlowDialog(),opt=d.querySelector('[data-th=control][value=dual]');
   if(!opt||opt.disabled||z.draft.control!=='native')return;
   change(m,opt);
   const target=d.querySelector('[data-th=moisture]');
   target?.focus({preventScroll:true});target?.scrollIntoView({block:'nearest'});return;
 }
 if(k==='list'){
   const key=assessmentKey(m);
   const current=()=>active(m)&&staged(m)&&m.thermo===z&&!issue(m)&&recordScope(m).active!=='full'&&key===assessmentKey(m);
   if(issue(m)){notice(issue(m),'error');return;}
   return ThermalOutputs.open(b,retry=>{
     if(!current())return;
     void inspect(m,retry,true);
     return z.cache.get(key);
   },current);
 }
 if(k==='stock'||k==='stock-large'){
   const key=assessmentKey(m),entry=z.cache.get(key);
   if(entry?.data)return lookup(m,key,entry,k==='stock-large'||!!entry.stock?.large);
   return;
 }
 if(k==='save')return save(m);
 if(k==='check'||k==='recheck')return inspect(m,k==='recheck');
 if(k==='undo-probes'){delete z.draft.probes;touched(m);return;}
 if(k==='show'){const el=inputFlowDialog().querySelector('.th-verified');if(el){el.setAttribute('tabindex','-1');el.focus();el.scrollIntoView({block:'center'});}return;}
 if(k==='pick-all'){
   const x=z.draft;
   for(const [key,,,rate] of groups)if(!natural(x)||!['sensible','supply','actions'].includes(key))x.picks[key]??=rate;
 }
 if(k.startsWith('map-')){
  const key=k.slice(4),scope=fieldOf(key);
  return ThermalMap.open(m,{scope,kind:scope==='surfaces'?key:'room',trigger:b,chosen:picked(z,scope),onApply:items=>{
    if(!active(m)||!staged(m)||m.thermo!==z)return;
    applyScope(m,scope,items);
    inputFlowDialog().querySelector('[data-therm-action="'+k+'"]')?.focus({preventScroll:true});
  }});
 }
 if(k.startsWith('all-')||k.startsWith('none-')){
  const key=k.split('-')[1];
  applyScope(m,key,k.startsWith('all-')?members(z,key):[]);
  return;
 }
 if(k==='reset'){const {step,both,picks,rooms,oneRoom,surfaces,probes}=z.draft;z.draft={...copy(z.initial),step,both,picks,rooms,oneRoom,surfaces,probes};}
 if(['daytime','night','every'].includes(k)){
  const day=Array.from({length:24},(_,i)=>Number(k==='every'||(k==='night'?i>=20||i<8:i>=8&&i<18)));
  z.draft.schedule=Object.fromEntries(dayTypes(z.draft.schedule).map(key=>[key,[...day]]));
 }
 if(k==='mirror')for(const day of dayTypes(z.draft.schedule).slice(1))z.draft.schedule[day]=[...z.draft.schedule.weekday];
 if(k==='clear')z.draft.picks={};
 if(k==='add-rh')z.draft.picks.comfort='Timestep';
 touched(m);
}
function freshPreview(m){
 const z=m.thermo;
 if(!z?.activated||!staged(m)||z.check||m.pending||m.recovering||m.generated||m.recoveryError||m.error||
    inputFlowPreview(m)||edits(m)||recordScope(m).active==='full'||
    needsReview(m)&&!z.cache.get(assessmentKey(m))?.data)return;
 z.check=true;
 queueMicrotask(async()=>{
   try{if(active(m)&&!m.pending&&!m.recovering&&!m.generated&&!edits(m)&&!S.dirty&&!inputFlowPreview(m))await readInputFlowPreview(m);}
   finally{z.check=false;}
 });
}
function charts(d,m){
 const grid=d.querySelector('.rec-chart-grid'),q=request(m);
 if(!grid||!q)return;
 const rooms=ThermalMap.roomScope(m.thermo);
 const ratesFine=id=>id==='Timestep'?'每 '+stepMinutes(m)+' 分钟':rates[id];
 const head=grid.closest('.rec-charts').querySelector('h4');head.textContent='本次计划保存的曲线';
 const cfg=outputResolutionOptions.find(([c])=>c===recordScope(m).contract)?.[1]||'逐月';
 let out='<div><strong>主结果 · '+esc(cfg)+'</strong><p>保留原有汇总与单独设置的测点。下列加选指标按各自频率记录。</p></div>';
 for(const [key,title,note] of groups){
  const f=q.frequencies[key];if(!f)continue;
  const names=key==='actions'?rooms.equipped:rooms.selected;
  const scope=m.thermo.draft.oneRoom?(names.map(r=>r.zone).join('、')||'待选房间'):
    key==='actions'?'全部适用空调房':'全部房间';
  const who=key==='roof'?q.surfaces.join('、')||'待选表面':['actions','comfort'].includes(key)?scope:'全部适用空调房';
  const detail=key==='actions'&&(m.thermo.draft.control==='dual'||m.thermo.draft.control==='native'&&m.thermo.source?.mode==='dual')?'逐步出力。双设定点没有原启停指令':note;
  out+='<div><strong>'+esc(title+' · '+ratesFine(f))+'</strong><p>'+esc(who+' · '+detail)+'</p></div>';
 }
 grid.innerHTML=out;
}
function connect(d,m,v){
 if(!active(m)||!m.thermo||v.detail)return;
 if(!d.thermalMounted){
  d.thermalMounted=true;
  d.addEventListener('input',e=>{
    const el=e.target,m=inputFlowWindow?.model;
    if(el.type!=='number'||!el.dataset.th||!m||!staged(m))return;
    e.stopPropagation();change(m,el);
  });
  d.addEventListener('change',e=>{
    const el=e.target,m=inputFlowWindow?.model;
    if(!el.dataset.th||!m||!staged(m))return;
    e.stopPropagation();
    // A number normally dispatches input immediately and change on blur. A
    // second render between pointerdown and click would replace the check button.
    if(el.type==='number'){
      const key=el.dataset.th,x=m.thermo.draft;
      const saved=key.startsWith('threshold')?x.legacy[Number(key.slice(-1))]:x[key];
      if(saved===(el.value===''?null:Number(el.value)))return;
    }
    change(m,el);
  });
  d.addEventListener('toggle',e=>{
    const el=e.target,z=inputFlowWindow?.model?.thermo;
    if(z&&el.isConnected&&el.dataset.thSection)z.placed[el.dataset.thSection]=el.open;
    if(z&&el.isConnected&&el.hasAttribute('data-stock-detail')){
      const m=inputFlowWindow.model,held=z.cache.get(assessmentKey(m))?.stock;
      if(held)held.visible=el.open;
    }
  },true);
 }
 const title=d.querySelector('#rec-title');if(title)title.innerHTML='<span class="th-numeral">03</span> 保存档位与固定测点';
 const fixedView=d.querySelector('.rec-points'),q=request(m);
 if(m.thermo?.saving){
   d.querySelectorAll('.recording-panel input,.recording-panel select,.recording-panel button,[data-flow-step]').forEach(e=>e.disabled=true);
 }
 if(staged(m)&&fixedView&&recordScope(m).active!=='full'){
  const probes=m.thermo.draft.probes;
  const hint=probes?'<div class="tp-proposed">固定测点待保存，可与步长和温控一起存为新版本。'+button('undo-probes','撤销测点修改','th-link')+'</div>':'';
  fixedView.insertAdjacentHTML('beforeend',sharedPoints(m,q,true)+hint);
  const fixedEditor=d.querySelector('[data-wall-editor]');
  if(fixedEditor)fixedEditor.inert=!!(m.pending||m.recovering||m.thermo.saving);
 }
 const pending=needsReview(m)||runMode(m)==='both';
 if(pending&&recordScope(m).active!=='full'){
   d.querySelectorAll('.rec-checks,.rec-evidence').forEach(el=>el.hidden=true);
   charts(d,m);
 }
 resumeStock(m);updateFooter(d,m);freshPreview(m);
 globalThis.ArrangementReuse?.connect(d,m,v);
}
return {original,modeName,humidityText,describe,before,work,stats,summary,pendingPreview,connect,request,tier,click,ready,recover,rememberPlace,probeExecution,editProbes,active,
        supportedSteps,stepMinutes,chooseStep,arrangement,arrangementPanel,runMode,previewKey,matchesManifest,edits};
})();
