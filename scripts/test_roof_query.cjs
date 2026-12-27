const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../building-workbench-next/static/roof-query.js'),'utf8');
const query=vm.runInNewContext(source+'\nRoofQuery');
const sites=['甲市 · 共享气象','乙市','甲市 · 共享气象'];
const parse=q=>JSON.parse(JSON.stringify(query.interpret(q,sites)));
test('explicit location, dates, target and cadence survive normalisation',()=>{
 const p=parse('甲市，7月19日到21日，屋面 ｓ＿２４ 外表面和室温何时最热？每五分钟');
 assert.deepEqual(p,{city:'甲市',surface:'S_24',focus:'outside',start:'07-19',end:'07-21',frequency:'Timestep',minutes:'5'});
 assert.equal(parse('甲市 屋面内表面导热流密度与室温 07-19 到 07-21 每15分钟').focus,'inward');
 const blank=parse('甲市 夏季3天 屋面外温和室温的峰值');
 assert.equal(blank.surface,'');
 assert.equal(blank.days,'3');
 assert.equal(blank.season,'summer');
 assert.equal(parse('甲市屋面和房间温度 每 5 分钟求解，只看逐时').frequency,'Hourly');
 assert.equal(parse('甲市 屋面内表面温度与室温 每十五分钟').minutes,'15');
});
test('do not guess missing identity or broaden incompatible requests',()=>{
 for(const q of ['没有这个地点的屋面外表面温度','甲市和乙市的屋面温度','甲市屋面s_24和S_25温度',
  '甲市屋面 S_24A 温度','甲市屋面外表面与内表面温度','甲市屋面导热和室温 每 5 分钟 只看逐时',
  '甲市屋面热流与室温 7月42日','甲市屋面温度 07-19 和 07-20','甲市屋面温度 不看逐时',
  '甲市屋面温度 每 0 分钟','甲市 屋面 逐秒温度','甲市 屋面和 R2-2593 的温度','甲市 外墙温度',
  '甲市 7 月屋面温度','甲市屋面温度 07-20 19:05','甲市屋面热流 提交计算'])assert.throws(()=>parse(q),q);
});

test('keep separated identifiers, dates, physical side and explicit interval',()=>{
 const p=parse('甲市屋面 S_3105 07-19 到 07-21 内侧表面温度与室温 按小时保存');
 assert.deepEqual(p,{city:'甲市',surface:'S_3105',focus:'inside',start:'07-19',end:'07-21',frequency:'Hourly'});
 const three=parse('甲市屋面 S_3105 的外表面温度与室温 7月19日起连续三天逐时');
 assert.equal(three.start,'07-19');assert.equal(three.end,'07-21');
 assert.equal(parse('甲市屋面外温与室温，7月31日起3天').end,'08-02');
 for(const [token,expected] of [['每两分钟','2'],['每分钟','1'],['每隔5分','5'],['每半小时','30'],['每隔十分钟','10']])
  assert.equal(parse('甲市，屋面 S_3105 外表面温度与室温 '+token).minutes,expected,token);
 for(const text of ['外侧导热流密度','外侧表面热流','外表面的导热流密度','外温 7月19日19点至21点','内温 下午3点',
   '内温 每两小时','内温 1.5分钟','外温 7月19日到20日连续三天','内温 12月31日起3天','外温 每隔15秒','内温 最低室温'])
  assert.throws(()=>parse('甲市屋面 S_3105 '+text+'与室温'),text);
});
