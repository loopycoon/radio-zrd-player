import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Community } from "../src/Community"
import type { Session } from "../src/api"
import {communityRoute} from "../src/Navigation"
import {shareUrl,pastedRoute} from "../src/libraryApi"

it("каталог разделяет слушателей и артистов, открывает контакты только по запросу и сбрасывает поиск", async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.appendChild(host)
  const root = createRoot(host)
  const person = {id:"d".repeat(64),kind:"listener",name:"Облако",genres:[],styles:[],skills:[],formats:[]}
  const api = vi.fn(async(path:string)=>{
    if (path==="community/listeners/"+person.id) return {...person,links:[{label:"Сайт",url:"https://example.org/"}]}
    return path.includes("kind=artist") || path.includes("kind=specialist") ? {total:0,items:[],next:null} : {total:1,items:[person],next:null}
  })
  const session={api,me:{role:"user",city_id:"city"},lab:false} as unknown as Session
  const click=(label:string)=>act(async()=>{
    const button=[...host.querySelectorAll("button")].find(n=>n.textContent===label)
    expect(button).toBeDefined()
    button!.click()
  })
  try {
    await act(async()=>root.render(<Community session={session} section="people"/>))
    expect(host.textContent).not.toContain("Подписаться на артиста")
    await click("Все города")
    await click("Артисты")
    expect(host.textContent).toContain("Найдено · 0")
    expect(host.textContent).toContain("не найдены")
    await click("Специалисты")
    expect(api).toHaveBeenLastCalledWith("community/people?kind=specialist")
    await click("Все")
    expect(host.textContent).not.toContain("Сайт")
    const route="#people/"+person.id
    expect(communityRoute(route)).toBe("people")
    expect(pastedRoute(shareUrl("listener",person.id))).toBe(route)
    expect(shareUrl("listener","user-id")).toBe("")
    expect(host.querySelector("article h2 a")?.getAttribute("href")).toBe(route)
    expect(host.querySelector("article > a")?.getAttribute("href")).toBe(route)
    await act(async()=>root.render(<Community session={session} section="people" route={route}/>))
    expect(host.querySelector(".people-view a")?.getAttribute("href")).toBe("https://example.org/")
    await click("К каталогу")
    await act(async()=>root.render(<Community session={session} section="people"/>))
    await click("Все города")
    expect(host.querySelector(".people-view")).toBeNull()
    host.querySelector<HTMLInputElement>('input[name="completed"]')!.value="3"
    await click("Специалисты")
    expect(api).toHaveBeenLastCalledWith("community/people?kind=specialist&completed=3")
    await click("Все")
    await click("Сбросить")
    expect(api).toHaveBeenLastCalledWith("community/people")
  } finally {await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
})

it("открывает Ижевск без имени, сужает до вокалистов, запускает единую очередь и помнит выбор",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.appendChild(host)
  const root=createRoot(host)
  const city="de6bd424-36dd-4ce4-af72-b64666923f45"
  const artist={id:"35bc8be0-082a-46e5-8037-9af409163831",kind:"artist",name:"Нота",
    specialties:["Вокалист"],genres:[],styles:[],skills:[],formats:[],track_count:6,
    tracks:["Один","Два","Три"].map((title,n)=>({title,track_id:"t"+n,track_version_id:"v"+n}))}
  const api=vi.fn(async(path:string)=>{
    if(path==="community/listener")return {city:"Ижевск"}
    if(path==="professional/catalog")return {items:[["Вокалист","singer"]]}
    if(path.startsWith("cities?"))return {items:[{canonical_name:"Казань",region_name:"Татарстан",id:"other"}]}
    if(path.startsWith("community/people")){
      const params=new URLSearchParams(path.split("?")[1])
      return {items:[artist],total:params.has("profession")?1:2,next:null}
    }
  })
  const session={api,me:{role:"user",city_id:city},lab:false} as unknown as Session
  const started=vi.fn()
  window.addEventListener("zrd-play-tracks",started)
  const click=(label:string)=>act(async()=>{
    const node=[...host.querySelectorAll("button")].find(item=>item.textContent===label)
    expect(node).toBeDefined()
    node!.click()
  })
  try{
    const directory=<Community session={session} section="people" route="#people"/>
    await act(async()=>root.render(directory))
    expect(host.querySelector<HTMLInputElement>('[aria-label="Город"]')?.value).toBe("Ижевск")
    expect(host.textContent).toContain("Найдено · 2")
    expect(api).toHaveBeenCalledWith("community/people?city_id="+city)
    await click("Вокалист")
    const route="community/people?"+new URLSearchParams({city_id:city,profession:"Вокалист"})
    expect(api).toHaveBeenCalledWith(route)
    expect(host.textContent).toContain("Найдено · 1")
    expect(host.textContent).toContain("Все треки · 6")
    expect(host.querySelectorAll(".people-track")).toHaveLength(3)
    expect(started).not.toHaveBeenCalled()
    await act(async()=>host.querySelector<HTMLButtonElement>('[aria-label="Слушать · Два"]')!.click())
    expect(started).toHaveBeenCalledTimes(1)
    expect(started.mock.calls[0][0].detail).toEqual({versions:["v0","v1","v2"],start:"v1",mini:true,fromRadio:true})
    const link=host.querySelector<HTMLAnchorElement>("article h2 a")!
    link.addEventListener("click",event=>event.preventDefault())
    await act(async()=>link.click())
    await act(async()=>root.render(null))
    api.mockClear()
    await act(async()=>root.render(directory))
    expect(api).toHaveBeenCalledWith(route)
    expect(host.querySelector<HTMLInputElement>('[name=profession]')?.value).toBe("Вокалист")
    await click("Все города")
    expect(api).toHaveBeenCalledWith("community/people?"+new URLSearchParams({profession:"Вокалист"}))
    await click("Мой город")
    await act(async()=>host.querySelector<HTMLButtonElement>('[aria-label="Подсказки городов"]')!.click())
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,240))})
    await act(async()=>host.querySelector<HTMLButtonElement>(".people-cities button")!.click())
    expect(api).toHaveBeenCalledWith("community/people?"+new URLSearchParams({city_id:"other",profession:"Вокалист"}))
    expect(session.me.city_id).toBe(city)
    expect(started).toHaveBeenCalledTimes(1)
    expect(host.querySelector("audio")).toBeNull()
    await click("Сбросить")
    expect(api).toHaveBeenCalledWith("community/people")
    expect(host.querySelector<HTMLInputElement>('[name=profession]')?.value).toBe("")
  }finally{
    window.removeEventListener("zrd-play-tracks",started)
    await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()
  }
})

it("показывает только разрешённые поля и инициалы без знаков и эмодзи",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.appendChild(host)
  const root=createRoot(host)
  const handle="b".repeat(64)
  const person={id:handle,name:"Валерия / 🎵VALERII🎵",availability:"closed",
    reputation:6,followers:2,subscriptions:3,comments:0,posts:1,
    interests:{visible:true,music:"Фолк",genres:"Инди",styles:"Лоу-фай",bio:"Ищу новые песни"}}
  const api=vi.fn(async(path:string)=>path.startsWith("community/listeners/")?person:{items:[]})
  const session={api,me:{role:"user",city_id:"city"}} as unknown as Session
  try{
    await act(async()=>root.render(<Community session={session} section="people" route={"#people/"+handle}/>))
    expect(host.querySelector(".ap-face")?.textContent).toBe("ВV")
    expect(host.textContent).toContain("Ищу новые песни")
    expect(host.textContent).toContain("Лоу-фай")
    expect(host.textContent).toContain("Подписчики2")
    expect(host.textContent).toContain("Поделиться")
    expect(host.textContent).not.toContain("Написать")
    expect(host.textContent).not.toContain("Пригласить")
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
})
