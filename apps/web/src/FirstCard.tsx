import {useEffect, useState} from "react"
import {ArrowRight, Check, Headphones, Mic2, Search} from "lucide-react"
import {explain, type Me, type Session} from "./api"
import {ListenerEditor, type Listener} from "./ListenerSettings"
import {ArtistSheet, type ArtistForm, type ArtistState} from "./ArtistSheet"
import {ArtistHero, ArtistBio} from "./ArtistProfile"
import {Initials} from "./ProfileFields"
import {isSpecialty} from "./cardFields"
import "./firstCard.css"

const normalized=(value:string)=>value.trim().toLocaleLowerCase("ru").replaceAll("ё","е")

export function FirstCard({session,finish,back,upgrade=false}:{
  session:Session, finish:(user:Me)=>void, back:()=>void, upgrade?:boolean
}) {
  const [listener,setListener]=useState<Listener>()
  const [jobs,setJobs]=useState<string[][]>([])
  const [picked,pick]=useState<string[]>([])
  const [page,setPage]=useState<{roles:string[],draft:boolean}>()
  const [search,filter]=useState("")
  const [editor,open]=useState<"listener"|"specialist">()
  const [preview,inspect]=useState<ArtistForm>()
  const [message,report]=useState("")
  const [error,fail]=useState("")
  const [retry,reload]=useState(0)
  const [saving,wait]=useState(false)
  const [saved,received]=useState(false)
  useEffect(()=>{
    let live=true
    fail("")
    session.api<Listener>("community/listener").then(person=>{
      if(live)setListener(person)
    }).catch(e=>{if(live)fail(explain(e))})
    session.api<{items:string[][]}>("professional/catalog").then(result=>{
      if(live)setJobs(result.items.filter(list=>list.length && isSpecialty(list[0])))
    }).catch(e=>{if(live)fail(explain(e))})
    session.api<ArtistState>("music/me/page").then(result=>{
      if(live)setPage({roles:(result.form.specialties??[]).filter(isSpecialty),draft:!!result.has_draft})
    }).catch(e=>{if(live)fail(explain(e))})
    return ()=>{live=false}
  },[session.api,retry])

  async function complete(){
    if(saving)return
    open(undefined)
    received(true)
    fail("")
    wait(true)
    try {
      const me=await session.api<Me>("me")
      if(!me.city_id || me.profile_ready!==true)
        return fail("Карточка пока не подтверждена. Проверьте её состояние ещё раз.")
      finish(me)
    } catch(e){fail(explain(e))} finally {wait(false)}
  }
  const matches=jobs.filter(row=>row.some(name=>normalized(name).includes(normalized(search))))
  const previous=new Set(page?.roles.map(normalized)??[])
  const count=previous.size+picked.length
  function toggle(name:string){
    pick(old=>old.includes(name)?old.filter(s=>s!==name):[...old,name])
    report("")
  }
  return <main className="zr-first">
    {preview?<section className="ap-main">
      <button type="button" className="ghost" onClick={()=>inspect(undefined)}>В анкету</button>
      <ArtistHero session={session} profile={preview}/>
      <ArtistBio session={session} profile={preview}/>
    </section>:<>
      <div className="zr-first-top">
        <small>{upgrade?"МОЙ КАБИНЕТ":"ШАГ 2 ИЗ 3"}</small>
        <button className="ghost" type="button" onClick={back} disabled={saving}>{upgrade?"Назад":listener?.city||"Изменить город"}</button>
      </div>
      <h1>{upgrade?"Мои специальности":"Кто вы в музыке?"}</h1>
      {listener && <div className="ap-id">
        <Initials session={session} name={listener.name} avatar={listener.avatar} photo={listener.telegram.photo_url}/>
        <div>{listener.name}{listener.telegram.username && <p>@{listener.telegram.username}</p>}</div>
      </div>}
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error} <button className="ghost" onClick={()=>saved?complete():reload(n=>n+1)} disabled={saving}>
        {saved?"Проверить сохранение":"Повторить"}</button></p>}
      {saving?<p role="status">Проверяем карточку…</p>:<>
        {!upgrade && <button className="zr-listener-choice" type="button" disabled={!listener}
          onClick={()=>open("listener")}>
          <Headphones size={26}/><span>Слушатель<em>Слушать радио, оставлять отзывы и собирать плейлисты</em></span><ArrowRight/>
        </button>}
        <section className="zr-careers">
          <h2><Mic2 size={22}/>Специалист</h2>
          <p>Выберите одну или несколько специальностей. У каждой будет своя карточка. После публикации можно загрузить трек.</p>
          {page && page.roles.length>0 && <p>Уже в анкете — {page.roles.join(" · ")}</p>}
          {page && (page.draft||page.roles.length>0) &&
            <button className="ghost" type="button" onClick={()=>{pick([]);open("specialist")}}>
              {page.draft?"Продолжить черновик":"Изменить мои специальности"}</button>}
          <label className="search"><Search size={18}/>
            <input type="search" aria-label="Поиск специальности" placeholder="Вокалист, автор текста…" value={search}
              onChange={e=>filter(e.target.value)}/>
          </label>
          {picked.length>0 && <div className="zr-picks">{picked.map(name=>
            <button type="button" key={name} aria-label={"Убрать "+name} onClick={()=>toggle(name)}>{name} ×</button>)}</div>}
          {count>=12 && <p role="status">Выбрано 12 специальностей. Снимите одну, чтобы добавить другую.</p>}
          <div className="zr-career-list" role="group" aria-label="Специальности">
            {matches.map(([name])=>{
              const existing=previous.has(normalized(name))
              const selected=existing||picked.includes(name)
              return <button key={name} type="button" aria-pressed={selected}
                disabled={!page||existing||(count>=12&&!selected)} onClick={()=>toggle(name)}>
                {name}{selected&&<Check size={18}/>}</button>
            })}
            {(!page||!jobs.length)&&!error&&<p role="status">Загружаем специальности…</p>}
            {!!jobs.length&&!matches.length&&<p>Попробуйте другое название или выберите «Другое».</p>}
          </div>
          <button className="primary" disabled={!page||!picked.length||count>12} type="button" onClick={()=>open("specialist")}>
            Заполнить карточку{picked.length>1?" · "+picked.length:""}<ArrowRight size={19}/>
          </button>
        </section>
      </>}
    </>}
    {editor==="listener" && listener && <ListenerEditor first session={session} source={listener}
      close={()=>open(undefined)} done={complete}/>}
    {editor==="specialist" && <ArtistSheet session={session} initialRoles={picked}
      close={()=>open(undefined)} preview={inspect} suspended={!!preview}
      done={(label,action)=>{
        if (action==="publish") void complete()
        else {
          open(undefined)
          pick([])
          setPage(undefined)
          reload(n=>n+1)
          report(label+(upgrade?"":" Для доступа к эфиру сохраните карточку слушателя или опубликуйте карточку специалиста."))
        }
      }}/>}
  </main>
}
