import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { RadioTest } from "../src/RadioTest"
import { PREFERENCES_WAIT_MS, type PlayerPreferences } from "../src/playerPreferences"

const account = "42b3adad-b558-48f0-aa92-173a65719497"
const another = "5970a39d-8481-4c1b-b49c-bd08e5b68f84"
const endpoint = "radio/player-preferences"
const defaults: PlayerPreferences = {station_id: null, volume: 15, visualization: "off", autoplay: true}
const activeFirst = {active: true, artist: "Север", title: "Волна", sequence: 15,
  marker: "15-music-2-" + "e".repeat(32), track_version_id: "music-2", playback_session_id: "e".repeat(32)}
const station = {"verified-station": {state: "live", name: "Жанровая станция"}}
const streams: FakeAudio[] = []
let host: HTMLDivElement, root: Root
let preferences: PlayerPreferences
let preferencesOffline: boolean
let waitForPreferences: Promise<PlayerPreferences> | undefined

class FakeAudio {
  constructor() {streams.push(this)}
  src = ""
  volume = 0
  paused = true
  onplaying = () => {}
  onpause = () => {}
  play = async () => {this.paused = false; this.onplaying()}
  pause = () => {this.paused = true; this.onpause()}
  load = vi.fn()
  removeAttribute = (name: string) => {if (name === "src") this.src = ""}
}

const api = vi.fn()
beforeEach(() => {
  streams.length = 0
  preferences = {...defaults}
  preferencesOffline = false
  waitForPreferences = undefined
  localStorage.clear()
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  vi.stubGlobal("Audio", FakeAudio)
  vi.stubGlobal("AudioContext", undefined)
  api.mockReset().mockImplementation(async (path: string, method?: string, value?: Partial<PlayerPreferences>) => {
    if (path === "radio/on-air") return station
    if (path === "radio/first") return activeFirst
    if (path === endpoint) {
      if (preferencesOffline) throw new TypeError("Network unavailable")
      if (method === "PATCH") preferences = {...preferences, ...value}
      if (method !== "PATCH" && waitForPreferences) return waitForPreferences
      return preferences
    }
    throw new Error("Unexpected request")
  })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  localStorage.clear()
})

const show = (uid = account) => act(async () => root.render(<RadioTest
  api={api} open={true} expand={() => {}} listener autoStart preferenceAccount={uid}/>))
async function reopen(uid = account) {
  await act(async () => root.unmount())
  root = createRoot(host)
  await show(uid)
}
const volume = () => host.querySelector<HTMLInputElement>("input[aria-label='Громкость']")!
function click(name: string) {
  return act(async () => {
    const button = [...host.querySelectorAll("button")].find(node => node.textContent?.trim() === name)
    if (!button) throw new Error("Missing button " + name)
    button.click()
  })
}

function setVolume(value: number) {
  return act(async () => {
    const field = volume()
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, String(value))
    field.dispatchEvent(new Event("input", {bubbles: true}))
  })
}

it("автоматически включает первый эфир с исходной громкостью и закрывает поток при выборе станции", async () => {
  await show()
  expect(streams).toHaveLength(1)
  expect(streams[0]).toMatchObject({src: "/radio/first", volume: 0.15, paused: false})
  expect(api.mock.calls.filter(call => call[1] === "PATCH")).toHaveLength(0)
  await click("Жанровая станция")
  expect(streams).toHaveLength(2)
  expect(streams[0]).toMatchObject({src: "", paused: true})
  expect(streams[1]).toMatchObject({src: "/radio/verified-station", paused: false})
  expect(api.mock.calls.some(call => call[0] === "feedback")).toBe(false)
})

it("использует сохранённую станцию, громкость и режим без сети для настроек", async () => {
  vi.useFakeTimers()
  preferencesOffline = true
  await show()
  await click("Жанровая станция")
  await setVolume(43)
  await act(async () => {
    const select = host.querySelector<HTMLSelectElement>("select")!
    select.value = "spectrum"
    select.dispatchEvent(new Event("change", {bubbles: true}))
    await vi.advanceTimersByTimeAsync(250)
  })
  expect(streams[1].volume).toBe(0.43)
  await reopen()
  expect(streams).toHaveLength(3)
  expect(streams[2]).toMatchObject({src: "/radio/verified-station", volume: 0.43, paused: false})
  expect(host.querySelector<HTMLSelectElement>("select")!.value).toBe("spectrum")
  preferencesOffline = false
  await act(async () => {
    window.dispatchEvent(new Event("online"))
    await vi.advanceTimersByTimeAsync(250)
  })
  expect(api).toHaveBeenCalledWith(endpoint, "PATCH", {
    station_id: "verified-station", volume: 43, visualization: "spectrum"
  })
  expect(streams).toHaveLength(3)
  preferencesOffline = true
  await reopen(another)
  expect(streams[3]).toMatchObject({src: "/radio/first", volume: 0.15})
})

it("ограничивает ожидание настроек и применяет позднюю громкость без подключения второго потока", async () => {
  vi.useFakeTimers()
  let release!: (value: PlayerPreferences) => void
  waitForPreferences = new Promise(resolve => {release = resolve})
  await show()
  expect(streams).toHaveLength(0)
  await act(async () => vi.advanceTimersByTimeAsync(PREFERENCES_WAIT_MS + 1))
  expect(streams).toHaveLength(1)
  await act(async () => release({...defaults, station_id: "verified-station", volume: 58}))
  expect(streams).toHaveLength(1)
  expect(streams[0]).toMatchObject({src: "/radio/first", volume: 0.58})
})

it("уважает сохранённое отключение автозапуска и оставляет ручное воспроизведение", async () => {
  preferences = {...defaults, autoplay: false}
  await show()
  expect(streams).toHaveLength(0)
  await click("Слушать")
  expect(streams).toHaveLength(1)
  expect(streams[0].src).toBe("/radio/first")
})
