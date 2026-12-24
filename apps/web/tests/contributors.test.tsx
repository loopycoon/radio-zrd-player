import { act, useState } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { ContributorEditor, MetadataView, blankContributor, type TrackDetails } from "../src/TrackDetails"

it("редактирует несколько авторов и показывает их отдельные публичные ссылки", async () => {
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  function Form() {
    const [composers, setComposers] = useState([blankContributor("Анна")])
    const data: TrackDetails = {
      city:"Ижевск",genres:["Рок"],styles:["Инди"],tags:[],description:"",
      bpm:null,bpm_state:"not_applicable",key:"8A",key_mode:"camelot",instrumental:true,released:false,
      album:"",release_date:null,links:[],composer:"Анна",lyricist:null,cover:"standard",rights_cover:true,
      credits:{composers,lyricists:[],performers:[blankContributor("Ансамбль")]}
    }
    return <>
      <ContributorEditor label="Автор музыки" addLabel="Добавить автора музыки" entries={composers}
        change={setComposers} minimum={1}/>
      <MetadataView data={data}/>
    </>
  }
  const fill = (label: string, value: string) => act(async () => {
    const input = [...host.querySelectorAll("label")].find(item => item.textContent === label)?.querySelector("input")
    if (!input) throw new Error("Missing field " + label)
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(input,value)
    input.dispatchEvent(new Event("input",{bubbles:true}))
  })
  try {
    await act(async () => root.render(<Form/>))
    await act(async () => [...host.querySelectorAll("button")]
      .find(button => button.textContent === "Добавить автора музыки")!.click())
    await fill("Автор музыки 2","Виктор")
    await fill("Автор музыки 2 · Telegram","https://t.me/sample_artist")
    expect(host.querySelector("dl")?.textContent).toContain("Анна")
    expect(host.querySelector("dl")?.textContent).toContain("Виктор")
    expect(host.querySelector("dl")?.textContent).toContain("Неприменимо")
    expect(host.querySelector("dl")?.textContent).toContain("8A Camelot")
    expect(host.querySelector("dl a")?.getAttribute("href")).toBe("https://t.me/sample_artist")
    expect(host.querySelector("dl a")?.getAttribute("rel")).toBe("noopener noreferrer")
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
