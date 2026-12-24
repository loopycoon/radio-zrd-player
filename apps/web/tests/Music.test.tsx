import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { Music, isMusicLocation } from "../src/Music"
import { App } from "../src/App"
import { RequestError, type Session } from "../src/api"

// These independent requests must not consume the catalogue's queued per-version replies.
function companion(path:string) {
  if(path==="professional/me")return {active:true,name:"Север",specialties:["Композитор"]}
  if(path.startsWith("music/works?"))return {items:[],next:null}
  if(path==="feedback/archive/counts")return {items:[]}
  if(path.startsWith("ratings/"))return {track_version_id:path.split("/")[1],can_vote:false,
    can_change:true,my_vote:null,likes:0,dislikes:0,sources:[],minimum_comment:30}
}

const artist = "4d1471b5-ee10-475b-a8bb-3d090abb2ea3"
const track = "9bb42e40-72aa-4503-9939-6b7ea71e445f"
const release = {
  id:"c071d5b7-f577-465a-bcb0-2874d9009047", artist_id:artist, artist_name:"Север",
  title:"Вечер", kind:"ep", release_date:"2025-07-02", genre:"Рок", style:"Инди",
  cover_url:"https://cdn.example.org/cover.png", visible:true, favorite:false,
  links:["https://open.spotify.com/album/demo","https://www.youtube.com/watch?v=ok","https://vk.com/music"],
  track_version_id:"demo-2", track_id:track, audio_url:"/api/v1/music/audio/demo-2"
}
const demo = {
  ...release, title:"Дождь", bpm:126, key:"Dm", version_no:2, status:"finished",
  plays:7, likes:4, dislikes:1, rating:37.55, comments:["Хороший звук"]
}
const previous = {...demo,version_no:1,track_version_id:"demo-1",audio_url:null,
  bpm:null,key:null,likes:0,dislikes:0,rating:null,comments:["<svg onload=alert()>"],status:"demo"}
const profile = {artist_id:artist,name:"Север",mine:true,releases:[release],demos:[],next_cursor:null}
const endpoint = "music/me?category=releases&order=desc"
let root: Root
let host: HTMLDivElement
let session: Session
const request = vi.fn()
const stopRadio = vi.fn()

beforeEach(() => {
  history.replaceState(null,"","/")
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  request.mockReset().mockImplementation(async (path: string) => {
    if (path.includes("category=demos")) return {...profile,releases:[],demos:[demo]}
    if (path.startsWith("music/tracks/")) return {...profile,versions:[previous,demo]}
    if (path.startsWith("music/artists/") || path.startsWith("music/favorites")) return {...profile,mine:false}
    return profile
  })
  stopRadio.mockReset()
  const api:Session["api"]=async <T,>(...args:Parameters<Session["api"]>)=>{
    const extra=companion(args[0])
    return extra ? extra as T : request(...args)
  }
  session = {api,lab:true,me:{role:"user",city_id:"city"},accountId:artist,
    audio:vi.fn(async () => new Blob(["test"],{type:"audio/mpeg"}))}
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
const render = (initialArtist?: string) => act(async () => {
  root.render(<Music session={session} initialArtist={initialArtist} onPlay={stopRadio}/>)
})
function button(text: string) {
  const match = [...host.querySelectorAll("button")].find(b =>
    b.textContent?.trim() === text || b.getAttribute("aria-label") === text)
  if (!match) throw new Error("Не найдена кнопка " + text)
  return match
}
const click = (text: string) => act(async () => button(text).click())
const versionLink = (n: number) => [...host.querySelectorAll<HTMLAnchorElement>(".mz-versions a")]
  .find(link => link.textContent?.trim() === "Версия " + n)!
const versionURL = (n: number) => "#track/" + track + "/version/demo-" + n
const traverse = (action: () => void) => act(async () => {
  const changed = new Promise(resolve => window.addEventListener("hashchange",resolve,{once:true}))
  action()
  await changed
})
const input = (name:string) => host.querySelector<HTMLInputElement>('[name="' + name + '"]')!
const submit = () => act(async () => {
  host.querySelector("form")!.dispatchEvent(new Event("submit",{bubbles:true,cancelable:true}))
})
const navigation = (hash: string) => act(async () => {
  history.replaceState(null,"","/" + hash)
  window.dispatchEvent(new Event("hashchange"))
})

it("показывает релизы и фильтрует небезопасные внешние адреса", async () => {
  request.mockResolvedValueOnce({...profile,mine:false,releases:[{...release,
    cover_url:"https://127.0.0.1/test.png", audio_url:"https://example.org/private.mp3",
    links:[...release.links,"javascript:alert(1)","https://api.telegram.org/file/bot/x",
      "https://site.org/?token=private","https://foo:bar" + "@example.org/","http://site.org"]
  }]})
  await render(artist)
  expect(request).toHaveBeenCalledWith("music/artists/" + artist + "?category=releases&order=desc")
  expect(host.querySelector("img")).toBeNull()
  expect(host.querySelector(".mz-play")).toBeNull()
  expect(host.textContent).not.toContain("Изменить")
  expect(host.textContent).not.toContain("Добавить релиз")
  const links = [...host.querySelectorAll<HTMLAnchorElement>("a[target]")]
  expect(links.map(a => a.textContent)).toEqual(["Spotify","YouTube","VK"])
  expect(links.every(a => a.rel.includes("noreferrer"))).toBe(true)
  expect(host.innerHTML).not.toContain("private")
})

it("блокирует редактор релиза до заполнения профессиональной карточки", async () => {
  const api=session.api
  session.api=async <T,>(...args:Parameters<Session["api"]>)=>args[0]==="professional/me"
    ? {active:false,name:null,specialties:[]} as T : api<T>(...args)
  await render()
  await click("Добавить релиз")
  expect(host.textContent).toContain("Заполните профессиональную карточку")
  expect(input("title")).toBeNull()
  expect(request.mock.calls.every(([,method])=>!method||method==="GET")).toBe(true)
})

it("добавляет и изменяет свой релиз, проверяет URL и обновляет данные", async () => {
  await render()
  await click("Добавить релиз")
  input("title").value = "  Море  "
  input("kind").value = "album"
  input("date").value = "2025-05-06"
  input("genre").value = "Рок"
  input("style").value = "Инди"
  input("links").value = "https://example.org/?access_token=bad"
  input("cover").value = "https://img.example.org/cover.webp"
  await click("Выбрать из демок")
  await click("Дождь · Версия 2")
  expect(input("version").value).toBe("demo-2")
  expect(input("title").value).toBe("  Море  ")
  await submit()
  expect(host.querySelector("[role=alert]")?.textContent).toContain("Проверьте ссылки")
  expect(request).toHaveBeenCalledTimes(2)
  input("links").value = "https://open.spotify.com/a\nhttps://example.org/b"
  await submit()
  expect(request).toHaveBeenCalledWith("music/releases","POST",{
    title:"Море",kind:"album",release_date:"2025-05-06",genre:"Рок",style:"Инди",
    links:["https://open.spotify.com/a","https://example.org/b"], visible:false,
    cover_url:"https://img.example.org/cover.webp",track_version_id:"demo-2"
  })
  expect(request).toHaveBeenLastCalledWith(endpoint)
  await click("Изменить")
  expect(input("title").value).toBe("Вечер")
  input("visible").checked = false
  await submit()
  expect(request).toHaveBeenCalledWith("music/releases/"+release.id,"PUT",
    expect.objectContaining({visible:false,title:"Вечер",track_version_id:"demo-2"}))
  expect(request).toHaveBeenLastCalledWith(endpoint)
})

it("сохраняет имя, при отказе оставляет форму и введённые данные", async () => {
  request.mockResolvedValueOnce({...profile,name:""})
  await render()
  await click("Указать имя артиста")
  input("name").value = "  Сигнал  "
  request.mockRejectedValueOnce(new RequestError(403,"forbidden"))
  await submit()
  expect(input("name").value).toBe("  Сигнал  ")
  expect(host.querySelector("[role=alert]")?.textContent).toContain("Нет доступа")
  await submit()
  expect(request).toHaveBeenCalledWith("music/me/name","PUT",{name:"Сигнал"})
  expect(request).toHaveBeenLastCalledWith(endpoint)
})

it("разделяет избранное всех артистов и фильтр текущего профиля", async () => {
  await render()
  await click("В избранное")
  expect(request).toHaveBeenCalledWith("music/releases/"+release.id+"/favorite","PUT",{favorite:true})
  expect(request).toHaveBeenLastCalledWith(endpoint)
  await click("Фильтры")
  input("genre").value = "R&B"
  input("style").value = "Soul"
  input("favorites").checked = true
  await submit()
  expect(request).toHaveBeenLastCalledWith(endpoint+"&genre=R%26B&style=Soul&favorites=true")
  await click("Избранное")
  expect(request).toHaveBeenLastCalledWith("music/favorites?category=releases&order=desc")
  expect(host.querySelector("a.mz-author")?.getAttribute("href")).toBe("#artist/"+artist)
  expect(host.textContent).not.toContain("Изменить")
})

it("дозагружает уникальные релизы и сбрасывает курсор при сортировке", async () => {
  request.mockResolvedValueOnce({...profile,next_cursor:track})
  await render()
  request.mockResolvedValueOnce({...profile,releases:[release,{...release,id:track,title:"Свет"}]})
  await click("Показать ещё")
  expect(request).toHaveBeenLastCalledWith(endpoint+"&cursor="+track)
  expect(host.querySelectorAll("article")).toHaveLength(2)
  await act(async () => {
    const order = host.querySelector("select")!
    order.value = "asc"
    order.dispatchEvent(new Event("change",{bubbles:true}))
  })
  expect(request).toHaveBeenLastCalledWith(endpoint.replace("desc","asc"))
  expect(host.querySelectorAll("article")).toHaveLength(1)
})

it("открывает версию и показывает только её отзывы, связывает с автором", async () => {
  await render()
  await click("Демки")
  expect(host.textContent).toContain("126 BPM · Dm")
  expect(host.textContent).toContain("Эфиров 7")
  expect(host.textContent).toContain("Рейтинг 37,55")
  await click("Скрыть из профиля")
  expect(request).toHaveBeenCalledWith("music/tracks/"+track+"/visibility","PUT",{visible:false})
  expect(request).toHaveBeenLastCalledWith("music/me?category=demos&order=desc")
  expect(host.querySelector("h2 a")?.getAttribute("href")).toBe(versionURL(2))
  expect(host.querySelector(".mz-demo .mz-actions a")?.getAttribute("href")).toBe(versionURL(2))
  await navigation("#track/"+track)
  expect(request).toHaveBeenLastCalledWith("music/tracks/"+track)
  expect(host.textContent).toContain("Хороший звук")
  await traverse(() => versionLink(1).click())
  expect(host.textContent).not.toContain("Хороший звук")
  expect(host.textContent).toContain("Нет рейтинга")
  expect(host.textContent).not.toContain("BPM")
  expect(host.querySelector(".mz-comments svg")).toBeNull()
  expect(host.querySelector(".mz-comments")?.textContent).toContain("<svg onload=alert()>")
  await navigation("#artist/"+artist)
  expect(request).toHaveBeenLastCalledWith("music/artists/"+artist+"?category=releases&order=desc")
})

it("различает отсутствие записей, ошибки и неверный маршрут", async () => {
  request.mockRejectedValueOnce(new Error()).mockResolvedValueOnce({...profile,releases:[]})
  await render()
  expect(host.querySelector("[role=alert]")).toBeTruthy()
  await click("Повторить")
  expect(host.textContent).toContain("Пока нет релизов")
  await navigation("#track/../private")
  expect(request).toHaveBeenCalledTimes(2)
  expect(host.textContent).toContain("Некорректная ссылка")
  expect(host.querySelector(".mz-release")).toBeNull()
  await navigation("#artist/"+artist+"/private")
  expect(host.textContent).toContain("Некорректная ссылка")
  expect(request).toHaveBeenCalledTimes(2)
})

it("оставляет обычный старт эфиру и открывает из профиля выбранный раздел музыки", async () => {
  expect(isMusicLocation("")).toBe(false)
  expect(isMusicLocation("#radio")).toBe(false)
  expect(isMusicLocation("#music/demos")).toBe(true)
  expect(isMusicLocation("#music/releases")).toBe(true)
  expect(isMusicLocation("#music/new")).toBe(true)
  history.replaceState(null,"","/#music/demos")
  await render()
  expect(request).toHaveBeenLastCalledWith("music/me?category=demos&order=desc&format=demos")
  expect(host.textContent).toContain("Дождь")
  await navigation("#music/releases")
  expect(request).toHaveBeenLastCalledWith(endpoint)
  expect(host.textContent).toContain("Вечер")
  await navigation("#music/new")
  expect(input("title")).toBeTruthy()
})

it("из релиза открывает связанную одобренную версию и её отзывы, по прямой ссылке — последнюю", async () => {
  const old = {...previous,title:"Версия для EP",comments:["Первый микс"]}
  request.mockResolvedValueOnce({...profile,releases:[{...release,track_version_id:old.track_version_id}]})
    .mockResolvedValueOnce({...profile,versions:[demo,old]})
  await render()
  await traverse(() => host.querySelector<HTMLAnchorElement>(".mz-release h2 a")!.click())
  expect(location.hash).toBe(versionURL(1))
  expect(request).toHaveBeenLastCalledWith("music/tracks/"+track)
  expect(versionLink(1).getAttribute("aria-current")).toBe("page")
  expect(host.querySelector("h1")?.textContent).toBe(old.title)
  expect(host.querySelector(".mz-comments")?.textContent).toContain("Первый микс")
  expect(host.textContent).not.toContain("Хороший звук")
  expect(host.querySelector("a.mz-author")?.getAttribute("href")).toBe("#artist/"+artist)
  await navigation("#artist/"+artist)
  await navigation("#track/"+track)
  expect(versionLink(2).getAttribute("aria-current")).toBe("page")
  expect(host.textContent).toContain("Хороший звук")
})

it("при отзыве связанной версии не подставляет звук и отзывы нового варианта", async () => {
  request.mockResolvedValueOnce({...profile,releases:[{...release,track_version_id:previous.track_version_id}]})
    .mockResolvedValueOnce({...profile,versions:[demo]})
  await render()
  await traverse(() => host.querySelector<HTMLAnchorElement>(".mz-release h2 a")!.click())
  expect(host.textContent).toContain("Версия по этой ссылке недоступна")
  expect(host.querySelector(".mz-play")).toBeNull()
  expect(host.querySelector(".mz-comments")).toBeNull()
  expect(versionLink(2).hasAttribute("aria-current")).toBe(false)
  await traverse(() => versionLink(2).click())
  expect(host.textContent).toContain("Хороший звук")
  expect(host.querySelector(".mz-play")).toBeTruthy()
})

it("открывает скопированную ссылку на версию в новой Mini App без состояния предыдущего окна", async () => {
  request.mockResolvedValueOnce({...profile,releases:[{...release,track_version_id:previous.track_version_id}]})
  await render()
  const href = host.querySelector<HTMLAnchorElement>(".mz-release h2 a")!.getAttribute("href")!
  expect(href).toBe(versionURL(1))
  await act(async () => root.unmount())
  history.replaceState(null,"","/"+href)
  root = createRoot(host)
  const calls:string[] = []
  vi.stubGlobal("fetch",async (url:string) => {
    calls.push(url)
    if (url === "/lab/launch") return Response.json({init_data:"fixture"})
    if (url === "/api/v1/auth/telegram") return Response.json({
      access_token:"test",me:session.me,account_id:artist
    })
    if (url === "/api/v1/music/library") return Response.json({favorites:[],playlists:[]})
    if (url === "/api/v1/music/tracks/"+track) return Response.json({...profile,versions:[previous,demo]})
    if (url === "/api/v1/feedback/archive/counts") return Response.json({
      items:[{version:previous.track_version_id,mine:profile.mine,total:2}]
    })
    const extra=companion(url.replace("/api/v1/",""))
    if(extra)return Response.json(extra)
    throw new Error("unexpected request")
  })
  await act(async () => root.render(<App/>))
  expect(calls.slice(0,3)).toEqual(["/lab/launch","/api/v1/auth/telegram","/api/v1/music/tracks/"+track])
  expect(calls.slice(3).sort()).toEqual(["/api/v1/music/library","/api/v1/music/works?offset=0&version=demo-1",
    "/api/v1/ratings/demo-1","/api/v1/feedback/archive/counts"].sort())
  expect(host.querySelectorAll(".fa-open")).toHaveLength(1)
  expect(host.querySelector(".fa-open")?.textContent).toBe("Все отзывы (2)")
  expect(host.textContent).not.toContain("Оставить фидбэк")
  expect(versionLink(1).getAttribute("aria-current")).toBe("page")
  expect(host.textContent).not.toContain("Хороший звук")
})

it("переключает версии, кнопки назад и вперёд восстанавливают отзывы без дополнительных запросов", async () => {
  history.replaceState(null,"","/"+versionURL(1))
  await render()
  expect(versionLink(2).getAttribute("href")).toBe(versionURL(2))
  await traverse(() => versionLink(2).click())
  expect(location.hash).toBe(versionURL(2))
  expect(host.textContent).toContain("Хороший звук")
  await traverse(() => history.back())
  expect(location.hash).toBe(versionURL(1))
  expect(versionLink(1).getAttribute("aria-current")).toBe("page")
  expect(host.textContent).not.toContain("Хороший звук")
  await traverse(() => history.forward())
  expect(location.hash).toBe(versionURL(2))
  expect(versionLink(2).getAttribute("aria-current")).toBe("page")
  expect(host.textContent).toContain("Хороший звук")
  expect(request).toHaveBeenCalledTimes(1)
})

it("отклоняет неверный фрагмент до запроса, не открывает чужую версию вместо указанной", async () => {
  await render()
  for (const value of ["", "%", "a/b", "..", "%2Fsecret", "bad%00id", "a?key=123"]) {
    await navigation("#track/"+track+"/version/"+value)
    expect(host.textContent).toContain("Некорректная ссылка")
  }
  expect(request).toHaveBeenCalledTimes(1)
  await navigation("#track/"+track+"/version/hidden")
  expect(host.querySelector(".mz-comments")).toBeNull()
  expect(host.querySelector(".mz-play")).toBeNull()
  expect(request).toHaveBeenLastCalledWith("music/tracks/"+track)
})

it("не проигрывает трек до нажатия, останавливает радио и освобождает Blob", async () => {
  const play = vi.fn(async () => {})
  const pause = vi.fn()
  vi.stubGlobal("Audio",class {play=play;pause=pause;removeAttribute() {}})
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:local")
  const revoke = vi.spyOn(URL,"revokeObjectURL").mockImplementation(() => {})
  await render()
  expect(session.audio).not.toHaveBeenCalled()
  await click("Слушать Вечер")
  expect(session.audio).toHaveBeenCalledWith(release.audio_url,expect.any(AbortSignal))
  expect(stopRadio).toHaveBeenCalledOnce()
  expect(play).toHaveBeenCalledOnce()
  await click("Демки")
  expect(pause).toHaveBeenCalledOnce()
  expect(revoke).toHaveBeenCalledWith("blob:local")
})

it("не запускает запоздалый ответ после переключения раздела", async () => {
  let resolve!: (value: Blob) => void
  let signal!: AbortSignal
  session.audio = vi.fn(async (_, controller) => {
    signal = controller
    return new Promise<Blob>(done => { resolve=done })
  })
  vi.stubGlobal("Audio",class {pause() {};removeAttribute() {}})
  await render()
  await click("Слушать Вечер")
  await click("Демки")
  expect(signal.aborted).toBe(true)
  await act(async () => resolve(new Blob(["sample"],{type:"audio/mpeg"})))
  expect(stopRadio).not.toHaveBeenCalled()
})

it("не смешивает данные при смене вкладки во время загрузки", async () => {
  let resolve!: (value: typeof profile) => void
  request.mockImplementationOnce(() => new Promise(done => {resolve=done}))
  await render()
  await click("Демки")
  await act(async () => resolve(profile))
  expect(host.textContent).toContain("Дождь")
  expect(host.textContent).not.toContain("Вечер")
})

it("блокирует повторную отправку релиза до ответа сервера", async () => {
  await render()
  await click("Изменить")
  let finish!: () => void
  request.mockImplementationOnce(() => new Promise<void>(done => {finish=done}))
  await submit()
  expect(button("Сохраняем…").disabled).toBe(true)
  await submit()
  expect(request).toHaveBeenCalledTimes(2)
  await act(async () => finish())
  expect(request).toHaveBeenLastCalledWith(endpoint)
})

it("не запускает плеер при отказе в доступе и не раскрывает технический адрес", async () => {
  session.audio = vi.fn(async () => { throw new RequestError(403,"private reference") })
  vi.stubGlobal("Audio",class {pause() {};removeAttribute() {}})
  await render()
  await click("Слушать Вечер")
  expect(stopRadio).not.toHaveBeenCalled()
  expect(host.querySelector("[role=alert]")?.textContent).toContain("Нет доступа")
  expect(host.innerHTML).not.toContain("private reference")
  expect(button("Слушать Вечер").disabled).toBe(false)
})

it("при недоступной обложке возвращает пиктограмму без повторных запросов", async () => {
  await render()
  const image = host.querySelector("img")!
  expect(image.getAttribute("referrerpolicy")).toBe("no-referrer")
  await act(async () => { image.dispatchEvent(new Event("error")) })
  expect(host.querySelector("img")).toBeNull()
  expect(host.querySelector(".mz-cover svg")).toBeTruthy()
})

it("при возврате к другой версии останавливает звук и отбрасывает запоздалую страницу отзывов", async () => {
  const pause = vi.fn()
  const cursor = "b".repeat(64)
  vi.stubGlobal("Audio",class {play=async () => {};pause=pause;removeAttribute() {}})
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:test")
  const releaseURL = vi.spyOn(URL,"revokeObjectURL").mockImplementation(() => {})
  history.replaceState(null,"","/"+versionURL(1))
  request.mockResolvedValueOnce({...profile,versions:[previous,{...demo,comments_next_cursor:cursor}]})
  await render()
  await traverse(() => versionLink(2).click())
  await click("Слушать Дождь")
  let complete!: (data: object) => void
  request.mockImplementationOnce(() => new Promise(done => {complete=done}))
  await click("Показать ещё отзывы")
  expect(request).toHaveBeenLastCalledWith("music/tracks/"+track+"/comments?track_version_id=demo-2&cursor="+cursor)
  await traverse(() => history.back())
  await act(async () => complete({comments:["Отзыв ко второй версии"],next_cursor:null}))
  expect(location.hash).toBe(versionURL(1))
  expect(pause).toHaveBeenCalledOnce()
  expect(releaseURL).toHaveBeenCalledWith("blob:test")
  expect(host.querySelector(".mz-comments")?.textContent).toContain(previous.comments[0])
  expect(host.textContent).not.toContain("Отзыв ко второй версии")
  expect(host.textContent).not.toContain("Показать ещё отзывы")
})
