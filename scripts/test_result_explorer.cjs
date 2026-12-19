const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = name => fs.readFileSync(path.join(__dirname,'../building-workbench-next/static',name+'.js'),'utf8');

function fixture(){
 const context=vm.createContext({document:{addEventListener(){}},esc:String,rtFreq:{},rtMD:(a,b)=>[a,b].map(v=>String(v).padStart(2,'0')).join('-')});
 vm.runInContext(source('result-series'),context);
 // Expose the local selection functions only inside this test context.
 const code=source('result-explorer').replace('return open;', 'return {build,defaults,restorePin,metricRows,changeMetric,controls,invalid,align,rawTable};');
 const lib=vm.runInContext(code+'\nopenExplorer',context);
 const row=(id,k,n,f='Zone Timestep')=>({KeyValue:k,Name:n,Type:'Avg',Units:'W',ReportingFrequency:f,ReportDataDictionaryIndex:id});
 const x=lib.build({step_minutes:5,period:[7,19,7,21],summary_sha256:'a'.repeat(64),
   dictionary:[row(1,'A','Flux'),row(2,'B','Flux'),row(3,'A','Flux','Monthly'),row(4,'A','Other'),{...row(5,'C','Flux'),IsMeter:1}]});
 lib.defaults(x,x.g);
 return {context,lib,x};
}

test('metric mode keeps dictionary identity and never substitutes a different object',()=>{
 const {x,lib}=fixture();
 x.mode='metric';lib.changeMetric(x,'Flux');
 assert.equal(x.ids.length,0);
 assert.equal(lib.metricRows(x).length,2);
 x.targetQuery='#2';
 assert.equal(lib.metricRows(x)[0].KeyValue,'B');
 x.targetQuery='#3';
 assert.equal(lib.metricRows(x).length,0);
 lib.changeMetric(x,'Flux','Monthly');
 assert.equal(x.ids.join(','),'3');
 assert.equal(lib.invalid(x),'');
 assert.match(lib.controls(x),/id="rx-metric"/);
});

test('old read links remain valid and the metric view can pin the same instant',()=>{
 const {x,lib,context}=fixture();
 const params=new URLSearchParams({explorer:'1',sha:x.inv.summary_sha256,variables:'2',start:'07-19',end:'07-21',point:'35'});
 assert.equal(context.explorerPin(params).mode,'object');
 params.set('by','metric');
 lib.restorePin(x,context.explorerPin(params));
 assert.equal(x.mode,'metric');
 assert.equal(x.point,35);
 assert.equal(x.g.key,'B');
 assert.equal(x.metric,'Flux');
 params.set('variables','1,3');
 assert.throws(()=>lib.restorePin(x,context.explorerPin(params)),/不一致/);
});

test('hourly chart keeps the raw 5-minute values, page and interval mapping',()=>{
 const {x,lib}=fixture();
 x.ids=[1];x.bin='hour';x.rawPage=1;x.point=4;
 x.answers=[{variable:x.byId.get(1),summary_sha256:x.inv.summary_sha256,
  rows:Array.from({length:60},(_,i)=>({label:'07-19 '+String(Math.floor((i+1)/12)).padStart(2,'0')+':'+String((i+1)%12*5).padStart(2,'0'),TimeIndex:i+1,Value:i}))}];
 x.data=lib.align(x,x.answers);
 assert.equal(x.data.length,5);
 assert.equal(x.data[4].values[0],53.5);
 const table=lib.rawTable(x);
 assert.match(table,/51–60 \/ 60/);
 assert.match(table,/data-rx-row="4"[^>]*>07-19 05:00/);
 assert.match(table,/<td>59<\/td>/);
});

test('unit conversion is limited to matching quantities and statistics',()=>{
 const {context}=fixture();
 const j={Units:'J',Name:'Zone Ideal Loads Zone Sensible Cooling Energy',Type:'Sum'};
 assert.equal(context.rtSeriesUnit(j).scale,1/3600000);
 assert.equal(context.rtSeriesUnit({...j,Type:'Avg'}).unit,'J');
 assert.equal(context.rtSeriesUnit({KeyValue:'EMS',Name:'NX_SC_FaceOutput',Type:'Avg'}).unit,'%');
 assert.equal(context.rtSeriesUnit({Units:'W',Name:'Other',Type:'Avg'}).unit,'W');
});
