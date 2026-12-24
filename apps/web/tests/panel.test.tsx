import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { App } from "../src/App"
import { rollbackPreview } from "../src/Panel"

const one = "radio.rotation_weights_percent.top"
const two = "radio.rotation_weights_percent.library"
const config = {
  revision: 2, values: { [one]: 30, [two]: 70, "uploads.time_zone":"Europe/Moscow" },
  time_zones: {"Europe/Moscow":"Москва","Asia/Kamchatka":"Петропавловск-Камчатский"},
  labels: { [one]: "Лучшие", [two]: "Библиотека", "uploads.time_zone":"Часовой пояс" }
}
const history = [
  { revision: 2, created_at: "2026-12-13T10:00:00Z", change_reason: "проверка", diff: {
    [one]: [25, 30], [two]: [75, 70] } },
  { revision: 1, created_at: "2026-12-13T09:00:00Z", change_reason: "первая", diff: {} }
]
let root: Root
let host: HTMLDivElement
const requests: {url: string, method: string, data?: any}[] = []
let owner = true
let onboarded = true
let stale = false
beforeEach(() => {
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  owner = onboarded = true
  stale = false
  requests.length = 0
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  vi.stubGlobal("fetch", async (url: string, opts: RequestInit) => {
    const data = opts.body ? JSON.parse(String(opts.body)) : undefined
    requests.push({url, method: opts.method ?? "GET", data})
    if (url === "/lab/launch") return Response.json({init_data: "synthetic"})
    const me = {role: owner ? "owner" : "user", city_id: onboarded ? "city" : null}
    if (url.endsWith("/auth/telegram")) return Response.json({access_token:"test-only", me})
    if ((opts.headers as any).Authorization !== "Bearer test-only") throw new Error("Missing session")
    if (url.includes("cursor=")) return Response.json({items:[
      {id:"next", canonical_name:"Новый",region_name:"Тестовый край"}
    ],next_cursor:null})
    if (url.includes("/cities?")) return Response.json({next_cursor:"00000000-0000-4000-8200-000000000033",items: [
      {id:"city", canonical_name:"Киров", region_name:"Кировская область"},
      {id:"other", canonical_name:"Киров", region_name:"Калужская область"}
    ]})
    if (url.endsWith("/me")) return Response.json({...me, city_id: data.city_id})
    if (url.endsWith("/history")) return Response.json({items: history})
    if (stale && opts.method === "PATCH") return Response.json({error: {code: "stale_revision"}}, {status:409})
    return Response.json(config)
  })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
const render = () => act(async () => {
  window.history.replaceState(null,"",owner?"/#manage":"/")
  root.render(<App/>)
})
function button(name: string) {
  const found = [...host.querySelectorAll("button")].find(b => b.textContent?.includes(name))
  if (!found) throw new Error("Missing button " + name)
  return found
}
const click = (name: string) => act(async () => button(name).click())
function write(node: Element, value: string) {
  return act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node),"value")!.set!.call(node,value)
    node.dispatchEvent(new Event("input",{bubbles:true}))
  })
}

it("требует ручного выбора города и не запрашивает настройки для User", async () => {
  onboarded = owner = false
  await render()
  await act(async () => { await new Promise(resolve => setTimeout(resolve,300)) })
  expect(button("Сохранить город").disabled).toBe(true)
  await click("Калужская")
  await click("Сохранить город")
  expect(requests.find(r=>r.method==="PATCH")).toMatchObject({url:"/api/v1/me", method:"PATCH", data:{city_id:"other"}})
  expect(host.textContent).toContain("Тест эфира")
  expect(requests.some(r => r.url.includes("admin"))).toBe(false)
  expect(document.querySelector("script[src*=telegram]")).toBeNull()
  expect(localStorage.length).toBe(0)
})

it("подгружает страницу городов по курсору, смена региона сбрасывает выдачу", async () => {
  onboarded = owner = false
  await render()
  await act(async () => { await new Promise(resolve => setTimeout(resolve,300)) })
  await click("Показать ещё")
  await act(async () => { await new Promise(resolve => setTimeout(resolve,30)) })
  expect(requests.at(-1)?.url).toBe("/api/v1/cities?q=&cursor=00000000-0000-4000-8200-000000000033")
  expect(host.textContent).toContain("Тестовый край")
  expect(host.textContent).toContain("Кировская область")
  expect(host.textContent).not.toContain("Показать ещё")
  await click("Тестовый край")
  await write(host.querySelector("input[type=search]")!,"Калужская область")
  await act(async () => { await new Promise(resolve => setTimeout(resolve,300)) })
  expect(requests.at(-1)?.url).toBe("/api/v1/cities?q=" + encodeURIComponent("Калужская область"))
  expect(host.textContent).not.toContain("Тестовый край")
  expect(button("Сохранить город").disabled).toBe(true)
})

it("проверяет сумму, причину и конфликт без перезаписи чужой версии", async () => {
  stale = true
  await render()
  const [a,b] = host.querySelectorAll("input[type=number]")
  await write(a,"40")
  expect(button("Проверить").disabled).toBe(true)
  await write(b,"60")
  await click("Проверить")
  expect(button("Подтвердить").disabled).toBe(true)
  await write(host.querySelector("textarea")!,"тест")
  await click("Подтвердить")
  expect(requests.at(-1)).toMatchObject({method:"PATCH",data:{
    expected_revision:2, patch:{[one]:40,[two]:60}, reason:"тест"
  }})
  expect(host.textContent).toContain("уже изменились")
  expect(host.querySelector("dialog")).toBeTruthy()
})

it("показывает обратный diff и требует подтверждения отката", async () => {
  await render()
  await click("История")
  await click("Вернуть версию 1")
  expect(host.querySelector("dialog")?.textContent).toContain("30 → 25")
  await write(host.querySelector("textarea")!,"вернуть")
  await click("Подтвердить")
  expect(requests.find(r => r.url.endsWith("/rollback"))?.data).toEqual({
    revision:1,expected_revision:2,reason:"вернуть"
  })
  expect(host.textContent).toContain("Изменения сохранены")
})

it("не прогнозирует откат при разрыве в истории", () => {
  expect(() => rollbackPreview(config, [history[1]], 1)).toThrow()
})

it("получает часовые пояса с сервера и отправляет смену суток только после подтверждения", async () => {
  await render()
  await click("Загрузки")
  const calendar = host.querySelector("select")!
  expect(calendar.value).toBe("Europe/Moscow")
  await act(async () => {
    calendar.value = "Asia/Kamchatka"
    calendar.dispatchEvent(new Event("change",{bubbles:true}))
  })
  await click("Проверить")
  expect(requests.some(r => r.method === "PATCH")).toBe(false)
  await write(host.querySelector("textarea")!,"смена суток")
  await click("Подтвердить")
  expect(requests.find(r => r.method === "PATCH")?.data).toEqual({
    expected_revision:2, patch:{"uploads.time_zone":"Asia/Kamchatka"}, reason:"смена суток"
  })
})
