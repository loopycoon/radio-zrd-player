import { useEffect, useState } from "react"
import { ArrowLeft, ArrowUpRight, ChartNoAxesColumn, Disc3, MessageSquare, Pencil, Plus, RefreshCw } from "lucide-react"
import { ArtworkView } from "./Artwork"
import { AiBadge } from "./AiBadge"
import { ReviewArchive } from "./FeedbackArchive"
import { TrackEditor } from "./TrackEditor"
import { focusNotice } from "./noticeFocus"
import { explain, type Session } from "./api"
import { usePublicationRefresh } from "./publicationRefresh"
import "./myTracks.css"

const categories={all:"Все",demos:"Демки",releases:"Релизы",ai:"ИИ"}
const states={
  all:"Все статусы",approved:"Одобрено",hidden:"Скрыто",pending:"На модерации",clarification:"Нужно уточнение",
  rejected:"Отклонено",draft:"Черновик загрузки",processing:"В обработке",uncertain:"Загрузка не подтверждена",
  cancelled:"Загрузка отменена",withdrawn:"Снято с эфира",edited:"С черновиком правок"
}
type Version={
  track_id:string|null, track_version_id:string|null, version_no:number|null,
  title:string, genre:string, style:string, state:keyof typeof states, visible:boolean, used_ai:boolean|null,
  released:boolean|null, editable:boolean, has_draft:boolean, cover:string|null, upload_id:string|null
}
type Group={id:string,versions:Version[]}
type Page={items:Group[],next_cursor:string|null}
type Result=Page & {api:Session["api"],path:string}

function versionKey(row:Version) {
  return row.track_version_id ? "v/"+row.track_version_id : "u/"+row.upload_id
}

function Card({session,group,refresh}:{session:Session,group:Group,refresh:()=>void}) {
  const [selected,choose]=useState("")
  const [editing,edit]=useState(false)
  const versions=group.versions
  const item=versions.find(v=>versionKey(v)===selected)??versions[0]
  const {track_id:track,track_version_id:version,version_no:number}=item
  const available=!!track && !!version && (item.state==="approved"||item.state==="hidden")
  const route=available ? "#track/"+encodeURIComponent(track)+"/version/"+encodeURIComponent(version) : undefined
  const title=item.title||"Без названия"
  const kind=item.released===true?"Релиз":item.released===false?"Демка":undefined
  const status=states[item.state]??"Статус уточняется"
  return <article className="mt-card">
    <div className="mt-info">
      <ArtworkView api={session.api} artwork={item.cover}/>
      <div>
        <div className="mt-state" data-state={item.state}>{status}
          {item.has_draft&&<span>Черновик правок</span>}
        </div>
        <h2>{route?<a href={route}>{title} <ArrowUpRight size={16}/></a>:title}</h2>
        <p>{[kind,item.genre,item.style,versions.length===1 && number!=null?"Версия "+number:""].filter(Boolean).join(" · ")}</p>
        <AiBadge value={item.used_ai}/>
      </div>
    </div>
    {versions.length>1&&<select aria-label={"Версия · "+title} value={versionKey(item)} onChange={e=>choose(e.target.value)}>
      {versions.map(v=><option key={versionKey(v)} value={versionKey(v)}>
        {v.version_no==null?"Заявка":"Версия "+v.version_no} · {states[v.state]}{v.has_draft?" · Есть правки":""}
      </option>)}
    </select>}
    {item.state==="clarification"&&<a className="mt-reply" href="#upload" onClick={()=>{
      focusNotice(session,{href:"#upload",kind:"clarification",focus:item.upload_id??undefined})
    }}>К запросу модерации <ArrowUpRight size={16}/></a>}
    {(available||item.editable)&&<div className="mt-actions">
      {item.editable&&version&&number!=null&&<button type="button" onClick={()=>edit(true)}>
        <Pencil size={15}/>{item.has_draft?"Открыть черновик":"Редактировать"}</button>}
      {available&&<>
        <ReviewArchive session={session} version={version} title={title} compose={false}/>
        <a href={"#stats/track/"+encodeURIComponent(track)}><ChartNoAxesColumn size={16}/>Статистика</a>
      </>}
    </div>}
    {editing&&item.editable&&version&&number!=null&&<TrackEditor key={version} session={session}
      version={version} versionNo={number} entry={{mode:"track"}} close={()=>{edit(false);refresh()}}/>}
  </article>
}

function Collection({session}:{session:Session}) {
  const [category,change]=useState("all")
  const [state,filter]=useState("all")
  const [cursors,turn]=useState<string[]>([])
  const [generation,reload]=useState(0)
  const [result,set]=useState<Result>()
  const [loading,wait]=useState(true)
  const [error,fail]=useState("")
  const cursor=cursors.at(-1)
  const path="music/me/tracks?category="+category+"&state="+state+(cursor?"&cursor="+encodeURIComponent(cursor):"")
  const page=result?.api===session.api && result.path===path?result:undefined
  const refresh=()=>reload(n=>n+1)
  usePublicationRefresh(refresh)

  useEffect(()=>{
    let active=true
    wait(true)
    fail("")
    session.api<Page>(path).then(data=>{
      if(!active) return
      if(!Array.isArray(data?.items)||data.items.some(row=>!row?.id||!Array.isArray(row.versions)||!row.versions.length))
        throw new Error()
      set({...data,api:session.api,path})
    }).catch(err=>{
      if(active){set(undefined);fail(explain(err))}
    }).finally(()=>{if(active)wait(false)})
    return ()=>{active=false}
  },[path,session.api,generation])

  function navigate(next:string[]) {
    turn(next)
    window.scrollTo?.(0,0)
  }

  return <main className="shell mt-mine">
    <a href="#cabinet"><ArrowLeft size={16}/>Кабинет</a>
    <div className="mt-head">
      <h1>Мои треки</h1>
      <a href="#upload"><Plus size={18}/>Загрузить</a>
    </div>
    <div className="mt-links">
      <a href="#music"><Disc3 size={16}/>Дискография</a>
      <a href="#feedback"><MessageSquare size={16}/>Фидбэк</a>
      <a href="#stats"><ChartNoAxesColumn size={16}/>Статистика</a>
    </div>
    <div className="mt-filters">
      <div role="group" aria-label="Категория">
        {Object.entries(categories).map(([id,name])=><button type="button" key={id} aria-pressed={category===id}
          onClick={()=>{change(id);turn([])}}>{name}</button>)}
      </div>
      <select aria-label="Статус" value={state} onChange={e=>{filter(e.target.value);turn([])}}>
        {Object.entries(states).map(([id,name])=><option key={id} value={id}>{name}</option>)}
      </select>
      <button type="button" disabled={loading} onClick={refresh} aria-label="Обновить список"><RefreshCw size={18}/></button>
    </div>
    {error?<p role="alert">{error} <button type="button" onClick={refresh}>Повторить</button></p>:
      loading&&!page?<p role="status">Загружаем треки…</p>:
      page&&!page.items.length?<div className="mt-empty"><Disc3 size={36}/>
        {category==="all"&&state==="all"&&!cursor?<p>Здесь появятся ваши треки и заявки на модерацию. Если вы уже загружали музыку, откройте Mini App из того же аккаунта Telegram.</p>:<>
          <p>Нет треков с такими параметрами.</p>
          <button type="button" onClick={()=>{filter("all");change("all");turn([])}}>Показать все треки</button>
        </>}
      </div>:<div aria-busy={loading} className="mt-grid">
        {page?.items.map(row=><Card key={row.id} group={row} session={session} refresh={refresh}/>)}
      </div>}
    {(cursor||page?.next_cursor)&&<div className="mt-paging">
      {cursor&&<button type="button" disabled={loading} onClick={()=>navigate(cursors.slice(0,-1))}>Назад</button>}
      <span>Страница {cursors.length+1}</span>
      {page?.next_cursor&&<button type="button" disabled={loading} onClick={()=>navigate([...cursors,page.next_cursor!])}>Дальше</button>}
    </div>}
  </main>
}

export function MyTracks({session}:{session:Session}) {
  return <Collection key={session.accountId} session={session}/>
}
