import {createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode} from "react"
import {ArrowDown, ArrowUp, ChevronLeft, CirclePlus, Heart, ListMusic, Pencil, Play, Plus, Search, Shuffle, Trash2, X} from "lucide-react"
import type {Session} from "./api"
import {ArtworkPicker,ArtworkView} from "./Artwork"
import {AiBadge} from "./AiBadge"
import {TopButton} from "./Editorial"
import {ReorderGrip} from "./ArtistOrder"
import {ObjectStats} from "./metrics"
import {FavoriteFilters,PasteLink,ShareButton} from "./LibrarySharing"
import {emptyFilters,isLibraryRoute,type Filters} from "./libraryApi"
import {library, libraryError, sequence, time, validVersion, versions, type Page, type Playlist, type Song, type Source, type State} from "./libraryApi"
import {LibraryPlayer, playLibrary} from "./LibraryPlayer"
import {ListeningItems} from "./ListeningHistory"
import {LibrarySearch,DiscoveryInfo} from "./LibrarySearch"
import type {MusicFilters} from "./libraryApi"
import "./library.css"
export {stopLibrary} from "./LibraryPlayer"

type Panel = {kind:"choose",track:string}|{kind:"create",track?:string}|{kind:"edit"|"delete"|"browse",list:Playlist}
type LibraryState = {
  requireData:()=>void,session:Session,state?:State,error:string,versionMap:Map<string,string>,refresh:()=>void,revision:number,
  resolve:(version:string)=>void, open:(panel:Panel)=>void, pending:Set<string>,
  toggle:(track:string,selected:boolean)=>void, change:(list:Playlist,data:object)=>Promise<boolean>,
  notice:(message:string)=>void
}
const Context=createContext<LibraryState|null>(null)
export function useLibraryPlayer() {
  return !!useContext(Context)
}

export function LibraryProvider({session,children,onPlay}:{session?:Session,children:ReactNode,onPlay?:()=>void}) {
  if (!session?.me.city_id) return <>{children}</>
  return <Store key={session.accountId} session={session} onPlay={onPlay}>{children}</Store>
}

function Store({session,onPlay,children}:{session:Session,onPlay?:()=>void,children:ReactNode}) {
  const {api}=session
  const [state,set]=useState<State>()
  const [enabled,enable]=useState(false)
  const requireData=useCallback(()=>enable(true),[])
  const [panel,open]=useState<Panel>()
  const [message,notice]=useState("")
  const [error,fail]=useState("")
  const [revision,bump]=useState(0)
  const [versionMap,map]=useState(new Map<string,string>())
  const [pending,mark]=useState(new Set<string>())
  const request=useRef(0)
  const lock=useRef(new Set<string>())
  const refresh=useCallback(async()=>{
    const serial=++request.current
    try {
      const data=await api<State>(library)
      if (!Array.isArray(data?.favorites)||!Array.isArray(data?.playlists)) throw new Error()
      if (serial===request.current) {
        set(old=>JSON.stringify(old)===JSON.stringify(data)?old:data)
        fail("")
      }
    } catch(e) { if (serial===request.current) fail(libraryError(e)) }
  },[api])
  const queue=useRef(new Set<string>())
  const resolve=useCallback((id:string)=>{
    if (queue.current.has(id)) return
    queue.current.add(id)
    if (queue.current.size>1) return
    queueMicrotask(async()=>{
      const all=Array.from(queue.current)
      queue.current.clear()
      for(let n=0;n<all.length;n+=128) {
        try {
          const songs=await versions(api,all.slice(n,n+128))
          map(old=>{
            const next=new Map(old)
            songs.forEach(song=>next.set(song.track_version_id,song.track_id))
            return next
          })
        } catch { notice("Не удалось загрузить данные трека. Обновите библиотеку.") }
      }
    })
  },[api])
  useEffect(()=>{
    if (!enabled) return
    const update=()=>{if (!document.hidden) void refresh()}
    const publish=()=>{bump(n=>n+1);update()}
    const interval=setInterval(update,30000)
    window.addEventListener("zrd-publication",publish)
    document.addEventListener("visibilitychange",update)
    window.addEventListener("focus",update)
    void refresh()
    return ()=>{
      clearInterval(interval)
      document.removeEventListener("visibilitychange",update)
      window.removeEventListener("focus",update)
      window.removeEventListener("zrd-publication",publish)
      request.current++
    }
  },[enabled,refresh])
  useEffect(()=>{
    if(!message) return
    const timer=setTimeout(()=>notice(""),4800)
    return ()=>clearTimeout(timer)
  },[message])
  async function toggle(track:string,selected:boolean) {
    if (lock.current.has(track)) return
    lock.current.add(track)
    mark(new Set(lock.current))
    try {
      await api(library+"/favorites/"+track,"PUT",{favorite:!selected})
      request.current++
      set(old=>old&&({...old,favorites:selected?old.favorites.filter(id=>id!==track)
        :[track,...old.favorites.filter(id=>id!==track)]}))
      void refresh()
    } catch(e) {notice(libraryError(e))}
    finally {lock.current.delete(track);mark(new Set(lock.current))}
  }
  async function change(list:Playlist,data:object) {
    try {
      const reply=await api<{changed?:boolean}>(library+"/playlists/"+list.id,"PUT",
        {...data,expected_revision:list.revision})
      await refresh()
      return reply.changed!==false
    } catch(e) {void refresh();throw e}
  }
  return <Context.Provider value={{requireData,session,state,error,revision,versionMap,pending,refresh,resolve,open,toggle,notice,change}}>
    {children}
    <LibraryPlayer session={session} onPlay={onPlay} Actions={TrackActions} notice={notice} message={message}/>
    {panel && <LibraryDialog key={panel.kind} panel={panel} close={()=>open(undefined)}/>}
    {message && <div role="status" className="lib-toast">{message}</div>}
  </Context.Provider>
}

export function TrackActions({trackId,versionId}:{trackId?:string|null,versionId?:string|null}) {
  const ctx=useContext(Context)
  const track=trackId || (versionId && ctx?.versionMap.get(versionId))
  const requireData=ctx?.requireData
  useEffect(()=>{requireData?.()},[requireData])
  const resolve=ctx?.resolve
  useEffect(()=>{
    if (!track && validVersion(versionId)) resolve?.(versionId)
  },[track,versionId,resolve,ctx?.revision])
  if (!ctx || !track) return null
  const saved=!!ctx.state?.favorites.includes(track)
  const label=saved?"Убрать из избранного":"Добавить в избранное"
  return <span className="lib-actions" onClick={e=>e.stopPropagation()}>
    <button type="button" aria-label={label} title={label} aria-pressed={saved}
      disabled={!ctx.state||ctx.pending.has(track)} onClick={()=>ctx.toggle(track,saved)}>
      <Heart size={21} fill={saved?"currentColor":"none"}/></button>
    <button type="button" aria-label="Добавить в плейлист" title="Добавить в плейлист"
      onClick={()=>ctx.open({kind:"choose",track})}><CirclePlus size={21}/></button>
  </span>
}

function useRows(source:Source,list?:Playlist,query="",filters?:Filters,editorial=false) {
  const {session:{api},revision,state}=useContext(Context)!
  const [page,set]=useState<Page>()
  const [error,fail]=useState("")
  const [busy,mark]=useState(false)
  const serial=useRef(0)
  const next=useCallback(async(offset=0)=>{
    const id=++serial.current
    fail("");mark(true)
    try {
      const result=await api<Page>(library+"/tracks","POST",{source,playlist_id:list?.id,q:query,offset,...filters,
        ...(editorial?{editorial:true}:{})})
      if(id!==serial.current) return
      if(!Array.isArray(result?.items)) throw new Error()
      if(editorial)result.items=result.items.filter(row=>row.visible===true&&validVersion(row.track_version_id))
      set(old=>{
        if(!old || !offset) return result
        const unique=new Map([...old.items,...result.items].map(s=>[s.track_id,s]))
        return {...result,items:[...unique.values()]}
      })
    }catch(e){if(id===serial.current) fail(libraryError(e))}
    finally{if(id===serial.current) mark(false)}
  },[api,query,source,list?.id,filters,editorial])
  const favorites=source==="favorites"?state?.favorites.join(","):""
  useEffect(()=>{
    set(undefined)
    const timer=setTimeout(()=>void next(),query?240:0)
    return ()=>{clearTimeout(timer);serial.current++}
  },[next,list?.revision,revision,favorites,query])
  return {items:page?.items??[],more:<>
    {busy && <p role="status">Загружаем треки…</p>}
    {error && <p role="alert">{error} <button className="ghost" onClick={()=>void next(page?.next??0)}>Повторить</button></p>}
    {!error&&!busy&&page?.items.length===0 && <p>{query||(filters&&filters!==emptyFilters)?"Ничего не найдено":source==="favorites"?"Нажмите сердечко у трека, чтобы сохранить его здесь.":"Здесь пока нет треков."}</p>}
    {!error&&page?.next!=null&&<button className="ghost" disabled={busy} onClick={()=>void next(page.next!)}>Показать ещё</button>}
  </>}
}
function ListLabel({list}:{list:Playlist}) {
  const {session}=useContext(Context)!
  return <>
    <ArtworkView api={session.api} artwork={list.cover}/>
    <span className="lib-meta"><strong>{list.name}</strong>
      <small>{list.public!==undefined?(list.public?"Открытый · ":"Закрытый · "):""}Треков · {list.count}{list.duration_seconds!=null?" · "+time(list.duration_seconds):""}</small></span>
  </>
}

function SongLabel({song}:{song:Song}) {
  const {session}=useContext(Context)!
  return <>
    <ArtworkView api={session.api} artwork={song.cover}/>
    <span className="lib-meta"><strong>{song.title} <AiBadge value={song.used_ai}/></strong>
      <small>{song.artist||song.genre} · {time(song.duration_seconds)}{!song.audio_url?" · Без аудио":""}</small></span>
  </>
}

function Browse({list,selected,select}:{list:Playlist,selected:string[],select:(ids:string[])=>void}) {
  const [source,switchTab]=useState<"catalog"|"favorites">("catalog")
  const [query,search]=useState("")
  const {items,more}=useRows(source,list,query)
  return <>
    <div className="lib-tabs">
      <button aria-pressed={source==="catalog"} onClick={()=>switchTab("catalog")}>Каталог</button>
      <button aria-pressed={source==="favorites"} onClick={()=>switchTab("favorites")}>Избранное</button>
    </div>
    <label className="lib-search"><Search size={20}/><input type="search" maxLength={120} value={query}
      aria-label="Поиск" placeholder="Трек, артист или жанр" onChange={e=>search(e.target.value)}/></label>
    {items.map(song=>{
      const checked=selected.includes(song.track_id)
      return <label key={song.track_id} className="lib-label">
        <SongLabel song={song}/>
        <input type="checkbox" checked={checked} disabled={!checked&&selected.length===256}
          onChange={()=>select(checked?selected.filter(id=>id!==song.track_id):[...selected,song.track_id])}/>
      </label>
    })}
    {more}
    {selected.length===256 && <p>За один раз можно добавить 256 треков.</p>}
  </>
}

function LibraryDialog({panel,close}:{panel:Panel,close:()=>void}) {
  const {session,state,error,refresh,open,change,notice}=useContext(Context)!
  const list="list" in panel?panel.list:undefined
  const [name,rename]=useState(list?.name??"")
  const [cover,image]=useState(list?.cover??null)
  const [shared,publish]=useState(!!list?.public)
  const [description,describe]=useState(list?.description??"")
  const [rights,confirm]=useState(false)
  const needsRights=shared&&!!cover&&(!list?.public||list.cover!==cover)
  const [cropping,crop]=useState(false)
  const [busy,mark]=useState(false)
  const [feedback,fail]=useState("")
  const [selected,select]=useState<string[]>([])
  const dialog=useRef<HTMLDialogElement>(null)
  const title={choose:"Добавить в плейлист",create:"Создать плейлист",edit:"Изменить плейлист",
    delete:"Удалить плейлист?",browse:"Добавить треки"}[panel.kind]
  const editing=panel.kind==="edit"||panel.kind==="create"
  useEffect(()=>{const node=dialog.current!; node.showModal();return ()=>node.close()},[])
  async function submit(target?:Playlist) {
    if(busy)return
    if(editing&&!name.trim()){fail("Укажите название плейлиста.");return}
    if(editing&&needsRights&&!rights){fail("Подтвердите права на публикацию обложки.");return}
    const details={name:name.trim(),cover,...(state?.sharing?{public:shared,description:description.trim(),rights_cover:needsRights&&rights}:{})}
    mark(true);fail("")
    try {
      if(panel.kind==="create") {
        await session.api(library+"/playlists","POST",{...details,tracks:panel.track?[panel.track]:[]})
        await refresh()
        notice(panel.track?"Плейлист создан и трек добавлен":"Плейлист создан")
      } else if(panel.kind==="choose"||panel.kind==="browse") {
        const added=await change(panel.kind==="choose"?target!:panel.list,
          {action:"add",tracks:panel.kind==="choose"?[panel.track]:selected})
        notice(added?"Добавлено в плейлист":"Уже в плейлисте")
      } else {
        await change(panel.list,panel.kind==="delete"?{action:"delete"}:{action:"edit",...details})
      }
      close()
    } catch(e){fail(libraryError(e));mark(false)}
  }
  return <dialog ref={dialog} aria-label={title} className="lib-dialog" onCancel={e=>{e.preventDefault();if(!busy)close()}}>
    <div className="lib-tools"><h2>{title}</h2>
      <button aria-label="Закрыть" onClick={close} disabled={busy}><X/></button></div>
    <div className="lib-scroll">
      {panel.kind==="choose" && <>
        <button className="ghost" disabled={busy} onClick={()=>open({kind:"create",track:panel.track})}><Plus size={18}/>Создать плейлист</button>
        {state?.playlists.map(p=><button className="lib-label" disabled={busy} key={p.id}
          onClick={()=>void submit(p)}><ListLabel list={p}/><Plus size={20}/></button>)}
        {!state && error && <button className="ghost" onClick={refresh}>Обновить плейлисты</button>}
      </>}
      {editing && <>
        <label>Название<input value={name} maxLength={160} required onChange={e=>rename(e.target.value)}/></label>
        {state?.sharing&&<>
          <label className="lib-about">Описание<textarea maxLength={1500} rows={3} value={description}
            onChange={e=>describe(e.target.value)} placeholder="О чём этот плейлист?"/></label>
          <label className="lib-check"><input type="checkbox" checked={shared}
            onChange={e=>{publish(e.target.checked);confirm(false)}}/>Открытый плейлист</label>
          <small>{shared?"Участники увидят плейлист в профиле и смогут сохранить его по ссылке.":
            list?.public?"После закрытия ссылка перестанет работать, а список исчезнет из сохранённых у слушателей.":"Закрытый плейлист доступен только вам."}</small>
        </>}
        <p>Обложка плейлиста</p>
        <ArtworkPicker session={session} kind="cover" value={cover} change={id=>{image(id);confirm(false)}} onPending={crop}/>
        {needsRights&&<label className="lib-check"><input type="checkbox" checked={rights} onChange={e=>confirm(e.target.checked)}/>
          Подтверждаю право опубликовать эту обложку в RADIO ZRD.</label>}
      </>}
      {panel.kind==="delete" && <p>«{panel.list.name}» исчезнет с ваших устройств. Сами треки и избранное сохранятся.</p>}
      {panel.kind==="browse" && <Browse list={panel.list} selected={selected} select={select}/>}
    </div>
    {editing&&cropping&&<p>Примените кадр или отмените выбор обложки.</p>}
    {panel.kind==="browse"&&!selected.length&&<p>Отметьте треки для добавления.</p>}
    {feedback && <p role="alert">{feedback}</p>}
    {panel.kind!=="choose" && <div className="lib-tools">
      <button className="ghost" disabled={busy} onClick={close}>Отмена</button>
      <button className="primary" disabled={busy||(editing&&cropping)||(panel.kind==="browse"&&!selected.length)}
        onClick={()=>void submit()}>{busy?"Сохраняем…":panel.kind==="browse"?"Добавить · "+selected.length:
          panel.kind==="delete"?"Удалить":panel.kind==="edit"?"Сохранить":"Создать"}</button>
    </div>}
  </dialog>
}

function Collection({list,reload,search}:{list?:Playlist,reload?:()=>void,search?:MusicFilters}) {
  const source=list?"playlist":search?"catalog":"favorites"
  const {session,open,change,notice,refresh}=useContext(Context)!
  const [favorites,apply]=useState<Filters>(emptyFilters)
  const filters=search??favorites
  const {items,more}=useRows(source,list,list?"":filters.q,list?undefined:filters)
  const mine=list?.mine!==false
  const [busy,mark]=useState(false)
  const alive=useRef(true)
  useEffect(()=>{alive.current=true;return()=>{alive.current=false}},[])
  async function play(start?:string,shuffle=false) {
    mark(true)
    try {
      const ids=await sequence(session.api,source,list,list?undefined:filters,count=>
        notice("Записей без доступа к аудио пропущено · "+count))
      if(!alive.current) return
      if(!ids.length || (start&&!ids.includes(start))) notice("Запись недоступна для прослушивания.")
      else playLibrary({versions:ids,start,shuffle,playlistId:!mine?list?.id:undefined})
    } catch(e){notice(libraryError(e))}
    finally{mark(false)}
  }
  async function adjust(data:object) {
    mark(true)
    try{await change(list!,data);reload?.()}catch(e){notice(libraryError(e))}
    finally{mark(false)}
  }
  return <>
    {!list&&!search&&<FavoriteFilters value={filters} set={apply}/>}
    {list&&<>
      <div className="lib-label lib-title lib-full"><ListLabel list={list}/>
        {mine&&<>
          <button aria-label="Изменить плейлист" onClick={()=>open({kind:"edit",list})}><Pencil size={19}/></button>
          <button aria-label="Удалить плейлист" onClick={()=>open({kind:"delete",list})}><Trash2 size={19}/></button>
        </>}
      </div>
      {list.author&&<p className="lib-by">Автор · {list.author_id?
        <a href={(list.author_kind==="listener"?"#people/":"#artist/")+list.author_id}>{list.author}</a>:list.author}</p>}
      {list.description&&<p className="lib-description">{list.description}</p>}
      <p className="lib-tip">Скрытые для вас и отозванные треки автоматически пропускаются.</p>
      {list.created_at&&list.updated_at&&<small>Создан {new Date(list.created_at).toLocaleDateString("ru-RU")} · Обновлён {new Date(list.updated_at).toLocaleDateString("ru-RU")}</small>}
      {list.public&&<>
        <ObjectStats session={session} kind="playlist" id={list.id} mine={mine}/>
        <ShareButton kind="playlist" id={list.id} title={list.name}/>
        {!mine&&<button className="ghost" disabled={busy} onClick={async()=>{
          mark(true)
          try {
            await session.api(library+"/playlists/"+list.id+"/save","PUT",{saved:!list.saved})
            refresh();reload?.()
            notice(list.saved?"Убрано из сохранённых":"Плейлист сохранён")
          }catch(e){notice(libraryError(e))}finally{mark(false)}
        }}>{list.saved?"Убрать из сохранённых":"Сохранить плейлист"}</button>}
      </>}
    </>}
    <div className="lib-tools">
      {items.length>0&&<>
        <button className="primary" disabled={busy} onClick={()=>void play()}><Play size={17}/>{search?"Слушать результаты":"Слушать"}</button>
        <button className="ghost" aria-label="Перемешать" disabled={busy} onClick={()=>void play(undefined,true)}><Shuffle size={18}/></button>
      </>}
      {list&&mine&&<button className="ghost" onClick={()=>open({kind:"browse",list})}><Plus size={18}/>Добавить треки</button>}
    </div>
    {items.map((song,i)=><div key={song.track_id} className="lib-line" data-move-item="">
      <div className="lib-tools">
        <button className="lib-label" disabled={!song.audio_url||busy} onClick={()=>void play(song.track_version_id)}
          aria-label={"Слушать · "+song.title}><SongLabel song={song}/></button>
        <TrackActions trackId={song.track_id}/>
      </div>
      {search&&<DiscoveryInfo song={song}/>}
      <div className="lib-tools">
        <a href={"#track/"+song.track_id+"/version/"+song.track_version_id}>О треке</a>
        {search&&song.artist_id&&<a href={"#artist/"+song.artist_id}>К артисту</a>}
        {list && mine && <>
          {items.length>1&&<ReorderGrip index={i} move={j=>{
            if(!busy&&items[j])void adjust({action:"move",track:song.track_id,other:items[j].track_id})
          }}/>}
          <button aria-label="Вверх" disabled={busy||i===0} onClick={()=>void adjust({action:"swap",track:song.track_id,other:items[i-1].track_id})}><ArrowUp size={18}/></button>
          <button aria-label="Вниз" disabled={busy||i===items.length-1} onClick={()=>void adjust({action:"swap",track:song.track_id,other:items[i+1].track_id})}><ArrowDown size={18}/></button>
          <button aria-label="Убрать из плейлиста" disabled={busy} onClick={()=>void adjust({action:"remove",track:song.track_id})}><X size={18}/></button>
        </>}
      </div>
    </div>)}
    {more}
  </>
}

export function ProfilePlaylists({userId}:{userId?:string|null}) {
  const ctx=useContext(Context)
  const api=ctx?.session.api
  const [cards,set]=useState<Playlist[]>([])
  useEffect(()=>{
    set([])
    if(!api||!userId||!/^([a-f0-9-]{36}|[a-f0-9]{64})$/i.test(userId))return
    let alive=true
    const read=()=>{
      if(document.hidden)return
      api<{items:Playlist[]}>(library+"/public/"+userId).then(page=>{
        if(alive)set((page.items||[]).filter(p=>p.public))
      }).catch(()=>{if(alive)set([])})
    }
    read()
    const timer=setInterval(read,30000)
    document.addEventListener("visibilitychange",read)
    return ()=>{alive=false;clearInterval(timer);document.removeEventListener("visibilitychange",read)}
  },[userId,api])
  if(!ctx||!cards.length)return null
  return <section className="lib-public">
    <h2>Открытые плейлисты</h2>
    {cards.map(list=><a className="lib-label lib-title" key={list.id} href={"#playlist/"+list.id}>
      <ListLabel list={list}/>
    </a>)}
  </section>
}

function OpenPlaylist({id}:{id:string}) {
  const {session:{api},state}=useContext(Context)!
  const [card,set]=useState<Playlist>()
  const [error,fail]=useState("")
  const [sequence,refresh]=useState(0)
  const own=state?.playlists.find(p=>p.id===id)
  const ownRevision=own?.revision
  useEffect(()=>{
    let serial=0
    async function load(){
      if(document.hidden)return
      const request=++serial
      try{
        const data=await api<Playlist>(library+"/playlists/"+id)
        if(request!==serial)return
        if(data?.id!==id||(!data.mine&&!data.public))throw new Error()
        set(data);fail("")
      }catch(e){if(request===serial){set(undefined);fail(libraryError(e))}}
    }
    void load()
    const timer=setInterval(load,20000)
    document.addEventListener("visibilitychange",load)
    return ()=>{serial++;clearInterval(timer);document.removeEventListener("visibilitychange",load)}
  },[api,id,sequence,ownRevision])
  return <section className="lib-root shell">
    <a className="lib-back" href="#library/playlists"><ChevronLeft size={17}/>Моя музыка</a>
    {error?<p role="alert">{error} <button className="ghost" onClick={()=>refresh(v=>v+1)}>Повторить</button></p>:
      card?<Collection list={card} reload={()=>refresh(v=>v+1)}/>:<p role="status">Загружаем плейлист…</p>}
  </section>
}

function EditorialCatalogue({session}:{session:Session}) {
  const [query,search]=useState("")
  const {items,more}=useRows("catalog",undefined,query,undefined,true)
  return <main className="lib-root shell">
    <a className="lib-back" href="#cabinet"><ChevronLeft size={18}/>Мой кабинет</a>
    <h1>Фонотека</h1>
    <p>Одобренные публичные треки для ТОП-10</p>
    <label className="lib-search"><Search size={20}/><input type="search" maxLength={120} value={query}
      aria-label="Поиск в фонотеке" placeholder="Трек, артист или жанр" onChange={e=>search(e.target.value)}/></label>
    {items.map(song=><article className="lib-line" key={song.track_version_id}>
      <a className="lib-label lib-title" href={"#track/"+song.track_id+"/version/"+song.track_version_id}>
        <SongLabel song={song}/>
      </a>
      <div className="lib-links">
        {session.audio&&song.audio_url==="/api/v1/music/audio/"+song.track_version_id ?
          <button type="button" className="ghost" aria-label={"Слушать · "+song.title}
            onClick={()=>playLibrary({versions:[song.track_version_id]})}><Play size={16}/> Слушать</button>:
          <small>Прослушивание недоступно</small>}
        <TrackActions trackId={song.track_id} versionId={song.track_version_id}/>
        <TopButton session={session} version={song.track_version_id}/>
      </div>
    </article>)}
    {more}
  </main>
}

function CommunityLists(){
  const {session:{api}}=useContext(Context)!
  const [cards,show]=useState<Playlist[]>([])
  const [offset,page]=useState(0)
  const [next,more]=useState<number|null>(null)
  const [attempt,retry]=useState(0)
  const [busy,wait]=useState(true)
  const [error,fail]=useState("")
  useEffect(()=>{
    let alive=true
    wait(true);fail("")
    api<{items:Playlist[],next:number|null}>(library+"/community?offset="+offset).then(data=>{
      if(!alive)return
      show(old=>[...new Map([...(offset?old:[]),...data.items].filter(p=>p.public).map(p=>[p.id,p])).values()])
      more(data.next)
    }).catch(err=>{if(alive)fail(libraryError(err))}).finally(()=>{if(alive)wait(false)})
    return()=>{alive=false}
  },[offset,attempt,api])
  return <>
    {!busy&&!error&&!cards.length&&<p>Участники ещё не опубликовали плейлисты.</p>}
    {cards.map(p=><a key={p.id} className="lib-community" href={"#playlist/"+p.id}>
      <span className="lib-label lib-title"><ListLabel list={p}/></span>
      <span>{p.mine?"Ваш плейлист":p.author}{p.saved&&" · Сохранён"}</span>
      {p.description&&<p>{p.description}</p>}
    </a>)}
    {busy?<p role="status">Загружаем плейлисты…</p>:error?<p role="alert">{error}
      <button className="ghost" onClick={()=>retry(n=>n+1)}>Повторить</button>
    </p>:next!=null&&<button className="ghost" onClick={()=>page(next)}>Показать ещё</button>}
  </>
}

export function Library({route="#library"}:{route?:string}) {
  const ctx=useContext(Context)
  const requireData=route==="#library/editorial"?undefined:ctx?.requireData
  useEffect(()=>{requireData?.()},[requireData])
  const [tab,choose]=useState<"favorites"|"playlists"|"saved"|"community"|"history">(
    route==="#library/saved"?"saved":route==="#library/history"?"history":route==="#library/community"?"community":
    route==="#library/playlists"||route==="#library/create"?"playlists":"favorites")
  const started=useRef(false)
  useEffect(()=>{
    if(route==="#library/create"&&ctx?.state&&!started.current){
      started.current=true
      ctx.open({kind:"create"})
    }
  },[ctx?.state,route])
  const [id,view]=useState("")
  if(!ctx) return <p>Чтобы открыть свою музыку, войдите и укажите город.</p>
  const {state,error,refresh,open}=ctx
  if(route==="#library/search")return <LibrarySearch session={ctx.session}>
    {filters=><Collection search={filters}/>}
  </LibrarySearch>
  if(route==="#library/editorial")return ["admin","owner"].includes(ctx.session.me.role)
    ? <EditorialCatalogue session={ctx.session}/>:
      <main className="lib-root shell"><p>У вас нет доступа к управлению фонотекой.</p><a href="#cabinet">Мой кабинет</a></main>
  if(isLibraryRoute(route)&&route.startsWith("#playlist/"))return <OpenPlaylist key={route} id={route.slice(10)}/>
  const list=state?.playlists.find(p=>p.id===id)
  return <main className="lib-root shell lib-home">
    <div className="lib-head">
      <h1>Плейлисты</h1>
      <a href="#library/search"><Search size={17}/>Найти трек</a>
    </div>
    <div className="lib-tabs lib-home-tabs">
      <button aria-pressed={tab==="favorites"} onClick={()=>choose("favorites")}><Heart size={17}/>Избранное</button>
      <button aria-pressed={tab==="playlists"} onClick={()=>{view("");choose("playlists")}} aria-label="Плейлисты"><ListMusic size={18}/>Мои плейлисты</button>
      {state?.sharing&&<button aria-pressed={tab==="saved"} onClick={()=>choose("saved")}>Сохранённые</button>}
      {state?.sharing&&<button aria-pressed={tab==="community"} onClick={()=>choose("community")}>Сообщество</button>}
      <button aria-pressed={tab==="history"} onClick={()=>choose("history")}>История</button>
    </div>
    {state?.sharing&&["playlists","saved","community"].includes(tab)&&<PasteLink go={hash=>{location.hash=hash}}/>}
    {error&&<p role="alert">{error} <button className="ghost" onClick={refresh}>Обновить</button></p>}
    {!state&&!error&&<p>Загружаем музыку…</p>}
    {tab==="history"?<div className="lh-page lib-history"><h2>История прослушиваний</h2>
      <ListeningItems session={ctx.session} tab="listens"/></div>:state && (tab==="favorites"?<Collection key="favorites"/>:
      tab==="community"?<CommunityLists/>:tab==="saved"?<>
      {!state.saved?.length&&<p>Сохраняйте открытые плейлисты из профилей участников.</p>}
      {state.saved?.map(p=><a key={p.id} className="lib-label lib-title" href={"#playlist/"+p.id}><ListLabel list={p}/></a>)}
    </>:list?<>
      <button className="ghost" onClick={()=>view("")}><ChevronLeft/>Все плейлисты</button>
      <Collection key={list.id} list={list}/>
    </>:<>
      <button className="primary" onClick={()=>open({kind:"create"})}><Plus size={19}/>Создать плейлист</button>
      {!state.playlists.length&&<p>Создайте личный плейлист и добавьте треки из каталога или избранного.</p>}
      {state.playlists.map(p=><button className="lib-label lib-title" key={p.id} onClick={()=>view(p.id)}><ListLabel list={p}/></button>)}
    </>)}
  </main>
}
