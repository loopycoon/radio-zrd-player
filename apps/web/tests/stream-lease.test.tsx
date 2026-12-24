import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { PersonalRadio } from "../src/PersonalRadio"
import { firstAir } from "../src/RadioTest"
import { newStreamLease, streamUrl } from "../src/streamLease"

const scope = "3a".repeat(16)
const activeFirst = {active: true, artist: "Север", title: "Волна", sequence: 15,
  marker: "15-music-2-" + "e".repeat(32), track_version_id: "music-2", playback_session_id: "e".repeat(32)}
const tunes = [
  {id: "version-1", track_id: "track-1", title: "Первая", artist: "Север"},
  {id: "version-2", track_id: "track-2", title: "Вторая", artist: "Юг"}
]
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
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it("сохраняет прежний URL при выключенной функции и тот же ID при повторе потока", () => {
  const off = firstAir(activeFirst, []).main
  expect(streamUrl("/radio/first", newStreamLease(off))).toBe("/radio/first")
  const on = firstAir({...activeFirst, single_stream: true, lease_scope: scope}, []).main
  const ticket = newStreamLease(on)
  expect(ticket?.scope).toBe(scope)
  const source = streamUrl("/radio/first", ticket)
  expect(source).toBe("/radio/first?lease=" + ticket!.id + "&scope=" + scope)
  expect(streamUrl("/radio/first", ticket)).toBe(source)
})

it("связывает автоматический переход персональной очереди с предыдущей сессией", async () => {
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined)
  const api = vi.fn(async (path: string) => {
    if (path === "radio/preferences") return {genres: [], styles: [], keys: [], filters: {},
      favorites: {}, recent: [], history: [], single_stream: true, lease_scope: scope}
    if (path === "radio/selection") return {items: tunes, total: tunes.length}
    throw new Error("Unexpected route")
  })
  await act(async () => root.render(<PersonalRadio api={api} back={() => {}}/>))
  await act(async () => {
    const form = host.querySelector("form")!
    form.dispatchEvent(new Event("submit", {bubbles: true, cancelable: true}))
  })
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="Воспроизвести Первая"]')!.click())
  const player = host.querySelector("audio")!
  const first = new URL(player.src)
  expect(first.pathname).toBe("/api/v1/radio/personal/version-1")
  expect(first.searchParams.get("lease")).toMatch(/^[a-f0-9-]{36}$/)
  expect(first.searchParams.get("scope")).toBe(scope)
  expect(first.searchParams.has("previous")).toBe(false)
  await act(async () => {
    Object.defineProperty(player, "ended", {value: true})
    player.dispatchEvent(new Event("ended", {bubbles: true}))
  })
  const second = new URL(player.src)
  expect(second.pathname).toBe("/api/v1/radio/personal/version-2")
  expect(second.searchParams.get("previous")).toBe(first.searchParams.get("lease"))
  expect(second.searchParams.get("lease")).not.toBe(first.searchParams.get("lease"))
})
