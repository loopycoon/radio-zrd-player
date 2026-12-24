import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { cropArea } from "../src/Artwork"
import { Community } from "../src/Community"
import { type Session } from "../src/api"

it("сохраняет широкие и вертикальные пропорции кадра", () => {
  expect(cropArea(1200, 900, {x:50, y:50, zoom:1}, 4 / 3)).toEqual([0, 0, 1200])
  expect(cropArea(900, 1200, {x:100, y:100, zoom:2}, 3 / 4)).toEqual([450, 600, 450])
})

it("загружает увеличенное изображение только по запросу и удаляет через публикацию", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  vi.stubGlobal("IntersectionObserver", undefined)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const cover = "12345678-1234-4321-1234-123456789abc"
  let published = true
  const api = vi.fn(async (path: string, method?: string) => {
    if (path.startsWith("community/posts?")) return {items:[{
      id:"post", author_id:"me", name:"Автор", kind:"event", title:"Проект", body:"Текст",
      links:[], state:"open", visibility:"members", mine:true, image_id:published ? cover : null,
    }], next:null}
    if (path.endsWith("/image") && method === "PUT") {published = false; return {image_id:null}}
    return {webp:"UklGRg=="}
  })
  const session: Session = {api:api as Session["api"], me:{role:"user",city_id:"city"}, lab:false}
  function click(text: string) {
    const button = [...host.querySelectorAll("button")].find(node => node.textContent === text)
    if (!button) throw new Error("Missing " + text)
    return act(async () => button.click())
  }
  try {
    await act(async () => root.render(<Community session={session} section="events"/>))
    expect(api).toHaveBeenCalledWith("community/posts/post/image")
    expect(api).not.toHaveBeenCalledWith("community/posts/post/image?large=true")
    await click("Открыть изображение")
    expect(api).toHaveBeenCalledWith("community/posts/post/image?large=true")
    await click("Изменить изображение")
    await click("Удалить")
    await click("Сохранить изображение")
    expect(api).toHaveBeenCalledWith("community/posts/post/image", "PUT", {image_id:null, rights_image:false})
    expect(host.querySelector(".zrd-post-picture")).toBeNull()
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
