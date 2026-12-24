import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { Session } from "../src/api"
import { Projects } from "../src/Projects"
import { focusNotice } from "../src/noticeFocus"
import { NotificationBell, Notifications } from "../src/Notifications"

const event = {
  id: "review:42b3adad-b558-48f0-aa92-173a65719497", title: "Трек", kind: "approved",
  happened_at: "2026-12-15T00:00:00Z", read_at: null, href: "#upload"
}
const preferences = {
  revision: 0, categories: {moderation: true, feedback: true, radio: true},
  quiet: "off", quiet_from: "22:00", quiet_until: "08:00", timezone: "Europe/Moscow"
}
let host: HTMLDivElement, root: Root

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

function click(name: string) {
  return act(async () => {
    const button = [...host.querySelectorAll("button")].find(node => node.textContent?.trim() === name)
    if (!button) throw new Error("Missing button " + name)
    button.click()
  })
}

it("показывает своё уведомление, относительную ссылку и отметку о прочтении", async () => {
  const api = vi.fn(async (path: string) => {
    if (path === "notifications?unread=false") return {
      items: [event, {...event, id: "external", href: "https://example.invalid/"}], unread: 2,
      quiet_now: false, quiet_supported: true, preferences
    }
    if (path.startsWith("notifications/read/")) return {read: true}
    throw new Error("Unexpected route")
  })
  const session: Session = {api, lab: false, me: {role: "user", city_id: "city"}}
  await act(async () => root.render(<Notifications session={session}/>))
  expect(host.textContent).toContain("Непрочитанных: 2")
  expect(host.querySelectorAll("a[href='#upload']")).toHaveLength(1)
  expect(host.querySelectorAll("a[href^='https:']")).toHaveLength(0)
  await click("Отметить прочитанным")
  expect(api).toHaveBeenCalledWith("notifications/read/" + encodeURIComponent(event.id), "PUT")
  expect(host.textContent).toContain("Прочитано")
  expect(host.textContent).toContain("Непрочитанных: 1")
})

it("скрывает счётчик в режиме тишины и отправляет личные настройки", async () => {
  const api = vi.fn(async (path: string) => {
    if (path === "notifications?unread=false") return {items: [event], unread: 1,
      quiet_now: true, quiet_supported: true, preferences: {...preferences, quiet: "always"}}
    if (path === "notifications/preferences") return {revision: 1}
    throw new Error("Unexpected route")
  })
  const session: Session = {api, lab: false, me: {role: "user", city_id: "city"}}
  await act(async () => root.render(<><NotificationBell session={session}/><Notifications session={session}/></>))
  expect(host.querySelector("b[aria-label]")).toBeNull()
  expect(host.textContent).toContain("Не беспокоить")
  expect(host.textContent).not.toContain("Непрочитанных:")
  await click("Настройки")
  await act(async () => host.querySelector<HTMLInputElement>("input[type=checkbox]")!.click())
  await click("Сохранить настройки")
  expect(api).toHaveBeenCalledWith("notifications/preferences", "PUT", {
    ...preferences, quiet: "always", categories: {...preferences.categories, moderation: false}
  })
})

it("группирует уведомления по дате, не дублирует страницы и передаёт фокус только один раз", async () => {
  const focus = event.id.slice(7)
  const project = {...event, href:"#projects", kind:"project_review", focus}
  const api = vi.fn(async (path:string) => {
    if(path.startsWith("notifications?")) {
      const more = path.includes("&before=")
      return {items:more?[project,{...project,id:"older",happened_at:"2026-12-12T00:00:00Z"}]:[project],
        unread:2, quiet_now:false, preferences, before:more?null:"older"}
    }
    if(path.startsWith("notifications/read/"))return {read:true}
    if(path.startsWith("projects?"))return {items:[]}
    throw new Error("Unexpected route")
  })
  const session:Session = {api,lab:false,me:{role:"user",city_id:"city"}}
  await act(async ()=>root.render(<><NotificationBell session={session}/><Notifications session={session}/></>))
  expect(host.querySelector("b[aria-label]")?.textContent).toBe("2")
  await click("Показать ещё")
  expect(host.querySelectorAll("article")).toHaveLength(2)
  expect(host.querySelectorAll("section > h2")).toHaveLength(2)
  const link=host.querySelector<HTMLAnchorElement>("a[href='#projects']")!
  link.addEventListener("click",e=>e.preventDefault())
  await act(async ()=>link.click())
  expect(host.querySelector("b[aria-label]")?.textContent).toBe("1")
  await act(async ()=>root.render(<Projects session={session}/>))
  expect(api).toHaveBeenLastCalledWith("projects?tab=incoming&offset=0&project_id="+focus)
  await click("Все проекты")
  expect(api).toHaveBeenLastCalledWith("projects?tab=incoming&offset=0")
  await act(async ()=>root.render(null))
  await act(async ()=>root.render(<Projects session={session}/>))
  expect(host.textContent).not.toContain("Все проекты")
})

it("не передаёт служебный ID другой сессии и отбрасывает подстановку параметров", async () => {
  const api=vi.fn(async () => ({items:[]}))
  const session:Session={api,lab:false,me:{role:"user",city_id:"city"}}
  const notice={href:"#projects",kind:"project_review",focus:event.id.slice(7)}
  focusNotice(session,notice)
  await act(async ()=>root.render(<Projects session={{...session}}/>))
  expect(api).toHaveBeenLastCalledWith("projects?tab=incoming&offset=0")
  await act(async ()=>root.render(null))
  focusNotice(session,{...notice,focus:notice.focus+"&tab=moderate"})
  await act(async ()=>root.render(<Projects session={session}/>))
  expect(api).toHaveBeenLastCalledWith("projects?tab=incoming&offset=0")
})
