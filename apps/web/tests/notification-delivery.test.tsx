import { act } from "react"
import { createRoot } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { Notifications } from "../src/Notifications"
import type { Session } from "../src/api"

const happened_at = "2026-12-15T00:00:00Z"
const event = {id:"response_state:38ce5ed8-62ca-4b79-bee5-cf4ce513eac8", kind:"response_accepted",
  title:"Совместная запись", href:"#collaboration", read_at:null, happened_at}
const preferences = {revision:0, categories:{moderation:true, feedback:true, radio:true,
  subscription:true, collaboration:true, ratings:true, requests:true},
  quiet:"always", quiet_from:"22:00", quiet_until:"08:00", timezone:"Europe/Samara"}

function button(host:HTMLElement, name:string) {
  const found = [...host.querySelectorAll("button")].find(node => node.textContent === name)
  if (!found) throw new Error("Missing notification control: " + name)
  return found
}

beforeEach(() => vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true))
afterEach(() => vi.unstubAllGlobals())

it("оставляет уведомления в тихие часы и подтверждает чтение нужного события", async () => {
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path:string, _method?:string) => path.startsWith("notifications/read/") ? {read:true}
    : {items:[event], before:null, unread:1, quiet_supported:true, quiet_now:true, preferences})
  const session:Session = {api:api as Session["api"], me:{role:"user",city_id:"city"}, lab:false}
  try {
    await act(async () => root.render(<Notifications session={session}/>))
    expect(host.textContent).toContain("Режим «Не беспокоить» включён")
    expect(host.textContent).not.toContain("Непрочитанных: 1")
    expect(host.textContent).toContain("Отклик принят")
    expect(host.querySelector('a[href="#collaboration"]')?.textContent).toBe("Открыть")
    await act(async () => button(host,"Отметить прочитанным").click())
    expect(api).toHaveBeenLastCalledWith("notifications/read/" + encodeURIComponent(event.id), "PUT")
    expect(host.querySelector("article small")?.textContent).toBe("Прочитано")
  } finally {await act(async () => root.unmount()); host.remove()}
})

it("отображает новые подписки и подтверждённое ожидание первого эфира", async () => {
  const host = document.createElement("div")
  const root = createRoot(host)
  const api = vi.fn(async () => ({items:[
    {...event,id:"review:1",kind:"approved",title:"Трек автора",href:"#upload",waiting_for_first_air:true},
    {...event,id:"interest_post:2",kind:"interest_post",title:"Следующий релиз",href:"#releases"}
  ], before:null, unread:2, quiet_supported:true, quiet_now:false, preferences}))
  const session:Session = {api:api as Session["api"], me:{role:"user",city_id:"city"}, lab:false}
  try {
    await act(async () => root.render(<Notifications session={session}/>))
    expect(host.textContent).toContain("Ожидает первого эфира")
    expect(host.textContent).toContain("Новая публикация по подписке")
    expect(host.querySelector('a[href="#releases"]')?.textContent).toBe("Открыть")
    expect(host.textContent).not.toContain("Время премьеры")
  } finally {await act(async () => root.unmount())}
})
