import {useEffect, useRef, useState} from "react"
import {ArrowLeft, ArrowUpRight, Check, UserPlus} from "lucide-react"
import {explain, RequestError, type Session} from "./api"
import {Initials} from "./ProfileFields"
import {Interests, Listener} from "./Community"
import {useNotice} from "./noticeFocus"
import "./follows.css"

const sections = {following:"Подписки",followers:"Подписчики",history:"История"}
type Tab = keyof typeof sections
type Row = {id:string, kind:"artist"|"listener", name:string, avatar?:string|null, photo_url?:string|null,
  stamp:string, action:"follow"|"unfollow"|"subscriber", following:boolean}
type Page = {items: Row[], next:number|null}
const labels = {follow:"Подписка",unfollow:"Отписка",subscriber:"Новый подписчик"}
const key = (row:Row)=>[row.id,row.stamp,row.action].join("/")
const date = new Intl.DateTimeFormat("ru",{dateStyle:"medium",timeStyle:"short"})

function message(error: unknown) {
  if(error instanceof RequestError){
    if(error.status===404)return "Карточка больше недоступна. Обновите список."
    if(error.status===429)return "Достигнут лимит подписок. Отпишитесь от ненужных профилей или интересов."
    if(error.code==="history_unavailable")return "История подписок пока недоступна."
  }
  return explain(error)
}

export function Follows({session}:{session:Session}){
  const [focus,clear]=useNotice(session,"#following")
  const [tab,select]=useState<Tab>(focus?"followers":"following")
  const [items,show]=useState<Row[]>([])
  const [next,more]=useState<number|null>(null)
  const [offset,page]=useState(0)
  const [revision,refresh]=useState(0)
  const [loading,wait]=useState(true)
  const [pending,lock]=useState<Set<string>>(new Set())
  const [listener,visit]=useState("")
  const [error,fail]=useState("")
  const [notice,notify]=useState("")
  const generation=useRef(0)
  const endpoint="community/subscriptions?tab="+tab+"&offset="+offset+(focus?"&focus="+focus.id:"")
  useEffect(()=>{
    const request=++generation.current
    wait(true); fail("")
    if(!offset){show([]);more(null)}
    session.api<Page>(endpoint).then(result=>{
      if(generation.current!==request)return
      show(existing=>[...new Map([...(offset?existing:[]),...result.items].map(row=>[key(row),row])).values()])
      more(result.next)
    }).catch(error=>{if(generation.current===request)fail(message(error))})
      .finally(()=>{if(generation.current===request)wait(false)})
    return ()=>{generation.current++}
  },[session,endpoint,revision,offset])

  function reset(){
    page(0)
    refresh(n=>n+1)
  }
  function open(key:Tab){
    clear();select(key);visit("");notify("");reset()
  }
  function changed(id:string,following:boolean){
    show(items=>items.flatMap(row=>row.id!==id?[row]:tab==="following"&&!following?[]:[{...row,following}]))
    notify(following?"Подписка оформлена.":"Подписка отменена.")
    if(tab==="history"||tab==="following")reset()
  }
  async function toggle(row:Row){
    if(pending.has(row.id))return
    lock(old=>new Set(old).add(row.id));fail("");notify("")
    try{
      const enabled=!row.following
      await session.api("community/follows","PUT",{kind:row.kind,subject:row.id,enabled})
      changed(row.id,enabled)
    }catch(error){fail(message(error))}
    finally{lock(old=>{const updated=new Set(old);updated.delete(row.id);return updated})}
  }
  return <main className="shell tr-page zrd-follows">
    <a className="tr-back" href="#cabinet"><ArrowLeft size={17}/>Мой профиль</a>
    <h1>Мои подписки</h1>
    <a className="tr-link" href="#following/feed">Открыть ленту <ArrowUpRight size={16}/></a>
    <nav aria-label="Участники и подписки">
      {(Object.keys(sections) as Tab[]).map(id=>
        <button className="ghost" key={id} type="button" aria-pressed={tab===id} onClick={()=>open(id)}>
          {sections[id]}
        </button>)}
    </nav>
    {focus&&<button className="ghost" type="button" onClick={()=>open("followers")}>Все подписчики</button>}
    {tab==="following"&&<Interests session={session} topicsOnly refresh={reset}/>}
    {tab==="history"&&<p>Здесь сохраняются ваши подписки и отписки с начала учёта. Видны только доступные карточки.</p>}
    {tab==="followers"&&<p>Здесь видны подписчики, которые открыли свои карточки участникам.</p>}
    {error&&<div role="alert">{error} <button className="ghost" type="button" onClick={reset}>Обновить</button></div>}
    {notice&&<p role="status">{notice}</p>}
    {!items.length&&!loading&&!error&&<section className="tr-panel">
      <p>{focus?"Подписка или карточка больше недоступна.":tab==="followers"?"Нет открытых карточек подписчиков.":
        tab==="following"?"В подписках пока нет открытых карточек.":"Нет доступных записей."}</p>
      <a className="tr-link" href="#people">Найти участников</a>
    </section>}
    {items.map(row=><article key={key(row)}>
      {row.kind==="artist"?<a href={"#artist/"+row.id} aria-label={row.name}>
        <Initials session={session} name={row.name} avatar={row.avatar} photo={row.photo_url}/></a>:
        <button type="button" className="people-avatar" aria-label={row.name} onClick={()=>visit(row.id)}>
          <Initials session={session} name={row.name} avatar={row.avatar} photo={row.photo_url}/></button>}
      <div className="fl-person">
        <small>{tab==="history"?labels[row.action]:row.kind==="listener"?"Слушатель":"Артист"}</small>
        {row.kind==="artist"?<a href={"#artist/"+row.id}>{row.name}</a>
          :<button type="button" onClick={()=>visit(row.id)}>{row.name}</button>}
        <time dateTime={row.stamp}>{date.format(new Date(row.stamp))}</time>
      </div>
      {tab!=="history"&&<button type="button" className="ghost fl-toggle" disabled={pending.has(row.id)}
        aria-pressed={row.following} onClick={()=>void toggle(row)}>
        {row.following?<Check size={16}/>:<UserPlus size={16}/>}
        {pending.has(row.id)?"Сохраняем…":row.following?"Отписаться":"Подписаться"}
      </button>}
    </article>)}
    {listener&&<Listener session={session} id={listener} close={()=>visit("")} changed={enabled=>changed(listener,enabled)}/>}
    {loading?<p role="status">Загружаем…</p>:!error&&next!==null&&
      <button type="button" className="ghost" onClick={()=>page(next)}>Показать ещё</button>}
  </main>
}
