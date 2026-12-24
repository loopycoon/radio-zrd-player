import { useRef, useState } from "react"
import { explain, RequestError, type Session } from "./api"

type Page = { comments: string[], next_cursor: string | null }
type Props = {
  session: Session, track: string, version: string,
  initial: string[], cursor?: string | null
}

export function VersionComments({session, track, version, initial, cursor}: Props) {
  const [items, setItems] = useState(initial)
  const [next, setNext] = useState(cursor)
  const [loading, setLoading] = useState(false)
  const [error, fail] = useState("")
  const busy = useRef(false)

  async function more() {
    if (!next || busy.current) return
    busy.current = true
    setLoading(true)
    fail("")
    try {
      const params = new URLSearchParams({track_version_id: version, cursor: next})
      const page = await session.api<Page>("music/tracks/" + encodeURIComponent(track) + "/comments?" + params)
      if (!Array.isArray(page.comments) || page.comments.some(v => typeof v !== "string") ||
          (page.next_cursor !== null && (!/^[a-f0-9]{64}$/.test(page.next_cursor) || page.next_cursor === next))) {
        throw new Error("invalid page")
      }
      setItems(previous => previous.concat(page.comments))
      setNext(page.next_cursor)
    } catch (err) {
      if (err instanceof RequestError && [401,403,404].includes(err.status)) {
        setItems([])
        setNext(null)
        fail(err.status === 401 ? explain(err) : "Отзывы об этой версии больше недоступны.")
      } else fail("Не удалось загрузить отзывы. Попробуйте ещё раз.")
    } finally {
      busy.current = false
      setLoading(false)
    }
  }
  return <section className="mz-comments" aria-busy={loading}>
    <h2>Последние отзывы</h2>
    {items.map((text,index) => <p key={index}>{text}</p>)}
    {!items.length && !error && <p>У этой версии ещё нет отзывов.</p>}
    {error && <p role="alert">{error}</p>}
    {next && <button className="ghost" disabled={loading} onClick={more}>
      {loading ? "Загружаем отзывы…" : "Показать ещё отзывы"}
    </button>}
  </section>
}
