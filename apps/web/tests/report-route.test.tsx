import {act} from "react"
import {createRoot} from "react-dom/client"
import {expect, it, vi} from "vitest"
import { Reports } from "../src/Reports"
import { reportLink, reportTarget } from "../src/reportRoute"
import type { Session } from "../src/api"

it("заполняет обращение по объекту без автоматической отправки", async () => {
  const id = "b9c68a49-ec37-4f4f-ae4c-c35fa5facb74"
  for (const kind of ["project","track","comment","profile"] as const) {
    expect(reportTarget(reportLink(kind,id)!)).toEqual({kind,id})
  }
  expect(reportLink("comment","c".repeat(64))).toBeTruthy()
  expect(reportTarget("#reports/track/not-valid?extra")).toBeUndefined()
  expect(reportLink("project","https://example.com")).toBeUndefined()
  expect(reportTarget("#reports/profile/" + id + "/more")).toBeUndefined()
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn()
  const session:Session = {api,me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<Reports session={session} target={reportTarget("#reports/project/"+id)}/>))
    expect(host.querySelector<HTMLInputElement>("input[name=target]")?.value).toBe(id)
    expect(host.querySelector<HTMLSelectElement>("form select")?.value).toBe("project")
    expect(api).not.toHaveBeenCalled()
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})
