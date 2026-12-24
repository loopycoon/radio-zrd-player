import {useCallback,useEffect,useRef,useState} from "react"
import {MessageSquare,ArrowLeft,ThumbsUp,ThumbsDown,RefreshCw,MessageSquarePlus,LockKeyhole} from "lucide-react"
import {RequestError,explain,type Session} from "./api"
import {Initials,Sheet} from "./ProfileFields"
import {reportLink} from "./reportRoute"
import {ReviewComposer,ReviewFields,type ReviewPoint} from "./ReviewComposer"
import {useNotice} from "./noticeFocus"
import "./feedback-archive.css"

const path="feedback/archive/"
const date=new Intl.DateTimeFormat("ru",{timeZone:"Europe/Samara",dateStyle:"medium",timeStyle:"short"})
const stamp=(value:string)=>date.format(new Date(value))
const clock=(n:number)=>[Math.floor(n/60000),Math.floor(n/1000)%60].map(k=>String(k).padStart(2,"0")).join(":")
const ratings={all:"Все отзывы",positive:"Понравилось",negative:"Не понравилось",none:"Без оценки",
  timed:"На волне",useful:"Полезные",structured:"Подробный фидбэк",private:"Личный фидбэк",emoji:"Эмодзи"}
type Anchor=ReviewPoint
type Card=Anchor&{track_id:string,title:string,total:number,unread:number,plain:number,timed:number,useful:number,
  replies:number,emoji:number,reactions:number,likes:number,dislikes:number,airings:number,structured?:number,confidential?:number}
type Versions={id:string,number:number}
type Air=Versions&{aired_at:string,sequence:number,total:number}
type Message={id:string,name:string,profile?:string|null,kind?:string|null,avatar?:string|null,photo_url?:string|null,artist:boolean,mine:boolean,version:string,
  version_no:number,stamp:string,airing?:string,aired_at?:string,sequence?:number,position_ms:number|null,
  body:string,useful:boolean,unread?:boolean,edited_at?:string,replies:number,reactions:number,score:number|null,
  confidential?:boolean,fields?:Record<string,string>|null,emoji?:string|null}
type Page<T>={items:T[],next:string|null}
type Entries=Page<Message>&{title:string,mine:boolean,total:number,versions?:Versions[]}
type Counter=(n:number|undefined,mine?:boolean)=>void
type Signals={show?:(anchor:Anchor)=>void,pending:Map<string,Set<Counter>>,scheduled:boolean}
const batches=new WeakMap<Session["api"],Signals>()
function context(api:Session["api"]){
  const old=batches.get(api)
  if(old)return old
  const fresh:Signals={scheduled:false,pending:new Map()}
  batches.set(api,fresh)
  return fresh
}
function count(api:Session["api"],version:string,cb:Counter){
  const state=context(api)
  const callbacks=state.pending.get(version)??new Set<Counter>()
  callbacks.add(cb)
  state.pending.set(version,callbacks)
  if(state.scheduled)return
  state.scheduled=true
  queueMicrotask(async()=>{
    const batch=state.pending
    state.pending=new Map()
    state.scheduled=false
    const ids=[...batch.keys()]
    for(let n=0;n<ids.length;n+=128){
      const versions=ids.slice(n,n+128)
      try{
        const result=await api<{items:{version:string,total:number,mine?:boolean}[]}>(path+"counts","POST",{versions})
        const totals=new Map(result.items.map(e=>[e.version,e]))
        versions.forEach(id=>batch.get(id)?.forEach(update=>update(totals.get(id)?.total,totals.get(id)?.mine)))
      }catch{versions.forEach(id=>batch.get(id)?.forEach(update=>update(undefined)))}
    }
  })
}
export function refreshReviews(){window.dispatchEvent(new Event("zrd-archive-refresh"))}
function problem(e:unknown){
  if(e instanceof RequestError){
    if(e.status===404)return "Запись или отзыв больше недоступны."
    if(e.status===422)return "Проверьте период и данные сообщения."
    if(e.status===503)return "Архив пока недоступен. Попробуйте позже."
  }
  return explain(e)
}

function FocusReview({session,route,show}:{session:Session,route:string,show:(anchor:Anchor)=>void}){
  const [notice]=useNotice(session,route)
  useEffect(()=>{
    if(!notice||!["feedback_private","feedback_reply"].includes(notice.kind))return
    const token=route.split("/version/")[1]
    if(token)show({version:decodeURIComponent(token),focus:notice.id})
  },[route,notice,show])
  return null
}

function ReviewSheet({session,anchor,close}:{session:Session,anchor:Anchor,close:()=>void}){
  return anchor.write?<ReviewComposer session={session} anchor={anchor} close={close} refresh={refreshReviews}/>:
    <Dialog session={session} anchor={anchor} close={close}/>
}

// Render the actual dialog outside the player, so its original track and unsent text survive a queue transition.
export function ReviewHost({session}:{session:Session}){
  const [current,open]=useState<{api:Session["api"],anchor:Anchor}>()
  const show=useCallback((anchor:Anchor)=>open({api:session.api,anchor}),[session.api])
  const [route,change]=useState(location.hash)
  useEffect(()=>{
    const sync=()=>change(location.hash)
    window.addEventListener("hashchange",sync)
    return ()=>window.removeEventListener("hashchange",sync)
  },[])
  useEffect(()=>{
    const state=context(session.api)
    state.show=show
    return ()=>{delete state.show}
  },[session.api,show])
  if(!current||current.api!==session.api)return route.startsWith("#track/")?
    <FocusReview key={route} session={session} route={route} show={show}/>:null
  return <ReviewSheet session={session} anchor={current.anchor} close={()=>{open(undefined);refreshReviews()}}/>
}

export function ReviewArchive({session,version,airing,positionMs,title,live,compose=true}:{
  session?:Session|null,version?:string|null,airing?:string|null,positionMs?:number|null,title?:string,live?:boolean,compose?:boolean}){
  const [number,set]=useState<{api:Session["api"],version:string,n?:number,mine?:boolean}>()
  const [fallback,open]=useState<{api:Session["api"],anchor:Anchor}>()
  const api=session?.api
  useEffect(()=>{
    if(!api||!version)return
    let live=true,serial=0
    function load(){
      const id=++serial
      if(api&&version)count(api,version,(n,mine)=>{if(live&&id===serial)set({api,version,n,mine})})
    }
    load()
    window.addEventListener("zrd-archive-refresh",load)
    return ()=>{live=false;window.removeEventListener("zrd-archive-refresh",load)}
  },[api,version])
  if(!session||!version)return null
  const current=number?.version===version&&number.api===api?number:undefined
  const total=current?.n
  const waiting=live&&!airing
  const point=positionMs!=null&&Number.isFinite(positionMs)&&positionMs>=0&&positionMs<480000?
    Math.floor(positionMs):undefined
  function show(anchor:Anchor){
    if(!api)return
    const present=context(api).show
    if(present)present(anchor)
    else open({api,anchor})
  }
  return <>
    {compose&&!current?.mine&&<>
      <button type="button" className="ghost fa-open" disabled={waiting} onClick={e=>{
        e.stopPropagation();if(!waiting)show({version,airing,positionMs:point,title,write:true})
      }}><MessageSquarePlus size={16}/>Оставить фидбэк</button>
      {waiting&&<small>Для фидбэка дождитесь синхронизации или откройте нужный трек.</small>}
    </>}
    <button type="button" className="ghost fa-open" onClick={e=>{
      e.stopPropagation();show({version,airing})
    }}><MessageSquare size={16}/>Все отзывы{total!=null?" ("+total+")":""}</button>
    {fallback&&fallback.api===session.api&&<ReviewSheet session={session} anchor={fallback.anchor}
      close={()=>{open(undefined);refreshReviews()}}/>}
  </>
}

const airLabel=(air:Air)=>"№ "+air.sequence+" · "+stamp(air.aired_at)+" · v"+air.number+" ("+air.total+")"
function Airings({session,anchor,selected,choose}:{session:Session,anchor:Anchor,selected:string,choose:(a:string)=>void}){
  const [list,store]=useState<Air[]>([])
  const [after,next]=useState<string>()
  const [cursor,set]=useState<string>()
  const [error,fail]=useState("")
  const [attempt,refresh]=useState(0)
  useEffect(()=>{
    let active=true
    fail("")
    session.api<Page<Air>>(path+"airings/"+encodeURIComponent(anchor.version)+(after?"?after="+after:""))
      .then(page=>{if(active){store(old=>after?[...old,...page.items]:page.items);set(page.next??undefined)}})
      .catch(e=>{if(active)fail(problem(e))})
    return ()=>{active=false}
  },[session.api,anchor.version,after,attempt])
  const same=(a:string,b?:string|null)=>a.replaceAll("-","")===b?.replaceAll("-","")
  const match=list.find(a=>same(a.id,selected))
  return <>
    <label>Выход в эфир<select value={match?.id??selected} onChange={e=>choose(e.target.value)}>
      <option value="">Всё время</option>
      {anchor.airing&&!list.some(a=>same(a.id,anchor.airing))&&<option value={anchor.airing}>Эфир при открытии</option>}
      {list.map(a=><option key={a.id} value={a.id}>{airLabel(a)}</option>)}
    </select></label>
    {cursor&&<button type="button" className="ghost" onClick={()=>{next(cursor);set(undefined)}}>Ещё эфиры</button>}
    {error&&<p role="alert">{error}<button type="button" onClick={()=>refresh(n=>n+1)}>Повторить</button></p>}
  </>
}
function Dialog({session,anchor,close}:{session:Session,anchor:Anchor,close:()=>void}){
  const [focus,highlight]=useState(anchor.focus)
  const [airing,air]=useState("")
  const [version,pick]=useState("")
  const [rating,rate]=useState("all")
  const [read,select]=useState("all")
  const [order,sort]=useState("new")
  const [since,from]=useState("")
  const [through,to]=useState("")
  const [parent,thread]=useState<Message>()
  const [versions,list]=useState<Versions[]>([])
  const [cursors,turn]=useState<string[]>([])
  const [page,display]=useState<Entries>()
  const [error,fail]=useState("")
  const [attempt,reload]=useState(0)
  const [loading,load]=useState(false)
  const [busy,lock]=useState(false)
  const [reply,write]=useState<Message>()
  const [body,edit]=useState("")
  const [actionError,warn]=useState("")
  const pending=useRef(false)
  const request=useRef("")
  const cursor=cursors.at(-1)
  const filters=JSON.stringify(parent?{version:anchor.version,parent:parent.id,order:"old",cursor}:
    {version:anchor.version,exact_version:version||null,airing:airing||null,since:since||null,
     through:through||null,rating,read,order,cursor,focus})
  useEffect(()=>{
    let active=true
    load(true);fail("")
    session.api<Entries>(path+"items","POST",JSON.parse(filters)).then(value=>{
      if(active){display(value);if(value.versions)list(value.versions)}
    }).catch(e=>{if(active){fail(problem(e));display(undefined)}}).finally(()=>{if(active)load(false)})
    return ()=>{active=false}
  },[filters,session.api,attempt])
  function reset(){turn([]);warn("")}
  function openThread(row?:Message){thread(row);reset()}
  function resetAll(){reset();highlight(undefined);air("");pick("");rate("all");select("all");sort("new");from("");to("")}
  async function act(row:Message,action:"read"|"useful"|"reply"){
    if(pending.current)return
    pending.current=true
    lock(true);warn("")
    try{
      await session.api(path+"action","POST",{version:row.version,review:row.id,action,
        ...(action==="reply"?{body:body.trim(),request_id:request.current}:{})})
      if(action==="reply"){write(undefined);edit("");openThread(row)}
      reload(n=>n+1)
      refreshReviews()
    }catch(e){warn(problem(e))}
    finally{pending.current=false;lock(false)}
  }
  const closePage=()=>{if(!busy){if(reply)write(undefined);else close()}}
  return <Sheet title={reply?"Ответ на отзыв":parent?"Ответы":"Все отзывы"} close={closePage} locked={busy}
    footer={reply?<button type="button" disabled={!body.trim()||busy} className="primary"
      onClick={()=>act(reply,"reply")}>Отправить ответ</button>:
      <button type="button" className="ghost" onClick={()=>parent?openThread():close()}>{parent?"К отзывам":"Закрыть"}</button>}>
    <div className="fa-body">
      <h3>{page?.title}</h3>
      {reply?<><blockquote>{reply.name}<ReviewFields fields={reply.fields} body={reply.body}/></blockquote>
        {reply.confidential&&<small>Ответ увидит только отправитель фидбэка.</small>}
        <label>Ответ<textarea rows={4} value={body} maxLength={1200} onChange={e=>edit(e.target.value)}/></label></>:<>
        {!parent?<><div className="fa-buttons">
          <button type="button" aria-pressed={!airing&&!focus} onClick={resetAll}>{focus?"Показать все отзывы":"За всё время"}</button>
          {anchor.airing&&<button type="button" aria-pressed={!!airing} onClick={()=>{resetAll();air(anchor.airing!)}}>Этот эфир</button>}
          <button type="button" aria-label="Обновить отзывы" onClick={()=>reload(n=>n+1)}><RefreshCw size={17}/></button>
        </div>
        {!focus&&<details><summary>Эфиры и фильтры</summary>
          <div className="fa-filters">
            <Airings session={session} anchor={anchor} selected={airing} choose={n=>{reset();air(n);pick("")}}/>
            <label>Версия<select value={version} onChange={e=>{reset();pick(e.target.value);air("")}}>
              <option value="">Все версии</option>
              {versions.map(v=><option value={v.id} key={v.id}>Версия {v.number}</option>)}
            </select></label>
            <label>Оценка<select value={rating} onChange={e=>{reset();rate(e.target.value)}}>
              {Object.entries(ratings).map(([v,text])=><option value={v} key={v}>{text}</option>)}
            </select></label>
            {page?.mine&&<label>Прочитанность<select value={read} onChange={e=>{reset();select(e.target.value)}}>
              <option value="all">Все</option><option value="unread">Непрочитанные</option><option value="read">Прочитанные</option>
            </select></label>}
            <label>С даты · Ижевск<input type="date" value={since} onChange={e=>{reset();from(e.target.value)}}/></label>
            <label>По дату<input type="date" value={through} onChange={e=>{reset();to(e.target.value)}}/></label>
            <button type="button" className="ghost" onClick={resetAll}>Сбросить</button>
          </div>
        </details>}
        {!focus&&<button className="ghost" type="button" onClick={()=>{reset();sort(order==="new"?"old":"new")}}>
          {order==="new"?"Показать с первого отзыва":"Сначала новые"}</button>}</>:<blockquote>{parent.name}
            <ReviewFields fields={parent.fields} body={parent.body}/></blockquote>}
        {error?<p role="alert">{error}</p>:loading?<p role="status">Загружаем отзывы…</p>:page&&<>
          {!page.items.length?<p>Здесь пока нет сообщений.</p>:<small>Найдено · {page.total}</small>}
          {page.items.map(row=><article key={row.id}>
            <div className="fa-name">
              {row.profile?<a className="people-byline" href={(row.kind==="listener"?"#people/":"#artist/")+row.profile} onClick={close}>
                <Initials session={session} name={row.name} avatar={row.avatar} photo={row.photo_url}/>
                <strong>{row.name}</strong></a>:<strong>{row.name}</strong>}{row.artist&&<small>Автор трека</small>}
              {row.score===1?<ThumbsUp size={17} aria-label="Понравилось"/>:row.score===-1?<ThumbsDown size={17} aria-label="Не понравилось"/>:null}
            </div>
            <small>{stamp(row.stamp)} · v{row.version_no}
              {row.edited_at&&" · изменён"}{row.position_ms!=null&&" · "+clock(row.position_ms)}</small>
            {row.aired_at&&<small>Эфир № {row.sequence} · {stamp(row.aired_at)}</small>}
            {row.confidential&&<small className="fa-private"><LockKeyhole size={14}/> Только вам и {row.artist||!page.mine?"автору трека":"отправителю"}</small>}
            <ReviewFields fields={row.fields} body={row.body}/>
            {row.reactions>0&&<small>Реакции · {row.reactions}</small>}
            {row.useful&&<strong>Полезный отзыв</strong>}
            <div className="fa-buttons">
              {row.replies>0&&<button type="button" onClick={()=>openThread(row)}>Ответы · {row.replies}</button>}
              {!parent&&page.mine&&!row.mine&&!row.emoji&&<>
                {row.unread&&<button type="button" onClick={()=>act(row,"read")}>Отметить прочитанным</button>}
                {!row.useful&&<button type="button" onClick={()=>act(row,"useful")}>Полезно</button>}
                <button type="button" onClick={()=>{warn("");request.current=crypto.randomUUID();edit("");write(row)}}>Ответить</button>
              </>}
              {!row.mine&&!row.confidential&&<a href={reportLink("comment",row.id)} onClick={close}>Пожаловаться</a>}
            </div>
          </article>)}
        </>}
        <div className="fa-buttons">
          {cursor&&<button type="button" disabled={loading} onClick={()=>turn(old=>old.slice(0,-1))}>Назад</button>}
          {page?.next&&<button type="button" disabled={loading} onClick={()=>turn(old=>[...old,page.next!])}>Дальше</button>}
        </div>
      </>}
      {actionError&&<p role="alert">{actionError}</p>}
    </div>
  </Sheet>
}

export function FeedbackArchive({session}:{session:Session}){
  const [page,show]=useState<Page<Card>>()
  const [cursors,turn]=useState<string[]>([])
  const [attempt,reload]=useState(0)
  const [error,fail]=useState("")
  const after=cursors.at(-1)
  useEffect(()=>{
    let live=true
    const refresh=()=>reload(n=>n+1)
    fail("")
    session.api<Page<Card>>(path+"mine"+(after?"?after="+after:"")).then(page=>{if(live)show(page)})
      .catch(e=>{if(live){fail(problem(e));show(undefined)}})
    window.addEventListener("zrd-archive-refresh",refresh)
    return ()=>{live=false;window.removeEventListener("zrd-archive-refresh",refresh)}
  },[session.api,attempt,after])
  return <main className="shell fa-body fa-root">
    <a href="#cabinet"><ArrowLeft size={16}/> Кабинет</a>
    <h1>Фидбэк</h1>
    <p>Отзывы о ваших треках за всё время. У каждой записи сохраняются версия и эфир, если он был.</p>
    {error?<p role="alert">{error} <button type="button" onClick={()=>reload(n=>n+1)}>Повторить</button></p>:
      !page?<p role="status">Загружаем композиции…</p>:!page.items.length&&<p>Пока нет доступных композиций.</p>}
    {page?.items.map(row=><article key={row.track_id}>
      <h2>{row.title}</h2>
      <div className="fa-totals">{[["Отзывы",row.total],["Не прочитано",row.unread],
        ["Фидбэк",row.structured??"—"],["Личный",row.confidential??"—"],["За",row.likes],["Против",row.dislikes],
        ["Без оценки",row.plain],["По времени",row.timed],["Эмодзи",row.emoji],["Реакции",row.reactions],
        ["Полезные",row.useful],["Ответы",row.replies],["Эфиры",row.airings]].map(([label,total])=>
          <span key={label}>{label} <b>{total}</b></span>)}</div>
      <div className="fa-buttons">
        <ReviewArchive session={session} version={row.version} compose={false}/>
        <a href={"#stats/track/"+row.track_id}>Динамика оценок</a>
        <a href={"#track/"+row.track_id}>О треке</a>
      </div>
    </article>)}
    <div className="fa-buttons">
      {after&&<button type="button" onClick={()=>turn(old=>old.slice(0,-1))}>Назад</button>}
      {page?.next&&<button type="button" onClick={()=>turn(old=>[...old,page.next!])}>Дальше</button>}
    </div>
  </main>
}
