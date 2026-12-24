import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Editorial, TopButton} from "../src/Editorial"
import type {Session} from "../src/api"
import {ReviewHost} from "../src/FeedbackArchive"

it("редакция выбирает замену для 11-го трека, слушатель получает доступные записи по порядку",async()=>{
  const items=Array.from({length:10},(_,i)=>({track_id:"t"+i,track_version_id:"v"+i,artist:"Музыкант",
    title:"Мелодия "+i,genre:"Инди",style:"Рок",used_ai:i===1,audio_url:i===1?null:"/preview"}))
  const api=vi.fn(async(path:string,method?:string,body?:{replace?:string})=>{
    if(path.endsWith("/counts"))return {items:items.map(s=>({version:s.track_version_id,total:7}))}
    if(path==="music/editorial")return {revision:5,items,
      result:method?body?.replace?"replace":"choose_replacement":undefined}
    return {items:[]}
  })
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  function draw(role:string,version="v11"){
    const session={api,me:{role,city_id:"x"}} as unknown as Session
    return act(async()=>root.render(<>
      <ReviewHost session={session}/><TopButton session={session} version={version}/><Editorial session={session}/>
    </>))
  }
  const play=vi.fn()
  const button=(name:string)=>[...host.querySelectorAll("button")].find(b=>b.textContent===name)
  window.addEventListener("zrd-play-tracks",play)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  try{
    await draw("user")
    expect(button("★ В топ")).toBeUndefined()
    expect(host.querySelectorAll("li")).toHaveLength(10)
    expect(host.textContent).toContain("Все отзывы (7)")
    await act(async()=>button("Слушать всё")!.click())
    expect(play.mock.calls[0][0].detail.versions).toEqual(["v0","v2","v3","v4","v5","v6","v7","v8","v9"])
    await draw("moderator")
    expect(button("★ В топ")).toBeUndefined()
    await draw("admin")
    await act(async()=>button("★ В топ")!.click())
    expect(host.textContent).toContain("Какой трек заменить?")
    await draw("admin","v12")
    await act(async()=>host.querySelector<HTMLButtonElement>(".ed-replace")!.click())
    expect(api).toHaveBeenCalledWith("music/editorial","POST",{action:"add",replace:"t0",revision:5,version:"v11"})
    await act(async()=>button("Изменить порядок")!.click())
    await act(async()=>host.querySelector<HTMLButtonElement>('button[aria-label="Ниже"]')!.click())
    expect(api).toHaveBeenCalledWith("music/editorial","POST",{track:"t0",action:"move",position:2,revision:5})
    await draw("owner")
    expect(button("★ В топ")).toBeDefined()
  }finally{
    window.removeEventListener("zrd-play-tracks",play)
    await act(async()=>root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
