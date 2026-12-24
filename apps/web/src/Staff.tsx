import { useEffect, useState } from "react"
import { ArrowLeft, ArrowRight, RefreshCw, History, Copy, Search } from "lucide-react"
import { type Session, explain, RequestError } from "./api"
import { ConfirmAction } from "./ConfirmAction"
import { ArtworkView } from "./Artwork"
import "./staff.css"

const roles: Record<string, string> = {
  user: "Пользователь", moderator: "Модератор", admin: "Администратор"
}
const capabilities: Record<string, string> = {
  stations: "Радиостанции", queue: "Очередь", genres: "Жанры и стили",
  bindings: "Привязка тем", statistics: "Статистика"
}
type Change = {target: Account} & ({role: string} | {capability: string, enable: boolean})
type Entry = {
  id: string, action: string, actor_id: string, target_id: string, reason: string,
  request_id: string, created_at: string, diff: Record<string, unknown> | null
}
type Results<T> = {items: T[], next_cursor?: string | null}

function usePage<T>(session: Session, path: string) {
  const [results, setResults] = useState<Results<T>>()
  const [error, fail] = useState("")
  const [revision, bump] = useState(0)
  useEffect(() => {
    let active = true
    fail("")
    setResults(undefined)
    session.api<Results<T>>(path)
      .then(data => {if (active) setResults(data)})
      .catch(err => {if (active) fail(explain(err))})
    return () => {active = false}
  }, [session, path, revision])
  const reload = () => bump(n => n + 1)
  const refresh = <button className="ghost" onClick={reload} disabled={!results && !error}>
    <RefreshCw size={16}/>Обновить</button>
  const state = error ? <p role="alert">{error}</p> : !results && <p role="status">Загружаем…</p>
  return {results, reload, refresh, state}
}

type Account = {
  id: string, role: string, access_revision: number, grants: string[], telegram_id: string,
  first_name?: string|null, last_name?: string|null, username?: string|null, artist_name?: string|null,
  avatar?: string|null, city?: string|null, profile_id?: string|null, created_at?: string|null,
  last_activity_at?: string|null, uploaded_tracks: number, approved_tracks: number,
  account_status: "registered"|"onboarding", membership_confirmed?: boolean|null, membership_checked_at?: string|null
}
type HistoryItem = {
  id:string, created_at:string, from_role:string|null, to_role:string, reason?:string|null, revoked_grants:string[]
}
type Directory = {items: Account[], total: number, page: number, page_size: number, has_more: boolean}
type Criteria = {q:string,role:string,sort:string,page:number}
const initial: Criteria = {q:"",role:"",sort:"registered_desc",page:1}
const displayDate = (stamp?:string|null) => stamp
  ? new Date(stamp).toLocaleString("ru-RU",{dateStyle:"short",timeStyle:"short"}) : "Нет данных"
const realName = (row:Account) => [row.first_name,row.last_name].filter(Boolean).join(" ")
function titleFor(row: Account) {
  return realName(row) || row.artist_name || (row.username ? "@"+row.username : "Участник · "+row.telegram_id)
}

function Identity({person, copy=false}: {person: Account,copy?:boolean}) {
  const name = titleFor(person)
  const [notice, setNotice] = useState("")
  const handle = person.username && "@"+person.username
  async function copyNumber() {
    try {
      await navigator.clipboard.writeText(person.telegram_id)
      setNotice("ID скопирован")
    } catch {
      setNotice("Выделите номер и скопируйте вручную")
    }
  }
  return <div className="staff-name">
    <strong dir="auto">{name}</strong>
    {person.artist_name && realName(person) && <span dir="auto">На сцене · {person.artist_name}</span>}
    {handle && handle !== name && <span>{handle}</span>}
    <div className="staff-number"><span>Telegram ID <bdi>{person.telegram_id}</bdi></span>
      {copy && <button className="ghost" type="button" aria-label={"Скопировать Telegram ID "+person.telegram_id}
        onClick={copyNumber}><Copy size={15}/></button>}</div>
    {notice && <small role="status">{notice}</small>}
  </div>
}

function RoleHistory({session,id}: {session:Session,id:string}) {
  const [open, toggle] = useState(false)
  const [page, move] = useState(1)
  const [attempt, retry] = useState(0)
  const [data, set] = useState<{items:HistoryItem[],has_more:boolean}>()
  const [error, fail] = useState("")
  useEffect(() => {
    if (!open) return
    let active = true
    set(undefined)
    fail("")
    session.api<{items:HistoryItem[],has_more:boolean}>("admin/users/"+encodeURIComponent(id)+"/history?page="+page)
      .then(result => {if (active) set(result)})
      .catch(e => {if (active) fail(explain(e))})
    return () => {active=false}
  },[session,id,page,open,attempt])
  return <div className="staff-changes">
    <button className="ghost" aria-expanded={open} onClick={() => {set(undefined);move(1);toggle(!open)}}>
      <History size={16}/>История ролей</button>
    {open && <div>
      {error ? <p role="alert">{error} <button className="ghost" onClick={() => retry(n=>n+1)}>Повторить</button></p>
        : !data ? <p role="status">Загружаем историю…</p>
        : data.items.length===0 ? <p>Нет доступных записей.</p>
        : data.items.map(item => <section key={item.id}>
          <time dateTime={item.created_at}>{displayDate(item.created_at)}</time>
          <div>{item.from_role && roles[item.from_role]+" → "}<b>{roles[item.to_role]}</b></div>
          {item.revoked_grants.length>0 && <p>Отозваны права · {grants(item.revoked_grants)}</p>}
          {item.reason && <p>{item.reason}</p>}
        </section>)}
      {page>1 && <button className="ghost" onClick={()=>move(page-1)}>Предыдущие изменения</button>}
      {data?.has_more && <button className="ghost" onClick={()=>move(page+1)}>Ещё изменения</button>}
    </div>}
  </div>
}

function AccountRow({session, person, allowed, owner, request}: {
  session:Session, person: Account, allowed: string[], owner: boolean, request: (change: Change) => void
}) {
  const [role, select] = useState(person.role)
  const letters = titleFor(person).replace(/^@/,"").split(/\s+/).slice(0,2).map(s => Array.from(s)[0]).join("")
  return <article className="staff-person">
    <div className="staff-head">
      <div className="staff-avatar">{person.avatar
        ? <ArtworkView api={session.api} artwork={person.avatar} kind="avatar"/>
        : <span aria-hidden="true">{realName(person)||person.artist_name||person.username
          ? letters.toUpperCase() : person.telegram_id.slice(-2)}</span>}</div>
      <Identity person={person} copy/>
      <span className="staff-badge">{roles[person.role]}</span>
    </div>
    <div className="staff-summary">
      <span>{person.account_status==="registered" ? "Зарегистрирован" : "Выбор города не завершён"}</span>
      {person.city && <span>{person.city}</span>}
      {person.profile_id && <a href={"#artist/"+person.profile_id}>Профиль артиста ↗</a>}
      {["owner","admin"].includes(session.me.role) && <a href={"#stats/account/"+person.id}>Статистика ↗</a>}
    </div>
    <dl className="staff-facts">
      <div><dt>Регистрация</dt><dd>{displayDate(person.created_at)}</dd></div>
      <div><dt>Последний вход</dt><dd>{displayDate(person.last_activity_at)}</dd></div>
      <div><dt>Загружено треков</dt><dd>{person.uploaded_tracks ?? "Нет данных"}</dd></div>
      <div><dt>Одобрено</dt><dd>{person.approved_tracks ?? "Нет данных"}</dd></div>
      <div><dt>Последняя проверка подписки</dt><dd>{person.membership_checked_at && person.membership_confirmed != null
        ? <>{person.membership_confirmed ? "Подтверждена" : "Не подтверждена"}<br/>
          <time dateTime={person.membership_checked_at}>{displayDate(person.membership_checked_at)}</time></>
        : "Нет данных"}</dd></div>
    </dl>
    <div className="assign">
      <select aria-label={"Роль для " + titleFor(person) + " · " + person.telegram_id}
        value={role} onChange={e => select(e.target.value)}>
        {allowed.map(id => <option value={id} key={id}>{roles[id]}</option>)}
      </select>
      <button className="primary" disabled={role === person.role || !allowed.includes(role)}
        onClick={() => request({target: person, role})}>Сменить роль</button>
    </div>
    {owner && person.role === "moderator" && <details>
      <summary>Дополнительные права · {person.grants.length}</summary>
      {Object.entries(capabilities).map(([id,label]) => {
        const held = person.grants.includes(id)
        const action = held ? "Отозвать" : "Выдать"
        return <div key={id} className="row delegation">
          <span>{label}</span>
          <button className="ghost" aria-label={action + " · " + label}
            onClick={() => request({target: person, capability: id, enable: !held})}>{action}</button>
        </div>
      })}
    </details>}
    <RoleHistory session={session} id={person.id}/>
    <details className="staff-tech">
      <summary>Технические данные</summary>
      <span>UUID</span><code>{person.id}</code>
      <span>Редакция прав · {person.access_revision}</span>
    </details>
  </article>
}

function accessChange(change: Change) {
  const target = change.target
  const roleChange = "role" in change
  const warning = roleChange && target.grants.length > 0
  return <>
    <Identity person={target}/>
    <dl><div>
      {roleChange
        ? <><dt>Роль</dt><dd>{roles[target.role]} → <strong>{roles[change.role]}</strong></dd></>
        : <><dt>{capabilities[change.capability]}</dt><dd><strong>{change.enable ? "Выдать" : "Отозвать"}</strong></dd></>}
    </div></dl>
    {warning && <p>Будут отозваны дополнительные права — {grants(target.grants)}.</p>}
    <p>Все активные сессии этой учётной записи завершатся. Потребуется повторный вход.</p>
  </>
}

export function Staff({session}: {session: Session}) {
  const owner = session.me.role === "owner"
  const allowed = owner ? ["user","moderator","admin"] : ["user","moderator"]
  const [filters, setFilters] = useState(initial)
  const [text, type] = useState("")
  const [data, show] = useState<Directory>()
  const [error, fail] = useState("")
  const [refresh, reload] = useState(0)
  const [change, request] = useState<Change>()
  const [notice, notify] = useState("")
  const [stale, invalidate] = useState(false)
  const page = filters.page

  useEffect(() => {
    let active = true
    show(undefined)
    fail("")
    session.api<Directory>("admin/users/search","POST",{...filters,role:filters.role||null})
      .then(result=>{
        if (!active) return
        if (!result.items.length && result.page>1 && result.total>0) {
          setFilters(old=>({...old,page:Math.ceil(result.total/result.page_size)}))
        } else show(result)
      })
      .catch(err=>{if(active) fail(explain(err))})
    return ()=>{active=false}
  },[session,filters,refresh])

  function search(changed:Partial<Criteria>) {
    notify("")
    setFilters({...filters,q:text.trim(),page:1,...changed})
  }
  const accounts = data?.items.filter(row=>allowed.includes(row.role) && row.id!==session.accountId)
  async function submit(reason: string) {
    if (!change || stale) return
    const {target} = change
    const assignment = "role" in change
    const operation = assignment ? "role" : "grants"
    const body = assignment ? {role:change.role} : {capability:change.capability,enable:change.enable}
    try {
      await session.api("admin/users/"+encodeURIComponent(target.id)+"/"+operation,"POST",{
        ...body,expected_revision:target.access_revision,reason
      })
      request(undefined)
      notify("Права обновлены для "+titleFor(target)+" · ID "+target.telegram_id+".")
      reload(n=>n+1)
    } catch (err) {
      if (err instanceof RequestError && err.status===409) {
        invalidate(true)
        reload(n=>n+1)
        throw new RequestError(409,"Права изменились. Закройте окно и подтвердите выбор заново после обновления списка.")
      }
      throw err
    }
  }

  return <section className="settings staff">
    <div className="row"><h2>Роли и права</h2>
      <button className="ghost" onClick={()=>reload(n=>n+1)} disabled={!data && !error}>
        <RefreshCw size={16}/>Обновить</button></div>
    <form className="staff-filter" onSubmit={e=>{e.preventDefault();search({})}} autoComplete="off">
      <label>Найти участника<input type="search" maxLength={128} value={text}
        placeholder="Имя, псевдоним, @username или ID" onChange={e=>type(e.target.value)}/></label>
      <button className="primary" type="submit"><Search size={17}/>Найти</button>
      <label>Роль<select value={filters.role} onChange={e=>search({role:e.target.value})}>
        <option value="">Все доступные</option>
        {allowed.map(id=><option key={id} value={id}>{roles[id]}</option>)}</select></label>
      <label>Порядок<select value={filters.sort} onChange={e=>search({sort:e.target.value})}>
        <option value="registered_desc">Сначала новые</option><option value="registered_asc">Сначала ранние</option>
        <option value="activity_desc">Недавно входили</option><option value="activity_asc">Давно не входили</option>
      </select></label>
      <button className="ghost" type="button" onClick={()=>{type("");search(initial)}}>Сбросить</button>
    </form>
    {notice && <p role="status">{notice}</p>}
    {error ? <p role="alert">{error}</p> : !data ? <p role="status">Загружаем…</p>
      : <p className="staff-count" role="status">На странице {accounts?.length} · Найдено {data.total}</p>}
    {accounts && !accounts.length && <p>{filters.q || filters.role
      ? "Никого не нашли. Проверьте запрос или сбросьте фильтры." : "Нет доступных учётных записей."}</p>}
    {accounts?.map(person=><AccountRow key={person.id+"-"+person.access_revision} person={person}
      session={session} allowed={allowed} owner={owner}
      request={c=>{invalidate(false);notify("");request(c)}}/>)}
    {data && (page>1 || data.has_more) && <div className="row">
      {page>1 && <button className="ghost" onClick={()=>search({page:page-1,q:filters.q})}>
        <ArrowLeft size={16}/>Назад</button>}
      <span>Страница {page}</span>
      {data.has_more && <button className="ghost" onClick={()=>search({page:page+1,q:filters.q})}>
        Далее<ArrowRight size={16}/></button>}
    </div>}
    {change && <ConfirmAction heading="ИЗМЕНЕНИЕ ПРАВ" canSubmit={!stale}
      title={"role" in change ? "Сменить роль?" : change.enable ? "Выдать право?" : "Отозвать право?"}
      cancel={()=>request(undefined)} submit={submit}>{accessChange(change)}</ConfirmAction>}
  </section>
}

function grants(ids: string[]) {
  return ids.map(id => capabilities[id] ?? id).join(", ") || "Нет"
}

function show(value: unknown): string {
  if (value == null) return "—"
  if (Array.isArray(value) && value.every(v => typeof v === "string")) return grants(value)
  if (typeof value === "boolean") return value ? "Да" : "Нет"
  if (typeof value === "object") return JSON.stringify(value)
  return typeof value === "string" && Object.hasOwn(roles,value) ? roles[value] : String(value)
}

const actions: Record<string, string> = {
  "role.changed": "Смена роли", "grant.changed": "Делегирование", "config.changed": "Настройки"
}

export function Audit({session, labels}: {session: Session, labels: Record<string,string>}) {
  const [offset, move] = useState(0)
  const {results, refresh, state} = usePage<Entry>(session, "admin/audit?offset=" + offset)
  const fields: Record<string,string> = {
    ...labels, ...capabilities, role:"Роль", grants:"Дополнительные права",
    source:"Источник", license:"Лицензия", release:"Выпуск", sha256:"SHA-256",
    rows:"Строк", changed:"Изменено"
  }
  return <section className="settings staff">
    <div className="row"><h2>Журнал действий</h2>{refresh}</div>
    {state}
    {results && !results.items.length && <p>Записей пока нет.</p>}
    {results?.items.map(row => <article key={row.id}>
      <div className="row">
        <b>{row.action.startsWith("cities.import.") ? "Импорт городов"
          : row.action.startsWith("config.rollback.") ? "Откат к версии " + row.action.split(".").at(-1)
          : Object.hasOwn(actions,row.action) ? actions[row.action] : row.action}</b>
        <em>{new Date(row.created_at).toLocaleString("ru-RU")}</em>
      </div>
      <p>{row.reason}</p>
      <dl>{Object.entries(row.diff ?? {}).map(([k,entry]) =>
        <div key={k}><dt>{Object.hasOwn(fields,k) ? fields[k] : k}</dt>
          <dd>{Array.isArray(entry) && entry.length === 2
            ? <>{show(entry[0])} → <strong>{show(entry[1])}</strong></> : show(entry)}</dd>
        </div>)}</dl>
      <details>
        <summary>Идентификаторы</summary>
        <em>Инициатор</em><code>{row.actor_id}</code>
        <em>Объект изменения</em><code>{row.target_id}</code>
        <em>Запрос</em><code>{row.request_id}</code>
      </details>
    </article>)}
    <div className="row">
      {!!offset && <button className="ghost" onClick={() => move(offset-50)}><ArrowLeft size={16}/>Назад</button>}
      {results?.items.length === 50 && <button className="ghost" onClick={() => move(offset+50)}>
        Далее<ArrowRight size={16}/></button>}
    </div>
  </section>
}
