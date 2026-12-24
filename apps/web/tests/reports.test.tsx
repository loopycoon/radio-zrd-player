import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Reports } from "../src/Reports"
import { type Session } from "../src/api"

it("показывает решение адресату и отправляет его апелляцию", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const row = {id:"case1", target_kind:"track", title:"Север", category:"rights", state:"decided",
    created_at:"2026-12-14T11:00:00Z", can_appeal:true, evidence:null,
    history:[{phase:"decision", outcome:"supported", reason:"Проверены сведения об авторстве.",
      created_at:"2026-12-14T11:00:00Z"}]}
  const api = vi.fn(async (path: string) => path.startsWith("reports?") ?
    {items:[row],has_more:false} : row)
  const session: Session = {api: api as Session["api"], me:{role:"user",city_id:"city"}, lab:false}
  const click = (name: string) => act(async () => {
    const button = [...host.querySelectorAll("button")].find(node => node.textContent?.includes(name))
    expect(button).toBeDefined()
    button!.click()
  })
  try {
    await act(async () => root.render(<Reports session={session}/>))
    await click("Север")
    expect(host.textContent).toContain("Проверены сведения об авторстве.")
    expect(host.textContent).not.toContain("Рассмотрение")
    const field = host.querySelector("textarea")!
    await act(async () => {
      field.value = "Дополнительные сведения об авторстве."
      host.querySelector("form")!.requestSubmit()
    })
    expect(api).toHaveBeenCalledWith("reports/case1/appeal", "POST", {reason:"Дополнительные сведения об авторстве."})
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
