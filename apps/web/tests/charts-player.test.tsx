import {act} from "react"
import {createRoot} from "react-dom/client"
import {it,expect,vi} from "vitest"
import {Charts} from "../src/Charts"
import {Editorial} from "../src/Editorial"
import {LibraryProvider} from "../src/Library"
import {playLibrary} from "../src/LibraryPlayer"
import {airingDuration,firstAir} from "../src/RadioTest"
import type {Session} from "../src/api"

const rows=Array.from({length:12},(_,i)=>({
  title:"Свет "+i,track_id:"t"+i,track_version_id:"v"+i,version_no:1,rank:i+1,
  artist_name:"Группа",artist:"Группа",artist_id:"a"+i,genre:i<10?"Рок":"Джаз",style:"Инди",
  votes:10,approval_percent:90,score:70-i,duration_seconds:140,used_ai:false,
  playable:i!==1,audio_url:i===1?null:"/api/v1/music/audio/v"+i
}))

async function mounted(n:number,run:(host:HTMLElement,api:ReturnType<typeof vi.fn>,audio:ReturnType<typeof vi.fn>)=>Promise<void>,onPlay?:()=>void){
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT",true)
  vi.spyOn(HTMLMediaElement.prototype,"play").mockImplementation(async function(this:HTMLMediaElement){
    this.dispatchEvent(new Event("playing"))
  })
  vi.spyOn(HTMLMediaElement.prototype,"pause").mockImplementation(function(this:HTMLMediaElement){
    this.dispatchEvent(new Event("pause"))
  })
  vi.spyOn(HTMLMediaElement.prototype,"load").mockImplementation(()=>{})
  vi.spyOn(URL,"createObjectURL").mockReturnValue("blob:approved")
  vi.spyOn(URL,"revokeObjectURL").mockImplementation(()=>{})
  const api=vi.fn(async(path:string,method?:string,body?:{versions?:string[]})=>{
    if(path.startsWith("charts?")){
      const q=new URLSearchParams(path.split("?")[1])
      const leaders=q.get("leaders")
      const found=rows.slice(0,n).filter(row=>!q.has("genre")||q.get("genre")===row.genre)
      const items=leaders==="genre"?found.filter((row,i)=>i===found.findIndex(s=>s.genre===row.genre))
        .map(row=>({...row,winning_genre:row.genre,rank:1})):found.slice(0,Number(leaders)||n)
      return {items,leaders,qualified:found.length,genres:["Джаз","Рок"],minimum_votes:10,total:items.length,
        time_zone:"Europe/Samara",since:q.get("period")==="all"?null:"2026-12-15T20:00:00Z"}
    }
    if(path==="music/library")return {favorites:["t2"],playlists:[]}
    if(path==="music/editorial")return {revision:1,items:rows.slice(0,Math.min(10,n))}
    if(path==="music/library/versions")return rows.filter(row=>row.rank!==1&&body?.versions?.includes(row.track_version_id))
    if(path==="moments/preferences")return {enabled:false}
    return {items:[]}
  })
  const audio=vi.fn(async()=>new Blob(["test"],{type:"audio/mpeg"}))
  const session={api,me:{role:"user",city_id:"city"},lab:false,audio} as unknown as Session
  const host=document.createElement("div")
  document.body.append(host)
  const root=createRoot(host)
  try {
    await act(async()=>root.render(<LibraryProvider session={session} onPlay={onPlay}>
      <Charts session={session}/><Editorial session={session}/>
    </LibraryProvider>))
    await run(host,api,audio)
  }finally{
    await act(async()=>root.unmount())
    host.remove()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
}

function press(host:HTMLElement,label:string){
  const node=[...host.querySelectorAll("button")].find(n=>n.textContent===label)
  expect(node).toBeTruthy()
  return act(async()=>node!.click())
}

it.each([0,1,3,5,12])("все длины и лидеры жанров при %i записях",n=>mounted(n,async(host,api,audio)=>{
  const table=host.querySelector<HTMLElement>(".ch-page")!
  const count=()=>table.querySelectorAll(".ch-list li").length
  for(const limit of [10,5,3]){
    await press(table,"Топ-"+limit)
    expect(count()).toBe(Math.min(n,limit))
    if(n===0)expect(table.textContent).toContain("Пока нет треков")
    if(n>0&&n<limit)expect(table.textContent).toContain("Доступно "+n+" из "+limit)
  }
  await press(table,"Лучшее")
  expect(count()).toBe(n>10?2:n?1:0)
  await press(table,"За неделю")
  expect(api).toHaveBeenCalledWith("charts?period=week&kind=tracks&leaders=genre")
  expect(table.textContent).toContain("2026")
  if(n===12){
    await press(table,"Все жанры")
    const input=table.querySelector("input[type=search]")!
    await act(async()=>{
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!.call(input,"дЖ")
      input.dispatchEvent(new Event("input",{bubbles:true}))
    })
    expect(table.querySelector(".ch-menu")?.textContent).not.toContain("Рок")
    await press(table,"Джаз")
    expect(count()).toBe(1)
    await act(async()=>table.querySelector<HTMLButtonElement>(".ch-winning")!.click())
    expect(count()).toBe(2)
    expect(table.querySelector(".ch-title a")?.getAttribute("href")).toBe("#track/t10/version/v10")
    expect(table.querySelector(".ch-title a+a")?.getAttribute("href")).toBe("#artist/a10")
  }
  expect(audio).not.toHaveBeenCalled()
}))

it("пропускает отзыв прав, сохраняет мини-плеер и время комментария, управляет из обоих списков",()=>
  mounted(5,async(host,api,audio)=>{
    const table=host.querySelector<HTMLElement>(".ch-page")!
    const top=host.querySelector<HTMLElement>(".ed-top")!
    const click=async(selector:string)=>act(async()=>host.querySelector<HTMLButtonElement>(selector)!.click())
    await press(table,"Топ-3")
    expect(table.querySelectorAll('[aria-label="Добавить в плейлист"]')).toHaveLength(3)
    expect(table.querySelector('[aria-label="Убрать из избранного"]')).toBeTruthy()
    expect(table.querySelector('[aria-label="Слушать Свет 1"]')).toBeNull()
    await press(table,"Слушать всё")
    expect(api).toHaveBeenCalledWith("music/library/versions","POST",{versions:["v0"]})
    expect(api).toHaveBeenCalledWith("music/library/versions","POST",{versions:["v2"]})
    expect(api.mock.calls.filter(([p])=>p==="radio/access")).toHaveLength(2)
    expect(audio).toHaveBeenCalledTimes(1)
    expect(audio).toHaveBeenCalledWith("/api/v1/music/audio/v2",expect.any(AbortSignal))
    expect(host.querySelector(".lib-mini")?.textContent).toContain("Свет 2")
    for(const list of [table,top])expect(list.querySelector('li[aria-current]')?.textContent).toContain("Свет 2")
    await click('.ch-list [aria-label="Пауза · Свет 2"]')
    await click('.ed-top [aria-label="Слушать Свет 2"]')
    expect(audio).toHaveBeenCalledTimes(1)
    await click(".lib-mini .lib-label")
    const media=host.querySelector("audio")!
    await act(async()=>{
      Object.defineProperty(media,"currentTime",{configurable:true,value:68.125})
      media.dispatchEvent(new Event("timeupdate"))
    })
    expect(host.querySelector(".mm-compose")?.textContent).toContain("1:08")
    await click('[aria-label="Свернуть"]')
    expect(table.querySelectorAll(".ch-list li")).toHaveLength(3)
    await click('.ed-top [aria-label="Слушать Свет 3"]')
    expect(audio).toHaveBeenLastCalledWith("/api/v1/music/audio/v3",expect.any(AbortSignal))
    expect(table.querySelector('li[aria-current]')).toBeNull()
    await act(async()=>{media.dispatchEvent(new Event("ended"))})
    expect(audio).toHaveBeenLastCalledWith("/api/v1/music/audio/v4",expect.any(AbortSignal))
  }))

it("сохраняет эфир при отсутствии записи и переходит к точке только после выдачи разрешённого аудио",async()=>{
  const handoff=vi.fn()
  await mounted(3,async(host,api,audio)=>{
    const open=(id:string)=>act(async()=>playLibrary({versions:[id],startMs:31000,fromRadio:true}))
    await open("v0")
    await open("v1")
    expect(handoff).not.toHaveBeenCalled()
    expect(audio).not.toHaveBeenCalled()
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled()
    audio.mockRejectedValueOnce(new Error("connection interrupted"))
    await open("v2")
    expect(handoff).not.toHaveBeenCalled()
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled()
    await open("v2")
    expect(api).toHaveBeenCalledWith("music/library/versions","POST",{versions:["v2"]})
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalledTimes(1)
    expect(handoff).toHaveBeenCalledTimes(1)
    expect(host.querySelector("audio")!.currentTime).toBe(31)
  },handoff)
})

it("при долгой буферизации берёт длительность только у точного выхода в эфир",()=>{
  const history:NonNullable<NonNullable<ReturnType<typeof firstAir>["main"]>["history"]>=[]
  function push(sequence:number,id:string,duration:number){
    const row={active:true,artist:"Группа",title:"Свет",sequence,track_version_id:"same",playback_session_id:id,
      marker:sequence+"-same-"+id,details:{track_id:"t",artist_id:"a",genre:"Поп",style:"Инди",duration_seconds:duration}}
    return firstAir(row,history).main
  }
  push(1,"a".repeat(32),120)
  const now=push(2,"b".repeat(32),183)
  const heard={sequence:1,version_id:"same",airing_id:"a".repeat(32)}
  expect(airingDuration(heard,now)).toBe(120)
  expect(airingDuration({...heard,sequence:2},now)).toBeUndefined()
  expect(airingDuration({...heard,version_id:"other"},now)).toBeUndefined()
  expect(airingDuration(undefined,now)).toBeUndefined()
})
