import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { VersionComments } from "../src/VersionComments"
import { RequestError, type Session } from "../src/api"

let root: Root
let host: HTMLDivElement
const call = vi.fn()
const session: Session = {api:call, lab:true, me:{role:"user",city_id:"city"}}
const cursor = "a".repeat(64)
const render = (version = "v1", initial = ["Первый"], next: string|null = cursor) =>
  act(async () => root.render(<VersionComments key={version} session={session} track="track-a"
    version={version} initial={initial} cursor={next}/>))
const click = () => act(async () => host.querySelector("button")!.click())

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host = document.createElement("div")
  root = createRoot(host)
  call.mockReset()
})
afterEach(async () => {
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})

it("запрашивает следующую страницу для текущей версии и сохраняет одинаковые отзывы", async () => {
  await render()
  call.mockResolvedValueOnce({comments:["Первый","<img src=x>"],next_cursor:"b".repeat(64)})
  await act(async () => {
    const more = host.querySelector("button")!
    more.click()
    more.click()
  })
  expect(call).toHaveBeenCalledTimes(1)
  expect(call).toHaveBeenCalledWith("music/tracks/track-a/comments?track_version_id=v1&cursor="+cursor)
  expect(host.querySelectorAll("p")).toHaveLength(3)
  expect(host.querySelector("img")).toBeNull()
  call.mockResolvedValueOnce({comments:["Последний"],next_cursor:null})
  await click()
  expect(host.querySelector("button")).toBeNull()
  expect(host.textContent).toContain("Последний")
})

it("после обрыва повторяет ту же страницу и не теряет ранее прочитанное", async () => {
  call.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({comments:["Далее"],next_cursor:null})
  await render()
  await click()
  expect(host.querySelector("[role=alert]")).not.toBeNull()
  expect(host.textContent).toContain("Первый")
  await click()
  expect(call.mock.calls[0]).toEqual(call.mock.calls[1])
  expect(host.querySelector("[role=alert]")).toBeNull()
  expect(host.textContent).toContain("Далее")
})

it.each([401,403,404])("убирает тексты после отказа в доступе %s", async status => {
  call.mockRejectedValueOnce(new RequestError(status,""))
  await render()
  await click()
  expect(host.textContent).not.toContain("Первый")
  expect(host.querySelector("[role=alert]")).not.toBeNull()
  expect(host.querySelector("button")).toBeNull()
})

it("при смене версии запоздалый ответ не попадает в другой список", async () => {
  let finish!: (value: unknown) => void
  call.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  await render()
  await click()
  await render("v2",["Новая версия"],null)
  await act(async () => finish({comments:["Устаревший ответ"],next_cursor:null}))
  expect(host.textContent).toContain("Новая версия")
  expect(host.textContent).not.toContain("Устаревший")
})
