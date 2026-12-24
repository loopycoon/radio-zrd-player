import {useEffect,useId,useState,type ReactNode} from "react"
import {ChevronLeft,Search,SlidersHorizontal,Bookmark,RotateCcw} from "lucide-react"
import {Sheet} from "./ProfileFields"
import {LabelPicker,uniqueLabels} from "./TrackDetails"
import {emptyFilters,library,libraryError,type MusicFilters,type Song} from "./libraryApi"
import type {Session} from "./api"
import "./library-search.css"

const category={main:"Демки",release:"Релизы",ai:"ИИ"}
const many={genres:"Жанры",styles:"Стили",subgenres:"Поджанры",keywords:"Ключевые слова"}
const one={title:"Название",artist:"Исполнитель",album:"Альбом",description:"Описание",city:"Город артиста"}
const ordering={recent:"Сначала новые",oldest:"Сначала старые",artist:"По исполнителю",title:"По названию",tempo:"По BPM"}
type Multi=keyof typeof many
type Options=Record<Multi,string[]> & {saving:boolean,filters:Partial<MusicFilters>,keys:string[]}
const blank:Options={saving:false,keys:[],filters:{},genres:[],styles:[],keywords:[],subgenres:[]}
const fields=Object.keys(many) as Multi[]

export function DiscoveryInfo({song}:{song:Song}){
  const genres=new Set([song.genre,...(song.genres||[]),...(song.subgenres||[]),song.style,...(song.styles||[])].filter(Boolean))
  const facts=[song.category&&category[song.category],song.album,song.release_year,song.city,song.bpm!=null&&song.bpm+" BPM",
    song.camelot||song.key,song.instrumental==null?null:song.instrumental?"Инструментал":"С вокалом"]
  return <div className="lib-card-info">
    <div>{facts.filter(Boolean).join(" · ")}</div>
    <div>{[...genres].join(" · ")}</div>
    {song.description&&<details><summary>Описание</summary><p>{song.description}</p></details>}
    {!!song.keywords?.length&&<span>{song.keywords.join(" · ")}</span>}
  </div>
}

function FilterSheet({options,value,change,close}:{options:Options,value:MusicFilters,
  change:(v:MusicFilters)=>void,close:()=>void}){
  const [draft,update]=useState(value)
  const keys=useId()
  const [pending,type]=useState<Partial<Record<Multi,string>>>({})
  const invalid=draft.minimum!=null&&draft.maximum!=null&&draft.minimum>draft.maximum
  const capacity=fields.some(key=>(draft[key]?.length??0)>=12&&pending[key]?.trim())
  const form=useId()
  return <Sheet title="Фильтры музыки" locked={false} close={close} footer={<>
    {invalid&&<p role="alert">Минимальный BPM больше максимального.</p>}
    {capacity&&<p role="alert">В каждом списке можно выбрать до 12 значений. Уберите лишнее.</p>}
    <button type="button" className="ghost" onClick={()=>change(emptyFilters)}>Сбросить</button>
    <button type="submit" className="primary" form={form} disabled={!!(capacity||invalid)}>Применить</button>
  </>}>
    <form className="lib-advanced" id={form} onSubmit={e=>{
      e.preventDefault()
      if(invalid||capacity)return
      const merged={...draft}
      for(const key of fields)if(pending[key]?.trim()){
        merged[key]=uniqueLabels([...(draft[key]||[]),pending[key]!],12)
      }
      change(merged)
    }}>
      <label>Категория<select value={draft.station??""}
        onChange={e=>update({...draft,station:(e.target.value||undefined) as MusicFilters["station"]})}>
        <option value="">Вся фонотека</option>
        {Object.entries(category).map(([k,label])=><option key={k} value={k}>{label}</option>)}
      </select></label>
      <label className="lib-check"><input type="checkbox" checked={draft.playable}
        onChange={e=>update({...draft,playable:e.target.checked})}/>Только с аудио</label>
      <p>В каждом списке достаточно одного совпадения. Между списками действуют все условия.</p>
      {fields.map(k=><LabelPicker key={k} name={many[k]} available={options[k]||[]} values={draft[k]||[]}
        entry={{key:k,text:pending[k]||"",edit:text=>type(old=>({...old,[k]:text}))}}
        change={labels=>update({...draft,[k]:labels})}/>)}
      <div className="lib-pair">
        <label>BPM от<input type="number" min="0.01" max="999" step="any" inputMode="decimal"
          value={draft.minimum??""} onChange={e=>update({...draft,minimum:e.target.value?e.target.valueAsNumber:undefined})}/></label>
        <label>BPM до<input type="number" min="0.01" max="999" step="any" inputMode="decimal"
          value={draft.maximum??""} onChange={e=>update({...draft,maximum:e.target.value?e.target.valueAsNumber:undefined})}/></label>
      </div>
      <div className="lib-pair">
        <label>Тональность<input type="text" list={keys} maxLength={80} placeholder="Am, 8A"
          value={draft.key||""} onChange={e=>update({...draft,key:e.target.value})}/></label>
        <datalist id={keys}>{options.keys?.map(k=><option key={k} value={k}/>)}</datalist>
        <label>Год выпуска<input type="number" min={1000} max={9999} step={1} inputMode="numeric"
          value={draft.year??""} onChange={e=>update({...draft,year:e.target.value?e.target.valueAsNumber:undefined})}/></label>
      </div>
      <label>Вокал<select value={draft.instrumental==null?"":draft.instrumental?"instrumental":"vocals"}
        onChange={e=>update({...draft,instrumental:e.target.value?e.target.value==="instrumental":undefined})}>
        <option value="">Любой состав</option><option value="vocals">С вокалом</option>
        <option value="instrumental">Инструментальная музыка</option>
      </select></label>
      {(Object.keys(one) as (keyof typeof one)[]).map(k=><label key={k}>{one[k]}
        <input type="text" maxLength={120} value={draft[k]||""} onChange={e=>update({...draft,[k]:e.target.value})}/>
      </label>)}
      <p>Учитывается только город из открытого профиля артиста.</p>
      <label>Порядок<select value={draft.order} onChange={e=>update({...draft,order:e.target.value})}>
        {Object.entries(ordering).map(([k,label])=><option key={k} value={k}>{label}</option>)}
      </select></label>
    </form>
  </Sheet>
}

function conditions(f:MusicFilters){
  const tempo=[f.minimum&&"от "+f.minimum,f.maximum&&"до "+f.maximum].filter(Boolean).join(" ")
  return [
    f.station&&category[f.station],f.playable&&"Только с аудио",
    ...fields.flatMap(k=>f[k]||[]),
    f.minimum!=null&&f.minimum===f.maximum?f.minimum+" BPM":tempo&&tempo+" BPM",
    f.key,f.year,f.instrumental==null?null:f.instrumental?"Инструментал":"С вокалом",
    f.title,f.artist,f.album,f.description,f.city,f.order!=="recent"&&ordering[f.order as keyof typeof ordering]
  ].filter(Boolean)
}

export function LibrarySearch({session,children}:{session:Session,children:(filters:MusicFilters)=>ReactNode}){
  const [options,set]=useState<Options>()
  const [error,fail]=useState("")
  const [message,note]=useState("")
  const [busy,wait]=useState(false)
  const [reload,retry]=useState(0)
  const [sheet,show]=useState(false)
  const [filters,apply]=useState<MusicFilters>(emptyFilters)
  const url=library+"/preferences"
  useEffect(()=>{
    let alive=true
    fail("")
    session.api<Options>(url).then(data=>{
      if(!alive)return
      set(data)
      apply({...emptyFilters,...data.filters})
    }).catch(()=>{
      if(!alive)return
      set(blank)
      fail("Не удалось загрузить предпочтения. Поиск доступен с исходными условиями.")
    })
    return()=>{alive=false}
  },[session.api,reload])
  async function save(){
    wait(true);note("")
    try{
      await session.api(url,"PUT",filters)
      note("Предпочтения сохранены для следующего поиска.")
    }catch(e){note(libraryError(e))}
    finally{wait(false)}
  }
  function update(value:MusicFilters){apply(value);show(false);note("")}
  const summary=conditions(filters)
  return <main className="lib-root shell lib-discover">
    <a className="lib-back" href="#library"><ChevronLeft size={17}/>Плейлисты</a>
    <h1>Найти трек</h1>
    {!options?<p role="status">Загружаем предпочтения…</p>:<>
      {error&&<p role="alert">{error} <button className="ghost" onClick={()=>retry(n=>n+1)}>Повторить</button></p>}
      <div className="lib-search-row">
        <label className="lib-search"><Search size={19}/>
          <input type="search" value={filters.q} aria-label="Поиск музыки" maxLength={120} disabled={busy}
            placeholder="Трек или артист" onChange={e=>update({...filters,q:e.target.value})}/>
        </label>
        <button type="button" aria-label="Фильтры" aria-expanded={sheet} onClick={()=>show(true)} disabled={busy}>
          <SlidersHorizontal size={20}/>{summary.length>0&&summary.length}
        </button>
      </div>
      {summary.length>0?<p className="lib-applied">{summary.join(" · ")}</p>:
        <p className="lib-tip">Можно искать по альбому, словам из описания или темпу, например 120–130 BPM.</p>}
      <div className="lib-adjust">
        {options.saving&&<button type="button" className="ghost" disabled={busy} onClick={save}>
          <Bookmark size={16}/>{busy?"Сохраняем…":"Сохранить предпочтения"}
        </button>}
        {(summary.length>0||filters.q)&&<button className="ghost" onClick={()=>update(emptyFilters)} disabled={busy}>
          <RotateCcw size={16}/>Сбросить фильтры</button>}
      </div>
      {message&&<p role="status">{message}</p>}
      {sheet&&<FilterSheet options={options} value={filters} change={update} close={()=>show(false)}/>}
      {children(filters)}
    </>}
  </main>
}
