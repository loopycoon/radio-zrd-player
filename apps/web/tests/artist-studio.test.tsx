import { afterEach,beforeEach,expect,it,vi } from "vitest"
import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import type { Session } from "../src/api"
import { RequestError } from "../src/api"
import { Music } from "../src/Music"
import { destination } from "../src/ArtistLinks"

const aid = "aaaaaaaa-bbbb-4ccc-8ddd-111111111111"
const track = "bbbbbbbb-bbbb-4ccc-8ddd-111111111111"
const art = "cccccccc-bbbb-4ccc-8ddd-111111111111"
const sample = {track_id:track,track_version_id:"v2",title:"Круг",genre:"Джаз",style:"Фьюжн",duration_seconds:228,
  details:{cover:art},visible:true,audio_url:"/api/v1/music/audio/v2",version_no:2}
const bio = {name:"Пример",genres:["Джаз"],avatar:art,profile_cover:art,public_cover:true,started_year:2000,
  city:"Город",links:[{label:"Spotify",url:"https://open.spotify.com/artist/example",visible:true}]}
let host: HTMLElement, root:Root
let mine:boolean, published:boolean
const api=vi.fn()
const session:Session={accountId:aid,api,lab:true,me:{role:"user",city_id:"a"},audio:vi.fn()}

beforeEach(()=>{
  history.replaceState(null,"","/#music")
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
  mine=published=true
  api.mockReset().mockImplementation(async (path:string,method:string,body:any)=>{
    if(path.startsWith("music/works?"))return {items:[],next:null}
    if(path==="feedback/archive/counts")return {items:[]}
    if(path==="professional/me")return {active:published,name:published?bio.name:null,specialties:[]}
    if (path==="community/listener") return {display_name:"Клуб",name:"Клуб",avatar:null,links:[],
      telegram:{first_name:"Саша",last_name:null,username:"username_test",photo_url:null},discoverable:true}
    if (path==="music/me/page") {
      if (body?.action==="preview") return {form:{...body.form,city:null}}
      return {revision:4,hidden:false,published,has_draft:false,form:published?bio:{name:"",city:"Город",genres:[]}}
    }
    if (path.startsWith("studio/images")) return {webp:"AAAA"}
    if (path==="uploads/options") return {genres:[{name:"Джаз",styles:["Фьюжн"]}],dictionary:{genres:["Джаз"]}}
    const visitor=!mine || path.includes("preview=true")
    return {mine:!visitor,artist_id:aid,name:published ? bio.name : "",releases:[],demos:published?[sample]:[],
      profile:published ? {...bio,city:visitor?null:"Город"} : {},
      activity:{skills:[],formats:[],discoverable:true,likes:0,dislikes:0,airings:0,reviews:0,points:null},
      page:{published,hidden:false,has_draft:false,revision:4,release_count:0,demo_count:published?1:0,
        pinned:published?sample:null,playable:published?sample:null}}
  })
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
const render=()=>act(async()=>root.render(<Music session={session} initialArtist={mine?undefined:aid}/>))
function button(label:string,scope:ParentNode=host) {
  const match=[...scope.querySelectorAll("button")].find(b=>b.textContent?.trim()===label || b.getAttribute("aria-label")===label)
  if (!match) throw Error("missing "+label)
  return match
}
const click=(name:string,scope?:ParentNode)=>act(async()=>button(name,scope).click())
async function edit(input:HTMLInputElement,text:string) {
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(input,text)
    input.dispatchEvent(new Event("input",{bubbles:true}))
  })
}
it("показывает один баннер, отдельный аватар и одно закрепление, фильтрует чужие действия",async()=>{
  mine=false
  await render()
  expect(host.querySelectorAll(".zrd-art-profile")).toHaveLength(1)
  expect(host.querySelectorAll(".ap-bio .zrd-art-avatar")).toHaveLength(1)
  expect(host.querySelectorAll(".ap-song")).toHaveLength(1)
  expect(host.querySelector(".ap-hero")?.textContent).toContain("Пишет музыку с 2000 года")
  expect(host.querySelector(".ap-hero")?.textContent).not.toContain("Город")
  expect(host.querySelector(".ap-song")?.textContent).toContain("3:48")
  expect(host.querySelector(".ap-listen")?.textContent).toBe("Слушать")
  expect(host.querySelectorAll(".ap-brands a")).toHaveLength(1)
  expect(host.querySelector(".ap-brands button, .te-pencil, [aria-label=Редактировать]")).toBeNull()
  await click("Подписаться на артиста")
  expect(api).toHaveBeenCalledWith("community/follows","PUT",{kind:"artist",subject:aid,enabled:true})
})
it("применяет фильтр посетителя и не отправляет изменения при отмене",async()=>{
  await render()
  await click("Как видят другие")
  expect(api.mock.calls.some(([path])=>path.includes("preview=true"))).toBe(true)
  expect(host.querySelector(".ap-hero")?.textContent).not.toContain("Город")
  expect(host.querySelector(".te-pencil")).toBeNull()
  await click("Моя страница")
  await click("Редактировать")
  const dialog=host.querySelector("dialog")!
  expect(dialog.open).toBe(true)
  await click("Отмена",dialog)
  expect(host.querySelector("dialog")).toBeNull()
  expect(api.mock.calls.some(([,m])=>m==="PUT")).toBe(false)
})
it("восстанавливает название коллектива из черновика отдельно от сценического имени",async()=>{
  const original=api.getMockImplementation()!
  let draft:typeof bio & {collective:string}|undefined
  api.mockImplementation(async(path:string,method:string,body:any)=>{
    if(path==="music/me/page") {
      if(method==="PUT"&&body.action==="draft")draft=body.form
      if(draft)return {form:draft,revision:5,published:true,has_draft:true}
    }
    return original(path,method,body)
  })
  const field=()=>[...host.querySelectorAll("dialog label")].find(el=>el.textContent==="Название коллектива")!.querySelector("input")!
  await render()
  await click("Редактировать")
  expect(field().getAttribute("type")).toBe("text")
  await edit(field(),"Линия света")
  await click("В черновик")
  expect(draft).toMatchObject({name:bio.name,collective:"Линия света"})
  await click("Редактировать")
  expect(field().value).toBe("Линия света")
})
it("сохраняет анкету слушателя, оставляет права и Telegram на сервере",async()=>{
  published=false
  await render()
  expect(host.textContent).toContain("Клуб")
  await click("Настроить профиль")
  await click("Вернуть данные Telegram")
  await click("Сохранить")
  const body=api.mock.calls.find(([path,m])=>path==="community/listener"&&m==="PUT")![2]
  expect(body.display_name).toBe("")
  expect(body.avatar).toBeNull()
  for (const key of ["name","telegram","city","role"]) expect(body).not.toHaveProperty(key)
})
it("проверяет год, использует зависимые стили, возвращается из предпросмотра и сохраняет черновик",async()=>{
  published=false
  await render()
  await click("Создать карточку артиста")
  const dialog=host.querySelector("dialog")!
  await edit(dialog.querySelector<HTMLInputElement>('input[type=text]')!,"Первый")
  await click("Музыка",dialog)
  await edit(dialog.querySelector<HTMLInputElement>('input[list=ap-genres]')!,"Джаз")
  expect(dialog.querySelector('option[value="Фьюжн"]')).not.toBeNull()
  const year=dialog.querySelector<HTMLInputElement>('input[type=number]')!
  await edit(year,"3000")
  await click("В черновик",dialog)
  expect(dialog.querySelector('[role=alert]')?.textContent).toContain("год")
  await edit(year,"2010")
  await click("Как видят другие",dialog)
  expect(host.querySelector(".ap-hero h1")?.textContent).toBe("Первый")
  await click("В анкету")
  expect(dialog.open).toBe(true)
  await click("В черновик",dialog)
  const body=api.mock.calls.find(([,m,b])=>m==="PUT"&&b?.action==="draft")![2]
  expect(body).toMatchObject({expected_revision:4,form:{name:"Первый",started_year:2010,genres:["Джаз"]}})
  expect(body.form).not.toHaveProperty("city")
  expect(host.textContent).toContain("Черновик сохранён")
})
it("разрешает только подходящие HTTPS-адреса для узнаваемых пиктограмм",async()=>{
  for (const [label,host] of [["YouTube","youtube.com"],["YouTube Music","music.youtube.com"],["VK Музыка","vk.ru"],
    ["Яндекс Музыка","music.yandex.ru"],["Spotify","open.spotify.com"],["SoundCloud","soundcloud.com"],
    ["Telegram","t.me"],["VK","vk.com"]]) {
    expect(destination(label,"https://"+host+"/artist")?.hostname).toBe(host)
    expect(destination(label,"https://"+host+".example.org/test")).toBeUndefined()
    expect(destination(label,"http://"+host+"/test")).toBeUndefined()
  }
  await render()
  await click("Добавить YouTube Music")
  const dialog=host.querySelector("dialog")!
  expect(dialog.querySelector<HTMLInputElement>(".ap-social input")?.value).toBe("YouTube Music")
  await edit(dialog.querySelector<HTMLInputElement>(".ap-social input[type=url]")!,"https://music.youtube.com/a")
  await click("Опубликовать",dialog)
  expect(api.mock.calls.find(([,m,b])=>m==="PUT"&&b?.action==="publish")![2].form.links[0].label).toBe("YouTube Music")
})
it("открепление адресуется своей версии, устаревшую правку нельзя повторить",async()=>{
  await render()
  await click("Открепить Круг")
  expect(api).toHaveBeenCalledWith("music/me/pin","PUT",{track_id:null})
  await click("Редактировать")
  api.mockRejectedValueOnce(new RequestError(409,"conflict"))
  await click("В черновик")
  expect(host.textContent).toContain("Загрузить заново")
  expect(host.querySelector("dialog")?.textContent).not.toContain("В черновик")
})

it("публикует VK вместе с неподтверждёнными метками скрытых вкладок",async()=>{
  await render()
  await click("Добавить VK")
  const dialog=host.querySelector("dialog")!
  const input=(key:string)=>dialog.querySelector<HTMLInputElement>('[data-card-field="'+key+'"]')!
  await edit(dialog.querySelector<HTMLInputElement>(".ap-social input[type=url]")!,"https://vk.ru/example")
  await click("Музыка",dialog)
  expect(dialog.textContent).not.toMatch(/дидже/i)
  expect(dialog.textContent).toContain("С какого года пишете музыку")
  await edit(input("styles"),"  Трип-хоп ")
  await edit(input("genres"),"джаз")
  await click("О себе",dialog)
  await edit(input("skills"),"Сведение")
  await click("Ссылки",dialog)
  await click("Опубликовать",dialog)
  const sent=api.mock.calls.filter(([,m,b])=>m==="PUT"&&b?.action==="publish")
  expect(sent).toHaveLength(1)
  expect(sent[0][2].form).toMatchObject({genres:["Джаз"],styles:["Трип-хоп"],skills:["Сведение"]})
  expect(sent[0][2].form.links[0].url).toBe("https://vk.ru/example")
  expect(sent[0][2].form).not.toHaveProperty("dj_year")
})
