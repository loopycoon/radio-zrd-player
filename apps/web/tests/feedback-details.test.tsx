import {act,type ReactNode} from "react"
import {createRoot} from "react-dom/client"
import {afterEach,beforeEach,expect,it,vi} from "vitest"
import {ReviewArchive,ReviewHost} from "../src/FeedbackArchive"
import {Moments} from "../src/Moments"
import {focusNotice} from "../src/noticeFocus"
import type {Session} from "../src/api"

let root:ReturnType<typeof createRoot>,host:HTMLDivElement
const render=(content:ReactNode)=>act(async()=>root.render(content))
const button=(text:string)=>[...document.querySelectorAll("button")].find(b=>b.textContent?.trim()===text)!
const click=(text:string)=>act(async()=>button(text).click())
const type=(k:string,input:string)=>act(async()=>{
  const area=[...document.querySelectorAll("label")].find(l=>l.textContent===k)!.querySelector("textarea")!
  Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!.call(area,input)
  area.dispatchEvent(new Event("input",{bubbles:true}))
})
const first="721e5c6a-14ba-4639-9c0c-6fc7a810ba57"
const route="#track/"+first+"/version/take-1"

beforeEach(()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  location.hash=""
  vi.unstubAllGlobals()
})

it("отправляет один раздел приватно и сохраняет привязку к слышимому эфиру после смены трека и сетевой ошибки",async()=>{
  let calls=0
  const api=vi.fn(async(path:string,_method?:string,data?:unknown)=>{
    if(path.endsWith("details")){
      if(++calls===1)throw new Error()
      return data
    }
    return {items:[]}
  })
  const session={api,lab:false,me:{role:"user",city_id:"a"}} as unknown as Session
  const draw=(version:string,airing?:string)=>render(<>
    <ReviewHost session={session}/>
    <ReviewArchive key={version} live positionMs={55012.6} title={version==="A"?"Тёплый свет":"Другой трек"}
      session={session} version={version} airing={airing}/>
  </>)
  await draw("A")
  expect(button("Оставить фидбэк").disabled).toBe(true)
  expect(host.textContent).toContain("дождитесь синхронизации")
  await draw("A",first)
  await click("Оставить фидбэк")
  expect(button("Отправить автору").disabled).toBe(true)
  expect(document.querySelectorAll("textarea")).toHaveLength(9)
  await type("Сведение","  Мягче на припеве  ")
  await draw("B","airB")
  expect(document.querySelector("dialog")?.textContent).toContain("Тёплый свет")
  await click("Отправить автору")
  await click("Повторить")
  const requests=api.mock.calls.filter(row=>row[0].endsWith("details"))
  expect(requests).toHaveLength(2)
  expect(requests[0][2]).toEqual(requests[1][2])
  expect(requests[0][2]).toMatchObject({version:"A",airing:first,position_ms:55012,
    confidential:true,fields:{mix:"Мягче на припеве"}})
  expect(document.body.textContent).toContain("Фидбэк отправлен автору")
  await click("Готово")
  expect(document.querySelector("dialog")).toBeNull()
})

it("не привязывает текст и эмодзи к показанной на сервере записи без синхронизации",async()=>{
  const api=vi.fn(async()=>({items:[],enabled:true,revision:1}))
  const session={api,lab:false,me:{role:"user",city_id:"a"}} as unknown as Session
  await render(<Moments versionId="A" trackId={first} durationMs={90000} positionMs={920}
    session={session} live active peaks={[1,3,4]}/>)
  expect(host.textContent).toContain("Дождитесь синхронизации")
  expect(host.querySelector<HTMLButtonElement>(".mm-compose")?.disabled).toBe(true)
  expect(host.querySelector<HTMLButtonElement>(".mm-emoji button")?.disabled).toBe(true)
})

it("публикует без выдуманного времени и без эфира только после выбора публичности",async()=>{
  const api=vi.fn(async(path:string,_method?:string,data?:unknown)=>path.endsWith("details")?data:{items:[]})
  const session={api,lab:false,me:{role:"user",city_id:"a"}} as unknown as Session
  await render(<ReviewArchive version="A" session={session}/>)
  await click("Оставить фидбэк")
  await type("Что понравилось","Бэки")
  await click("Публично")
  await click("Опубликовать")
  expect(api).toHaveBeenCalledWith("feedback/archive/details","POST",
    expect.objectContaining({version:"A",airing:null,position_ms:null,confidential:false,fields:{liked:"Бэки"}}))
})

it("открывает из уведомления нужный приватный отзыв и не публикует ответ в общем обсуждении",async()=>{
  const api=vi.fn(async(path:string)=>path.endsWith("items")?{
    title:"Звёзды",mine:true,total:1,items:[{id:first,version:"take-1",version_no:1,stamp:"2026-12-15T18:10:00Z",
      name:"Участник",body:"Синт",confidential:true,fields:{liked:"Синт",vocals:"Гармония"}}]}:{items:[]})
  const session={api,lab:false,me:{role:"user",city_id:"a"}} as unknown as Session
  location.hash=route
  focusNotice(session,{href:route,focus:first,kind:"feedback_private"})
  await render(<ReviewHost session={session}/>)
  expect(api).toHaveBeenCalledWith("feedback/archive/items","POST",
    expect.objectContaining({version:"take-1",focus:first}))
  expect(document.querySelector(".fa-review")?.textContent).toContain("ВокалГармония")
  expect(document.querySelector("dialog")?.textContent).toContain("Только вам и отправителю")
  await click("Ответить")
  expect(document.body.textContent).toContain("Ответ увидит только отправитель фидбэка")
})
