import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Reputation } from "../src/Reputation"
import type { Session } from "../src/api"

it("допускает исправление у Owner после выбора причины и подтверждения суммы", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const award = {ids:["first","second"],kind:"useful_review_by_author",total:10,
    name:"Артист",title:null,created_at:"2026-12-10T00:00:00Z"}
  const api = vi.fn(async (path:string,method?:string,_value?:unknown) => {
    if (method === "POST") return {points:-10}
    if (path.startsWith("reputation/awards")) return {items:[award],has_more:false}
    return {items:[],can_correct:true,total:0,has_more:false}
  })
  const session:Session = {api:api as Session["api"],me:{role:"admin",city_id:"city"},lab:false}
  const button = (text:string) => [...host.querySelectorAll("button")].find(b=>b.textContent===text)!
  try {
    await act(async () => root.render(<Reputation session={session}/>))
    expect(button("Проверить начисления")).toBeUndefined()
    await act(async () => root.render(<Reputation session={{...session, me:{...session.me, role:"owner"}}}/>))
    await act(async () => button("Проверить начисления").click())
    await act(async () => button("Исправить начисление").click())
    expect(button("Подтвердить").disabled).toBe(true)
    await act(async () => {
      const field = host.querySelector("dialog select")! as HTMLSelectElement
      field.value = "mistake"
      field.dispatchEvent(new Event("change",{bubbles:true}))
    })
    await act(async () => button("Подтвердить").click())
    expect(api).toHaveBeenCalledWith("reputation/corrections","POST",{
      ids:award.ids, total:10, reason:"mistake",confirm:true
    })
    expect(host.textContent).toContain("Корректировка сохранена")
  } finally {await act(async()=>root.unmount()); host.remove(); vi.unstubAllGlobals()}
})
