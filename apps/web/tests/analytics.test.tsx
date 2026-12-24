import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Analytics,statsRoute} from "../src/Analytics"
import {ObjectStats} from "../src/metrics"
import type {Session} from "../src/api"

it("показывает графики отдельно и не заменяет отсутствие данных нулями",async()=>{
  const at="2026-12-15T10:30:00+04:00"
  const result={title:"Вся платформа",scope:"global",group:"hour",origin:at,as_of:at,
    start:at.slice(0,10),end:at.slice(0,10),labels:{visits:"Посещения",uploads:"Загрузки"},
    total:{visits:3,uploads:null},previous:null,points:[{at,visits:3,uploads:null}],
    now:{"Демки без ИИ, сек":3700,"Релизы без ИИ, сек":null,"С ИИ, сек":31},details:{},timeline:[]}
  const api=vi.fn(async()=>result)
  const session:Session={api,lab:false,me:{role:"admin",city_id:"a"}}
  const host=document.createElement("div")
  const root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  try{
    await act(async()=>root.render(<Analytics session={session} route="#stats/global"/>))
    expect(api).toHaveBeenCalledWith("stats/report","POST",expect.objectContaining({scope:"global",period:"7d"}))
    expect(host.textContent).toContain("Посещаемость")
    expect(host.textContent).toContain("Загрузка музыки")
    expect(host.textContent).toContain("За этот период измерений нет.")
    expect(host.textContent).toContain("Демки без ИИ · длительность0 д 1 ч 1 мин")
    expect(host.textContent).toContain("Релизы без ИИ · длительность—")
    expect(host.textContent).toContain("С ИИ · длительность< 1 мин")
    const picker=host.querySelector("select")!
    await act(async()=>{
      picker.value="15d"
      picker.dispatchEvent(new Event("change",{bubbles:true}))
    })
    expect(api).toHaveBeenLastCalledWith("stats/report","POST",expect.objectContaining({period:"15d"}))
    const accountId="65062de0-a04c-4d8e-99a5-24524766672a"
    await act(async()=>root.render(<ObjectStats session={session} kind="track" id={accountId}/>))
    expect(host.querySelector("a")?.getAttribute("href")).toBe("#stats/track/"+accountId)
    await act(async()=>root.render(<ObjectStats session={{...session,me:{role:"user",city_id:"a"}}} kind="track" id={accountId}/>))
    expect(host.querySelector("a")).toBeNull()
    expect(statsRoute("#stats/track/"+accountId)).toBe(true)
    expect(statsRoute("#stats/account/12345")).toBe(false)
  } finally {await act(async()=>root.unmount());vi.unstubAllGlobals()}
})
