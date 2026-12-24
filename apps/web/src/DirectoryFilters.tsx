import {useEffect,useState} from "react"
import {MapPin,ChevronDown,Check} from "lucide-react"
import {explain,type City,type Session} from "./api"

export type CityPage={items:City[],next_cursor?:string|null,gar_release?:string|null,manual_allowed?:boolean}
export function CitySource({release}:{release?:string|null}){
  if(!release||!/^\d{4}-\d{2}-\d{2}$/.test(release))return null
  return <em>Выборка из <a href="https://www.nalog.gov.ru/opendata/7707329152-fias/"
    target="_blank" rel="noopener noreferrer" style={{color:"inherit"}}>ГАР ФНС России</a> от {release.split("-").reverse().join(".")} и ручные записи</em>
}

export type Area={id:string,name:string}
export const everywhere:Area={id:"",name:"Все города"}

export function DirectoryCity({session,area,pick}:{
  session:Session,area:Area,pick:(value:Area)=>void
}) {
  const mine=session.me.city_id
  const [home,setHome]=useState("")
  const [query,type]=useState<string>()
  const [results,list]=useState<CityPage>({items:[]})
  const [busy,wait]=useState(false)
  const [error,fail]=useState("")
  useEffect(()=>{
    if(!mine)return
    let alive=true
    session.api<{city?:string}>("community/listener").then(data=>{
      if(alive&&data?.city)setHome(data.city)
    }).catch(()=>{}) // The signed city ID still scopes the search.
    return ()=>{alive=false}
  },[session.api,mine])
  useEffect(()=>{
    if(query===undefined)return
    let alive=true
    wait(true);fail("");list({items:[]})
    const timer=window.setTimeout(async()=>{
      try{
        const data=await session.api<CityPage>("cities?q="+encodeURIComponent(query.trim()))
        if(alive)list(data)
      }catch(err){if(alive)fail(explain(err))}
      finally{if(alive)wait(false)}
    },200)
    return ()=>{alive=false;clearTimeout(timer)}
  },[query,session.api])
  function choose(value:Area){type(undefined);pick(value)}
  const selected=area.id===mine?home||"Мой город":area.name
  return <section className="people-city" aria-label="Город поиска"
    onBlur={e=>{if(e.relatedTarget&&!e.currentTarget.contains(e.relatedTarget))type(undefined)}}>
    <div className="people-city-input">
      <MapPin size={22} aria-hidden/>
      <input type="search" aria-label="Город" autoComplete="off" maxLength={80}
        value={query??selected} placeholder="Найдите город"
        onFocus={()=>type("")} onClick={()=>{if(query===undefined)type("")}}
        onChange={e=>type(e.target.value)}
        onKeyDown={e=>{
          if(e.key==="Escape"){e.preventDefault();type(undefined);e.currentTarget.blur()}
          if(e.key==="Enter"&&query!==undefined){
            e.preventDefault()
            if(busy||error||results.next_cursor)return
            const exact=results.items.filter(c=>c.canonical_name.toLowerCase()===query.trim().toLowerCase())
            const match=exact.length===1?exact[0]:results.items.length===1?results.items[0]:undefined
            if(match){choose({id:match.id,name:match.canonical_name});e.currentTarget.blur()}
          }
        }}/>
      <button type="button" aria-expanded={query!==undefined} aria-label="Подсказки городов"
        onClick={()=>type(query===undefined?"":undefined)}><ChevronDown size={21}/></button>
    </div>
    <div className="people-city-quick">
      {mine&&<button type="button" aria-pressed={area.id===mine}
        onClick={()=>choose({id:mine,name:home})}>Мой город</button>}
      <button type="button" aria-pressed={!area.id}
        onClick={()=>choose(everywhere)}>Все города</button>
    </div>
    {query!==undefined&&<div className="people-cities">
      {busy?<p role="status">Ищем город…</p>:error?<p role="alert">{error}</p>:
        !results.items.length?<p>Город не найден. Уточните название.</p>:
        results.items.map(c=><button key={c.id} type="button" aria-pressed={c.id===area.id}
          onClick={()=>choose({id:c.id,name:c.canonical_name})}>
          <span>{c.canonical_name}<small>{c.region_name}</small></span>
          {area.id===c.id&&<Check size={18}/>}</button>)}
      <CitySource release={results.gar_release}/>
    </div>}
  </section>
}

export function ProfessionPicker({session,initial,reset,change}:{
  session:Session,initial:string,reset:number,change:(value:string)=>void
}){
  const [options,set]=useState<string[][]>([])
  const [value,edit]=useState(initial)
  const [open,show]=useState(false)
  useEffect(()=>{if(reset){edit("");show(false)}},[reset])
  useEffect(()=>{
    let live=true
    session.api<{items:string[][]}>("professional/catalog").then(data=>{
      if(live&&Array.isArray(data?.items))set(data.items.filter(v=>Array.isArray(v)&&v.length))
    }).catch(()=>{}) // Free-form search still works without the vocabulary.
    return ()=>{live=false}
  },[session.api])
  const terms=value.split(",")
  const query=terms.pop()!.trim().toLowerCase()
  const choices=options.filter(row=>!terms.some(v=>v.trim()===row[0])&&
    row.some(v=>v.toLowerCase().includes(query))).slice(0,8)
  function pick(name:string){
    const next=name?[...terms.map(v=>v.trim()).filter(Boolean),name].join(", "):""
    edit(next);show(false)
    change(next)
  }
  return <div className="people-jobs">
    <label htmlFor="people-profession">Профессия</label>
    <input type="search" name="profession" id="people-profession"
      placeholder="Одна или несколько через запятую" maxLength={480}
      autoComplete="off" value={value} onChange={event=>{edit(event.target.value);show(true)}}
      onKeyDown={event=>{if(event.key==="Escape"||event.key==="Enter")show(false)}}
      onFocus={()=>show(true)} onBlur={e=>{if(!e.currentTarget.parentElement?.contains(e.relatedTarget))show(false)}}/>
    <div className="people-choices">
      {value&&<button type="button" onClick={()=>pick("")}>Сбросить профессию</button>}
      {(open?choices.map(row=>row[0]):["Вокалист","Гитарист","Битмейкер"]).map(name=>
        <button type="button" key={name} aria-pressed={value===name}
          onClick={()=>pick(value===name?"":name)}>{name}</button>)}
    </div>
  </div>
}
