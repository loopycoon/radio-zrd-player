import { ArrowUpRight, CirclePlay, Cloud, Music2, Pencil, Send } from "lucide-react"
import type { ArtistForm } from "./ArtistSheet"

const hosts:Record<string,string[]> = {
  "Telegram":["t.me"],"VK":["vk.com","vk.ru"],"SoundCloud":["soundcloud.com"],
  "Apple Music":["music.apple.com"],"Bandcamp":["bandcamp.com"],"Beatport":["beatport.com"],
  "Spotify":["spotify.com","spotify.link"],"YouTube":["youtube.com","youtu.be"],
  "Яндекс Музыка":["music.yandex.ru","music.yandex.com","music.yandex.kz","music.yandex.by","music.yandex.uz","music.yandex.com.tr"],
  "YouTube Music":["music.youtube.com"],"VK Музыка":["vk.com","vk.ru","vk.music","music.vk.com","music.vk.ru"]
}
const brands=Object.keys(hosts)
function brand(label:string) {
  return brands.find(title=>title.toLowerCase()===label.replace(/\./g," ").trim().replace(/\s+/g," ").toLowerCase())
}

export function destination(label:string,value:string) {
  try {
    const url=new URL(value)
    if (url.protocol!=="https:" || url.username || url.password || url.port || !/^https:\/\//i.test(value) ||
        /[\s\\]/.test(value) || /(?:token|password|secret|initdata|signature|key|sig)=/i.test(decodeURIComponent(value))) return
    const key=brand(label)
    if (key && !hosts[key].some(host=>host===url.hostname || url.hostname.endsWith("."+host))) return
    return url
  } catch { return }
}

function Mark({name}:{name:string}) {
  if (name==="Apple Music") return <Music2 size={21}/>
  if (name==="Bandcamp") return <strong>bc</strong>
  if (name==="Beatport") return <strong>bp</strong>
  if (name==="Telegram") return <Send size={19} fill="currentColor"/>
  if (name==="VK") return <strong>VK</strong>
  if (name==="SoundCloud") return <Cloud size={21} fill="currentColor"/>
  if (name==="YouTube Music") return <CirclePlay size={21}/>
  if (name==="VK Музыка") return <><strong>VK</strong><Music2 size={13}/></>
  if (name==="Spotify") return <svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
    <circle cx="12" cy="12" r="11"/><path d="M5 8Q12 6 19 9M6 12Q12 10 18 13M7 16Q12 14 17 17"
      stroke="#24282c" strokeWidth="2" fill="none" strokeLinecap="round"/></svg>
  if (name==="YouTube") return <svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
    <rect x="1" y="4" width="22" height="16" rx="5"/><path d="M10 8L17 12L10 16Z" fill="#24282c"/></svg>
  if (name==="Яндекс Музыка") return <svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true">
    {Array.from({length:10},(_,i)=><path key={i} d="M12 0V24" stroke="currentColor" strokeWidth="1.7"
      transform={"rotate("+(i*18)+" 12 12)"}/>)}</svg>
  return <ArrowUpRight size={17}/>
}

export function AddPlatform({add}:{add:(name:string)=>void}) {
  return <div className="ap-brands">
    {brands.map(label=><button type="button" key={label} title={label} aria-label={"Добавить " + label}
      onClick={()=>add(label)}><Mark name={label}/></button>)}
  </div>
}

export function ArtistLinks({profile,edit,clicked}:{profile:ArtistForm,edit?:(name?:string)=>void,clicked?:(chat:boolean)=>void}) {
  const links = [
    ...(profile.links??[]).filter(item=>item.visible!==false),
    {label:"Telegram",url:profile.telegram},{label:"VK",url:profile.vk},
    ...(profile.other??[]).map(url=>({label:"",url}))
  ].flatMap(item=>{
    const url=item.url && destination(item.label,item.url)
    if (!url) return []
    const key=brand(item.label)
    return [{label:key||item.label||url.hostname,url:url.href,key}]
  })
  if (!links.length && !edit) return null
  const next=brands.filter(label=>edit && !links.some(link=>link.key===label))
  return <section className="ap-contacts">
    <div className="ap-line"><h3>{links.length ? "Ссылки" : "Добавить ссылки"}</h3>
      {edit && <button type="button" aria-label="Редактировать ссылки" onClick={()=>edit()}><Pencil size={18}/></button>}
    </div>
    <div className="ap-brands">
      {links.map(({label,url,key},i)=><a href={url} key={i} className={key?"":"ap-other"} onClick={()=>clicked?.(key==="Telegram")}
        title={label} aria-label={label} target="_blank" rel="noopener noreferrer"><Mark name={label}/>{!key && label}</a>)}
      {edit && next.map(label=><button key={label} title={"Добавить "+label} aria-label={"Добавить "+label}
        type="button" onClick={()=>edit(label)}><Mark name={label}/></button>)}
    </div>
  </section>
}
