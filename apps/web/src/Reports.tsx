import {useNotice} from "./noticeFocus"
import { useEffect, useState, type FormEvent } from "react"
import { RequestError, type Session, explain } from "./api"

const targets = {track:"Композиция", comment:"Комментарий", profile:"Профиль", project:"Публикация"} as const
const categories = {
  rights:"Права", genre:"Неверный жанр", spam:"Спам", abuse:"Оскорбление",
  manipulation:"Накрутка", fraud:"Мошенничество", other:"Другое",
} as const
const states = {open:"Ожидает рассмотрения", decided:"Рассмотрена", appealed:"Апелляция", reviewed:"Пересмотрена"} as const
const phases = {decision:"Решение", appeal:"Апелляция", review:"Пересмотр"} as const
const outcomes = {
  supported:"Жалоба подтверждена", dismissed:"Жалоба отклонена", uphold:"Решение оставлено в силе",
  overturn:"Решение изменено",
} as const
type Target = keyof typeof targets
type Phase = keyof typeof phases
type Outcome = keyof typeof outcomes
type Report = {
  id: string, target_kind: Target, target: string, category: keyof typeof categories,
  title?: string | null, created_at: string, state: keyof typeof states, decision?: Outcome | null,
  review?: Outcome | null, evidence?: string | null, can_decide: boolean, can_appeal: boolean, can_review: boolean,
}
type Event = {phase: Phase, outcome: Outcome | null, reason: string, created_at: string}
type Detail = Report & {history: Event[], moment?: {body:string,hidden:boolean,position_ms:number|null}}
type Records = {items: Report[], has_more: boolean}

function message(err: unknown) {
  if (err instanceof RequestError && err.code === "report_transition")
    return "Действие недоступно на текущем этапе. Обновите обращение."
  return explain(err)
}

function date(value: string) {return new Date(value).toLocaleString("ru-RU")}

function title(row: Report) {
  return [targets[row.target_kind], row.title, categories[row.category]].filter(Boolean).join(" · ")
}

function targetId(kind: Target, value: string) {
  const hash = value.slice(value.indexOf("#") + 1)
  if (kind === "profile" && hash.startsWith("artist/")) return hash.slice(7)
  if (kind === "track" && hash.startsWith("track/") && hash.includes("/version/")) {
    try {return decodeURIComponent(hash.split("/version/")[1])} catch {return value}
  }
  return value
}

function ReportForm({session, onSaved, initial}: {
  session: Session, onSaved: (id: string) => Promise<void>, initial?: {kind:Target, id:string}
}) {
  const [kind, choose] = useState<Target>(initial?.kind || "track")
  const [error, fail] = useState("")
  const [busy, pending] = useState(false)
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    const get = (name: string) => String(form.get(name) || "").trim()
    pending(true)
    fail("")
    try {
      const {id} = await session.api<{id:string}>("reports", "POST", {
        kind, target:targetId(kind, get("target")), category:get("category"), reason:get("reason"),
      })
      await onSaved(id)
    } catch (err) {fail(message(err))}
    finally {pending(false)}
  }
  return <form className="mz-form" onSubmit={send}>
    <label>Объект<select value={kind} onChange={event => choose(event.target.value as Target)} disabled={busy}>
      {Object.entries(targets).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
    </select></label>
    <label>Причина<select name="category" disabled={busy}>
      {Object.entries(categories).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
    </select></label>
    <label className="mz-wide">{kind === "track" ? "ID версии или ссылка на версию" :
      kind === "profile" ? "ID профиля или ссылка на профиль" :
      kind === "project" ? "ID публикации" : "ID комментария"}
      <input name="target" defaultValue={initial?.id} maxLength={1024} required disabled={busy}/>
    </label>
    <label className="mz-wide">Что произошло<textarea name="reason" minLength={3} maxLength={1500}
      rows={4} required disabled={busy}/></label>
    {error && <p className="mz-wide" role="alert">{error}</p>}
    <button className="primary" disabled={busy}>Подать жалобу</button>
  </form>
}

function ReportDetail({row, session, refresh}: {row: Detail, session: Session, refresh: () => Promise<void>}) {
  const phase: Phase | undefined = row.can_decide ? "decision" : row.can_appeal ? "appeal" :
    row.can_review ? "review" : undefined
  const [error, fail] = useState("")
  const [busy, pending] = useState(false)
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !phase) return
    const form = new FormData(event.currentTarget)
    const reason = String(form.get("reason") || "").trim()
    if (reason.length < 3) return fail("Укажите обоснование.")
    const value = phase === "appeal" ? {reason} : {reason, outcome:form.get("outcome")}
    pending(true)
    fail("")
    try {
      await session.api("reports/" + row.id + "/" + phase, "POST", value)
      await refresh()
    } catch (err) {fail(message(err))}
    finally {pending(false)}
  }
  return <section className="settings">
    <h2>{title(row)}</h2>
    <p>{states[row.state]} · {date(row.created_at)}</p>
    {row.evidence && <p className="zrd-description">{row.evidence}</p>}
    {row.moment && <form className="mz-form" onSubmit={async e=>{
      e.preventDefault()
      if (busy) return
      const reason = String(new FormData(e.currentTarget).get("reason") || "").trim()
      if (!row.moment || reason.length<3) return fail("Укажите причину действия.")
      pending(true)
      fail("")
      try {
        await session.api("moment-reports/"+row.id,"POST",{hidden:!row.moment.hidden,reason})
        await refresh()
      } catch (err) {fail(message(err))} finally {pending(false)}
    }}>
      <p className="mz-wide zrd-description">{row.moment.body}</p>
      <label className="mz-wide">Причина изменения видимости
        <textarea required name="reason" minLength={3} maxLength={1000}/>
      </label>
      <button disabled={busy} className="ghost">{row.moment.hidden?"Восстановить сообщение":"Скрыть сообщение"}</button>
    </form>}
    {row.history.map(record => <article key={record.phase}>
      <strong>{phases[record.phase]}{record.outcome && " · " + outcomes[record.outcome]}</strong>
      <p className="zrd-description">{record.reason}</p>
      <small>{date(record.created_at)}</small>
    </article>)}
    {row.state === "reviewed" && row.review && row.decision && <p role="status">Итог · {
      outcomes[row.review === "uphold" ? row.decision : row.decision === "supported" ? "dismissed" : "supported"]
    }</p>}
    {phase && <form key={phase} className="mz-form" onSubmit={send}>
      {phase !== "appeal" && <label>Решение<select name="outcome" defaultValue="" required disabled={busy}>
        <option value="" disabled>Выберите решение</option>
        {(phase === "decision" ? ["supported","dismissed"] : ["uphold","overturn"]).map(value =>
          <option value={value} key={value}>{outcomes[value as Outcome]}</option>)}
      </select></label>}
      <label className="mz-wide">Обоснование<textarea name="reason" minLength={3} maxLength={1500}
        rows={4} required disabled={busy}/></label>
      <button className="primary" disabled={busy}>{phase === "appeal" ? "Подать апелляцию" : "Сохранить решение"}</button>
    </form>}
    {error && <p role="alert">{error}</p>}
  </section>
}

export function Reports({session, target}: {session: Session, target?: {kind:Target, id:string}}) {
  const staff = ["owner","admin","moderator"].includes(session.me.role)
  const [view, choose] = useState<"mine" | "staff" | "new">(target ? "new" : "mine")
  const [state, filter] = useState("")
  const [page, move] = useState(1)
  const [data, show] = useState<{key:string, rows:Records}>()
  const [current, select] = useState<Detail>()
  const [error, fail] = useState("")
  const [busy, pending] = useState(false)
  const [reload, refreshList] = useState(0)
  const [focus]=useNotice(session,"#reports")
  useEffect(()=>{
    if(!focus)return
    let active=true
    pending(true)
    session.api<Detail>("reports/"+focus.id).then(row=>{if(active)select(row)})
      .catch(err=>{if(active)fail(message(err))}).finally(()=>{if(active)pending(false)})
    return ()=>{active=false}
  },[session.api,focus])
  const query = "reports?" + new URLSearchParams({scope:view, page:String(page), ...(state ? {state} : {})})
  const rows = data?.key === query ? data.rows : undefined
  useEffect(() => {
    if (view === "new") return
    let active = true
    fail("")
    session.api<Records>(query).then(records => {if (active) show({key:query, rows:records})})
      .catch(err => {if (active) fail(message(err))})
    return () => {active = false}
  }, [session.api, view, query, reload])

  async function detail(id: string, overwrite = true) {
    const row = await session.api<Detail>("reports/" + id)
    select(previous => overwrite || previous?.id === id ? row : previous)
    refreshList(n => n + 1)
  }

  async function open(id: string) {
    pending(true)
    fail("")
    try {await detail(id)}
    catch (err) {fail(message(err))}
    finally {pending(false)}
  }

  function navigate(next: "mine" | "staff" | "new") {
    select(undefined)
    choose(next)
    move(1)
    filter("")
    fail("")
  }

  return <main className="shell tr-page">
    <a className="tr-back" href="#music">К профилю</a>
    <h1>Жалобы и апелляции</h1>
    <nav className="mz-actions" aria-label="Обращения">
      <button className="ghost" disabled={busy} aria-pressed={view === "mine"} onClick={() => navigate("mine")}>
        Мои обращения</button>
      {staff && <button className="ghost" disabled={busy} aria-pressed={view === "staff"}
        onClick={() => navigate("staff")}>Рассмотрение</button>}
      <button className="ghost" disabled={busy} aria-pressed={view === "new"} onClick={() => navigate("new")}>
        Новая жалоба</button>
    </nav>
    {error && <p role="alert">{error}</p>}
    {current ? <ReportDetail key={current.id} session={session} row={current}
      refresh={() => detail(current.id, false)}/>
      : view === "new" ? <ReportForm initial={target} session={session} onSaved={detail}/>
      : <section className="settings">
        <label className="field">Состояние<select value={state} onChange={event => {filter(event.target.value); move(1)}}>
          <option value="">Все</option>{Object.entries(states).map(([id,label]) => <option value={id} key={id}>
            {label}</option>)}
        </select></label>
        {!rows && !error && <p role="status">Загружаем обращения…</p>}
        {rows?.items.length === 0 && <p>Пока обращений нет.</p>}
        {rows?.items.map(row => <article key={row.id}><button className="ghost" disabled={busy}
          onClick={() => void open(row.id)}>{title(row)} · {states[row.state]}</button></article>)}
        {rows && (page > 1 || rows.has_more) && <div className="mz-actions">
          <button className="ghost" disabled={page === 1} onClick={() => move(page - 1)}>Назад</button>
          <button className="ghost" disabled={!rows.has_more || page >= 500} onClick={() => move(page + 1)}>Дальше</button>
        </div>}
      </section>}
  </main>
}
