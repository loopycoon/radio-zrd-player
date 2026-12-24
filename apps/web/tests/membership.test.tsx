import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { App } from "../src/App"
import { MEMBERSHIP_TIMEOUT_MS } from "../src/api"
import { inviteLink } from "../src/Membership"

const initial = {
  membership_required:true, membership_state:"missing", check_token:"first-check", retry_after:null,
  communities:[
    {label:"Сообщество 1",invite_url:"https://t.me/+Example-1",member:false},
    {label:"Сообщество 2",invite_url:"https://t.me/joinchat/Example_2",member:false}
  ]
}
const member = {access_token:"accepted", account_id:"same", me:{role:"user",city_id:"city"}}
const record = {sequence:7,version_id:"music-1",airing_id:"f".repeat(32)}
const summary = {likes:0,dislikes:0,comments:[]}
const open = vi.fn()
const pause = vi.fn()
let host: HTMLDivElement
let root: Root
let launch: object[]
let rechecks: object[]
let bodies: object[]
let reads: string[]
let votes: object[]
let access: (string | null)[]
let signals: AbortSignal[]

beforeEach(() => {
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  launch = [initial]
  rechecks = []
  bodies = []
  reads = []
  votes = []
  access = []
  signals = []
  open.mockReset()
  pause.mockReset()
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("Telegram",{WebApp:{initData:"current-launch",ready:vi.fn(),expand:vi.fn(),openTelegramLink:open}})
  vi.stubGlobal("AudioContext",undefined)
  vi.stubGlobal("MediaSource",undefined)
  vi.stubGlobal("Audio",class {
    onplaying = () => {}
    play = async () => this.onplaying()
    pause = pause
    load = () => {}
    removeAttribute = () => {}
  })
  vi.stubGlobal("fetch",async (url:string, options:RequestInit) => {
    reads.push(url)
    if (url === "/lab/launch") return new Response(null,{status:404})
    if (url === "/api/v1/auth/telegram") {
      const next = launch.shift()
      return next instanceof Response ? next : Response.json(next)
    }
    if (url === "/api/v1/auth/membership") {
      access.push(new Headers(options.headers).get("Authorization"))
      if (options.signal) signals.push(options.signal)
      bodies.push({method:options.method,data:JSON.parse(String(options.body))})
      const next = rechecks.shift()
      if (next instanceof Error) throw next
      return next instanceof Response || next instanceof Promise ? next : Response.json(next)
    }
    if (url.startsWith("/api/v1/cities?")) return Response.json({items:[]})
    if (url === "/api/v1/radio/on-air") return Response.json({rock:{...record,state:"live",history:[record]}})
    if (url === "/api/v1/feedback?track_version_id=music-1&include_vote=true") return Response.json(summary)
    if (url === "/api/v1/feedback") {
      const body = JSON.parse(String(options.body))
      votes.push(body)
      if (votes.length === 1) return Response.json({}, {status:401})
      return Response.json({...summary,...body,likes:1})
    }
    throw new Error("unexpected resource")
  })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const render = () => act(async () => root.render(<App/>))
const button = (name: string) =>
  [...host.querySelectorAll("button")].find(el => el.textContent?.trim() === name)!
const click = (name:string) => act(async () => button(name).click())
const airTab = () => host.querySelector('nav.zr-tabs a[href="#radio"][aria-current="page"]')
const submit = "Проверить подписку"
const links = () => [...host.querySelectorAll<HTMLAnchorElement>(".membership-link[href]")]

it("ведёт в канал из Telegram и проверяет только серверный статус подписки", async () => {
  const channel = {label:"Канал RADIO ZRD", invite_url:"https://t.me/+ExampleChannel", member:false, kind:"channel"}
  const gate = {...initial, communities:[channel]}
  launch = [gate]
  rechecks = [gate,{...member,me:{role:"user",city_id:"city",group_beta:true,profile_ready:true}}]
  await render()
  expect(host.querySelector("h1")?.textContent).toBe("Подпишитесь на канал")
  expect(host.textContent).toContain(channel.label)
  expect(host.textContent).toContain("Вы ещё не подписались")
  expect(host.textContent).not.toContain("Основная группа")
  expect(links()[0].textContent).toBe("Подписаться")
  await act(async () => links()[0].click())
  expect(open).toHaveBeenCalledWith(channel.invite_url)
  expect(bodies).toHaveLength(0)
  expect(host.querySelector(".radio-test")).toBeNull()
  await click(submit)
  expect(host.textContent).toContain("Для входа подтвердите подписку на канал.")
  expect(host.querySelector(".radio-test")).toBeNull()
  await click(submit)
  expect(host.textContent).toContain("Подписка подтверждена")
  expect(host.querySelector(".radio-test")).not.toBeNull()
  expect(bodies).toEqual(Array(2).fill({method:"POST",data:{check_token:gate.check_token}}))
})

it("требует основную группу и открывает эфир только после подтверждения сервера", async () => {
  const one = {...initial,communities:[initial.communities[0]]}
  launch = [one]
  rechecks = [{...one,membership_state:"unavailable",
    communities:[{...initial.communities[0],member:null,invite_url:null}]},member]
  await render()
  expect(host.textContent).toContain("Основная группа")
  expect(host.textContent).toContain("0 из 1")
  expect(links().map(el => el.href)).toEqual([initial.communities[0].invite_url])
  await act(async () => links()[0].click())
  expect(open).toHaveBeenCalledWith(initial.communities[0].invite_url)
  expect(bodies).toHaveLength(0)
  expect(airTab()).toBeNull()
  expect(host.querySelector(".radio-test")).toBeNull()
  await click(submit)
  expect(host.textContent).toContain("Статус неизвестен")
  expect(links()).toHaveLength(0)
  expect(airTab()).toBeNull()
  expect(host.querySelector(".radio-test")).toBeNull()
  await click(submit)
  expect(host.textContent).toContain("Подписка подтверждена")
  expect(host.textContent).not.toContain("Обе подписки подтверждены")
  expect(airTab()).toBeTruthy()
  expect(host.querySelector(".radio-test")).not.toBeNull()
})

it.each([0,3])("отклоняет ответ с недопустимым числом сообществ %i", async count => {
  launch = [{...initial,communities:Array(count).fill(initial.communities[0])}]
  await render()
  expect(host.textContent).toContain("Сервер не подтвердил вход")
  expect(airTab()).toBeNull()
  expect(host.querySelector(".radio-test")).toBeNull()
})

it("не пропускает к городу до двух подписок, проверяет только последний ключ без bearer и повторного initData", async () => {
  rechecks = [
    {...initial,check_token:"second-check",communities:[{...initial.communities[0],member:true},initial.communities[1]]},
    {...member,me:{role:"user",city_id:null}}
  ]
  await render()
  expect(host.textContent).toContain("Вступите в оба сообщества")
  expect(host.textContent).not.toContain("Ваш город")
  expect(host.innerHTML).not.toContain("first-check")
  expect(reads).toEqual(["/lab/launch","/api/v1/auth/telegram"])
  expect(links().map(el => el.text)).toEqual(["Вступить","Вступить"])
  await act(async () => links()[0].click())
  expect(open).toHaveBeenCalledWith(initial.communities[0].invite_url)
  expect(bodies).toHaveLength(0)
  await click(submit)
  expect(host.textContent).toContain("Подписка подтверждена")
  expect(links().map(el => el.text)).toEqual(["Открыть","Вступить"])
  expect(airTab()).toBeNull()
  expect(host.querySelector(".radio-test")).toBeNull()
  await click(submit)
  expect(host.textContent).toContain("Обе подписки подтверждены")
  expect(host.textContent).toContain("Ваш город")
  expect(airTab()).toBeNull()
  expect(reads).not.toContain("/api/v1/radio/on-air")
  expect(bodies).toEqual(["first-check","second-check"].map(check_token => ({method:"POST",data:{check_token}})))
  expect(access).toEqual([null,null])
  expect(reads.filter(x => x.endsWith("/auth/telegram"))).toHaveLength(1)
  expect(localStorage.length + sessionStorage.length).toBe(0)
})

it("оставляет безопасную ссылку без SDK и не принимает чужие адреса, действия и номера телефонов", async () => {
  for (const bad of ["https://t.me/+79000000000","https://t.me/proxy","https://t.me/SHARE",
    "http://t.me/example","https://t.me@example.invalid/ok","https://t.me.evil/other",
    "https://t.me/example?start=tracking","https://t.me/example#abc","https://t.me/%2Fexample",
    "https://t.me/joinchat/","https://t.me/example\n","https://t.me/+"+"a".repeat(260),null,42]) {
    expect(inviteLink(bad)).toBeUndefined()
  }
  window.Telegram!.WebApp!.openTelegramLink = undefined
  launch = [{...initial,communities:[{...initial.communities[0],invite_url:"https://t.me/radio_example"},
    {...initial.communities[1],invite_url:"https://t.me.evil/abc"}]}]
  await render()
  expect(links()).toHaveLength(1)
  expect(links()[0].href).toBe("https://t.me/radio_example")
  expect(links()[0].rel).toContain("noreferrer")
  expect(links()[0].target).toBe("_blank")
  expect(button("Вступить").disabled).toBe(true)
  expect(host.textContent).toContain("Ссылка недоступна")
})

it("не создаёт ссылки сам и ждёт указанную сервером паузу без автоматической отправки", async () => {
  vi.useFakeTimers({toFake:["Date","setInterval","clearInterval"]})
  launch = [{...initial,membership_state:"unavailable",retry_after:3,
    communities:initial.communities.map(row => ({...row,invite_url:null,member:null}))}]
  rechecks = [member]
  await render()
  expect(host.textContent).toContain("Статус неизвестен")
  expect(host.querySelectorAll(".membership-link:disabled")).toHaveLength(2)
  expect(button(submit).disabled).toBe(true)
  await click(submit)
  await act(async () => {await vi.advanceTimersByTimeAsync(3000)})
  expect(bodies).toHaveLength(0)
  expect(button(submit).disabled).toBe(false)
  await click(submit)
  expect(airTab()).toBeTruthy()
  expect(host.querySelector(".radio-test")).not.toBeNull()
})

it("после истечения ключа просит открыть Mini App заново, без повтора авторизации", async () => {
  rechecks = [Response.json({}, {status:401})]
  await render()
  await click(submit)
  expect(button(submit).disabled).toBe(true)
  expect(host.textContent).toContain("заново откройте Mini App")
  expect(button("Повторить вход")).toBeUndefined()
  await click(submit)
  expect(reads).toEqual(["/lab/launch","/api/v1/auth/telegram","/api/v1/auth/membership"])
})

it("сохраняет экран при сбое сети и допускает одну проверку за раз", async () => {
  let resolve!: (reply:Response) => void
  const deferred = new Promise<Response>(done => {resolve=done})
  rechecks = [new TypeError("offline"),deferred]
  await render()
  await click(submit)
  expect(host.textContent).toContain("Проверка не удалась")
  await act(async () => {button(submit).click(); button(submit).click()})
  expect(button("Проверяем подписки…").disabled).toBe(true)
  expect(bodies).toHaveLength(2)
  expect(bodies[0]).toEqual(bodies[1])
  await act(async () => resolve(Response.json(member)))
  expect(airTab()).toBeTruthy()
  expect(host.querySelector(".radio-test")).not.toBeNull()
})

it.each(["visibilitychange", "pageshow"])("снимает просроченное ожидание после %s и игнорирует старый ответ", async event => {
  vi.useFakeTimers({toFake:["Date"]})
  let first!: (response: Response) => void
  let second!: (response: Response) => void
  rechecks = [new Promise<Response>(resolve => first = resolve),new Promise<Response>(resolve => second = resolve)]
  await render()
  await click(submit)
  expect(button("Проверяем подписки…").disabled).toBe(true)
  expect(signals[0].aborted).toBe(false)
  vi.setSystemTime(Date.now() + MEMBERSHIP_TIMEOUT_MS + 1)
  await act(async () => (event === "pageshow" ? window : document).dispatchEvent(new Event(event)))
  expect(signals[0].aborted).toBe(true)
  expect(button(submit).disabled).toBe(false)
  expect(host.textContent).toContain("Сервер не ответил вовремя")
  expect(bodies).toHaveLength(1)
  await click(submit)
  await act(async () => first(Response.json(member)))
  expect(button("Проверяем подписки…").disabled).toBe(true)
  expect(airTab()).toBeNull()
  expect(host.querySelector(".radio-test")).toBeNull()
  expect(signals[1].aborted).toBe(false)
  await act(async () => second(Response.json(member)))
  expect(airTab()).toBeTruthy()
  expect(host.querySelector(".radio-test")).not.toBeNull()
  expect(bodies[0]).toEqual(bodies[1])
})

it("обновляет отображение серверной паузы при возврате из группы", async () => {
  vi.useFakeTimers({toFake:["Date"]})
  launch = [{...initial, retry_after:3}]
  await render()
  expect(button(submit).disabled).toBe(true)
  vi.setSystemTime(Date.now() + 4000)
  await act(async () => window.dispatchEvent(new Event("pageshow")))
  expect(button(submit).disabled).toBe(false)
  expect(bodies).toHaveLength(0)
})

it("проверяет время ответа, даже если WebView ещё не доставил событие возврата", async () => {
  vi.useFakeTimers({toFake:["Date"]})
  let resolve!: (response: Response) => void
  rechecks = [new Promise<Response>(done => resolve = done)]
  await render()
  await click(submit)
  vi.setSystemTime(Date.now() + MEMBERSHIP_TIMEOUT_MS + 1)
  await act(async () => resolve(Response.json(member)))
  expect(signals[0].aborted).toBe(true)
  expect(button(submit).disabled).toBe(false)
  expect(airTab()).toBeNull()
  expect(host.querySelector(".radio-test")).toBeNull()
})

it("показывает только проверенный код запроса и подсказывает повторный запуск после истечения", async () => {
  const start = "d3cdc72a-2db1-418d-b3c7-724290541b52"
  const expired = "1bb54db0-a5f7-46f8-b2c0-8122c15f4147"
  launch = [Response.json(initial, {headers:{"X-Request-ID":start}})]
  rechecks = [Response.json({error:{request_id:expired,message:"raw-private-content",code:"invalid_session"}},
    {status:401,headers:{"X-Request-ID":"do-not-echo"}})]
  await render()
  expect(host.querySelector(".membership-panel code")?.textContent).toBe(start)
  await click(submit)
  expect(host.querySelector(".membership-panel code")?.textContent).toBe(expired)
  expect(host.textContent).not.toContain("do-not-echo")
  expect(host.textContent).not.toContain("raw-private-content")
  expect(host.textContent).not.toContain("first-check")
  expect(host.textContent).toContain("заново откройте Mini App")
  expect(button(submit).disabled).toBe(true)
})

it("запрашивает статус при каждом новом запуске даже после успешного входа", async () => {
  launch = [member,initial]
  await render()
  expect(airTab()).toBeTruthy()
  expect(host.querySelector(".radio-test")).not.toBeNull()
  await act(async () => root.unmount())
  root = createRoot(host)
  await render()
  expect(airTab()).toBeNull()
  expect(host.querySelector(".radio-test")).toBeNull()
  expect(button(submit)).toBeTruthy()
  expect(reads.filter(x => x.endsWith("/auth/telegram"))).toHaveLength(2)
})

it("останавливает радио и возвращает прежнюю форму отзыва после подтверждения двух подписок", async () => {
  launch = [member,initial]
  rechecks = [initial,member]
  await render()
  expect(airTab()).toBeTruthy()
  await click("Слушать")
  await click("№7 · music-1")
  await click("Лайк")
  const field = host.querySelector("textarea")!
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,"Тестовый отзыв")
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await click("Отправить")
  await click("Войти повторно")
  expect(pause).toHaveBeenCalledOnce()
  expect(host.querySelector("dialog")?.open).toBe(false)
  expect(button("Вернуться")).toBeUndefined()
  expect(button(submit)).toBeTruthy()
  await click(submit)
  expect(votes).toHaveLength(1)
  expect(button("Подтвердить повтор")).toBeUndefined()
  await click(submit)
  expect(votes).toHaveLength(1)
  expect(host.querySelector("dialog")?.open).toBe(true)
  expect(host.querySelector("textarea")?.value).toBe("Тестовый отзыв")
  expect(button("Слушать")).toBeTruthy()
  await click("Подтвердить повтор")
  expect(votes).toEqual([votes[0],votes[0]])
  expect(votes[0]).toMatchObject({comment:"Тестовый отзыв",playback_session_id:record.airing_id})
})

it("не восстанавливает отзыв для другого аккаунта после подписки", async () => {
  launch = [member,initial]
  rechecks = [{...member,account_id:"other"}]
  await render()
  expect(airTab()).toBeTruthy()
  await click("№7 · music-1")
  await click("Лайк")
  const field=host.querySelector("textarea")!
  expect(button("Отправить").disabled).toBe(true)
  await act(async()=>{
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,"Нравится объёмный бас и живая партия ударных.")
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await click("Отправить")
  await click("Войти повторно")
  await click(submit)
  expect(host.textContent).toContain("Не удалось подтвердить исходную учётную запись")
  expect(button(submit).disabled).toBe(true)
  expect(host.querySelector("dialog")?.open).toBe(false)
  expect(votes).toHaveLength(1)
})
