// node scripts/test_response_provenance.cjs — no HTTP, browsers, or external packages.
'use strict';
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const ctx=vm.createContext({
  document:{addEventListener(){},createElement(){return {click(){}}}},
  URL:{createObjectURL(){},revokeObjectURL(){}},setTimeout(){},S:{boot:{token:'fake'}},
  esc:s=>String(s).replaceAll('<','&lt;'),wallMetrics:{inward:'内表面导热'},
  fetch:async(url,request)=>{
    assert.equal(url,'/api/material-response/workbook');
    ctx.book=JSON.parse(request.body);
    return {ok:true,blob:async()=>null};
  }
});
for(const name of ['recent-views','response-tools','wall-switches','spectral-response','stack-response']){
  const script=fs.readFileSync(path.resolve(__dirname,'../building-workbench-next/static',name+'.js'),'utf8');
  vm.runInContext(script,ctx,{filename:name+'.js'});
}
vm.runInContext('downloadResultCsv=(file,rows)=>rows',ctx);
const review={decision:'accepted_with_notes',label:'用户审阅后采用',scope:'仅限室温 <模拟>',
  reviewed_at:'test',evidence_sha256:'e'.repeat(64),original_result_sha256:'f'.repeat(64),
  original_result:'PRIVATE',user_decision:{reason:'PRIVATE'}};
const a={name:'模拟甲',batch:'batch_'+'0'.repeat(32),index:3,sha256:'a'.repeat(64),sql_sha256:'c'.repeat(64),
  status:'review',room:{zone:'Z'},values:{inward:[-2,-4]}};
const b={...a,name:'模拟乙',batch:'batch_'+'1'.repeat(32),index:0,sha256:'b'.repeat(64),sql_sha256:'d'.repeat(64),
  status:'reused',review_info:review,values:{inward:[5,7]}};
const wall={wall:'TEST',city:'模拟',dates:['05-05'],points:2,step_minutes:5,sides:[a,b]};
const layer={city:'模拟',batch:b.batch,index:b.index,summary_sha256:b.sha256,sql_sha256:b.sql_sha256,
  registered_status:'passed',review_info:review,step_minutes:5,period:[5,4,5,5],date:'05-05',
  points:[[-5,10,11,'B','C'],[0,22,24,'A','C'],[5,24,26,'B','R']],
  selection:{wall:'TEST',layer:2,name:'C18',revision:3,feedback:true,control_layer:1,control_name:'JECA'}};
function hasScope(text){
  for(const word of [review.scope,b.batch,b.sha256])assert.ok(text.includes(word),word);
  assert.ok(!text.includes('PRIVATE'));
}
(async()=>{
  const auto={...a,status:'passed',review_info:null,acceptance_note:'仅限室温'};
  assert.equal(ctx.responseOrigin(auto).notice,'自动核验通过');
  assert.match(ctx.responseOrigin({...a,acceptance_note:'已通过'}).notice,/待复核/);
  assert.match(ctx.responseOrigin({...auto,review_info:{}}).notice,/待核/);
  assert.match(ctx.responseOrigin({...b,review_info:{...review,acceptance_mode:'bulk_force'}}).notice,/强制采用/);
  assert.match(ctx.responseOrigin({...auto,acceptance_scope:'annual_sensible_loads_only'}).notice,/待核/);
  assert.match(ctx.responseOrigin({...b,review_info:{...review,user_decision:{acceptance_mode:'bulk_force'}}}).notice,/强制采用/);
  assert.ok(!ctx.responseProvenance([b]).includes('<模拟>'));
  const single=ctx.spectralQuestion({data:{...wall,sides:[b]},meta:wall,index:0,general:true,fields:['inward']});
  const pair=ctx.spectralQuestion({data:wall,meta:wall,index:1});
  const stack=ctx.stackQuestion({data:layer,pos:1});
  for(const question of [single,pair,stack]){
    hasScope(question);
    assert.ok(question.includes(review.evidence_sha256));
    assert.ok(question.includes(b.sql_sha256));
  }
  assert.match(pair,/待复核/);assert.match(pair,/-11\.00 W\/m²/);
  assert.match(stack,/第 2 层 · C18 v3/);assert.match(stack,/22\.000 °C/);
  assert.match(stack,/第 1 层 JECA/);
  assert.match(ctx.stackQuestion({data:layer,pos:0}),/05-04 23:55–24:00/);
  for(const type of ['single','pair','stack']){
    const save=fmt=>type==='stack'?ctx.exportStackDay(layer,10,fmt):
      type==='single'?ctx.exportSpectral({...wall,sides:[b]},10,null,fmt,['inward']):ctx.exportSpectral(wall,10,null,fmt);
    for(const fmt of ['csv','full']){
      const [head,row,...rest]=await save(fmt);
      assert.equal(row.length,head.length);assert.equal(rest.length,0);
      hasScope(row.join(' '));
      if(fmt==='full')assert.ok(row.includes(review.evidence_sha256));
      if(type==='pair'){
        assert.match(row.join(' '),/待复核/);
        assert.ok(row.includes(-3)&&row.includes(6));
      }else if(type==='stack')assert.ok(row.includes(23)&&row.includes(25)&&row.includes(50));
    }
    await save('xlsx');
    const book=ctx.book;
    hasScope(JSON.stringify(book.sources));
    assert.match(book.notices.at(-1),/仅限室温/);
    assert.equal(book.rows.length,1);
    assert.equal(book.rows[0][2],type==='stack'?23:type==='single'?6:-3);
    assert.equal(book.charts[0].columns[0],2);
  }
  console.log('OK · synthetic single, pair, layer, questions, summaries, full CSV and workbook payloads');
})().catch(e=>{console.error(e);process.exitCode=1;});
