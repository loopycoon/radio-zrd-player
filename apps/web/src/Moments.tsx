import {useEffect, useMemo, useRef, useState} from "react"
import {MessageCircle, X, Send, SmilePlus} from "lucide-react"
import {type Session, RequestError, explain} from "./api"
import {Initials,Sheet,Switch} from "./ProfileFields"
import {Listener} from "./Community"
import {reportLink} from "./reportRoute"
import {TrackRating} from "./TrackRating"
import {refreshReviews} from "./FeedbackArchive"
import {refreshRatings} from "./RatingFields"
import {watchWave,waveMessage,type WaveState} from "./waveform"
import "./moments.css"

export type MomentPlayer = {
  session:Session, versionId:string, trackId:string, durationMs:number,
  positionMs?:number|null, onSeek?:(ms:number)=>void, onOpenAt?:(ms:number)=>void,
  playbackId?:string|null, live?:boolean, active?:boolean, peaks?:number[], title?:string, onNavigate?:()=>void
}
type Row = {
  id:string, body:string|null, emoji:string|null, position_ms:number|null,
  parent_id:string|null, created_at:string, edited_at:string|null, artist:boolean,
  mine:boolean, replies:number, name:string, profile:string|null, kind:string|null,
  avatar:string|null, photo_url:string|null, reactions:{emoji:string,total:number,mine:boolean}[]
}
type Avatar = {avatar?:string|null,photo_url?:string|null,name?:string}
type Mark = Avatar & {ms:number,total:number,emoji?:string|null,first:string}
type Marks = {revision:number,items?:Mark[],duration_ms?:number}
type Group = Avatar & {ms:number,until:number,total:number,emoji?:string|null}
type Page = {items:Row[],next:number|null}
type Draft = {
  version:string,track:string,ms:number|null,playback?:string|null,
  duration:number,key:string,reply?:Row,edit?:Row,title?:string
}
const choices = ["🔥","❤️","👏","😍","🤯","🎧","💣","🚀","😂","😮","👍"]
const path = (version:string)=>"moments/"+encodeURIComponent(version)+"/"
const time = (ms:number)=>[Math.floor(ms/60000),Math.floor(ms/1000)%60].map(n=>String(n).padStart(2,"0")).join(":")
const clock = new Intl.DateTimeFormat("ru",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"})
function err(e:unknown) {
  if (e instanceof RequestError) {
    if(e.status===404) return "Запись или сообщение больше недоступны."
    if(e.status===429) return "Много сообщений подряд. Повторите позже."
    if(e.code==="duplicate_reaction") return "Вы уже оставили эту реакцию в этом месте."
    if(e.status===422) return "Проверьте время, текст или эмодзи."
  }
  return explain(e)
}

// Bind events to the authenticated session. Neither draft nor timing is persisted in the WebView.
type Signals = {open?:(d:Draft)=>void, changes:Set<(v:string)=>void>, auto?:boolean,
  observers:Set<(v:boolean)=>void>,loading?:Promise<void>}
const signals = new WeakMap<Session["api"],Signals>()
function bus(session:Session) {
  const stored=signals.get(session.api)
  if(stored) return stored
  const fresh:Signals={changes:new Set(),observers:new Set()}
  signals.set(session.api,fresh)
  return fresh
}
function invalidate(s:Session,version:string) {
  bus(s).changes.forEach(fn=>fn(version))
  window.dispatchEvent(new Event("zrd-archive-refresh"))
}
function setAuto(b:Signals,value:boolean) {
  b.auto=value
  b.observers.forEach(fn=>fn(value))
}
function usePreference(session:Session) {
  const b=bus(session)
  const [enabled,toggle]=useState(b.auto)
  const [error,fail]=useState("")
  const [pending,wait]=useState(false)
  const [attempt,retry]=useState(0)
  useEffect(()=>{
    let active=true
    b.observers.add(toggle)
    if(b.auto===undefined) {
      b.loading??=session.api<{enabled:boolean}>("moments/preferences").then(r=>setAuto(b,r.enabled===true))
        .finally(()=>{b.loading=undefined})
      b.loading.catch(e=>{if(active)fail(err(e))})
    } else toggle(b.auto)
    return ()=>{active=false;b.observers.delete(toggle)}
  },[b,session.api,attempt])
  async function save(value:boolean) {
    if(pending)return
    fail("")
    wait(true)
    try {
      const r=await session.api<{enabled:boolean}>("moments/preferences","PUT",{enabled:value})
      setAuto(b,r.enabled)
    } catch(e) {fail(err(e))} finally {wait(false)}
  }
  return {enabled,element:<div className="mm-pref">
    <fieldset disabled={pending || enabled===undefined}>
      <Switch checked={!!enabled} onChange={save}>Автоматически показывать комментарии</Switch>
    </fieldset>
    {error && <p role="alert">{error} {enabled===undefined && <button type="button" className="ghost"
      onClick={()=>{fail("");retry(n=>n+1)}}>Повторить</button>}</p>}
  </div>}
}
export function MomentPreference({session}:{session:Session}) {
  return usePreference(session).element
}

function payload(d:Draft, content:{body:string}|{emoji:string}) {
  return {request_id:d.key,track_id:d.track,playback_id:d.playback??null,
    position_ms:d.ms,parent_id:d.reply?.id??null,...content}
}

function Form({session,draft,done}:{session:Session,draft:Draft,done:()=>void}) {
  const [value,edit]=useState(draft.edit?.body??"")
  const [error,fail]=useState("")
  const [busy,lock]=useState(false)
  const sent=useRef(false)
  const caption=draft.edit ? "Изменить комментарий" : draft.reply ? "Ответить" :
    draft.ms!==null ? "Комментарий к моменту "+time(draft.ms) : "Комментарий к треку"
  async function submit() {
    if(!value.trim() || sent.current)return
    sent.current=true
    lock(true)
    fail("")
    try {
      const base=path(draft.version)+"items"
      const data={body:value.trim()}
      if(draft.edit) await session.api(base+"/"+draft.edit.id,"PATCH",data)
      else await session.api(base,"POST",payload(draft,data))
      refreshRatings(draft.version)
      refreshReviews()
      done()
    } catch(e) {fail(err(e))}
    finally {sent.current=false;lock(false)}
  }
  return <Sheet title={caption} close={done} locked={busy}
    footer={<button className="primary" type="button" disabled={busy || !value.trim()} onClick={submit}>
      <Send size={16}/> {busy?"Отправляем…":draft.edit?"Сохранить":"Отправить"}</button>}>
    {draft.title && <strong>{draft.title}</strong>}
    {draft.reply && <p className="mm-copy">{draft.reply.name} · {draft.reply.body||draft.reply.emoji}</p>}
    <label>Текст<textarea value={value} maxLength={1200} rows={4}
      onChange={e=>edit(e.target.value)} placeholder="Что вы услышали в этом месте?"/></label>
    {error && <p role="alert">{error}</p>}
  </Sheet>
}

// Render once inside the authorised app, independently of route and playback keys.
export function MomentComposerHost({session}:{session:Session}) {
  const [active,open]=useState<{session:Session,draft:Draft}>()
  useEffect(()=>{
    const b=bus(session)
    b.open=draft=>open(old=>old?.session.api===session.api?old:{session,draft})
    return ()=>{delete b.open}
  },[session])
  if(!active || active.session.api!==session.api)return null
  return <Form session={session} draft={active.draft} done={()=>open(undefined)}/>
}

export function cluster(marks:Mark[],duration:number,width:number) {
  if(!duration)return []
  const groups:Group[]=[]
  const span=Math.max(1000,Math.ceil(duration*42/Math.max(width-40,1)))
  for(const mark of marks) {
    const prev=groups.at(-1)
    if(prev && mark.ms-prev.ms<span) {
      prev.total+=mark.total
      prev.until=mark.ms-mark.ms%1000+1000
      if(prev.emoji!==mark.emoji)prev.emoji=null
    } else groups.push({...mark,until:mark.ms-mark.ms%1000+1000})
  }
  return groups
}

function Wave({player,duration,markers,onGroup,select,point}:{
  player:MomentPlayer,duration:number,markers:Mark[],onGroup:(g:Group)=>void,
  select:(n:number)=>void,point:number|null
}) {
  const {session,versionId,positionMs,peaks}=player
  const supplied=peaks?.length ? peaks : undefined
  const [wave,setWave]=useState<WaveState>("loading")
  const [retry,tryAgain]=useState(0)
  const display=supplied??wave
  const [width,measure]=useState(300)
  const area=useRef<HTMLDivElement>(null)
  const pos=positionMs??-1
  useEffect(()=>{
    const el=area.current
    if(!el || typeof ResizeObserver!=="function") return
    const observer=new ResizeObserver(([rect])=>measure(rect.contentRect.width))
    observer.observe(el)
    return ()=>observer.disconnect()
  },[])
  useEffect(()=>{
    if(!supplied) return watchWave(session.api,versionId,setWave)
  },[session.api,versionId,supplied,retry])
  const groups=useMemo(()=>cluster(markers,duration,width),[markers,duration,width])
  const bars=useMemo(()=>{
    if(!Array.isArray(display)) return []
    const wave=display.slice(0,1024)
    const n=Math.min(wave.length,Math.max(1,Math.floor(width/3)))
    const high=Math.max(1,...wave)
    return Array.from({length:n},(_,i)=>Math.max(...wave.slice(Math.floor(i*wave.length/n),Math.floor((i+1)*wave.length/n)))/high)
  },[display,width])
  return <div className="mm-wave" ref={area}>
    <div className="mm-ticks">
      {groups.map(g=><button type="button" key={g.ms} className={pos>=g.ms-1000 && pos<g.until?"near":""}
        aria-label={"Открыть комментарии "+time(g.ms)+" · "+g.total}
        style={{left:(100*g.ms/duration)+"%"}} onClick={()=>onGroup(g)}>
        {g.emoji || (g.name ? <Initials session={session} name={g.name} avatar={g.avatar} photo={g.photo_url}/> : <span className="mm-dot"/>)}{g.total>1 && <small>{g.total}</small>}
      </button>)}
    </div>
    <div className="mm-graph">
      {bars.length ? <svg viewBox={"0 0 "+3*bars.length+" 60"} preserveAspectRatio="none" aria-hidden="true">
        {bars.map((v,i)=><line key={i} x1={i*3+1} x2={i*3+1} strokeWidth="2" y1={30-29*v} y2={30+29*v}
          stroke={pos>=0 && (i+.5)*duration/bars.length<=pos?"#b9f64a":"#77808a"}/>)}
      </svg> : <small role="status">{typeof display==="string" && waveMessage[display]}</small>}
      {pos>=0 && <i className="mm-now" aria-hidden="true" style={{left:Math.min(100,pos/duration*100)+"%"}}/>}
      {point!==null && <i style={{left:(point/duration*100)+"%"}}/>}
      <input type="range" aria-label="Выбрать время комментария" min={0} max={duration-1}
        value={Math.min(point??Math.max(0,pos),duration-1)} onChange={e=>select(Number(e.target.value))}/>
    </div>
    <div className="mm-clock"><span>{point!==null?"Выбрано "+time(point):pos>=0?time(pos):"Выберите время"}</span>
      {point!==null && <button type="button" onClick={()=>select(-1)}>Сбросить</button>}
      <span>{time(duration)}</span></div>
    {(display==="failed" || display==="decode") &&
      <button type="button" className="mm-compose" onClick={()=>tryAgain(n=>n+1)}>Загрузить волну ещё раз</button>}
  </div>
}

type Controls = {
  player:MomentPlayer, compose:(r?:Row,edit?:boolean)=>void, replies:(id:string)=>void,
  perform:(url:string,method:string,data?:object)=>Promise<void>, busy:boolean
}
function Entry({row,actions}:{row:Row,actions:Controls}) {
  const {player,compose,replies,perform,busy}=actions
  const [show,open]=useState(false)
  const [emoji,pick]=useState(false)
  const [remove,confirm]=useState(false)
  const when=row.position_ms
  const seek=player.live ? player.onOpenAt : player.onSeek??player.onOpenAt
  const url=path(player.versionId)+"items/"+row.id
  const profile=<><Initials session={player.session} name={row.name} avatar={row.avatar} photo={row.photo_url}/>
    <strong>{row.name}</strong></>
  return <article className={"mm-entry"+(row.artist?" mm-author":"")}>
    <header>{row.kind==="artist" && row.profile ? <a href={"#artist/"+row.profile} onClick={player.onNavigate}>{profile}</a> :
      row.kind==="listener" && row.profile ? <button type="button" onClick={()=>open(true)}>{profile}</button> :
        <span>{profile}</span>}{row.artist && <b>Артист</b>}</header>
    <div className="mm-tools">
      {when!==null && (seek ? <button type="button" className="mm-time" onClick={()=>seek(when)}>
        {player.live?"Открыть отдельно · ":""}{time(when)}</button>:<strong>{time(when)}</strong>)}
      <small>{clock.format(new Date(row.created_at))}{row.edited_at && " · изменено"}</small>
    </div>
    <p className="mm-copy">{row.body||row.emoji}</p>
    <div className="mm-tools">
      {row.reactions.map(r=><button type="button" key={r.emoji} aria-pressed={r.mine}
        disabled={busy||row.mine} onClick={()=>perform(url+"/reaction","PUT",{emoji:r.mine?null:r.emoji})}>
        {r.emoji} {r.total}</button>)}
      {!row.mine && <button type="button" aria-label="Реакция на сообщение" onClick={()=>pick(!emoji)}>
        <SmilePlus size={19}/></button>}
      <button type="button" onClick={()=>compose(row)}>Ответить</button>
      {row.replies>0 && <button type="button" onClick={()=>replies(row.id)}>Ответы · {row.replies}</button>}
      {row.mine ? <>
        {row.body && <button type="button" onClick={()=>compose(row,true)}>Изменить</button>}
        <button type="button" disabled={busy} onClick={()=>remove?perform(url,"DELETE"):confirm(true)}>
          {remove?"Да, удалить":row.emoji?"Убрать реакцию":"Удалить"}</button>
        {remove && <button type="button" onClick={()=>confirm(false)}>Отмена</button>}
      </>:<a href={reportLink("comment",row.id)} onClick={player.onNavigate}>Пожаловаться</a>}
    </div>
    {emoji && <div className="mm-emoji">{choices.map(v=><button type="button" key={v} disabled={busy}
      onClick={()=>{pick(false);void perform(url+"/reaction","PUT",{emoji:row.reactions.some(r=>r.emoji===v && r.mine)?null:v})}}>{v}</button>)}</div>}
    {show && row.profile && <Listener session={player.session} id={row.profile} close={()=>open(false)}/>}
  </article>
}

function Thread({actions,focus,parent,reset,revision,close}:{
  actions:Controls,focus?:Group,parent?:string,reset:()=>void,revision:number,close:()=>void
}) {
  const {session,versionId}=actions.player
  const [sort,order]=useState("time")
  const [page,at]=useState(0)
  const [messages,list]=useState<Page>()
  const [error,fail]=useState("")
  const [reload,refresh]=useState(0)
  const query=new URLSearchParams({offset:String(page),sort})
  if(focus){query.set("start",String(focus.ms));query.set("until",String(focus.until))}
  if(parent)query.set("parent",parent)
  const uri=path(versionId)+"items?"+query
  useEffect(()=>{
    let alive=true
    fail("")
    session.api<Page>(uri).then(result=>{if(alive)list(result)})
      .catch(e=>{if(alive){fail(err(e));list(undefined)}})
    return ()=>{alive=false}
  },[session.api,uri,revision,reload])
  return <section className="mm-thread">
    <div className="mm-tools"><strong>{parent?"Ветка ответов":focus?"Момент "+time(focus.ms):"Обсуждение"}</strong>
      {(focus || parent) && <button type="button" onClick={reset}>Все сообщения</button>}
      <button type="button" aria-label="Скрыть обсуждение" onClick={close}><X size={18}/></button></div>
    <select aria-label="Порядок комментариев" value={sort} onChange={e=>{order(e.target.value);at(0)}}>
      <option value="time">По времени внутри трека</option>
      <option value="new">Сначала новые</option><option value="popular">По популярности</option>
    </select>
    {error ? <p role="alert">{error} <button type="button" onClick={()=>refresh(i=>i+1)}>Повторить</button></p> :
      !messages ? <p role="status">Загружаем…</p> : messages.items.length===0 && <p>Здесь пока тихо.</p>}
    {messages?.items.map(r=><Entry key={r.id} row={r} actions={actions}/>)}
    <div className="mm-tools">
      {page>0 && <button type="button" onClick={()=>at(Math.max(page-25,0))}>Назад</button>}
      {messages?.next!=null && <button type="button" onClick={()=>at(messages.next!)}>Дальше</button>}
    </div>
  </section>
}

function useMarkers(session:Session,version:string) {
  const [marks,update]=useState<Marks>()
  const [error,fail]=useState("")
  useEffect(()=>{
    let revision=-1, running=false, alive=true, queued=false
    async function reload() {
      if(!alive || document.visibilityState==="hidden" || navigator.onLine===false)return
      if(running){queued=true;return}
      running=true
      try {
        const response=await session.api<Marks>(path(version)+"markers?revision="+revision)
        if(alive) {
          fail("")
          if(Array.isArray(response?.items)) {
            revision=response.revision
            update(response)
          }
        }
      } catch(e){
        if(alive) {
          if(e instanceof RequestError && [401,403,404].includes(e.status)){update(undefined);revision=-1}
          fail(err(e))
        }
      } finally {
        running=false
        if(queued){queued=false;void reload()}
      }
    }
    function changed(v:string){if(v===version)void reload()}
    const listeners=bus(session).changes
    listeners.add(changed)
    const rated=(event:Event)=>changed((event as CustomEvent).detail)
    window.addEventListener("zrd-rating",rated)
    window.addEventListener("online",reload)
    document.addEventListener("visibilitychange",reload)
    const timer=window.setInterval(reload,15000)
    void reload()
    return ()=>{
      alive=false
      listeners.delete(changed)
      window.removeEventListener("zrd-rating",rated)
      window.removeEventListener("online",reload)
      document.removeEventListener("visibilitychange",reload)
      window.clearInterval(timer)
    }
  },[session.api,version])
  return {marks,error}
}

function Automatic({player,mark,dismiss,expand}:{
  player:MomentPlayer,mark:Mark,dismiss:()=>void,expand:(g:Group)=>void
}) {
  const [row,present]=useState<Row>()
  const {session,versionId}=player
  const until=mark.ms-mark.ms%1000+1000
  useEffect(()=>{
    let alive=true
    session.api<Page>(path(versionId)+"items?start="+mark.ms+"&until="+until)
      .then(page=>{if(alive)present(page.items[0])}).catch(()=>undefined)
    return ()=>{alive=false}
  },[session.api,versionId,mark.ms,until])
  const close=useRef(dismiss)
  close.current=dismiss
  useEffect(()=>{
    if(!row)return
    const timer=window.setTimeout(()=>close.current(),6800)
    return ()=>window.clearTimeout(timer)
  },[row])
  if(!row)return null
  return <div className="mm-auto" role="status">
    <button type="button" className="mm-toast" onClick={()=>expand({...mark,until})}>
      <Initials session={session} name={row.name} photo={row.photo_url} avatar={row.avatar}/>
      <span><strong>{time(mark.ms)} · {row.name}</strong>
        <span className="mm-copy">{row.body||row.emoji}</span>
        <small>Ответы · {row.replies} {row.reactions.slice(0,4).map(r=>r.emoji+" "+r.total).join(" ")}
          {mark.total>1 && " · Все сообщения ("+mark.total+")"}</small></span>
    </button>
    <button type="button" aria-label="Закрыть комментарий" onClick={dismiss}><X size={18}/></button>
  </div>
}

function Discussion({player}:{player:MomentPlayer}) {
  const {session,versionId,trackId,playbackId,title,active,positionMs}=player
  const pref=usePreference(session)
  const {marks,error}=useMarkers(session,versionId)
  const [view,show]=useState<{focus?:Group,parent?:string}>()
  const [popup,display]=useState<Mark>()
  const [selected,choose]=useState<number|null>(null)
  const [busy,lock]=useState(false)
  const [message,fail]=useState("")
  const [linked,link]=useState(false)
  const [other,open]=useState(false)
  const [symbol,edit]=useState("")
  const seen=useRef(new Set<string>())
  const previous=useRef<number|null>(null)
  const duration=Math.floor(marks?.duration_ms||player.durationMs||0)
  const current=positionMs!=null && Number.isFinite(positionMs) && positionMs>=0 && positionMs<duration ?
    Math.floor(positionMs):null
  const waiting=!!player.live&&!playbackId
  const timing=waiting?null:selected??current
  const canAuto=!!pref.enabled && active!==false && !view && !waiting
  useEffect(()=>{
    const last=previous.current
    previous.current=current
    if(!canAuto || current===null){display(undefined);return}
    if(last===null || last===current)return
    // Seek and network gaps never replay all skipped messages.
    if(last>current || current-last>2000){display(undefined);return}
    const hit=marks?.items?.find(m=>last<m.ms && m.ms<=current && !seen.current.has(m.first))
    if(hit) {seen.current.add(hit.first);display(hit)}
  },[current,canAuto,marks])
  function draft():Draft {
    return {version:versionId,track:trackId,ms:timing,duration,key:crypto.randomUUID(),playback:playbackId,title}
  }
  function compose(row?:Row,editing?:boolean) {
    if(waiting&&!row)return
    const form=draft()
    if(row) {
      form.ms=row.position_ms
      if(editing)form.edit=row
      else form.reply=row
    }
    const openForm=bus(session).open
    if(!openForm){fail("Форма недоступна. Повторите позже.");return}
    openForm(form)
  }
  const saving=useRef(false)
  async function perform(uri:string,method:string,data?:object) {
    if(saving.current)return
    saving.current=true
    lock(true)
    fail("")
    try {
      await session.api(uri,method,data)
      if(method==="DELETE") {link(false);refreshRatings(versionId);refreshReviews()}
      else invalidate(session,versionId)
    } catch(e) {
      if(e instanceof RequestError && e.code==="vote_linked")link(true)
      else fail(err(e))
    }
    finally {saving.current=false;lock(false)}
  }
  function quick(emoji:string) {
    if(timing===null || !emoji)return
    void perform(path(versionId)+"items","POST",payload(draft(),{emoji}))
  }
  const actions:Controls={player,compose,perform,busy,replies:parent=>show({parent})}
  return <section className="mm-discussion" aria-label="Комментарии к композиции">
    <div className="mm-tools">
      <button type="button" className="mm-head" onClick={()=>show(view?undefined:{})} aria-expanded={!!view}>
        <MessageCircle size={18}/> Комментарии</button>
      <button type="button" className="mm-compose" disabled={waiting} onClick={()=>compose()}>Написать{timing!==null && " · "+time(timing)}</button>
    </div>
    {duration>0 && <Wave player={player} duration={duration} markers={marks?.items??[]}
      onGroup={focus=>show({focus})} select={ms=>choose(ms<0?null:ms)} point={selected}/>}
    {canAuto && popup && marks?.items?.some(m=>m.first===popup.first) &&
      <Automatic key={popup.first} mark={popup} player={player} dismiss={()=>display(undefined)}
        expand={focus=>show({focus})}/>}
    {duration>0 && <>
      {waiting?<small>Дождитесь синхронизации эфира или откройте запись из истории.</small>:
        timing===null && <small>Выберите момент на волне или оставьте комментарий без времени.</small>}
      <div className="mm-emoji">
        {choices.map(v=><button type="button" key={v} disabled={busy||timing===null}
          onClick={()=>quick(v)}>{v}</button>)}
        <button type="button" aria-label="Другой эмодзи" onClick={()=>open(!other)}><SmilePlus size={18}/></button>
      </div>
      {other && <div className="mm-tools">
        <input aria-label="Эмодзи" maxLength={28} value={symbol} onChange={e=>edit(e.target.value)} placeholder="Один эмодзи"/>
        <button type="button" disabled={!symbol.trim()||timing===null||busy} onClick={()=>quick(symbol.trim())}>Добавить</button>
      </div>}
    </>}
    {linked && <div><p role="alert">Этот комментарий связан с голосом. Выберите оценку и другой отзыв или отзовите голос. Затем подтвердите удаление ещё раз.</p>
      <TrackRating session={session} version={versionId} resolveLinked onResolved={()=>link(false)}/></div>}
    {message && <p role="alert">{message}</p>}
    {error && <p role="alert">{error} <button type="button" onClick={()=>invalidate(session,versionId)}>Повторить</button></p>}
    {pref.element}
    {view && marks && <Thread actions={actions} key={view.parent??view.focus?.ms??"all"} focus={view.focus}
      parent={view.parent} reset={()=>show({})} close={()=>show(undefined)} revision={marks?.revision??0}/>}
  </section>
}

export function Moments(props:MomentPlayer) {
  if(!props.trackId || !props.versionId)return null
  return <Discussion key={[props.session.accountId,props.versionId,props.playbackId].join("|")} player={props}/>
}
