// node --test scripts/test_export_scope.cjs. No network or workbench needed.
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=name=>fs.readFileSync(path.join(__dirname,'../building-workbench-next/static',name+'.js'),'utf8');
function fixture(){
 const context=vm.createContext({document:{addEventListener(){}},S:{},esc:String,rtFreq:{Daily:'逐日',Hourly:'逐时'},
   rtMD:(m,d)=>[m,d].join('-'),monthPeriodText:()=> '7月',URL,URLSearchParams,location:{origin:'http://localhost'}});
 context.window=context;
 const run=code=>vm.runInContext(code,context);
 for(const name of ['layer-history','recent-views','group-candidates','result-series','site-load-chart','batch-results'])run(source(name));
 const lib=run(source('result-explorer').replace('return open;','return {build,restorePin,exportScope,source,question,csv,align};')+'\nopenExplorer');
 return {context,lib};
}
function exportDialog(){
 const fields={},listeners=[];
 const get=name=>fields[name]??={};
 get('[data-bx-case]').value='';
 get('.focused-body').scrollTop=0;
 const choices=get('[data-choices]');
 Object.assign(choices,{querySelectorAll(selector){
   return this.inputs.filter(input=>selector!=='input:checked'||input.checked);
 }});
 Object.defineProperties(choices,{
  textContent:{set(){this.inputs=[];}},
  innerHTML:{set(html){
   this.inputs=Array.from(html.matchAll(/data-group="([^"]+)" value="([^"]+)"( checked)?/g),
    ([,group,value,checked])=>({dataset:{group},value,checked:!!checked}));
  }}
 });
 const files=get('[data-bx-files]');
 files.querySelector=()=>files.details;
 Object.defineProperty(files,'innerHTML',{set(html){this.details=html?{open:false}:null;}});
 return {querySelector:get,setAttribute(){},showModal(){this.open=true;},
  addEventListener(name,fn){if(name==='close')listeners.push(fn);},
  close(){this.open=false;for(const fn of listeners)fn();},remove(){get('.focused-body').scrollTop=0;}};
}
test('reopening during a batch recheck keeps the case, position and chosen series on one request',async()=>{
 const {context:c}=fixture();
 const batch={id:'parent',dataset_sha256:'v1',results:[0,6].map(index=>({index,city:'X',mode:'controlled',status:'pending'}))};
 const pairs=[['loads','Daily'],['temperatures','Hourly']];
 const info=(available=pairs)=>({groups:{loads:'负荷',temperatures:'室温'},frequencies:['Daily','Hourly'],
   choices:available.map(([group,frequency])=>({group,frequency,cases:2})),total_cases:2,
   cases:batch.results.map(row=>({...row,available,building_daily_issue:''}))});
 const reads=[];
 let get,submitted;
 c.modes={controlled:'温控'};
 c.window={addEventListener(){},removeEventListener(){}};
 c.document.body={append(){}};
 c.document.createElement=()=>{const dialog=exportDialog();get=dialog.querySelector;return dialog;};
 c.api=(route,body)=>{
   if(route==='/api/batch-export/options')return new Promise(resolve=>reads.push(resolve));
   submitted=body;return {id:'export'};
 };
 const flush=()=>new Promise(resolve=>setImmediate(resolve));
 const checked=()=>get('[data-choices]').querySelectorAll('input:checked').map(i=>i.dataset.group);
 const first=c.chooseBatchExport(batch);
 await flush();reads[0](info());await flush();
 assert.deepEqual(checked(),['loads']);
 const picker=get('[data-bx-case]');
 picker.value='6';picker.onchange();
 const choices=get('[data-choices]');
 for(const input of choices.inputs)input.checked=input.dataset.group==='temperatures';
 choices.onchange();
 get('[data-bx-files]').details.open=true;
 get('.focused-body').scrollTop=245;
 get('[data-recheck]').onclick();get('[data-close]').onclick();await first;
 const second=c.chooseBatchExport(batch);
 await flush();assert.equal(reads.length,2);
 reads[1](info());await flush();
 assert.equal(get('[data-bx-case]').value,'6');
 assert.deepEqual(checked(),['temperatures']);
 assert.equal(get('[data-bx-files]').details.open,true);
 assert.equal(get('.focused-body').scrollTop,245);
 await get('[data-build]').onclick();await second;
 assert.deepEqual(JSON.parse(JSON.stringify(submitted.selection)),[pairs[1]]);
 const third=c.chooseBatchExport(batch);
 await flush();get('[data-recheck]').onclick();await flush();
 reads[2](info([pairs[0]]));await flush();
 assert.deepEqual(checked(),[]);
 assert.match(get('[role="alert"]').textContent,/部分明细已不可选/);
 get('[data-close]').onclick();await third;
 const changed=c.chooseBatchExport({...batch,dataset_sha256:'v2'});
 await flush();reads[3](info());await flush();
 assert.equal(get('[data-bx-case]').value,'');
 assert.deepEqual(checked(),['loads']);
 get('[data-close]').onclick();await changed;
});
test('standard package counts distinct matching cases and only native whole-building days',()=>{
 const {context:c}=fixture();
 const a=['loads','Daily'],b=['loads','Zone Timestep'];
 const info={groups:{loads:'系统显热'},total_cases:4,cases:[
   {index:4,city:'X',available:[a,b],building_daily_issue:''},
   {index:5,city:'X',available:[a],building_daily_issue:'仅部分系统'},
   {index:6,city:'Y',available:[b]},{index:7,city:'Z',available:[]}]};
 const both=c.batchExportScope(info,[a,b]);
 assert.equal(both.files.length,3);
 assert.equal(both.days.length,1);
 assert.equal(c.batchExportScope(info,[b]).days.length,0);
 assert.equal(c.batchExportScope(info,[]).files.length,0);
 const mixed=c.batchExportSelection(info,[a,b],both);
 assert.match(mixed,/case-005.csv/);
 assert.match(mixed,/仅部分系统/);
 assert.doesNotMatch(mixed,/case-008/);
 info.cases.shift();
 assert.match(c.batchExportSelection(info,[a],c.batchExportScope(info,[a])),/不含 daily.csv/);
 assert.match(c.batchExportWarnings({daily_warnings:[{city:'Z',index:3,warning:'冲突'}]}),/算例 4.*冲突/);
});
test('choose a row first, route by parent row and exact result source separately',()=>{
 const {context:c}=fixture();
 assert.doesNotMatch(c.batchExportRoute(null),/<button/);
 const evidence={batch_id:'child',index:0,result_sha256:'a'.repeat(64),original_failure:{batch_id:'parent',index:3}};
 const r={index:3,mode:'controlled',status:'passed',accepted:true,status_label:'通过',loads:{},evidence};
 const html=c.batchExportRoute(r,{available:[['loads','Zone Timestep']]});
 assert.match(html,/data-site-load="3"/);
 assert.match(html,/data-explore="child" data-index="0".*data-parent-batch="parent" data-parent-index="3"/);
 assert.match(html,/能否汇总/);
 assert.doesNotMatch(c.batchExportRoute({...r,status:'failed'}),/<button/);
 assert.doesNotMatch(c.batchExportRoute({...r,mode:'natural'}),/data-site-load/);
 assert.doesNotMatch(c.batchExportRoute({...r,evidence:{...evidence,data_retention:{mode:'summary_retained'}}}),/data-explore/);
});
test('explorer preview, source, question and CSV agree on owner, range, units and verified SQL IDs',()=>{
 const {lib,context:c}=fixture();
 const id=42,sha='f'.repeat(64);
 const variable={KeyValue:'A',Name:'Zone Ideal Loads Zone Sensible Cooling Energy',Units:'J',Type:'Sum',
   ReportDataDictionaryIndex:id,ReportingFrequency:'Zone Timestep',source_sql_ids:[42,56]};
 const model='a'.repeat(64);
 const x=lib.build({batch:'child',index:0,summary_sha256:sha,sql_sha256:sha,model_sha256:model,
  layer_history:{model_sha256:model,status:'legacy'},period:[7,1,7,1],step_minutes:30,
  dictionary:[variable],city:'X',registered_status:'review',acceptance_note:'待复核'});
 x.ref={original_failure:{batch_id:'parent',index:3}};
 const p={ids:[56],start:'7-1',end:'7-1',bin:'day',point:0};
 p.start=p.end=x.days[0];
 assert.throws(()=>lib.restorePin(x,{...p,ids:[42,56]}),/只选一次/);
 lib.restorePin(x,p);
 const rows=Array.from({length:48},(_,i)=>({TimeIndex:i+1,label:i===47?'07-01 24:00':'07-01 00:30',Value:3600000}));
 x.data=lib.align(x,[{rows,variable,summary_sha256:sha}]);
 let csv,filename;
 c.downloadResultCsv=(name,all)=>{csv=all;filename=name};
 lib.csv(x);
 const view=lib.exportScope(x);
 for(const text of [lib.source(x),lib.question(x)]){
   assert.match(text,/所选父批 parent · 算例 4（从 1 起，索引 3 从 0 起）/);
   assert.match(text,/补算取值批次 child · 算例 1（从 1 起，索引 0 从 0 起）/);
 }
 assert.match(view,/按日汇总/);assert.match(view,/J\s+→ kWh/);
 assert.ok(view.includes(filename));assert.equal(csv.length,2);
 const values=Object.fromEntries(csv[0].map((h,i)=>[h,csv[1][i]]));
 assert.equal(values.batch,'child');assert.equal(values.case_index,0);
 assert.equal(values.selected_batch,'parent');assert.equal(values.selected_case_index,3);
 assert.equal(values.display,'day');assert.equal(values.source_count,48);
 assert.equal(values.units,'J');assert.equal(values.display_unit,'kWh');
 assert.equal(values.display_value,48);assert.equal(values.equivalent_sql_ids,'42 | 56');
 assert.equal(values.status,'review');
 assert.match(lib.question(x),/batch=child&index=0/);
 assert.match(lib.question(x),/旧层序结果.*不能代表修正后的表现/);
 // A matching summary is insufficient if the recorded model does not match.
 x.inv.layer_history={model_sha256:sha,status:'corrected'};
 assert.match(lib.question(x),/层序待核/);
 assert.doesNotMatch(lib.question(x),/层序已核对|旧层序结果/);
});
