import { useEffect, useRef, useState } from "react"
import type { Session } from "./api"

export type PlayerPreferences = {
  station_id: string | null, volume: number, visualization: "off" | "spectrum", autoplay: boolean
}
type Patch = Partial<PlayerPreferences>
type Saved = {values: PlayerPreferences, pending: Patch}

const defaults: PlayerPreferences = {station_id: null, volume: 15, visualization: "off", autoplay: true}
const endpoint = "radio/player-preferences"
export const PREFERENCES_WAIT_MS = 650
const writeDelay = 220
const account = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i
const station = /^[a-z0-9_-]{1,128}$/i

function patch(raw: unknown): Patch {
  if (!raw || typeof raw !== "object") return {}
  const data = raw as Patch
  const result: Patch = {}
  if (data.station_id === null || (typeof data.station_id === "string" && station.test(data.station_id)))
    result.station_id = data.station_id
  if (typeof data.volume === "number" && Number.isInteger(data.volume) && data.volume >= 0 && data.volume <= 100)
    result.volume = data.volume
  if (data.visualization === "off" || data.visualization === "spectrum") result.visualization = data.visualization
  if (typeof data.autoplay === "boolean") result.autoplay = data.autoplay
  return result
}

function read(key?: string): Saved | undefined {
  if (!key) return
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return
    const cached = JSON.parse(raw)
    if (!cached || typeof cached !== "object") return
    const pending = patch(cached.pending)
    return {values: {...defaults, ...patch(cached.values), ...pending}, pending}
  } catch { return }
}

function persist(key: string | undefined, value: Saved) {
  if (!key) return
  try { localStorage.setItem(key, JSON.stringify(value)) }
  catch { /* The player can still use memory and its authenticated API. */ }
}

export function usePlayerPreferences(api: Session["api"], preferenceAccount: string | undefined,
                                     enabled: boolean, lab: boolean) {
  const key = !lab && preferenceAccount && account.test(preferenceAccount)
    ? "zrd:player-preferences:" + preferenceAccount.toLowerCase() : undefined
  const [initial] = useState(() => read(key))
  const [values, render] = useState<PlayerPreferences>(
    initial?.values ?? (lab ? {...defaults, visualization: "spectrum"} : defaults))
  const [ready, prepare] = useState(!key || !!initial)
  const current = useRef<Saved>({values, pending: initial?.pending ?? {}})
  const request = useRef<() => void>(() => undefined)

  function write(saved: Saved) {
    current.current = saved
    persist(key, saved)
    render(saved.values)
  }

  useEffect(() => {
    if (!key || !enabled) return
    let active = true
    let loading = true
    let sending = false
    let savedRemotely = false
    let writing: ReturnType<typeof setTimeout> | undefined

    async function flush() {
      if (!active || loading || sending) return
      const existing = current.current.pending
      if (!Object.keys(existing).length) return
      sending = true
      try {
        const remote = await api<PlayerPreferences>(endpoint, "PATCH", existing)
        if (!active) return
        savedRemotely = true
        const pending = {...current.current.pending}
        for (const field of Object.keys(existing) as Array<keyof Patch>) {
          if (existing[field] === pending[field]) delete pending[field]
        }
        write({values: {...current.current.values, ...patch(remote), ...pending}, pending})
        if (Object.keys(pending).length) schedule()
      } catch {
        // Keep only unsent settings. Retry on reconnect, re-entry or the next change.
      } finally {sending = false}
    }

    function schedule() {
      clearTimeout(writing)
      writing = setTimeout(flush, writeDelay)
    }

    function available() {
      if (!active) return
      loading = false
      prepare(true)
      schedule()
    }

    request.current = schedule
    window.addEventListener("online", schedule)
    const deadline = setTimeout(available, PREFERENCES_WAIT_MS)
    void api<PlayerPreferences>(endpoint).then(remote => {
      if (!active || savedRemotely) return
      const pending = current.current.pending
      write({values: {...current.current.values, ...patch(remote), ...pending}, pending})
    }).catch(() => undefined).finally(() => {
      clearTimeout(deadline)
      available()
    })
    return () => {
      active = false
      clearTimeout(deadline)
      clearTimeout(writing)
      window.removeEventListener("online", schedule)
      request.current = () => undefined
    }
  }, [api, enabled, key])

  function change(preferences: Patch) {
    const updates = patch(preferences)
    if (!Object.keys(updates).length) return
    write({values: {...current.current.values, ...updates}, pending: {...current.current.pending, ...updates}})
    request.current()
  }

  return {values, ready, change}
}
