import {useRef,useState} from "react"
import {Check,LockKeyhole,UsersRound} from "lucide-react"
import {RequestError,explain,type Session} from "./api"
import {Sheet} from "./ProfileFields"
import {refreshRatings} from "./RatingFields"

const labels={
  impression:"Общее впечатление",liked:"Что понравилось",improve:"Что можно улучшить",
  vocals:"Вокал",arrangement:"Аранжировка",sound:"Звучание",mix:"Сведение",
  mastering:"Мастеринг",comment:"Дополнительный комментарий"
}
type Field=keyof typeof labels
type Parts=Partial<Record<Field,string>>
export type ReviewPoint={version:string,airing?:string|null,title?:string,positionMs?:number,focus?:string,write?:boolean}
const names=Object.keys(labels) as Field[]
const count=(values:Parts)=>Object.values(values).reduce((n,value)=>n+[...value.trim()].length,0)
const time=(ms:number)=>[Math.floor(ms/60000),Math.floor(ms/1000)%60].map(n=>String(n).padStart(2,"0")).join(":")

export function ReviewFields({fields,body}:{fields?:Parts|null,body:string}){
  if(!fields)return <p>{body}</p>
  return <dl className="fa-review">{names.map(name=>fields[name]&&<div key={name}>
    <dt>{labels[name]}</dt><dd>{fields[name]}</dd></div>)}</dl>
}

function failure(e:unknown){
  if(e instanceof RequestError){
    if(e.code==="self_feedback")return "Здесь слушатели оставляют вам фидбэк. Собственные треки можно комментировать без оценки."
    if(e.code==="wrong_airing")return "Не удалось подтвердить этот выход в эфир. Откройте нужную запись в истории."
    if(e.code==="invalid_position")return "Момент не подтверждён. Отключите привязку ко времени и повторите."
    if(e.status===404)return "Запись больше недоступна."
    if(e.status===422)return "Проверьте текст. Не указывайте личные данные."
    if(e.status===429)return "Достигнут лимит комментариев. Попробуйте позже."
    if(e.status===503)return "Фидбэк сейчас недоступен. Повторите позже."
  }
  return explain(e)
}

export function ReviewComposer({session,anchor,close,refresh}:{
  session:Session,anchor:ReviewPoint,close:()=>void,refresh:()=>void
}){
  const [fields,change]=useState<Parts>({})
  const [confidential,privacy]=useState(true)
  const [timed,mark]=useState(anchor.positionMs!=null)
  const [busy,lock]=useState(false)
  const [error,fail]=useState("")
  const [done,finish]=useState(false)
  const [retry,again]=useState(false)
  const sending=useRef(false)
  const [request]=useState(()=>crypto.randomUUID())
  const size=count(fields)
  const reason=!size?"Заполните хотя бы одно поле.":size>1000?"Сократите текст до 1000 символов.":""
  const blocked=busy||!!reason
  async function send(){
    if(sending.current||blocked||done)return
    sending.current=true
    lock(true);fail("")
    const data={request_id:request,version:anchor.version,airing:anchor.airing??null,
      position_ms:timed?anchor.positionMs:null,confidential,
      fields:Object.fromEntries(names.filter(k=>!!fields[k]?.trim()).map(k=>[k,fields[k]!.trim()]))}
    try{
      const receipt=await session.api<{request_id:string,version:string,confidential:boolean}>(
        "feedback/archive/details","POST",data)
      if(receipt?.request_id!==request||receipt.version!==anchor.version||receipt.confidential!==confidential)
        throw Error()
      finish(true)
      refresh()
      if(!confidential)refreshRatings(anchor.version)
    }catch(e){
      if(e instanceof RequestError&&e.status>=400&&e.status<500){fail(failure(e));again(false)}
      else{again(true);fail("Подтверждение ещё не получено. Повторите отправку с теми же данными.")}
    }finally{sending.current=false;lock(false)}
  }
  function field(k:Field){
    return <label key={k}>{labels[k]}
      <textarea rows={k==="impression"?3:2} maxLength={1000} value={fields[k]??""}
        onChange={e=>change({...fields,[k]:e.target.value})}/></label>
  }
  return <Sheet title="Оставить фидбэк" close={close} locked={busy}
    footer={done?<button className="primary" onClick={close}>Готово</button>:
      <div className="fa-submit">
        <small role="status">{reason||size+" / 1000"}</small>
        <button className="primary" type="button" onClick={send} disabled={blocked}>
          {busy?"Отправляем…":retry?"Повторить":confidential?"Отправить автору":"Опубликовать"}</button>
      </div>}>
    <div className="fa-body">
      {anchor.title&&<h3>{anchor.title}</h3>}
      {done?<p role="status"><Check size={16}/> {confidential?"Фидбэк отправлен автору.":"Фидбэк опубликован."}</p>:
        <fieldset className="fa-form" disabled={busy||retry}>
          <div className="fa-buttons">
            <button type="button" aria-pressed={confidential} onClick={()=>privacy(true)}>
              <LockKeyhole size={16}/> Только автору</button>
            <button type="button" aria-pressed={!confidential} onClick={()=>privacy(false)}>
              <UsersRound size={16}/> Публично</button>
          </div>
          <small>{confidential?"Фидбэк и ответы увидите только вы и автор трека.":
            "Отзыв и ответы будут доступны всем участникам в обсуждении трека."}</small>
          {anchor.positionMs!=null&&<label className="fa-mark">
            <input type="checkbox" checked={timed} onChange={e=>mark(e.target.checked)}/>
            Привязать к моменту {time(anchor.positionMs)}</label>}
          {field("impression")}{field("liked")}{field("improve")}
          <details open={retry||undefined}>
            <summary>Вокал, аранжировка и звук</summary>
            <div className="fa-technical">{names.slice(3,-1).map(field)}</div>
          </details>
          {field("comment")}
        </fieldset>}
      {error&&<p role="alert">{error}</p>}
    </div>
  </Sheet>
}
