import {useState} from "react"
import {Copy, Search, Share2, SlidersHorizontal} from "lucide-react"
import {emptyFilters,pastedRoute,shareUrl,type Filters} from "./libraryApi"

export function ShareButton({kind,id,title}:{kind:"playlist"|"track"|"listener",id:string,title:string}) {
  const [status,note]=useState("")
  const [manual,show]=useState(false)
  const url=shareUrl(kind,id)
  if(!url)return null
  async function copy(){
    try {
      await navigator.clipboard.writeText(url)
      note("Ссылка скопирована")
    }catch{show(true);note("Скопируйте ссылку из поля ниже.")}
  }
  async function share(){
    if(!navigator.share)return copy()
    try{await navigator.share({title,url})}
    catch(e){if(!(e instanceof DOMException&&e.name==="AbortError"))await copy()}
  }
  return <div className="lib-share">
    <button className="ghost" onClick={()=>void share()}><Share2 size={17}/>Поделиться</button>
    <button aria-label="Скопировать ссылку" onClick={()=>void copy()}><Copy size={16}/></button>
    {status&&<small role="status">{status}</small>}
    {manual&&<input aria-label="Ссылка" readOnly onFocus={e=>e.target.select()} value={url}/>}
  </div>
}

export function PasteLink({go}:{go:(route:string)=>void}) {
  const [url,edit]=useState("")
  const [invalid,fail]=useState(false)
  return <details className="lib-paste">
    <summary>Открыть по ссылке</summary>
    <form onSubmit={e=>{
      e.preventDefault()
      const route=pastedRoute(url)
      if(route){edit("");go(route)}else fail(true)
    }}>
      <label>Ссылка на плейлист, трек или профиль RADIO ZRD
        <input type="url" required value={url} maxLength={256} placeholder="https://t.me/…" onChange={e=>{edit(e.target.value);fail(false)}}/>
      </label>
      <button className="ghost">Открыть</button>
      {invalid&&<p role="alert">Нужна ссылка, скопированная в RADIO ZRD.</p>}
    </form>
  </details>
}
export function FavoriteFilters({value,set}:{value:Filters,set:(v:Filters)=>void}) {
  const [expanded,show]=useState(false)
  const active=Object.keys(emptyFilters).some(key=>value[key as keyof Filters]!==emptyFilters[key as keyof Filters])
  return <div className="lib-filter">
    <div className="lib-tools">
      <label className="lib-search"><Search size={18}/><input type="search" placeholder="Трек или артист" aria-label="Поиск в избранном"
        maxLength={120} value={value.q} onChange={e=>set({...value,q:e.target.value})}/></label>
      <button aria-label="Фильтры избранного" aria-expanded={expanded} onClick={()=>show(!expanded)}><SlidersHorizontal size={19}/></button>
    </div>
    {expanded&&<div className="lib-conditions">
      <label>Жанр<input value={value.genre} maxLength={120} placeholder="Все жанры" onChange={e=>set({...value,genre:e.target.value})}/></label>
      <label>Стиль<input value={value.style} maxLength={120} placeholder="Все стили" onChange={e=>set({...value,style:e.target.value})}/></label>
      <label>Создание музыки<select value={value.ai} onChange={e=>set({...value,ai:e.target.value})}>
        <option value="all">Все треки</option><option value="no">Без ИИ</option><option value="yes">С ИИ</option><option value="unknown">Не указано</option>
      </select></label>
      <label>Порядок<select value={value.order} onChange={e=>set({...value,order:e.target.value})}>
        <option value="recent">Сначала новые</option><option value="oldest">Сначала старые</option>
        <option value="title">По названию</option><option value="artist">По артисту</option><option value="tempo">По BPM</option>
      </select></label>
      <label className="lib-check"><input type="checkbox" checked={value.playable} onChange={e=>set({...value,playable:e.target.checked})}/>Только с аудио</label>
    </div>}
    {active&&<button className="ghost" onClick={()=>set(emptyFilters)}>Сбросить фильтры</button>}
  </div>
}
