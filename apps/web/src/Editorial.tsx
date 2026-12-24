import {useEffect, useState} from "react"
import {ChevronUp,ChevronDown,Star,X} from "lucide-react"
import {RequestError,explain,type Session} from "./api"
import {Sheet} from "./ProfileFields"
import {ArtworkView} from "./Artwork"
import {AiBadge} from "./AiBadge"
import {ReorderGrip} from "./ArtistOrder"
import {TrackActions} from "./Library"
import {useListPlayback} from "./LibraryPlayer"
import {ListPlay,PlayAll} from "./ListPlay"
import {ReviewArchive} from "./FeedbackArchive"
import {validVersion,type Song} from "./libraryApi"
import "./editorial.css"

type Top={revision:number,items:(Song & {score?:number|null})[],result?:string}
const path="music/editorial", changed="zrd-editorial"
const staff=(session:Session)=>["admin","owner"].includes(session.me.role)
const problem=(err:unknown)=>err instanceof RequestError && err.status===409?
  "Подборка уже изменилась. Проверьте новый порядок.":explain(err)

export function TopButton({session,version}:{session:Session,version:string}) {
  const [choose,prompt]=useState<{top:Top,version:string}>()
  const [notice,tell]=useState("")
  const [busy,work]=useState(false)
  useEffect(()=>{tell("")},[version])
  if(!staff(session)||!validVersion(version))return null
  async function add(replace?:string){
    if(busy)return
    work(true)
    tell("")
    const target=choose?.version??version
    try {
      const result=await session.api<Top>(path,"POST",{action:"add",version:target,replace,revision:choose?.top.revision})
      if(result.result==="choose_replacement")prompt({top:result,version:target})
      else{
        prompt(undefined)
        tell(result.result==="present"?"Уже в ТОП-10":"Добавлено в ТОП-10")
        window.dispatchEvent(new Event(changed))
      }
    }catch(err){prompt(undefined);tell(problem(err));window.dispatchEvent(new Event(changed))}
    finally{work(false)}
  }
  return <>
    <button className="ghost" type="button" disabled={busy||!!choose} onClick={()=>void add()}>★ В топ</button>
    {notice&&<span role="status">{notice}</span>}
    {choose&&<Sheet title="Какой трек заменить?" locked={busy} close={()=>prompt(undefined)}
      footer={<button type="button" className="ghost" disabled={busy} onClick={()=>prompt(undefined)}>Отмена</button>}>
      <p>Все 10 мест заняты. Убранный из подборки трек останется в фонотеке со всеми отзывами.</p>
      {choose.top.items.map((item,i)=><button key={item.track_id} type="button" className="ed-replace" disabled={busy}
        onClick={()=>void add(item.track_id)}>{i+1}. {item.artist} — {item.title}</button>)}
    </Sheet>}
  </>
}

export function Editorial({session}:{session:Session}){
  const [top,show]=useState<Top>()
  const [error,fail]=useState("")
  const [revision,refresh]=useState(0)
  const [busy,wait]=useState(false)
  const [editing,edit]=useState(false)
  useEffect(()=>{
    let live=true
    const update=()=>refresh(i=>i+1)
    window.addEventListener(changed,update)
    session.api<Top>(path).then(result=>{if(live&&Array.isArray(result?.items))show(result)})
      .catch(err=>{if(live)fail(problem(err))})
    return ()=>{live=false;window.removeEventListener(changed,update)}
  },[session.api,revision])
  async function change(track:string,position?:number){
    if(busy||!top)return
    fail("");wait(true)
    try{
      const result=await session.api<Top>(path,"POST",{action:position?"move":"remove",track,position,revision:top.revision})
      show(result)
      window.dispatchEvent(new Event(changed))
    }catch(err){fail(problem(err));refresh(i=>i+1)}finally{wait(false)}
  }
  const songs=top?.items??[]
  const versions=songs.filter(s=>s.audio_url&&validVersion(s.track_version_id)).map(s=>s.track_version_id)
  const player=useListPlayback(versions)
  if(!top&&!error)return null
  return <section className="ed-top" aria-label="ТОП-10 RADIO ZRD">
    <header><div><small><Star size={15} fill="currentColor"/>Выбор редакции</small><h2>ТОП-10 RADIO ZRD</h2></div>
      {versions.length>0&&<PlayAll player={player}/>}
      {staff(session)&&songs.length>0&&<button className="ghost" onClick={()=>edit(!editing)}>{editing?"Готово":"Изменить порядок"}</button>}
    </header>
    {error&&<div role="alert">{error} <button className="ghost" onClick={()=>{fail("");refresh(i=>i+1)}}>Обновить</button></div>}
    {top&&!songs.length&&<p>В подборке пока нет треков.</p>}
    <ol>{songs.map((song,i)=>{
      const id=song.track_id
      const move=(to:number)=>void change(id,to+1)
      const tags=[...new Set([song.genre,...song.genres??[],song.style,...song.styles??[],...song.subgenres??[]].filter(Boolean))]
      return <li key={id} data-move-item aria-current={player.version===song.track_version_id||undefined}>
        <span className="ed-rank">{String(i+1).padStart(2,"0")}</span>
        <div className="ed-art"><ArtworkView api={session.api} artwork={song.cover}/>
          {versions.includes(song.track_version_id)&&<ListPlay player={player} version={song.track_version_id} title={song.title}/>}</div>
        <div className="ed-info"><a href={"#track/"+id+"/version/"+encodeURIComponent(song.track_version_id)}>{song.title}</a>
          <a href={"#artist/"+song.artist_id}>{song.artist}</a>
          <small>{tags.join(" · ")}</small>
          <small>{song.score==null?"Пока без рейтинга":"Рейтинг · "+song.score.toLocaleString("ru",{maximumFractionDigits:2})+" %"}</small>
          {!versions.includes(song.track_version_id)&&<small>Прослушивание недоступно</small>}
          <AiBadge value={song.used_ai}/>
        </div>
        <div className="ed-controls">
          <ReviewArchive session={session} version={song.track_version_id}/>
          <TrackActions trackId={id} versionId={song.track_version_id}/>
          {editing&&staff(session)&&<>
            <ReorderGrip index={i} move={move}/>
            <button disabled={!i||busy} aria-label="Выше" onClick={()=>move(i-1)}><ChevronUp size={19}/></button>
            <button disabled={i===songs.length-1||busy} aria-label="Ниже" onClick={()=>move(i+1)}><ChevronDown size={19}/></button>
            <button title="Убрать только из подборки" aria-label={"Убрать из топа "+song.title}
              disabled={busy} onClick={()=>void change(id)}><X size={18}/></button>
          </>}
        </div>
      </li>
    })}</ol>
  </section>
}
