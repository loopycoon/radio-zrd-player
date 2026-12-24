import { act } from "react"
import { createRoot } from "react-dom/client"
import { afterEach, expect, it, vi } from "vitest"
import { client } from "../src/api"
import { IcyTimeline, type Airing, outputPosition } from "../src/icy"
import { RadioTest } from "../src/RadioTest"

const first = {sequence:11,version_id:"tone-440",airing_id:"a".repeat(32)}
const second = {sequence:12,version_id:"tone-880",airing_id:"b".repeat(32)}
const repeat = {...first,sequence:13,airing_id:"c".repeat(32)}
const interval = 3840

// Binary fixture for the transport parser only. It doesn't claim to decode MP3 audio.
function packet(event?: Airing,skip=0) {
  const title = event ? "StreamTitle='" + event.sequence + "-" + event.version_id + "-" + event.airing_id + "';" : ""
  const tag = new TextEncoder().encode(title)
  const blocks = Math.ceil(tag.length/16)
  const data = new Uint8Array(interval+1+blocks*16)
  for (let i=skip; i+3<interval; i+=960) data.set([255,251,228,64],i)
  data[interval] = blocks
  data.set(tag,interval+1)
  return data
}
const join = (...packets: Uint8Array[]) => new Uint8Array(packets.flatMap(p => [...p]))

const reviewText="Понравилось сочетание струнных и ударных в припеве."
async function explainLike(){
  await click("Лайк")
  expect(host.textContent).toContain("Расскажи, что тебе понравилось")
  const field = host.querySelector("dialog textarea")!
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,reviewText)
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
}

it("разбирает заголовки и ICY при произвольной фрагментации, удаляет неполный первый фрейм", () => {
  const timeline = new IcyTimeline(interval)
  const aligned = join(packet(first,421),packet(undefined,421),packet(undefined,421),packet(undefined,421))
  const chunks = []
  for (let i=0;i<aligned.length;i+=7) chunks.push(...timeline.feed(aligned.slice(i,i+7)))
  const pcmSource = join(...chunks)
  expect(pcmSource.length).toBe(15*960)
  for (let i=0;i<pcmSource.length;i+=960) expect(pcmSource[i]).toBe(255)
  expect(new TextDecoder().decode(pcmSource)).not.toContain("StreamTitle")
  expect(timeline.at(0.25)).toEqual(first)
})

it("идентификатор эфира определяется по курсору, не по пришедшей последней метке", () => {
  const timeline = new IcyTimeline(interval)
  for (let i=0;i<160;i++) {
    const tag = i===0 ? first : i===60 ? second : i===120 ? repeat : undefined
    Array.from(timeline.feed(packet(tag)))
  }
  const head = 14
  expect(timeline.at(head)).toEqual(repeat)
  expect(timeline.at(head-5.85)).toEqual(second)
  expect(timeline.at(head-10)).toEqual(first)
  expect(timeline.at(61*0.096)).toBeUndefined()
  expect(timeline.at(5,3)).toBeUndefined()
  expect(timeline.at(0)).toBeUndefined()
  expect(timeline.at(99)).toBeUndefined()
  expect(new IcyTimeline(interval).at(5)).toBeUndefined()
})

it("при испорченном формате и повторе старого эфира исключает ложную синхронизацию", () => {
  expect(() => new IcyTimeline(0)).toThrow()
  const timeline = new IcyTimeline(interval)
  expect(() => [...timeline.feed(join(packet(second),packet(first)))]).toThrow()
  expect(() => [...new IcyTimeline(interval).feed(new Uint8Array(interval+1))]).toThrow()
})

it("учитывает текущее устройство вывода, паузу и отсутствие оценки задержки", () => {
  const audio = {currentTime:7.5,playbackRate:1,readyState:4,paused:false} as HTMLAudioElement
  const graph = {baseLatency:0.01,outputLatency:0.23,state:"running"} as AudioContext
  expect(outputPosition(audio,graph)).toBeCloseTo(7.26)
  expect(outputPosition(audio)).toBe(7.5)
  expect(outputPosition({...audio,paused:true} as HTMLAudioElement)).toBeUndefined()
})

const host = document.createElement("div")
let root: ReturnType<typeof createRoot> | undefined
let source: Source
let media: AudioFixture

class Source extends EventTarget {
  static isTypeSupported = (codec:string) => codec === "audio/mpeg"
  constructor(){super(); source=this}
  addSourceBuffer() {
    const buffer = new EventTarget()
    return Object.assign(buffer, {
      buffered:{length:0},
      appendBuffer: () => queueMicrotask(() => buffer.dispatchEvent(new Event("updateend")))
    })
  }
}
class AudioFixture {
  constructor(){ media=this }
  currentTime = 0.4
  paused = false
  playbackRate = 1
  readyState = 4
  buffered = {length:1,end:()=>2}
  onplaying = () => {}
  play = async () => {this.onplaying()}
  pause = () => {this.paused=true}
  load = () => {}
  removeAttribute = () => {}
}
afterEach(async () => {
  if (root) await act(async () => root?.unmount())
  root = undefined
  host.remove()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})
const button = (text:string) =>
  [...host.querySelectorAll("button")].find(el => el.textContent?.trim() === text)!
const click = (text:string) => act(async () => button(text).click())
const tick = () => act(async () => {await vi.advanceTimersByTimeAsync(80)})

type Fixture = {
  lab?: boolean, history?: Airing[],
  onPost?: (index:number) => Response | undefined,
  onGet?: (index:number) => Response | undefined
}
async function setup(icy=true, {lab=true,history,onPost,onGet}: Fixture = {}) {
  // An explicit display tick keeps clicks between two successive samples deterministic.
  vi.useFakeTimers({toFake:["setInterval","clearInterval"]})
  const initial = lab ? first : {...first,version_id:"music-1"}
  const following = lab ? second : {...second,version_id:"music-2"}
  document.body.append(host)
  root = createRoot(host)
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.stubGlobal("AudioContext",undefined)
  vi.stubGlobal("MediaSource",Source)
  vi.stubGlobal("Audio",AudioFixture)
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:test")
  vi.spyOn(URL,"revokeObjectURL").mockImplementation(() => {})
  const requests: Record<string,unknown>[] = []
  const urls: string[] = []
  const authorizations: string[] = []
  let reads = 0
  const summary = {likes:0, dislikes:0, comments:[]}
  let signal: AbortSignal | undefined
  vi.stubGlobal("fetch",async (url:string, options:RequestInit) => {
    urls.push(url)
    if (url === (lab ? "/lab/on-air" : "/api/v1/radio/on-air")) return Response.json({
      "test-a":{...following,state:"live",history:history ?? [following,initial]}
    })
    if (url === "/radio/test-a") {
      expect(options.headers).toEqual({"Icy-MetaData":"1"})
      signal = options.signal!
      const body = new ReadableStream({start(controller){
        const packets = Array.from({length:20},(_,i) => packet(i===0 ? initial : i===9 ? following : undefined))
        controller.enqueue(join(...packets))
        signal?.addEventListener("abort",()=>controller.close())
      }})
      return new Response(body,{headers:icy ? {"icy-metaint": String(interval)} : {}})
    }
    if (url === "/api/v1/feedback?track_version_id=" + initial.version_id + "&include_vote=true")
      return onGet?.(++reads) ?? Response.json(summary)
    if (url === "/api/v1/feedback") {
      authorizations.push((options.headers as Record<string,string>).Authorization)
      const body = JSON.parse(String(options.body))
      requests.push(body)
      const handled = onPost?.(requests.length)
      if (handled) return handled
      if (body.value === -1) return Response.json({error:{message:"Нужен более подробный отзыв."}},{status:422})
      return Response.json({...summary,playback_session_id:body.playback_session_id,track_version_id:body.track_version_id,
        request_id:body.request_id,likes:1})
    }
    throw new Error("Unexpected request")
  })
  const reauthorize = vi.fn(async () => { render("refreshed") })
  const render = (token:string) => root?.render(
    <RadioTest api={client(token)} lab={lab} open expand={() => {}} reauthorize={reauthorize}/>)
  await act(async () => render("test-only"))
  await click("Слушать")
  await act(async () => {source.dispatchEvent(new Event("sourceopen"))})
  await tick()
  return {requests,signal,urls,authorizations,reauthorize}
}

const expected = {
  playback_session_id:first.airing_id, track_version_id:first.version_id, sequence:first.sequence,
  station_id:"test-a",selection:"cursor",value:1,comment:reviewText,
  request_id:expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
}

it("сохраняет ID открытой карточки для голоса после смены трека и сбрасывает курсор при переподключении",async () => {
  const {requests,signal} = await setup()
  expect(host.querySelector(".lab-server strong")?.textContent).toContain("tone-440")
  await click("Оценить или оставить отзыв")
  await explainLike()
  media.currentTime = 1.65
  await tick()
  expect(host.querySelector(".lab-server strong")?.textContent).toContain("tone-880")
  await click("Отправить на стенд")
  expect(requests).toEqual([expected])
  await click("Закрыть")
  await click("Переподключиться")
  expect(signal?.aborted).toBe(true)
  expect(button("Оценить или оставить отзыв").disabled).toBe(true)
})

it("переходит на обычный поток без ICY, сохраняет форму из истории при 422", async () => {
  const {requests} = await setup(false)
  expect(button("Оценить или оставить отзыв").disabled).toBe(true)
  await click("№11 · tone-440")
  await click("Дизлайк")
  const field = host.querySelector("textarea")!
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),"value")!.set!.call(field,"тест")
    field.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await click("Отправить на стенд")
  expect(requests).toEqual([{...expected,selection:"history",value:-1,comment:"тест"}])
  expect(host.querySelector("dialog")?.textContent).toContain("Нужен более подробный отзыв.")
  expect(field.value).toBe("тест")
})

it("отключает действие на 21 позиции вокруг границы, возвращает его только вместе с версией", async () => {
  await setup()
  for (let index=-10; index<=10; index++) {
    media.currentTime = 0.96 + index * 0.011
    await tick()
    expect(host.querySelector(".heard-card strong")).toBeNull()
    expect(button("Оценить или оставить отзыв").disabled).toBe(true)
  }
  media.currentTime = 1.45
  await tick()
  expect(host.querySelector(".heard-card strong")?.textContent).toContain("tone-880")
  expect(button("Оценить или оставить отзыв").disabled).toBe(false)
}, 15000)

it("проверяет и текст версии в момент клика, и смещение курсора между кадрами", async () => {
  await setup()
  const action = "Оценить или оставить отзыв"
  host.querySelector(".heard-card strong")!.textContent = ""
  await click(action)
  expect(host.querySelector("dialog")).toBeNull()
  expect(button(action).disabled).toBe(true)
  await tick()
  expect(host.querySelector(".heard-card strong")?.textContent).toContain("tone-440")
  media.currentTime = 1.4
  await click(action)
  expect(host.querySelector("dialog")).toBeNull()
  expect(host.textContent).toContain("Звук изменился")
})

it("при отсутствующей версии в истории сохраняет только допустимый ручной выбор", async () => {
  await setup(true, {history:[second,{...first,airing_id:""}]})
  expect(button("Оценить или оставить отзыв").disabled).toBe(true)
  expect(button("№11 · tone-440")).toBeUndefined()
  expect(button("№12 · tone-880")).toBeTruthy()
})

it("в основном приложении выбирает музыкальную версию без FFT, стенда и лабораторных запросов", async () => {
  const {requests, urls} = await setup(true,{lab:false})
  expect(host.textContent).not.toContain("СТЕНД")
  expect(host.textContent).not.toContain("На сервере")
  expect(host.querySelector(".heard-card strong")?.textContent).toBe("music-1 · эфир №11")
  await click("Оценить или оставить отзыв")
  expect(host.textContent).not.toContain("ТОЛЬКО ТЕСТ")
  await explainLike()
  await click("Отправить")
  expect(host.textContent).toContain("Отклик сохранён.")
  expect(urls).toContain("/api/v1/radio/on-air")
  expect(urls.some(path => path.startsWith("/lab/"))).toBe(false)
  expect(requests).toEqual([{...expected,track_version_id:"music-1"}])
})

it("повторяет запрос после 401 и потери ответа только по подтверждению и с тем же UUID", async () => {
  const {requests,authorizations,reauthorize} = await setup(true, {lab:false, onPost(index){
    if (index === 1) return Response.json({error:{code:"invalid_session"}},{status:401})
    if (index === 2) throw new TypeError("offline")
  }})
  await click("Оценить или оставить отзыв")
  await explainLike()
  await click("Отправить")
  expect(requests).toHaveLength(1)
  media.currentTime = 1.42
  await tick()
  await click("Войти повторно")
  expect(reauthorize).toHaveBeenCalledOnce()
  expect(requests).toHaveLength(1)
  expect(button("Дизлайк").disabled).toBe(true)
  expect(host.querySelector("dialog h2")?.textContent).toBe("music-1 · эфир №11")
  expect(host.querySelector(".heard-card strong")?.textContent).toBe("music-2 · эфир №12")
  await click("Подтвердить повтор")
  expect(requests).toHaveLength(2)
  expect(host.textContent).toContain("Отправка не подтверждена")
  await click("Подтвердить повтор")
  expect(requests).toEqual([requests[0],requests[0],requests[0]])
  expect(authorizations).toEqual(["Bearer test-only","Bearer refreshed","Bearer refreshed"])
  expect(host.textContent).toContain("Отклик сохранён.")
  await click("Закрыть")
  await click("№11 · music-1")
  await explainLike()
  await click("Отправить")
  expect(requests[3].request_id).not.toBe(requests[0].request_id)
})

it("не засчитывает чужой ответ и не теряет неподтверждённый запрос при случайном закрытии", async () => {
  const {requests} = await setup(true, {onPost(index) {
    if (index === 1) return Response.json({playback_session_id:second.airing_id,track_version_id:first.version_id})
  }})
  await click("Оценить или оставить отзыв")
  await explainLike()
  await click("Отправить на стенд")
  expect(host.textContent).toContain("Сервер не подтвердил привязку")
  await click("Закрыть")
  expect(host.querySelector("dialog")).toBeTruthy()
  await click("Подтвердить повтор")
  expect(requests).toEqual([requests[0],requests[0]])
})

it("восстанавливает только сводку при 401 во время открытия формы", async () => {
  const {requests} = await setup(true,{onGet(index){
    if (index === 1) return Response.json({}, {status:401})
  }})
  await click("Оценить или оставить отзыв")
  expect(button("Лайк").disabled).toBe(true)
  await click("Войти повторно")
  expect(button("Лайк").disabled).toBe(false)
  expect(requests).toHaveLength(0)
})

it.each([[403,"self_vote","свой трек"],[409,"wrong_airing","заново из истории"]] as const)(
  "останавливает отклонённый запрос HTTP %i", async (status,code,message) => {
    const {requests} = await setup(true, {onPost:() => Response.json({error:{code}}, {status})})
    await click("Оценить или оставить отзыв")
    await explainLike()
    await click("Отправить на стенд")
    expect(host.textContent).toContain(message)
    expect(button("Подтвердить повтор")).toBeUndefined()
    expect(requests).toHaveLength(1)
  })
