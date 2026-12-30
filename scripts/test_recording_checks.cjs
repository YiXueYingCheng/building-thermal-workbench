/* Offline browser regression. Requests stay inside Playwright. No server or business database. */
'use strict';
const fs=require('node:fs'), path=require('node:path'), assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {chromium}=require('playwright');
const root=path.join(__dirname,'..','building-workbench-next');
const localPython=path.join(root,'..','.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
const python=process.env.PYTHON||(fs.existsSync(localPython)?localPython:'python');
const examples=JSON.parse(execFileSync(python,['-B','-X','utf8','-c',
 'import json,test_recording_checks as t;print(json.dumps(t.examples()))'],{cwd:root,encoding:'utf8',windowsHide:true}));
const output=process.argv[2];
const read=file=>fs.readFileSync(path.join(root,'static',file),'utf8');
const base='http://127.0.0.1:19172';
const batch=examples.july.source.batch;
const assets=['style.css','workbench-theme.css','recording-checks.css','thermal-flow.css','thermal-map.css','thermal-outputs.css',
 'layer-history.css','layer-review.css','layer-history.js','layer-review.js',
 'output-resolution.js','input-workflow.js','thermal-ledger.js','thermal-map.js','thermal-outputs.js','thermal-flow.js'];
const html='<!doctype html><html lang="zh-CN"><meta charset="utf-8">'+
 '<meta name="viewport" content="width=device-width,initial-scale=1">'+
 assets.map(f=>f.endsWith('.css')?'<link rel="stylesheet" href="/'+f+'">':'<script defer src="/'+f+'"></script>').join('')+
 '<body><button data-action="preview" onclick="openInputFlow(false)">计算安排</button></body></html>';
function initialize({example,batch,key,count}){
 const settings={frequency:'Hourly',building_id:'model',points:key==='Hourly'?[{wall:'W',fields:['inward']}]:[]};
 const record={id:'fixture',revision:1,name:key.startsWith('W00')?'Drawing26 · 原墙':
   key.startsWith('FIXED')?'Drawing26 · 固定方案':'全量范围示例',
   provenance:{adapter:/^(W00|FIXED)/.test(key)?'legacy_plan_v011':'ordinary_building_v1'},
   numerics:{step_minutes:example.step},factors:{scope:{period:example.period,site_ids:['site']},building:{id:'model'},
   condition:{operation:{mode:'controlled'}}}};
 const original=JSON.stringify({settings,record});
 const blank=()=>'';
 Object.assign(window,{S:{record,saved:record,dirty:false,view:'editor',planActivity:{record_id:record.id,revision:1,
   batches:[{id:batch,case_count:count,counts:{passed:count}}],inputs:[]}},
  copy:structuredClone,unchanged:()=>JSON.stringify({settings,record})===original,
  esc:v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
  inputInspectionView:blank,planningPanel:blank,render:blank,action:blank,workflowDispatch:blank,
  wallEditor:blank,materialControlSummary:blank,select:blank,ordinaryTimeBasis:blank,stackPlanSummary:blank,
  focusChartProbe:blank,probeSettings:()=>({config:settings,layers:[]}),configuredWalls:()=>settings.points.map(p=>p.wall),
  wallMetrics:{inward:'内表面导热流密度'},readonly:()=>false,capabilityKey:()=>1,
  readableTime:()=>'示例',periodLabel:p=>p[0]+'月'+p[1]+'日—'+p[2]+'月'+p[3]+'日',
  api:async url=>{const response=await fetch(url);if(!response.ok)throw Error('原件暂时不可读');return response.json();}
 });
}
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_PATH||undefined});
 const reports=[];
 try{
  for(const width of [1440,390]){
   const page=await browser.newPage({viewport:{width,height:width===390?844:900},serviceWorkers:'block'});
   page.setDefaultTimeout(4500);
   const errors=[],unexpected=[],calls=[];
   let current,delay,fail;
   page.on('pageerror',e=>{errors.push(e.message);console.error(e.stack||e.message);});
   await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),file=url.pathname.slice(1);
    if(url.origin===base&&req.method()==='GET'){
     if(!file){
      const settings={example:examples[current],batch,key:current,count:current==='multi'?2:1};
      return route.fulfill({contentType:'text/html; charset=utf-8',body:html.replace('</body>',
       '<script>('+initialize.toString()+')('+JSON.stringify(settings)+')</script></body>')});
     }
     if(assets.includes(file))return route.fulfill({contentType:file.endsWith('.css')?'text/css; charset=utf-8':'text/javascript; charset=utf-8',body:read(file)});
     if(file==='api/input-preparations/latest')return route.fulfill({contentType:'application/json',body:'null'});
     // Keep the live input workflow, with a separate empty thermal selection per fixture.
     if(file==='api/thermal/options')return route.fulfill({json:{rooms:[],faces:[],record_sha256:current}});
     if(file==='api/recording-reference'){
      const index=Number(url.searchParams.get('index'));
      assert.equal(url.searchParams.get('batch'),batch);
      assert.equal(url.searchParams.get('record'),'fixture');
      assert.equal(url.searchParams.get('revision'),'1');
      calls.push(index);
      const value=current==='multi'&&index===0?examples.Hourly:examples[current];
      if(delay&&index===0)await delay;
      if(fail){fail=false;return route.fulfill({status:503,body:''});}
      return route.fulfill({json:value});
     }
    }
    unexpected.push([req.method(),url.pathname]);return route.abort();
   });
   const panel=page.locator('.rec-checks'),full=page.locator('[data-record-tier="full"]');
   const open=async()=>{
    await page.locator('[data-action=preview]').click();
    await page.waitForFunction(()=>!!inputFlowWindow&&!inputFlowWindow.model.recovering&&!!inputFlowWindow.model.thermo?.draft);
   };
   const close=()=>page.locator('.viewer-head [data-input-flow="close"]').click();
   const loaded=()=>page.waitForFunction(()=>inputFlowWindow.model.recordReference?.busy===false);
   const pick=()=>page.locator('#record-batch').selectOption(batch);
   async function setup(key){
    current=key;
    const before=calls.length;
    await page.goto(base+'/');
    await open();
    assert.equal(await page.locator('#record-batch').inputValue(),'');
    assert.equal(calls.length,before);
   }
   async function capture(key){
    const result=await page.evaluate(()=>{
     const el=document.querySelector('.rec-checks'),body=document.querySelector('.input-flow-body');
     return {text:el.innerText,overflow:Math.max(el.scrollWidth-el.clientWidth,body.scrollWidth-body.clientWidth),
             retained:unchanged()};
    });
    assert.equal(result.overflow,0,key);
    assert.equal(result.retained,true,key);
    reports.push({key,width,...result});
    if(output&&['W001','Hourly','july','saved','partial','ten'].includes(key)){
     await page.screenshot({path:path.join(output,key+'-'+width+'.png')});
    }
   }
   for(const key of Object.keys(examples).filter(k=>k!=='multi')){
    await setup(key);
    const before=calls.length;
    await pick();await loaded();
    assert.equal(calls.length,before+1);
    const r=examples[key];
    assert.equal(await full.isDisabled(),!!r.blocked,key);
    const label=await panel.innerText();
    if(/^(W00|FIXED)/.test(key)){
     assert.match(label,/11\s*\/\s*8\s*超限/);
     assert.match(label,/82\s*\/\s*60\s*超限/);
     assert.match(label,/29\s*\/\s*60\s*未超/);
     assert.match(label,/缩短时段也无效/);
     assert.doesNotMatch(label,/另选短例/);
    }
    if(key==='Hourly')assert.match(label,/主输出逐月，含逐时测点/);
    if(key==='hourly-main')assert.match(label,/主输出逐时/);
    if(key==='daily-main')assert.match(label,/主输出逐天/);
    if(key==='partial')assert.match(label,/同月 1 日至月末/);
    if(key==='ten')assert.match(label,/步长须为 5 分钟/);
    if(key==='july'){assert.match(label,/完整自然月，时段符合/);assert.match(label,/待核.*缺少同条件/);}
    if(key==='bad')assert.match(label,/依据待核/);
    if(key==='held')assert.match(label,/核对保留/);
    if(key==='saved')assert.match(label,/可核对复用/);
    if(key==='sample_only')assert.match(label,/仍需资源预检/);
    assert.equal(await page.locator('[data-record-tier="compact"]').isChecked(),true);
    if(!r.blocked){
     await full.check();
     assert.equal(await page.locator('.rec-go').count(),r.note?0:1);
     if(!r.note)assert.equal(new URL(await page.locator('.rec-go').evaluate(a=>a.href)).searchParams.get('batch'),batch);
    }
    await capture(key);
   }
   // The selected original can be natural-only even if the plan has both operating modes.
   const wording=await page.evaluate(()=>{
    const summary=(contract,modes)=>outputResolutionSummary({
      output_contract:contract,output_detail:{label:'测试',points_per_series:1,note:''},
      cases:modes.map(mode=>({mode,step_minutes:5})),
      envelope_detail:contract==='envelope_probes_v1'?{series:1,readings:1}:null});
    const m=inputFlowWindow.model;
    const preview=(mode)=>{
      S.record.factors.condition.operation.mode='both';
      m.recordingTier='full';m.recordReference.result.mode=mode;
      const d=document.createElement('div');d.innerHTML=outputResolutionMarkup(m);
      return d.querySelector('#output-resolution-hint').textContent;
    };
    return {natural:preview('natural'),control:preview('controlled'),
      step:summary('timeseries_timestep_v1',['controlled']),
      both:summary('envelope_probes_v1',['natural','controlled']),
      day:summary('timeseries_daily_v1',['controlled']),
      month:summary('monthly_period_v1',['controlled']),
      noLoads:summary('timeseries_timestep_v1',['natural'])};
   });
   for(const key of ['natural','noLoads'])assert.match(wording[key],/无冷热需求图/);
   for(const key of ['step','control','both'])assert.match(wording[key],/逐步显热记录完整且通过核对.*按日汇总/);
   assert.match(wording.both,/仅温控算例/);
   assert.match(wording.day,/逐日曲线和月度汇总/);
   assert.doesNotMatch(wording.month,/可按日汇总/);
   await setup('multi');
   const start=calls.length;
   await pick();
   assert.equal(calls.length,start);
   let resume;
   delay=new Promise(resolve=>{resume=resolve;});
   await page.locator('#record-index').selectOption('0');
   await page.waitForFunction(()=>inputFlowWindow.model.recordReference?.busy);
   await close();await open();
   assert.equal(await page.locator('#record-index').inputValue(),'0');
   delay=null;resume();await loaded();
   assert.deepEqual(calls.slice(start),[0]);
   assert.equal(await full.isDisabled(),true);
   await page.locator('#record-index').selectOption('1');
   await loaded();await full.check();
   await page.locator('[data-rec-meter] summary').click();
   const scroll=await page.locator('.input-flow-body').evaluate(el=>{el.scrollTop=95;return el.scrollTop;});
   assert(scroll>0);
   await close();await open();
   assert.equal(await page.locator('#record-index').inputValue(),'1');
   assert.equal(await page.locator('[data-rec-meter]').evaluate(el=>el.open),true);
   assert.equal(await page.locator('.input-flow-body').evaluate(el=>el.scrollTop),scroll);
   assert.match(await panel.innerText(),/可核对复用/);
   assert.deepEqual(calls.slice(start),[0,1]);
   fail=true;
   await page.locator('[data-input-flow="reload-scope"]').click();await loaded();
   assert.equal(await page.locator('.rec-go').count(),0);
   await page.locator('[data-input-flow="reload-scope"]').click();await loaded();
   assert.match(await panel.innerText(),/可核对复用/);
   assert.deepEqual(calls.slice(start),[0,1,1,1]);
   // A newly blocked source keeps the user's selected tier but cannot continue.
   await page.locator('#record-index').selectOption('0');await loaded();
   assert(await full.isChecked()&&await full.isDisabled());
   assert.equal(await page.locator('.rec-go').count(),0);
   await page.locator('#record-index').selectOption('1');await loaded();
   delay=new Promise(resolve=>{resume=resolve;});
   await page.locator('#record-index').selectOption('0');
   await page.waitForFunction(()=>inputFlowWindow.model.recordReference?.busy);
   await page.locator('#record-index').selectOption('1');await loaded();
   const done=page.waitForEvent('requestfinished',req=>req.url().includes('recording-reference')&&req.url().includes('index=0'));
   delay=null;resume();await done;
   assert.match(await panel.innerText(),/可核对复用/);
   assert.deepEqual(calls.slice(start),[0,1,1,1,0,1,0,1]);
   assert.equal(await page.locator('#record-index').inputValue(),'1');
   assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
   console.log({width,states:start,scroll,readSequence:calls.slice(start),unexpected,errors});
   await page.close();
  }
  if(output)fs.writeFileSync(path.join(output,'browser.json'),JSON.stringify(reports,null,2));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
