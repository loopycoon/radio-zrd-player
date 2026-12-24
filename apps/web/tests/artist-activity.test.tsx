import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { ProfileActivity } from "../src/ArtistProfile"
import { Community } from "../src/Community"
import { communityArtist, communityRoute } from "../src/Navigation"
import type { Session } from "../src/api"

const id = "13f69e29-d031-4465-8a3c-e4ea09286eab"
const value = {skills:["Диджеинг"],formats:["remote"],discoverable:true,points:null,
  following:false,airings:5,likes:3,dislikes:1,reviews:2}

it("связывает профиль, проекты и подписку на артиста", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  const root = createRoot(host)
  const api = vi.fn(async () => ({items:[],next:null}))
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<ProfileActivity session={session} artist={id} value={value} mine={false}/>))
    expect(host.textContent).toContain("75%")
    expect(host.textContent).toContain("Удалённо")
    expect(host.textContent).not.toContain("Репутация")
    await act(async () => host.querySelector("button")!.click())
    expect(api.mock.calls[0]).toEqual(["community/follows","PUT",{kind:"artist",subject:id,enabled:true}])
    const hash = host.querySelector<HTMLAnchorElement>('a[href^="#collaboration/"]')!.getAttribute("href")!
    expect(communityRoute(hash)).toBe("collaboration")
    expect(communityArtist(hash)).toBe(id)
    expect(communityRoute(hash + "&feed=mine")).toBeUndefined()
    expect(communityRoute("#people/"+id)).toBeUndefined()
    await act(async () => root.render(<Community section="collaboration" session={session} artist={communityArtist(hash)}/>))
    expect(api.mock.calls[1]).toEqual(["community/posts?feed=all&kind=collaboration&artist="+id])
    expect(host.textContent).toContain("У артиста пока нет")
    expect(host.textContent).not.toContain("Создать объявление")
    expect(host.querySelector('a[href="#artist/'+id+'"]')).toBeTruthy()
    await act(async () => root.render(<ProfileActivity session={session} artist={id} mine
      value={{...value,discoverable:false,likes:0,dislikes:0,points:5}}/>))
    expect(host.textContent).not.toContain("%")
    expect(host.textContent).toContain("Репутация · 5")
    expect(host.textContent).toContain("скрыт")
  } finally { await act(async () => root.unmount()); vi.unstubAllGlobals() }
})

it("не возвращает выведенное из каталога направление из старых навыков",async()=>{
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  const root = createRoot(host)
  try {
    const session = {api:vi.fn(), me:{role:"user",city_id:"city"}, lab:false} as unknown as Session
    await act(async()=>root.render(<ProfileActivity session={session} artist={id}
      value={{...value,skills:["Диджеинг","Сведение"]}} mine={false}/>))
    expect(host.textContent).toContain("Сведение")
    expect(host.textContent).not.toContain("Диджеинг")
  } finally {await act(async()=>root.unmount());vi.unstubAllGlobals()}
})
