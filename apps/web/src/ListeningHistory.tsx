import {useEffect,useState} from "react"
import {ArrowLeft,Play,ThumbsDown,ThumbsUp} from "lucide-react"
import {ArtworkView} from "./Artwork"
import {AiBadge} from "./AiBadge"
import {TrackActions} from "./Library"
import {playLibrary} from "./LibraryPlayer"
import {time,validVersion} from "./libraryApi"
import {explain,type Session} from "./api"
import "./listening-history.css"

const tabs={
  listens:{label:"История прослушиваний",href:"#history",empty:"Здесь появятся треки, которые вы слушали в эфире или в плеере."},
  comments:{label:"Мои комментарии",href:"#history/comments",empty:"Вы ещё не оставляли комментариев к трекам."},
  ratings:{label:"Мои оценки",href:"#history/ratings",empty:"Здесь появятся ваши активные оценки версий."}
}
type Tab=keyof typeof tabs
type Item={
  id:string,track_id:string,version:string,version_no:number,title:string,artist:string,artist_id:string|null,
  stamp:string,station:string|null,body:string|null,position_ms:number|null,heard_ms:number|null,
  score:1|-1|null,playable:boolean,cover?:string|null,used_ai?:boolean|null
}
type Page={items:Item[],next:string|null}
const date=new Intl.DateTimeFormat("ru",{day:"numeric",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit"})
const stations=new Map([["main","Демки"],["release","Релизы"],["ai","ИИ"]])

function Entry({session,item}:{session:Session,item:Item}){
  const href="#track/"+item.track_id+"/version/"+encodeURIComponent(item.version)
  const position=item.position_ms
  const station=item.station?"Радио · "+(stations.get(item.station)??item.station):"Плеер"
  return <li>
    <div className="lh-title">
      <a href={href} aria-label={"Открыть трек "+item.title}><ArtworkView api={session.api} artwork={item.cover}/></a>
      <div><a href={href}><strong>{item.title}</strong></a> <AiBadge value={item.used_ai}/>
        <div>{item.artist_id&&item.artist?<a href={"#artist/"+item.artist_id}>{item.artist}</a>:item.artist}
          {item.artist&&" · "}Версия {item.version_no}</div>
      </div>
    </div>
    <div className="lh-details">
      <time dateTime={item.stamp}>{date.format(new Date(item.stamp))}</time>
      {item.heard_ms!==null&&<span>{station} · прослушано {time(item.heard_ms/1000)}</span>}
      {item.score===1?<span><ThumbsUp size={15}/> Лайк</span>:item.score===-1?
        <span><ThumbsDown size={15}/> Дизлайк</span>:null}
      {position!==null&&<span>Момент {time(position/1000)}</span>}
    </div>
    {item.body&&<p>{item.body}</p>}
    <div className="lh-actions">
      {item.playable&&validVersion(item.version)&&<button className="ghost" type="button"
        onClick={()=>playLibrary({versions:[item.version],startMs:position??0})}>
        <Play size={16}/>{position!==null?"Слушать с "+time(position/1000):"Слушать"}</button>}
      <a href={href}>{item.score===null?"К треку":"К оценке"}</a>
      <TrackActions trackId={item.track_id} versionId={item.version}/>
    </div>
  </li>
}

export function ListeningItems({session,tab}:{session:Session,tab:Tab}){
  const [page,show]=useState<Page>()
  const [before,more]=useState<string>()
  const [error,fail]=useState("")
  const [cycle,retry]=useState(0)
  const [busy,wait]=useState(true)
  useEffect(()=>{
    let live=true
    fail("");wait(true)
    const path="history/"+tab+(before?"?before="+encodeURIComponent(before):"")
    session.api<Page>(path).then(data=>{
      if(!live)return
      if(!Array.isArray(data?.items))throw Error()
      show(old=>before&&old?{items:[...old.items,...data.items],next:data.next}:data)
    }).catch(e=>{if(live)fail(explain(e))}).finally(()=>{if(live)wait(false)})
    return ()=>{live=false}
  },[session.api,tab,cycle,before])
  return <>
    {!!page?.items.length&&<ol>{page.items.map(item=><Entry key={item.id} session={session} item={item}/>)}</ol>}
    {busy?<p role="status">Загружаем…</p>:error?<p role="alert">{error} <button type="button" className="ghost"
      onClick={()=>retry(n=>n+1)}>Повторить</button></p>:!page?.items.length?<p>{tabs[tab].empty}</p>:
      page.next&&<button type="button" className="ghost" onClick={()=>more(page.next!)}>Показать ещё</button>}
  </>
}

export function ListeningHistory({session,route}:{session:Session,route?:string}){
  const path=route??location.hash
  const tab=path.endsWith("/ratings")?"ratings":path.endsWith("/comments")?"comments":"listens"
  return <main className="shell lh-page">
    <a href="#cabinet"><ArrowLeft size={16}/> Мой кабинет</a>
    <h1>{tabs[tab].label}</h1>
    <nav aria-label="Личная история">{Object.entries(tabs).map(([key,t])=>
      <a key={key} href={t.href} aria-current={key===tab?"page":undefined}>
        {key==="listens"?"Прослушивания":t.label}
      </a>)}</nav>
    <ListeningItems key={[session.accountId,tab].join("/")} session={session} tab={tab}/>
  </main>
}
