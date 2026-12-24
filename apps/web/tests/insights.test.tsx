import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { Insights } from "../src/Insights"
import type { Session } from "../src/api"

const when = "2026-12-15T00:00:00Z"
const data = {
  observed_at: when, accounts: {accounts: 2, accounts_24h: 1},
  uploads: {draft: 1, processing: 0, uncertain: 0, pending: 2, approved: 3, rejected: 0},
  awaiting_clarification: 1, approved_unplayed: 2, forum_pending: null,
  airings_24h: {starts: 7, distinct_versions: 3},
  last_main_airing: {started_at: when, current_window: true}, postgresql: "reachable",
  modules: {media: "available", moderation: "available", artist_profiles: "available",
    notifications: "available", community: "available", label: "available", forum: "schema_unavailable"},
  owner_view: {configuration: 3, cache: null,
    volume: {scope: "api_preview_cache", total_bytes: 101_000_000, free_bytes: 81_000_000}}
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

it("показывает администратору старты треков и только факты проверки сервисов", async () => {
  const api = vi.fn(async (path: string) => {
    if (path === "admin/insights") return data
    if (path === "admin/insights/services") return {observed_at: when, scheduler: "checks_passed",
      icecast: "tcp_reachable", redis: "checked_by_scheduler", liquidsoap: "not_checked", telegram: "not_checked"}
    throw new Error("Unexpected route")
  })
  const session: Session = {api, lab: false, me: {role: "admin", city_id: "city"}}
  await act(async () => root.render(<Insights session={session}/>))
  expect(host.textContent).toContain("Подтверждённых стартов треков за 24 часа7")
  expect(host.textContent).toContain("Разных версий треков за 24 часа3")
  expect(host.textContent).not.toContain("Ревизия настроек")
  expect(api).toHaveBeenCalledTimes(1)
  await act(async () => [...host.querySelectorAll("button")]
    .find(button => button.textContent?.trim() === "Проверить сервисы")!.click())
  expect(host.textContent).toContain("RedisПодтверждён планировщиком")
  expect(host.textContent).toContain("LiquidsoapНе проверялось")
})

it("показывает владельцу объём файловой системы приложения и блокирует обычного пользователя", async () => {
  const api = vi.fn(async () => data)
  const owner: Session = {api, lab: false, me: {role: "owner", city_id: "city"}}
  await act(async () => root.render(<Insights session={owner}/>))
  expect(host.textContent).toContain("Свободное место в файловой системе кэша приложения")
  expect(host.textContent).toContain("81 МБ из 101 МБ")
  await act(async () => root.render(<Insights session={{...owner, me: {...owner.me, role: "user"}}}/>))
  expect(host.textContent).toContain("Недостаточно прав")
  expect(host.textContent).not.toContain("81 МБ")
  expect(api).toHaveBeenCalledTimes(1)
})
