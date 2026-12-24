import { Follows } from "./Follows"
import {ListeningHistory} from "./ListeningHistory"
import {Projects} from "./Projects"
import {Portfolio} from "./Portfolio"
import {Analytics, statsRoute} from "./Analytics"
import {ActivityPulse} from "./metrics"
import {isLibraryRoute, sharedRoute} from "./libraryApi"
import {FeedbackArchive,ReviewHost} from "./FeedbackArchive"
import {AddMenu, Cabinet, ProfileGate} from "./Cabinet"
import {FirstCard} from "./FirstCard"
import {CitySource, type CityPage} from "./DirectoryFilters"
import {usePublicationClock} from "./publicationRefresh"
import { Activity, useEffect, useRef, useState } from "react"
import { AlertCircle, ArrowRight, Check, ChevronDown, MapPin, Search, UserRound } from "lucide-react"
import { type City, type Me, type MembershipGate, type Session, RequestError, explain, launch, loginError } from "./api"
import { Charts } from "./Charts"
import { Community } from "./Community"
import { CommunityTabs, Navigation, communityArtist, communityRoute } from "./Navigation"
import { Forum } from "./Forum"
import { Insights } from "./Insights"
import { Reports } from "./Reports"
import { Materials } from "./Materials"
import { reportTarget } from "./reportRoute"
import { Label } from "./Label"
import { Reputation } from "./Reputation"
import { NotificationBell, Notifications } from "./Notifications"
import { Membership } from "./Membership"
import { Panel } from "./Panel"
import { LibraryProvider, Library } from "./Library"
import { MomentComposerHost } from "./Moments"
import { RadioTest } from "./RadioTest"
import { Staff } from "./Staff"
import { Music, isMusicLocation } from "./Music"
import { TrackModeration, TrackUpload } from "./Tracks"
import { uploadRoute } from "./uploadRoute"

function betaListener(session?: Session) {
  return session?.me.group_beta === true && session.me.role === "user" && !session.lab
}

function Logo() {
  return <div className="brand">
    <svg width="41" height="33" viewBox="0 0 41 33" aria-hidden="true">
      <path fill="currentColor" d="M0 13h5v7H0zM9 6h5v21H9zM18 0h5v33h-5zM27 6h5v21h-5zM36 13h5v7h-5z"/>
    </svg>
    <span>RADIO <b>ZRD</b></span>
  </div>
}

function Atlas() {
  return <svg className="atlas" viewBox="0 0 640 280" aria-hidden="true" preserveAspectRatio="xMidYMid slice">
    <defs>
      <pattern id="grid" width="21" height="21" patternUnits="userSpaceOnUse">
        <circle cx="2" cy="2" r="1.25" fill="#77866a"/>
      </pattern>
      <radialGradient id="glow"><stop stopColor="#b9f64a" stopOpacity=".22"/><stop offset="1" stopOpacity="0"/></radialGradient>
    </defs>
    <rect width="640" height="280" fill="url(#grid)" opacity=".55"/>
    <g transform="translate(332,146) rotate(-18)" fill="none" stroke="#b9f64a">
      {Array.from({ length: 25 }, (_, i) =>
        <path key={i} opacity={0.75 - i * .023} strokeWidth={1.4 / (1 + i*.12)}
          transform={"scale(" + (1 + i*.27) + ")"}
          d="M-67 -14C-88 -52 -35 -47 -2 -55S47 -36 66 -27S91 12 60 22S34 63 -5 54S-51 64 -69 35S-47 20 -67 -14Z"/>)}
      <circle r="124" fill="url(#glow)" stroke="none"/>
    </g>
    <path d="M332 0V82 M332 160V280 M0 146H291 M375 146H640" fill="none" stroke="#b9f64a" strokeOpacity=".65" strokeDasharray="3 6"/>
    <g fill="#b9f64a">
      <circle cx="332" cy="146" r="5"/>
      <path fillRule="evenodd" d="M332 137C324 130 308 116 308 102a24 24 0 1148 0C356 116 340 130 332 137M322 102a10 10 0 1020 0a10 10 0 10-20 0"/>
    </g>
  </svg>
}

function CitySelection({session, onDone}: {session: Session, onDone: (me: Me) => void}) {
  const [query, search] = useState("")
  const [items, update] = useState<City[]>([])
  const [cursor, page] = useState<string | null>(null)
  const [next, more] = useState<string | null>(null)
  const [selected, select] = useState<City>()
  const [pending, setPending] = useState(true)
  const [saving, save] = useState(false)
  const [gar, setGar] = useState<string | null>()
  const [manualAllowed, allowManual] = useState<boolean>()
  const [manualMode, setManualMode] = useState(false)
  const [manual, setManual] = useState("")
  const [region, setRegion] = useState("")
  const [searchError, searchFailed] = useState("")
  const [saveError, saveFailed] = useState("")
  const [retry, refresh] = useState(0)
  const submission = useRef<Promise<Me> | null>(null)
  useEffect(() => {
    save(false)
    return () => { submission.current = null }
  }, [session])
  useEffect(() => {
    let active = true
    setPending(true)
    searchFailed("")
    const timer = setTimeout(async () => {
      try {
        const path = "cities?q=" + encodeURIComponent(query.trim()) +
          (cursor ? "&cursor=" + encodeURIComponent(cursor) : "")
        const result = await session.api<CityPage>(path)
        if (active) {
          if (!Array.isArray(result?.items)) throw new Error("invalid_cities")
          allowManual(result.manual_allowed ?? (!session.lab || (!query.trim() && !cursor && !result.items.length)))
          setGar(result.gar_release)
          update(old => cursor ? [...new Map([...old,...result.items].map(c => [c.id,c])).values()] : result.items)
          more(result.next_cursor && result.next_cursor !== cursor ? result.next_cursor : null)
        }
      } catch (err) {
        if (active) { more(null); searchFailed(explain(err)) }
      } finally {
        if (active) setPending(false)
      }
    }, cursor ? 0 : 200)
    return () => { active = false; clearTimeout(timer) }
  }, [session, query, retry, cursor])

  const canEnter = manualAllowed ?? (!session.lab && !!searchError)
  const entering = canEnter && manualMode
  const ready = entering ? !!(manual.trim() && region.trim()) : !!selected
  async function submit() {
    if (submission.current || !ready) return
    const request = entering
      ? session.api<Me>("cities/manual", "POST", {city:manual.trim(),region:region.trim()})
      : session.api<Me>("me", "PATCH", {city_id:selected!.id})
    submission.current = request
    save(true)
    saveFailed("")
    try {
      const result = await request
      if (submission.current !== request) return
      if (!result?.city_id) return saveFailed("Сервер не подтвердил сохранение города. Повторите попытку.")
      onDone(result)
    } catch (err) {
      if (submission.current !== request) return
      const code = err instanceof RequestError && err.code
      saveFailed(code === "ambiguous_city" ? "В регионе несколько таких населённых пунктов. Выберите нужный из списка."
        : code === "unknown_city" ? "Город больше недоступен. Выберите другой населённый пункт."
        : code === "invalid_body" ? "Проверьте название населённого пункта и региона."
        : explain(err))
    } finally {
      if (submission.current === request) { submission.current = null; save(false) }
    }
  }
  return <main className="onboard">
    <section className="intro">
      <Atlas/>
      <div>
        <small>{session.me.profile_ready===false?"ШАГ 1 ИЗ 3":"ПРОФИЛЬ"}</small>
        <h1>Ваш город</h1>
        <p>Выберите населённый пункт, чтобы находить музыкантов рядом. Город можно изменить позже.</p>
        {session.lab && <p className="hint">На стенде доступен тестовый справочник.</p>}
      </div>
    </section>
    <section className="picker">
      <label className="search"><Search size={20}/>
        <input aria-label="Название города или регион" type="search" value={query}
          maxLength={128} placeholder="Город или регион" disabled={saving}
          onChange={e => {
            search(e.target.value); select(undefined); update([]); page(null); more(null)
            setManualMode(false); saveFailed("")
          }}/>
      </label>
      {canEnter && <button type="button" className="ghost" disabled={saving} aria-expanded={entering}
        onClick={() => {
          setManualMode(!entering)
          select(undefined)
          saveFailed("")
        }}>{entering ? "Вернуться к списку" : "Ввести вручную"}</button>}
      {entering ? <div className="tr-manual">
        <label>Город или населённый пункт<input type="text" value={manual} maxLength={128}
          disabled={saving} onChange={e => { setManual(e.target.value); saveFailed("") }}/></label>
        <label>Регион<input type="text" value={region} maxLength={128}
          disabled={saving} onChange={e => { setRegion(e.target.value); saveFailed("") }}/></label>
      </div> : <><div className="options" aria-busy={pending}>
        {items.map(city =>
          <button key={city.id} disabled={saving} aria-pressed={selected?.id === city.id}
            className="place" onClick={() => { select(city); saveFailed("") }}>
            <MapPin size={19}/><span>{city.canonical_name}<em>{city.region_name}</em></span>
            <i>{selected?.id === city.id && <Check size={14} strokeWidth={3}/>}</i>
          </button>)}
        {pending && <p role="status">Ищем города…</p>}
        {!pending && next && <button className="ghost" disabled={saving} onClick={() => page(next)}>
          Показать ещё<ChevronDown size={16}/></button>}
        {!pending && !items.length && !searchError && <p role="status">
          {query.trim() ? "Ничего не найдено. Проверьте название." : "Справочник пока пуст."}</p>}
      </div>
      <CitySource release={gar}/>
      {searchError && <div role="alert">Не удалось загрузить города. {searchError}
        <button className="ghost" disabled={saving} onClick={() => refresh(n=>n+1)}>Повторить поиск</button>
      </div>}</>}
      {saveError && <div role="alert">Не удалось сохранить город. {saveError}</div>}
      <button className="primary" onClick={submit} disabled={saving || !ready}>
        {saving ? "Сохраняем…" : "Сохранить город"}<ArrowRight size={20}/>
      </button>
    </section>
  </main>
}

export function App() {
  const [session, setSession] = useState<Session>()
  const [gate, setGate] = useState<MembershipGate>()
  const [expired, expire] = useState(false)
  const [verified, success] = useState<1 | 2>()
  const checking = useRef(false)
  const waiting = useRef(false)
  const [error, fail] = useState("")
  const [city, openCity] = useState(false)
  const [radio, openRadio] = useState(false)
  const [music, setMusic] = useState("")
  const [tracks, setTracks] = useState("")
  const [audioGeneration, stopRadio] = useState(0)
  function selectPage(hash: string) {
    if (waiting.current) return
    const tools = ["#manage","#add","#city","#specialty","#materials","#history","#history/comments","#history/ratings","#projects","#works","#feedback","#cabinet","#moderation","#notifications","#requests","#label","#forum","#reputation","#charts","#insights","#reports"]
    setTracks(uploadRoute(hash) || reportTarget(hash) || isLibraryRoute(hash) || statsRoute(hash) || tools.includes(hash) || communityRoute(hash) ? hash : "")
    setMusic(isMusicLocation(hash) ? hash : "")
    openRadio(!hash || hash==="#radio")
    openCity(hash==="#city")
  }
  function navigate(hash: string) {
    if (location.hash !== hash) location.hash = hash
    selectPage(hash)
    window.scrollTo?.(0,0)
  }
  useEffect(() => {
    const sync = () => {
      selectPage(location.hash)
      window.scrollTo?.(0,0)
    }
    sync()
    window.addEventListener("hashchange", sync)
    window.addEventListener("popstate", sync)
    return () => {
      window.removeEventListener("hashchange", sync)
      window.removeEventListener("popstate", sync)
    }
  }, [])
  useEffect(() => {
    if (!verified) return
    const timer = setTimeout(() => success(undefined),4000)
    return () => clearTimeout(timer)
  }, [verified])
  function requireMembership(next: MembershipGate) {
    waiting.current = true
    success(undefined)
    setGate(next)
  }
  function finish(next: Session) {
    if (session && (!session.accountId || next.accountId !== session.accountId || next.lab !== session.lab)) {
      throw new RequestError(409, "Не удалось подтвердить исходную учётную запись. Отзыв не отправлен.")
    }
    waiting.current = false
    const target=!session&&sharedRoute()
    if (target) navigate(target)
    else if (!session && !location.hash) openRadio(true)
    setSession(next)
    setGate(undefined)
    success(gate?.communities.length)
  }
  function handleExpired(err: RequestError) {
    waiting.current = true
    expire(true)
    fail(loginError(err))
  }
  function start() {
    if (checking.current || waiting.current) return
    checking.current = true
    fail("")
    launch().then(next => {
      if ("membership_required" in next) requireMembership(next)
      else finish(next)
    }).catch(err => {
      if (err instanceof RequestError && err.status === 401) handleExpired(err)
      else fail(loginError(err))
    }).finally(() => { checking.current = false })
  }
  useEffect(start, [])
  const me = session?.me
  const showPicker = session && (city || !me?.city_id)
  const listener = betaListener(session)
  const registering=me?.profile_ready===false
  const canListen = !registering && !!me?.city_id
  const catalog = !!music && !!me?.city_id
  const blocked = !!gate || expired
  const section = communityRoute(tracks)
  const upload = uploadRoute(tracks)
  usePublicationClock(registering ? undefined : session)
  const staff = me?.role === "owner" || me?.role === "admin"
  async function reauthorize() {
    if (checking.current || waiting.current) return
    checking.current = true
    try {
      const next = await launch()
      if ("membership_required" in next) requireMembership(next)
      else finish(next)
    } catch (err) {
      if (err instanceof RequestError && err.status === 401) handleExpired(err)
      else throw err
    } finally {
      checking.current = false
    }
  }
  // No library, player or hash route can mount underneath the first card.
  if (session && registering && !blocked) return <>
    <header><div className="shell"><Logo/></div></header>
    {verified && <div className="membership-ok" role="status"><Check size={18}/>Подписка подтверждена</div>}
    {showPicker
      ? <CitySelection session={session} onDone={result=>{
          setSession({...session,me:{...session.me,...result}})
          openCity(false)
        }}/>
      : <FirstCard session={session} back={()=>openCity(true)} finish={result=>{
          setSession({...session,me:{...session.me,...result}})
          navigate(sharedRoute() || "#radio")
        }}/>}
  </>
  return <>
    <header className={me?.city_id && !blocked ? "zr-member" : ""}><div className="shell">
      {me?.city_id && !blocked ? <a href="#" className="zr-home" aria-label="На главную RADIO ZRD"
        onClick={e => {e.preventDefault(); navigate("")}}><Logo/></a> : <Logo/>}
      {(gate?.lab ?? session?.lab) && <span className="tag"><i/>Стенд</span>}
      <span className="spacer"/>
      {!blocked && <>
      {me?.city_id && <a className="zr-tool-link" aria-label="Уведомления"
        aria-current={tracks === "#notifications" && !radio ? "page" : undefined}
        href="#notifications" onClick={e => {e.preventDefault(); navigate("#notifications")}}>{session && <NotificationBell session={session}/>}</a>}
      {me?.city_id && <a className="zr-tool-link" href="#cabinet" aria-label="Профиль"><UserRound size={20}/></a>}
      </>}
    </div></header>
    {gate && <Membership gate={gate} update={requireMembership} finish={finish}/>}
    {expired && <main className="notice"><p role="alert">{error}</p></main>}
    {verified && !blocked && <div className="membership-ok" role="status">
      <Check size={18}/>{verified === 1 ? "Подписка подтверждена" : "Обе подписки подтверждены"}</div>}
    <Activity mode={blocked ? "hidden" : "visible"}>
    <LibraryProvider session={session} onPlay={()=>stopRadio(n=>n+1)}>
    {session && me?.city_id && !blocked && <><MomentComposerHost session={session}/><ReviewHost session={session}/><ActivityPulse session={session}/></>}
    <div hidden={!!session && radio && !showPicker}>
    {!session ? !blocked && <main className="notice">{error
      ? <><div role="alert"><AlertCircle/>{error}</div>
        {location.pathname !== "/closed/" && <button className="ghost" onClick={start}>Повторить вход</button>}</>
      : <p role="status">Проверяем вход…</p>}</main>
    : showPicker ? <CitySelection session={session}
        onDone={me => {setSession({...session, me:{...session.me, ...me}}); navigate(city?"#cabinet":location.hash || "#radio")}}/>
    : tracks==="#following"? <Follows session={session}/>
    : section ? <div className="zr-community"><CommunityTabs section={section} route={tracks}/>
        <Community session={session} section={section} artist={communityArtist(tracks)} key={tracks} route={tracks}/></div>
    : tracks==="#add" ? <AddMenu session={session}/>
    : tracks === "#materials" ? <Materials session={session}/>
    : tracks === "#reports" || reportTarget(tracks) ? <Reports key={tracks} session={session} target={reportTarget(tracks)}/>
    : tracks.startsWith("#history") ? <ListeningHistory session={session} route={tracks} key={tracks}/>
    : tracks === "#projects" ? <><CommunityTabs route={tracks}/><Projects session={session}/></>
    : tracks === "#works" ? <main className="shell tr-page"><Portfolio session={session} mine/></main>
    : tracks === "#feedback" ? <FeedbackArchive session={session}/>
    : tracks === "#cabinet" ? <Cabinet session={session}/>
    : tracks === "#specialty" ? <FirstCard upgrade session={session} back={()=>navigate("#cabinet")} finish={result=>{
        setSession({...session,me:{...session.me,...result}})
        navigate("#music")
      }}/>
    : statsRoute(tracks) ? <Analytics session={session} route={tracks} key={tracks}/>
    : isLibraryRoute(tracks) ? <Library key={tracks} route={tracks}/>
    : tracks === "#insights" ? <Insights session={session}/>
    : tracks === "#charts" ? <Charts session={session}/>
    : tracks === "#reputation" ? <Reputation session={session}/>
    : tracks === "#forum" ? <Forum session={session}/>
    : tracks === "#notifications" ? <Notifications session={session}/>
    : tracks === "#requests" || tracks === "#label" ?
        <div className="shell tr-page">
          <a className="tr-back" href="#">На главную</a>
          <Label session={session} personal={!staff || tracks === "#requests"}/>
        </div>
    : upload ? <ProfileGate session={session}><TrackUpload key={tracks} session={session} reauthorize={reauthorize} previousTrack={upload.previousTrack}/></ProfileGate>
    : tracks === "#moderation" ? <TrackModeration session={session} reauthorize={reauthorize}
      visible={!radio} onPlay={() => stopRadio(n => n+1)}/>
    : catalog ? <Music session={session} onPlay={() => stopRadio(n => n+1)}/>
    : tracks==="#manage" && me?.role === "owner" ? <Panel session={session}/>
    : tracks==="#manage" && me?.role === "admin" ? <main className="shell dashboard">
      <h1 className="heading">Панель администратора</h1><Staff session={session}/></main>
    : radio ? null : <main className="notice"><p>Раздел недоступен.</p><a href="#radio">К эфиру</a></main>}
    </div>
    {canListen && session && <RadioTest session={session} key={audioGeneration} api={session.api} open={radio} lab={session.lab}
      listener={listener} canRate={!!me?.city_id} preferenceAccount={session.accountId} autoStart={false}
      reauthorize={reauthorize} expand={() => navigate("#radio")}/>}
    {!!session && !!me?.city_id && !blocked &&
      <Navigation radio={radio} route={tracks} section={section} navigate={navigate}/>}
    </LibraryProvider>
    </Activity>
  </>
}
