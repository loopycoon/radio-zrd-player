import { useEffect, useId, useRef, useState, type ReactNode } from "react"
import { ArrowDown, ArrowUp, Camera, Plus, Trash2, X } from "lucide-react"
import { ArtworkPicker, ArtworkView, type PhotoStage } from "./Artwork"
import { PhotoViewer } from "./PhotoViewer"
import type { Session } from "./api"
import { AddPlatform } from "./ArtistLinks"

export function Sheet({title, children, close, locked, footer, suspended = false}: {
  title:string, children:ReactNode, close:()=>void, locked:boolean, footer:ReactNode, suspended?:boolean
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const element = dialog.current!
    if (!suspended) element.showModal()
    return () => element.close()
  },[suspended])
  return <dialog className="ap-sheet" ref={dialog} aria-labelledby={id} onCancel={event=>{
    event.preventDefault()
    if (!locked) close()
  }}>
    <div className="ap-sheet-top">
      <h2 id={id}>{title}</h2>
      <button aria-label="Отмена" disabled={locked} type="button" onClick={close}><X size={19}/></button>
    </div>
    <div className="ap-sheet-content"><fieldset disabled={locked}>{children}</fieldset></div>
    <div className="ap-footer">{footer}</div>
  </dialog>
}

export function Switch({checked, onChange, children}: {checked:boolean, onChange:(v:boolean)=>void, children:ReactNode}) {
  return <label className="ap-switch">{children}
    <input role="switch" type="checkbox" checked={checked} onChange={e=>onChange(e.target.checked)}/>
  </label>
}

export function Initials({name, avatar, photo, session, zoom=false}: {
  name:string, avatar?:string|null, photo?:string|null, session:Session, zoom?:boolean
}) {
  const [opened,open]=useState(false)
  const initials = name.match(/[\p{L}\p{N}]+/gu)?.slice(0,2).map(word=>Array.from(word)[0]).join("").toUpperCase()
  const remote=photo && /^https:\/\/(?:t\.me\/i\/userpic|cdn\d*\.(?:telesco\.pe|telegram-cdn\.org)\/file)\//.test(photo)
  return <div className="ap-face" aria-hidden={!zoom}>
    {avatar ? <ArtworkView api={session.api} artwork={avatar} kind="avatar" zoom={zoom}/> : <>
      <span>{initials || "♪"}</span>
      {photo && remote &&
        <img key={photo} alt={zoom?"Увеличить аватар":""} referrerPolicy="no-referrer" loading="lazy" src={photo}
          {...(zoom?{role:"button",tabIndex:0,onClick:()=>open(true),onKeyDown:(e:React.KeyboardEvent)=>{
            if(e.key===" "||e.key==="Enter"){e.preventDefault();open(true)}
          }}:{})}
          onError={e=>{ e.currentTarget.hidden = true }}/>}
      {photo&&remote&&zoom&&opened&&<PhotoViewer src={photo} alt="Аватар" onClose={()=>open(false)}/>}
    </>}
  </div>
}

export function PhotoField({session, kind, value, change, pending, mark, onStage}: {
  session:Session, kind:"profile"|"avatar", value?:string|null, change:(id:string|null)=>void,
  pending:boolean, mark:(value:boolean)=>void, onStage?:(stage:PhotoStage)=>void
}) {
  const avatar = kind === "avatar"
  return <div className={"ap-picker ap-" + kind + (pending ? " ap-cropping" : "")}>
    <ArtworkPicker session={session} kind={kind} value={value} change={change} onPending={mark} onStage={onStage}
      resetLabel={avatar ? "Убрать аватар" : "Убрать баннер"}/>
    {!pending && <div className="ap-pick-hint" aria-hidden="true"><Camera size={20}/>{!avatar && "Баннер"}</div>}
  </div>
}

export type Social = {label:string,url:string,visible?:boolean}

export function PlatformFields({value, change, artist = false, specialty}: {
  value:Social[], change:(v:Social[])=>void, artist?:boolean, specialty?:number
}) {
  const id = useId()
  const work=specialty!==undefined
  function move(from:number,to:number) {
    const next = value.slice()
    next.splice(to,0,...next.splice(from,1))
    change(next)
  }
  return <>
    {artist && !work && value.length < 16 && <AddPlatform add={label=>change([...value,{label,url:"",visible:true}])}/>}
    <datalist id={id}>{["Telegram","VK","VK Музыка","Яндекс Музыка","Spotify","Apple Music","YouTube","YouTube Music",
      "SoundCloud","Bandcamp","Beatport","Mixcloud","Личный сайт","Букинг"].map(name=><option key={name} value={name}/>)}</datalist>
    {value.map((link,index) => {
      const update = (v:Partial<Social>)=>change(value.map((p,i)=>index===i ? {...p,...v} : p))
      return <div className="ap-social" key={index}>
        <label>{work?"Название работы или площадки":"Площадка "+(index+1)}<input list={id} type="text" value={link.label}
          data-card-field={work?"work-name-"+specialty+"-"+index:undefined} maxLength={80}
          placeholder="Например, Spotify" onChange={event=>update({label:event.target.value})}/></label>
        <label>Ссылка<input type="url" maxLength={artist ? 2048 : 512} value={link.url} placeholder="https://"
          data-card-field={work?"work-link-"+specialty+"-"+index:undefined}
          onChange={event=>update({url:event.target.value})}/></label>
        <div className="ap-social-tools">
          {artist && <Switch checked={link.visible!==false} onChange={visible=>update({visible})}>Показывать</Switch>}
          <button type="button" disabled={!index} onClick={()=>move(index,index-1)}
            aria-label={"Выше · " + (link.label||index+1)}><ArrowUp size={18}/></button>
          <button type="button" disabled={index===value.length-1} onClick={()=>move(index,index+1)}
            aria-label={"Ниже · " + (link.label||index+1)}><ArrowDown size={18}/></button>
          <button type="button" onClick={()=>change(value.filter((_,i)=>index!==i))}
            aria-label={(work?"Удалить ссылку ":"Удалить площадку ") + (index+1)}><Trash2 size={17}/></button>
        </div>
      </div>
    })}
    <button type="button" className="ap-add" disabled={value.length >= (artist ? 16 : 12)}
      onClick={()=>change([...value,artist ? {label:"",url:"",visible:true} : {label:"",url:""}])}>
      <Plus size={18}/>{work?"Добавить ещё ссылку":"Добавить площадку"}</button>
  </>
}

export function validLink(value:string) {
  try {
    const url = new URL(value)
    return url.protocol==="https:" && !url.username && !url.password && !/[\s\\]/.test(value)
  } catch { return false }
}
