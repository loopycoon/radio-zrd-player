import {useNotice} from "./noticeFocus"
import {FeedCards,PickMusic,references,type Media} from "./FeedCards"
import {ProfileGate} from "./Cabinet"
import {ObjectStats,measure} from "./metrics"
import {availabilityLabel,openContact,ProjectHistory,ProjectInvite} from "./Projects"
import {ProfilePlaylists} from "./Library"
import { reportLink } from "./reportRoute"
import { useEffect, useRef, useState, type FormEvent } from "react"
import {AiBadge} from "./AiBadge"
import {useListPlayback} from "./LibraryPlayer"
import {ShareButton} from "./LibrarySharing"
import {DirectoryCity, ProfessionPicker, everywhere, type Area} from "./DirectoryFilters"
import { ArtworkPicker, ArtworkView } from "./Artwork"
import { ArrowLeft, ArrowUpRight, Pause, Play, Search, SlidersHorizontal } from "lucide-react"
import { Initials } from "./ProfileFields"
import "./people.css"
import { explain, RequestError, type Session } from "./api"

export type CommunitySection = "people" | "news" | "collaboration" | "following" | "releases" | "events" | "experience"
type Kind = "collaboration" | "release" | "event" | "experience"
type Feed = "all" | "following" | "saved" | "mine"
type Entry = {id:string, author_id:string, name:string, mine:boolean, kind:Kind, title:string, body:string,
  author_kind?:"listener"|"artist",avatar?:string,photo_url?:string,reputation?:number|null,attachments?:Media[],topic?:string,terms?:string,published_at?:string,
  links:string[], image_id?:string, place?:string, work_mode?:string, compensation?:string, edition?:number,created_at?:string,attrs?:Record<string,string>,responses?:number,username?:string|null,
  visibility:"private"|"members", state:"open"|"closed", saved:boolean, following:boolean}
type Reply = {person_id:string, name:string, body:string, state?:string, confirmed_at?:string}
type Comment = {author_id?:string|null,author_kind?:string|null,id:string, body:string, name:string, mine:boolean}
type Subscription = {kind:string, subject:string, label:string}

const headings: Record<CommunitySection,string> = {
  people:"Люди", news:"Новости сообщества", collaboration:"Объявления",
  following:"Моя лента", releases:"Релизы сообщества", events:"Мероприятия", experience:"Обмен опытом"
}
const modes = {local:"На месте",remote:"Удалённо",either:"На месте или удалённо"} as Record<string,string>
const terms = {creative:"Совместное творчество",barter:"Бартер",paid:"Платно",arranged:"По договорённости"} as Record<string,string>
const replies: Record<string,string> = {
  pending:"Ожидает решения", accepted:"Принят", declined:"Отклонён",
  completed:"Завершён", withdrawn:"Отозван"
}
const replyActions: Record<string,string> = {
  accepted:"Принять",declined:"Отклонить",completed:"Завершить",withdrawn:"Отозвать"
}
const interest = {artist:"Артист", genre:"Жанр", style:"Стиль", city:"Город", project:"Проект"} as Record<string,string>
const kinds: Partial<Record<CommunitySection,Kind>> = {
  collaboration:"collaboration", releases:"release", events:"event", experience:"experience"
}
const field = (form:FormData, name:string) => String(form.get(name) ?? "").trim()
const lines = (text:string) => text.split(/\r?\n/).map(line => line.trim()).filter(Boolean)

function publicUrl(input:string) {
  try {
    const url = new URL(input)
    if (url.protocol === "https:" && !url.username && !url.password) return url
  } catch { /* The API validates links before publication. */ }
}

function ModeOptions() {
  return <>{Object.entries(modes).map(([id,label]) => <option value={id} key={id}>{label}</option>)}</>
}

type Pick={track_id:string,track_version_id:string,title:string,cover:string|null,used_ai:boolean|null}
type Person = {
  tracks?:Pick[],track_count?:number,reputation?:number,posts?:number,comments?:number,followers?:number,subscriptions?:number,
  id:string, name:string, city:string|null, country?:string,offering?:string,conditions?:string[],avatar?:string|null, genres:string[], styles:string[],
  skills:string[], formats:string[], following:boolean, mine:boolean, kind?:"artist"|"listener",
  interests?:import("./ListenerSettings").Interests,
  username?:string|null, photo_url?:string|null, collaboration?:boolean, availability?:string, specialties?:string[],
  links?:{label:string,url:string}[]
}
type Results = {items:Person[], next:number|null, total?:number}
type ReturnPoint = {area:Area,filter:string, pages:number, y:number, expanded:boolean}
const returnPoints = new WeakMap<Session,ReturnPoint>()
const segments = [["all","Все"],["artist","Артисты"],["specialist","Специалисты"]]

export function Listener({id,session,close,changed,standalone=false,backLabel="Назад"}:{
  id:string,session:Session,close:()=>void,changed?:(enabled:boolean)=>void,standalone?:boolean,backLabel?:string
}) {
  const modal=useRef<HTMLDialogElement>(null)
  useEffect(()=>{
    const node=modal.current
    if(!node)return
    node.showModal()
    return ()=>node.close()
  },[])
  const [person,show] = useState<Person>()
  const [error,fail] = useState("")
  const [pending,wait] = useState(false)
  const [notice,inform] = useState("")
  async function toggle(){
    if(!person||person.mine||pending)return
    wait(true);inform("")
    try{
      const enabled=!person.following
      await session.api("community/follows","PUT",{kind:"listener",subject:person.id,enabled})
      show({...person,following:enabled})
      changed?.(enabled)
    }catch(error){inform(explain(error))}
    finally{wait(false)}
  }
  useEffect(()=>{
    let alive = true
    show(undefined);fail("")
    session.api<Person>("community/listeners/"+encodeURIComponent(id)).then(value=>{
      if (alive) show(value)
    }).catch(err=>{if (alive) fail(explain(err))})
    return ()=>{alive=false}
  },[id,session.api])
  const content=<section className="people people-profile">
    <button className="people-back" onClick={close} type="button"><ArrowLeft size={18}/>{backLabel}</button>
    {error ? <p role="alert">{error}</p> : !person ? <p role="status">Загружаем профиль…</p> :
      <div className="people-view">
        <div className="people-hero">
          <Initials session={session} name={person.name} avatar={person.avatar} photo={person.photo_url} zoom/>
          <div><small>СЛУШАТЕЛЬ</small><h1>{person.name}</h1>
            {person.city&&<p>{person.city}</p>}
            {availabilityLabel(person.availability)&&<p>{availabilityLabel(person.availability)}</p>}
          </div>
          <div className="people-actions">
            {!person.mine&&<button type="button" className={person.following?"ghost":"primary"}
              aria-pressed={person.following} disabled={pending}
              onClick={()=>void toggle()}>{pending?"Сохраняем…":person.following?"Отписаться":"Подписаться"}</button>}
            {person.username&&!person.mine&&<a href={"https://t.me/"+person.username} target="_blank" rel="noopener noreferrer"
              onClick={e=>{openContact(e);measure(session,"account",person.id,"message")}}>Написать @{person.username}</a>}
            {!person.mine&&!(["busy","closed"].includes(person.availability||""))&&<ProjectInvite session={session} target={person.id}/>}
            <ShareButton kind="listener" id={person.id} title={person.name}/>
          </div>
          {notice&&<p role="alert">{notice}</p>}
        </div>
        <ObjectStats session={session} kind="account" id={person.id} mine={person.mine}/>
        {person.reputation!=null&&<section className="people-activity">
          <h2>Активность в сообществе</h2>
          <dl>{([["Репутация",person.reputation],["Подписки",person.subscriptions],["Подписчики",person.followers],
             ["Публикации",person.posts],["Комментарии",person.comments]] as const).map(([label,n])=>
            n!=null&&<div key={label}><dt>{label}</dt><dd>{n}</dd></div>)}</dl>
        </section>}
        {person.interests?.visible&&<>
          {person.interests.bio&&<section><h2>О себе</h2><p>{person.interests.bio}</p></section>}
          {(person.interests.music||person.interests.genres||person.interests.styles)&&
            <section><h2>Любимая музыка</h2>
              {person.interests.music&&<p>{person.interests.music}</p>}
              {person.interests.genres&&<p>Жанры · {person.interests.genres}</p>}
              {person.interests.styles&&<p>Стили · {person.interests.styles}</p>}
            </section>}
        </>}
        <ProfilePlaylists userId={person.id}/>
        <ProjectHistory session={session} target={person.id}/>
        {Boolean(person.links?.length)&&<section><h2>Ссылки</h2>
          {person.links?.map(({label,url},i)=>publicUrl(url) &&
            <a className="people-contact" href={url} key={i} target="_blank" rel="noopener noreferrer"
              onClick={()=>measure(session,"account",person.id,"link")}>
              {label}<ArrowUpRight size={16}/></a>)}
        </section>}
      </div>}
  </section>
  return standalone?content:<dialog ref={modal} aria-label="Профиль слушателя" className="people-dialog"
    onCancel={e=>{e.preventDefault();close()}}>{content}</dialog>
}

function PeopleTracks({person,session,save}:{person:Person,session:Session,save:()=>void}){
  const tracks=person.tracks||[]
  const playback=useListPlayback(tracks.map(t=>t.track_version_id))
  return <div className="people-tracks">
    {tracks.map(track=>{
      const active=track.track_version_id===playback.version
      const playing=active&&playback.active
      return <div key={track.track_id} className="people-track" aria-current={active}>
        <ArtworkView api={session.api} artwork={track.cover}/>
        <a href={"#track/"+track.track_id} onClick={save}>{track.title} <AiBadge value={track.used_ai}/></a>
        <button type="button" aria-label={(playing?"Пауза · ":"Слушать · ")+track.title}
          disabled={active&&playback.loading} onClick={()=>playback.toggle(track.track_version_id)}>
          {playing?<Pause size={16} fill="currentColor"/>:<Play size={16} fill="currentColor"/>}
        </button>
      </div>
    })}
    <a href={"#artist/"+person.id} onClick={save}>Все треки · {person.track_count}<ArrowUpRight size={16}/></a>
  </div>
}

function People({session}:{session:Session}) {
  const [saved] = useState(()=>returnPoints.get(session))
  const initial = new URLSearchParams(saved?.filter)
  const [kind,select] = useState(initial.get("kind")||"all")
  const form = useRef<HTMLFormElement>(null)
  const [expanded,expand] = useState(saved?.expanded??false)
  const [area,setArea]=useState<Area>(()=>saved?.area||(session.me.city_id?
    {id:session.me.city_id,name:"Мой город"}:everywhere))
  const [reset,resetJobs]=useState(0)
  const [busy,working] = useState(true)
  const [error,fail] = useState("")
  const [pending,setPending] = useState("")
  const [query,remember] = useState(saved?.filter??(area.id?"city_id="+encodeURIComponent(area.id):""))
  const [pageCount,pages] = useState(1)
  const [data,set] = useState<Results>({items:[],next:null})
  const generation = useRef(0)
  async function search(filter:string, more=false, restore?:ReturnPoint) {
    const current = ++generation.current
    working(true); fail("")
    try {
      const seen = new Map((more ? data.items : []).map(p=>[p.id,p]))
      let offset = more ? data.next : 0
      let count = more ? pageCount : 0
      let payload: Results
      do {
        const params = new URLSearchParams(filter)
        if (offset) params.set("offset",String(offset))
        payload = await session.api<Results>("community/people" + (params.size ? "?"+params : ""))
        if (generation.current!==current) return
        payload.items.forEach(p=>seen.set(p.id,p))
        offset=payload.next
        count++
      } while (restore && count<restore.pages && offset!=null)
      pages(count)
      set({...payload,items:[...seen.values()]})
      remember(filter)
      if (restore?.y) requestAnimationFrame(()=>{
        if (current===generation.current) window.scrollTo(0,restore.y)
      })
    } catch (err) {
      if (current===generation.current) {set({items:[],next:null});fail(explain(err))}
    } finally {if (current===generation.current) working(false)}
  }
  useEffect(()=>{
    returnPoints.delete(session)
    void search(query,false,saved)
    return ()=>{generation.current++}
  },[session])
  function filter(tab:string,region=area,profession?:string) {
    select(tab)
    const values = new FormData(form.current!)
    const params = new URLSearchParams()
    if (tab!=="all") params.set("kind",tab)
    if(region.id)params.set("city_id",region.id)
    for (const name of ["q","genre","style","skill","work_mode","collaboration","profession","service","country","years","completed","specialist_score","terms","instrument","daw","low","high"]) {
      const value = name==="profession"&&profession!==undefined?profession:field(values,name)
      if (value) params.set(name,value)
    }
    void search(params.toString())
  }
  async function follow(person:Person) {
    if (pending) return
    setPending(person.id); fail("")
    try {
      await session.api("community/follows","PUT",{kind:person.kind==="listener"?"listener":"artist",subject:person.id,enabled:!person.following})
      set(old=>({...old,items:old.items.map(p=>p.id===person.id ? {...p,following:!person.following} : p)}))
    } catch (err) {fail(explain(err))} finally {setPending("")}
  }
  function save(){
    returnPoints.set(session,{area,filter:query,pages:pageCount,y:window.scrollY,expanded})
  }
  return <section className="people">
    <DirectoryCity session={session} area={area} pick={next=>{setArea(next);filter(kind,next)}}/>
    <div className="people-tabs" aria-label="Тип участника">
      {segments.map(([key,label])=><button type="button" key={key} aria-pressed={kind===key}
        onClick={()=>filter(key)}>{label}</button>)}
    </div>
    <form ref={form} onSubmit={event=>{event.preventDefault();filter(kind)}}>
      <div className="people-search">
        <label><Search size={18}/><input type="search" name="q" aria-label="Имя, псевдоним или @username"
          maxLength={80} defaultValue={initial.get("q")||""} placeholder="Имя или @username"/></label>
        <button type="button" aria-expanded={expanded} aria-label="Фильтры" className="ghost"
          onClick={()=>expand(!expanded)}><SlidersHorizontal size={18}/><span>Фильтры</span></button>
        <button type="submit" className="primary" aria-label="Найти участников"><Search size={18}/><span>Найти</span></button>
      </div>
      <ProfessionPicker reset={reset} session={session} initial={reset?"":initial.get("profession")||""}
        change={profession=>filter(kind,area,profession)}/>
      <div hidden={!expanded}>
        <div className="people-filter">
          {[["service","Услуга"],["daw","DAW"],["instrument","Инструмент"],["country","Страна"],["genre","Жанр"],["style","Стиль"],["skill","Компетенция"]].map(([key,title])=>
            <label key={key}>{title}<input name={key} defaultValue={initial.get(key)||""} maxLength={80}/></label>)}
          {[["years","Стаж от, лет"],["completed","Подтверждённых работ в открытой истории от"],["specialist_score","Рейтинг специалиста от, после утверждения весов"],["low","Бюджет от, ₽"],["high","До, ₽"]].map(([key,title])=>
            <label key={key}>{title}<input type="number" min={0} name={key} defaultValue={initial.get(key)||""}/></label>)}
          <label>Условия<select name="terms" defaultValue={initial.get("terms")||""}><option value="">Любые</option>
            {["Бесплатно","Платно","Бартер","Взаимопомощь","Для портфолио","Совместное творчество","По договорённости"].map(v=><option key={v}>{v}</option>)}</select></label>
          <label>Формат<select name="work_mode" defaultValue={initial.get("work_mode")||""}><option value="">Любой</option><ModeOptions/></select></label>
          <label className="tr-check"><input type="checkbox" name="collaboration" value="true"
            defaultChecked={initial.get("collaboration")==="true"}/>Открыты к коллаборациям</label>
        </div>
      </div>
    </form>
    <div className="people-meta">
      <span aria-live="polite">{busy ? "Ищем участников…" : error ? "" : "Найдено · "+(data.total??data.items.length)}</span>
      <button type="button" onClick={()=>{
        form.current?.querySelectorAll<HTMLInputElement|HTMLSelectElement>("input,select").forEach(e=>{
          if (e instanceof HTMLInputElement && e.type==="checkbox") e.checked=false
          else e.value=""
        })
        select("all");setArea(everywhere);resetJobs(n=>n+1);void search("")
      }}>Сбросить</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {!busy && !error && !data.items.length && <p>Участники по этим условиям не найдены.</p>}
    <div className="people-list" aria-busy={busy}>
      {data.items.map(p=>{
        const artist = p.kind!=="listener"
        const tags = [...new Set([...p.specialties??[],...p.genres,...p.styles,...p.skills,...p.formats.map(k=>modes[k])])]
        const profile=(artist?"#artist/":"#people/")+p.id
        return <article className="people-person" key={p.id}>
          <a href={profile} aria-label={"Открыть профиль · "+p.name} onClick={save}>
            <Initials session={session} name={p.name} avatar={p.avatar} photo={p.photo_url}/>
          </a>
          <div>
            <small>{artist?"Артист":"Слушатель"}{p.mine?" · Вы":""}</small>
            <h2><a href={profile} onClick={save}>{p.name}</a></h2>
            {(p.username||p.city) && <p>{[p.username&&"@"+p.username,p.city].filter(Boolean).join(" · ")}</p>}
            {!!tags.length && <div className="people-tags">{tags.map(value=><span key={value}>{value}</span>)}</div>}
          </div>
          {artist&&!!p.tracks?.length&&<PeopleTracks person={p} session={session} save={save}/>}
          <div className="people-details">
            {p.offering&&<p>{p.offering}</p>}
            {p.conditions?.length?<p>{p.conditions.join(" · ")}</p>:null}
            {p.collaboration ? <span className="ap-open">{availabilityLabel(p.availability)||"Открыт к коллаборациям"}</span> :
              availabilityLabel(p.availability)&&<p>{availabilityLabel(p.availability)}</p>}
          </div>
          {!p.mine&&<div className="people-actions">
            {p.username&&<a href={"https://t.me/"+p.username} target="_blank" rel="noopener noreferrer"
              onClick={e=>{openContact(e);measure(session,"account",p.id,"message")}}>Написать</a>}
            {!["busy","closed"].includes(p.availability||"")&&<ProjectInvite session={session} target={p.id}/>}
            <button className="ghost people-follow" type="button" aria-pressed={p.following}
              disabled={!!pending} onClick={()=>void follow(p)}>{pending===p.id?"Сохраняем…":artist?
                p.following?"Отписаться от артиста":"Подписаться на артиста":p.following?"Отписаться":"Подписаться"}</button>
          </div>}
        </article>
      })}
    </div>
    {data.next!=null && <button className="ghost" type="button" disabled={busy}
      onClick={()=>void search(query,true)}>Показать ещё</button>}
  </section>
}
export function Interests({session,refresh,topicsOnly=false}:{session:Session,refresh:()=>void,topicsOnly?:boolean}) {
  const [items,setItems] = useState<Subscription[]>([])
  const [error,fail] = useState("")
  async function load() {
    const result = await session.api<{items:Subscription[]}>("community/follows")
    setItems(result.items.filter(item=>!topicsOnly||!["artist","listener"].includes(item.kind)))
  }
  useEffect(() => { void load().catch(err => fail(explain(err))) },[session])
  async function save(kind:string,subject:string,enabled:boolean) {
    try {
      fail("")
      await session.api("community/follows","PUT",{kind,subject,enabled})
      await load()
      refresh()
    } catch (err) { fail(explain(err)) }
  }
  return <details>
    <summary>{topicsOnly?"Жанры, стили и города":"Подписки и интересы"}</summary>
    <form className="mz-form" onSubmit={event => {
      event.preventDefault()
      const form = new FormData(event.currentTarget)
      void save(field(form,"kind"),field(form,"subject"),true)
    }}>
      <label>Тип интереса<select name="kind"><option value="genre">Жанр</option>
        <option value="style">Стиль</option><option value="city">Город</option></select></label>
      <label>Название<input name="subject" required maxLength={80}/></label>
      <button className="ghost" type="submit">Подписаться</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {items.map(item => <p key={item.kind + item.subject}>{interest[item.kind]} · {item.label}{" "}
      <button className="ghost" type="button" onClick={() => void save(item.kind,item.subject,false)}>Отписаться</button></p>)}
  </details>
}

const topics:Record<string,string>={community:"Новости сообщества",official:"Официальные новости",
  artist:"Новости артистов",premiere:"Премьеры",release:"Новые релизы",event:"События",
  experience:"Обмен опытом",discussion:"Обсуждение",listen:"Приглашение послушать",project:"Музыкальные проекты"}
const conditions=["Бесплатно","Взаимопомощь","Бартер","Совместное творчество","Для портфолио","Платно","По договорённости"]
const descriptions=[["role","Специализация"],["category","Категория"],["genres","Жанры"],["styles","Стили"],
  ["tags","Ключевые слова"],["examples","Примеры работ"],["deadline","Срок выполнения"],["budget","Бюджет"]]
function newsKind(topic:string):Kind{
  if(topic==="premiere"||topic==="release")return "release"
  if(topic==="event")return "event"
  return "experience"
}
function Publish({session,kind,success,post,cancel,initialTopic,direction}:{session:Session,kind:Kind,
  success:()=>void,post?:Entry,cancel?:()=>void,initialTopic?:string,direction?:string}) {
  const [image,setImage]=useState<string|null>(post?.image_id??null)
  const [imagePending,pendingImage]=useState(false)
  const [items,attach]=useState<Media[]>(post?.attachments??[])
  const [busy,working]=useState(false)
  const [error,fail]=useState("")
  const retry=useRef<{key:string,id:string}|undefined>(undefined)
  const ad=kind==="collaboration"
  const [topic,setTopic]=useState(post?.topic||initialTopic||post?.kind||"community")
  const selected=ad?kind:newsKind(topic)
  const imageChanged=image!==(post?.image_id??null)
  const [stale,setStale]=useState(false)
  async function send(event:FormEvent<HTMLFormElement>){
    event.preventDefault()
    if(busy||imagePending||stale)return
    const form=new FormData(event.currentTarget)
    const links=lines(field(form,"links"))
    if(links.length>4||links.some(url=>url.length>512||!publicUrl(url))){
      return fail("Укажите до четырёх публичных HTTPS-ссылок.")
    }
    const chosen=field(form,"terms")
    const data={
      kind:selected,title:field(form,"title"),body:field(form,"body"),links,attachments:references(items),
      ...(!post||imageChanged?{image_id:image,rights_image:form.has("rights_image")}:{}),
      visibility:form.has("private")?"private":"members",
      ...(ad?{
        attrs:Object.fromEntries(["direction","terms",...descriptions.map(([key])=>key)].map(k=>[k,field(form,k)])),
        place:field(form,"place")||null,work_mode:field(form,"work_mode"),
        compensation:Object.keys(terms).find(k=>terms[k]===chosen)||"arranged"
      }:{topic})
    }
    if(!data.title||!data.body)return fail("Добавьте название и описание.")
    if("work_mode" in data&&data.work_mode==="local"&&!data.place)return fail("Укажите город локальной коллаборации.")
    const key=JSON.stringify(data)
    const id=retry.current?.key===key?retry.current.id:crypto.randomUUID()
    retry.current={key,id}
    working(true);fail("")
    try{
      if(post)await session.api("community/posts/"+post.id+"/edition","PUT",{...data,edition:post.edition??0})
      else await session.api("community/posts","POST",{...data,request_id:id})
      success()
    }catch(err){
      if(err instanceof RequestError&&err.status===409&&post){
        setStale(true)
        fail("Публикация уже изменилась. Скопируйте нужные правки и откройте свежую версию.")
      }else if(err instanceof RequestError&&err.code==="attachment_unavailable")
        fail("Вложение стало недоступным. Открепите закрытые записи и повторите сохранение.")
      else fail(explain(err))
    }finally{working(false)}
  }
  return <form className="mz-form feed-edit" onSubmit={send}>
    {!ad&&<label>Тип публикации<select value={topic} disabled={imagePending} onChange={e=>{
        const value=e.target.value
        if(image&&pictureKind(newsKind(value))!==pictureKind(selected)){
          if(!window.confirm("Для этой рубрики нужен другой формат картинки. Открепить её?"))return
          setImage(null)
        }
        setTopic(value)
      }}>
      {Object.entries(topics).filter(([id])=>id!=="official"||["owner","admin"].includes(session.me.role))
        .map(([id,label])=><option key={id} value={id}>{label}</option>)}
    </select></label>}
    <label>Название<input name="title" required maxLength={160} defaultValue={post?.title}/></label>
    <label>Описание<textarea name="body" required maxLength={2000} rows={4} defaultValue={post?.body}/></label>
    {ad&&<div className="feed-fields">
      <label>Направление<select name="direction" defaultValue={post?.attrs?.direction||direction||"seek"}>
        <option value="seek">Ищу</option><option value="offer">Предлагаю</option></select></label>
      {descriptions.map(([k,label])=>
        <label key={k}>{label}<input name={k} maxLength={160} defaultValue={post?.attrs?.[k]}/></label>)}
      <label>Формат сотрудничества<select name="work_mode" defaultValue={post?.work_mode||"remote"}><ModeOptions/></select></label>
      <label>Условия<select name="terms" defaultValue={post?.terms||post?.attrs?.terms||terms[post?.compensation||"arranged"]}>
        {conditions.map(v=><option key={v}>{v}</option>)}</select></label>
      <label>Город<input name="place" maxLength={128} defaultValue={post?.place??""}/></label>
    </div>}
    <label>{ad?"Ссылки на портфолио и примеры работ":"Публичные ссылки"}
      <textarea name="links" maxLength={2051} rows={2} placeholder="До четырёх HTTPS-ссылок, по одной в строке"
        defaultValue={post?.links.join("\n")}/></label>
    <PickMusic session={session} items={items} onChange={attach}/>
    <ArtworkPicker key={pictureKind(selected)} session={session} kind={pictureKind(selected)} value={image}
      change={setImage} onPending={pendingImage}/>
    {image&&imageChanged&&<label className="tr-check" key={image}><input name="rights_image" type="checkbox" required/>
      Подтверждаю право на публикацию изображения.</label>}
    <label className="tr-check"><input name="private" type="checkbox" defaultChecked={post?.visibility==="private"}/>
      Приватная запись, видна только мне</label>
    {error&&<p role="alert">{error}</p>}
    {imagePending&&<p role="status">Завершите подготовку изображения.</p>}
    <div className="mz-actions">
      <button type="submit" className="primary" disabled={busy||imagePending||stale}>
        {busy?"Сохраняем…":post?"Сохранить изменения":"Сохранить публикацию"}</button>
      {cancel&&<button type="button" className="ghost" disabled={busy} onClick={stale?success:cancel}>
        {stale?"Загрузить свежую версию":"Отмена"}</button>}
    </div>
  </form>
}

function pictureKind(kind: Kind) {
  return kind === "collaboration" || kind === "event" ? "project" : "cover"
}

function EditImage({session, post, saved, close}: {session:Session, post:Entry, saved:()=>void, close:()=>void}) {
  const [image, choose] = useState(post.image_id ?? null)
  const [pending, setPending] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, fail] = useState("")
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || pending) return
    const form = new FormData(event.currentTarget)
    setBusy(true)
    fail("")
    try {
      await session.api("community/posts/" + post.id + "/image", "PUT",
        {image_id:image, rights_image:form.has("rights_image")})
      saved()
    } catch (err) {fail(explain(err))}
    finally {setBusy(false)}
  }
  const changed = image !== (post.image_id ?? null)
  return <form className="mz-form" onSubmit={save}>
    <ArtworkPicker session={session} kind={pictureKind(post.kind)} value={image}
      change={choose} onPending={setPending}/>
    {image && changed && <label className="tr-check" key={image}>
      <input name="rights_image" type="checkbox" required disabled={busy}/>
      Подтверждаю право на публикацию изображения.</label>}
    {error && <p role="alert">{error}</p>}
    <div className="mz-actions">
      <button className="primary" disabled={!changed || busy || pending}>Сохранить изображение</button>
      <button className="ghost" type="button" disabled={busy} onClick={close}>Отмена</button>
    </div>
  </form>
}

function PostPicture({session,id,title}:{session:Session,id:string,title:string}) {
  const picture = useRef<HTMLElement>(null)
  const [visible,show] = useState(false)
  const [large,expand] = useState(false)
  const [images,setImages] = useState<{thumb?:string, full?:string}>({})
  const [error,fail] = useState("")
  useEffect(() => {
    if (typeof IntersectionObserver !== "function" || !picture.current) {show(true); return}
    const observer = new IntersectionObserver(rows => {
      if (rows.some(row => row.isIntersecting)) {observer.disconnect(); show(true)}
    }, {rootMargin:"160px"})
    observer.observe(picture.current)
    return () => observer.disconnect()
  },[])
  useEffect(() => {
    if (!visible || (large ? images.full : images.thumb)) return
    let active = true
    session.api<{webp:string}>("community/posts/" + id + "/image" + (large ? "?large=true" : "")).then(result => {
      if (active && typeof result.webp === "string" && result.webp.length <= 280_000 &&
          /^[A-Za-z0-9+/]+={0,2}$/.test(result.webp)) {
        setImages(old => ({...old, [large ? "full" : "thumb"]:"data:image/webp;base64," + result.webp}))
      }
    }).catch(err => {if (active && large) {fail(explain(err)); expand(false)}})
    return () => {active = false}
  },[session.api,id,visible,large,images])
  const source = large && images.full ? images.full : images.thumb
  return <figure className="zrd-post-picture" ref={picture}>
    {source && <>
      <img className={large ? undefined : "zrd-picture-thumb"} src={source} alt={title} loading="lazy"/>
      <figcaption><button type="button" className="ghost" aria-expanded={large} onClick={() => {
        fail(""); expand(!large)
      }}>{large ? "Свернуть изображение" : "Открыть изображение"}</button></figcaption>
    </>}
    {error && <p role="alert">{error}</p>}
  </figure>
}

function Discussion({session,post,changed}:{session:Session,post:Entry,changed:()=>void}) {
  const [mode,setMode] = useState<"comments"|"responses">("comments")
  const [comments,showComments] = useState<Comment[]>([])
  const [before,setBefore] = useState<string|null>(null)
  const [entries,showEntries] = useState<Reply[]>([])
  const [refresh,update] = useState(0)
  const [message,setMessage] = useState("")
  const [busy,working] = useState(false)
  const [error,fail] = useState("")
  const retry = useRef<{body:string,id:string}|undefined>(undefined)
  const path = "community/posts/" + post.id + "/" + mode
  useEffect(() => {
    let active = true
    if (mode === "comments") {
      session.api<{items:Comment[],next:string|null}>(path).then(result => {
        if (active) {showComments(result.items); setBefore(result.next)}
      }).catch(err => {if (active) fail(explain(err))})
    } else {
      session.api<{items:Reply[]}>(path).then(result => {
        if (active) showEntries(result.items)
      }).catch(err => {if (active) fail(explain(err))})
    }
    return () => {active = false}
  },[session,mode,path,refresh])
  async function request(url:string,verb:string,data?:object,clear=false) {
    if (busy) return
    working(true); fail("")
    try {
      await session.api(url,verb,data)
      if (clear) {setMessage(""); retry.current = undefined}
      update(n => n+1)
      changed()
    } catch (err) {fail(explain(err))} finally {working(false)}
  }
  function choose(value:typeof mode) {
    showComments([]); showEntries([]); setMessage(""); fail(""); setBefore(null); setMode(value)
  }
  const canWrite = post.state === "open" && (mode === "comments" || !post.mine && !entries.length)
  return <section aria-label="Обсуждение">
    <ObjectStats session={session} kind="post" id={post.id} mine={post.mine}/>
    {!post.mine&&post.state==="open"&&<ProjectInvite session={session} target={post.author_id} post={post.id}/>}
    <nav>
      <button className="ghost" type="button" aria-pressed={mode === "comments"}
        onClick={() => {if (mode !== "comments") choose("comments")}}>Комментарии</button>
      {post.kind === "collaboration" && <button className="ghost" type="button" aria-pressed={mode === "responses"}
        onClick={() => {if (mode !== "responses") choose("responses")}}>Отклики</button>}

    </nav>
    {mode !== "comments" && <p>Сообщения видят автор записи и отправитель.</p>}
    {mode === "comments" && comments.map(item => <article key={item.id}>
      <strong>{item.author_id?<a href={(item.author_kind==="listener"?"#people/":"#artist/")+item.author_id}>
        {item.name}</a>:item.name}</strong><p style={{whiteSpace:"pre-wrap"}}>{item.body}</p>
      {!item.mine && post.visibility === "members" && reportLink("comment",item.id) &&
        <a className="ghost" href={reportLink("comment",item.id)}>Пожаловаться на комментарий</a>}
      {(item.mine || ["moderator","admin","owner"].includes(session.me.role)) &&
        <button type="button" className="ghost" onClick={() => void request(path + "/" + item.id,"DELETE")}>Убрать комментарий</button>}
    </article>)}
    {mode === "comments" && before && <button className="ghost" type="button" onClick={async () => {
      try {
        const result = await session.api<{items:Comment[],next:string|null}>(path + "?before=" + before)
        showComments(items => [...items,...result.items]); setBefore(result.next)
      } catch (err) {fail(explain(err))}
    }}>Ещё комментарии</button>}
    {mode !== "comments" && entries.map(entry => <article key={entry.person_id}>
      <strong>{entry.name}</strong><p style={{whiteSpace:"pre-wrap"}}>{entry.body}</p>
      <>
        <p>{replies[entry.state ?? ""]}</p>
        {entry.state==="accepted"&&<a className="ghost" href="#projects">Открыть мои коллаборации</a>}
        {(post.mine ? entry.state === "pending" ? ["accepted","declined"] : []
          : entry.state==="pending" ? ["withdrawn"] : []).map(status =>
          <button key={status} className="ghost" type="button"
            onClick={() => void request(path + "/" + entry.person_id,"PATCH",{state:status})}>
            {replyActions[status]}</button>)}
      </>
    </article>)}
    {canWrite && <form className="mz-form" onSubmit={event => {
      event.preventDefault()
      const body = message.trim()
      if (!body) return
      const id = retry.current?.body === body ? retry.current.id : crypto.randomUUID()
      retry.current = {body,id}
      void request(path,"POST",mode === "comments" ? {body,request_id:id} : {body},true)
    }}>
      <label>{{comments:"Комментарий",responses:"Отклик"}[mode]}
        <textarea required maxLength={1000} value={message} onChange={event => setMessage(event.target.value)}/></label>
      <button className="ghost" type="submit" disabled={busy}>Отправить</button>
    </form>}
    {error && <p role="alert">{error}</p>}
  </section>
}

function SearchPosts({ads,apply}:{ads:boolean,apply:(data:Record<string,string>)=>void}){
  const [extended,expand]=useState(false)
  return <form className="mz-form feed-search" onSubmit={e=>{
    e.preventDefault()
    const form=new FormData(e.currentTarget)
    apply(Object.fromEntries(Array.from(form.keys()).map(k=>[k,field(form,k)]).filter(([,v])=>v)))
  }} onReset={()=>apply({})}>
    <label>{ads?"Поиск объявлений":"Поиск публикаций"}
      <input type="search" maxLength={120} name="q" placeholder="Название, автор или ключевое слово"/></label>
    {ads&&<div hidden={!extended}>
      <div className="feed-fields">
        {[["role","Специализация"],["category","Категория"],["city","Город"],["genre","Жанр"],["style","Стиль"]]
          .map(([k,label])=><label key={k}>{label}<input name={k} maxLength={k==="city"?128:160}/></label>)}
        <label>Формат<select name="mode"><option value="">Любой</option><ModeOptions/></select></label>
        <label>Условия<select name="terms"><option value="">Любые</option>
          {conditions.map(value=><option key={value}>{value}</option>)}</select></label>
        <label>Статус<select name="state"><option value="">Любой</option>
          <option value="open">Открыто</option><option value="closed">Закрыто</option></select></label>
      </div>
    </div>}
    <div className="feed-chips">
      <button type="submit" className="ghost"><Search size={16}/> Найти</button>
      {ads&&<button type="button" className="ghost" aria-expanded={extended}
        onClick={()=>expand(!extended)}><SlidersHorizontal size={16}/> Фильтры</button>}
      <button className="ghost" type="reset">Сбросить</button>
    </div>
  </form>
}

function Author({session,post}:{session:Session,post:Entry}){
  const [view,show]=useState(false)
  return <div className="feed-author">
    {!post.author_id?<Initials session={session} name={post.name}/>:post.author_kind==="listener"?
      <button type="button" className="people-avatar" aria-label={post.name} onClick={()=>show(true)}>
        <Initials session={session} name={post.name} avatar={post.avatar} photo={post.photo_url}/></button>:
      <a href={"#artist/"+post.author_id} aria-label={post.name}>
        <Initials session={session} name={post.name} avatar={post.avatar} photo={post.photo_url}/></a>}
    <div>
      {!post.author_id?<strong>{post.name}</strong>:post.author_kind==="listener"?
        <button type="button" className="feed-name" onClick={()=>show(true)}>{post.name}</button>:
        <a href={"#artist/"+post.author_id}>{post.name}</a>}
      <small>{post.published_at||post.created_at?new Date(post.published_at||post.created_at!).toLocaleDateString("ru-RU",{
        timeZone:"Europe/Samara",day:"numeric",month:"short",year:"numeric"
      }):null}{post.reputation!=null&&" · Репутация "+post.reputation}</small>
    </div>
    {post.username&&!post.mine&&<a href={"https://t.me/"+post.username} target="_blank" rel="noopener noreferrer"
      onClick={e=>{openContact(e);measure(session,"post",post.id,"message")}}>Написать</a>}
    {view&&post.author_id&&<Listener session={session} id={post.author_id} close={()=>show(false)}/>}
  </div>
}

function Badges({post}:{post:Entry}){
  const ad=post.kind==="collaboration"
  return <>
    <div className="feed-flags">
      <strong>{ad?post.attrs?.direction==="offer"?"Предлагаю":"Ищу":topics[post.topic??post.kind]}</strong>
      {post.visibility==="private"&&<span>Приватная запись</span>}
      {ad&&<span>Отклики · {post.responses??0}</span>}
      {post.state==="closed"?<span>Закрыто</span>:ad&&<span>Открыто</span>}
    </div>
    {ad&&<div className="feed-tags">
      {[post.attrs?.category,post.attrs?.role,post.attrs?.genres,post.attrs?.styles,post.attrs?.tags]
        .map((value,i)=>value?<span key={i}>{value}</span>:null)}
    </div>}
  </>
}

function Conditions({post}:{post:Entry}){
  return <dl className="feed-details">
    {[["Формат",modes[post.work_mode??""]],["Условия",post.terms||post.attrs?.terms||terms[post.compensation??""]],
      ["Город",post.place],["Бюджет",post.attrs?.budget],["Срок",post.attrs?.deadline],
      ["Примеры",post.attrs?.examples]].map(([label,value])=>value?<div key={label}><dt>{label}</dt><dd>{value}</dd></div>:null)}
  </dl>
}

type ListingProps = {session:Session,section:CommunitySection,artist?:string,route?:string}
function Posts({session,section,artist,route}:ListingProps) {
  const [focus,showAll]=useNotice(session,"#"+section)
  const [loading,wait] = useState(true)
  const [feed,chooseFeed] = useState<Feed>(section === "following" ? "following" : route==="#collaboration/mine"?"mine":"all")
  const [posts,setPosts] = useState<Entry[]>([])
  const [before,setBefore] = useState<string|null>(null)
  const [writing,compose] = useState(!!route?.endsWith("/new"))
  const [open,discuss] = useState<string|null>(null)
  const [editingImage,editImage] = useState<string|null>(null)
  const [revision,update] = useState(0)
  const [error,fail] = useState("")
  const [category,filter]=useState<string>(kinds[section]??"")
  const [editing,startEdit]=useState<Entry>()
  const [criteria,apply]=useState<Record<string,string>>({})
  const [direction,setDirection]=useState(route==="#collaboration/seek"?"seek":route==="#collaboration/offer"?"offer":"")
  const [more,loadMore]=useState(false)
  const ads=section==="collaboration"
  const kind:Kind=ads?"collaboration":newsKind(category)
  const query="community/posts?"+(focus?"post_id="+focus.id:new URLSearchParams({
    feed,...(ads?{kind:"collaboration"}:category==="official"?{section:"official"}:
      category==="release"||category==="event"||category==="experience"?{kind:category}:
      {section:"news",...(category?{topic:category}:{})}),
    ...(direction?{direction}:{}),...(artist?{artist}:{}),...criteria
  } as Record<string,string>))
  const refresh=()=>update(n=>n+1)
  const sequence=useRef(0)
  useEffect(()=>{
    let active=true
    wait(true);fail("");loadMore(false)
    session.api<{items:Entry[],next:string|null}>(query).then(result=>{
      if(active){setPosts(result.items);setBefore(result.next)}
    }).catch(err=>{if(active){fail(explain(err));setPosts([]);setBefore(null)}})
      .finally(()=>{if(active)wait(false)})
    return ()=>{active=false;sequence.current++}
  },[session,query,revision])
  useEffect(()=>{discuss(focus?.kind==="post_comment"?focus.id:null);editImage(null);startEdit(undefined);setPosts([]);setBefore(null)},[query,focus])
  async function nextPage(){
    if(!before||more)return
    const ticket=sequence.current
    loadMore(true)
    try{
      const result=await session.api<{items:Entry[],next:string|null}>(query+"&before="+before)
      if(ticket===sequence.current){
        setPosts(old=>[...old,...result.items.filter(item=>!old.some(previous=>previous.id===item.id))])
        setBefore(result.next)
      }
    }catch(err){if(ticket===sequence.current)fail(explain(err))}
    finally{if(ticket===sequence.current)loadMore(false)}
  }
  async function action(path:string,method:string,body:object) {
    try {await session.api(path,method,body); refresh()} catch (err) {fail(explain(err))}
  }
  return <>
    {focus&&<button className="ghost" onClick={showAll}>Все публикации</button>}
    {artist ? <nav className="mz-actions">
      <a href={"#artist/"+artist}>К профилю артиста</a>
      <a href={"#"+section}>Все публикации</a>
    </nav> : <nav>
      {(section==="collaboration"?[["all","Все объявления"],["saved","Сохранённые"],["mine","Мои объявления"]]:
        [["all","Все"],["following","Мои подписки"],["saved","Избранное"],["mine","Мои публикации"]]).map(([value,label]) =>
        <button key={value} className="ghost" type="button" aria-pressed={feed === value}
          onClick={() => {showAll();chooseFeed(value as Feed); discuss(null); editImage(null)}}>{label}</button>)}
    </nav>}
    {!focus&&<>{ads?(route==="#collaboration/seek"||route==="#collaboration/offer"?null:<div className="feed-chips" aria-label="Направление">
      {[["seek","Ищу"],["offer","Предлагаю"]].map(([value,title])=>
        <button className="ghost" type="button" key={value} aria-pressed={direction===value}
          onClick={()=>setDirection(value===direction?"":value)}>{title}</button>)}
    </div>):<label>Рубрика<select value={category} onChange={e=>{filter(e.target.value);compose(false)}}>
      <option value="">Все новости</option>
      {Object.entries(topics).map(([id,label])=><option value={id} key={id}>
        {id==="release"?"Премьеры и релизы":label}</option>)}
    </select></label>}
    <SearchPosts ads={ads} apply={apply}/></>}
    {feed==="following"&&<Interests session={session} refresh={refresh}/>}
    {!focus&&!artist&&(category!=="official"||["owner","admin"].includes(session.me.role))&&
      <button type="button" className="primary" onClick={()=>compose(!writing)}>
        {writing?"Закрыть форму":ads?"Создать объявление":"Новая публикация"}</button>}
    {writing&&(ads?<Publish session={session} kind={kind} direction={direction} success={()=>{compose(false);refresh()}}/>:
      <ProfileGate session={session}><Publish session={session} kind={kind} initialTopic={category}
        success={()=>{compose(false);refresh()}}/></ProfileGate>)}
    {error && <p role="alert">{error}</p>}
    {loading && <p role="status">Загружаем публикации…</p>}
    {!loading && !error && posts.length === 0 && <p>{artist ? "У артиста пока нет доступных публикаций." :
      "В этом разделе пока нет публикаций."}</p>}
    {posts.map(post => {
      const url = "community/posts/" + post.id
      return <article className="tr-summary feed-entry" key={post.id} style={{display:"block"}}>
        <Author session={session} post={post}/>
        <h2>{post.title}</h2>
        <Badges post={post}/>
        {post.mine&&editing?.id===post.id&&<Publish post={editing} session={session} kind={editing.kind}
          cancel={()=>startEdit(undefined)} success={()=>{startEdit(undefined);refresh()}}/>}
        <p style={{whiteSpace:"pre-wrap"}}>{post.body}</p>
        {post.kind==="collaboration"&&<Conditions post={post}/>}
        {!!post.attachments?.length&&<FeedCards session={session} items={post.attachments}/>}
        {post.image_id && <PostPicture key={post.image_id} session={session} id={post.id} title={post.title}/>}
        {post.links.map(value => publicUrl(value)).filter(Boolean).map(link => link &&
          <p key={link.href}><a href={link.href} target="_blank" rel="noopener noreferrer"
            onClick={()=>measure(session,"post",post.id,"link")}>{link.hostname}</a></p>)}
        <button type="button" className="ghost" aria-pressed={post.saved}
          onClick={() => void action(url + "/saved","PUT",{enabled:!post.saved})}>
          {post.saved ? "Убрать из избранного" : "В избранное"}</button>

        <button type="button" className="ghost" aria-expanded={open === post.id}
          onClick={() => discuss(open === post.id ? null : post.id)}>Обсуждение</button>
        {!post.mine && post.visibility === "members" && reportLink("project",post.id) &&
          <a className="ghost" href={reportLink("project",post.id)}>Пожаловаться на публикацию</a>}
        {post.mine && <>
          <button className="ghost" onClick={()=>{editImage(null);startEdit(post)}}>Редактировать публикацию</button>
          <button type="button" className="ghost" aria-expanded={editingImage === post.id}
            onClick={() => {startEdit(undefined);editImage(editingImage === post.id ? null : post.id)}}>
            {post.image_id ? "Изменить изображение" : "Добавить изображение"}</button>
          <button type="button" className="ghost"
            onClick={() => void action(url,"PATCH",{state:post.state === "open" ? "closed" : "open"})}>
            {post.kind==="collaboration"?(post.state==="open"?"Закрыть объявление":"Опубликовать повторно"):
              post.state === "open" ? "Закрыть обсуждение" : "Открыть обсуждение"}</button>
          <button type="button" className="ghost" onClick={() => void action(url,"PATCH",{
            visibility:post.visibility === "private" ? "members" : "private"
          })}>{post.visibility === "private" ? "Показать участникам" : "Сделать приватной"}</button>
        </>}
        {post.mine && editingImage === post.id && <EditImage session={session} post={post}
          close={() => editImage(null)} saved={() => {editImage(null); refresh()}}/>}
        {(post.mine || ["moderator","admin","owner"].includes(session.me.role)) &&
          <button type="button" className="ghost" onClick={() => {
            if (window.confirm("Убрать эту публикацию из ленты?")) void action(url,"PATCH",{state:"hidden"})
          }}>Убрать публикацию</button>}
        {open === post.id && <Discussion session={session} post={post} changed={refresh}/>}
      </article>
    })}
    {before&&<button type="button" className="ghost" disabled={more||loading} onClick={()=>void nextPage()}>
      {more?"Загружаем…":"Показать ещё"}</button>}
  </>
}

export function Community({session,section,artist,route}:ListingProps) {
  if(section==="people"&&route?.startsWith("#people/")){
    return <main className="shell tr-page">
      <Listener session={session} id={route.slice(8)} standalone backLabel="К каталогу"
        close={()=>{location.hash="#people"}}/>
    </main>
  }
  return <main className="shell tr-page">
    <a className="tr-back" href="#">На главную</a>
    <h1>{headings[section]}</h1>
    {section === "people" ? <People session={session}/> : <Posts route={route} key={route||section+(artist ?? "")} session={session} section={section} artist={artist}/>}
  </main>
}
