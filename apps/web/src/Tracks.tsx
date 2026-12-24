import {TopButton} from "./Editorial"
import {useNotice} from "./noticeFocus"
import { useEffect, useRef, useState } from "react"
import { ArrowLeft, ArrowRight, Check, CircleAlert, FileAudio, RefreshCw, Upload } from "lucide-react"
import { RequestError, type Session, explain } from "./api"
import { ArtworkPicker, ArtworkView } from "./Artwork"
import { ContributorEditor, LabelPicker, MetadataView, blankContributor, uniqueLabels,
  type Contributor, type Dictionary, type TrackDetails } from "./TrackDetails"
import { StudioAdmin, StudioTrackActions } from "./StudioAdmin"
import { PublicationQueue } from "./PublicationQueue"
import { readUploadDraft, writeUploadDraft } from "./uploadDraft"
import "./tracks.css"

import {claims, MaterialRights, type Rights} from "./MaterialRights"
type Props = {session: Session, reauthorize?: () => Promise<void>}
import {inspectMp3,type Tags} from "./mp3Inspection"

type UploadProps = Props & {previousTrack?: string}
type Pair = {genre: string, style: string}
type Options = {
  artist: string, genres: {name: string, styles: string[]}[], recent?: Pair[],
  max_file_bytes: number, max_storage_bytes?: number, max_duration_seconds: number, max_image_bytes?: number,
  studio?: boolean, dictionary?: Dictionary, keys?: string[], city?: string,
  moderation_messages?: boolean, cancel_enabled?: boolean, rights_revision?:string,
  versions?: boolean, previous_track?: {id:string, title:string, artist:string, genre:string, style:string, version_no:number}
}
type Card = Pair & {title: string, artist: string}
type Draft = Card & {used_ai:boolean,ai_origin?:string,ai_parts?:string[],ai_tools?:string,request_id: string, rights_music: true, rights_radio: true, details?: TrackDetails}
type Result = {status: "pending" | "processing" | "uncertain" | "approved" | "rejected", size_bytes?: number}
type Admission = {upload_id: string, status: "draft" | "cancelled" | Result["status"]}
type Attempt = Partial<Card> & {
  rights_requirements?:{vocal:boolean,customCover:boolean},
  upload_id?: string, status: Admission["status"] | "missing", size_bytes?: number | null
}
import { type AI, AiBadge, AiChoice, AiQueue } from "./AiBadge"
import { stopLibrary } from "./Library"
export type Track = Card & AI & {
  upload_id: string, status: "pending" | "approved" | "rejected",
  self: boolean, size_bytes: number, duration_seconds: number, details?: TrackDetails | null,
  author?: string, version_no?: number, owner_id?: string, track_version_id?: string,
  rights_music?: boolean, rights_radio?: boolean,
  broadcast_allowed?: boolean, messages?: ModerationMessage[]
}
type ModerationMessage = {
  id: string, kind: "clarification" | "answer" | "rejected", message: string, created_at: string
}
const labels = {pending: "На проверке", approved: "Одобрено", rejected: "Отклонено"}
const messageLabels = {
  clarification: "Запрошены уточнения", answer: "Ответ автора", rejected: "Причина отклонения"
}
const confirmations = {
  pending:"Трек на модерации", approved:"Трек одобрен", rejected:"Трек отклонён",
  processing:"Сервер обрабатывает трек", uncertain:"Доставка не подтверждена"
}
const reasons: Record<string,string> = {
  invalid_metadata:"Проверьте поля карточки. Уберите служебные символы и закрытые данные.",
  rights_required:"Уточните права на материалы и условия размещения этой версии.",
  rights_changed:"Изменились условия размещения. Переоткройте приложение.",
  rights_unavailable:"Не удаётся сохранить подтверждения прав. Попробуйте позже.",
  version_migration:"Загрузка новой версии пока недоступна.",
  storage_too_large:"Подготовленный MP3 превышает лимит хранилища. Упростите обложку или выберите более короткую версию.",
  upload_quota:"Дневной лимит загрузок исчерпан.",
  upload_uncertain:"Сервер пока не подтвердил доставку. Проверьте статус этой заявки.",
  upload_claimed:"Заявка уже принята в обработку. Проверьте её статус.",
  ai_rollout:"Сервер обновляется. Повторите отправку после обновления.",
  ai_answer_required:"Для этой заявки не указано использование ИИ. Отмените заявку и ответьте на вопрос заново.",
  upload_processing:"Сервер уже обрабатывает этот трек.",
  upload_cancelled:"Отправка остановлена до приёма MP3.",
  upload_interrupted:"Передача MP3 прервалась. Проверьте статус заявки и повторите при необходимости.",
  duplicate_audio:"Эта аудиозапись уже загружена или обрабатывается.",
  request_conflict:"Номер заявки уже связан с другой карточкой.",
  fingerprint_unavailable:"Не удалось проверить аудиоотпечаток. Попробуйте позже.",
  reviewed:"Трек уже рассмотрен. Обновите список.",
  clarification_pending:"Дождитесь ответа автора на запрос уточнений.",
  clarification_closed:"Запрос уже закрыт. Обновите список.",
  moderation_message_required:"Введите от 3 до 1000 символов.",
  queue_full:"Очередь исполнителя заполнена. Повторите после выхода его треков в эфир."
}
const steps = ["Жанр и стиль", "Карточка", "Аудиофайл"]
const studioSteps = ["Музыка", "Характеристики", "Авторы и права", "Обложка", "Аудиофайл"]
const emptyDetails = {
  city: "", genres: [] as string[], styles: [] as string[], subgenres: [] as string[], tags: [] as string[], description: "",
  bpm: "", key: "", instrumental: "", released: "", album: "", release_date: "",
  links: "", composer: "", lyricist: "", cover: null as string | null, rights_cover: false
}
const id = /^[a-zA-Z0-9_-]{1,128}$/
function mb(bytes: number) {
  return (bytes / 1_000_000).toLocaleString("ru", {maximumFractionDigits: 2}) + " МБ"
}
function duration(seconds: number) {
  return Math.floor(seconds/60) + ":" + String(Math.floor(seconds%60)).padStart(2,"0")
}

function failure(err: unknown) {
  if (err instanceof RequestError) {
    if (err.code && Object.hasOwn(reasons,err.code)) return reasons[err.code]
    if (err.status === 401) return "Сессия истекла. Подтвердите вход заново."
    if (err.status === 403) return "Недостаточно прав для этого действия."
    if (err.status === 413) return "Файл превышает лимит. Выберите MP3 меньшего размера."
    if (err.status === 415) return "Нужен файл MP3 с постоянным битрейтом 320 кбит/с."
    if (err.code === "idempotency_conflict") return "Номер заявки уже занят. Проверьте состояние трека."
  }
  return explain(err)
}

function Layout({title,children}: {title:string,children: React.ReactNode}) {
  return <main className="shell tr-page">
    <a className="tr-back" href="#"><ArrowLeft size={17}/>На главную</a>
    <h1>{title}</h1>
    {children}
  </main>
}

function Choices({title,value,options,update,disabled}: {
  title: string, value: string, options: string[], update:(text:string)=>void, disabled?:boolean
}) {
  const match = options.filter(s => s.toLowerCase().includes(value.trim().toLowerCase()))
  return <div className="tr-field">
    <label>{title}
      <input type="text" aria-label={title} maxLength={80} value={value} onChange={e => update(e.target.value)}
        placeholder="Найти или написать свой вариант" autoComplete="off" disabled={disabled}/>
    </label>
    {!disabled && match.length > 0 && <div className="tr-picks">
      {match.map(text => <button key={text} className="ghost" aria-pressed={text === value}
        onClick={() => update(text)}>{text}</button>)}
    </div>}
  </div>
}

function LoginAgain({reauthorize}: Pick<Props,"reauthorize">) {
  const [busy, wait] = useState(false)
  const [error, fail] = useState("")
  return reauthorize ? <>
    <button className="ghost" disabled={busy} onClick={async () => {
      wait(true)
      try { await reauthorize() } catch (e) { fail(explain(e)) } finally { wait(false) }
    }}>{busy ? "Проверяем вход…" : "Войти повторно"}</button>
    {error && <p role="alert">{error}</p>}
  </> : <p>Откройте Mini App заново.</p>
}

function draftScope({session, previousTrack}: UploadProps) {
  return session.accountId && previousTrack ? session.accountId + "_" + previousTrack : session.accountId
}

export function TrackUpload(props: UploadProps) {
  return <TrackUploadFlow key={draftScope(props) || "session"} {...props}/>
}

function TrackUploadFlow({session,reauthorize,previousTrack}: UploadProps) {
  const scope = draftScope({session, previousTrack})
  const [saved] = useState(() => readUploadDraft(scope))
  const [options, configure] = useState<Options>()
  const [retry, refresh] = useState(0)
  const [step, go] = useState(0)
  const [genre, setGenre] = useState(saved?.genre || "")
  const [style, setStyle] = useState(saved?.style || "")
  const [artist, setArtist] = useState(saved?.artist || "")
  const [title, setTitle] = useState(saved?.title || "")
  const [origin,markAI]=useState<"none"|"partial"|"full">()
  const [parts,setParts]=useState<string[]>([])
  const usedAI=origin===undefined?undefined:origin!=="none"
  const [aiTools, setTools] = useState("")
  const [music, rights] = useState(false)
  const [radio, broadcast] = useState(false)
  const [details, setDetails] = useState({...emptyDetails, city:saved?.city || "", bpm:saved?.bpm || "",
    key:saved?.key || "", instrumental:saved?.instrumental || "", released:saved?.released || (location.hash==="#upload/release"?"yes":location.hash==="#upload/demo"?"no":""),
    cover:saved?.cover ?? null})
  const [composerEntries, setComposers] = useState((saved?.composers.length ? saved.composers : [""]).map(blankContributor))
  const [lyricistEntries, setLyricists] = useState((saved?.lyricists.length ? saved.lyricists : [""]).map(blankContributor))
  const [performerEntries, setPerformers] = useState((saved?.performers ?? []).map(blankContributor))
  const [customKey, setCustomKey] = useState(saved?.customKey || "")
  const [imagePending, setImagePending] = useState(false)
  const [file, choose] = useState<File>()
  const [scanning,scan] = useState(false)
  const [id3,readTags]=useState<Tags>()
  const reading=useRef(0)
  const edited=useRef({artist:!!saved?.artist||!!previousTrack,title:false})
  function changeArtist(value:string){
    edited.current.artist=true
    setArtist(value)
  }
  function changeTitle(value:string){
    edited.current.title=true
    setTitle(value)
  }
  const [confirmed, confirm] = useState(false)
  const [evidence,setEvidence] = useState<Rights>({})
  const [progress, report] = useState(0)
  const [busy, wait] = useState(false)
  const [result, done] = useState<Result>()
  const [error, fail] = useState("")
  const [expired, sign] = useState(false)
  const [locked, lock] = useState(!!saved?.attemptId)
  const [attemptId, rememberAttempt] = useState(saved?.attemptId)
  const [admission, admit] = useState<string>()
  const [requirements,setRequirements]=useState<Attempt["rights_requirements"]>()
  const [restoring, restore] = useState(!!saved?.attemptId)
  const [checking, setChecking] = useState(false)
  const [notice, note] = useState(saved && !saved.attemptId
    ? "Обязательные поля черновика восстановлены. Подтвердите права заново." : "")
  const [revision, reset] = useState(0)
  const pending = useRef<Draft | null>(null)
  const request = useRef<AbortController | null>(null)
  const statusRequest = useRef(false)
  const recovered = useRef(false)
  const input = useRef<HTMLInputElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const studio = options?.studio === true
  const labelsForSteps = studio ? studioSteps : steps
  const fileStep = labelsForSteps.length - 1
  const detail = <K extends keyof typeof emptyDetails>(key: K, value: (typeof emptyDetails)[K]) =>
    setDetails(old => ({...old, [key]:value}))
  const genres = options?.genres ?? []
  const group = genres.find(row => row.name.toLowerCase() === genre.trim().toLowerCase())
  const hasPair = !!(genre.trim() && style.trim())
  const bpmAbsent = details.bpm === "unknown" || details.bpm === "not_applicable"
  const bpm = bpmAbsent || !details.bpm ? null : Number(details.bpm)
  const bpmState = bpmAbsent ? (details.bpm === "unknown" ? "unknown" : "not_applicable") : "known"
  const keyMode = details.key === "unknown" || details.key === "not_applicable" ||
    details.key === "manual" || details.key === "camelot" ? details.key : "notation"
  const key = keyMode === "manual" || keyMode === "camelot" ? customKey.trim()
    : keyMode === "notation" ? details.key : null
  const keyReady = keyMode === "camelot" ? /^(?:[1-9]|1[0-2])[AB]$/.test(key ?? "")
    : keyMode === "manual" ? !!key : !!details.key
  const musicInfo = hasPair && !!(artist.trim() && title.trim() && details.city.trim())
  const characteristics = !!(details.bpm && (bpm === null || (bpm > 0 && bpm <= 999)) &&
    keyReady && details.instrumental && details.released)
  const complete = (entries: Contributor[]) => entries.every(person => person.name.trim() &&
    person.links.other.filter(link => link.trim()).length <= 3 &&
    person.links.other.every(link => link.trim().length <= 256)) &&
    new Set(entries.map(person => person.name.trim().toLocaleLowerCase())).size === entries.length
  const credits = complete(composerEntries) && (details.instrumental === "yes" || complete(lyricistEntries)) &&
    complete(performerEntries) && music && radio
  const hasCover = !!(details.cover && (details.cover === "standard" || details.rights_cover) && !imagePending)
  const validSteps = studio ? [musicInfo,characteristics,credits,hasCover]
    : [hasPair, hasPair && !!(artist.trim() && title.trim() && music && radio)]
  const target = options?.versions === true && options.previous_track?.id === previousTrack
    ? options.previous_track : undefined
  const hasCard = validSteps.every(Boolean) && (!previousTrack || !!target)
  const canSend = (hasCard || !!admission) && (!previousTrack || !!target)
  const rightsScope=options?.rights_revision ? {revision:options.rights_revision,
    vocal:admission?requirements?.vocal!==false:details.instrumental!=="yes",
    customCover:admission?requirements?.customCover!==false:!!details.cover && details.cover!=="standard"} : undefined
  const agreement=rightsScope?claims(rightsScope,evidence):undefined
  const agreed=!rightsScope || !!agreement
  const validFile = !!(options && file && file.size && file.size <= options.max_file_bytes && /\.mp3$/i.test(file.name))
  function persist(nextAttempt = attemptId) {
    writeUploadDraft(scope, {
      artist, title, genre, style, city:details.city, bpm:details.bpm, key:details.key, customKey,
      instrumental:details.instrumental, released:details.released, cover:details.cover,
      composers:composerEntries.map(person => person.name), lyricists:lyricistEntries.map(person => person.name),
      performers:performerEntries.map(person => person.name), attemptId:nextAttempt,
    })
  }
  useEffect(() => {
    if (result && Object.hasOwn(labels,result.status)) {
      writeUploadDraft(scope)
    } else if (options && (title || genre || style || attemptId || (artist && artist !== options.artist) ||
        (details.city && details.city !== options.city))) persist()
  }, [scope, options, artist, title, genre, style, details, customKey, composerEntries,
      lyricistEntries, performerEntries, attemptId, result])
  useEffect(() => {
    if (!session.me.city_id) return
    let active = true
    sign(false)
    fail("")
    const suffix = previousTrack ? "?" + new URLSearchParams({previous_track:previousTrack}) : ""
    session.api<Options>("uploads/options" + suffix).then(settings => {
      if (!active) return
      if (!Number.isSafeInteger(settings?.max_file_bytes) || settings.max_file_bytes <= 0 ||
          !Number.isSafeInteger(settings.max_duration_seconds) || settings.max_duration_seconds <= 0 ||
          !Array.isArray(settings.genres) || settings.genres.some(row => typeof row?.name !== "string" ||
            !Array.isArray(row.styles) || row.styles.some(s => typeof s !== "string")))
        throw new RequestError(502, "Не удалось получить правила загрузки.")
      if (previousTrack && (settings.studio !== true || settings.versions !== true ||
          settings.previous_track?.id !== previousTrack)) {
        throw new RequestError(409,reasons.version_migration,undefined,"version_migration")
      }
      configure(settings)
      const previous = previousTrack ? settings.previous_track : undefined
      setArtist(old => old || previous?.artist || settings.artist || "")
      setTitle(old => old || previous?.title || "")
      setGenre(old => old || previous?.genre || "")
      setStyle(old => old || previous?.style || "")
      setDetails(old => ({...old, city: old.city || settings.city || ""}))
    }).catch(err => {
      if (active) { fail(failure(err)); sign(err instanceof RequestError && err.status === 401) }
    })
    return () => { active = false }
  }, [session,retry,revision,previousTrack])
  useEffect(() => {
    if (!options || recovered.current || !saved?.attemptId) return
    recovered.current = true
    if (options.cancel_enabled) void checkAttempt(saved.attemptId)
    else {restore(false); lock(false); rememberAttempt(undefined)}
  }, [options])
  useEffect(() => () => {
    request.current?.abort()
    request.current = null
  }, [])
  useEffect(() => { if (step || result) heading.current?.focus() }, [step,result])
  function move(to: number) {
    if (locked || busy || scanning || validSteps.slice(0,to).some(valid => !valid)) return
    if (to !== fileStep) setEvidence({})
    fail("")
    confirm(false)
    go(to)
  }
  function populate(tags:Tags,automatic=false){
    // File.arrayBuffer can finish after a manual edit. Preserve even an intentional clear.
    const manual={...edited.current}
    if(tags.title&&(!automatic||!manual.title))
      setTitle(current=>current.trim()?current:tags.title!)
    if(tags.artist&&(!automatic||!manual.artist))
      setArtist(current=>!current.trim()||(!manual.artist&&current===options?.artist)?tags.artist!:current)
    if(tags.composer)setComposers(old=>old.some(entry=>entry.name.trim())?old:[blankContributor(tags.composer!)])
    if(tags.lyricist)setLyricists(old=>old.some(entry=>entry.name.trim())?old:[blankContributor(tags.lyricist!)])
    setDetails(old=>({...old,album:old.album||tags.album||"",
      bpm:old.bpm||(tags.bpm&&/^\d{1,3}(\.\d{1,2})?$/.test(tags.bpm)&&Number(tags.bpm)>0?tags.bpm:""),
      release_date:old.release_date||(tags.date&&/^\d{4}-\d\d-\d\d$/.test(tags.date)?tags.date:""),
      key:old.key||(tags.key?"manual":"")}))
    if(tags.key&&!details.key)setCustomKey(old=>old||tags.key!)
  }
  async function selectFile(next?: File,early=false) {
    if (!next || !options || busy || (locked && !admission)) return
    const attempt=++reading.current
    readTags(undefined);scan(false)
    setEvidence({})
    confirm(false)
    choose(undefined)
    if (!/\.mp3$/i.test(next.name) || !next.size) return fail("Выберите непустой файл .mp3.")
    if (next.size > options.max_file_bytes) return fail("Размер файла превышает " + mb(options.max_file_bytes) + ".")
    fail("")
    if(options.max_storage_bytes!==undefined||early||next.size>19_487_990){
      scan(true)
      try{
        const data=new Uint8Array(await next.arrayBuffer())
        if(attempt!==reading.current)return
        const {tags}=inspectMp3(data,options.max_storage_bytes??20_000_000,Math.min(480,options.max_duration_seconds))
        if(!admission){
          readTags(tags)
          if(early)populate(tags,true)
        }
      }catch(err){
        if(attempt===reading.current)fail(err instanceof Error?err.message:"Не удалось прочитать MP3. Выберите файл повторно.")
        return
      }finally{if(attempt===reading.current)scan(false)}
    }
    choose(next)
  }
  function showReceipt(receipt: Result) {
    if (!receipt || !Object.hasOwn(confirmations,receipt.status)) throw new Error()
    done(receipt)
    if (options?.cancel_enabled || Object.hasOwn(labels,receipt.status)) {
      choose(undefined)
      confirm(false)
      admit(undefined)
    }
    if (Object.hasOwn(labels,receipt.status)) {
      pending.current = null
      rememberAttempt(undefined)
      writeUploadDraft(scope)
    }
  }
  function showAttempt(found: Attempt, afterCancel = false) {
    if (found?.status === "missing" || found?.status === "cancelled") {
      rememberAttempt(undefined)
      pending.current = null
      admit(undefined)
      done(undefined)
      lock(false)
      confirm(false)
      choose(undefined)
      if (found.status === "missing" && !afterCancel) {
        go(0)
        note("Отправленная заявка не найдена. Черновик можно заполнить и отправить заново.")
      } else {
        if (!hasCard) go(0)
        note("Отправка остановлена до приёма MP3. Можно заново выбрать файл.")
      }
      return
    }
    if (!found?.upload_id || !id.test(found.upload_id)) throw new Error()
    if (found.artist) setArtist(found.artist)
    if (found.title) setTitle(found.title)
    if (found.genre) setGenre(found.genre)
    if (found.style) setStyle(found.style)
    if (found.status === "draft") {
      done(undefined)
      setRequirements(found.rights_requirements)
      admit(found.upload_id)
      lock(true)
      go(fileStep)
      note("Заявка на сервере найдена. При необходимости заново выберите тот же MP3.")
    } else {
      showReceipt({status:found.status, size_bytes:found.size_bytes ?? undefined})
      if (afterCancel) note("Сервер уже принял файл. Отмена отправки недоступна.")
    }
  }
  async function checkAttempt(key: string, method: "GET" | "DELETE" = "GET") {
    if (statusRequest.current) return
    statusRequest.current = true
    setChecking(true)
    fail("")
    note("")
    try {
      showAttempt(await session.api<Attempt>("uploads/attempts/" + key, method), method === "DELETE")
    } catch (err) {
      sign(err instanceof RequestError && err.status === 401)
      fail(method === "DELETE" && !(err instanceof RequestError && err.status === 401)
        ? "Сервер не подтвердил отмену. Проверьте статус этой заявки или повторите отмену."
        : failure(err))
    } finally {
      restore(false)
      statusRequest.current = false
      setChecking(false)
    }
  }
  function cancel() {
    if (!attemptId || statusRequest.current) return
    request.current?.abort()
    request.current = null
    wait(false)
    void checkAttempt(attemptId, "DELETE")
  }
  async function send() {
    if (scanning || (usedAI === undefined && !admission) || !canSend || !validFile || !file || !confirmed || request.current || statusRequest.current ||
          result || !session.upload || !agreed) return
    const controller = new AbortController()
    request.current = controller
    wait(true)
    lock(true)
    fail("")
    note("")
    report(0)
    const requestId = pending.current?.request_id ?? attemptId ?? crypto.randomUUID()
    if (options?.cancel_enabled && !attemptId) {
      rememberAttempt(requestId)
      persist(requestId)
    }
    try {
      const cleanCredits = (entries: Contributor[]) => entries.map(({name,links}) => ({
        name:name.trim(), links:{
          vk:links.vk?.trim() || null, telegram:links.telegram?.trim() || null,
          website:links.website?.trim() || null,
          other:[...new Set(links.other.map(link => link.trim()).filter(Boolean))]
        }
      }))
      const composers = cleanCredits(composerEntries)
      const lyricists = details.instrumental === "yes" ? [] : cleanCredits(lyricistEntries)
      const performers = cleanCredits(performerEntries.length ? performerEntries : [blankContributor(artist.trim())])
      const restored = options?.cancel_enabled && !!admission && pending.current === null
      const body = restored ? undefined : pending.current ??= {
        used_ai:usedAI!,ai_origin:origin,ai_parts:usedAI?parts:[], ...(usedAI && aiTools.trim() ? {ai_tools:aiTools.trim()}:{}),
        request_id: requestId, artist:artist.trim(), title:title.trim(),
        genre:genre.trim(), style:style.trim(), rights_music:true, rights_radio:true,
        ...(studio && details.cover ? {details: {
          genres:uniqueLabels([genre,...details.genres]), styles:uniqueLabels([style,...details.styles]),
          tags:details.tags, ...(details.subgenres.length?{subgenres:details.subgenres}:{}), city:details.city.trim(), description:details.description.trim(),
          bpm, bpm_state:bpmState, key, key_mode:keyMode, instrumental:details.instrumental === "yes",
          released:details.released === "yes", album:details.album.trim(),
          release_date:details.released === "yes" && details.release_date ? details.release_date : null,
          links:uniqueLabels(details.links.split(/\r?\n/), 8), composer:composers[0].name,
          lyricist:lyricists[0]?.name ?? null, credits:{composers,lyricists,performers}, cover:details.cover,
          rights_cover:true as const,
          ...(target ? {previous_track:target.id} : {})
        }} : {})
      }
      // Reusing the request ID keeps both an interrupted admission and transfer idempotent.
      const attempt = body ? await session.api<Admission>("uploads", "POST", body)
        : await session.api<Attempt>("uploads/attempts/" + requestId, "GET")
      if (controller.signal.aborted) return
      if (attempt?.status === "cancelled" || attempt?.status === "missing") return showAttempt(attempt)
      if (!attempt || typeof attempt.upload_id !== "string" || !id.test(attempt.upload_id)) throw new Error()
      let receipt: Result
      if (attempt.status === "draft") {
        receipt = await session.upload({id:attempt.upload_id,audio:file,...(agreement?{rights:agreement}:{})}, controller.signal, report) as Result
      } else receipt = {status: attempt.status}
      if (controller.signal.aborted) return
      showReceipt(receipt)
    } catch (err) {
      if (controller.signal.aborted) return
      if (err instanceof RequestError && ([400,413,415,422].includes(err.status) ||
          err.code === "duplicate_audio")) {
        if (!admission) {
          pending.current = null
          rememberAttempt(undefined)
          lock(false)
        }
        confirm(false)
      }
      sign(err instanceof RequestError && err.status === 401)
      fail(failure(err))
    } finally {
      if (request.current === controller) { request.current = null; wait(false) }
    }
  }
  function restart() {
    reading.current++;readTags(undefined);scan(false)
    edited.current={artist:!!previousTrack,title:false}
    writeUploadDraft(scope)
    configure(undefined)
    pending.current = null
    rememberAttempt(undefined)
    choose(undefined)
    admit(undefined)
    note("")
    fail("")
    done(undefined)
    setGenre(""); setStyle(""); setTitle(""); setArtist("")
    setDetails(emptyDetails)
    setComposers([blankContributor()]); setLyricists([blankContributor()]); setPerformers([])
    setCustomKey("")
    setImagePending(false)
    markAI(undefined); setParts([]); setTools("")
    rights(false); broadcast(false); confirm(false)
    go(0); lock(false); reset(n => n+1)
  }
  const recoveringDraft = restoring || (!!attemptId && locked && !admission && step !== fileStep && !result)

  return <Layout title={previousTrack ? "Загрузить новую версию" : "Загрузить трек"}>
    {target && <p>Композиция «{target.title}» · текущая версия {target.version_no}. После одобрения новой версии
      предыдущая сохранится в истории вместе с отзывами и оценками.</p>}
    <div className="tr-format">
      <strong>ТОЛЬКО MP3 320 КБИТ/С · ДО 24 МБ</strong>
      <p>MP3, CBR 320 кбит/с, до 24 МБ, до 8 минут</p>
      <p>Стерео · 44,1 или 48 кГц</p>
      <p>Старые теги и изображения удаляются. MP3 с новой обложкой и тегами должен помещаться в {new Intl.NumberFormat("ru-RU").format(options?.max_storage_bytes??20000000)} байт.</p>
      {options && (options.max_file_bytes !== 24000000 || options.max_duration_seconds !== 480) && <p>Лимиты этой загрузки · {mb(options.max_file_bytes)} · {duration(options.max_duration_seconds)}</p>}
    </div>
    {!session.me.city_id ? <p role="alert">Сначала выберите город.</p> : <>
      {!options && !error && <p role="status">Получаем условия загрузки…</p>}
      {options && !result && !recoveringDraft && <ol className="tr-steps">
        {labelsForSteps.map((label,i) => <li key={i} aria-current={i===step ? "step" : undefined}>
          <span>{i<step ? <Check size={16}/> : i+1}</span><b>{label}</b>
        </li>)}
      </ol>}
      {options && <section className="tr-panel">
        <h2 tabIndex={-1} ref={heading}>{result ? confirmations[result.status] :
          recoveringDraft ? "Восстанавливаем заявку" : labelsForSteps[step]}</h2>
        {notice && <p role="status">{notice}</p>}
        {result ? <>
          <p>{artist} — {title}</p>
          {Object.hasOwn(labels,result.status) ? <>
            {result.status === "pending" && <p role="status">Заявка принята{result.size_bytes ? " · " + mb(result.size_bytes) : ""}. Для эфира нужно одобрение.</p>}
            <button className="ghost" onClick={restart}>Загрузить ещё один трек</button>
          </> : <>
            <p role="status">Проверьте статус этой заявки позже. Повторно отправлять файл не нужно.</p>
            {attemptId ? <button className="ghost" disabled={checking || expired}
              onClick={() => void checkAttempt(attemptId)}>Проверить статус заявки</button>
              : <button className="ghost" onClick={() => {done(undefined); fail("")}}>К заявке</button>}
          </>}
          {["admin","owner"].includes(session.me.role) && <a className="tr-link" href="#moderation">Открыть модерацию</a>}
        </> : recoveringDraft ? <>
          {checking && <p role="status">Уточняем состояние заявки на сервере…</p>}
          {attemptId && <button className="ghost" disabled={checking || expired}
            onClick={() => void checkAttempt(attemptId)}>Проверить статус заявки</button>}
        </> : <>
          {step === 0 && <>
            <p>Укажите оба направления до выбора MP3.</p>
            {!!options.recent?.length && <div className="tr-picks">
              <small>НЕДАВНИЕ</small>
              {options.recent.map((pair,i) => <button className="ghost" key={i}
                onClick={() => { setGenre(pair.genre); setStyle(pair.style) }}>{pair.genre} · {pair.style}</button>)}
            </div>}
            {studio && <>
              <label>Исполнитель или коллектив<input type="text" value={artist} maxLength={160} name="artist"
                onChange={e => changeArtist(e.target.value)}/></label>
              <label>Название композиции<input type="text" value={title} maxLength={160} name="title"
                onChange={e => changeTitle(e.target.value)}/></label>
              <label>Город<input type="text" maxLength={128} value={details.city}
                onChange={e => detail("city", e.target.value)}/></label>
            </>}
            <Choices title="Жанр" value={genre} options={options.dictionary?.genres ?? genres.map(row => row.name)}
              update={text => {
                if (text !== genre) {setStyle(""); detail("styles", [])}
                setGenre(text)
              }}/>
            <Choices title="Стиль" value={style} options={group?.styles ?? options.dictionary?.styles ?? []}
              update={setStyle} disabled={!genre.trim()}/>
            {studio && <>
              <LabelPicker name="Дополнительные жанры" available={options.dictionary?.genres ?? []}
                values={details.genres} change={values => detail("genres", values)} limit={11}/>
              <LabelPicker name="Дополнительные стили" available={options.dictionary?.styles ?? []}
                values={details.styles} change={values => detail("styles", values)} limit={11}/>
              <LabelPicker name="Поджанры" available={[]} values={details.subgenres} change={values=>detail("subgenres",values)}/>
            </>}
          </>}
          {scanning&&<p id="mp3-scan" role="status">Проверяем кадры MP3 и размер для хранения…
            Дождитесь окончания проверки, чтобы перейти к другому шагу или отправить файл.</p>}
          {studio&&step===0&&hasPair&&<div className="tr-warning">
            <label>Заполнить из тегов MP3<input type="file" accept=".mp3,audio/mpeg" disabled={scanning||busy||locked}
              onChange={e=>{void selectFile(e.target.files?.[0],true);e.target.value=""}}/></label>
            <p>Файл читается на устройстве. Проверьте имя, название, авторов и остальные поля перед отправкой.</p>
            {file&&<p>{file.name} · {mb(file.size)}</p>}
          </div>}
          {step === 1 && !studio && <>
            <p>{genre} · {style}</p>
            <label>Исполнитель или коллектив<input type="text" value={artist} maxLength={160} name="artist"
              onChange={e => changeArtist(e.target.value)}/></label>
            <label>Название композиции<input type="text" value={title} maxLength={160} name="title"
              onChange={e => changeTitle(e.target.value)}/></label>
            <label className="tr-check"><input type="checkbox" checked={music}
              onChange={e => rights(e.target.checked)}/>У меня есть права на размещение композиции.</label>
            <label className="tr-check"><input type="checkbox" checked={radio}
              onChange={e => broadcast(e.target.checked)}/>Разрешаю первый и повторные эфиры на RADIO ZRD.</label>
          </>}
          {step === 1 && studio && <>
            <label>BPM<input type="number" min=".01" max="999" step=".01"
              disabled={bpmAbsent} value={bpmAbsent ? "" : details.bpm}
              onChange={event => detail("bpm",event.target.value)}/></label>
            <label className="tr-check"><input type="checkbox" checked={details.bpm === "unknown"}
              onChange={event => detail("bpm",event.target.checked ? "unknown" : "")}/>BPM не определён</label>
            <label className="tr-check"><input type="checkbox" checked={details.bpm === "not_applicable"}
              onChange={event => detail("bpm",event.target.checked ? "not_applicable" : "")}/>BPM неприменим</label>
            <label>Тональность<select value={details.key}
              onChange={event => { detail("key",event.target.value); setCustomKey("") }}>
              <option value="">Выберите тональность</option><option value="unknown">Не определена</option>
              <option value="not_applicable">Неприменимо</option>
              <option value="camelot">Camelot</option><option value="manual">Ручной ввод</option>
              <optgroup label="Мажор">{options.keys?.filter(note => !note.endsWith("m"))
                .map(note => <option value={note} key={note}>{note}</option>)}</optgroup>
              <optgroup label="Минор">{options.keys?.filter(note => note.endsWith("m"))
                .map(note => <option value={note} key={note}>{note}</option>)}</optgroup>
            </select></label>
            {keyMode === "camelot" && <label>Тональность Camelot<select value={customKey}
              onChange={event => setCustomKey(event.target.value)}>
              <option value="">Выберите код</option>
              {Array.from({length:12},(_, index) => [`${index+1}A`,`${index+1}B`]).flat()
                .map(code => <option key={code} value={code}>{code}</option>)}
            </select></label>}
            {keyMode === "manual" && <label>Тональность вручную<input type="text" maxLength={80}
              value={customKey} onChange={event => setCustomKey(event.target.value)}/></label>}
            <label>Инструментал<select value={details.instrumental} onChange={e => detail("instrumental", e.target.value)}>
              <option value="">Выберите вариант</option><option value="yes">Да</option><option value="no">Нет</option>
            </select></label>
            <label>Официально выпущен<select value={details.released} onChange={e => detail("released", e.target.value)}>
              <option value="">Выберите вариант</option><option value="yes">Да</option><option value="no">Нет</option>
            </select></label>
            <label>Альбом или релиз<input type="text" value={details.album} maxLength={160}
              onChange={e => detail("album", e.target.value)}/></label>
            {details.released === "yes" && <>
              <label>Дата выпуска<input type="date" value={details.release_date}
                onChange={e => detail("release_date", e.target.value)}/></label>
              <label>Ссылки на площадки, по одной на строку<textarea rows={2} maxLength={2055} value={details.links}
                onChange={e => detail("links", e.target.value)}/></label>
            </>}
            <label>Описание<textarea rows={3} value={details.description} maxLength={1000}
              onChange={e => detail("description",e.target.value)}/></label>
            <LabelPicker name="Поисковые теги" values={details.tags} available={[]}
              change={values => detail("tags", values)}/>
          </>}
          {studio && step === 2 && <>
            <ContributorEditor label="Автор музыки" addLabel="Добавить автора музыки" entries={composerEntries}
              change={setComposers} minimum={1}/>
            {details.instrumental !== "yes" && <ContributorEditor label="Автор текста" addLabel="Добавить автора текста"
              entries={lyricistEntries} change={setLyricists} minimum={1}/>}
            <ContributorEditor label="Исполнитель" addLabel="Добавить исполнителя" entries={performerEntries}
              change={setPerformers}/>
            <label className="tr-check"><input type="checkbox" checked={music}
              onChange={e => rights(e.target.checked)}/>У меня есть права на размещение композиции.</label>
            <label className="tr-check"><input type="checkbox" checked={radio}
              onChange={e => broadcast(e.target.checked)}/>Разрешаю первый и повторные эфиры на RADIO ZRD.</label>
          </>}
          {studio && step === 3 && <>
            <ArtworkPicker key={details.cover === "standard" ? "default" : "custom"} session={session}
              kind="cover" value={details.cover} maxBytes={options.max_image_bytes} onPending={setImagePending}
              change={value => setDetails(old => ({...old, cover:value, rights_cover:false}))}/>
            <button type="button" className="ghost" disabled={imagePending} aria-pressed={details.cover === "standard"}
              onClick={() => detail("cover", details.cover === "standard" ? null : "standard")}>
              Использовать обложку RADIO ZRD</button>
            {details.cover && details.cover !== "standard" && <label className="tr-check"><input type="checkbox"
              checked={details.rights_cover} onChange={e => detail("rights_cover",e.target.checked)}/>
              У меня есть права на использование обложки.</label>}
          </>}
          {step === fileStep && canSend && <>
            <div className="tr-summary"><FileAudio size={36}/>
              <div><b>{artist} — {title}</b><p>{genre} · {style}</p></div>
            </div>
            {studio && <p>Подготовленный MP3 с тегами и обложкой · до 20 000 000 байт</p>}
            {!admission && <AiChoice origin={origin} parts={parts} changeParts={setParts} tools={aiTools} locked={locked || busy || checking}
              set={value=>{markAI(value);confirm(false)}} change={setTools}/>}
            {usedAI===undefined && !admission && <p>Сначала ответьте на вопрос об ИИ для этой версии.</p>}
            <input ref={input} hidden type="file" accept=".mp3,audio/mpeg" aria-label="Файл MP3"
              disabled={(!admission && (usedAI===undefined || locked)) || busy || checking}
              onChange={e => {selectFile(e.target.files?.[0]); e.target.value = ""}}/>
            <button className="tr-file" disabled={(!admission && (usedAI===undefined || locked)) || busy || checking}
              onClick={() => input.current?.click()}>
              <Upload size={20}/>{file ? "Заменить MP3" : "Выбрать MP3"}
            </button>
            {file && <p>{file.name} · {mb(file.size)}</p>}
            {id3&&!admission&&Object.keys(id3).length>0&&<details><summary>Теги выбранного MP3</summary>
              <p>{[id3.artist,id3.title,id3.album,id3.date,id3.genre,id3.bpm&&id3.bpm+" BPM",id3.key,id3.composer,id3.lyricist].filter(Boolean).join(" · ")}</p>
              <button type="button" className="ghost" disabled={busy||locked} onClick={()=>{populate(id3);move(0)}}>Заполнить пустые поля и проверить</button>
            </details>}
            {file && rightsScope && <MaterialRights scope={rightsScope} value={evidence} disabled={busy||checking}
              update={next=>{setEvidence(next);confirm(false)}}/>}
            <div className="tr-warning">
              <b><CircleAlert size={20}/>Реальная отправка в закрытый канал</b>
              <p>После проверки сервер отправит MP3 в технический Telegram-канал RADIO ZRD. Загрузка не запускает эфир автоматически.</p>
              <label className="tr-check"><input type="checkbox" checked={confirmed}
                disabled={!file || !agreed || (locked && !admission) || busy || checking}
                onChange={e => confirm(e.target.checked)}/>Подтверждаю отправку этого файла</label>
            </div>
            {busy && <div role="status">
              <progress max={100} value={progress}/>
              {progress === 100 ? "Сервер проверяет файл и доставку…" : "Загрузка · " + progress + "%"}
            </div>}
            {locked && !busy && !notice && <p>При повторе сначала проверим статус этой заявки.</p>}
            {!session.upload && <p role="alert">Загрузка файлов недоступна.</p>}
          </>}
          <div className="tr-actions">
            {step > 0 && !locked && <button className="ghost" disabled={busy||scanning}
              aria-describedby={scanning?"mp3-scan":undefined} onClick={() => move(step-1)}>
              <ArrowLeft size={17}/>Назад</button>}
            {step < fileStep ? <button className="primary" disabled={scanning||!validSteps[step]}
              aria-describedby={scanning?"mp3-scan":undefined}
              onClick={() => move(step+1)}>Далее<ArrowRight size={17}/></button>
              : !expired && <button className="primary"
                aria-describedby={scanning?"mp3-scan":undefined}
                disabled={scanning || (!admission && usedAI===undefined) || !validFile || !session.upload || !agreed || !confirmed || busy || checking}
                onClick={send}>{busy ? "Отправляем…" : locked ? "Проверить и повторить при необходимости" : "Отправить MP3 в закрытый канал"}</button>}
          </div>
        </>}
        {options.cancel_enabled && attemptId && !result && <>
          <button type="button" className="ghost" disabled={checking || expired} onClick={cancel}>
            {checking ? "Проверяем заявку…" : "Отменить отправку"}</button>
          {!busy && !recoveringDraft && <button type="button" className="ghost" disabled={checking || expired}
            onClick={() => void checkAttempt(attemptId)}>Проверить статус заявки</button>}
        </>}
      </section>}
      {error && <div role="alert">{error}
        {expired ? <LoginAgain reauthorize={reauthorize}/> : !options &&
          <button className="ghost" onClick={() => refresh(n => n+1)}>Обновить</button>}
      </div>}
      {options?.moderation_messages && <SubmissionModeration session={session} reauthorize={reauthorize}/>}
    </>}
  </Layout>
}

function MessageHistory({messages}: {messages: ModerationMessage[]}) {
  return <ul>{[...messages].reverse().map(item =>
    <li key={item.id}><strong>{messageLabels[item.kind]}</strong><p>{item.message}</p></li>
  )}</ul>
}

type SubmissionReview = Pick<Track, "upload_id" | "title" | "artist" | "status"> & {
  messages: ModerationMessage[]
}

function ClarificationReply({session, uploadId, message, onSaved, onError}: {
  session: Session, uploadId: string, message: ModerationMessage,
  onSaved: () => void, onError: (error: unknown) => void
}) {
  const [answer, setAnswer] = useState("")
  const [saving, wait] = useState(false)
  const request = useRef<{id: string, value: string} | null>(null)
  const sending = useRef(false)
  async function send() {
    const value = answer.trim()
    if (sending.current || value.length < 3) return
    const id = request.current?.value === value ? request.current.id : crypto.randomUUID()
    request.current = {id, value}
    sending.current = true
    wait(true)
    try {
      const saved = await session.api<{status: string}>("uploads/" + uploadId + "/clarification",
        "POST", {request_id:id, reply_to:message.id, message:value})
      if (saved?.status !== "answered") throw new RequestError(502, "Не удалось подтвердить ответ.")
      onSaved()
    } catch (error) {
      onError(error)
    } finally {sending.current = false; wait(false)}
  }
  return <>
    <label className="tr-field">Ответ на запрос уточнений
      <textarea maxLength={1000} value={answer} disabled={saving}
        onChange={event => setAnswer(event.target.value)}/>
    </label>
    <button className="primary" disabled={saving || answer.trim().length < 3} onClick={send}>
      {saving ? "Отправляем…" : "Отправить ответ"}
    </button>
  </>
}

function SubmissionModeration({session, reauthorize}: Props) {
  const [focus,clear] = useNotice(session, "#upload")
  const panel = useRef<HTMLElement>(null)
  const [items, show] = useState<SubmissionReview[]>()
  useEffect(() => {
    if (focus && items) panel.current?.scrollIntoView?.({block:"center"})
  }, [focus,items])
  const [revision, refresh] = useState(0)
  const [error, fail] = useState("")
  const [expired, sign] = useState(false)
  const [notice, notify] = useState("")
  function report(error: unknown) {
    fail(failure(error))
    sign(error instanceof RequestError && error.status === 401)
  }
  useEffect(() => {
    let active = true
    fail("")
    sign(false)
    session.api<{items: SubmissionReview[]}>("uploads/moderation" + (focus ? "?upload_id=" + focus.id : ""))
      .then(data => {if (active) show(data.items)})
      .catch(error => {if (active) report(error)})
    return () => {active = false}
  }, [session, revision, focus])
  return <section className="tr-panel" ref={panel}>
    <div className="row tr-moderation">
      <h2>Сообщения модерации</h2>
      {focus && <button className="ghost" onClick={clear}>Все сообщения</button>}
      <button className="ghost" onClick={() => {notify(""); refresh(n => n + 1)}}>
        <RefreshCw size={17}/>Обновить сообщения
      </button>
    </div>
    {notice && <p role="status">{notice}</p>}
    {error && <div role="alert">{error}{expired && <LoginAgain reauthorize={reauthorize}/>}</div>}
    {!items && !error && <p role="status">Загружаем сообщения…</p>}
    {items?.length === 0 && <p>Пока нет сообщений по вашим трекам.</p>}
    {items?.map(item => {
      const latest = item.messages[0]
      const awaiting = item.status === "pending" && latest?.kind === "clarification"
      return <article key={item.upload_id}>
        <h3>{item.artist} — {item.title}</h3>
        <small>{awaiting ? "Требуются уточнения" : labels[item.status]}</small>
        <MessageHistory messages={item.messages}/>
        {awaiting && <ClarificationReply key={latest.id} session={session} uploadId={item.upload_id}
          message={latest} onError={report} onSaved={() => {
            show(old => old?.filter(row => row.upload_id !== item.upload_id))
            notify("Ответ отправлен, трек возвращён на проверку.")
            refresh(n => n + 1)
          }}/>}
      </article>
    })}
  </section>
}

type Decision = {track:Track, decision:"approved" | "rejected" | "clarification"}
type Source = {id:string, controller:AbortController, audio:HTMLAudioElement, url?:string}
export function TrackModeration({session,reauthorize,visible=true,onPlay}: Props & {
  visible?:boolean, onPlay?:()=>void
}) {
  const allowed = !!session.me.city_id && ["owner","admin"].includes(session.me.role)
  const [tracks, show] = useState<Track[]>()
  const [focus, clear] = useNotice(session, "#moderation")
  const queue = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (focus && tracks) queue.current?.scrollIntoView?.({block:"center"})
  }, [focus,tracks])
  const [revision, refresh] = useState(0)
  const [action, confirm] = useState<Decision>()
  const [reason, setReason] = useState("")
  const [messagesEnabled, setMessagesEnabled] = useState(false)
  const [sendToAir, setSendToAir] = useState(true)
  const [error, fail] = useState("")
  const [expired, sign] = useState(false)
  const [saving, wait] = useState(false)
  const [notice, notify] = useState("")
  const [studioTools, openStudio] = useState(false)
  const sending = useRef(false)
  const source = useRef<Source | null>(null)
  const [preview, listen] = useState("")
  const [playing, started] = useState(false)
  function stop() {
    const old = source.current
    source.current = null
    if (old) {
      old.controller.abort()
      old.audio.onended = old.audio.onerror = null
      old.audio.pause()
      old.audio.removeAttribute("src")
      if (old.url) URL.revokeObjectURL(old.url)
    }
    listen("")
    started(false)
  }
  useEffect(() => {
    if (!visible || !allowed) stop()
    return stop
  }, [session,revision,visible,allowed])
  async function toggle(track:Track) {
    stop()
    if (!allowed || !visible || !session.audio || preview === track.upload_id ||
        track.status !== "pending" || !id.test(track.upload_id)) return
    const player: Source = {id:track.upload_id, controller:new AbortController(), audio:new Audio()}
    source.current = player
    listen(player.id)
    fail("")
    try {
      const path = "/api/v1/moderation/tracks/" + player.id + "/audio"
      const data = await session.audio(path,player.controller.signal)
      if (source.current !== player) return
      if (!data.size || data.type.split(";")[0] !== "audio/mpeg")
        throw new RequestError(502, "Не удалось получить аудио.")
      player.audio.onended = () => { if (source.current === player) stop() }
      player.audio.onerror = () => {
        if (source.current === player) { stop(); fail("Не удалось воспроизвести MP3.") }
      }
      player.audio.src = player.url = URL.createObjectURL(data)
      onPlay?.()
      stopLibrary()
      await player.audio.play()
      if (source.current === player) started(true)
    } catch (err) {
      if (source.current === player) { stop(); report(err) }
    }
  }
  function report(err: unknown) {
    fail(failure(err))
    sign(err instanceof RequestError && err.status === 401)
  }
  useEffect(() => {
    if (!allowed) return
    let active = true
    show(undefined)
    confirm(undefined)
    fail("")
    sign(false)
    session.api<{items:Track[], moderation_messages?:boolean}>("moderation/tracks"+(focus?"?upload_id="+focus.id:"")).then(
      ({items, moderation_messages}) => {
      if (!Array.isArray(items) || items.some(row => !id.test(row.upload_id) ||
          !Object.hasOwn(labels,row.status) || !Number.isFinite(row.duration_seconds) ||
          !Number.isFinite(row.size_bytes))) throw new RequestError(502, "Не удалось получить список треков.")
      if (active) {show(items); setMessagesEnabled(moderation_messages === true)}
    }).catch(err => { if (active) report(err) })
    return () => {active = false}
  }, [session,allowed,revision,focus])
  function select(track: Track, decision: Decision["decision"]) {
    setReason("")
    setSendToAir(true)
    confirm({track, decision})
  }
  const needsMessage = messagesEnabled && (action?.decision === "rejected" || action?.decision === "clarification")
  async function submit() {
    if (!allowed || sending.current || !action || action.track.status !== "pending" ||
        !tracks?.includes(action.track) || (needsMessage && reason.trim().length < 3)) return
    sending.current = true
    stop()
    wait(true)
    fail("")
    notify("")
    try {
      const saved = await session.api<{status:string}>("moderation/tracks/" + action.track.upload_id,
        "POST", {decision:action.decision,
          ...(action.decision === "approved" && typeof action.track.broadcast_allowed === "boolean"
            ? {broadcast:sendToAir} : {}),
          ...(needsMessage ? {message:reason.trim(), request_id:crypto.randomUUID()} : {})})
      if (saved?.status !== action.decision)
        throw new RequestError(502, "Решение не подтверждено. Обновите список.")
      notify(action.decision === "clarification" ? "Запрос отправлен автору."
        : "Решение сохранено · " + labels[action.decision])
      refresh(n => n+1)
    } catch (err) {
      // Fetch fresh server state before another decision, including after a lost response.
      show(undefined)
      report(err)
    } finally {sending.current = false; wait(false); confirm(undefined)}
  }
  return <Layout title="Модерация треков">
    <AiQueue session={session}/>
    <PublicationQueue session={session} onPublished={()=>refresh(n=>n+1)}/>
    {!allowed ? session.me.city_id && session.me.role==="moderator" ? null :
      <p role="alert">Нет доступа к модерации.</p> : <>
      <div className="row tr-moderation" ref={queue}>
        <p>Проверьте трек перед допуском в эфир.</p>
        {focus && <button className="ghost" disabled={saving} onClick={()=>{stop(); clear()}}>Все треки</button>}
        <button className="ghost" disabled={saving} onClick={() => {notify(""); refresh(n=>n+1)}}>
          <RefreshCw size={17}/>Обновить</button>
      </div>
      <button className="ghost" aria-expanded={studioTools} onClick={() => openStudio(!studioTools)}>
        Справочник, жалобы и запросы</button>
      {studioTools && <StudioAdmin session={session}/>}
      {notice && <p role="status">{notice}</p>}
      {error && <div role="alert">{error}{expired && <LoginAgain reauthorize={reauthorize}/>}</div>}
      {!tracks && !error && <p role="status">Загружаем треки…</p>}
      {tracks?.length === 0 && <p role="status">Пока нет загруженных треков.</p>}
      {tracks?.map(track => {
        const awaiting = track.status === "pending" && track.messages?.[0]?.kind === "clarification"
        return <article key={track.upload_id} className="tr-panel">
        <div className="row tr-moderation">
          <small>{awaiting ? "Требуются уточнения" : labels[track.status]}</small>
          {track.self && <em>Ваша загрузка</em>}
        </div>
        <h2>{track.artist} — {track.title}</h2>
        <AiBadge value={track.used_ai} full/>{track.used_ai && track.ai_tools && <p>{track.ai_tools}</p>}
        <p>{track.genre} · {track.style} · {duration(track.duration_seconds)} · {mb(track.size_bytes)}</p>
        {track.author && track.owner_id && <a className="tr-link" href={"#artist/" + track.owner_id}>{track.author}</a>}
        {track.details && <>
          <div className="tr-summary">
            <div className="tr-art"><ArtworkView api={session.api} artwork={track.details.cover} large/></div>
            <p>Версия {track.version_no} · MP3 CBR 320 кбит/с</p>
          </div>
          <MetadataView data={track.details}/>
        </>}
        {typeof track.rights_music === "boolean" &&
          <p>Права на размещение · {track.rights_music ? "подтверждены" : "не подтверждены"}</p>}
        {typeof track.rights_radio === "boolean" &&
          <p>Разрешение автора на эфир · {track.rights_radio ? "подтверждено" : "не подтверждено"}</p>}
        {track.track_version_id && track.status==="approved" && <TopButton session={session} version={track.track_version_id}/>}
        {track.track_version_id && <StudioTrackActions session={session} track={track}
          onChange={() => refresh(n => n+1)}/>}
        {track.messages && track.messages.length > 0 && <MessageHistory messages={track.messages}/>}
        {track.status === "pending" && session.audio &&
          <button className="ghost" disabled={saving} onClick={() => toggle(track)}>
            <FileAudio size={19}/>{preview !== track.upload_id ? "Прослушать MP3"
              : playing ? "Остановить" : "Отменить загрузку"}
          </button>}
        {track.status === "pending" && !awaiting && (action?.track === track ? <>
          <b>{action.decision === "approved" ? "Одобрить композицию?"
            : action.decision === "rejected" ? "Отклонить эту композицию?" : "Отправить запрос автору?"}</b>
          {needsMessage && <label className="tr-field">
            {action.decision === "rejected" ? "Причина отклонения" : "Что нужно уточнить"}
            <textarea maxLength={1000} value={reason} disabled={saving}
              onChange={event => setReason(event.target.value)}/>
          </label>}
          {action.decision === "approved" && typeof track.broadcast_allowed === "boolean" &&
            <label className="tr-check"><input type="checkbox" checked={sendToAir} disabled={saving}
              onChange={event => setSendToAir(event.target.checked)}/>Допустить в эфир</label>}
          <div className="tr-actions">
            <button disabled={saving} className="ghost" onClick={() => confirm(undefined)}>Отмена</button>
            <button disabled={saving || (needsMessage && reason.trim().length < 3)}
              className="primary" onClick={submit}>{saving ? "Сохраняем…" : "Подтвердить"}</button>
          </div>
        </> : <div className="tr-actions">
          <button disabled={!!action} className="ghost" onClick={() => select(track, "rejected")}>Отклонить</button>
          {messagesEnabled && <button disabled={!!action} className="ghost"
            onClick={() => select(track, "clarification")}>Запросить уточнения</button>}
          <button disabled={!!action} className="primary" onClick={() => select(track, "approved")}>Одобрить</button>
        </div>)}
      </article>
      })}
    </>}
  </Layout>
}
