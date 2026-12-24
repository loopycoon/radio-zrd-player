import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { Community } from "../src/Community"
import type { Session } from "../src/api"

const artistId = "9a7bea87-7d6a-4914-ba59-4c829ce07909"
const postId = "a18d4951-d439-41f9-a73c-be7772afa203"
const artist = {id:artistId,name:"Северный дуэт",city:null,genres:["Рок"],styles:["Инди"],skills:["Сведение"],
  formats:["remote"],following:false,mine:false}

function button(host:HTMLElement,text:string) {
  const found = [...host.querySelectorAll("button")].find(node => node.textContent === text)
  if (!found) throw new Error("Missing button " + text)
  return found
}

it("фильтрует каталог, открывает профиль и подписывается на артиста", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path: string) => path.startsWith("community/people") ?
    {items:[artist],next:null} : {enabled:true})
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<Community session={session} section="people"/>))
    expect(host.querySelector('h2 a[href="#artist/' + artistId + '"]')?.textContent).toBe("Северный дуэт")
    host.querySelector<HTMLInputElement>('input[name="skill"]')!.value = "Сведение"
    await act(async () => host.querySelector("form")!.requestSubmit())
    const filter = new URLSearchParams(api.mock.calls.filter(([path])=>path.startsWith("community/people"))[1][0].split("?")[1])
    expect(filter.get("skill")).toBe("Сведение")
    await act(async () => button(host,"Подписаться на артиста").click())
    expect(api.mock.calls.at(-1)).toEqual(["community/follows","PUT",{
      kind:"artist",subject:artistId,enabled:true
    }])
    expect(button(host,"Отписаться от артиста").getAttribute("aria-pressed")).toBe("true")
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})

it("в ленте открывает отклики только по запросу и показывает закрытое объявление", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  const api = vi.fn(async (path: string) => path.startsWith("community/posts?") ? {items:[{
    id:postId,author_id:artistId,name:"Северный дуэт",mine:false,kind:"collaboration",
    title:"Ищем звукорежиссёра",body:"Подробности",links:["https://example.com/music"],
    state:"closed",work_mode:"remote",compensation:"barter",visibility:"members",saved:false,following:false,
  }],next:null} : {items:[]})
  const session:Session = {api:api as Session["api"],me:{role:"user",city_id:"city"},lab:false}
  try {
    await act(async () => root.render(<Community session={session} section="collaboration"/>))
    expect(api.mock.calls).toEqual([["community/posts?feed=all&kind=collaboration"]])
    expect(host.textContent).toContain("Закрыто")
    expect(host.querySelector('a[href="https://example.com/music"]')?.getAttribute("rel")).toBe("noopener noreferrer")
    await act(async () => button(host,"Обсуждение").click())
    await act(async () => button(host,"Отклики").click())
    expect(api.mock.calls[2][0]).toBe("community/posts/" + postId + "/responses")
    expect(host.querySelector("textarea")).toBeNull()
  } finally {await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals()}
})
