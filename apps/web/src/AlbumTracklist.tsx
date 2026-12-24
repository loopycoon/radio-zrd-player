import { useEffect, useState, type ReactNode } from "react"
import { explain, type Session } from "./api"

import { AiBadge, type AI } from "./AiBadge"
import { TrackActions, useLibraryPlayer } from "./Library"
import { playLibrary } from "./LibraryPlayer"
import { time, validVersion } from "./libraryApi"
import { ReorderGrip, reordered } from "./ArtistOrder"
import { Play } from "lucide-react"

export type AlbumTrack = AI & {
  position:number, title:string, track_version_id:string | null, track_id:string | null,
  audio_url:string | null, unavailable:boolean, duration_seconds?:number|null
}
export type DraftAlbumTrack = Pick<AlbumTrack,"title" | "track_version_id"> & {
  key:number, unavailable?:boolean
}
const identifier = /^[a-zA-Z0-9-]{1,128}$/

export function AlbumTracklist({release, session, trackLink, listen, stop, publicPreview, mine}: {
  mine?:boolean
  release:string, session:Session, trackLink:(track:string,version:string | null)=>string,
  listen:(row:AlbumTrack)=>ReactNode, stop:()=>void, publicPreview?:boolean
}) {
  const [open, show] = useState(false)
  const integrated=useLibraryPlayer()
  const [items, list] = useState<AlbumTrack[]>()
  const [revision, retry] = useState(0)
  const [error, fail] = useState("")
  useEffect(() => {
    if (!open) return
    let active = true
    list(undefined)
    fail("")
    session.api<{items:AlbumTrack[]}>("music/releases/" + release + "/tracks" + (publicPreview ? "?preview=true" : ""))
      .then(data => {if (active) list(data.items)})
      .catch(err => {if (active) fail(explain(err))})
    return () => {active = false}
  }, [session.api, release, revision, open, publicPreview])
  const playable=items?.flatMap(row=>!row.unavailable&&row.audio_url&&validVersion(row.track_version_id)?[row.track_version_id]:[])??[]
  const total=items?.length&&items.every(row=>row.duration_seconds!=null)
    ? items.reduce((sum,row)=>sum+row.duration_seconds!,0) : null
  return <section className="mz-wide mz-tracklist">
    <button className="ghost" type="button" aria-expanded={open} onClick={() => {
      if (open) {
        list(undefined)
        fail("")
        stop()
      }
      show(!open)
    }}>{open ? "Свернуть список" : "Список композиций"}</button>
    {open && <>
      {error && <div role="alert">{error} <button type="button" className="ghost"
        onClick={() => retry(value => value + 1)}>Повторить</button></div>}
      {!items && !error && <p role="status">Загружаем композиции…</p>}
      {items?.length === 0 && <p>Пока нет списка композиций.</p>}
      {!!items?.length&&<div className="ao-album">
        <span>Треков · {items.length}{total!=null?" · "+time(total):""}</span>
        {integrated&&!!playable.length&&<button className="ghost" type="button" onClick={()=>{
          stop()
          playLibrary({versions:playable})
        }}><Play size={16}/>{playable.length===items.length?"Слушать релиз":"Слушать доступные"}</button>}
      </div>}
      {!!items?.length && <ol>{items.map(row => <li key={row.position}>
        {row.track_id && identifier.test(row.track_id)
          ? <a href={trackLink(row.track_id,row.track_version_id)}>{row.title}</a> : <span>{row.title}</span>}
        {row.duration_seconds!=null&&<small>{time(row.duration_seconds)}</small>}
        {!row.unavailable && row.track_version_id && <><AiBadge value={row.used_ai}/><TrackActions
          trackId={row.track_id} versionId={row.track_version_id}/></>}
        {!row.unavailable && (integrated&&row.track_version_id&&playable.includes(row.track_version_id)
          ? <button type="button" className="mz-play" aria-label={"Слушать "+row.title}
              onClick={()=>{stop();playLibrary({versions:playable,start:row.track_version_id!})}}><Play size={18}/></button>
          : listen(row))}
        {row.unavailable && <span className="dim">Запись скрыта или недоступна.</span>}
      </li>)}</ol>}
    </>}
  </section>
}

export function AlbumTrackEditor({rows, save, disabled, pick}: {
  rows:DraftAlbumTrack[], save:(rows:DraftAlbumTrack[])=>void, disabled:boolean,
  pick:(row:DraftAlbumTrack, select:(version:string,title?:string)=>void)=>ReactNode
}) {
  function move(index:number, offset:number) {
    save(reordered(rows,index,index+offset))
  }
  return <fieldset className="mz-wide mz-tracklist" disabled={disabled}>
    <legend>Композиции релиза</legend>
    {!!rows.length && <ol>{rows.map((row,index) => <li key={row.key} data-move-item="">
      {rows.length>1&&<ReorderGrip index={index} move={to=>move(index,to-index)}/>}
      <label>Название композиции {index + 1}<input required maxLength={256} value={row.title}
        onChange={event => save(rows.map(entry => entry === row ? {...row,title:event.target.value} : entry))}/></label>
      {row.unavailable && <p>Привязанная запись скрыта или недоступна. Можно удалить ссылку.</p>}
      {pick(row,(version,title) => save(rows.map(entry => entry === row ? {...row,
        title:row.title || title || "", track_version_id:version || null, unavailable:false} : entry)))}
      <div className="mz-actions">
        <button className="ghost" type="button" disabled={index === 0} onClick={() => move(index,-1)}
          aria-label={"Поднять композицию " + (index + 1)}>Выше</button>
        <button className="ghost" type="button" disabled={index === rows.length - 1} onClick={() => move(index,1)}
          aria-label={"Опустить композицию " + (index + 1)}>Ниже</button>
        <button className="ghost" type="button" onClick={() => save(rows.filter(entry => entry !== row))}
          aria-label={"Удалить композицию " + (index + 1)}>Удалить</button>
      </div>
    </li>)}</ol>}
    <button className="ghost" type="button" onClick={() => save([
      ...rows,{key: rows.reduce((last,row) => Math.max(last,row.key),-1) + 1,
        title:"", track_version_id:null},
    ])}>Добавить композицию</button>
  </fieldset>
}
