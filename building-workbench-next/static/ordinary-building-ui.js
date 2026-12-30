/* Building choice creates an ordinary scheme through the existing version flow. */
function buildingSourcePicker(){
 const sources=S.boot.records.filter(isBuildingSource);
 const options=sources.map(r=>`<option value="${esc(r.id)}"${S.record?.factors.building.name===r.building?' selected':''}>${esc(r.building)}</option>`).join('');
 return `<section class="well"><label class="field">从建筑开始<select id="building-template">${options}</select></label><button data-building-template${sources.length?'':' disabled'}>查看建筑原配置</button><button type="button" data-external-go="home">从 IDF 或 epJSON 导入</button><p class="muted">查看后“另存为研究方案”，再编辑本次研究。</p></section>`;
}
const beforeOrdinaryMaterials=materialsPanel;
materialsPanel=function(){if(S.record.provenance.adapter!=='ordinary_building_v1')return beforeOrdinaryMaterials();return '<h2>保留普通建筑构造</h2><p>基础墙体、楼板、门窗在“建筑”中查看与编辑。本方案尚未添加研究材料。</p><p class="muted">此建筑的动态材料、作用墙分组与参考日历仍需单独适配。</p>';};
const envelopeLabels={thermal_resistance:'热阻 / (m²·K)/W',thickness:'厚度 / m',conductivity:'导热系数 / W/(m·K)',density:'密度 / kg/m³',specific_heat:'比热 / J/(kg·K)',thermal_absorptance:'热发射率',solar_absorptance:'太阳吸收率',visible_absorptance:'可见光吸收率',u_factor:'U / W/(m²·K)',solar_heat_gain_coefficient:'SHGC',visible_transmittance:'可见光透射率'};
const surfaceTypes={Wall:'墙',Roof:'屋顶',Floor:'楼板',Ceiling:'顶板',Door:'门',Window:'窗'};
function nativeSourceCard(r) {
 const b=r?.factors?.building
 if(b?.definition_status!=='checked_energyplus_import')return ''
 const ctrl=r.factors.condition.operation,source=b.native_control||{},rh=source.humidity
 const status=source.mode==='dual'?`${esc(source.heating)}–${esc(source.cooling)} ℃ · ${rh?.mode==='shr'?'固定显热比 '+esc(rh.ratio):rh?.mode==='supply'?'送风含湿量 '+esc(Number((rh.ratio*1000).toFixed(3)))+' g/kg':typeof rh==='number'?'湿度上限 '+esc(rh)+'%':rh?'原湿度控制':'不主动控湿'}`:'原模型日程'
 const n=S.configuration?.data?.native_import
 const edits=Object.keys(b.envelope_overrides||{}).length
 return `<section class="native-link"><div><strong>${isBuildingSource(r)?'建筑原配置':'已从外部模型建立方案'}</strong>
 <span class="native-state">${esc(b.name)}${n?' · '+esc(n.format)+' '+esc(n.version):''}</span></div>
 <p>原温控　${status}。${ctrl.thermal_control?'本方案已单独调整温控，请在计算安排中查看。':'原生日程按文件保留，修改过的项目按方案设置。'}</p>
 <div class="native-ops"><button type="button" data-building-native="envelope">改屋面与外墙${edits?' · 已改 '+edits+' 处':''}</button><button type="button" data-building-native="rooms">房间与作息</button><button type="button" data-action="preview">温控、除湿与输出</button></div>
 ${n?`<details><summary>查看保留和转换项目</summary><ul>${n.notes.map(t=>`<li>${esc(t)}</li>`).join('')}</ul></details>`:''}</section>`
}
const beforeOrdinaryBuilding=buildingPanel;
buildingPanel=function(){let html=beforeOrdinaryBuilding();if(S.record.provenance.adapter!=='ordinary_building_v1')return html;
 html=nativeSourceCard(S.record)+html
 const d=S.configuration?.data;html+=`<div class="configuration-toolbar"><button data-ordinary-envelope>${S.envelopeOpen?'收起':'查看'}普通构造</button></div>`;
 if(!d)return html;
 if(!S.envelopeOpen)return html;
 html+=envelopeEditor(d.envelope);
 return html;
};
const beforeOrdinaryAction=configurationAction;
configurationAction=async function(button){
 if(button.hasAttribute('data-building-native')){
   const envelope=button.dataset.buildingNative==='envelope'
   if(!envelope){await openRoomViewer(button);return true}
   await loadConfiguration();S.envelopeOpen=true;S.factor='building'
   const all=S.configuration?.data?.envelope||{}
   if(!['Roof','Wall'].includes(all[S.envelopeTarget]?.type)){
     const rows=Object.values(all)
     S.envelopeTarget=(rows.find(r=>r.type==='Roof'&&r.boundary==='Outdoors')||rows.find(r=>r.type==='Wall'&&r.boundary==='Outdoors')||rows[0])?.id
   }
   requestAnimationFrame(()=>{const target=document.getElementById('ordinary-envelope');target?.scrollIntoView({block:'start'})})
   return true
 }
 if(button.hasAttribute('data-building-template')){await loadRecord(document.getElementById('building-template').value);S.factor='building';await loadConfiguration();return true;}
 if(button.hasAttribute('data-ordinary-envelope')){await loadConfiguration();S.envelopeOpen=!S.envelopeOpen;return true;}
 if(button.hasAttribute('data-envelope-clear')){const x=copy(S.record.factors.building.envelope_overrides||{});delete x[S.envelopeTarget];if(Object.keys(x).length)setPath('factors.building.envelope_overrides',x);else{delete S.record.factors.building.envelope_overrides;S.dirty=true;S.preview=null;S.generated=null;scheduleCapability();}return true;}
 return beforeOrdinaryAction(button);
};
document.addEventListener('change',event=>{if(event.target.id==='envelope-target'){S.envelopeTarget=event.target.value;render();}});
document.addEventListener('input',event=>{const t=event.target;if(!t.dataset.envelopeField||readonly())return;
 const all=S.configuration.data.envelope,row=all[S.envelopeTarget],x=copy(S.record.factors.building.envelope_overrides||{});
 if(x[row.pair]||(S.record.factors.building.library_constructions||[]).some(e=>e.target_ids.includes(row.id)))return;
 x[row.id]??={layers:row.layers.map(l=>({kind:l.kind,values:copy(l.values)}))};x[row.id].layers[Number(t.dataset.envelopeLayer)].values[t.dataset.envelopeField]=t.value===''?null:Number(t.value);
 setPath('factors.building.envelope_overrides',x);updateDirtyStatus();
});
