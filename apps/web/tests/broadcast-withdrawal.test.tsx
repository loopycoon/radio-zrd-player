import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Music } from "../src/Music"
import type { Session } from "../src/api"

const trackId = "9a7bea87-7d6a-4914-ba59-4c829ce07909"
const artistId = "a18d4951-d439-41f9-a73c-be7772afa203"
const version = {
  track_id:trackId, track_version_id:"latest", version_no:2, artist_id:artistId, artist_name:"Север",
  title:"Волна", genre:"Рок", style:"Инди", cover_url:null, audio_url:null, visible:true,
  bpm:null, key:null, status:"finished", plays:3, likes:4, dislikes:1, rating:40,
  comments:[], broadcast_control:{allowed:true,withdrawn_at:null}
}

function button(host:HTMLElement,text:string) {
  const found = [...host.querySelectorAll("button")].find(node => node.textContent === text)
  if (!found) throw new Error("Missing button " + text)
  return found
}

it.each([true,false])("ограничивает снятие версии автором, владелец записи %s", async mine => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  history.replaceState(null,"","/#track/" + trackId + "/version/latest")
  const api = vi.fn(async (path:string,method?:string) => {
    if(path.startsWith("music/works?"))return {items:[],next:null}
    if(path==="feedback/archive/counts")return {items:[{version:"latest",total:0}]}
    if(path==="ratings/latest")return {track_version_id:"latest",can_vote:!mine,can_change:true,
      my_vote:null,likes:4,dislikes:1,minimum_comment:30,sources:[]}
    if(path.endsWith("/withdraw-broadcast")&&method==="POST")return {allowed:false}
    if(path==="music/tracks/"+trackId)return {mine,artist_id:artistId,name:"Север",
      versions:[version,{...version,track_version_id:"older",version_no:1,title:"Старая запись"}]}
    throw Error(path)
  })
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<Music session={session}/>))
    expect(host.textContent).toContain("Волна")
    if (!mine) {
      expect(host.textContent).not.toContain("Снять с дальнейших эфиров")
      return
    }
    await act(async () => button(host,"Снять с дальнейших эфиров").click())
    expect(api.mock.calls.some(([path]) => path.endsWith("/withdraw-broadcast"))).toBe(false)
    await act(async () => button(host,"Отмена").click())
    await act(async () => button(host,"Снять с дальнейших эфиров").click())
    expect(host.textContent).toContain("Уже переданная Liquidsoap композиция может прозвучать до конца")
    await act(async () => button(host,"Подтвердить снятие").click())
    expect(api).toHaveBeenCalledWith("music/tracks/" + trackId + "/withdraw-broadcast","POST",{
      track_version_id:"latest",confirm:true
    })
    expect(host.textContent).toContain("Версия снята с дальнейшего отбора в эфир и персональные подборки.")
    expect(host.textContent).toContain("История версий")
  } finally {
    await act(async () => root.unmount())
    host.remove()
    history.replaceState(null,"","/")
    vi.unstubAllGlobals()
  }
})
