import {act} from "react"
import {createRoot,type Root} from "react-dom/client"
import {afterEach,beforeEach,it,expect,vi} from "vitest"
import {App} from "../src/App"
import type {City} from "../src/api"

const city={id:"home",canonical_name:"Ижевск",region_name:"Удмуртия"}
const namesakes=[
  {id:"west",canonical_name:"Киров",region_name:"Калужская область"},
  {id:"east",canonical_name:"Киров",region_name:"Кировская область"}
]
let root:Root,host:HTMLDivElement,home:City|null
const search=vi.fn(),save=vi.fn()
const submit="Сохранить город",manual="Ввести вручную"
const button=(label:string)=>Array.from(host.querySelectorAll("button")).find(b=>b.textContent?.trim()===label)
const click=(label:string)=>act(async()=>button(label)!.click())
const delay=()=>act(async()=>vi.advanceTimersByTimeAsync(205))
const input=(i:number)=>host.querySelectorAll<HTMLInputElement>(".picker input")[i]
async function type(i:number,value:string){
  await act(async()=>{
    const field=input(i)
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(field,value)
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
}
async function start(hash=""){
  window.history.replaceState(null,"","/closed/"+hash)
  root=createRoot(host)
  await act(async()=>root.render(<App/>))
  await delay()
}
beforeEach(()=>{
  vi.useFakeTimers()
  host=document.createElement("div")
  document.body.append(host)
  home=null
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("Telegram",{WebApp:{initData:"launch",ready:vi.fn(),expand:vi.fn()}})
  search.mockReset().mockImplementation(()=>Response.json({items:[city],manual_allowed:true}))
  save.mockReset().mockImplementation((path:string,method:string,data:any)=>{
    home=method==="PATCH"?namesakes.find(c=>c.id===data.city_id)??city:
      {id:"custom",canonical_name:data.city,region_name:data.region}
    return Response.json({role:"user",city_id:home.id})
  })
  vi.stubGlobal("fetch",vi.fn(async(url:string,options:RequestInit)=>{
    const path=url.replace("/api/v1/","")
    if(path==="auth/telegram")return Response.json({account_id:"one",access_token:"session",
      me:{role:"user",city_id:home?.id??null,profile_ready:!!home,group_beta:true}})
    if(path.startsWith("cities?"))return search(new URLSearchParams(path.split("?")[1]))
    if(path==="cities/manual"||path==="me"&&options.method==="PATCH")
      return save(path,options.method,JSON.parse(String(options.body)))
    if(path==="professional/me")return Response.json({active:false})
    if(path==="community/listener")return Response.json({name:"Саша",telegram:{first_name:"Саша"},city:home?.canonical_name,links:[]})
    if(path==="music/me/page")return Response.json({form:{}})
    return Response.json({items:[]})
  }))
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  window.history.replaceState(null,"","/")
  vi.unstubAllGlobals()
  vi.useRealTimers()
})
it("при одной подсказке разрешает ручной ввод и сохраняет его после отказа и возврата к списку",async()=>{
  save.mockResolvedValueOnce(Response.json({error:{code:"unavailable"}},{status:503}))
  await start()
  expect(host.querySelector(".place em")?.textContent).toBe("Удмуртия")
  await act(async()=>host.querySelector<HTMLButtonElement>(".place")!.click())
  await click(manual)
  expect(button(submit)?.disabled).toBe(true)
  await type(1,"  Вязовое  ")
  await type(2,"Белгородская область")
  await click(submit)
  expect(host.querySelector('[role="alert"]')).not.toBeNull()
  expect(input(1).value).toBe("  Вязовое  ")
  expect(input(2).value).toBe("Белгородская область")
  expect(button(submit)?.disabled).toBe(false)
  await click("Вернуться к списку")
  expect(host.querySelector(".place")).not.toBeNull()
  await click(manual)
  await click(submit)
  expect(save).toHaveBeenCalledTimes(2)
  expect(save).toHaveBeenLastCalledWith("cities/manual","POST",{city:"Вязовое",region:"Белгородская область"})
  expect(host.textContent).toContain("Кто вы в музыке?")
  await act(async()=>root.unmount())
  await start("#people")
  expect(host.querySelector(".picker")).toBeNull()
  expect(host.querySelector<HTMLInputElement>('[aria-label="Город"]')?.value).toBe("Вязовое")
})
it("при смене города отличает одноимённые пункты и повторяет PATCH без сброса выбора",async()=>{
  home=city
  search.mockImplementation(()=>Response.json({items:namesakes,manual_allowed:true}))
  save.mockRejectedValueOnce(new TypeError("offline"))
  await start("#city")
  await type(0,"Киров")
  await delay()
  expect(search.mock.calls.at(-1)?.[0].get("q")).toBe("Киров")
  expect(button(manual)).toBeDefined()
  expect(Array.from(host.querySelectorAll(".place em"),n=>n.textContent)).toEqual(namesakes.map(n=>n.region_name))
  await act(async()=>host.querySelectorAll<HTMLButtonElement>(".place")[1].click())
  await click(submit)
  expect(host.textContent).toContain("Нет связи")
  await click(submit)
  expect(save).toHaveBeenLastCalledWith("me","PATCH",{city_id:"east"})
  expect(home?.id).toBe("east")
  expect(location.hash).toBe("#cabinet")
})
it("различает отказ загрузки и пустой ответ, оставляет ручной ввод и учитывает явный запрет",async()=>{
  search.mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({items:[],manual_allowed:true}))
    .mockResolvedValueOnce(Response.json({items:[city],manual_allowed:false}))
  await start()
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("загрузить")
  expect(host.textContent).not.toContain("Ничего не найдено")
  await click(manual)
  await type(1,"Дубки")
  await click("Вернуться к списку")
  await click("Повторить поиск")
  await delay()
  expect(host.textContent).toContain("Справочник пока пуст")
  expect(host.querySelector('[role="alert"]')).toBeNull()
  expect(button(manual)).toBeDefined()
  await type(0,"Ижевск")
  await delay()
  expect(button(manual)).toBeUndefined()
})
it("не выдаёт устаревшие подсказки, отличает ввод без совпадений и объясняет неоднозначность",async()=>{
  let finish!:(r:Response)=>void
  search.mockImplementationOnce(()=>new Promise<Response>(resolve=>finish=resolve))
    .mockResolvedValueOnce(Response.json({items:[],manual_allowed:true}))
  save.mockResolvedValueOnce(Response.json({error:{code:"ambiguous_city"}},{status:422}))
  await start()
  await type(0,"Лесное")
  await delay()
  await act(async()=>finish(Response.json({items:[city]})))
  expect(host.textContent).toContain("Ничего не найдено")
  expect(host.querySelector(".place")).toBeNull()
  await click(manual)
  await type(1,"Лесное")
  await type(2,"Тверская область")
  await click(submit)
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("несколько")
  expect(input(2).value).toBe("Тверская область")
})
it("показывает источник из ответа, повторяет сбой следующей страницы и не дублирует подсказки",async()=>{
  const ref={gar_release:"2026-12-08",manual_allowed:true}
  search.mockResolvedValueOnce(Response.json({...ref,items:[city],next_cursor:"next"}))
    .mockRejectedValueOnce(new TypeError("offline"))
    .mockResolvedValueOnce(Response.json({...ref,items:[city,...namesakes]}))
  await start()
  const source=host.querySelector<HTMLAnchorElement>(".picker a")
  expect(source?.href).toBe("https://www.nalog.gov.ru/opendata/7707329152-fias/")
  expect(source?.rel).toContain("noreferrer")
  expect(host.textContent).toContain("ГАР ФНС России от 08.12.2026")
  await click("Показать ещё")
  await delay()
  expect(host.querySelector(".place")).not.toBeNull()
  await click("Повторить поиск")
  await delay()
  expect(search.mock.calls.at(-1)?.[0].get("cursor")).toBe("next")
  expect(host.querySelectorAll(".place")).toHaveLength(3)
})
it("в Людях Enter не выбирает первого тёзку, выбор региона не меняет сохранённый город",async()=>{
  home=city
  search.mockResolvedValueOnce(Response.json({items:namesakes,gar_release:"2026-12-08"}))
  await start("#people")
  const field=host.querySelector<HTMLInputElement>('[aria-label="Город"]')!
  expect(field.value).toBe("Ижевск")
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(field,"Киров")
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await delay()
  expect(host.querySelector(".people-cities")?.textContent).toContain("ГАР ФНС России от 08.12.2026")
  await act(async()=>{field.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true}))})
  const options=host.querySelectorAll<HTMLButtonElement>(".people-cities button")
  expect(options).toHaveLength(2)
  await act(async()=>options[1].click())
  expect(vi.mocked(fetch).mock.calls.some(([path])=>String(path).endsWith("community/people?city_id=east"))).toBe(true)
  expect(save).not.toHaveBeenCalled()
  await click("Мой город")
  expect(field.value).toBe("Ижевск")
})
it("не выдаёт две записи при повторном нажатии во время сохранения",async()=>{
  let finish!:(r:Response)=>void
  save.mockImplementationOnce(()=>new Promise<Response>(resolve=>finish=resolve))
  await start()
  expect(host.querySelector(".picker a")).toBeNull()
  await click(manual)
  await type(1,"Посёлок")
  await type(2,"Регион")
  const buttonSave=button(submit)!
  await act(async()=>{buttonSave.click();buttonSave.click()})
  expect(save).toHaveBeenCalledTimes(1)
  expect(input(2).disabled).toBe(true)
  await act(async()=>finish(Response.json({role:"user",city_id:"custom"})))
  expect(host.querySelector(".picker")).toBeNull()
})
