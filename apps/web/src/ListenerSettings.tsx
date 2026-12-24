import { useEffect, useState } from "react"
import { Settings2, Undo2, UserRound } from "lucide-react"
import {Availability} from "./Projects"
import { explain, type Session } from "./api"
import { Initials, PlatformFields, PhotoField, Sheet, Switch, validLink, type Social } from "./ProfileFields"

export type Interests={bio:string,music:string,genres:string,styles:string,visible:boolean}
type Settings = {
  interests?:Interests
  display_name:string,avatar:string|null,discoverable:boolean,public_name:boolean,public_username:boolean,
  public_photo:boolean,public_city:boolean,public_links:boolean,links:Social[],availability?:string
}
export type Listener = Settings & {city?:string|null,name:string,telegram:{
  first_name:string|null,last_name:string|null,username:string|null,photo_url:string|null
}}

export function ListenerEditor({source, session, close, done, first}: {
  source:Listener, session:Session, close:()=>void, done:()=>void, first?:boolean
}) {
  const [state, update] = useState<Settings>({
    interests:source.interests,
    display_name:source.display_name||"", avatar:source.avatar, public_photo:source.public_photo,
    public_name:source.public_name,public_username:source.public_username,public_city:source.public_city,
    discoverable:source.discoverable,public_links:source.public_links,links:source.links||[],availability:source.availability
  })
  const [pending, prepare] = useState(false)
  const [busy, wait] = useState(false)
  const [error, fail] = useState("")
  const {telegram} = source
  const name = [telegram.first_name,telegram.last_name].filter(Boolean).join(" ")
  const change = (fields:Partial<Settings>) => update({...state,...fields})
  async function save() {
    if (busy || pending) return
    if (state.links.some(link=>!link.label.trim() || !validLink(link.url)))
      return fail("Укажите название и HTTPS-адрес каждой площадки.")
    wait(true)
    fail("")
    try {
      await session.api("community/listener","PUT",state)
      done()
    } catch (err) { fail(explain(err)) } finally { wait(false) }
  }
  return <Sheet title="Профиль слушателя" close={close} locked={busy} footer={<>
    {error && <p role="alert">{error}</p>}
    <button type="button" className="ap-plain" onClick={close} disabled={busy}>Отмена</button>
    <button className="primary" onClick={save} disabled={busy||pending}>{busy ? "Сохраняем…" : first?"Сохранить и слушать":"Сохранить"}</button>
  </>}>
    <div className="ap-section">
      {first && <small>ШАГ 3 ИЗ 3</small>}
      <div className="ap-id">
        <Initials session={session} name={name} photo={telegram.photo_url}/>
        <div><small>Данные Telegram</small><strong>{name || "Нет имени"}</strong>
          {telegram.username && <p>@{telegram.username}</p>}</div>
      </div>
      <label>Отображаемое имя<input type="text" value={state.display_name}
        placeholder={name || "Слушатель"} maxLength={160} onChange={e=>change({display_name:e.target.value})}/></label>
      <PhotoField session={session} kind="avatar" value={state.avatar} pending={pending} mark={prepare}
        change={avatar=>change({avatar})}/>
      <button type="button" className="ap-add" disabled={pending || (!state.avatar && !state.display_name)}
        onClick={()=>change({avatar:null,display_name:""})}><Undo2 size={17}/>Вернуть данные Telegram</button>
      {state.interests&&<details>
        <summary>О себе и любимой музыке</summary>
        {(["bio","music","genres","styles"] as const).map(key=><label key={key}>
          {{bio:"О себе",music:"Что вы слушаете",genres:"Любимые жанры",styles:"Любимые стили"}[key]}
          <input value={state.interests![key]} maxLength={key==="bio"?900:key==="music"?450:320}
            onChange={e=>change({interests:{...state.interests!,[key]:e.target.value}})}/>
        </label>)}
        <Switch checked={state.interests.visible} onChange={visible=>change({interests:{...state.interests!,visible}})}>
          Показывать описание и вкусы на странице слушателя</Switch>
      </details>}
      <h3>Видимость в сообществе</h3>
      <Availability value={state.availability} change={availability=>change({availability})}/>
      <Switch checked={state.discoverable} onChange={discoverable=>change({discoverable})}>Показывать меня в «Людях»</Switch>
      <p>Видимость в каталоге общая для слушателя и артиста. Остальные настройки здесь относятся к профилю слушателя.</p>
      <Switch checked={state.public_name} onChange={public_name=>change({public_name})}>Имя Telegram</Switch>
      <Switch checked={state.public_username} onChange={public_username=>change({public_username})}>Показывать @username</Switch>
      <Switch checked={state.public_photo} onChange={public_photo=>change({public_photo})}>Показывать фото</Switch>
      <Switch checked={state.public_city} onChange={public_city=>change({public_city})}>Город{source.city && " · "+source.city}</Switch>
      <Switch checked={state.public_links} onChange={public_links=>change({public_links})}>Показывать ссылки</Switch>
      <PlatformFields value={state.links} change={links=>change({links})}/>
    </div>
  </Sheet>
}

export function ListenerSettings({session, compact, refresh}: {
  session:Session, compact:boolean, refresh:()=>void
}) {
  const [source,set] = useState<Listener>()
  const [editing, edit] = useState(false)
  const [retry,reload] = useState(0)
  const [error, fail] = useState("")
  useEffect(()=>{
    let live = true
    fail("")
    session.api<Listener>("community/listener").then(result=>{
      if (live && result?.telegram) set(result)
    }).catch(err=>{ if (live) fail(explain(err)) })
    return ()=>{live=false}
  },[session.api,retry])
  if (error) return <div role="alert">{error} <button onClick={()=>reload(retry+1)}>Повторить</button></div>
  if (!source) return compact ? null : <p role="status">Открываем профиль…</p>
  const name = source.display_name || [source.telegram.first_name,source.telegram.last_name].filter(Boolean).join(" ") ||
    source.name || "Слушатель"
  return <>
    {compact ? <button className="ghost" onClick={()=>edit(true)}><UserRound size={17}/>Профиль слушателя</button>
      : <div className="ap-listener">
        <div className="ap-id">
          <Initials name={name} avatar={source.avatar} photo={source.telegram.photo_url} session={session} zoom/>
          <div><small>Слушатель</small><h1>{name}</h1>
            <p>{[source.telegram.username && "@"+source.telegram.username,source.city].filter(Boolean).join(" · ")}</p>
          </div>
        </div>
        <button className="ghost" onClick={()=>edit(true)}><Settings2 size={17}/>Настроить профиль</button>
      </div>}
    {editing && <ListenerEditor source={source} session={session} close={()=>edit(false)}
      done={()=>{ edit(false); reload(retry+1); refresh() }}/>}
  </>
}
