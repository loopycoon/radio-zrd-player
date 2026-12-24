import {act} from "react"
import {createRoot,type Root} from "react-dom/client"
import {afterEach,beforeEach,it,expect,vi} from "vitest"
import {FirstCard} from "../src/FirstCard"
import {App} from "../src/App"
import type {Session} from "../src/api"

const me={role:"user",city_id:"city",group_beta:true,profile_ready:false}
const listener={name:"Саша",telegram:{first_name:"Саша",username:"musician"},city:"Ижевск",
  avatar:null,display_name:"",links:[],discoverable:true,public_username:false,
  public_city:false,public_photo:false,public_links:false,public_name:false}
let host:HTMLDivElement,root:Root
const finish=vi.fn()
const call=vi.fn()
const session={me,api:call,accountId:"one",lab:false} as unknown as Session

beforeEach(()=>{
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  finish.mockReset()
  call.mockReset().mockImplementation(async(path:string,method?:string,body?:any)=>{
    if(path==="me")return {...me,profile_ready:true}
    if(path==="community/listener")return listener
    if(path==="professional/catalog")return {items:[["Артист"],["Вокалист","singer"],["Звукорежиссёр"],["Диджей"]]}
    if(path==="music/me/page")return {form:{name:"Север",genres:[]},revision:0,published:method==="PUT"&&body.action==="publish"}
    if(path==="uploads/options")return {genres:[]}
    throw Error(path)
  })
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  window.history.replaceState(null,"","/")
  vi.unstubAllGlobals()
})
const mount=()=>act(async()=>root.render(<FirstCard session={session} finish={finish} back={()=>{}}/>))
async function click(title:string) {
  const btn=[...host.querySelectorAll("button")].find(el=>el.textContent?.trim().startsWith(title))
  if (!btn) throw Error("Missing "+title)
  await act(async()=>btn.click())
}
it("сохраняет слушателя по подтверждению, запрашивает доступ повторно и не передаёт права",async()=>{
  await mount()
  expect(host.textContent).toContain("Саша")
  expect(host.textContent).not.toMatch(/дидже/i)
  await click("Слушатель")
  expect(finish).not.toHaveBeenCalled()
  await click("Сохранить и слушать")
  const [,,body]=call.mock.calls.find(([p,m])=>p==="community/listener"&&m==="PUT")!
  expect(body.public_name).toBe(false)
  expect(body).not.toHaveProperty("role")
  expect(finish).toHaveBeenCalledWith({...me,profile_ready:true})
})
it("создаёт отдельные карточки в одном аккаунте и сохраняет только по подтверждению",async()=>{
  await mount()
  await click("Вокалист")
  await click("Звукорежиссёр")
  await click("Заполнить карточку")
  expect(host.textContent).toContain("ШАГ 3 ИЗ 3")
  await click("Музыка")
  expect(host.querySelectorAll("fieldset.zr-specialty")).toHaveLength(2)
  expect(host.textContent).toContain("Голос и диапазон")
  expect(host.textContent).toContain("Оборудование и программы")
  await click("Ссылки")
  await click("Опубликовать")
  const [,,payload]=call.mock.calls.find(([path,m])=>path==="music/me/page"&&m==="PUT")!
  expect(payload.form.specialty_cards).toEqual([{specialty:"Вокалист"},{specialty:"Звукорежиссёр"}])
  expect(finish).toHaveBeenCalledOnce()
})
it("разрешает сольному артисту оставить видимое поле названия коллектива пустым",async()=>{
  await mount()
  await click("Артист")
  await click("Заполнить карточку")
  const collective=[...host.querySelectorAll("label")].find(el=>el.textContent==="Название коллектива")!.querySelector("input")!
  expect(collective.matches('.ap-sheet input[type="text"]')).toBe(true)
  expect(collective.maxLength).toBe(160)
  expect(collective.value).toBe("")
  expect(collective.required).toBe(false)
  await click("Далее")
  expect(host.querySelector("fieldset.zr-specialty legend")?.textContent).toBe("Артист")
  await click("Ссылки")
  await click("Опубликовать")
  expect(finish).toHaveBeenCalledOnce()
})
it("после сохранения черновика предлагает его продолжить и сохраняет выбор специальностей",async()=>{
  const original=call.getMockImplementation()!
  let draft:any
  call.mockImplementation(async(path:string,method?:string,body?:any)=>{
    if(path!=="music/me/page")return original(path,method,body)
    if(method==="PUT")draft=body.form
    return {form:draft??{name:"Север"},revision:draft?1:0,has_draft:!!draft,published:false}
  })
  await mount()
  await click("Вокалист")
  await click("Заполнить карточку")
  await click("В черновик")
  expect(finish).not.toHaveBeenCalled()
  expect(host.textContent).toContain("Уже в анкете — Вокалист")
  await click("Продолжить черновик")
  await click("Музыка")
  expect(host.querySelector("fieldset.zr-specialty legend")?.textContent).toBe("Вокалист")
})
it("сначала запрашивает город даже у участника беты с прямой ссылкой на загрузку",async()=>{
  window.history.replaceState(null,"","/closed/#upload")
  vi.stubGlobal("Telegram",{WebApp:{initData:"launch",ready:vi.fn(),expand:vi.fn()}})
  const fetcher=vi.fn(async(url:string)=>{
    if(url==="/lab/launch")return new Response(null,{status:404})
    if(url.endsWith("/auth/telegram"))return Response.json({me:{...me,city_id:null},account_id:"one",access_token:"session"})
    if(url.includes("/cities?"))return Response.json({items:[{id:"city",canonical_name:"Ижевск",region_name:"Удмуртия"}]})
    if(url.endsWith("/me"))return Response.json(me)
    return Response.json(await call(url.replace("/api/v1/","")))
  })
  vi.stubGlobal("fetch",fetcher)
  await act(async()=>root.render(<App/>))
  expect(host.textContent).toContain("Ваш город")
  expect(host.textContent).not.toContain("Кто вы в музыке?")
  await act(async()=>{await new Promise(resolve=>setTimeout(resolve,260))})
  await click("Ижевск")
  await click("Сохранить город")
  expect(host.textContent).toContain("Кто вы в музыке?")
  expect(fetcher.mock.calls.some(([url])=>/\/(radio|uploads)\//.test(url))).toBe(false)
})
it("прямая ссылка на эфир не пропускает обязательную карточку после города",async()=>{
  window.history.replaceState(null,"","/closed/#radio")
  vi.stubGlobal("Telegram",{WebApp:{initData:"launch",ready:vi.fn(),expand:vi.fn()}})
  const fetcher=vi.fn(async(url:string)=>{
    if(url==="/lab/launch") return new Response(null,{status:404})
    if(url.endsWith("/auth/telegram"))return Response.json({me,account_id:"one",access_token:"session"})
    return Response.json(await call(url.replace("/api/v1/","")))
  })
  vi.stubGlobal("fetch",fetcher)
  await act(async()=>root.render(<App/>))
  expect(host.textContent).toContain("Кто вы в музыке?")
  expect(host.querySelector(".radio-test, .zr-tabs")).toBeNull()
  expect(fetcher.mock.calls.some(([url])=>url.includes("/radio/"))).toBe(false)
})

it("после сохранения первой анкеты сразу открывает общий эфир и ждёт нажатия",async()=>{
  window.history.replaceState(null,"","/closed/")
  vi.stubGlobal("Telegram",{WebApp:{initData:"launch",ready:vi.fn(),expand:vi.fn()}})
  const audio=vi.fn()
  vi.stubGlobal("Audio",audio)
  let saved=false
  const reads:string[]=[]
  vi.stubGlobal("fetch",async(url:string,options:RequestInit)=>{
    if(url.endsWith("/auth/telegram"))return Response.json({me,account_id:"one",access_token:"session"})
    const path=url.replace("/api/v1/","")
    if(path==="community/listener"&&options.method==="PUT")saved=true
    if(path==="me")return Response.json({...me,profile_ready:saved})
    if(path.startsWith("radio/")){
      reads.push(path)
      return Response.json({active:path==="radio/first",ready:false,eligible:0})
    }
    if(path==="community/listener")return Response.json(listener)
    if(path==="professional/catalog")return Response.json({items:[["Вокалист"]]})
    return Response.json({items:[]})
  })
  await act(async()=>root.render(<App/>))
  await click("Слушатель")
  expect(reads).toEqual([])
  await click("Сохранить и слушать")
  expect(saved).toBe(true)
  expect(reads).toContain("radio/first")
  expect(host.querySelector(".zr-stations .lab-stations button")?.textContent).toBe("Общий эфир")
  expect(host.querySelectorAll(".zr-tabs a")).toHaveLength(5)
  expect(audio).not.toHaveBeenCalled()
})
