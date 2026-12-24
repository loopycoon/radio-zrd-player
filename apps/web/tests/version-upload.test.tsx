import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Music } from "../src/Music"
import { TrackUpload } from "../src/Tracks"
import type { Session } from "../src/api"
import { uploadRoute } from "../src/uploadRoute"

const trackId = "9a7bea87-7d6a-4914-ba59-4c829ce07909"
const artistId = "a18d4951-d439-41f9-a73c-be7772afa203"
const settings = {city:"Ижевск", artist:"Север", genres:[], max_file_bytes:24_000_000,
  max_duration_seconds:480, studio:true, versions:true, dictionary:{revision:1,genres:["Рок"],styles:["Инди"]},
  keys:["C","Cm"], previous_track:{id:trackId,title:"Волна",artist:"Север",genre:"Рок",style:"Инди",version_no:1}}

function button(host:HTMLElement,text:string) {
  const found = [...host.querySelectorAll("button")].find(node => node.textContent === text)
  if (!found) throw new Error("Missing button " + text)
  return found
}

it.each([true,false])("ссылка на отправку версии зависит от серверного флага %s", async enabled => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const version = {track_id:trackId,track_version_id:"first",version_no:1,artist_id:artistId,title:"Волна",
    genre:"Рок",style:"Инди",cover_url:null,audio_url:null,visible:true,bpm:null,key:null,status:"finished",
    plays:1,likes:1,dislikes:0,rating:20,comments:[]}
  const api = vi.fn(async (path:string) => path.startsWith("music/works?") ? {items:[],next:null} :
    ({mine:true,artist_id:artistId,name:"Север",versions:[version],
    ...(enabled ? {can_upload_version:true} : {})}))
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    history.replaceState(null,"","/#track/" + trackId)
    await act(async () => root.render(<Music session={session}/>))
    const source = host.querySelector('a[href="#upload/' + trackId + '"]')
    expect(!!source).toBe(enabled)
    if (source) expect(uploadRoute(source.getAttribute("href")!)).toEqual({previousTrack:trackId})
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})

it("отправляет только подтверждённую сервером композицию и сохраняет цель новой версии", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path:string) => path.startsWith("uploads/options?") ? settings :
    {upload_id:"example-version",status:"draft"})
  const upload = vi.fn(async () => ({status:"pending"}))
  const session:Session = {api:api as Session["api"],upload:upload as Session["upload"],
    me:{role:"user",city_id:"city"},lab:false}
  const click = (text:string) => act(async () => button(host,text).click())
  const field = (label:string) => [...host.querySelectorAll("label")].find(node => node.textContent?.startsWith(label))
    ?.querySelector<HTMLInputElement|HTMLSelectElement>("input,select")
  const fill = (label:string,value:string) => act(async () => {
    const node = field(label)!
    Object.getOwnPropertyDescriptor(node instanceof HTMLSelectElement ? HTMLSelectElement.prototype :
      HTMLInputElement.prototype,"value")!.set!.call(node,value)
    node.dispatchEvent(new Event(node instanceof HTMLSelectElement ? "change" : "input",{bubbles:true}))
  })
  try {
    await act(async () => root.render(<TrackUpload session={session} previousTrack={trackId}/>))
    expect(api.mock.calls[0][0]).toBe("uploads/options?previous_track=" + trackId)
    expect(host.textContent).toContain("Композиция «Волна»")
    await click("Далее")
    await act(async () => field("BPM не определён")?.click())
    await fill("Тональность","unknown")
    await fill("Инструментал","yes")
    await fill("Официально выпущен","no")
    await click("Далее")
    await fill("Автор музыки","Север")
    await act(async () => [...host.querySelectorAll<HTMLInputElement>("input[type=checkbox]")].forEach(box => box.click()))
    await click("Далее")
    await click("Использовать обложку RADIO ZRD")
    await click("Далее")
    expect(host.querySelector(".z-ai input:checked")).toBeNull()
    await act(async()=>host.querySelectorAll<HTMLInputElement>(".z-ai input[type=radio]")[0].click())
    await act(async () => {
      const picker = host.querySelector<HTMLInputElement>("input[type=file]")!
      Object.defineProperty(picker,"files",{value:[new File(["demo"],"music.mp3",{type:"audio/mpeg"})]})
      picker.dispatchEvent(new Event("change",{bubbles:true}))
    })
    await act(async () => host.querySelector<HTMLInputElement>("input[type=checkbox]")!.click())
    await click("Отправить MP3 в закрытый канал")
    expect(api).toHaveBeenCalledWith("uploads","POST",expect.objectContaining({
      title:"Волна",used_ai:false,rights_music:true,rights_radio:true,details:expect.objectContaining({previous_track:trackId})
    }))
    expect(upload).toHaveBeenCalledTimes(1)
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})

it("прямой маршрут при отключённой версии не превращается в новую композицию", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async () => ({...settings,versions:false}))
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<TrackUpload session={session} previousTrack={trackId}/>))
    expect(host.textContent).toContain("Загрузка новой версии пока недоступна.")
    expect(host.querySelector("input[type=file]")).toBeNull()
    expect(api).toHaveBeenCalledTimes(1)
    expect(uploadRoute("#upload/not-an-id")).toBeUndefined()
    expect(uploadRoute("#upload/" + trackId + "/unknown")).toBeUndefined()
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})
