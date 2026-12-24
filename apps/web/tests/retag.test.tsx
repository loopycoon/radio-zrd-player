import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { RetagPreview } from "../src/RetagPreview"
import { type Session } from "../src/api"

it("показывает фактические ID3 и обложку без запросов аудио и сохранения", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (_: string, method?: string) => method === "POST" ? {
    mode:"preview_only", mpeg_unchanged:true, size_bytes:1234, source_sha256:"source",
    prepared_sha256:"preview", mpeg_sha256:"mpeg", fields:[{frame:"TIT2",label:"TIT2",value:"Название из файла"}],
    cover:{mime:"image/jpeg",base64:"AQID"},
  } : {
    sha256:"original-hash", title:"Моя запись", description:"Пример", covers:[],
  })
  const session: Session = {api:api as Session["api"], me:{role:"user",city_id:"city"}, lab:false, audio:vi.fn()}
  function click(text: string) {
    const button = [...host.querySelectorAll("button")].find(node => node.textContent === text)
    if (!button) throw new Error("Missing " + text)
    return act(async () => button.click())
  }
  try {
    await act(async () => root.render(<RetagPreview session={session} version="fixture"/>))
    expect(api).not.toHaveBeenCalled()
    await click("Проверить изменения ID3")
    await click("Подготовить предпросмотр")
    expect(api).toHaveBeenLastCalledWith("studio/retag/fixture/preview", "POST", {
      expected_sha256:"original-hash",title:"Моя запись",description:"Пример",
    })
    expect(host.textContent).toContain("MPEG-данные совпадают")
    expect(host.textContent).toContain("Название из файла")
    expect(host.querySelector<HTMLImageElement>("img.zrd-art-cover")?.src).toBe("data:image/jpeg;base64,AQID")
    expect(host.querySelector(".zrd-art-profile")).toBeNull()
    expect(host.querySelector("audio,a[download]")).toBeNull()
    expect(session.audio).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
