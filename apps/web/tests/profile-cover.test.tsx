import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { cropArea } from "../src/Artwork"
import { ProfileEditor } from "../src/ArtistProfile"
import { type Session } from "../src/api"

it("кадрирует горизонтальную обложку в пропорции 2:1, сохраняя исходные границы", () => {
  expect(cropArea(1200, 900, {x: 50, y: 50, zoom: 1}, 2)).toEqual([0, 150, 1200])
  expect(cropArea(500, 300, {x: 100, y: 100, zoom: 2}, 2)).toEqual([250, 175, 250])
  expect(cropArea(2, 1, {x: 50, y: 50, zoom: 3}, 2)).toEqual([0, 0, 2])
})

it("снимает обложку и её публичность при сохранении профиля", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async () => ({webp: "AQID"}))
  const session: Session = {api: api as Session["api"], me:{role:"user",city_id:"city"}, lab:false}
  const submit = vi.fn(async () => true)
  try {
    await act(async () => root.render(<ProfileEditor session={session} name="Артист"
      profile={{profile_cover:"12345678-1234-4321-1234-123456789abc",public_cover:true}}
      submit={submit} close={() => undefined} saving={false}/>))
    const remove = [...host.querySelectorAll("button")].find(node => node.textContent === "Удалить")
    expect(remove).toBeDefined()
    await act(async () => remove!.click())
    await act(async () => host.querySelector("form")!.requestSubmit())
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({
      name: "Артист", profile_cover: null, public_cover: false,
    }))
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
