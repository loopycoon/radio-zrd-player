import { useEffect, useRef, useState } from "react"
import { explain, RequestError, type Session } from "./api"
import type { Dictionary } from "./TrackDetails"

type Case = {
  id: string
  title: string
  version_no: number
  kind: "originals" | "complaint"
  reason: string
  created_at: string
}

type ModeratedTrack = {
  upload_id: string
  status: "pending" | "approved" | "rejected"
  track_version_id?: string
  broadcast_allowed?: boolean
  rights_music?: boolean
  rights_radio?: boolean
}

function staff(session: Session) {
  return session.me.role === "owner" || session.me.role === "admin"
}

function labels(raw: string) {
  const items = raw.split(/\r?\n/).map(line => line.trim()).filter(Boolean)
  const keys = new Set(items.map(item => item.toLowerCase()))
  if (!items.length || items.length > 200 || items.some(item => item.length > 80) ||
      keys.size !== items.length) return
  return items
}

function DictionaryEditor({session, initial}: {session: Session, initial: Dictionary}) {
  const [revision, version] = useState(initial.revision)
  const [genres, editGenres] = useState(initial.genres.join("\n"))
  const [styles, editStyles] = useState(initial.styles.join("\n"))
  const [busy, wait] = useState(false)
  const [error, fail] = useState("")
  const [notice, notify] = useState("")
  const posting = useRef(false)
  const genreLabels = labels(genres)
  const styleLabels = labels(styles)

  async function save() {
    if (posting.current || !genreLabels || !styleLabels) return
    const body = {revision, genres:genreLabels, styles:styleLabels}
    fail("")
    notify("")
    if (new TextEncoder().encode(JSON.stringify(body)).length > 32_768) {
      fail("Справочник слишком велик. Сократите названия или количество строк.")
      return
    }
    posting.current = true
    wait(true)
    try {
      const saved = await session.api<Dictionary>("studio/dictionary", "PUT", body)
      version(saved.revision)
      editGenres(saved.genres.join("\n"))
      editStyles(saved.styles.join("\n"))
      notify("Справочник сохранён.")
    } catch (error) {
      fail(explain(error))
    } finally {
      posting.current = false
      wait(false)
    }
  }

  return <form onSubmit={event => {event.preventDefault(); void save()}}>
    <p>По одному уникальному названию в строке, до 200 строк в каждом списке.</p>
    <label>Жанры<textarea rows={5} value={genres} disabled={busy} maxLength={16_200}
      onChange={event => editGenres(event.target.value)} /></label>
    <label>Стили<textarea rows={5} value={styles} disabled={busy} maxLength={16_200}
      onChange={event => editStyles(event.target.value)} /></label>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <button className="ghost" type="submit" disabled={busy || !genreLabels || !styleLabels}>
      {busy ? "Сохраняем…" : "Сохранить справочник"}
    </button>
  </form>
}

export function StudioAdmin({session}: {session: Session}) {
  const [dictionary, select] = useState<Dictionary>()
  const [cases, load] = useState<Case[]>()
  const [error, fail] = useState("")
  const [caseError, failCases] = useState("")
  const [attempt, retry] = useState(0)
  const [available, show] = useState<boolean>()

  useEffect(() => {
    if (!staff(session) || !session.me.city_id) return
    let active = true
    fail("")
    failCases("")
    select(undefined)
    load(undefined)
    session.api<Dictionary>("studio/dictionary").then(data => {
      if (active) {
        select(data)
        show(true)
      }
    }).catch(error => {
      if (active) {
        if (error instanceof RequestError && (error.status === 404 || error.code === "studio_unavailable")) {
          show(false)
        } else {
          show(true)
          fail(explain(error))
        }
      }
    })
    session.api<{items: Case[]}>("studio/cases").then(result => {
      if (active) load(result.items)
    }).catch(error => {
      if (active) failCases(explain(error))
    })
    return () => {active = false}
  }, [session, attempt])

  if (!staff(session) || !session.me.city_id || available !== true) return null
  return <section className="tr-panel" aria-label="Музыкальная модерация">
    <details>
      <summary>Жанры и стили</summary>
      {error && <p role="alert">{error}</p>}
      {dictionary && <DictionaryEditor key={attempt} session={session} initial={dictionary}/>}
    </details>
    <details>
      <summary>Запросы исходников</summary>
      <a className="tr-link" href="#reports">Жалобы и апелляции</a>
      {caseError && <p role="alert">{caseError}</p>}
      {!caseError && !cases && <p role="status">Загружаем обращения…</p>}
      {cases?.length === 0 && <p>Обращений пока нет.</p>}
      {!!cases?.length && <ul>
        {cases.map(entry => <li key={entry.id}>
          <strong>{entry.kind === "complaint" ? "Жалоба" : "Запрос исходников"} · {entry.title}</strong>
          <p>Версия {entry.version_no} · <time dateTime={entry.created_at}>
            {new Date(entry.created_at).toLocaleString("ru-RU")}
          </time></p>
          <p>{entry.reason}</p>
        </li>)}
      </ul>}
    </details>
    <button className="ghost" type="button" onClick={() => retry(value => value + 1)}>Обновить</button>
  </section>
}

export function StudioTrackActions({session, track, onChange}: {
  session: Session
  track: ModeratedTrack
  onChange: () => void
}) {
  const [reason, edit] = useState("")
  const [busy, wait] = useState(false)
  const [error, fail] = useState("")
  const [notice, notify] = useState("")
  const pending = useRef(false)
  const version = track.track_version_id
  const canPermit = track.status === "approved" && track.rights_music && track.rights_radio &&
    typeof track.broadcast_allowed === "boolean"
  const canRequest = track.status === "pending" || track.status === "approved"

  async function perform(kind: "broadcast" | "originals") {
    if (pending.current) return
    pending.current = true
    wait(true)
    fail("")
    notify("")
    try {
      if (kind === "broadcast" && canPermit) {
        const enabled = !track.broadcast_allowed
        await session.api("moderation/tracks/" + track.upload_id + "/broadcast", "PUT", {enabled})
        notify(enabled ? "Трек допущен в эфир." : "Допуск в эфир снят.")
        onChange()
      } else if (kind === "originals" && reason.trim() && canRequest) {
        await session.api("studio/cases/" + version, "POST", {kind, reason:reason.trim()})
        edit("")
        notify("Запрос исходников сохранён.")
      }
    } catch (error) {
      fail(explain(error))
    } finally {
      pending.current = false
      wait(false)
    }
  }

  if (!staff(session) || !session.me.city_id || !version || !/^[a-zA-Z0-9_-]{1,128}$/.test(version) ||
      !/^[a-fA-F0-9-]{36}$/.test(track.upload_id) || (!canPermit && !canRequest)) return null
  return <div>
    {canPermit && <button className="ghost" type="button" disabled={busy}
      onClick={() => void perform("broadcast")}>
      {track.broadcast_allowed ? "Снять допуск в эфир" : "Допустить в эфир"}
    </button>}
    {canRequest && <details>
      <summary>Запросить WAV и исходную обложку</summary>
      <label>Сообщение артисту<textarea rows={2} maxLength={256} value={reason} disabled={busy}
        onChange={event => edit(event.target.value)} /></label>
      <button className="ghost" type="button" disabled={busy || !reason.trim()}
        onClick={() => void perform("originals")}>Сохранить запрос</button>
    </details>}
    {busy && <p role="status">Сохраняем…</p>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </div>
}
