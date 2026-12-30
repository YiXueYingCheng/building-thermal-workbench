const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const staticDir = path.join(__dirname, '../building-workbench-next/static');
function load(context, name) {
  vm.runInContext(fs.readFileSync(path.join(staticDir, name), 'utf8'), context);
}

function budgetFixture(read){
 const context=vm.createContext({
  S:{},document:{addEventListener(){},getElementById(){return null;}},
  setInterval(){},requestAnimationFrame(callback){callback();},api:read,URLSearchParams,
  openPreparedInput(){},guideView(){},batchResultsAction:async()=>false,
  invalidateWorkflowAfterSubmission(){},notice(){},esc:String,modes:{controlled:'温控'},
  resultSitePreview:names=>names.join('、')
 });
 load(context,'execution.js');
 load(context,'budget-recovery.js');
 return context;
}

test('budget reads share work for a frozen plan, refresh on queue changes and retry failures',async()=>{
 const p={id:'review-a',plan_sha256:'frozen'},value={...p};
 let calls=0,finish;
 const c=budgetFixture(()=>{calls++;return new Promise((res,rej)=>{finish={res,rej};});});
 const first=c.readCalculationBudget(p),reopen=c.readCalculationBudget({...p});
 assert.equal(calls,1);finish.res(value);
 assert.equal(await first,await reopen);
 assert.equal(await c.readCalculationBudget(p),value);assert.equal(calls,1);
 c.S.execution={batches:[{id:'batch',jobs:[{idx:0,status:'passed',attempt:1}]}]};
 const changed=c.readCalculationBudget(p);assert.equal(calls,2);finish.rej(Error('read failed'));
 await assert.rejects(changed,/read failed/);
 const retry=c.readCalculationBudget(p);assert.equal(calls,3);finish.res(value);await retry;
 const other=c.readCalculationBudget({...p,plan_sha256:'another'});
 finish.res(value);await assert.rejects(other,/不一致/);
});

test('mixed budgets group individual cases, failed caches belong only to the compute group',()=>{
 const c=budgetFixture(()=>{throw Error('unexpected request');});
 const p={id:'review-a'},d={cases:[
  {index:0,city:'A city',mode:'controlled',reusable:true,reason:'已核验'},
  {index:1,city:'B city',mode:'controlled',reusable:false,cache_invalid:true,reason:'缓存未通过核验'},
  {index:2,city:'C city',mode:'controlled',reusable:false,reason:'未命中'}]};
 const reusable=c.budgetCaseGroup(p,d,true),needs=c.budgetCaseGroup(p,d,false);
 assert.match(reusable,/<strong>1<\/strong>/);assert.match(reusable,/A city/);assert.doesNotMatch(reusable,/B city|C city/);
 assert.match(needs,/<strong>2<\/strong>/);assert.match(needs,/B city/);assert.match(needs,/C city/);
 assert.match(needs,/缓存未通过核验/);assert.doesNotMatch(needs,/A city/);
 assert.match(c.budgetAction(p,null,false),/data-action="submit-execution" disabled/);
 assert.doesNotMatch(c.budgetAction({...p,existing_batch:{id:'original'}},d,false),/submit-execution/);
});

test('final confirmation checks current case decisions and destination before submitting',async()=>{
 const plan={id:'review-a',plan_sha256:'frozen',record_id:'record',revision:1};
 const initial={...plan,cases:[{index:0,reusable:false,cache_invalid:false}],
  machine:{disk_free_gib:40},policy:{disk_reserve_gib:5},storage:{destination:{id:'one'},capacity:{fits:true}},existing_counts:{}};
 let next={...initial,storage:{...initial.storage,destination:{id:'two'}}},reads=0;
 const submitted=[];
 const c=budgetFixture(async(route,body)=>{
  if(route==='/api/calculation-budget'){reads++;return next;}
  if(route==='/api/execution/submit'){submitted.push(body);return {id:'batch'};}
  throw Error('unexpected route '+route);
 });
 c.loadExecution=async()=>{};
 c.S.executionReview=plan;c.S.calculationBudget=initial;
 const click=()=>c.executionAction({dataset:{action:'submit-execution'},isConnected:false});
 await click();assert.equal(reads,1);assert.deepEqual(submitted,[]);assert.equal(c.S.changedSubmitBudget,next);
 next={...next,cases:[{index:0,reusable:true,cache_invalid:false}]};
 await click();assert.equal(reads,2);assert.deepEqual(submitted,[]);
 await click();assert.equal(reads,3);assert.equal(submitted.length,1);
 assert.equal(submitted[0].destination.id,'two');assert.equal(c.S.executionReview,null);
 assert.equal(c.S.submissionReceipt.id,'batch');assert.equal(c.S.submissionReceipt.title,'已新建计算批次');
});

test('closing or reopening the timeline during a read keeps one request and restores the selected view', async () => {
  const body = {};
  const dialog = {open:false, querySelector:() => body, close(){this.open=false;}, showModal(){this.open=true;}};
  let finish, calls = 0;
  const receipt = {batch:'batch',index:0,summary_sha256:'original',view_token:'saved', period:[1,1,12,31], monthly_loads:[{}]};
  const context = vm.createContext({
    document:{activeElement:null, addEventListener(){}}, URLSearchParams, resultViewContent(){}, raReport(){},
    async api(url) {
      if (url.includes('known=saved')) return {view_token:'saved', unchanged:true};
      calls++;
      return new Promise(resolve => {finish = () => resolve(receipt);});
    }
  });
  load(context, 'recent-views.js');
  load(context, 'result-timeline.js');
  context.rtDialog = () => dialog;
  context.rtShell = () => {};
  context.rtInventory = () => '';
  context.rtShowTab = tab => {dialog.tab = tab;};
  const first = context.rtOpen('batch', 0);
  await Promise.resolve();
  context.rtClose();
  const second = context.rtOpen('batch', 0);
  context.rtClose();
  finish();
  await Promise.all([first,second]);
  assert.equal(calls, 1);
  assert.equal(dialog.open, false);
  dialog.tab = 'daily';
  await context.rtOpen('batch', 0);
  assert.equal(dialog.tab, 'daily');
  assert.equal(dialog.open, true);
  assert.equal(body.inert, false);
  assert.equal(calls, 1);
});

test('common-month daily reads pin the adopted case, reconcile totals, and identify the side without records', async () => {
  const month = {month:1, days:31};
  const evidence = {kind:'execution', batch_id:'adopted', index:2, identity:'case', result_sha256:'result'};
  const inventory = {batch:'adopted',index:2,sql_sha256:'day-table',view_token:'token', registered_status:'passed', identity:'case', summary_sha256:'result',
    step_minutes:1, coverage:[{signal:'显热需求',frequency:'Daily'}]};
  const rows = Array.from({length:31}, (_,i) => ({date:'01-'+String(i+1).padStart(2,'0'),
    heating_kWh:0, cooling_kWh:2, total_kWh:2}));
  const site = {site_id:'city', left_step_minutes:1, right_step_minutes:1};
  for(const side of ['left','right']){
    Object.assign(site,{[side+'_heating_kWh']:0,[side+'_cooling_kWh']:62,[side+'_total_kWh']:62});
  }
  const context = vm.createContext({document:{addEventListener(){}, getElementById(){return null;}}, S:{}, resultViewContent(){}, raReport(){}, URLSearchParams});
  load(context,'recent-views.js');
  load(context,'result-timeline.js');
  load(context,'comparison-months.js');
  const adopted={...evidence,original_failure:{batch_id:'parent',index:6}};
  assert.deepEqual([...context.monthSelectedIndices({left_evidence:adopted,right_evidence:{index:0}})],[6,0]);
  assert.deepEqual([...context.monthSelectedIndices(null)],['','']);
  const parentRef=context.rtReference(inventory,{selectedBatch:'parent',selectedIndex:6});
  assert.equal(parentRef.batch_id,'adopted');assert.equal(parentRef.index,2);
  assert.equal(parentRef.original_failure.batch_id,'parent');assert.equal(parentRef.original_failure.index,6);
  assert.equal(context.rtReference(inventory,{selectedBatch:'adopted',selectedIndex:2}).original_failure,undefined);
  context.rtReadInventory = async(batch,index) => {
    assert.equal(index,2);
    return {summary:batch==='monthly'?{...inventory,batch,coverage:[{signal:'显热需求',frequency:'Monthly'}]}:inventory};
  };
  let reads = 0, replacedSql = false;
  context.rtReadDetail = async(batch,index,token,kind,range) => {
    assert.equal(batch,'adopted');assert.equal(index,2);assert.equal(token,'token');assert.equal(kind,'daily');
    assert.deepEqual({...range},{system:'',scope:'building',start:'01-01',end:'01-31'});
    reads++;
    return {batch,index,...range,identity:'case',summary_sha256:'result',sql_sha256:replacedSql?'changed':'day-table',rows,
      daily_source:{kind:inventory.building_daily_candidate?'derived':'native'},sums:{heating_kWh:0,cooling_kWh:62,total_kWh:62}};
  };
  const d={sites:[{site_id:'city',left_evidence:evidence,right_evidence:{...evidence,batch_id:'monthly'}}]};
  const state={};
  await context.loadMonthDaily(d,month,site,state);
  assert.equal(reads,1);assert.equal(state.rows,null);assert.match(state.errors[0],/研究侧.*月度/);
  d.sites[0].right_evidence=evidence;
  await context.loadMonthDaily(d,month,site,state);
  assert.equal(state.rows.length,31);
  await assert.rejects(context.monthDailySide({...evidence,identity:'replaced'},month,site,'left'),/当前登记/);
  await assert.rejects(context.monthDailySide(evidence,month,{...site,left_cooling_kWh:61},'left'),/月度值不符/);
  assert.equal(state.wholeOnly,false);
  replacedSql=true;
  await assert.rejects(context.monthDailySide(evidence,month,site,'left'),/所选算例或月份/);
  replacedSql=false;
  inventory.coverage=[{signal:'显热需求',frequency:'Zone Timestep'}];
  inventory.building_daily_candidate=true;
  await context.loadMonthDaily(d,month,site,state);
  assert.equal(state.rows.length,31);assert.equal(state.wholeOnly,true);
  inventory.building_daily_issue='登记的原生逐日记录缺失';
  await assert.rejects(context.monthDailySide(evidence,month,site,'left'),/原生逐日记录缺失/);
  inventory.building_daily_issue='';
  rows[1]={...rows[0]};
  await assert.rejects(context.monthDailySide(evidence,month,site,'left'),/完整自然月/);
});

test('reuse of preview and export reads respects expiry and can retry a failure', async () => {
  const context = vm.createContext({});
  load(context, 'recent-views.js');
  const cache = vm.runInContext('new DialogReads(2)', context);
  let count = 0;
  const fetch = async () => ++count;
  const first = cache.read('version', fetch);
  assert.equal(cache.read('version', fetch), first);
  assert.equal(await first, 1);
  assert.equal(await cache.read('version', fetch), 1);
  assert.equal(await cache.read('version', fetch, () => false), 2);
  await assert.rejects(cache.read('retry', async () => {throw Error('unavailable');}));
  assert.equal(await cache.read('retry', fetch), 3);
});

test('room differences match room names across models and leave one-sided readings unpaired', () => {
  const context=vm.createContext({document:{addEventListener(){}},metricNames:{cooling:'制冷需求'},esc:String,format:v=>v.toFixed(2)});
  load(context,'recent-views.js');
  load(context,'comparison-months.js');
  const day=rooms=>({rooms:rooms.map(([room,cooling_kWh])=>({room,cooling_kWh})),
    totals:{cooling_kWh:rooms.reduce((sum,r)=>sum+r[1],0)}});
  const state={day:1,metric:'cooling',rows:[{date:'01-14'}],roomSides:[
    [day([['West',2],['East',4],['North',3]])],[day([['EAST',2],['west',3]])]]};
  const all=context.monthRoomTable(state);
  assert.match(all,/East<\/th><td>4.00<\/td><td>2.00<\/td><td>\+2.00/);
  assert.match(all,/North<\/th><td>3.00<\/td><td>—<\/td><td>—/);
  state.roomOrder='increase';
  const filtered=context.monthRoomTable(state);
  assert.match(filtered,/West<\/th><td>2.00<\/td><td>3.00<\/td><td>-1.00/);
  assert.doesNotMatch(filtered,/<th scope="row">East/);
  assert.match(filtered,/参考 9.00.+研究 5.00.+差值 \+4.00/);
});

function panelFixture(batches, read) {
  const scrolled = [], reviews = [];
  const context = vm.createContext({
    S: {execution:{batches}}, render(){}, notice(){}, async loadExecution(){},
    versionHistoryPanel(){}, executionView(){}, executionBatches(){}, executionResults(){},
    RecentViewReader: class {}, openQueueDetails: new Set(), URLSearchParams,
    document:{
      addEventListener(){},
      getElementById(id) {
        return {closest(){return null;}, querySelector(){return null;}, focus(){},
                scrollIntoView(){scrolled.push(id);}};
      }
    },
    async api(route,data) { return read(route,data); },
    async openReview(batch,index,city,purpose=null){reviews.push([batch,index,city,purpose]);},
    openPreparedInput(){}, executionAction(){}, guideView(){}, resetBatchResults(){},
    requestAnimationFrame(callback){callback();}
  });
  load(context,'budget-recovery.js');
  load(context,'navigation-experience.js');
  return {context,scrolled,reviews};
}

test('adopted result links retain both case indices and stop on superseded evidence',()=>{
  const {context:c}=panelFixture([],()=>assert.fail('checking a source must not submit an action'));
  const job={idx:6,site_id:'site-a',attempt:'previous',recalculations:[{adopted:true}]};
  const pin=c.adoptedResultPin(job,'sha',{batch_id:'child',index:0});
  const original={batch_id:'parent',index:6,attempt:'previous',adopted:true};
  const ref={batch_id:'child',index:0,result_sha256:'sha',original_failure:original};
  const row={site_id:'site-a',index:6,accepted:true,evidence:ref};
  const matches=r=>c.matchesAdoptedResult({id:'parent',results:[r]},'parent',pin);
  assert.equal(matches(row),true);
  assert.equal(c.adoptedResultPin({...job,recalculations:[{adopted:false}]}),null);
  for(const edit of [{index:0},{accepted:false},{site_id:'site-b'}])
    assert.equal(matches({...row,...edit}),false);
  for(const edit of [{index:6},{batch_id:'another'},{result_sha256:'changed'},
    ...[{index:0},{adopted:false},{batch_id:'other'},{attempt:'new'}].map(v=>({original_failure:{...original,...v}}))])
    assert.equal(matches({...row,evidence:{...ref,...edit}}),false);
});

test('reading an existing batch never shares a submission estimate and checks its binding',async()=>{
 const p={id:'review-b',plan_sha256:'frozen'},request={...p,existing_batch:{id:'batch-a'}};
 const sent=[];
 const c=budgetFixture(async(route,body)=>{
   assert.equal(route,'/api/calculation-budget');
   sent.push(body.submitted_batch);
   return body.submitted_batch?{...p,read_only:true,submitted_batch:sent.length===2?'other':'batch-a'}:p;
 });
 assert.equal(await c.readCalculationBudget(p),p);
 await assert.rejects(c.readCalculationBudget(request),/已提交批次/);
 assert.equal((await c.readCalculationBudget(request)).submitted_batch,'batch-a');
 assert.equal((await c.readCalculationBudget(request)).read_only,true);
 assert.equal(await c.readCalculationBudget(p),p);
 assert.deepEqual(sent,[undefined,'batch-a','batch-a']);
});

test('desktop budgets keep their saved revision and stop on the confirmation page',async()=>{
  for (const daily of [false,true]) {
    const revision=daily?'source_aaaaaaaaaaaaaaaa':2;
    const review='review_'+'a'.repeat(32),checksum='e'.repeat(64),frozen='d'.repeat(64);
    const pin={id:'draft',revision};
    let estimates=0;
    const {context,scrolled}=panelFixture([], (route,data)=>{
      if(route==='/api/calculation-budget'){
        estimates++;
        assert.equal(data.review_id,review);assert.equal(data.plan_sha256,checksum);
        return {id:data.review_id,plan_sha256:data.plan_sha256};
      }
      assert.equal(data.id,pin.id); assert.equal(data.revision,pin.revision);
      if(route==='/api/plan-workflow')
        return {id:pin.id,revision,preparations:[{id:review,valid:true,plan_sha256:checksum}],preparation_history:[]};
      assert.equal(route,daily?'/api/reference-readiness/daily-restore':'/api/plan-workflow/preparation');
      assert.equal(daily?data.review_id:data.review,review);
      if(daily)assert.equal(data.record_sha256,frozen);
      return {id:review,record_id:pin.id,revision,plan_sha256:checksum};
    });
    await context.openPanelDestination(new URLSearchParams({panel:'budget',record:pin.id,
      revision:JSON.stringify(revision),review:review,sha:checksum, ...(daily?{daily:frozen}:{})}));
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(estimates,1);
    assert.equal(context.S.executionReview.revision,revision);
    assert.ok(scrolled.includes('execution-review'));
    assert.equal(context.S.calculationBudget.id,review);
  }
});

test('desktop paused and review links locate the exact batch without changing the queue',async()=>{
  const batches=[{id:'run',mode:'run',jobs:[{idx:1,status:'running'}]},
                 {id:'paused',mode:'pause',jobs:[{idx:0,status:'pending'},{idx:7,status:'review',city:'拉萨',calendar_adoption:true}]}];
  const {context,scrolled,reviews}=panelFixture(batches,()=>assert.fail('opening a queue row must not send an action'));
  await context.openPanelDestination(new URLSearchParams({panel:'queue',scope:'paused'}));
  assert.deepEqual(scrolled,['batch-paused']);
  await context.openPanelDestination(new URLSearchParams({panel:'case',batch:'paused',index:'7'}));
  for (const section of ['calendar-review','annual-review']) {
    await context.openPanelDestination(new URLSearchParams({panel:'case',batch:'paused',index:'7',section}));
  }
  assert.deepEqual(reviews,[
    ['paused',7,'拉萨',null],
    ['paused',7,'拉萨','local_calendar_sensitivity'],
    ['paused',7,'拉萨','warmup_annual']
  ]);
  await assert.rejects(context.openPanelDestination(new URLSearchParams({panel:'case',batch:'paused',index:'8'})));
  assert.equal(batches[1].mode,'pause');
});

function storagePreviewFixture(){
 const context=vm.createContext({
  S:{},renderNav(){},render(){},document:{addEventListener(){}},
  format:(v,n)=>v.toFixed(n),esc:String,readableTime:String
 });
 load(context,'recent-views.js');load(context,'storage-management.js');
 return context;
}

test('blocked cache files contribute zero reclaimable bytes even when the API lists candidate sizes',()=>{
 const c=storagePreviewFixture();
 const p={kind:'navigation_cache',files:[{relative:'data/navigation-cache/example.json',bytes:2048}],retained:[],
  blocked:['存在运行任务'],estimated_file_bytes:2048,impact:'',created:'now',expires_epoch:Date.now()/1000+900};
 const html=c.smReport(p);
 assert.match(html,/预计可释放<\/span><strong>0 B/);
 assert.match(html,/本次拟删除<\/span><strong>0 /);
 assert.match(html,/本次保留的候选文件[\s\S]*example\.json/);
 assert.match(html,/存在运行任务/);assert.equal(c.smAllow({preview:p}),false);
 const clear={...p,blocked:[]};
 assert.match(c.smReport(clear),/预计可释放<\/span><strong>2\.00 KiB/);
 assert.equal(c.smAllow({preview:clear}),true);
 assert.equal(c.smAllow({preview:{...clear,expires_epoch:0}}),false);
});

test('retention distinguishes an unsupported reference from comparisons which can use the saved summary',()=>{
 const c=storagePreviewFixture();
 const ref={kind:'日历参考',label:'日历 A',relation:'直接文件／运行引用',source:'calendar.json'};
 const compatible={kind:'保存的两两比较',label:'对照 B',relation:'批次引用',source:'drafts.sqlite#comparisons'};
 const p={kind:'accepted_summary_retention',files:[],retained:[{path:'run/eplusout.sql',reason:'共享硬链接'}],
  blocked:['保留原始明细'],estimated_file_bytes:0,inspection:{references:[ref,compatible],unsupported_references:[{...ref}]},
  impact:'',created:'now',expires_epoch:Date.now()/1000+900};
 const html=c.smReport(p);
 assert.match(html,/阻止清理的引用<\/span><strong>1 /);
 assert.match(html,/涉及的引用 · 1 项[\s\S]*日历 A[\s\S]*calendar\.json/);
 assert.match(html,/沿用汇总的关联 · 1 项[\s\S]*对照 B/);
 assert.match(html,/eplusout\.sql[\s\S]*共享硬链接/);
});
