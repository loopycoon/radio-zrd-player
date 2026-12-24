import {useCallback, useEffect, useRef, useState, type ComponentType} from "react"
import {ChevronDown, Pause, Play, Repeat, Repeat1, Shuffle, SkipBack, SkipForward, X} from "lucide-react"
import {ArtworkView} from "./Artwork"
import {AiBadge} from "./AiBadge"
import {TrackRating} from "./TrackRating"
import {Moments} from "./Moments"
import {useListening} from "./metrics"
import {reportLink} from "./reportRoute"
import {ShareButton} from "./LibrarySharing"
import {RequestError, type Session} from "./api"
import {libraryError, shuffled, time, validVersion, versions, type Song} from "./libraryApi"

type Start = {versions:string[],startMs?:number,start?:string,shuffle?:boolean,playlistId?:string,mini?:boolean,
  fromRadio?:boolean}
type Queue = {source:string[],all:string[],order:string[],index:number,startMs:number,shuffle:boolean,ticket:number,playlistId?:string}
export function playLibrary(detail:Start) {
  window.dispatchEvent(new CustomEvent("zrd-play-tracks",{detail}))
}
export function stopLibrary() {
  window.dispatchEvent(new Event("zrd-stop-library"))
}
type Playback = {version?:string,active:boolean,loading:boolean}
const idle:Playback={active:false,loading:false}

// A list can mount after the player. Ask for its snapshot instead of keeping
// another queue or persisting any playback state between signed-in sessions.
export function useListPlayback(versions:string[]){
  const [now,show]=useState(idle)
  useEffect(()=>{
    const receive=(e:Event)=>show((e as CustomEvent<Playback>).detail)
    window.addEventListener("zrd-playback",receive)
    window.dispatchEvent(new Event("zrd-playback-query"))
    return ()=>window.removeEventListener("zrd-playback",receive)
  },[])
  const start=(version?:string)=>playLibrary({versions,start:version,mini:true,fromRadio:true})
  function toggle(version:string) {
    if(!versions.includes(version))return
    if(now.version!==version)start(version)
    else if(!now.loading)window.dispatchEvent(new CustomEvent("zrd-toggle-track",{detail:version}))
  }
  return {...now,start,toggle}
}
type Props={session:Session,onPlay?:()=>void,notice:(message:string)=>void,message:string,
  Actions:ComponentType<{trackId:string,versionId:string}>}
const currentSong=(q:Queue)=>q.order[q.index]
class MissingRecording extends Error {}

export function LibraryPlayer({session,onPlay,notice,Actions,message}:Props) {
  const request=useRef(0)
  const handoff=useRef<number|null>(null)
  const [queue,set]=useState<Queue>()
  const [song,show]=useState<Song>()
  const [full,expand]=useState(false)
  const [active,mark]=useState(false)
  const [position,tick]=useState(0)
  useListening(session,song?.track_version_id,active,position)
  const [duration,length]=useState(0)
  const [loading,wait]=useState(false)
  const [repeat,loop]=useState<"off"|"all"|"one">("off")
  const repeatMode=useRef(repeat)
  const media=useRef<HTMLAudioElement>(null)
  const dialog=useRef<HTMLDialogElement>(null)
  const startRef=useRef(onPlay)
  const resume=useRef<()=>Promise<void>>(async()=>{})
  useEffect(()=>{startRef.current=onPlay;repeatMode.current=repeat},[onPlay,repeat])
  const stop=useCallback(()=>{
    handoff.current=null
    media.current?.pause()
    set(undefined);show(undefined);expand(false);mark(false);wait(false)
  },[])
  useEffect(()=>{
    function play(event:Event) {
      const data=(event as CustomEvent<Start>).detail
      if(!Array.isArray(data?.versions))return
      const all=Array.from(new Set(data.versions.filter(validVersion)))
      if(!all.length)return
      // Radio permission does not imply a separate preview. Leave the local
      // stream playing until the authorized preview actually starts.
      const ticket=++request.current
      handoff.current=data.fromRadio?ticket:null
      if(!data.fromRadio)startRef.current?.()
      const order=data.shuffle?shuffled(all):all
      const index=data.start?Math.max(0,order.indexOf(data.start)):0
      const ms=Number.isFinite(data.startMs)?Math.max(0,data.startMs!):0
      set({source:all,all,order,index,startMs:ms,shuffle:!!data.shuffle,ticket,playlistId:data.playlistId})
      expand(!data.mini)
    }
    window.addEventListener("zrd-play-tracks",play)
    window.addEventListener("zrd-stop-library",stop)
    return ()=>{
      window.removeEventListener("zrd-play-tracks",play)
      window.removeEventListener("zrd-stop-library",stop)
    }
  },[stop])
  const selected=queue&&currentSong(queue)
  useEffect(()=>{
    const publish=()=>window.dispatchEvent(new CustomEvent<Playback>("zrd-playback",{
      detail:{version:selected,active,loading}
    }))
    const toggle=(e:Event)=>{
      if(!selected||loading||selected!==(e as CustomEvent<string>).detail)return
      if(active)media.current?.pause()
      else void resume.current()
    }
    window.addEventListener("zrd-playback-query",publish)
    window.addEventListener("zrd-toggle-track",toggle)
    publish()
    return ()=>{
      window.removeEventListener("zrd-playback-query",publish)
      window.removeEventListener("zrd-toggle-track",toggle)
    }
  },[selected,active,loading])
  useEffect(()=>{
    if(!queue||!media.current)return
    const player=media.current
    const version=currentSong(queue)
    const controller=new AbortController()
    let objectUrl="",alive=true,checking=false,expires=0
    function fail(reason:string) {
      if(!alive)return
      alive=false
      stop();notice(reason)
    }
    function unavailable(error:unknown) {
      // Only a missing recording can be skipped. Membership failures, a private
      // playlist, or a failed network request must not turn into repeated fetches.
      if(!alive)return
      if(!(error instanceof MissingRecording))return fail(libraryError(error))
      const q=queue!
      const order=q.order.filter(v=>v!==version)
      if(!order.length||q.index>=order.length&&repeatMode.current!=="all")
        return fail("Запись недоступна. В очереди больше нет треков.")
      alive=false
      player.pause()
      notice("Запись недоступна. Переходим к следующему треку.")
      set({...q,order,index:q.index%order.length,startMs:0,
        source:q.source.filter(v=>v!==version),all:q.all.filter(v=>v!==version)})
    }
    show(undefined);mark(false);wait(true);tick(0);length(0)
    async function check() {
      const [,rows]=await Promise.all([
        session.api("radio/access"),versions(session.api,[version],queue?.playlistId)
      ])
      const item=rows[0]
      if(!item||item.track_version_id!==version||item.audio_url!=="/api/v1/music/audio/"+version)
        throw new MissingRecording()
      if(alive) {
        show(item)
        expires=Date.now()+20000
      }
      return item
    }
    async function verify() {
      if(checking||!alive)return
      checking=true
      try{await check()}catch(e){unavailable(e)}finally{checking=false}
    }
    const visible=()=>{if(!document.hidden&&Date.now()>=expires)void verify()}
    resume.current=async()=>{
      if(!alive||!objectUrl)return
      try {
        if(Date.now()>=expires)await check()
        if(alive){
          await player.play()
          if(alive&&handoff.current===queue!.ticket){
            handoff.current=null
            startRef.current?.()
          }
        }
      } catch(e) {
        if (!alive) return
        if (e instanceof DOMException&&e.name==="NotAllowedError") {
          mark(false)
          notice("Нажмите «Воспроизвести» для запуска музыки.")
        } else if(e instanceof MissingRecording)unavailable(e)
        else fail(e instanceof RequestError?libraryError(e):"Не удалось воспроизвести запись.")
      }
    }
    const start=async()=>{
      try{
        const item=await check()
        if(!alive)return
        if(!session.audio)throw new RequestError(404,"")
        const data=await session.audio(item.audio_url!,controller.signal).catch(e=>{
          if(e instanceof RequestError&&e.status===404)throw new MissingRecording()
          throw e
        })
        if(!alive)return
        if(!data.size || data.type.split(";")[0]!=="audio/mpeg")throw new RequestError(404,"")
        objectUrl=URL.createObjectURL(data)
        player.src=objectUrl
        if(queue!.startMs)player.currentTime=queue!.startMs/1000
        wait(false)
        await resume.current()
      }catch(e){unavailable(e)}
    }
    const timeout=setTimeout(()=>{if(!objectUrl)fail("Загрузка заняла слишком много времени. Повторите попытку.")},60000)
    const interval=setInterval(()=>{if(!player.paused&&Date.now()>=expires)void verify()},5000)
    document.addEventListener("visibilitychange",visible)
    window.addEventListener("zrd-publication",verify)
    void start()
    return ()=>{
      alive=false
      controller.abort()
      clearTimeout(timeout);clearInterval(interval)
      document.removeEventListener("visibilitychange",visible)
      window.removeEventListener("zrd-publication",verify)
      player.pause()
      player.removeAttribute("src")
      player.load()
      if(objectUrl)URL.revokeObjectURL(objectUrl)
    }
  },[queue?.ticket,queue?.order[queue.index],session.api,session.audio,notice,stop])
  useEffect(()=>{
    const node=dialog.current
    if(!full||!node||!queue) return
    node.showModal()
    return ()=>node.close()
  },[full,!!queue])
  function advance(by:number,natural=false) {
    if(!queue)return
    const repeat=repeatMode.current
    const at=queue.index+by
    if(natural&&repeat==="one") {seek(0);void resume.current();return}
    if(natural&&at>=queue.order.length&&repeat==="off"){stop();return}
    const index=(at+queue.order.length)%queue.order.length
    if(index===queue.index){seek(0);void resume.current();return}
    set({...queue,index,startMs:0})
  }
  function seek(ms:number) {
    if(!media.current||!Number.isFinite(ms))return
    const to=Math.max(0,Math.min(ms,duration))
    media.current.currentTime=to/1000;tick(to)
  }
  function toggleShuffle() {
    if(!queue)return
    const id=currentSong(queue)
    const order=queue.shuffle?queue.all:[id,...shuffled(queue.all.filter(v=>v!==id))]
    set({...queue,order,index:order.indexOf(id),shuffle:!queue.shuffle})
  }
  const toggle=<button className="lib-play" disabled={!song||loading} aria-label={active?"Пауза":"Воспроизвести"}
    onClick={()=>active?media.current?.pause():void resume.current()}>{active?<Pause/>:<Play/>}</button>
  const actions=song&&<Actions trackId={song.track_id} versionId={song.track_version_id}/>
  return <>
    <audio ref={media} preload="none" onPlaying={()=>mark(true)} onPause={()=>mark(false)} onWaiting={()=>mark(false)}
      onEnded={()=>advance(1,true)} onError={()=>{if(media.current?.hasAttribute("src")){stop();notice("Аудио недоступно.")}}}
      onDurationChange={e=>{if(Number.isFinite(e.currentTarget.duration))length(Math.round(e.currentTarget.duration*1000))}}
      onTimeUpdate={e=>tick(Math.round(e.currentTarget.currentTime*1000))}/>
    {queue&&!full&&<aside className="lib-mini">
      <button className="lib-label" onClick={()=>expand(true)}>
        <ArtworkView api={session.api} artwork={song?.cover}/>
        <span className="lib-meta"><strong>{song?.title||"Загрузка…"}</strong><small>{song?.artist}</small></span>
      </button>
      {actions}{toggle}
      <button aria-label="Остановить музыку" onClick={stop}><X size={19}/></button>
    </aside>}
    {queue&&full&&<dialog className="lib-player lib-dialog" ref={dialog} aria-label="Проигрыватель"
      onCancel={e=>{e.preventDefault();expand(false)}}>
      <div className="lib-tools">
        <button aria-label="Свернуть" onClick={()=>expand(false)}><ChevronDown/></button>
        <span>Трек {queue.index+1} из {queue.order.length}</span>
        <button aria-label="Остановить музыку" onClick={stop}><X/></button>
      </div>
      <div className="lib-scroll">
        {message&&<p role="status">{message}</p>}
        {!song?<p role="status">Загружаем запись…</p>:<>
          <ArtworkView api={session.api} artwork={song.cover} large/>
          <div className="lib-tools">
            <a href={"#track/"+song.track_id+"/version/"+song.track_version_id} onClick={()=>expand(false)}>{song.title}</a>
            {actions}
          </div>
          <a href={"#artist/"+song.artist_id} onClick={()=>expand(false)}>{song.artist||"Профиль артиста"}</a>
          <p className="lib-tags">{Array.from(new Set([song.genre,...(song.genres??[]),song.style,...(song.styles??[]),
            ...(song.subgenres??[])].filter(Boolean))).join(" · ")}</p>
          <div className="lib-facts">
            {song.version_no&&<span>Версия {song.version_no}</span>}
            {song.bpm!=null&&<span>{song.bpm} BPM</span>}
            {song.key&&<span>{song.camelot?"Camelot · ":""}{song.key}</span>}
            <AiBadge value={song.used_ai} full/>
          </div>
          <input aria-label="Позиция в треке" type="range" min="0" max={duration||1}
            disabled={!duration} step="100" value={position} onChange={e=>seek(e.target.valueAsNumber)}/>
          <div className="lib-tools"><small>{time(position/1000)}</small><small>{time(duration?duration/1000:song.duration_seconds)}</small></div>
          <div className="lib-tools">
            <button aria-label="Перемешать" aria-pressed={queue.shuffle} onClick={toggleShuffle}><Shuffle size={19}/></button>
            <button aria-label="Предыдущий" onClick={()=>advance(-1)}><SkipBack/></button>
            {toggle}
            <button aria-label="Следующий" onClick={()=>advance(1)}><SkipForward/></button>
            <button aria-label={"Повтор · "+(repeat==="off"?"выключен":repeat==="all"?"весь список":"один трек")}
              aria-pressed={repeat!=="off"} onClick={()=>loop(repeat==="off"?"all":repeat==="all"?"one":"off")}>
              {repeat==="one"?<Repeat1 size={19}/>:<Repeat size={19}/>}</button>
          </div>
          <div className="lib-links">
            {song.visible!==false&&<ShareButton kind="track" id={song.track_id} title={song.title}/>}
            {reportLink("track",song.track_version_id)&&session.accountId!==song.artist_id&&
              <a href={reportLink("track",song.track_version_id)} onClick={()=>expand(false)}>Пожаловаться</a>}
          </div>
          {queue.source.length>1&&<QueueFilters key={queue.ticket} queue={queue} session={session} update={set}/>}
        </>}
        {/* Keep an open comment pinned while the next track is being checked. */}
        <TrackRating session={session} version={song?.track_version_id??""}/>
        {song&&<Moments key={song.track_version_id} session={session} versionId={song.track_version_id}
          trackId={song.track_id} positionMs={position} durationMs={duration||Math.round((song.duration_seconds||0)*1000)}
          active={active} onNavigate={()=>expand(false)} onSeek={seek}/>}
      </div>
    </dialog>}
  </>
}

function QueueFilters({queue,session,update}:{queue:Queue,session:Session,update:(q:Queue)=>void}){
  const [q,search]=useState("")
  const [origin,select]=useState("all")
  const [busy,mark]=useState(false)
  const [error,fail]=useState("")
  const current=useRef(queue)
  current.current=queue
  const alive=useRef(true)
  useEffect(()=>{alive.current=true;return()=>{alive.current=false}},[])
  async function apply(clear=false){
    mark(true);fail("")
    try{
      const query=q.trim().toLowerCase()
      const found=new Set<string>()
      if(!clear)for(let i=0;i<queue.source.length;i+=128){
        if(!alive.current)return
        const data=await versions(session.api,queue.source.slice(i,i+128),queue.playlistId)
        data.forEach(song=>{
          if(!song.audio_url)return
          if(origin!=="all"&&origin!==(song.used_ai==null?"unknown":song.used_ai?"yes":"no"))return
          if(query&&![song.title,song.artist,song.genre,song.style,...(song.genres||[]),...(song.styles||[]),
            ...(song.subgenres||[])].join(" ").toLowerCase().includes(query))return
          found.add(song.track_version_id)
        })
      }
      if(!alive.current)return
      const all=clear?queue.source:queue.source.filter(v=>found.has(v))
      if(!all.length){fail("Нет доступных треков по этим условиям.");return}
      const now=current.current
      const order=now.shuffle?shuffled(all):all
      update({...now,all,order,index:Math.max(0,order.indexOf(currentSong(now))),startMs:0})
      if(clear){select("all");search("")}
    }catch(e){fail(libraryError(e))}finally{mark(false)}
  }
  return <details className="lib-paste"><summary>Фильтры очереди · {queue.all.length} из {queue.source.length}</summary>
    <form onSubmit={e=>{e.preventDefault();void apply()}}>
      <label>Искать в очереди<input maxLength={120} type="search" placeholder="Жанр, стиль, артист или трек" value={q} onChange={e=>search(e.target.value)}/></label>
      <label>Создание музыки<select value={origin} onChange={e=>select(e.target.value)}>
        <option value="all">Все</option><option value="yes">С ИИ</option><option value="no">Без ИИ</option><option value="unknown">Не указано</option>
      </select></label>
      {error&&<p role="alert">{error}</p>}
      <button disabled={busy}>Применить</button>
      <button className="ghost" disabled={busy} type="button" onClick={()=>void apply(true)}>Сбросить</button>
    </form>
  </details>
}
