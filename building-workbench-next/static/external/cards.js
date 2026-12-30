import {$,esc,req} from './view.js'
import {cardProjection} from './geometry.js'

export const thumb=(tone=0,small=false)=>`<div class="xs-artwrap t${tone}${small?' compact':''}" data-thumb><div class="mx-loading">读取建筑轮廓…</div></div>`
const wanted=new WeakMap()
const lazy=typeof IntersectionObserver==='function'?new IntersectionObserver(entries=>{
  for(const r of entries)if(r.isIntersecting){lazy.unobserve(r.target);wanted.get(r.target)?.()}
},{rootMargin:'350px'}):null

export function projectAt(target,query,now=false) {
  const frame=$( '[data-thumb]',target)
  if(!frame)return
  if(!query){wanted.delete(frame);frame.replaceChildren();frame.hidden=true;return}
  frame.hidden=false
  const load=async()=>{
    if(wanted.get(frame)!==load)return
    frame.innerHTML='<div class="mx-loading">读取建筑轮廓…</div>'
    try{
      const d=await req('/api/thumbnail',query)
      if(wanted.get(frame)!==load)return
      const small=frame.classList.contains('compact')
      let az=150
      frame.innerHTML=`<div class="mx-view"></div>${small?'':`<span>${esc(d.format)} · 模型投影</span><button type="button" data-turn title="转过 90°" aria-label="旋转模型预览">↻</button>`}`
      frame.dataset.modelSha=d.sha
      const paint=()=>{
        const svg=cardProjection(d,az)
        $('.mx-view',frame).innerHTML=svg||'<div class="mx-loading">这个方向缺少可投影的外表面</div>'
        frame.title=`模型 ${d.sha.slice(0,8)} · ${d.zones} 个热区 · ${d.roofs} 面屋顶 · ${d.openings} 处开口`
      }
      paint()
      const turn=$('[data-turn]',frame)
      if(turn)turn.onclick=()=>{az=(az+90)%360;paint()}
      const line=$('[data-dimensions]',target)
      if(line)line.textContent=[d.floors?d.floors+' 层':null,d.zones+' 个热区',d.roofs+' 面屋顶'].filter(Boolean).join(' · ')
    }catch(err){
      if(wanted.get(frame)!==load)return
      frame.innerHTML='<div class="mx-loading">暂时无法投影 <button class="text" type="button">重试</button></div>'
      frame.title=err.message
      $('button',frame).onclick=load
    }
  }
  wanted.set(frame,load)
  delete frame.dataset.modelSha
  frame.removeAttribute('title')
  frame.innerHTML='<div class="mx-loading">读取建筑轮廓…</div>'
  if(lazy&&!now)lazy.observe(frame);else load()
}

