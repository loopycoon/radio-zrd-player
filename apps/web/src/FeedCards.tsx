import {useEffect,useState} from "react"
import {Disc3,Music2,Play,Plus,Search,X} from "lucide-react"
import {ArtworkView} from "./Artwork"
import {AlbumTracklist} from "./AlbumTracklist"
import {AiBadge} from "./AiBadge"
import {validVersion} from "./libraryApi"
import {playLibrary} from "./LibraryPlayer"
import {TrackActions} from "./Library"
import {explain,type Session} from "./api"
import "./feed-cards.css"

const names = {track:"Трек",release:"Релиз",playlist:"Плейлист"}
type Kind=keyof typeof names
export type Media={
  kind:Kind, id:string, title:string, artist:string, artist_id?:string,
  cover?:string|null, version?:string|null, audio_url?:string|null, links?:string[],
  used_ai?:boolean|null,genre?:string,style?:string
}
const key=(item:Media)=>item.kind+"/"+item.id
export function references(items:Media[]){
  const result:Partial<Record<Kind,string[]>>={}
  for(const item of items)(result[item.kind]??=[]).push(item.id)
  return result
}
function label(item:Media){
  return [item.artist,item.genre,item.style].filter(Boolean).join(" · ")
}
function trackLink(id:string,version?:string|null){
  return "#track/"+id+(version?"/version/"+encodeURIComponent(version):"")
}
function clip(id?:string|null,url?:string|null){
  return id && validVersion(id) && url==="/api/v1/music/audio/"+id ?
    <button className="ghost" type="button" onClick={()=>playLibrary({versions:[id]})}>
      <Play size={15}/> Слушать
    </button>:null
}
export function FeedCards({session,items}:{session:Session,items:Media[]}){
  return <div className="feed-media">{items.map(item=>{
    const href=item.kind==="track"?trackLink(item.id,item.version):
      item.kind==="playlist"?"#playlist/"+item.id:"#artist/"+item.artist_id
    return <section key={key(item)}>
      <div className="feed-piece">
        <ArtworkView api={session.api} artwork={item.cover}/>
        <div><small>{names[item.kind]} <AiBadge value={item.used_ai}/></small>
          <a href={href}>{item.title}</a>
          <small>{label(item)}</small>
        </div>
      </div>
      <div className="mz-actions">{clip(item.version,item.audio_url)}
        {item.kind!=="playlist"&&validVersion(item.version)&&
          <TrackActions trackId={item.kind==="track"?item.id:undefined} versionId={item.version}/>}
        {item.kind==="release"&&<AlbumTracklist release={item.id} session={session} stop={()=>{}}
          trackLink={trackLink} listen={row=>clip(row.track_version_id,row.audio_url)}/>}
      </div>
      {item.kind==="release"&&item.links?.map((url,i)=>{
        try{
          const link=new URL(url)
          if(link.protocol==="https:"&&!link.username&&!link.password)return <a className="feed-service" key={i}
            href={link.href} rel="noopener noreferrer" target="_blank">{link.hostname} ↗</a>
        }catch{/* Ignore invalid legacy links. */}
        return null
      })}
    </section>
  })}</div>
}

type Props={session:Session,items:Media[],onChange:(items:Media[])=>void}
type Results={items:Media[],next:number|null}
export function PickMusic({session,items,onChange}:Props){
  const [open,toggle]=useState(false)
  const [kind,setKind]=useState<Kind>("track")
  const [q,setQuery]=useState("")
  const [offset,setOffset]=useState(0)
  const [page,list]=useState<Results>()
  const [error,fail]=useState("")
  const [revision,retry]=useState(0)
  useEffect(()=>{
    if(!open)return
    let active=true
    list(undefined);fail("")
    const timer=window.setTimeout(()=>{
      const params=new URLSearchParams({kind,q:q.trim(),offset:String(offset)})
      session.api<Results>("community/media?"+params).then(data=>{if(active)list(data)})
        .catch(err=>{if(active)fail(explain(err))})
    },200)
    return ()=>{active=false;clearTimeout(timer)}
  },[open,kind,q,offset,revision,session.api])
  const picked=new Set(items.map(key))
  const full=items.filter(i=>i.kind===kind).length>=12
  const row=(song:Media,remove:boolean)=><div className="feed-piece" key={key(song)}>
    <ArtworkView api={session.api} artwork={song.cover}/>
    <div><strong>{song.title}</strong><small>{names[song.kind]} · {song.artist}</small></div>
    <button type="button" className="ghost" disabled={!remove&&(picked.has(key(song))||full)}
      aria-label={(remove?"Открепить ":"Прикрепить ")+song.title}
      onClick={()=>onChange(remove?items.filter(i=>key(i)!==key(song)):[...items,song])}>
      {remove?<X size={18}/>:picked.has(key(song))?"✓":<Plus size={18}/>}
    </button>
  </div>
  return <div className="feed-picker">
    {items.map(song=>row(song,true))}
    <button className="ghost" type="button" aria-expanded={open} onClick={()=>toggle(!open)}>
      <Music2 size={16}/> {open?"Закрыть выбор музыки":"Прикрепить музыку"}
    </button>
    {open&&<>
      <small>Добавьте запись из каталога RADIO ZRD. Закрытые и снятые с публикации работы скрываются из ленты.</small>
      <div className="feed-chips">{(Object.keys(names) as Kind[]).map(k=>
        <button className="ghost" type="button" key={k} aria-pressed={kind===k} onClick={()=>{
          setKind(k);setOffset(0);setQuery("")
        }}>{names[k]}</button>)}</div>
      <label><Search size={15}/> Поиск музыки
        <input type="search" maxLength={120} value={q} placeholder="Название или исполнитель"
          onChange={e=>{setQuery(e.target.value);setOffset(0)}}
          onKeyDown={e=>{if(e.key==="Enter")e.preventDefault()}}/></label>
      {full&&<small>Прикреплено 12 записей этого типа. Сначала уберите одну из них.</small>}
      {error?<p role="alert">{error} <button className="ghost" type="button" onClick={()=>retry(r=>r+1)}>Повторить</button></p>:
        !page?<p role="status">Ищем музыку…</p>:!page.items.length?<p>Открытых записей не найдено.</p>:
        page.items.map(item=>row(item,false))}
      <div className="mz-actions">{offset>0&&<button className="ghost" type="button" onClick={()=>setOffset(0)}>К началу</button>}
        {page?.next!=null&&<button type="button" className="ghost" onClick={()=>setOffset(page.next??0)}>
          <Disc3 size={16}/> Дальше</button>}</div>
    </>}
  </div>
}
