import { useEffect, useRef, useState, type FormEvent } from "react"
import { useNotice } from "./noticeFocus"
import { RequestError, type Session, explain } from "./api"

const statuses = {
  interested: "Заинтересовало", review: "На рассмотрении", originals_requested: "Запрошены исходники",
  received: "Исходники получены", negotiation: "Переговоры", agreed: "Согласовано",
  postponed: "Отложено", rejected: "Отклонено",
} as const
const materials = {wav: "WAV", cover: "Оригинал обложки", credits: "Сведения об авторах", contact: "Контакты"} as const
type Status = keyof typeof statuses
type Material = keyof typeof materials
type Candidate = {
  version_id?: string | null, artist_id?: string, artist?: string | null,
  title?: string | null, version_no?: number | null,
}
type Selection = Candidate & {id: string, status: Status, revision: number}
type Note = {id: string, message: string, created_at: string}
type MaterialRequest = Note & {kind: Material, title?: string | null, received_at?: string | null}
type Detail = Selection & {notes: Note[], requests: MaterialRequest[]}
type Page<T> = {items: T[], has_more: boolean}

function describe(err: unknown) {
  if (err instanceof RequestError && err.code === "label_request_pending")
    return "Такой запрос уже ждёт получения материалов."
  return explain(err)
}

function label(row: Candidate) {
  return [row.title, row.version_no ? "Версия " + row.version_no : "", row.artist]
    .filter(Boolean).join(" · ") || "Артист"
}

function Pager({page, more, move}: {page: number, more: boolean, move: (page: number) => void}) {
  return (page > 1 || more) && <div className="mz-actions">
    <button className="ghost" disabled={page === 1} onClick={() => move(page - 1)}>Назад</button>
    <button className="ghost" disabled={!more || page >= 500} onClick={() => move(page + 1)}>Дальше</button>
  </div>
}

function Inbox({session}: {session: Session}) {
  const [focus, clear] = useNotice(session, "#requests")
  const [page, move] = useState(1)
  const [data, show] = useState<Page<MaterialRequest>>()
  const [error, fail] = useState("")
  useEffect(() => {
    let active = true
    fail("")
    show(undefined)
    session.api<Page<MaterialRequest>>("label/requests?page=" + page + (focus ? "&request_id=" + focus.id : ""))
      .then(result => {if (active) show(result)})
      .catch(err => {if (active) fail(describe(err))})
    return () => {active = false}
  }, [session.api, page, focus])
  return <section className="settings">
    <h2>Запросы лейбла</h2>
    {focus && <button className="ghost" onClick={clear}>Все запросы</button>}
    {error ? <p role="alert">{error}</p> : !data ? <p role="status">Загружаем запросы…</p>
      : data.items.length === 0 ? <p>Пока запросов нет.</p>
      : <><p>Исходники передаются отдельно по договорённости. Условия выпуска согласуются с вами.</p>
        {data.items.map(item => <article key={item.id}>
          <strong>{materials[item.kind]}{item.title ? " · " + item.title : ""}</strong>
          {item.message && <p className="zrd-description">{item.message}</p>}
          <p>{item.received_at ? "Получено" : "Ожидает материалов"} · {new Date(item.created_at).toLocaleString("ru-RU")}</p>
        </article>)}</>}
    {data && <Pager page={page} more={data.has_more} move={move}/>}
  </section>
}

function SelectionEditor({session, row, refresh}: {session: Session, row: Detail, refresh: () => Promise<void>}) {
  const [status, choose] = useState<Status>(row.status)
  const [error, fail] = useState("")
  const [busy, pending] = useState(false)
  const operation = useRef(false)
  const previous = useRef<{fingerprint: string, id: string} | undefined>(undefined)
  const path = "label/cases/" + row.id
  useEffect(() => choose(row.status), [row.id, row.status])

  async function submit(action: () => Promise<unknown>) {
    if (operation.current) return false
    operation.current = true
    pending(true)
    fail("")
    try { await action(); await refresh(); return true }
    catch (err) {fail(describe(err)); return false}
    finally {operation.current = false; pending(false)}
  }

  async function append(event: FormEvent<HTMLFormElement>, endpoint: "notes" | "requests") {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    const message = String(fields.get("message") ?? "").trim()
    const kind = fields.get("kind")
    if (endpoint === "notes" && !message) return
    const data = endpoint === "notes" ? {message} : {kind, message}
    const fingerprint = JSON.stringify([row.id, endpoint, data])
    const id = previous.current?.fingerprint === fingerprint ? previous.current.id : crypto.randomUUID()
    previous.current = {fingerprint, id}
    if (await submit(() => session.api(path + "/" + endpoint, "POST", {id, ...data}))) {
      previous.current = undefined
      form.reset()
    }
  }

  return <section className="settings">
    <h2>{label(row)}</h2>
    {error && <p role="alert">{error}</p>}
    <label className="field">Статус рассмотрения<select value={status} disabled={busy}
      onChange={event => choose(event.target.value as Status)}>
      {Object.entries(statuses).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
    </select></label>
    <button className="ghost" disabled={busy || status === row.status} onClick={() =>
      void submit(() => session.api(path, "PATCH", {revision:row.revision, status}))}>Сохранить статус</button>
    <h3>Внутренние заметки</h3>
    <form className="mz-form" onSubmit={event => void append(event, "notes")}>
      <label className="mz-wide">Заметка для Owner и Admin<textarea name="message" rows={3}
        required maxLength={1000} disabled={busy}/></label>
      <button className="ghost" disabled={busy}>Добавить заметку</button>
    </form>
    {row.notes.map(note => <article key={note.id}>
      <p className="zrd-description">{note.message}</p><small>{new Date(note.created_at).toLocaleString("ru-RU")}</small>
    </article>)}
    <h3>Запросы артисту</h3>
    <form className="mz-form" onSubmit={event => void append(event, "requests")}>
      <label>Материал<select name="kind" disabled={busy}>
        {Object.entries(materials).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
      </select></label>
      <label className="mz-wide">Комментарий для артиста<textarea name="message" rows={3}
        maxLength={1000} disabled={busy}/></label>
      <button className="primary" disabled={busy}>Отправить запрос в Mini App</button>
    </form>
    {row.requests.map(item => <article key={item.id}>
      <strong>{materials[item.kind]}</strong>
      {item.message && <p className="zrd-description">{item.message}</p>}
      {item.received_at ? <p>Получено · {new Date(item.received_at).toLocaleString("ru-RU")}</p>
        : <button className="ghost" disabled={busy} onClick={() => void submit(() =>
          session.api(path + "/requests/" + item.id + "/received", "PATCH"))}>Отметить получение</button>}
    </article>)}
  </section>
}

function Dashboard({session}: {session: Session}) {
  const [kind, choose] = useState<"artist" | "track">("track")
  const [found, results] = useState<Candidate[]>()
  const [page, move] = useState(1)
  const [cases, showCases] = useState<Page<Selection>>()
  const [chosen, select] = useState<Detail>()
  const [error, fail] = useState("")
  const [busy, pending] = useState(false)
  const [reload, refreshList] = useState(0)
  useEffect(() => {
    let active = true
    session.api<Page<Selection>>("label/cases?page=" + page)
      .then(result => {if (active) showCases(result)})
      .catch(err => {if (active) fail(describe(err))})
    return () => {active = false}
  }, [session.api, page, reload])

  async function details(id: string, open = true) {
    const detail = await session.api<Detail>("label/cases/" + id)
    select(current => open || current?.id === id ? detail : current)
    refreshList(n => n + 1)
  }

  async function run(action: () => Promise<void>) {
    if (busy) return
    fail("")
    pending(true)
    try {await action()}
    catch (err) {fail(describe(err))}
    finally {pending(false)}
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const q = String(new FormData(event.currentTarget).get("q") || "").trim()
    void run(async () => {
      const {items} = await session.api<{items: Candidate[]}>("label/candidates?" +
        new URLSearchParams({kind, q}).toString())
      results(items)
    })
  }

  function add(row: Candidate) {
    void run(async () => {
      const {id} = await session.api<{id: string}>("label/cases", "POST",
        row.version_id ? {version_id:row.version_id} : {artist_id:row.artist_id})
      await details(id)
    })
  }

  return <main className="shell dashboard">
    <h1>Отбор для лейбла</h1>
    {error && <p role="alert">{error}</p>}
    {chosen ? <>
      <button className="ghost" onClick={() => select(undefined)}>К списку отбора</button>
      <SelectionEditor key={chosen.id} session={session} row={chosen} refresh={() => details(chosen.id, false)}/>
    </> : <>
      <form className="mz-form" onSubmit={search}>
        <label>Добавить в отбор<select disabled={busy} value={kind}
          onChange={event => {choose(event.target.value as "artist" | "track"); results(undefined)}}>
          <option value="track">Трек</option><option value="artist">Артист</option>
        </select></label>
        <label>Поиск<input name="q" maxLength={100} disabled={busy}/></label>
        <button className="primary" disabled={busy}>Найти</button>
      </form>
      {found && <section className="settings">
        {found.length === 0 && <p>Совпадений нет.</p>}
        {found.map(row => <article key={row.version_id || row.artist_id}>
          <span>{label(row)}</span> <button className="ghost" disabled={busy}
            onClick={() => add(row)}>В отбор</button>
        </article>)}
      </section>}
      <section className="settings">
        <h2>На рассмотрении</h2>
        {cases?.items.length === 0 && <p>Список пока пуст.</p>}
        {cases?.items.map(row => <article key={row.id}>
          <button className="ghost" disabled={busy} onClick={() => void run(() => details(row.id))}>
            {label(row)} · {statuses[row.status]}
          </button>
        </article>)}
        {cases && <Pager page={page} more={cases.has_more} move={move}/>}
      </section>
    </>}
  </main>
}

export function Label({session, personal = false}: {session: Session, personal?: boolean}) {
  return personal || (session.me.role !== "owner" && session.me.role !== "admin")
    ? <Inbox session={session}/> : <Dashboard session={session}/>
}
