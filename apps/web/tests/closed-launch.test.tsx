import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { App } from "../src/App"
import { launch, showWebView } from "../src/api"

const signed = "user=%7B%22first_name%22%3A%22A%2BB%26C%22%7D&auth_date=1&hash=" + "a".repeat(64)
const fragment = "tgWebAppData=" + encodeURIComponent(signed)
const auth = "/api/v1/auth/telegram"
const request = vi.fn()
const postEvent = vi.fn()
let host: HTMLDivElement
let root: Root

beforeEach(() => {
  history.replaceState(null, "", "/closed/#tgWebAppVersion=8.0&" + fragment)
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  vi.stubGlobal("Telegram", undefined)
  vi.stubGlobal("TelegramWebviewProxy", {postEvent: postEvent.mockReset()})
  vi.stubGlobal("fetch", request.mockReset().mockImplementation(async (url: string) => {
    if (url === auth) return Response.json({
      access_token: "fixture", account_id: "one", me: {role:"owner",city_id:null}
    })
    if (url.startsWith("/api/v1/cities?")) return Response.json({items:[]})
    throw new Error("unexpected resource")
  }))
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  history.replaceState(null, "", "/")
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it("открывает Owner без SDK и AbortSignal.timeout, ничего не передаёт за пределы API", async () => {
  vi.stubGlobal("AbortSignal", {})
  showWebView()
  await act(async () => root.render(<App/>))
  expect(host.querySelector("main.onboard h1")?.textContent).toBe("Ваш город")
  expect(host.querySelector(".dashboard")).toBeNull()
  expect(host.querySelector('a[href="#manage"]')).toBeNull()
  expect(postEvent.mock.calls).toEqual([["web_app_ready", "{}"], ["web_app_expand", "{}"]])
  expect(request.mock.calls.map(([url]) => url)).toEqual([auth])
  const options = request.mock.calls[0][1]
  expect(options).toMatchObject({method:"POST",redirect:"error",cache:"no-store"})
  expect(JSON.parse(options.body)).toEqual({init_data:signed})
  expect(location.hash).toBe("")
  expect(document.documentElement.innerHTML).not.toContain("tgWebAppData")
  expect(document.querySelector("script[src*='telegram.org']")).toBeNull()
  expect(sessionStorage.length + localStorage.length).toBe(0)
  await act(async () => root.render(<App/>))
  expect(request.mock.calls.filter(([url]) => url === auth)).toHaveLength(1)
})

it("сохраняет штатный ready и не разрешает доступ по клиентской подписи при отказе сервера", async () => {
  const app = {initData:signed,ready:vi.fn(),expand:vi.fn()}
  vi.stubGlobal("Telegram", {WebApp:app})
  request.mockResolvedValueOnce(Response.json({}, {status:401}))
  showWebView()
  await act(async () => root.render(<App/>))
  expect(app.ready).toHaveBeenCalledOnce()
  expect(app.expand).toHaveBeenCalledOnce()
  expect(postEvent).not.toHaveBeenCalled()
  expect(host.textContent).toContain("Срок входа истёк")
  expect(host.querySelector("main.onboard,main.radio-test,.dashboard")).toBeNull()
  expect(host.querySelector('a[href="#manage"]')).toBeNull()
  expect(request).toHaveBeenCalledOnce()
})

it("передаёт только события готовности через мосты WebKit и desktop", () => {
  vi.stubGlobal("TelegramWebviewProxy", undefined)
  const postMessage = vi.fn()
  vi.stubGlobal("webkit", {messageHandlers:{performAction:{postMessage}}})
  showWebView()
  expect(postMessage.mock.calls).toEqual([
    [{eventName:"web_app_ready", eventData:"{}"}],
    [{eventName:"web_app_expand", eventData:"{}"}]
  ])
  vi.stubGlobal("webkit", undefined)
  const notify = vi.fn()
  vi.stubGlobal("external", {notify})
  showWebView()
  expect(notify.mock.calls.map(([payload]) => JSON.parse(payload))).toEqual([
    {eventType:"web_app_ready",eventData:{}},
    {eventType:"web_app_expand",eventData:{}}
  ])
  expect(request).not.toHaveBeenCalled()
})

it.each(["", fragment + "&" + fragment, "tgWebAppData=user%3D1",
  fragment + "%26hash%3D" + "b".repeat(64)])("не принимает пропуск или дублирование данных входа %#", async hash => {
  history.replaceState(null, "", "/closed/?other=value#" + hash)
  showWebView()
  await act(async () => root.render(<App/>))
  expect(host.querySelector("[role=alert]")).toBeTruthy()
  expect(postEvent.mock.calls[0]).toEqual(["web_app_ready","{}"])
  expect(request).not.toHaveBeenCalled()
  expect(location.hash).toBe("")
})

it("при неполном SDK и сбое сети показывает ошибку без второго запроса", async () => {
  vi.stubGlobal("Telegram", {WebApp:{ready() { throw new Error() }}})
  request.mockRejectedValueOnce(new TypeError("offline"))
  showWebView()
  await act(async () => root.render(<App/>))
  expect(postEvent.mock.calls[0]).toEqual(["web_app_ready","{}"])
  expect(host.textContent).toContain("Нет связи с сервером")
  expect(request).toHaveBeenCalledOnce()
})

it("не пытается войти под другим аккаунтом при расхождении SDK и фрагмента", async () => {
  vi.stubGlobal("Telegram", {WebApp:{initData:"other",ready:vi.fn(),expand:vi.fn()}})
  await expect(launch()).rejects.toMatchObject({status:400})
  expect(request).not.toHaveBeenCalled()
})

it.each([
  [401, "подпись Telegram недействительна"],
  [403, "список тестировщиков"],
  [429, "через 45 с"],
  [503, "Сервер RADIO ZRD временно недоступен"]
] as const)("объясняет ошибку входа %i без текста сервера", async (status, expected) => {
  request.mockResolvedValueOnce(Response.json({error:{message:"private-payload"}}, {
    status,headers:{"Retry-After":"45"}
  }))
  await act(async () => root.render(<App/>))
  expect(host.querySelector("[role=alert]")?.textContent).toContain(expected)
  expect(host.textContent).not.toContain("private-payload")
  expect(request).toHaveBeenCalledOnce()
})

it("отличает тайм-аут от отказа в доступе", async () => {
  request.mockRejectedValueOnce(new DOMException("private-payload", "TimeoutError"))
  await act(async () => root.render(<App/>))
  expect(host.textContent).toContain("не ответил вовремя")
  expect(host.textContent).not.toContain("private-payload")
})
