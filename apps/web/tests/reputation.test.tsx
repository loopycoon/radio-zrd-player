import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Reputation } from "../src/Reputation"
import { type Session } from "../src/api"

it("показывает личные подтверждения и подтверждает отзыв по его исходному эфиру", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path: string) => path.startsWith("reputation/reviews?") ? {
    has_more:false, items:[{id:"exact-review", airing_id:"airing-original", comment:"Отзыв об аранжировке",
      title:"Север", created_at:"2026-12-14T11:00:00Z", marked:false}],
  } : {
    total:5, has_more:false,
    items:[{id:"1", kind:"useful_review_by_author", points:5, created_at:"2026-12-14T11:00:00Z"}],
  })
  const session: Session = {api: api as Session["api"], me:{role:"user",city_id:"city"}, lab:false}
  const click = (name: string) => act(async () => {
    const button = [...host.querySelectorAll("button")].find(node => node.textContent === name)
    expect(button).toBeDefined()
    button!.click()
  })
  try {
    await act(async () => root.render(<Reputation session={session}/>))
    expect(host.textContent).toContain("5 баллов")
    await click("Отзывы")
    expect(host.textContent).toContain("Отзыв об аранжировке")
    await click("Отметить полезным")
    expect(api).toHaveBeenCalledWith("reputation/reviews/exact-review/useful", "PUT",
      {scope:"author", airing_id:"airing-original"})
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
