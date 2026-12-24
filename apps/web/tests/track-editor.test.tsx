import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { launch, RequestError, type Session, type ArtworkKind } from "../src/api"
import { Music } from "../src/Music"
import { MetadataView } from "../src/TrackDetails"
import { editChanges, editForm, type Edition } from "../src/trackEdit"

const track = "4d1471b5-ee10-475b-a8bb-3d090abb2ea3"
const version = "old-1"
const original = "1a2fb97d-a7a1-470c-a551-c76841e3582f"
const fresh = "b47abec4-7dde-42da-9b15-be0abca4354b"
const artist = "137cbef1-228e-44e1-9af7-613aeec49905"
const path = "studio/edits/" + version
const song = {
  title:"За горизонтом",artist:"Маяк",version_no:1,track_version_id:version,
  track_id:track,artist_id:artist,genre:"",style:"",plays:270,likes:7,dislikes:1,rating:75.5,
  comments:["Мнение о версии 1"],status:"demo",visible:true
}
const base:Edition = {
  artist:song.artist,title:song.title,genre:"",style:"",details:null,
  publication_available:false,has_draft:false,revision:0
}
const studio:Edition = {...base,genre:"Rock",style:"Indie",details:{
  description:"Описание",city:"Ижевск",genres:["Rock","Pop"],styles:["Indie","Soul"],
  tags:["тег"],composer:"Первый",lyricist:null,credits:{
    composers:[{name:"Первый",links:{website:"https://example.org/",other:[]}}],performers:[],lyricists:[]
  }, cover:original,rights_cover:true,links:["https://example.org/album"],
  key_mode:"camelot",key:"7B",bpm_state:"known",bpm:125.5,instrumental:true,released:false
}}
let root:Root, host:HTMLDivElement, session:Session, edition:Edition, mine:boolean
const api = vi.fn()
const write = vi.fn()
function view() {
  const demo = {...song,details:edition.revision === 0 ? edition.details : null}
  return {mine,name:song.artist,artist_id:artist,versions:[demo],demos:[demo],releases:[]}
}
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  mine = true
  edition = base
  session = {api,me:{role:"user",city_id:"city"},accountId:artist,lab:true}
  write.mockReset().mockImplementation(body => {
    edition = {...edition,revision:edition.revision+1,has_draft:true,
      title:body.title ?? edition.title,details:{...edition.details,...body.details}}
    return {...edition,status:"draft",reason:"scheduler_not_upgraded"}
  })
  api.mockReset().mockImplementation(async (route,method,data) => {
    if(route.startsWith("music/works?")) return {items:[],next:null}
    if(route.startsWith("music/")) return view()
    if(route === path) return method === "PUT" ? write(data) : edition
    if(route === path+"/history") return {items:[
      {revision:2,title:"Вторая правка",created_at:null},{revision:1,title:"Первая правка",created_at:null}
    ]}
    if(route === path+"/preview") return {
      mode:"preview_only",mpeg_unchanged:true,fields:[{label:"TIT2",value:data.title}],
      source_sha256:"source",prepared_sha256:"preview",mpeg_sha256:"mpeg",size_bytes:1234,
      cover:{mime:"image/jpeg",base64:"AQID"}
    }
    if(route.startsWith("studio/images/")) return {webp:"AQID"}
    if(route === "studio/dictionary") return {revision:1,genres:["Rock"],styles:["Indie"]}
    throw new Error("unexpected request")
  })
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const render = (hash = "#track/"+track) => act(async () => {
  history.replaceState(null,"","/"+hash)
  root.render(<Music session={session}/>)
})
const find = (label:string) => {
  const item = [...host.querySelectorAll("button")].find(node => node.textContent?.trim() === label)
  if(!item) throw new Error("missing "+label)
  return item
}
const click = (label:string) => act(async () => find(label).click())
function input(label:string) {
  const field = [...host.querySelectorAll("dialog label")].find(item => item.firstChild?.textContent === label)
  return field?.querySelector("input,textarea,select") as HTMLInputElement
}
function type(label:string,value:string) {
  return act(async () => {
    const field = input(label)
    const proto = field.tagName === "SELECT" ? HTMLSelectElement.prototype :
      field.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(proto,"value")!.set!.call(field,value)
    field.dispatchEvent(new Event(field.tagName==="SELECT"?"change":"input",{bubbles:true}))
  })
}

it("запускает выбор с картинки или подписи на старой версии, отмена сохраняет публикацию",async () => {
  await render()
  const chooser = vi.spyOn(host.querySelector<HTMLInputElement>(".mz-art input")!,"click")
  await click("Загрузить обложку")
  expect(chooser).toHaveBeenCalledTimes(1)
  expect(api).toHaveBeenCalledWith(path)
  expect(host.querySelector("dialog details[open]")?.textContent).toContain("Обложка")
  expect(find("Сохранить черновик").disabled).toBe(true)
  await click("Отменить изменения")
  await act(async () => host.querySelector<HTMLButtonElement>(".te-pencil")!.click())
  expect(chooser).toHaveBeenCalledTimes(2)
  await click("Отменить изменения")
  expect(host.querySelector("dialog")).toBeNull()
  expect(host.textContent).toContain("270")
  expect(host.textContent).toContain("Мнение о версии 1")
  expect(write).not.toHaveBeenCalled()
})

it("не показывает управление чужим треком даже администратору и не запрашивает черновик",async () => {
  mine=false
  session.me.role="admin"
  await render()
  expect(host.querySelector(".te-pencil")).toBeNull()
  expect(host.textContent).not.toContain("Редактировать трек")
  expect(host.textContent).not.toContain("Загрузить обложку")
  expect(api).not.toHaveBeenCalledWith(path)
})

it("сохраняет только название старой версии без аудио и вымышленных полей, перечитывает черновик",async () => {
  await render("#music")
  await click("Демки")
  await click("Редактировать трек")
  await type("Название композиции","За горизонтом II")
  await click("Предпросмотр ID3")
  expect(api).toHaveBeenCalledWith(path+"/preview","POST",{expected_revision:0,title:"За горизонтом II"})
  expect(host.textContent).toContain("MPEG-данные совпадают")
  expect(host.querySelector("dialog img")?.src).toBe("data:image/jpeg;base64,AQID")
  expect(write).not.toHaveBeenCalled()
  await click("Сохранить черновик")
  expect(write).toHaveBeenCalledWith({expected_revision:0,title:"За горизонтом II",request_id:expect.any(String)})
  expect(host.textContent).toContain("Черновик сохранён. Публикация недоступна")
  expect(host.querySelector(".mz-body h2")?.textContent).toBe(song.title)
  expect(host.querySelector(".mz-stats")?.textContent).toContain("270")
  expect(find("Сохранить черновик").disabled).toBe(true)
  await click("Закрыть")
  await click("Редактировать трек")
  expect(input("Название композиции").value).toBe("За горизонтом II")
  expect(host.textContent).toContain("редакция 1")
})

it("сохраняет только стандартную обложку существующей студийной записи, не отправляет остальные поля",async () => {
  edition=studio
  await render()
  await click("Изменить обложку")
  await click("Вернуть стандартную обложку")
  await click("Сохранить черновик")
  expect(write).toHaveBeenCalledWith({expected_revision:0,request_id:expect.any(String),details:{cover:"standard"}})
  expect(host.textContent).toContain("Публикация недоступна")
})

it("требует права только для новой картинки, не затрагивает системную версию и данные наследия",() => {
  for(const entry of [base,studio]) {
    const initial=editForm(entry)
    expect(editChanges(initial,initial).change).toEqual({})
    const picture={...initial,cover:fresh}
    expect(editChanges(initial,picture).invalid).toContain("права")
    expect(editChanges(initial,{...picture,rights_cover:true}).change).toEqual({details:{cover:fresh,rights_cover:true}})
  }
  const initial=editForm(studio)
  const updated=editChanges(initial,{...initial,description:"",version_label:"Акустика",bpm:"127",
    credits:{...initial.credits,performers:[{name:"Второй",links:{other:[]}}]}})
  expect(updated.change).toEqual({details:{
    description:"",version_label:"Акустика",bpm:127,bpm_state:"known",
    credits:{performers:[{name:"Второй",links:{other:[],telegram:null,website:null,vk:null}}]}
  }})
  expect(updated.invalid).toBe("")
})

it("не затирает жанры при правке ремикса, тональности, города и очистке даты",async () => {
  edition={...studio,details:{...studio.details,release_date:"2026-01-02",released:true}}
  await render()
  await click("Редактировать трек")
  await type("Город","Вологда")
  await type("Версия","Live Remix")
  await type("Тональность","manual")
  await type("Тональность вручную","F# minor")
  await type("Дата выпуска","")
  await click("Сохранить черновик")
  expect(write).toHaveBeenCalledWith({expected_revision:0,request_id:expect.any(String),
    details:{city:"Вологда",version_label:"Live Remix",key:"F# minor",key_mode:"manual",release_date:null}})
})

it("при потере сети повторяет один запрос с прежним ID, защищает смену редакции от двойного клика",async () => {
  await render()
  await click("Редактировать трек")
  await type("Название композиции","Бриз")
  write.mockRejectedValueOnce(new Error("network"))
  const save = find("Сохранить черновик")
  await act(async () => {save.click(); save.click()})
  expect(write).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain("Нет связи")
  expect(input("Название композиции").value).toBe("Бриз")
  await click("Сохранить черновик")
  expect(write.mock.calls[0][0]).toEqual(write.mock.calls[1][0])
  expect(host.textContent).toContain("Черновик сохранён")
})

it("при конфликте запрещает перезапись, предлагает перечитать, историю возвращает явным подтверждением",async () => {
  await render()
  await click("Редактировать трек")
  await type("Название композиции","Вчерашняя редакция")
  write.mockRejectedValueOnce(new RequestError(409,"stale",undefined,"retag_stale"))
  await click("Сохранить черновик")
  expect(find("Сохранить черновик").disabled).toBe(true)
  expect(host.textContent).toContain("более новая правка")
  edition={...studio,revision:2,has_draft:true}
  await click("Сбросить правки и загрузить последнюю редакцию")
  await click("История правок")
  await click("Восстановить")
  expect(write).toHaveBeenCalledTimes(1)
  await click("Подтвердить восстановление")
  expect(write).toHaveBeenLastCalledWith({expected_revision:2,restore_revision:1,request_id:expect.any(String)})
})

it("даёт вернуться к опубликованным данным без потери истории только после подтверждения",async () => {
  edition={...studio,revision:2,has_draft:true}
  await render()
  await click("Редактировать трек")
  await click("История правок")
  await click("Вернуть опубликованные данные")
  await click("Назад")
  expect(write).not.toHaveBeenCalled()
  await click("Вернуть опубликованные данные")
  await click("Подтвердить восстановление")
  expect(write).toHaveBeenCalledWith({expected_revision:2,restore_revision:0,request_id:expect.any(String)})
})

it("отказ Telegram и неполный ответ не показывают успешную публикацию или сохранение",async () => {
  await render()
  await click("Редактировать трек")
  await type("Название композиции","Утро")
  api.mockRejectedValueOnce(new RequestError(503,"unavailable",undefined,"media_unavailable"))
  await click("Предпросмотр ID3")
  expect(host.textContent).toContain("Не удалось получить аудио")
  expect(write).not.toHaveBeenCalled()
  write.mockResolvedValueOnce({status:"draft"})
  await click("Сохранить черновик")
  expect(host.textContent).not.toContain("Черновик сохранён")
  expect(host.querySelector(".mz-track h1")?.textContent).toBe(song.title)
  expect(input("Название композиции").value).toBe("Утро")
})

const publish = "Опубликовать изменения"
const saveDraft = "Сохранить черновик"
const submitted = path+"/publish"
const savedDraft:Edition = {...studio,revision:4,has_draft:true,published_revision:1,
  status:"draft",publication_available:true}

it("проверяет готовность планировщика заново без потери сохранённой обложки",async()=>{
  edition={...savedDraft,publication_available:false,reason:"scheduler_not_upgraded"}
  session.uploadArtwork=vi.fn()
  await render()
  await click("Редактировать трек")
  expect(find(publish).disabled).toBe(true)
  expect(find(publish).title).toContain("службы эфира")
  await click("Обновить статус")
  expect(find(publish).disabled).toBe(true)
  edition=savedDraft
  await click("Обновить статус")
  expect(find(publish).disabled).toBe(false)
  expect(find(saveDraft).disabled).toBe(true)
  expect(api.mock.calls.some(([p])=>p===submitted)).toBe(false)
  expect(write).not.toHaveBeenCalled()
  expect(session.uploadArtwork).not.toHaveBeenCalled()
})

it("отправляет ранее сохранённую обложку без повторного выбора, держит радио и карточку до подтверждения",async () => {
  edition=savedDraft
  session.uploadArtwork=vi.fn()
  const update=vi.fn()
  window.addEventListener("zrd-publication",update)
  try {
    await render()
    await click("Редактировать трек")
    expect(find(saveDraft).disabled).toBe(true)
    expect(find(saveDraft).title).toContain("внесите изменения")
    expect(find(publish).disabled).toBe(false)
    expect(host.textContent).not.toContain("Публикация недоступна")
    api.mockResolvedValueOnce({...edition,status:"pending"})
    const action=find(publish)
    await act(async()=>{action.click();action.click()})
    expect(api.mock.calls.filter(([p])=>p===submitted)).toEqual([[submitted,"POST",
      {expected_revision:4,request_id:expect.any(String)}]])
    expect(write).not.toHaveBeenCalled()
    expect(session.uploadArtwork).not.toHaveBeenCalled()
    expect(find(publish).disabled).toBe(true)
    expect(find(publish).title).toContain("на модерации")
    expect(update).not.toHaveBeenCalled()
    edition={...edition,status:"published",published_revision:4,has_draft:false}
    await click("Обновить статус")
    expect(host.textContent).toContain("Опубликовано · редакция 4")
    expect(find(publish).disabled).toBe(true)
    expect(update).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain("270")
  } finally {window.removeEventListener("zrd-publication",update)}
})

it("новые строки отправляются в черновик отдельно от публикации и без подмены полей старой версии",async()=>{
  edition=savedDraft
  await render()
  await click("Редактировать трек")
  await type("Коллектив","Лето")
  await type("Лейбл","Снег")
  await type("Ремикс","Другая сторона")
  for (const [title,label] of [["Поджанры","Хаус"],["Вокалисты","Алина"]]) {
    await type(title,label)
    expect(find(publish).disabled).toBe(true)
    const add=input(title).closest(".zrd-labels")!.querySelector<HTMLButtonElement>("button")!
    await act(async()=>add.click())
  }
  expect(find(publish).disabled).toBe(true)
  expect(find(publish).title).toContain("сохраните черновик")
  await click(saveDraft)
  expect(write).toHaveBeenCalledWith({expected_revision:4,request_id:expect.any(String),
    details:{collective:"Лето",label:"Снег",remix:"Другая сторона",subgenres:["Хаус"],vocalists:["Алина"]}})
  expect(find(publish).disabled).toBe(false)
  expect(api.mock.calls.some(([p])=>p===submitted)).toBe(false)
  api.mockResolvedValueOnce({...edition,status:"pending"})
  await click(publish)
  expect(api).toHaveBeenCalledWith(submitted,"POST",{expected_revision:5,request_id:expect.any(String)})
  expect(write).toHaveBeenCalledTimes(1)
})

it("после таймаута сверяет состояние на сервере до повтора с прежним идентификатором",async()=>{
  edition=savedDraft
  await render()
  await click("Редактировать трек")
  api.mockRejectedValueOnce(new Error("timed out"))
  await click(publish)
  expect(find(publish).disabled).toBe(true)
  expect(host.textContent).toContain("не подтвердил результат")
  await click("Обновить статус")
  expect(find(publish).disabled).toBe(false)
  api.mockResolvedValueOnce({...savedDraft,status:"pending"})
  await click(publish)
  const requests=api.mock.calls.filter(([p])=>p===submitted)
  expect(requests).toHaveLength(2)
  expect(requests[0]).toEqual(requests[1])
})

it.each(["sending","uncertain","verifying","failed","pending","rejected"] as const)(
  "не отправляет повторную заявку в состоянии %s",async status=>{
    edition={...savedDraft,status,moderation_reason:status==="rejected" ? "Проверьте авторство" : null}
    await render()
    await click("Редактировать трек")
    expect(find(publish).disabled).toBe(true)
    expect(find(publish).title.length).toBeGreaterThan(10)
    if (status==="rejected") expect(host.textContent).toContain("Проверьте авторство")
    await click(publish)
    expect(api.mock.calls.some(([p])=>p===submitted)).toBe(false)
  })

it("содержимое восстановлено до опубликованных данных, истории правок недостаточно для повторной отправки",async()=>{
  edition={...savedDraft,status:"published",has_draft:false}
  await render()
  await click("Редактировать трек")
  expect(find(publish).disabled).toBe(true)
  expect(find(publish).title).toContain("Нет отличий")
})

it("даёт восстановить исходную запись или последнюю публикацию после нескольких одобрений",async()=>{
  edition={...savedDraft,published_revision:2}
  await render()
  await click("Редактировать трек")
  await click("История правок")
  await click("Вернуть опубликованные данные")
  expect(host.textContent).toContain("Вернуть опубликованные данные?")
  await click("Назад")
  await click("Восстановить исходную запись")
  await click("Подтвердить восстановление")
  expect(write).toHaveBeenCalledWith({expected_revision:4,restore_revision:0,request_id:expect.any(String)})
  expect(api.mock.calls.some(([p])=>p===submitted)).toBe(false)
})

it("при одиночной замене обложки не придумывает вокал или статус выпуска, поддерживает неполные записи авторов",async()=>{
  await act(async()=>root.render(<MetadataView data={{cover:fresh}}/>))
  for (const label of ["С вокалом","Не выпущен","Инструментал","Темп","Тональность"])
    expect(host.textContent).not.toContain(label)
  await act(async()=>root.render(<MetadataView data={{cover:fresh,credits:{
    performers:[{name:"Алексей",links:{other:[]}}]},composer:"Иван",
    collective:"Маяк",label:"Парус",remix:"Солнце",subgenres:["Инди"],vocalists:["Вика"],
    bpm_state:"unknown",instrumental:false,released:false}}/>))
  for (const label of ["С вокалом","Не выпущен","Алексей","Иван","Маяк","Парус","Солнце","Инди","Вика","Не определён"])
    expect(host.textContent).toContain(label)
})

it("обновляет несколько редакций проигрываемой версии без перезапуска аудио и без сброса статистики",async()=>{
  const play=vi.fn(async()=>undefined),pause=vi.fn()
  vi.stubGlobal("Audio",class {play=play;pause=pause;removeAttribute=vi.fn()})
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:fixture")
  vi.spyOn(URL,"revokeObjectURL").mockImplementation(()=>undefined)
  session.audio=vi.fn(async()=>new Blob(["fixture"],{type:"audio/mpeg"}))
  let current=1
  const url="/api/v1/music/audio/"+version
  api.mockImplementation(async (route:string)=>{
    if(route.startsWith("music/works?")) return {items:[],next:null}
    if(route==="music/edition") return {edition:String(current)}
    if(route.startsWith("studio/images/")) return {webp:"AQID"}
    if(route==="music/tracks/"+track) return {...view(),versions:[
      {...song,title:"Редакция "+current,audio_url:url,details:{cover:current%2?original:fresh}}
    ]}
    throw new Error("unexpected")
  })
  await render()
  function toggle() {
    return act(async()=>host.querySelector<HTMLButtonElement>(".mz-play")!.click())
  }
  await toggle()
  expect(play).toHaveBeenCalledTimes(1)
  for (current=2;current<=3;current++) {
    await act(async()=>{window.dispatchEvent(new Event("zrd-publication"))})
    expect(host.querySelector(".mz-track h1")?.textContent).toBe("Редакция "+current)
    expect(host.querySelector(".mz-play")?.getAttribute("aria-pressed")).toBe("true")
    expect(host.querySelector(".mz-stats")?.textContent).toContain("270")
    expect(session.audio).toHaveBeenCalledTimes(1)
    expect(pause).not.toHaveBeenCalled()
  }
  await toggle()
  await toggle()
  expect(session.audio).toHaveBeenCalledTimes(2)
  expect(session.audio).toHaveBeenLastCalledWith(url,expect.any(AbortSignal))
  expect(play).toHaveBeenCalledTimes(2)
  expect(pause).toHaveBeenCalledTimes(1)
})

it("отправляет только разрешённые изображения профиля и проекта через имеющийся транспорт",async () => {
  history.replaceState(null,"","/")
  vi.stubGlobal("fetch",vi.fn(async (url:string) => new Response(JSON.stringify(url === "/lab/launch" ? {
    init_data:"fixture"
  } : {
    account_id:artist,access_token:"local",me:{role:"user",city_id:"city"}
  }),{status:200,headers:{"Content-Type":"application/json"}})))
  session = await launch() as Session
  const routes:string[]=[]
  class Transfer {
    upload = {}
    open(method:string,url:string) {routes.push(method+" "+url)}
    setRequestHeader() {}
    response={id:original}
    status=200
    onload?:()=>void
    send(){this.onload?.()}
  }
  vi.stubGlobal("XMLHttpRequest",Transfer)
  const send = (kind:ArtworkKind,type="image/png") =>
    session.uploadArtwork!(kind,new Blob(["fixture"],{type}),new AbortController().signal,vi.fn())
  for(const kind of ["cover","avatar","profile","project"] as const) {
    await expect(send(kind)).resolves.toEqual({id:original})
    expect(routes.at(-1)).toBe("PUT /api/v1/studio/images/"+kind)
  }
  await expect(send("profile","text/html")).rejects.toMatchObject({status:422})
  await expect(send("../user" as ArtworkKind)).rejects.toMatchObject({status:422})
  expect(routes).toHaveLength(4)
})
