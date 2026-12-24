import { useEffect, useRef, useState } from "react"
import { ArrowLeft, Bell, RefreshCw } from "lucide-react"
import { explain, type Session, RequestError } from "./api"
import "./tracks.css"
import {focusNotice} from "./noticeFocus"

const categoryLabels = {
  moderation: "Модерация", feedback: "Отзывы", radio: "Эфир",
  subscription: "Подписки", collaboration: "Коллаборации и помощь",
  ratings: "Оценки и репутация", requests: "Запросы администрации"
}
const subjects = {
  response: "Отклик на коллаборацию", offer: "Предложение помощи", award: "Подтверждён вклад",
  response_accepted: "Отклик принят", response_declined: "Отклик отклонён",
  response_withdrawn: "Отклик отозван", response_completed: "Коллаборация завершена",
  material: "Запрос администрации", follow: "У вас новый подписчик", rating: "Новые оценки",
  interest_post: "Новая публикация по подписке", interest_track: "Новый трек по подписке",
  post_comment:"Комментарий к вашей публикации", release:"Новый релиз по подписке",
  report_review:"Апелляция рассмотрена",report_decision:"Жалоба рассмотрена",
  material_approved:"Материал одобрен",material_returned:"Материал возвращён на доработку",
  material_clarify:"По материалу нужны уточнения",material_rejected:"Материал отклонён",
  material_hidden:"Материал скрыт",material_trashed:"Материал в корзине",material_restored:"Материал восстановлен",
  contribution:"Подтвердите участие в работе",work_confirmed:"Участие в работе подтверждено",
  work_declined:"Участие в работе не подтверждено",correction:"Репутация скорректирована",
  edition_approved:"Изменения трека опубликованы",edition_returned:"Изменения трека возвращены автору",
  project_invite:"Приглашение в проект",project_accept:"Приглашение принято",
  project_candidate:"Согласуйте нового участника",project_completed:"Команда подтвердила результат",
  project_decline:"Предложение отклонено",project_confirm:"Партнёр подтвердил результат",
  project_dispute:"Партнёр обратился к модератору",project_resolve:"Модератор рассмотрел обращение",
  project_review:"Партнёр оставил отзыв",
  feedback_private:"Личный фидбэк по композиции",feedback_reply:"Ответ автора на ваш фидбэк",
  project_join:"Новый участник в команде",project_refuse:"Участник отклонил приглашение",
  project_revoke:"Приглашение в команду отозвано",
  moment: "Комментарий к вашей композиции", moment_reply: "Ответ на ваш комментарий",
  approved: "Трек одобрен", rejected: "Трек отклонён",
  clarification: "Запрошены уточнения", answer: "Автор ответил на запрос",
  comment: "Новый отзыв", air_start: "Трек вышел в эфир",
  air_end: "В эфире зафиксирован следующий трек"
}

type Settings = {
  revision: number, categories: Record<keyof typeof categoryLabels, boolean>,
  quiet: "off" | "always" | "schedule", quiet_from: string, quiet_until: string, timezone: string
}
type Notification = {
  id: string, title: string, kind: keyof typeof subjects, happened_at: string,
  read_at: string | null, href: string, related_href?:string, focus?:string, object_kind?:string, category?:keyof typeof categoryLabels, waiting_for_first_air?: boolean
}
type Inbox = {
  items: Notification[], unread: number, before: string | null, quiet_now: boolean,
  quiet_supported: boolean, preferences: Settings
}
const routes = /^(?:#upload|#materials|#moderation|#requests|#collaboration|#projects|#experience|#events|#releases|#music|#reputation|#reports|#works|#artist\/[0-9a-f-]{36}|#track\/[0-9a-f-]{36}\/version\/[a-z\d_.!~*'()%+-]+)$/i
function target(item: Notification) {
  return item.kind==="follow"&&item.related_href==="#following" ? item.related_href
    : routes.test(item.href) ? item.href : undefined
}
function formatter(zone?:string){
  try{return new Intl.DateTimeFormat("ru",{dateStyle:"long",timeZone:zone||"Europe/Samara"})}
  catch{return new Intl.DateTimeFormat("ru",{dateStyle:"long",timeZone:"Europe/Samara"})}
}

function message(error: unknown) {
  if (error instanceof RequestError) {
    if (error.code === "notifications_unavailable") return "Центр уведомлений пока недоступен."
    if (error.code === "stale_revision") return "Настройки изменились. Обновите список."
    if (error.status === 422) return "Проверьте время и имя часового пояса."
  }
  return explain(error)
}

function NotificationSettings({prefs, quietSupported, onSave}: {
  prefs: Settings, quietSupported: boolean, onSave: (prefs: Settings) => Promise<void>
}) {
  const [values, edit] = useState(prefs)
  const [saving, wait] = useState(false)
  const keys = Object.keys(categoryLabels) as Array<keyof typeof categoryLabels>

  return <form className="tr-panel" onSubmit={async event => {
    event.preventDefault()
    if (saving) return
    wait(true)
    try { await onSave(values) } finally { wait(false) }
  }}>
    <h2>Настройки уведомлений</h2>
    <fieldset disabled={saving}>
      <legend>Категории в ленте</legend>
      {keys.map(key => <label key={key} className="tr-check">
        <input type="checkbox" checked={values.categories[key] !== false} onChange={event => {
          const checked = event.target.checked
          edit(old => ({...old, categories: {...old.categories, [key]: checked}}))
        }}/>
        {categoryLabels[key]}
      </label>)}
      {quietSupported && <>
        <label>Не беспокоить
          <select value={values.quiet} onChange={event => {
            const quiet = event.target.value as Settings["quiet"]
            edit(old => ({...old, quiet}))
          }}>
            <option value="off">Выключено</option>
            <option value="always">Всегда</option>
            <option value="schedule">По расписанию</option>
          </select>
        </label>
        {values.quiet !== "off" && <p>В тихие часы уведомления остаются в ленте, счётчик скрывается.</p>}
        {values.quiet === "schedule" && <>
          <label>С <input type="time" required value={values.quiet_from}
            onChange={event => edit({...values, quiet_from: event.target.value})}/></label>
          <label>До <input type="time" required value={values.quiet_until}
            onChange={event => edit({...values, quiet_until: event.target.value})}/></label>
          <label>Часовой пояс <input required value={values.timezone} maxLength={80}
            onChange={event => edit({...values, timezone: event.target.value})}/></label>
          <button type="button" className="ghost" onClick={() => edit({...values,
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || values.timezone
          })}>Использовать часовой пояс устройства</button>
        </>}
      </>}
    </fieldset>
    <button className="primary" type="submit" disabled={saving}>
      {saving ? "Сохраняем…" : "Сохранить настройки"}
    </button>
  </form>
}

type Summary = Pick<Inbox,"unread"|"quiet_now">
const listeners = new WeakMap<Session,(summary?:Summary)=>void>()

export function NotificationBell({session}: {session:Session}) {
  const [badge, update] = useState<{session:Session, unread:number}>()
  useEffect(()=>{
    let revision=0, checked=0
    function sync(summary?:Summary){
      revision++
      checked=Date.now()
      if(summary) update({session, unread:summary.quiet_now ? 0 : summary.unread})
      else update(old=>old?.session===session?{session, unread:Math.max(0,old.unread-1)}:old)
    }
    async function refresh(){
      if(document.hidden || Date.now()-checked<60_000)return
      checked=Date.now()
      const request=++revision
      try {
        const result=await session.api<Summary>("notifications?limit=1&unread=true")
        if(revision===request && Number.isInteger(result?.unread))sync(result)
      }catch{
        // Inbox availability must not interrupt playback or session recovery.
        if(revision===request)update(undefined)
      }
    }
    listeners.set(session,sync)
    // Prioritise opening a shared track and the first audio request.
    const initial=window.setTimeout(()=>void refresh(),2000)
    document.addEventListener("visibilitychange",refresh)
    return ()=>{
      revision++
      window.clearTimeout(initial)
      listeners.delete(session)
      document.removeEventListener("visibilitychange",refresh)
    }
  },[session])
  const count=badge?.session===session ? badge.unread : 0
  return <span style={{position:"relative",display:"inline-flex"}}>
    <Bell size={20}/>
    {count>0&&<b aria-label={"Непрочитанных уведомлений " + count} style={{
      position:"absolute",top:-8,left:10,minWidth:16,padding:"0 3px",borderRadius:12,
      fontSize:10,lineHeight:"16px",textAlign:"center",color:"#121411",background:"var(--accent)"
    }}>{count>99?"99+":count}</b>}
  </span>
}

export function Notifications({session}: {session: Session}) {
  const [state, set] = useState<{session: Session, view: string, value: Inbox}>()
  const [revision, refresh] = useState(0)
  const [error, fail] = useState("")
  const [unread, filter] = useState(false)
  const [category, choose] = useState("")
  const [markingAll, markBusy] = useState(false)
  const [notice, tell] = useState("")
  const [settings, configure] = useState(false)
  const [busy, wait] = useState(false)
  const marking = useRef(new Set<string>())
  const query = "notifications?unread=" + unread + (category?"&category="+category:"")
  const view = query + "|" + revision
  const inbox = state?.session === session && state.view === view ? state.value : undefined
  useEffect(()=>{if(inbox)listeners.get(session)?.(inbox)},[session,inbox])
  const zone=inbox?.preferences.timezone||"Europe/Samara"
  const group=formatter(zone)
  const format = new Intl.DateTimeFormat("ru",{timeStyle:"short",timeZone:group.resolvedOptions().timeZone})

  useEffect(() => {
    let active = true
    set(undefined)
    fail("")
    wait(false)
    session.api<Inbox>(query).then(value => {
      if (active) set({session, view, value})
    }).catch(error => {if (active) fail(message(error))})
    return () => {active = false}
  }, [session, query, view])

  async function more() {
    if (!inbox?.before || busy) return
    wait(true)
    fail("")
    try {
      const page = await session.api<Inbox>(query + "&before=" + encodeURIComponent(inbox.before))
      set(old => old?.session === session && old.view === view && old.value.before === inbox.before ? {
        session, view, value: {...page, items: [...new Map([...old.value.items,...page.items].map(item=>[item.id,item])).values()]}
      } : old)
    } catch (error) {
      fail(message(error))
    } finally {wait(false)}
  }

  async function mark(item: Notification) {
    if (item.read_at || marking.current.has(item.id)) return
    marking.current.add(item.id)
    try {
      const result = await session.api<{read: boolean}>("notifications/read/" + encodeURIComponent(item.id), "PUT")
      if (!result?.read) throw new RequestError(502, "Не удалось отметить уведомление.")
      listeners.get(session)?.()
      set(old => {
        if (old?.session !== session || old.view !== view ||
            !old.value.items.some(row => row.id === item.id && !row.read_at)) return old
        const items = unread ? old.value.items.filter(row => row.id !== item.id)
          : old.value.items.map(row => row.id === item.id ? {...row, read_at: new Date().toISOString()} : row)
        return {...old, value: {...old.value, items, unread: Math.max(0, old.value.unread-1)}}
      })
    } catch (error) {
      fail(message(error))
    } finally {marking.current.delete(item.id)}
  }

  async function readAll() {
    if(markingAll||!inbox?.unread)return
    tell("")
    fail("")
    markBusy(true)
    try{
      const result = await session.api<{read:boolean,count:number}>("notifications/read","PUT")
      if(!result?.read)throw new RequestError(502,"Не удалось отметить уведомления.")
      tell("Отмечено прочитанными во всех категориях · "+result.count)
      refresh(value=>value+1)
    }catch(error){fail(message(error))}
    finally{markBusy(false)}
  }

  async function save(values: Settings) {
    fail("")
    try {
      await session.api("notifications/preferences", "PUT", values)
      configure(false)
      choose("")
      refresh(value => value + 1)
    } catch (error) {fail(message(error))}
  }

  return <main className="shell tr-page">
    <a className="tr-back" href="#"><ArrowLeft size={17}/>На главную</a>
    <h1>Уведомления</h1>
    <div className="row tr-moderation">
      <button className="ghost" onClick={() => refresh(value => value+1)}>
        <RefreshCw size={17}/>Обновить
      </button>
      <button className="ghost" disabled={!inbox} aria-expanded={settings}
        onClick={() => configure(value => !value)}>Настройки</button>
    </div>
    {settings && inbox && <NotificationSettings key={inbox.preferences.revision}
      prefs={inbox.preferences} quietSupported={inbox.quiet_supported} onSave={save}/>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!inbox && !error && <p role="status">Загружаем уведомления…</p>}
    {inbox && <>
      {inbox.quiet_now ? <p>Режим «Не беспокоить» включён</p> : <p>Непрочитанных: {inbox.unread}</p>}
      <div className="mz-form">
        <label>Категория<select value={category} onChange={event=>{tell("");choose(event.target.value)}}>
          <option value="">Все категории</option>
          {Object.entries(categoryLabels).filter(([key])=>
            inbox.preferences.categories[key as keyof typeof categoryLabels]!==false
          ).map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </select></label>
        <div className="tr-actions">
          <button className="ghost" aria-pressed={unread} onClick={() => {tell("");filter(value => !value)}}>
            {unread ? "Показать все" : "Только непрочитанные"}
          </button>
          {inbox.unread>0 && <button className="ghost" disabled={markingAll} onClick={()=>void readAll()}>
            {markingAll?"Отмечаем…":category?"Прочитать всё во всех категориях":"Прочитать всё"}
          </button>}
        </div>
      </div>
      {!inbox.items.length && <p>{unread ? "Нет непрочитанных уведомлений." : "Пока нет уведомлений."}</p>}
      {inbox.items.map((item,i) => <section key={item.id}>
        {(!i||group.format(new Date(item.happened_at))!==group.format(new Date(inbox.items[i-1].happened_at)))&&
          <h2>{group.format(new Date(item.happened_at))}</h2>}
        <article className="tr-panel">
        <small>{item.category&&categoryLabels[item.category]+" · "}{item.read_at ? "Прочитано" : "Непрочитано"}</small>
        <h2>{subjects[item.kind]}</h2>
        <p>{item.title}</p>
        {item.waiting_for_first_air && <p>Ожидает первого эфира</p>}
        <time dateTime={item.happened_at}>{format.format(new Date(item.happened_at))}</time>
        <div className="tr-actions">
          {target(item) && <a className="tr-link" href={target(item)}
            onClick={event => {
              if(!event.metaKey&&!event.ctrlKey&&!event.shiftKey)
                focusNotice(session,{...item,href:target(item)!})
              void mark(item)
            }}>Открыть</a>}
          {!item.read_at && <button className="ghost" onClick={() => void mark(item)}>
            Отметить прочитанным
          </button>}
        </div>
      </article></section>)}
      {inbox.before && <button className="ghost" disabled={busy} onClick={() => void more()}>
        {busy ? "Загружаем…" : "Показать ещё"}
      </button>}
    </>}
  </main>
}
