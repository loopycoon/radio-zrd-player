import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { Forum } from "../src/Forum"
import type { Session } from "../src/api"

const initial = {
  revision: 0, queue_enabled: false, bindings: {}, forum_id: -1000000008102, queue: [],
  delivery: "disabled", topic_verification: "unconfirmed"
}
const id = "11b9fd41-0625-4d3c-9a20-81aae1333665"
const item = {id, title: "Трек"}
const preview = {kind: "airing", source_key: id, text: "Группа — Трек", binding: "airing:main",
  forum_id: initial.forum_id, launch_url: "https://t.me/radio_zrd_example_bot?startapp",
  thread_id: 42, revision: 1, digest: "a".repeat(64)}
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

function button(name: string) {
  const found = [...host.querySelectorAll("button")].find(node => node.textContent?.trim() === name)
  if (!found) throw new Error("Missing button " + name)
  return found
}
const click = (name: string) => act(async () => button(name).click())

it("управление привязками доступно владельцу и не обещает доставку", async () => {
  const api = vi.fn(async (path: string) => {
    if (path === "forum") return initial
    if (path === "forum/settings") return {...initial, revision: 1, bindings: {"airing:main": 42}}
    if (path === "forum/sources?kind=airing") return {items: [item]}
    throw new Error("Unexpected route")
  })
  const session: Session = {api, lab: false, me: {role: "owner", city_id: "city"}}
  await act(async () => root.render(<Forum session={session}/>))
  expect(host.textContent).toContain("Привязки тем не проверены")
  await click("Добавить привязку")
  await act(async () => {
    const field = host.querySelector<HTMLInputElement>("input[autocomplete=off]")!
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, "42")
    field.dispatchEvent(new Event("input", {bubbles: true}))
  })
  await click("Сохранить привязки")
  expect(api).toHaveBeenCalledWith("forum/settings", "PUT",
    {revision: 0, queue_enabled: false, bindings: [{key: "airing:main", thread_id: 42}]})
  expect(host.textContent).toContain("Привязки сохранены.")
})

it("администратор ставит только готовый предпросмотр в локальную очередь", async () => {
  let queued = false
  const api = vi.fn(async (path: string) => {
    if (path === "forum") return {...initial, queue_enabled: true, revision: 1,
      queue: queued ? [{id, card: preview, state: "queued"}] : []}
    if (path === "forum/sources?kind=airing") return {items: [item]}
    if (path === "forum/preview") return preview
    if (path === "forum/queue") {
      queued = true
      return {id}
    }
    throw new Error("Unexpected route")
  })
  const session: Session = {api, lab: false, me: {role: "admin", city_id: "city"}}
  await act(async () => root.render(<Forum session={session}/>))
  expect(host.querySelector("form")).toBeNull()
  await act(async () => {
    const select = [...host.querySelectorAll("select")].find(node => node.options[1]?.value === id)!
    select.value = id
    select.dispatchEvent(new Event("change", {bubbles: true}))
  })
  await click("Предпросмотр")
  expect(host.textContent).toContain("Группа — Трек")
  await click("Сохранить в очереди")
  expect(api).toHaveBeenCalledWith("forum/queue", "POST", {kind: "airing", source: id, digest: preview.digest})
  expect(host.textContent).toContain("Запись добавлена в локальную очередь.")
  expect(host.textContent).toContain("В очереди")
})
