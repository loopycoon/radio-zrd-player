import {useEffect, useState} from "react"
import {explain, type Session} from "./api"

type Weights={revision:number,work_weight:number,partner_weight:number}
type Impact={preview:string,affected:number,previous_count:number,new_count:number,
  examples:{name:string,before:number,after:number,old_rank:number|null,new_rank:number|null}[]}
type Entry={id:string,kind:string,rank:number,name:string,completed:number,works:number,partners:number,score:number}

export function PeopleChart({page,weighted}:{page:{items:Entry[],weights?:Weights,ranked?:boolean},weighted:boolean}){
  return <>
    {weighted&&page.weights&&<p>{page.ranked?
      "За подтверждённую работу × "+page.weights.work_weight+" · За каждого уникального заказчика × "+page.weights.partner_weight:
      "Пока владелец не утвердил коэффициенты. Открытые завершённые проекты видны в разделе «Коллаборации»."}</p>}
    {!weighted&&<p>Учитываются завершённые работы с согласием участников на публикацию.</p>}
    {!page.items.length&&(!weighted||page.ranked)&&<p>По выбранным условиям пока нет результатов.</p>}
    {page.items.map(r=><article className="tr-summary" key={r.id}><div>
      <h2>{r.rank} · {r.kind==="artist"?<a href={"#artist/"+r.id}>{r.name}</a>:r.name}</h2>
      <p>{weighted?"Рейтинг · "+r.score+" · Работ в зачёте · "+r.works+" · Заказчиков · "+r.partners:
        "Завершено проектов · "+r.completed}</p>
    </div></article>)}
  </>
}

const endpoint="charts/coefficients"
export function Formula({session,onChange}:{session:Session,onChange:()=>void}){
  const [config,set]=useState<Weights>()
  const [draft,change]=useState<Weights>()
  const [impact,show]=useState<Impact>()
  const [info,tell]=useState("")
  const [busy,work]=useState(false)
  const [attempt,retry]=useState(0)
  useEffect(()=>{
    let live=true
    session.api<Weights>(endpoint).then(r=>{if(live){set(r);change(r);tell("")}})
      .catch(err=>{if(live)tell(explain(err))})
    return ()=>{live=false}
  },[session.api,attempt])
  async function apply(approve:boolean){
    if(!draft||busy||approve&&!impact)return
    work(true);tell("")
    try{
      if(approve){
        const r=await session.api<Weights>(endpoint,"POST",{...draft,action:"approve",preview:impact?.preview})
        set(r);change(r);show(undefined);tell("Новая формула применяется к рейтингу специалистов.");onChange()
      }else show(await session.api<Impact>(endpoint,"POST",{...draft,action:"preview"}))
    }catch(err){show(undefined);tell(explain(err))}
    finally{work(false)}
  }
  return <details className="tr-summary"><summary>Коэффициенты рейтинга специалистов</summary><div>
    <p>В зачёт идут публичные завершённые работы с подтверждённым вкладом. Оценки музыки и начисленные баллы репутации сохраняются. Два нуля выключают рейтинг.</p>
    {draft&&config&&<form className="mz-form" onSubmit={e=>{e.preventDefault();void apply(false)}}>
      {(["work_weight","partner_weight"] as const).map(key=>
        <label key={key}>{key==="work_weight"?"Подтверждённая работа":"Уникальный заказчик"} · сейчас {config[key]}
          <input required min={0} max={1000} step={1} type="number" disabled={busy}
            value={isNaN(draft[key])?"":draft[key]} onChange={e=>{change({...draft,[key]:e.target.valueAsNumber});show(undefined);tell("")}}/>
        </label>)}
      <button className="ghost" disabled={busy}>Рассчитать влияние</button>
      {impact&&<>
        <p role="status">Изменится позиций или оценок · {impact.affected}. Участников · {impact.previous_count} → {impact.new_count}</p>
        {impact.examples.map((item,i)=><p key={i}>{item.name} · {item.before} → {item.after} баллов · место {item.old_rank??"—"} → {item.new_rank??"—"}</p>)}
        {config.work_weight===draft.work_weight&&config.partner_weight===draft.partner_weight?<p>Значения совпадают с действующими.</p>:
          <button type="button" className="primary" disabled={busy} onClick={()=>void apply(true)}>Утвердить коэффициенты</button>}
      </>}
    </form>}
    {info&&<p role="status">{info} <button className="ghost" disabled={busy} onClick={()=>{show(undefined);retry(i=>i+1)}}>Обновить</button></p>}
  </div></details>
}
