import { useEffect, useRef, useState } from "react"
import { ChevronRight, History, X } from "lucide-react"
import { RequestError, type Session, explain } from "./api"
import { ArtworkPicker } from "./Artwork"
import { RetagResult, type Preview } from "./RetagPreview"
import type { Dictionary } from "./TrackDetails"
import { BasicFields, CreditFields, ReleaseFields, SoundFields } from "./TrackEditFields"
import { editChanges, editForm, type EditForm, type Edition } from "./trackEdit"
import { locked, notifyPublication, publicationNotice, publishReason, stateLabels, stateOf, validEdition } from "./publication"
import "./trackEditor.css"

export type OpenEdit = {mode:"cover" | "track", file?:File}
type Revision = {revision:number, title:string, created_at:string | null}
type Props = {
  session: Session, version: string, versionNo: number, entry: OpenEdit, close: () => void
}

function describe(error: unknown) {
  if (error instanceof RequestError) {
    switch (error.code) {
      case "retag_stale":
      case "request_conflict": return "Есть более новая правка. Загрузите последнюю редакцию и сравните данные."
      case "rights_required": return "Подтвердите права на новую обложку."
      case "invalid_metadata": return "Проверьте изменённые поля, состав авторов и публичные ссылки."
      case "invalid_cover": return "Сервер отклонил обложку. Выберите своё изображение ещё раз."
      case "preview_unavailable":
      case "retag_unavailable":
      case "media_unavailable": return "Не удалось получить аудио для проверки тегов. Повторите позже."
      case "no_changes": return "Изменений нет."
      case "publication_busy": return "У этой редакции уже есть заявка. Проверьте её статус."
      case "publication_unavailable": return "Публикация пока недоступна. Черновик сохранён."
    }
    if (error.status === 403 || error.status === 404) return "Редактирование этой версии недоступно."
    if (error.status === 413) return "Файл с новыми тегами превышает лимит хранилища."
    if (error.status === 422) return "Проверьте изменённые поля и попробуйте ещё раз."
  }
  return explain(error)
}

export function TrackEditor({session, version, versionNo, entry, close}: Props) {
  const modal = useRef<HTMLDialogElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const [source, load] = useState<Edition>()
  const [form, fill] = useState<EditForm>()
  const [reload, retry] = useState(0)
  const [error, fail] = useState("")
  const [conflict, stale] = useState(false)
  const [saved, receipt] = useState(false)
  const [busy, working] = useState<"save" | "preview" | "publish" | "refresh">()
  const [unconfirmed, uncertain] = useState(false)
  const [choosing, mark] = useState(false)
  const [uncommitted, pending] = useState<Record<string,boolean>>({})
  const [dictionary, suggest] = useState<Dictionary & {keys?:string[]}>()
  const [preview, display] = useState<Preview>()
  const [history, list] = useState<Revision[]>()
  const [restoring, restore] = useState<number>()
  const [historyOpen, expand] = useState(false)
  const [historyError, historyFail] = useState("")
  const active = useRef(false)
  const generation = useRef(0)
  const viewedFile = useRef<File | undefined>(undefined)
  const attempt = useRef<{key:string, id:string} | undefined>(undefined)
  const publishAttempt = useRef<{key:string, id:string} | undefined>(undefined)
  const path = "studio/edits/" + encodeURIComponent(version)

  useEffect(() => {
    const dialog = modal.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  useEffect(() => {
    const request = ++generation.current
    fail("")
    display(undefined)
    load(undefined)
    fill(undefined)
    pending({})
    mark(false)
    receipt(false)
    stale(false)
    uncertain(false)
    working(undefined)
    attempt.current = undefined
    restore(undefined)
    expand(false)
    session.api<Edition>(path).then(value => {
      if (request !== generation.current) return
      if (!validEdition(value)) throw new Error()
      fill(editForm(value))
      load(value)
    }).catch(err => { if (request === generation.current) fail(describe(err)) })
    return () => { generation.current++ }
  }, [path,session.api,reload])
  useEffect(() => {
    let current = true
    session.api<Dictionary & {keys?:string[]}>("studio/dictionary").then(data => {
      if (current && Array.isArray(data?.genres) && Array.isArray(data?.styles)) suggest(data)
    }).catch(() => undefined)
    return () => { current = false }
  }, [session.api])
  useEffect(() => {
    if (!historyOpen || !source) return
    let current = true
    list(undefined)
    historyFail("")
    session.api<{items:Revision[]}>(path + "/history").then(data => {
      if (current) list(data.items)
    }).catch(err => { if (current) historyFail(describe(err)) })
    return () => { current = false }
  },[historyOpen,source,path,session.api])

  const original = source && editForm(source)
  const changes = original && form && editChanges(original,form)
  const problem = choosing ? "Сначала примените кадр или отмените выбор изображения."
    : Object.values(uncommitted).some(Boolean) ? "Добавьте введённые метки или очистите строку."
    : changes?.invalid
  const status = source ? stateOf(source) : undefined
  const frozen = unconfirmed || !!(status && locked(status))
  const canSend = !!changes && !problem && !busy && !conflict && restoring == null && !frozen
  const blocked = busy ? {save:"Сохраняем черновик…",preview:"Проверяем файл…",
    publish:"Отправляем изменения на проверку…",refresh:"Обновляем статус…"}[busy]
    : conflict ? "Получите актуальную редакцию перед продолжением."
    : unconfirmed ? "Сначала обновите статус заявки."
    : !source ? "Нужны данные версии." : problem || (frozen && status ? publicationNotice(status) : "")
  const saveHint = blocked || (!changes?.dirty ? "Для нового черновика внесите изменения." : "")
  const publishHint = blocked || (source && changes ? publishReason(source,changes.dirty) : "")
  const canRefresh = !!source && !busy && !changes?.dirty && !problem && !conflict && restoring==null
  const showRefresh = source && (unconfirmed || status !== "published" && status !== "draft"
    || !source.publication_available)

  function update(patch: Partial<EditForm>) {
    if (active.current) return
    fill(current => current && {...current,...patch})
    display(undefined)
    receipt(false)
    restore(undefined)
    if (!conflict) fail("")
  }
  function showError(err: unknown) {
    if (err instanceof RequestError && (err.code === "retag_stale" || err.code === "request_conflict")) stale(true)
    fail(describe(err))
  }
  function top() {
    if (scroll.current) scroll.current.scrollTop = 0
  }
  async function send(action: "save" | "preview", target?: number) {
    if (active.current || !source || !changes || busy || conflict || problem || frozen) return
    if (target != null ? (changes.dirty || target !== restoring) : !canSend) return
    active.current = true
    const request = generation.current
    working(action)
    receipt(false)
    fail("")
    display(undefined)
    const data = {expected_revision:source.revision,...(target == null ? changes.change : {restore_revision:target})}
    try {
      if (action === "preview") {
        const result = await session.api<Preview>(path + "/preview","POST",data)
        if (request !== generation.current) return
        if (!result?.mpeg_unchanged || !Array.isArray(result.fields)) throw new Error()
        display(result)
        top()
        return
      }
      // A transport timeout does not prove that the private revision was not written.
      const key = JSON.stringify(data)
      if (attempt.current?.key !== key) attempt.current = {key, id:crypto.randomUUID()}
      const result = await session.api<Edition>(path,"PUT",{...data,request_id:attempt.current.id})
      if (request !== generation.current) return
      if (!validEdition(result) || result.revision <= source.revision ||
          (result.has_draft ? result.status !== "draft" : result.status !== "published"))
        throw new Error()
      attempt.current = undefined
      load(result)
      fill(editForm(result))
      pending({})
      restore(undefined)
      expand(false)
      receipt(result.has_draft)
      top()
    } catch (err) {
      if (request === generation.current) showError(err)
    } finally {
      active.current = false
      if (request === generation.current) working(undefined)
    }
  }

  async function publication(submit:boolean) {
    if (active.current || !source || !canRefresh || (submit && !!publishHint)) return
    active.current=true
    const request=generation.current
    working(submit?"publish":"refresh")
    fail("")
    try {
      const key=path+":"+source.revision
      if (submit && publishAttempt.current?.key!==key) publishAttempt.current={key,id:crypto.randomUUID()}
      const result = submit
        ? await session.api<Edition>(path+"/publish","POST",{
            expected_revision:source.revision, request_id:publishAttempt.current!.id
          })
        : await session.api<Edition>(path)
      if (request !== generation.current) return
      if (!validEdition(result) || !result.status || result.revision < source.revision ||
          (submit && (result.revision !== source.revision || result.status === "draft")) ||
          (result.status==="published" && result.has_draft)) throw new Error()
      if (result.status!=="draft") publishAttempt.current=undefined
      uncertain(false)
      receipt(false)
      load(result)
      fill(editForm(result))
      pending({})
      display(undefined)
      top()
      if (result.status==="published" && source.has_draft) notifyPublication()
    } catch (err) {
      if (request !== generation.current) return
      if (submit && !(err instanceof RequestError && ["request_conflict","retag_stale"].includes(err.code||""))) {
        // A timeout says nothing about the stored request. Never retry a POST without a fresh GET.
        uncertain(true)
        fail(err instanceof RequestError ? describe(err) :
          "Сервер не подтвердил результат. Обновите статус перед повторной отправкой.")
      } else showError(err)
    } finally {
      active.current=false
      if (request === generation.current) working(undefined)
    }
  }

  return <dialog className="te" ref={modal} aria-labelledby="te-title" onCancel={e => {
    e.preventDefault()
    if (busy !== "save" && busy !== "publish") close()
  }}>
    <div className="te-header">
      <div>
        <small>{status && stateLabels[status]} · ВЕРСИЯ {versionNo}</small>
        <h2 id="te-title">Редактировать трек</h2>
      </div>
      <button className="ghost" type="button" aria-label="Закрыть редактор" disabled={busy==="save" || busy==="publish"}
        onClick={close}><X size={20}/></button>
    </div>
    <div className="te-scroll" ref={scroll}>
      {!source && !error && <p role="status">Получаем данные версии…</p>}
      {source && form && <div key={source.revision}>
        <div className="te-notice" hidden={choosing}>
          <strong>{source.artist} — {source.title}</strong>
          {saved && <p role="status">Черновик сохранён.{!source.publication_available && " Публикация недоступна"}</p>}
          {source.has_draft && <p>Ваш черновик · редакция {source.revision}</p>}
          {status==="published" && <p role="status">Опубликовано · редакция {source.published_revision ?? 0}</p>}
          {status && publicationNotice(status) && <p role="status">{publicationNotice(status)}</p>}
          {status==="rejected" && source.moderation_reason && <p>Причина отклонения · {source.moderation_reason}</p>}
          {showRefresh && canRefresh && <button type="button" className="ghost" onClick={() => void publication(false)}>
            Обновить статус</button>}
          {source.publication_available && source.has_draft && status==="draft" && !changes?.dirty &&
            <p>Правки поступят на модерацию. До одобрения слушатели увидят прежнюю версию.</p>}
        </div>
        {preview && <RetagResult result={preview}/>}
        <fieldset className="te-fields tr-panel" disabled={!!busy || restoring != null || frozen}>
          <details open={entry.mode === "cover"}>
            <summary><ChevronRight size={17}/>Обложка</summary>
            <div className="te-group">
              <ArtworkPicker session={session} kind="cover" value={form.cover}
                maxBytes={source.max_image_bytes} resetLabel={form.cover === "standard" ? "" : "Вернуть стандартную обложку"}
                initialFile={!frozen && entry.file !== viewedFile.current ? entry.file : undefined}
                onPending={value => {
                  mark(value)
                  if (value) { viewedFile.current = entry.file; display(undefined); receipt(false) }
                }} change={value => update({cover:value ?? "standard", rights_cover:false})}/>
              {form.cover !== "standard" && form.cover !== original?.cover && <label className="tr-check">
                <input type="checkbox" checked={form.rights_cover}
                  onChange={event => update({rights_cover:event.target.checked})}/>
                У меня есть права на использование новой обложки.
              </label>}
              <p>{session.uploadArtwork
                ? "JPG, PNG или WebP · до "+((source.max_image_bytes || 10_000_000)/1_000_000).toLocaleString("ru")+" МБ"
                : "В этом сеансе загрузка изображений недоступна."}</p>
            </div>
          </details>
          <details open={entry.mode === "track"}>
            <summary><ChevronRight size={17}/>Название, жанры и описание</summary>
            <div className="te-group"><BasicFields form={form} update={update} dictionary={dictionary}
              pending={(key,value) => pending(previous => ({...previous,[key]:value}))}/></div>
          </details>
          <details>
            <summary><ChevronRight size={17}/>BPM и тональность</summary>
            <div className="te-group"><SoundFields form={form} update={update} dictionary={dictionary}/></div>
          </details>
          <details>
            <summary><ChevronRight size={17}/>Авторы и исполнители</summary>
            <div className="te-group"><CreditFields form={form} update={update}
              pending={(key,value) => pending(previous => ({...previous,[key]:value}))}/></div>
          </details>
          <details>
            <summary><ChevronRight size={17}/>Релиз и площадки</summary>
            <div className="te-group"><ReleaseFields form={form} update={update}/></div>
          </details>
        </fieldset>
        <button type="button" className="ghost te-history" aria-expanded={historyOpen}
          disabled={!!busy} onClick={() => {restore(undefined); expand(!historyOpen)}}>
          <History size={17}/>История правок</button>
        {historyOpen && <div className="te-group">
          {historyError ? <p role="alert">{historyError}</p>
            : !history ? <p role="status">Получаем историю…</p>
            : !history.length && <p>Сохранённых правок пока нет.</p>}
          {history && source.has_draft && !history.some(item => item.revision === (source.published_revision ?? 0)) &&
            <button type="button" className="ghost"
              disabled={!!changes?.dirty || !canSend}
              onClick={() => restore(source.published_revision ?? 0)}>Вернуть опубликованные данные</button>}
          {history && !!source.published_revision && !history.some(item=>item.revision===0) &&
            <button type="button" className="ghost" disabled={!!changes?.dirty || !canSend}
              onClick={() => restore(0)}>Восстановить исходную запись</button>}
          {history?.map(item => <div key={item.revision} className="te-entry">
            <div>{item.revision === 0 ? "Исходная запись" : "Редакция " + item.revision} · {item.title}
              {item.created_at && <p>{new Date(item.created_at).toLocaleString("ru-RU")}</p>}
            </div>
            {item.revision < source.revision && <button type="button" className="ghost"
              disabled={!!changes?.dirty || !canSend}
              onClick={() => restore(item.revision)}>{item.revision===source.published_revision
                ? "Вернуть опубликованные данные" : "Восстановить"}</button>}
          </div>)}
          {changes?.dirty && <p>Сохраните изменения или отмените их перед восстановлением.</p>}
        </div>}
      </div>}
    </div>
    <div className="te-footer">
      {choosing && <p role="status">Примените кадр, чтобы продолжить. Изменения увидите только вы.</p>}
      {error && <p role="alert">{error}</p>}
      {(!source && error || conflict) && <button type="button" className="ghost" disabled={!!busy}
        onClick={() => retry(value => value + 1)}>
        {conflict ? "Сбросить правки и загрузить последнюю редакцию" : "Повторить"}</button>}
      {restoring != null && !conflict ? <>
        <p>{restoring === (source?.published_revision??0) ? "Вернуть опубликованные данные?"
          : restoring===0 ? "Создать черновик исходной записи?"
          : "Создать новый черновик из редакции " + restoring + "?"} История сохранится.</p>
        <div className="te-actions">
          <button type="button" className="ghost" disabled={!!busy} onClick={() => restore(undefined)}>Назад</button>
          <button type="button" className="primary" disabled={!!busy}
            onClick={() => void send("save",restoring)}>Подтвердить восстановление</button>
        </div>
      </> : !choosing && source && <>
        <div className="te-help" role="status" id="te-help">
          {saveHint && <p>{saveHint}</p>}
          {publishHint && publishHint !== saveHint && <p>{publishHint}</p>}
        </div>
        <div className="te-actions te-publish">
        <button type="button" className="ghost" disabled={busy==="save" || busy==="publish"} onClick={close}>
          {saved && !changes?.dirty || frozen ? "Закрыть" : "Отменить изменения"}</button>
        <button type="button" className="ghost" aria-describedby="te-help" title={blocked || undefined}
          disabled={!canSend} onClick={() => void send("preview")}>
          {busy === "preview" ? "Проверяем MP3…" : "Предпросмотр ID3"}</button>
        <button type="button" className={changes?.dirty ? "primary" : "ghost"}
          aria-describedby="te-help" title={saveHint || undefined} disabled={!canSend || !!saveHint}
          onClick={() => void send("save")}>{busy === "save" ? "Сохраняем…" : "Сохранить черновик"}</button>
        <button type="button" className={changes?.dirty ? "ghost" : "primary"}
          aria-describedby="te-help" title={publishHint || undefined} disabled={!canRefresh || !!publishHint}
          onClick={() => void publication(true)}>{busy === "publish" ? "Отправляем…" : "Опубликовать изменения"}</button>
        </div></>}
    </div>
  </dialog>
}
