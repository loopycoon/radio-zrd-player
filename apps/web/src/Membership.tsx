import { useEffect, useRef, useState } from "react"
import { ArrowUpRight, Check, RefreshCw } from "lucide-react"
import { checkMembership, MEMBERSHIP_TIMEOUT_MS, type Community, type MembershipGate, RequestError, type Session } from "./api"
import "./membership.css"

const routes = new Set(["joinchat","share","proxy","socks","login","invoice","addlist","confirmphone",
  "setlanguage","addstickers","addemoji","boost","giftcode","contact","resolve","web","settings"])

export function inviteLink(value: unknown) {
  if (typeof value !== "string" || value.length > 256 || value.trim() !== value ||
      /^https:\/\/t\.me\/\+\d+$/.test(value)) return
  const match = /^https:\/\/t\.me\/(?:\+[A-Za-z0-9_-]+|joinchat\/[A-Za-z0-9_-]+|([A-Za-z][A-Za-z0-9_]{4,31}))$/.exec(value)
  if (!match || (match[1] && routes.has(match[1].toLowerCase()))) return
  return value
}

function Invitation({item, index}: {item: Community, index: number}) {
  const url = inviteLink(item.invite_url)
  const confirmed = item.member === true
  const channel = item.kind === "channel"
  const action = confirmed ? "Открыть" : channel ? "Подписаться" : "Вступить"
  const status = confirmed ? "Подписка подтверждена" : item.member === null ? "Статус неизвестен"
    : channel ? "Вы ещё не подписались" : "Вы пока не вступили"
  return <li className="membership-row">
    <span className="membership-index">{confirmed ? <Check size={18}/> : "0" + index}</span>
    <div>
      <b>{item.label}</b>
      <p>{status}</p>
    </div>
    {url ? <a className="membership-link" href={url} target="_blank" rel="noopener noreferrer"
          referrerPolicy="no-referrer" aria-label={action + " · " + item.label} onClick={event => {
            const app = window.Telegram?.WebApp
            if (!app?.openTelegramLink) return
            try {
              app.openTelegramLink(url)
              event.preventDefault()
            } catch { /* The validated link remains available on older clients. */ }
          }}>{action}<ArrowUpRight size={16}/></a>
      : <><button className="membership-link" disabled>{action}</button>
          <p className="membership-missing">{channel ? "Ссылка недоступна. Запросите ссылку на канал у администратора."
            : "Ссылка недоступна. Запросите приглашение у администратора."}</p></>}
  </li>
}

type Attempt = {controller: AbortController, deadline: number, timer?: ReturnType<typeof setTimeout>}

export function Membership({gate, update, finish}: {
  gate: MembershipGate, update: (next: MembershipGate) => void, finish: (next: Session) => void
}) {
  const sending = useRef<Attempt | null>(null)
  const [pending, wait] = useState(false)
  const [error, fail] = useState("")
  const [requestId, identify] = useState(gate.requestId)
  const [ended, expire] = useState(false)
  const [pause, delay] = useState(gate.retry_after ?? 0)
  const [checked, mark] = useState(false)
  const [remaining, count] = useState(pause)
  useEffect(() => {
    count(pause)
    if (pause < 1) return
    const until = Date.now() + pause * 1000
    const tick = () => {
      const seconds = Math.max(0,Math.ceil((until - Date.now()) / 1000))
      count(seconds)
      if (!seconds) {
        clearInterval(handle)
        delay(0)
      }
    }
    const handle = setInterval(tick,1000)
    const resume = () => { if (!document.hidden) tick() }
    document.addEventListener("visibilitychange", resume)
    window.addEventListener("pageshow", tick)
    return () => {
      clearInterval(handle)
      document.removeEventListener("visibilitychange", resume)
      window.removeEventListener("pageshow", tick)
    }
  },[pause])

  function timeOut(attempt: Attempt) {
    if (sending.current !== attempt) return
    sending.current = null
    clearTimeout(attempt.timer)
    attempt.controller.abort()
    fail("Сервер не ответил вовремя. Нажмите «Проверить подписку» ещё раз.")
    wait(false)
  }

  function isCurrent(attempt: Attempt) {
    if (sending.current !== attempt) return false
    if (Date.now() < attempt.deadline) return true
    timeOut(attempt)
    return false
  }

  useEffect(() => {
    function resume() {
      const attempt = sending.current
      if (attempt && Date.now() >= attempt.deadline) timeOut(attempt)
    }
    const visible = () => { if (!document.hidden) resume() }
    document.addEventListener("visibilitychange", visible)
    window.addEventListener("pageshow", resume)
    return () => {
      document.removeEventListener("visibilitychange", visible)
      window.removeEventListener("pageshow", resume)
      const attempt = sending.current
      sending.current = null
      if (attempt) {
        clearTimeout(attempt.timer)
        attempt.controller.abort()
      }
    }
  }, [])

  async function verify() {
    if (sending.current || ended || remaining || pause) return
    const attempt: Attempt = {controller:new AbortController(), deadline:Date.now() + MEMBERSHIP_TIMEOUT_MS}
    sending.current = attempt
    attempt.timer = setTimeout(() => timeOut(attempt), MEMBERSHIP_TIMEOUT_MS)
    wait(true)
    fail("")
    identify(undefined)
    try {
      const result = await checkMembership(gate, attempt.controller.signal)
      if (!isCurrent(attempt)) return
      if ("membership_required" in result) {
        identify(result.requestId)
        delay(result.retry_after ?? 0)
        update(result)
        mark(true)
      } else finish(result)
    } catch (err) {
      if (!isCurrent(attempt)) return
      if (err instanceof RequestError) identify(err.requestId)
      if (err instanceof RequestError && (err.status === 401 || err.status === 409)) {
        expire(true)
        fail(err.status === 401 ? "Срок проверки истёк. Закройте и заново откройте Mini App в Telegram."
          : err.message + " Заново откройте Mini App в Telegram.")
      } else {
        if (err instanceof RequestError && err.retryAfter) delay(err.retryAfter)
        fail("Проверка не удалась. Попробуйте ещё раз, когда соединение восстановится.")
      }
    } finally {
      if (sending.current === attempt) {
        sending.current = null
        clearTimeout(attempt.timer)
        wait(false)
      }
    }
  }

  const single = gate.communities.length === 1
  const channel = single && gate.communities[0].kind === "channel"
  const offline = gate.membership_state === "unavailable"
  const confirmed = gate.communities.filter(row => row.member).length
  const title = offline ? "Не удалось проверить подписку" : channel ? "Подпишитесь на канал"
    : single ? "Вступите в основную группу" : "Вступите в оба сообщества"
  const instructions = offline
    ? channel ? "Если вы уже подписались на канал, нажмите «Проверить подписку»."
      : "Если вы уже в группе, повторно вступать не нужно. Нажмите «Проверить подписку»."
    : channel ? "Откройте канал в Telegram, подпишитесь и вернитесь сюда для проверки."
    : single ? "Откройте группу в Telegram, вступите и вернитесь сюда для проверки."
    : "Откройте сообщества в Telegram, вступите в каждое и вернитесь сюда для проверки."
  const retryMessage = channel ? "Для входа подтвердите подписку на канал."
    : single ? "Для входа подтвердите участие в основной группе."
    : "Для входа нужны обе подписки. Если вы уже вступили, проверьте их ещё раз."
  return <main className="membership" aria-labelledby="membership-title">
    <div className="membership-lead">
      <svg viewBox="0 0 320 134" fill="none" aria-hidden="true">
        {(single ? [160] : [110,210]).map((x,side) => <g key={x} stroke={gate.communities[side].member ? "#b9f64a" : "currentColor"}>
          {Array.from({length:12},(_,i) => <circle key={i} cx={x} cy="67" r={10 + 5*i} opacity={.98-i*.065}/>)}
          <circle cx={x} cy="67" r="4" fill="#b9f64a" stroke="none"/>
        </g>)}
        <path stroke="#b9f64a" strokeWidth="1.8" d="M0 67h135l6 -8 6 18 7 -32 7 46 7 -35 6 17 6 -6h140"/>
      </svg>
      <small>ВХОД В RADIO ZRD</small>
      <h1 id="membership-title">{title}</h1>
      <p>{instructions}</p>
    </div>
    <section className="membership-panel" aria-busy={pending}>
      <div className="row"><h2>{single ? "Подписка" : "Подписки"}</h2><span>{confirmed} из {gate.communities.length}</span></div>
      <ul>{gate.communities.map((item,i) => <Invitation key={i} index={i+1}
        item={single && !channel ? {...item,label:"Основная группа"} : item}/>)}</ul>
      {error ? <p role="alert">{error}</p>
        : gate.membership_state === "unavailable" ? <p role="alert">
          Telegram пока не подтвердил статус. Повторите проверку позже.</p>
        : checked && !pending && <p role="status">{retryMessage}</p>}
      {!!remaining && <p className="membership-wait">Повторная проверка через {remaining} с</p>}
      {requestId && <p className="membership-wait">Код для поддержки <code>{requestId}</code></p>}
      <button className="primary" disabled={pending || ended || !!remaining || !!pause} onClick={verify}>
        <RefreshCw size={17} aria-hidden="true"/>{pending ? (single ? "Проверяем подписку…" : "Проверяем подписки…") : "Проверить подписку"}
      </button>
    </section>
  </main>
}
