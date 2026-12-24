import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {ListeningHistory} from "../src/ListeningHistory"
import type {Session} from "../src/api"

it("показывает только выбранный тип истории и открывает точную версию с позиции отзыва",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  const root=createRoot(host)
  const row={stamp:"2026-12-15T06:00:00Z",version:"v2",version_no:2,title:"Весна",artist:"Маяк",
    artist_id:"author",id:"row",track_id:"track",station:"main",heard_ms:22500,score:null,position_ms:null,playable:true}
  const callbacks:string[]=[]
  const api=vi.fn(async(path:string)=>{
    callbacks.push(path)
    if(path==="history/listens")return {items:[row],next:null}
    if(path==="history/comments")return {items:[{...row,body:"Красиво!",position_ms:42000,heard_ms:null}],next:"row"}
    if(path==="history/comments?before=row")return {items:[{...row,id:"second",body:"Сильный бас!"}],next:null}
    if(path==="history/ratings")return {items:[{...row,score:-1,heard_ms:null}],next:null}
    throw Error()
  })
  const session={api,accountId:"user"} as unknown as Session
  const render=async(route:string)=>act(async()=>root.render(<ListeningHistory session={session} route={route}/>))
  const events:any[]=[]
  const handle=(e:Event)=>events.push((e as CustomEvent).detail)
  window.addEventListener("zrd-play-tracks",handle)
  try {
    await render("#history")
    expect(host.textContent).toContain("Радио · Демки")
    expect(host.querySelector("li a")?.getAttribute("href")).toBe("#track/track/version/v2")
    await render("#history/comments")
    expect(host.textContent).not.toContain("Радио · Демки")
    expect(host.textContent).toContain("Красиво!")
    await act(async()=>host.querySelector<HTMLButtonElement>("li button")!.click())
    expect(events).toEqual([{versions:["v2"],startMs:42000}])
    await act(async()=>host.querySelector<HTMLButtonElement>("main > button")!.click())
    expect(host.querySelectorAll("li")).toHaveLength(2)
    await render("#history/ratings")
    expect(host.textContent).toContain("Дизлайк")
    expect(host.textContent).not.toContain("Сильный бас!")
    expect(callbacks).toEqual(["history/listens","history/comments","history/comments?before=row","history/ratings"])
  }finally{
    await act(async()=>root.unmount())
    window.removeEventListener("zrd-play-tracks",handle)
    vi.unstubAllGlobals()
  }
})
