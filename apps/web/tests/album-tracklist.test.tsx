import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Music } from "../src/Music"
import type { Session } from "../src/api"

const releaseId = "312c4fda-e876-42a4-9100-c6cc8b997253"
const author = "4d1471b5-ee10-475b-a8bb-3d090abb2ea3"
const track = "9bb42e40-72aa-4503-9939-6b7ea71e445f"
const listPath = "music/releases/" + releaseId + "/tracks"
const release = {id:releaseId, title:"Первый альбом", release_date:"2025-01-02", kind:"album",
  genre:"Рок", style:"Инди", links:[], cover_url:null, track_version_id:null, visible:true}
const entries = [
  {position:1,title:"Сигнал",track_id:track,track_version_id:"demo-3",
    audio_url:"/api/v1/music/audio/demo-3",unavailable:false},
  {position:2,title:"Финал",track_id:null,track_version_id:null,audio_url:null,unavailable:false},
]

async function mounted(mine:boolean, verify:(host:HTMLDivElement, session:Session) => Promise<void>,
  details:object = {}) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path:string, method?:string) => {
    if (path === "professional/me") return {active:true,name:"Море",specialties:["Композитор"]}
    if (path === listPath) return {items:entries}
    if (path === "music/releases/" + releaseId && method === "PUT") return {id:releaseId}
    if (path === "music/me?category=demos&order=desc") return {
      demos:[{title:"Частная",visible:false,track_version_id:"hidden",version_no:1},
        {title:"Море",visible:true,track_version_id:"demo-4",version_no:1}],
    }
    return {artist_id:author,name:"Море",mine,tracklists:true,releases:[{...release,...details}],demos:[]}
  })
  const session:Session = {api,lab:false,me:{role:"user",city_id:"city"},
    audio:vi.fn(async () => new Blob(["mp3"],{type:"audio/mpeg"}))}
  try {
    await act(async () => root.render(<Music session={session}/>))
    await verify(host,session)
  } finally {
    await act(async () => root.unmount())
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    host.remove()
  }
}

function click(node:ParentNode, label:string) {
  const button = [...node.querySelectorAll("button")].find(el =>
    el.textContent?.trim() === label || el.getAttribute("aria-label") === label)
  if (!button) throw new Error("Missing button " + label)
  return act(async () => button.click())
}

it("открывает список лениво, ссылается на композицию и играет только разрешённую запись", () =>
  mounted(false, async (host,session) => {
    vi.spyOn(HTMLMediaElement.prototype,"play").mockResolvedValue(undefined)
    vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:local")
    expect(session.api).not.toHaveBeenCalledWith(listPath)
    await click(host,"Список композиций")
    expect(session.api).toHaveBeenLastCalledWith(listPath)
    expect(host.querySelector(".mz-tracklist a")?.getAttribute("href")).toBe(
      "#track/" + track + "/version/demo-3")
    expect(host.querySelector(".mz-tracklist li:nth-child(2)")?.textContent).toBe("Финал")
    expect(host.querySelector(".mz-tracklist li:nth-child(2) button")).toBeNull()
    expect(host.textContent).not.toContain("Изменить")
    await click(host,"Слушать Сигнал")
    expect(session.audio).toHaveBeenCalledWith("/api/v1/music/audio/demo-3",expect.any(AbortSignal))
    await click(host,"Свернуть список")
    expect(host.querySelector(".mz-tracklist ol")).toBeNull()
  })
)

it("сохраняет список альбома в новом порядке и выбирает только видимые демки владельца", () =>
  mounted(true, async (host,session) => {
    await click(host,"Изменить")
    await click(host,"Поднять композицию 2")
    const first = host.querySelector(".mz-tracklist li")!
    await click(first,"Выбрать из демок")
    expect(host.textContent).not.toContain("Частная")
    await click(first,"Море · Версия 1")
    await click(host,"Сохранить релиз")
    expect(session.api).toHaveBeenCalledWith("music/releases/" + releaseId,"PUT",expect.objectContaining({
      tracks:[{title:"Финал",track_version_id:"demo-4"},{title:"Сигнал",track_version_id:"demo-3"}],
    }))
  })
)

it("показывает обложку ремикса из хранилища и возвращает прежний HTTPS-адрес при снятии файла", () =>
  mounted(true, async (host,session) => {
    expect(host.textContent).toContain("Ремикс")
    expect(host.textContent).toContain("Лейбл")
    expect(host.textContent).not.toContain("Список композиций")
    expect(host.querySelector(".mz-release .zrd-art-cover")).toBeTruthy()
    expect(host.querySelector(".mz-release img[src^=https]")).toBeNull()
    await click(host,"Изменить")
    expect(host.querySelector(".mz-form input[type=file]")?.getAttribute("accept")).toContain("image/webp")
    await click(host,"Убрать загруженную обложку")
    await click(host,"Сохранить релиз")
    expect(session.api).toHaveBeenCalledWith("music/releases/" + releaseId,"PUT",expect.objectContaining({
      kind:"remix", label:"Лейбл", cover:null, cover_url:"https://example.org/cover.jpg",
    }))
  }, {kind:"remix", label:"Лейбл", cover:track, cover_url:"https://example.org/cover.jpg"})
)
