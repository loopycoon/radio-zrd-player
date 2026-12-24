import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { cropArea } from "../src/Artwork"
import { ProfileEditor } from "../src/ArtistProfile"
import { PersonalRadio } from "../src/PersonalRadio"
import { type Session } from "../src/api"

it("использует выбранный квадрат без смещения за границы кадра", () => {
  expect(cropArea(1200,800,{zoom:1,x:50,y:50})).toEqual([200,0,800])
  expect(cropArea(800,1200,{zoom:2,x:100,y:100})).toEqual([400,800,400])
})

it("замена аватарки не стирает заполненные поля профиля", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async () => ({webp:"AQID"}))
  const session: Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  const submit = vi.fn(async () => true), close = vi.fn()
  try {
    await act(async () => root.render(<ProfileEditor session={session} name="Север"
      profile={{city:"Ижевск",bio:"Музыкант",avatar:"12345678-1234-4321-1234-123456789abc",genres:["Рок"],
        telegram:"https://t.me/ExampleArtist",public_city:true}} submit={submit} close={close} saving={false}/>))
    const remove = [...host.querySelectorAll("button")].find(item => item.textContent === "Удалить")
    await act(async () => remove?.click())
    await act(async () => host.querySelector("form")?.requestSubmit())
    expect(submit).toHaveBeenCalledWith(expect.objectContaining({
      name:"Север",bio:"Музыкант",avatar:null,genres:["Рок"],telegram:"https://t.me/ExampleArtist",public_city:true
    }))
    expect(close).toHaveBeenCalled()
  } finally { await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals() }
})

it("сочетает фильтры и начинает только персональный аудиопоток по нажатию", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("IntersectionObserver",undefined)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const play = vi.spyOn(HTMLMediaElement.prototype,"play").mockResolvedValue()
  const pause = vi.spyOn(HTMLMediaElement.prototype,"pause").mockImplementation(() => undefined)
  const api = vi.fn(async (path: string) => path === "radio/preferences" ? {
    genres:["Рок"], styles:["Инди"],keys:["Cm"],filters:{q:"север",genre:"Рок",styles:["Инди"]},
    recent:[],favorites:{},history:[{id:"version1",title:"Волна",artist:"Север"}]
  } : path.startsWith("studio/images/") ? {webp:"AQID"}
    : {items:[{id:"version1",title:"Волна",artist:"Север",cover:"standard"}],total:1})
  try {
    await act(async () => root.render(<PersonalRadio api={api as Session["api"]} back={() => undefined}/>))
    await act(async () => host.querySelector("form")?.requestSubmit())
    expect(api.mock.calls[1]).toEqual(["radio/selection","POST",{
      filters:{q:"север",genre:"",genres:["Рок"],styles:["Инди"],artist:"",city:"",minimum:null,maximum:null,key:null,
        artists:[],subgenres:[],instrumental:null,keywords:[],year:null}
    }])
    expect(play).not.toHaveBeenCalled()
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="Воспроизвести Волна"]')?.click())
    expect(host.querySelector("audio")?.getAttribute("src")).toBe("/api/v1/radio/personal/version1")
    expect(play).toHaveBeenCalledTimes(1)
    expect(host.querySelector(".zr-recent .zrd-art-cover")).toBeTruthy()
    expect(host.querySelector(".zr-queue .zrd-art-cover img")).toBeTruthy()
    expect(host.querySelector(".radio-current .zrd-art-cover img")).toBeTruthy()
    const player = host.querySelector("audio")
    await act(async () => root.render(<PersonalRadio api={api as Session["api"]} minimized back={() => undefined}/>))
    expect(host.querySelector(".lab-mini")?.textContent).toContain("Север — Волна")
    expect(host.querySelector(".lab-mini .zrd-art-cover img")).toBeTruthy()
    expect(host.querySelector("audio")).toBe(player)
    expect(player?.getAttribute("src")).toBe("/api/v1/radio/personal/version1")
    expect(play).toHaveBeenCalledTimes(1)
    expect(pause).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    host.remove()
    play.mockRestore()
    pause.mockRestore()
    vi.unstubAllGlobals()
  }
})
