import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { type Session, RequestError } from "../src/api"
import { MyTracks } from "../src/MyTracks"
import { Music, isMusicLocation } from "../src/Music"

const track="aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
const older={track_id:track,track_version_id:"legacy-v1",version_no:1,title:"Ночь",genre:"Инди",style:"",
  state:"hidden",visible:false,used_ai:null,released:null,editable:true,has_draft:true,cover:null,upload_id:null}
const latest={...older,track_version_id:"v-2",version_no:2,title:"День",visible:true,released:false,
  state:"approved",has_draft:false,used_ai:true}
const draft={...older,track_id:null,track_version_id:null,version_no:null,upload_id:"submission-1",
  editable:false,has_draft:false,title:"Заявка",state:"pending"}
const route="music/me/tracks?category=all&state=all"
const api=vi.fn()
const session:Session={api,accountId:"first",me:{city_id:"city",role:"user"},lab:true}
const catalogue={items:[{id:track,versions:[latest,older]},{id:"two",versions:[draft]}],next_cursor:"p&a=2"}
let root:Root, host:HTMLElement

beforeEach(()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
  api.mockReset().mockImplementation(async(path:string)=>{
    if(path===route) return catalogue
    if(path.startsWith("music/me/tracks?")) return {items:[],next_cursor:null}
    if(path==="feedback/archive/counts") return {items:[]}
    if(path==="studio/edits/legacy-v1") return {title:"Старая редакция",artist:"Маяк",genre:"",style:"",details:null,
      has_draft:true,publication_available:false,revision:1,status:"draft",reason:"scheduler_not_upgraded"}
    if(path==="studio/dictionary") return {genres:[],styles:[]}
    throw new Error("Unexpected request")
  })
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

const render=(value=session)=>act(async()=>root.render(<MyTracks session={value}/>))
const button=(name:string)=>[...host.querySelectorAll("button")].find(b=>b.textContent?.trim()===name||b.getAttribute("aria-label")===name)!
const click=(label:string)=>act(async()=>button(label).click())
const change=(selector:string,key:string)=>act(async()=>{
  const field=host.querySelector<HTMLSelectElement>(selector)!
  field.value=key
  field.dispatchEvent(new Event("change",{bubbles:true}))
})

it("открывает #music/mine отдельно от публичного каталога",async()=>{
  expect(isMusicLocation("#music/mine")).toBe(true)
  const previous=location.href
  try {
    history.replaceState(null,"","/#music/mine")
    await act(async()=>root.render(<Music session={session}/>))
    expect(host.querySelector("h1")?.textContent).toBe("Мои треки")
    expect(api).toHaveBeenCalledWith(route)
    expect(api.mock.calls.some(([p])=>p==="music/me"||p.startsWith("music/me?"))).toBe(false)
  } finally { history.replaceState(null,"",previous) }
})

it("разделяет статусы, выбирает прежнюю версию и открывает только её редактор",async()=>{
  await render()
  expect(host.querySelectorAll("article")).toHaveLength(2)
  const [card,other]=host.querySelectorAll("article")
  expect(card.querySelector("h2 a")?.getAttribute("href")).toBe("#track/"+track+"/version/v-2")
  expect(card.querySelector(".z-ai-mark")).toBeTruthy()
  expect(other.textContent).toContain("На модерации")
  expect(other.querySelector("a,button")).toBeNull()
  await change("article select","v/legacy-v1")
  expect(card.querySelector("h2 a")?.getAttribute("href")).toBe("#track/"+track+"/version/legacy-v1")
  expect(card.querySelector(".mt-state")?.textContent).toContain("Скрыто")
  expect(card.querySelector(".mt-info p")?.textContent).not.toContain("Демка")
  expect(card.querySelector(".z-ai-mark")).toBeNull()
  expect(card.querySelector('a[href="#stats/track/'+track+'"]')).toBeTruthy()
  expect(card.textContent).toContain("Все отзывы")
  expect(host.querySelector('a[href="#upload"]')).toBeTruthy()
  expect(host.querySelector('a[href="#feedback"]')).toBeTruthy()
  await click("Открыть черновик")
  expect(api.mock.calls.find(([p])=>p.startsWith("studio/edits"))?.[0]).toBe("studio/edits/legacy-v1")
  expect(host.querySelector("dialog")?.textContent).toContain("Редактировать трек")
  expect(button("Опубликовать изменения").disabled).toBe(true)
  await click("Закрыть редактор")
  expect(host.querySelector("dialog")).toBeNull()
  expect(api.mock.calls.filter(([p])=>p===route)).toHaveLength(2)
  expect(api.mock.calls.some(([,m])=>m==="PUT")).toBe(false)
})

it("передаёт фильтры серверу, кодирует курсор и сбрасывает пагинацию",async()=>{
  await render()
  await click("Дальше")
  expect(api).toHaveBeenCalledWith(route+"&cursor=p%26a%3D2")
  expect(host.querySelector("article")).toBeNull()
  await click("Назад")
  await click("Демки")
  await change('select[aria-label="Статус"]',"edited")
  expect(api).toHaveBeenCalledWith("music/me/tracks?category=demos&state=edited")
  await click("Релизы")
  await click("ИИ")
  expect(api).toHaveBeenCalledWith("music/me/tracks?category=releases&state=edited")
  expect(api).toHaveBeenCalledWith("music/me/tracks?category=ai&state=edited")
  expect(host.textContent).toContain("Нет треков")
  await click("Показать все треки")
  expect(host.querySelectorAll("article")).toHaveLength(2)
})

it("показывает приватные заявки без ссылок на публичный трек",async()=>{
  const states=["pending","clarification","rejected","draft","processing","uncertain","cancelled","withdrawn"]
  api.mockResolvedValueOnce({items:states.map(state=>({id:state,versions:[{...draft,state}]})),next_cursor:null})
  await render()
  expect(host.querySelectorAll("article")).toHaveLength(states.length)
  expect(host.querySelector('article a[href^="#track/"], article button')).toBeNull()
  expect(host.querySelector('article a[href="#upload"]')).toBeTruthy()
  expect(host.textContent).toContain("Отклонено")
  expect(host.textContent).toContain("Нужно уточнение")
})

it("при смене аккаунта не оставляет на экране старые данные или поздний ответ",async()=>{
  await render()
  let resume!:(result:typeof catalogue)=>void
  api.mockImplementationOnce(()=>new Promise(resolve=>{resume=resolve}))
  await click("Обновить список")
  const second=vi.fn().mockRejectedValueOnce(new RequestError(403,""))
    .mockResolvedValue({items:[],next_cursor:null})
  await render({...session,api:second,accountId:"second"})
  await act(async()=>resume(catalogue))
  expect(host.querySelector("article")).toBeNull()
  expect(host.querySelector("[role=alert]")).toBeTruthy()
  await click("Повторить")
  expect(host.textContent).toContain("Здесь появятся ваши треки")
})
