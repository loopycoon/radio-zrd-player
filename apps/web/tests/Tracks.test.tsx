import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { App } from "../src/App"
import { RequestError, type Session, uploader } from "../src/api"
import { TrackUpload, TrackModeration } from "../src/Tracks"

const options = {artist:"Север",max_file_bytes:24_000_000,max_duration_seconds:480,genres:[],recent:[]}
const track = {upload_id:"example-1",artist:"Север",title:"Волна",genre:"Рок",style:"Инди",
  duration_seconds:101.5,size_bytes:4_050_000,self:true,status:"pending"}
let root:Root, host:HTMLDivElement, session:Session
const api = vi.fn(), upload = vi.fn()
beforeEach(() => {
  sessionStorage.clear()
  history.replaceState(null,"","/")
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host = document.createElement("div")
  document.body.append(host)
  root = createRoot(host)
  api.mockReset().mockImplementation(async (path, method, data) => {
    if (path === "uploads/options") return options
    if (path === "uploads") return {upload_id:"example-1",status:"draft"}
    if (path === "moderation/tracks") return {items:[track]}
    if (path === "moderation/tracks/example-1") return {status:data.decision}
    throw new Error("unexpected request")
  })
  upload.mockReset().mockResolvedValue({status:"pending",size_bytes:101})
  session = {api,upload,lab:false,me:{role:"owner",city_id:"city"}, accountId:"user-1"}
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  sessionStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})
function button(label:string) {
  const match = [...host.querySelectorAll("button")].find(b => b.textContent?.trim() === label)
  if (!match) throw new Error("Missing button " + label)
  return match
}
const click = (label:string) => act(async () => button(label).click())
const input = (index:number) => host.querySelectorAll<HTMLInputElement>("input[type=text]")[index]
const edit = (index:number,text:string) => act(async () => {
  const field = input(index)
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(field,text)
  field.dispatchEvent(new Event("input",{bubbles:true}))
})
const check = (index:number) => act(async () =>
  host.querySelectorAll<HTMLInputElement>("input[type=checkbox]")[index].click())
const choose = (file:File) => act(async () => {
  const picker = host.querySelector<HTMLInputElement>("input[type=file]")!
  Object.defineProperty(picker,"files",{value:[file], configurable:true})
  picker.dispatchEvent(new Event("change",{bubbles:true}))
})
const format = "ТОЛЬКО MP3 320 КБИТ/С · ДО 24 МБ"
const submit = "Отправить MP3 в закрытый канал"
function slowTaggedFile(){
  const bytes=new Uint8Array(1920+128)
  for(const at of [0,960])bytes.set([255,251,228,64],at)
  bytes.set(new TextEncoder().encode("TAGТрек из файла"),1920)
  bytes.set(new TextEncoder().encode("Автор из файла"),1920+33)
  const file=new File([bytes],"old.mp3",{type:"audio/mpeg"})
  let finish!:()=>void
  const reading=new Promise<ArrayBuffer>(resolve=>{finish=()=>resolve(bytes.buffer)})
  Object.defineProperty(file,"arrayBuffer",{value:()=>reading})
  return {file,finish}
}

it("сохраняет ручной ввод во время локального чтения и объясняет блокировку шага",async()=>{
  api.mockResolvedValueOnce({...options,city:"Ижевск",studio:true,max_storage_bytes:20_000_000})
  await act(async()=>root.render(<TrackUpload session={session}/>))
  await edit(3,"Рок")
  await edit(4,"Инди")
  const {file,finish}=slowTaggedFile()
  await choose(file)
  await edit(0,"Мой проект")
  await edit(1,"Мой трек")
  expect(button("Далее").disabled).toBe(true)
  expect(button("Далее").getAttribute("aria-describedby")).toBe("mp3-scan")
  expect(host.textContent).toContain("Дождитесь окончания проверки")
  await act(async()=>finish())
  expect(input(0).value).toBe("Мой проект")
  expect(input(1).value).toBe("Мой трек")
  expect(button("Далее").disabled).toBe(false)
  expect(host.querySelector("#mp3-scan")).toBeNull()
  expect(upload).not.toHaveBeenCalled()
})

it("при импорте ID3v1 заполняет пустые поля, не подтверждая отправку",async()=>{
  api.mockResolvedValueOnce({...options,city:"Ижевск",studio:true})
  await act(async()=>root.render(<TrackUpload session={session}/>))
  await edit(3,"Рок")
  await edit(4,"Инди")
  const {file,finish}=slowTaggedFile()
  await choose(file)
  await act(async()=>finish())
  expect(input(0).value).toBe("Автор из файла")
  expect(input(1).value).toBe("Трек из файла")
  expect(button("Далее").disabled).toBe(false)
  expect(upload).not.toHaveBeenCalled()
})

it("на последнем шаге блокирует возврат и отправку до проверки заменённого файла",async()=>{
  api.mockResolvedValueOnce({...options,max_storage_bytes:20_000_000})
  await ready(true)
  const {file,finish}=slowTaggedFile()
  await choose(file)
  for(const text of ["Назад",submit]){
    expect(button(text).disabled).toBe(true)
    expect(button(text).getAttribute("aria-describedby")).toBe("mp3-scan")
  }
  await act(async()=>finish())
  expect(button("Назад").disabled).toBe(false)
  expect(button(submit).disabled).toBe(true)
  expect(upload).not.toHaveBeenCalled()
})

async function ready(permissions = false) {
  await act(async () => root.render(<TrackUpload session={session}/>))
  expect(host.textContent).toContain(format)
  expect(input(1).disabled).toBe(true)
  expect(host.querySelector("input[type=file]")).toBeNull()
  await edit(0,"Рок")
  expect(button("Далее").disabled).toBe(true)
  await edit(1,"Инди")
  await click("Далее")
  expect(host.textContent).toContain(format)
  expect(host.querySelector("input[type=file]")).toBeNull()
  expect(input(0).value).toBe("Север")
  await edit(1,"Волна")
  await check(0)
  expect(button("Далее").disabled).toBe(true)
  await check(1)
  await click("Далее")
  expect(host.textContent).toContain(format)
  expect(host.textContent).toContain("Реальная отправка в закрытый канал")
  expect(api.mock.calls.map(call=>call[0])).toEqual(["uploads/options"])
  expect(host.querySelector(".z-ai input:checked")).toBeNull()
  expect(button("Выбрать MP3").disabled).toBe(true)
  await act(async()=>host.querySelectorAll<HTMLInputElement>(".z-ai input[type=radio]")[0].click())
  expect(button("Выбрать MP3").disabled).toBe(false)
  const file = new File(["synthetic bytes"],"track.MP3",{type:"audio/mpeg"})
  await choose(file)
  expect(button(submit).disabled).toBe(true)
  if (!permissions) await check(0)
  return file
}

it("связывает разрешения с выбранным MP3 и сбрасывает их при замене", async () => {
  api.mockResolvedValueOnce({...options,rights_revision:"2026-12-15.1"})
  await ready(true)
  const inputs = () => [...host.querySelectorAll<HTMLInputElement>(".zr-permissions input")]
  const send = () => host.querySelector<HTMLInputElement>(".tr-warning input")!
  const agree = async () => {
    expect(inputs()).toHaveLength(9)
    expect(inputs().every(input=>!input.checked)).toBe(true)
    for(const input of inputs()) await act(async()=>input.click())
    expect(send().disabled).toBe(true)
    for(const select of host.querySelectorAll<HTMLSelectElement>(".zr-permissions select")){
      expect(select.value).toBe("")
      await act(async()=>{
        select.value="none"
        select.dispatchEvent(new Event("change",{bubbles:true}))
      })
    }
    expect(send().disabled).toBe(false)
    await act(async()=>send().click())
    expect(button(submit).disabled).toBe(false)
  }
  await agree()
  const replacement=new File(["replacement"],"new.mp3",{type:"audio/mpeg"})
  await choose(replacement)
  expect(send().disabled).toBe(true)
  expect(send().checked).toBe(false)
  await agree()
  await click(submit)
  expect(upload.mock.calls[0][0]).toEqual({id:"example-1",audio:replacement,
    rights:"2026-12-15.1;composition,recording,performance,vocals,lyrics,placement,on_demand,first_airing,repeat_airing,no_samples,no_derivative"})
})

it("принимает только последовательный ввод и явное подтверждение отправки", async () => {
  const file = await ready()
  await click(submit)
  expect(api.mock.calls[1]).toEqual(["uploads","POST",{
    request_id:expect.stringMatching(/^[0-9a-f]{8}-.{4}-4/), artist:"Север", title:"Волна",
    genre:"Рок",style:"Инди",rights_music:true, rights_radio:true, used_ai:false, ai_origin:"none", ai_parts:[]
  }])
  expect(upload).toHaveBeenCalledTimes(1)
  expect(upload.mock.calls[0][0]).toEqual({id:"example-1",audio:file})
  expect(host.textContent).toContain("Трек на модерации")
  expect(host.textContent).not.toContain("Одобрено")
})

it("в студии требует карточку, явный выбор неизвестных значений и обложки до MP3", async () => {
  api.mockResolvedValueOnce({...options, city:"Ижевск", studio:true,
    dictionary:{revision:1,genres:["Рок"],styles:["Инди"]}, keys:["C","Cm"]})
  const field = (label: string) => [...host.querySelectorAll("label")].find(node => node.textContent?.startsWith(label))
    ?.querySelector<HTMLInputElement | HTMLSelectElement>("input,select")
  const fill = (label: string, value: string) => act(async () => {
    const node = field(label)!
    Object.getOwnPropertyDescriptor(node instanceof HTMLSelectElement ? HTMLSelectElement.prototype :
      HTMLInputElement.prototype,"value")!.set!.call(node,value)
    node.dispatchEvent(new Event(node instanceof HTMLSelectElement ? "change" : "input",{bubbles:true}))
  })
  await act(async () => root.render(<TrackUpload session={session}/>))
  expect(host.querySelectorAll(".tr-steps li")).toHaveLength(5)
  await fill("Название композиции","Волна")
  await fill("Жанр","Рок")
  await fill("Стиль","Инди")
  await click("Далее")
  expect(button("Далее").disabled).toBe(true)
  await act(async () => field("BPM не определён")!.click())
  await fill("Тональность","unknown")
  await fill("Инструментал","yes")
  await fill("Официально выпущен","no")
  await click("Далее")
  expect(field("Автор текста")).toBeUndefined()
  await fill("Автор музыки","Север")
  await check(0)
  await check(1)
  await click("Далее")
  expect(button("Далее").disabled).toBe(true)
  expect(host.querySelector('input[aria-label="Файл MP3"]')).toBeNull()
  await click("Использовать обложку RADIO ZRD")
  await click("Далее")
  await act(async()=>host.querySelectorAll<HTMLInputElement>(".z-ai input[type=radio]")[1].click())
  await choose(new File(["synthetic bytes"],"track.mp3",{type:"audio/mpeg"}))
  await act(async()=>host.querySelector<HTMLInputElement>(".tr-warning input[type=checkbox]")!.click())
  await click(submit)
  expect(api.mock.calls.find(call => call[0] === "uploads")?.[2]).toMatchObject({
    artist:"Север", title:"Волна", genre:"Рок", style:"Инди", rights_music:true, rights_radio:true,
    used_ai:true,ai_origin:"partial",ai_parts:[],details:{city:"Ижевск", genres:["Рок"],styles:["Инди"],bpm:null,key:null,
      instrumental:true,released:false,composer:"Север",lyricist:null,cover:"standard",rights_cover:true}
  })
  expect(upload).toHaveBeenCalledTimes(1)
})

it("отклоняет чужой формат, пустой файл и превышение лимита сервера", async () => {
  api.mockResolvedValueOnce({...options,max_file_bytes:16})
  await ready()
  for (const file of [new File(["x"],"track.wav"), new File([],"empty.mp3"),
      new File(["x".repeat(17)],"large.mp3")]) {
    await choose(file)
    expect(button(submit).disabled).toBe(true)
    expect(host.querySelector('[role="alert"]')).not.toBeNull()
  }
  expect(upload).not.toHaveBeenCalled()
})

it("при смене жанра требует новый стиль", async () => {
  await ready()
  await click("Назад")
  await click("Назад")
  await edit(0,"Джаз")
  expect(input(1).value).toBe("")
  expect(button("Далее").disabled).toBe(true)
  expect(host.querySelector("input[type=file]")).toBeNull()
  expect(upload).not.toHaveBeenCalled()
})

it.each(["pending","processing","uncertain","approved","rejected"])("не дублирует передачу после потери ответа и %s", async status => {
  await ready()
  upload.mockRejectedValueOnce(new RequestError(0,"Сеть недоступна"))
  await click(submit)
  api.mockResolvedValueOnce({upload_id:"example-1",status})
  await click("Проверить и повторить при необходимости")
  expect(api.mock.calls[2]).toEqual(api.mock.calls[1])
  expect(upload).toHaveBeenCalledTimes(1)
  if (status !== "pending") expect(host.textContent).not.toContain("Заявка принята")
})

it("показывает прогресс, не принимает двойное нажатие, разрешает заменить неверный MP3", async () => {
  await ready()
  let reject!: (reason:unknown)=>void
  upload.mockImplementationOnce((_,__,progress) => {
    progress(42)
    return new Promise((_resolve,fail) => {reject=fail})
  })
  await act(async () => { const send = button(submit); send.click(); send.click() })
  expect(upload).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain("42%")
  await act(async () => reject(new RequestError(422,"Нужен MP3 320")))
  expect(host.textContent).toContain("Нужен MP3 320")
  expect(button(submit).disabled).toBe(true)
  expect(button("Заменить MP3").disabled).toBe(false)
})

it.each(["cancelled", "processing"])("останавливает браузерную передачу и показывает серверный результат отмены %s",
  async status => {
    api.mockResolvedValueOnce({...options,cancel_enabled:true})
    await ready()
    let active!: AbortSignal
    upload.mockImplementationOnce((_,signal) => {
      active = signal
      return new Promise((_resolve,reject) => signal.addEventListener("abort",
        () => reject(new DOMException("Aborted","AbortError")), {once:true}))
    })
    await click(submit)
    const requestId = api.mock.calls[1][2].request_id
    api.mockResolvedValueOnce({upload_id:"example-1",status})
    await click("Отменить отправку")
    expect(active.aborted).toBe(true)
    expect(api.mock.calls[2]).toEqual(["uploads/attempts/" + requestId, "DELETE"])
    expect(upload).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain(status === "cancelled" ? "Отправка остановлена до приёма MP3" :
      "Сервер уже принял файл. Отмена отправки недоступна.")
  })

it("после повторного открытия восстанавливает только данные черновика и проверяет заявку перед передачей",
  async () => {
    api.mockResolvedValueOnce({...options,cancel_enabled:true})
    await ready()
    upload.mockRejectedValueOnce(new RequestError(0,"Сеть недоступна"))
    await click(submit)
    const requestId = api.mock.calls[1][2].request_id
    const remembered = sessionStorage.getItem("zrd.upload-draft.v1.user-1") || ""
    expect(remembered).toContain(requestId)
    expect(remembered).toContain("Волна")
    expect(remembered).not.toContain("track.MP3")
    expect(remembered).not.toContain("synthetic bytes")
    expect(remembered).not.toContain("rights_music")
    await act(async () => root.render(<div/>))
    api.mockResolvedValueOnce({...options,cancel_enabled:true})
      .mockResolvedValueOnce({upload_id:"example-1",status:"draft",artist:"Север",title:"Волна"})
    await act(async () => root.render(<TrackUpload session={session}/>))
    expect(host.textContent).toContain("Заявка на сервере найдена")
    expect(host.textContent).toContain("Север — Волна")
    expect(host.textContent).not.toContain("track.MP3")
    const retry = "Проверить и повторить при необходимости"
    expect(button(retry).disabled).toBe(true)
    const file = new File(["synthetic bytes"],"track.MP3",{type:"audio/mpeg"})
    await choose(file)
    await check(0)
    api.mockResolvedValueOnce({upload_id:"example-1",status:"draft"})
    await click(retry)
    expect(api.mock.calls.at(-1)).toEqual(["uploads/attempts/" + requestId, "GET"])
    expect(api.mock.calls.filter(call => call[0] === "uploads")).toHaveLength(1)
    expect(upload.mock.calls.at(-1)?.[0]).toEqual({id:"example-1",audio:file})
    expect(sessionStorage.getItem("zrd.upload-draft.v1.user-1")).toBeNull()
  })

it("не переносит незавершённый черновик между аккаунтами и версиями трека", async () => {
  await act(async () => root.render(<TrackUpload session={session}/>))
  await edit(0,"Рок")
  await edit(1,"Инди")
  const previousTrack = "00000000-0000-4000-8000-000000000022"
  api.mockResolvedValueOnce({...options,city:"Ижевск",studio:true,versions:true,
    previous_track:{id:previousTrack,artist:"Север",title:"Рассвет",genre:"Джаз",style:"Фьюжн",version_no:1}})
  await act(async () => root.render(<TrackUpload session={session} previousTrack={previousTrack}/>))
  expect(host.querySelector<HTMLInputElement>('[aria-label="Жанр"]')?.value).toBe("Джаз")
  expect(host.querySelector<HTMLInputElement>('[aria-label="Стиль"]')?.value).toBe("Фьюжн")
  const other = {...session, accountId:"user-2"}
  await act(async () => root.render(<TrackUpload session={other}/>))
  expect(input(0).value).toBe("")
  await act(async () => root.render(<TrackUpload session={session}/>))
  expect(input(0).value).toBe("Рок")
  expect(input(1).value).toBe("Инди")
  expect(host.querySelector("input[type=checkbox]")).toBeNull()
})

it("не открывает загрузку и не запрашивает треки до города или без полномочий", async () => {
  session.me.city_id = null
  await act(async () => root.render(<TrackUpload session={session}/>))
  expect(host.textContent).toContain("Сначала выберите город")
  session.me={role:"user",city_id:"city"}
  await act(async () => root.render(<TrackModeration session={session}/>))
  expect(host.textContent).toContain("Нет доступа")
  expect(api).not.toHaveBeenCalled()
})

it.each([["owner","Одобрить","approved"],["admin","Отклонить","rejected"]])(
  "показывает свою загрузку и запрашивает подтверждение решения у %s", async (role,label,decision) => {
    session.me.role = role
    await act(async () => root.render(<TrackModeration session={session}/>))
    expect(host.textContent).toContain("Ваша загрузка")
    expect(host.textContent).toContain("Север — Волна")
    await click(label)
    expect(api).toHaveBeenCalledTimes(1)
    await click("Подтвердить")
    expect(api.mock.calls[1]).toEqual(["moderation/tracks/example-1","POST",{decision}])
    expect(api.mock.calls[2]).toEqual(["moderation/tracks"])
  })

it("закрывает защищённое прослушивание при переходе в эфир", async () => {
  const play = vi.fn(), pause = vi.fn(), stopRadio = vi.fn()
  vi.stubGlobal("Audio", class {play=play; pause=pause; removeAttribute=vi.fn()})
  const revoke = vi.spyOn(URL,"revokeObjectURL")
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:test-audio")
  session.audio=vi.fn(async () => new Blob(["mp3"],{type:"audio/mpeg"}))
  await act(async () => root.render(<TrackModeration session={session} onPlay={stopRadio}/>))
  await click("Прослушать MP3")
  expect(session.audio).toHaveBeenCalledWith("/api/v1/moderation/tracks/example-1/audio",expect.any(AbortSignal))
  expect(stopRadio).toHaveBeenCalled()
  expect(play).toHaveBeenCalled()
  await act(async () => root.render(<TrackModeration session={session} visible={false}/>))
  expect(revoke).toHaveBeenCalledWith("blob:test-audio")
  expect(pause).toHaveBeenCalled()
})

it("передаёт сырые байты с авторизацией только по своему пути", async () => {
  const file = new File(["synthetic"],"example.mp3")
  const open = vi.fn(), set = vi.fn(), progress = vi.fn(), send = vi.fn()
  vi.stubGlobal("XMLHttpRequest",class {
    open=open; setRequestHeader=set; upload:any={}; onload:any; onloadend:any
    response={status:"pending"}; status=200
    send(value:File) {
      send(value)
      this.upload.onprogress({lengthComputable:true,loaded:50,total:100})
      this.onload()
      this.onloadend()
    }
  })
  const transfer = uploader("test-only")
  const {signal} = new AbortController()
  await expect(transfer({id:"../other",audio:file},signal,progress)).rejects.toMatchObject({status:422})
  expect(open).not.toHaveBeenCalled()
  await transfer({id:"example-1",audio:file},signal,progress)
  expect(open).toHaveBeenCalledWith("PUT","/api/v1/uploads/example-1/audio")
  expect(set.mock.calls).toEqual([["Authorization","Bearer test-only"],["Content-Type","audio/mpeg"]])
  expect(send.mock.calls[0][0]).toBe(file)
  expect(progress).toHaveBeenCalledWith(50)
})

it("открывает загрузку после ручного ввода города при пустом справочнике", async () => {
  history.replaceState(null,"","/#upload")
  const manual = vi.fn()
  vi.stubGlobal("fetch", async (path:string, request:RequestInit) => {
    if (path === "/lab/launch") return Response.json({init_data:"demo"})
    if (path.endsWith("auth/telegram")) return Response.json({access_token:"test-only",me:{role:"admin",city_id:null}})
    if (path.endsWith("cities?q=")) return Response.json({items:[],next_cursor:null})
    if (path.endsWith("cities/manual")) {
      manual(request.method,JSON.parse(String(request.body)))
      return Response.json({role:"admin",city_id:"city"})
    }
    if (path.endsWith("professional/me")) return Response.json({active:true,name:"Север",specialties:["Музыкант"]})
    if (path.endsWith("uploads/options")) return Response.json(options)
    throw new Error("unexpected")
  })
  await act(async () => root.render(<App/>))
  await act(async () => { await new Promise(r=>setTimeout(r,240)) })
  expect(host.textContent).not.toContain(format)
  await click("Ввести вручную")
  await edit(0,"Самара")
  await edit(1,"Самарская область")
  await click("Сохранить город")
  expect(manual).toHaveBeenCalledWith("POST",{city:"Самара",region:"Самарская область"})
  expect(host.textContent).toContain(format)
})
