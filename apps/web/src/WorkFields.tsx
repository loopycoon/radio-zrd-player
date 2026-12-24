import {useState} from "react"
import {Check, Plus, Search, X} from "lucide-react"
import {type Session,explain} from "./api"
import {ArtworkPicker,ArtworkView} from "./Artwork"
import {time} from "./libraryApi"

export const formats={
  mix:["Звук и мастеринг","После обработки","До обработки"],
  vocal:["Вокал","Готовая песня","Вокальная партия"],
  part:["Инструментальная партия","Итоговая композиция","Записанная партия"],
  lyrics:["Текст песни","Готовая песня","Рабочая версия"],
  composer:["Композиция","Итоговая композиция","Инструментал"],
  beat:["Бит","Композиция на бит","Исходный бит"],
  visual:["Визуальное оформление","Оформленная композиция","Другая версия"],
  video:["Видеоклип","Композиция из клипа","Другая версия"],
  promo:["Продвижение","Продвигаемая композиция","Другая версия"],
  other:["Другая работа","Итоговая композиция","Другой вариант"]
}
export type Format=keyof typeof formats
export const guess=(role:string):Format=>{
  if(/звук|инженер|сведени|мастеринг|mix|mastering/i.test(role))return "mix"
  if(/вокал|пев[ие]|vocal|singer/i.test(role))return "vocal"
  if(/битмейкер|бит$|beat/i.test(role))return "beat"
  if(/автор текста|сонграйтер|текст|songwriter|lyric/i.test(role))return "lyrics"
  if(/композитор|автор музыки|composer/i.test(role))return "composer"
  if(/гитар|басист|ударн|музыкант|инструмент|барабан|скрип|саксофон|пианист|клавиш|guitar|drum|pianist|instrument|bassist/i.test(role))return "part"
  if(/дизайн|фотограф|иллюстра|художник|график|designer|artwork/i.test(role))return "visual"
  if(/видео|клип|монтаж|video/i.test(role))return "video"
  if(/продвиж|менеджер|маркет|промо|публикац|smm|market/i.test(role))return "promo"
  return "other"
}
export type Partner={id:string,name:string,role:string}
type Person={id:string,name:string,mine:boolean,kind:string,specialties?:string[]}
export function Partners({session,selected,update}:{session:Session,selected:Partner[],update:(v:Partner[])=>void}){
  const [query,edit]=useState("")
  const [busy,wait]=useState(false)
  const [error,fail]=useState("")
  const [list,show]=useState<Person[]>()
  const [next,more]=useState<number|null>(null)
  const results=list?.filter(p=>!selected.some(e=>e.id===p.id))
  async function search(offset=0){
    if(busy||!query.trim())return
    fail("");wait(true)
    try{
      const params=new URLSearchParams({kind:"artist",q:query.trim(),offset:String(offset)})
      const page=await session.api<{items:Person[],next:number|null}>("community/people?"+params)
      show([...(offset?list??[]:[]),...page.items.filter(p=>!p.mine&&p.kind==="artist")])
      more(page.next)
    }catch(err){fail(explain(err))}finally{wait(false)}
  }
  return <fieldset className="wk-fields">
    <legend>Участники</legend>
    <p>Приглашённые увидят материалы до публикации. Их имена и работа появятся в портфолио после согласия всех участников.</p>
    {selected.map(person=><div className="wk-pair" key={person.id}>
      <label>{person.name}<input maxLength={80} required value={person.role} placeholder="Роль в работе" list="work-jobs"
        onChange={e=>update(selected.map(p=>p.id===person.id?{...p,role:e.target.value}:p))}/></label>
      <button type="button" className="ghost" aria-label={"Убрать "+person.name} onClick={()=>update(selected.filter(x=>x!==person))}><X size={16}/></button>
    </div>)}
    {selected.length<32&&<>
      <div className="wk-pair">
        <label>Найти соавтора<input type="search" placeholder="Имя или псевдоним" maxLength={80} value={query} disabled={busy}
          onChange={e=>{edit(e.target.value);show(undefined);more(null)}}
          onKeyDown={e=>{if(e.key==="Enter"){e.preventDefault();void search()}}}/></label>
        <button className="ghost" type="button" disabled={!query.trim()||busy} aria-label="Искать соавтора" onClick={()=>void search()}><Search size={17}/></button>
      </div>
      {results?.map(p=><button className="ed-replace" type="button" key={p.id} disabled={busy} onClick={()=>{
        update([...selected,{id:p.id,name:p.name,role:p.specialties?.[0]??""}]);edit("");show(undefined);more(null)
      }}><Plus size={14}/> {p.name} {p.specialties?.length?" · "+p.specialties.join(", "):""}</button>)}
      {results?.length===0&&next==null&&<small>Нет подходящих открытых карточек.</small>}
      {next!=null&&<button className="ghost" type="button" disabled={busy} onClick={()=>void search(next)}>Показать ещё</button>}
      {error&&<p role="alert">{error}</p>}
    </>}
  </fieldset>
}

export function Gallery({session,items,change,pending}:{session:Session,items:string[],change:(v:string[])=>void,pending:(v:boolean)=>void}){
  return <div>
    <div className="wk-gallery">{items.map((picture,i)=><button type="button" key={picture}
      aria-label={"Убрать изображение "+(i+1)} onClick={()=>change(items.filter(id=>id!==picture))}>
      <ArtworkView api={session.api} artwork={picture}/><X size={16}/></button>)}</div>
    {items.length<8&&<ArtworkPicker session={session} kind="cover" onPending={pending} change={v=>{if(v&&!items.includes(v))change([...items,v])}}/>}
  </div>
}

export type Cue={position_ms:number,label:string}
export function Markers({points,set,max}:{points:Cue[],set:(v:Cue[])=>void,max:number}){
  return <div className="wk-fields">
    {points.map((cue,i)=><div className="wk-cue" key={points.length+"-"+i}>
      <label>Метка {time(cue.position_ms/1000)}<input type="number" step=".001" min={0} max={max} required
        defaultValue={cue.position_ms/1000} onChange={e=>set(points.map((point,j)=>j===i?{...point,position_ms:Math.round(Number(e.target.value)*1000)}:point))}/></label>
      <label>Партия<input value={cue.label} placeholder="Соло" required maxLength={80}
        onChange={e=>set(points.map((point,j)=>j===i?{...point,label:e.target.value}:point))}/></label>
      <button className="ghost" type="button" aria-label={"Убрать метку "+(i+1)} onClick={()=>set(points.filter(p=>p!==cue))}><X size={16}/></button>
    </div>)}
    {points.length<16&&<button type="button" className="ghost" onClick={()=>set([...points,{position_ms:0,label:""}])}><Plus size={16}/>Метка партии</button>}
  </div>
}

export function Consent({item,accept,decline,busy}:{item:{name:string,my_role?:string},busy:boolean,accept:()=>void,decline:()=>void}){
  const [ready,set]=useState(false)
  return <>
    {item.my_role&&<label className="tr-check"><input type="checkbox" checked={ready} onChange={e=>set(e.currentTarget.checked)}/>
      Подтверждаю участие в роли «{item.my_role}» и разрешаю показывать моё имя и эту работу в портфолио.</label>}
    <button type="button" className="primary" disabled={busy||!!item.my_role&&!ready} onClick={accept}>
      <Check size={16}/>{item.my_role?"Подтвердить участие":"Подтвердить вклад автора"}</button>
    <button type="button" className="ghost" disabled={busy} onClick={decline}>Отклонить</button>
  </>
}
