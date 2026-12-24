import {memo,useEffect,useRef,useState} from "react"
import {ThumbsDown,ThumbsUp} from "lucide-react"
import {type Session,RequestError,explain} from "./api"
import {ReviewArchive,refreshReviews} from "./FeedbackArchive"
import {type Vote,type RatingInfo,RatingFields,validReview,refreshRatings} from "./RatingFields"

type State=RatingInfo & {track_version_id:string,request_id?:string}
type Props={session:Session,version:string,resolveLinked?:boolean,onResolved?:()=>void}
type Draft={value:Vote,comment:string,source_id?:string,withdraw_vote_id?:string,request_id:string}

// Pin the open review to the original version even when a queue advances.
export const TrackRating=memo(function TrackRating({session,version,...props}:Props){
  const [pinned,pin]=useState<{version:string,account?:string}>()
  const id=pinned?.account===session.accountId?pinned?.version??version:version
  if(!id)return null
  return <Format key={[session.accountId,id].join("/")} {...props} session={session} version={id}
    previous={version!==id} pin={locked=>pin(locked?{version:id,account:session.accountId}:undefined)}/>
})

function Format({session,version,previous,pin,resolveLinked,onResolved}:Props & {
  previous:boolean,pin:(locked:boolean)=>void
}){
  const [info,show]=useState<State>()
  const [reload,refresh]=useState(0)
  const [value,choose]=useState<Vote|undefined>()
  const [comment,type]=useState("")
  const [source,select]=useState("")
  const [error,fail]=useState("")
  const [notice,tell]=useState("")
  const [busy,lock]=useState(false)
  const [retry,repeat]=useState<Draft>()
  const saving=useRef(false)
  const path="ratings/"+encodeURIComponent(version)
  useEffect(()=>{
    let current=true
    session.api<State>(path).then(row=>{
      if(!current)return
      if(row?.track_version_id!==version)throw Error()
      show(row)
      select(old=>row.sources?.some(item=>item.id===old)?old:"")
    }).catch(e=>{if(current)fail(explain(e))})
    return ()=>{current=false}
  },[session.api,path,reload,version])
  useEffect(()=>{
    function changed(e:Event){
      if(!saving.current && (e as CustomEvent).detail===version)refresh(n=>n+1)
    }
    window.addEventListener("zrd-rating",changed)
    return ()=>window.removeEventListener("zrd-rating",changed)
  },[version])

  const active=info?.my_vote
  const fixed=!!active&&!info?.can_change
  const editable=!busy&&!retry
  function clear(){
    repeat(undefined);choose(undefined);type("");select("");fail("");pin(false)
  }
  function open(v:Vote){
    choose(v);tell("");fail("");pin(true)
    if(v===null)select("")
  }
  async function send(withdraw?:string){
    if(saving.current || !info)return
    if(!retry && !withdraw && (value===undefined||!validReview(value,comment,source,info)))return
    const body:Draft=retry??{request_id:crypto.randomUUID(),value:withdraw?null:value??null,
      comment:withdraw||source?"":comment.trim(),...(withdraw?{withdraw_vote_id:withdraw}:source?{source_id:source}:{})}
    saving.current=true
    lock(true);fail("");tell("");pin(true)
    try {
      const next=await session.api<State>(path,"POST",body)
      if(next?.request_id!==body.request_id||next.track_version_id!==version)throw Error()
      show(next);clear()
      tell(body.withdraw_vote_id?"Голос отозван.":body.value===null?"Комментарий сохранён.":"Оценка сохранена.")
      refreshRatings(version)
      refreshReviews()
      if(body.withdraw_vote_id || body.value!==null)onResolved?.()
    } catch(e){
      if(e instanceof RequestError && e.status>=400 && e.status<500){
        repeat(undefined)
        fail(e.code==="invalid_comment"?"Проверьте длину и содержание отзыва или выберите другой.":e.message)
        if(e.status===409 || e.status===422)refresh(n=>n+1)
      } else {
        repeat(body)
        fail("Сервер не подтвердил сохранение. Повторите отправку с тем же номером.")
      }
    } finally {saving.current=false;lock(false)}
  }
  return <section className="vote-box" aria-label="Оценка версии">
    {previous&&<strong>Отзыв о предыдущем треке</strong>}
    <div className="vote-row">
      {info?.can_vote&&([1,-1] as const).map(v=>
        <button type="button" key={v} aria-pressed={value===undefined?active?.value===v:value===v}
          disabled={!editable||fixed} onClick={()=>open(v)}>
          {v===1?<ThumbsUp size={16}/>:<ThumbsDown size={16}/>}
          {v===1?"Лайк":"Дизлайк"} · {v===1?info.likes:info.dislikes}
        </button>)}
      {info&&!resolveLinked&&<button type="button" disabled={!editable} onClick={()=>open(null)}>Без оценки</button>}
      {!resolveLinked&&<ReviewArchive session={session} version={version}/>}
    </div>
    {fixed&&<small>Изменение и отзыв оценки для этой версии отключены.</small>}
    {active&&!fixed&&<div className="vote-row">
      <small>Ваш голос · {active.value===1?"Лайк":"Дизлайк"}</small>
      <button type="button" disabled={!editable||!!comment.trim()} onClick={()=>send(active.request_id)}>Отозвать голос</button>
    </div>}
    {value!==undefined&&<RatingFields info={info} vote={value} comment={comment} type={type}
      source={source} select={select} disabled={!editable}/>}
    {error&&<div role="alert">{error} {!retry&&<button type="button" className="ghost" disabled={busy}
      onClick={()=>{fail("");refresh(n=>n+1)}}>Обновить</button>}</div>}
    {notice&&<p role="status">{notice}</p>}
    {(value!==undefined||retry)&&<div className="vote-row">
      <button className="primary" type="button" onClick={()=>send()}
        disabled={busy||!retry&&(value===undefined||!validReview(value,comment,source,info))}>
        {busy?"Сохраняем…":retry?"Подтвердить повтор":"Отправить"}</button>
      <button type="button" className="ghost" disabled={busy} onClick={clear}>Отмена</button>
    </div>}
  </section>
}
