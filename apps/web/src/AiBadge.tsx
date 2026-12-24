import { useState, useId } from "react"
import type { Session } from "./api"
import { explain } from "./api"
import "./ai.css"

export type AI = { ai_origin?:Origin|null,ai_parts?:string[],used_ai?: boolean | null, ai_tools?: string | null, ai_pending?: boolean }
export function AiBadge({value, full=false}: {value?:boolean|null, full?:boolean}) {
  const text = value == null ? "Не указано" : value ? "Сделано с помощью ИИ" : "Без ИИ"
  if (!full && !value) return null
  return <span className={"z-ai-mark"+(value ? " z-ai-yes":"")} title={text}
    aria-label={"Использование ИИ · "+text}>{full ? "ИИ · "+text : "ИИ"}</span>
}

type Origin="none"|"partial"|"full"
const partsTitle:Record<string,string>={music:"Музыка",beat:"Бит",lyrics:"Текст",voice:"Вокал",
  instruments:"Инструментальные партии",arrangement:"Аранжировка",other:"Другое"}
type ChoiceProps = {origin?:Origin|null,parts:string[],changeParts:(values:string[])=>void,
  tools:string,set:(value:Origin)=>void,change:(value:string)=>void,locked?:boolean}
export function AiChoice({origin,parts,changeParts,tools,set,change,locked}:ChoiceProps) {
  const id=useId()
  return <fieldset className="z-ai" disabled={locked}>
    <legend>Использовался ли искусственный интеллект при создании трека?</legend>
    <p>Если ИИ помог только с обложкой, выберите «Нет».</p>
    {(["none","partial","full"] as const).map(flag=><label key={flag} className="z-ai-option">
      <input name={id} type="radio" required checked={origin===flag} onChange={()=>set(flag)}/>
      {{none:"Нет",partial:"Да, частично",full:"Да, полностью"}[flag]}</label>)}
    {origin && origin!=="none" && <>
      <p>Что создавалось с ИИ · по желанию</p>
      {Object.entries(partsTitle).map(([part,title])=><label key={part} className="tr-check">
        <input type="checkbox" checked={parts.includes(part)} onChange={e=>changeParts(e.target.checked?
          [...parts,part]:parts.filter(x=>x!==part))}/>{title}</label>)}
      <label>Инструменты ИИ · по желанию<input type="text" value={tools} maxLength={250} onChange={e=>change(e.target.value)}/></label>
    </>}
  </fieldset>
}

export function AiEdit({session, item}:{session:Session,item:AI & {track_version_id:string}}) {
  const [origin,set]=useState<Origin|null|undefined>(item.ai_origin??(item.used_ai===false?"none":null))
  const [parts,changeParts]=useState(item.ai_parts??[])
  const value=origin ? origin!=="none":null
  const [tools,change]=useState(item.ai_tools??"")
  const [pending,submitted]=useState(false)
  const [busy,wait]=useState(false)
  const [error,fail]=useState("")
  async function submit() {
    if (value==null || busy) return
    wait(true)
    fail("")
    try {
      await session.api("music/versions/"+encodeURIComponent(item.track_version_id)+"/ai","PUT",
        {used_ai:value,ai_origin:origin,ai_parts:value?parts:[],ai_tools:value?tools.trim():""})
      submitted(true)
    } catch(err){ fail(explain(err)) } finally{ wait(false) }
  }
  if (pending || item.ai_pending) return <p role="status">Маркировка ИИ на модерации</p>
  return <details className="z-ai-fold">
    <summary>Маркировка ИИ · {item.used_ai==null?"Не указано":item.used_ai?"Да":"Нет"}</summary>
    <AiChoice origin={origin} parts={parts} changeParts={changeParts} tools={tools} set={set} change={change} locked={busy}/>
    <p>Изменение появится после проверки модератором. Повторно отправлять MP3 не нужно.</p>
    {error && <p role="alert">{error}</p>}
    <button className="ghost" disabled={busy||value==null||
      (value===item.used_ai && origin===item.ai_origin && (!value||parts.join()===item.ai_parts?.join()) && (value?tools.trim():"")===(item.ai_tools??""))}
      onClick={submit}>{busy?"Отправляем…":"На проверку"}</button>
  </details>
}

type Population = {ai:number,ordinary:number,unknown:number}
type Request = AI & {self?:boolean,id:string,track_version_id:string,artist:string,title:string,previous?:boolean|null,status:string,available_at?:string}
export function AiQueue({session}:{session:Session}) {
  const [items,put]=useState<Request[]>([])
  const [population,count]=useState<Population>()
  const [busy,wait]=useState(false)
  const [message,say]=useState("")
  async function load(id?:string,approve?:boolean,reason?:string) {
    if(busy) return
    wait(true)
    say("")
    try {
      if(id){
        const result=await session.api<{status:string}>("moderation/ai/"+encodeURIComponent(id),"POST",
          {decision:approve?"approved":"rejected",reason:reason?.trim()||undefined})
        say(result.status==="draining"?"Дождитесь завершения текущей очереди и подтвердите решение.":"Решение сохранено")
      }
      const result=await session.api<{items:Request[],population:Population}>("moderation/ai")
      count(result.population)
      put(result.items)
    }catch(err){say(explain(err))}finally{wait(false)}
  }
  return <details className="z-ai-fold" onToggle={e=>{if(e.currentTarget.open) void load()}}>
    <summary>Проверка маркировки ИИ</summary>
    <button className="ghost" onClick={()=>void load()} disabled={busy}>Обновить</button>
    {population && <p>С ИИ · {population.ai} — Без ИИ · {population.ordinary} — Не указано · {population.unknown}</p>}
    {message && <p role="status">{message}</p>}
    {busy ? <p>Проверяем…</p> : !items.length && !message ? <p>Заявок пока нет</p> : null}
    {items.map(row=><form key={row.id} className="z-ai" onSubmit={e=>{
      e.preventDefault()
      const accept=(e.nativeEvent as SubmitEvent).submitter?.getAttribute("value")==="yes"
      const reason=String(new FormData(e.currentTarget).get("reason")??"")
      if(!accept&&!reason.trim()) return say("Укажите причину отклонения")
      void load(row.id,accept,reason)
    }}>
      <b>{row.artist} — {row.title}</b>
      <p>Было · {row.previous==null?"Не указано":row.previous?"Да":"Нет"}</p>
      <AiBadge value={row.used_ai} full/>
      {row.used_ai && <p>{row.ai_origin==="full"?"Полностью":row.ai_origin==="partial"?"Частично":"Не уточнено"} · {row.ai_parts?.map(v=>partsTitle[v]).join(", ")}</p>}
      {row.ai_tools && <p>{row.ai_tools}</p>}
      {row.status==="draining" && <p>Переход после завершения очереди {row.available_at && new Date(row.available_at).toLocaleString("ru")}</p>}
      {row.self && <p>Решение по вашей заявке принимает другой модератор.</p>}
      <label>Причина отклонения<input name="reason" maxLength={300}/></label>
      <button type="submit" value="yes" className="primary" disabled={!!row.self || busy}>Одобрить маркировку</button>
      <button type="submit" value="no" className="ghost" disabled={!!row.self || busy}>Отклонить</button>
    </form>)}
  </details>
}
