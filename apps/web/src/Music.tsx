import {useNotice} from "./noticeFocus"
import {Portfolio} from "./Portfolio"
import {ProfileGate} from "./Cabinet"
import {MyTracks} from "./MyTracks"
import {PhotoViewer} from "./PhotoViewer"
import "./artist-catalogue.css"
import { reportLink } from "./reportRoute"
import { useEffect, useRef, useState, type FormEvent } from "react"
import {
  ArrowLeft, ArrowUpRight, Check, ChevronDown, Copy, Disc3, Heart, LoaderCircle,
  MessageSquare, Music2, Pencil, Play, Plus, Radio, SlidersHorizontal,
  Square, Star, ThumbsDown, ThumbsUp, X, Pin, Eye
} from "lucide-react"
import { explain, RequestError, type Session } from "./api"
import { ArtistProfile, ArtistHero, ArtistBio, FollowArtist, ProfileActivity, ProfileEditor, type Activity, type Profile } from "./ArtistProfile"
import { ArtistSheet, type ArtistForm } from "./ArtistSheet"
import { ArtistOrder, ReleaseFormats, ReleaseInfo, type ReleaseMeta } from "./ArtistOrder"
import { ListenerSettings } from "./ListenerSettings"
import { artworkFormats, ArtworkPicker, ArtworkView } from "./Artwork"
import { AlbumTrackEditor, AlbumTracklist, type AlbumTrack, type DraftAlbumTrack } from "./AlbumTracklist"
import "./album.css"
import {usePublicationRefresh} from "./publicationRefresh"
import { TrackEditor, type OpenEdit } from "./TrackEditor"
import { MetadataView, type TrackDetails } from "./TrackDetails"
import { VersionComments } from "./VersionComments"
import { RetagPreview } from "./RetagPreview"
import { uploadVersionLocation } from "./uploadRoute"
import "./music.css"
import "./artist.css"

import { type AI, AiBadge, AiEdit } from "./AiBadge"
import { TrackRating } from "./TrackRating"
import { TopButton } from "./Editorial"
import { ProjectInvite } from "./Projects"
import { Moments } from "./Moments"
import { TrackActions, stopLibrary, useLibraryPlayer, ProfilePlaylists } from "./Library"
import { ObjectStats, measure } from "./metrics"
import { playLibrary } from "./LibraryPlayer"
type Props = { session: Session, initialArtist?: string, onPlay?: () => void }
type Artist = { artist_id: string, name: string, mine: boolean, profile?: Profile }
type Recording = AI & {
  artist_id: string, artist_name?: string, title: string, genre: string, style: string,
  cover_url: string | null, audio_url: string | null, visible: boolean
}
type Release = Recording & ReleaseMeta & {
  cover?: string | null, label?: string | null,
  id: string, kind: "single" | "ep" | "lp" | "album" | "collection" | "remix", release_date: string, links: string[],
  favorite: boolean, track_version_id: string | null, track_id?: string | null
}
type Demo = Recording & {
  duration_seconds?: number | null
  track_id: string, track_version_id: string, version_no: number, bpm: number | null,
  key: string | null, status: string, plays: number, likes: number, dislikes: number,
  rating: number | null, comments: string[], comments_next_cursor?: string | null
  artist?: string, details?: TrackDetails | null, personal_plays?: number
  broadcast_control?: {allowed:boolean, withdrawn_at:string|null}
}
type Library = Artist & {
  manual_order?:boolean,
  tracklists?:boolean, activity?: Activity, releases: Release[], demos: Demo[], next_cursor?: string | null,
  page?: {published:boolean,hidden:boolean,has_draft:boolean,revision:number,demo_count:number,only_demos?:number,release_count:number,
    pinned?:Demo|null,playable?:Demo|null}
}
type Track = Artist & { versions: Demo[], can_upload_version?: boolean }
type Category = "releases" | "demos"
type Write = (path: string, body: object, method?: "PUT" | "POST") => Promise<boolean>
const kinds = { single: "Сингл", ep: "EP", lp: "LP", album: "Альбом", collection:"Сборник", remix: "Ремикс" }
const statuses: Record<string, string> = {
  demo: "Демо", finished: "Завершено", released: "Выпущено"
}
const id = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i
const versionId = /^[a-z0-9-]{1,128}$/i
const date = new Intl.DateTimeFormat("ru", {day:"numeric",month:"short",year:"numeric",timeZone:"UTC"})

const catalogueRoutes = new Set(["#music","#music/mine","#music/new","#music/demos","#music/releases"])
export function isMusicLocation(hash: string) {
  // App dispatches even malformed object links here so Music can explain the error.
  return catalogueRoutes.has(hash) || /^#(?:artist|track)\//.test(hash)
}

function trackLocation(track: string, version?: string | null) {
  return "#track/" + track + (version ? "/version/" + encodeURIComponent(version) : "")
}

function trackVersion(value: string) {
  try {
    const text = decodeURIComponent(value)
    // The fragment selects a row returned by the server. Never interpolate it into the API path.
    if (!text.trim() || text === "." || text === ".." || Array.from(text).length > 256 ||
        /[\x00-\x1f\x7f/\\]/.test(text) || encodeURIComponent(text) !== value) return
    return text
  } catch { return }
}

function publicUrl(value: string | null) {
  if (!value || !/^https:\/\//i.test(value) || /[\s\\]/.test(value) || value.length > 2048) return
  try {
    const url = new URL(value)
    const host = url.hostname.toLowerCase()
    const decoded = decodeURIComponent(url.href)
    if (url.username || url.password || url.port || !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(host) ||
      /^api\.telegram\.org$|\.(?:local|localhost|internal|invalid)$/.test(host) ||
      /(?:token|password|secret|initdata|signature|key|sig)=|\d{5,}:[\w-]{15,}/i.test(decoded)) return
    return url
  } catch { return }
}

function platform(host: string) {
  if (/(^|\.)spotify\.com$/.test(host)) return "Spotify"
  if (/(^|\.)youtube\.com$|^youtu\.be$/.test(host)) return "YouTube"
  if (/(^|\.)vk\.(com|ru)$/.test(host)) return "VK"
  return host.replace(/^www\./, "")
}

function failure(error: unknown) {
  if (error instanceof RequestError) {
    if (error.status === 403) return "Нет доступа к этой записи."
    if (error.status === 404) return "Запись скрыта или недоступна."
  }
  return explain(error)
}

function useWrite(session: Session, refresh: () => void) {
  const busy = useRef(false)
  const [saving, setSaving] = useState(false)
  const [error, fail] = useState("")
  const write: Write = async (path, body, method = "PUT") => {
    if (busy.current) return false
    busy.current = true
    setSaving(true)
    fail("")
    try {
      await session.api(path, method, body)
      refresh()
      return true
    } catch (err) {
      fail(failure(err))
      return false
    } finally {
      busy.current = false
      setSaving(false)
    }
  }
  return { saving, error, write, clear: () => fail("") }
}

// Audio is fetched with the session client. No bearer credentials go into the media element.
function usePreview({session, onPlay}: Props) {
  const integrated=useLibraryPlayer()
  const current = useRef<{abort: AbortController, audio: HTMLAudioElement, url?: string} | null>(null)
  const [active, select] = useState("")
  const [loading, wait] = useState(false)
  const [error, fail] = useState("")
  function dispose() {
    const player = current.current
    current.current = null
    if (!player) return
    player.abort.abort()
    player.audio.onended = player.audio.onerror = null
    player.audio.pause()
    player.audio.removeAttribute("src")
    if (player.url) URL.revokeObjectURL(player.url)
  }
  useEffect(() => dispose, [])
  function stop() {
    dispose()
    select("")
    wait(false)
    fail("")
  }
  async function toggle(key: string, url: string) {
    stop()
    if (active === key || !session.audio) return
    const player = {abort: new AbortController(), audio: new Audio(), url: ""}
    current.current = player
    select(key)
    wait(true)
    const unavailable = (message: string) => {
      if (current.current !== player) return
      stop()
      fail(message)
    }
    try {
      const blob = await session.audio(url, player.abort.signal)
      if (current.current !== player) return
      if (!blob.size || blob.type.split(";")[0] !== "audio/mpeg") {
        unavailable("Сервер не вернул MP3. Повторите позже.")
        return
      }
      player.url = URL.createObjectURL(blob)
      player.audio.onended = () => { if (current.current === player) stop() }
      player.audio.onerror = () => unavailable("Не удалось воспроизвести запись.")
      player.audio.src = player.url
      onPlay?.()
      stopLibrary()
      await player.audio.play()
      if (current.current === player) wait(false)
    } catch (err) {
      unavailable(err instanceof RequestError ? failure(err) : "Аудио недоступно. Повторите позже.")
    }
  }
  function play(item:{audio_url:string|null,track_version_id:string|null,title:string,id?:string,visible?:boolean},headline = false) {
    const url = item.audio_url
    if (!session.audio || !item.track_version_id || !versionId.test(item.track_version_id) ||
      url !== "/api/v1/music/audio/" + item.track_version_id) return null
    const key = item.id ?? item.track_version_id
    const selected = active === key
    const Icon = selected ? (loading ? LoaderCircle : Square) : Play
    const action = selected ? (loading ? "Отменить загрузку" : "Остановить") : "Слушать"
    return <button className={headline ? "ap-listen" : "mz-play"} aria-label={action + " " + item.title}
      aria-pressed={selected} onClick={() => {
        if (integrated && item.visible!==false && item.track_version_id) {
          stop()
          playLibrary({versions:[item.track_version_id]})
        } else void toggle(key,url)
      }}>
      <Icon size={19} fill={selected && loading ? "none" : "currentColor"}/>{headline && action}
    </button>
  }
  return { play, stop, error }
}
type Preview = ReturnType<typeof usePreview>

function Cover({item, session, large = false}: {item: Recording | Demo, session?: Session, large?: boolean}) {
  const [broken, setBroken] = useState("")
  const [zoom,show]=useState(false)
  const src = publicUrl(item.cover_url)?.href
  if ("details" in item && item.details?.cover && session)
    return <ArtworkView api={session.api} artwork={item.details.cover} large={large}/>
  return src && broken!==src ? <>
    <button type="button" className="mz-cover zr-open-cover" onClick={()=>show(true)} aria-label={"Увеличить обложку "+item.title}>
      <img src={src} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setBroken(src)}/>
    </button>
    {zoom&&<PhotoViewer src={src} alt="Обложка" onClose={()=>show(false)}/>}
  </> : <div className="mz-cover" aria-hidden="true"><Disc3 strokeWidth={1.25}/></div>
}

function Author({artist, name}: {artist: string, name?: string}) {
  return <a className="mz-author" href={"#artist/" + artist}>{name || "Профиль автора"}</a>
}

function VersionPicker({session, value, onVersion}: {
  session:Session, value?:string | null, onVersion?:(version:string,title?:string)=>void
}) {
  const field = useRef<HTMLInputElement>(null)
  const [rows, setRows] = useState<Demo[]>()
  const [cursor, next] = useState<string>()
  const [loading, wait] = useState(false)
  const [error, fail] = useState("")
  const [picked, select] = useState<Demo>()
  async function load() {
    wait(true)
    fail("")
    try {
      const suffix = cursor ? "&cursor=" + encodeURIComponent(cursor) : ""
      const page = await session.api<Library>("music/me?category=demos&order=desc" + suffix)
      setRows(existing => [...(existing ?? []),...page.demos.filter(item => !onVersion || item.visible)])
      next(page.next_cursor && page.next_cursor !== cursor ? page.next_cursor : undefined)
    } catch (err) { fail(failure(err)) }
    finally { wait(false) }
  }
  return <div className="mz-wide mz-choice">
    <label>Аудио · ID одобренной версии
      <input name={onVersion ? undefined : "version"} ref={field} placeholder="Необязательно"
        defaultValue={value ?? ""} onChange={event => {
          select(undefined)
          onVersion?.(event.target.value)
        }}/>
    </label>
    {picked && <p role="status">{picked.title} · Версия {picked.version_no}</p>}
    {rows?.length === 0 && <p>Пока нет одобренных демок.</p>}
    {rows?.map(item => <button type="button" key={item.track_version_id} className="ghost"
      onClick={() => {
        if (field.current) field.current.value = item.track_version_id
        onVersion?.(item.track_version_id,item.title)
        select(item)
        next(undefined)
        setRows(undefined)
      }}>{item.title} · Версия {item.version_no}</button>)}
    {error && <p role="alert">{error}</p>}
    {(!rows || cursor) && <button type="button" className="ghost" disabled={loading} onClick={load}>
      <Music2 size={16}/>{loading ? "Загружаем…" : rows ? "Показать ещё" : "Выбрать из демок"}
    </button>}
  </div>
}

function ReleaseForm({item, session, write, saving, close, tracklists, extended}: {
  item?: Release, session: Session, write: Write, saving: boolean, close: () => void, tracklists:boolean, extended:boolean
}) {
  const [error, fail] = useState("")
  const [kind, format] = useState<Release["kind"]>(item?.kind ?? "single")
  const [tracks, editTracks] = useState<DraftAlbumTrack[] | undefined>(item && tracklists ? undefined : [])
  const [trackError, failTracks] = useState("")
  const [revision, retryTracks] = useState(0)
  const allowTracks = tracklists && ["ep","album","lp","collection"].includes(kind)
  const [coverId, setCover] = useState(item?.cover ?? null)
  const [preparing, pending] = useState(false)
  const newArtwork = !!coverId && coverId !== item?.cover
  const itemId = item?.id
  useEffect(() => {
    if (!tracklists || !itemId) return
    let active = true
    failTracks("")
    session.api<{items:AlbumTrack[]}>("music/releases/" + itemId + "/tracks").then(data => {
      if (active) editTracks(data.items.map((row,key) => ({
        key, title:row.title, track_version_id:row.track_version_id, unavailable:row.unavailable,
      })))
    }).catch(err => {if (active) failTracks(failure(err))})
    return () => {active = false}
  }, [session.api, itemId, tracklists, revision])
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const read = (key: string) => String(form.get(key) ?? "").trim()
    const links = read("links").split(/\r?\n/).map(line => line.trim()).filter(Boolean)
    const cover = read("cover")
    const version = read("version")
    const genres = Array.from(new Set(read("genres").split(",").map(value=>value.trim()).filter(Boolean)))
    const participants = Array.from(new Set(read("participants").split(",").map(person=>person.trim()).filter(Boolean)))
    if (participants.length>32 || participants.some(value=>value.length>256))
      return fail("Укажите до 32 участников. Каждое имя должно быть не длиннее 256 символов.")
    if (genres.length>12 || genres.some(value=>value.length>256)) return fail("Укажите до 12 дополнительных жанров длиной до 256 символов.")
    if (saving || preparing) return
    if (newArtwork && !form.has("rights_cover")) return fail("Подтвердите права на новую обложку.")
    if (!read("title") || !read("genre") || !read("style")) return fail("Заполните название, жанр и стиль.")
    if (cover && !publicUrl(cover)) return fail("Нужен публичный HTTPS-адрес обложки.")
    if (links.some(link => !publicUrl(link))) return fail("Проверьте ссылки на площадки. Нужны публичные HTTPS-адреса.")
    if (version && !versionId.test(version)) return fail("Скопируйте ID версии из своей демки.")
    if (allowTracks && (!tracks || tracks.some(row => !row.title.trim() ||
      (row.track_version_id && !versionId.test(row.track_version_id.trim())))))
      return fail("Проверьте названия композиций и ID версий.")
    fail("")
    if (await write("music/releases" + (item ? "/" + item.id : ""), {
      title: read("title"), kind: read("kind"), release_date: read("date"),
      genre: read("genre"), style: read("style"), cover_url: cover || null, links,
      visible: form.has("visible"), track_version_id: version || null,
      ...(tracklists ? {cover:coverId, label:read("label") || null, rights_cover:newArtwork && form.has("rights_cover")} : {}),
      ...(extended ? {description:read("description")||null,genres,participants} : {}),
      ...(allowTracks ? {tracks:tracks?.map(row => ({
        title:row.title.trim(), track_version_id:row.track_version_id?.trim() || null,
      }))} : {})
    }, item ? "PUT" : "POST")) close()
  }
  return <form className="mz-form" onSubmit={submit}>
    <div className="row mz-wide"><h2>{item ? "Редактировать релиз" : "Новый релиз"}</h2>
      <button type="button" className="ghost" aria-label="Закрыть форму" disabled={saving} onClick={close}><X size={18}/></button>
    </div>
    <label className="mz-wide">Название<input name="title" required defaultValue={item?.title}/></label>
    <label>Формат<select name="kind" defaultValue={item?.kind ?? "single"}
      onChange={event => format(event.target.value as Release["kind"])}>
      {Object.entries(kinds).filter(([key]) => (tracklists || key !== "remix") && (extended || !["lp","collection"].includes(key)))
        .map(([key,label]) => <option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>Дата выпуска<input name="date" type="date" required defaultValue={item?.release_date}/></label>
    <label>Жанр<input name="genre" required defaultValue={item?.genre}/></label>
    <label>Стиль<input name="style" required defaultValue={item?.style}/></label>
    {extended && <>
      <label className="mz-wide">Участники<input name="participants" placeholder="Имена через запятую"
        defaultValue={item?.participants?.join(", ")}/><small>Упоминание не подтверждает авторство.</small></label>
      <label className="mz-wide">Дополнительные жанры<input name="genres" placeholder="Через запятую" defaultValue={item?.genres?.join(", ")}/></label>
      <label className="mz-wide">Описание<textarea name="description" maxLength={3000} defaultValue={item?.description??""}/></label>
    </>}
    {tracklists && <>
      <label className="mz-wide">Лейбл<input name="label" maxLength={256} placeholder="Необязательно" defaultValue={item?.label ?? ""}/></label>
      <div className="mz-wide">
        <ArtworkPicker kind="cover" session={session} value={coverId} change={setCover} onPending={pending}
          resetLabel="Убрать загруженную обложку"/>
      </div>
      {newArtwork && <label key={coverId} className="mz-wide mz-switch">
        <input type="checkbox" name="rights_cover" required/>У меня есть права на использование новой обложки.
      </label>}
    </>}
    <label className="mz-wide">Обложка · публичная ссылка
      {coverId && <span>Ссылка сохранится. Пока загружена обложка, показывается файл.</span>}
      <input name="cover" type="url" placeholder="https://" defaultValue={publicUrl(item?.cover_url ?? null) ? item?.cover_url ?? "" : ""}/>
    </label>
    <label className="mz-wide">Площадки · одна ссылка в строке
      <textarea name="links" rows={3} defaultValue={item?.links.filter(link => publicUrl(link)).join("\n")}
        placeholder="Spotify, YouTube, VK или другая площадка"/>
    </label>
    <VersionPicker session={session} value={item?.track_version_id}/>
    {allowTracks && (tracks
      ? <AlbumTrackEditor rows={tracks} save={editTracks} disabled={saving}
          pick={(row, select) => <VersionPicker session={session} value={row.track_version_id} onVersion={select}/>}/>
      : trackError ? <div className="mz-wide" role="alert">{trackError} <button type="button" className="ghost"
          onClick={() => retryTracks(value => value + 1)}>Повторить</button></div>
        : <p className="mz-wide" role="status">Загружаем композиции…</p>)}
    <label className="mz-wide mz-switch"><input type="checkbox" name="visible" defaultChecked={item?.visible ?? false}/>
      Показывать в профиле</label>
    {error && <p className="mz-wide" role="alert">{error}</p>}
    <div className="mz-wide mz-actions">
      <button className="primary" disabled={saving || preparing || (allowTracks && !tracks)}>
        {saving ? "Сохраняем…" : "Сохранить релиз"}</button>
      <button className="ghost" type="button" disabled={saving} onClick={close}>Отмена</button>
    </div>
  </form>
}

function ReleaseCard({item, mine, favorites, preview, saving, write, edit, tracklists, session, publicPreview}: {
  item: Release, mine: boolean, favorites: boolean, preview: Preview, saving: boolean,
  write: Write, edit: () => void, tracklists:boolean, session:Session, publicPreview?:boolean
}) {
  const links = item.links.flatMap(link => publicUrl(link) ?? [])
  const favoriteLabel = item.favorite ? "Убрать из избранного" : "В избранное"
  return <article className="mz-release">
    <div className="mz-art">
      {item.cover ? <ArtworkView api={session.api} artwork={item.cover}/> : <Cover item={item}/>}
      {preview.play(item)}
    </div>
    <div className="mz-body">
      <div className="mz-line">
        <small>{kinds[item.kind]}</small>
        <time dateTime={item.release_date}>{date.format(new Date(item.release_date))}</time>
      </div>
      <h2>{item.track_id && id.test(item.track_id)
        ? <a href={trackLocation(item.track_id,item.track_version_id)}>{item.title}</a> : item.title}</h2>
      {item.track_version_id && <><AiBadge value={item.used_ai}/><TrackActions trackId={item.track_id} versionId={item.track_version_id}/></>}
      {(favorites || item.artist_name) && <Author artist={item.artist_id} name={item.artist_name}/>}
      <p>{[item.genre,item.style].filter(Boolean).join(" · ")}</p>
      <ReleaseInfo item={item}/>
      {!publicPreview&&<ObjectStats session={session} kind="release" id={item.id} mine={mine}/>}
      {item.label && <p className="mz-label">{item.label}</p>}
      {tracklists && ["ep","album","lp","collection"].includes(item.kind) &&
        <AlbumTracklist release={item.id} session={session} publicPreview={publicPreview} mine={mine}
        trackLink={trackLocation} listen={row => preview.play({...row,id:item.id + "/" + row.position})}
        stop={preview.stop}/>}
      <div className="mz-links">{links.map((link, i) =>
        <a key={i} href={link.href} target="_blank" rel="noopener noreferrer"
          onClick={()=>{if(!publicPreview&&!mine)measure(session,"release",item.id,"link")}}>
          {platform(link.hostname)}<ArrowUpRight size={14}/>
        </a>)}</div>
      <div className="mz-actions">
        <button className="ghost" aria-label={favoriteLabel + " · " + item.title}
          aria-pressed={item.favorite} disabled={saving}
          onClick={() => write("music/releases/" + item.id + "/favorite", {favorite: !item.favorite})}>
          <Heart size={17} fill={item.favorite ? "currentColor" : "none"}/>
          {item.favorite ? "В избранном" : "В избранное"}
        </button>
        {mine && <button className="ghost" disabled={saving} onClick={edit}>
          <Pencil size={15}/>Изменить</button>}
      </div>
      {mine && !item.visible && <em>Скрыто из профиля</em>}
    </div>
  </article>
}

function VersionId({value}: {value: string}) {
  const [state, setState] = useState("")
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setState("copied")
    } catch { setState("manual") }
  }
  return state === "manual"
    ? <input aria-label="ID версии" readOnly value={value} onFocus={event => event.target.select()}/>
    : <button className="ghost" onClick={copy}>
      {state === "copied" ? <><Check size={16}/>ID скопирован</> : <><Copy size={16}/>ID версии</>}
    </button>
}

function DemoCard({item, mine, detail, preview, saving, write, session, modern, pinned, pin}: {
  modern?:boolean, pinned?:boolean, pin?:()=>void
  item: Demo, mine: boolean, detail?: boolean, preview: Preview, saving?: boolean, write?: Write, session: Session
}) {
  const [editing, edit] = useState<OpenEdit>()
  const picker = useRef<HTMLInputElement>(null)
  const editLabel = item.details?.cover && item.details.cover !== "standard" || item.cover_url
    ? "Изменить обложку" : "Загрузить обложку"
  const editable = mine && trackVersion(encodeURIComponent(item.track_version_id))
  function chooseCover() {
    // Keep the native chooser in the trusted tap, before any async request.
    edit({mode:"cover"})
    picker.current?.click()
  }
  const info = [item.genre, item.style, item.bpm != null && item.bpm + " BPM", item.key]
    .filter(Boolean).join(" · ")
  const seconds = Math.floor(item.duration_seconds??0)
  return <article className={"mz-demo"+(modern?" ap-song":"")}>
    {modern && preview.play(item)}
    <div className="mz-art">
      <Cover item={item} session={session} large={detail}/>{!modern && preview.play(item)}
      {editable && <>
        <input hidden type="file" accept={artworkFormats} ref={picker} onChange={event => {
          const file = event.target.files?.[0]
          event.target.value = ""
          if (file) edit({mode:"cover",file})
        }}/>
        <button type="button" aria-label={editLabel + " для «" + item.title + "»"} className="te-pencil"
          disabled={saving} onClick={chooseCover}><Pencil size={18}/></button>
      </>}
    </div>
    <div className="mz-body">
      {modern ? <>
        <h2><a href={trackLocation(item.track_id,item.track_version_id)}>{item.title}</a></h2>
        <p>{info}</p>
        {mine && !item.visible && <em>Скрыто из профиля</em>}
        {editable && <div className="ap-track-edit">
          <button type="button" disabled={saving} onClick={chooseCover}>{editLabel}</button>
          <button type="button" disabled={saving} onClick={() => edit({mode:"track"})}>Редактировать трек</button>
          {write && <button type="button" disabled={saving}
            onClick={()=>write("music/tracks/"+item.track_id+"/visibility",{visible:!item.visible})}>
            {item.visible ? "Скрыть" : "Показать в профиле"}</button>}
        </div>}
      </> : <>
      <div className="mz-line"><small>Версия {item.version_no}</small>
        <span>{statuses[item.status] ?? item.status}</span>
        {mine && !item.visible && <em>Скрыто из профиля</em>}
      </div>
      {!detail && <h2><a href={trackLocation(item.track_id,item.track_version_id)}>{item.title}</a></h2>}
      {editable && <div className="te-launch">
        <button type="button" disabled={saving} onClick={chooseCover}>{editLabel}</button>
        <button type="button" disabled={saving} onClick={() => edit({mode:"track"})}>Редактировать трек</button>
      </div>}
      <p>{info}</p>
      {detail && item.details && <MetadataView data={item.details} artist={item.artist} listens={item.personal_plays}/>}
      {detail && item.details?.links && <div className="mz-links">
        {item.details.links.flatMap(link => publicUrl(link) ?? []).map(link =>
          <a key={link.href} href={link.href} target="_blank" rel="noopener noreferrer"
             onClick={()=>{if(!mine)measure(session,"track",item.track_id,"link")}}>
            {platform(link.hostname)}<ArrowUpRight size={14}/></a>)}
      </div>}
      <div className="mz-stats">
        <span><Radio size={16}/>Эфиров {item.plays}</span>
        <span aria-label={"Лайков " + item.likes}><ThumbsUp size={15}/>{item.likes}</span>
        <span aria-label={"Дизлайков " + item.dislikes}><ThumbsDown size={15}/>{item.dislikes}</span>
        <span><Star size={15}/>{item.rating == null ? "Нет рейтинга" : "Рейтинг " +
          item.rating.toLocaleString("ru",{maximumFractionDigits:2})}</span>
      </div>
      <div className="mz-actions">
        {!detail && <a href={trackLocation(item.track_id,item.track_version_id)}>
          <MessageSquare size={16}/>Отзывы и версии</a>}
        {mine && <VersionId value={item.track_version_id}/>}
        {!mine && detail && reportLink("track",item.track_version_id) &&
          <a href={reportLink("track",item.track_version_id)}>Пожаловаться на версию</a>}
        {mine && write && <button className="ghost" disabled={saving}
          onClick={() => write("music/tracks/" + item.track_id + "/visibility", {visible: !item.visible})}>
          {item.visible ? "Скрыть из профиля" : "Показать в профиле"}
        </button>}
      </div>
      </>}
    </div>
    {modern && <div className="ap-tail">
      {seconds>0 && <span>{Math.floor(seconds/60)}:{String(seconds%60).padStart(2,"0")}</span>}
      {pin && item.visible ? <button type="button" aria-pressed={!!pinned} disabled={saving}
        aria-label={(pinned?"Открепить ":"Закрепить ")+item.title} title={pinned?"Открепить":"Закрепить"} onClick={pin}>
        <Pin size={17} fill={pinned?"currentColor":"none"}/></button>
        : pinned && <Pin size={16} aria-label="Закреплено"/>}
    </div>}
    <div className="mz-actions-extra"><AiBadge value={item.used_ai} full={detail}/>
      <TrackActions trackId={item.track_id} versionId={item.track_version_id}/>
      {editable && <AiEdit key={item.track_version_id} item={item} session={session}/>}
    </div>
    {editable && editing && <TrackEditor key={item.track_version_id} session={session}
      version={item.track_version_id} versionNo={item.version_no} entry={editing} close={() => edit(undefined)}/>}
  </article>
}

function WithdrawFromBroadcast({recording,session,refresh}: {recording:Demo,session:Session,refresh:()=>void}) {
  const [confirm, setConfirm] = useState(false)
  const [withdrawn, setWithdrawn] = useState(false)
  const {saving,error,write} = useWrite(session,refresh)
  if (withdrawn || recording.broadcast_control?.withdrawn_at) {
    return <p role="status">Версия снята с дальнейшего отбора в эфир и персональные подборки.</p>
  }
  return <section aria-label="Разрешение на эфир">
    {confirm ? <>
      <p>После подтверждения версия исключается из нового отбора в эфир и персональные подборки.
        Уже переданная Liquidsoap композиция может прозвучать до конца.
        Карточка, отзывы и оценки сохранятся. Отзыв для этой версии необратим.</p>
      <button type="button" className="ghost" disabled={saving} onClick={() => setConfirm(false)}>Отмена</button>
      <button type="button" className="ghost" disabled={saving} onClick={async () => {
        const path = "music/tracks/" + recording.track_id + "/withdraw-broadcast"
        if (await write(path,{track_version_id:recording.track_version_id,confirm:true},"POST")) {
          setWithdrawn(true)
        }
      }}>{saving ? "Останавливаем отбор…" : "Подтвердить снятие"}</button>
    </> : <button type="button" className="ghost" onClick={() => setConfirm(true)}>Снять с дальнейших эфиров</button>}
    {error && <p role="alert">{error}</p>}
  </section>
}

function TrackPage({track, version, ...props}: Props & {track: string, version?: string}) {
  const [data, setData] = useState<Track>()
  const [error, fail] = useState("")
  const [retry, reload] = useState(0)
  usePublicationRefresh(() => reload(n=>n+1))
  const preview = usePreview(props)
  useEffect(() => { preview.stop() }, [version])
  useEffect(() => {
    let active = true
    fail("")
    props.session.api<Track>("music/tracks/" + track).then(response => {
      if (active) setData(response)
    }).catch(err => { if (active) fail(failure(err)) })
    return () => { active = false }
  }, [props.session.api, track, retry])
  const versions = [...data?.versions ?? []].sort((a,b) => b.version_no - a.version_no)
  const current = version ? versions.find(row => row.track_version_id === version) : versions[0]
  return <main className="shell mz mz-track">
    <div className="mz-actions">
      <a href={data ? "#artist/" + data.artist_id : "#music"}><ArrowLeft size={17}/>К дискографии</a>
    </div>
    {error ? <div role="alert">{error}<button className="ghost" onClick={() => reload(retry+1)}>Повторить</button></div>
      : !data ? <p role="status">Загружаем трек…</p>
      : !versions.length ? <p role="status">Нет доступных версий.</p>
      : <>
        <div className="mz-heading"><div><small>ТРЕК</small><h1>{current?.title ?? "Версия недоступна"}</h1>
          <Author artist={data.artist_id} name={data.name}/></div></div>
        {!current && <p role="status">Версия по этой ссылке недоступна. Выберите другую версию трека.</p>}
        <h2>История версий</h2>
        {data.mine && data.can_upload_version === true && <div className="mz-actions">
          <a className="ghost" href={uploadVersionLocation(track)}><Plus size={16}/>Загрузить новую версию</a>
        </div>}
        <div className="mz-versions">{versions.map(row => <a className="ghost"
          key={row.track_version_id} href={trackLocation(track,row.track_version_id)}
          aria-current={row.track_version_id === current?.track_version_id ? "page" : undefined}>
          {row.details?.cover && <ArtworkView api={props.session.api} artwork={row.details.cover}/>}
          Версия {row.version_no}</a>)}</div>
        {current && <>
          <DemoCard key={"demo/" + current.track_version_id} item={current} detail mine={data.mine}
            session={props.session} preview={preview}/>
          {data.mine && current.broadcast_control && <WithdrawFromBroadcast key={"withdraw/" + current.track_version_id}
            recording={current} session={props.session} refresh={() => reload(value => value+1)}/>}
          {data.mine && <RetagPreview key={"retag/" + current.track_version_id}
            version={current.track_version_id} session={props.session}/>}
          {preview.error && <div role="alert">{preview.error}</div>}
          <TopButton session={props.session} version={current.track_version_id}/>
          {!data.mine&&<ProjectInvite session={props.session} target={data.artist_id} track={track}/>}
          <TrackRating session={props.session} version={current.track_version_id}/>
          <ObjectStats kind="track" id={track} mine={data.mine} session={props.session}/>
          {current.duration_seconds && current.audio_url ? <Moments key={"moments/"+current.track_version_id}
            session={props.session} trackId={track} versionId={current.track_version_id}
            durationMs={Math.round(current.duration_seconds*1000)} onSeek={ms=>{
              preview.stop()
              window.dispatchEvent(new CustomEvent("zrd-play-tracks",{detail:{versions:[current.track_version_id],startMs:ms}}))
            }}/> : null}
          <Portfolio session={props.session} version={current.track_version_id} key={"people/"+current.track_version_id}/>
          <VersionComments key={current.track_version_id} session={props.session} track={track}
            version={current.track_version_id} initial={current.comments} cursor={current.comments_next_cursor}/>
        </>}
      </>}
  </main>
}

const emptyFilters = { genre: "", style: "", favorites: false }

function Catalogue(props: Props) {
  const { session, initialArtist } = props
  const [focus,allReleases]=useNotice(session,initialArtist?"#artist/"+initialArtist:"")
  const [category, changeCategory] = useState<Category>(location.hash==="#music/demos"?"demos":"releases")
  const [recordings,showTracks] = useState(location.hash!=="#music/demos")
  const [favorites, showFavorites] = useState(false)
  const [filters, filter] = useState(emptyFilters)
  const [showFilters, expand] = useState(false)
  const [order, sort] = useState("desc")
  const [format,setFormat] = useState("all")
  const [cursor, page] = useState("")
  const [revision, refresh] = useState(0)
  usePublicationRefresh(() => {page(""); refresh(n=>n+1)})
  const [data, setData] = useState<Library>()
  const [loading, wait] = useState(true)
  const [error, fail] = useState("")
  const [edit, open] = useState<"name" | "create" | Release | undefined>(!initialArtist && location.hash==="#music/new"?"create":undefined)
  const [sheet, showSheet] = useState<{platform?:string}>()
  const [inspect, inspectAs] = useState<ArtistForm|true>()
  const [notice, inform] = useState("")
  const initialized = useRef(false)
  const preview = usePreview(props)
  function reset() {
    preview.stop()
    page("")
    setData(undefined)
    refresh(value => value + 1)
  }
  const {saving, write, error: writeError, clear} = useWrite(session, reset)
  function editor(item?: "name" | "create" | Release) {
    clear()
    preview.stop()
    open(item)
  }
  const mine = !favorites && !!data?.mine && !inspect
  const releases = category === "releases"
  const filtered = !!(filters.genre || filters.style || filters.favorites)
  const endpoint = favorites ? "music/favorites" : initialArtist ? "music/artists/" + initialArtist : "music/me"
  const query = new URLSearchParams({ category, order })
  if(focus&&releases)query.set("release_id",focus.id)
  if (releases && format!=="all") query.set("format",format)
  if (!releases && !recordings) query.set("format","demos")
  if (inspect) query.set("preview","true")
  if (filters.genre) query.set("genre", filters.genre)
  if (filters.style) query.set("style", filters.style)
  if (filters.favorites && releases && !favorites) query.set("favorites", "true")
  if (cursor) query.set("cursor", cursor)
  const path = endpoint + "?" + query
  useEffect(() => {
    let active = true
    fail("")
    wait(true)
    session.api<Library>(path).then(result => {
      if (!active) return
      if (!focus && !initialized.current && result.page && !favorites) {
        initialized.current=true
        if (category!=="demos" && location.hash!=="#music/releases" && (result.page.demo_count || !result.page.release_count)) {
          changeCategory("demos")
          return
        }
      }
      setData(prev => !cursor || !prev ? result : {
        ...result,
        releases: [...new Map([...prev.releases,...result.releases].map(row => [row.id,row])).values()],
        demos: [...new Map([...prev.demos,...result.demos].map(row => [row.track_id,row])).values()]
      })
    }).catch(err => { if (active) fail(failure(err)) })
      .finally(() => { if (active) wait(false) })
    return () => { active = false }
  }, [session.api, path, revision, cursor])
  function select(next: Category, saved = false, tab="tracks") {
    initialized.current=true
    allReleases()
    clear()
    changeCategory(next)
    showFavorites(saved)
    setFormat(tab==="albums"?"albums":"all")
    showTracks(tab==="tracks")
    filter(emptyFilters)
    expand(false)
    reset()
  }
  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    filter({
      genre: String(form.get("genre") ?? "").trim(),
      style: String(form.get("style") ?? "").trim(),
      favorites: form.has("favorites")
    })
    expand(false)
    reset()
  }
  async function rename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const name = String(new FormData(event.currentTarget).get("name") ?? "").trim()
    if (name && await write("music/me/name", {name})) open(undefined)
  }
  const modern=!!data?.page && !favorites
  const custom=inspect && inspect!==true ? inspect : null
  const artistForm = modern && (custom || data?.page?.published || data?.page?.hidden && mine)
    ? custom || {...data?.profile,name:data?.name||""} as ArtistForm : null
  const pinned = !filtered && order==="desc" && (recordings || data?.page?.pinned?.status==="demo") ? data?.page?.pinned : null
  const demos = pinned && data ? [pinned,...data.demos.filter(item=>item.track_id!==pinned.track_id)] : data?.demos??[]
  function editPage(platform?:string) {
    preview.stop()
    inform("")
    showSheet({platform})
  }
  function changeView(view?:ArtistForm|true) {
    inspectAs(view)
    select("demos")
    window.scrollTo(0,0)
  }
  return <main className={"shell mz"+(modern?" ap-main":"")}>
    {sheet && <ArtistSheet session={session} close={()=>showSheet(undefined)} platform={sheet.platform}
      done={msg=>{showSheet(undefined); reset(); inform(msg)}} preview={changeView} suspended={!!inspect}/>}
    {notice && !inspect && <p className="ap-saved" role="status">{notice}</p>}
    {inspect && <div className="ap-preview"><Eye size={16}/>{custom ? "Предпросмотр правок" : "Как видят другие"}
      <button className="ghost" onClick={()=>changeView()}><ArrowLeft size={17}/>{custom ? "В анкету" : "Моя страница"}</button>
    </div>}
    {!modern && !inspect && <><div className="mz-heading">
      <div><small>МУЗЫКА</small>
        <h1>{favorites ? "Избранное" : data?.name || (initialArtist && !mine ? "Дискография" : "Моя музыка")}</h1>
        {mine && !edit && <button className="mz-rename" disabled={saving} onClick={() => editor("name")}>
          <Pencil size={14}/>{data?.profile ? "Редактировать профиль" : data?.name ? "Изменить имя" : "Указать имя артиста"}</button>}
      </div>
      {!edit && <div className="mz-actions">
        {initialArtist && !mine && !favorites && <a href="#music">Моя музыка</a>}
        {initialArtist && data?.name && !mine && !favorites && reportLink("profile",initialArtist) &&
          <a href={reportLink("profile",initialArtist)}>Пожаловаться на профиль</a>}
        {mine && <a className="mz-author" href="#upload"><Plus size={17}/>Загрузить трек</a>}
        <button className="ghost" disabled={saving} aria-pressed={favorites}
          onClick={() => select("releases", !favorites)}>
          {favorites ? <><ArrowLeft size={17}/>К дискографии</> : <><Heart size={17}/>Избранное</>}
        </button>
      </div>}
    </div>
    {!edit && data?.profile && <ArtistProfile profile={data.profile} session={session} artistId={mine?undefined:data.artist_id}/>}
    {!edit && !favorites && data?.activity && <ProfileActivity key={data.artist_id} artist={data.artist_id}
      mine={data.mine} value={data.activity} session={session}/>}
    {edit === "name" && data?.profile && <ProfileEditor session={session} name={data.name} profile={data.profile}
      submit={body => write("studio/profile", body, "PUT")} saving={saving} close={() => editor()}/>}
    {edit === "name" && !data?.profile && <form className="mz-form" onSubmit={rename}>
      <label className="mz-wide">Имя артиста<input name="name" required pattern=".*\S.*" defaultValue={data?.name}/></label>
      <div className="mz-wide mz-actions"><button className="primary" disabled={saving}>Сохранить имя</button>
        <button type="button" className="ghost" disabled={saving} onClick={() => editor()}>Отмена</button>
      </div>
    </form>}
    </>}
    {modern && !edit && data && <>
      {artistForm ? <>
        {mine && data.page?.hidden && <p className="ap-saved">Страница скрыта. Другим участникам доступна только открытая музыка.</p>}
        <ArtistHero profile={artistForm} session={session} listen={data.page?.playable && preview.play(data.page.playable,true)}
          edit={mine ? ()=>editPage() : undefined}
          preview={mine && !data.page?.hidden ? ()=>changeView(true) : undefined}
          follow={!mine && !inspect && data.activity?.discoverable &&
            <FollowArtist value={data.activity} session={session} artist={data.artist_id}/>}/>
      </> : mine && <section className="ap-intro">
        <ListenerSettings session={session} compact={false} refresh={reset}/>
        <button className="primary" onClick={()=>editPage()}><Plus size={18}/>
          {data.page?.has_draft?"Продолжить черновик":"Создать карточку артиста"}</button>
      </section>}
    </>}
    {edit && edit !== "name" && <ProfileGate session={session}><ReleaseForm session={session} extended={!!data?.manual_order} tracklists={!!data?.tracklists} item={edit === "create" ? undefined : edit}
      write={write} saving={saving} close={() => editor()}/></ProfileGate>}
    {writeError && <p role="alert">{writeError}</p>}
    {!edit && <div className={artistForm ? "ap-layout" : undefined}><div>
      {focus&&<button className="ghost" onClick={()=>select("releases")}>Все релизы</button>}
      <div className="mz-tabs" role="group" aria-label="Категории музыки">
        {modern && <><button aria-label="Треки" disabled={saving} aria-pressed={!releases&&recordings} onClick={()=>select("demos")}>
          Треки <span>{data?.page?.demo_count}</span></button>
          <button aria-label="Демки" disabled={saving} aria-pressed={!releases&&!recordings} onClick={()=>select("demos",false,"demos")}>
            Демки <span>{data?.page?.only_demos??data?.page?.demo_count}</span></button></>}
        <button disabled={saving || favorites} aria-label="Релизы" aria-pressed={releases&&format!=="albums"} onClick={() => select("releases")}>
          {modern ? <>Релизы <span>{data?.page?.release_count}</span></> : <><Disc3 size={19}/>Релизы</>}</button>
        {modern && <button aria-label="Альбомы" disabled={saving} aria-pressed={releases&&format==="albums"}
          onClick={()=>select("releases",false,"albums")}>Альбомы</button>}
        {!favorites && !modern && <button disabled={saving} aria-pressed={!releases} onClick={() => select("demos")}>
          <Music2 size={19}/>Демки</button>}
        {mine && releases && <button className={modern?"ap-new":"primary"} disabled={saving}
          onClick={() => editor("create")} aria-label="Добавить релиз"><Plus size={18}/>{modern?<span>Добавить</span>:"Добавить релиз"}</button>}
        {mine && !releases && modern && <a className="ap-new" href="#upload" aria-label="Добавить трек">
          <Plus size={18}/><span>Добавить</span></a>}
      </div>
      {releases&&format!=="albums"&&data?.manual_order&&<ReleaseFormats value={format} select={value=>{setFormat(value);reset()}}/>}
      <div className="mz-tools">
        {mine&&data?.manual_order&&<ArtistOrder session={session} category={category}
          saved={()=>{sort("desc");setFormat("all");filter(emptyFilters);reset()}}/>}
        <button className="ghost" aria-expanded={showFilters}
          onClick={() => expand(!showFilters)}><SlidersHorizontal size={16}/>Фильтры</button>
        {filtered && <button className="ghost" onClick={() => { filter(emptyFilters); expand(false); reset() }}>
          Сбросить<X size={14}/></button>}
        <select aria-label="Порядок по дате" value={order}
          onChange={event => { sort(event.target.value); reset() }}>
          <option value="desc">{!favorites&&data?.manual_order?"Порядок артиста":"Сначала новые"}</option>
          {!favorites&&data?.manual_order&&<option value="newest">Сначала новые</option>}
          <option value="asc">Сначала старые</option>
        </select>
      </div>
      {showFilters && <form className="mz-form" onSubmit={apply}>
        <label>Жанр<input name="genre" defaultValue={filters.genre}/></label>
        <label>Стиль<input name="style" defaultValue={filters.style}/></label>
        {releases && !favorites && <label className="mz-switch"><input type="checkbox"
          name="favorites" defaultChecked={filters.favorites}/>Только избранное</label>}
        <button className="primary">Применить</button>
      </form>}
      {filtered && <p className="mz-query">
        {[filters.genre, filters.style, filters.favorites && "Только избранное"].filter(Boolean).join(" · ")}
      </p>}
      {preview.error && <p role="alert">{preview.error}</p>}
      {data && <section className={releases ? "mz-grid" : "mz-rows"} aria-busy={loading}>
        {releases ? data.releases.map(item => <ReleaseCard item={item} key={item.id} preview={preview}
          session={session} publicPreview={!!inspect} tracklists={!!data.tracklists}
          mine={mine} favorites={favorites} saving={saving} write={write}
          edit={() => { editor(item); window.scrollTo(0,0) }}/>)
          : demos.map(item => <DemoCard item={item} key={item.track_id} session={session}
            modern={modern} pinned={data.page?.pinned?.track_id===item.track_id}
            pin={mine && artistForm ? ()=>write("music/me/pin",{track_id:data.page?.pinned?.track_id===item.track_id?null:item.track_id}) : undefined}
            preview={preview} mine={mine} saving={saving} write={write}/>)}
      </section>}
      {loading && <p role="status">Загружаем музыку…</p>}
      {error && <div role="alert">{error}<button className="ghost" onClick={() => refresh(revision+1)}>Повторить</button></div>}
      {data && !loading && !error && <>
        {!(releases ? data.releases : demos).length && <div className="mz-empty" role="status">
          <Disc3 size={46} strokeWidth={1.3}/>
          <h2>{filtered ? "Ничего не найдено" : favorites ? "Здесь пока пусто"
            : releases ? format==="albums"?"Пока нет альбомов":"Пока нет релизов" : modern&&recordings?"Пока нет опубликованных треков":"Пока нет одобренных демок"}</h2>
          <p>{filtered ? "Попробуйте изменить жанр или стиль." : favorites
            ? "Нажмите на сердце у релиза, чтобы сохранить его здесь."
            : releases ? (mine ? "Добавьте сингл, EP или альбом." : "Артист ещё не опубликовал релизы.")
            : "Здесь появятся одобренные версии треков."}</p>
        </div>}
        {data.next_cursor && data.next_cursor !== cursor && <button className="ghost mz-more"
          onClick={() => page(data.next_cursor!)}>Показать ещё<ChevronDown size={17}/></button>}
      </>}
      {modern && !inspect && <div className="ap-more">
        {mine && artistForm && <ListenerSettings session={session} compact refresh={reset}/>}
        {mine && artistForm && <a className="ghost" href={"#artist/"+data!.artist_id}>Моя страница</a>}
        {initialArtist && !mine && <a href="#music">Моя музыка</a>}
        {initialArtist && !mine && data?.name && reportLink("profile",initialArtist) &&
          <a href={reportLink("profile",initialArtist)}>Пожаловаться на профиль</a>}
        <button className="ghost" disabled={saving} onClick={()=>select("releases",true)}>
          <Heart size={17}/>Избранное</button>
      </div>}
    </div>
    {artistForm && data && <ArtistBio profile={artistForm} session={session} artistId={mine||inspect?undefined:data.artist_id}
      edit={mine ? platform=>editPage(platform||"") : undefined}>
      {data.activity && <ProfileActivity key={data.artist_id} artist={data.artist_id}
        hideFollow mine={mine} value={custom ? {...data.activity,skills:custom.skills||[],formats:custom.formats||[]} : data.activity} session={session}/>}
    </ArtistBio>}
    </div>}
    {data&&!favorites&&!inspect&&!edit&&<>
      <ObjectStats session={session} kind="account" id={data.artist_id} mine={mine}/>
      <ProfilePlaylists userId={data.artist_id}/>
      {artistForm&&<Portfolio key={data.artist_id} session={session} owner={mine?undefined:data.artist_id} mine={mine}/>}
    </>}
  </main>
}

export function Music(props: Props) {
  const [hash, setHash] = useState(location.hash)
  useEffect(() => {
    const sync = () => setHash(location.hash)
    window.addEventListener("hashchange", sync)
    window.addEventListener("popstate", sync)
    return () => {
      window.removeEventListener("hashchange", sync)
      window.removeEventListener("popstate", sync)
    }
  }, [])
  const route = /^#(artist|track)\/([^/]+)(?:\/version\/([^/]+))?$/.exec(hash)
  const version = route?.[3] && trackVersion(route[3])
  const artist = route?.[1] === "artist" ? route[2] : props.initialArtist
  if ((!route && hash && !catalogueRoutes.has(hash)) || (route && !id.test(route[2])) ||
      (route?.[3] && (!version || route[1] !== "track")) || (artist && !id.test(artist))) {
    return <main className="shell mz"><p role="alert">Некорректная ссылка на музыку.</p></main>
  }
  if(hash==="#music/mine")return <MyTracks key={props.session.accountId} session={props.session}/>
  return route?.[1] === "track"
    ? <TrackPage key={[props.session.accountId,route[2]].join("/")} {...props}
        track={route[2]} version={version}/>
    : <Catalogue key={[props.session.accountId,hash,artist].join("/")} {...props} initialArtist={artist}/>
}
