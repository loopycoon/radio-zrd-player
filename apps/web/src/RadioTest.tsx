import { useEffect, useRef, useState } from "react"
import { AudioLines, Pause, Play, Radio, RefreshCw, Volume2 } from "lucide-react"
import { type Session, RequestError, explain } from "./api"
import { type Airing, type Station, type Target, connectIcy, outputDelay, outputPosition, sameAiring, supportsIcy, validAiring } from "./icy"
import { Feedback } from "./Feedback"
import { ArtworkView } from "./Artwork"
import { PersonalRadio } from "./PersonalRadio"
import { usePlayerPreferences } from "./playerPreferences"
import { newStreamLease, streamUrl, type StreamLease, type StreamScope } from "./streamLease"
import { TrackActions, stopLibrary } from "./Library"
import { playLibrary } from "./LibraryPlayer"
import { Moments } from "./Moments"
import { AiBadge, type AI } from "./AiBadge"
import { Headphones, Disc3, Sparkles, SlidersHorizontal, Trophy } from "lucide-react"
import { useListening } from "./metrics"
import {Editorial, TopButton} from "./Editorial"
import {ReviewArchive} from "./FeedbackArchive"
import { channels, channelOf, ids, type Channel } from "./stations"
import "./radio.css"
import "./stations.css"

const labNames: Record<string,string> = { "test-a": "Станция A", "test-b": "Станция B" }
const SAMPLE_MS = 80
const POLL_MS = 2000
type NowPlaying = AI & { duration_seconds?:number,playable?:boolean,
  track_id: string, artist_id: string, genre: string, style: string, bpm?: number,
  key?: string, city?: string, cover?: string
}
type Entry = Airing & {caption?:string, details?: NowPlaying}
type Snapshot = StreamScope & {
  state: string, version_id?: string, sequence?: number, airing_id?: string,
  duration_seconds?: number, history?: Entry[], name?: string,
  first?: boolean, caption?: string, eligible?:number, ready?:boolean
}
type Air = Partial<Record<Station, Snapshot>>
type First = StreamScope & {
  active: boolean, artist: string | null, title: string | null, sequence: number | null,
  marker: string | null, playback_session_id: string | null, track_version_id: string | null
  details?: NowPlaying, ready?:boolean, eligible?:number, station_id?:string
}

// Keep only observed, internally consistent sessions. ICY from buffered audio may
// still refer to the previous entry after the server switches to a new title.
export function firstAir(item: First, seen: Entry[]): Air {
  if (!item.active) { seen.length = 0; return {} }
  const caption = [item.artist,item.title].filter(s => typeof s === "string" && s.trim()).join(" — ")
  const snapshot: Snapshot = {state:"live", first:true, name:"Первый эфир", caption,
    single_stream:item.single_stream, lease_scope:item.lease_scope}
  const uuid = item.playback_session_id
  const row: Entry = {
    sequence: item.sequence ?? 0, version_id: item.track_version_id ?? "", caption, details:item.details,
    airing_id: typeof uuid === "string" && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(uuid)
      ? uuid.replaceAll("-", "").toLowerCase() : uuid ?? ""
  }
  if (validAiring(row) && item.marker === [row.sequence,row.version_id,row.airing_id].join("-")) {
    if (seen[0] && !sameAiring(seen[0], row) &&
        (seen[0].sequence >= row.sequence || seen.some(old => old.airing_id === row.airing_id))) seen.length = 0
    if (sameAiring(seen[0],row)) seen[0] = row
    else seen.unshift(row)
    if (seen.length > 60) seen.pop()
    snapshot.history = [...seen]
    snapshot.version_id = row.version_id
  }
  return {main:snapshot}
}

// An ID is a single same-origin path segment. Ignore invalid rows without losing healthy stations.
function streamPath(id: Station) {
  if (!id.trim() || Array.from(id).length > 128 || id === "." || id === ".." ||
      /[\\/\x00-\x1F\x7F]/.test(id)) return
  try { return "/radio/" + encodeURIComponent(id) }
  catch { return }
}
const statuses = {
  idle: "Остановлено", connecting: "Подключаемся…", playing: "Воспроизведение",
  buffering: "Буферизация…", paused: "Пауза", error: "Нет звука"
}
type Status = keyof typeof statuses

function useAir(active: boolean, api: Session["api"], lab: boolean, includeAi:boolean, standardOnly:boolean) {
  const [air, setAir] = useState<Air>()
  const [updated, stamp] = useState(0)
  const [retry, refresh] = useState(0)
  const [problem, fail] = useState("")
  useEffect(() => {
    if (!active) return
    let running = true
    let timer: ReturnType<typeof setTimeout>
    let stale: ReturnType<typeof setTimeout>
    const observed: Entry[] = []
    const synthetic: Entry[] = []
    const releases: Entry[] = []
    const stop = new AbortController()
    async function read() {
      try {
        let data: Air
        if (lab) {
          const reply = await fetch("/lab/on-air", {
            cache: "no-store", redirect: "error",
            signal: AbortSignal.any([stop.signal, AbortSignal.timeout(6000)])
          })
          if (!running) return
          if (reply.status === 404 || reply.status === 503) {
            clearTimeout(stale)
            setAir(undefined)
            fail("setup")
            return
          }
          if (!reply.ok) throw new Error()
          data = await reply.json()
        } else {
          const [stations,first,generated,released] = await Promise.allSettled([
            standardOnly ? undefined : api<Air>("radio/on-air"), api<First>("radio/first"), includeAi ? api<First>("radio/ai") : undefined,
            includeAi ? api<First>("radio/release") : undefined
          ])
          for (const result of [stations,first,generated,released]) {
            if (result.status === "rejected" && result.reason instanceof RequestError &&
                [401,403].includes(result.reason.status)) throw result.reason
          }
          const catalog = stations.status === "fulfilled" ? stations.value : undefined
          const single = first.status === "fulfilled" ? first.value : undefined
          const known = typeof single?.active === "boolean"
          const specific = [generated,released].some(reply=>reply.status==="fulfilled" && typeof reply.value?.active==="boolean")
          if (!known && !specific && (!catalog || Array.isArray(catalog) || typeof catalog !== "object")) throw new Error()
          // Standard stations are available only through the dedicated protected routes.
          const others = Object.fromEntries(Object.entries(catalog ?? {}).filter(([id])=>!ids.includes(id as Channel)))
          if (!known && catalog?.main?.state === "live" && !Object.keys(others).length) throw new Error()
          data = {}
          for (const [id,result,seen] of [["main",first,observed],["release",released,releases],
            ["ai",generated,synthetic]] as const) {
            const info = result.status==="fulfilled" ? result.value : undefined
            if (!info || typeof info.active!=="boolean" || (info.station_id!==undefined && info.station_id!==id)) continue
            const current = firstAir(info,seen).main
            // The existing protected mount carries the combined programme until the split is confirmed.
            const ready = info.ready===true
            const name = id==="main" && current && !ready ? "Общий эфир" : channels[id].name
            const extra = {name,eligible:info.eligible,ready}
            data[id] = current && (id==="main" || (ready && info.eligible!==0)) ? {...current,...extra} :
              {...extra,state:"unavailable"}
          }
          Object.assign(data,others)
        }
        if (!data || Array.isArray(data) || typeof data !== "object") throw new Error()
        if (running) {
          clearTimeout(stale)
          setAir(data)
          stamp(performance.now())
          fail("")
          stale = setTimeout(() => { setAir(undefined); fail("network") },POLL_MS * 3)
        }
      } catch (err) {
        clearTimeout(stale)
        if (running && err instanceof RequestError && err.status === 401) {
          setAir(undefined)
          fail("signin")
          return
        }
        if (running) { setAir(undefined); fail("network") }
      }
      if (running) timer = setTimeout(read, POLL_MS)
    }
    setAir(undefined)
    fail("")
    read()
    return () => { running = false; stop.abort(); clearTimeout(timer); clearTimeout(stale) }
  }, [active, retry, api, lab, includeAi, standardOnly])
  return {air, updated, problem, retry: () => refresh(x => x + 1)}
}

// Each bar is a peak from an actual group of FFT bins in the first 1500 Hz.
export function spectrum(data: Uint8Array, rate: number) {
  const bin = rate / (2 * data.length)
  const bars = Array.from({length: 60}, (_, i) =>
    Math.max(0, ...data.subarray(Math.ceil(i * 25 / bin), Math.ceil((i+1) * 25 / bin))))
  const peak = data.indexOf(Math.max(...data))
  return {bars, hz: data[peak] && peak > 0 ? Math.round(peak * bin) : null}
}

type Connection = {
  station: Station
  audio: HTMLAudioElement
  graph?: AudioContext
  icy?: ReturnType<typeof connectIcy>
  timer?: ReturnType<typeof setTimeout>
}

export function airingDuration(candidate?:Airing, now?:Snapshot) {
  if(!candidate)return
  // The newest server title may already differ from the buffered audio,
  // including a second airing of the same recording.
  const duration=now?.history?.find(entry=>sameAiring(entry,candidate))?.details?.duration_seconds
  if(duration!=null&&Number.isFinite(duration)&&duration>0)return duration
  if(!now?.first&&(candidate.version_id===now?.version_id||/^tone-\d+$/.test(candidate.version_id)))
    return now?.duration_seconds
}

function cursor(live?: Connection, now?: Snapshot) {
  if (!live?.icy) return
  const {audio,graph} = live
  const position = outputPosition(audio,graph)
  if (position == null || !audio.buffered.length || !Number.isFinite(position)) return
  const candidate = live.icy.at(position)
  const duration = airingDuration(candidate,now)
  // Disable for the entire transition. Look ahead one display tick to avoid
  // leaving a previous card actionable until the next render.
  const end = position + SAMPLE_MS / 1000 * audio.playbackRate
  const next = live.icy.at(end, duration)
  const lag = audio.buffered.end(audio.buffered.length-1) - position
  const marker = lag > end - position && sameAiring(candidate,next) ? candidate : undefined
  return {marker, elapsed:marker ? live.icy.elapsed?.(position) : undefined, lag, device: outputDelay(graph), station:live.station}
}

function heading(event: Entry) {
  return (event.caption || event.version_id) + " · эфир №" + event.sequence
}

export function RadioTest({api, session, open, expand, lab = false, reauthorize, listener = false,
                           autoStart = false, canRate = true, preferenceAccount}: {
  session?:Session, api: Session["api"], open: boolean, expand: () => void, lab?: boolean, reauthorize?: () => Promise<void>
  listener?: boolean, autoStart?: boolean, canRate?: boolean, preferenceAccount?: string
}) {
  const [selected, select] = useState<Station>("")
  const [status, change] = useState<Status>("idle")
  const [message, warn] = useState("")
  const [node, analyse] = useState<AnalyserNode>()
  const [signal, measure] = useState<ReturnType<typeof spectrum>>()
  const [sample, track] = useState<ReturnType<typeof cursor>>()
  const [target, focus] = useState<Target>()
  const [caption, describe] = useState("")
  const [boundary, changed] = useState(false)
  const [signing, sign] = useState(false)
  const [authError, authFail] = useState("")
  const [personal, prefer] = useState<Channel>()
  const [collection,cycle] = useState(false)
  const [counts,setCounts] = useState<Record<string,number>>({})
  useEffect(()=>{
    if (!open || lab || !session || personal) return
    let live=true
    const read=()=>void api<{stations:{station:string,listeners:number}[]}>("stats/radio").then(result=>{
      if (live && Array.isArray(result.stations)) setCounts(Object.fromEntries(
        result.stations.filter(s=>Number.isSafeInteger(s.listeners)&&s.listeners>=0).map(s=>[s.station,s.listeners])))
    }).catch(()=>{if(live)setCounts({})})
    read()
    const timer=setInterval(read,30000)
    return ()=>{live=false;clearInterval(timer)}
  },[api,open,lab,!!session,personal])
  const shown = useRef<HTMLElement>(null)
  const current = useRef<Connection | undefined>(undefined)
  const firstVisit = useRef(open && listener && autoStart && !lab)
  const active = ["connecting", "playing", "buffering"].includes(status)
  const {values: preferences, ready: preferencesReady, change: remember} =
    usePlayerPreferences(api, preferenceAccount, open || active, lab)
  const {volume, visualization, autoplay} = preferences
  // A failed mini-player still needs fresh metadata to enable a manual retry after reconnection.
  const resume = !!selected && (status==="error" || status==="paused")
  const {air, updated, problem, retry} = useAir(((open || resume) && !personal) || active, api, lab, !!session && !lab, session?.me.profile_ready===true)
  const stations = Object.keys(air ?? {}).filter(id => streamPath(id) && air?.[id]?.state === "live")
  const desired = resume ? selected : preferences.station_id ?? selected
  const station = active ? selected : stations.includes(desired) ? desired : resume ? "" : stations[0] ?? ""
  const now = air?.[station]
  const history = now?.state === "live" && Array.isArray(now.history) ? now.history.filter(validAiring) : []
  const freshHistory = () => performance.now() - updated < POLL_MS * 3

  function stationName(id: Station) {
    const label = air?.[id]?.name
    if (typeof label === "string" && label.trim()) return label
    if (lab && Object.hasOwn(labNames,id)) return labNames[id]
    return id || "Эфир"
  }

  async function login() {
    if (signing || !reauthorize) return
    sign(true)
    authFail("")
    try { await reauthorize() }
    catch (err) { authFail(explain(err)) }
    finally { sign(false) }
  }

  function disconnect() {
    const old = current.current
    current.current = undefined
    if (!old) return
    clearTimeout(old.timer)
    old.icy?.close()
    old.audio.pause()
    old.audio.removeAttribute("src")
    old.audio.load()
    old.graph?.close().catch(() => undefined)
  }
  const interrupted = useRef(false)
  useEffect(() => {
    if (interrupted.current) {
      interrupted.current = false
      pause()
    }
    return () => {
      interrupted.current = !!current.current
      disconnect()
    }
  }, [])

  function pause() {
    disconnect()
    track(undefined)
    analyse(undefined)
    measure(undefined)
    change("paused")
  }

  useEffect(() => {
    // An authoritative station removal ends the old connection. Never auto-play another station.
    if (active && air && (!Object.hasOwn(air,station) || now?.state !== "live")) {
      pause()
      warn("Эфир этой станции завершён.")
    }
  }, [active,air,station,now])

  useEffect(() => {
    if (current.current) current.current.audio.volume = volume / 100
  }, [volume])

  function play(id: Station, plain = false, automatic = false, continued?: StreamLease) {
    const path = !lab && (id==="ai" || id==="release") ? "/api/v1/radio/"+id+"/stream" :
      !lab && id === "main" && air?.main?.first ? "/radio/first" : streamPath(id)
    if (!path || !stations.includes(id)) return
    let resource: string
    let lease = continued
    try {
      if (!lab && ids.includes(id as Channel) && !lease) lease = newStreamLease(air?.[id])
      resource = streamUrl(path, lease)
    } catch (error) {
      warn(error instanceof Error ? error.message : "Не удалось открыть сессию радио.")
      return
    }
    stopLibrary()
    disconnect()
    select(id)
    track(undefined)
    changed(false)
    warn("")
    change("connecting")
    measure(undefined)
    analyse(undefined)
    firstVisit.current = false
    const audio = new Audio()
    const live: Connection = {audio,station:id}
    current.current = live
    const fresh = () => current.current === live
    function failure(text: string) {
      if (!fresh()) return
      pause()
      change("error")
      warn(text)
    }
    function watchdog() {
      clearTimeout(live.timer)
      live.timer = setTimeout(() => live.icy ? fallback() : failure("Станция долго не отвечает."), 15000)
    }
    audio.volume = volume / 100
    audio.onplaying = () => {
      if (fresh()) { clearTimeout(live.timer); change("playing") }
    }
    audio.onwaiting = () => {
      if (fresh()) { change("buffering"); measure(undefined); track(undefined); watchdog() }
    }
    audio.onpause = () => { if (fresh()) pause() }
    function fallback() {
      if (fresh()) play(id,true,automatic,lease)
    }
    audio.onerror = audio.onended = () => live.icy ? fallback() : failure("Поток прерван или недоступен.")
    // Keep automatically started beta audio native. A manual play with spectrum
    // enabled can attach Web Audio once the user's gesture has resumed its context.
    if ((!listener || (!automatic && visualization === "spectrum")) && window.AudioContext) {
      try {
        const ctx = live.graph = new AudioContext()
        const analyser = ctx.createAnalyser()
        analyser.fftSize = 4096
        analyser.smoothingTimeConstant = 0.1
        analyser.maxDecibels = -5
        analyser.connect(ctx.destination)
        if (listener) {
          ctx.resume().then(() => {
            if (!fresh() || ctx.state !== "running") return
            ctx.createMediaElementSource(audio).connect(analyser)
            analyse(analyser)
          }).catch(() => undefined)
        } else {
          ctx.createMediaElementSource(audio).connect(analyser)
          ctx.onstatechange = () => {
            if (fresh() && ctx.state === "suspended" && !audio.paused) {
              failure("Браузер приостановил аудио.")
            }
          }
          ctx.resume().then(() => { if (fresh()) analyse(analyser) })
            .catch(() => failure("Браузер заблокировал аудио."))
        }
      } catch {
        // A browser may implement audio playback without supporting a Web Audio source.
        analyse(undefined)
      }
    }
    watchdog()
    if (!plain && supportsIcy()) {
      try { live.icy = connectIcy(audio,resource,fallback) }
      catch { fallback(); return }
    } else audio.src = resource
    audio.play().catch(error => {
      if (!fresh()) return
      if (automatic && error?.name === "NotAllowedError") {
        pause()
        change("idle")
        warn("Для запуска звука нажмите «Слушать».")
      } else if (live.icy) fallback()
      else failure("Не удалось начать воспроизведение.")
    })
  }

  useEffect(() => {
    if (!firstVisit.current) return
    if (!open || problem || active || !listener) { firstVisit.current = false; return }
    if (!air || !preferencesReady) return
    // The initial server response must include the main beta stream.
    // No surprise playback after a pause, an empty station list or a retry.
    firstVisit.current = false
    if (autoplay && !document.hidden && air.main?.first && station && status === "idle") {
      play(station, false, true)
    }
  }, [open, problem, active, listener, air, station, status, preferencesReady, autoplay])

  useEffect(() => {
    if (status !== "playing") return
    const update = () => track(cursor(current.current,now))
    update()
    const timer = setInterval(update,SAMPLE_MS)
    return () => clearInterval(timer)
  }, [status, station, now])

  useEffect(() => {
    if (!open || !node || status !== "playing" || (!lab && visualization !== "spectrum")) return
    const data = new Uint8Array(node.frequencyBinCount)
    const timer = setInterval(() => {
      node.getByteFrequencyData(data)
      measure(spectrum(data, node.context.sampleRate))
    }, window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 500 : 80)
    return () => { clearInterval(timer); measure(undefined) }
  }, [node, open, status, lab, visualization])

  const marker = sample?.marker
  // Only for the synthetic lab: detect a disagreement between a tone and its marker.
  // Never infer an airing ID from a frequency. Several airings share the same tone.
  function signalMatches(event: Airing, resample = false) {
    const expected = lab && /^tone-(\d+)$/.exec(event.version_id)
    if (!expected || !node || !open) return true
    let hz = signal?.hz
    if (resample) {
      const bins = new Uint8Array(node.frequencyBinCount)
      node.getByteFrequencyData(bins)
      hz = spectrum(bins,node.context.sampleRate).hz
    }
    return !!hz && Math.abs(hz - Number(expected[1])) <= node.context.sampleRate / node.fftSize * 2
  }
  const heard = status === "playing" && sample?.station === station && marker && freshHistory() && signalMatches(marker)
    ? history.find(row => sameAiring(row,marker)) : undefined
  const displayed = heard ?? (now?.first ? history[0] : undefined)
  const card = displayed?.details
  useListening(session,heard?.version_id,!!heard && !lab && !personal,sample?.elapsed,heard?.airing_id)
  function choose(event: Entry, selection: Target["selection"]) {
    const visible = shown.current
    if (!freshHistory() || !history.some(row => sameAiring(row,event)) || (selection === "cursor" && (
      !sameAiring(heard,event) || current.current?.station !== station ||
      !visible?.isConnected || visible.textContent !== heading(event) ||
      visible.dataset.airing !== event.airing_id || !sameAiring(event,cursor(current.current,now)?.marker) ||
      !signalMatches(event,true)
    ))) {
      track(undefined)
      changed(true)
      return
    }
    changed(false)
    describe(event.caption ?? "")
    focus(Object.freeze({station_id:station, sequence:event.sequence, version_id:event.version_id, airing_id:event.airing_id, selection,
      position_ms:selection==="cursor"&&sample?.elapsed!=null&&sample.elapsed<=480000?Math.round(sample.elapsed):undefined}))
  }
  function tune(id: Station) {
    if (id===station && active) return
    select(id)
    remember({station_id:id})
    if (active || (!lab && ids.includes(id as Channel))) play(id)
    else { change("idle"); warn("") }
  }
  if (personal) return <PersonalRadio session={session} api={api} minimized={!open} initial={personal} expand={expand}
    collection={collection} back={()=>{prefer(undefined);cycle(false)}}/>
  if (!open) return (active || resume) ? <aside className="lab-mini">
    <button className="ghost" onClick={expand}>
      {!lab && displayed ? <ArtworkView api={api} artwork={card?.cover}/> : <Radio size={19}/>}
      <span className="zr-mini-title">{!station ? (problem==="network"?"Нет связи · К эфиру":"К выбору станции") :
        stationName(station)+" · "+(resume ? statuses[status] : heard?.caption || heard?.version_id ||
          (displayed?.caption ? "На сервере · " + displayed.caption : statuses[status]))}</span>
    </button>
    {displayed && !lab && <><AiBadge value={card?.used_ai}/><TrackActions trackId={card?.track_id} versionId={displayed.version_id}/></>}
    {station && <button className="ghost" aria-label={active ? "Пауза" : status==="paused" ? "Продолжить эфир" : "Повторить подключение"}
      onClick={() => active ? pause() : play(station)}>{active ? <Pause/> : status==="paused" ? <Play/> : <RefreshCw/>}</button>}
  </aside> : null
  return <main className={"shell radio-test" + (listener ? " radio-listener" : "")}>
    <div className={lab ? "heading" : "heading zr-live-head"}>{lab ? <>
      <small>ЛОКАЛЬНЫЙ СТЕНД</small><h1>Тест эфира</h1>
      <p>Начните с тихой громкости.</p>
    </> : <><small>RADIO ZRD</small><h1>Прямой эфир</h1>
      <div className="zr-live-tools">
        <button className="ghost" onClick={() => {pause(); prefer(channelOf(station))}}>Музыкальные предпочтения</button>
        {canRate && <a className="primary" href="#library/search">Найти трек</a>}
        {canRate && <a className="tr-link" href="#charts"><Trophy size={17}/>Таблица лидеров</a>}
      </div></>}</div>
    {problem && !target && <section className="lab-alert" role="alert">
      {lab && problem === "setup" ? <><b>Для теста запустите стенд эфира</b>
        <code>docker compose --profile radio up -d --build preview</code>
        <a href="http://127.0.0.1:8781/">Открыть стенд эфира на порту 8781</a></>
        : problem === "signin" ? <><p>Чтобы открыть карточки треков, войдите повторно.</p>
          {authError && <p>{authError}</p>}</>
        : <p>Нет связи с сервером метаданных.</p>}
      {problem === "signin" && reauthorize
        ? <button className="ghost" onClick={login} disabled={signing}>Войти повторно</button>
        : <button className="ghost" onClick={retry}><RefreshCw size={17}/>Проверить снова</button>}
    </section>}
    {!lab && session && <section className="zr-stations" aria-label="Радиостанции">
      {ids.map(id=>{
        const info=air?.[id], item=info?.history?.[0]
        const playable=info?.state==="live"
        const combined=id==="main" && playable && !info.ready
        const Icon=id==="main"?AudioLines:id==="ai"?Sparkles:Disc3
        return <article key={id} data-station={id} data-selected={station===id}>
          <div className="zr-station-row">
            {item?.details?.cover ? <ArtworkView api={api} artwork={item.details.cover}/> : <span><Icon size={28}/></span>}
            <div className="zr-station-info">
              {playable ? <div className="lab-stations"><button aria-pressed={station===id} onClick={()=>tune(id)}>
                {info.name}<Play size={15}/></button></div> : <strong>{channels[id].name}</strong>}
              <small>{combined?"Демки и релизы в одном потоке":channels[id].text}</small>
            </div>
          </div>
          <div className="zr-station-title">{playable ? info.caption : info?.eligible===0 ? "пока нет одобренных треков" :
            !air ? "Проверяем эфир…" : info?.eligible ? "Готовится к эфиру" : "Статус временно недоступен"}</div>
          {!playable && info?.eligible===0 && <small>Выберите другую станцию или найдите трек в фонотеке.</small>}
          {!playable && info && info.eligible!==0 && <button className="ghost" onClick={()=>{pause();cycle(true);prefer(id)}}>
            <Play size={15}/>Подборка по кругу · {channels[id].name}</button>}
          <footer><span>{info?.eligible===undefined ? "" : (combined?"Демок · ":"Треков · ")+info.eligible}</span>
            {counts[id]!==undefined && <span aria-label={"Слушателей "+counts[id]}><Headphones size={14}/>{counts[id]}</span>}
            <button className="ghost" aria-label={"Фильтры · "+channels[id].name} onClick={()=>{pause();prefer(id)}}>
              <SlidersHorizontal size={15}/>Фильтры</button>
          </footer>
        </article>
      })}
    </section>}
    {session && !lab && <Editorial session={session}/>}
    <div className="lab-layout">
      <section className="settings">
        <div className="row"><h2>Плеер</h2><span role="status">{statuses[status]}</span></div>
        {stations.some(id=>lab || !session || !ids.includes(id as Channel)) && <div className="lab-stations">
          {stations.filter(id=>lab || !session || !ids.includes(id as Channel)).map(id =>
            <button key={id} aria-pressed={station === id} onClick={()=>tune(id)}><Radio size={17}/>{stationName(id)}</button>)}
        </div>}
        {!stations.length && !problem && <p>{air ? "Сейчас нет станций в эфире." : "Ищем доступные станции…"}</p>}
        {resume && !station && stations.length>0 && <p>Станция недоступна. Выберите другую станцию выше.</p>}
        {!lab && now?.first && <div className="first-now">
          <small>{heard ? "СЕЙЧАС У ВАС" : "НА СЕРВЕРЕ"}</small>
          <div className="radio-current">
            <ArtworkView api={api} artwork={card?.cover}/>
            <div>
              <h2>{displayed?.caption || now.caption || "Название пока недоступно"}</h2>
              {card?.playable===false&&<small>Только в эфире</small>}
              {card && <p>{[card.genre,card.style,card.bpm && card.bpm + " BPM",card.key,card.city].filter(Boolean).join(" · ")}</p>}
              {displayed && <><AiBadge value={card?.used_ai} full/><TrackActions trackId={card?.track_id} versionId={displayed.version_id}/></>}
              {session && displayed && <div className="mz-actions">
                {canRate && <button type="button" className="primary" disabled={!heard}
                  title={heard?"Оставить отзыв":"Дождитесь синхронизации или выберите эфир из истории"}
                  onClick={()=>{if(heard)choose(heard,"cursor")}}>Оставить отзыв</button>}
                <TopButton session={session} version={displayed.version_id}/>
                <ReviewArchive session={session} version={displayed.version_id} airing={heard?.airing_id}
                  live title={displayed.caption} compose={canRate}
                  positionMs={heard && status==="playing" ? sample?.elapsed : undefined}/>
              </div>}
              {card && canRate && displayed && <nav aria-label="Об этой композиции">
                <a href={"#track/" + card.track_id + "/version/" + encodeURIComponent(displayed.version_id)}>О треке</a>
                <a href={"#artist/" + card.artist_id}>Об артисте</a>
              </nav>}
            </div>
          </div>
          {!heard && <p>Из-за буфера у вас может звучать предыдущая композиция.</p>}
        </div>}
        {session && canRate && !lab && displayed && card?.duration_seconds && card.track_id && <Moments
          versionId={displayed.version_id} session={session} trackId={card.track_id} title={displayed.caption}
          playbackId={heard?.airing_id} live active={!!heard && status==="playing"} positionMs={heard?sample?.elapsed:undefined}
          durationMs={Math.round(card.duration_seconds*1000)} onOpenAt={card.playable===false?undefined:
            ms=>playLibrary({versions:[displayed.version_id],startMs:ms,fromRadio:true})}/>}
        {visualization === "spectrum" && <><div className="lab-spectrum">
          {status === "playing" && node && signal ? <>
            <svg viewBox="0 0 600 130" role="img" aria-label="Измеренный спектр от нуля до 1500 Гц">
              {signal.bars.map((bar,i) => <rect key={i} x={i*10} width="7" height={bar/2} y={130-bar/2}/>)}
            </svg>
            <div className="row"><em>0 Гц</em><em>750 Гц</em><em>1500 Гц</em></div>
          </> : <><AudioLines aria-hidden="true"/><p>{status === "playing" && !node
            ? listener && window.AudioContext ? "Спектр доступен после ручного запуска эфира"
              : "Анализатор недоступен" : "Измерений пока нет"}</p></>}
        </div>
        <div className="row lab-peak">Пик сигнала в браузере
          <strong>{signal?.hz && status === "playing" ? "≈ " + signal.hz + " Гц" : "—"}</strong>
        </div></>}
        {message && <p role={status === "idle" ? "status" : "alert"}>{message}</p>}
        <div className="row lab-play">
          <button className="primary" disabled={!active && !station}
            onClick={() => active ? pause() : play(station)}>
            {active ? <><Pause size={18}/>Пауза</> : status === "error"
              ? <><RefreshCw size={18}/>Повторить</> : <><Play size={18}/>Слушать</>}
          </button>
          <label><Volume2 size={20}/><input aria-label="Громкость" type="range" min="0" max="100"
            value={volume} onChange={event => {
              const next = Number(event.target.value)
              remember({volume: next})
              if (current.current) current.current.audio.volume = next / 100
            }}/></label>
        </div>
        <details className="zr-player-config">
          <summary>Настройки плеера</summary>
          <label>Визуализация <select value={visualization}
            onChange={event => remember({visualization: event.target.value === "spectrum" ? "spectrum" : "off"})}>
            <option value="off">Выключена</option>
            <option value="spectrum">Спектр</option>
          </select></label>
          {listener && <label className="tr-check">
            <input type="checkbox" checked={autoplay} onChange={event => {
              if (!event.target.checked) firstVisit.current = false
              remember({autoplay: event.target.checked})
            }}/>
            Автозапуск при открытии радио
          </label>}
        </details>
      </section>
      {canRate && <section className="settings lab-server">
        <div className="row"><h2>{lab ? "У слушателя" : "Сейчас у вас"}</h2></div>
        <div className="heard-card" key={heard?.airing_id ?? "unknown"}>
          {heard ? <>
            <strong ref={shown} data-airing={heard.airing_id}>{heading(heard)}</strong>
            {lab && <><code>{heard.airing_id}</code><p>Оценка по метке ICY и позиции плеера</p></>}
            <button className="primary" onClick={() => choose(heard,"cursor")}>Оценить или оставить отзыв</button>
          </> : <>
            <p>Синхронизация неизвестна. Выберите эфир из истории.</p>
            <button className="primary" disabled>Оценить или оставить отзыв</button>
          </>}
        </div>
        {lab && sample && <p>Буфер и вывод ≈ {Math.max(sample.lag,0).toFixed(2)} с
          {sample.device > 0 && " · вывод ≈ " + Math.round(sample.device*1000) + " мс"}</p>}
        {boundary && <p role="alert">Звук изменился. Проверьте карточку или выберите эфир из истории.</p>}
        {history.length && freshHistory() ? <details>
          <summary>История эфиров</summary>
          <p>Выберите прослушанный эфир вручную. Номер отличает повторные выходы трека.</p>
          {history.map(row => <div key={row.airing_id} className="zr-history-entry"><button className="ghost zr-recent-track"
            onClick={() => choose(row,"history")}>
            {!lab && <ArtworkView api={api} artwork={row.details?.cover}/>}
            <span>№{row.sequence} · {row.caption || row.version_id}</span>
          </button>{!lab && <><AiBadge value={row.details?.used_ai}/><TrackActions trackId={row.details?.track_id} versionId={row.version_id}/></>}</div>)}
        </details> : <p>История пока недоступна.</p>}
        {lab && <><h2>На сервере</h2>
        <b>{stationName(station)}</b>
        {now?.state === "live" ? <dl>
          <div><dt>Версия</dt><dd>{now.version_id ?? "—"}</dd></div>
          <div><dt>Порядковый номер</dt><dd>{now.sequence ?? "—"}</dd></div>
          <div><dt>ID эфира</dt><dd>{now.airing_id ?? "—"}</dd></div>
        </dl> : <p>{!air && !problem ? "Запрашиваем данные…" : "Нет подтверждённых данных об эфире."}</p>}
        <p>Из-за буфера браузера вы можете слышать предыдущий трек.</p></>}
        <p>Пауза разрывает соединение. Повторный запуск подключает к текущему эфиру.</p>
        {active && stations.includes(station) && <button className="ghost" onClick={() => play(station)}>
          <RefreshCw size={17}/>Переподключиться</button>}
      </section>}
    </div>
    {target && <Feedback api={api} target={target} close={() => focus(undefined)}
      lab={lab} caption={caption} reauthorize={reauthorize}/>}
  </main>
}
