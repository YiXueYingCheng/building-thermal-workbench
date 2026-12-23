'use strict';
const rtControlLabels={
 'NX_SC_StackStateOutput':'受控层 · C 态时间占比',
 'NX_SC_StackChangedOutput':'受控层 · 热阻切换次数',
 'NX_SC_StateOutput':'热阻状态 · 压缩 C 时间占比',
 'NX_SC_FaceOutput':'表面光学状态 · 采用 A 组的时间占比',
 'NX_FiveStorey_Flip_FaceOutput':'采用 A 的时间占比',
 'NX_Fb_StateOutput':'压缩时间占比',
 'NX_Fb_ChangedOutput':'热阻切换次数'
};
function rtControlName(name){
 if(Object.hasOwn(rtControlLabels,name))return rtControlLabels[name];
 const wall=/^NX (\S+) (State|Face)$/.exec(name);
 return wall?wall[1]+(wall[2]==='State'?' · 压缩 C 时间占比':' · A 面朝外时间占比'):'';
}
// Equivalent IDs are supplied only after dictionary and full time-series checks.
function rtSqlIds(row){
 return row.source_sql_ids||[row.ReportDataDictionaryIndex];
}
function rtSqlLabel(row){
 return rtSqlIds(row).map(id=>'#'+id).join(' / ')+(row.source_sql_ids?' · 已核实相同':'');
}
function rtVariableName(name){
 const labels={
  'Zone Ideal Loads Zone Sensible Heating Energy':'房间系统显热供暖需求',
  'Zone Ideal Loads Zone Sensible Cooling Energy':'房间系统显热制冷需求',
  'Zone Mean Air Temperature':'房间平均空气温度',
  'Zone Operative Temperature':'房间操作温度',
  'Site Outdoor Air Drybulb Temperature':'室外干球温度',
  'Surface Inside Face Temperature':'表面内侧温度','Surface Outside Face Temperature':'表面外侧温度',
  'Surface Inside Face Conduction Heat Transfer Rate per Area':'内侧表面传导热流密度',
  'Surface Outside Face Conduction Heat Transfer Rate per Area':'外侧表面传导热流密度',
  'Schedule Value':'作息或状态数值'
 };
 return rtControlName(name)||labels[name]||name;
}
const rtQueryable=['Zone Timestep','Hourly','Daily','Monthly','Run Period'];
function rtSeriesUnit(v){
 if(v.KeyValue==='EMS' && rtControlName(v.Name) && !v.Units){
   if(v.Type==='Avg')return {unit:'%',scale:100};
   if(v.Name==='NX_Fb_ChangedOutput' && v.Type==='Sum')return {unit:'次',scale:1};
 }
 const sensible=v.Type==='Sum'&&v.Units==='J'&&['Zone Ideal Loads Zone Sensible Heating Energy','Zone Ideal Loads Zone Sensible Cooling Energy'].includes(v.Name);
 return sensible?{unit:'kWh',scale:1/3600000}:{unit:v.Units||'无量纲',scale:1};
}
function rtSeriesDirection(name){
 const match=/^Surface (Inside|Outside) Face Conduction Heat Transfer Rate per Area$/.exec(name);
 if(!match)return '';
 const face=match[1]==='Inside'?'内表面':'外表面';
 return `正值表示热量从构件内部传向${face}，负值表示从${face}传向构件内部。`;
}
