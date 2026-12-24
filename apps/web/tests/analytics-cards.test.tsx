import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Analytics} from "../src/Analytics"
import {ObjectStats} from "../src/metrics"
import type {Session} from "../src/api"

const media="65062de0-a04c-4d8e-99a5-24524766672a"

it("не записывает невидимые карточки и собственные просмотры",async()=>{
  const api=vi.fn(async()=>undefined)
  const session:Session={api,lab:false,me:{role:"user",city_id:"a"}}
  const root=createRoot(document.createElement("div"))
  let show:(height:number)=>void
  const release=(mine=false)=><article><ObjectStats session={session} kind="release" id={media} mine={mine}/></article>
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("IntersectionObserver",class {
    constructor(callback:(items:unknown[])=>void){
      show=height=>callback([{isIntersecting:height>0,intersectionRect:{height},boundingClientRect:{height:90}}])
    }
    observe(){}
    disconnect(){}
  })
  vi.useFakeTimers()
  try{
    await act(async()=>root.render(release()))
    vi.advanceTimersByTime(1200)
    show!(50)
    vi.advanceTimersByTime(250)
    show!(0)
    vi.advanceTimersByTime(800)
    expect(api).not.toHaveBeenCalled()
    show!(90)
    vi.advanceTimersByTime(660)
    expect(api).toHaveBeenCalledWith("stats/observe","POST",{scope:"release",target:media,event:"view"})
    await act(async()=>root.render(release(true)))
    vi.advanceTimersByTime(1000)
    expect(api).toHaveBeenCalledTimes(1)
  }finally{await act(async()=>root.unmount());vi.useRealTimers();vi.unstubAllGlobals()}
})

it("показывает станции и не оставляет данные другого отчёта при переходе или задержке ответа",async()=>{
  const at="2026-12-15T10:30:00+04:00"
  const result={title:"Звукорежиссёр",scope:"account",group:"hour",origin:at,as_of:at,
    start:at.slice(0,10),end:at.slice(0,10),labels:{visits:"Посещения",works:"Работы"},
    total:{visits:2,works:1},previous:{visits:1,works:0},points:[{at,visits:2,works:1}],now:{},details:{},timeline:[]}
  const stats={...result,scope:"global",title:"Платформа",details:{
    "Слушают сейчас":{"Демки":1,"Релизы":0,"ИИ":0},"Уникальные":{a:2},
    "Слушатели по станциям":{"Демки":2,"Релизы":0,"ИИ":null},
    "Музыка станций сейчас, сек":{"Демки":120,"Релизы":0,"ИИ":null}}}
  let finish:(r:typeof stats)=>void
  const api=vi.fn().mockResolvedValueOnce(stats)
    .mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve})).mockResolvedValueOnce(result)
  const staff:Session={api,lab:false,me:{role:"owner",city_id:"a"}}
  const host=document.createElement("div")
  const root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  try{
    await act(async()=>root.render(<Analytics session={staff} route="#stats/global"/>))
    const stations=host.querySelectorAll(".sa-stations article")
    expect(stations).toHaveLength(3)
    expect(stations[0].textContent).toContain("2 мин")
    expect(stations[2].textContent).toContain("—")
    expect(host.textContent).toContain("+100%")
    await act(async()=>host.querySelector<HTMLButtonElement>("button[aria-label='Обновить']")!.click())
    await act(async()=>root.render(<Analytics session={{...staff,me:{role:"user",city_id:"a"}}} route="#stats"/>))
    await act(async()=>finish!(stats))
    expect(host.textContent).toContain("Звукорежиссёр")
    expect(host.querySelector(".sa-stations")).toBeNull()
  }finally{await act(async()=>root.unmount());vi.unstubAllGlobals()}
})
