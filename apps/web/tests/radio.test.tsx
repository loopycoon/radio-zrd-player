import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { App } from "../src/App"
import { firstAir, spectrum } from "../src/RadioTest"

const audio: Media[] = []
class Media {
  constructor(){ audio.push(this) }
  src = ""
  paused = true
  onplaying = () => {}
  onpause = () => {}
  onerror = () => {}
  play = async () => {this.paused = false; this.onplaying()}
  pause = () => {this.paused = true; this.onpause()}
  load = vi.fn()
  removeAttribute = (attr: string) => {if (attr === "src") this.src = ""}
}
let root: Root
let host: HTMLDivElement
let lab = true
let profileReady: boolean | undefined
let professional=false
let groupBeta = false
let city: string | null = "city"
let role = "user"
let status = 200
let queries = 0
let live: object
let generated: object
let released: object
let first: object
let account: string
let writes: object[]
const record = {airing_id:"e".repeat(32),version_id:"music-2",sequence:15}
const activeFirst = {active:true,artist:"Север",title:"Волна",sequence:15,
  marker:"15-music-2-"+record.airing_id, track_version_id:"music-2",playback_session_id:record.airing_id}
beforeEach(() => {
  history.replaceState(null,"",location.pathname)
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  lab = true
  generated = {active:false,ready:false,eligible:0}
  released = {active:false,ready:false,eligible:0}
  profileReady = undefined
  professional=false
  groupBeta = false
  city = "city"
  role = "user"
  status = 200
  queries = 0
  live = {}
  first = {active:false}
  account = "first"
  writes = []
  audio.length = 0
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  vi.stubGlobal("Telegram", {WebApp: {initData: "test", ready: vi.fn(), expand: vi.fn()}})
  vi.stubGlobal("Audio", Media)
  vi.stubGlobal("AudioContext", undefined)
  vi.stubGlobal("fetch", async (url: string, options:RequestInit) => {
    if (url === "/lab/launch") return lab ? Response.json({init_data:"test"}) : new Response(null,{status:404})
    if (url.endsWith("/auth/telegram")) return Response.json({
      access_token:"test-only", me: {role,city_id:city,group_beta:groupBeta,profile_ready:profileReady}, account_id:account
    })
    if (url === "/api/v1/community/people" || url.startsWith("/api/v1/community/posts?"))
      return Response.json({items:[],next:null})
    if (url === "/api/v1/professional/me") return Response.json({active:professional,
      name:professional?"Маяк":null,specialties:professional?["Музыкант","Артист","Звукорежиссёр"]:[]})
    if (url === "/api/v1/radio/ai") return Response.json(generated,{status})
    if (url === "/api/v1/radio/release") return Response.json(released,{status})
    if (url === "/api/v1/radio/first") return Response.json(first,{status})
    if (url === "/api/v1/radio/on-air") {
      queries++
      return Response.json(live, {status})
    }
    const summary = {likes:0,dislikes:0,comments:[],my_vote:null,can_change:true}
    if (url === "/api/v1/feedback?track_version_id=music-2&include_vote=true") return Response.json(summary)
    if (url === "/api/v1/feedback") {
      const body = JSON.parse(String(options.body))
      writes.push(body)
      if (writes.length === 1) return Response.json({}, {status:401})
      return Response.json({...summary,...body,likes:1})
    }
    if (url === "/lab/on-air") {
      queries++
      return Response.json({
        "test-a": {state:"live",sequence:10,version_id:"tone-440",airing_id:"a"},
        "test-b": {state:"live",sequence:8,version_id:"tone-880",airing_id:"b"}
      }, {status})
    }
    throw new Error("Unexpected request")
  })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
const render = () => act(async () => root.render(<App/>))
function button(name: string) {
  const found = [...host.querySelectorAll("button")].find(b => b.textContent?.trim() === name)
  if (!found) throw new Error("Missing button " + name)
  return found
}
const click = (name: string) => act(async () => button(name).click())

const reviewText="Понравилось сочетание струнных и ударных в припеве."
async function explainLike(){
  await click("Лайк")
  expect(host.textContent).toContain("Расскажи, что тебе понравилось")
  const field = host.querySelector("dialog textarea")!
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,reviewText)
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
}

it.each(["user","moderator","admin","owner"])("открывает три категории без старых станций и автозапуска · %s",async assigned=>{
  lab=false
  role=assigned
  profileReady=true
  first=activeFirst
  live={rock:{state:"live",name:"Рок"}}
  await render()
  expect(queries).toBe(0)
  expect([...host.querySelectorAll(".zr-stations article")].map(el=>el.getAttribute("data-station")))
    .toEqual(["main","release","ai"])
  expect(host.querySelector(".dashboard")).toBeNull()
  expect(audio).toHaveLength(0)
  expect(host.textContent).not.toContain("Рок")
  await click("Слушать")
  expect(audio[0].src).toBe("/radio/first")
  await act(async()=>{
    location.hash="#playlist/aaaa0000-0000-4000-8000-000000000001"
    window.dispatchEvent(new Event("hashchange"))
  })
  expect(host.querySelector('nav.zr-tabs a[aria-current="page"]')?.textContent).toBe("Плейлисты")
  expect(audio[0].paused).toBe(false)
})

it.each([false,undefined])("показывает общий эфир до разделения и версию в профиле · ready=%s",async ready=>{
  lab=false
  profileReady=true
  first={...activeFirst,ready,eligible:0}
  released={...activeFirst,station_id:"release",ready:false,eligible:2}
  generated={...activeFirst,station_id:"ai",ready:"false",eligible:1}
  await render()
  const primary=host.querySelector('[data-station="main"]')!
  expect(primary.textContent).toContain("Демки и релизы в одном потоке")
  expect(primary.textContent).not.toContain("Треков · 0")
  expect(host.querySelectorAll(".zr-stations .lab-stations button")).toHaveLength(1)
  expect(button("Подборка по кругу · Релизы")).toBeTruthy()
  expect(audio).toHaveLength(0)
  await click("Общий эфир")
  expect(audio).toHaveLength(1)
  expect(audio[0].src).toBe("/radio/first")
  await act(async()=>host.querySelector<HTMLAnchorElement>('.zr-tabs a[href="#cabinet"]')!.click())
  expect(host.querySelector(".lab-mini")?.textContent).toContain("Общий эфир")
  expect(host.querySelector(".zr-cab h2 .zr-cab-version")?.textContent).toBe("BETA 2.1")
  expect(host.querySelector(".zr-cab-grid h2")?.textContent).toBe("Слушатель")
  expect(host.querySelector('.zr-cab-grid a[href="#music/mine"]')).toBeNull()
  expect(audio[0].paused).toBe(false)
})

it("ставит мои треки первыми в кабинете артиста и сворачивает специальности",async()=>{
  lab=false
  professional=profileReady=true
  role="admin"
  await render()
  await act(async()=>host.querySelector<HTMLAnchorElement>('.zr-tabs a[href="#cabinet"]')!.click())
  const headings=Array.from(host.querySelectorAll(".zr-cab-grid>section>h2"),h=>h.textContent)
  expect(headings).toEqual(["Маяк","Слушатель","НастройкиBETA 2.1","Управление"])
  expect(host.querySelector(".zr-cab-grid a")?.getAttribute("href")).toBe("#music/mine")
  expect(host.querySelector<HTMLDetailsElement>(".zr-cab-roles")?.open).toBe(false)
})

it("показывает в настройках хеш загруженной сборки без строки запроса",async()=>{
  document.head.insertAdjacentHTML("beforeend",'<script type="module" src="/closed/assets/index-X42_d-Ua.js?v=2"></script>')
  const entry=document.head.querySelector('script[src*="index-X42_d-Ua"]')!
  try{
    lab=false
    profileReady=true
    await render()
    await act(async()=>host.querySelector<HTMLAnchorElement>('.zr-tabs a[href="#cabinet"]')!.click())
    expect(host.querySelector(".zr-cab-version code")?.textContent).toBe("X42_d-Ua")
  }finally{entry.remove()}
})

it("открывает отдельные станции только при готовности и корректной категории",async()=>{
  lab=false
  profileReady=true
  first={...activeFirst,ready:true,eligible:2,station_id:"main"}
  released={...activeFirst,station_id:"release",ready:true,eligible:1}
  generated={...activeFirst,station_id:"main",ready:true,eligible:2}
  await render()
  expect(host.textContent).not.toContain("Общий эфир")
  expect(host.querySelectorAll(".zr-stations .lab-stations button")).toHaveLength(2)
  expect(audio).toHaveLength(0)
  await click("Демки")
  await click("Релизы")
  expect(audio[0].paused).toBe(true)
  expect(audio[1].src).toBe("/api/v1/radio/release/stream")
})

it("после потери связи в профиле восстанавливает только выбранную станцию по нажатию",async()=>{
  vi.useFakeTimers({toFake:["setTimeout","clearTimeout"]})
  const read=()=>act(async()=>vi.advanceTimersByTimeAsync(2000))
  const mini=(action:string)=>host.querySelector<HTMLButtonElement>('.lab-mini button[aria-label="'+action+'"]')
  try{
    lab=false
    profileReady=true
    first={...activeFirst,ready:false}
    await render()
    await click("Общий эфир")
    await act(async()=>host.querySelector<HTMLAnchorElement>('.zr-tabs a[href="#cabinet"]')!.click())
    status=503
    await read()
    await act(async()=>audio[0].onerror())
    expect(host.querySelector(".lab-mini")?.textContent).toContain("Нет связи")
    expect(audio[0].src).toBe("")
    status=200
    first={active:false}
    released={...activeFirst,ready:true,eligible:1}
    await read()
    expect(mini("Повторить подключение")).toBeNull()
    first={...activeFirst,ready:false}
    await read()
    expect(audio).toHaveLength(1)
    await act(async()=>mini("Повторить подключение")!.click())
    expect(audio[1].src).toBe("/radio/first")
    await act(async()=>mini("Пауза")!.click())
    expect(audio[1].src).toBe("")
    await read()
    expect(audio).toHaveLength(2)
    await act(async()=>mini("Продолжить эфир")!.click())
    expect(audio[2].src).toBe("/radio/first")
  }finally{vi.useRealTimers()}
})

it("открывает ИИ-радио отдельным потоком и прекращает обычное воспроизведение",async()=>{
  lab=false
  first=activeFirst
  generated={...activeFirst,ready:true,artist:"Другой",title:"Голос",eligible:1,station_id:"ai"}
  live={main:{state:"live",...record,history:[record]},ai:{state:"live",...record}}
  await render()
  expect(host.querySelector(".radio-test")).toBeTruthy()
  await click("Слушать")
  await click("ИИ-радио")
  expect(audio[0].paused).toBe(true)
  expect(audio[1].src).toBe("/api/v1/radio/ai/stream")
  expect(host.querySelector(".first-now")?.textContent).toContain("Другой — Голос")
})
it("пустое ИИ-радио не подставляет основной поток",async()=>{
  lab=false
  first=activeFirst
  live={ai:{state:"live",...record}}
  await render()
  expect(host.querySelector(".radio-test")).toBeTruthy()
  expect(host.textContent).toContain("пока нет одобренных треков")
  expect(host.querySelectorAll(".lab-stations button")).toHaveLength(1)
})

it("использует один /radio/first и отделяет данные сервера от слышимой версии", async () => {
  lab = false
  first = activeFirst
  live = {main:{state:"live",...record,history:[record]}}
  await render()
  expect(host.querySelector(".radio-test")).toBeTruthy()
  expect(host.querySelectorAll(".lab-stations button")).toHaveLength(1)
  expect(host.querySelector(".first-now")?.textContent).toContain("Север — Волна")
  await click("Слушать")
  expect(audio[0].src).toBe("/radio/first")
  expect(button("Оценить или оставить отзыв").disabled).toBe(true)
  await click("№15 · Север — Волна")
  expect(host.querySelector("dialog h2")?.textContent).toContain("Север — Волна")
  await explainLike()
  expect(writes).toHaveLength(0)
  await click("Отправить")
  expect(writes).toHaveLength(1)
  expect(writes[0]).toMatchObject({value:1,comment:reviewText})
  expect(writes[0]).toMatchObject({station_id:"main",selection:"history",sequence:15,
    playback_session_id:record.airing_id,track_version_id:record.version_id})
})

it("сохраняет эфир при переходе к людям, ленте и обратно в радио", async () => {
  lab = false
  groupBeta = true
  first = activeFirst
  await render()
  try {
    expect([...host.querySelectorAll(".zr-tabs a")].map(link => link.textContent))
      .toEqual(["Эфир","Коллаб","Добавить","Плейлисты","Профиль"])
    expect(host.querySelector('a[href="#label"]')).toBeNull()
    const go = (page:string) => act(async () => {
      host.querySelector<HTMLAnchorElement>('.zr-tabs a[href="#' + page + '"]')!.click()
      await new Promise(resolve => setTimeout(resolve, 5))
    })
    expect(audio).toHaveLength(0)
    await click("Слушать")
    await go("people")
    expect(host.querySelector(".zr-community h1")?.textContent).toBe("Люди")
    expect(host.querySelector(".lab-mini .zrd-art-cover")).toBeTruthy()
    await act(async()=>{location.hash="news"; window.dispatchEvent(new Event("hashchange"))})
    expect(host.querySelector(".zr-community h1")?.textContent).toBe("Новости сообщества")
    await go("radio")
    expect(host.querySelector(".radio-test h1")?.textContent).toBe("Прямой эфир")
    expect(audio).toHaveLength(1)
    expect(audio[0].src).toBe("/radio/first")
    expect(audio[0].paused).toBe(false)
  } finally { history.replaceState(null,"",location.pathname) }
})

it("при расхождении маркера не присваивает карточке неподтверждённый эфир", async () => {
  lab = false
  first = {...activeFirst, marker:"wrong"}
  await render()
  expect(host.querySelector(".radio-test")).toBeTruthy()
  expect(host.querySelector(".first-now")?.textContent).toContain("Север — Волна")
  expect(host.querySelector(".lab-server details")).toBeNull()
  expect(button("Оценить или оставить отзыв").disabled).toBe(true)
})

it("показывает карточку и выбор эфира зарегистрированному подписчику", async () => {
  groupBeta = true
  lab = false
  first = {...activeFirst,details:{track_id:"one",artist_id:"two",genre:"House",style:"Deep",bpm:122,key:"Am"}}
  await render()
  expect(host.querySelector(".first-now")?.textContent).toContain("House · Deep · 122 BPM · Am")
  expect(host.querySelector(".first-now .zrd-art-cover")).toBeTruthy()
  expect(host.querySelector(".lab-server details button .zrd-art-cover")).toBeTruthy()
  expect(host.querySelector('.first-now a')?.getAttribute("href")).toBe("#track/one/version/music-2")
  expect(button("Оценить или оставить отзыв").disabled).toBe(true)
  await click("№15 · Север — Волна")
  expect(host.querySelector("dialog h2")?.textContent).toContain("Север — Волна")
})

it("при задержке сохраняет наблюдавшиеся метаданные предыдущей версии", () => {
  const seen: any[] = []
  firstAir(activeFirst,seen)
  const uuid = "aaaa0000-0000-4000-8000-000000000001"
  const next = firstAir({...activeFirst,sequence:16,track_version_id:"music-1",
    marker:"16-music-1-"+uuid.replaceAll("-",""),playback_session_id:uuid,title:"Берег"},seen)
  expect(next.main?.history?.map(item=>item.caption)).toEqual(["Север — Берег","Север — Волна"])
  expect(firstAir({...activeFirst,active:false},seen)).toEqual({})
  expect(seen).toHaveLength(0)
})

it("запрашивает карточки станций без открытия аудиопотока",async()=>{
  lab=false
  await render()
  expect(host.textContent).not.toContain("Тест эфира")
  expect(queries).toBeGreaterThan(0)
  expect(audio).toHaveLength(0)
})

it("вход в бету без города показывает выбор города до доступа к плееру",async()=>{
  groupBeta=true
  city=null
  lab=false
  first=activeFirst
  await render()
  expect(host.textContent).toContain("Ваш город")
  expect(host.querySelector(".radio-test,.zr-tabs")).toBeNull()
  expect(queries).toBe(0)
  expect(audio).toHaveLength(0)
})

it("после запрета воспроизведения браузером разрешает повторить вручную",async()=>{
  groupBeta=true
  lab=false
  first=activeFirst
  vi.stubGlobal("Audio", class extends Media {
    constructor(){
      super()
      if(audio.length===1) this.play=async()=>{throw new DOMException("gesture","NotAllowedError")}
    }
  })
  await render()
  expect(audio).toHaveLength(0)
  await click("Слушать")
  expect(audio).toHaveLength(1)
  expect(audio[0].src).toBe("")
  await click("Повторить")
  expect(audio).toHaveLength(2)
  expect(audio[1].src).toBe("/radio/first")
  expect(audio[1].paused).toBe(false)
  await click("Пауза")
  expect(audio[1].paused).toBe(true)
})

it.each(["owner","admin","user","moderator"])("открывает три карточки без автозвука и без панели для %s",async staff=>{
  role=staff
  groupBeta=true
  lab=false
  first=activeFirst
  await render()
  expect(audio).toHaveLength(0)
  expect(host.textContent).toContain("Прямой эфир")
  expect(host.querySelectorAll("[data-station]")).toHaveLength(3)
  expect(host.textContent).not.toContain("Модерация треков")
  expect(host.querySelector('a[href="#library/search"]')).toBeTruthy()
})

it("не предлагает вымышленные станции при пустом ответе", async () => {
  lab = false
  await render()
  expect(host.querySelector(".radio-test")).toBeTruthy()
  expect(host.textContent).toContain("Сейчас нет станций в эфире")
  expect(host.textContent).not.toContain("Станция A")
  expect(button("Слушать").disabled).toBe(true)
  expect(audio).toHaveLength(0)
})

it("проигрывает только доступные станции сервера через относительный путь", async () => {
  lab = false
  live = {"rock-12":{state:"live",name:"Рок"}, "новая волна":{state:"live"}, silent:{state:"unavailable"},
    "../other":{state:"live"}, "https://example.invalid":{state:"live"}, "..":{state:"live"}}
  await render()
  expect(host.querySelector(".radio-test")).toBeTruthy()
  expect(host.querySelectorAll(".lab-stations button")).toHaveLength(2)
  expect(button("Рок").getAttribute("aria-pressed")).toBe("true")
  await click("Слушать")
  expect(audio[0].src).toBe("/radio/rock-12")
  await click("новая волна")
  expect(audio[0].paused).toBe(true)
  expect(audio[1].src).toBe("/radio/" + encodeURIComponent("новая волна"))
})

it("после смены аккаунта запрещает перенос запроса, ждёт возврат исходного аккаунта и подтверждение", async () => {
  lab = false
  live = {"station-17":{...record,state:"live",history:[record]}}
  await render()
  expect(host.querySelector(".radio-test")).toBeTruthy()
  await click("№15 · music-2")
  await explainLike()
  expect(writes).toHaveLength(0)
  await click("Отправить")
  expect(writes).toHaveLength(1)
  account = "different"
  await click("Войти повторно")
  expect(host.textContent).toContain("Не удалось подтвердить исходную учётную запись")
  expect(writes).toHaveLength(1)
  account = "first"
  await click("Войти повторно")
  expect(writes).toHaveLength(1)
  await click("Подтвердить повтор")
  expect(writes).toEqual([writes[0],writes[0]])
  expect(writes[0]).toMatchObject({station_id:"station-17",track_version_id:"music-2",selection:"history"})
  expect(host.textContent).toContain("Отклик сохранён.")
})

it.each([404,503])("показывает команду запуска при HTTP %i без имитации эфира", async code => {
  status = code
  await render()
  expect(host.textContent).toContain("docker compose --profile radio up -d --build preview")
  expect(host.textContent).not.toContain("tone-440")
  expect(button("Слушать").disabled).toBe(true)
  status = 200
  await click("Проверить снова")
  expect(host.textContent).toContain("tone-440")
  expect(audio).toHaveLength(0)
})

it("закрывает старый источник, сохраняет звук при навигации и возвращается к live", async () => {
  await render()
  expect(queries).toBeGreaterThan(0)
  expect(audio).toHaveLength(0)
  await click("Слушать")
  expect(audio[0].src).toBe("/radio/test-a")
  expect(host.textContent).toContain("Анализатор недоступен")
  await act(async()=>host.querySelector<HTMLAnchorElement>('.zr-tabs a[href="#cabinet"]')!.click())
  expect(audio[0].paused).toBe(false)
  expect(host.querySelector(".lab-mini")).toBeTruthy()
  await act(async()=>host.querySelector<HTMLAnchorElement>('.zr-tabs a[href="#radio"]')!.click())
  expect(audio).toHaveLength(1)
  await click("Станция B")
  expect(audio[0].src).toBe("")
  expect(audio[0].load).toHaveBeenCalledOnce()
  expect(audio[1].src).toBe("/radio/test-b")
  expect(host.textContent).toContain("tone-880")
  await act(async () => audio[0].onerror())
  expect(audio[1].paused).toBe(false)
  await click("Пауза")
  expect(audio[1].src).toBe("")
  await click("Слушать")
  expect(audio[2].src).toBe("/radio/test-b")
  await click("Переподключиться")
  expect(audio[2].src).toBe("")
  expect(audio[3].src).toBe("/radio/test-b")
  await act(async () => audio[3].onerror())
  expect(audio[3].src).toBe("")
  expect(host.textContent).toContain("Поток прерван")
  await click("Повторить")
  expect(audio[4].src).toBe("/radio/test-b")
})

it("измеряет пик FFT без подстановки частоты из метаданных", () => {
  const bins = new Uint8Array(2048)
  expect(spectrum(bins,48000).hz).toBeNull()
  bins[75] = 193
  expect(spectrum(bins,48000).hz).toBe(879)
  expect(Math.max(...spectrum(bins,48000).bars)).toBe(193)
})
