import {act} from "react"
import {createRoot} from "react-dom/client"
import {it,expect,vi} from "vitest"
import {ArtistOrder,reordered} from "../src/ArtistOrder"
import {Music} from "../src/Music"
import type {Session} from "../src/api"

const id="312c4fda-e876-42a4-9100-c6cc8b997253"
const tracks=[{title:"А",id:"a",visible:true,pinned:false},{title:"Б",id:"b",visible:false,pinned:false}]
const links=["https://music.yandex.ru/album/1","https://music.youtube.com/watch?v=demo",
  "https://vk.com/music/album/1","https://www.youtube.com/watch?v=demo"]
async function mount(order:boolean,test:(host:HTMLElement,session:Session,saved:()=>void)=>Promise<void>) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const saved=vi.fn()
  const api=vi.fn(async(path:string,method?:string)=>{
    if(path==="professional/me")return {active:true,name:"Север",specialties:["Композитор"]}
    if(method==="PUT")return {saved:true}
    if(path.endsWith("/order/demos"))return {items:tracks,revision:"1"}
    if(path.endsWith("/tracks"))return {items:[{title:"А",position:1,duration_seconds:71},{title:"Б",position:2,duration_seconds:73}]}
    return {mine:true,tracklists:true,manual_order:true,demos:[],releases:[
      {title:"Диск",kind:"lp",genre:"Поп",style:"Инди",genres:["Рок"],release_date:"2025-01-01",
        id,description:"Запись",links,visible:true}]}
  })
  const session:Session={api,me:{role:"user",city_id:"city"},lab:false}
  try{
    await act(async()=>root.render(order?<ArtistOrder session={session} category="demos" saved={saved}/>:<Music session={session}/>))
    await test(host,session,saved)
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals();vi.restoreAllMocks()}
}
function click(host:HTMLElement,label:string) {
  const b=[...host.querySelectorAll("button")].find(el=>el.textContent?.trim()===label&&!el.disabled)
  if(!b)throw new Error(label)
  return act(async()=>b.click())
}
it("отменяет локальную перестановку и сохраняет явное подтверждение",()=>mount(true,async(host,session,saved)=>{
  await click(host,"Изменить порядок")
  await click(host,"Ниже")
  expect(host.querySelector(".ao-order-list li")?.textContent).toContain("Б")
  await click(host,"Отмена")
  expect(saved).not.toHaveBeenCalled()
  await click(host,"Изменить порядок")
  expect(host.querySelector(".ao-order-list li")?.textContent).toContain("А")
  await click(host,"Выше")
  await click(host,"Сохранить")
  expect(session.api).toHaveBeenCalledWith("music/me/order/demos","PUT",{positions:[1,0],expected:"1"})
  expect(saved).toHaveBeenCalledOnce()
}))
it("фильтрует LP и не теряет описание, жанры и ссылки после редактирования",()=>mount(false,async(host,session)=>{
  await click(host,"LP")
  expect(session.api).toHaveBeenCalledWith("music/me?category=releases&order=desc&format=lp")
  await click(host,"Список композиций")
  expect(host.textContent).toContain("2:24")
  await click(host,"Изменить")
  await click(host,"Сохранить релиз")
  expect(session.api).toHaveBeenCalledWith("music/releases/"+id,"PUT",
    expect.objectContaining({kind:"lp",description:"Запись",genres:["Рок"],links}))
}))
it("перенос не мутирует исходные элементы и безопасен на границах",()=>{
  const before=[1,2,3,4]
  expect(reordered(before,0,3)).toEqual([2,3,4,1])
  expect(reordered(before,2,-1)).toBe(before)
  expect(before).toEqual([1,2,3,4])
})
