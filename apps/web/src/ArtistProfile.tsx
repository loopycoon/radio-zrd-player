import {ProjectInvite} from "./Projects"
import { useState, type FormEvent } from "react"
import { AudioLines, CalendarDays, ArrowUpRight, Eye, MapPin, Pencil } from "lucide-react"
import type { ReactNode } from "react"
import type { ArtistForm } from "./ArtistSheet"
import { Initials } from "./ProfileFields"
import { ArtistLinks, destination } from "./ArtistLinks"
import {measure} from "./metrics"
import { ArtworkPicker, ArtworkView } from "./Artwork"
import { explain, type Session } from "./api"
import { uniqueLabels } from "./TrackDetails"
import { prompts, retired } from "./cardFields"

export type Profile = {
  avatar?: string | null, city?: string | null, bio?: string, genres?: string[], styles?: string[],
  telegram?: string, vk?: string, other?: string[], public_city?: boolean,
  profile_cover?: string | null, public_cover?: boolean
}

export function ArtistProfile({profile, session, artistId}: {profile: Profile, session: Session, artistId?:string}) {
  const links = [profile.telegram, profile.vk, ...profile.other ?? []]
    .map(value => value ? socialUrl(value) : undefined).filter(Boolean)
  return <section className="mz-profile" aria-label="Об артисте">
    {profile.profile_cover && <ArtworkView api={session.api} artwork={profile.profile_cover} kind="profile" large zoom/>}
    <ArtworkView api={session.api} artwork={profile.avatar} kind="avatar" large zoom/>
    <div>
      {profile.city && <p className="mz-city"><MapPin size={16}/>{profile.city}</p>}
      {profile.bio && <p className="zrd-description">{profile.bio}</p>}
      {!!(profile.genres?.length || profile.styles?.length) &&
        <p>{[...profile.genres ?? [], ...profile.styles ?? []].join(" · ")}</p>}
      <div className="mz-links">{links.map(link => link && <a key={link.href} href={link.href}
        onClick={()=>measure(session,"account",artistId,link.hostname==="t.me"?"message":"link")}
        target="_blank" rel="noopener noreferrer">{link.hostname}<ArrowUpRight size={14}/></a>)}</div>
    </div>
  </section>
}

export type Activity = {
  skills:string[], formats:string[], discoverable:boolean, following:boolean, points:number|null,
  likes:number, dislikes:number, airings:number, reviews:number
}

export function FollowArtist({value, session, artist}: {
  value: Activity, session: Session, artist: string
}) {
  const [following, follow] = useState(value.following)
  const [pending, busy] = useState(false)
  const [error, fail] = useState("")
  async function toggle() {
    if (pending) return
    busy(true)
    fail("")
    try {
      await session.api("community/follows","PUT",{kind:"artist",subject:artist,enabled:!following})
      follow(!following)
    } catch (reason) { fail(explain(reason)) } finally { busy(false) }
  }
  return <>
    <button className="ghost" type="button" disabled={pending} aria-pressed={following}
      onClick={toggle}>{following ? "Отписаться от артиста" : "Подписаться на артиста"}</button>
    {error && <p role="alert">{error}</p>}
  </>
}

export function ProfileActivity({value, session, artist, mine, hideFollow}: {
  value: Activity, session: Session, artist: string, mine: boolean, hideFollow?:boolean
}) {
  const votes = value.likes + value.dislikes
  const formats:Record<string,string> = {local:"На месте",remote:"Удалённо",either:"На месте или удалённо"}
  return <section className="mz-activity" aria-label="Музыка и сотрудничество">
    {value.skills.some(s=>!retired(s)) && <p>{value.skills.filter(s=>!retired(s)).join(" · ")}</p>}
    {value.formats.length > 0 && <p>Работа · {value.formats.map(k => formats[k]).filter(Boolean).join(" · ")}</p>}
    {mine && !value.discoverable && <p>Профиль скрыт из каталога «Люди».</p>}
    {(value.airings > 0 || votes > 0 || value.reviews > 0) && <>
      <small>Публичные демки · все версии</small>
      <dl>
        <div><dt>Эфиры</dt><dd>{value.airings}</dd></div>
        <div><dt>Отзывы</dt><dd>{value.reviews}</dd></div>
        <div><dt>Голоса</dt><dd>{votes}</dd></div>
        {votes > 0 && <div><dt>Одобрение</dt><dd>{Math.round(100*value.likes/votes)}%</dd></div>}
      </dl>
    </>}
    <div className="mz-actions">
      {!hideFollow && !mine && value.discoverable && <FollowArtist {...{value,session,artist}}/>}
      {!mine&&<ProjectInvite session={session} target={artist}/>}
      <a href={"#collaboration/"+artist}>Коллаборации</a>
      <a href={"#news/"+artist}>Новости</a>
      {mine && <a href="#reputation">Репутация{value.points!=null && " · "+value.points}</a>}
      {mine && <a href="#people">Компетенции и поиск</a>}
    </div>
  </section>
}

export function ArtistHero({profile, session, listen, edit, preview, follow}: {
  profile:ArtistForm,session:Session,listen?:ReactNode,edit?:()=>void,preview?:()=>void,follow?:ReactNode
}) {
  const labels=uniqueLabels([...(profile.genres??[]),...(profile.subgenres??[]),...(profile.styles??[])],36)
  return <section className="ap-hero" aria-label="Карточка артиста">
    {profile.profile_cover && <ArtworkView api={session.api} kind="profile" artwork={profile.profile_cover} large zoom/>}
    <div className="ap-hero-text">
      <div className="ap-kicker"><AudioLines size={21}/>{profile.specialties?.filter(s=>!retired(s)).join(" · ") || (profile.project_type&&!retired(profile.project_type) ? profile.project_type : "Артист")}</div>
      <h1 className={profile.name.length>16?"ap-long":undefined}>{profile.name || "Без названия"}</h1>
      <div className="ap-place">
        {profile.city && <span><MapPin size={16}/>{profile.city}</span>}
        {!!profile.started_year && <span><CalendarDays size={16}/>Пишет музыку с {profile.started_year} года</span>}
        {profile.country && <span>{profile.country}</span>}
      </div>
      {labels.length>0 && <div className="ap-tags">{labels.map(label=><span key={label}>{label}</span>)}</div>}
      <div className="ap-actions">{listen}
        {edit && <button type="button" aria-label="Редактировать" onClick={edit}><Pencil size={18}/><span>Редактировать</span></button>}
        {preview && <button type="button" onClick={preview} title="Как видят другие" aria-label="Как видят другие"><Eye size={18}/></button>}
        {follow}
      </div>
    </div>
  </section>
}

export function ArtistBio({profile,session,edit,children,artistId}:{
  profile:ArtistForm,session:Session,edit?:(platform?:string)=>void,children?:ReactNode,artistId?:string
}) {
  const details = [["Коллектив",profile.collective],["Год основания",profile.founded_year?.toString()],["Состав",profile.team],
    ["О себе",profile.about],["Опыт",profile.experience],["Достижения",profile.achievements],
    ["Навыки",profile.skills?.join(" · ")],["Условия",profile.conditions?.join(" · ")],
    ["Бюджет",[profile.budget_min!=null?"от "+profile.budget_min+" ₽":"",profile.budget_max!=null?"до "+profile.budget_max+" ₽":""].filter(Boolean).join(" ")],
    ["Тип проекта",profile.project_type],["Лейбл",profile.label],["Влияния",profile.influences],
    ["Инструменты",profile.instruments],["Программы",profile.software],["Оборудование",profile.equipment],
    ["Языки",profile.languages],["Ищет",profile.seeking],["Предлагает",profile.offering]].filter(([,v])=>v)
  return <aside className="ap-bio">
    <div className="ap-id"><Initials name={profile.name} session={session} avatar={profile.avatar} zoom/>
      <div><h2>Об артисте</h2><p>{profile.name}</p></div>
    </div>
    {profile.tagline && <strong>{profile.tagline}</strong>}
    {profile.bio && <p className="zrd-description">{profile.bio}</p>}
    {profile.collaboration && <span className="ap-open">Открыт к коллаборациям</span>}
    <ArtistLinks profile={profile} edit={edit} clicked={chat=>measure(session,"account",artistId,chat?"message":"link")}/>
    {profile.specialty_cards?.filter(c=>!retired(c.specialty)).map(c=>{
      const [focus,tools]=prompts(c.specialty)
      return <section className="zr-specialty" key={c.specialty}>
        <h3>{c.specialty}</h3>
        {c.since && <p>В профессии с {c.since} года</p>}
        {c.focus && <p><b>{focus}</b> · {c.focus}</p>}
        {c.tools && <p><b>{tools}</b> · {c.tools}</p>}
        {c.about && <p className="zrd-description">{c.about}</p>}
        {c.links?.map(link=>{
          const url=link.visible!==false && destination(link.label,link.url)
          return url && <a key={link.url} className="ap-work-link" href={url.href} target="_blank" rel="noopener noreferrer">
            {link.label}<ArrowUpRight size={17}/></a>
        })}
      </section>
    })}
    {details.length>0 && <dl>{details.map(([key,v])=><div key={key}><dt>{key}</dt><dd>{v}</dd></div>)}</dl>}
    {children}
  </aside>
}

function socialUrl(value: string) {
  try {
    const url = new URL(value)
    if (url.protocol === "https:" && !url.username && !url.password && !/[\s\\]/.test(value)) return url
  } catch { /* Invalid drafts stay in the editor. */ }
}

export function ProfileEditor({session, profile, name, submit, saving, close}: {
  session: Session, profile: Profile, name?: string, saving: boolean,
  submit: (data: object) => Promise<boolean>, close: () => void
}) {
  const [avatar, setAvatar] = useState(profile.avatar ?? null)
  const [cover, setCover] = useState(profile.profile_cover ?? null)
  const [preparingAvatar, pendingAvatar] = useState(false)
  const [preparingCover, pendingCover] = useState(false)
  const preparing = preparingAvatar || preparingCover
  const [error, fail] = useState("")
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saving || preparing) return
    const form = new FormData(event.currentTarget)
    const get = (field: string) => String(form.get(field) ?? "").trim()
    const genres = uniqueLabels(get("genres").split(","))
    const styles = uniqueLabels(get("styles").split(","))
    const telegram = get("telegram"), vk = get("vk"), other = uniqueLabels(get("other").split(/\r?\n/), 8)
    if (genres.some(value => value.length > 80) || styles.some(value => value.length > 80))
      return fail("Один жанр или стиль может содержать до 80 символов.")
    if ([telegram, vk, ...other].some(value => value && !socialUrl(value)))
      return fail("Проверьте ссылки. Укажите полные HTTPS-адреса.")
    if (!get("name")) return fail("Укажите сценическое имя.")
    fail("")
    if (await submit({name:get("name"), bio:get("bio"), genres, styles,
      telegram, vk, other, public_city:form.has("public_city"), avatar,
      profile_cover:cover, public_cover:!!cover && form.has("public_cover")})) close()
  }
  return <form className="mz-form" onSubmit={save}>
    <div className="mz-wide"><ArtworkPicker session={session} kind="avatar"
      value={avatar} change={setAvatar} onPending={pendingAvatar}/></div>
    <div className="mz-wide"><ArtworkPicker session={session} kind="profile"
      value={cover} change={setCover} onPending={pendingCover}/></div>
    <label className="mz-wide mz-switch"><input name="public_cover" type="checkbox"
      disabled={!cover} defaultChecked={profile.public_cover}/>Показывать обложку в профиле</label>
    <label className="mz-wide">Сценическое имя<input name="name" required maxLength={160} defaultValue={name}/></label>
    <label className="mz-wide">Биография<textarea name="bio" rows={4} maxLength={1000} defaultValue={profile.bio}/></label>
    <label>Жанры через запятую<input name="genres" maxLength={970} defaultValue={profile.genres?.join(", ")}/></label>
    <label>Стили через запятую<input name="styles" maxLength={970} defaultValue={profile.styles?.join(", ")}/></label>
    <label>Telegram<input name="telegram" type="url" maxLength={256} defaultValue={profile.telegram}/></label>
    <label>VK<input name="vk" type="url" maxLength={256} defaultValue={profile.vk}/></label>
    <label className="mz-wide">Другие ссылки, по одной на строку
      <textarea name="other" rows={3} maxLength={2055} defaultValue={profile.other?.join("\n")}/></label>
    <label className="mz-wide mz-switch"><input name="public_city" type="checkbox" defaultChecked={profile.public_city}/>
      Показывать город{profile.city && " · " + profile.city}</label>
    {error && <p className="mz-wide" role="alert">{error}</p>}
    <div className="mz-wide mz-actions">
      <button className="primary" disabled={saving || preparing}>Сохранить профиль</button>
      <button className="ghost" type="button" disabled={saving} onClick={close}>Отмена</button>
    </div>
  </form>
}
