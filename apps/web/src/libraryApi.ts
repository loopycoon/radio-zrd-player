import {explain, RequestError, type Session} from "./api"

export const library = "music/library"
export type Song = {
  track_id:string, track_version_id:string, artist_id:string, artist:string, title:string,
  genre:string, style:string, used_ai:boolean|null, duration_seconds:number|null,
  cover:string|null, audio_url:string|null,version_no?:number,bpm?:number|null,key?:string|null,
  genres?:string[]|null,styles?:string[]|null,subgenres?:string[]|null,camelot?:string|null,visible?:boolean
  category?:"main"|"release"|"ai",city?:string|null,keywords?:string[]|null,description?:string|null,
  album?:string|null,release_year?:string|null,instrumental?:boolean|null
}
export type Playlist = {
  id:string, name:string, revision:number, count:number, cover:string|null, duration_seconds:number|null,
  mine?:boolean,description?:string,public?:boolean,saved?:boolean,author?:string,author_id?:string|null,
  author_kind?:"artist"|"listener",created_at?:string,updated_at?:string
}
export type State = {favorites:string[], playlists:Playlist[],saved?:Playlist[],sharing?:boolean}
export type Source = "catalog"|"favorites"|"playlist"
export type Filters = {q:string,genre:string,style:string,ai:string,order:string,playable:boolean}
export type MusicFilters = Filters & {
  genres?:string[],styles?:string[],keywords?:string[],subgenres?:string[],station?:"main"|"release"|"ai",
  title?:string,artist?:string,album?:string,description?:string,city?:string,key?:string,
  minimum?:number,maximum?:number,year?:number,instrumental?:boolean
}
export const emptyFilters:Filters={q:"",genre:"",style:"",ai:"all",order:"recent",playable:false}
const uid=/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i
export function isLibraryRoute(hash:string) {
  return ["#library","#library/playlists","#library/saved","#library/editorial","#library/search",
    "#library/community","#library/create","#library/history"].includes(hash)||
    (hash.startsWith("#playlist/")&&uid.test(hash.slice(10)))
}
const bot="https://t.me/radio_zrd_example_bot"
export function shareUrl(kind:"playlist"|"track"|"listener",id:string) {
  if(kind==="listener")return /^[a-f0-9]{64}$/.test(id)?bot+"?startapp=listener_"+id:""
  return uid.test(id)?bot+"?startapp="+(kind==="playlist"?"p_":"t_")+id:""
}
function routeOf(param:string|null|undefined) {
  if(param&&/^listener_[a-f0-9]{64}$/.test(param))return "#people/"+param.slice(9)
  if(!param||!uid.test(param.slice(2)))return
  if(param.startsWith("p_"))return "#playlist/"+param.slice(2)
  if(param.startsWith("t_"))return "#track/"+param.slice(2)
}
export function pastedRoute(url:string) {
  try{
    const u=new URL(url.trim())
    if(u.origin+u.pathname!==bot||u.username||u.password||u.hash)return
    return routeOf(u.searchParams.get("startapp"))
  }catch{return}
}
// Launch data is an untrusted navigation hint only. The API always rechecks visibility.
export function sharedRoute() {
  const hash=location.hash
  if(/^#people\/[a-f0-9]{64}$/.test(hash)||isLibraryRoute(hash)||(hash.startsWith("#track/")&&uid.test(hash.slice(7))))return hash
  const raw=window.Telegram?.WebApp?.initData
  return routeOf(raw&&new URLSearchParams(raw).get("start_param")) ||
    routeOf(new URLSearchParams(location.search).get("tgWebAppStartParam")) ||
    routeOf(new URLSearchParams(hash.slice(1)).get("tgWebAppStartParam"))
}
export type Page = {items:Song[],next:number|null,revision:number|null}
export const validVersion = (id:unknown):id is string => typeof id==="string" && /^[a-z0-9-]{1,128}$/i.test(id)
export function time(seconds:number|null) {
  if (seconds == null || !Number.isFinite(seconds)) return "—"
  const s=Math.max(0,Math.round(seconds))
  return Math.floor(s/60) + ":" + String(s%60).padStart(2,"0")
}
export function libraryError(error:unknown) {
  if (error instanceof RequestError) {
    if(error.code==="moderated_material")return "Плейлист скрыт модератором. В разделе «Решения по материалам» можно прочитать причину и подать апелляцию."
    if (error.status===404) return "Трек или плейлист больше недоступен."
    if (error.status===403) return "Нет доступа. Проверьте подписку и войдите заново."
    if (error.status===409) return "Плейлист уже изменён на другом устройстве. Повторите действие."
    if (error.status===422) return "Проверьте название, обложку и выбранные треки."
  }
  return explain(error)
}
export function versions(api:Session["api"], ids:string[],playlistId?:string) {
  return api<Song[]>(library+"/versions","POST",{versions:ids,...(playlistId?{playlist_id:playlistId}:{})})
}
export async function sequence(api:Session["api"],source:Source, list?:Playlist, filters?:Filters,skipped?:(count:number)=>void) {
  const ids=new Map<string,string>()
  const missing=new Set<string>()
  let offset:number|null=0
  do {
    const page:Page=await api<Page>(library+"/tracks","POST",{source,playlist_id:list?.id,offset,...filters})
    if (list && page.revision!==list.revision) throw new RequestError(409,"")
    for(const song of page.items) {
      if(song.audio_url)ids.set(song.track_id,song.track_version_id)
      else missing.add(song.track_id)
    }
    if(page.next!==null && page.next<=offset) throw new Error()
    offset=page.next
  } while(offset!==null)
  const absent=[...missing].filter(id=>!ids.has(id)).length
  if(absent)skipped?.(absent)
  return [...ids.values()]
}
export function shuffled<T>(items:T[]) {
  const copy=items.slice()
  for(let i=copy.length-1;i>0;i--) {
    const j=Math.floor(Math.random()*(i+1))
    ;[copy[i],copy[j]]=[copy[j],copy[i]]
  }
  return copy
}
