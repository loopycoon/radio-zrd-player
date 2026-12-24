import {useEffect,useState,type ReactNode} from "react"
import {ChevronRight, Headphones, Mic2, SlidersHorizontal, ShieldCheck} from "lucide-react"
import {explain,type Session} from "./api"
import {MomentPreference} from "./Moments"
import "./cabinet.css"

type Profile={active:boolean,has_music?:boolean,name:string|null,specialties:string[]}
function useProfile(session:Session){
  const [profile,set]=useState<Profile>()
  const [error,fail]=useState("")
  const [generation,next]=useState(0)
  useEffect(()=>{
    let alive=true
    fail("");set(undefined)
    session.api<Profile>("professional/me").then(result=>{if(alive)set(result)})
      .catch(err=>{if(alive)fail(explain(err))})
    return ()=>{alive=false}
  },[session.api,generation])
  return {profile,error,retry:()=>next(n=>n+1)}
}
export function ProfileGate({session,children}:{session:Session,children:ReactNode}){
  const {profile,error,retry}=useProfile(session)
  if(profile?.active)return <>{children}</>
  return <div className="shell zr-gate">
    {error?<p role="alert">{error} <button type="button" onClick={retry} className="ghost">Повторить</button></p>
      :profile?<><h2>Заполните профессиональную карточку</h2>
        <p>Выберите специальность и укажите имя или псевдоним. После публикации карточки вы сможете загружать музыку и делиться новостями.</p>
        <a className="primary" href="#specialty">Выбрать специальность</a></>:<p role="status">Проверяем карточку…</p>}
  </div>
}

function Links({items}:{items:string[][]}){
  return <div className="zr-cab-links">{items.map(([href,title])=><a key={href} href={href}>{title}<ChevronRight size={17}/></a>)}</div>
}
function Professions({session,staff}:{session:Session,staff:boolean}){
  const [title,set]=useState("")
  const [log,write]=useState("")
  const [list,show]=useState<{id:string,title:string}[]>([])
  const [busy,wait]=useState(false)
  const path="professional/suggestions"
  async function submit(id?:string,status?:string,reason?:string){
    if(busy)return
    wait(true);write("")
    try{
      if(status){
        await session.api(path, "POST",{title:title.trim()})
        set("");write("Предложение на проверке")
      }else if(id){
        await session.api(path+"/"+id,"POST",{status:reason?"rejected":"approved",reason:reason||"Добавлено в справочник"})
        write("Решение сохранено")
      }
      if(staff)show((await session.api<{items:typeof list}>(path)).items)
    }catch(err){write(explain(err))}finally{wait(false)}
  }
  return <details onToggle={e=>{if(staff&&e.currentTarget.open)void submit()}}>
    <summary>Справочник профессий</summary>
    <form className="mz-form" onSubmit={e=>{e.preventDefault();void submit(undefined,"submit")}}>
      <label>Новая специальность<input required minLength={2} maxLength={80} value={title} onChange={e=>set(e.target.value)}/></label>
      <button className="ghost" disabled={busy}>Предложить администрации</button>
    </form>
    {log&&<p role="status">{log}</p>}
    {staff&&list.map(item=><form key={item.id} className="mz-form" onSubmit={e=>{
      e.preventDefault()
      void submit(item.id,undefined,String(new FormData(e.currentTarget).get("reason")).trim())
    }}>
      <strong>{item.title}</strong>
      <button type="button" className="ghost" disabled={busy} onClick={()=>void submit(item.id)}>Добавить в справочник</button>
      <label>Причина отказа<input name="reason" required minLength={2} maxLength={500}/></label>
      <button className="ghost" disabled={busy}>Отклонить</button>
    </form>)}
  </details>
}

export function AddMenu({session}:{session:Session}){
  const {profile,error,retry}=useProfile(session)
  return <main className="shell zr-cab">
    <h1>Добавить</h1>
    <div className="zr-cab-grid">
      {profile?.active && <section>
        <h2><Mic2/>Моя музыка</h2>
        <Links items={[["#upload/demo","Загрузить демку"],["#upload/release","Загрузить релиз"],
          ["#music/new","Создать альбом или EP"],["#works","Добавить работу в портфолио"]]}/>
      </section>}
      <section><h2><Headphones/>Сообщество</h2>
        <Links items={[["#collaboration/new","Создать объявление"],["#library/create","Создать плейлист"],
          ...(profile?.active?[["#news/new","Создать публикацию"]]:[])]}/>
        {error?<p role="alert">{error} <button className="ghost" onClick={retry}>Повторить</button></p>
          :!profile?<p role="status">Проверяем карточку…</p>:!profile.active&&<>
          <p>Чтобы загружать свою музыку и публиковать новости, добавьте специальность.</p>
          <a className="primary" href="#specialty">Создать профессиональную карточку</a></>}
      </section>
    </div>
  </main>
}

export function Cabinet({session}:{session:Session}){
  const {profile,error,retry}=useProfile(session)
  const staff=["owner","admin"].includes(session.me.role)
  // The entry loaded by this WebView identifies its build even while a new release is rolling out.
  const entry=document.querySelector<HTMLScriptElement>('script[type="module"][src*="assets/index-"]')
  const build=entry?.src.split(/[?#]/,1)[0].match(/\/assets\/index-([\w-]{6,16})\.js$/)?.[1]
  const hasMusic = !!(profile?.active || profile?.has_music)
  const artist=<section className="zr-cab-artist">
        <h2><Mic2/><span>{hasMusic?profile?.name||"Моя музыка":"Профессиональная карточка"}</span></h2>
        {error?<p role="alert">{error} <button className="ghost" onClick={retry}>Обновить</button></p>
          :profile&&hasMusic?<><a className="zr-cab-mine" href="#music/mine">Мои треки<ChevronRight size={19}/></a>
            {!!profile.specialties?.length && <details className="zr-cab-roles">
              <summary>Специальности · {profile.specialties.length}</summary>
              <p>{profile.specialties.join(" · ")}</p>
            </details>}
            <Links items={[["#music","Страница и дискография"],["#music/demos","Мои демки"],["#music/releases","Мои релизы"],["#specialty","Добавить специальность"],["#upload","Добавить композицию"],["#feedback","Фидбэк"],["#works","Мои работы"],
              ["#requests","Запросы к моей музыке"],["#stats","Статистика"]]}/></>
          :profile?<><p>Выберите одну или несколько специальностей. Для каждой можно заполнить свою карточку и показать работы.</p>
            <a href="#specialty" className="primary">Создать карточку</a></>:<p role="status">Загружаем…</p>}
        <Professions session={session} staff={staff}/>
    </section>
  return <main className="shell zr-cab">
    <h1>Мой кабинет</h1>
    <div className="zr-cab-grid">
      {hasMusic&&artist}
      <section><h2><Headphones/>Слушатель</h2>
        <Links items={[["#music","Мой профиль и конфиденциальность"],["#library","Избранные треки"],
          ["#library/playlists","Мои плейлисты"],["#library/saved","Сохранённые плейлисты"],
          ["#city","Изменить город"],["#following","Мои подписки"],["#news","Новости"],["#collaboration/mine","Мои объявления"],["#collaboration","Объявления и отклики"],
          ["#history","История прослушиваний"],["#history/comments","Мои комментарии"],["#history/ratings","Мои оценки"],
          ["#projects","Мои коллаборации"],["#stats","Моя статистика"],["#reputation","Моя репутация"],["#notifications","Уведомления"],
          ["#reports","Обращения и апелляции"],["#materials","Решения по материалам"]]}/>
      </section>
      {!hasMusic&&artist}
      <section>
        <h2><SlidersHorizontal/>Настройки
          <span className="zr-cab-version">BETA 2.1{build&&<code aria-label={"Сборка "+build}>{build}</code>}</span>
        </h2>
        <MomentPreference session={session}/>
      </section>
      {(staff||session.me.role==="moderator")&&<section>
        <h2><ShieldCheck/>{staff?"Управление":"Модерация"}</h2>
        <Links items={[["#materials","Материалы и корзина"],[ "#moderation","Модерация треков"],["#reports","Жалобы и апелляции"],...staff?[
          ["#library/editorial","Фонотека · В топ"],["#manage","Панель управления"],
          ["#stats/global","Аналитика платформы"],["#insights","Состояние сервисов"],
          ["#label","Отбор для лейбла"],["#forum","Форум и темы"]]:[]]}/>
      </section>}
    </div>
  </main>
}
