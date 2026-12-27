/* node --test scripts/test_comparison_return.cjs. Exercise the actual navigation handlers. */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function session() {
  const listeners = {}, frames = [], controls = [], calls = [];
  const choice = {comparison:{id:'pair',metric:'total'},left:[{id:'a'}],right:[{id:'b'}]};
  const document = {
    addEventListener(name, handler){(listeners[name] ||= []).push(handler);},
    querySelectorAll(){return controls;},
    querySelector(selector){return selector === 'dialog[open]' ? null : controls[0];}
  };
  const S = {boot:{},view:'compare',comparisonSearch:'x',comparisonLibraryPage:2,pairStatus:'all'};
  const ctx = vm.createContext({
    S, document, innerHeight:800,
    requestAnimationFrame(fn){frames.push(fn);},
    scrollBy({top}){calls.push(top);},
    RecentViewReader:class {entries=new Map();pending=new Map();},
    api:async()=>choice,comparisonDetailAction:()=>false,alignResultComparison:async()=>{},resetComparisonDetails(){},render(){},
    currentMonthDaily:()=>({state:ctx.month}),
    withProgressNotice:(_message,read)=>read(), notice(){},capturePlanComparisonDraft(){}
  });
  for(const file of ['comparison-results.js','comparison-hub.js']) {
    vm.runInContext(fs.readFileSync(path.join(__dirname,'../building-workbench-next/static',file),'utf8'),ctx);
  }
  S.comparePage='results';
  S.resultComparison=choice;
  S.comparisonSources={mode:'controlled',left:'a',right:'b'};
  S.comparisonData={dataset_sha256:'version1'};
  ctx.month={key:'version1-1-site',pane:'trend'};
  const button={
    dataset:{comparisonResults:'pair'}, getAttribute:()=> 'pair', closest:()=>true,
    getClientRects:()=>[{}], getBoundingClientRect:()=>({top:220,height:40})
  };
  controls.push({...button,getBoundingClientRect:()=>({top:850,height:40}),
    focus:opts=>calls.push(opts.preventScroll?'focused':'jumped')});
  return {S,ctx,button,calls,controls,choice,finish:()=>frames.splice(0).forEach(fn=>fn()),
    emit:(name,target)=>listeners[name].forEach(fn=>fn({target}))};
}

test('return only to the original comparison, filter and page',async()=>{
  for(const change of ['none','filter','page','other-card','removed']){
    const {ctx,S,calls,controls,button,finish}=session();
    S.comparePage='overview';
    await ctx.comparisonHubAction(button);
    ctx.restoreComparisonVisit('overview');
    if(change==='filter')S.comparisonSearch='new search';
    if(change==='page')S.comparisonLibraryPage++;
    if(change==='other-card')controls[0].getAttribute=()=> 'another';
    if(change==='removed')controls.length=0;
    finish();
    ctx.restoreComparisonVisit('overview');finish();
    assert.deepEqual(calls,change==='none'?[630,'focused']:[],change);
  }
});

test('return to the focused date only in the same verified chart',async()=>{
  for(const change of ['none','source','mode','dataset','month','pane','dialog']){
    const {S,ctx,button,calls,finish}=session();
    button.closest=s=>s==='.cm-report'||s==='month-load-trend select'?button:null;
    ctx.rememberMonthControl({target:button});
    await ctx.comparisonHubAction({dataset:{action:'close-comparison-results'}});
    ctx.restoreComparisonVisit('results');
    if(change==='source')S.comparisonSources.left='c';
    if(change==='mode')S.comparisonSources.mode='natural';
    if(change==='dataset')ctx.month.key='version2-1-site';
    if(change==='month')ctx.month.key='version1-2-site';
    if(change==='pane')ctx.month.pane='table';
    if(change==='dialog')ctx.document.querySelector=()=>button;
    finish();
    assert.deepEqual(calls,change==='none'?[630,'focused']:[],change);
  }
});

test('a late read cannot reinstate a cleared source or replace a new choice',async()=>{
  for(const pick of ['','c']){
    const {S,ctx,choice,emit}=session();
    choice.left.push({id:'c'});
    let resolve;
    const previous=vm.runInContext('recentComparisonReads',ctx);
    previous.entries.set(ctx.comparisonReadKey(ctx.comparisonRequest()),{});
    previous.read=()=>new Promise(done=>{resolve=done;});
    const old=ctx.showComparisonResults();
    emit('change',{id:'comparison-source-left',value:pick});
    resolve({summary:{dataset_sha256:'old'}});
    await old;
    assert.equal(S.comparisonData,null);
    previous.read=()=>{throw Error('cannot select the last cached pair');};
    await ctx.comparisonResultAction({dataset:{comparisonResults:'pair'}});
    assert.equal(S.comparisonSources.left,pick);
    assert.equal(S.comparisonData,null);
    choice.left=[{id:'a'}];
    await ctx.comparisonResultAction({dataset:{comparisonResults:'pair'}});
    assert.equal(S.comparisonSources.left,'');
  }
});
