import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect,it,vi} from "vitest"
import {Library,LibraryProvider,TrackActions,stopLibrary} from "../src/Library"
import {playLibrary} from "../src/LibraryPlayer"
import {FeedCards} from "../src/FeedCards"
import {Portfolio} from "../src/Portfolio"
import {library,sequence,time,shuffled,shareUrl,sharedRoute,isLibraryRoute,pastedRoute} from "../src/libraryApi"
import {RequestError,type Session} from "../src/api"

vi.mock("../src/Moments",()=>({Moments:()=>null}))

const first="9bb42e40-72aa-4503-9939-6b7ea71e445f"
const second="312c4fda-e876-42a4-9100-c6cc8b997253"
const songs=[first,second].map((track_id,i)=>({
  track_id,title:["Море","Ветер"][i],artist:"Маяк",artist_id:first,
  track_version_id:"demo-"+i,audio_url:"/api/v1/music/audio/demo-"+i,duration_seconds:62,
  genre:"Инди",style:"Поп",used_ai:i===1,cover:null
}))
async function mounted(test:(host:HTMLDivElement,session:Session)=>Promise<void>,extra?:(s:Session)=>React.ReactNode) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.spyOn(HTMLMediaElement.prototype,"play").mockResolvedValue(undefined)
  vi.spyOn(HTMLMediaElement.prototype,"pause").mockImplementation(()=>{})
  vi.spyOn(HTMLMediaElement.prototype,"load").mockImplementation(()=>{})
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:fixture")
  vi.spyOn(URL,"revokeObjectURL").mockImplementation(()=>{})
  const favorites=new Set<string>()
  const api=vi.fn(async(path:string,method?:string,data?:any)=>{
    if(path===library)return {favorites:[...favorites],playlists:[{id:first,name:"Вечер",revision:1,count:1,cover:null,duration_seconds:62}]}
    if(path===library+"/versions")return songs.filter(r=>data.versions.includes(r.track_version_id))
    if(path.startsWith("music/works?")){
      const work={id:"w",title:"Море",owner_id:second,status:"confirmed",track_id:first,version:"demo-0",
        comparison_track:second,comparison:"demo-1",playable:true,compare_audio:true,
        details:{description:"Вокал",role:"Вокалист",links:[]}}
      return {items:[work],next:null,showcase:{music:[work],photos:[]}}
    }
    if(path===library+"/tracks")return {items:songs.filter(s=>data.source!=="favorites"||favorites.has(s.track_id)),next:null}
    if(path===library+"/favorites/"+first) {
      if(data.favorite)favorites.add(first)
      else favorites.delete(first)
      return data
    }
    if(path===library+"/playlists/"+first)return {changed:true,revision:2}
    if(path==="radio/access")return
    if(path.startsWith("ratings/"))return {track_version_id:path.split("/")[1],likes:0,dislikes:0,
      can_vote:true,minimum_comment:10,request_id:data?.request_id}
    throw new Error(path)
  })
  const session:Session={api,lab:false,me:{role:"user",city_id:"city"},
    audio:vi.fn(async()=>new Blob(["demo"],{type:"audio/mpeg"}))}
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  try {
    await act(async()=>root.render(<LibraryProvider session={session}>
      {extra?.(session)??<><TrackActions trackId={first}/><TrackActions versionId="demo-0"/><Library/></>}
    </LibraryProvider>))
    await settle()
    await test(host,session)
  }finally{
    await act(async()=>root.unmount())
    vi.restoreAllMocks();vi.unstubAllGlobals();host.remove()
  }
}
function settle(){return act(async()=>{await new Promise(r=>setTimeout(r,15))})}
function click(host:HTMLElement,label:string) {
  const button=[...host.querySelectorAll("button")].find(el=>el.textContent?.trim()===label||el.getAttribute("aria-label")===label)
  if(!button)throw new Error("Missing: "+label)
  return act(async()=>button.click())
}
it("одна отметка для разных карточек и избранного, добавление без предварительной отметки",()=>mounted(async(host,session)=>{
  expect(host.querySelectorAll('[aria-label="Добавить в избранное"]')).toHaveLength(2)
  await click(host,"Добавить в плейлист")
  await act(async()=>host.querySelector<HTMLButtonElement>("dialog .lib-label")!.click())
  expect(session.api).toHaveBeenCalledWith(library+"/playlists/"+first,"PUT",
    {action:"add",tracks:[first],expected_revision:1})
  expect(host.querySelector("dialog")).toBeNull()
  await click(host,"Добавить в избранное")
  await settle()
  expect(host.querySelectorAll('[aria-label="Убрать из избранного"]')).toHaveLength(3)
  expect(host.querySelector(".lib-root")!.textContent).toContain("Море")
  await click(host,"Убрать из избранного")
  await settle()
  expect(host.querySelectorAll('[aria-label="Добавить в избранное"]')).toHaveLength(2)
  expect(host.querySelector(".lib-root")!.textContent).not.toContain("Море")
}))
it("синхронизирует трек из ленты, релиза, портфолио и витрины без подмены ID",()=>mounted(async(host,session)=>{
  expect(host.querySelectorAll(".feed-media .lib-actions")).toHaveLength(2)
  expect(host.querySelectorAll(".wk-play .lib-actions")).toHaveLength(2)
  await click(host.querySelector<HTMLElement>(".feed-media")!,"Добавить в избранное")
  await settle()
  expect(host.querySelectorAll('[aria-label="Убрать из избранного"]')).toHaveLength(4)
  expect(host.querySelectorAll('[aria-label="Добавить в избранное"]')).toHaveLength(1)
  await click(host.querySelector<HTMLElement>(".wk-showcase")!,"Добавить в плейлист")
  await act(async()=>host.querySelector<HTMLButtonElement>("dialog .lib-label")!.click())
  expect(session.api).toHaveBeenCalledWith(library+"/playlists/"+first,"PUT",
    {action:"add",tracks:[first],expected_revision:1})
  await click(host.querySelector<HTMLElement>(".wk-play")!,"Убрать из избранного")
  expect(host.querySelectorAll('[aria-label="Убрать из избранного"]')).toHaveLength(0)
},session=><>
  <FeedCards session={session} items={[
    {kind:"track",id:first,title:"Море",artist:"Маяк",version:"demo-0"},
    {kind:"release",id:second,title:"Альбом",artist:"Маяк",version:"demo-0"},
    {kind:"playlist",id:first,title:"Вечер",artist:"Маяк"}
  ]}/>
  <Portfolio session={session} owner={second}/>
</>))
it("удаление плейлиста только с подтверждением",()=>mounted(async(host,session)=>{
  await click(host,"Плейлисты")
  await act(async()=>host.querySelector<HTMLButtonElement>(".lib-title")!.click())
  await click(host,"Удалить плейлист")
  await click(host,"Отмена")
  expect(session.api).not.toHaveBeenCalledWith(library+"/playlists/"+first,"PUT",expect.anything())
  await click(host,"Удалить плейлист")
  await click(host,"Удалить")
  expect(session.api).toHaveBeenCalledWith(library+"/playlists/"+first,"PUT",{action:"delete",expected_revision:1})
}))
it("проверяет доступ, играет очередь с выбранной позиции, освобождает запись при смене и остановке",()=>mounted(async(host,session)=>{
  await act(async()=>playLibrary({versions:["demo-0","demo-1"]}))
  expect(session.api).toHaveBeenCalledWith("radio/access")
  expect(session.audio).toHaveBeenCalledWith(songs[0].audio_url,expect.anything())
  await act(async()=>{host.querySelector("audio")!.dispatchEvent(new Event("ended"))})
  expect(session.audio).toHaveBeenCalledWith(songs[1].audio_url,expect.anything())
  const requested=vi.mocked(session.api).mock.calls.map(([path])=>path)
  expect(requested).toContain("ratings/demo-0")
  expect(requested).toContain("ratings/demo-1")
  expect(requested).not.toContain("ratings/")
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1)
  await click(host,"Свернуть")
  expect(host.querySelector(".lib-mini")?.textContent).toContain("Ветер")
  await act(async()=>stopLibrary())
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2)
  expect(host.querySelector(".lib-mini")).toBeNull()
}))
it.each(["Без оценки","Лайк · 0"])("при смене трека в очереди сохраняет текст и отправляет %s к первой версии",mode=>mounted(async(host,session)=>{
  await act(async()=>playLibrary({versions:["demo-0","demo-1"]}))
  await click(host,mode)
  const field=host.querySelector<HTMLTextAreaElement>(".vote-fields textarea")!
  const comment="В первой записи отличная басовая партия."
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!.call(field,comment)
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await act(async()=>{host.querySelector("audio")!.dispatchEvent(new Event("ended"))})
  expect(session.audio).toHaveBeenCalledWith(songs[1].audio_url,expect.anything())
  expect(host.querySelector<HTMLTextAreaElement>(".vote-fields textarea")?.value).toBe(comment)
  expect(host.textContent).toContain("Отзыв о предыдущем треке")
  await click(host,"Отправить")
  expect(session.api).toHaveBeenCalledWith("ratings/demo-0","POST",
    expect.objectContaining({comment,value:mode==="Без оценки"?null:1}))
  expect(session.api).not.toHaveBeenCalledWith("ratings/demo-1","POST",expect.anything())
}))
it("при отказе доступа не запрашивает файл",()=>mounted(async(host,session)=>{
  vi.mocked(session.api).mockRejectedValueOnce(new RequestError(403,""))
  await act(async()=>playLibrary({versions:["demo-1"]}))
  expect(session.audio).not.toHaveBeenCalled()
  expect(host.querySelector(".lib-toast")?.textContent).toContain("подписку")
}))
it("загружает все страницы, исключает повторы и запрет воспроизведения",async()=>{
  const api=vi.fn().mockResolvedValueOnce({items:songs,next:2}).mockResolvedValueOnce({
    items:[songs[1],{...songs[0],track_version_id:"x",audio_url:null}],next:null})
  expect(await sequence(api,"favorites")).toEqual(["demo-0","demo-1"])
  expect(shuffled([1,2,3]).sort()).toEqual([1,2,3])
  expect(time(61.8)).toBe("1:02")
})

it("открывает только ссылки RADIO ZRD с безопасной целью, без переноса токена",()=>{
  const shared=shareUrl("playlist",first)
  expect(shared).toBe("https://t.me/radio_zrd_example_bot?startapp=p_"+first)
  expect(pastedRoute(shared)).toBe("#playlist/"+first)
  expect(isLibraryRoute("#playlist/"+first)).toBe(true)
  expect(isLibraryRoute("#playlist/../admin")).toBe(false)
  expect(pastedRoute(shared.replace("t.me","example.org"))).toBeUndefined()
  expect(pastedRoute(shared+"&x=#admin")).toBeUndefined()
  const old=location.href
  try{
    history.replaceState({},"","?tgWebAppStartParam=t_"+first)
    expect(sharedRoute()).toBe("#track/"+first)
  }finally{history.replaceState({},"",old)}
})

it("применяет фильтры к полной последовательности и не запускает треки вне отбора",async()=>{
  const filters={genre:"Инди",style:"Поп",ai:"yes",playable:true,order:"artist",q:"Маяк"}
  const api=vi.fn().mockResolvedValueOnce({items:[songs[1]],next:null})
  expect(await sequence(api,"favorites",undefined,filters)).toEqual(["demo-1"])
  expect(api).toHaveBeenCalledWith(library+"/tracks","POST",expect.objectContaining(filters))
})

it("показывает открытую подборку без прав владельца и сохраняет её на сервере",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  let saved=false
  const path=library+"/playlists/"+first
  const api=vi.fn(async(url:string,method?:string,data?:any)=>{
    if(url===path+"/save"){saved=data.saved;return {saved}}
    if(url===path)return {id:first,mine:false,public:true,saved,name:"Подборка",description:"Дорога",author:"Маяк",revision:1,count:0}
    if(url===library)return {playlists:[],saved:[],sharing:true,favorites:[]}
    return {items:[],next:null}
  })
  const session:Session={api,lab:false,me:{role:"user",city_id:"city"}}
  try{
    await act(async()=>root.render(<LibraryProvider session={session}><Library route={"#playlist/"+first}/></LibraryProvider>))
    expect(host.textContent).toContain("Дорога")
    expect(host.querySelector('[aria-label="Изменить плейлист"]')).toBeNull()
    expect(host.textContent).not.toContain("Добавить треки")
    await click(host,"Сохранить плейлист")
    expect(api).toHaveBeenCalledWith(path+"/save","PUT",{saved:true})
    expect(host.textContent).toContain("Убрать из сохранённых")
  }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals()}
})
