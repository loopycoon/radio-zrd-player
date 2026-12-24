import { CirclePlus, Radio, ListMusic, UserRound, UsersRound } from "lucide-react"
import type { CommunitySection } from "./Community"
import { uploadRoute } from "./uploadRoute"
import "./navigation.css"

const feeds = {
  people:"Люди", following:"Моя лента", news:"Новости сообщества", collaboration:"Объявления",
  releases:"Релизы", events:"События", experience:"Опыт"
} satisfies Record<CommunitySection, string>

const byArtist = /^#(news|collaboration)\/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$/i

export function communityArtist(hash: string) {
  return byArtist.exec(hash)?.[2]
}

export function communityRoute(hash: string): CommunitySection | undefined {
  if (/^#people\/[a-f0-9]{64}$/.test(hash)) return "people"
  if (hash==="#following/feed") return "following"
  if (hash==="#news/new") return "news"
  if (["#collaboration/seek","#collaboration/offer","#collaboration/new","#collaboration/mine"].includes(hash)) return "collaboration"
  const name = byArtist.exec(hash)?.[1] ?? hash.slice(1)
  if (Object.hasOwn(feeds,name)) return name as CommunitySection
}

const communityLinks = [
  ["#people","Люди"],["#collaboration/seek","Ищу"],["#collaboration/offer","Предлагаю"],
  ["#news","Новости сообщества"],["#projects","Мои коллаборации"]
] as const
export function CommunityTabs({section,route}:{section?:CommunitySection,route:string}) {
  const current=section==="news"?"#news":section==="people"?"#people":route
  return <div className="shell">
    <nav className="zr-subtabs" aria-label="Коллаб">
      {communityLinks.map(([href,title]) =>
        <a key={href} href={href} aria-current={current===href?"page":undefined}>{title}</a>)}
    </nav>
  </div>
}

const tabs = [
  ["radio","Эфир",Radio], ["people","Коллаб",UsersRound], ["add","Добавить",CirclePlus],
  ["library","Плейлисты",ListMusic], ["cabinet","Профиль", UserRound]
] as const

export function Navigation({radio,section,route,navigate}: {
  radio:boolean, section?: CommunitySection, route:string, navigate:(target:string)=>void
}) {
  const selected = radio || route==="#charts" ? "radio" : section || route==="#projects" ? "people"
    : uploadRoute(route) || route==="#add" ? "add" : route.startsWith("#library")||route.startsWith("#playlist/")||route==="#history"?"library":"cabinet"
  return <nav className="zr-tabs" aria-label="Основные разделы">
    {tabs.map(([id,text,Icon]) => <a key={id} aria-current={selected === id ? "page" : undefined}
      href={"#"+id} onClick={e => {
        if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
        e.preventDefault()
        navigate("#"+id)
      }}><Icon size={22} strokeWidth={id === selected ? 2.4 : 1.8} aria-hidden="true"/>{text}</a>)}
  </nav>
}
