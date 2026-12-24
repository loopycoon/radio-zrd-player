import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Panel } from "../src/Panel"
import { type Session } from "../src/api"

it("сохраняет лимит изображения новой ревизией настроек владельца", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const setting = "images.cover_bytes"
  const api = vi.fn(async () => ({
    revision: 3, labels: {[setting]: "Размер обложки, байт"}, values: {[setting]: 150000},
  }))
  const session: Session = {api: api as Session["api"], me: {role:"owner", city_id:"city"}, lab:false}

  function click(text: string) {
    const button = [...host.querySelectorAll("button")].find(node => node.textContent?.includes(text))
    expect(button).toBeDefined()
    return act(async () => button!.click())
  }

  function write(node: Element, value: string) {
    return act(async () => {
      Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node), "value")!.set!.call(node, value)
      node.dispatchEvent(new Event("input", {bubbles:true}))
    })
  }

  try {
    await act(async () => root.render(<Panel session={session}/>))
    await click("Изображения")
    await write(host.querySelector("input[type=number]")!, "95000")
    await click("Проверить")
    expect(host.querySelector("dialog")?.textContent).toContain("150000 → 95000")
    await write(host.querySelector("textarea")!, "Щадящий лимит")
    await click("Подтвердить")
    expect(api).toHaveBeenCalledWith("admin/config", "PATCH", {
      expected_revision: 3, reason: "Щадящий лимит", patch: {[setting]:95000},
    })
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
