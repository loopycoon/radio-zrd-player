import { useEffect, useRef, useState } from "react"
import { ArrowLeft, RefreshCw } from "lucide-react"
import { explain, type Session } from "./api"
import "./tracks.css"

const stages = {
  draft: "Черновики", processing: "Обработка", uncertain: "Доставка не подтверждена",
  pending: "На модерации", approved: "Одобрено", rejected: "Отклонено"
}
const modules = {
  media: "Медиа", moderation: "Уточнения модерации", artist_profiles: "Карточки артистов",
  notifications: "Уведомления", community: "Сообщество", label: "Отбор для лейбла",
  forum: "Очередь форума"
}
const moduleLabels = {available: "Данные доступны", schema_unavailable: "Хранилище недоступно", disabled: "Выключено"}
const serviceLabels = {
  scheduler: "Планировщик", redis: "Redis", icecast: "Icecast", liquidsoap: "Liquidsoap", telegram: "Telegram"
}
const statuses = {
  checks_passed: "Проверка пройдена", checked_by_scheduler: "Подтверждён планировщиком",
  tcp_reachable: "TCP-соединение установлено", unreachable: "Связь не установлена",
  check_failed: "Проверка вернула отказ", not_checked: "Не проверялось"
}
const date = new Intl.DateTimeFormat("ru", {dateStyle: "medium", timeStyle: "short"})
const number = new Intl.NumberFormat("ru")
const mb = (value: number) => number.format(Math.round(value / 10_000) / 100) + " МБ"

type Snapshot = {
  observed_at: string, accounts: {accounts: number, accounts_24h: number},
  uploads: Record<keyof typeof stages, number>, awaiting_clarification: number | null,
  approved_unplayed: number, forum_pending: number | null,
  airings_24h: {starts: number, distinct_versions: number},
  last_main_airing: {started_at: string, current_window: boolean | null} | null,
  modules: Record<keyof typeof modules, keyof typeof moduleLabels>, postgresql: "reachable",
  owner_view?: {
    configuration: number,
    cache: {
      image_entries: number, image_bytes: number,
      temporary_media: {files: number, bytes: number, limit_bytes: number, ttl_seconds: number} | null
    } | null,
    volume: {scope: "api_preview_cache", total_bytes: number, free_bytes: number} | null
  }
}
type Services = Record<keyof typeof serviceLabels, keyof typeof statuses> & {observed_at: string}

function OwnerDetails({details: {configuration, cache, volume}}: {
  details: NonNullable<Snapshot["owner_view"]>
}) {
  return <section className="tr-panel">
    <h2>Настройки и кэш приложения</h2>
    <dl>
      <dt>Ревизия настроек</dt><dd>{configuration}</dd>
      {cache && <>
        <dt>Изображения в памяти этого экземпляра</dt>
        <dd>{number.format(cache.image_entries)} · {mb(cache.image_bytes)}</dd>
        {cache.temporary_media && <>
          <dt>Временный кэш предпросмотра</dt>
          <dd>{number.format(cache.temporary_media.files)} файлов · {mb(cache.temporary_media.bytes)} /
            {" "}{mb(cache.temporary_media.limit_bytes)}</dd>
          <dt>Срок очистки неиспользуемого кэша</dt><dd>{cache.temporary_media.ttl_seconds} с</dd>
        </>}
      </>}
      {volume && <>
        <dt>Свободное место в файловой системе кэша приложения</dt>
        <dd>{mb(volume.free_bytes)} из {mb(volume.total_bytes)}</dd>
      </>}
    </dl>
  </section>
}

export function Insights({session}: {session: Session}) {
  const allowed = session.me.role === "owner" || session.me.role === "admin"
  const [snapshot, store] = useState<{session: Session, value: Snapshot}>()
  const [services, save] = useState<{session: Session, value: Services}>()
  const [version, reload] = useState(0)
  const [error, fail] = useState("")
  const [checking, wait] = useState(false)
  const running = useRef(false)
  const summary = snapshot?.session === session ? snapshot.value : undefined
  const state = services?.session === session ? services.value : undefined

  useEffect(() => {
    if (!allowed) return
    let active = true
    fail("")
    session.api<Snapshot>("admin/insights").then(value => {
      if (active) store({session, value})
    }).catch(error => {if (active) fail(explain(error))})
    return () => {active = false}
  }, [session, allowed, version])

  async function check() {
    if (running.current || !allowed) return
    running.current = true
    wait(true)
    fail("")
    try { save({session, value: await session.api<Services>("admin/insights/services")}) }
    catch (error) {fail(explain(error))}
    finally {running.current = false; wait(false)}
  }

  return <main className="shell tr-page">
    <a className="tr-back" href="#"><ArrowLeft size={17}/>На главную</a>
    <h1>Статистика и состояние</h1>
    {!allowed ? <p role="alert">Недостаточно прав для просмотра статистики.</p> : <>
      <div className="row tr-moderation">
        <a className="primary" href="#stats/global">Графики и аналитика</a>
        <button className="ghost" onClick={() => reload(value => value + 1)}>
          <RefreshCw size={17}/>Обновить статистику
        </button>
        <button className="ghost" disabled={checking} onClick={() => void check()}>
          {checking ? "Проверяем…" : "Проверить сервисы"}
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!summary && !error && <p role="status">Загружаем статистику…</p>}
      {summary && <>
        <p>Данные на <time dateTime={summary.observed_at}>{date.format(new Date(summary.observed_at))}</time></p>
        <section className="tr-panel">
          <h2>Участники и эфир</h2>
          <dl>
            <dt>Зарегистрировано аккаунтов</dt><dd>{number.format(summary.accounts.accounts)}</dd>
            <dt>Новых аккаунтов за 24 часа</dt><dd>{number.format(summary.accounts.accounts_24h)}</dd>
            <dt>Подтверждённых стартов треков за 24 часа</dt><dd>{number.format(summary.airings_24h.starts)}</dd>
            <dt>Разных версий треков за 24 часа</dt><dd>{number.format(summary.airings_24h.distinct_versions)}</dd>
            <dt>Последний зарегистрированный старт основной станции</dt>
            <dd>{summary.last_main_airing
              ? date.format(new Date(summary.last_main_airing.started_at)) : "Пока нет записей"}</dd>
            {typeof summary.last_main_airing?.current_window === "boolean" && <>
              <dt>Расчётное окно последнего эфира</dt>
              <dd>{summary.last_main_airing.current_window ? "Открыто" : "Завершилось"}</dd>
            </>}
          </dl>
        </section>
        <section className="tr-panel">
          <h2>Загрузки и очереди</h2>
          <dl>
            {(Object.keys(stages) as Array<keyof typeof stages>).map(key => <div key={key}>
              <dt>{stages[key]}</dt><dd>{number.format(summary.uploads[key])}</dd>
            </div>)}
            {summary.awaiting_clarification !== null && <>
              <dt>Из треков на модерации ожидают уточнений</dt>
              <dd>{number.format(summary.awaiting_clarification)}</dd>
            </>}
            <dt>Допущено к эфиру и ещё не звучало</dt><dd>{number.format(summary.approved_unplayed)}</dd>
            {summary.forum_pending !== null && <>
              <dt>Записей в локальной очереди форума</dt><dd>{number.format(summary.forum_pending)}</dd>
            </>}
          </dl>
        </section>
        <section className="tr-panel">
          <h2>Доступность модулей</h2>
          <dl>
            {(Object.keys(modules) as Array<keyof typeof modules>).map(key => <div key={key}>
              <dt>{modules[key]}</dt><dd>{moduleLabels[summary.modules[key]]}</dd>
            </div>)}
          </dl>
        </section>
        {summary.owner_view && session.me.role === "owner" && <OwnerDetails details={summary.owner_view}/>}
      </>}
      {state && <section className="tr-panel">
        <h2>Внутренние проверки</h2>
        <p>Проверено <time dateTime={state.observed_at}>{date.format(new Date(state.observed_at))}</time></p>
        <dl>
          {summary?.postgresql === "reachable" && <><dt>PostgreSQL</dt><dd>Запрос выполнен</dd></>}
          {(Object.keys(serviceLabels) as Array<keyof typeof serviceLabels>).map(key => <div key={key}>
            <dt>{serviceLabels[key]}</dt><dd>{statuses[state[key]]}</dd>
          </div>)}
        </dl>
      </section>}
    </>}
  </main>
}
