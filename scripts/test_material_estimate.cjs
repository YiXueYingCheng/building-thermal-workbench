const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname,'../building-workbench-next/static/material-estimate.js'),'utf8');
const site = {site_id:'station', city:'地点', status:'paired', pairing_basis:'严格配对',
  left_heating_kWh:120,right_heating_kWh:60,left_cooling_kWh:40,right_cooling_kWh:80,
  left_step_minutes:5,right_step_minutes:5};
const comparison = {id:'pair'};
const d = {comparison, dataset_sha256:'first', mode:'controlled', metric:'total', annual:true,
  period:[1,1,12,31], sites:[site], left:{id:'source-1'},right:{id:'source-2'},
  records:{left:{name:'原',revision:1},right:{name:'研究',revision:2}}};
const coefficients = {heating:'3',cooling:'4'};
const electricity = {factor:'0.5', region:'地区', year:'2023', factorSource:'来源'};
function open(storage=new Map()) {
  const ctx = vm.createContext({document:{addEventListener(){}},
    sessionStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v)},
    S:{resultComparison:{comparison,material_estimate_available:true},comparisonData:d},
    format:n=>String(n),esc:String,monthPeriodText:p=>p.join('/'),
    downloadResultCsv:(filename,rows)=>{ctx.file={filename,rows};}});
  vm.runInContext(script,ctx);
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../building-workbench-next/static/material-estimate-sites.js'),'utf8'),ctx);
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../building-workbench-next/static/estimate-map.js'),'utf8'),ctx);
  return ctx;
}

test('heat pump savings account separately for opposing demands and retain the sign',()=>{
  const ctx=open();
  const result=ctx.estimateValues(site,coefficients,electricity);
  assert.equal(result.parts[0].power,20);
  assert.equal(result.parts[1].power,-10);
  assert.equal(result.energy,10);
  assert.equal(result.emission,5);
  const increased=ctx.estimateValues({...site,right_heating_kWh:150},coefficients,electricity);
  assert.equal(increased.energy,-20);
  assert.equal(increased.emission,-10);
});

test('absent, zero and inapplicable inputs are distinguishable',()=>{
  const ctx=open();
  for(const heating of ['',0,-1,'NaN','Infinity']){
    assert.equal(ctx.estimateValues(site,{...coefficients,heating},{}).energy,null);
  }
  const coolingOnly={...site,left_heating_kWh:0,right_heating_kWh:0};
  assert.equal(ctx.estimateValues(coolingOnly,{cooling:4},{}).energy,-10);
  for(const local of [{},{...electricity,year:'23'},{...electricity,factor:-1},{...electricity,factorSource:''}]){
    const value=ctx.estimateValues(site,coefficients,local);
    assert.equal(value.energy,10);
    assert.equal(value.emission,null);
  }
  assert.equal(ctx.estimateValues(site,coefficients,{...electricity,factor:0}).emission,0);
  assert.equal(ctx.materialEstimateView({...d,mode:'natural'},site),'');
  assert.equal(ctx.materialEstimateView(d,{...site,status:'excluded'}),'');
  assert.equal(ctx.materialEstimateView(d,{...site,left_heating_kWh:null}),'');
  ctx.S.resultComparison.material_estimate_available=false;
  assert.equal(ctx.materialEstimateView(d,site),'');
});

test('equipment can be shared, local factors and assumptions are restored only for their scope',()=>{
  const storage=new Map(), first=open(storage);
  const {scope,local}=first.estimateSettings(d,site);
  Object.assign(scope.shared,coefficients);
  Object.assign(local,electricity,{useLocal:true,equipment:{heating:2},open:{1:true}});
  first.saveEstimateScope(d.dataset_sha256);
  const reopened=open(storage);
  assert.equal(reopened.estimateSettings(d,site).equipment.heating,2);
  assert.equal(reopened.estimateSettings(d,site).local.open[1],true);
  const other=reopened.estimateSettings(d,{site_id:'other'});
  assert.equal(other.equipment.heating,'3');
  assert.equal(other.local.factor,undefined);
  assert.equal(reopened.estimateSettings({...d,dataset_sha256:'second'},site).equipment.heating,undefined);
});

test('CSV preserves both sources, actual steps and selected month without implying annual savings',()=>{
  const ctx=open();
  const month={month:1,days:31,sites:[{...site,reason:'',pairing_basis:undefined}]};
  const selected={...d,common_months:{left_period:d.period,right_period:[1,1,1,31],months:[month]}};
  ctx.S.comparisonData=selected;
  const box={dataset:{estimateHash:'first',estimateSite:'station',estimateMonth:'1'}};
  const args=ctx.estimateContext(box);
  assert.equal(args.site,month.sites[0]);
  ctx.estimateCsv({...args,equipment:coefficients,local:{}});
  const [heads,...rows]=ctx.file.rows;
  const cell=key=>rows.at(-1)[heads.indexOf(key)];
  assert.equal(cell('估算时段'),'1/1/1/31');
  assert.equal(cell('参考结果来源'),'source-1');
  assert.equal(cell('研究结果来源'),'source-2');
  assert.equal(cell('研究步长_min'),5);
  assert.equal(cell('估算节电_kWh'),10);
  assert.equal(cell('估算运行减排_kgCO2'),null);
  assert.equal(cell('单位新增面积年节电_kWh/m2'),null);
  assert.equal(ctx.estimateContext({dataset:{...box.dataset,estimateMonth:'2'}}),null);
});

test('multi-site mean keeps exclusions, missing factors, genuine zero and confirmed waivers separate',()=>{
  const ctx=open();
  const waived={...site,site_id:'waived',left_step_minutes:5,right_step_minutes:1,
    pairing_basis:'跨步长豁免',right_heating_kWh:180};
  const noCarbon={...site,site_id:'no-carbon'};
  const pending={...site,site_id:'pending',status:'excluded',pairing_basis:'未配对',reason:'研究侧尚未通过核验'};
  const bad={...site,site_id:'bad',left_cooling_kWh:null};
  const selected={...d,sites:[site,waived,noCarbon,pending,bad]};
  const first=ctx.estimateSettings(selected,site);
  Object.assign(first.scope.shared,coefficients);
  Object.assign(first.local,electricity,{factor:'0'});
  const local=ctx.estimateSettings(selected,waived).local;
  Object.assign(local,electricity,{useLocal:true,equipment:{heating:'2',cooling:'4'}});
  const rows=ctx.estimateSitesRows(selected,null);
  assert.equal(rows[1].v.energy,-40);
  assert.equal(rows[2].v.emission,null);
  assert.match(rows[3].note,/未通过/);
  assert.match(rows[4].note,/显热/);
  const [strict,inclusive]=ctx.estimateSitesMeans(rows);
  assert.equal(strict.paired,2);assert.equal(strict.energy.count,2);assert.equal(strict.energy.mean,10);
  assert.equal(strict.emission.count,1);assert.equal(strict.emission.mean,0);
  assert.equal(inclusive.energy.count,3);assert.ok(Math.abs(inclusive.energy.mean+20/3)<1e-12);
  assert.equal(inclusive.emission.count,2);assert.equal(inclusive.emission.mean,-10);
  ctx.estimateSitesCsv(selected,null);
  const [header,...data]=ctx.file.rows;
  assert.ok(data.every(r=>r.length===header.length));
  assert.equal(data.length,7);
  const field=(row,name)=>row[header.indexOf(name)];
  assert.equal(field(data[1],'减排样本数'),2);
  assert.equal(field(data[3],'研究步长_min'),1);
  assert.equal(field(data[3],'供暖系数'),2);
  assert.equal(field(data[3],'供暖节电_kWh'),-30);
  assert.equal(field(data[5],'节电_kWh'),null);
});

test('map requests reuse in-flight and completed work; different assumptions and failed requests can be read again',async()=>{
  const ctx=open();let calls=0,finish;
  const read=()=>{calls++;return new Promise(resolve=>{finish=resolve;});};
  const rows=ctx.estimateSitesRows(d,null);
  const key=JSON.stringify(ctx.estimateMapScenario(rows,null,null,'strict'));
  const pending=ctx.estimateMapRead(key,read);
  assert.equal(ctx.estimateMapRead(key,read),pending);
  await Promise.resolve();finish('image');
  assert.equal(await pending,'image');
  assert.equal(await ctx.estimateMapRead(key,read),'image');assert.equal(calls,1);
  rows[0].equipment.heating='3';
  assert.notEqual(key,JSON.stringify(ctx.estimateMapScenario(rows,null,null,'strict')));
  await assert.rejects(ctx.estimateMapRead('retry',()=>Promise.reject(Error('retry'))));
  assert.equal(await ctx.estimateMapRead('retry',()=>42),42);
});

test('multi-site month uses only its own loads and exports the two original periods',()=>{
  const ctx=open();
  const selected={...d,common_months:{left_period:d.period,right_period:[1,1,1,31]}};
  const month={month:1,days:31,sites:[{...site,left_heating_kWh:15,right_heating_kWh:0,
    left_cooling_kWh:0,right_cooling_kWh:0,pairing_basis:undefined,reason:''},
    {...site,site_id:'missing',reason:'缺少月度记录'}]};
  Object.assign(ctx.estimateScope(d.dataset_sha256).shared,{heating:'3'});
  assert.notEqual(ctx.estimateSitesView(selected,month),'');
  assert.equal(ctx.estimateSitesView(selected),'');
  const [strict]=ctx.estimateSitesMeans(ctx.estimateSitesRows(selected,month));
  assert.equal(strict.energy.mean,5);assert.equal(strict.emission.mean,null);
  ctx.estimateSitesCsv(selected,month);
  const header=ctx.file.rows[0],first=ctx.file.rows[3];
  assert.equal(first[header.indexOf('估算时段')],'1/1/1/31');
  assert.equal(first[header.indexOf('参考原时段')],'1/1/12/31');
  assert.equal(first[header.indexOf('节电_kWh')],5);
  assert.equal(first[header.indexOf('配对口径')],'共同月份同步长配对');
  assert.equal(ctx.estimateSitesView({...selected,mode:'natural'},month),'');
});
