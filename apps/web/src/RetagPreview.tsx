import { useEffect, useRef, useState, type FormEvent } from "react"
import { RequestError, type Session, explain } from "./api"

type Cover = {id:string, width:number, height:number, created_at:string}
type Options = {sha256:string, title:string, description:string, covers:Cover[]}
type Field = {frame:string, label:string, value:string}
export type Preview = {
  mode:"preview_only", mpeg_unchanged:boolean, source_sha256:string, prepared_sha256:string, mpeg_sha256:string,
  size_bytes:number, duration_seconds:number, fields:Field[],
  cover?:{mime:string, base64:string, size_bytes:number, sha256:string} | null,
}

function message(error: unknown) {
  if (error instanceof RequestError) {
    if (error.code === "retag_stale") return "Исходная версия изменилась. Обновите данные для проверки."
    if (error.code === "retag_unavailable" || error.code === "preview_unavailable")
      return "Для этой версии просмотр тегов недоступен."
    if (error.status === 413) return "Подготовленный файл превышает действующие лимиты."
  }
  return explain(error)
}

export function RetagResult({result}: {result:Preview}) {
  const jpeg = result.cover
  const image = jpeg?.mime === "image/jpeg" && jpeg.base64.length <= 240_004 &&
    /^[A-Za-z0-9+/]+={0,2}$/.test(jpeg.base64) ? "data:image/jpeg;base64," + jpeg.base64 : undefined
  return <section aria-label="Результат проверки ID3">
    <p role="status">{result.mpeg_unchanged ? "MPEG-данные совпадают." : ""} Размер {result.size_bytes} байт.</p>
    {image && <img className="zrd-art-cover zrd-id3-art" src={image} alt="Обложка, встроенная в ID3"/>}
    <dl className="zrd-metadata">
      <div><dt>SHA-256 исходного MP3</dt><dd><code>{result.source_sha256}</code></dd></div>
      <div><dt>SHA-256 подготовленного MP3</dt><dd><code>{result.prepared_sha256}</code></dd></div>
      <div><dt>SHA-256 MPEG-данных</dt><dd><code>{result.mpeg_sha256}</code></dd></div>
      {result.fields.map((field, index) => <div key={field.label+index}>
        <dt>{field.label}</dt><dd>{field.value}</dd>
      </div>)}
    </dl>
  </section>
}

export function RetagPreview({session, version}: {session:Session, version:string}) {
  const [open, show] = useState(false)
  const [options, load] = useState<Options>()
  const [result, receive] = useState<Preview>()
  const [title, name] = useState("")
  const [description, describe] = useState("")
  const [cover, choose] = useState("")
  const [busy, wait] = useState(false)
  const [reload, retry] = useState(0)
  const [error, fail] = useState("")
  const generation = useRef(0)
  const path = "studio/retag/" + encodeURIComponent(version)
  useEffect(() => {
    const request = ++generation.current
    load(undefined)
    receive(undefined)
    fail("")
    wait(false)
    choose("")
    if (open) session.api<Options>(path).then(value => {
      if (request === generation.current) {
        load(value)
        name(value.title)
        describe(value.description)
      }
    }).catch(err => {if (request === generation.current) fail(message(err))})
    return () => {generation.current++}
  }, [open, path, session.api, reload])

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!options || busy || !title.trim()) return
    const form = new FormData(event.currentTarget)
    const request = generation.current
    wait(true)
    receive(undefined)
    fail("")
    try {
      const prepared = await session.api<Preview>(path + "/preview", "POST", {
        expected_sha256:options.sha256, title:title.trim(), description,
        ...(cover ? {cover,rights_cover:form.has("rights_cover")} : {}),
      })
      if (request === generation.current) receive(prepared)
    } catch (err) {
      if (request === generation.current) fail(message(err))
    } finally {
      if (request === generation.current) wait(false)
    }
  }

  return <section className="settings">
    <button className="ghost" type="button" aria-expanded={open} onClick={() => show(!open)}>
      {open ? "Закрыть проверку тегов" : "Проверить изменения ID3"}</button>
    {open && <>
      <p>Подготовка показывает записанные теги и обложку. Для замены файла в фонотеке требуется отдельное разрешение.</p>
      {options ? <form className="mz-form" onSubmit={prepare}>
        <label>Название<input value={title} onChange={event => name(event.target.value)} maxLength={160}
          required disabled={busy}/></label>
        <label className="mz-wide">Описание<textarea value={description} onChange={event => describe(event.target.value)}
          maxLength={1000} rows={3} disabled={busy}/></label>
        <label>Обложка<select value={cover} onChange={event => choose(event.target.value)} disabled={busy}>
          <option value="">Текущая</option><option value="standard">Стандартная RADIO ZRD</option>
          {options.covers.map(item => <option value={item.id} key={item.id}>
            {item.width} × {item.height} · {new Date(item.created_at).toLocaleString("ru-RU")}</option>)}
        </select></label>
        {cover && cover !== "standard" && <label className="tr-check" key={cover}>
          <input type="checkbox" name="rights_cover" disabled={busy} required/>Подтверждаю право на обложку.</label>}
        <button className="primary" disabled={busy}>{busy ? "Проверяем MP3…" : "Подготовить предпросмотр"}</button>
      </form> : !error && <p role="status">Загружаем данные версии…</p>}
      {error && <div role="alert">{error} <button type="button" className="ghost" disabled={busy}
        onClick={() => retry(value => value + 1)}>Обновить данные</button></div>}
      {result && <RetagResult result={result}/>}
    </>}
  </section>
}
