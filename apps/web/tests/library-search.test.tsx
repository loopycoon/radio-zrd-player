import {act} from "react"
import {createRoot} from "react-dom/client"
import {afterEach,expect,it,vi} from "vitest"
import {Library, LibraryProvider} from "../src/Library"
import {isLibraryRoute,library} from "../src/libraryApi"
import {playLibrary} from "../src/LibraryPlayer"
import {RequestError,type Session} from "../src/api"

vi.mock("../src/Moments",()=>({Moments:()=>null}))
let clean:(()=>Promise<void>)|undefined
afterEach(async()=>{await clean?.();vi.restoreAllMocks();vi.unstubAllGlobals()})
const id="89d37ed3-8bb8-464d-85a6-655f3a46f350"
const later="83146fb5-a50a-41a8-abfd-4834077554d1"
const song={track_id:id,artist_id:later,track_version_id:"demo-1",title:"Сосны",artist:"Север",
  genre:"Панк",style:"Рок",bpm:95,used_ai:false,album:"Высота",description:"Утро в горах",
  category:"release",release_year:"2025",duration_seconds:100,cover:null,instrumental:false,
  audio_url:"/api/v1/music/audio/demo-1"}
const next={...song,track_id:later,title:"Шум",track_version_id:"demo-2",audio_url:"/api/v1/music/audio/demo-2"}
const list={id,name:"Осенний лес",description:"Полевые записи",public:true,mine:false,
  count:2,cover:null,revision:3,duration_seconds:220,author:"Квартет"}
const delay=()=>act(async()=>{await new Promise(resolve=>setTimeout(resolve,16))})
async function render(route="#library/search",reject=false) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.spyOn(HTMLMediaElement.prototype,"play").mockResolvedValue(undefined)
  vi.spyOn(HTMLMediaElement.prototype,"pause").mockImplementation(()=>{})
  vi.spyOn(HTMLMediaElement.prototype,"load").mockImplementation(()=>{})
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:offline")
  vi.spyOn(URL,"revokeObjectURL").mockImplementation(()=>{})
  const api=vi.fn(async(path:string,method?:string,body?:any)=>{
    if(path===library)return {sharing:true,favorites:[],playlists:[],saved:[]}
    if(path===library+"/preferences")return method==="PUT"?{saved:true}:{saving:true,genres:["Панк","Рок"],
      styles:["Инди","Поп"],filters:{station:"release",instrumental:false},keys:["Am","G"]}
    if(path===library+"/tracks")return body.offset?{items:[next],next:null}:{items:[song],next:64}
    if(path===library+"/versions")return [song,next].filter(r=>body.versions.includes(r.track_version_id))
    if(path===library+"/community?offset=0")return {items:[list],next:null}
    if(path==="history/listens")return {items:[],next:null}
    if(path==="radio/access"){
      if(reject)throw new RequestError(403,"")
      return
    }
    return {}
  })
  const audio=vi.fn(async()=>new Blob(["demo"],{type:"audio/mpeg"}))
  const session:Session={api:api as Session["api"],me:{city_id:"town",role:"user"},lab:false,audio}
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  clean=async()=>{await act(async()=>root.unmount());host.remove()}
  await act(async()=>root.render(<LibraryProvider session={session}><Library route={route}/></LibraryProvider>))
  await delay()
  const button=(name:string)=>{
    const node=[...host.querySelectorAll("button")].find(b=>b.textContent?.trim()===name||b.getAttribute("aria-label")===name)
    if(!node)throw new Error(name)
    return node
  }
  const click=(name:string)=>act(async()=>button(name).click())
  const write=(input:HTMLInputElement,value:string)=>act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(input,value)
    input.dispatchEvent(new Event("input",{bubbles:true}))
  })
  return {host,api,button,click,write,audio}
}

it("восстанавливает параметры, применяет несколько жанров и сохраняет поиск с вокалом",async()=>{
  const {host,api,click,write}=await render()
  expect(isLibraryRoute("#library/search")).toBe(true)
  expect(host.textContent).toContain("Высота")
  expect(host.textContent).toContain("С вокалом")
  expect(host.querySelector('a[href="#track/'+id+'/version/demo-1"]')).toBeTruthy()
  expect(api).toHaveBeenCalledWith(library+"/tracks","POST",expect.objectContaining({source:"catalog",
    station:"release",instrumental:false}))
  await click("Фильтры")
  const genres=host.querySelector<HTMLInputElement>('[data-card-field="genres"]')!
  await write(genres,"Панк")
  await click("Добавить")
  await write(genres,"Рок")
  await write(host.querySelector<HTMLInputElement>('[data-card-field="styles"]')!,"Инди")
  const [min,max]=host.querySelectorAll<HTMLInputElement>('input[type="number"]')
  await write(min,"90")
  await write(max,"80")
  expect(host.querySelector('dialog [role="alert"]')?.textContent).toContain("BPM")
  await write(max,"100")
  await click("Применить")
  await delay()
  await click("Сохранить предпочтения")
  expect(api).toHaveBeenCalledWith(library+"/preferences","PUT",expect.objectContaining({
    genres:["Панк","Рок"],styles:["Инди"],minimum:90,maximum:100,instrumental:false}))
  await click("Сбросить фильтры")
  await delay()
  expect(host.querySelector(".lib-applied")).toBeNull()
})

it("последовательное прослушивание выдачи использует фильтры на всех страницах",async()=>{
  const {api,click,audio,host}=await render()
  await click("Слушать результаты")
  expect(api).toHaveBeenCalledWith(library+"/tracks","POST",expect.objectContaining({source:"catalog",
    offset:64,station:"release",instrumental:false}))
  expect(audio).toHaveBeenCalledWith(song.audio_url,expect.anything())
  await act(async()=>{host.querySelector("audio")!.dispatchEvent(new Event("ended"))})
  expect(audio).toHaveBeenCalledWith(next.audio_url,expect.anything())
  expect(api.mock.calls.some(([path])=>path==="radio/selection")).toBe(false)
})

it("просмотр сообщества, история и создание через раздел Добавить",async()=>{
  const {host,click,api}=await render("#library/create")
  expect(isLibraryRoute("#library/create")).toBe(true)
  expect(host.querySelector("dialog")?.textContent).toContain("Создать плейлист")
  await click("Отмена")
  await click("Сообщество")
  expect(host.querySelector('a[href="#playlist/'+id+'"]')?.textContent).toContain("Осенний лес")
  await click("История")
  expect(api).toHaveBeenCalledWith("history/listens")
  expect(host.textContent).toContain("История прослушиваний")
})

it("пропускает отозванное в очереди только с повторной проверкой членства",async()=>{
  const {audio,host,api}=await render()
  await act(async()=>playLibrary({versions:["gone","demo-1"]}))
  expect(api.mock.calls.filter(([path])=>path==="radio/access")).toHaveLength(2)
  expect(audio).toHaveBeenCalledTimes(1)
  expect(audio).toHaveBeenCalledWith(song.audio_url,expect.anything())
  expect(host.textContent).toContain("Переходим к следующему треку")
})

it("отказ проверки доступа останавливает всю очередь",async()=>{
  const {audio,api}=await render("#library/search",true)
  await act(async()=>playLibrary({versions:["gone","demo-1"]}))
  expect(audio).not.toHaveBeenCalled()
  expect(api.mock.calls.filter(([path])=>path==="radio/access")).toHaveLength(1)
})
