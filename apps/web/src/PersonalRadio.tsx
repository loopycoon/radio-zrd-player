import {usePublicationRefresh} from "./publicationRefresh"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { ArrowLeft, Pause, Play, Radio, Search } from "lucide-react"
import { ArtworkView } from "./Artwork"
import { type Session, explain } from "./api"
import { LabelPicker } from "./TrackDetails"
import { newStreamLease, streamUrl, type StreamLease, type StreamScope } from "./streamLease"

import { TrackActions, stopLibrary } from "./Library"
import { playLibrary } from "./LibraryPlayer"
import { Moments } from "./Moments"
import { type AI, AiBadge } from "./AiBadge"
import {useListening} from "./metrics"
import {TrackRating} from "./TrackRating"
import {TopButton} from "./Editorial"
import {channels,ids,type Channel} from "./stations"

type Filters = {station?:Channel,ai?:boolean, q: string, genre: string, styles: string[], artist: string, city: string,
  genres:string[],artists:string[],subgenres:string[],keywords:string[],instrumental:boolean|null,year:number|null,
  minimum: number | null, maximum: number | null, key: string | null}
type Track = AI & {duration_seconds?:number, playable?:boolean, id: string, track_id: string, title: string, artist: string, genre?: string,
  style?: string, city?: string, bpm?: number, cover?: string}
type Preferences = StreamScope & {genres: string[], styles: string[], keys: string[], filters: Partial<Filters>,
  subgenres?:string[],keywords?:string[],artists?:string[],
  favorites: Record<string, Filters>, recent: Filters[],
  history: (AI & {id: string, track_id?:string, title: string, artist: string, heard_at: string, cover?: string | null})[]}
type Selection = {items: Track[], total: number, favorites?: Preferences["favorites"], recent?: Filters[]}
const empty: Filters = {q:"", genre:"", styles:[], artist:"", city:"", minimum:null, maximum:null, key:null,
  genres:[],artists:[],subgenres:[],keywords:[],instrumental:null,year:null}
function normalize(value:Partial<Filters>,initial?:Channel):Filters {
  const station=value.station??(value.ai?"ai":initial)
  const genres=value.genres?.length?value.genres:value.genre?[value.genre]:[]
  return {...empty,...value,station,genres,genre:"",ai:undefined}
}
const version = /^[a-zA-Z0-9_-]{1,128}$/

export function PersonalRadio({api, session, back, minimized=false, expand, initial, collection=false}: {
  collection?:boolean,
  initial?:Channel,
  session?:Session, api: Session["api"], back: () => void, minimized?: boolean, expand?: () => void
}) {
  const [elapsed,position] = useState(0)
  const [paused,setPaused] = useState(true)
  const [preferences, pref] = useState<Preferences>()
  const [draft, setDraft] = useState(empty)
  const [selected, setSelected] = useState(empty)
  const [results, found] = useState<Selection>()
  const [loaded, count] = useState(0)
  const [searching, busy] = useState(false)
  const [error, fail] = useState("")
  const [audioError, failAudio] = useState("")
  const [playing, current] = useState<string>()
  const [label, name] = useState("")
  const audio = useRef<HTMLAudioElement>(null)
  const playback = useRef<StreamLease | undefined>(undefined)
  const live = useRef(false)
  const locked = useRef(false)
  usePublicationRefresh(() => {
    // Refresh only the recordings still visible here. Do not save a new search,
    // reset the filters or interrupt the current element for a metadata edit.
    const ids = Array.from(new Set([...(results?.items.map(t=>t.id)??[]),
      ...(preferences?.history.map(t=>t.id)??[]),...(playing?[playing]:[])]))
    for (let i=0;i<ids.length;i+=100) {
      const versions=ids.slice(i,i+100)
      void api<{items:Track[]}>("radio/selection/cards","POST",{versions}).then(({items})=>{
        if (!live.current || !Array.isArray(items)) return
        const cards=new Map(items.map(t=>[t.id,t]))
        found(old=>old && {...old,items:old.items.map(t=>cards.get(t.id)??t)})
        pref(old=>old && {...old,history:old.history.map(t=>({...t,...cards.get(t.id)}))})
      }).catch(()=>undefined)
    }
  })
  useEffect(() => {
    let active = true
    live.current = true
    const player = audio.current
    api<Preferences>("radio/preferences").then(data => {
      if (!active) return
      pref(data)
      const saved=normalize(data.filters,initial)
      const preset={...empty,station:initial}
      setDraft(collection || initial && saved.station!==initial ? preset : saved)
    }).catch(error => { if (active) fail(explain(error)) })
    return () => {
      active = false
      live.current = false
      if (player?.hasAttribute("src")) {
        player.pause()
        player.removeAttribute("src")
        player.load()
      }
    }
  }, [api,initial,collection])
  const started=useRef(false)
  useEffect(()=>{
    if(!collection||!initial||started.current||!preferences)return
    started.current=true
    void search({...empty,station:initial},{},true)
  },[preferences,initial,collection])

  function update<K extends keyof Filters>(key: K, value: Filters[K]) {
    setDraft(old => ({...old, [key]:value}))
  }
  function stop() {
    const player = audio.current
    if (player?.hasAttribute("src")) {
      player.pause()
      player.removeAttribute("src")
      player.load()
    }
    playback.current = undefined
    current(undefined)
  }
  async function search(filters: Filters, extras: {save?: string, remove?: string, offset?: number} = {}, listen=false) {
    if (locked.current) return
    if (filters.minimum !== null && filters.maximum !== null && filters.minimum > filters.maximum) {
      fail("Нижняя граница BPM должна быть не выше верхней.")
      return
    }
    locked.current = true
    busy(true)
    fail("")
    try {
      const data = await api<Selection>("radio/selection", "POST", {filters,...extras,...(collection?{collection:true}:{})})
      if (!live.current) return
      if (!data || !Array.isArray(data.items) || !Number.isSafeInteger(data.total)) throw new Error()
      if (!extras.offset && !extras.save && !extras.remove) { stop(); failAudio("") }
      if (extras.offset) found(old => ({
        ...data,
        items: [...new Map([...(old?.items ?? []), ...data.items].map(track => [track.id, track])).values()]
      }))
      else { found(data); setSelected(filters) }
      count((extras.offset ?? 0) + data.items.length)
      pref(old => old && ({...old, favorites:data.favorites ?? old.favorites, recent:data.recent ?? old.recent}))
      if (listen && data.items.length) play(data.items[0],undefined,filters.station)
      return data
    } catch (error) { if (live.current) fail(explain(error)) }
    finally { locked.current = false; if (live.current) busy(false) }
  }
  function play(item: Pick<Track,"id">, previous?: string, channel=selected.station) {
    const player = audio.current
    if (!player || !version.test(item.id)) return
    try {
      stopLibrary()
      position(0)
      playback.current = newStreamLease(preferences, previous)
      player.src = streamUrl("/api/v1/radio/personal/" + (channel?channel+"/":"") + item.id, playback.current)
    } catch (error) {
      failAudio(error instanceof Error ? error.message : "Не удалось открыть сессию радио.")
      return
    }
    current(item.id)
    failAudio("")
    void player.play().catch(error => {
      if (live.current && error?.name !== "AbortError")
        failAudio("Не удалось начать воспроизведение. Нажмите «Воспроизвести» ещё раз.")
    })
  }
  function next() {
    if (preferences?.single_stream && (!audio.current?.ended || !playback.current)) return
    const index = results?.items.findIndex(row => row.id === playing) ?? -1
    const item = index >= 0 ? results?.items[index+1] : undefined
    if (item) play(item, playback.current?.id)
    else if (results && index>=0 && loaded < results.total) {
      const prior = playback.current
      void search(selected,{offset:loaded}).then(data=>{
        if (!live.current || prior !== playback.current || !audio.current?.ended) return
        const upcoming=data?.items.find(row=>!results.items.some(old=>old.id===row.id))
        if (upcoming) play(upcoming,prior?.id)
        else stop()
      })
    } else if(collection && index>=0 && results?.items.length && selected.station===initial){
      // Start a fresh lease. The server rechecks rights and category on every play.
      play(results.items[0],playback.current?.id)
    } else stop()
  }
  function submit(event: FormEvent) {
    event.preventDefault()
    void search(draft)
  }
  const track = results?.items.find(item => item.id === playing)
  useListening(session,track?.id,!!track && !paused && !audioError,elapsed)
  const station=draft.station??"main"
  return <>
    {minimized && <aside className="lab-mini">
      <button className="ghost" onClick={expand}>
        {track ? <ArtworkView api={api} artwork={track.cover}/> : <Radio size={19}/>}
        <span className="zr-mini-title">{audioError || (track ? track.artist + " — " + track.title : "Персональная подборка")}</span>
      </button>
      {track && <TrackActions trackId={track.track_id} versionId={track.id}/>}
      {track && <button className="ghost" aria-label={paused ? "Продолжить подборку" : "Пауза"}
        onClick={() => {
          if (!paused) audio.current?.pause()
          else void audio.current?.play().catch(() => failAudio("Откройте подборку для повтора."))
        }}>{paused ? <Play/> : <Pause/>}</button>}
    </aside>}
    <div hidden={minimized}>
    <main className="shell radio-test">
    <section className="settings zr-personal">
    <button className="ghost" onClick={back}><ArrowLeft size={17}/>К прямому эфиру</button>
    <h2>{collection&&initial?"Подборка · "+channels[initial].name:"Персональная подборка"}</h2>
    {collection&&!!results?.items.length&&<p>Подборка по кругу. После последнего трека снова играет первый.</p>}
    {collection&&searching&&!results&&<p role="status">Ищем доступные композиции…</p>}
    <small>В одной категории достаточно одного совпадения. Условия разных категорий применяются вместе.</small>
    {!preferences && !error && <p role="status">Загружаем настройки подбора…</p>}
    {preferences && !collection && <>
      <form className="zr-filters" onSubmit={submit}>
        <label>Радиостанция<select value={station} onChange={e=>update("station",e.target.value as Channel)}>
          {ids.map(id=><option key={id} value={id}>{channels[id].name}</option>)}
        </select></label>
        <label>Поиск по каталогу<input type="search" maxLength={160} value={draft.q}
          placeholder="Название или описание" onChange={event => update("q",event.target.value)}/></label>
        {([["genres","Жанры"],["styles","Стили"],["subgenres","Поджанры"],["keywords","Ключевые слова"],
          ["artists","Исполнители"]] as const).map(([field,name])=><LabelPicker
          key={field+":"+station} name={name} values={draft[field]} available={preferences[field]??[]}
          change={values=>update(field,values)}/>)}
        {!!draft.artist && <label>Часть имени исполнителя<input value={draft.artist}
          onChange={event=>update("artist",event.target.value)}/></label>}
        <label>Вокал<select value={draft.instrumental===null?"":String(draft.instrumental)}
          onChange={event=>update("instrumental",event.target.value===""?null:event.target.value==="true")}>
          <option value="">Любой вариант</option><option value="true">Инструментал</option>
          <option value="false">С вокалом</option>
        </select></label>
        <label>Год выпуска<input type="number" min={1000} max={9999} value={draft.year??""}
          onChange={event=>update("year",event.target.value?Number(event.target.value):null)}/></label>
        <label>Город<input maxLength={128} value={draft.city} onChange={event => update("city",event.target.value)}/></label>
        <label>BPM от<input type="number" min=".01" max="999" step=".01" value={draft.minimum ?? ""}
          onChange={event => update("minimum", event.target.value ? Number(event.target.value) : null)}/></label>
        <label>BPM до<input type="number" min=".01" max="999" step=".01" value={draft.maximum ?? ""}
          onChange={event => update("maximum", event.target.value ? Number(event.target.value) : null)}/></label>
        <label>Тональность<select value={draft.key ?? ""} onChange={event => update("key",event.target.value || null)}>
          <option value="">Любая</option>
          {preferences.keys.map(key => <option key={key}>{key}</option>)}
        </select></label>
        <div className="mz-actions zr-wide">
          <button className="primary" type="button" disabled={searching}
            onClick={event=>{if(event.currentTarget.form?.reportValidity())void search(draft,{},true)}}>
            <Play size={16}/>Подобрать и слушать</button>
          <button className="ghost" disabled={searching}><Search size={16}/>Найти треки</button>
          <button className="ghost" type="button" disabled={searching}
            onClick={() => {const clear={...empty,station};setDraft(clear); void search(clear) }}>Сбросить фильтры</button>
        </div>
      </form>
      {(results || Object.keys(preferences.favorites).length > 0) && <details>
        <summary>Сохранённые фильтры</summary>
        {Object.entries(preferences.favorites).map(([key,filter]) => <div className="mz-actions" key={key}>
          <button className="ghost" disabled={searching} onClick={() => {
            const next=normalize(filter,initial);setDraft(next);void search(next)
          }}>{key}</button>
          <button className="ghost" disabled={searching} aria-label={"Удалить фильтр «" + key + "»"}
            onClick={() => search(selected,{remove:key})}>Удалить</button>
        </div>)}
        {results && <div className="mz-actions">
          <label>Название фильтра<input maxLength={80} value={label} onChange={event => name(event.target.value)}/></label>
          <button className="ghost" disabled={searching || !label.trim()} onClick={() => {
            void search(selected,{save:label.trim()})
          }}>Сохранить текущие</button>
        </div>}
      </details>}
      {!!preferences.recent.length && <details>
        <summary>Недавние фильтры</summary>
        {preferences.recent.map((filter,i) => <button key={i} className="ghost" disabled={searching}
          onClick={() => { const next=normalize(filter,initial); setDraft(next); void search(next) }}>
          {[filter.station&&channels[filter.station]?.name,filter.q,filter.genre,...filter.genres??[],...filter.styles??[],
            ...filter.subgenres??[],...filter.keywords??[],...filter.artists??[],filter.artist,filter.city,filter.key,filter.year,
            filter.instrumental==null?null:filter.instrumental?"Инструментал":"С вокалом",
            (filter.minimum || filter.maximum) && [filter.minimum,filter.maximum].filter(v => v !== null).join("–") + " BPM"
          ].filter(Boolean).join(" · ") || "Все треки"}</button>)}
      </details>}
      {!!preferences.history.length && <details>
        <summary>Недавние прослушивания</summary>
        <ul className="zr-recent">{preferences.history.map(row => <li className="zr-recent-track" key={row.id}>
          <ArtworkView api={api} artwork={row.cover}/><span>{row.artist} — {row.title} <AiBadge value={row.used_ai}/></span>
          <TrackActions trackId={row.track_id} versionId={row.id}/>
        </li>)}</ul>
      </details>}
    </>}
    {error && <p role="alert">{error}</p>}
    {searching && <p role="status">Ищем треки…</p>}
    {collection && results && !results.total && <p>Нет композиций с разрешением на личное прослушивание. Выберите другую станцию.</p>}
    {collection && preferences && error && <button className="ghost" disabled={searching} onClick={()=>void search({...empty,station:initial},{},true)}>Повторить подборку</button>}
    {results && <p role="status">{results.total ? "Найдено треков: " + results.total : "Подходящих композиций нет."}</p>}
    {track && <div className="radio-current"><ArtworkView api={api} artwork={track.cover}/>
      <strong>{track.artist} — {track.title}</strong><AiBadge value={track.used_ai}/><TrackActions trackId={track.track_id} versionId={track.id}/></div>}
    {session && track && <div className="mz-actions">
      <TopButton session={session} version={track.id}/>
      <TrackRating session={session} version={track.id}/>
    </div>}
    {track?.playable===false&&<small>Только в эфире</small>}
    {session && track && track.duration_seconds && <Moments session={session} trackId={track.track_id} versionId={track.id}
      title={track.title} durationMs={Math.round(track.duration_seconds*1000)} active={!paused} positionMs={elapsed}
      onOpenAt={track.playable===false?undefined:ms=>playLibrary({versions:[track.id],startMs:ms,fromRadio:true})}/>}
    <audio onTimeUpdate={e=>position(Math.floor(e.currentTarget.currentTime*1000))} ref={audio} controls hidden={!playing} preload="none" aria-label="Плеер персональной подборки"
      onPlay={() => setPaused(false)} onPause={() => setPaused(true)}
      onEnded={next} onError={() => failAudio("Трек недоступен. Выберите другую композицию или обновите поиск.")}/>
    {audioError && <p role="alert">{audioError}</p>}
    {results && results.items.length > 0 && <ol className="zr-queue" aria-label="Очередь">
      {results.items.map(item => <li key={item.id}>
        <ArtworkView api={api} artwork={item.cover}/>
        <div><strong>{item.artist} — {item.title}</strong><AiBadge value={item.used_ai}/><TrackActions trackId={item.track_id} versionId={item.id}/>
          <p>{[item.genre,item.style,item.city,item.bpm && item.bpm + " BPM"].filter(Boolean).join(" · ")}</p></div>
        <button className="ghost" aria-label={"Воспроизвести " + item.title} aria-pressed={item.id === playing}
          onClick={() => play(item)}><Play size={16}/></button>
      </li>)}
    </ol>}
    {results && loaded < results.total && <button className="ghost" disabled={searching || !loaded}
      onClick={() => search(selected,{offset:loaded})}>Показать ещё</button>}
    </section>
    </main></div>
  </>
}
