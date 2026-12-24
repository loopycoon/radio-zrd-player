import { useEffect, useRef, useState, type PointerEvent } from "react"
import { createPortal } from "react-dom"
import { Minus, Plus, RotateCcw, X } from "lucide-react"

type Point = {x:number,y:number}
type Pose = Point & {scale:number}
const initial:Pose={x:0,y:0,scale:1}
const distance=(a:Point,b:Point)=>Math.hypot(b.x-a.x,b.y-a.y)
const center=(a:Point,b:Point)=>({x:(a.x+b.x)/2,y:(a.y+b.y)/2})
const bound=(n:number,limit:number)=>Math.min(limit,Math.max(-limit,n))
type WebView={
  BackButton?:{isVisible:boolean,show():void,hide():void,onClick:(fn:()=>void)=>void,offClick:(fn:()=>void)=>void}
  isVerticalSwipesEnabled?:boolean,disableVerticalSwipes?():void,enableVerticalSwipes?():void
}

// A native modal keeps gestures off the player and works above other open sheets.
export function PhotoViewer({src,alt,onClose,error,retry}:{
  src?:string,alt:string,onClose:()=>void,error?:string,retry?:()=>void
}) {
  const dialog=useRef<HTMLDialogElement>(null)
  const image=useRef<HTMLImageElement>(null)
  const points=useRef(new Map<number,Point>())
  const tap=useRef<{at:number,point:Point}|undefined>(undefined)
  const start=useRef<Point|undefined>(undefined)
  const pose=useRef(initial)
  const [position,render]=useState(initial)
  const [broken,fail]=useState(false)
  const closing=useRef(onClose)
  closing.current=onClose

  function adjust(scale:number,from:Point={x:0,y:0},to=from) {
    const photo=image.current
    const box=dialog.current
    if(!photo||!box) return
    const old=pose.current
    scale=Math.max(1,Math.min(6,scale))
    const ratio=scale/old.scale
    const available=(length:number,frame:number)=>Math.max(0,(length*scale-frame)/2)
    const x=bound(to.x+(old.x-from.x)*ratio,available(photo.offsetWidth,box.clientWidth))
    const y=bound(to.y+(old.y-from.y)*ratio,available(photo.offsetHeight,box.clientHeight))
    render(pose.current={scale,x,y})
  }
  function relative(x:number,y:number) {
    const box=dialog.current!.getBoundingClientRect()
    return {x:x-box.left-box.width/2,y:y-box.top-box.height/2}
  }

  useEffect(()=>{
    const box=dialog.current!
    const app=window.Telegram?.WebApp as WebView|undefined
    const back=app?.BackButton
    const visible=back?.isVisible
    const swipes=app?.isVerticalSwipesEnabled
    const close=()=>closing.current()
    box.showModal()
    if(swipes) app.disableVerticalSwipes?.()
    back?.onClick(close)
    if(!visible) back?.show()
    const marker=Date.now()
    let pushed=false
    try {
      history.pushState({...history.state,zrdPhoto:marker},"")
      pushed=true
    } catch { /* Embedded browsers can disallow history entries. */ }
    const pop=(e:PopStateEvent)=>{
      if(!pushed) return
      pushed=false
      e.stopImmediatePropagation()
      close()
    }
    const wheel=(e:WheelEvent)=>{
      e.preventDefault()
      adjust(pose.current.scale*Math.exp(-e.deltaY*.002),relative(e.clientX,e.clientY))
    }
    const resize=()=>adjust(pose.current.scale)
    window.addEventListener("popstate",pop,true)
    window.addEventListener("resize",resize)
    box.addEventListener("wheel",wheel,{passive:false})
    return ()=>{
      window.removeEventListener("popstate",pop,true)
      window.removeEventListener("resize",resize)
      box.removeEventListener("wheel",wheel)
      if(pushed && history.state?.zrdPhoto===marker) {
        // Closing by cross, Escape, native Back or swipe must not send the app
        // router a fake navigation. Its normal handler scrolls back to the top.
        const here=location.href
        const consume=(event:PopStateEvent)=>{
          if(location.href===here) event.stopImmediatePropagation()
        }
        window.addEventListener("popstate",consume,{capture:true,once:true})
        window.setTimeout(()=>window.removeEventListener("popstate",consume,true),600)
        history.back()
      }
      back?.offClick(close)
      if(!visible) back?.hide()
      if(swipes) app.enableVerticalSwipes?.()
      box.close()
    }
  },[])
  useEffect(()=>{ fail(false); adjust(1) },[src])
  function down(e:PointerEvent<HTMLDivElement>) {
    if(e.button!==0||points.current.size>=2) return
    const point=relative(e.clientX,e.clientY)
    e.currentTarget.setPointerCapture?.(e.pointerId)
    points.current.set(e.pointerId,point)
    start.current=points.current.size===1 ? point : undefined
    if(points.current.size===2) tap.current=undefined
  }
  function move(e:PointerEvent<HTMLDivElement>) {
    const old=points.current.get(e.pointerId)
    if(!old) return
    const next=relative(e.clientX,e.clientY)
    const other=[...points.current.entries()].find(([id])=>id!==e.pointerId)?.[1]
    points.current.set(e.pointerId,next)
    if(other) {
      const ratio=distance(next,other)/Math.max(1,distance(old,other))
      adjust(pose.current.scale*ratio,center(old,other),center(next,other))
    } else if(pose.current.scale>1) adjust(pose.current.scale,old,next)
  }
  function up(e:PointerEvent<HTMLDivElement>) {
    if(!points.current.delete(e.pointerId)) return
    const begin=start.current
    start.current=undefined
    if(!begin||e.type==="pointercancel") return
    const end=relative(e.clientX,e.clientY)
    const dy=end.y-begin.y
    if(pose.current.scale===1&&dy>75&&dy>Math.abs(end.x-begin.x)*1.5) return onClose()
    if(distance(begin,end)>12) return
    const last=tap.current
    if(last&&e.timeStamp-last.at<320&&distance(last.point,end)<35) {
      tap.current=undefined
      adjust(pose.current.scale>1?1:2.5,end)
    } else tap.current={at:e.timeStamp,point:end}
  }
  return createPortal(<dialog className="zrd-photo" aria-label={alt} ref={dialog}
    onCancel={e=>{e.preventDefault();onClose()}} onClick={e=>e.stopPropagation()}>
    <div className="zrd-photo-stage" style={{cursor:position.scale>1?"grab":"zoom-in"}}
      onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      {src&&!broken ? <img src={src} alt={alt} ref={image} draggable={false} referrerPolicy="no-referrer"
        style={{transform:"translate("+position.x+"px,"+position.y+"px) scale("+position.scale+")"}}
        onError={()=>fail(true)}/> : <p role="status">{error||(broken?"Не удалось открыть снимок.":"Загружаем фото…")}</p>}
    </div>
    <button type="button" className="zrd-photo-close" aria-label="Закрыть фото" onClick={onClose}><X/></button>
    {error&&retry ? <div className="zrd-photo-controls"><button onClick={retry} type="button">Повторить</button></div>
     : src&&!broken && <div className="zrd-photo-controls">
      <button type="button" disabled={position.scale<=1} aria-label="Уменьшить" onClick={()=>adjust(position.scale/1.5)}><Minus/></button>
      <button type="button" aria-label="Сбросить масштаб" onClick={()=>adjust(1)}><RotateCcw size={17}/>{Math.round(position.scale*100)}%</button>
      <button type="button" disabled={position.scale>=6} aria-label="Увеличить" onClick={()=>adjust(position.scale*1.5)}><Plus/></button>
    </div>}
  </dialog>,document.body)
}
