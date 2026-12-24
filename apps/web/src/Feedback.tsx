import { useEffect, useRef, useState } from "react"
import { type Session, explain, RequestError } from "./api"
import type { Target } from "./icy"

import {RatingFields,validReview,type Vote,type RatingInfo,refreshRatings} from "./RatingFields"
import {refreshReviews} from "./FeedbackArchive"

type Summary = RatingInfo & {comments: {playback_session_id: string, comment: string}[]}
type Receipt = Summary & {playback_session_id: string, track_version_id: string, request_id: string}
type Phase = "loading" | "edit" | "sending" | "signin" | "retry" | "reload" | "blocked" | "saved"

// One user's confirmed intent. Keep it in this dialog only, never in shared browser storage.
function prepare(target: Target, value: Vote, comment: string, withdraw?: string, source?:string) {
  return Object.freeze({
    playback_session_id: target.airing_id, track_version_id: target.version_id,
    station_id: target.station_id, sequence: target.sequence, selection: target.selection,
    request_id: crypto.randomUUID(), value, comment: comment.trim(),
    ...(!withdraw&&!source&&target.position_ms!=null?{position_ms:target.position_ms}:{}),
    ...(withdraw ? {withdraw_vote_id:withdraw} : {}),
    ...(source && !withdraw ? {source_id:source} : {})
  })
}

export function Feedback({target, api, close, lab = false, reauthorize, caption}: {
  target: Target, api: Session["api"], close: () => void, lab?: boolean, reauthorize?: () => Promise<void>, caption?:string
}) {
  const modal = useRef<HTMLDialogElement>(null)
  const intent = useRef<ReturnType<typeof prepare> | undefined>(undefined)
  const sending = useRef(false)
  const [value, choose] = useState<Vote>(null)
  const [source, select] = useState("")
  const [comment, type] = useState("")
  const [phase, step] = useState<Phase>("loading")
  const [error, fail] = useState("")
  const [summary, show] = useState<Summary>()
  const [reload, refresh] = useState(0)
  const [signing, sign] = useState(false)
  const [discard, askDiscard] = useState(false)
  const [withdrawing, setWithdrawing] = useState(false)
  const busy = phase === "sending" || signing
  const editable = phase === "edit"
  const saved = phase === "saved"

  useEffect(() => {
    const dialog = modal.current
    dialog?.showModal()
    // Release the top layer for the membership check while keeping the original draft and UUID.
    return () => dialog?.close()
  }, [])
  useEffect(() => {
    let active = true
    step("loading")
    fail("")
    api<Summary>("feedback?track_version_id=" + encodeURIComponent(target.version_id) + "&include_vote=true")
      .then(data => {
        if (!active) return
        if (!data || !Array.isArray(data.comments)) throw new Error()
        show(data)
        step(intent.current ? "retry" : "edit")
      }).catch(err => {
        if (!active) return
        if (err instanceof RequestError && err.status === 401) step("signin")
        else { step("reload"); fail(explain(err)) }
      })
    return () => { active = false }
  }, [api,target,reload])

  async function login() {
    if (!reauthorize || signing) return
    sign(true)
    fail("")
    try {
      // App replaces the API on success. Only the summary is reloaded.
      await reauthorize()
    } catch (err) {
      fail(explain(err))
    } finally { sign(false) }
  }

  async function submit(withdraw?: string) {
    if (sending.current || (!editable && phase !== "retry") || !summary) return
    if(!withdraw && phase!=="retry" && !validReview(value,comment,source,summary))return
    sending.current = true
    step("sending")
    askDiscard(false)
    fail("")
    try {
      const body = intent.current ??= withdraw ? prepare(target,null,"",withdraw) : prepare(target,value,source?"":comment,undefined,source)
      setWithdrawing(!!body.withdraw_vote_id)
      const result = await api<Receipt>("feedback", "POST", body)
      if (body.playback_session_id !== result?.playback_session_id ||
          body.track_version_id !== result?.track_version_id || body.request_id !== result?.request_id) {
        fail("Сервер не подтвердил привязку к этому эфиру.")
        step("retry")
        return
      }
      intent.current = undefined
      show(result)
      refreshReviews()
      refreshRatings(target.version_id)
      step("saved")
    } catch (err) {
      if (err instanceof RequestError && err.status === 401) {
        step("signin")
      } else if (err instanceof RequestError && err.status === 422) {
        // Validation rejected this payload. New edits constitute a new request.
        intent.current = undefined
        fail((value !== null ? "Для оценки нужен развёрнутый комментарий. " : "") + err.message)
        step("edit")
      } else if (err instanceof RequestError && [403,409].includes(err.status)) {
        intent.current = undefined
        fail(err.message)
        step("blocked")
      } else if (intent.current) {
        fail(explain(err))
        step("retry")
      } else {
        fail("Браузер не смог создать номер запроса. Отклик не отправлен.")
        step("blocked")
      }
    } finally { sending.current = false }
  }

  function dismiss() {
    if (busy || sending.current) return
    if (intent.current && !discard) askDiscard(true)
    else close()
  }
  return <dialog className="lab-feedback" ref={modal} aria-labelledby="feedback-heading"
    onCancel={e => {e.preventDefault(); dismiss()}}>
    <small>{lab && "ТОЛЬКО ТЕСТ · "}{target.selection === "cursor" ? "ПО ЗВУКУ" : "ИЗ ИСТОРИИ"}</small>
    <h2 id="feedback-heading">{caption || target.version_id} · эфир №{target.sequence}</h2>
    {lab && <code>{target.airing_id}</code>}
    <p>Отклик закреплён за этим эфиром, даже когда зазвучит следующий трек.</p>
    {summary && <p>У версии за {summary.likes} · против {summary.dislikes}</p>}
    {saved ? <strong role="status">{withdrawing ? "Голос отозван." : lab ? "Отклик сохранён на стенде." : "Отклик сохранён."}</strong> : <>
      {summary?.my_vote && <div className="row">
        <p>Ваш голос · {summary.my_vote.value === 1 ? "Лайк" : "Дизлайк"}</p>
        {summary.can_change && <button className="ghost" disabled={!editable || !!comment.trim()}
          onClick={() => submit(summary.my_vote?.request_id)}>Отозвать голос</button>}
      </div>}
      <div className="lab-stations">
        <button disabled={!editable || !!summary?.my_vote && !summary.can_change}
          aria-pressed={value === 1} onClick={() => choose(1)}>Лайк</button>
        <button disabled={!editable || !!summary?.my_vote && !summary.can_change}
          aria-pressed={value === -1} onClick={() => choose(-1)}>Дизлайк</button>
        <button disabled={!editable} aria-pressed={value === null} onClick={() => {choose(null);select("")}}>Без оценки</button>
      </div>
      <RatingFields info={summary} vote={value} comment={comment} type={type}
        source={source} select={select} disabled={!editable}/>
    </>}
    {phase === "loading" && <p role="status">Загружаем отзывы…</p>}
    {phase === "signin" && <p role="alert">Сессия истекла. Войдите повторно. Отправку нужно будет подтвердить.</p>}
    {error && <p role="alert">{error}</p>}
    {phase === "retry" && <p>Отправка не подтверждена. Проверьте версию, оценку и текст. При повторе сохранится исходный номер запроса.</p>}
    {discard && <p role="alert">При закрытии вы потеряете возможность повторить этот запрос.</p>}
    {!!summary?.comments?.length && <details>
      <summary>Отзывы о версии · {summary.comments.length}</summary>
      {summary.comments.map((item,i) => <p key={i}>
        <em>{item.playback_session_id === target.airing_id ? "Этот эфир" : "Другой эфир"}</em> · {item.comment}
      </p>)}
    </details>}
    <div className="row">
      <button className="ghost" disabled={busy} onClick={dismiss}>{discard ? "Всё равно закрыть" : "Закрыть"}</button>
      {phase === "signin" && reauthorize && <button className="primary" disabled={signing} onClick={login}>
        {signing ? "Проверяем вход…" : "Войти повторно"}</button>}
      {phase === "reload" && <button className="primary" onClick={() => refresh(x => x+1)}>Обновить отзывы</button>}
      {(editable || phase === "sending" || phase === "retry") && <button className="primary"
        disabled={busy || !summary || (phase !== "retry" && !validReview(value,comment,source,summary))} onClick={() => submit()}>
        {busy ? "Сохраняем…" : phase === "retry" ? "Подтвердить повтор" : lab ? "Отправить на стенд" : "Отправить"}</button>}
    </div>
  </dialog>
}
