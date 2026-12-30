export const $=(s,parent=document)=>parent.querySelector(s)
export const $$=(s,parent=document)=>Array.from(parent.querySelectorAll(s))
export const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
export const num=(x,d=2)=>x==null||!Number.isFinite(+x)?'—':Number(x).toLocaleString('zh-CN',{maximumFractionDigits:d})
export const units=(x,u='',d=2)=>x==null?'—':num(x,d)+' '+esc(u)
export const bytes=b=>b>=1048576?num(b/1048576)+' MiB':b>=1024?num(b/1024,1)+' KiB':num(b)+' B'
export const idtail=s=>s?esc(s.slice(0,8)):'—'
export const pad=n=>String(n).padStart(2,'0')
export const cmp=(a,b)=>String(a??'').trim().toLowerCase()===String(b??'').trim().toLowerCase()
export const opt=(id,text,selected=false,disabled=false)=>`<option value="${esc(id)}"${selected?' selected':''}${disabled?' disabled':''}>${esc(text)}</option>`
export const notice=(msg,warn=false)=>`<div class="callout${warn?' caution':''}">${esc(msg)}</div>`
export const detail=(label,value)=>`<dl><dt>${esc(label)}</dt><dd>${esc(value??'—')}</dd></dl>`
export const tile=(label,value,unit='')=>`<div class="stat"><div>${esc(label)}</div><strong>${esc(value??'—')}</strong> <small>${esc(unit)}</small></div>`
const apiPath=path=>path==='/api/calculation-budget'?path:path.replace(/^\/api\/(?!external\/)/,'/api/external/')
let session=()=>null
export const setSession=f=>{session=f}
export const url=(path,args={})=>apiPath(path)+(Object.keys(args).length?'?'+new URLSearchParams(args):'')
export const stop=(s,n=70)=>{s=String(s??'');return s.length>n?s.slice(0,12)+'…'+s.slice(13-n):s}
export const skeleton=label=>`<div class="waiting" role="status"><i></i>${esc(label)}</div>`
export const qs=()=>Object.fromEntries(new URL(location.href).searchParams)
export function saved(key,fallback={}){
 try{return JSON.parse(sessionStorage.getItem('workbench.external.'+key))??fallback}catch{return fallback}
}
export function remember(key,value){
 try{sessionStorage.setItem('workbench.external.'+key,JSON.stringify(value))}catch{}
}
const running=new Map()
export async function req(path,data={},post=false,download=false){
 const id=path+'|'+JSON.stringify(data)+'|'+post+'|'+download
 if(running.has(id))return running.get(id)
 const task=(async()=>{
  let options={cache:'no-store',credentials:'same-origin'}
  if(post){
   if(!session())throw new Error('请刷新本机工作台后重试。')
   Object.assign(options,{method:'POST',headers:{'Content-Type':'application/json','X-Workbench-Token':session()},body:JSON.stringify(data)})
  }
  let response
  try{response=await fetch(post?apiPath(path):url(path,data),options)}
  catch{throw new Error('本机服务没有响应。请检查连接后重试。')}
  if(response.ok&&download)return response.blob()
  const val=await response.json()
  if(!response.ok){const e=new Error(val.message||val.error||'读取没有完成，请重试。');e.code=val.error_code;throw e}
  return val
 })()
 running.set(id,task)
 try{return await task}finally{running.delete(id)}
}
export function saveBlob(blob,filename){
 const u=URL.createObjectURL(blob),a=document.createElement('a')
 a.href=u;a.download=filename;document.body.append(a);a.click();a.remove()
 setTimeout(()=>URL.revokeObjectURL(u),30000)
}
export function copy(text,b){
 const orig=b.textContent
 navigator.clipboard.writeText(text).then(()=>{b.textContent='已复制';setTimeout(()=>{b.textContent=orig},1900)}).catch(()=>{
  const t=document.createElement('textarea');t.readOnly=true;t.value=text;t.setAttribute('aria-label','请复制以下文字');b.after(t);t.focus();t.select()
 })
}
export function csvCell(val,number=false){
 let t=String(val??'')
 if(!number&&/^[\s]*[=+@\-\t\r]/.test(t))t="'"+t
 return '"'+t.replaceAll('"','""')+'"'
}
export function svgPath(label,body,box='0 0 24 24'){
 return `<svg viewBox="${box}" aria-label="${esc(label)}" role="img" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round">${body}</svg>`
}
export const arrow=svgPath('打开','<path d="M5 12h14m-6-6 6 6-6 6"/>')
export const folder=svgPath('文件夹','<path d="M3 7v-2h7l2 2h9v12H3zM3 11h18"/>')
export const ticks=svgPath('已核对','<path d="m5 13 4 4L19 7"/>')
