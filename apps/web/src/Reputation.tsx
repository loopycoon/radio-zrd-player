import { useEffect, useState, type FormEvent } from "react"
import { ConfirmAction } from "./ConfirmAction"
import { RequestError, type Session, explain } from "./api"
import { focusNotice } from "./noticeFocus"

const reasons = {
  useful_review_by_author: "Автор отметил отзыв полезным",
  useful_review_by_moderator: "Отзыв подтвердил модератор",
  confirmed_collaboration: "Подтверждена коллаборация",
  confirmed_project_support: "Подтверждена помощь проекту",
} as const
type Reason = keyof typeof reasons
type Event = {correction?:Adjustment|null, id: string, kind: Reason, points: number, created_at: string}
type Review = {
  id: string, title?: string | null, track_id?: string | null, version_id: string, airing_id: string,
  comment: string, created_at: string, corrected?:boolean, marked: boolean, points: number, dislike: boolean,
}
type Contribution = {
  post_id: string, participant_id: string, kind: Reason, title: string, body: string,
  name?: string | null, corrected?:boolean, marked: boolean,
}
type Specialty = {role:string,works:number,reviews:number,points:number}
type Project = {id:string,title:string,finished_at:string,role:string,contribution:string,
  points:number,reviews:{role:string,body:string}[]}
type Records<T> = {items: T[], has_more: boolean, total?: number, can_correct?:boolean, specialties?:Specialty[]}
type View = "mine" | "reviews" | "contributions" | "specialties"
type Scope = "author" | "moderator"
type Evidence = "work" | "materials" | "consultation" | "completed"
const initialFilters = {period:"all", dislike:"", useful:""}

function message(err: unknown) {
  if (err instanceof RequestError && err.code === "reputation_unconfirmed") return "Сначала подтвердите вклад в публикации."
  return explain(err)
}

function date(value: string) {return new Date(value).toLocaleString("ru-RU")}

function ContributionCard({row, confirm, busy}: {
  row: Contribution, confirm: (row: Contribution, evidence: Evidence) => void, busy: boolean
}) {
  const [evidence, choose] = useState<Evidence | "">(row.kind === "confirmed_collaboration" ? "completed" : "")
  return <article>
    <strong>{row.title} · {row.name || "Участник"}</strong>
    <p className="zrd-description">{row.body}</p>
    {row.corrected ? <p>Начисление отменено</p> : row.marked ? <p>Вклад подтверждён</p> : <>
      {row.kind === "confirmed_project_support" && <label className="field">
        Что выполнено<select value={evidence} onChange={event => choose(event.target.value as Evidence | "")}>
          <option value="">Выберите вклад</option>
          <option value="work">Работа для проекта</option>
          <option value="materials">Передача материалов</option>
          <option value="consultation">Консультация</option>
        </select>
      </label>}
      <button className="ghost" disabled={busy || !evidence} onClick={() => {
        if (evidence) confirm(row, evidence)
      }}>Подтвердить вклад</button>
    </>}
  </article>
}

const corrections = {
  mistake:"Ошибка при подтверждении", unconfirmed:"Вклад не подтвердился", duplicate:"Повторное начисление"
} as const
type Adjustment = keyof typeof corrections
type Award = {ids:string[], kind:Reason, name:string|null, title:string|null, total:number, created_at:string}

function CorrectAwards({session,close}:{session:Session,close:()=>void}) {
  const [page,move] = useState(1)
  const [records,load] = useState<Records<Award>>()
  const [error,fail] = useState("")
  const [row,choose] = useState<Award>()
  const [code,reason] = useState<Adjustment|"">("")
  const [reload,refresh] = useState(0)
  const [notice,announce] = useState("")
  useEffect(() => {
    let active = true
    load(undefined)
    fail("")
    session.api<Records<Award>>("reputation/awards?page="+page)
      .then(data => { if (active) load(data) })
      .catch(e => { if (active) fail(explain(e)) })
    return () => {active = false}
  }, [page,session.api,reload])
  async function submit() {
    if (!row || !code) throw new Error("Укажите основание")
    await session.api("reputation/corrections","POST",{
      ids:row.ids, total:row.total, reason:code, confirm:true
    })
    choose(undefined)
    announce("Корректировка сохранена в журнале. Изменение баланса −"+row.total+".")
    refresh(x => x+1)
  }
  return <section className="settings">
    <button className="ghost" onClick={close}>К моим баллам</button>
    <h2>Проверить начисления</h2>
    <p>Проверьте номер начисления у участника. Для одного отзыва все отметки учитываются вместе.</p>
    {notice && <p role="status">{notice}</p>}
    {error ? <p role="alert">{error}<button className="ghost" onClick={() => refresh(n=>n+1)}>Повторить</button></p>
      : !records ? <p role="status">Загружаем начисления…</p>
      : records.items.length === 0 && <p>Открытых начислений нет.</p>}
    {records?.items.map(item => <article key={item.ids.join("/")}>
      <strong>{item.name || "Участник"} · +{item.total}</strong>
      <p>{item.ids.length === 2 ? "Две отметки полезности отзыва" : reasons[item.kind]}</p>
      {item.title && <p>{item.title}</p>}
      <p>{date(item.created_at)}</p>
      {item.ids.map(id=><small key={id} style={{display:"block",overflowWrap:"anywhere"}}>{id}</small>)}
      <button className="ghost" onClick={() => {reason(""); choose(item)}}>Исправить начисление</button>
    </article>)}
    {records && (page>1 || records.has_more) && <div className="mz-actions">
      <button className="ghost" disabled={page===1} onClick={() => move(page-1)}>Назад</button>
      <button className="ghost" disabled={!records.has_more || page>=500} onClick={() => move(page+1)}>Дальше</button>
    </div>}
    {row && <ConfirmAction heading="ИСПРАВЛЕНИЕ НАЧИСЛЕНИЯ" title={"Отменить "+row.total+" баллов?"}
      requireReason={false} canSubmit={!!code} cancel={() => choose(undefined)} submit={submit}>
      <p>{row.name || "Участник"} · {date(row.created_at)}</p>
      <p>В журнал добавится запись на −{row.total}. Повторное начисление за это событие будет заблокировано.</p>
      <label className="field">Основание<select required value={code}
        onChange={event => reason(event.target.value as Adjustment|"")}>
        <option value="">Выберите основание</option>
        {Object.entries(corrections).map(([k,label]) => <option key={k} value={k}>{label}</option>)}
      </select></label>
    </ConfirmAction>}
  </section>
}

function ProfessionalHistory({session,rows}:{session:Session,rows:Records<Project>}){
  return <>
    <h2>Репутация по специальностям</h2>
    {!rows.specialties?.length ? <p>Здесь появятся проекты, когда все участники подтвердят результат.</p> : <>
      <p>Работы сгруппированы по вашей роли в проекте. Баллы за подтверждённый вклад уже входят в общий баланс.</p>
      {rows.specialties.map(row=><article key={row.role}>
        <strong>{row.role}</strong>
        <p>Проектов · {row.works}　Отзывов · {row.reviews}</p>
        <small>Баллы за вклад · {row.points}</small>
      </article>)}
      <h2>Оценки совместной работы</h2>
      <p>Здесь видны только отзывы, которые участники написали вам.</p>
      {rows.items.map(work=><article key={work.id}>
        <strong>{work.title}</strong>
        <p>{work.role} · <time dateTime={work.finished_at}>{date(work.finished_at)}</time></p>
        <p className="zrd-description">{work.contribution}</p>
        <small>{work.points>0?"За вклад +"+work.points:"Работа подтверждена без начисления баллов"}</small>
        {!work.reviews.length&&<p>Отзывов пока нет.</p>}
        {work.reviews.map((note,index)=><div key={index}>
          <p><strong>{note.role}</strong></p><p className="zrd-description">{note.body}</p>
        </div>)}
        <a href="#projects" className="tr-link" onClick={event=>{
          if(!event.metaKey&&!event.ctrlKey&&!event.shiftKey)
            focusNotice(session,{kind:"project_review",href:"#projects",focus:work.id})
        }}>Открыть проект</a>
      </article>)}
    </>}
  </>
}

export function Reputation({session}: {session: Session}) {
  const [correcting,correct] = useState(false)
  const [view, open] = useState<View>("mine")
  const [scope, chooseScope] = useState<Scope>("author")
  const [filters, filter] = useState(initialFilters)
  const [page, move] = useState(1)
  const [loaded, show] = useState<{session:Session,endpoint: string, records: Records<Event | Review | Contribution | Project>}>()
  const [error, fail] = useState("")
  const [busy, pending] = useState(false)
  const [reload, refresh] = useState(0)
  const [confirmation, confirm] = useState<{row: Contribution, evidence: Evidence}>()
  const staff = ["owner", "admin", "moderator"].includes(session.me.role)
  const query = new URLSearchParams({page:String(page)})
  if (view === "reviews") {
    query.set("scope", scope)
    Object.entries(filters).forEach(([name, value]) => {if (value) query.set(name, value)})
  }
  const endpoint = "reputation" + (view === "mine" ? "" : "/" + view) + "?" + query
  const data = loaded?.session===session && loaded.endpoint === endpoint ? loaded.records : undefined
  useEffect(() => {
    let active = true
    fail("")
    show(undefined)
    session.api<Records<Event | Review | Contribution | Project>>(endpoint)
      .then(records => {if (active) show({session,endpoint, records})})
      .catch(err => {if (active) fail(message(err))})
    return () => {active = false}
  }, [session, endpoint, reload])

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    filter({period:String(form.get("period")), dislike:form.has("dislike") ? "true" : "",
      useful:String(form.get("useful") || "")})
    move(1)
  }

  function select(next: View) {
    if (view === next || busy) return
    open(next)
    move(1)
  }

  async function mark(row: Review) {
    if (busy) return
    pending(true)
    fail("")
    try {
      await session.api("reputation/reviews/" + row.id + "/useful", "PUT", {scope, airing_id:row.airing_id})
      refresh(n => n + 1)
    } catch (err) {fail(message(err))}
    finally {pending(false)}
  }

  async function accept() {
    if (!confirmation) return
    const {row, evidence} = confirmation
    await session.api("reputation/contributions/" + row.post_id + "/" + row.participant_id, "PUT", {evidence})
    confirm(undefined)
    refresh(n => n + 1)
  }

  if (correcting && view === "mine" && data?.can_correct && session.me.role === "owner") {
    return <main className="shell tr-page"><CorrectAwards session={session}
      close={() => {correct(false); refresh(n=>n+1)}}/></main>
  }
  return <main className="shell tr-page">
    <a className="tr-back" href="#cabinet">К профилю</a>
    <h1>Репутация</h1>
    <nav className="mz-actions" aria-label="Репутация">
      <button className="ghost" aria-pressed={view === "mine"} onClick={() => select("mine")}>Мои баллы</button>
      <button className="ghost" aria-pressed={view === "specialties"} onClick={() => select("specialties")}>Специальности</button>
      <button className="ghost" aria-pressed={view === "reviews"} onClick={() => select("reviews")}>Отзывы</button>
      <button className="ghost" aria-pressed={view === "contributions"} onClick={() => select("contributions")}>Вклад</button>
    </nav>
    {view === "reviews" && <form className="mz-form" onSubmit={apply}>
      {staff && <label>Отзывы<select value={scope} disabled={busy} onChange={event => {
        chooseScope(event.target.value as Scope); move(1)
      }}><option value="author">О моих треках</option><option value="moderator">Для модерации</option></select></label>}
      <label>Период<select name="period" defaultValue={filters.period}>
        <option value="all">Всё время</option><option value="day">Сутки</option>
        <option value="week">Неделя</option><option value="month">Месяц</option>
      </select></label>
      <label>Полезность<select name="useful" defaultValue={filters.useful}>
        <option value="">Все отзывы</option><option value="true">Отмеченные</option>
        <option value="false">Без отметки</option>
      </select></label>
      <label className="mz-switch"><input name="dislike" type="checkbox" defaultChecked={!!filters.dislike}/>
        Только с дизлайком</label>
      <button className="ghost" disabled={busy}>Применить фильтры</button>
    </form>}
    {view === "contributions" && <p>Подтверждайте выполненную работу, передачу материалов и консультации.
      Лайки, подписки и репосты баллов не дают.</p>}
    {error && <p role="alert">{error} <button className="ghost" onClick={()=>refresh(n=>n+1)}>Повторить</button></p>}
    {!data && !error && <p role="status">Загружаем данные…</p>}
    {data && <section className="settings">
      {view === "mine" && <h2>{data.total ?? 0} баллов</h2>}
      {view === "mine" && data.can_correct && session.me.role === "owner" &&
        <button className="ghost" onClick={() => correct(true)}>Проверить начисления</button>}
      {view==="specialties"&&<ProfessionalHistory session={session} rows={data as Records<Project>}/>}
      {view!=="specialties"&&!data.items.length && <p>Пока записей нет.</p>}
      {view === "mine" && (data.items as Event[]).map(row => <article key={row.id}>
        <strong>{row.correction ? "Корректировка · " + corrections[row.correction] : reasons[row.kind]}
          {" · "}{row.points > 0 ? "+" : ""}{row.points}</strong><p>{date(row.created_at)}</p>
        <small style={{overflowWrap:"anywhere"}}>№ {row.id}</small>
      </article>)}
      {view === "reviews" && (data.items as Review[]).map(row => <article key={row.id}>
        <strong>{row.track_id ? <a href={"#track/" + row.track_id + "/version/" + encodeURIComponent(row.version_id)}>
          {row.title || "Композиция"}</a> : row.title || "Композиция"}</strong>
        <p className="zrd-description">{row.comment}</p>
        <p>{date(row.created_at)}{row.dislike ? " · Дизлайк" : ""}</p>
        {row.corrected ? <p>Начисление отменено</p> : row.marked ? <p>Отзыв отмечен{row.points ? " · +" + row.points : ""}</p> :
          <button className="ghost" disabled={busy} onClick={() => void mark(row)}>Отметить полезным</button>}
      </article>)}
      {view === "contributions" && (data.items as Contribution[]).map(row =>
        <ContributionCard key={row.post_id + row.participant_id} row={row} busy={busy}
          confirm={(target, evidence) => confirm({row:target, evidence})}/>)}
      {(page > 1 || data.has_more) && <div className="mz-actions">
        <button className="ghost" disabled={busy || page === 1} onClick={() => move(page - 1)}>Назад</button>
        <button className="ghost" disabled={busy || !data.has_more || page >= 500}
          onClick={() => move(page + 1)}>Дальше</button>
      </div>}
    </section>}
    {confirmation && <ConfirmAction heading="ПОДТВЕРЖДЕНИЕ ВКЛАДА" title={confirmation.row.title}
      requireReason={false} cancel={() => confirm(undefined)} submit={accept}>
      <p>Подтвердить фактический вклад участника и начислить баллы по действующим правилам?</p>
    </ConfirmAction>}
  </main>
}
