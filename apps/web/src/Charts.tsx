import { reportLink } from "./reportRoute"
import {usePublicationRefresh} from "./publicationRefresh"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { explain, type Session } from "./api"
import { ArtworkView } from "./Artwork"

import { Formula, PeopleChart } from "./Specialists"
type View = "demos" | "releases" | "ai" | "discussed" | "favorites" | "debut" | "specialists" | "collaborations" | "tracks" | "artists" | "reviewers" | "participants" | "reviews"
type Period = "all" | "day" | "week" | "month"
type Filters = {period:Period,genre:string,style:string,city:string,scope:string,reviewKind:string}
import { AiBadge, type AI } from "./AiBadge"
import { TrackActions } from "./Library"
import { useListPlayback } from "./LibraryPlayer"
import { ListPlay, PlayAll } from "./ListPlay"
import { validVersion } from "./libraryApi"
import { Search, Trophy } from "lucide-react"
import "./charts.css"

type Leaders = "3" | "5" | "10" | "genre" | "all"
type Track = AI & {audience?:number,rank:number,track_id:string,track_version_id:string,version_no:number,artist_id:string,cover?:string|null,
  artist_name:string,title:string,genre:string,style:string,city:string|null,votes:number,approval_percent:number,
  score:number, playable?:boolean, winning_genre?:string}
type Artist = {debut?:string,artist_id:string,artist_name:string,city:string|null,tracks:number,charted_tracks:number,votes:number,
  rank?:number,score?:number}
type Person = {rank:number,points:number,events:number,public:boolean,name?:string,city?:string|null}
type Review = AI & {id:string,track_id:string,track_version_id:string,title:string,artist_name:string,public:boolean,mine:boolean,
  cover?:string|null,
  aired_at:string,created_at:string,genre:string,style:string,city:string|null,comment:string|null,value:1|-1|null}
type FactResult = {comments?:number,reviewers?:number,my_comments?:number,participants?:number,i_participated?:boolean}
type Page<T> = {items:T[],mine?:T[],next?:number|string|null,total?:number,minimum_votes?:number,wilson_z?:number,
  ranked?:boolean,leaders?:Leaders,qualified?:number,genres?:string[],
  since:string|null,as_of:string,time_zone:string,facts?:FactResult}

const views: Record<View,string> = {
  demos:"Демки",releases:"Релизы",ai:"ИИ",favorites:"Чаще в избранном",discussed:"Обсуждаемые",
  debut:"Новые артисты",specialists:"Специалисты",collaborations:"Коллаборации",tracks:"Треки", artists:"Артисты", reviewers:"Рецензенты", participants:"Участники", reviews:"История отзывов"
}
const periods:Record<Period,string> = {day:"За день",week:"За неделю",month:"За месяц",all:"За всё время"}
const leaders = [["10","Топ-10"],["5","Топ-5"],["3","Топ-3"],["genre","Лучшее"]] as const
const defaults: Filters = {period:"all",genre:"",style:"",city:"",scope:"public",reviewKind:"all"}
const percentage = (number:number) => number.toLocaleString("ru",{maximumFractionDigits:2}) + " %"
const trackLink = (row:{track_id:string,track_version_id:string}) =>
  "#track/" + encodeURIComponent(row.track_id) + "/version/" + encodeURIComponent(row.track_version_id)

function formattedDate(value:string,timeZone:string) {
  return new Date(value).toLocaleString("ru-RU",{dateStyle:"medium",timeStyle:"short",timeZone})
}

function GenrePicker({genres,selected,change}:{genres:string[],selected:string,change:(value:string)=>void}) {
  const [search,type] = useState("")
  const [open,expand] = useState(false)
  const picker=useRef<HTMLDivElement>(null)
  useEffect(()=>{
    if(!open)return
    const close=(event:Event)=>{
      if(!picker.current?.contains(event.target as Node))expand(false)
    }
    document.addEventListener("pointerdown",close)
    document.addEventListener("focusin",close)
    return ()=>{
      document.removeEventListener("pointerdown",close)
      document.removeEventListener("focusin",close)
    }
  },[open])
  const matches=genres.filter(g=>g.toLowerCase().includes(search.trim().toLowerCase()))
  function pick(value:string){
    type(""); expand(false); change(value)
  }
  return <div className="ch-picker" ref={picker}>
    <button className="ghost" aria-expanded={open} onClick={()=>expand(!open)}>
      <Search size={16}/>{selected||"Все жанры"}
    </button>
    {open&&<div className="ch-menu">
      <input type="search" autoFocus aria-label="Поиск жанра" placeholder="Найти жанр" value={search}
        onChange={event=>type(event.target.value)} maxLength={80}
        onKeyDown={event=>{
          if(event.key==="Escape")expand(false)
          if(event.key==="Enter"&&matches.length)pick(matches[0])
        }}/>
      <button aria-pressed={!selected} onClick={()=>pick("")}>Все жанры</button>
      {matches.map(genre=><button key={genre} aria-pressed={genre===selected} onClick={()=>pick(genre)}>{genre}</button>)}
      {!matches.length&&<p>Подходящих жанров пока нет.</p>}
    </div>}
  </div>
}

function Tracks({page,focus,api,openGenre,view}:{page:Page<Track>,focus:(row:Track)=>void,api:Session["api"],
  openGenre:(name?:string)=>void,view:View}) {
  const versions=[...new Set(page.items.filter(row=>row.playable&&validVersion(row.track_version_id))
    .map(row=>row.track_version_id))]
  const player=useListPlayback(versions)
  const genreMode=page.leaders==="genre"
  const limit=Number(page.leaders)
  const audience=view==="favorites"||view==="discussed"
  const key=(row:Track)=>row.track_id+":"+(row.winning_genre||"")
  return <>
    <div className="ch-header">
      <h2>{genreMode?"Лучший в жанре":views[view]} <span>· {page.total??page.items.length}</span></h2>
      {!!versions.length&&<PlayAll player={player}/>}
    </div>
    {audience?<p>{view==="favorites"?"По числу слушателей, добавивших трек в избранное":"По числу слушателей, оставивших отзывы о треке"}. Один человек учитывается один раз, автор не участвует.</p>:
      <p className="ch-caption">{page.items.length>0&&page.items.length<limit&&
        <>Доступно {page.items.length} из {limit}. </>}
        {genreMode&&"По одному победителю в каждом жанре. "}
        Порог участия · {page.minimum_votes} голосов. Рейтинг по нижней границе Вильсона.</p>}
    {!page.items.length&&<p>{audience?"По этим условиям ещё нет треков.":
      "Пока нет треков, набравших достаточно голосов по этим условиям. Выберите другой период или жанр."}</p>}
    <ol className="ch-list">
      {page.items.map(row => <li key={key(row)} aria-current={player.version===row.track_version_id||undefined}>
        {row.winning_genre&&<button type="button" className="ch-winning" onClick={()=>openGenre(row.winning_genre)}>
          <Trophy size={15}/>{row.winning_genre} · Рейтинг жанра ↗
        </button>}
        <span className="ch-place">{row.rank}</span>
        <div className="zrd-chart-art">
          <ArtworkView api={api} artwork={row.cover}/>
          {versions.includes(row.track_version_id)&&<ListPlay player={player} title={row.title} version={row.track_version_id}/>}
        </div>
        <div className="ch-title">
          <a href={trackLink(row)}>{row.title}</a>
          <a href={"#artist/" + row.artist_id}>{row.artist_name}</a>
          <AiBadge value={row.used_ai}/>
          <small>{[row.genre,row.style,row.city,"Версия " + row.version_no].filter(Boolean).join(" · ")}</small>
          {!versions.includes(row.track_version_id)&&<small>Прослушивание недоступно</small>}
        </div>
        <strong className="ch-score" aria-label={audience?"Слушателей":"Рейтинг Вильсона"}>
          {audience?"Слушателей · "+row.audience:percentage(row.score)}
        </strong>
        <div className="ch-actions">
          {!audience&&<small>Голосов · {row.votes} · Одобрение · {percentage(row.approval_percent)}</small>}
          <button type="button" className="ch-reviews" onClick={()=>focus(row)}>Отзывы о треке</button>
          <TrackActions trackId={row.track_id} versionId={row.track_version_id}/>
        </div>
      </li>)}
    </ol>
    {!!limit&&(page.qualified??0)>limit&&<button type="button" className="ghost" onClick={()=>openGenre()}>
      Полный рейтинг · {page.qualified}</button>}
    {!audience&&!!page.mine?.length&&<section aria-label="Мои места">
      <h2>Мои места</h2>
      <ul>{page.mine.map(row=><li key={key(row)}>
        <a href={trackLink(row)}>{row.rank} · {row.title}</a>{row.winning_genre&&" · "+row.winning_genre}
        <AiBadge value={row.used_ai}/><TrackActions trackId={row.track_id} versionId={row.track_version_id}/></li>)}</ul>
    </section>}
  </>
}

function Artists({page}:{page:Page<Artist>}) {
  return <>
    <p>{page.ranked ? "Место определяется средней оценкой Вильсона по текущим версиям в чарте."
      : "Сводка по опубликованным версиям. Места артистов появятся после согласования формулы."}</p>
    {page.ranked && !!page.mine?.length && <section aria-label="Моё место">
      <h2>Моё место · {page.mine[0].rank}</h2>
    </section>}
    {page.items.length === 0 && <p>{page.ranked ? "По выбранным условиям пока нет артистов с треками в чарте."
      : "По выбранным условиям пока нет артистов с одобренными треками."}</p>}
    {page.items.map(row => <article className="tr-summary" key={row.artist_id}>
      <div>
        <h2><a href={"#artist/" + row.artist_id}>{row.rank ? `${row.rank} · ` : ""}{row.artist_name}</a></h2>
        {row.city && <p>{row.city}</p>}
        <p>Треков · {row.tracks} · В чарте · {row.charted_tracks} · Голосов · {row.votes}</p>
        {row.score !== undefined && <p>Средняя оценка Вильсона · {percentage(row.score)}</p>}
      </div>
    </article>)}
  </>
}

function RankedPeople({page,reviewer}:{page:Page<Person>,reviewer:boolean}) {
  const own = page.mine?.[0]
  return <>
    <p>{reviewer ? "В зачёт идут баллы за подтверждённые полезные отзывы. Имена рецензентов скрыты."
      : "В зачёт идут баллы за подтверждённый вклад за выбранный период."}</p>
    {own && <section aria-label="Моё место">
      <h2>Моё место · {own.rank}</h2>
      <p>Баллы · {own.points}</p>
      {!own.public && <p>Эту позицию видите только вы.</p>}
    </section>}
    {page.items.length === 0 && <p>По выбранным условиям пока нет позиций в рейтинге.</p>}
    {page.items.map(row => <article className="tr-summary" key={row.rank}>
      <div>
        <h2>{row.rank} · {reviewer ? "Рецензент" : row.name}</h2>
        {!reviewer && row.city && <p>{row.city}</p>}
        <p>Баллы · {row.points}</p>
      </div>
    </article>)}
  </>
}

function Facts({view,facts}:{view:View,facts?:FactResult}) {
  if (!facts) return null
  const reviewer = view === "reviewers"
  return <section>
    <p>Сводка активности. Места появятся после согласования формулы.</p>
    <dl className="zrd-metadata">
      {reviewer ? <>
        <div><dt>Рецензентов</dt><dd>{facts.reviewers}</dd></div>
        <div><dt>Отзывов</dt><dd>{facts.comments}</dd></div>
        <div><dt>Моих отзывов</dt><dd>{facts.my_comments}</dd></div>
      </> : <>
        <div><dt>Участников с треками, оценками или отзывами</dt><dd>{facts.participants}</dd></div>
        <div><dt>Моя активность</dt><dd>{facts.i_participated ? "Есть" : "Пока нет"}</dd></div>
      </>}
    </dl>
  </section>
}

function History({page,api}:{page:Page<Review>,api:Session["api"]}) {
  return <>
    {page.items.length === 0 && <p>По выбранным условиям пока нет отзывов.</p>}
    {page.items.map(row => <article className="tr-summary" key={row.id}>
      <div className="zrd-chart-art"><ArtworkView api={api} artwork={row.public ? row.cover : null}/></div>
      <div>
        {row.public && <><AiBadge value={row.used_ai}/><TrackActions trackId={row.track_id} versionId={row.track_version_id}/></>}
        <h2>{row.public ? <a href={trackLink(row)}>{row.title}</a> : row.title}</h2>
        <p>{[row.artist_name,row.genre,row.style,row.city].filter(Boolean).join(" · ")}</p>
        <p>{row.mine ? "Мой отзыв · " : ""}
          {row.value === 1 ? "Одобрение" : row.value === -1 ? "Дизлайк" : "Комментарий"}
          {" · "}{formattedDate(row.created_at,page.time_zone)}</p>
        <p>Эфир · {formattedDate(row.aired_at,page.time_zone)}</p>
        <p style={{whiteSpace:"pre-wrap"}}>{row.comment ?? "Текст скрыт"}</p>
        {!row.mine && row.public && reportLink("comment",row.id) &&
          <a href={reportLink("comment",row.id)}>Пожаловаться на отзыв</a>}
      </div>
    </article>)}
  </>
}

export function Charts({session}:{session:Session}) {
  const [view,setView] = useState<View>("tracks")
  const [mode,choose] = useState<Leaders>("10")
  const automatic=["tracks","demos","releases","ai"].includes(view)
  const [filters,setFilters] = useState(defaults)
  const [focus,setFocus] = useState<Track>()
  const [page,setPage] = useState<Page<Track|Artist|Review|Person>>()
  const [cursor,setCursor] = useState<number|string>()
  const [busy,working] = useState(true)
  const [error,fail] = useState("")
  const [refresh,reload] = useState(0)
  usePublicationRefresh(() => {setCursor(undefined); reload(n=>n+1)})
  const review = view === "reviews"
  const query = new URLSearchParams({period:filters.period,kind:review ? filters.reviewKind : view})
  if (automatic) query.set("leaders",mode)
  if (filters.genre) query.set("genre",filters.genre)
  if (filters.style) query.set("style",filters.style)
  if (filters.city) query.set("city",filters.city)
  if (review) {
    query.set("scope",filters.scope)
    if (focus) { query.set("track",focus.track_id); query.set("version",focus.track_version_id) }
  }
  if (cursor !== undefined) query.set(review ? "before" : "offset",String(cursor))
  const path = (review ? "charts/reviews?" : "charts?") + query
  useEffect(() => {
    let active = true
    fail(""); working(true)
    session.api<Page<Track|Artist|Review|Person>>(path).then(result => {
      if (!active) return
      setPage(old => cursor === undefined || !old ? result : {...result,items:[...old.items,...result.items]})
    }).catch(err => {if (active) fail(explain(err))}).finally(() => {if (active) working(false)})
    return () => {active = false}
  },[session,path,cursor,refresh])
  function navigate(tab:View, track?:Track) {
    if (tab === view && track === focus) return
    setPage(undefined); setCursor(undefined); setFocus(track); setView(tab); choose("10")
    if (track) {
      setFilters({...defaults})
    }
  }
  function select(changes:Partial<Filters>,next:Leaders=mode){
    const f={...filters,...changes}
    if(next===mode&&f.period===filters.period&&f.genre===filters.genre)return
    setPage(undefined); setCursor(undefined); setFilters(f); choose(next)
  }
  function search(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const field = (name:string) => String(form.get(name) ?? "").trim()
    setCursor(undefined)
    setPage(undefined)
    setFilters({period:automatic?filters.period:field("period") as Period, genre:automatic?filters.genre:field("genre"),style:field("style"),city:field("city"),
      scope:field("scope") || "public",reviewKind:field("reviewKind") || "all"})
    reload(n => n+1)
  }
  return <main className="shell tr-page ch-page">
    <div className="ch-tools">
      <a className="tr-back" href="#radio">← К радио</a>
      <details className="ch-categories">
      <summary>Чарты и отзывы</summary>
      <nav aria-label="Виды чартов">{(Object.keys(views) as View[]).map(tab =>
        <button key={tab} type="button" className="ghost" aria-pressed={tab === view}
          onClick={event=>{event.currentTarget.closest("details")!.open=false;navigate(tab)}}>{views[tab]}</button>)}</nav>
      </details>
    </div>
    <h1>{view==="tracks"?"Таблица лидеров":views[view]}</h1>
    {automatic&&<>
      <div className="ch-select" role="group" aria-label="Размер подборки">
        {leaders.map(([n,title])=><button key={n} aria-pressed={mode===n} onClick={()=>select({},n)}>{title}</button>)}
      </div>
      <div className="ch-select ch-period" role="group" aria-label="Период">
        {(Object.keys(periods) as Period[]).map(id=><button key={id} aria-pressed={filters.period===id}
          onClick={()=>select({period:id})}>{periods[id]}</button>)}
      </div>
    </>}
    {review && focus && <p>{focus.title} · Версия {focus.version_no}{" "}
      <button type="button" className="ghost" onClick={() => navigate("reviews")}>Все треки</button></p>}
    <div className="ch-filters">
    {automatic&&<GenrePicker selected={filters.genre} genres={page?.genres??[]} change={genre=>select({genre})}/>}
    <details className="ch-more" key={view+(focus?.track_id??"")} open={!automatic}>
      <summary>{automatic?[filters.style,filters.city].filter(Boolean).join(" · ")||"Стиль и город":"Фильтры"}</summary>
      <form className="mz-form" onSubmit={search}>
      {!automatic&&<>
        <label>Период<select name="period" defaultValue={filters.period}>{Object.entries(periods).map(([id,label]) =>
          <option key={id} value={id}>{label}</option>)}</select></label>
        <label>Жанр<input name="genre" maxLength={80} defaultValue={filters.genre}/></label>
      </>}
      <label>Стиль<input name="style" maxLength={80} defaultValue={filters.style}/></label>
      <label>{view === "participants" && page?.ranked ? "Публичный город участника" : "Публичный город артиста"}
        <input name="city" maxLength={128} defaultValue={filters.city}/></label>
      {review && <>
        <label>Чьи отзывы<select name="scope" defaultValue={filters.scope}>
          <option value="public">Публичные</option><option value="given">Мои отзывы</option>
          <option value="received">Отзывы о моих треках</option></select></label>
        <label>Тип отзыва<select name="reviewKind" defaultValue={filters.reviewKind}>
          <option value="all">Любой</option><option value="like">С одобрением</option>
          <option value="dislike">С дизлайком</option><option value="comment">Без оценки</option>
        </select></label>
      </>}
      <button className="ghost" type="submit">Применить фильтры</button>
      </form>
    </details>
    </div>
    <section aria-live="polite" aria-busy={busy}>
      {busy && <p>Загружаем…</p>}
      {error && <div role="alert"><p>{error}</p>
        <button className="ghost" type="button" onClick={() => reload(n => n+1)}>Повторить</button></div>}
      {page?.since && <p>Текущий период с {formattedDate(page.since,page.time_zone)} · {page.time_zone}.</p>}
      {page && (automatic||view==="favorites"||view==="discussed") && <Tracks api={session.api} page={page as Page<Track>}
        view={view} focus={row=>navigate("reviews",row)} openGenre={genre=>select({genre:genre??filters.genre},"all")}/>}
      {view==="specialists"&&session.me.role==="owner"&&<Formula session={session} onChange={()=>reload(n=>n+1)}/>}
      {page&&(view==="collaborations"||view==="specialists")&&
        <PeopleChart page={page as unknown as Parameters<typeof PeopleChart>[0]["page"]} weighted={view==="specialists"}/>}
      {page&&view==="debut"&&<>
        <p>По дате первого одобрения доступного трека.</p>
        {!page.items.length&&<p>Нет дебютов по этим условиям.</p>}
        {(page as Page<Artist>).items.map(r=><article className="tr-summary" key={r.artist_id}><div>
          <a href={"#artist/"+r.artist_id}>{r.artist_name}</a>
          {r.debut&&<p>{formattedDate(r.debut,page.time_zone)}</p>}
        </div></article>)}
      </>}
      {page && view === "artists" && <Artists page={page as Page<Artist>}/>}
      {page && review && <History api={session.api} page={page as Page<Review>}/>}
      {page?.ranked && (view === "reviewers" || view === "participants") &&
        <RankedPeople page={page as Page<Person>} reviewer={view === "reviewers"}/>}
      {page && <Facts view={view} facts={page.facts}/>}
      {page?.next != null && <button className="ghost" type="button" disabled={busy}
        onClick={() => setCursor(page.next ?? undefined)}>Показать ещё</button>}
    </section>
  </main>
}
