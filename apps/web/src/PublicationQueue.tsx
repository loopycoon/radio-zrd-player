import { useEffect, useRef, useState } from "react"
import { RefreshCw } from "lucide-react"
import { RequestError, explain, type Session } from "./api"
import { RetagResult, type Preview } from "./RetagPreview"
import { MetadataView } from "./TrackDetails"
import type { Edition, PublicationStatus } from "./trackEdit"
import { notifyPublication, stateLabels } from "./publication"
import "./trackEditor.css"

type Submission = Pick<Edition,"title"|"artist"|"genre"|"style"|"details"|"revision"> & {
  id:string, status:PublicationStatus, can_review:boolean, created_at:string, version:string
}
type Page = {items:Submission[], next:number | null}
type Result = {status:PublicationStatus,revision:number}
const uuid=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i
const route="studio/publications"
const reviewable=["pending","verifying","failed"]

function failure(error:unknown) {
  if (error instanceof RequestError) {
    if (error.code==="publication_unavailable") return "Публикация приостановлена. Действующие записи сохранены."
    if (error.code==="publication_busy") return "Заявка уже в обработке. Обновите список."
    if (error.status===409 || error.status===404) return "Заявка изменилась. Обновите список."
    if (error.status===403) return "Недостаточно прав для этого решения."
    if (error.status===503) return "Проверка файла временно недоступна."
  }
  return explain(error)
}

function Summary({item}:{item:Submission}) {
  const d=item.details ?? {}
  return <details>
    <summary>Данные редакции</summary>
    <MetadataView data={{...d,genres:d.genres ?? [item.genre],styles:d.styles ?? [item.style]}}/>
    {d.links?.map(link=><p key={link}>{link}</p>)}
  </details>
}

function canReview(row:Submission) {
  return row.can_review===true && reviewable.includes(row.status)
}

function reviewNote(item:Submission) {
  if (item.status==="sending") return "Сервер отправляет файл. Дождитесь подтверждения."
  if (item.status==="uncertain") return "Доставка не подтверждена. Повторная отправка заблокирована до проверки."
  if (!canReview(item)) return "Сервер временно приостановил проверку. Обновите заявки позже."
  if (item.status==="verifying") return "Файл отправлен. Повторная проверка сверит его без новой загрузки."
  if (item.status==="failed") return "Публикация не завершена. Проверьте редакцию перед повтором."
}

export function PublicationQueue({session,onPublished}:{session:Session,onPublished:()=>void}) {
  const [open,show]=useState(false)
  const [page,install]=useState<Page>()
  const [offset,move]=useState(0)
  const [history,trail]=useState<number[]>([])
  const [reload,refresh]=useState(0)
  const [notice,noticeOf]=useState("")
  const [error,fail]=useState("")
  const [preview,display]=useState<{id:string,result:Preview}>()
  const [decision,select]=useState<{id:string,action:"approve"|"reject"}>()
  const [reason,edit]=useState("")
  const [busy,wait]=useState<"preview"|"approve"|"reject">()
  const request=useRef(0)
  const sending=useRef(false)
  const allowed=!!session.me.city_id && ["owner","admin","moderator"].includes(session.me.role)

  useEffect(()=>{
    const step=++request.current
    install(undefined)
    select(undefined)
    display(undefined)
    fail("")
    wait(undefined)
    sending.current=false
    if (allowed && open) session.api<Page>(route+"?offset="+offset).then(data=>{
      if (step!==request.current) return
      if (!Array.isArray(data?.items) || data.items.some(row=>!uuid.test(row.id) ||
        !Object.hasOwn(stateLabels,row.status) || !Number.isSafeInteger(row.revision)) ||
        (data.next!=null && (!Number.isSafeInteger(data.next) || data.next<=offset))) throw new Error()
      install(data)
    }).catch(err=>{if (step===request.current) fail(failure(err))})
    return ()=>{request.current++}
  },[open,offset,session.api,allowed,reload])

  async function submit(item:Submission,action:"preview"|"approve"|"reject") {
    if (sending.current || !allowed || !canReview(item) || !page?.items.includes(item)) return
    if (action!=="preview" && (decision?.id!==item.id || decision.action!==action)) return
    if (action==="reject" && reason.trim().length<3) return
    sending.current=true
    const step=request.current
    const path=route+"/"+item.id
    wait(action)
    fail("")
    noticeOf("")
    try {
      if (action==="preview") {
        display(undefined)
        const result=await session.api<Preview>(path+"/preview","POST",{})
        if (step!==request.current) return
        if (!result?.mpeg_unchanged || !Array.isArray(result.fields))
          throw new RequestError(502,"Не удалось подтвердить неизменность звука.")
        display({id:item.id,result})
        return
      }
      const result=await session.api<Result>(path+"/decision","POST",
        {decision:action,...(action==="reject" ? {reason:reason.trim()} : {})})
      if (step!==request.current) return
      if (result?.revision!==item.revision || result.status!==(action==="approve" ? "published" : "rejected"))
        throw new RequestError(502,"Итоговое решение не подтверждено. Проверьте состояние заявки.")
      if (result.status==="published") {
        noticeOf("Изменения опубликованы · "+item.artist+" — "+item.title)
        notifyPublication()
        onPublished()
      } else noticeOf("Изменения отклонены · "+item.artist+" — "+item.title)
      refresh(v=>v+1)
    } catch (err) {
      if (step!==request.current) return
      if (action!=="preview") {
        // Do not replay the decision if the response disappeared after delivery.
        install(undefined)
        select(undefined)
      }
      fail(failure(err))
    } finally {
      if (step===request.current) {
        wait(undefined)
        sending.current=false
      }
    }
  }

  if (!allowed) return null
  return <section className="te-queue">
    <button type="button" className="ghost" aria-expanded={open} disabled={!!busy}
      onClick={()=>{show(!open);noticeOf("")}}>Изменения опубликованных треков</button>
    {open && <>
      <div className="tr-actions">
        <button className="ghost" onClick={()=>refresh(n=>n+1)} disabled={!!busy}>
          <RefreshCw size={16}/>Обновить заявки</button>
        {history.length>0 && <button className="ghost" disabled={!!busy}
          onClick={()=>{move(history[history.length-1]);trail(history.slice(0,-1))}}>Предыдущие заявки</button>}
      </div>
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
      {!page && !error && <p role="status">Получаем заявки…</p>}
      {busy && <p role="status">{busy==="preview" ? "Готовим предпросмотр…" :
        busy==="approve" ? "Проверяем публикацию…" : "Сохраняем решение…"}</p>}
      {page && !page.items.length && <p>Нет заявок на этой странице.</p>}
      {page?.items.map(row=><article key={row.id} className="tr-panel">
        <small>{stateLabels[row.status]} · редакция {row.revision} · {new Date(row.created_at).toLocaleString("ru-RU")}</small>
        <h2>{row.artist} — {row.title}</h2>
        {reviewNote(row) && <p>{reviewNote(row)}</p>}
        <Summary item={row}/>
        {preview?.id===row.id && <RetagResult result={preview.result}/>}
        {canReview(row) && (decision?.id===row.id ? <>
          <b>{decision.action==="reject" ? "Вернуть правки автору?" : row.status==="verifying"
            ? "Повторно проверить уже отправленный файл?" : "Одобрить замену тегов и обложки?"}</b>
          {decision.action==="reject" && <label className="tr-field">Причина отклонения · от 3 символов
            <textarea value={reason} maxLength={1000} disabled={!!busy} onChange={event=>edit(event.target.value)}/>
          </label>}
          <div className="tr-actions">
            <button className="ghost" disabled={!!busy} onClick={()=>select(undefined)}>Отмена</button>
            <button className="primary" disabled={!!busy || decision.action==="reject" && reason.trim().length<3}
              onClick={()=>void submit(row,decision.action)}>Подтвердить решение</button>
          </div>
        </> : <div className="tr-actions">
          <button className="ghost" disabled={!!busy || !!decision}
            onClick={()=>void submit(row,"preview")}>Проверить ID3 и обложку</button>
          <button className="ghost" disabled={!!busy || !!decision}
            onClick={()=>{edit("");select({id:row.id,action:"reject"})}}>Отклонить изменения</button>
          <button className="primary" disabled={!!busy || !!decision}
            onClick={()=>select({id:row.id,action:"approve"})}>
            {row.status==="verifying" ? "Повторить проверку" : "Одобрить изменения"}</button>
        </div>)}
      </article>)}
      {page?.next!=null && <button className="ghost" disabled={!!busy}
        onClick={()=>{trail([...history,offset]);move(page.next!)}}>Следующие заявки</button>}
    </>}
  </section>
}
