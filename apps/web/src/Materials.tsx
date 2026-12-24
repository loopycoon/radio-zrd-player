import {useEffect, useRef, useState} from "react"
import {useNotice} from "./noticeFocus"
import {ChevronLeft, ChevronRight, History, Images, RotateCw} from "lucide-react"
import {explain, RequestError, type ArtworkKind, type Session} from "./api"
import {Sheet} from "./ProfileFields"
import "./materials.css"

const categories = {
  post:"Публикации", comment:"Комментарии к публикациям", moment:"Обсуждения треков",
  playlist:"Плейлисты", work:"Работы в портфолио", artist:"Карточки артистов"
}
type Kind = keyof typeof categories
type Scope = "mine" | "public" | "bin"
const scopes = {mine:"Мои",public:"Публичные",bin:"Скрытые"}
const cap = {post:"projects",comment:"comments",moment:"comments",playlist:"stations",work:"stations",artist:"stations"}
const actions = {
  taken:"Взять в работу", approved:"Одобрить", clarify:"Запросить уточнение", returned:"Вернуть на доработку",
  rejected:"Отклонить", hidden:"Скрыть", trashed:"Переместить в корзину", restored:"Восстановить",
  appeal:"Подать апелляцию", upheld:"Оставить решение в силе", resubmit:"Отправить повторно"
}
type Action = keyof typeof actions
const statuses: Record<Action,string> = {
  taken:"На рассмотрении",approved:"Одобрено",clarify:"Нужно уточнение",returned:"На доработке",
  rejected:"Отклонено",hidden:"Скрыто",trashed:"В корзине",restored:"Восстановлено",
  appeal:"Апелляция на рассмотрении",upheld:"Решение оставлено в силе",resubmit:"На повторной проверке"
}
type Picture = {id:string, kind:ArtworkKind}
type Entry = {id:string, title:string|null, body:string, note:string|null, stamp:string|null, images?:Picture[],
  action:Action|null, revision:number, fingerprint:string, choices:Action[]}
type Event = {action:Action, revision:number, note:string, stamp:string, mine:boolean, author:boolean}
type Page<T> = {items:T[], next:number|null}
const date = (stamp:string) => new Date(stamp).toLocaleString("ru-RU",{dateStyle:"medium",timeStyle:"short"})
const danger = (a:Action) => ["hidden","trashed","rejected","upheld"].includes(a)
const pictureNames:Record<ArtworkKind,string> = {project:"Изображение публикации",profile:"Баннер",avatar:"Аватар",cover:"Обложка"}
const pictureId = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i

function pictures(entry:Entry, kind:Kind) {
  if(!Array.isArray(entry.images))return []
  return entry.images.filter(item=>{
    if(!item || typeof item.id!=="string" || !pictureId.test(item.id))return false
    if(kind==="post")return item.kind==="project" && item.id===entry.id
    if(kind==="artist")return item.kind==="avatar" || item.kind==="profile"
    return (kind==="work" || kind==="playlist") && item.kind==="cover"
  })
}

function PictureView({session,picture}:{session:Session,picture:Picture}) {
  const [src,setSrc]=useState("")
  const [error,fail]=useState("")
  const [attempt,retry]=useState(0)
  const path=picture.kind==="project"?"community/posts/"+picture.id+"/image":"studio/images/"+picture.id
  useEffect(()=>{
    let alive=true
    setSrc("")
    fail("")
    session.api<{webp:string}>(path+"?large=true").then(data=>{
      if(!alive)return
      const limit=picture.kind==="project"?280_000:1_000_000
      if(typeof data?.webp==="string" && data.webp.length<=limit && /^[A-Za-z0-9+/]+={0,2}$/.test(data.webp))
        setSrc("data:image/webp;base64,"+data.webp)
      else fail("Не удалось прочитать изображение.")
    }).catch(err=>{
      if(!alive)return
      if(err instanceof RequestError && [403,404].includes(err.status))
        fail("Изображение недоступно. Проверьте доступ и обновите список материалов.")
      else fail(err instanceof RequestError && err.status===401 ? explain(err) : "Не удалось загрузить изображение. Повторите попытку.")
    })
    return ()=>{alive=false}
  },[session.api,path,picture.kind,attempt])
  if(error)return <div className="mat-retry"><p role="alert">{error}</p>
    <button type="button" className="ghost" onClick={()=>retry(n=>n+1)}>Повторить</button></div>
  return src?<img className="mat-picture" alt={pictureNames[picture.kind]} src={src}
    onError={()=>fail("Не удалось прочитать изображение.")}/>:<p role="status">Загружаем изображение…</p>
}

function PictureSheet({session,entry,images,close}:{session:Session,entry:Entry,images:Picture[],close:()=>void}) {
  const [index,select]=useState(0)
  const picture=images[index]
  return <Sheet title="Изображения" close={close} locked={false}
    footer={<button className="primary" onClick={close}>Закрыть</button>}>
    <div className="mat-detail">
      <h3>{entry.title}</h3>
      <div className="mat-gallery">
        {images.length>1&&<button className="ghost" aria-label="Предыдущее изображение"
          onClick={()=>select(i=>(i+images.length-1)%images.length)}><ChevronLeft size={20}/></button>}
        <span aria-live="polite">{pictureNames[picture.kind]} · {index+1} из {images.length}</span>
        {images.length>1&&<button className="ghost" aria-label="Следующее изображение"
          onClick={()=>select(i=>(i+1)%images.length)}><ChevronRight size={20}/></button>}
      </div>
      <PictureView key={index} picture={picture} session={session}/>
    </div>
  </Sheet>
}

function reason(error:unknown) {
  if(error instanceof RequestError) {
    if(error.status===409) return "Материал или решение изменились. Обновите список и сверьте новую версию."
    if(error.status===404) return "Материал больше недоступен. Обновите список."
    if(error.code==="reason_required") return "Добавьте пояснение от трёх символов."
    if(error.code==="city_required") return "Сначала укажите город в профиле."
    if(error.status===403) return "Нет права на это действие. Апелляцию рассматривает другой администратор."
    if(error.status===503) return "Решения по материалам пока недоступны. Попробуйте позже."
  }
  return explain(error)
}

// A page list is mounted separately for each kind, scope and item history.
function usePages<T>(session:Session,path:string,key:(item:T)=>string|number) {
  const [items,setItems]=useState<T[]>([])
  const [next,more]=useState<number|null>(null)
  const [offset,page]=useState(0)
  const [attempt,retry]=useState(0)
  const [error,fail]=useState("")
  const [busy,wait]=useState(true)
  useEffect(()=>{
    let alive=true
    fail("")
    wait(true)
    session.api<Page<T>>(path+(path.includes("?")?"&":"?")+"offset="+offset).then(result=>{
      if(!alive)return
      setItems(old=>{
        const found=new Map((offset?old:[]).map(x=>[key(x),x]))
        result.items.forEach(x=>found.set(key(x),x))
        return [...found.values()]
      })
      more(result.next)
    }).catch(err=>{if(alive)fail(reason(err))}).finally(()=>{if(alive)wait(false)})
    return ()=>{alive=false}
  },[session.api,path,offset,attempt])
  const paging=busy?<p role="status">Загружаем…</p>:error?<div className="mat-retry">
    <p role="alert">{error}</p><button className="ghost" onClick={()=>retry(n=>n+1)}>Повторить</button>
  </div>:next!==null?<button className="ghost mat-more" onClick={()=>page(next)}>Показать ещё</button>:null
  return {items,paging}
}

function Timeline({session,path,entry,close}:{session:Session,path:string,entry:Entry,close:()=>void}){
  const {items,paging}=usePages<Event>(session,path,row=>row.revision)
  return <Sheet title="История решений" close={close} locked={false}
    footer={<button className="primary" onClick={close}>Закрыть</button>}>
    <div className="mat-detail">
      <h3>{entry.title}</h3>
      <ol className="mat-timeline">{items.map(row=><li key={row.revision}>
        <b>{statuses[row.action]}</b>
        <span>{row.mine?"Вы":row.author?"Автор":"Модерация"} · <time dateTime={row.stamp}>{date(row.stamp)}</time></span>
        {row.note&&<p>{row.note}</p>}
      </li>)}</ol>
      {paging}
    </div>
  </Sheet>
}

function effect(action:Action) {
  switch(action) {
    case "clarify":return "Материал останется видимым. Напишите, что нужно уточнить."
    case "returned":return "Материал останется видимым. Укажите, что нужно исправить. Чтобы снять материал с публикации, выберите «Скрыть»."
    case "resubmit":return "Внесите правки в исходный материал, если они нужны. Здесь укажите, что изменили, или ответьте на вопрос модератора."
    case "appeal":return "Объясните, почему вы не согласны. До пересмотра решения материал останется скрытым."
    case "upheld":return "Апелляция будет отклонена. Материал останется скрытым."
    case "restored":return "Материал снова станет видимым в исходном разделе."
    case "trashed":return "Материал окажется в корзине. История решений сохранится."
    case "rejected":
    case "hidden":return "Материал станет недоступен участникам. Автор увидит ваше пояснение и сможет подать апелляцию."
    default:return "Решение и пояснение увидит автор материала."
  }
}

function Decision({session,path,entry,close,done}:{session:Session,path:string,entry:Entry,
  close:()=>void,done:(message:string)=>void}){
  const [action,choose]=useState(entry.choices[0])
  const [note,write]=useState("")
  const [confirmed,confirm]=useState(false)
  const [busy,wait]=useState(false)
  const [error,fail]=useState("")
  const [stale,outdated]=useState(false)
  const saving=useRef(false)
  const mandatory=action!=="taken"&&action!=="approved"
  const short=mandatory&&[...note.trim()].length<3
  const blocked=busy||short||danger(action)&&!confirmed||!entry.choices.includes(action)
  async function submit(){
    if(blocked||stale||saving.current)return
    saving.current=true
    wait(true)
    fail("")
    try{
      await session.api(path,"POST",{action,note:note.trim(),revision:entry.revision,fingerprint:entry.fingerprint})
      done(statuses[action])
    }catch(err){
      fail(reason(err))
      if(err instanceof RequestError&&[403,404,409].includes(err.status))outdated(true)
      saving.current=false
      wait(false)
    }
  }
  return <Sheet title={entry.choices.length===1?actions[action]:"Решение по материалу"} locked={busy} close={close}
    footer={<>
      {error&&<p role="alert">{error}</p>}
      <button type="button" className="ghost" disabled={busy} onClick={close}>Отмена</button>
      {stale?<button className="primary" onClick={()=>done("")}>Обновить список</button>:
        <button type="button" className={"primary"+(danger(action)?" mat-danger":"")} disabled={blocked}
          onClick={submit}>{busy?"Отправляем…":actions[action]}</button>}
    </>}>
    <div className="mat-detail">
      <h3>{entry.title}</h3>
      {entry.note&&<p className="mat-note">{entry.note}</p>}
      {entry.choices.length>1&&<label>Действие
        <select value={action} onChange={e=>{
          choose(e.target.value as Action)
          confirm(false)
          if(!stale)fail("")
        }}>{entry.choices.map(a=><option key={a} value={a}>{actions[a]}</option>)}</select>
      </label>}
      <p>{effect(action)}</p>
      {danger(action)&&<label className="mat-confirm">
        <input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
        Подтверждаю действие «{actions[action]}»
      </label>}
      <label>Пояснение{mandatory?" · от 3 символов":" · необязательно"}
        <textarea rows={3} value={note} required={mandatory} maxLength={1200}
          onChange={e=>write(e.target.value)}/>
      </label>
    </div>
  </Sheet>
}

function Queue({session,kind,scope,done,focus}:{session:Session,kind:Kind,scope:Scope,done:(message:string)=>void,focus?:string}){
  const [sheet,show]=useState<{entry:Entry,mode:"history"|"decision"}|{entry:Entry,mode:"pictures",images:Picture[]}>()
  const path="materials/"+kind
  const {items,paging}=usePages<Entry>(session,path+"?scope="+scope+(focus?"&object_id="+focus:""),item=>item.id)
  const modal=sheet&&{session,path:path+"/"+encodeURIComponent(sheet.entry.id),entry:sheet.entry,close:()=>show(undefined)}
  return <>
    {!items.length&&!paging&&<p className="mat-empty">{scope==="mine"?"По вашим материалам в этой категории пока нет решений.":
      scope==="bin"?"Скрытых материалов в этой категории нет.":"В этой категории нет опубликованных материалов."}</p>}
    {items.map(entry=>{
      const images=scope==="public"?pictures(entry,kind):[]
      return <article key={entry.id}>
      <div className="mat-heading">
        <span data-action={entry.action}>{entry.action?statuses[entry.action]:"Без решения"}</span>
        {entry.stamp&&<time dateTime={entry.stamp}>{date(entry.stamp)}</time>}
      </div>
      <h2>{entry.title || categories[kind]}</h2>
      {entry.body&&<p className="mat-text">{entry.body}</p>}
      {entry.note&&<p className="mat-note">{entry.note}</p>}
      {["returned","clarify"].includes(entry.action||"")&&<p>Материал остаётся видимым для участников.</p>}
      <div className="mat-buttons">
        {images.length>0&&<button className="ghost" onClick={()=>show({entry,mode:"pictures",images})}>
          <Images size={17} aria-hidden/>Изображения · {images.length}</button>}
        {entry.revision>0&&<button className="ghost" onClick={()=>show({entry,mode:"history"})}>
          <History size={17} aria-hidden/>История</button>}
        {entry.choices.length>0&&<button className="primary" onClick={()=>show({entry,mode:"decision"})}>
          {entry.choices.length===1?actions[entry.choices[0]]:"Принять решение"}<ChevronRight size={17} aria-hidden/>
        </button>}
      </div>
    </article>})}
    {paging}
    {modal&&(sheet?.mode==="history"?<Timeline {...modal}/>:sheet?.mode==="pictures"?
      scope==="public"&&<PictureSheet {...modal} images={sheet.images}/>:<Decision {...modal} done={done}/>)}
  </>
}

export function Materials({session}:{session:Session}){
  const [notice, clear] = useNotice(session,"#materials")
  const selected=notice?.object_kind&&Object.hasOwn(categories,notice.object_kind)?notice.object_kind as Kind:undefined
  const [scope,setScope]=useState<Scope>("mine")
  const [kind,setKind]=useState<Kind>(selected||"post")
  const focus=scope==="mine"&&selected===kind?notice?.id:undefined
  const [message,notify]=useState("")
  const [version,bump]=useState(0)
  const staff=["owner","admin","moderator"].includes(session.me.role)
  const allowed=(k:Kind,s:Scope)=>s==="mine"||staff&&(cap[k]!=="stations"||session.me.role!=="moderator")
  function refresh(message=""){notify(message);bump(n=>n+1)}
  return <main className="shell tr-page zr-materials">
    <h1>{staff?"Модерация материалов":"Решения по материалам"}</h1>
    {staff&&<div className="mat-scopes" role="group" aria-label="Материалы">
      {(Object.keys(scopes) as Scope[]).map(s=><button aria-pressed={scope===s} key={s}
        onClick={()=>{clear();setScope(s);if(!allowed(kind,s))setKind("post");notify("")}}>{scopes[s]}</button>)}
    </div>}
    <div className="mat-filter">
      <select aria-label="Тип материала" value={kind} onChange={e=>{clear();setKind(e.target.value as Kind);notify("")}}>
        {(Object.keys(categories) as Kind[]).filter(k=>allowed(k,scope)).map(k=>
          <option value={k} key={k}>{categories[k]}</option>)}
      </select>
      <button className="ghost" aria-label="Обновить список" onClick={()=>refresh()}><RotateCw size={18} aria-hidden/></button>
    </div>
    {message&&<p className="mat-success" role="status">{message}</p>}
    {focus&&<button className="ghost" onClick={clear}>Все решения</button>}
    <Queue key={kind+scope+version+focus} kind={kind} scope={scope} session={session} done={refresh} focus={focus}/>
  </main>
}
