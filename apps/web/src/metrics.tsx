import {useEffect,useRef} from "react"
import {ChartNoAxesCombined} from "lucide-react"
import type {Session} from "./api"

type Scope="account"|"track"|"post"|"playlist"|"release"|"work"
const safe=/^(?:[a-f0-9]{64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/i
function send(session:Session,body:object) {
  // Measurement never holds up sign-in, navigation or playback, even with an older API slot.
  void session.api("stats/observe","POST",body).catch(()=>undefined)
}
export function measure(session:Session|undefined,scope:Scope,id:string|undefined,event:"view"|"message"|"link") {
  if(session&&id&&safe.test(id)&&!document.hidden)send(session,{scope,target:id,event})
}
export function ObjectStats({session,kind,id,mine=false}:{
  session?:Session,kind:Scope,id?:string|null,mine?:boolean
}) {
  const marker=useRef<HTMLSpanElement>(null)
  useEffect(()=>{
    if(!session||!id||mine||!safe.test(id))return
    // A list may render dozens of items before any have entered the viewport.
    const card=marker.current?.closest("article")
    const observe=card&&["work","post","release","playlist"].includes(kind)&&typeof IntersectionObserver==="function"
    let visible=!observe
    let timer:number
    function view() {
      window.clearTimeout(timer)
      if(visible&&!document.hidden)timer=window.setTimeout(()=>measure(session,kind,id??undefined,"view"),650)
    }
    const observer=observe?new IntersectionObserver(([entry])=>{
      visible=entry.isIntersecting&&entry.intersectionRect.height>=Math.min(48,entry.boundingClientRect.height)
      view()
    },{threshold:[0,0.01,0.05,0.1,0.25,0.5,1]}):null
    if(card)observer?.observe(card)
    view()
    document.addEventListener("visibilitychange",view)
    return ()=>{observer?.disconnect();window.clearTimeout(timer);document.removeEventListener("visibilitychange",view)}
  },[session?.api,id,mine,kind])
  if(!session||!id||!safe.test(id))return null
  return <><span hidden ref={marker}/>{(mine||["owner","admin"].includes(session.me.role))&&
    <a className="ghost sa-link" href={"#stats/"+kind+"/"+id}>
      <ChartNoAxesCombined size={16}/>Статистика</a>}</>
}

export function ActivityPulse({session}:{session:Session}) {
  useEffect(()=>{
    let sent=Date.now()
    function ping() {
      if(!document.hidden && Date.now()-sent>=45000) {
        sent=Date.now()
        send(session,{event:"active"})
      }
    }
    const timer=window.setInterval(ping,60000)
    document.addEventListener("visibilitychange",ping)
    return ()=>{window.clearInterval(timer);document.removeEventListener("visibilitychange",ping)}
  },[session.api])
  return null
}

// Use only an advancing media clock: prefetching, queue selection and radio polling are not listens.
export function useListening(session:Session|undefined|null,version:string|undefined|null,active:boolean,
  positionMs?:number|null,airing?:string|null) {
  const point=useRef(positionMs)
  const valid=positionMs!=null&&Number.isFinite(positionMs)&&positionMs>=0
  useEffect(()=>{point.current=positionMs},[positionMs])
  useEffect(()=>{
    if(!active||!version||!session||!valid)return
    let last=-1
    const sample=()=>{
      const now=Math.floor(point.current??-1)
      if(now<0||Math.abs(now-last)<500&&last>=0)return
      last=now
      send(session,{event:"play",version,airing:airing||null,position_ms:now})
    }
    sample()
    const timer=window.setInterval(sample,15000)
    return ()=>{window.clearInterval(timer);sample()}
  },[session?.api,active,version,airing,valid])
}
