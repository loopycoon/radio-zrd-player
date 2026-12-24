import {useNotice} from "./noticeFocus"
import {useEffect,useRef,useState,type MouseEvent} from "react"
import {ArrowLeft,CheckCircle,Handshake,RefreshCw} from "lucide-react"
import {explain,RequestError,type Session} from "./api"
import {Sheet,Switch} from "./ProfileFields"
import "./projects.css"

const avail={open:"Готов к бесплатным проектам",paid:"Рассматриваю коммерческие предложения",
  exchange:"Готов к взаимопомощи",joint:"Готов к совместным релизам",busy:"Сейчас занят",closed:"Временно не принимаю предложения"}
export function availabilityLabel(key?:string){return avail[key as keyof typeof avail]||""}
export function Availability({value,change}:{value?:string,change:(v:string)=>void}){
  const active=["open","paid","exchange","joint"].includes(value||"")
  return <>
    <Switch checked={active} onChange={yes=>change(yes?"open":"closed")}>Готов к сотрудничеству</Switch>
    <label>Статус сотрудничества<select value={value||"unset"} onChange={e=>change(e.target.value)}>
      <option value="unset">Не указан</option>
      {Object.entries(avail).map(([key,name])=><option key={key} value={key}>{name}</option>)}
    </select></label>
  </>
}
export function openContact(event:MouseEvent<HTMLAnchorElement>){
  const app=window.Telegram?.WebApp
  if(!app?.openTelegramLink)return
  try{app.openTelegramLink(event.currentTarget.href);event.preventDefault()}catch{/* plain link fallback */}
}
const stamp=(s:string)=>new Date(s).toLocaleDateString("ru-RU",{timeZone:"Europe/Samara"})
function message(e:unknown){
  if(e instanceof RequestError){
    if(e.status===404)return "Получатель или материал больше недоступен."
    if(e.status===422)return "Проверьте данные. Не добавляйте личные контакты и секреты."
    if(e.code==="project_closed")return "Участник временно не принимает предложения."
    if(e.code==="project_exists")return "Для этого проекта участник уже был приглашён."
    if(e.code==="pending_teammate")return "Дождитесь ответов команды или отзовите приглашения."
    if(e.code==="project_pending")return "Приглашение уже отправлено. Проверьте исходящие."
    if(e.code==="project_duplicate")return "Вклад по этой работе или этой паре уже был учтён."
    if(e.status===409)return "Проект изменился. Обновите список и проверьте условия перед подтверждением."
    if(e.status===503)return "Обновление раздела продолжается. Попробуйте позже."
  }
  return explain(e)
}
type Invite={target?:string|null,post?:string,track?:string,work?:string}
export function ProjectInvite({session,target,post,track,work}:{session?:Session}&Invite){
  const [draft,show]=useState<(Invite&{request_id:string})>()
  const [busy,wait]=useState(false)
  const [error,fail]=useState("")
  const [done,sent]=useState(false)
  if(!session||!target)return null
  return <>
    <button type="button" className="ghost pj-invite" onClick={()=>{fail("");sent(false)
      show({target,post,track,work,request_id:crypto.randomUUID()})}}><Handshake size={16}/>Пригласить в проект</button>
    {draft&&<Sheet title="Пригласить в проект" locked={busy} close={()=>show(undefined)}
      footer={done?<button className="primary" onClick={()=>show(undefined)}>Готово</button>:
        <button className="primary" type="submit" form={"project-"+draft.request_id} disabled={busy}>
          {busy?"Отправляем…":"Отправить предложение"}</button>}>
      {done?<div className="pj-form"><strong>Предложение отправлено</strong><a href="#projects" onClick={()=>show(undefined)}>
        Мои коллаборации</a></div>:
      <form id={"project-"+draft.request_id} className="pj-form" onSubmit={async e=>{
        e.preventDefault()
        if(busy)return
        const fields=Object.fromEntries(new FormData(e.currentTarget))
        wait(true);fail("")
        try{
          await session.api("projects","POST",{...draft,...fields,deadline:fields.deadline||null})
          sent(true)
        }catch(err){fail(message(err))}finally{wait(false)}
      }}>
        <p>Данные предложения видны вам и второму участнику. Личную переписку ведите в Telegram.</p>
        {draft.track&&<small>Будет прикреплена эта композиция</small>}
        {draft.work&&<small>Будет прикреплена эта работа</small>}
        {draft.post&&<small>Будет прикреплена эта публикация</small>}
        <label>Название проекта<input required name="title" maxLength={140}/></label>
        <label>Задача<textarea required name="task" rows={3} maxLength={1400}/></label>
        <label>Моя роль<input required name="initiator_role" maxLength={100}/></label>
        <label>Роль второго участника<input required name="partner_role" maxLength={100}/></label>
        <label>Условия<textarea required name="terms" maxLength={700} rows={2}/></label>
        <label>Срок, если согласован<input type="date" name="deadline"/></label>
        {error&&<p role="alert">{error}</p>}
      </form>}
    </Sheet>}
  </>
}
type Confirmed={title:string,role:string,finished_at:string}
export function ProjectHistory({session,target}:{session?:Session,target?:string|null}){
  const [page,set]=useState<{target:string,items:Confirmed[],next:number|null}>()
  const [offset,more]=useState(0)
  useEffect(()=>{
    if(!session||!target)return
    let alive=true
    session.api<{items:Confirmed[],next:number|null}>("projects/public/"+encodeURIComponent(target)+"?offset="+offset)
      .then(rows=>{if(alive&&rows?.items)set(old=>({...rows,target,
        items:offset&&old?.target===target?[...old.items,...rows.items]:rows.items}))}).catch(()=>{})
    return ()=>{alive=false}
  },[session?.api,target,offset])
  useEffect(()=>{more(0);set(undefined)},[target,session?.api])
  if(!page?.items.length||page.target!==target)return null
  return <section className="pj-history"><h3>Подтверждённые коллаборации</h3>
    {page.items.map((v,i)=><article key={i}><CheckCircle size={17}/><strong>{v.title}</strong>
      <span>{v.role} · {stamp(v.finished_at)}</span></article>)}
    {page.next!=null&&<button className="ghost" onClick={()=>more(page.next!)}>Ещё проекты</button>}
  </section>
}

const panels={incoming:"Входящие",outgoing:"Исходящие",active:"Активные",completed:"Завершённые",
  archive:"Архив",disputed:"Спорные ситуации",moderate:"Обращения к модератору"}
const states={invited:"Предложение",active:"В работе",completed:"Завершено",disputed:"На рассмотрении",
  cancelled:"Отменено",declined:"Отклонено",withdrawn:"Отозвано"}
type Tab=keyof typeof panels
type Member={name:string,mine:boolean,leader:boolean,role:string,contribution:string,approved_at?:string,
  review?:string,publish:boolean,username?:string,handle?:string,key?:string,pending?:boolean,credited?:boolean,
  allowed?:boolean,ready?:boolean,helps?:string,to_me?:string,from_me?:string}
type RecordCard={id:string,revision:number,title:string,task:string,terms?:string,result:string,created_at:string,
  started_at?:string,deadline?:string,finished_at?:string,archived:boolean,state:keyof typeof states,
  members:Member[],track_id?:string,work_title?:string,post_title?:string,reason?:string,resolution?:string,credited?:boolean}
type Result={items:RecordCard[],next:number|null,teams?:boolean}
type Identity={id:string,name:string,mine:boolean,kind:string,username?:string,availability?:string,city?:string}
type Directory={items:Identity[],next:number|null}

function InviteTeam({session,members,busy,send}:{session:Session,members:Member[],busy:boolean,
  send:(action:string,body:object)=>Promise<void>}) {
  const [q,query]=useState("")
  const [cursor,page]=useState(0)
  const [found,list]=useState<Directory>()
  const [chosen,pick]=useState<Identity>()
  const [error,fail]=useState("")
  useEffect(()=>{
    let current=true
    list(undefined);fail("")
    if(!q.trim()||chosen)return
    const timer=setTimeout(()=>{
      session.api<Directory>("community/people?"+new URLSearchParams({q:q.trim(),offset:String(cursor)}))
        .then(results=>{if(current)list(results)}).catch(e=>{if(current)fail(message(e))})
    },240)
    return ()=>{current=false;clearTimeout(timer)}
  },[q,cursor,chosen,session.api])
  const label=(u:Identity)=>[u.name,u.username&&"@"+u.username,u.city].filter(Boolean).join(" · ")
  return <form className="pj-form" onSubmit={e=>{
    e.preventDefault()
    if(chosen)void send("invite",{target:chosen.id,role:new FormData(e.currentTarget).get("role")})
  }}>
    <p>Сначала участники согласуют приглашение. Кандидат увидит задачу, роль и срок. Условия и контакты команды откроются после вступления.</p>
    {chosen?<div className="pj-tools"><b>{label(chosen)}</b>
      <button className="ghost" type="button" disabled={busy} onClick={()=>pick(undefined)}>Сменить</button></div>:<>
      <label>Найти участника<input type="search" maxLength={80} value={q} placeholder="Имя или @username"
        onChange={e=>{query(e.target.value);list(undefined);page(0)}}/></label>
      {error?<p role="alert">{error}</p>:q.trim()&&!found?<small role="status">Ищем…</small>:
        found?.items.length===0?<p>Никого не нашли</p>:null}
      {found?.items.map(u=>{
        const included=u.mine||members.some(m=>m.handle===u.id)
        const locked=included||u.availability==="closed"||u.availability==="busy"
        return <button type="button" key={u.id} className="ghost pj-option" disabled={locked}
          onClick={()=>pick(u)}>{label(u)}{locked&&(included?" · уже в проекте":" · не принимает приглашения")}</button>
      })}
      <div className="pj-tools">
        {cursor>0&&<button className="ghost" type="button" onClick={()=>page(0)}>В начало</button>}
        {found?.next!=null&&<button className="ghost" type="button" onClick={()=>page(found.next!)}>Дальше</button>}
      </div>
    </>}
    <label>Роль в проекте<input required name="role" maxLength={100} placeholder="Например, вокалист"/></label>
    <button type="submit" className="primary" disabled={busy||!chosen}>Согласовать приглашение</button>
  </form>
}

function ProjectCard({row,session,refresh,moderator=false,teams}:{
  row:RecordCard,session:Session,refresh:()=>void,moderator:boolean,teams:boolean
}){
  const [busy,wait]=useState(false)
  const [error,fail]=useState("")
  const [mode,edit]=useState("")
  const [decision,choose]=useState("resume")
  const [peer,review]=useState<Member>()
  const me=row.members.find(m=>m.mine)
  const members=row.members.filter(m=>!m.pending)
  const pending=row.members.filter(m=>m.pending)
  const group=members.length>2
  const others=members.filter(m=>!m.mine)
  const confirmed=members.filter(m=>m.approved_at)
  async function send(action:string,body:object={}) {
    if(busy)return
    wait(true);fail("")
    try{
      await session.api("projects/"+row.id,"PATCH",{action,revision:row.revision,...body})
      edit("");review(undefined);refresh()
    }catch(e){fail(message(e))}finally{wait(false)}
  }
  const action=(name:string,label:string,primary=false,member?:string)=><button type="button" disabled={busy}
    className={primary?"primary":"ghost"} onClick={()=>send(name,member?{member}:{})}>{label}</button>
  const link=(name:string,label:string,target?:Member)=>{
    const open=mode===name&&peer===target
    return <button type="button" className="ghost" disabled={busy}
      onClick={()=>{edit(open?"":name);review(open?undefined:target);fail("")}}>{open?"Отмена":label}</button>
  }
  const complete=row.state==="completed"
  const active=row.state==="active"&&!me?.pending
  return <article className="pj-card">
    <small>{me?.pending?"Приглашение в команду":states[row.state]} · {stamp(row.created_at)}</small>
    <h2>{row.title}</h2><p>{row.task}</p>
    {row.terms&&<p><b>Условия</b> · {row.terms}</p>}
    {row.started_at&&<small>Начало · {stamp(row.started_at)}</small>}
    {row.deadline&&<small>Срок · {stamp(row.deadline)}</small>}
    {row.finished_at&&<small>Подтверждено · {stamp(row.finished_at)}</small>}
    {row.track_id&&<a href={"#track/"+row.track_id}>Связанная композиция</a>}
    {row.work_title&&<p>Работа · {row.work_title}</p>}
    {row.post_title&&<p>Публикация · {row.post_title}</p>}
    {active&&<small>Подтвердили результат · {confirmed.length} из {members.length}</small>}
    {row.members.map(m=><section key={m.key??String(m.leader)}>
      <b>{m.handle?<a href={(m.handle.length===36?"#artist/":"#people/")+m.handle}>{m.name}</a>:m.name}{m.mine&&" · вы"}</b>
      <small>{m.leader?"Инициатор":m.pending?"Приглашение":"Участник"} · {m.role}</small>
      {m.contribution&&<p>Вклад · {m.contribution}</p>}
      {m.helps&&<small>Бесплатная помощь для {members.find(x=>x.key===m.helps)?.name||"участника"}</small>}
      {m.review&&<p>Отзыв о партнёре · {m.review}</p>}
      {m.to_me&&<p>Отзыв о вас · {m.to_me}</p>}
      {m.from_me&&<p>Ваш отзыв · {m.from_me}</p>}
      {m.approved_at&&<small>✓ Результат подтверждён · {stamp(m.approved_at)}</small>}
      {!m.mine&&m.username&&<a href={"https://t.me/"+m.username} target="_blank" rel="noopener noreferrer"
        onClick={openContact}>Написать в Telegram</a>}
      {m.pending&&me&&active&&<><small>{m.ready?"Ожидает ответа":m.allowed||me.leader?
        "Ожидает согласия команды":"Нужно ваше согласие на расширение команды"}</small>
        <div className="pj-tools">
          {!me.leader&&!m.allowed&&action("allow","Разрешить приглашение",false,m.key)}
          {action("revoke",me.leader?"Отозвать приглашение":"Отклонить кандидатуру",false,m.key)}
        </div></>}
      {complete&&group&&me&&!m.mine&&<div className="pj-tools">
        {link("review",m.from_me?"Изменить отзыв":"Оставить отзыв",m)}
        {me.leader&&!m.credited&&action("credit","Учесть вклад в репутации",false,m.key)}
        {m.credited&&<small>Вклад учтён в репутации</small>}
      </div>}
    </section>)}
    {row.result&&<p><b>Результат</b> · {row.result}</p>}
    {row.reason&&<p>Обращение · {row.reason}</p>}
    {row.resolution&&<p>Решение модератора · {row.resolution}</p>}
    {me?.pending&&<small>После вступления откроются общие условия и остальные участники. Каждый видит ваш вклад. Личные отзывы доступны только адресату и автору.</small>}
    <div className="pj-tools">
      {moderator&&link("resolve","Рассмотреть")}
      {me?.pending&&<>{action("join","Вступить в проект",true)}{action("refuse","Отклонить")}</>}
      {me&&row.state==="invited"&&(me.leader?action("withdraw","Отозвать"):
        <>{action("accept","Принять",true)}{action("decline","Отклонить")}</>)}
      {me&&active&&<>
        {teams&&me.leader&&link("invite","Пригласить участника")}
        {link("edit","Указать вклад и результат")}
        {!pending.length&&!me.approved_at&&row.result&&members.every(m=>m.contribution)&&action("confirm","Подтвердить результат",true)}
      </>}
      {me&&complete&&<>
        {!group&&link("review",me.review?"Изменить отзыв":"Оставить отзыв")}
        {!group&&me.leader&&!row.credited&&action("credit","Подтвердить вклад для репутации")}
        {!group&&row.credited&&<small>Вклад участника подтверждён для репутации</small>}
        {action(me.publish?"hide":"publish",me.publish?"Скрыть из портфолио":"Разрешить показ в портфолио")}
      </>}
      {me&&(complete||active)&&link("dispute","Обратиться к модератору")}
      {me&&complete&&(row.archived?action("restore","Вернуть из архива"):action("archive","В архив"))}
    </div>
    {active&&!moderator&&<small>{pending.length?"Перед подтверждением дождитесь ответов или отзовите приглашения. ":
      "Укажите итог и вклад каждого участника. Затем вся команда подтверждает результат."}</small>}
    {complete&&<small>При согласии всей команды в портфолио появятся название, ваша роль и дата. Условия и отзывы останутся личными.</small>}
    {mode==="invite"?<InviteTeam session={session} members={row.members} send={send} busy={busy}/>:mode&&
      <form key={mode+(peer?.key??"")} className="pj-form" onSubmit={e=>{
        e.preventDefault()
        const fields=Object.fromEntries(new FormData(e.currentTarget))
        send(mode,mode==="edit"?{...fields,deadline:fields.deadline||null,...(teams?{helps:fields.helps||null}:{})}
          :peer?{...fields,member:peer.key}:fields)
      }}>
      {mode==="edit"&&<>
        <label>Моя роль<input name="role" defaultValue={me?.role} required maxLength={100}/></label>
        <label>Мой вклад<textarea rows={3} name="contribution" defaultValue={me?.contribution} required maxLength={700}/></label>
        {teams&&<label>Кому я помог бесплатно<select name="helps" defaultValue={me?.helps??""}>
          <option value="">Не отмечать помощь</option>
          {others.map(other=><option key={other.key} value={other.key}>{other.name} · {other.role}</option>)}
        </select></label>}
        <label>Условия<textarea rows={2} name="terms" defaultValue={row.terms} required maxLength={700}/></label>
        <label>Срок<input type="date" name="deadline" defaultValue={row.deadline||""}/></label>
        <label>Общий результат<textarea rows={2} name="result" defaultValue={row.result} maxLength={700}/></label>
        <small>После изменений всей команде потребуется подтвердить итог заново.</small>
      </>}
      {mode==="resolve"&&<label>Решение<select name="decision" value={decision} onChange={e=>choose(e.target.value)}>
        <option value="resume">Вернуть участникам на повторное подтверждение</option>
        <option value="cancel">Закрыть без подтверждения</option>
      </select></label>}
      {mode!=="edit"&&<label>{mode==="review"?peer?"Отзыв для "+peer.name:"Ваш отзыв о работе партнёра":
        mode==="resolve"?"Обоснование":"В чём состоит спор"}
        <textarea rows={3} name="note" required maxLength={700} defaultValue={mode==="review"?(peer?peer.from_me:me?.review):""}/></label>}
      {mode==="dispute"&&<small>Описание увидят участники и модератор. Не указывайте личные или платёжные данные.</small>}
      <button className="primary" type="submit" disabled={busy}>{mode==="dispute"?"Направить обращение":"Сохранить"}</button>
    </form>}
    {error&&<p role="alert">{error}</p>}
  </article>
}
export function Projects({session}:{session:Session}){
  const [tab,set]=useState<Tab>("incoming")
  const [focus,all]=useNotice(session,"#projects")
  const [answer,load]=useState<Result>()
  const [error,fail]=useState("")
  const [page,go]=useState(0)
  const [attempt,repeat]=useState(0)
  const request=useRef(0)
  const refresh=()=>repeat(n=>n+1)
  const staff=["owner","admin","moderator"].includes(session.me.role)
  useEffect(()=>{
    const id=++request.current
    load(undefined);fail("")
    session.api<Result>("projects?tab="+tab+"&offset="+page+(focus?"&project_id="+focus.id:"")).then(rows=>{
      if(id===request.current){if(page&&!rows.items?.length)go(Math.max(0,page-20));else load(rows)}
    }).catch(e=>{if(id===request.current)fail(message(e))})
    return ()=>{++request.current}
  },[session.api,tab,page,attempt,focus])
  return <main className="shell pj">
    <a href="#cabinet"><ArrowLeft size={17}/> Кабинет</a>
    <h1>Мои коллаборации</h1>
    {focus&&<button type="button" className="ghost" onClick={all}>Все проекты</button>}
    <nav>{(Object.keys(panels) as Tab[]).filter(k=>staff||k!=="moderate").map(k=>
      <button type="button" key={k} aria-pressed={!focus&&tab===k} onClick={()=>{all();set(k);go(0)}}>{panels[k]}</button>)}</nav>
    <button type="button" className="ghost" onClick={refresh}><RefreshCw size={16}/> Обновить</button>
    {error?<p role="alert">{error}</p>:!answer?<p role="status">Загружаем проекты…</p>:
      !answer.items?.length?<p>В разделе пока нет проектов. <a href="#people">Найти участников</a></p>:
      answer.items.map(row=><ProjectCard key={row.id+"-"+row.revision} row={row} session={session} refresh={refresh} moderator={tab==="moderate"} teams={!!answer.teams}/>)}
    <div className="pj-tools">
      {page>0&&<button type="button" className="ghost" onClick={()=>go(Math.max(0,page-20))}>Назад</button>}
      {answer?.next!=null&&<button type="button" className="ghost" onClick={()=>go(answer.next!)}>Дальше</button>}
    </div>
  </main>
}
