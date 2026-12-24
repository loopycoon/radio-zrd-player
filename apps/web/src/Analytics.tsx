import {useEffect,useMemo,useRef,useState} from "react"
import {ArrowLeft,Download,Headphones,RefreshCw} from "lucide-react"
import {explain,RequestError,type Session} from "./api"
import "./analytics.css"

const periods={today:"Сегодня",yesterday:"Вчера",day:"Дата","7d":"7 дней","15d":"15 дней",
  "1m":"Месяц","3m":"3 месяца","6m":"6 месяцев","1y":"Год",all:"Всё время",range:"Свой период"}
type Cell=number|null
type Values=Record<string,Cell>
type Report={
  title:string,scope:string,group:string,origin:string,as_of:string,start:string,end:string,
  labels:Record<string,string>,total:Values,previous:Values|null,
  points:Array<Record<string,string|Cell>&{at:string}>,now:Values,details:Record<string,Values>,
  timeline:{version:number,second:number,comments:number,emoji:number}[]
}
const integer=new Intl.NumberFormat("ru",{maximumFractionDigits:4})
const stamp=new Intl.DateTimeFormat("ru",{timeZone:"Europe/Samara",dateStyle:"medium",timeStyle:"short"})
const format=(n:Cell)=>n==null?"—":integer.format(n)
const today=()=>new Date(Date.now()+4*3600000).toISOString().slice(0,10)
const duration=(s:Cell)=>s==null?"—":s>0&&s<60?"< 1 мин":Math.floor(s/86400)+" д "+Math.floor(s/3600%24)+" ч "+Math.floor(s/60%60)+" мин"
const timer=(s:number)=>String(Math.floor(s/60)).padStart(2,"0")+":"+String(s%60).padStart(2,"0")
const display=(s:string,hour=false)=>s.slice(8,10)+"."+s.slice(5,7)+(hour?" "+s.slice(11,16):"."+s.slice(0,4))
export const statsRoute=(hash:string)=>/^#stats(?:\/global|\/(account|track|release|playlist|work|post)\/(?:[a-f0-9]{64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}))?$/i.test(hash)

function Change({a,b}:{a:Cell,b:Cell}){
  if(a==null||b==null)return null
  const delta=a-b,direction=delta>0?"+":""
  return <small data-direction={Math.sign(delta)}>{direction+format(delta)}
    {b!==0?" · "+direction+integer.format(Math.round(delta/b*1000)/10)+"%":" · ранее 0"}</small>
}

function Graph({title,report,keys}:{title:string,report:Report,keys:string[]}) {
  const [choice,select]=useState(keys[0])
  const metric=keys.includes(choice)?choice:keys[0]
  const [cursor,move]=useState<number>()
  const points=report.points
  const values=points.map(p=>p[metric] as Cell)
  const max=Math.max(1,...values.map(v=>v??0))
  const day=report.group==="hour"
  const last=values.reduce<number>((n,v,i)=>v==null?n:i,-1)
  const current=cursor!=null&&cursor<values.length?cursor:Math.max(0,last)
  const dx=600/Math.max(1,points.length)
  return <section className="sa-card">
    <div className="sa-row"><h2>{title}</h2>
      <select aria-label={"Метрика · "+title} value={metric} onChange={e=>{select(e.target.value);move(undefined)}}>
        {keys.map(k=><option value={k} key={k}>{report.labels[k]}</option>)}
      </select></div>
    <div className="sa-figure"><strong>{format(report.total[metric])}</strong>
      {report.previous&&<Change a={report.total[metric]} b={report.previous[metric]}/>}</div>
    {last<0 ? <p>За этот период измерений нет.</p>:<>
      <div className="sa-bars" onPointerMove={e=>{
        const rect=e.currentTarget.getBoundingClientRect()
        move(Math.max(0,Math.min(points.length-1,Math.floor((e.clientX-rect.left)/rect.width*points.length))))
      }}>
        <svg viewBox="0 0 600 140" preserveAspectRatio="none" aria-hidden="true">
          {[10,50,90,130].map(y=><path key={y} d={"M0 "+y+"H600"} stroke="#393e40"/>)}
          {values.map((v,i)=>v==null?null:<rect key={i} rx={Math.min(dx/4,4)}
            x={(i+.1)*dx} y={128-118*v/max} width={dx*.8} height={2+118*v/max}
            fill={i===current?"#f7ffe1":"#bbf548"}/>)}
        </svg>
        <input type="range" aria-label={"Точка графика · "+title} min="0" max={points.length-1}
          value={current} onChange={e=>move(Number(e.target.value))}/>
      </div>
      <div className="sa-row"><small>{display(points[0].at,day)}</small>
        <output>{display(points[current].at,day)} · {format(values[current])}</output>
        <small>{display(points.at(-1)!.at,day)}</small></div>
    </>}
  </section>
}

function Timeline({items}:{items:Report["timeline"]}){
  const versions=Array.from(new Set(items.map(p=>p.version)))
  const [choice,choose]=useState(versions[0])
  const version=versions.includes(choice)?choice:versions[0]
  const rows=items.filter(p=>p.version===version)
  const [selected,select]=useState(0)
  const point=rows[selected]||rows[0]
  const max=Math.max(...rows.map(i=>i.emoji+i.comments),1)
  return <section className="sa-card">
    <div className="sa-row"><h2>Обсуждение по времени трека</h2>
      {version!=null && <select aria-label="Версия композиции" value={version} onChange={e=>{choose(Number(e.target.value));select(0)}}>
        {versions.map(v=><option key={v} value={v}>Версия {v}</option>)}</select>}</div>
    {!point?<p>Отметок пока нет.</p>:<>
      <div className="sa-timeline">{rows.map((p,i)=><button type="button" key={p.second} onClick={()=>select(i)}
        aria-pressed={p===point} aria-label={timer(p.second)+" · "+(p.emoji+p.comments)}>
        <span style={{height:8+72*(p.emoji+p.comments)/max}}/>{timer(p.second)}</button>)}</div>
      <output>{timer(point.second)} · Комментарии {point.comments} · Эмодзи {point.emoji}</output>
    </>}
  </section>
}

function Table({rows,seconds=false}:{rows:Values,seconds?:boolean}){
  const entries=Object.entries(rows)
  return entries.length?<dl>{entries.map(([label,n])=>
    <div key={label}><dt>{label.endsWith(", сек")?label.slice(0,-5)+" · длительность":label}</dt>
      <dd>{seconds||label.endsWith(", сек")?duration(n):format(n)}</dd></div>)}</dl>:
    <p>Данных пока нет.</p>
}

const stationFields=[
  ["Слушатели по станциям","Уникальные слушатели"],["Запуски по станциям","Запуски"],
  ["Пик за минуту","Пик за минуту"],["Среднее прослушивание по станциям, с","Среднее, с"],
  ["Прослушано по станциям, ч","Прослушано, ч"],["Музыка станций сейчас, сек","В фонотеке сейчас"],
] as const
const liveLabel="Слушают сейчас"
function Stations({details}:{details:Report["details"]}){
  return <section aria-label="Радиостанции" className="sa-stations">
    {Object.entries(details[liveLabel]).map(([name,live])=><article key={name} className="sa-card">
      <div className="sa-row"><h2>{name}</h2><strong><Headphones size={16}/> {format(live)} сейчас</strong></div>
      <dl>{stationFields.map(([key,label])=>details[key]&&<div key={key}>
        <dt>{label}</dt><dd>{key.endsWith(", сек")?duration(details[key][name]):format(details[key][name])}</dd>
      </div>)}</dl>
    </article>)}
  </section>
}

function Results({report:r}:{report:Report}){
  const keys=Object.keys(r.labels)
  const global=r.scope==="global"
  const stations=global&&Object.keys(r.details[liveLabel]??{}).length>0
  const social=keys.filter(k=>["posts","ads","responses","proposals","sent","started","completed","help","discussion",
    "complaints","violations","works","posts_seen","ad_views","follow","unfollow","track_views","playlist_views","release_views"].includes(k))
  return <>
    <div className="sa-row"><h2>{r.title}</h2><small>{display(r.start)} — {display(r.end)}</small></div>
    <p>Наблюдения с {stamp.format(new Date(r.origin))}. Прочерк означает, что измерений нет.
      Для прошлых дат используем только сохранённые события.</p>
    <div className="sa-pair">
      <Graph title={global?"Посещаемость":"Аудитория"} report={r}
        keys={global?["visits","unique","new","returning","session_s","view","visitors","repeats","message","link"].filter(k=>k in r.labels)
          :keys.filter(k=>!["uploads","plays"].includes(k))}/>
      {"uploads" in r.total&&<Graph title="Загрузка музыки" report={r}
        keys={["uploads","demos","releases","ai","approved","clarify","rejected","hours"].filter(k=>k in r.labels)}/>}
      {"plays" in r.total&&<Graph title="Прослушивания" report={r}
        keys={["plays","listeners","played_h","avg_s","finished","retained","aired","comments","feedback","likes","dislikes","favorite","playlist_add","radio","radio_users","radio_h","radio_s","filter"].filter(k=>k in r.labels)}/>}
      {social.length>0&&<Graph title="Сообщество" report={r} keys={social}/>}
    </div>
    {stations&&<Stations details={r.details}/>}
    {r.scope==="track"&&<Timeline items={r.timeline}/>}
    <details className="sa-card" open><summary>За выбранный период</summary>
      {r.previous&&<p>Изменение к предыдущему периоду такой же длины. Если база равна нулю, показываем только разницу.</p>}
      <div className="sa-grid">{keys.map(k=><div key={k}><span>{r.labels[k]}</span><b>{format(r.total[k])}</b>
        {r.previous&&<Change a={r.total[k]} b={r.previous[k]}/>}</div>)}</div></details>
    {Object.keys(r.now).length>0&&<details className="sa-card" open><summary>Состояние на {stamp.format(new Date(r.as_of))}</summary>
      <Table rows={r.now}/></details>}
    {Object.entries(r.details).filter(([k])=>!stations||k!==liveLabel&&!stationFields.some(([s])=>s===k))
      .map(([group,values])=><details key={group} className="sa-card">
      <summary>{group}</summary><Table rows={values} seconds={group.endsWith(", сек")}/></details>)}
    <details className="sa-card"><summary>Как считаем</summary>
      <p>Посещение начинается при подтверждённом входе или после 30 минут неактивности. Время сеанса оцениваем по сигналам открытого приложения. Свои просмотры и повторы в течение пяти минут не учитываются.</p>
      <p>Прослушивание фиксируем при движении позиции минимум две секунды. Скачивание и выход в эфир не считаем. Дослушивание требует 95% времени и достижения конца, удержание показывает среднюю долю услышанного. Учитываются только измеренные интервалы.</p>
      <p>Уникальные слушатели и посетители считаются один раз за весь период. Изменение тегов не создаёт загрузку. Индивидуальные сведения о посетителях недоступны.</p>
    </details>
  </>
}

function reason(e:unknown) {
  if(e instanceof RequestError){
    if(e.status===403)return "Эта статистика доступна только владельцу и администрации."
    if(e.status===422)return "Проверьте даты или выберите более крупную группировку."
    if(e.status===503)return "Сбор статистики пока недоступен."
  }
  return explain(e)
}

export function Analytics({session,route}:{session:Session,route:string}) {
  const [,scope="account",target]=route.split("/")
  const staff=["admin","owner"].includes(session.me.role)
  const [period,setPeriod]=useState("7d")
  const [start,from]=useState(today)
  const [end,to]=useState(today)
  const [compare,toggle]=useState(false)
  const [group,grain]=useState("auto")
  const [attempt,reload]=useState(0)
  const [pending,busy]=useState(false)
  const [notice,fail]=useState("")
  const [data,store]=useState<{session:Session,report:Report,query:object}>()
  const generation=useRef(0)
  const query=useMemo(()=>({scope,target,period,group,compare:period!=="all"&&compare,
    start:period==="range"||period==="day"?start:undefined,end:period==="range"?end:undefined}),
    [scope,target,period,start,end,compare,group])
  const result=data?.session===session&&data.query===query?data.report:undefined
  const valid=statsRoute(route)&&(query.start===undefined||!!query.start&&query.start<=today())&&
    (period!=="range"||end>=start&&end<=today())
  useEffect(()=>{
    let active=true
    store(undefined)
    fail("")
    busy(false)
    if(!valid)return
    session.api<Report>("stats/report","POST",query).then(report=>{
      if(active)store({session,report,query})
    }).catch(e=>{if(active)fail(reason(e))})
    return ()=>{active=false;generation.current++}
  },[session,valid,query,attempt])
  async function download(format:"xlsx"|"csv"){
    if(pending||!result||!valid)return
    const ticket=generation.current
    busy(true);fail("")
    try{
      const file=await session.api<{base64:string}>("stats/report","POST",{...query,export:format})
      if(ticket!==generation.current)return
      const bytes=Uint8Array.from(atob(file.base64),c=>c.charCodeAt(0))
      const type=format==="csv"?"text/csv;charset=utf-8":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      const a=document.createElement("a")
      const url=URL.createObjectURL(new Blob([bytes],{type}))
      a.href=url;a.download="radio-zrd-"+period+"."+format
      a.click()
      setTimeout(()=>URL.revokeObjectURL(url),30000)
    }catch(e){if(ticket===generation.current)fail(reason(e))}finally{if(ticket===generation.current)busy(false)}
  }
  return <main className="shell sa">
    <div className="sa-row"><a href="#cabinet"><ArrowLeft size={16}/> Кабинет</a>
      {staff&&<a href={scope==="global"?"#stats":"#stats/global"}>{scope==="global"?"Мои показатели":"Вся платформа"}</a>}
      <button aria-label="Обновить" onClick={()=>reload(n=>n+1)}><RefreshCw size={17}/></button></div>
    <h1>Статистика</h1>
    <section className="sa-card">
      <div className="sa-row"><label>Период · Ижевск
        <select value={period} onChange={e=>setPeriod(e.target.value)}>
          {Object.entries(periods).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
        {["day","range"].includes(period)&&<label>{period==="day"?"Дата":"Начало"}
          <input type="date" value={start} max={today()} onChange={e=>from(e.target.value)}/></label>}
        {period==="range"&&<label>Окончание<input type="date" value={end} min={start} max={today()} onChange={e=>to(e.target.value)}/></label>}
        {!["today","yesterday","day"].includes(period)&&<label>Группировка
          <select value={group} onChange={e=>grain(e.target.value)}>
            <option value="auto">Авто</option><option value="day">Дни</option>
            <option value="week">Недели</option><option value="month">Месяцы</option>
          </select></label>}</div>
      <div className="sa-row">{period!=="all"&&<label className="sa-check">
        <input type="checkbox" checked={compare} onChange={e=>toggle(e.target.checked)}/> Сравнить</label>}
        {result&&<div>{(["csv","xlsx"] as const).map(fmt=><button disabled={pending} key={fmt} onClick={()=>download(fmt)}>
          <Download size={16}/> {fmt==="csv"?"CSV":"Excel"}</button>)}</div>}</div>
    </section>
    {!valid?<p role="alert">Проверьте выбранный период.</p>:notice?<p role="alert">{notice}</p>:
      !result&&<p role="status">Собираем показатели…</p>}
    {result&&<Results report={result}/>}
  </main>
}
