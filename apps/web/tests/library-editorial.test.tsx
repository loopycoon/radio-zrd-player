import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Cabinet} from "../src/Cabinet"
import {Library,LibraryProvider} from "../src/Library"
import {library,isLibraryRoute} from "../src/libraryApi"
import type {Session} from "../src/api"

const route="#library/editorial"
const track="9bb42e40-72aa-4503-9939-6b7ea71e445f"
const song={track_id:track,title:"Море",artist:"Маяк",track_version_id:"demo-1",duration_seconds:121,
  genre:"Инди",style:"Поп",visible:true,used_ai:false,cover:null,audio_url:"/api/v1/music/audio/demo-1"}
const line={...song,track_id:"other",title:"Волна",track_version_id:"other-1",audio_url:null}
const off={...song,track_id:"hidden",title:"Личная запись",track_version_id:"private",visible:false}

async function mounted(role:string,staff:boolean){
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.spyOn(HTMLMediaElement.prototype,"play").mockResolvedValue(undefined)
  vi.spyOn(HTMLMediaElement.prototype,"pause").mockImplementation(()=>{})
  vi.spyOn(HTMLMediaElement.prototype,"load").mockImplementation(()=>{})
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:approved")
  vi.spyOn(URL,"revokeObjectURL").mockImplementation(()=>{})
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  const audio=vi.fn(async()=>new Blob(["demo"],{type:"audio/mpeg"}))
  const api=vi.fn(async(path:string,method?:string,body?:any)=>{
    if(path==="professional/me")return {active:false,name:null,specialties:[]}
    if(path==="moments/preferences")return {enabled:false}
    if(path===library)return {favorites:[track],playlists:[]}
    if(path===library+"/tracks"&&body.editorial)return {items:body.q?[line]:[song,line,off],next:null}
    if(path===library+"/versions")return [song]
    if(path==="music/editorial"&&method==="POST")return {result:"add",items:[song],revision:1}
    if(path==="radio/access")return
    throw Error(path)
  })
  const session:Session={api,me:{role,city_id:"city"},lab:false,audio}
  try{
    expect(isLibraryRoute(route)).toBe(true)
    await act(async()=>root.render(<LibraryProvider session={session}>
      <Cabinet session={session}/><Library route={route}/>
    </LibraryProvider>))
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,20))})
    expect(!!host.querySelector('a[href="'+route+'"]')).toBe(staff)
    if(!staff){
      expect(host.textContent).not.toContain("★ В топ")
      expect(host.textContent).toContain("нет доступа")
      expect(api.mock.calls.some(([path])=>path===library+"/tracks")).toBe(false)
      return
    }
    expect(api).toHaveBeenCalledWith(library+"/tracks","POST",expect.objectContaining({
      source:"catalog",editorial:true,q:"",offset:0
    }))
    expect(host.textContent).not.toContain("Личная запись")
    expect(host.querySelectorAll(".lib-line")).toHaveLength(2)
    expect(host.querySelectorAll('.lib-line [aria-label="Добавить в плейлист"]')).toHaveLength(2)
    expect(host.querySelector('.lib-line [aria-label="Убрать из избранного"]')).toBeTruthy()
    expect(host.querySelector(".lib-line a")?.getAttribute("href")).toBe("#track/"+track+"/version/demo-1")
    expect(host.querySelectorAll('button[aria-label^="Слушать ·"]')).toHaveLength(1)
    expect(host.textContent).toContain("Прослушивание недоступно")
    expect(audio).not.toHaveBeenCalled()
    const top=[...host.querySelectorAll<HTMLButtonElement>(".lib-line button")].filter(b=>b.textContent==="★ В топ")
    expect(top).toHaveLength(2)
    await act(async()=>top[0].click())
    expect(api).toHaveBeenCalledWith("music/editorial","POST",expect.objectContaining({action:"add",version:"demo-1"}))
    expect(host.textContent).toContain("Добавлено в ТОП-10")
    expect(audio).not.toHaveBeenCalled()
    await act(async()=>host.querySelector<HTMLButtonElement>('[aria-label="Слушать · Море"]')!.click())
    expect(audio).toHaveBeenCalledWith(song.audio_url,expect.any(AbortSignal))
    const field=host.querySelector<HTMLInputElement>('[aria-label="Поиск в фонотеке"]')!
    await act(async()=>{
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(field,"волна")
      field.dispatchEvent(new Event("input",{bubbles:true}))
    })
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,270))})
    expect(api).toHaveBeenCalledWith(library+"/tracks","POST",expect.objectContaining({editorial:true,q:"волна"}))
    expect(host.querySelectorAll(".lib-line")).toHaveLength(1)
    expect(host.querySelector(".lib-line")?.textContent).toContain("Волна")
  }finally{
    await act(async()=>root.unmount())
    host.remove()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
}

it.each(["owner","admin"])("доступ %s к открытой фонотеке, добавлению в топ, поиску и разрешённому аудио",role=>mounted(role,true))
it.each(["moderator","user"])("%s не видит управление и не запрашивает каталог по прямой ссылке",role=>mounted(role,false))
