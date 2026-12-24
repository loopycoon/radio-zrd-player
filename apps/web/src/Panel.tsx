import { useEffect, useState } from "react"
import { Bell, ChevronRight, History, Image, ListChecks, Radio, RotateCcw, Shield, SlidersHorizontal, Star, Trophy, Upload, UserCheck, Users } from "lucide-react"
import { type Config, type Revision, type Session, type Value, type Values, explain } from "./api"
import { ConfirmAction } from "./ConfirmAction"
import { Staff, Audit } from "./Staff"
import { Testers } from "./Testers"

const sections = [
  ["radio", "Эфир", Radio],
  ["uploads", "Загрузки", Upload],
  ["images", "Изображения", Image],
  ["community", "Сообщество", Users],
  ["moderation", "Модерация", Shield],
  ["ratings", "Рейтинги", Trophy],
  ["reputation", "Репутация", Star],
  ["notifications", "Уведомления", Bell],
  ["feature_flags", "Модули", SlidersHorizontal],
  ["membership", "Подписки", Users],
] as const
const modes: Record<string, string> = { hybrid: "Гибридный", manual: "Ручной", auto: "Автоматический" }
const prefix = "radio.rotation_weights_percent."
const endpoint = "admin/config"
const display = (v: Value) => typeof v === "boolean" ? (v ? "Да" : "Нет") : modes[v] ?? String(v)

type Changes = Revision["diff"]
function changes(values: Values, draft: Values) {
  const diff: Changes = {}
  for (const [k,v] of Object.entries(draft)) if (values[k] !== v) diff[k] = [values[k],v]
  return diff
}

export function rollbackPreview(config: Config, records: Revision[], revision: number) {
  const result = {...config.values}
  let expected = config.revision
  for (const row of records) {
    if (row.revision !== expected--) throw new Error("Missing revision")
    if (row.revision === revision) return changes(config.values, result)
    for (const [k, [old]] of Object.entries(row.diff)) result[k] = old
  }
  throw new Error("Missing revision")
}

function Diff({diff, config}: {diff: Changes, config: Config}) {
  return <dl>{Object.entries(diff).map(([k,[old,value]]) => <div key={k}>
    <dt>{config.labels[k] ?? k}</dt><dd>{display(old)} → <strong>{display(value)}</strong></dd>
  </div>)}</dl>
}

function Editor({config, refresh, session, notice}: {
  config: Config, refresh: (message?: string) => void, session: Session, notice: string
}) {
  const [section, select] = useState("radio")
  const [draft, setDraft] = useState(config.values)
  const [records, showRecords] = useState<Revision[]>()
  const [error, fail] = useState("")
  const [modal, confirm] = useState<{diff: Changes, revision?: number}>()
  const [loading, pending] = useState(false)
  const weights = Object.keys(config.labels).filter(k => k.startsWith(prefix))
  const total = weights.reduce((sum,k) => sum + Number(draft[k]), 0)
  const diff = changes(config.values, draft)
  const changed = Object.keys(diff)
  const valid = (!weights.length || total === 100) &&
    !weights.some(k => Number(draft[k]) < 0 || !Number.isInteger(draft[k])) &&
    !changed.some(k => (draft[k] === "" && !k.startsWith("membership.invite_urls.")) || Number.isNaN(draft[k]))

  function field(key: string) {
    const value = draft[key]
    const update = (newValue: Value) => setDraft({...draft, [key]: newValue})
    return <label key={key} className={"field" + (key in diff ? " modified" : "")}>
      <span>{config.labels[key]}</span>
      {typeof value === "boolean" ? <input type="checkbox" role="switch" checked={value}
        onChange={e => update(e.target.checked)}/>
      : key.startsWith("membership.invite_urls.") ? <input type="url" maxLength={256} value={value}
        autoComplete="off" spellCheck={false} placeholder="https://t.me/…" onChange={e => update(e.target.value)}/>
      : key.endsWith(".time_zone") ? <select value={value} onChange={e => update(e.target.value)}>
        {Object.entries(config.time_zones ?? {[String(value)]:String(value)}).map(([id,name]) =>
          <option value={id} key={id}>{name}</option>)}
      </select>
      : key === "moderation.mode" ? <select value={value} onChange={e => update(e.target.value)}>
        {Object.entries(modes).map(([id,name]) => <option value={id} key={id}>{name}</option>)}
      </select>
      : <input type="number" step={key === "ratings.wilson_z" ? "any" : "1"} value={value}
        onChange={e => update(e.target.value === "" ? "" : e.target.valueAsNumber)}/>}
    </label>
  }

  async function history() {
    pending(true)
    fail("")
    select("history")
    try {
      const {items} = await session.api<{items: Revision[]}>(endpoint + "/history")
      showRecords(items.sort((a,b) => b.revision-a.revision))
      select("history")
    } catch (err) { fail(explain(err)) }
    finally { pending(false) }
  }
  async function save(reason: string) {
    const base = {expected_revision: config.revision, reason}
    if (modal?.revision) {
      await session.api(endpoint + "/rollback", "POST", {...base, revision: modal.revision})
    } else {
      const patch = Object.fromEntries(changed.map(k => [k, draft[k]]))
      await session.api(endpoint, "PATCH", {...base, patch})
    }
    refresh("Изменения сохранены")
  }

  let offset = 0
  return <main className="shell dashboard">
    <div className="row heading">
      <h1>Панель владельца</h1>
      <button className="ghost" disabled={loading} onClick={history}>
        <History size={18}/>{loading ? "Загрузка…" : "История"}
      </button>
    </div>
    <div className="layout">
      <nav aria-label="Параметры">
        {session.me.role === "owner" && <button aria-pressed={section === "testers"} onClick={() => select("testers")}>
          <UserCheck size={19}/>Тестировщики</button>}
        {sections.map(([key,label,Icon]) => <button key={key} aria-pressed={section === key}
          onClick={() => {select(key); fail("")}}>
          <Icon size={19}/>{label}
          {changed.some(k => k.startsWith(key+".")) && <i aria-label="Изменено"/>}
        </button>)}
        <button aria-pressed={section === "staff"} onClick={() => select("staff")}>
          <Users size={19}/>Роли и права</button>
        <button aria-pressed={section === "audit"} onClick={() => select("audit")}>
          <ListChecks size={19}/>Журнал действий</button>
      </nav>
      {section === "testers" && session.me.role === "owner" ? <Testers session={session}/>
      : section === "staff" ? <Staff session={session}/>
      : section === "audit" ? <Audit session={session} labels={config.labels}/>
      : <div className="settings">
        <div className="row">
          <h2>{sections.find(s => s[0] === section)?.[1] ?? "История версий"}</h2>
          <span className="version">Версия {config.revision}</span>
        </div>
        {error && <p role="alert">{error}</p>}
        {notice && !changed.length && <p role="status">{notice}</p>}
        {section === "history" ? <>
          {changed.length > 0 && <p>Перед откатом сохраните или сбросьте текущие изменения.</p>}
          {!records?.length && !error && !loading && <p>Пока нет записей.</p>}
          {records?.map(row => <article key={row.revision}>
            <div className="row"><b>Версия {row.revision}</b>
              <em>{new Date(row.created_at).toLocaleString("ru-RU")}</em></div>
            <p>{row.change_reason}</p>
            <Diff diff={row.diff} config={config}/>
            {row.revision < config.revision && <button className="ghost" disabled={!!changed.length} onClick={() => {
              try {
                const diff = rollbackPreview(config, records, row.revision)
                if (!Object.keys(diff).length) {fail("Настройки совпадают с текущими."); return}
                confirm({revision: row.revision, diff})
              } catch { fail("История изменилась. Обновите настройки.") }
            }}><RotateCcw size={16}/>Вернуть версию {row.revision}</button>}
          </article>)}
        </> : <>
          {section === "community" && <p>Лимиты действуют для каждого участника отдельно.
            Уменьшение лимита не удаляет уже созданные публикации или подписки.</p>}
          {section === "images" && <p>Лимиты применяются к новым загрузкам и созданию миниатюр.
            Размер миниатюры должен укладываться в лимиты основного изображения.</p>}
          {section === "membership" && <p>Для открытой беты действует отдельная привязка канала подписки.
            Эти два поля сообществ относятся к полной конфигурации запуска.
            Подписка на канал в бете сохраняется при возврате версии настроек.
            Бот должен быть администратором каждого проверяемого сообщества.
            При смене ID заново укажите ссылку, иначе она очистится.
            Ссылки сохраняются после сверки с Telegram. Если бот не видит закрытое приглашение,
            подтвердить его не получится. В причину изменения ссылки не вставляйте.</p>}
          {section === "radio" && weights.length > 0 && <section className="rotation">
            <div className="row"><b>Доли ротации</b>
              <strong className={total === 100 ? "" : "invalid"}>{total}%</strong></div>
            <svg width="100%" height="12" viewBox="0 0 100 1" preserveAspectRatio="none" aria-hidden="true">
              {weights.map((k,i) => {
                const width = Math.max(0,Number(draft[k]))
                offset += width
                return <rect key={k} x={offset-width} width={width} height="1" className={"bar"+i}/>
              })}
            </svg>
            {total !== 100 && <p role="alert">Сумма долей должна быть равна 100%.</p>}
            <div className="weights">{weights.map(field)}</div>
          </section>}
          {Object.keys(config.labels).filter(k => k.startsWith(section+".") && !weights.includes(k)).map(field)}
        </>}
        <div className="row controls">
          <button className="ghost" onClick={() => refresh()}>Обновить</button>
          {!!changed.length && <button className="ghost" onClick={() => setDraft(config.values)}>Сбросить</button>}
          <button className="primary" disabled={!valid || !changed.length}
            onClick={() => confirm({diff})}>Проверить{changed.length ? " ("+changed.length+")" : ""}<ChevronRight size={18}/></button>
        </div>
      </div>}
    </div>
    {modal && <ConfirmAction heading={"ВЕРСИЯ " + config.revision}
      title={modal.revision ? "Вернуть версию " + modal.revision : "Проверьте изменения"}
      cancel={() => confirm(undefined)} submit={save}>
      <Diff diff={modal.diff} config={config}/>
      <p>После подтверждения появится новая версия настроек.</p>
    </ConfirmAction>}
  </main>
}

export function Panel({session}: {session: Session}) {
  const [config, load] = useState<Config>()
  const [error, fail] = useState("")
  const [notice, notify] = useState("")
  function refresh(message = "") {
    load(undefined)
    fail("")
    notify(message)
    session.api<Config>(endpoint).then(load).catch(err => fail(explain(err)))
  }
  useEffect(refresh, [])
  return config ? <Editor config={config} session={session} notice={notice} refresh={refresh}/>
    : <main className="notice">{error ? <><p role="alert">{error}</p>
      <button className="ghost" onClick={() => refresh()}>Повторить запрос</button></>
      : <p role="status">Загружаем настройки…</p>}</main>
}
