import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Charts } from "../src/Charts"
import type { Session } from "../src/api"

const trackId = "9a7bea87-7d6a-4914-ba59-4c829ce07909"
const artistId = "a18d4951-d439-41f9-a73c-be7772afa203"
const track = {track_id:trackId,track_version_id:"latest",version_no:2,artist_id:artistId,
  artist_name:"Северный дуэт",title:"Волна",rank:1,genre:"Рок",style:"Инди",city:null,
  votes:12,approval_percent:75,score:46.77}
const meta = {since:null,as_of:"2026-12-15T00:00:00Z",time_zone:"Europe/Samara"}

function button(host:HTMLElement,text:string) {
  const found = [...host.querySelectorAll("button")].find(node => node.textContent === text)
  if (!found) throw new Error("Missing button " + text)
  return found
}

it("показывает место, результаты голосования и историю выбранной версии", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path:string) => path.startsWith("charts/reviews?") ? {
    ...meta, items:[{id:"id",track_id:trackId,track_version_id:"latest",title:"Волна",artist_name:"Северный дуэт",
      public:true,mine:false,aired_at:"2026-12-15T00:00:00Z",created_at:"2026-12-15T00:01:00Z",
      genre:"Рок",style:"Инди",city:null,value:-1,comment:"Стоит усилить вокал."}]
  } : {...meta, items:[track], mine:[track], next:null, minimum_votes:10})
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<Charts session={session}/>))
    expect(host.querySelector('section[aria-label="Мои места"]')?.textContent).toContain("1 · Волна")
    expect(host.textContent).toContain("Голосов · 12 · Одобрение · 75 %")
    expect(host.querySelector(".zrd-chart-art .zrd-art-cover")).toBeTruthy()
    expect(host.querySelector('a[href="#track/' + trackId + '/version/latest"]')?.textContent).toContain("Волна")
    await act(async () => button(host,"Отзывы о треке").click())
    const request = new URLSearchParams(api.mock.calls[1][0].split("?")[1])
    expect(request.get("track")).toBe(trackId)
    expect(request.get("version")).toBe("latest")
    expect(host.textContent).toContain("Стоит усилить вокал.")
    expect(host.querySelector(".zrd-chart-art .zrd-art-cover")).toBeTruthy()
    expect(host.textContent).toContain("Дизлайк")
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})

it("выбирает календарный период и показывает сводку без рейтинга рецензентов", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path:string) => path.includes("kind=reviewers") ? {
    ...meta, items:[], facts:{my_comments:1,reviewers:2,comments:3}
  } : {...meta, items:[track], mine:[], next:null, minimum_votes:10})
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<Charts session={session}/>))
    await act(async () => button(host,"Рецензенты").click())
    host.querySelector<HTMLSelectElement>('select[name="period"]')!.value = "week"
    await act(async () => host.querySelector("form")!.requestSubmit())
    expect(api.mock.calls[2][0]).toBe("charts?period=week&kind=reviewers")
    expect(host.textContent).toContain("Места появятся после согласования формулы")
    expect(host.textContent).toContain("Моих отзывов1")
    expect(host.textContent).not.toContain("Оценка Вильсона")
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})
