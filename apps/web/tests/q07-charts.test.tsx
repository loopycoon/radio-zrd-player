import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Charts } from "../src/Charts"
import type { Session } from "../src/api"

it("показывает рейтинги по ролям вкладок и сохраняет анонимность рецензента", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const meta = {since:null,as_of:"2026-12-15T00:00:00Z",time_zone:"Europe/Samara",ranked:true}
  const rank = {rank:1,points:10,events:1,public:true}
  const api = vi.fn(async (path:string) => {
    if (path.includes("kind=artists")) {
      const artist = {rank:1,artist_id:"artist",artist_name:"Артист",tracks:3,
        charted_tracks:2,votes:20,score:62.1,city:null}
      return {...meta,items:[artist],mine:[artist]}
    }
    if (path.includes("kind=participants")) {
      return {...meta,items:[{...rank,name:"Открытый профиль",city:"Ижевск"}]}
    }
    return {...meta,items:path.includes("kind=reviewers") ? [{...rank,name:"Личность рецензента"}] : [],
      mine:[{...rank,rank:2,points:5,public:false}]}
  })
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  async function tab(title:string) {
    const buttons = host.querySelectorAll("nav button")
    await act(async () => [...buttons].find(button => button.textContent === title)?.click())
  }
  try {
    await act(async () => root.render(<Charts session={session}/>))
    await tab("Артисты")
    expect(host.textContent).toContain("1 · Артист")
    expect(host.textContent).toContain("Средняя оценка Вильсона · 62,1 %")
    expect(host.textContent).toContain("Моё место · 1")
    await tab("Рецензенты")
    expect(host.textContent).toContain("1 · Рецензент")
    expect(host.textContent).toContain("Моё место · 2")
    expect(host.textContent).toContain("Эту позицию видите только вы.")
    expect(host.textContent).not.toContain("Личность рецензента")
    await tab("Участники")
    expect(host.textContent).toContain("1 · Открытый профиль")
    expect(host.textContent).toContain("Публичный город участника")
    expect(host.textContent).toContain("Ижевск")
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.unstubAllGlobals()
  }
})
