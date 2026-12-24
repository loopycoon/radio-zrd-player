import {useEffect,useState} from "react"
import type {Session} from "./api"

// Keep the route contract and never place a private object key in history or persistent storage.
// The destination re-fetches the object using its existing signed session and visibility filters.
type Focus={id:string,kind:string,href:string,object_kind?:string}
const next=new WeakMap<Session,Focus>()
export function focusNotice(session:Session,item:{href:string,kind:string,focus?:string,object_kind?:string}){
  next.delete(session)
  if(item.focus&&(/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(item.focus)||
    (item.kind==="follow"&&item.href==="#following"&&/^[a-f0-9]{64}$/.test(item.focus))))
    next.set(session,{id:item.focus,kind:item.kind,href:item.href,object_kind:item.object_kind})
}

export function useNotice(session:Session,route:string){
  const [chosen,select]=useState(()=>{
    const pending=next.get(session)
    return pending?.href===route?{session,pending}:undefined
  })
  useEffect(()=>{
    if(chosen&&next.get(session)===chosen.pending)next.delete(session)
  },[session,chosen])
  return [chosen?.session===session&&chosen.pending.href===route?chosen.pending:undefined,()=>select(undefined)] as const
}
