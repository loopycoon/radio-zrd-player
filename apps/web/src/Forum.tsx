import { useEffect, useRef, useState } from "react"
import { ArrowLeft, RefreshCw } from "lucide-react"
import { explain, type Session, RequestError } from "./api"
import "./tracks.css"

const kinds = {
  airing: "Карточка эфира", chart: "Чарт", release: "Релиз из дискографии",
  community_release: "Релиз сообщества", event: "Мероприятие", experience: "Обмен опытом",
  collaboration: "Коллаборация"
}
type Kind = keyof typeof kinds
type BindingKind = Exclude<Kind, "community_release">
const bindingKinds = Object.keys(kinds).filter(kind => kind !== "community_release") as BindingKind[]
type Source = {kind: Kind, source: string | null}
type Preview = {
  kind: Kind, source_key: string, text: string, binding: string,
  launch_url: string, thread_id: number | null, revision: number, digest: string,
  started_at?: string
}
type Queue = {id: string, card: Preview, state: "queued" | "cancelled"}
type ForumState = {
  revision: number, queue_enabled: boolean, bindings: Record<string, number>, forum_id: number,
  queue: Queue[], delivery: "disabled", topic_verification: "unconfirmed"
}
type Binding = {id: number, kind: BindingKind, station: string, topic: string}
type SettingsPatch = {
  revision: number, queue_enabled: boolean,
  bindings: Array<{key: string, thread_id?: number, message_link?: string}>
}
type Candidate = {
  id: string, title: string, artist?: string, station?: string, sequence?: number, started_at?: string
}
const time = new Intl.DateTimeFormat("ru", {dateStyle: "medium", timeStyle: "short"})

function sourceLabel(item: Candidate) {
  if (!item.started_at) return item.title
  return `${item.artist} — ${item.title} · ${item.station} №${item.sequence} · ${time.format(new Date(item.started_at))}`
}

function failure(error: unknown) {
  if (error instanceof RequestError) {
    const messages: Record<string, string> = {
      forum_unavailable: "Интеграция форума пока недоступна.",
      stale_revision: "Настройки изменились. Обновите страницу форума.",
      forum_topic_required: "Укажите тему, чтобы сохранить запись в очереди.",
      forum_topic_invalid: "Нужна ссылка на сообщение с явным номером темы в согласованном форуме.",
      forum_duplicate_binding: "Каждому назначению соответствует одна тема.",
      forum_queue_disabled: "Владелец пока не включил локальную очередь.",
      forum_already_queued: "Запись по этому источнику уже есть в очереди.",
      forum_preview_stale: "Данные изменились. Откройте свежий предпросмотр.",
      forum_source_metadata: "Проверьте, что заголовок и имена подходят для публикации.",
      forum_no_chart: "В чарте пока нет треков с достаточным числом оценок."
    }
    if (error.code && Object.hasOwn(messages, error.code)) return messages[error.code]
  }
  return explain(error)
}

function Bindings({state, save}: {state: ForumState, save: (body: SettingsPatch) => Promise<void>}) {
  const [values, edit] = useState<Binding[]>(() => Object.entries(state.bindings).map(([key, topic], id) => {
    const [kind, station] = key.split(":")
    return {id, kind: kind as BindingKind, station: station ?? "main", topic: String(topic)}
  }))
  const serial = useRef(values.length)
  const [enabled, enable] = useState(state.queue_enabled)
  const [pending, wait] = useState(false)

  function change(id: number, changes: Partial<Binding>) {
    edit(old => old.map(row => row.id === id ? {...row, ...changes} : row))
  }

  return <form className="tr-panel" onSubmit={async event => {
    event.preventDefault()
    if (pending) return
    wait(true)
    const bindings = values.map(({kind, station, topic}) => ({
      key: kind === "airing" ? "airing:" + station.trim() : kind,
      ...(/^[0-9]+$/.test(topic.trim()) ? {thread_id: Number(topic)} : {message_link: topic.trim()})
    }))
    try { await save({revision: state.revision, queue_enabled: enabled, bindings}) }
    finally {wait(false)}
  }}>
    <h2>Привязки тем</h2>
    <p>Форум {state.forum_id}. Номер можно указать вручную или взять из ссылки на сообщение внутри темы.</p>
    <fieldset disabled={pending}>
      <legend>Настройки владельца</legend>
      {values.map(row => <div key={row.id} className="tr-panel">
        <label>Назначение <select value={row.kind}
          onChange={event => change(row.id, {kind: event.target.value as BindingKind})}>
          {bindingKinds.map(kind => <option key={kind} value={kind}>{kinds[kind]}</option>)}
        </select></label>
        {row.kind === "airing" && <label>Идентификатор станции
          <input required value={row.station} pattern="[a-z0-9_\-]+" maxLength={63}
            onChange={event => change(row.id, {station: event.target.value})}/>
        </label>}
        <label>Номер темы или ссылка на сообщение
          <input required autoComplete="off" maxLength={160} value={row.topic}
            onChange={event => change(row.id, {topic: event.target.value})}/>
        </label>
        <button type="button" className="ghost"
          onClick={() => edit(old => old.filter(binding => binding.id !== row.id))}>Убрать привязку</button>
      </div>)}
      <button type="button" className="ghost" onClick={() => {
        const id = serial.current++
        edit(old => [...old, {id, kind: "airing", station: "main", topic: ""}])
      }} disabled={values.length >= 60}>Добавить привязку</button>
      <label className="tr-check">
        <input type="checkbox" checked={enabled} onChange={event => enable(event.target.checked)}/>
        Разрешить сохранять записи в локальной очереди
      </label>
    </fieldset>
    <button className="primary" type="submit" disabled={pending}>
      {pending ? "Сохраняем…" : "Сохранить привязки"}
    </button>
  </form>
}

export function Forum({session}: {session: Session}) {
  const permitted = session.me.role === "owner" || session.me.role === "admin"
  const [state, set] = useState<ForumState>()
  const [error, fail] = useState("")
  const [notice, notify] = useState("")
  const [revision, refresh] = useState(0)
  const [kind, chooseKind] = useState<Kind>("airing")
  const [sources, list] = useState<Candidate[]>()
  const [source, choose] = useState("")
  const [preview, show] = useState<{body: Source, card: Preview}>()
  const [pending, wait] = useState(false)
  const sending = useRef(false)

  useEffect(() => {
    if (!permitted) return
    let active = true
    fail("")
    session.api<ForumState>("forum").then(value => {
      if (active) set(value)
    }).catch(error => {if (active) fail(failure(error))})
    return () => {active = false}
  }, [session, permitted, revision])

  useEffect(() => {
    if (!permitted || kind === "chart") return
    let active = true
    list(undefined)
    session.api<{items: Candidate[]}>("forum/sources?kind=" + kind)
      .then(data => {if (active) list(data.items)})
      .catch(error => {if (active) fail(failure(error))})
    return () => {active = false}
  }, [session, permitted, kind, revision])

  async function run(action: () => Promise<void>) {
    if (sending.current) return
    sending.current = true
    wait(true)
    fail("")
    notify("")
    try { await action() }
    catch (error) {fail(failure(error))}
    finally {sending.current = false; wait(false)}
  }

  async function prepare() {
    if (kind !== "chart" && !source) return
    const body = {kind, source: kind === "chart" ? null : source}
    await run(async () => show({body, card: await session.api<Preview>("forum/preview", "POST", body)}))
  }

  async function enqueue() {
    if (!preview || !state?.queue_enabled || preview.card.thread_id === null) return
    await run(async () => {
      await session.api<Queue>("forum/queue", "POST", {...preview.body, digest: preview.card.digest})
      notify("Запись добавлена в локальную очередь.")
      show(undefined)
      refresh(value => value + 1)
    })
  }

  return <main className="shell tr-page">
    <a className="tr-back" href="#"><ArrowLeft size={17}/>На главную</a>
    <h1>Публикации в форуме</h1>
    {!permitted ? <p role="alert">Недостаточно прав для управления форумом.</p> : <>
      <div className="row tr-moderation">
        <p>Доставка выключена. Привязки тем не проверены в Telegram.</p>
        <button className="ghost" disabled={pending} onClick={() => {
          notify(""); refresh(value => value + 1)
        }}><RefreshCw size={17}/>Обновить</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!state && !error && <p role="status">Загружаем настройки…</p>}
      {state && session.me.role === "owner" && <Bindings key={state.revision} state={state}
        save={body => run(async () => {
          set(await session.api<ForumState>("forum/settings", "PUT", body))
          show(undefined)
          notify("Привязки сохранены.")
        })}/>}
      {state && <section className="tr-panel">
        <h2>Предпросмотр публикации</h2>
        <label>Что подготовить <select value={kind} disabled={pending} onChange={event => {
          chooseKind(event.target.value as Kind); choose(""); show(undefined)
        }}>
          {(Object.keys(kinds) as Kind[]).map(key => <option key={key} value={key}>{kinds[key]}</option>)}
        </select></label>
        {kind !== "chart" && <label>Материал <select value={source} disabled={pending || !sources}
          onChange={event => {choose(event.target.value); show(undefined)}}>
          <option value="">{sources?.length === 0 ? "Нет доступных материалов" : "Выберите материал"}</option>
          {sources?.map(item => <option key={item.id} value={item.id}>{sourceLabel(item)}</option>)}
        </select></label>}
        <button className="ghost" disabled={pending || (kind !== "chart" && !source)}
          onClick={() => void prepare()}>Предпросмотр</button>
        {preview && <article className="tr-panel">
          <pre style={{whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}>{preview.card.text}</pre>
          {preview.card.started_at && <time dateTime={preview.card.started_at}>
            {time.format(new Date(preview.card.started_at))}
          </time>}
          <p>Кнопка «Открыть RADIO ZRD»</p>
          <p>{preview.card.thread_id === null ? "Назначение пока не привязано."
            : "Тема " + preview.card.thread_id + " · ожидает сверки"}</p>
          <button className="primary" disabled={pending || !state.queue_enabled || preview.card.thread_id === null}
            onClick={() => void enqueue()}>Сохранить в очереди</button>
        </article>}
      </section>}
      {state && <section className="tr-panel">
        <h2>Локальная очередь</h2>
        {state.queue.length === 0 && <p>Записей пока нет.</p>}
        {state.queue.map(item => <article key={item.id} className="tr-panel">
          <h3>{kinds[item.card.kind]}</h3>
          <p>{item.card.text.split("\n")[0]} · Тема {item.card.thread_id}</p>
          <p>{item.state === "queued" ? "В очереди" : "Отменено"}</p>
          {item.state === "queued" && <button className="ghost" disabled={pending}
            onClick={() => void run(async () => {
              await session.api("forum/queue/" + item.id, "DELETE")
              refresh(value => value + 1)
            })}>Отменить запись</button>}
        </article>)}
      </section>}
    </>}
  </main>
}
