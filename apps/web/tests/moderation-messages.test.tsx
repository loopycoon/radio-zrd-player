import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { TrackModeration, TrackUpload } from "../src/Tracks"
import type { Session } from "../src/api"

const requestId = "b9c4339e-6cc0-4845-9103-d1dd0fceb558"
const question = {id: requestId, kind: "clarification", message: "Подтвердите авторство записи."}
const track = {upload_id: "track-001", title: "Трек", artist: "Группа", genre: "Рок", style: "Инди",
  status: "pending", size_bytes: 32, duration_seconds: 30, self: false}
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

function enter(value: string) {
  return act(async () => {
    const textarea = host.querySelector("textarea")!
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(textarea, value)
    textarea.dispatchEvent(new Event("input", {bubbles: true}))
  })
}

it("просит обосновать запрос и показывает ожидание ответа", async () => {
  let asked = false
  const api = vi.fn(async (path: string) => {
    if (path === "moderation/tracks") return {
      moderation_messages: true, items: [{...track, messages: asked ? [question] : []}]
    }
    if (path === "moderation/tracks/" + track.upload_id) {
      asked = true
      return {status: "clarification"}
    }
    throw new Error("Unexpected route")
  })
  const session: Session = {api, lab: false, me: {role: "admin", city_id: "city"}}
  await act(async () => root.render(<TrackModeration session={session}/>))
  await act(async () => button("Запросить уточнения").click())
  expect(button("Подтвердить").disabled).toBe(true)
  await enter(question.message)
  await act(async () => button("Подтвердить").click())
  expect(api).toHaveBeenCalledWith("moderation/tracks/" + track.upload_id, "POST", {
    decision: "clarification", message: question.message, request_id: expect.any(String)
  })
  expect(host.textContent).toContain("Требуются уточнения")
  expect([...host.querySelectorAll("button")].some(node => node.textContent === "Одобрить")).toBe(false)
})

it("показывает ответ автора и причину отказа только в его заявке", async () => {
  const reply = {id: "response", kind: "answer", message: "Права подтверждены всеми участниками."}
  const why = {id: "rejection", kind: "rejected", message: "Ожидается отдельное согласие автора текста."}
  let answered = false
  const api = vi.fn(async (path: string) => {
    if (path === "uploads/options") return {artist: "Группа", city: "Ижевск", genres: [],
      max_file_bytes: 24_000_000, max_duration_seconds: 480, moderation_messages: true}
    if (path === "uploads/moderation") return {items: [{
      ...track, status: answered ? "rejected" : "pending", messages: answered ? [why, reply, question] : [question]
    }]}
    if (path === "uploads/" + track.upload_id + "/clarification") {
      answered = true
      return {status: "answered"}
    }
    throw new Error("Unexpected route")
  })
  const session: Session = {api, lab: false, me: {role: "user", city_id: "city"}}
  await act(async () => root.render(<TrackUpload session={session}/>))
  expect(host.textContent).toContain(question.message)
  await enter(reply.message)
  await act(async () => button("Отправить ответ").click())
  expect(api).toHaveBeenCalledWith("uploads/" + track.upload_id + "/clarification", "POST", {
    request_id: expect.any(String), message: reply.message, reply_to: requestId
  })
  expect(host.textContent).toContain("Причина отклонения")
  expect(host.textContent).toContain(why.message)
})
