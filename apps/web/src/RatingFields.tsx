import "./rating.css"

export type Vote=1|-1|null
export type RatingInfo={
  likes:number,dislikes:number,
  my_vote?:{request_id:string,value:1|-1}|null,
  minimum_comment?:number, can_change?:boolean, can_vote?:boolean,
  sources?:{id:string,body:string}[]
}

export function RatingFields({info,vote,comment,type,source,select,disabled}:{
  info?:RatingInfo,vote:Vote,comment:string,type:(v:string)=>void,source:string,
  select:(v:string)=>void,disabled:boolean
}) {
  const existing=vote!==null && info?.sources?.find(item=>item.id===source)
  return <div className="vote-fields">
    {vote!==null && <strong>{vote===1?"Расскажи, что тебе понравилось":"Напиши, что можно улучшить"}</strong>}
    {vote!==null && !!info?.sources?.length && <label>Использовать свой комментарий
      <select value={source} disabled={disabled} onChange={e=>select(e.target.value)}>
        <option value="">Новый комментарий</option>
        {info.sources.map(s=><option key={s.id} value={s.id}>{s.body}</option>)}
      </select>
    </label>}
    {existing ? <p className="vote-source">{existing.body}</p> : <label className="reason">Комментарий
      {vote!==null && !!info?.minimum_comment && <small>Минимум {info.minimum_comment} символов</small>}
      <textarea rows={3} maxLength={1200} readOnly={disabled} value={comment}
        placeholder={vote===null?"Что хотите сказать автору?":"Опишите впечатления от этой версии"}
        onChange={e=>type(e.target.value)}/>
    </label>}
  </div>
}

export function validReview(vote:Vote,comment:string,source:string,info?:RatingInfo){
  if(vote!==null && source)return !!info?.sources?.some(item=>item.id===source)
  if(vote===null)return !!comment.replace(/\p{C}/gu,"").trim()
  const value=comment.normalize("NFC").replace(/\s/gu," ").replace(/[\p{C}\p{S}\p{M}\u203c\u2049]/gu,"")
    .trim().replace(/\s+/gu," ")
  return [...value.trim()].length>=(info?.minimum_comment??1) && /\p{L}/u.test(value)
    && new Set(value.replace(/ /gu,"")).size>1
}

export function refreshRatings(version:string){
  window.dispatchEvent(new CustomEvent("zrd-rating",{detail:version}))
}
