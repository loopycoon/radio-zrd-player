import {afterEach,beforeEach,expect,it,vi} from "vitest"
import {act} from "react"
import {createRoot,type Root} from "react-dom/client"
import type {Session} from "../src/api"
import {MomentComposerHost,Moments,cluster} from "../src/Moments"

let root:Root, host:HTMLElement, api:ReturnType<typeof vi.fn>, session:Session
const row={id:"a",body:"Какой бас!",position_ms:83000,created_at:"2026-01-01T00:00:00Z",
  name:"Борис",replies:2,reactions:[{emoji:"🔥",total:4,mine:false}]}
const marker={ms:83000,total:1,first:"a"}
const seek=vi.fn()
const peaks=vi.fn()
let auto=false
beforeEach(()=>{
  auto=false
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  host=document.createElement("div")
  document.body.append(host)
  root=createRoot(host)
  seek.mockReset()
  peaks.mockReset()
  api=vi.fn(async(path:string,method:string,data:any)=>{
    if(path.endsWith("/peaks"))return peaks(path)
    if(path==="moments/preferences"){
      if(method==="PUT")auto=data.enabled
      return {enabled:auto}
    }
    if(path.includes("/markers"))return {revision:1,items:[marker],duration_ms:path.includes("/long/")?419000:190000}
    if(path.includes("/items?"))return {items:[row],next:null}
    if(path.endsWith("/items"))return {id:"a"}
    throw Error("unexpected "+path)
  })
  session={api,accountId:"a",lab:true,me:{role:"user",city_id:"x"},audio:vi.fn()}
})
afterEach(async()=>{
  await act(async()=>root.unmount())
  host.remove()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
const draw=(positionMs?:number,version="first")=>act(async()=>root.render(<>
  <MomentComposerHost session={session}/>
  <Moments session={session} trackId="record" versionId={version} durationMs={190000}
    positionMs={positionMs} peaks={[2,4,3,7]} live active onSeek={seek} playbackId={"p"+version}/>
</>))
const click=(button:string)=>act(async()=>{
  const found=[...host.querySelectorAll("button")].find(el=>el.textContent?.trim()===button||el.ariaLabel===button||el.getAttribute("aria-label")===button)
  if(!found)throw Error("Нет кнопки "+button)
  found.click()
})
it("держит 01:23, запись, её версию и исходный эфир до отправки после смены",async()=>{
  await draw(83000)
  await click("Написать · 01:23")
  const input=host.querySelector("textarea")!
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!.call(input,"Бас!")
    input.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await draw(105000)
  await draw(500,"next")
  expect(host.textContent).toContain("Комментарий к моменту 01:23")
  await click("Отправить")
  expect(api).toHaveBeenCalledWith("moments/first/items","POST",expect.objectContaining({
    position_ms:83000,playback_id:"pfirst",track_id:"record",body:"Бас!"}))
})
it("при неизвестной задержке предлагает выбор, отметка не перематывает эфир",async()=>{
  await draw()
  expect(host.textContent).toContain("Выберите момент")
  expect(host.querySelector<HTMLButtonElement>(".mm-emoji button")!.disabled).toBe(true)
  await click("Открыть комментарии 01:23 · 1")
  expect(host.textContent).toContain("Какой бас!")
  expect(seek).not.toHaveBeenCalled()
  const slide=host.querySelector("input[type=range]")!
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(slide,"134000")
    slide.dispatchEvent(new Event("input",{bubbles:true}))
  })
  await click("🔥")
  expect(api).toHaveBeenCalledWith("moments/first/items","POST",expect.objectContaining({emoji:"🔥",position_ms:134000}))
})
it("показывает карточку только по выбору слушателя и однократно",async()=>{
  await draw(82000)
  expect(host.querySelector(".mm-auto")).toBeNull()
  await act(async()=>host.querySelector<HTMLInputElement>("[role=switch]")!.click())
  expect(api).toHaveBeenCalledWith("moments/preferences","PUT",{enabled:true})
  await draw(83100)
  expect(host.querySelector(".mm-auto")?.textContent).toContain("Какой бас!")
  await click("Закрыть комментарий")
  await draw(82500)
  await draw(83500)
  expect(host.querySelector(".mm-auto")).toBeNull()
})
it("группирует соседние отметки и пропускает промежуточные после перемотки",async()=>{
  expect(cluster([marker,{...marker,ms:86000}],190000,340)).toEqual([
    expect.objectContaining({ms:83000,total:2,until:87000})])
  auto=true
  await draw(30000)
  await draw(87000)
  expect(host.querySelector(".mm-auto")).toBeNull()
})

const renderRadio=(versionId:string,playbackId?:string)=>act(async()=>root.render(
  <Moments session={session} trackId="track" versionId={versionId} peaks={[]} durationMs={419000}
    positionMs={83000} live active playbackId={playbackId}/>
))
const bars=()=>host.querySelectorAll(".mm-graph svg line")

it("запрашивает одну волну до и после синхронизации эфира",async()=>{
  let finish!:(data:{peaks:number[]})=>void
  peaks.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}))
  await renderRadio("version")
  await renderRadio("version","airing")
  expect(peaks).toHaveBeenCalledTimes(1)
  expect(peaks).toHaveBeenCalledWith("music/versions/version/peaks")
  await act(async()=>finish({peaks:[2,7,3,9]}))
  expect(bars()).toHaveLength(4)
  expect(host.querySelector(".mm-now")).not.toBeNull()
})

it("сохраняет отметку при повторной загрузке после пустого ответа и занятости декодера",async()=>{
  vi.useFakeTimers()
  peaks.mockResolvedValueOnce({peaks:[]}).mockResolvedValueOnce({peaks:[],state:"busy"})
    .mockResolvedValueOnce({peaks:[4,9,0]})
  await renderRadio("v","airing")
  const range=host.querySelector(".mm-graph input")!
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(range,"97000")
    range.dispatchEvent(new Event("input",{bubbles:true}))
  })
  for(const ms of [1200,3000])await act(async()=>{await vi.advanceTimersByTimeAsync(ms)})
  expect(bars()).toHaveLength(3)
  expect(host.textContent).toContain("Выбрано 01:37")
  expect(seek).not.toHaveBeenCalled()
})

it("игнорирует запоздавший ответ предыдущей версии и позволяет повторить декодирование",async()=>{
  let finish!:(data:{peaks:number[]})=>void
  peaks.mockReturnValueOnce(new Promise(resolve=>{finish=resolve}))
    .mockResolvedValueOnce({peaks:[],state:"decode_failed"}).mockResolvedValueOnce({peaks:[3,6]})
  await renderRadio("first","one")
  await renderRadio("second","two")
  await act(async()=>finish({peaks:[1,2,3,4]}))
  expect(bars()).toHaveLength(0)
  await click("Загрузить волну ещё раз")
  expect(bars()).toHaveLength(2)
  expect(peaks).toHaveBeenLastCalledWith("music/versions/second/peaks")
})

it("не запрашивает повторно закрытую запись",async()=>{
  vi.useFakeTimers()
  peaks.mockRejectedValueOnce({status:403})
  await renderRadio("v","airing")
  await act(async()=>{await vi.advanceTimersByTimeAsync(10000)})
  expect(peaks).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain("Нет доступа к волне")
  expect(bars()).toHaveLength(0)
})

it("на 06:59 разделяет реакцию 06:01 и текущее воспроизведение после сетевого сбоя",async()=>{
  vi.useFakeTimers()
  peaks.mockRejectedValueOnce({status:503}).mockResolvedValueOnce({peaks:[12,93,54,20]})
  await renderRadio("long","live")
  expect(host.textContent).toContain("Загрузка прервалась")
  await act(async()=>{await vi.advanceTimersByTimeAsync(1200)})
  const input=host.querySelector(".mm-graph input")!
  await act(async()=>{
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(input,"361000")
    input.dispatchEvent(new Event("input",{bubbles:true}))
  })
  expect(host.textContent).toContain("Выбрано 06:01")
  expect(host.textContent).toContain("06:59")
  expect(host.querySelectorAll(".mm-graph i").length).toBe(2)
  expect(bars()[0].getAttribute("stroke")).toBe("#b9f64a")
  expect(bars()[3].getAttribute("stroke")).toBe("#77808a")
  await click("🔥")
  expect(api).toHaveBeenCalledWith("moments/long/items","POST",
    expect.objectContaining({emoji:"🔥",position_ms:361000,playback_id:"live"}))
})
