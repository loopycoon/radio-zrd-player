import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Label } from "../src/Label"
import { focusNotice } from "../src/noticeFocus"
import { type Session } from "../src/api"

it("показывает артисту адресный запрос и не обращается к внутреннему отбору", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async () => ({items:[{
    id:"1", kind:"wav", title:"Север", message:"Пришлите мастер отдельно", created_at:"2026-12-14T11:00:00Z",
  }], has_more:false}))
  const session: Session = {api: api as Session["api"], me:{role:"user",city_id:"city"}, lab:false}
  try {
    await act(async () => root.render(<Label session={session} personal/>))
    expect(api.mock.calls).toEqual([["label/requests?page=1"]])
    expect(host.textContent).toContain("WAV · Север")
    expect(host.textContent).toContain("Пришлите мастер отдельно")
    expect(host.textContent).not.toContain("Внутренние заметки")
    await act(async () => root.render(null))
    const id="43d94225-047a-4a44-a1a1-27128c217604"
    focusNotice(session,{kind:"material",href:"#requests",focus:id})
    await act(async () => root.render(<Label session={session} personal/>))
    expect(api).toHaveBeenLastCalledWith("label/requests?page=1&request_id="+id)
    await act(async()=>host.querySelector<HTMLButtonElement>("button")!.click())
    expect(api).toHaveBeenLastCalledWith("label/requests?page=1")
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
