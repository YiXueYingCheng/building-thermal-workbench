'use strict'
// node scripts/test_native_ui.cjs. Isolated frontend modules with fake files, network and queue.
if(!require('node:vm').SourceTextModule){
 if(process.execArgv.includes('--experimental-vm-modules'))throw Error('Node.js VM modules are required')
 const {status,error}=require('node:child_process').spawnSync(process.execPath,[
  '--experimental-vm-modules','--no-warnings',__filename
 ],{stdio:'inherit',windowsHide:true})
 if(error)throw error
 process.exit(status??1)
}
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),a=require('node:assert/strict')
const root=path.join(__dirname,'../building-workbench-next/static')
const read=f=>fs.readFileSync(path.join(root,f),'utf8').replace(/\r\n/g,'\n')
const slice=(src,start,end)=>{
 const i=src.indexOf(start),j=src.indexOf(end,i+1)
 a.ok(i>=0&&j>i,start+' … '+end)
 return src.slice(i,j)
}
const tick=()=>new Promise(r=>setImmediate(r))
const dataKey=k=>k.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())
class El{
 constructor(tag='div'){this.tag=tag;this.children=[];this.attrs={};this.dataset={};this.isConnected=true;this.textContent='';this.classList={contains:name=>(this.attrs.class||'').split(' ').includes(name)}}
 attachShadow(){return this.shadowRoot=new El('shadow')}
 setAttribute(k,v){this.attrs[k]=v;if(k.startsWith('data-'))this.dataset[dataKey(k)]=v;else if(k==='value')this.value=v;else if(['disabled','hidden','selected'].includes(k))this[k]=true;else if(k==='class')this.className=v}
 removeAttribute(k){delete this.attrs[k]}
 append(...nodes){for(const n of nodes){this.children.push(n);n.parentNode=this}}
 replaceChildren(...nodes){this.children=[];this.raw='';this.append(...nodes)}
 insertBefore(n,ref){this.children.splice(this.children.indexOf(ref),0,n);n.parentNode=this}
 insertAdjacentHTML(pos,html){this.innerHTML=pos==='afterbegin'?html+this.innerHTML:this.innerHTML+html}
 get firstChild(){return this.children[0]}
 get innerHTML(){return this.raw||''}
 set innerHTML(html){
  this.replaceChildren();this.raw=html
  const stack=[this]
  for(const m of html.matchAll(/<(\/?)([a-z][a-z0-9-]*)([^>]*)>/ig)){
   if(m[1]){if(stack.length>1)stack.pop();continue}
   const n=new El(m[2]),p=stack.at(-1)
   for(const v of m[3].matchAll(/([\w-]+)(?:="([^"]*)")?/g))n.setAttribute(v[1],v[2]||'')
   if(n.tag==='option'&&(n.selected||!p.children.length))p.value=n.value||''
   p.append(n)
   if(!['link','input','br','hr','img','meta','path'].includes(n.tag))stack.push(n)
  }
 }
 matches(q){
  if(q.startsWith('.'))return this.classList.contains(q.slice(1))
  if(q.startsWith('#'))return this.attrs.id===q.slice(1)
  const m=q.match(/^\[([\w-]+)(?:="([^"]*)")?\]$/)
  if(!m)return this.tag===q
  const value=m[1].startsWith('data-')?this.dataset[dataKey(m[1])]:this.attrs[m[1]]
  return value!==undefined&&(m[2]===undefined||m[2]===value)
 }
 querySelectorAll(q){
  const found=[]
  for(const c of this.children){if(q.split(',').some(one=>c.matches(one.trim())))found.push(c);found.push(...c.querySelectorAll(q))}
  return found
 }
 querySelector(q){return this.querySelectorAll(q)[0]||null}
}
const document={createElement:tag=>new El(tag)}
const boot=()=>({records:[],workspace:{standalone:true,weather_count:0,required_engine:'local'},external_models:true,token:'test'})
async function shell(){
 const app=read('app.js'),setup=read('workspace-setup.js'),budget=read('budget-recovery.js')
 const S={record:null,boot:null},mode={dataset:{},textContent:'version'},nav=new El(),modelHub={},location={search:''}
 let response=boot(),requests=[]
 const context=vm.createContext({document:{...document,getElementById:()=>mode},URLSearchParams,Blob,nav,S,modelHub,location,libraryTitles:{},
  renderNav:()=>{nav.innerHTML='standard'},render:()=>{},notice:()=>{},esc:String,buildingImportPreparation:()=>'',buildingImportFileHelp:()=>'',miSupportMarkup:()=>'',
  fetch:async route=>{requests.push(route);return {ok:true,json:async()=>response}}})
 function run(src){return vm.runInContext(src,context)}
 run(slice(app,'async function api(','function readonly('))
 run(slice(app,'async function bootstrap(){','let recordLoadEpoch'))
 run(slice(app,'async function startWorkbench()','if(document.readyState'))
 run(slice(setup,'S.enginePath=null;','function workspaceSetupView()'))
 run(slice(budget,'function budgetSubmitBlocked(','function calculationBudgetView('))
 await context.startWorkbench()
 a.equal(S.view,'workspace')
 context.renderNav()
 a.match(nav.innerHTML,/data-view="external"/)
 a.match(nav.innerHTML,/data-view="material-library"/)
 a.match(nav.innerHTML,/data-view="execution"/)
 const html=context.setupResources(S.boot.workspace)
 a.match(html,/data-external-go="pick">打开 IDF/)
 a.match(html,/data-import-action="open" disabled/)
 S.record={};context.renderNav();a.match(nav.innerHTML,/standard/)
 S.record=null
 for(const search of ['?panel=editor&project=alpha&version=3','?panel=external&tab=pick']){
  location.search=search;await context.startWorkbench()
  a.equal(S.view,'external')
  a.equal(modelHub.open.panel,new URLSearchParams(search).get('panel'))
 }
 const d={storage:{destination:{label:'local',path:'test'}},needs_compute:1}
 a.equal(context.budgetSubmitBlocked({},d),false)
 a.match(context.budgetAction({},d,false),/确认提交到队列/)
 a.doesNotMatch(context.budgetAction({},d,false),/隔离体验/)
 a.equal(context.budgetSubmitBlocked({},{direct_result:true}),true)
 response={...boot(),simulation_allowed:false}
 await context.bootstrap();await context.bootstrap()
 a.equal(mode.textContent,'version · 隔离体验 · 禁止提交计算')
 a.equal(mode.dataset.restricted,'true')
 a.equal(context.budgetSubmitBlocked({},d),true)
 for(const dispatch of [null,{valid:true,plan:{pending:1,reused:1}}]){
  const text=context.budgetAction({},d,false,dispatch)
  a.match(text,/隔离体验/);a.doesNotMatch(text,/submit-execution|data-question-submit/)
 }
 for(const route of ['/api/execution/submit','/api/execution/wake','/api/variable-calibration/start']){
  await a.rejects(context.api(route,{}),/隔离体验/);a.ok(!requests.includes(route))
 }
 await context.api('/api/execution/prepare',{});a.equal(requests.at(-1),'/api/execution/prepare')
 response={...boot(),simulation_allowed:true}
 await context.bootstrap()
 a.equal(mode.textContent,'version')
 a.equal(mode.dataset.restricted,'false')
 a.equal(context.budgetSubmitBlocked({},d),false)
 console.log('ok: empty workspace and existing navigation, saved-version routes, budget and restricted shell')
}

async function hub(){
 const standard={examples:[],studies:false,registry_local:true,run_enabled:false,api:1}
 const examples={examples:['one','two','pair'],examples_meta:{
  one:{scope:'named',title:'a<b>',has_history:false},two:{scope:'named',title:'a<b>',has_history:true},
  pair:{scope:'studies',title:'study input'}
 },studies:true,study_title:'comparison',study_examples:['pair']}
 const library={versions:[],bookmarks:[],receipts:[]}
 let profile=standard,picker={cancelled:true},calls=[],dynamic=[],href='',scroll=0,blocked=false,preview=null
 const window={scrollTo:o=>{scroll=o.top}}
 const fetch=async (route,opts)=>{
  const u=new URL(route,'http://test.local')
  const key=u.pathname.replace('/api/external/','');calls.push({key,opts,search:u.search})
  let data
  switch(key){
   case 'features':data=typeof profile==='function'?await profile():profile;break
   case 'library':data=library;break
   case 'pick':data=typeof picker==='function'?await picker():picker;break
   case 'thumbnail':data={message:'test thumbnail'};break
   case 'case':data={pair:{mode:'model',model:'ab',proofs:[]},selection:{scope:'local',model:'m',db:'',rev:'r'},model:{name:'selected.idf',format:'IDF',version:'verified',floors:[],zones:[]}};break
   case 'import-preview':data=preview||{message:'test preview'};break
   case 'studies':data={cases:[]};break
   default:blocked=true;throw Error('Unexpected request to '+route)
  }
  return {ok:!data.message,json:async()=>data}
 }
 const context=vm.createContext({console:{warn(){},error:console.error},document,window,scrollY:0,requestAnimationFrame:f=>f(),history:{replaceState:(_a,_b,v)=>href=v},location:{pathname:'/'},URLSearchParams,fetch,URL,Blob})
 const modules=new Map()
 const fileOf=id=>path.resolve(root,'external',id)
 const build=id=>{
  const f=fileOf(id);if(modules.has(f))return modules.get(f)
  a.notEqual(f,fileOf('study.js'),'the regular module graph must not require an optional study viewer')
  const src=fs.readFileSync(f,'utf8')
  const m=new vm.SourceTextModule(src,{identifier:f,context,importModuleDynamically:async name=>{
    dynamic.push(name);const d=build(name);if(d.status==='unlinked')await d.link(link);if(d.status==='linked')await d.evaluate();return d
  }})
  modules.set(f,m);return m
 }
 const link=async name=>build(name)
 const main=build('home.js')
 await main.link(link);await main.evaluate()
 a.ok(!modules.has(fileOf('study.js')))
 const start=(q={tab:'home'})=>{
  const node=new El()
  const session=main.namespace.mount(node,()=> 'token',()=>{},null,{native:{drafts:()=>[]}})
  session.resume(q)
  const root=node.shadowRoot,find=s=>root.querySelector(s)
  return {node,root,session,find}
 }
 const home=start();await tick()
 a.deepEqual(calls.map(x=>x.key).sort(),['features','library'])
 a.ok(!home.find('[data-card]')&&!home.find('[data-study]'))
 a.ok(!home.find('[data-study-style]'))
 const sheets=home.root.querySelectorAll('link').map(n=>n.attrs.href)
 a.ok(sheets.includes('/external/workbench.css'))
 for(const href of sheets){a.ok(href!=='/external/study.css');a.ok(fs.existsSync(path.join(root,href)),href)}
 a.ok(home.find('[data-pick]'));home.find('[data-pick]').onclick()
 await tick()
 a.ok(home.find('[data-folders]').hidden)
 a.ok(!home.find('[data-catalog]'))
 await home.find('[data-pick]').onclick()
 const call=calls.at(-1)
 a.equal(call.key,'pick');a.equal(call.opts.headers['X-Workbench-Token'],'token');a.equal(call.opts.method,'POST');a.equal(call.opts.body,'{}')
 a.match(home.find('[data-status]').textContent,/取消/)
 let release
 picker=()=>new Promise(r=>release=r)
 const inFlight=home.find('[data-pick]').onclick()
 a.equal(home.find('[data-pick]').disabled,true)
 context.scrollY=217;home.session.pause();home.session.resume()
 a.equal(scroll,217)
 a.equal(calls.filter(x=>x.key==='pick').length,2)
 release({id:'local',rev:'r',title:'chosen',models:[{id:'m',name:'selected.idf'}],histories:[],weather:[]})
 await inFlight;await tick()
 a.equal(home.find('[data-pick]').disabled,false)
 a.equal(home.find('[data-import]').disabled,false)
 picker={cancelled:true};await home.find('[data-pick]').onclick()
 a.equal(home.find('[data-m]').value,'m')
 home.find('[data-import]').onclick()
 await tick()
 a.ok(home.find('[data-view-tab="import"]'))
 a.ok(home.find('[data-view-tab="origin"]'))
 a.ok(home.find('[data-im-retry]'));a.ok(home.find('[data-im-action]').disabled)
 const weather={scope:'local',id:'w',rev:'r'}
 preview={local_weather:[{key:'w',selection:weather,name:'site.epw'}],registered_weather:[],period:[1,1,12,31],
  step_minutes:15,storeys:1,rooms:1,area_m2:64,conditioned:1,walls:4,roofs:1,openings:1,format:'IDF',version:'v',target_version:'v'}
 await home.find('[data-im-retry]').onclick()
 a.deepEqual(JSON.parse(calls.at(-1).opts.body).weather,weather)
 a.ok(!home.find('[data-im-action]').disabled)
 a.ok(!calls.some(x=>x.key==='import-stage'))
 a.ok(calls.some(x=>x.key==='import-preview'&&JSON.parse(x.opts.body).selection.scope==='local'))
 a.equal(href,'/?panel=external&tab=pick')
 home.session.resume({tab:'compare'});await tick()
 a.match(home.find('[data-compare]').innerHTML,/未附带/)
 home.session.resume({example:'retired'});await tick()
 a.ok(home.find('[data-source]'));a.ok(!calls.some(x=>['example','studies','catalog'].includes(x.key)))
 a.deepEqual(dynamic,[])
 const old=start({tab:'pick',scope:'retired'});await tick();a.match(old.find('[data-status]').innerHTML,/未提供/)
 profile=()=>{throw Error('temporary connection error')}
 const retry=start();await tick()
 a.ok(retry.find('[data-pick]'));a.match(retry.find('[data-presets]').innerHTML,/仍可打开本机文件/)
 profile=examples
 await retry.find('[data-presets]').querySelector('button').onclick();await tick()
 a.ok(retry.find('[data-study]'))
 a.ok(retry.find('[data-presets]').innerHTML.includes('a&lt;b&gt;'))
 a.ok(!retry.find('[data-presets]').innerHTML.includes('a<b>'))
 const card=retry.find('[data-card]'),variant=card.querySelector('select')
 a.equal(card.querySelector('[data-tab="history"]').hidden,true)
 variant.value='two';variant.onchange();await tick()
 a.equal(card.querySelector('[data-tab="history"]').hidden,false)
 a.deepEqual(dynamic,[])
 let unlock
 profile=()=>new Promise(r=>unlock=r)
 const late=start({tab:'pick',scope:'named'})
 picker={id:'local',rev:'r',title:'chosen',models:[],histories:[{id:'d',name:'selected.sql',size:200}],weather:[]}
 await late.find('[data-pick]').onclick()
 unlock(examples);await tick()
 a.ok(late.find('[data-catalog]'))
 a.equal(late.find('[data-d]').value,'d');a.ok(late.find('[data-import]').disabled);a.ok(!late.find('[data-open]').disabled)
 a.ok(!calls.some(x=>x.key==='catalog'))
 a.ok(!blocked)
 a.deepEqual(dynamic,[])
 console.log('ok: no preset requests on blank, direct local model and SQL, picker cancellation and pending resume, archived links fail closed, metadata retry and escaping')

}
;(async()=>{
 await shell()
 await hub()
 for(const name of ['app.js','workspace-setup.js','saved-compare.js'])new vm.Script(read(name),{filename:name})
 for(const name of fs.readdirSync(path.join(root,'external'))){
  if(!name.endsWith('.js')||name==='study.js')continue
  const src=read('external/'+name)
  new vm.SourceTextModule(src,{identifier:name})
  a.doesNotMatch(src,/[a-z]:\\users\\|https?:\/\/127\.0\.0\.1:\d+/i,name)
 }
 console.log('ok: ordinary module graph and styles resolve without optional study attachments')
})().catch(e=>{console.error(e);process.exitCode=1})
