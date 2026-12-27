/* Capability feedback never saves records or generates inputs. */
S.capability=null;S.capabilityError='';S.planningOpen=false;S.guide=null;
let capabilityEpoch=0,capabilityTimer;
function capabilityKey(){return JSON.stringify([S.id,S.record?.revision,changes()]);}
function capabilityStatus(){
 const d=S.capability?.key===capabilityKey()?S.capability.data:null;
 if(!d)return `<p class="muted">${S.capabilityError?'支持状态暂未读取：'+esc(S.capabilityError):'正在检查当前设置…'}${S.capabilityError?' <button data-action="check-capability">重试检查</button>':''}</p>`;
 const label={ready:d.model_check_deferred?'控制设置已核对，生成输入时核对实际模型':'当前组合支持生成输入',unsupported:'可保存当前配置，计算适配尚未接通',incomplete:'当前设置需要完善'}[d.status];
 return `<p class="${d.supported?'muted':'warning'}"><strong>${label}</strong>${S.dirty?' · 未保存编辑':''}</p>${d.reasons.map(r=>`<p class="warning">${esc(r)}</p>`).join('')}${d.supported?'<p class="muted">生成时还会核对来源文件；本检查不生成输入或启动计算。</p>':''}`;
}
function updateCapabilityStatus(){const target=document.getElementById('capability-status');if(target)target.innerHTML=capabilityStatus();}
function scheduleCapability(){
 clearTimeout(capabilityTimer);++capabilityEpoch;S.capability=null;S.capabilityError='';updateCapabilityStatus();
 capabilityTimer=setTimeout(()=>refreshCapability(),300);
}
async function refreshCapability(){
 clearTimeout(capabilityTimer);const epoch=++capabilityEpoch,key=capabilityKey();S.capability=null;S.capabilityError='';
 try{const data=await api('/api/capabilities',{id:S.id,revision:S.record.revision,changes:changes()});if(epoch===capabilityEpoch&&key===capabilityKey())S.capability={key,data};}
 catch(error){if(epoch===capabilityEpoch&&key===capabilityKey())S.capabilityError=error.message;}
 if(epoch===capabilityEpoch)updateCapabilityStatus();
}
function capabilityPanel(){
 const g=S.boot.capability_guide.find(x=>x.key===S.factor);
 return `<div class="capability-note"><div id="capability-status" role="status" aria-live="polite">${capabilityStatus()}</div><details><summary>${esc(g.name)}的当前支持范围</summary><p>${esc(g.available)}</p><p class="muted">${esc(g.pending)}</p><button data-view="guide">查看工作区使用指南</button></details></div>`;
}
function ordinaryTimeBasis(){
 if(S.record?.provenance.adapter!=='ordinary_building_v1')return '';
 const p=S.record.factors.scope.period,days=(Date.UTC(2025,p[2]-1,p[3])-Date.UTC(2025,p[0]-1,p[1]))/86400000+1;
 return `<div class="well" id="ordinary-time-basis"><h3>运行与统计时段</h3><p>正式统计：${p[0]} 月 ${p[1]} 日至 ${p[2]} 月 ${p[3]} 日${Number.isInteger(days)&&days>0?' · '+days+' 天':''}。</p><p>沿用原模型的求解器预热；预热结果不计入统计。当前没有额外的连续天气前置时段。</p><p class="muted">日期在“范围”中调整。时段与初始化说明会随生成输入保存，既有结果继续绑定其原版本。</p></div>`;
}
function planningPanel(){
 if(!S.planningOpen)return '';
 return `<section class="section" id="calculation-arrangement"><div class="row"><h2>计算安排</h2><button data-action="close-planning">收起安排</button></div><div class="grid2">${select('求解步长 / min','numerics.step_minutes',[1,2,5,10,15,30,60].map(x=>[x,String(x)]),S.record.numerics.step_minutes)}<div><p>求解步长决定计算间隔。保存频率决定能查看的时序粒度。控制更新间隔在工况中设置。</p><p class="muted">设备投入在“计算队列”中统一管理。</p></div></div>${S.preview?'':`<p class="muted">${S.dirty?'设置已修改，请重新预览；生成前需保存版本。':'预览地点与算例后，再生成输入。'}</p><button data-action="refresh-planning">更新计算预览</button>`}${ordinaryTimeBasis()}${previewPanel()}${generatedPanel()}</section>`;
}
const guideFactorQuestions = {
 building:'哪栋楼，哪些房间用空调？',
 materials:'用什么材料，铺在哪些构件上？',
 condition:'空调怎样运行，材料何时切换？',
 scope:'哪里的天气，算哪几天？',
};

function guideDocLink(doc, label) {
 return `<a href="/api/workspace-docs/${esc(doc.id)}" target="_blank" rel="noopener">${esc(label || doc.name)} <span aria-hidden="true">↗</span></a>`;
}

function guideStart(tasks, manual) {
 const first = tasks.find(t => t.view === 'workspace');
 const descriptions = {
  editor:['查看计算预算','进入编辑方案，打开「计算安排」查看预算。'],
  'result-index':['查看一面墙的响应','进入结果索引，按批次、地点和墙面找曲线。'],
  compare:['比较两个方案','在对照总览选两侧批次，读取结果并出图。'],
 };
 const shortcuts = tasks.filter(t => t !== first).map(t => {
  const [title, text] = descriptions[t.view] || [t.title, t.steps[0]];
  return `<button class="guide-shortcut" data-view="${esc(t.view)}"><span><strong>${esc(title)}</strong><small>${esc(text)}</small></span><span aria-hidden="true">→</span></button>`;
 }).join('');
 return `<div class="guide-start">
  ${first ? `<section class="guide-first"><h2>从自己的建筑到第一张图</h2>
   <p>先用原墙、一个地点和两天的天气，画出每天的供暖与制冷需求。</p>
   <ol class="guide-route" aria-label="首次试算流程"><li>导入建筑</li><li>保存方案</li><li>预算与计算</li><li>查看结果</li></ol>
   <div class="guide-first-actions"><button data-view="${esc(first.view)}">开始设置工作区 <span aria-hidden="true">→</span></button>
   ${manual ? guideDocLink(manual,'阅读完整步骤') : ''}</div></section>` : ''}
  <section class="guide-resume"><h2>已有方案或结果</h2>${shortcuts}</section>
 </div>`;
}

// This worked example explains the factors without requiring saved research records.
const guideExampleValues = {
 building:'两层住宅', condition:'按房间作息温控', scope:'长沙 · 7月19–21日',
};

function guideMaterialValue(covered) {
 return covered ? 'PE 覆盖层＋发射层' : '原墙构造';
}

function guideFactors(factors) {
 const covered = S.guideExample === 'pe';
 const choices = [['wall','原墙基准'],['pe','PE 解耦层']].map(([id,label]) =>
  `<label><input type="radio" name="guide-example" value="${id}"${(covered ? id === 'pe' : id === 'wall') ? ' checked' : ''}><span>${label}</span></label>`).join('');
 return `<section class="guide-block"><header class="guide-title"><h2>方案的四个因素</h2></header>
  <div class="guide-example"><div class="guide-example-head"><h3>长沙两层住宅<span>指南示例 · 原墙与 PE 外墙对照</span></h3>
   <fieldset class="guide-switch"><legend>查看示例方案</legend>${choices}</fieldset></div>
   <div class="guide-factor-grid">${factors.map(f => {
    const material = f.key === 'materials';
    return `<details class="guide-factor" data-guide-factor="${esc(f.key)}"><summary>
     <span class="guide-factor-name">${esc(f.name)}${material ? '<small>对照变量</small>' : ''}</span>
     <strong${material ? ' aria-live="polite"' : ''}>${esc(material ? guideMaterialValue(covered) : guideExampleValues[f.key] || f.name)}</strong></summary>
     <div><p>${esc(guideFactorQuestions[f.key] || f.available)}</p>${f.available && f.key !== 'materials' ? `<p>${esc(f.available)}</p>` : ''}<p>${esc(f.pending)}</p></div></details>`;
   }).join('')}</div></div></section>`;
}

// Layers run from outside to inside. Named materials illustrate the mode only.
const guideLayerExamples = {
 optical:[['光学表面','film']],
 resistance:[['等效热阻','resistance']],
 storage:[['实体层','solid']],
 pcm:[['光学表面','film'],['相变层','pcm']],
 stack:[['JECA','solid'],['C18 相变层','pcm']],
 spectral:[['PE 覆盖层','cover'],['发射层','emitter']],
};

const guideProfiles = {
 optical:['普通光学表面','只改变原墙外表面的光学参数。'],
 stack:['JECA ＋ C18','C18 在 JECA 内侧，通过相变吸收或释放热量。'],
 spectral:['PE 覆盖发射层','发射层向天空辐射，8–13 µm 波段可透过 PE。'],
};

function guideCutaway(id) {
 const layers = guideLayerExamples[id];
 if (!layers) return '';
 return `<span class="guide-diagram"><span class="guide-ends"><span>室外</span><span>室内</span></span>
  <span class="guide-cutaway" data-profile="${esc(id)}">${[...layers,['原墙','wall']].map(([label,kind]) =>
   `<span class="guide-layer guide-layer-${kind}"><i aria-hidden="true"></i><span>${label}</span></span>`).join('')}${id === 'spectral' ? '<span class="guide-ray" aria-hidden="true"></span>' : ''}</span></span>`;
}

function guideProfileFigure(mode) {
 if (!guideLayerExamples[mode.id]) return '';
 const profile = guideProfiles[mode.id];
 return `<figure class="guide-profile-figure"><figcaption>${profile ? '示例 · ' + esc(profile[0]) : '构造示意'}</figcaption>
  ${guideCutaway(mode.id)}${profile ? '<p>' + esc(profile[1]) + '</p>' : ''}</figure>`;
}

function guideModeDetail(mode) {
 return `<div class="guide-mode-intro"><div><h3>${esc(mode.name)}</h3><p>${esc(mode.description)}</p></div>${guideProfileFigure(mode)}</div>
  <dl class="guide-physics">${[['新增材料的热阻',mode.resistance],['新增材料的蓄热',mode.storage]].filter(([,value]) => typeof value === 'boolean').map(([name,included]) =>
   `<div><dt>${name}</dt><dd>${included ? '计入' : '不计入'}</dd></div>`).join('')}</dl>
  <dl class="guide-mode-facts"><div><dt>要填什么</dt><dd>${esc(mode.inputs)}</dd></div>
   <div><dt>能怎样计算</dt><dd>${esc(mode.capability)}</dd></div></dl>`;
}

function guideMaterials(modes, support) {
 if (!modes.length) return '';
 const selected = modes.find(m => m.id === S.guideMode) || modes.find(m => m.id === 'optical') || modes[0];
 const byId = new Map(modes.map(m => [m.id,m]));
 const groups = [
  ['表面与单层',['optical','resistance','storage']],
  ['相变与分层结构',['stack','pcm','spectral']],
 ];
 const known = new Set(groups.flatMap(([,ids]) => ids));
 groups.push(['其他计算方式',modes.filter(m => !known.has(m.id)).map(m => m.id)]);
 const choices = groups.map(([label,ids]) => {
  const options = ids.map(id => byId.get(id)).filter(Boolean);
  if (!options.length) return '';
  return `<fieldset class="guide-mode-group"><legend>${label}</legend>${options.map(m =>
   `<label class="guide-mode-choice"><input type="radio" name="guide-material-mode" value="${esc(m.id)}" aria-controls="guide-mode-detail"${m.id === selected.id ? ' checked' : ''}>
    <span>${esc(m.name)}</span></label>`).join('')}</fieldset>`;
 }).join('');
 const profiles = Object.keys(guideProfiles).map(id => byId.get(id)).filter(Boolean);
 return `<section class="guide-block"><header class="guide-title"><h2>材料支持范围</h2>
  <button data-view="material-library">打开材料库 <span aria-hidden="true">→</span></button></header>
  <div class="guide-mode-browser"><div class="guide-mode-choices">${choices}</div>
   <div id="guide-mode-detail" aria-live="polite">${guideModeDetail(selected)}</div></div>
  ${profiles.length > 1 ? `<details class="guide-compare-profiles"><summary>并排比较示例剖面</summary>
   <div>${profiles.map(guideProfileFigure).join('')}</div></details>` : ''}
  ${support?.length ? `<details class="guide-technical"><summary>查构件、层位与验证记录</summary>
    ${support.map(row => `<details><summary><strong>${esc(row.name)}</strong> · ${esc(row.status)}</summary>
     <dl class="guide-mode-facts"><div><dt>构件与层位</dt><dd>${esc(row.scope)}</dd></div>
      <div><dt>所需输入</dt><dd>${esc(row.inputs)}</dd></div><div><dt>控制与边界</dt><dd>${esc(row.control)}</dd></div></dl></details>`).join('')}</details>` : ''}</section>`;
}

document.addEventListener('change', event => {
 const input = event.target;
 if (!input.closest('.workspace-guide')) return;
 if (input.name === 'guide-example') {
  S.guideExample = input.value;
  const value = input.closest('.guide-example').querySelector('[data-guide-factor="materials"] summary strong');
  if (value) value.textContent = guideMaterialValue(input.value === 'pe');
 } else if (input.name === 'guide-material-mode') {
  const mode = S.guide.material_modes.find(m => m.id === input.value);
  if (!mode) return;
  S.guideMode = mode.id;
  document.getElementById('guide-mode-detail').innerHTML = guideModeDetail(mode);
 }
});

function guideView(){
 const d = S.guide;
 if (!d) return '<section class="section">正在读取工作区说明…</section>';
 const docs = d.documents || [];
 const manual = docs.find(x => x.id === 'user-guide');
 const agent = docs.filter(x => ['agent-guide','material-agent','ask-results','oneflow'].includes(x.id));
 const other = docs.filter(x => x !== manual && !agent.includes(x));
 const examples = (d.examples || []).map(x => `<article><h3>${esc(x.name)}</h3><p>${esc(x.period)} · ${esc(x.description)}</p>
  ${x.records.map(r => `<button data-example-record="${esc(r.id)}" data-example-revision="${esc(r.revision)}">${esc(r.label)}</button>`).join('')}</article>`).join('');
 return `<section class="section workspace-guide">
  <header class="guide-mast"><h1>工作区使用指南</h1><small>${esc(d.version)}</small></header>
  ${guideStart(d.tasks || [],manual)}
  ${guideFactors(d.factors)}
  ${guideMaterials(d.material_modes || [],S.boot.material_support)}
  <section class="guide-block guide-manuals"><header class="guide-title"><h2>手册与参考</h2></header>
   <div class="guide-doc-groups"><div><h3>使用工作台</h3><div>${[...(manual ? [manual] : []),...other].map(x => guideDocLink(x)).join('')}</div></div>
   <div><h3>通过 Agent 操作</h3><div><a class="button" href="/research-flow.html">从研究问题查结果</a> <a class="button" href="/agent-tasks.html" target="_blank" rel="noopener">用已有结果提问 ↗</a>${agent.map(x => guideDocLink(x)).join('')}</div></div></div>
   ${examples ? `<details><summary>随包示例</summary>${examples}</details>` : ''}
   ${d.completed ? `<details><summary>历史功能与维护记录</summary><ul>${d.completed.map(t => `<li>${esc(t)}</li>`).join('')}</ul>
   ${d.next.map(x => `<p>${esc(x.name)} · ${esc(x.status)}</p>`).join('')}
   <button data-action="open-storage">查看存储与恢复</button></details>` : ''}</section>
 </section>`;
}
