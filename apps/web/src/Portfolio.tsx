import {useNotice} from "./noticeFocus"
import {useEffect,useRef,useState,type FormEvent} from "react"
import {ArrowDown, ArrowUp, Check, Play, Plus, Search, X} from "lucide-react"
import {type Session,explain,RequestError} from "./api"
import {ArtworkPhoto,ArtworkPicker,ArtworkView} from "./Artwork"
import {Sheet} from "./ProfileFields"
import {measure,ObjectStats} from "./metrics"
import {ProjectHistory,ProjectInvite} from "./Projects"
import {playLibrary} from "./LibraryPlayer"
import {TrackActions} from "./Library"
import {library,type Song, time} from "./libraryApi"
import {destination} from "./ArtistLinks"
import {Consent,Gallery,Markers,Partners,formats,guess,type Partner,type Cue,type Format} from "./WorkFields"
import "./portfolio.css"

type Work={id:string,name:string,owner_id:string,mine:boolean,title:string,image_id?:string,track_id?:string,
  version?:string,comparison?:string,comparison_track?:string,playable?:boolean,compare_audio?:boolean,
  details:{description:string,role:string,year?:number,lyrics?:string,links:string[],marker_ms?:number|null,
    format?:Format,public_work_url?:string,gallery?:string[],cues?:Cue[],outcome?:string},
  my_role?:string,credits?:Partner[],recording_artist?:string,recording_title?:string,comparison_title?:string,
  my_decision?:"accepted"|"declined"|"revoked",status:"declared"|"confirmed"|"declined"|"pending"}
const status={declared:"Указано автором",pending:"Ожидает подтверждения",confirmed:"Участие подтверждено",declined:"Нет подтверждения"}
const url="music/works"
function Recording({session,chosen,set,title}:{session:Session,chosen?:Song,set:(song?:Song)=>void,title:string}){
  const [value,edit]=useState("")
  const [results,show]=useState<Song[]>()
  const [error,fail]=useState("")
  const [busy,wait]=useState(false)
  async function find(){
    if(busy)return
    wait(true);fail("")
    try{
      const data=await session.api<{items:Song[]}>(library+"/tracks","POST",{source:"catalog",q:value.trim()})
      show(data.items.filter(s=>s.visible===true))
    }catch(e){fail(explain(e))}finally{wait(false)}
  }
  return <div>
    {chosen?<button className="ghost" type="button" onClick={()=>{set();show(undefined)}}>{chosen.artist} — {chosen.title} · Убрать</button>:
    <><label>{title}<input type="search" value={value} placeholder="Трек или артист" maxLength={120}
      onChange={e=>edit(e.currentTarget.value)} onKeyDown={e=>{if(e.key==="Enter"){e.preventDefault();void find()}}}/></label>
      <button type="button" className="ghost" disabled={busy} onClick={()=>void find()}><Search size={16}/>Найти в RADIO ZRD</button>
      {error&&<p role="alert">{error}</p>}
      {results?.length===0?<p>По вашему запросу ничего нет.</p>:
        results?.map(r=><button key={r.track_version_id} type="button" className="ed-replace" onClick={()=>set(r)}>
          {r.artist} — {r.title} · v{r.version_no}</button>)}</>}
  </div>
}
function NewWork({session,close,saved}:{session:Session,close:()=>void,saved:()=>void}){
  const [record,pick]=useState<Song>()
  const [comparison,second]=useState<Song>()
  const [image,select]=useState<string|null>(null)
  const [gallery,images]=useState<string[]>([])
  const [arts,uploading]=useState(false)
  const [credits,invite]=useState<Partner[]>([])
  const [cues,setCues]=useState<Cue[]>([])
  const [external,link]=useState("")
  const [choice,choose]=useState<Format>()
  const retry=useRef<{body:string,id:string}|undefined>(undefined)
  const [busy,wait]=useState(false)
  const [crop,cropping]=useState(false)
  const [lyrics,write]=useState("")
  const [role,setRole]=useState("")
  const [options,suggest]=useState<string[][]>([])
  const [error,fail]=useState("")
  const [jobs,mine]=useState<string[]>([])
  useEffect(()=>{
    session.api<{items:string[][]}>("professional/catalog").then(r=>suggest(r.items)).catch(()=>{})
    session.api<{specialties:string[]}>("professional/me").then(r=>mine(r.specialties??[])).catch(()=>{})
  },[session.api])
  const format=choice??guess(role)
  const visual=format==="visual"
  const max=Math.max(0,(record?.duration_seconds??480)-0.001)
  async function send(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    if(busy||crop||arts)return
    const fields=new FormData(e.currentTarget)
    const val=(key:string)=>String(fields.get(key)||"").trim()
    const links=val("links").split(/\r?\n/).map(s=>s.trim()).filter(Boolean)
    const all=[...links,external.trim()].filter(Boolean)
    if(links.length>5||all.some(s=>s.length>1024||!destination("",s))||new Set(all).size!==all.length){
      fail("Укажите до пяти разных общедоступных ссылок HTTPS без закрытых приглашений и ключей.");return
    }
    const marker=val("time")?Math.round(Number(val("time"))*1000):null
    const positions=cues.map(c=>c.position_ms)
    if(marker!=null)positions.push(marker)
    if(new Set(positions).size!==positions.length){fail("Метки времени должны различаться.");return}
    if(image&&gallery.includes(image)){fail("Обложка уже есть в галерее.");return}
    if([val("title"),val("description"),role.trim(),...credits.map(c=>c.role.trim()),...cues.map(c=>c.label.trim())].some(s=>!s)){
      fail("Укажите название, описание, роли и подписи меток.");return
    }
    wait(true);fail("")
    try{
      const request={title:val("title"),description:val("description"),role:role.trim(),lyrics:lyrics.trim(),
        year:val("year")?Number(val("year")):null,links,format,outcome:val("outcome"),
        public_work_url:external.trim()||null,external_rights:fields.has("external_rights"),gallery,
        credits:credits.map(p=>({artist:p.id,role:p.role.trim()})),cues:cues.slice().sort((a,b)=>a.position_ms-b.position_ms),
        version:record?.track_version_id,comparison:comparison?.track_version_id,
        marker_ms:marker,image_id:image,
        rights:fields.has("rights"),placement:fields.has("placement"),image_rights:fields.has("art"),text_rights:fields.has("lyrics")}
      const body=JSON.stringify(request)
      const id=retry.current?.body===body?retry.current.id:crypto.randomUUID()
      retry.current={id,body}
      await session.api(url,"POST",{...request,request_id:id})
      saved()
    }catch(err){fail(explain(err))}finally{wait(false)}
  }
  return <Sheet title="Добавить работу" locked={busy} close={close} footer={<>
    <button className="ghost" type="button" disabled={busy} onClick={close}>Отмена</button>
    <button className="primary" form="new-portfolio-work" disabled={crop||arts||busy}>{crop||arts?"Примените кадр":busy?"Сохраняем…":"Сохранить работу"}</button></>}>
    <form id="new-portfolio-work" className="mz-form" onSubmit={send}>
      <p>Для чужой записи потребуется подтверждение её владельца. Не публикуйте закрытые материалы, переписку и сведения о гострайтинге.</p>
      <label>Название<input name="title" required maxLength={160}/></label>
      <label>Моя роль<input list="work-jobs" required value={role} onChange={e=>setRole(e.target.value)} maxLength={80}
        placeholder="Например, бэк-вокал"/></label>
      {jobs.length>0&&<div className="mz-actions">{jobs.map(job=><button key={job} type="button" className="ghost" onClick={()=>{setRole(job);choose(undefined)}}>{job}</button>)}</div>}
      <datalist id="work-jobs">{options.map(([name])=><option key={name} value={name}/>)}</datalist>
      <label>Формат работы<select value={format} onChange={e=>choose(e.target.value as Format)}>
        {Object.entries(formats).map(([key,[name]])=><option key={key} value={key}>{name}</option>)}
      </select></label>
      {format==="vocal"&&<div className="mz-actions">{["Основной вокал","Бэк-вокал"].map(v=><button className="ghost" key={v} type="button" onClick={()=>setRole(v)}>{v}</button>)}</div>}
      <label>Год<input name="year" type="number" min={1} max={new Date().getFullYear()}/></label>
      <label>Что я сделал<textarea name="description" required rows={3} maxLength={1800}/></label>
      <label>{format==="promo"?"Подтверждаемые результаты":"Результат работы"}<textarea name="outcome" rows={2} maxLength={1000}/></label>
      <ArtworkPicker session={session} kind="cover" value={image} change={select} onPending={cropping}/>
      <details open={visual||arts||undefined}><summary>Галерея работ · {gallery.length} из 8</summary>
        <Gallery items={gallery} session={session} change={images} pending={uploading}/>
      </details>
      {(image||!!gallery.length)&&<label className="tr-check" key={[image,...gallery].join()}><input type="checkbox" required name="art"/>Есть право публиковать эти изображения</label>}
      <Recording title={formats[format][1]} session={session} chosen={record}
        set={v=>{pick(v);second(undefined);setCues([])}}/>
      {record&&<>
        {record.duration_seconds?<><label>Вступление, секунды<input type="number" name="time" min={0} step="0.001" max={max}/></label>
          <Markers points={cues} set={setCues} max={max}/></>:<p>Метки недоступны, пока неизвестна длительность записи.</p>}
        <Recording title={formats[format][2]} session={session} chosen={comparison} set={second}/>
      </>}
      <details open={format==="lyrics"||undefined}><summary>Текст композиции</summary>
        <textarea rows={5} maxLength={4096} aria-label="Текст композиции" value={lyrics} onChange={e=>write(e.target.value)}/>
        {lyrics.trim()&&<label className="tr-check"><input name="lyrics" type="checkbox" required/>Имею право опубликовать текст</label>}</details>
      <label>{format==="video"?"Публичная ссылка на клип":"Работа за пределами RADIO ZRD"}
        <input placeholder="https://" type="url" maxLength={1024} value={external} onChange={e=>link(e.target.value)}/></label>
      {external.trim()&&<label className="tr-check" key={external}><input type="checkbox" required name="external_rights"/>Это публичная работа. Имею право разместить ссылку на неё.</label>}
      <label>Ссылки на работы, по одной в строке<textarea name="links" rows={2} maxLength={5124}/></label>
      <Partners session={session} selected={credits} update={invite}/>
      <label className="tr-check"><input type="checkbox" required name="rights"/>Подтверждаю свой вклад и права на материалы</label>
      <label className="tr-check"><input type="checkbox" required name="placement"/>Разрешаю показ этой работы на RADIO ZRD</label>
      {error&&<p role="alert">{error}</p>}
    </form>
  </Sheet>
}

function Listen({work}:{work:Work}){
  const {version,comparison,details:d}=work
  if(!version)return null
  const [,after,before]=formats[d.format??guess(d.role)]
  const both=work.playable&&work.compare_audio&&!!comparison
  return <div className="wk-play">
    <div className="mz-actions">
      {work.track_id&&<a href={"#track/"+work.track_id+"/version/"+version}>{work.recording_title||"Композиция"}</a>}
      {work.playable&&work.track_id&&<TrackActions trackId={work.track_id} versionId={version}/>}
      {work.recording_artist&&<a href={"#artist/"+work.recording_artist}>К исполнителю</a>}
    </div>
    {both&&<small>Сравнить звучание</small>}
    <div className="mz-actions">
      {work.compare_audio&&comparison&&<button type="button" className="ghost" onClick={()=>playLibrary({versions:[comparison]})}>
        <Play size={14}/>{before}</button>}
      {work.playable&&<button type="button" className="ghost" onClick={()=>playLibrary({versions:[version]})}>
        <Play size={14}/>{comparison?after:"Слушать"}</button>}
      {both&&<button type="button" className="ghost" onClick={()=>playLibrary({versions:[comparison,version]})}>Слушать подряд</button>}
    </div>
    {comparison&&work.comparison_track&&<div className="mz-actions">
      <a href={"#track/"+work.comparison_track+"/version/"+comparison}>
        {before} · {work.comparison_title||"Карточка трека"}</a>
      {work.compare_audio&&<TrackActions trackId={work.comparison_track} versionId={comparison}/>}
    </div>}
    {work.playable?<div className="mz-actions">
      {d.marker_ms!=null&&<button type="button" className="ghost" onClick={()=>playLibrary({versions:[version],startMs:d.marker_ms!})}>
        <Play size={14}/>{time(d.marker_ms/1000)} · Вступление</button>}
      {d.cues?.map(cue=><button key={cue.position_ms} type="button" className="ghost" onClick={()=>playLibrary({versions:[version],startMs:cue.position_ms})}>
        <Play size={14}/>{time(cue.position_ms/1000)} · {cue.label}</button>)}
    </div>:<small>Прослушивание композиции недоступно</small>}
  </div>
}

type Highlight = {id:string,title:string,role:string,version?:string,track_id?:string,playable:boolean,
  image_id?:string,marker_ms?:number|null,external?:string}
type Photo = {work:string,image:string,title:string}
type Collection = {music:Highlight[],photos:Photo[],revision?:number}
type Choices = {music:string[],photos:{work:string,image:string}[]}
type Save = (choice:Choices)=>void

function selection(board:Collection):Choices{
  return {music:board.music.map(item=>item.id),photos:board.photos.map(({work,image})=>({work,image}))}
}

function Highlights({session,board,edit,busy,save,view}:{session:Session,board:Collection,edit:boolean,
  busy:boolean,save:Save,view:(image:string)=>void}){
  const {music,photos}=board
  if(!edit&&!music.length&&!photos.length)return null
  function change(section:keyof Choices,index:number,step:number){
    const request=selection(board)
    const entries=request[section]
    if(!step)entries.splice(index,1)
    else [entries[index],entries[index+step]]=[entries[index+step],entries[index]]
    save(request)
  }
  function controls(section:keyof Choices,index:number){
    if(!edit)return null
    const title=section==="music"?"работу":"фото"
    return <div className="wk-order">
      {index>0&&<button type="button" className="ghost" disabled={busy}
        aria-label={"Переместить "+title+" "+(index+1)+" выше"} onClick={()=>change(section,index,-1)}><ArrowUp size={16}/></button>}
      {index+1<board[section].length&&<button type="button" className="ghost" disabled={busy}
        aria-label={"Переместить "+title+" "+(index+1)+" ниже"} onClick={()=>change(section,index,1)}><ArrowDown size={16}/></button>}
      <button type="button" className="ghost" disabled={busy} aria-label={"Убрать "+title+" "+(index+1)+" с витрины"}
        onClick={()=>change(section,index,0)}><X size={16}/></button>
    </div>
  }
  return <section className="wk-showcase" aria-label="Витрина профиля">
    <h2>Витрина профиля</h2>
    {edit&&<p>Выбирайте работы и фото ниже. Порядок и состав сохраняются сразу. Удаление с витрины сохраняет работу в портфолио.</p>}
    {(edit||music.length>0)&&<h3>Избранные работы{edit?" · "+music.length+" из 10":""}</h3>}
    {music.map((item,i)=><div className="wk-pick" key={item.id}>
      {item.image_id&&<button type="button" className="wk-cover" aria-label={"Обложка · "+item.title}
        onClick={()=>view(item.image_id!)}><ArtworkView api={session.api} artwork={item.image_id}/></button>}
      <div className="wk-highlight">
        {item.version&&item.track_id?<a href={"#track/"+item.track_id+"/version/"+encodeURIComponent(item.version)}>{item.title}</a>:<strong>{item.title}</strong>}
        <span>{item.role}</span>
        {item.external&&destination("",item.external)&&<a href={item.external} target="_blank" rel="noopener noreferrer"
          onClick={()=>measure(session,"work",item.id,"link")}>Открыть работу ↗</a>}
      </div>
      {item.playable&&item.version&&<button type="button" className="ghost" onClick={()=>
        playLibrary({versions:[item.version!],startMs:item.marker_ms??0})}>
        <Play size={15}/>{item.marker_ms?time(item.marker_ms/1000):"Слушать"}</button>}
      {item.playable&&item.version&&item.track_id&&<TrackActions trackId={item.track_id} versionId={item.version}/>}
      {controls("music",i)}
    </div>)}
    {(edit||photos.length>0)&&<h3>Фотографии{edit?" · "+photos.length+" из 10":""}</h3>}
    {photos.length>0&&<div className={edit?"wk-photos editing":"wk-photos"}>
      {photos.map((item,i)=><div key={item.image}>
        <button type="button" className="wk-cover" aria-label={"Фото "+(i+1)+" · "+item.title}
          onClick={()=>view(item.image)}><ArtworkView api={session.api} artwork={item.image}/></button>
        {controls("photos",i)}
      </div>)}
    </div>}
  </section>
}

function SelectHighlights({item,board,busy,save,session}:{item:Work,board:Collection,busy:boolean,save:Save,session:Session}){
  if(item.status==="pending"||item.status==="declined")return <p>Для витрины нужны подтверждения участников.</p>
  const d=item.details
  const musical=item.version||(d.public_work_url&&["mix","vocal","part","lyrics","composer","beat"].includes(d.format||""))
  const images=item.mine?[item.image_id,...d.gallery??[]].filter((id):id is string=>!!id):[]
  if(!musical&&!images.length)return null
  const choices=selection(board)
  return <div className="wk-choice">
    {musical&&(choices.music.includes(item.id)?<small>Работа на витрине</small>:choices.music.length>=10?
      <p>Уже выбрано 10 работ. Сначала уберите одну с витрины.</p>:
      <button type="button" className="ghost" disabled={busy} onClick={()=>
        save({...choices,music:[...choices.music,item.id]})}><Plus size={15}/>На витрину</button>)}
    {images.length>0&&(choices.photos.length>=10?<p>Уже выбрано 10 фото. Сначала уберите одно с витрины.</p>:
      <div className="wk-gallery">{images.map((image,i)=>{
        const active=choices.photos.some(photo=>photo.image===image)
        return <button key={image} type="button" disabled={busy} aria-pressed={active}
          aria-label={(active?"Убрать с витрины фото ":"Добавить на витрину фото ")+(i+1)+" · "+item.title}
          onClick={()=>save({...choices,photos:active?choices.photos.filter(photo=>photo.image!==image):
            [...choices.photos,{work:item.id,image}]})}>
          <ArtworkView api={session.api} artwork={image}/>{active?<Check size={14}/>:<Plus size={14}/>}
        </button>
      })}</div>)}
  </div>
}

export function Portfolio({session,owner,version,mine=false}:{session:Session,owner?:string,version?:string,mine?:boolean}){
  const [focus,allWorks]=useNotice(session,mine?"#works":"")
  const [inbox,requests]=useState(focus?.kind==="contribution")
  const [form,create]=useState(false)
  const [busy,wait]=useState(false)
  const [loading,load]=useState(true)
  const [picture,view]=useState<string>()
  const [error,fail]=useState("")
  const [revision,refresh]=useState(0)
  const [offset,more]=useState(0)
  const [next,page]=useState<number|null>(null)
  const [items,show]=useState<Work[]>([])
  const [board,update]=useState<Collection>()
  const [editing,edit]=useState(false)
  const [notice,tell]=useState("")
  const params=focus?"work_id="+focus.id+(inbox?"&inbox=true":""):inbox?"inbox=true":owner?"owner="+owner:version?"version="+encodeURIComponent(version):""
  const reload=()=>{more(0);refresh(n=>n+1)}
  useEffect(()=>{
    let active=true
    if(offset===0){show([]);page(null);update(undefined);tell("")}
    load(true)
    fail("")
    session.api<{items:Work[],next:number|null,showcase?:Collection}>(url+"?offset="+offset+(params?"&"+params:"")).then(result=>{
      if(!active)return
      if(!Array.isArray(result?.items))throw new Error("Malformed portfolio")
      if(!offset)update(result.showcase)
      show(old=>[...(offset?old:[]),...result.items]);page(result.next)
    }).catch(e=>{if(active)fail(explain(e))}).finally(()=>{if(active)load(false)})
    return ()=>{active=false}
  },[session.api,params,offset,revision])
  async function act(item:Work,decision?:string){
    if(busy)return
    wait(true);fail("")
    try{
      await session.api(url+"/"+item.id+(decision?"/decision":""),decision?"PUT":"DELETE",
        decision?{decision,...(decision==="accepted"&&item.my_role?{public_credit:true}:{})}:undefined)
      reload()
    }catch(e){fail(explain(e))}finally{wait(false)}
  }
  async function save(choice:Choices){
    if(!mine||!board||board.revision===undefined||busy)return
    wait(true);fail("");tell("")
    try{
      const result=await session.api<Collection>(url+"/showcase","PUT",{...choice,revision:board.revision})
      if(!result||result.revision!==board.revision+1)throw new Error()
      update(result);tell("Витрина обновлена")
    }catch(e){
      fail(e instanceof RequestError&&e.status===409?
        e.code==="stale_revision"?"Витрина уже изменилась. Обновите список и повторите выбор.":
        "Проверьте, что карточка открыта, права подтверждены, а работа и фото доступны.":
        e instanceof RequestError?explain(e):"Обновление не подтверждено. Обновите список.")
    }finally{wait(false)}
  }
  if(!mine&&!items.length&&!error&&!owner)return null
  return <section className="zr-works">
    {board&&mine&&!inbox&&!focus&&board.revision!==undefined&&
      <button type="button" className="ghost" disabled={busy} aria-pressed={editing}
        onClick={()=>edit(!editing)}>{editing?"Готово":"Настроить витрину"}</button>}
    {board&&!inbox&&!focus&&<Highlights session={session} board={board} edit={editing&&mine}
      busy={busy} save={save} view={view}/>}
    <h2>{version?"Участники создания":mine?"Мои работы":"Портфолио"}</h2>
    {focus&&<button className="ghost" onClick={allWorks}>Показать все работы</button>}
    {mine&&<div className="mz-actions">
      <button className="primary" onClick={()=>create(true)}><Plus size={17}/>Добавить работу</button>
      <button className="ghost" onClick={()=>{allWorks();requests(!inbox);more(0)}}>{inbox?"Мои работы":"На подтверждение"}</button></div>}
    {form&&<NewWork session={session} close={()=>create(false)} saved={()=>{create(false);requests(false);reload()}}/>}
    {picture&&<ArtworkPhoto api={session.api} artwork={picture} alt="Изображение работы" onClose={()=>view(undefined)}/>}
    {error&&<p role="alert">{error} <button className="ghost" onClick={reload}>Обновить</button></p>}
    {(notice||busy&&editing)&&<p role="status">{busy?"Сохраняем…":notice}</p>}
    {loading&&<p role="status">Загружаем работы…</p>}
    {!items.length&&!loading&&!error&&<p>{inbox?"Запросов пока нет.":"Работ пока нет."}</p>}
    {items.map(item=>{
      const d=item.details
      return <article key={item.id}>
        <ObjectStats session={session} kind="work" id={item.id} mine={item.mine}/>
        {item.image_id&&<button type="button" aria-label="Открыть обложку работы" className="wk-cover" onClick={()=>view(item.image_id)}><ArtworkView api={session.api} artwork={item.image_id}/></button>}
        <div><strong>{item.title}{d.year?" · "+d.year:""}</strong>
          <p><a href={"#artist/"+item.owner_id}>{item.name}</a> · {d.role}</p>
          <small>{status[item.status]}</small>
          {board&&mine&&editing&&!inbox&&!focus&&<SelectHighlights item={item} board={board} session={session} busy={busy} save={save}/>}
          {!!item.credits?.length&&<div className="wk-credits">
            {item.credits.map(p=><a key={p.id} href={"#artist/"+p.id}>{p.name} · {p.role}</a>)}
          </div>}
          <p className="zrd-description">{d.description}</p>
          {d.outcome&&<p className="zrd-description"><strong>Результат</strong><br/>{d.outcome}</p>}
          {!!d.gallery?.length&&<div className="wk-gallery">{d.gallery.map((id,i)=><button type="button" key={id}
              aria-label={"Открыть изображение "+(i+1)} onClick={()=>view(id)}><ArtworkView api={session.api} artwork={id}/></button>)}</div>}
          {d.lyrics&&<details><summary>Читать текст</summary><p className="zrd-description">{d.lyrics}</p></details>}
          <Listen work={item}/>
          {d.public_work_url&&destination("",d.public_work_url)&&<p><a href={d.public_work_url} target="_blank" rel="noopener noreferrer"
            onClick={()=>measure(session,"work",item.id,"link")}>{d.format==="video"?"Смотреть клип":"Открыть работу"} · {new URL(d.public_work_url).hostname} ↗</a></p>}
          {d.links.map(link=>destination("",link)&&<a key={link} href={link} target="_blank" rel="noopener noreferrer"
            onClick={()=>measure(session,"work",item.id,"link")}>{new URL(link).hostname} ↗ </a>)}
          <div className="mz-actions">
            {item.mine&&<button disabled={busy} className="ghost" onClick={()=>{if(window.confirm("Скрыть работу из портфолио?"))void act(item)}}>Скрыть</button>}
            {!item.mine&&!inbox&&<ProjectInvite session={session} target={item.owner_id} work={item.id}/>}
            {inbox&&(item.my_decision==="accepted"?
              <button className="ghost" disabled={busy} onClick={()=>void act(item,"revoked")}>Отозвать подтверждение</button>:
              <Consent item={item} busy={busy} accept={()=>void act(item,"accepted")} decline={()=>void act(item,"declined")}/>)}
          </div>
        </div>
      </article>
    })}
    {next!=null&&!loading&&<button className="ghost" onClick={()=>more(next)}>Показать ещё</button>}
    {owner&&<ProjectHistory session={session} target={owner}/>}
  </section>
}
